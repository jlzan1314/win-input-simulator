from __future__ import annotations

import logging
import sys


def setup_logging(level: str = "INFO", *, stream=None) -> logging.Logger:
    """Configure structured package logger writing to stderr by default."""
    logger = logging.getLogger("win_input_sim")
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(numeric_level)
    if not logger.handlers:
        handler = logging.StreamHandler(stream or sys.stderr)
        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%H:%M:%S",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    else:
        for h in logger.handlers:
            h.setLevel(numeric_level)
    return logger
