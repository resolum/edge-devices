"""Estado de los micrófonos y latido del edge hacia el backend (PUT /api/v1/edge/device-states)."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable

import httpx

log = logging.getLogger("alivia.states")

STATES_PATH = "/api/v1/edge/device-states"
# Lo que el ESP32 informa de su micrófono (audio_level) y que significa que no está captando bien.
MIC_FAULTS = {"SIN_DATOS", "SOLO_CEROS", "VALOR_FIJO", "SATURADO"}


@dataclass(frozen=True)
class MicView:
    """Lo que el edge sabe ahora de un micrófono conectado."""

    connected: bool
    mic_status: str = ""
    battery_pct: int | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def build_payload(microphones: Iterable[tuple[int, MicView | None]], heard_at: dict[int, str],
                  pending_events: int, uptime_s: int) -> dict:
    """Un reporte con todos los micrófonos de la tabla: conectados o no, y con su falla si el audio no sirve."""
    now = _now()
    devices = []
    for device_id, view in microphones:
        connected = view is not None and view.connected
        if connected:
            heard_at[device_id] = now
        item = {"deviceId": device_id, "connectionStatus": "CONNECTED" if connected else "DISCONNECTED", "observedAt": now}
        if connected:
            faulty = view.mic_status in MIC_FAULTS
            item["operationalStatus"] = "DEGRADED" if faulty else "OK"
            item["currentState"] = "listening"
            if faulty:
                item["faults"] = [view.mic_status]
            if view.battery_pct is not None:
                item["batteryPct"] = view.battery_pct
        else:
            item["operationalStatus"] = "OK"
        if device_id in heard_at:
            item["lastCommunicationAt"] = heard_at[device_id]
        devices.append(item)
    return {"reportedAt": now, "edge": {"pendingEvents": pending_events, "uptimeS": uptime_s}, "devices": devices}


class DeviceStateReporter:
    """Cada `interval_s` envía el estado de los micrófonos; sin red solo lo registra y lo intenta en el siguiente."""

    def __init__(self, microphones: Callable[[], list[tuple[int, MicView | None]]], base_url: str, credential: str, *,
                 interval_s: float = 30.0, timeout_s: float = 10.0, pending_events: Callable[[], int] = lambda: 0) -> None:
        self._microphones, self._pending = microphones, pending_events
        self._url = base_url.rstrip("/") + STATES_PATH
        self._headers = {"Authorization": f"Bearer {credential}", "Content-Type": "application/json"}
        self._interval, self._timeout = interval_s, timeout_s
        self._heard_at: dict[int, str] = {}
        self._started = time.monotonic()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._run(), name="edge-device-states")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run(self) -> None:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            while True:
                payload = build_payload(self._microphones(), self._heard_at, self._pending(),
                                        int(time.monotonic() - self._started))
                try:
                    response = await client.put(self._url, json=payload, headers=self._headers)
                    if response.status_code >= 400:
                        log.warning("el backend no aceptó el estado (HTTP %s): %s", response.status_code, response.text[:300])
                    else:
                        rejected = [r for r in response.json().get("results", []) if r.get("status") == "REJECTED"]
                        if rejected:
                            log.warning("el backend rechazó el estado de %s", rejected)
                except httpx.HTTPError as exc:
                    log.warning("no se pudo informar el estado de los micrófonos: %s", exc)
                await asyncio.sleep(self._interval)
