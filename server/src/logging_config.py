"""Structured logging for the server tier via loguru (rules.md §5).

All telemetry/debug output flows through loguru with explicit levels and
contextual metadata; raw ``print()`` is forbidden (enforced by ruff ``T20``).
Call :func:`configure_logging` exactly once at process startup.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from loguru import logger

from .config import ServerSettings, get_settings

if TYPE_CHECKING:
    from loguru import Logger

# Contextual metadata (bound via ``logger.bind(...)``) is rendered in ``{extra}``
# so operators always see fields such as ``norad_id`` / ``pass_id`` inline.
_LOG_FORMAT = (
    "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
    "<level>{level: <8}</level> | "
    "<cyan>{name}:{function}:{line}</cyan> | "
    "<magenta>{extra}</magenta> | "
    "<level>{message}</level>"
)


def configure_logging(settings: ServerSettings | None = None) -> Logger:
    """Configure the global loguru logger and return it.

    Idempotent: existing sinks are removed first, so repeated calls (e.g. in
    tests) reset rather than stack the handlers.
    """
    settings = settings or get_settings()

    logger.remove()
    logger.configure(extra={"tier": "server"})

    logger.add(
        sys.stderr,
        level=settings.log_level,
        format=_LOG_FORMAT,
        backtrace=True,
        diagnose=settings.debug,
        enqueue=True,
        serialize=settings.log_json,
    )

    settings.log_dir.mkdir(parents=True, exist_ok=True)
    logger.add(
        settings.log_dir / "server.log",
        level=settings.log_level,
        format=_LOG_FORMAT,
        rotation="20 MB",
        retention="14 days",
        compression="zip",
        enqueue=True,
        serialize=settings.log_json,
        backtrace=True,
        diagnose=settings.debug,
    )

    logger.debug("Server logging configured (level={})", settings.log_level)
    return logger
