"""Cliente HTTP de POST /api/v1/edge/events y /api/v1/edge/events/batch (alivia-web-services)."""
from __future__ import annotations

import httpx

from alivia_edge.alerts.domain import EdgeEvent

EVENTS_PATH = "/api/v1/edge/events"
BATCH_PATH = "/api/v1/edge/events/batch"


class RetryableError(Exception):
    """Sin red, o el backend pidió reintentar (429, 5xx). `retry_after` en segundos si lo indicó."""

    def __init__(self, reason: str, retry_after: float | None = None) -> None:
        super().__init__(reason)
        self.retry_after = retry_after


class RejectedError(Exception):
    """El backend rechazó el evento (400, 401, 403, 404): reintentarlo no cambia nada."""


class HttpEventSender:
    def __init__(self, base_url: str, credential: str, *, request_timeout_s: float = 10.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not credential:
            raise ValueError("falta la credencial del edge (formato <edgeId>.<secreto>)")
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=request_timeout_s, transport=transport,
            headers={"Authorization": f"Bearer {credential}", "Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def send(self, event: EdgeEvent) -> int:
        """Entrega el evento; devuelve cuántos familiares se notificaron (0 para los que solo se registran)."""
        if not event.urgent:
            return await self._send_in_batch(event)
        r = await self._post(EVENTS_PATH, event.to_json())
        if r.status_code in (200, 201, 202):
            try:
                return int(r.json().get("notified", 0))
            except (ValueError, AttributeError, TypeError):
                return 0
        self._raise_for(r)
        return 0

    async def _send_in_batch(self, event: EdgeEvent) -> int:
        r = await self._post(BATCH_PATH, {"events": [event.to_json()]})
        if r.status_code == 200:
            try:
                outcome = (r.json().get("results") or [{}])[0]
            except (ValueError, AttributeError, TypeError, IndexError):
                outcome = {}
            if outcome.get("status") == "REJECTED":
                raise RejectedError(f"evento rechazado: {outcome.get('reason')}")
            return 0
        self._raise_for(r)
        return 0

    async def _post(self, path: str, body: dict) -> httpx.Response:
        try:
            return await self._client.post(path, json=body)
        except httpx.HTTPError as exc:
            raise RetryableError(f"red: {exc.__class__.__name__}") from exc

    @staticmethod
    def _raise_for(r: httpx.Response) -> None:
        if r.status_code == 429 or r.status_code >= 500:
            try:
                retry_after = float(r.headers.get("Retry-After", ""))
            except ValueError:
                retry_after = None
            raise RetryableError(f"HTTP {r.status_code}", retry_after)
        raise RejectedError(f"HTTP {r.status_code}")
