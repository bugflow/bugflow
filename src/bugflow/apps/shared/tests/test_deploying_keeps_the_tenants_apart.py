"""Deploying keeps what one tenant holds from another (ADR 011): a
layer's name has one cadence, and a setting of another tenant's gnome
is that tenant's to keep. A reviewer's id is not one tenant's (ADR
012)."""

import pytest

from bugflow.apps.shared.deploying import Deploying, deploying_with
from bugflow.method.domain.errors import PolicyDeploymentError
from bugflow.method.domain.models.policy_deployment import (
    DeployedFile,
    PolicyDeployment,
)
from bugflow.method.dtos.deploy_policies import (
    DeployPoliciesRequest,
    PolicyFile,
)
from bugflow.method.infrastructure.in_memory_policy_deployments import (
    InMemoryPolicyDeployments,
)
from bugflow.method.tests.policy_files import IN_FORCE, READ, TOPOLOGY
from bugflow.review.domain.models.gnome_setting import GnomeSetting
from bugflow.review.infrastructure.in_memory_gnome_settings import (
    InMemoryGnomeSettings,
)
from bugflow.review.infrastructure.in_memory_layer_boundaries import (
    InMemoryLayerBoundaries,
)
from bugflow.shared.infrastructure.in_memory_journal import InMemoryJournal

OURS = "example-org/pull-request-policies"
THEIRS = "example-org/site-policies"
#: The same files, for a reviewer named site.
SITE = {
    path.replace("prose", "site"): text.replace("prose", "site")
    for path, text in READ.items()
}
#: A binding whose standards make prose a second profile, which leaves
#: P-01 out on another repository.
STRICT = READ | {
    "standards.toml": READ["standards.toml"]
    + '\n[repository."example/elsewhere"]\ngnomes = ["prose"]\n'
    + 'leave_out = ["P-01"]\n'
}


class Fixture:
    def __init__(self, *settings: GnomeSetting) -> None:
        self.journal = InMemoryJournal()
        self.deployments = InMemoryPolicyDeployments(journal=self.journal)
        self.settings = InMemoryGnomeSettings(*settings)
        self.deploying: Deploying = deploying_with(
            self.deployments, (), self.settings, InMemoryLayerBoundaries()
        )

    def deploy(
        self,
        tenant: str,
        files: dict[str, str],
        commit: str = "c1",
        check_only: bool = False,
    ) -> str:
        return self.deploying.deploy.execute(
            DeployPoliciesRequest(
                repository=OURS if tenant == "default" else THEIRS,
                commit=commit,
                files=tuple(
                    PolicyFile(path=path, text=text)
                    for path, text in files.items()
                ),
                check_only=check_only,
                sent_by="a test",
                tenant=tenant,
            )
        ).outcome


def test_a_reviewer_another_tenant_holds_is_taken_too() -> None:
    """Each tenant's setting of the reviewer names its tenant, so the
    two reviewers of one id stand apart (ADR 012)."""
    fixture = Fixture()
    fixture.deploy("default", READ)
    assert fixture.deploy("brand", READ) == "deployed"
    theirs = fixture.deployments.in_force("brand")
    assert theirs is not None and theirs.repository == THEIRS


def test_a_reviewer_of_its_own_is_taken() -> None:
    fixture = Fixture()
    fixture.deploy("default", READ)
    assert fixture.deploy("brand", SITE) == "deployed"
    assert fixture.deployments.tenants() == ("brand", "default")


def test_a_layer_another_tenant_runs_at_another_cadence_is_refused() -> None:
    """The server makes each layer at the cadence it is named for, so
    only a deployment in force sent before ADR 013, whose
    pace-layers.toml named its layers, can give one another."""
    fixture = Fixture()
    weekly = IN_FORCE | {
        "pace-layers.toml": TOPOLOGY.replace(
            'cadence = "event"', 'cadence = "weekly"'
        )
    }
    fixture.deployments.deploy(
        PolicyDeployment(
            repository=OURS,
            commit="c1",
            files=tuple(
                DeployedFile(path=path, text=text)
                for path, text in weekly.items()
            ),
        )
    )
    with pytest.raises(
        PolicyDeploymentError,
        match="pull-request runs at the weekly cadence for default and at "
        "the event cadence here",
    ):
        fixture.deploy("brand", SITE)


def test_a_setting_of_another_tenants_gnome_does_not_hold_a_deployment() -> (
    None
):
    """The check that a deployment drops no profile a setting names is
    about this tenant's settings; another tenant's setting of a gnome
    of the same id is kept by that tenant's deployment."""
    fixture = Fixture(
        GnomeSetting(
            forge="github",
            repo="example-org/widgets",
            gnome="prose",
            behaviour="observe",
            profile="without-p-01",
        )
    )
    fixture.deploy("default", STRICT)
    assert fixture.deploy("brand", READ) == "deployed"
    with pytest.raises(
        PolicyDeploymentError, match="sets prose to without-p-01"
    ):
        fixture.deploy("default", READ, commit="c2")


def test_the_one_tenants_own_earlier_deployment_is_no_other_tenant() -> None:
    fixture = Fixture()
    fixture.deploy("default", READ)
    assert fixture.deploy("default", STRICT, commit="c2") == "deployed"
