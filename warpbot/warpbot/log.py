"""Logging setup: colored stdout + rotating file under logs/."""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from pathlib import Path


def setup_logging(level: str | None = None) -> logging.Logger:
    root = logging.getLogger()
    if getattr(root, "_warpbot_configured", False):
        return root
    root.setLevel(os.environ.get("LOG_LEVEL", level or "INFO").upper())
    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", "%Y-%m-%d %H:%M:%S"
    )

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    root.addHandler(stream)

    base = Path(__file__).resolve().parent.parent
    logdir = base / "logs"
    try:
        logdir.mkdir(exist_ok=True)
        fileh = logging.handlers.RotatingFileHandler(
            logdir / "warpbot.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        fileh.setFormatter(fmt)
        root.addHandler(fileh)
    except OSError:
        pass  # read-only fs — stdout only

    logging.getLogger("aiogram").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    root._warpbot_configured = True  # type: ignore[attr-defined]
    return root
