"""Read a gnome's cases from their files.

A case file is a header, a line of three dashes, and the evidence in
its subject's form (``docs/policy-package.md``, "A case"):

    title: Retry the judge on a timeout
    expect: GIT-4
    grade: fail
    why: The body names a second change with a reason of its own.
    commit: Retry the judge on a timeout
    |
    | The proxy drops a request now and then.
    file: src/judge.py +12 -3
    ---
    The description.
    === patch src/judge.py
    @@ -1,3 +1,12 @@
    ...

A ``commit`` line is a commit's summary, and the lines after it that
open with ``|`` are the rest of its message. A ``file`` line is a
changed file's path and line counts, and an ``=== patch`` block in the
body is that file's patch. A case of a document carries ``path`` in
its header, and its body is the document, which this reads as a file
the pull request adds whole.
"""

import hashlib
from pathlib import Path

from bugflow.review.domain.models.case import Case, Expectation
from bugflow.review.domain.models.submission import (
    Submission,
    SubmissionCommit,
    SubmissionFile,
)

_SEPARATOR = "\n---\n"
_PATCH = "=== patch "
# Header lines that are one value each.
_SINGLE = ("title", "expect", "grade", "why", "path")


def _sha(text: str) -> str:
    """A stand-in for a commit's id, the same for the same message."""
    return hashlib.sha1(text.encode()).hexdigest()


def _file(name: str, value: str) -> tuple[str, int, int]:
    """A ``file`` line's path and counts."""
    parts = value.rsplit(maxsplit=2)
    if (
        len(parts) != 3
        or not parts[1].startswith("+")
        or not parts[2].startswith("-")
    ):
        raise ValueError(
            f"{name}: file line {value!r} is not a path, +added and -removed"
        )
    try:
        return parts[0], int(parts[1][1:]), int(parts[2][1:])
    except ValueError:
        raise ValueError(
            f"{name}: file line {value!r} has a count that is not a number"
        ) from None


def _patches(name: str, body: str) -> tuple[str, dict[str, str]]:
    """The description, and each patch block by its path."""
    description, *blocks = body.split(f"\n{_PATCH}")
    if description.startswith(_PATCH):
        blocks.insert(0, description[len(_PATCH) :])
        description = ""
    patches: dict[str, str] = {}
    for block in blocks:
        path, _, patch = block.partition("\n")
        path = path.strip()
        if path in patches:
            raise ValueError(f"{name}: two patches of {path}")
        patches[path] = patch.rstrip("\n")
    return description.strip("\n"), patches


def _whole(text: str) -> str:
    """A patch that adds the text as a new file."""
    lines = text.split("\n")
    return f"@@ -0,0 +1,{len(lines)} @@\n" + "\n".join(
        f"+{line}" for line in lines
    )


def parse_case(policy_id: str, name: str, text: str) -> Case:
    """The case a file's text holds. ``name`` is the file's name, and
    ``policy_id`` the policy whose directory holds it.

    Raises ``ValueError``, opening with the name, for text that is not a
    case.
    """
    header, separator, body = text.partition(_SEPARATOR)
    if not separator:
        raise ValueError(f"{name}: no --- line after the header")
    fields: dict[str, str] = {}
    commits: list[list[str]] = []
    files: list[tuple[str, int, int]] = []
    for line in header.split("\n"):
        if line == "|" or line.startswith("| "):
            if not commits:
                raise ValueError(f"{name}: a | line before any commit line")
            commits[-1].append(line[2:])
            continue
        key, colon, value = line.partition(":")
        if not colon:
            raise ValueError(f"{name}: header line {line!r} is not key: value")
        value = value.strip()
        if key == "commit":
            commits.append([value])
        elif key == "file":
            files.append(_file(name, value))
        elif key in _SINGLE:
            if key in fields:
                raise ValueError(f"{name}: two {key} lines")
            fields[key] = value
        else:
            raise ValueError(f"{name}: no case header line is named {key}")
    if "title" not in fields:
        raise ValueError(f"{name}: no title line")
    if "expect" not in fields:
        raise ValueError(f"{name}: no expect line")
    body = body.strip("\n")
    changed: tuple[SubmissionFile, ...]
    if "path" in fields:
        title, description = fields["title"], ""
        changed = (
            SubmissionFile(
                path=fields["path"],
                additions=len(body.split("\n")),
                deletions=0,
                patch=_whole(body),
            ),
        )
    else:
        title = fields["title"]
        description, patches = _patches(name, body)
        unknown = sorted(set(patches) - {path for path, _, _ in files})
        if unknown:
            raise ValueError(
                f"{name}: a patch of {', '.join(unknown)}, which no file "
                "line names"
            )
        changed = tuple(
            SubmissionFile(
                path=path,
                additions=added,
                deletions=removed,
                patch=patches.get(path),
            )
            for path, added, removed in files
        )
    try:
        expect = Expectation.parse(fields["expect"])
    except ValueError as exc:
        raise ValueError(f"{name}: {exc}") from None
    messages = ["\n".join(lines) for lines in commits]
    return Case(
        policy_id=policy_id,
        name=name.removesuffix(".md"),
        expect=expect,
        grade=fields.get("grade") or None,
        why=fields.get("why", ""),
        submission=Submission(
            title=title,
            body=description,
            commits=tuple(
                SubmissionCommit(sha=_sha(m), message=m) for m in messages
            ),
            files=changed,
        ),
    )


def load_cases(directory: Path) -> dict[str, tuple[Case, ...]]:
    """Every case under ``directory``, by the policy id of the directory
    that holds it, in filename order. A directory that is not there
    holds none. A file whose name opens with neither ``clean-`` nor
    ``seeded-``, such as a README, is not a case."""
    cases: dict[str, tuple[Case, ...]] = {}
    for held in sorted(p for p in directory.glob("*") if p.is_dir()):
        cases[held.name] = tuple(
            parse_case(held.name, path.name, path.read_text())
            for path in sorted(held.glob("*.md"))
            if path.name.startswith(("clean-", "seeded-"))
        )
    return cases
