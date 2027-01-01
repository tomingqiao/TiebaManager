"""Headless core engine package."""

from __future__ import annotations

from typing import Any

__all__ = ["TiebaCore"]


def __getattr__(name: str) -> Any:
    if name == "TiebaCore":
        from .engine import TiebaCore

        return TiebaCore
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
