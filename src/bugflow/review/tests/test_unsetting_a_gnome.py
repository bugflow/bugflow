"""Tests of removing a repository's setting of a gnome (ADR 008): the
removal is recorded with who made it and what it replaced, and leaves
the gnome off there with no row."""

from datetime import UTC, datetime

from bugflow.review.domain.facts import GNOME_SET
from bugflow.review.domain.models.gnome_setting import GnomeSetting
from bugflow.review.dtos.unset_gnome import UnsetGnomeRequest
from bugflow.review.infrastructure.in_memory_gnome_settings import (
    InMemoryGnomeSettings,
)
from bugflow.review.usecases.unset_gnome import UnsetGnomeUseCase
from bugflow.shared.infrastructure.in_memory_journal import InMemoryJournal

WHEN = datetime(2026, 12, 9, tzinfo=UTC)


class FixedClock:
    def now(self) -> datetime:
        return WHEN


def setting(gnome: str, tenant: str = "default") -> GnomeSetting:
    return GnomeSetting(
        forge="github",
        repo="example/widgets",
        gnome=gnome,
        behaviour="off",
        profile="strict",
        tenant=tenant,
        set_by="operator@example.org",
        set_at=WHEN,
    )


def request(**changed: object) -> UnsetGnomeRequest:
    values: dict[str, object] = {
        "forge": "github",
        "repo": "example/widgets",
        "gnome": "retired-gnome",
        "set_by": "operator@example.org",
    }
    return UnsetGnomeRequest.model_validate(values | changed)


def test_unsetting_a_gnome_removes_its_row_and_records_what_it_was() -> None:
    settings = InMemoryGnomeSettings(
        setting("retired-gnome"), setting("pr-gnome")
    )
    journal = InMemoryJournal()
    use_case = UnsetGnomeUseCase(settings, journal, FixedClock(), "run-1")

    answered = use_case.execute(request())

    assert answered.changed
    assert (answered.was_behaviour, answered.was_profile) == ("off", "strict")
    assert [one.gnome for one in settings.settings()] == ["pr-gnome"]
    (entry,) = journal.entries
    assert entry.event_type == GNOME_SET
    assert entry.agent_id == "retired-gnome"
    assert entry.payload["held"] is False
    assert entry.payload["set_by"] == "operator@example.org"
    assert entry.payload["was_behaviour"] == "off"


def test_unsetting_a_gnome_with_no_setting_records_nothing() -> None:
    settings, journal = InMemoryGnomeSettings(), InMemoryJournal()
    use_case = UnsetGnomeUseCase(settings, journal, FixedClock(), "run-1")

    assert not use_case.execute(request()).changed
    assert journal.entries == []


def test_unsetting_one_tenants_gnome_keeps_anothers() -> None:
    settings = InMemoryGnomeSettings(
        setting("website", "acme"), setting("website", "other")
    )
    journal = InMemoryJournal()
    use_case = UnsetGnomeUseCase(settings, journal, FixedClock(), "run-1")

    use_case.execute(request(gnome="website", tenant="acme"))

    assert [one.tenant for one in settings.settings()] == ["other"]
