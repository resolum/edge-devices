"""Nivel de log de éxito y mensajes legibles para la consola del edge."""
from __future__ import annotations

import logging
from typing import Any


SUCCESS = 25


def configure_success_level() -> None:
    """Registra SUCCESS entre INFO y WARNING (la operación terminó correctamente)."""
    logging.addLevelName(SUCCESS, "SUCCESS")


def success(logger: logging.Logger, message: str, *args: Any) -> None:
    """Escribe un evento exitoso sin modificar globalmente ``logging.Logger``."""
    logger.log(SUCCESS, message, *args)
