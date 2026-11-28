"""python -m alivia_edge --config config.toml"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from alivia_edge.shared.config import load_config
from alivia_edge.voice.interfaces.server import EdgeServer
from alivia_edge.access.domain.value_objects import MacAddress
from alivia_edge.alerts.infrastructure.states import DeviceStateReporter, MicView
from alivia_edge.shared.infrastructure.integrity import IntegrityError
from alivia_edge.shared.logging_es import configure_success_level
from alivia_edge.app import build_services, preflight, start_services, stop_services


async def _run(cfg, check_only: bool) -> None:
    problems = preflight(cfg)
    if problems:
        sys.exit("No se puede arrancar:\n  - " + "\n  - ".join(problems) + "\n\nDescarga los modelos con:  python scripts/fetch_models.py")
    svc = build_services(cfg)
    try:
        await start_services(svc)
    except IntegrityError as exc:
        await stop_services(svc)
        sys.exit(f"No se puede arrancar: {exc}")
    if check_only:
        logging.getLogger("alivia").info("Verificación completa: modelos y servicios cargan correctamente.")
        await stop_services(svc)
        return
    server = EdgeServer(svc)
    await server.start()
    states = _state_reporter(cfg, svc, server)
    states.start()
    logging.getLogger("alivia").info("Listo. Esperando nodos (Ctrl+C para salir).")
    try:
        await asyncio.Event().wait()
    finally:
        await states.stop()
        await server.stop()
        await stop_services(svc)


def _state_reporter(cfg, svc, server: EdgeServer) -> DeviceStateReporter:
    """El backend muestra a la familia si cada micrófono está conectado y si su audio sirve."""
    def microphones() -> list[tuple[int, MicView | None]]:
        table = svc.access.table
        if table is None:
            return []
        result = []
        for node in table.nodes:
            if node.device_type.value != "MICROPHONE":
                continue
            session = next((s for mac, s in server.sessions.items() if MacAddress(mac) == node.mac), None)
            view = None if session is None else MicView(session.connected, session.mic_status, session.battery_pct)
            result.append((node.device_id, view))
        return result

    return DeviceStateReporter(microphones, cfg.backend.base_url, cfg.backend.credential,
                               timeout_s=cfg.backend.request_timeout_s,
                               pending_events=lambda: svc.events.pending if svc.events is not None else 0)


def main() -> None:
    ap = argparse.ArgumentParser(prog="alivia-edge", description="Edge de voz de Alivia")
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--provision-token")
    ap.add_argument("--check", action="store_true", help="carga modelos y conexiones, y sale")
    ap.add_argument("--log-level", default="INFO")
    args = ap.parse_args()

    configure_success_level()
    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    logging.getLogger("websockets").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.provision_token:
        import tomllib
        from pathlib import Path
        from alivia_edge.shared.provisioning import provision
        raw=tomllib.loads(Path(args.config).read_text()) if Path(args.config).exists() else {}
        base=raw.get("backend",{}).get("base_url","http://127.0.0.1:8080")
        database=str(Path(args.config).parent / raw.get("database",{}).get("path","alivia_edge.db"))
        provision(base,args.provision_token,database)
        print("Edge aprovisionado; la credencial quedó guardada en alivia_edge.db")
        return
    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as exc:
        sys.exit(f"Configuración inválida: {exc}")
    try:
        asyncio.run(_run(cfg, args.check))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
