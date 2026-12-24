"""Work out the range one stocktake covers for one reviewer.

A stocktake covers what merged in a repository between the reviewer's
last completed review of the layer's range and now. This use case works
out that range and records it.

What it records becomes the reviewer's mark only when the reviewer
completes its review in the same run. A review that was refused, failed,
stopped short or answered out of shape recorded no findings, so the next
stocktake covers its range again, with what has merged since.

A mark is one tenant's. Two tenants may each take stock of a repository
on a layer of the same name, and neither starts from the other's mark.

It reviews nothing. What is done with the range is up to the caller.
"""

from bugflow.review.domain.facts import (
    PR_MERGED,
    STOCKTAKE_REVIEWED,
    STOCKTAKE_TAKEN,
)
from bugflow.review.domain.models.gnome_setting import DEFAULT_TENANT
from bugflow.review.domain.models.journal_facts import (
    StocktakeReview,
    StocktakeTaken,
)
from bugflow.review.domain.models.stocktake import (
    Mark,
    Merged,
    stocktake_range,
)
from bugflow.review.domain.services.journal import JournalService
from bugflow.review.domain.services.repository_journal import (
    RepositoryJournal,
    for_repository_origin,
)
from bugflow.review.dtos.take_stock import TakeStockRequest, TakeStockResponse
from bugflow.shared.domain.models.journal_entry import JournalEntry, event_id
from bugflow.shared.domain.services.clock import ClockService


class TakeStockUseCase:
    def __init__(
        self,
        journal: JournalService,
        clock: ClockService,
        tenant: str = DEFAULT_TENANT,
    ) -> None:
        self._journal = journal
        self._clock = clock
        self._tenant = tenant

    def execute(self, request: TakeStockRequest) -> TakeStockResponse:
        journal = for_repository_origin(
            self._journal,
            request.forge,
            request.repo,
            request.correlation,
            request.origin,
        )
        now = self._clock.now()
        taken = stocktake_range(
            now=now,
            mark=self._mark(request, journal),
            merged=[
                Merged(
                    pull_request=entry.pr_number or 0,
                    head_sha=entry.commit_sha or "",
                    merged_at=entry.occurred_at,
                )
                for entry in journal.events(PR_MERGED)
            ],
        )
        journal.append(
            [
                JournalEntry(
                    event_id=event_id(
                        request.correlation,
                        STOCKTAKE_TAKEN,
                        f"{request.layer}/{request.agent_id}"
                        if request.agent_id
                        else request.layer,
                    ),
                    occurred_at=now,
                    event_type=STOCKTAKE_TAKEN,
                    forge=request.forge,
                    repo=request.repo,
                    pr_number=None,
                    commit_sha=None,
                    corpus_version=None,
                    workflow_id=request.correlation.workflow_id,
                    run_id=request.correlation.run_id,
                    agent_id=request.agent_id or None,
                    payload={
                        "tenant": self._tenant,
                        "layer": request.layer,
                        "since": (
                            taken.since.isoformat() if taken.since else None
                        ),
                        "until": taken.until.isoformat(),
                        "merged": len(taken.merged),
                        "pull_requests": [
                            m.pull_request for m in taken.merged
                        ],
                        "base_sha": taken.base_sha,
                        "head_sha": taken.head_sha,
                    },
                )
            ]
        )
        return TakeStockResponse(
            since=taken.since,
            until=taken.until,
            merged=len(taken.merged),
            worth_taking=taken.worth_taking,
            base_sha=taken.base_sha,
            head_sha=taken.head_sha,
        )

    def _mark(
        self, request: TakeStockRequest, journal: RepositoryJournal
    ) -> Mark | None:
        """The latest stocktake of this tenant's layer whose range the
        reviewer completed a review of, or None if there is none.

        A request that names no reviewer, which a workflow run started
        by an earlier release sends, takes any reviewer's. A stocktake
        an earlier release recorded names no reviewer, and is the mark
        of each that completed a review in its run.
        """
        completed = {
            (entry.workflow_id, entry.run_id, entry.fact.agent_id)
            for entry in journal.events(STOCKTAKE_REVIEWED)
            if isinstance(entry.fact, StocktakeReview)
            and entry.fact.outcome == "completed"
            and request.agent_id in ("", entry.fact.agent_id)
        }
        marks = [
            Mark(taken_at=entry.occurred_at, head_sha=entry.fact.head_sha)
            for entry in journal.events(STOCKTAKE_TAKEN)
            if isinstance(entry.fact, StocktakeTaken)
            and entry.fact.layer == request.layer
            and entry.fact.tenant == self._tenant
            and any(
                (entry.workflow_id, entry.run_id) == (workflow_id, run_id)
                and entry.agent_id in (None, agent_id)
                for workflow_id, run_id, agent_id in completed
            )
        ]
        return marks[-1] if marks else None
