"""Filesystem layout for TiebaManager Python port.

The original MFC application stores its data next to the executable:

    <app>/options.xml                 global options
    <app>/Option/<plan>.xml           scan plans
    <app>/User/<user>/options.xml     per-user options
    <app>/User/<user>/ck.xml          cookie
    <app>/User/<user>/cache.xml       scan cache (ignored ids, reply counts, ...)
    <app>/ImageCache/                 downloaded image files
    <app>/tb.db                       SQLite image info database
    <app>/Log/                        saved logs
    <app>/plugins/                    Python plugins (plugins.json stores enabled flags)

This module keeps the same layout so an existing installation can be migrated
by copying those files into the data directory used by the Python port.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def default_data_root() -> Path:
    """Return the default data directory.

    Priority:
      1. ``TIEBA_MANAGER_DATA`` environment variable
      2. directory of the frozen executable (PyInstaller/Nuitka)
      3. the project root (``python_port``) next to this package
    """
    env = os.environ.get("TIEBA_MANAGER_DATA")
    if env:
        return Path(env).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # python_port/ (the project root next to this package)
    return Path(__file__).resolve().parents[1]


class Paths:
    """Resolves all config / cache paths below a data root."""

    def __init__(self, root: str | os.PathLike[str] | None = None):
        self.root = Path(root).resolve() if root else default_data_root()
        self.options_dir = self.root / "Option"
        self.global_config = self.root / "options.xml"
        self.users_dir = self.root / "User"
        self.image_cache_dir = self.root / "ImageCache"
        self.db_path = self.root / "tb.db"
        self.log_dir = self.root / "Log"
        self.plugin_dir = self.root / "plugins"

    # ---- per user -----------------------------------------------------
    def user_dir(self, user_name: str) -> Path:
        return self.users_dir / user_name

    def user_config(self, user_name: str) -> Path:
        return self.user_dir(user_name) / "options.xml"

    def cookie_path(self, user_name: str) -> Path:
        return self.user_dir(user_name) / "ck.xml"

    def cache_path(self, user_name: str) -> Path:
        return self.user_dir(user_name) / "cache.xml"

    # ---- plans --------------------------------------------------------
    def plan_path(self, plan_name: str) -> Path:
        return self.options_dir / f"{plan_name}.xml"

    def list_users(self) -> list[str]:
        if not self.users_dir.is_dir():
            return []
        result = []
        for entry in sorted(self.users_dir.iterdir()):
            if entry.is_dir() and (entry / "ck.xml").exists():
                result.append(entry.name)
        return result

    def list_plans(self) -> list[str]:
        if not self.options_dir.is_dir():
            return []
        return sorted(p.stem for p in self.options_dir.glob("*.xml"))

    def ensure_dirs(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.options_dir.mkdir(parents=True, exist_ok=True)
        self.users_dir.mkdir(parents=True, exist_ok=True)
        self.image_cache_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.plugin_dir.mkdir(parents=True, exist_ok=True)
