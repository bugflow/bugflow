"""The ingress: the server that receives deliveries.

Each forge has a route of its own, which verifies the delivery's
signature the way that forge signs, normalises the delivery the way that
forge shapes it, passes it to the receive-delivery use case, and answers
202 at once. Evaluations run on the worker.

A managed agent's completion has a route too, verified the platform's
own way rather than a forge's, and handed to the receive-completion use
case, which signals the evaluation waiting for it.

A server has one ingress and a worker for each tenant (ADR 011). A
delivery is handed to the workflow of each tenant whose gnome judges
the repository, in that tenant's namespace; ``fan_out`` chooses them.

An application that is not a forge sends its deliveries to a tenant's
source, ``/hooks/{tenant}/{source}``, and each starts the workflow
``Receive`` in the namespace the source names; ``hooks`` holds them.

Run by uvicorn with ``--factory``, as ``app_from_environment``.
"""

import asyncio
import json
import logging
import os
import signal
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from standardwebhooks import Webhook, WebhookVerificationError
from temporalio.client import Client

from bugflow.apps.ingress.fan_out import TenantStarters
from bugflow.apps.ingress.hooks import (
    DELIVERY_HEADER,
    HookReceiver,
    HookSource,
    HookUnavailableError,
    TemporalHooks,
    hook_sources_from,
)
from bugflow.apps.shared.boundaries import Defaulted, settling_for
from bugflow.apps.shared.deploying import checks_from
from bugflow.apps.shared.journals import (
    build_sha,
    delivery_journal,
    dispatch_queries,
    stamped_journal,
)
from bugflow.apps.shared.policies import ReviewersInForce, tenants_in_force
from bugflow.apps.shared.telemetry import (
    client_interceptors,
    configure_telemetry,
    instrument_app,
)
from bugflow.apps.shared.temporal import (
    TemporalEvaluationStarter,
    TemporalSettings,
    WorkerWorkflows,
)
from bugflow.apps.shared.temporal import connect as connect_temporal
from bugflow.apps.shared.tenancy import tenant_from, tenants_from
from bugflow.apps.worker import evaluate_pull_request, pull_request
from bugflow.forge.domain.errors import EvaluationStartError
from bugflow.forge.domain.models.delivery import Delivery
from bugflow.forge.domain.models.polling import POLLED_DELIVERY_PREFIX
from bugflow.forge.domain.services.corpus_refresh import CorpusRefreshPort
from bugflow.forge.dtos.receive_delivery import ReceiveDeliveryRequest
from bugflow.forge.infrastructure.forgejo_delivery import delivery_from_forgejo
from bugflow.forge.infrastructure.github_delivery import delivery_from_github
from bugflow.forge.infrastructure.signatures import (
    FORGEJO_SIGNATURE_HEADER,
    GITHUB_SIGNATURE_HEADER,
    forgejo_signature_valid,
    github_signature_valid,
)
from bugflow.forge.usecases.receive_delivery import ReceiveDeliveryUseCase
from bugflow.method.infrastructure.deployment_watch import (
    stop_on_new_deployments,
)
from bugflow.method.infrastructure.sqlalchemy_policy_deployments import (
    SqlAlchemyPolicyDeployments,
)
from bugflow.review.infrastructure.sqlalchemy_gnome_settings import (
    SqlAlchemyGnomeSettings,
)
from bugflow.review.infrastructure.sqlalchemy_layer_boundaries import (
    SqlAlchemyLayerBoundaries,
)
from bugflow.shared.domain.values.pull_request_ref import PullRequestRef
from bugflow.shared.domain.values.repository_association import (
    AssociationConflictError,
    RepositoryAssociationUnresolvedError,
)
from bugflow.shared.domain.values.repository_origin import https_origin
from bugflow.shared.infrastructure.system_clock import SystemClock
from bugflow.work.dtos.receive_completion import ReceiveCompletionRequest
from bugflow.work.infrastructure.managed_agent_completion import (
    completion_from_managed_agent,
)
from bugflow.work.usecases.receive_completion import ReceiveCompletionUseCase

GITHUB_DELIVERY_HEADER = "X-GitHub-Delivery"
FORGEJO_DELIVERY_HEADER = "X-Forgejo-Delivery"
Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]
#: Builds the corpus refresh service over the Temporal client the
#: ingress connected, its settings and the loop that owns the client.
CorpusRefresh = Callable[
    [Client, TemporalSettings, asyncio.AbstractEventLoop], CorpusRefreshPort
]
#: Connects to Temporal; replaced in a test.
Connect = Callable[[TemporalSettings], Awaitable[Client]]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WebhookForge:
    """How one forge signs and shapes its deliveries."""

    signature_header: str
    delivery_header: str
    verify: Callable[[str, bytes, str | None], bool]
    normalise: Callable[[Mapping[str, str], dict[str, Any]], Delivery]


GITHUB = WebhookForge(
    GITHUB_SIGNATURE_HEADER,
    GITHUB_DELIVERY_HEADER,
    github_signature_valid,
    delivery_from_github,
)
FORGEJO = WebhookForge(
    FORGEJO_SIGNATURE_HEADER,
    FORGEJO_DELIVERY_HEADER,
    forgejo_signature_valid,
    delivery_from_forgejo,
)


@dataclass(frozen=True, kw_only=True)
class IngressParts:
    """What another server built on this package adds to the ingress.

    ``corpora`` builds the service that loads a repository's corpus
    again after a merge; this package has none, and a merge then refreshes
    nothing. ``instrument`` is called with the app once it is built, for
    tracing its requests.
    """

    corpora: CorpusRefresh | None = None
    instrument: Callable[[FastAPI], None] | None = None


def create_app(
    secret: str,
    receive: ReceiveDeliveryUseCase | None = None,
    lifespan: Lifespan | None = None,
    previous_secret: str | None = None,
    receive_completion: ReceiveCompletionUseCase | None = None,
    review_webhook_secret: str = "",
    instrument: Callable[[FastAPI], None] | None = None,
    forgejo_url: str | None = None,
    hook_sources: Mapping[tuple[str, str], HookSource] | None = None,
    hooks: HookReceiver | None = None,
) -> FastAPI:
    """The ingress, verifying each delivery against the webhook secret.

    While the secret is rotated, a delivery signed with the previous
    secret is accepted too, and logged, so the forge's webhook
    configuration can catch up without deliveries being rejected. An
    empty previous secret is no secret, and accepts nothing.

    ``review_webhook_secret`` is a secret of its own, for the route a
    managed agent's completion arrives on: unset, that route starts all
    the same and accepts nothing, the way an empty ``previous_secret``
    does, so that one credential leaking opens one route.

    ``forgejo_url`` identifies the forge whose signed deliveries this route
    accepts. Only HTTPS endpoints supply a canonical origin.

    ``hook_sources`` are the sources an application that is not a
    forge sends deliveries to, by tenant and source, and ``hooks``
    starts the workflow each delivery reaches.

    ``receive``, ``receive_completion`` and ``hooks`` may be set later,
    by ``lifespan``, as ``app.state.receive``,
    ``app.state.receive_completion`` and ``app.state.hooks``.
    """
    if not secret:
        raise ValueError("a webhook secret is required")
    https_origin(forgejo_url, "owner/repository")
    previous = previous_secret or None
    app = FastAPI(title="bugflow ingress", lifespan=lifespan)
    app.state.receive = receive
    app.state.receive_completion = receive_completion
    app.state.hooks = hooks
    sources = dict(hook_sources or {})

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/")
    async def root() -> dict[str, str]:
        """The same answer as /healthz, at the address a proxy asks for.

        A reverse proxy in front of this asks the root for proof that
        something is behind the route, and a 404 is not proof. Nothing
        here identifies a caller, so there is nothing to say beyond what
        this is and that it is up.
        """
        return {"service": "bugflow ingress", "status": "ok"}

    async def accept(request: Request, forge: WebhookForge) -> JSONResponse:
        body = await request.body()
        header = request.headers.get(forge.signature_header)
        if not forge.verify(secret, body, header):
            if previous is None or not forge.verify(previous, body, header):
                return JSONResponse(
                    {"error": "signature does not match"}, status_code=401
                )
            logger.warning(
                "delivery %s verified with WEBHOOK_SECRET_PREVIOUS; "
                "the forge still signs with the previous secret",
                request.headers.get(forge.delivery_header),
            )
        try:
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError("delivery body is not a JSON object")
            delivery = forge.normalise(request.headers, payload)
            endpoint = "https://github.com" if forge is GITHUB else forgejo_url
            origin = (
                https_origin(endpoint, delivery.repository)
                if delivery.repository
                else None
            )
            if delivery.delivery_id.startswith(POLLED_DELIVERY_PREFIX):
                reported = payload.get("_bugflow_origin")
                if reported is not None and reported != origin:
                    raise ValueError(
                        "polled origin does not match ingress endpoint"
                    )
                origin = reported
            delivery = replace(delivery, origin=origin)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

        use_case: ReceiveDeliveryUseCase = request.app.state.receive
        try:
            received = await run_in_threadpool(
                use_case.execute, ReceiveDeliveryRequest(delivery=delivery)
            )
        except (
            AssociationConflictError,
            RepositoryAssociationUnresolvedError,
        ) as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        except EvaluationStartError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)

        content: dict[str, str | None] = {
            "delivery_id": delivery.delivery_id,
            "outcome": received.outcome,
            "reason": received.reason,
        }
        if received.evaluation is not None:
            content["workflow_id"] = received.evaluation.workflow_id
            content["run_id"] = received.evaluation.run_id
        return JSONResponse(content, status_code=202)

    @app.post("/webhooks/github")
    async def github_webhook(request: Request) -> JSONResponse:
        return await accept(request, GITHUB)

    @app.post("/webhooks/forgejo")
    async def forgejo_webhook(request: Request) -> JSONResponse:
        return await accept(request, FORGEJO)

    @app.post("/webhooks/managed-agent")
    async def managed_agent_webhook(request: Request) -> JSONResponse:
        """A managed agent's completion: verified, then signalled.

        Signed the way the platform's webhooks are signed (the Standard
        Webhooks scheme, not a forge's), and verified the same way this
        ingress verifies everything else it acts on before it acts. What
        the event says is a session, read back from the platform by the
        review's own adapter once the workflow wakes; this route trusts
        it for nothing more than which run to signal.
        """
        if not review_webhook_secret:
            return JSONResponse(
                {"error": "no review webhook secret is configured"},
                status_code=401,
            )
        body = await request.body()
        try:
            payload = Webhook(review_webhook_secret).verify(
                body, dict(request.headers)
            )
        except WebhookVerificationError as exc:
            return JSONResponse({"error": str(exc)}, status_code=401)
        completion = completion_from_managed_agent(
            managed_agent_event(payload)
        )
        if completion is None:
            return JSONResponse(
                {"outcome": "ignored", "reason": "not a completion"},
                status_code=202,
            )
        use_case: ReceiveCompletionUseCase = (
            request.app.state.receive_completion
        )
        received = await run_in_threadpool(
            use_case.execute,
            ReceiveCompletionRequest(completion=completion),
        )
        return JSONResponse(
            {"outcome": received.outcome, "reason": received.reason},
            status_code=202,
        )

    @app.post("/hooks/{tenant}/{source}")
    async def hook(tenant: str, source: str, request: Request) -> JSONResponse:
        """A delivery from a tenant's source: verified, then handed on.

        Signed by the Standard Webhooks scheme with the source's own
        secret, so one source's secret leaking opens one route. The
        body is handed on as it came; the tenant's ``Receive`` reads
        it.
        """
        found = sources.get((tenant, source))
        if found is None:
            return JSONResponse(
                {"error": f"{tenant} has no source {source}"},
                status_code=404,
            )
        body = await request.body()
        headers = dict(request.headers)
        if not found.verified(body, headers):
            return JSONResponse(
                {"error": "signature does not match"}, status_code=401
            )
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            return JSONResponse(
                {"error": "delivery body is not UTF-8"}, status_code=400
            )
        delivery_id = headers[DELIVERY_HEADER]
        receiver: HookReceiver = request.app.state.hooks
        try:
            workflow_id = await receiver.receive(
                found, delivery_id, headers, text
            )
        except HookUnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        return JSONResponse(
            {"delivery_id": delivery_id, "workflow_id": workflow_id},
            status_code=202,
        )

    if instrument is not None:
        instrument(app)
    return app


def managed_agent_event(payload: Any) -> Any:
    """The verified payload as the completion reader takes it: an object
    whose ``data`` has a ``type`` and an ``id``, the shape the platform's
    SDK gives an event. A payload of another shape is an event of no
    type, which is not a completion."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        data = {}
    return SimpleNamespace(
        data=SimpleNamespace(type=data.get("type", ""), id=data.get("id", ""))
    )


def worker_workflows() -> WorkerWorkflows:
    """The worker's workflows, as the starter signals them."""

    def input_for(
        ref: PullRequestRef, settling: float | None
    ) -> pull_request.PullRequestWorkflowInput:
        if settling is None:
            return pull_request.PullRequestWorkflowInput(ref=ref)
        return pull_request.PullRequestWorkflowInput(
            ref=ref, debounce_seconds=settling
        )

    return WorkerWorkflows(
        pull_request=pull_request.PullRequestWorkflow.run,
        input_for=input_for,
        workflow_id_for=evaluate_pull_request.workflow_id_for,
        delivery_signal=pull_request.DELIVERY_SIGNAL,
        close_signal=pull_request.CLOSE_SIGNAL,
        review_complete_signal=evaluate_pull_request.REVIEW_COMPLETE_SIGNAL,
        waits_of=evaluate_pull_request.waits_of,
    )


#: The settings the ingress does not start without.
REQUIRED = ("WEBHOOK_SECRET", "DATABASE_URL")


def app_from_environment(
    environ: Mapping[str, str] | None = None,
    parts: IngressParts | None = None,
    connect: Connect | None = None,
) -> FastAPI:
    """The ingress as uvicorn runs it, with ``--factory``.

    Required, and the ingress refuses to start without them:

    - ``WEBHOOK_SECRET``: what the forge signs deliveries with. Without
      it no signature could be checked.
    - ``DATABASE_URL``: the Postgres database the journal, the
      deployment in force and the boundaries are kept in.

    Optional:

    - ``WEBHOOK_SECRET_PREVIOUS``: set only while the secret is rotated.
    - ``FORGEJO_URL``: the Forgejo endpoint shared with workers and pollers;
      HTTPS supplies new deliveries with their canonical origin.
    - ``REVIEW_WEBHOOK_SECRET``: the managed agent's, registered in the
      platform's console; unset, the ingress still starts and that route
      accepts nothing.
    - ``TEMPORAL_ADDRESS``, ``TEMPORAL_NAMESPACE``, ``TEMPORAL_TASK_QUEUE``
      and ``TEMPORAL_UI_URL``, as ``TemporalSettings`` reads them: where
      the ingress's own tenant's worker is.
    - ``TENANT`` and ``TENANTS``, as ``apps/shared/tenancy.py`` reads
      them: the ingress's own tenant, and the other tenants whose
      workers a delivery reaches, each in its own namespace (ADR 011).
    - ``HOOK_SOURCES``, ``HOOK_SECRETS`` and ``HOOK_SECRETS_PREVIOUS``,
      as ``apps/ingress/hooks.py`` reads them: the sources an
      application that is not a forge sends deliveries to, and what
      each signs them with. Unset, there are none.
    - ``BUILD_SHA``: the full git sha of the build, recorded with every
      journal entry.
    - ``POLICY_CHECKS``: the checks this server performs, as the API
      reads them.

    A server that was never sent a deployment starts all the same: it
    receives deliveries, hands them to the worker, and stops to read the
    first deployment put in force. So does one whose other tenants have
    none yet: a tenant listed is reached once a deployment is in force
    for it, and one with a deployment in force that is not listed is
    said and reached by nothing.

    - ``OTEL_EXPORTER_OTLP_ENDPOINT`` and ``LOG_FORMAT``, as
      ``bugflow.apps.shared.telemetry`` reads them.

    ``parts`` is what another server built on this package adds. A
    server that passes them sets up its own telemetry, which this
    package's ingress does only when given none. ``connect`` replaces
    the connection to Temporal, which otherwise carries a delivery's
    trace into the workflow it starts.
    """
    environ = os.environ if environ is None else environ
    missing = [name for name in REQUIRED if not environ.get(name)]
    if missing:
        raise ValueError(
            f"{', '.join(missing)} not set; the ingress does not start "
            "without them"
        )
    settings = TemporalSettings.from_environment(environ)
    database_url = environ["DATABASE_URL"]
    build = build_sha(environ)
    checks = checks_from(environ)
    own = tenant_from(environ)
    hook_sources = hook_sources_from(environ)
    # Where each other tenant's worker is: its own namespace and queue,
    # at the same Temporal server.
    elsewhere = {
        one.name: replace(
            settings, namespace=one.namespace, task_queue=one.task_queue
        )
        for one in tenants_from(environ)
    }
    if parts is None:
        configure_telemetry("ingress", environ)
        added = IngressParts(
            instrument=lambda app: instrument_app(app, environ)
        )
    else:
        added = parts
    interceptors = client_interceptors(environ)

    async def traced(settings: TemporalSettings) -> Client:
        return await connect_temporal(settings, interceptors)

    connecting = connect or traced

    def say(line: str) -> None:
        print(line, flush=True)

    def starter_for(
        client: Client,
        where: TemporalSettings,
        loop: asyncio.AbstractEventLoop,
        reviewers: ReviewersInForce | None,
    ) -> TemporalEvaluationStarter:
        # The pace layers of the tenant's deployment in force, read once:
        # a tenant never sent one has no layers and no settling windows.
        layers = reviewers.layers if reviewers else {}
        return TemporalEvaluationStarter(
            client,
            where,
            loop,
            worker_workflows(),
            settling_for(
                layers,
                Defaulted(SqlAlchemyLayerBoundaries(database_url), layers),
            ),
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        client = await connecting(settings)
        loop = asyncio.get_running_loop()
        deployments = SqlAlchemyPolicyDeployments(database_url)
        held = tenants_in_force(deployments, checks)
        starters = {
            own: starter_for(client, settings, loop, held.by_tenant.get(own))
        }
        for tenant, where in elsewhere.items():
            reviewers = held.by_tenant.get(tenant)
            if reviewers is None:
                # Reached once a deployment is in force for it, which
                # the watch below sees and restarts the ingress on.
                continue
            starters[tenant] = starter_for(
                await connecting(where), where, loop, reviewers
            )
        for tenant in held.by_tenant:
            if tenant not in starters:
                say(
                    f"tenant {tenant} has a deployment in force and is not "
                    "in TENANTS; its reviewers receive no delivery"
                )
        starter = TenantStarters(
            starters,
            own,
            held.holders,
            SqlAlchemyGnomeSettings(database_url),
        )
        app.state.receive = ReceiveDeliveryUseCase(
            delivery_journal(database_url, build),
            SystemClock(),
            starter,
            added.corpora(client, settings, loop) if added.corpora else None,
        )
        app.state.receive_completion = ReceiveCompletionUseCase(
            dispatch_queries(database_url),
            starter,
            stamped_journal(database_url, build),
            SystemClock(),
        )
        # When a different deployment is put in force for any tenant,
        # ask this process to shut down as SIGTERM does; the container's
        # restart policy starts it again, and the new start reads the
        # new deployment.
        watching = asyncio.create_task(
            stop_on_new_deployments(
                lambda: os.kill(os.getpid(), signal.SIGTERM),
                held.deployed,
                deployments,
                say=say,
            )
        )
        # One client for each namespace a source sends to; the own
        # namespace's is the one connected above.
        clients = {settings.namespace: client}
        for namespace in sorted(
            {one.namespace for one in hook_sources.values()} - set(clients)
        ):
            clients[namespace] = await connecting(
                replace(settings, namespace=namespace)
            )
        app.state.hooks = TemporalHooks(clients)
        try:
            yield
        finally:
            watching.cancel()

    return create_app(
        environ["WEBHOOK_SECRET"],
        lifespan=lifespan,
        previous_secret=environ.get("WEBHOOK_SECRET_PREVIOUS"),
        review_webhook_secret=environ.get("REVIEW_WEBHOOK_SECRET", ""),
        instrument=added.instrument,
        forgejo_url=environ.get("FORGEJO_URL"),
        hook_sources=hook_sources,
    )
