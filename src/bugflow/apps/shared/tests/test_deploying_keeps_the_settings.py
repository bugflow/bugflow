"""Deploying refuses a deployment that drops a profile a setting names
(ADR 008), and one that gives a layer a cadence a declared boundary
cannot take. The use case itself is the method context's, tested
there."""

from datetime import UTC, datetime

import pytest

from bugflow.apps.shared.deploying import (
    CHECKS_VARIABLE,
    Deploying,
    checks_from,
    deploying_with,
)
from bugflow.method.domain.errors import PolicyDeploymentError
from bugflow.method.dtos.deploy_policies import (
    DeployPoliciesRequest,
    PolicyFile,
)
from bugflow.method.infrastructure.in_memory_policy_deployments import (
    InMemoryPolicyDeployments,
)
from bugflow.method.tests.policy_files import READ
from bugflow.review.domain.models.gnome_setting import (
    Behaviour,
    GnomeSetting,
)
from bugflow.review.domain.models.layer_boundary import LayerBoundary
from bugflow.review.infrastructure.in_memory_gnome_settings import (
    InMemoryGnomeSettings,
)
from bugflow.review.infrastructure.in_memory_layer_boundaries import (
    InMemoryLayerBoundaries,
)
from bugflow.shared.infrastructure.in_memory_journal import InMemoryJournal

REPOSITORY = "example-org/pull-request-policies"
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
        self.boundaries = InMemoryLayerBoundaries()
        self.deploying: Deploying = deploying_with(
            self.deployments, (), self.settings, self.boundaries
        )

    def deploy(
        self,
        commit: str = "c1",
        files: dict[str, str] | None = None,
        check_only: bool = False,
    ) -> str:
        return self.deploying.deploy.execute(
            DeployPoliciesRequest(
                repository=REPOSITORY,
                commit=commit,
                files=tuple(
                    PolicyFile(path=path, text=text)
                    for path, text in (
                        READ if files is None else files
                    ).items()
                ),
                check_only=check_only,
                sent_by="a test",
            )
        ).outcome


def prose(behaviour: Behaviour, profile: str = "without-p-01") -> GnomeSetting:
    return GnomeSetting(
        forge="github",
        repo="example-org/widgets",
        gnome="prose",
        behaviour=behaviour,
        profile=profile,
    )


@pytest.mark.parametrize("check_only", [False, True])
def test_a_deployment_that_drops_a_profile_in_use_is_refused(
    check_only: bool,
) -> None:
    """A pipeline's check on a pull request refuses it too, so the pull
    request that would drop it says so before it is merged."""
    fixture = Fixture(prose("observe"))
    fixture.deploy(files=STRICT)

    with pytest.raises(
        PolicyDeploymentError,
        match="github:example-org/widgets sets prose to without-p-01",
    ):
        fixture.deploy("c2", check_only=check_only)


def test_a_profile_only_a_gnome_set_off_names_may_be_dropped() -> None:
    """A gnome switched off judges by nothing, so its setting holds no
    profile in place, and a gnome switched off on every repository may
    leave the binding. Set on again, the gnome is given default where
    its profile is gone."""
    fixture = Fixture(prose("off"))
    fixture.deploy(files=STRICT)
    assert fixture.deploy("c2") == "deployed"


def test_the_default_profile_is_never_dropped() -> None:
    fixture = Fixture(prose("gate", "default"))
    assert fixture.deploy() == "deployed"


def bounded(layer: str, boundary: str) -> LayerBoundary:
    return LayerBoundary(
        forge="github",
        repo="example-org/widgets",
        layer=layer,
        boundary=boundary,
    )


@pytest.mark.parametrize("check_only", [False, True])
def test_a_deployment_whose_cadence_a_boundary_cannot_take_is_refused(
    check_only: bool,
) -> None:
    """The layer pull-request runs on an event, and a phase declared
    on it would make the ingress raise on every delivery."""
    fixture = Fixture()
    fixture.boundaries.declare(bounded("pull-request", "SUN 23:30"))
    with pytest.raises(
        PolicyDeploymentError,
        match="github:example-org/widgets begins pull-request at 'SUN 23:30'",
    ):
        fixture.deploy(check_only=check_only)


def test_a_boundary_its_cadence_takes_or_on_no_layer_is_left_alone() -> None:
    fixture = Fixture()
    fixture.boundaries.declare(bounded("pull-request", "60s"))
    fixture.boundaries.declare(bounded("weekly", "60s"))
    assert fixture.deploy() == "deployed"


def test_the_fact_is_recorded_at_the_time_of_the_clock() -> None:
    fixture = Fixture()
    before = datetime.now(UTC)
    fixture.deploy()
    (fact,) = fixture.journal.entries
    assert fact.occurred_at >= before
    assert fact.payload["sent_by"] == "a test"


def test_the_checks_are_read_from_the_environment() -> None:
    assert checks_from({}) == ("em-dash",)
    assert checks_from({CHECKS_VARIABLE: ""}) == ()
    assert checks_from({CHECKS_VARIABLE: "em-dash, other ,"}) == (
        "em-dash",
        "other",
    )
