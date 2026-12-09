"""Applying a binding's ``standards.toml`` when its deployment is put in
force (ADR 013).

A deployment that carries ``standards.toml`` asks the database to hold
each gnome's setting on each repository it names, the allowances and
the boundaries. The server applies what the file changed since the
deployment it replaces: a setting, an allowance or a boundary the file
adds or alters is written, and one it removes is switched off, revoked
or withdrawn. What the file did not change is left as it is, so a
setting an operator made on the settings page or with ``bugflow set``
stands until the file changes that repository. The first deployment
that carries the file applies all of it.

A deployment without the file changes nothing here, even when the one
it replaces carried one.

Each write goes through the use case an operator's command uses, and
is journalled as one, by the file at the deployment's commit.
"""

import json
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from bugflow.forge.domain.values.watched_repository import WatchedRepository
from bugflow.method.domain.errors import PolicyDeploymentError
from bugflow.method.domain.models.policy_deployment import PolicyDeployment
from bugflow.method.domain.models.policy_text import JUDGED_SUBJECTS
from bugflow.method.infrastructure.policy_deployment_parsing import (
    parse_deployment,
)
from bugflow.method.infrastructure.standards_file import STANDARDS, Wanted
from bugflow.review.domain.facts import BOUNDARY_DECLARED, declaration_id
from bugflow.review.domain.models.layer_boundary import LayerBoundary
from bugflow.review.domain.models.spend_binding import SpendScope
from bugflow.review.domain.services.gnome_settings import (
    GnomeSettingsService,
)
from bugflow.review.domain.services.layer_boundaries import (
    LayerBoundariesService,
)
from bugflow.review.domain.services.spend_bindings import (
    SpendBindingsService,
)
from bugflow.review.dtos.declare_allowance import DeclareAllowanceRequest
from bugflow.review.dtos.set_gnome import SetGnomeRequest
from bugflow.review.dtos.unset_gnome import UnsetGnomeRequest
from bugflow.review.usecases.declare_allowance import DeclareAllowanceUseCase
from bugflow.review.usecases.set_gnome import SetGnomeUseCase
from bugflow.review.usecases.unset_gnome import UnsetGnomeUseCase
from bugflow.shared.domain.models.journal_entry import JournalEntry
from bugflow.shared.domain.services.clock import ClockService
from bugflow.shared.domain.services.recording import RecordingService
from bugflow.shared.domain.values.budget import Budget

#: The workflow a boundary's fact names, as an operator's declaration
#: does.
DECLARED_WORKFLOW = "operator/declare"


def _held_as(name: str) -> tuple[str, str]:
    """The forge and ``owner/name`` the records hold a repository by."""
    watched = WatchedRepository.parse(name)
    return watched.forge, f"{watched.owner}/{watched.repo}"


@dataclass(frozen=True)
class Changes:
    """What a deployment's ``standards.toml`` changed since the one it
    replaces, keyed as the records hold each."""

    #: (behaviour, profile) by (forge, repo, gnome); a setting the file
    #: removed is ``off``.
    settings: Mapping[tuple[str, str, str], tuple[str, str]]
    #: Dollars, or None for an allowance the file removed, by (forge,
    #: repo, layer, agent, per).
    allowances: Mapping[tuple[str, str, str, str, str], float | None]
    #: The boundary, or None for one the file removed, by (forge, repo,
    #: layer).
    boundaries: Mapping[tuple[str, str, str], str | None]

    def __bool__(self) -> bool:
        return bool(self.settings or self.allowances or self.boundaries)


NONE = Changes(settings={}, allowances={}, boundaries={})


def wanted_of(
    deployment: PolicyDeployment | None, checks: Collection[str]
) -> Wanted | None:
    """What the deployment's ``standards.toml`` asks for, or None for no
    deployment, one without the file, or one that no longer parses on
    this server, whose file then counts as absent."""
    if deployment is None or deployment.text_of(STANDARDS) is None:
        return None
    try:
        return parse_deployment(deployment, checks, JUDGED_SUBJECTS).wanted
    except PolicyDeploymentError:
        return None


def changes(before: Wanted | None, after: Wanted | None) -> Changes:
    """What ``after`` changed since ``before``. With no ``after`` the
    deployment carries no file, and changes nothing."""
    if after is None:
        return NONE
    was = before or Wanted(settings={}, allowances=(), boundaries={})
    settings: dict[tuple[str, str, str], tuple[str, str]] = {}
    for (name, gnome), value in after.settings.items():
        if was.settings.get((name, gnome)) != value:
            settings[(*_held_as(name), gnome)] = value
    for name, gnome in was.settings:
        if (name, gnome) not in after.settings:
            settings[(*_held_as(name), gnome)] = ("off", "default")
    allowed = {
        (*_held_as(one.repository), one.layer, one.agent, one.per): one.usd
        for one in after.allowances
    }
    allowed_before = {
        (*_held_as(one.repository), one.layer, one.agent, one.per): one.usd
        for one in was.allowances
    }
    allowances: dict[tuple[str, str, str, str, str], float | None] = {
        key: usd
        for key, usd in allowed.items()
        if allowed_before.get(key) != usd
    }
    allowances.update(
        {key: None for key in allowed_before if key not in allowed}
    )
    boundaries: dict[tuple[str, str, str], str | None] = {}
    for (name, layer), at in after.boundaries.items():
        if was.boundaries.get((name, layer)) != at:
            boundaries[(*_held_as(name), layer)] = at
    for name, layer in was.boundaries:
        if (name, layer) not in after.boundaries:
            boundaries[(*_held_as(name), layer)] = None
    return Changes(
        settings=settings, allowances=allowances, boundaries=boundaries
    )


class StandardsApplier:
    """Writes what a deployment's ``standards.toml`` changed, through
    the use cases an operator's commands use."""

    def __init__(
        self,
        settings: GnomeSettingsService,
        bindings: SpendBindingsService,
        boundaries: LayerBoundariesService,
        journal: RecordingService,
        clock: ClockService,
    ) -> None:
        self._settings = settings
        self._bindings = bindings
        self._boundaries = boundaries
        self._journal = journal
        self._clock = clock

    def forget(
        self, tenant: str, held: Collection[str], by: str
    ) -> tuple[str, ...]:
        """Remove the tenant's settings of each gnome not in ``held``,
        as ``forget_dropped`` does."""
        return forget_dropped(
            self._settings, self._journal, self._clock, tenant, held, by
        )

    def apply(
        self,
        changed: Changes,
        tenant: str,
        profiles: Mapping[str, Collection[str]],
        by: str,
    ) -> tuple[str, ...]:
        """Write each change, and return a line saying what each
        changed. ``profiles`` are the tenant's profiles in force, by
        gnome, and ``by`` who the records say made the change."""
        run_id = uuid.uuid4().hex
        said: list[str] = []
        set_gnome = SetGnomeUseCase(
            self._settings, self._journal, self._clock, run_id
        )
        for (forge, repo, gnome), (behaviour, profile) in sorted(
            changed.settings.items()
        ):
            answered = set_gnome.execute(
                SetGnomeRequest(
                    forge=forge,
                    repo=repo,
                    gnome=gnome,
                    behaviour=behaviour,  # type: ignore[arg-type]
                    profile=profile,
                    tenant=tenant,
                    set_by=by,
                    profiles={
                        name: tuple(held) for name, held in profiles.items()
                    },
                )
            )
            if answered.changed:
                said.append(
                    f"set {_where(forge, repo)} {gnome} {behaviour} {profile}"
                )
        allow = DeclareAllowanceUseCase(
            self._bindings, self._journal, self._clock, run_id
        )
        for (forge, repo, layer, agent, per), usd in sorted(
            changed.allowances.items(), key=lambda item: item[0]
        ):
            declared = allow.execute(
                DeclareAllowanceRequest(
                    scope=SpendScope(
                        forge=forge, repo=repo, layer=layer, agent_id=agent
                    ),
                    per=per,
                    budget=None
                    if usd is None
                    else Budget(usd=usd, turns=None),
                    declared_by=by,
                )
            )
            if declared.held != declared.was:
                whose = f" {agent}" if agent else ""
                said.append(
                    f"revoked {_where(forge, repo)} {layer}{whose} per {per}"
                    if usd is None
                    else f"allowed {_where(forge, repo)} {layer}{whose} "
                    f"${usd:.2f} per {per}"
                )
        for (forge, repo, layer), at in sorted(
            changed.boundaries.items(), key=lambda item: item[0]
        ):
            if self._declare(forge, repo, layer, at, by, run_id):
                said.append(
                    f"withdrew {_where(forge, repo)} {layer} boundary"
                    if at is None
                    else f"declared {_where(forge, repo)} {layer} begins "
                    f"at {at}"
                )
        return tuple(said)

    def _declare(
        self,
        forge: str,
        repo: str,
        layer: str,
        at: str | None,
        by: str,
        run_id: str,
    ) -> bool:
        before = self._boundaries.boundary(forge, repo, layer)
        if before == at:
            return False
        when = self._clock.now()
        payload = {
            "layer": layer,
            "boundary": at,
            "was": before,
            "declared_by": by,
        }
        self._journal.append(
            [
                JournalEntry(
                    event_id=declaration_id(
                        BOUNDARY_DECLARED,
                        forge,
                        repo,
                        json.dumps(payload, sort_keys=True),
                        when=when,
                    ),
                    occurred_at=when,
                    event_type=BOUNDARY_DECLARED,
                    forge=forge,
                    repo=repo,
                    pr_number=None,
                    commit_sha=None,
                    corpus_version=None,
                    workflow_id=DECLARED_WORKFLOW,
                    run_id=run_id,
                    payload=payload,
                )
            ]
        )
        if at is None:
            self._boundaries.withdraw(forge, repo, layer)
        else:
            self._boundaries.declare(
                LayerBoundary(forge=forge, repo=repo, layer=layer, boundary=at)
            )
        return True


def forget_dropped(
    settings: GnomeSettingsService,
    journal: RecordingService,
    clock: ClockService,
    tenant: str,
    held: Collection[str],
    by: str,
) -> tuple[str, ...]:
    """Remove the tenant's settings of each gnome its deployment in
    force does not hold, and return a line for each (ADR 008). Such a
    setting is ``off``, since a deployment that drops a gnome set above
    ``off`` is refused, so removing it changes what nothing judges; it
    is the record of a gnome that has left the binding. Another
    tenant's settings are its own deployment's to remove."""
    unset = UnsetGnomeUseCase(settings, journal, clock, uuid.uuid4().hex)
    said: list[str] = []
    for one in settings.settings():
        if one.tenant != tenant or one.gnome in held:
            continue
        if one.behaviour != "off":
            continue
        answered = unset.execute(
            UnsetGnomeRequest(
                forge=one.forge,
                repo=one.repo,
                gnome=one.gnome,
                tenant=tenant,
                set_by=by,
            )
        )
        if answered.changed:
            said.append(
                f"unset {_where(one.forge, one.repo)} {one.gnome}, which "
                "the deployment does not hold"
            )
    return tuple(said)


def _where(forge: str, repo: str) -> str:
    return repo if forge == "github" else f"{forge}:{repo}"
