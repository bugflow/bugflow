"""Tests of ``TakeStockUseCase``: the range a stocktake covers for a
reviewer, and which stocktakes are the reviewer's marks."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from bugflow.review.domain.models.gnome_setting import DEFAULT_TENANT
from bugflow.review.dtos.take_stock import (
    TakeStockRequest,
    TakeStockResponse,
)
from bugflow.review.tests.journal import QueryableJournal
from bugflow.review.tests.payloads import taken_stock
from bugflow.review.usecases.take_stock import TakeStockUseCase
from bugflow.shared.domain.models.journal_entry import JournalEntry
from bugflow.shared.domain.values.correlation import Correlation

FORGE, REPO = "github", "o/r"
SUNDAY = datetime(2030, 9, 27, 13, 30, tzinfo=UTC)
WEEK = timedelta(days=7)


class Clock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


def merged(pr: int, at: datetime) -> JournalEntry:
    return JournalEntry(
        event_id=uuid4(),
        occurred_at=at,
        event_type="pr.merged",
        forge=FORGE,
        repo=REPO,
        pr_number=pr,
        commit_sha=str(pr) * 40,
        corpus_version=None,
        workflow_id=f"pr/github/o/r/{pr}",
        run_id=f"e-{pr}",
        payload={"delivery_id": "d"},
    )


def take(
    journal: QueryableJournal,
    run: str,
    at: datetime = SUNDAY,
    agent: str = "security",
    layer: str = "weekly",
    tenant: str = DEFAULT_TENANT,
) -> TakeStockResponse:
    return TakeStockUseCase(journal, Clock(at), tenant).execute(
        TakeStockRequest(
            forge=FORGE,
            repo=REPO,
            layer=layer,
            agent_id=agent,
            correlation=Correlation(workflow_id="stocktake", run_id=run),
        )
    )


def reviewed(
    journal: QueryableJournal,
    run: str,
    outcome: str = "completed",
    agent: str = "security",
) -> None:
    """The reviewer's review of the run's range ended this way."""
    journal.append(
        [
            JournalEntry(
                event_id=uuid4(),
                occurred_at=SUNDAY,
                event_type="stocktake.reviewed",
                forge=FORGE,
                repo=REPO,
                pr_number=None,
                commit_sha=None,
                corpus_version=None,
                workflow_id="stocktake",
                run_id=run,
                agent_id=agent,
                payload=taken_stock(agent_id=agent, outcome=outcome),
            )
        ]
    )


@pytest.fixture
def journal() -> QueryableJournal:
    """A journal with one merge the day before the first Sunday, and one
    the day before the second."""
    held = QueryableJournal()
    held.append(
        [
            merged(1, SUNDAY - timedelta(days=1)),
            merged(2, SUNDAY + timedelta(days=6)),
        ]
    )
    return held


def test_the_first_stocktake_covers_everything_and_records_it(
    journal: QueryableJournal,
) -> None:
    first = take(journal, "s-1")
    assert (first.since, first.base_sha) == (None, None)
    assert (first.merged, first.worth_taking) == (1, True)
    (taken,) = [e for e in journal.entries if e.event_type.endswith("taken")]
    assert taken.agent_id == "security"
    assert (taken.payload["layer"], taken.payload["merged"]) == ("weekly", 1)


def test_a_completed_review_is_where_the_next_range_starts(
    journal: QueryableJournal,
) -> None:
    take(journal, "s-1")
    reviewed(journal, "s-1")
    later = take(journal, "s-2", SUNDAY + WEEK)
    assert (later.since, later.merged) == (SUNDAY, 1)
    assert (later.base_sha, later.head_sha) == ("1" * 40, "2" * 40)


@pytest.mark.parametrize(
    "outcome", [None, "failed", "declined", "stopped_short", "malformed"]
)
def test_a_review_that_did_not_complete_leaves_its_range_to_the_next(
    journal: QueryableJournal, outcome: str | None
) -> None:
    """None is a review that was refused, or whose worker died: nothing
    was recorded of it."""
    take(journal, "s-1")
    if outcome is not None:
        reviewed(journal, "s-1", outcome)
    later = take(journal, "s-2", SUNDAY + WEEK)
    assert (later.since, later.base_sha, later.merged) == (None, None, 2)


def test_a_failure_after_a_success_goes_back_to_the_success(
    journal: QueryableJournal,
) -> None:
    take(journal, "s-1")
    reviewed(journal, "s-1")
    take(journal, "s-2", SUNDAY + WEEK)
    reviewed(journal, "s-2", "failed")
    third = take(journal, "s-3", SUNDAY + 2 * WEEK)
    assert (third.since, third.base_sha, third.merged) == (
        SUNDAY,
        "1" * 40,
        1,
    )


def test_a_retried_stocktake_covers_the_same_range(
    journal: QueryableJournal,
) -> None:
    """Temporal runs the activity again when its answer was lost, after
    the first attempt recorded the range."""
    assert take(journal, "s-1") == take(journal, "s-1")


def test_a_quiet_range_is_not_worth_a_review(
    journal: QueryableJournal,
) -> None:
    take(journal, "s-1")
    reviewed(journal, "s-1")
    quiet = take(journal, "s-2", SUNDAY + timedelta(days=1))
    assert (quiet.merged, quiet.worth_taking, quiet.head_sha) == (
        0,
        False,
        None,
    )


def test_each_reviewer_has_a_mark_of_its_own(
    journal: QueryableJournal,
) -> None:
    """Two reviewers of one run: the one that failed covers the range
    again and the one that completed does not."""
    for agent, outcome in (("security", "failed"), ("docs", "completed")):
        take(journal, "s-1", agent=agent)
        reviewed(journal, "s-1", outcome, agent)
    at = SUNDAY + timedelta(days=1)
    assert take(journal, "s-2", at, "security").merged == 1
    assert take(journal, "s-2", at, "docs").merged == 0


def test_a_stocktake_that_names_no_reviewer_is_the_mark_of_who_completed(
    journal: QueryableJournal,
) -> None:
    """An earlier release recorded one range for the layer, naming no
    reviewer."""
    take(journal, "s-1", agent="")
    reviewed(journal, "s-1")
    at = SUNDAY + timedelta(days=1)
    assert take(journal, "s-2", at, "security").merged == 0
    assert take(journal, "s-2", at, "docs").merged == 1


def test_another_layers_mark_is_not_this_layers(
    journal: QueryableJournal,
) -> None:
    take(journal, "s-1")
    reviewed(journal, "s-1")
    assert take(journal, "m-1", layer="monthly").since is None


def test_another_tenants_mark_is_not_this_tenants(
    journal: QueryableJournal,
) -> None:
    """Two tenants take stock of one repository on layers of one name,
    and the second covers everything the first did."""
    take(journal, "s-1")
    reviewed(journal, "s-1")
    assert take(journal, "b-1", tenant="brand").merged == 1
    assert take(journal, "s-2").merged == 0
