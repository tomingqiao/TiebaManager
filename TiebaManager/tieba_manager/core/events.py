"""Callback hub between the headless core (scanner / operator / links) and UI.

The C++ code base uses global event objects (``TBMCoreEvents.h``) whose
listeners receive mutable references (``BOOL& pass`` etc.).  Python listeners
return values instead, which keeps the call sites compact while preserving the
same set of extension points (used by the UI and by the plugin API).
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from ..models import Operation, PostInfo, TBObject, ThreadInfo


class CoreEvents:
    """Mutable collection of hooks.  Every hook has a harmless default."""

    def __init__(self) -> None:
        # ---- logging / queues / state ----
        self.on_log: Callable[[str], None] = lambda html: None
        self.on_confirm_queue_change: Callable[[int], None] = lambda size: None
        self.on_operate_queue_change: Callable[[int], None] = lambda size: None
        # state strings used for the main window status bar: 待机中 / 扫描主题中 /
        # 扫描帖子中 / 延时中
        self.on_state: Callable[[str], None] = lambda state: None

        # ---- scanner events ----
        # return False to abort the scan at that point (C++ ``pass = FALSE``)
        self.on_scan_thread_start: Callable[[], bool] = lambda: True
        self.on_scan_thread_end: Callable[[], None] = lambda: None
        self.on_scan_once_start: Callable[[], bool] = lambda: True
        self.on_scan_once_end: Callable[[], None] = lambda: None
        self.on_pre_scan_all_threads: Callable[[], bool] = lambda: True
        # state list management for the configured number of worker threads
        self.on_reset_thread_states: Callable[[int], None] = lambda count: None
        self.on_thread_state: Callable[[int, str], None] = lambda thread_id, text: None
        # called for each thread before its posts are downloaded; return False
        # to skip (trusted threads) -- C++ g_preScanThreadEvent
        self.on_pre_scan_thread: Callable[[int, ThreadInfo], bool] = lambda thread_id, thread: True
        # called before a post page is requested; return False to skip it
        self.on_scan_post_page: Callable[[int, ThreadInfo, int], bool] = lambda thread_id, thread, page: True
        self.on_scan_thread_state_clear: Callable[[], None] = lambda: None

        # ---- operate events ----
        # Blocking confirmation request.  Returns (accepted, rule_type).
        # ``rule_type`` may be changed by the dialog (e.g. to IGNORE_TID /
        # IGNORE_POR / CANCEL_DEL_LZ / DELETE_ONLY / BAN_DIRECTLY).
        self.on_confirm: Callable[[Operation, int], tuple[bool, int]] = (
            lambda op, rule_type: (False, rule_type)
        )
        self.on_pre_operate: Callable[[Operation], bool] = lambda op: True
        self.on_pre_ban: Callable[[Operation], bool] = lambda op: True
        self.on_pre_defriend: Callable[[Operation], bool] = lambda op: True
        self.on_pre_delete: Callable[[Operation], bool] = lambda op: True
        self.on_post_ban: Callable[[Operation, bool], None] = lambda op, ok: None
        self.on_post_defriend: Callable[[Operation, bool], None] = lambda op, ok: None
        self.on_post_delete: Callable[[Operation, bool], None] = lambda op, ok: None
        self.on_post_d2y: Callable[[str, str], None] = lambda portrait, d2f: None
        self.on_play_sound: Callable[[str], None] = lambda name: None
        # D2F ("day to free") check, returns (code, d2f_text, user_name).
        # code semantics: >=0 days to free (0 == normal), -1 timeout, -2 error,
        # -3 account deleted.  Default reports an error.
        self.on_check_d2f: Callable[[str], tuple[int, str, str]] = lambda portrait: (
            -2,
            "[百度抽风/参数错误]",
            "",
        )

        # ---- plugin / extra listeners: name -> list of callables ----
        self._extra: dict[str, list[Callable[..., Any]]] = {}

    # ------------------------------------------------------------------
    # Generic listener support used by the plugin API
    # ------------------------------------------------------------------
    def add_listener(self, name: str, callback: Callable[..., Any]) -> None:
        self._extra.setdefault(name, []).append(callback)

    def remove_listener(self, name: str, callback: Callable[..., Any]) -> None:
        try:
            self._extra.get(name, []).remove(callback)
        except ValueError:
            pass

    def fire_extra(self, name: str, *args: Any) -> list[Any]:
        results = []
        for cb in list(self._extra.get(name, [])):
            try:
                results.append(cb(*args))
            except Exception:  # plugins must never break the core
                import logging

                logging.getLogger(__name__).exception("Plugin listener %s failed", name)
        return results

    # Convenience wrappers that combine the primary hook with extra listeners
    # (extra plugin listeners cannot veto core actions unless documented).
    def log(self, html: str) -> None:
        try:
            self.on_log(html)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("log callback failed")
        self.fire_extra("log", html)

    def emit_state(self, state: str) -> None:
        try:
            self.on_state(state)
        except Exception:
            pass
