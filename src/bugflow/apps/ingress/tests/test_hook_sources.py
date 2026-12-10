"""Tests for the sources an application that is not a forge sends its
deliveries to (ADR 010): how they are read, the route that takes their
deliveries, and how a delivery starts ``Receive``."""

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from standardwebhooks import Webhook
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from bugflow.apps.ingress.hooks import (
    RECEIVE_WORKFLOW,
    HookSource,
    HookUnavailableError,
    TemporalHooks,
    hook_sources_from,
)
from bugflow.apps.ingress.ingress import create_app

SECRET = "whsec_" + "Y3JtLXNlY3JldA" + "=="
PREVIOUS = "whsec_" + "b2xkLXNlY3JldA" + "=="
OTHER = "whsec_" + "b3RoZXItc2VjcmV0"

CRM = HookSource(
    tenant="business-development",
    source="crm",
    namespace="business-development",
    task_queue="crm-receive",
    secret=SECRET,
)


def signed(
    body: bytes, secret: str = SECRET, msg_id: str = "msg_1"
) -> dict[str, str]:
    # Within the scheme's five-minute tolerance of "now".
    timestamp = datetime.now(UTC)
    return {
        "webhook-id": msg_id,
        "webhook-timestamp": str(int(timestamp.timestamp())),
        "webhook-signature": Webhook(secret).sign(
            msg_id=msg_id, timestamp=timestamp, data=body.decode()
        ),
        "Content-Type": "application/json",
    }


class RecordingReceiver:
    """Remembers each delivery it is handed, or refuses them all."""

    def __init__(self, unavailable: bool = False) -> None:
        self.received: list[tuple[HookSource, str, dict[str, str], str]] = []
        self.unavailable = unavailable

    async def receive(
        self,
        source: HookSource,
        delivery_id: str,
        headers: Mapping[str, str],
        body: str,
    ) -> str:
        if self.unavailable:
            raise HookUnavailableError("Temporal is down")
        self.received.append((source, delivery_id, dict(headers), body))
        return f"receive/{source.source}/{delivery_id}"


def client_for(
    receiver: RecordingReceiver, source: HookSource = CRM
) -> TestClient:
    return TestClient(
        create_app(
            "forge-secret",
            hook_sources={(source.tenant, source.source): source},
            hooks=receiver,
        )
    )


BODY = b'{"type": "contact.updated", "id": 7}'
ROUTE = "/hooks/business-development/crm"


def test_a_signed_delivery_is_handed_on_as_it_came() -> None:
    receiver = RecordingReceiver()
    response = client_for(receiver).post(
        ROUTE, content=BODY, headers=signed(BODY)
    )
    assert response.status_code == 202
    assert response.json() == {
        "delivery_id": "msg_1",
        "workflow_id": "receive/crm/msg_1",
    }
    ((source, delivery_id, headers, body),) = receiver.received
    assert (source, delivery_id, body) == (CRM, "msg_1", BODY.decode())
    assert headers["webhook-id"] == "msg_1"


def test_a_delivery_signed_with_another_secret_is_rejected() -> None:
    receiver = RecordingReceiver()
    response = client_for(receiver).post(
        ROUTE, content=BODY, headers=signed(BODY, secret=OTHER)
    )
    assert response.status_code == 401
    assert receiver.received == []


def test_an_unsigned_delivery_is_rejected() -> None:
    receiver = RecordingReceiver()
    response = client_for(receiver).post(ROUTE, content=BODY)
    assert response.status_code == 401
    assert receiver.received == []


def test_a_source_the_tenant_does_not_have_is_not_found() -> None:
    receiver = RecordingReceiver()
    client = client_for(receiver)
    for route in ("/hooks/business-development/mail", "/hooks/brand/crm"):
        response = client.post(route, content=BODY, headers=signed(BODY))
        assert response.status_code == 404
    assert receiver.received == []


def test_while_rotating_the_previous_secret_is_accepted_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    receiver = RecordingReceiver()
    rotating = HookSource(
        tenant=CRM.tenant,
        source=CRM.source,
        namespace=CRM.namespace,
        task_queue=CRM.task_queue,
        secret=SECRET,
        previous_secret=PREVIOUS,
    )
    response = client_for(receiver, rotating).post(
        ROUTE, content=BODY, headers=signed(BODY, secret=PREVIOUS)
    )
    assert response.status_code == 202
    assert "previous secret" in caplog.text


def test_when_receive_cannot_start_the_source_is_told_to_retry() -> None:
    response = client_for(RecordingReceiver(unavailable=True)).post(
        ROUTE, content=BODY, headers=signed(BODY)
    )
    assert response.status_code == 503


SOURCES = {
    "HOOK_SOURCES": "business-development/crm=business-development/crm-q",
    "HOOK_SECRETS": f"business-development/crm={SECRET}",
}


def test_the_sources_are_read_with_their_secrets() -> None:
    environ = SOURCES | {
        "HOOK_SECRETS_PREVIOUS": f"business-development/crm={PREVIOUS}"
    }
    assert hook_sources_from(environ) == {
        ("business-development", "crm"): HookSource(
            tenant="business-development",
            source="crm",
            namespace="business-development",
            task_queue="crm-q",
            secret=SECRET,
            previous_secret=PREVIOUS,
        )
    }


def test_no_sources_are_none() -> None:
    assert hook_sources_from({}) == {}


@pytest.mark.parametrize(
    ("environ", "message"),
    [
        (
            {"HOOK_SOURCES": "business-development/crm=bd/q"},
            "HOOK_SECRETS gives it no secret",
        ),
        (
            SOURCES | {"HOOK_SECRETS_PREVIOUS": f"brand/crm={PREVIOUS}"},
            "HOOK_SECRETS_PREVIOUS names brand/crm, which HOOK_SOURCES",
        ),
        (
            SOURCES | {"HOOK_SOURCES": "business-development/crm=bd"},
            "not namespace/task-queue",
        ),
        (
            SOURCES | {"HOOK_SOURCES": "business-development=bd/q"},
            "is not tenant/source=namespace/task-queue",
        ),
        (
            SOURCES | {"HOOK_SOURCES": "business-development/CRM=bd/q"},
            "a source is lower case letters",
        ),
        (
            SOURCES
            | {
                "HOOK_SOURCES": "business-development/crm=bd/q,"
                "business-development/crm=bd/r"
            },
            "names business-development/crm twice",
        ),
        (
            SOURCES | {"HOOK_SECRETS": "business-development/crm=plain"},
            "not a Standard Webhooks secret",
        ),
    ],
)
def test_a_source_that_cannot_be_read_stops_the_ingress(
    environ: dict[str, str], message: str
) -> None:
    with pytest.raises(ValueError, match=message) as raised:
        hook_sources_from(environ)
    assert "plain" not in str(raised.value)


class FakeClient:
    """A Temporal client that remembers each start, or fails it."""

    def __init__(self, fails: Exception | None = None) -> None:
        self.started: list[tuple[Any, Any, dict[str, Any]]] = []
        self.fails = fails

    async def start_workflow(
        self, workflow: Any, arg: Any, **kwargs: Any
    ) -> None:
        self.started.append((workflow, arg, kwargs))
        if self.fails is not None:
            raise self.fails


def test_a_delivery_starts_receive_once_in_the_sources_namespace() -> None:
    client = FakeClient()
    hooks = TemporalHooks({"business-development": client})  # type: ignore[dict-item]
    workflow_id = asyncio.run(
        hooks.receive(CRM, "msg_1", {"webhook-id": "msg_1"}, '{"id": 7}')
    )
    assert workflow_id == "receive/crm/msg_1"
    ((workflow, arg, options),) = client.started
    assert workflow == RECEIVE_WORKFLOW
    assert arg == {
        "source": "crm",
        "headers": {"webhook-id": "msg_1"},
        "body": '{"id": 7}',
    }
    assert options == {
        "id": "receive/crm/msg_1",
        "task_queue": "crm-receive",
        "id_conflict_policy": WorkflowIDConflictPolicy.USE_EXISTING,
        "id_reuse_policy": WorkflowIDReusePolicy.REJECT_DUPLICATE,
    }


def test_a_delivery_received_before_starts_nothing_new() -> None:
    client = FakeClient(
        WorkflowAlreadyStartedError("receive/crm/msg_1", RECEIVE_WORKFLOW)
    )
    hooks = TemporalHooks({"business-development": client})  # type: ignore[dict-item]
    received = asyncio.run(hooks.receive(CRM, "msg_1", {}, "{}"))
    assert received == "receive/crm/msg_1"


def test_a_start_temporal_refuses_is_unavailable() -> None:
    client = FakeClient(RPCError("down", RPCStatusCode.UNAVAILABLE, b""))
    hooks = TemporalHooks({"business-development": client})  # type: ignore[dict-item]
    with pytest.raises(HookUnavailableError):
        asyncio.run(hooks.receive(CRM, "msg_1", {}, "{}"))
