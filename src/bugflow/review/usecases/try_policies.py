"""Run each case of some policies through their judge, and say which
the judge answered wrongly.

This is a calibration: a gnome's cases are the examples whose right
answers are known, and an editor who changes a clause or a policy runs
them to see whether the judge got better or worse. A model's answers
vary between runs, so each case is put to the model more than once. A
policy that a check answers is run through the check, once.

Nothing is recorded: a calibration is the editor's, and runs on the
editor's machine.
"""

from bugflow.review.domain.models.case import Case, CaseAnswer, answer
from bugflow.review.domain.models.doctrine import DoctrineText
from bugflow.review.domain.models.finding import Finding
from bugflow.review.domain.services.judge import JudgeService
from bugflow.review.domain.values.checked_policy import EM_DASH_CHECK
from bugflow.review.dtos.try_policies import (
    PolicyTrial,
    TriedPolicy,
    TryPoliciesRequest,
    TryPoliciesResponse,
)
from bugflow.review.usecases.check_pull_request import em_dash_findings


def _checked(policy: TriedPolicy, case: Case) -> tuple[Finding, ...]:
    return em_dash_findings(
        case.submission, policy.policy_id, policy.check_clause, ""
    )


class TryPoliciesUseCase:
    def __init__(self, judge: JudgeService) -> None:
        self._judge = judge

    def execute(self, request: TryPoliciesRequest) -> TryPoliciesResponse:
        """Raises ``JudgeUnavailableError`` if the model cannot be
        asked."""
        return TryPoliciesResponse(
            trials=tuple(
                self._try(policy, request.doctrine, request.runs)
                for policy in request.policies
            )
        )

    def _try(
        self, policy: TriedPolicy, doctrine: DoctrineText, runs: int
    ) -> PolicyTrial:
        if policy.check is not None:
            if policy.check != EM_DASH_CHECK:
                return PolicyTrial(
                    policy_id=policy.policy_id,
                    answered_by=policy.check,
                    runs=(),
                    skipped=f"no check named {policy.check} runs here",
                )
            return PolicyTrial(
                policy_id=policy.policy_id,
                answered_by=f"the {policy.check} check",
                runs=(
                    tuple(
                        answer(case, _checked(policy, case), policy.ceiling)
                        for case in policy.cases
                    ),
                ),
            )
        if policy.policy_id not in self._judge.policies:
            return PolicyTrial(
                policy_id=policy.policy_id,
                answered_by="",
                runs=(),
                skipped="no pull request judge answers it",
            )
        models: list[str] = []
        answered: list[tuple[CaseAnswer, ...]] = []
        for _ in range(runs):
            one: list[CaseAnswer] = []
            for case in policy.cases:
                assessment = self._judge.assess(
                    case.submission, doctrine, policy.policy_id
                )
                models.append(assessment.model)
                one.append(answer(case, assessment.findings, policy.ceiling))
            answered.append(tuple(one))
        return PolicyTrial(
            policy_id=policy.policy_id,
            answered_by=", ".join(dict.fromkeys(models)),
            runs=tuple(answered),
        )
