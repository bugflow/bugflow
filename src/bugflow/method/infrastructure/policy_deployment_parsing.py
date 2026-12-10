"""Parse the files of a deployment.

A deployment is a set of text files held in the database. This module
parses them into what a worker reads: reviewers, each reviewer's
policies and doctrine, the pace layers, each reviewer's profiles, the
glossary files, and the editor if the binding carries one.

Every problem in a deployment is collected and reported in one
``PolicyDeploymentError``, so a sender sees all of them in one attempt.
"""

import re
import tomllib
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from bugflow.method.domain.errors import PolicyDeploymentError
from bugflow.method.domain.models.doctrine import Doctrine
from bugflow.method.domain.models.editor import Editor, EditorExample
from bugflow.method.domain.models.pace_layer import PaceLayer
from bugflow.method.domain.models.policy_deployment import PolicyDeployment
from bugflow.method.domain.models.policy_text import PolicyText
from bugflow.method.infrastructure.doctrine_directory import joined
from bugflow.method.infrastructure.editor_files import (
    EDITOR,
    EXAMPLES,
    parse_editor,
    parse_example,
)
from bugflow.method.infrastructure.pace_layer_file import parse_topology
from bugflow.method.infrastructure.policy_files import (
    parse_policy,
    source_of,
    with_instructions,
)
from bugflow.method.infrastructure.reviewer_packages import (
    MANIFEST,
    MANIFESTS,
    DomainSpecificReviewAgent,
    parse_agent,
)
from bugflow.method.infrastructure.standards_file import (
    STANDARDS,
    StandardsError,
    Wanted,
    derive,
    parse_standards,
    without_header,
)

#: The file that declared the pace layers, which ADR 013 retires: the
#: server makes them from standards.toml. A deployment in force may
#: carry it, and is read with it; a new one is refused.
TOPOLOGY = "pace-layers.toml"
#: The file that said what each repository was reviewed for, which ADR
#: 008 retires: each gnome's setting on a repository says it.
DECLARATIONS = "declarations.toml"
#: The file that named each reviewer's profiles, which ADR 013 retires
#: as it does the pace layers' file.
PROFILES = "profiles.toml"
#: The profile every reviewer has, which standards.toml or a profiles
#: file in force may define, and which otherwise holds every policy of
#: the reviewer this server answers.
DEFAULT_PROFILE = "default"
#: What a profile's name may be.
_PROFILE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
#: The directory of words documents the binding copies in. Optional.
GLOSSARY = "glossary"
#: The names a glossary file may have.
GLOSSARY_SUFFIXES = (".md", ".txt", ".org")
#: The directory the editor's examples are under, which is the editor's
#: and no reviewer's.
EDITORS = "pr-comment-editor"
#: The file in a reviewer's directory that a periodic review naming its
#: gnome puts after the opening of its brief. Optional.
PERIODIC = "periodic.md"


@dataclass(frozen=True, kw_only=True)
class ParsedDeployment:
    """The parsed content of one deployment.

    ``policies`` and ``doctrine`` are keyed by agent id. An agent with
    no policy files has an empty mapping, and an agent with no doctrine
    files has no entry in ``doctrine``.
    """

    agents: Mapping[str, DomainSpecificReviewAgent]
    policies: Mapping[str, Mapping[str, PolicyText]]
    doctrine: Mapping[str, Doctrine]
    layers: Mapping[str, PaceLayer]
    #: By agent id: the text a judge's fingerprint hashes for that
    #: agent's policies. Equal to ``policy_source`` of the same files
    #: in a directory.
    policy_sources: Mapping[str, str]
    #: By agent id: the text that agent's corpus version hashes: the
    #: manifest, then the policy source, then each doctrine file.
    prose: Mapping[str, str]
    #: The text of each file under glossary/, by path, in path order.
    glossary: Mapping[str, str] = field(default_factory=dict)
    #: Each reviewer's profiles, by agent id then profile name: the
    #: policies a repository set to that profile is judged on. Every
    #: reviewer has ``default``.
    profiles: Mapping[str, Mapping[str, tuple[str, ...]]] = field(
        default_factory=dict
    )
    #: The binding's editor, or None for a binding without one.
    editor: Editor | None = None
    #: By agent id, for a reviewer that has one: the text of its
    #: ``periodic.md``.
    periodic: Mapping[str, str] = field(default_factory=dict)
    #: What the deployment's ``standards.toml`` asks the database to
    #: hold, or None for a deployment without one.
    wanted: Wanted | None = None


def _in_glossary(path: str) -> bool:
    """Whether the path is under the glossary directory."""
    return PurePosixPath(path).parts[0] == GLOSSARY


def _editors(path: str) -> bool:
    """Whether the path is the editor's: ``pr-comment-editor.md`` or
    anything under ``pr-comment-editor/``, which no reviewer may be
    named."""
    return path == EDITOR or PurePosixPath(path).parts[0] == EDITORS


def _is_example(path: str) -> bool:
    """Whether the path is where an example is kept."""
    parts = PurePosixPath(path).parts
    return len(parts) == 3 and "/".join(parts[:2]) == EXAMPLES


def _kind(path: str) -> tuple[str, str, str] | None:
    """Classify a path as (agent directory, kind, place), or None if the
    path is not one a server reads.

    The kinds are "manifest", "periodic", "policy" and "doctrine". The
    place is the
    directory that holds a policy's or a doctrine's directory: the
    agent's directory, or the ``references`` directory of one of its
    skills, which holds a copy. A manifest's place is the agent's
    directory. The files beside the reviewers belong to no agent and
    are handled apart, and so are the glossary files.
    """
    parts = PurePosixPath(path).parts
    if parts[0] == GLOSSARY:
        return None
    if len(parts) == 2 and parts[1] in MANIFESTS:
        return parts[0], "manifest", parts[0]
    if len(parts) == 2 and parts[1] == PERIODIC:
        return parts[0], "periodic", parts[0]
    if not parts[-1].endswith(".md"):
        return None
    if len(parts) == 6 and parts[1] == "skills" and parts[3] == "references":
        place = "/".join(parts[:4])
    elif len(parts) == 3:
        place = parts[0]
    else:
        return None
    if parts[-2] == "policies":
        return parts[0], "policy", place
    if parts[-2] == "doctrine":
        return parts[0], "doctrine", place
    return None


def parse_deployment(
    deployment: PolicyDeployment,
    checks: Collection[str] | None = None,
    subjects: Collection[str] | None = None,
) -> ParsedDeployment:
    """Parse every file of the deployment. ``checks`` names the checks
    this server has, and ``subjects`` the subjects it renders, if the
    caller knows them.

    Raises ``PolicyDeploymentError`` listing every problem found: a path
    the server does not read, a glossary file of another name, a
    manifest or policy or topology that does not parse, two agents with
    one id, two manifests in one directory, two policies with one id in
    one agent, policy or doctrine files in a directory that has no
    manifest, policy or doctrine files of one agent in two skills and
    none in its own directory, and a profile naming a policy its
    reviewer does not hold, a checked policy no manifest gives a check,
    or a policy whose subject this server does not render.

    A declarations file, which ADR 008 retires, is passed over: a
    deployment in force from before it may carry one, and is read
    without it. ``refuse_retired`` refuses one in a new deployment.
    """
    problems: list[str] = []
    by_directory: dict[str, DomainSpecificReviewAgent] = {}
    agents: dict[str, DomainSpecificReviewAgent] = {}
    manifests: dict[str, str] = {}
    layers: dict[str, PaceLayer] = {}
    glossary: dict[str, str] = {}
    editor_text: str | None = None
    examples: list[EditorExample] = []

    for one in deployment.files:
        if _editors(one.path):
            if one.path == EDITOR:
                editor_text = one.text
            elif _is_example(one.path):
                try:
                    examples.append(parse_example(one.path, one.text))
                except (ValueError, PolicyDeploymentError) as exc:
                    problems.append(str(exc))
            else:
                problems.append(f"{one.path}: not a file a server reads")
            continue
        if _in_glossary(one.path):
            if one.path.endswith(GLOSSARY_SUFFIXES):
                glossary[one.path] = one.text
            else:
                problems.append(
                    f"{one.path}: a glossary file ends in "
                    f"{', '.join(GLOSSARY_SUFFIXES)}"
                )
            continue
        if one.path in (TOPOLOGY, PROFILES, STANDARDS):
            # Parsed after the manifests: standards.toml makes the
            # other two from the policies each manifest lists.
            continue
        if one.path == DECLARATIONS:
            continue
        kind = _kind(one.path)
        if kind is None:
            problems.append(f"{one.path}: not a file a server reads")
        elif kind[1] == "manifest":
            try:
                agent = parse_agent(Path(one.path), one.text, checks)
            except ValueError as exc:
                problems.append(f"{kind[0]}/{exc}")
                continue
            if kind[0] in by_directory:
                problems.append(f"{one.path}: a second manifest in {kind[0]}/")
                continue
            if agent.agent_id in agents:
                problems.append(
                    f"{one.path}: a second agent with the id {agent.agent_id}"
                )
                continue
            agents[agent.agent_id] = agent
            by_directory[kind[0]] = agent
            manifests[agent.agent_id] = one.text

    editor = _editor(editor_text, tuple(examples), problems)
    topology, profiles_text, wanted = _made(deployment, agents, problems)
    if topology is not None:
        try:
            layers = parse_topology(Path(TOPOLOGY), topology)
        except ValueError as exc:
            problems.append(str(exc))

    policies: dict[str, dict[str, PolicyText]] = {
        agent_id: {} for agent_id in agents
    }
    policy_files: dict[str, list[tuple[str, str, str]]] = {}
    doctrine_parts: dict[str, list[str]] = {}
    periodic: dict[str, str] = {}
    originals = _originals(deployment, by_directory, problems)
    for one in deployment.files:
        kind = _kind(one.path)
        if kind is None or kind[1] == "manifest" or _editors(one.path):
            continue
        owner = by_directory.get(kind[0])
        if owner is None:
            problems.append(f"{one.path}: {kind[0]}/{MANIFEST} is missing")
            continue
        if kind[1] == "periodic":
            periodic[owner.agent_id] = one.text
            continue
        if kind[2] != originals.get(kind[0]):
            # A skill's copy of a file whose original is read.
            continue
        if kind[1] == "doctrine":
            doctrine_parts.setdefault(owner.agent_id, []).append(one.text)
            continue
        policy_files.setdefault(owner.agent_id, []).append(
            (one.path, kind[2], one.text)
        )

    doctrine = {
        agent_id: joined(parts) for agent_id, parts in doctrine_parts.items()
    }
    # Each policy's text as it is parsed and hashed: with instructions
    # written from the doctrine, for a policy that gives none.
    policy_texts: dict[str, list[str]] = {}
    for agent_id, files in policy_files.items():
        for path, place, raw in files:
            name = PurePosixPath(path).name
            try:
                text = with_instructions(name, raw, doctrine.get(agent_id))
                policy = parse_policy(name, text)
            except ValueError as exc:
                problems.append(f"{place}/policies/{exc}")
                continue
            policy_texts.setdefault(agent_id, []).append(text)
            if policy.policy_id in policies[agent_id]:
                problems.append(
                    f"{path}: a second policy with the id {policy.policy_id}"
                )
            else:
                policies[agent_id][policy.policy_id] = policy

    unanswerable = _unanswerable(agents, policies, subjects)
    profiles = _profiles(
        profiles_text,
        {
            agent_id: tuple(
                policy_id
                for policy_id in agent.policies
                if policy_id in policies[agent_id]
                or policy_id in {one.policy_id for one in agent.checks}
            )
            for agent_id, agent in agents.items()
        },
        unanswerable,
        problems,
        made=wanted is not None,
    )
    problems.extend(_unbriefed(layers, agents, doctrine_parts))
    if problems:
        raise PolicyDeploymentError("; ".join(problems))
    # deployment.files is in path order, so each agent's policy texts
    # and doctrine texts are already in filename order.
    policy_sources = {
        agent_id: source_of(policy_texts.get(agent_id, []))
        for agent_id in agents
    }
    return ParsedDeployment(
        agents=agents,
        policies=policies,
        policy_sources=policy_sources,
        prose={
            agent_id: manifests[agent_id]
            + policy_sources[agent_id]
            + "".join(doctrine_parts.get(agent_id, []))
            for agent_id in agents
        },
        doctrine=doctrine,
        layers=layers,
        glossary=glossary,
        profiles=profiles,
        editor=editor,
        periodic=periodic,
        wanted=wanted,
    )


def _made(
    deployment: PolicyDeployment,
    agents: Mapping[str, DomainSpecificReviewAgent],
    problems: list[str],
) -> tuple[str | None, str | None, Wanted | None]:
    """The text of the pace layers and of the profiles the deployment is
    read with, and what its ``standards.toml`` asks the database to
    hold. A deployment with ``standards.toml`` is read with what the
    file makes; one that carries either file as well carries what the
    file makes, or the difference is a problem. A deployment without
    it is read with the two files it carries."""
    topology = deployment.text_of(TOPOLOGY)
    profiles = deployment.text_of(PROFILES)
    source = deployment.text_of(STANDARDS)
    if source is None:
        return topology, profiles, None
    try:
        standards = parse_standards(source)
        if standards.tenant and standards.tenant != deployment.tenant:
            raise StandardsError(
                f"{STANDARDS}: tenant is {standards.tenant}, and the "
                f"deployment is sent for {deployment.tenant}"
            )
        derived = derive(
            standards,
            {agent_id: agent.policies for agent_id, agent in agents.items()},
        )
    except StandardsError as exc:
        problems.append(str(exc))
        return None, None, None
    for name, carried, made in (
        (TOPOLOGY, topology, derived.pace_layers),
        (PROFILES, profiles, derived.profiles),
    ):
        if carried is not None and without_header(carried) != without_header(
            made
        ):
            problems.append(
                f"{name} is not what {STANDARDS} makes; leave it out, and "
                "the server makes it"
            )
    return derived.pace_layers, derived.profiles, derived.wanted


def _unbriefed(
    layers: Mapping[str, PaceLayer],
    agents: Mapping[str, DomainSpecificReviewAgent],
    doctrine: Mapping[str, list[str]],
) -> list[str]:
    """A problem for each process that names a gnome the deployment
    holds no reviewer of, or one with no doctrine to write its brief
    from."""
    problems = []
    named = sorted(
        {
            (process.name, process.gnome)
            for layer in layers.values()
            for process in layer.processes
            if process.gnome is not None
        }
    )
    for name, gnome in named:
        if gnome not in agents:
            problems.append(
                f"{TOPOLOGY}: the process {name!r} names the gnome "
                f"{gnome}, which the deployment does not hold"
            )
        elif gnome not in doctrine:
            problems.append(
                f"{TOPOLOGY}: the process {name!r} names the gnome "
                f"{gnome}, which has no doctrine to write its brief from"
            )
    return problems


def _editor(
    text: str | None,
    examples: tuple[EditorExample, ...],
    problems: list[str],
) -> Editor | None:
    """The binding's editor, adding each problem found to ``problems``:
    an editor file that does not parse, or examples with no editor file
    to belong to. None for a binding without one."""
    if text is None:
        if examples:
            problems.append(f"{EXAMPLES}/: {EDITOR} is missing")
        return None
    try:
        return parse_editor(EDITOR, text, examples)
    except (ValueError, PolicyDeploymentError) as exc:
        problems.append(str(exc))
        return None


def _originals(
    deployment: PolicyDeployment,
    by_directory: Mapping[str, DomainSpecificReviewAgent],
    problems: list[str],
) -> dict[str, str]:
    """The place each agent's policies and doctrine are read from, by
    the agent's directory: the directory itself when it holds any, or
    else the ``references`` directory of its one skill. Each skill's
    copy is passed over.

    An agent with the files in two skills and none in its directory
    gets no place, and the problem is added to ``problems``: nothing
    says which copy is the original.
    """
    places: dict[str, set[str]] = {}
    for one in deployment.files:
        kind = _kind(one.path)
        if kind is None or kind[1] == "manifest" or _editors(one.path):
            continue
        if kind[0] not in by_directory:
            continue
        places.setdefault(kind[0], set()).add(kind[2])
    originals: dict[str, str] = {}
    for directory, found in places.items():
        if directory in found:
            originals[directory] = directory
        elif len(found) == 1:
            originals[directory] = next(iter(found))
        else:
            problems.append(
                f"{directory}/: the policies and the doctrine are in "
                f"{' and '.join(place + '/' for place in sorted(found))}, "
                f"and {directory}/ has no policies/ or doctrine/ of its own"
            )
    return originals


def _unanswerable(
    agents: Mapping[str, DomainSpecificReviewAgent],
    policies: Mapping[str, Mapping[str, PolicyText]],
    subjects: Collection[str] | None,
) -> dict[str, str]:
    """The policies this server holds and cannot answer, each with why:
    a checked policy that no manifest gives a check, and a judged
    policy whose subject is not among ``subjects``, when they are
    known. A gnome may hold such a policy for another consumer; a
    profile naming one is refused, and a default profile leaves it out.
    """
    checked = {
        one.policy_id for agent in agents.values() for one in agent.checks
    }
    reasons: dict[str, str] = {}
    for of_agent in policies.values():
        for policy_id, policy in of_agent.items():
            if policy_id in checked:
                continue
            if policy.checked:
                reasons[policy_id] = (
                    f"{policy_id} is answered by a check, and no manifest "
                    "gives it one this server has"
                )
            elif subjects is not None and policy.evidence not in subjects:
                reasons[policy_id] = (
                    f"{policy_id} reads {policy.evidence}, which this "
                    "server does not render"
                )
    return reasons


def _profiles(
    text: str | None,
    held: Mapping[str, tuple[str, ...]],
    unanswerable: Mapping[str, str],
    problems: list[str],
    made: bool = False,
) -> dict[str, dict[str, tuple[str, ...]]]:
    """Parse the profiles file, adding each problem found to
    ``problems``, and give every reviewer its ``default``.

    The file has one table for each profile, under the reviewer's id::

        [profile.prose.default]
        policies = ["P-01", "P-02"]

    ``held`` gives each reviewer's policies, by agent id: those its
    manifest lists that the deployment holds, by a file or a check. A
    profile may name only policies its own reviewer holds, and none this
    server cannot answer. A reviewer whose ``default`` the file does not
    define has one holding every policy of it that this server answers,
    so a binding with no profiles file has one profile for each
    reviewer. A file ``made`` from ``standards.toml`` lists every policy
    a gnome holds, and the profiles it names leave out those this server
    cannot answer, as a default does.
    """
    found: dict[str, dict[str, tuple[str, ...]]] = {
        agent_id: {} for agent_id in held
    }
    document: dict[str, object] = {}
    if text is not None:
        try:
            document = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            problems.append(f"{PROFILES}: {exc}")
    other = sorted(set(document) - {"profile"})
    if other:
        problems.append(
            f"{PROFILES}: {', '.join(other)} is not a table this file "
            "has; it has profile"
        )
    by_agent = document.get("profile", {})
    if not isinstance(by_agent, dict):
        problems.append(f"{PROFILES}: profile must be a table")
        by_agent = {}
    for agent_id, named in sorted(by_agent.items()):
        if agent_id not in held:
            problems.append(
                f"{PROFILES}: {agent_id} is not a reviewer this "
                "deployment holds"
            )
            continue
        if not isinstance(named, dict):
            problems.append(f"{PROFILES}: profile.{agent_id} must be a table")
            continue
        for name, table in sorted(named.items()):
            where = f"{PROFILES}: profile.{agent_id}.{name}"
            if not _PROFILE_NAME.match(name):
                problems.append(
                    f"{where}: a profile's name is lower case letters, "
                    "digits and hyphens"
                )
                continue
            if not isinstance(table, dict):
                problems.append(f"{where} must be a table")
                continue
            unknown = sorted(set(table) - {"policies"})
            if unknown:
                problems.append(
                    f"{where}: {', '.join(unknown)} is not policies"
                )
            value = table.get("policies", [])
            if not isinstance(value, list) or not all(
                isinstance(item, str) for item in value
            ):
                problems.append(f"{where}: policies must be a list of names")
                continue
            missing = sorted(set(value) - set(held[agent_id]))
            if missing:
                problems.append(
                    f"{where}: {', '.join(missing)} is not a policy of "
                    f"{agent_id}"
                )
            if made:
                # Written from standards.toml, which lists every policy
                # a gnome holds, some of them for another consumer.
                value = [one for one in value if one not in unanswerable]
            for one in value:
                if one in unanswerable:
                    problems.append(f"{where}: {unanswerable[one]}")
            found[agent_id][name] = tuple(dict.fromkeys(value))
    for agent_id, policy_ids in held.items():
        found[agent_id].setdefault(
            DEFAULT_PROFILE,
            tuple(p for p in policy_ids if p not in unanswerable),
        )
    return found


def refuse_retired(deployment: PolicyDeployment) -> None:
    """Refuse a new deployment that carries a file ADR 008 or ADR 013
    retires: ``declarations.toml``, ``profiles.toml`` or
    ``pace-layers.toml``. The server makes the last two from
    ``standards.toml``. A deployment in force that carries one is still
    read."""
    if deployment.text_of(DECLARATIONS) is not None:
        raise PolicyDeploymentError(
            f"{DECLARATIONS} is retired by ADR 008: an operator sets each "
            f"gnome on each repository, or {STANDARDS} records it"
        )
    carried = [
        name
        for name in (PROFILES, TOPOLOGY)
        if deployment.text_of(name) is not None
    ]
    if carried:
        one = len(carried) == 1
        it, are = ("it", "is") if one else ("them", "are")
        raise PolicyDeploymentError(
            f"{' and '.join(carried)} {are} retired by ADR 013: record "
            f"in {STANDARDS} the policies each repository leaves out and the "
            f"periodic reviews it runs, and the server makes {it}; leave "
            f"{it} out of the binding"
        )


class ParsedPolicyDeploymentCheck:
    """Implements ``PolicyDeploymentCheckService`` by parsing every file
    of the deployment with ``parse_deployment``. ``checks`` names the
    checks this server has, and ``subjects`` the subjects it renders,
    if the application knows them."""

    def __init__(
        self,
        checks: Collection[str] | None = None,
        subjects: Collection[str] | None = None,
    ) -> None:
        self._checks = checks
        self._subjects = subjects

    def check(self, deployment: PolicyDeployment) -> None:
        refuse_retired(deployment)
        parse_deployment(deployment, self._checks, self._subjects)
