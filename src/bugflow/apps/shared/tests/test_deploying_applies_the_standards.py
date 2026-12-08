"""A deployment that carries standards.toml is put in force, and then
what the file changed is applied to the settings, allowances and
boundaries (ADR 013). What the file did not change is left as an
operator set it."""

import pytest

from bugflow.apps.shared.deploying import Deploying, deploying_with
from bugflow.apps.shared.standards import StandardsApplier
from bugflow.method.domain.errors import PolicyDeploymentError
from bugflow.method.dtos.deploy_policies import (
    DeployPoliciesRequest,
    DeployPoliciesResponse,
    PolicyFile,
)
from bugflow.method.infrastructure.in_memory_policy_deployments import (
    InMemoryPolicyDeployments,
)
from bugflow.method.tests.policy_files import READ
from bugflow.review.domain.facts import (
    ALLOWANCE_DECLARED,
    BOUNDARY_DECLARED,
    GNOME_SET,
)
from bugflow.review.domain.models.gnome_setting import GnomeSetting
from bugflow.review.domain.models.spend_binding import SpendScope
from bugflow.review.infrastructure.in_memory_gnome_settings import (
    InMemoryGnomeSettings,
)
from bugflow.review.infrastructure.in_memory_layer_boundaries import (
    InMemoryLayerBoundaries,
)
from bugflow.review.infrastructure.in_memory_spend_bindings import (
    InMemorySpendBindings,
)
from bugflow.review.usecases.declare_allowance import held
from bugflow.shared.domain.values.budget import Budget
from bugflow.shared.infrastructure.in_memory_journal import InMemoryJournal
from bugflow.shared.infrastructure.system_clock import SystemClock

REPOSITORY = "example-org/pull-request-policies"

STANDARDS = """\
[repository."example/handbook"]
gnomes = ["prose"]
strictness = "advise"
spend_per_pull_request = "0.50 USD"

[periodic.read-prose]
gnome = "prose"
every = "weekly"
at = "SUN 23:30"
spend = "2 USD"
"""

STANDARD = {
    path: text for path, text in READ.items() if path != "pace-layers.toml"
} | {"standards.toml": STANDARDS}


class Fixture:
    def __init__(self) -> None:
        self.journal = InMemoryJournal()
        self.deployments = InMemoryPolicyDeployments(journal=self.journal)
        self.settings = InMemoryGnomeSettings()
        self.boundaries = InMemoryLayerBoundaries()
        self.bindings = InMemorySpendBindings()
        self.deploying: Deploying = deploying_with(
            self.deployments,
            (),
            self.settings,
            self.boundaries,
            StandardsApplier(
                self.settings,
                self.bindings,
                self.boundaries,
                self.journal,
                SystemClock(),
            ),
        )

    def deploy(
        self, commit: str, files: dict[str, str]
    ) -> DeployPoliciesResponse:
        return self.deploying.execute(
            DeployPoliciesRequest(
                repository=REPOSITORY,
                commit=commit,
                files=tuple(
                    PolicyFile(path=path, text=text)
                    for path, text in files.items()
                ),
                sent_by="a test",
            )
        )

    def setting(self) -> GnomeSetting | None:
        return next(
            iter(self.settings.settings_of("github", "example/handbook")),
            None,
        )

    def facts(self, event_type: str) -> int:
        return sum(
            1 for one in self.journal.entries if one.event_type == event_type
        )


@pytest.mark.model(
    "Binding",
    "A deployment put in force applies what its standards.toml changed "
    "to the settings, allowances and boundaries.",
)
def test_the_first_deployment_with_standards_applies_all_of_it() -> None:
    fixture = Fixture()

    answered = fixture.deploy("c1", STANDARD)

    setting = fixture.setting()
    assert setting is not None
    assert (setting.behaviour, setting.profile) == ("advise", "default")
    assert setting.set_by == f"standards.toml at {REPOSITORY}@c1"
    assert held(
        fixture.bindings,
        SpendScope(
            forge="github", repo="example/handbook", layer="pull-request"
        ),
        "event",
    ) == Budget(usd=0.5, turns=None)
    assert held(
        fixture.bindings,
        SpendScope(
            forge="github",
            repo="example/handbook",
            layer="weekly",
            agent_id="prose",
        ),
        "weekly",
    ) == Budget(usd=2.0, turns=None)
    assert (
        fixture.boundaries.boundary("github", "example/handbook", "weekly")
        == "SUN 23:30"
    )
    assert answered.applied == (
        "set example/handbook prose advise default",
        "allowed example/handbook pull-request $0.50 per event",
        "allowed example/handbook weekly prose $2.00 per weekly",
        "declared example/handbook weekly begins at SUN 23:30",
    )
    assert fixture.facts(GNOME_SET) == 1
    assert fixture.facts(ALLOWANCE_DECLARED) == 2
    assert fixture.facts(BOUNDARY_DECLARED) == 1


@pytest.mark.model(
    "Binding",
    "A setting an operator made stands until standards.toml changes it.",
)
def test_an_operators_setting_stands_while_the_file_is_unchanged() -> None:
    fixture = Fixture()
    fixture.deploy("c1", STANDARD)
    fixture.settings.save(
        GnomeSetting(
            forge="github",
            repo="example/handbook",
            gnome="prose",
            behaviour="off",
            set_by="an operator",
        )
    )

    answered = fixture.deploy("c2", STANDARD | {"glossary/words.md": "W\n"})

    setting = fixture.setting()
    assert setting is not None
    assert setting.behaviour == "off"
    assert answered.applied == ()


def test_a_change_to_the_file_overrides_the_operators_setting() -> None:
    fixture = Fixture()
    fixture.deploy("c1", STANDARD)
    fixture.settings.save(
        GnomeSetting(
            forge="github",
            repo="example/handbook",
            gnome="prose",
            behaviour="off",
            set_by="an operator",
        )
    )

    fixture.deploy(
        "c2",
        STANDARD
        | {"standards.toml": STANDARDS.replace('"advise"', '"observe"')},
    )

    setting = fixture.setting()
    assert setting is not None
    assert setting.behaviour == "observe"


def test_what_the_file_removes_is_switched_off_revoked_and_withdrawn() -> None:
    fixture = Fixture()
    fixture.deploy("c1", STANDARD)
    other = """\
[repository."example/site"]
gnomes = ["prose"]
"""

    answered = fixture.deploy("c2", STANDARD | {"standards.toml": other})

    setting = fixture.setting()
    assert setting is not None
    assert setting.behaviour == "off"
    assert (
        fixture.boundaries.boundary("github", "example/handbook", "weekly")
        is None
    )
    assert fixture.bindings.bindings() == []
    assert "withdrew example/handbook weekly boundary" in answered.applied


def test_a_deployment_without_standards_changes_nothing() -> None:
    fixture = Fixture()
    fixture.deploy("c1", STANDARD)

    answered = fixture.deploy("c2", READ)

    setting = fixture.setting()
    assert setting is not None
    assert setting.behaviour == "advise"
    assert answered.applied == ()


def test_a_profile_the_file_moves_off_is_not_held_against_it() -> None:
    fixture = Fixture()
    leaving = STANDARDS.replace(
        'strictness = "advise"', 'strictness = "advise"\nleave_out = ["P-01"]'
    )
    fixture.deploy("c1", STANDARD | {"standards.toml": leaving})

    answered = fixture.deploy("c2", STANDARD)

    assert answered.outcome == "deployed"
    setting = fixture.setting()
    assert setting is not None
    assert setting.profile == "default"


def test_a_repository_no_forge_names_so_is_refused() -> None:
    fixture = Fixture()
    odd = STANDARDS.replace("example/handbook", "gitlab:example/handbook")

    with pytest.raises(PolicyDeploymentError) as raised:
        fixture.deploy("c1", STANDARD | {"standards.toml": odd})

    assert "standards.toml" in str(raised.value)
