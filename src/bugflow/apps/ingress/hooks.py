"""Deliveries from an application that is not a forge (ADR 010).

A tenant's product may start work in the tenant's worker by a signed
webhook. Each source is a tenant's: ``POST /hooks/{tenant}/{source}``
takes its deliveries, checks them against that source's secret by the
Standard Webhooks scheme, and starts the workflow ``Receive`` in the
namespace and on the task queue the source names. The ingress reads
nothing in the body: it hands on the source, the headers and the body
as text, and the tenant's ``Receive`` decides what they mean.

A forge's deliveries keep their own routes, which hand each one to
every tenant whose gnome judges the repository (ADR 011).

``HOOK_SOURCES`` lists the sources, ``HOOK_SECRETS`` their secrets, and
``HOOK_SECRETS_PREVIOUS`` a source's previous secret while it is
rotated.
"""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from standardwebhooks import Webhook, WebhookVerificationError
from temporalio.client import Client
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError

from bugflow.method.domain.errors import PolicyDeploymentError
from bugflow.method.domain.models.policy_deployment import checked_tenant

#: The setting that lists the sources, as
#: ``tenant/source=namespace/task-queue`` separated by commas.
HOOK_SOURCES_VARIABLE = "HOOK_SOURCES"

#: The setting that gives each source's secret, as
#: ``tenant/source=secret`` separated by commas.
HOOK_SECRETS_VARIABLE = "HOOK_SECRETS"

#: The setting that gives a source's previous secret while it is
#: rotated, in the same form.
HOOK_SECRETS_PREVIOUS_VARIABLE = "HOOK_SECRETS_PREVIOUS"

#: The workflow a delivery starts in the tenant's namespace.
RECEIVE_WORKFLOW = "Receive"

#: The header Standard Webhooks names each delivery by. A redelivery
#: carries the same id.
DELIVERY_HEADER = "webhook-id"

_SOURCE = re.compile(r"[a-z0-9][a-z0-9-]*")

logger = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class HookSource:
    """One tenant's source: where its deliveries go and what they are
    signed with."""

    tenant: str
    source: str
    namespace: str
    task_queue: str
    secret: str
    #: Set only while the secret is rotated.
    previous_secret: str | None = None

    def verified(self, body: bytes, headers: Mapping[str, str]) -> bool:
        """Whether the delivery is signed with this source's secret, or
        with its previous one, which is logged."""
        if _signed(self.secret, body, headers):
            return True
        if self.previous_secret and _signed(
            self.previous_secret, body, headers
        ):
            logger.warning(
                "delivery %s for %s/%s verified with its previous secret; "
                "the source still signs with it",
                headers.get(DELIVERY_HEADER),
                self.tenant,
                self.source,
            )
            return True
        return False


def _signed(secret: str, body: bytes, headers: Mapping[str, str]) -> bool:
    try:
        Webhook(secret).verify(body, dict(headers))
    except WebhookVerificationError:
        return False
    return True


def _entries(
    environ: Mapping[str, str], variable: str, form: str
) -> dict[tuple[str, str], str]:
    """Each ``tenant/source=value`` entry of a setting, by tenant and
    source. Raises ``ValueError`` naming the entry's key, never its
    value, since the value may be a secret."""
    found: dict[tuple[str, str], str] = {}
    for entry in environ.get(variable, "").split(","):
        if not entry.strip():
            continue
        key, equals, value = entry.strip().partition("=")
        tenant, slash, source = key.strip().partition("/")
        tenant, source, value = tenant.strip(), source.strip(), value.strip()
        if not (equals and slash and tenant and source and value):
            raise ValueError(
                f"an entry of {variable} for {key.strip()!r} is not {form}"
            )
        try:
            checked_tenant(tenant)
        except PolicyDeploymentError as exc:
            raise ValueError(f"{variable} names {exc}") from exc
        if not _SOURCE.fullmatch(source):
            raise ValueError(
                f"{variable} names source {source!r}; a source is lower "
                "case letters, digits and hyphens"
            )
        if (tenant, source) in found:
            raise ValueError(f"{variable} names {tenant}/{source} twice")
        found[tenant, source] = value
    return found


def hook_sources_from(
    environ: Mapping[str, str],
) -> dict[tuple[str, str], HookSource]:
    """Read the sources, by tenant and source.

    Raises ``ValueError`` for an entry that is not of its setting's
    form, for a source with no secret, for a secret or previous secret
    of no listed source, and for a secret that is not a Standard
    Webhooks secret.
    """
    where = _entries(
        environ,
        HOOK_SOURCES_VARIABLE,
        "tenant/source=namespace/task-queue",
    )
    secrets = _entries(environ, HOOK_SECRETS_VARIABLE, "tenant/source=secret")
    previous = _entries(
        environ, HOOK_SECRETS_PREVIOUS_VARIABLE, "tenant/source=secret"
    )
    for variable, keys in (
        (HOOK_SECRETS_VARIABLE, secrets),
        (HOOK_SECRETS_PREVIOUS_VARIABLE, previous),
    ):
        for tenant, source in keys:
            if (tenant, source) not in where:
                raise ValueError(
                    f"{variable} names {tenant}/{source}, which "
                    f"{HOOK_SOURCES_VARIABLE} does not list"
                )
    sources: dict[tuple[str, str], HookSource] = {}
    for (tenant, source), place in where.items():
        namespace, slash, task_queue = place.partition("/")
        if not (slash and namespace.strip() and task_queue.strip()):
            raise ValueError(
                f"{HOOK_SOURCES_VARIABLE} gives {tenant}/{source} "
                f"{place!r}, which is not namespace/task-queue"
            )
        secret = secrets.get((tenant, source))
        if secret is None:
            raise ValueError(
                f"{HOOK_SOURCES_VARIABLE} lists {tenant}/{source}, and "
                f"{HOOK_SECRETS_VARIABLE} gives it no secret"
            )
        for variable, value in (
            (HOOK_SECRETS_VARIABLE, secret),
            (HOOK_SECRETS_PREVIOUS_VARIABLE, previous.get((tenant, source))),
        ):
            if value is None:
                continue
            try:
                Webhook(value)
            except Exception as exc:
                raise ValueError(
                    f"{variable} gives {tenant}/{source} a secret that is "
                    "not a Standard Webhooks secret"
                ) from exc
        sources[tenant, source] = HookSource(
            tenant=tenant,
            source=source,
            namespace=namespace.strip(),
            task_queue=task_queue.strip(),
            secret=secret,
            previous_secret=previous.get((tenant, source)),
        )
    return sources


class HookUnavailableError(Exception):
    """The workflow could not be started; the source should send the
    delivery again."""


class HookReceiver(Protocol):
    async def receive(
        self,
        source: HookSource,
        delivery_id: str,
        headers: Mapping[str, str],
        body: str,
    ) -> str:
        """Start ``Receive`` for one delivery, and return its workflow
        id. A delivery received before starts nothing new."""
        ...


def workflow_id_for(source: HookSource, delivery_id: str) -> str:
    """The id of the ``Receive`` run a delivery starts, the same for
    each time it is delivered."""
    return f"receive/{source.source}/{delivery_id}"


class TemporalHooks:
    """Starts ``Receive`` over one Temporal client for each namespace."""

    def __init__(self, clients: Mapping[str, Client]) -> None:
        self._clients = dict(clients)

    async def receive(
        self,
        source: HookSource,
        delivery_id: str,
        headers: Mapping[str, str],
        body: str,
    ) -> str:
        workflow_id = workflow_id_for(source, delivery_id)
        try:
            await self._clients[source.namespace].start_workflow(
                RECEIVE_WORKFLOW,
                {
                    "source": source.source,
                    "headers": dict(headers),
                    "body": body,
                },
                id=workflow_id,
                task_queue=source.task_queue,
                # A redelivery joins the run it started, or, once that
                # run has closed, starts nothing.
                id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
        except WorkflowAlreadyStartedError:
            pass
        except RPCError as exc:
            raise HookUnavailableError(
                f"could not start {RECEIVE_WORKFLOW} for {workflow_id}: {exc}"
            ) from exc
        return workflow_id
