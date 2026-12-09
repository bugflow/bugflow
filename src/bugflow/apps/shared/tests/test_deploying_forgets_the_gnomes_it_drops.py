"""A deployment put in force removes its tenant's settings of each
gnome it does not hold (ADR 008). Such a setting is off, since a
deployment that drops a gnome set above off is refused, and it would
otherwise stay as a row that names nothing."""

from datetime import UTC, datetime

from bugflow.apps.shared.tests.test_deploying_applies_the_standards import (
    Fixture,
)
from bugflow.method.tests.policy_files import READ
from bugflow.review.domain.facts import GNOME_SET
from bugflow.review.domain.models.gnome_setting import (
    Behaviour,
    GnomeSetting,
)

WHEN = datetime(2026, 12, 10, tzinfo=UTC)

#: The prose gnome, and nothing that makes a layer.
GNOMES = {
    path: text for path, text in READ.items() if path.startswith("prose/")
}


def setting(
    gnome: str, behaviour: Behaviour = "off", tenant: str = "default"
) -> GnomeSetting:
    return GnomeSetting(
        forge="github",
        repo="example/handbook",
        gnome=gnome,
        behaviour=behaviour,
        profile="default",
        tenant=tenant,
        set_by="an operator",
        set_at=WHEN,
    )


def test_a_deployment_removes_the_settings_of_a_gnome_it_does_not_hold() -> (
    None
):
    fixture = Fixture()
    for one in (
        setting("retired"),
        setting("prose", "advise"),
        setting("retired", tenant="brand"),
    ):
        fixture.settings.save(one)

    answered = fixture.deploy("c1", GNOMES)

    assert answered.outcome == "deployed"
    assert answered.applied == (
        "unset example/handbook retired, which the deployment does not hold",
    )
    assert [
        (one.tenant, one.gnome, one.behaviour)
        for one in fixture.settings.settings()
    ] == [("brand", "retired", "off"), ("default", "prose", "advise")]
    (entry,) = fixture.journal.entries[-1:]
    assert entry.event_type == GNOME_SET
    assert entry.payload["held"] is False
    assert entry.payload["set_by"] == "the deployment " + (
        "example-org/pull-request-policies@c1"
    )


def test_a_deployment_that_holds_every_gnome_set_removes_nothing() -> None:
    fixture = Fixture()
    fixture.settings.save(setting("prose"))

    assert fixture.deploy("c1", GNOMES).applied == ()
    assert fixture.facts(GNOME_SET) == 0
