"""The request and response of ``DeployPoliciesUseCase``.

The body is also what a policy repository's pipeline posts to an API.
"""

from pydantic import BaseModel, ConfigDict, Field

from bugflow.method.domain.models.policy_deployment import DEFAULT_TENANT
from bugflow.method.domain.values.server_answer import Outcome


class PolicyFile(BaseModel):
    """One file of a deployment: its path inside the deployment, and its
    text."""

    model_config = ConfigDict(frozen=True)

    path: str
    text: str


class DeployPoliciesBody(BaseModel):
    """What a sender chooses: the content, and the names it goes by."""

    model_config = ConfigDict(frozen=True)

    repository: str = Field(
        description="the policy repository the files are from, as owner/name"
    )
    commit: str = Field(
        description="the commit of that repository the files are from"
    )
    files: tuple[PolicyFile, ...] = Field(
        description="each reviewer's reviewer.md, policies/*.md and "
        "doctrine/*.md, and the files beside the reviewers"
    )
    check_only: bool = Field(
        default=False,
        description="parse the files and answer, storing nothing",
    )
    tenant: str = Field(
        default=DEFAULT_TENANT,
        description="the tenant whose worker reviews by these files, "
        "which has a deployment in force of its own; left out on a "
        "server with one tenant",
    )


class DeployPoliciesRequest(DeployPoliciesBody):
    """The body, and who sent it, which the sender does not choose."""

    #: The token's subject and client for a call through an API, or a
    #: word saying the command was run on the host.
    sent_by: str


class InForce(BaseModel):
    """The deployment in force for one tenant, by its names."""

    model_config = ConfigDict(frozen=True)

    repository: str
    commit: str
    content_hash: str
    tenant: str = DEFAULT_TENANT


class DeployPoliciesResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    outcome: Outcome
    #: The hash of the files that were sent.
    content_hash: str
    #: The tenant's deployment in force after the call, or None for a
    #: tenant that has never been sent one, after a check.
    in_force: InForce | None
    #: A line for each setting, allowance and boundary the deployment's
    #: standards.toml changed when it was put in force (ADR 013).
    applied: tuple[str, ...] = ()
