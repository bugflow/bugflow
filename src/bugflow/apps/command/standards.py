"""``bugflow standards``: make a binding's files and settings from
``standards.toml`` (ADR 013), which ``standards_file`` reads.

The command writes ``profiles.toml`` and ``pace-layers.toml`` beside
it, and prints the ``bugflow set``, ``bugflow allow`` and ``bugflow
declare`` commands that make the server's database agree with it. It
reads each gnome's policies from the manifests in the binding, and
changes no database itself.

With ``--check`` it writes nothing, and says whether each of the two
files the binding carries is the one it would write. A binding need not
carry them: the server makes both from ``standards.toml``.
"""

import shlex
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import TextIO

from bugflow.method.infrastructure.reviewer_packages import (
    MANIFESTS,
    parse_agent,
)
from bugflow.method.infrastructure.standards_file import (
    PACE_LAYERS,
    PROFILES,
    STANDARDS,
    StandardsError,
    Wanted,
    derive,
    parse_standards,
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


# What the database is asked to hold


def commands(wanted: Wanted, tenant: str) -> Iterable[str]:
    """The commands that make the database hold what the file asks."""
    named = ["--tenant", tenant] if tenant else []
    for (repository, gnome), (strictness, profile) in wanted.settings.items():
        yield shlex.join(
            [
                "bugflow",
                "set",
                repository,
                gnome,
                strictness,
                "--profile",
                profile,
                *named,
            ]
        )
    for one in wanted.allowances:
        yield shlex.join(
            [
                "bugflow",
                "allow",
                one.repository,
                "--layer",
                one.layer,
                *(["--agent", one.agent] if one.agent else []),
                "--usd",
                f"{one.usd:g}",
                "--no-turn-limit",
                *(["--per", one.per] if one.per != "event" else []),
            ]
        )
    for (repository, layer), at in wanted.boundaries.items():
        yield shlex.join(
            [
                "bugflow",
                "declare",
                repository,
                "--layer",
                layer,
                "--boundary",
                at,
            ]
        )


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
        # A binding need not carry the files, which the server makes
        # from standards.toml; one it carries must be what it makes.
        stale = [
            name
            for name, text in files.items()
            if (directory / name).is_file()
            and (directory / name).read_text() != text
        ]
        for name in stale:
            print(f"{name} is not what {STANDARDS} makes", file=err)
        return 1 if stale else 0
    for name, text in files.items():
        (directory / name).write_text(text)
        print(f"wrote {name}", file=err)
    standards = parse_standards(source.read_text())
    for command in commands(derived.wanted, standards.tenant):
        print(command, file=out)
    return 0
