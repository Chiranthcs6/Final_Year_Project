"""Structured logging for the worker tier via loguru (rules.md §5).

All telemetry/debug output flows through loguru with explicit levels and
contextual metadata (e.g. ``norad_id``, ``azimuth``, ``pipeline``); raw
``print()`` is forbidden (enforced by ruff ``T20``). The file sink retains more
history than the server's because the Pi may run offline for long stretches and
the local log is the only forensic record until connectivity returns.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from loguru import logger

from .config import WorkerSettings, get_settings

if TYPE_CHECKING:
    from loguru import Logger

_LOG_FORMAT = (
    "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
    "<level>{level: <8}</level> | "
    "<cyan>{name}:{function}:{line}</cyan> | "
    "<magenta>{extra}</magenta> | "
    "<level>{message}</level>"
)


def configure_logging(settings: WorkerSettings | None = None) -> Logger:
    """Configure the global loguru logger and return it.

    Idempotent: existing sinks are removed first, so repeated calls (e.g. in
    tests) reset rather than stack the handlers.
    """
    settings = settings or get_settings()

    logger.remove()
    logger.configure(extra={"tier": "worker", "worker_id": settings.worker_id})

    logger.add(
        sys.stderr,
        level=settings.log_level,
        format=_LOG_FORMAT,
        backtrace=True,
        diagnose=False,  # never leak values into Pi logs
        enqueue=True,
        serialize=settings.log_json,
    )

    settings.log_dir.mkdir(parents=True, exist_ok=True)
    logger.add(
        settings.log_dir / "worker.log",
        level=settings.log_level,
        format=_LOG_FORMAT,
        rotation="10 MB",
        retention="30 days",
        compression="zip",
        enqueue=True,
        serialize=settings.log_json,
        backtrace=True,
        diagnose=False,
    )

    logger.debug("Worker logging configured (level={})", settings.log_level)
    return logger
