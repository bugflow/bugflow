"""Use case: remove a repository's setting of one gnome (ADR 008).

A repository with no setting of a gnome has it ``off``, so removing a
setting switches the gnome off there and also forgets it: a gnome that
no deployment holds any more, and that is set ``off``, keeps its row
until it is unset. The removal is written to the journal as
``gnome.set``, with ``held`` false, who made it and what it replaced,
before the setting is removed.
"""

from bugflow.review.domain.facts import GNOME_SET, gnome_set_id
from bugflow.review.domain.models.gnome_setting import GnomeSetting
from bugflow.review.domain.services.gnome_settings import (
    GnomeSettingsService,
)
from bugflow.review.dtos.unset_gnome import (
    UnsetGnomeRequest,
    UnsetGnomeResponse,
)
from bugflow.review.usecases.set_gnome import WORKFLOW_ID
from bugflow.shared.domain.models.journal_entry import JournalEntry
from bugflow.shared.domain.services.clock import ClockService
from bugflow.shared.domain.services.recording import RecordingService

#: What the fact's id records the setting as, after a removal, in place
#: of a behaviour and a profile.
UNSET = ("unset", "")


class UnsetGnomeUseCase:
    """Takes a repository, a tenant's gnome and who asked. Returns
    whether anything changed and what it replaced."""

    def __init__(
        self,
        settings: GnomeSettingsService,
        journal: RecordingService,
        clock: ClockService,
        run_id: str,
    ) -> None:
        self._settings = settings
        self._journal = journal
        self._clock = clock
        self._run_id = run_id

    def execute(self, request: UnsetGnomeRequest) -> UnsetGnomeResponse:
        previous = next(
            (
                one
                for one in self._settings.settings_of(
                    request.forge, request.repo
                )
                if (one.gnome, one.tenant) == (request.gnome, request.tenant)
            ),
            None,
        )
        if previous is not None:
            self._journal.append([self._entry(request, previous)])
            self._settings.remove(
                request.forge, request.repo, request.tenant, request.gnome
            )
        return UnsetGnomeResponse(
            forge=request.forge,
            repo=request.repo,
            gnome=request.gnome,
            tenant=request.tenant,
            changed=previous is not None,
            was_behaviour=previous.behaviour if previous else None,
            was_profile=previous.profile if previous else None,
        )

    def _entry(
        self, request: UnsetGnomeRequest, previous: GnomeSetting
    ) -> JournalEntry:
        when = self._clock.now()
        return JournalEntry(
            event_id=gnome_set_id(
                request.forge,
                request.repo,
                request.gnome,
                UNSET,
                (previous.behaviour, previous.profile),
                when,
                request.tenant,
            ),
            occurred_at=when,
            event_type=GNOME_SET,
            forge=request.forge,
            repo=request.repo,
            pr_number=None,
            commit_sha=None,
            corpus_version=None,
            workflow_id=WORKFLOW_ID,
            run_id=self._run_id,
            agent_id=request.gnome,
            payload={
                # What a repository with no setting of the gnome does.
                "behaviour": "off",
                "profile": previous.profile,
                "tenant": request.tenant,
                "set_by": request.set_by,
                "was_behaviour": previous.behaviour,
                "was_profile": previous.profile,
                "held": False,
            },
        )
