"""The text of a doctrine, as a judge reads it and a finding quotes it.

A clause is a paragraph that opens with its id in bold, and its name
when it has one, as ``**RULE-3. Narrating yourself.** Pull request
descriptions ...`` or ``**RULE-2.** State the thing.``, and runs to the
next blank line. A clause of several paragraphs states itself in the
first; the rest are its examples, which a reader of a finding does not
need.

A clause may carry notes for the judge: a paragraph after it, before
the next clause, each of whose lines opens with ``Grade:``, ``Not
judged:``, ``Complies:`` or ``Breaks:``. A line that opens with none of
them continues the note above it::

    **VOICE-21. Em dashes.** Use a colon, a comma or a full stop.

    Grade: warn.
    Not judged: an em dash inside a quotation or a code span.

``Grade`` is ``warn`` or ``fail``, the grade a violation of the clause
carries. The other notes are given to the judge as they are written.
"""

import hashlib
import re
from dataclasses import dataclass

_CLAUSE = r"^\*\*{clause}\.(?:\*\*)? .*?(?=\n\n|\n?\Z)"
#: What a line of a clause's notes may open with, in the order the
#: judge is given them.
NOTE_KINDS = ("Not judged", "Complies", "Breaks")
#: The grades a clause's ``Grade`` note may give.
CLAUSE_GRADES = ("warn", "fail")
_NOTE = re.compile(r"^(Grade|Not judged|Complies|Breaks): ?(.*)$")
# A paragraph that opens another clause or a heading ends a clause's
# paragraphs.
_NEXT = re.compile(r"^(\*\*[^*\s]+\.|#)")


@dataclass(frozen=True, kw_only=True)
class ClauseNotes:
    """What a clause's notes tell the judge."""

    #: One of ``CLAUSE_GRADES``, or None for a clause with no grade.
    grade: str | None
    #: Each note but the grade, as its kind and its text, in the order
    #: written.
    notes: tuple[tuple[str, str], ...]


def _notes(paragraph: str) -> list[tuple[str, str]] | None:
    """The notes a paragraph holds, or None if it is not notes."""
    notes: list[tuple[str, str]] = []
    for line in paragraph.split("\n"):
        found = _NOTE.match(line)
        if found:
            notes.append((found.group(1), found.group(2).strip()))
        elif notes:
            kind, text = notes[-1]
            notes[-1] = (kind, f"{text} {line.strip()}".strip())
        else:
            return None
    return notes


@dataclass(frozen=True, kw_only=True)
class Doctrine:
    text: str

    @property
    def version(self) -> str:
        """The first 12 hexadecimal characters of a hash of the text."""
        return hashlib.sha256(self.text.encode()).hexdigest()[:12]

    def clause(self, clause_id: str) -> str | None:
        """The clause's paragraph as it is written, or None if the text
        has no clause of that id.

        A finding cites a clause id, which means nothing to the person
        reading it. The words are the point: they say what the rule is
        and they are the doctrine's, not a judge's paraphrase of them.
        """
        found = re.search(
            _CLAUSE.format(clause=re.escape(clause_id)),
            self.text,
            re.MULTILINE | re.DOTALL,
        )
        return found.group(0) if found else None

    def notes(self, clause_id: str) -> ClauseNotes | None:
        """The clause's notes for the judge, or None if the text has no
        clause of that id. A clause with no notes has no grade and no
        note.

        Raises ``ValueError`` for a clause with two grades, or with a
        grade that is not one of ``CLAUSE_GRADES``.
        """
        found = re.search(
            _CLAUSE.format(clause=re.escape(clause_id)),
            self.text,
            re.MULTILINE | re.DOTALL,
        )
        if found is None:
            return None
        grades: list[str] = []
        notes: list[tuple[str, str]] = []
        for paragraph in re.split(r"\n\s*\n", self.text[found.end() :]):
            paragraph = paragraph.strip("\n")
            if not paragraph:
                continue
            if _NEXT.match(paragraph):
                break
            for kind, text in _notes(paragraph) or []:
                if kind == "Grade":
                    grades.append(text.rstrip("."))
                else:
                    notes.append((kind, text))
        if len(grades) > 1:
            raise ValueError(f"{clause_id} has {len(grades)} Grade lines")
        if grades and grades[0] not in CLAUSE_GRADES:
            raise ValueError(
                f"{clause_id}: Grade is {grades[0]!r}, not "
                f"{' or '.join(CLAUSE_GRADES)}"
            )
        return ClauseNotes(
            grade=grades[0] if grades else None, notes=tuple(notes)
        )
