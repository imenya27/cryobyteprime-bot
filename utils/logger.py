"""Loguru-backed logger setup used by AGENT.md modules."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from loguru import logger

from config import LOG_DIR


_CONFIGURED = False


def _configure_once() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return

    Path(LOG_DIR).mkdir(parents=True, exist_ok=True)
    logger.remove()
    logger.add(
        sink=os.path.join(LOG_DIR, "r75_bot.log"),
        level="DEBUG",
        rotation="5 MB",
        retention=3,
        format="[{time:YYYY-MM-DD HH:mm:ss}] [{level}] [{name}] {message}",
        enqueue=False,
    )
    logger.add(
        sink=sys.stdout,
        level="INFO",
        format="[{time:YYYY-MM-DD HH:mm:ss}] [{level}] [{name}] {message}",
    )
    _CONFIGURED = True


def get_logger(name: str):
    """Return a module-bound logger instance."""
    _configure_once()
    return logger.bind(name=name)
