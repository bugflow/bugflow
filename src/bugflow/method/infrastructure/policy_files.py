"""Read judged policies from their files, one file per policy.

A file is a header, a line of three dashes, the instructions, a line
``=== calibration``, and what calibration has shown::

    policy_id: P-01
    subject: pull request
    summary: The pull request does one thing a reviewer can state
    model_class: medium
    evidence: scope
    quotable_name: title, description, commit messages or file paths
    graded: yes
    quotes_code: no
    clause: RULE-4 the pull request does one thing
    ---
    What the model is told, up to the calibration line.
    === calibration
    What measuring it has shown.

``model_class``, ``quotable_name``, ``graded`` and ``quotes_code`` may
be left out, and each then takes the value ``HEADER_DEFAULTS`` gives
for the policy's evidence. A clause line is its id, then the
doctrine's name for it. ``evidence``
names a subject, ``pull-request/description`` or ``document/file``, or a
pull request's part alone, as above. ``implemented: check`` marks a
policy that code answers and no model: its instructions are for a
person. ``docs/policy-package.md`` specifies the file. The body's
lines are wrapped so that a policy can be read and its changes diffed;
a line that does not open a list item continues the line above it, the
way Markdown joins them, so what the model is given is the paragraph
rather than the wrapping.

A file may give no instructions: the line of three dashes is followed
by the calibration line, or by blank lines and then the calibration
line. Its instructions are then written from the clauses it lists and
their notes in the doctrine (``write_instructions``), and
``with_instructions`` gives the text with them written in, which is
what is parsed and hashed.

Nothing here knows what a prompt is for.
"""

from collections.abc import Iterable
from pathlib import Path

from bugflow.method.domain.models.doctrine import Doctrine
from bugflow.method.domain.models.policy_text import (
    CEILINGS,
    DEFAULTED_FIELDS,
    IMPLEMENTATIONS,
    PolicyText,
    header_defaults,
    subject_of,
)
from bugflow.method.domain.models.written_instructions import (
    write_instructions,
)

# Header lines that are one value each, in the order a header names
# them. Each must be given, but for those in DEFAULTED_FIELDS.
_REQUIRED = (
    "policy_id",
    "subject",
    "summary",
    "model_class",
    "evidence",
    "quotable_name",
    "graded",
    "quotes_code",
)
# Header lines a policy may give, one value each.
_OPTIONAL = ("ceiling", "implemented")
_CALIBRATION = "\n=== calibration\n"


def unwrap(text: str) -> str:
    """The body's paragraphs, joined back from the lines they are
    wrapped to.

    A blank line separates paragraphs and a line opening with ``- ``
    opens a list item; anything else continues what came before it.
    """
    lines: list[str] = []
    for line in text.split("\n"):
        if not line:
            lines.append("")
        elif lines and lines[-1] and not line.startswith("- "):
            lines[-1] = f"{lines[-1]} {line}"
        else:
            lines.append(line)
    return "\n".join(lines)


def _ceiling(name: str, value: str) -> str:
    if value not in CEILINGS:
        raise ValueError(
            f"{name}: ceiling is {value!r}, not {' or '.join(CEILINGS)}"
        )
    return value


def _evidence(name: str, value: str) -> str:
    try:
        return subject_of(value)
    except ValueError as exc:
        raise ValueError(f"{name}: {exc}") from None


def _implemented(name: str, value: str) -> str:
    if value not in IMPLEMENTATIONS:
        raise ValueError(
            f"{name}: implemented is {value!r}, not "
            f"{' or '.join(IMPLEMENTATIONS)}"
        )
    return value


def _flag(name: str, field: str, value: str) -> bool:
    if value not in ("yes", "no"):
        raise ValueError(f"{name}: {field} is {value!r}, not yes or no")
    return value == "yes"


def _header(name: str, text: str) -> tuple[dict[str, str], dict[str, str]]:
    fields: dict[str, str] = {}
    clauses: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise ValueError(f"{name}: header line {line!r} is not key: value")
        key, value = line.split(":", 1)
        value = value.strip()
        if key == "clause":
            clause, _, clause_name = value.partition(" ")
            if not clause_name:
                raise ValueError(
                    f"{name}: clause line {value!r} is not an id and a name"
                )
            clauses[clause] = clause_name
        elif key in _REQUIRED or key in _OPTIONAL:
            if key in fields:
                raise ValueError(f"{name}: two {key} lines")
            fields[key] = value
        else:
            raise ValueError(f"{name}: {key!r} is not a policy field")
    return fields, clauses


def load_policy(path: Path, doctrine: Doctrine | None = None) -> PolicyText:
    """The policy a file holds, its instructions written from the
    doctrine's clauses if it gives none."""
    return parse_policy(
        path.name, with_instructions(path.name, path.read_text(), doctrine)
    )


def gives_instructions(text: str) -> bool:
    """Whether a policy's text gives instructions of its own. A text
    that is not a policy is taken to, so that parsing it says why."""
    _, separator, rest = text.partition("\n---\n")
    if not separator:
        return True
    body, found, _ = ("\n" + rest).partition(_CALIBRATION)
    return not found or bool(body.strip())


def with_instructions(name: str, text: str, doctrine: Doctrine | None) -> str:
    """The policy's text with its instructions written in, if it gives
    none, from the clauses it lists and their notes in the doctrine.
    A text that gives instructions is returned as it is.

    Raises ``ValueError``, opening with the name, for a text that gives
    none when there is no doctrine, or whose clauses the doctrine
    cannot write instructions from.
    """
    if gives_instructions(text):
        return text
    if doctrine is None:
        raise ValueError(
            f"{name}: gives no instructions, and there is no doctrine to "
            "write them from"
        )
    header, _, rest = text.partition("\n---\n")
    calibration = ("\n" + rest).partition(_CALIBRATION)[2]
    policy = parse_policy(name, f"{header}\n---\n{_CALIBRATION}")
    try:
        instructions = write_instructions(policy, doctrine)
    except ValueError as exc:
        raise ValueError(f"{name}: {exc}") from None
    return f"{header}\n---\n{instructions}{_CALIBRATION}{calibration}"


def parse_policy(name: str, text: str) -> PolicyText:
    """The policy a file's text holds, where ``name`` is the file's
    name. The text need not be on disk: a deployment holds it in the
    database.

    Raises ``ValueError``, opening with the name, for text that is not
    a policy.
    """
    header, separator, rest = text.partition("\n---\n")
    if not separator:
        raise ValueError(f"{name}: no --- line after the header")
    fields, clauses = _header(name, header)
    missing = [
        key
        for key in _REQUIRED
        if key not in fields and key not in DEFAULTED_FIELDS
    ]
    if missing:
        raise ValueError(f"{name}: no {', '.join(missing)} line")
    if not clauses:
        raise ValueError(f"{name}: no clause line")
    instructions, found, calibration = rest.partition(_CALIBRATION)
    if not found:
        raise ValueError(f"{name}: no === calibration line")
    if not name.startswith(fields["policy_id"]):
        raise ValueError(
            f"{name}: names {fields['policy_id']}, which its filename "
            "does not open with"
        )
    evidence = _evidence(name, fields["evidence"])
    implemented = _implemented(name, fields.get("implemented", "judge"))
    fields = header_defaults(evidence, implemented) | fields
    return PolicyText(
        policy_id=fields["policy_id"],
        subject=fields["subject"],
        summary=fields["summary"],
        model_class=fields["model_class"],
        evidence=evidence,
        quotable_name=fields["quotable_name"],
        graded=_flag(name, "graded", fields["graded"]),
        quotes_code=_flag(name, "quotes_code", fields["quotes_code"]),
        ceiling=_ceiling(name, fields.get("ceiling", "fail")),
        implemented=implemented,
        clauses=clauses,
        instructions=unwrap(instructions.strip("\n")),
        calibration=unwrap(calibration.strip("\n")),
    )


def load_policies(
    directory: Path, doctrine: Doctrine | None = None
) -> dict[str, PolicyText]:
    """Every policy in the directory, by id, in filename order. A policy
    that gives no instructions has them written from the doctrine.

    A directory holding no policy, or one that is not there, gives
    none: a server with no policy judges nothing.

    Raises ``ValueError`` if two files claim one policy id.
    """
    policies: dict[str, PolicyText] = {}
    for path in sorted(directory.glob("*.md")):
        policy = load_policy(path, doctrine)
        if policy.policy_id in policies:
            raise ValueError(f"{path.name}: {policy.policy_id} twice")
        policies[policy.policy_id] = policy
    return policies


def policy_source(directory: Path, doctrine: Doctrine | None = None) -> str:
    """What the model is asked, from every policy file in the directory,
    for a judge's fingerprint. A policy that gives no instructions is
    hashed with those the doctrine writes for it, so a change to a
    clause's notes changes the fingerprint.

    Everything below a file's calibration line is dropped, because it
    is dropped before the prompt is built too. Hashing it would make
    writing a measurement down change the fingerprint the measurement
    was taken under.
    """
    return source_of(
        with_instructions(path.name, path.read_text(), doctrine)
        for path in sorted(directory.glob("*.md"))
    )


def source_of(texts: Iterable[str]) -> str:
    """The same as ``policy_source``, for policy texts that are not
    files: each text up to its calibration line, with the defaults its
    header leaves out written in, joined in the order given. The caller
    passes them in filename order."""
    return "".join(
        with_defaults(text.partition(_CALIBRATION)[0]) for text in texts
    )


def with_defaults(text: str) -> str:
    """A policy's text with a line for each of ``DEFAULTED_FIELDS`` its
    header leaves out, so that what the fingerprint hashes is the values
    in force and not which of them the header names.

    Each line is written ``key: value`` after the line of the field
    before it in a header's order. A header in that order which leaves
    out a line naming the default therefore gives the text it had with
    the line, and the same fingerprint. A text naming every field, or
    one that is not a policy, is returned as it is, so a policy written
    before the defaults keeps its fingerprint.
    """
    header, separator, rest = text.partition("\n---\n")
    if not separator:
        return text
    lines = header.split("\n")
    keys = [line.split(":", 1)[0] for line in lines]
    if all(key in keys for key in DEFAULTED_FIELDS):
        return text
    named = {
        key: line.split(":", 1)[1].strip()
        for key, line in zip(keys, lines, strict=True)
        if ":" in line
    }
    try:
        defaults = header_defaults(
            subject_of(named.get("evidence", "")),
            named.get("implemented", "judge"),
        )
    except ValueError:
        return text
    for field in DEFAULTED_FIELDS:
        if field in keys:
            continue
        earlier = _REQUIRED[: _REQUIRED.index(field)]
        at = max(
            (i + 1 for i, key in enumerate(keys) if key in earlier),
            default=0,
        )
        lines.insert(at, f"{field}: {defaults[field]}")
        keys.insert(at, field)
    return "\n".join(lines) + separator + rest
