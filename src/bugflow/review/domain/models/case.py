"""A case: an example stored with the answer a correct judge gives it.

A gnome keeps its cases under ``cases/<policy id>/``. A clean case has
nothing wrong, and a correct judge reports nothing. A seeded case has
one fault written in, and a correct judge reports the clause it
expects. ``docs/policy-package.md`` specifies the file.

This module says what a case expects and whether a judge's findings
met it. Reading the file is the infrastructure's.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from bugflow.review.domain.models.finding import Finding
from bugflow.review.domain.models.submission import Submission

#: How bad a grade is, so that two can be compared.
_RANK = {"info": 0, "warn": 1, "fail": 2}


@dataclass(frozen=True)
class Expectation:
    """The clauses a correct judge reports.

    ``A, B`` expects both, and ``A | B`` accepts either. An empty
    expectation is a clean case's: the judge reports nothing.
    """

    clauses: tuple[str, ...]
    #: True when every clause is expected; False when one of them is.
    every: bool = True

    @classmethod
    def parse(cls, text: str) -> "Expectation":
        """Raises ``ValueError`` for text that mixes ``,`` and ``|``."""
        if "," in text and "|" in text:
            raise ValueError(
                f"expect {text!r} mixes ',' and '|'; a case expects "
                "every clause it names or one of them"
            )
        separator = "|" if "|" in text else ","
        clauses = tuple(c.strip() for c in text.split(separator) if c.strip())
        return cls(clauses=clauses, every=separator == ",")

    @property
    def clean(self) -> bool:
        return not self.clauses

    def met_by(self, reported: Iterable[str]) -> bool:
        """Whether the clauses reported include what is expected. A
        clean case is met only when nothing is reported."""
        held = set(reported)
        if self.clean:
            return not held
        if self.every:
            return all(clause in held for clause in self.clauses)
        return any(clause in held for clause in self.clauses)


@dataclass(frozen=True)
class Case:
    """One case of one policy, with its evidence as a submission."""

    policy_id: str
    #: The file's name without ``.md``, such as ``seeded-01-marketing``.
    name: str
    expect: Expectation
    #: The grade a correct judge gives, in a seeded case of a graded
    #: policy; None where the case names none.
    grade: str | None
    #: Why the case is labelled as it is. The judge is not shown it.
    why: str
    submission: Submission

    @property
    def clean(self) -> bool:
        return self.expect.clean


@dataclass(frozen=True)
class CaseAnswer:
    """What a judge said of one case, in one run, and whether it was
    right."""

    case: Case
    #: The clauses the judge reported, sorted, each once.
    reported: tuple[str, ...]
    #: Whether the clauses reported meet the expectation.
    met: bool
    #: In a seeded case, the clauses reported beyond those expected.
    extra: tuple[str, ...] = ()
    #: Whether the grade was right; None when there was none to check.
    grade_right: bool | None = None

    @property
    def right(self) -> bool:
        """Right in every respect a calibration counts."""
        return self.met and not self.extra and self.grade_right is not False


def answer(
    case: Case, findings: Iterable[Finding], ceiling: str = "fail"
) -> CaseAnswer:
    """Compare a judge's findings on a case with what the case expects.

    The grade is checked only when the case names one and its clauses
    were met, against the worst grade among the findings that cite an
    expected clause. A policy whose ``ceiling`` is ``warn`` cannot fail,
    so a case that expects ``fail`` of it is right with ``warn``.
    """
    findings = tuple(findings)
    reported = tuple(sorted({f.clause for f in findings}))
    met = case.expect.met_by(reported)
    if case.clean:
        return CaseAnswer(case=case, reported=reported, met=met)
    extra = tuple(c for c in reported if c not in case.expect.clauses)
    grade_right = None
    if case.grade is not None and met:
        expected = min(case.grade, ceiling, key=lambda g: _RANK.get(g, 2))
        graded = [
            f.severity for f in findings if f.clause in case.expect.clauses
        ]
        worst = max(graded, key=lambda g: _RANK[g])
        grade_right = worst == expected
    return CaseAnswer(
        case=case,
        reported=reported,
        met=met,
        extra=extra,
        grade_right=grade_right,
    )
