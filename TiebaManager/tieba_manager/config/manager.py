"""ConfigManager: owns all configuration objects and persistence logic."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Callable, Optional

from ..paths import Paths
from .schema import CookieConfig, GlobalConfig, PlanConfig, UserCache, UserConfig

DEFAULT_USER = "[NULL]"
DEFAULT_PLAN = "默认"


class ConfigManager:
    def __init__(self, paths: Optional[Paths] = None):
        self.paths = paths or Paths()
        self.global_config = GlobalConfig()
        self.user_name: str = DEFAULT_USER
        self.user_config = UserConfig()
        self.plan = PlanConfig()
        self.cookie = CookieConfig()
        self.cache = UserCache()
        # Port of g_postSetCurrentUserEvent listeners (called after a user has
        # been loaded / switched to).  The main window registers one to refresh
        # the forum edit box and title whenever the active account changes.
        self._user_switched_listeners: list[Callable[[str], None]] = []

    # ------------------------------------------------------------------
    # user switch listeners
    # ------------------------------------------------------------------
    def add_user_switched_listener(self, callback: Callable[[str], None]) -> None:
        if callback not in self._user_switched_listeners:
            self._user_switched_listeners.append(callback)

    def remove_user_switched_listener(self, callback: Callable[[str], None]) -> None:
        try:
            self._user_switched_listeners.remove(callback)
        except ValueError:
            pass

    def _notify_user_switched(self, name: str) -> None:
        for callback in list(self._user_switched_listeners):
            try:
                callback(name)
            except Exception:
                import logging

                logging.getLogger(__name__).exception("user switch listener failed")

    # ------------------------------------------------------------------
    # Loading / saving
    # ------------------------------------------------------------------
    def load_all(self) -> None:
        self.paths.ensure_dirs()
        self.global_config = GlobalConfig.load(self.paths.global_config)
        user = self.global_config.current_user
        if self._is_valid_user(user):
            self._load_user(user)
        else:
            self.global_config.current_user = DEFAULT_USER
            self.user_name = DEFAULT_USER
            self.user_config = UserConfig()
            self.plan = PlanConfig()
            self.cookie = CookieConfig()
            self.cache = UserCache()
            # Match C++ SetCurrentUser(): listeners are notified even when
            # falling back to the default ([NULL]) account.
            self._notify_user_switched(DEFAULT_USER)

    def _is_valid_user(self, name: str) -> bool:
        if not name or name == DEFAULT_USER or name == "[NULL]":
            return False
        # guard against path traversal
        if any(ch in name for ch in '\\/:*?"<>|'):
            return False
        return self.paths.cookie_path(name).is_file()

    def has_user(self) -> bool:
        return self.user_name != DEFAULT_USER and self._is_valid_user(self.user_name)

    def _load_user(self, name: str) -> None:
        self.user_name = name
        self.global_config.current_user = name
        self.user_config = UserConfig.load(self.paths.user_config(name))
        plan_path = self.paths.plan_path(self.user_config.plan)
        self.plan = PlanConfig.load(plan_path)
        self.cookie = CookieConfig.load(self.paths.cookie_path(name))
        self.cache = UserCache.load(self.paths.cache_path(name))
        # Port of g_postSetCurrentUserEvent (always fired, even for [NULL]).
        self._notify_user_switched(name)

    def save_global(self) -> bool:
        self.global_config.current_user = self.user_name
        return self.global_config.save(self.paths.global_config)

    def save_user(self) -> bool:
        if not self.has_user():
            return False
        d = self.paths.user_dir(self.user_name)
        d.mkdir(parents=True, exist_ok=True)
        self.user_config.save(self.paths.user_config(self.user_name))
        self.cookie.save(self.paths.cookie_path(self.user_name))
        self.cache.save(self.paths.cache_path(self.user_name))
        return True

    def save_plan(self) -> bool:
        if not self.has_user():
            return False
        self.paths.options_dir.mkdir(parents=True, exist_ok=True)
        # keep user config pointing to the current plan name
        self.user_config.save(self.paths.user_config(self.user_name))
        return self.plan.save(self.paths.plan_path(self.user_config.plan))

    def save_all(self) -> None:
        self.save_global()
        if self.has_user():
            self.save_user()
            self.save_plan()

    # ------------------------------------------------------------------
    # Users
    # ------------------------------------------------------------------
    def list_users(self) -> list[str]:
        return self.paths.list_users()

    def switch_user(self, name: str) -> bool:
        if name == DEFAULT_USER or name == "[NULL]":
            if self.has_user():
                self.save_user()
                self.save_plan()
            self.user_name = DEFAULT_USER
            self.global_config.current_user = DEFAULT_USER
            self.user_config = UserConfig()
            self.plan = PlanConfig()
            self.cookie = CookieConfig()
            self.cache = UserCache()
            self.save_global()
            self._notify_user_switched(DEFAULT_USER)
            return True
        if not self._is_valid_user(name):
            return False
        if self.has_user():
            self.save_user()
            self.save_plan()
        self._load_user(name)
        self.save_global()
        return True

    def create_user(self, name: str, cookie: str = "") -> bool:
        if not name or any(ch in name for ch in '\\/:*?"<>|'):
            return False
        self.paths.user_dir(name).mkdir(parents=True, exist_ok=True)
        if not self.paths.cookie_path(name).exists():
            CookieConfig(cookie).save(self.paths.cookie_path(name))
        if self.has_user():
            self.save_user()
            self.save_plan()
        self._load_user(name)
        self.save_global()
        return True

    def delete_user(self, name: str) -> bool:
        if name == self.user_name:
            return False
        d = self.paths.user_dir(name)
        if not d.is_dir():
            return False
        try:
            shutil.rmtree(d)
            return True
        except OSError:
            return False

    # ------------------------------------------------------------------
    # Plans
    # ------------------------------------------------------------------
    def list_plans(self) -> list[str]:
        return self.paths.list_plans()

    def load_plan_file(self, plan_name: str) -> PlanConfig:
        return PlanConfig.load(self.paths.plan_path(plan_name))

    def apply_plan(self, plan_name: str, plan: Optional[PlanConfig] = None) -> None:
        """Make ``plan_name`` the active plan (optionally with new content)."""
        self.user_config.plan = plan_name
        self.plan = plan if plan is not None else self.load_plan_file(plan_name)

    def save_plan_as(self, plan_name: str, plan: PlanConfig) -> bool:
        self.paths.options_dir.mkdir(parents=True, exist_ok=True)
        ok = plan.save(self.paths.plan_path(plan_name))
        if self.has_user():
            self.user_config.save(self.paths.user_config(self.user_name))
        return ok

    def rename_plan(self, old_name: str, new_name: str) -> bool:
        if not new_name or any(ch in new_name for ch in '\\/:*?"<>|'):
            return False
        old_path = self.paths.plan_path(old_name)
        new_path = self.paths.plan_path(new_name)
        if not old_path.is_file() or new_path.exists():
            return False
        try:
            old_path.rename(new_path)
        except OSError:
            return False
        if self.user_config.plan == old_name:
            self.user_config.plan = new_name
            if self.has_user():
                self.user_config.save(self.paths.user_config(self.user_name))
        return True

    def delete_plan(self, plan_name: str) -> bool:
        p = self.paths.plan_path(plan_name)
        if not p.is_file():
            return False
        try:
            p.unlink()
            return True
        except OSError:
            return False

    # ------------------------------------------------------------------
    def set_cookie(self, cookie: str) -> None:
        self.cookie.cookie = cookie.strip()

    def clear_scan_cache(self) -> None:
        self.cache.clear_scan_cache()
