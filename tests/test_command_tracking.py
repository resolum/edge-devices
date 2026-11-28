"""Lo que el edge de voz informa al backend de cada acción, para el historial de la app."""
import json

import httpx

from alivia_edge.alerts.domain import COMMAND_REQUESTED, COMMAND_RESULT, HELP_REQUESTED, EdgeEvent
from alivia_edge.alerts.infrastructure.backend import HttpEventSender, RejectedError
from alivia_edge.commands.application.dispatcher import CommandDispatcher
from alivia_edge.commands.domain.models import Action
from alivia_edge.commands.integration.access_acl import AccessAntiCorruptionLayer

from .fakes import FAKE_MAC, FakeBus, make_access


class Sink:
    def __init__(self):
        self.events = []

    def submit(self, event):
        self.events.append(event)


async def test_each_action_is_reported_as_requested_and_its_result():
    sink = Sink()
    dispatcher = CommandDispatcher(FakeBus(), AccessAntiCorruptionLayer(make_access()), events=sink)
    await dispatcher.execute([Action("door_10", "cerrar"), Action("door_999", "abrir")], node=FAKE_MAC, timeout_s=1)

    requested, result, rejected = [e.to_json() for e in sink.events]
    assert requested["type"] == COMMAND_REQUESTED and requested["deviceId"] == 10 and requested["action"] == "close"
    assert result["type"] == COMMAND_RESULT and result["result"] == "SUCCESS"
    assert result["commandId"] == requested["commandId"]
    assert rejected["type"] == "COMMAND_REJECTED" and rejected["result"] == "REJECTED_UNAUTHORIZED"
    assert rejected["action"] == "open" and rejected["commandId"] != requested["commandId"]
    assert all(e["occurredAt"].endswith("Z") for e in (requested, result, rejected))


async def test_a_timeout_is_reported_as_failed_timeout():
    sink = Sink()
    dispatcher = CommandDispatcher(FakeBus(status="timeout"), AccessAntiCorruptionLayer(make_access()), events=sink)
    await dispatcher.execute([Action("door_10", "abrir")], node=FAKE_MAC, timeout_s=1)
    assert sink.events[-1].to_json()["result"] == "FAILED_TIMEOUT"


async def test_commands_go_to_the_batch_endpoint_and_urgent_ones_to_events():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append((request.url.path, body))
        if request.url.path.endswith("/batch"):
            status = "REJECTED" if body["events"][0]["type"] == "COMMAND_REJECTED" else "ACCEPTED"
            return httpx.Response(200, json={"results": [{"eventId": body["events"][0]["eventId"], "status": status,
                                                          "reason": "unknown_device"}]})
        return httpx.Response(202, json={"notified": 2})

    sender = HttpEventSender("http://backend", "1.s", transport=httpx.MockTransport(handler))
    assert await sender.send(EdgeEvent(COMMAND_RESULT, device_id=10, command_id="c1", action="open", result="SUCCESS")) == 0
    assert await sender.send(EdgeEvent(HELP_REQUESTED)) == 2
    try:
        await sender.send(EdgeEvent("COMMAND_REJECTED", command_id="c2", result="REJECTED_UNAUTHORIZED"))
        raise AssertionError("se esperaba el rechazo")
    except RejectedError:
        pass
    await sender.aclose()

    assert calls[0][0] == "/api/v1/edge/events/batch" and calls[0][1]["events"][0]["commandId"] == "c1"
    assert calls[1][0] == "/api/v1/edge/events" and "occurredAt" not in calls[1][1]
