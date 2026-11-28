"""Despacho de comandos: vuelve a autorizar CADA acción en el momento de ejecutar y registra el resultado."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Protocol

from alivia_edge.access.domain.errors import AccessDenied
from alivia_edge.commands.domain.catalog import parse_device_key, payload_for
from alivia_edge.commands.domain.models import Action, ActionResult, CommandRecord, CommandRequest
from alivia_edge.commands.domain.ports import CommandBus, CommandHistoryRepository
from alivia_edge.commands.integration.access_acl import AccessAntiCorruptionLayer

log = logging.getLogger(__name__)

# Cómo terminó cada acción, en los términos del backend (COMMAND_RESULT / COMMAND_REJECTED).
_RESULTS = {"ok": "SUCCESS", "fail": "FAILED", "timeout": "FAILED_TIMEOUT"}
_VERBS = {"abrir": "open", "cerrar": "close", "encender": "on", "prender": "on", "apagar": "off"}
VOICE_DETAIL = "Por comando de voz"


class EventSink(Protocol):
    def submit(self, event) -> None: ...


class CommandDispatcher:
    def __init__(self, bus: CommandBus, acl: AccessAntiCorruptionLayer, history: CommandHistoryRepository | None = None,
                 events: EventSink | None = None) -> None:
        self._bus, self._acl, self._history, self._events = bus, acl, history, events

    @property
    def connected(self) -> bool:
        return self._bus.connected

    async def execute(self, actions: list[Action], *, node: str, timeout_s: float) -> list[ActionResult]:
        started_at = datetime.now(timezone.utc)
        results: dict[int, ActionResult] = {}
        requests: list[tuple[int, CommandRequest]] = []
        for i, a in enumerate(actions):
            device_id = parse_device_key(a.device)
            try:
                if device_id is None:
                    raise AccessDenied("dispositivo desconocido")
                target = self._acl.authorize(device_id)  # el estado de HOY, no el de cuando se armó el catálogo
                payload = payload_for(target.kind, a.action)
                if payload is None:
                    raise AccessDenied("acción no soportada por el dispositivo")
            except AccessDenied as exc:
                log.warning("[%s] comando denegado %s %s: %s", node, a.action, a.device, exc)
                results[i] = ActionResult(a, "denied", str(exc))
                continue
            requests.append((i, CommandRequest(a, target, payload)))

        if requests:
            sent = await self._bus.execute([r for _, r in requests], node=node, timeout_s=timeout_s)
            for (i, _), res in zip(requests, sent):
                results[i] = res

        ordered = [results[i] for i in range(len(actions))]
        self._record(node, ordered)
        self._track(ordered, dict(requests), started_at)
        return ordered

    def _track(self, results: list[ActionResult], requests: dict[int, CommandRequest], started_at: datetime) -> None:
        """Informa al backend qué se pidió y cómo terminó: es lo que ve la familia en el historial de la app."""
        if self._events is None:
            return
        from alivia_edge.alerts.domain import COMMAND_REJECTED, COMMAND_REQUESTED, COMMAND_RESULT, EdgeEvent

        finished_at = datetime.now(timezone.utc)
        for i, r in enumerate(results):
            try:
                command_id = uuid.uuid4().hex
                request = requests.get(i)
                if request is None:  # denegada antes de salir: no llegó a pedirse a un actuador
                    self._events.submit(EdgeEvent(
                        COMMAND_REJECTED, device_id=parse_device_key(r.action.device), detail=r.detail or VOICE_DETAIL,
                        command_id=command_id, action=_VERBS.get(r.action.action), result="REJECTED_UNAUTHORIZED",
                        occurred_at=started_at))
                    continue
                device_id, wire = request.target.device_id, request.payload
                self._events.submit(EdgeEvent(COMMAND_REQUESTED, device_id=device_id, detail=VOICE_DETAIL,
                                              command_id=command_id, action=wire, occurred_at=started_at))
                self._events.submit(EdgeEvent(COMMAND_RESULT, device_id=device_id,
                                              detail=VOICE_DETAIL if r.status == "ok" else (r.detail or VOICE_DETAIL),
                                              command_id=command_id, action=wire,
                                              result=_RESULTS.get(r.status, "FAILED"), occurred_at=finished_at))
            except Exception:  # noqa: BLE001
                log.exception("no se pudo informar la acción al backend")

    def _record(self, node: str, results: list[ActionResult]) -> None:
        if self._history is None:
            return
        now = datetime.now(timezone.utc)
        for r in results:
            try:
                self._history.add(CommandRecord(node, parse_device_key(r.action.device), r.action.action, r.status, r.detail, now))
            except Exception:  # noqa: BLE001
                log.exception("no se pudo guardar el historial de comandos")
