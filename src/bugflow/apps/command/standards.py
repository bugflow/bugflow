"""``bugflow standards``: make a binding's files and settings from
``standards.toml`` (ADR 013).

An adopter records in ``standards.toml`` what each repository is held
to: which gnomes judge it, how strictly, which policies are left out,
which periodic reviews read it, and what each may spend::

    tenant = "docs-team"

    [gnome.repository]
    leave_out = ["CN-11"]

    [repository."example/handbook"]
    gnomes = ["pull-request", "repository"]
    strictness = "advise"
    leave_out = ["SC-02"]
    spend_per_pull_request = "0.50 USD"

    [periodic.security-stocktake]
    reviewer = "security"
    repositories = ["example/handbook"]
    every = "weekly"
    at = "SUN 23:30"
    spend = "2 USD"

    [periodic.read-the-documents]
    gnome = "repository"
    every = "weekly"
    at = "SUN 23:30"

The command writes ``profiles.toml`` and ``pace-layers.toml`` beside
it, and prints the ``bugflow set``, ``bugflow allow`` and ``bugflow
declare`` commands that make the server's database agree with it. It
reads each gnome's policies from the manifests in the binding, and
changes no database itself.

``[gnome.<id>] leave_out`` leaves policies out of the gnome's
``default`` profile, on every repository. A repository's own
``leave_out`` makes a profile named for what it leaves out, such as
``without-sc-02``, for each of its gnomes that holds what it leaves
out. ``strictness`` is a behaviour of ADR 008: ``off``,
``observe``, ``advise`` or ``gate``. A periodic review names its
reviewer, the cadence it runs at, the boundary its period begins at,
and what one period may spend.

A periodic review may name a gnome in place of a reviewer. The server
writes its brief from the gnome, and runs it on each repository where
the gnome is set above ``off``, so it names no repositories and no
strictness of its own: those are the gnome's, under ``[repository]``.

With ``--check`` it writes nothing, and says whether the two files on
disk are the ones it would write.
"""

import re
import shlex
import sys
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

from bugflow.method.domain.models.pace_layer import CADENCES
from bugflow.method.infrastructure.pace_layer_file import parse_topology
from bugflow.method.infrastructure.reviewer_packages import (
    MANIFESTS,
    parse_agent,
)
from bugflow.review.domain.models.gnome_setting import BEHAVIOURS

STANDARDS = "standards.toml"
PROFILES = "profiles.toml"
PACE_LAYERS = "pace-layers.toml"

#: The layer that judges pull requests, and its processes.
PULL_REQUEST_LAYER = "pull-request"
PULL_REQUEST_PROCESSES = ("evaluate-pull-request", "collect-at-close")
#: The settling window of a repository that declares none.
SETTLING_WINDOW = "60s"

_GENERATED = (
    "# Written by `bugflow standards` from standards.toml. Change that\n"
    "# file and run the command again; an edit here is overwritten.\n"
)
_MONEY = re.compile(r"^(\d+(?:\.\d+)?) USD$")
_TABLES = frozenset({"tenant", "gnome", "repository", "periodic"})
_GNOME_KEYS = frozenset({"leave_out"})
_REPOSITORY_KEYS = frozenset(
    {"gnomes", "strictness", "leave_out", "spend_per_pull_request"}
)
_PERIODIC_KEYS = frozenset(
    {"reviewer", "gnome", "repositories", "every", "at", "spend", "strictness"}
)


class StandardsError(ValueError):
    """``standards.toml`` cannot be read, or names what the binding does
    not hold."""


@dataclass(frozen=True)
class Repository:
    name: str
    gnomes: tuple[str, ...]
    strictness: str
    leave_out: tuple[str, ...]
    #: Dollars one pull request's review may spend, if the file says.
    spend: float | None


@dataclass(frozen=True)
class Periodic:
    name: str
    #: The reviewer it runs, or ``""`` for a review of a gnome.
    reviewer: str
    #: The gnome its brief is written from, or ``""``.
    gnome: str
    repositories: tuple[str, ...]
    every: str
    at: str
    spend: float | None
    strictness: str


@dataclass(frozen=True)
class Standards:
    tenant: str
    #: Policies left out of each gnome's default profile.
    left_out: Mapping[str, tuple[str, ...]]
    repositories: tuple[Repository, ...]
    periodic: tuple[Periodic, ...]


@dataclass(frozen=True)
class Derived:
    """What a binding's ``standards.toml`` makes."""

    profiles: str
    pace_layers: str
    commands: tuple[str, ...] = field(default=())


# Reading the file


def parse_standards(text: str) -> Standards:
    """Raises ``StandardsError`` for text that is not TOML, a key the
    file has no use for, or a value of the wrong kind."""
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise StandardsError(f"{STANDARDS}: {exc}") from exc
    _known(STANDARDS, document, _TABLES)
    tenant = document.get("tenant", "")
    if not isinstance(tenant, str):
        raise StandardsError(f"{STANDARDS}: tenant is not a string")
    left_out = {
        gnome: _strings(f"gnome.{gnome}", table, "leave_out")
        for gnome, table in _tables(document, "gnome", _GNOME_KEYS)
    }
    repositories = tuple(
        _repository(name, table)
        for name, table in _tables(document, "repository", _REPOSITORY_KEYS)
    )
    periodic = tuple(
        _periodic(name, table)
        for name, table in _tables(document, "periodic", _PERIODIC_KEYS)
    )
    return Standards(
        tenant=tenant,
        left_out=left_out,
        repositories=repositories,
        periodic=periodic,
    )


def _known(
    where: str, table: Mapping[str, object], keys: frozenset[str]
) -> None:
    other = sorted(set(table) - keys)
    if other:
        raise StandardsError(
            f"{STANDARDS}: {where} has {', '.join(other)}, which it has no "
            f"use for; it takes {', '.join(sorted(keys))}"
        )


def _tables(
    document: Mapping[str, object], name: str, keys: frozenset[str]
) -> list[tuple[str, Mapping[str, object]]]:
    held = document.get(name, {})
    if not isinstance(held, dict):
        raise StandardsError(f"{STANDARDS}: {name} is not a table")
    tables: list[tuple[str, Mapping[str, object]]] = []
    for key, table in sorted(held.items()):
        if not isinstance(table, dict):
            raise StandardsError(f"{STANDARDS}: {name}.{key} is not a table")
        _known(f"{name}.{key}", table, keys)
        tables.append((key, table))
    return tables


def _strings(
    where: str, table: Mapping[str, object], key: str
) -> tuple[str, ...]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(
        isinstance(one, str) for one in value
    ):
        raise StandardsError(
            f"{STANDARDS}: {where}.{key} is not a list of strings"
        )
    return tuple(value)


def _string(
    where: str,
    table: Mapping[str, object],
    key: str,
    default: str | None = None,
) -> str:
    value = table.get(key, default)
    if value is None:
        raise StandardsError(f"{STANDARDS}: {where} has no {key}")
    if not isinstance(value, str):
        raise StandardsError(f"{STANDARDS}: {where}.{key} is not a string")
    return value


def _strictness(where: str, table: Mapping[str, object], default: str) -> str:
    value = _string(where, table, "strictness", default)
    if value not in BEHAVIOURS:
        raise StandardsError(
            f"{STANDARDS}: {where}.strictness is {value!r}; it is one of "
            f"{', '.join(BEHAVIOURS)}"
        )
    return value


def _money(where: str, table: Mapping[str, object], key: str) -> float | None:
    if key not in table:
        return None
    value = table[key]
    matched = _MONEY.match(value) if isinstance(value, str) else None
    if matched is None:
        raise StandardsError(
            f"{STANDARDS}: {where}.{key} is {value!r}; write an amount in "
            'dollars, such as "0.50 USD"'
        )
    return float(matched.group(1))


def _repository(name: str, table: Mapping[str, object]) -> Repository:
    where = f'repository."{name}"'
    if "/" not in name:
        raise StandardsError(
            f"{STANDARDS}: {where} is not owner/name or forgejo:owner/name"
        )
    gnomes = _strings(where, table, "gnomes")
    if not gnomes:
        raise StandardsError(f"{STANDARDS}: {where} names no gnome")
    return Repository(
        name=name,
        gnomes=gnomes,
        strictness=_strictness(where, table, "advise"),
        leave_out=_strings(where, table, "leave_out"),
        spend=_money(where, table, "spend_per_pull_request"),
    )


def _periodic(name: str, table: Mapping[str, object]) -> Periodic:
    where = f"periodic.{name}"
    every = _string(where, table, "every")
    cadence = CADENCES.get(every)
    if cadence is None or not cadence.on_a_clock:
        clocks = [one for one, held in CADENCES.items() if held.on_a_clock]
        raise StandardsError(
            f"{STANDARDS}: {where}.every is {every!r}; it is one of "
            f"{', '.join(clocks)}"
        )
    if ("reviewer" in table) == ("gnome" in table):
        raise StandardsError(
            f"{STANDARDS}: {where} names a reviewer or a gnome, and not both"
        )
    if "gnome" in table:
        for key in ("repositories", "strictness"):
            if key in table:
                raise StandardsError(
                    f"{STANDARDS}: {where} names a gnome, which runs where "
                    f"the gnome is set above off, so it has no {key}"
                )
        return Periodic(
            name=name,
            reviewer="",
            gnome=_string(where, table, "gnome"),
            repositories=(),
            every=every,
            at=_string(where, table, "at"),
            spend=_money(where, table, "spend"),
            strictness="off",
        )
    return Periodic(
        name=name,
        reviewer=_string(where, table, "reviewer"),
        gnome="",
        repositories=_strings(where, table, "repositories"),
        every=every,
        at=_string(where, table, "at"),
        spend=_money(where, table, "spend"),
        strictness=_strictness(where, table, "advise"),
    )


# What the binding holds


def gnome_policies(directory: Path) -> dict[str, tuple[str, ...]]:
    """Each reviewer's policies, by agent id, from the manifests in the
    directories under ``directory``."""
    held: dict[str, tuple[str, ...]] = {}
    for sub in sorted(path for path in directory.iterdir() if path.is_dir()):
        manifest = next(
            (sub / n for n in MANIFESTS if (sub / n).is_file()), None
        )
        if manifest is None:
            continue
        try:
            agent = parse_agent(manifest, manifest.read_text())
        except ValueError as exc:
            raise StandardsError(f"{sub.name}/{exc}") from exc
        held[agent.agent_id] = agent.policies
    return held


# What the file makes


def profile_name(leave_out: Iterable[str]) -> str:
    """The profile a repository's ``leave_out`` makes."""
    ids = sorted(one.lower() for one in leave_out)
    return "-".join(["without", *ids]) if ids else "default"


def derive(
    standards: Standards, policies: Mapping[str, Sequence[str]]
) -> Derived:
    """Raises ``StandardsError`` for a gnome or a reviewer the binding
    does not hold, or a policy left out that its gnome does not hold."""
    _check_names(standards, policies)
    return Derived(
        profiles=_profiles_file(standards, policies),
        pace_layers=_pace_layers_file(standards),
        commands=tuple(_commands(standards, policies)),
    )


def _check_names(
    standards: Standards, policies: Mapping[str, Sequence[str]]
) -> None:
    def leaving(where: str, gnomes: Sequence[str], ids: Iterable[str]) -> None:
        for gnome in gnomes:
            if gnome not in policies:
                raise StandardsError(
                    f"{STANDARDS}: {where} names {gnome}, which no manifest "
                    f"in the binding gives as its agent_id"
                )
        stray = [
            one
            for one in ids
            if not any(one in policies[gnome] for gnome in gnomes)
        ]
        if stray:
            raise StandardsError(
                f"{STANDARDS}: {where} leaves out {', '.join(stray)}, "
                + (
                    f"which {gnomes[0]} does not hold"
                    if len(gnomes) == 1
                    else f"which none of {', '.join(gnomes)} holds"
                )
            )

    for gnome, ids in standards.left_out.items():
        leaving(f"gnome.{gnome}", [gnome], ids)
    for repository in standards.repositories:
        leaving(
            f'repository."{repository.name}"',
            repository.gnomes,
            repository.leave_out,
        )
    for periodic in standards.periodic:
        if periodic.gnome:
            if not policies.get(periodic.gnome):
                raise StandardsError(
                    f"{STANDARDS}: periodic.{periodic.name} names "
                    f"{periodic.gnome}, which is not a gnome of the binding"
                )
            continue
        if periodic.reviewer not in policies:
            raise StandardsError(
                f"{STANDARDS}: periodic.{periodic.name} names "
                f"{periodic.reviewer}, which no manifest in the binding "
                f"gives as its agent_id"
            )


def _profiles_file(
    standards: Standards, policies: Mapping[str, Sequence[str]]
) -> str:
    profiles: dict[str, dict[str, list[str]]] = {}
    for gnome, ids in sorted(policies.items()):
        if not ids:
            continue
        out = set(standards.left_out.get(gnome, ()))
        profiles[gnome] = {"default": [one for one in ids if one not in out]}
    for repository in standards.repositories:
        for gnome in repository.gnomes:
            own = _own(repository, gnome, policies)
            out = set(standards.left_out.get(gnome, ())) | set(own)
            profiles.setdefault(gnome, {})[profile_name(own)] = [
                one for one in policies[gnome] if one not in out
            ]
    blocks = [
        f"[profile.{gnome}.{name}]\npolicies = {_list(ids)}\n"
        for gnome in sorted(profiles)
        for name, ids in sorted(
            profiles[gnome].items(), key=lambda item: item[0] != "default"
        )
    ]
    return _GENERATED + "".join("\n" + block for block in blocks)


def _own(
    repository: Repository, gnome: str, policies: Mapping[str, Sequence[str]]
) -> tuple[str, ...]:
    """What the repository leaves out of one of its gnomes."""
    return tuple(one for one in repository.leave_out if one in policies[gnome])


def _boundaries(standards: Standards) -> dict[str, str]:
    """Each clock layer's default boundary: the ``at`` of the first
    periodic review on it, in name order."""
    found: dict[str, str] = {}
    for periodic in standards.periodic:
        found.setdefault(periodic.every, periodic.at)
    return found


def _pace_layers_file(standards: Standards) -> str:
    blocks = []
    if standards.repositories:
        blocks.append(
            '[process.evaluate-pull-request]\nsubject = "pull request"\n'
            "judges = true\n"
        )
        blocks.append('[process.collect-at-close]\nsubject = "pull request"\n')
        blocks.append(
            f'[layer.{PULL_REQUEST_LAYER}]\ncadence = "event"\n'
            f'default_boundary = "{SETTLING_WINDOW}"\n'
            f"processes = {_list(PULL_REQUEST_PROCESSES)}\n"
        )
    defaults = _boundaries(standards)
    for every in sorted(defaults):
        held = [one for one in standards.periodic if one.every == every]
        for periodic in held:
            names = (
                f'gnome = "{periodic.gnome}"'
                if periodic.gnome
                else f'reviewer = "{periodic.reviewer}"'
            )
            blocks.append(
                f'[process.{periodic.name}]\nsubject = "range"\n{names}\n'
            )
        blocks.append(
            f'[layer.{every}]\ncadence = "{every}"\n'
            f'default_boundary = "{defaults[every]}"\n'
            f"processes = {_list(one.name for one in held)}\n"
        )
    if not blocks:
        raise StandardsError(
            f"{STANDARDS}: names no repository and no periodic review, so "
            "the server would run nothing"
        )
    text = _GENERATED + "".join("\n" + block for block in blocks)
    try:
        parse_topology(Path(PACE_LAYERS), text)
    except ValueError as exc:
        raise StandardsError(str(exc)) from exc
    return text


def _commands(
    standards: Standards, policies: Mapping[str, Sequence[str]]
) -> Iterable[str]:
    tenant = ["--tenant", standards.tenant] if standards.tenant else []
    for repository in standards.repositories:
        for gnome in repository.gnomes:
            profile = profile_name(_own(repository, gnome, policies))
            yield shlex.join(
                [
                    "bugflow",
                    "set",
                    repository.name,
                    gnome,
                    repository.strictness,
                    "--profile",
                    profile,
                    *tenant,
                ]
            )
        if repository.spend is not None:
            yield shlex.join(
                [
                    "bugflow",
                    "allow",
                    repository.name,
                    "--layer",
                    PULL_REQUEST_LAYER,
                    "--usd",
                    _figure(repository.spend),
                    "--no-turn-limit",
                ]
            )
    declared: dict[tuple[str, str], tuple[str, str]] = {}
    for periodic in standards.periodic:
        for name in _read_by(standards, periodic):
            if not periodic.gnome:
                yield shlex.join(
                    [
                        "bugflow",
                        "set",
                        name,
                        periodic.reviewer,
                        periodic.strictness,
                        *tenant,
                    ]
                )
            if periodic.spend is not None:
                yield shlex.join(
                    [
                        "bugflow",
                        "allow",
                        name,
                        "--layer",
                        periodic.every,
                        "--agent",
                        periodic.gnome or periodic.reviewer,
                        "--usd",
                        _figure(periodic.spend),
                        "--no-turn-limit",
                        "--per",
                        periodic.every,
                    ]
                )
            key = (name, periodic.every)
            if key in declared and declared[key][1] != periodic.at:
                raise StandardsError(
                    f"{STANDARDS}: {name} is read by periodic."
                    f"{declared[key][0]} at {declared[key][1]} and by "
                    f"periodic.{periodic.name} at {periodic.at}, on one "
                    f"layer, {periodic.every}, which has one boundary for "
                    "each repository"
                )
            # The server counts a period from a boundary only a
            # declaration or its own cadence gives, not from the
            # layer's default, so each repository declares its own.
            if key not in declared:
                yield shlex.join(
                    [
                        "bugflow",
                        "declare",
                        name,
                        "--layer",
                        periodic.every,
                        "--boundary",
                        periodic.at,
                    ]
                )
            declared[key] = (periodic.name, periodic.at)


def _read_by(standards: Standards, periodic: Periodic) -> tuple[str, ...]:
    """The repositories a periodic review reads: those it names, or for
    a review of a gnome each repository whose gnome is set above off."""
    if not periodic.gnome:
        return periodic.repositories
    return tuple(
        one.name
        for one in standards.repositories
        if periodic.gnome in one.gnomes and one.strictness != "off"
    )


def _list(ids: Iterable[str]) -> str:
    return "[" + ", ".join(f'"{one}"' for one in ids) + "]"


def _figure(dollars: float) -> str:
    return f"{dollars:g}"


# The command


def run_standards(
    directory: Path,
    check: bool,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Write the binding's files, or with ``check`` compare them, and
    print the commands.

    Returns 0 if the files were written or are as they would be written,
    1 with ``check`` if one differs, and 2 if ``standards.toml`` cannot
    be read or names what the binding does not hold.
    """
    out = out or sys.stdout
    err = err or sys.stderr
    source = directory / STANDARDS
    if not source.is_file():
        print(f"{directory} holds no {STANDARDS}", file=err)
        return 2
    try:
        derived = derive(
            parse_standards(source.read_text()), gnome_policies(directory)
        )
    except StandardsError as exc:
        print(exc, file=err)
        return 2
    files = {PROFILES: derived.profiles, PACE_LAYERS: derived.pace_layers}
    if check:
        stale = [
            name
            for name, text in files.items()
            if not (directory / name).is_file()
            or (directory / name).read_text() != text
        ]
        for name in stale:
            print(f"{name} is not what {STANDARDS} makes", file=err)
        return 1 if stale else 0
    for name, text in files.items():
        (directory / name).write_text(text)
        print(f"wrote {name}", file=err)
    for command in derived.commands:
        print(command, file=out)
    return 0
