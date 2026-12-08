"""The request and response of ``TryPoliciesUseCase``."""

from pydantic import BaseModel, ConfigDict

from bugflow.review.domain.models.case import Case, CaseAnswer
from bugflow.review.domain.models.doctrine import DoctrineText


class TriedPolicy(BaseModel):
    """One policy to try, and how it is answered."""

    model_config = ConfigDict(frozen=True)

    policy_id: str
    #: The worst grade a finding of the policy may carry.
    ceiling: str = "fail"
    #: The check that answers the policy, or None when a model does.
    check: str | None = None
    #: The clause a check's findings cite.
    check_clause: str = ""
    cases: tuple[Case, ...] = ()


class TryPoliciesRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    policies: tuple[TriedPolicy, ...]
    doctrine: DoctrineText
    #: How many times each case is put to a model. A check gives the
    #: same answer every time, so it is run once.
    runs: int = 2


class PolicyTrial(BaseModel):
    """What one policy's judge said of its cases."""

    model_config = ConfigDict(frozen=True)

    policy_id: str
    #: The model that answered, or the check's name.
    answered_by: str
    #: One tuple of answers for each run, in case order.
    runs: tuple[tuple[CaseAnswer, ...], ...]
    #: Why the policy was not tried, when it was not; empty otherwise.
    skipped: str = ""


class TryPoliciesResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    trials: tuple[PolicyTrial, ...]
