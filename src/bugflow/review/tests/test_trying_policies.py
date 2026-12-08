"""Tests of ``TryPoliciesUseCase``: each case of a policy is put to the
judge once for each run, and each answer is compared with what the case
expects. A checked policy is run through its check once."""

from collections.abc import Mapping

import pytest

from bugflow.review.domain.models.case import (
    Case,
    Expectation,
    answer,
)
from bugflow.review.domain.models.doctrine import DoctrineText
from bugflow.review.domain.models.finding import Finding, Severity
from bugflow.review.domain.models.judge_assessment import JudgeAssessment
from bugflow.review.domain.models.submission import Submission
from bugflow.review.dtos.try_policies import TriedPolicy, TryPoliciesRequest
from bugflow.review.usecases.try_policies import TryPoliciesUseCase

DOCTRINE = DoctrineText(text="**VOICE-6. Marketing register.** No praise.\n")


def case(
    name: str, expect: str = "", grade: str | None = None, title: str = ""
) -> Case:
    return Case(
        policy_id="ED-01",
        name=name,
        expect=Expectation.parse(expect),
        grade=grade,
        why="",
        submission=Submission(
            title=title or name, body="", commits=(), files=()
        ),
    )


def finding(clause: str, severity: Severity = "fail") -> Finding:
    return Finding(
        policy_id="ED-01",
        severity=severity,
        clause=clause,
        subject="pull request",
        message="",
    )


class Judge:
    """A model that reports, for each title, the findings it is given,
    and a different set on each run when ``second`` names one."""

    def __init__(
        self,
        found: Mapping[str, tuple[Finding, ...]],
        second: Mapping[str, tuple[Finding, ...]] | None = None,
    ) -> None:
        self.found = found
        self.second = second or {}
        self.asked: list[str] = []

    @property
    def model_id(self) -> str:
        return "a-model"

    @property
    def policies(self) -> tuple[str, ...]:
        return ("ED-01",)

    @property
    def fingerprint(self) -> str:
        return "f"

    def assess(
        self, submission: Submission, doctrine: DoctrineText, policy_id: str
    ) -> JudgeAssessment:
        title = submission.title
        again = self.asked.count(title) > 0 and title in self.second
        self.asked.append(title)
        found = self.second[title] if again else self.found.get(title, ())
        return JudgeAssessment(findings=found, model="a-model")


# Whether one answer is right


def test_a_clean_case_with_nothing_reported_is_right() -> None:
    assert answer(case("clean-01"), ()).right


def test_a_clean_case_with_a_finding_is_wrong() -> None:
    one = answer(case("clean-01"), (finding("VOICE-6"),))
    assert not one.met
    assert one.reported == ("VOICE-6",)


def test_a_seeded_case_reporting_its_clause_at_its_grade_is_right() -> None:
    assert answer(
        case("seeded-01", "VOICE-6", "fail"), (finding("VOICE-6"),)
    ).right


def test_a_seeded_case_missed_is_wrong_and_has_no_grade_to_check() -> None:
    one = answer(case("seeded-01", "VOICE-6", "fail"), ())
    assert not one.met
    assert one.grade_right is None


def test_a_wrong_grade_is_counted_apart_from_the_clause() -> None:
    one = answer(
        case("seeded-01", "VOICE-6", "fail"), (finding("VOICE-6", "warn"),)
    )
    assert one.met
    assert one.grade_right is False
    assert not one.right


def test_a_clause_beyond_those_expected_is_extra() -> None:
    one = answer(
        case("seeded-01", "VOICE-6"), (finding("VOICE-6"), finding("VOICE-2"))
    )
    assert one.met
    assert one.extra == ("VOICE-2",)
    assert not one.right


def test_a_policy_capped_at_warn_is_right_to_warn_on_a_fail_case() -> None:
    one = answer(
        case("seeded-01", "VOICE-6", "fail"),
        (finding("VOICE-6", "warn"),),
        ceiling="warn",
    )
    assert one.right


# The runs


@pytest.mark.model(
    "Calibration",
    "bugflow try puts each case of a policy to its judge once for each "
    "run, and says which it answered wrongly.",
)
def test_each_case_is_put_to_the_model_once_for_each_run() -> None:
    judge = Judge(
        {"seeded-01": (finding("VOICE-6"),)},
        second={"seeded-01": ()},
    )
    response = TryPoliciesUseCase(judge).execute(
        TryPoliciesRequest(
            policies=(
                TriedPolicy(
                    policy_id="ED-01",
                    cases=(case("clean-01"), case("seeded-01", "VOICE-6")),
                ),
            ),
            doctrine=DOCTRINE,
            runs=2,
        )
    )
    (trial,) = response.trials
    assert trial.answered_by == "a-model"
    assert judge.asked == ["clean-01", "seeded-01", "clean-01", "seeded-01"]
    first, second = trial.runs
    assert [a.right for a in first] == [True, True]
    assert [a.right for a in second] == [True, False]


@pytest.mark.model(
    "Calibration",
    "A policy a check answers is tried through its check, once, with no "
    "model.",
)
def test_a_checked_policy_is_run_through_its_check_once() -> None:
    judge = Judge({})
    response = TryPoliciesUseCase(judge).execute(
        TryPoliciesRequest(
            policies=(
                TriedPolicy(
                    policy_id="ED-04",
                    check="em-dash",
                    check_clause="VOICE-21",
                    cases=(
                        case("clean-01", title="A plain title"),
                        case(
                            "seeded-01", "VOICE-21", title="A title \u2014 two"
                        ),
                    ),
                ),
            ),
            doctrine=DOCTRINE,
        )
    )
    (trial,) = response.trials
    assert judge.asked == []
    (only,) = trial.runs
    assert [a.right for a in only] == [True, True]


def test_a_check_this_server_lacks_is_skipped() -> None:
    response = TryPoliciesUseCase(Judge({})).execute(
        TryPoliciesRequest(
            policies=(TriedPolicy(policy_id="X-01", check="spelling"),),
            doctrine=DOCTRINE,
        )
    )
    assert response.trials[0].skipped == "no check named spelling runs here"


def test_a_policy_the_judge_does_not_answer_is_skipped() -> None:
    response = TryPoliciesUseCase(Judge({})).execute(
        TryPoliciesRequest(
            policies=(TriedPolicy(policy_id="CN-09"),), doctrine=DOCTRINE
        )
    )
    assert response.trials[0].skipped == "no pull request judge answers it"
