"""TiebaCore: wires config, network, rules, scanner, operator and helpers."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Optional

from ..api import TiebaApi
from ..config.manager import ConfigManager
from ..models import (
    D2F_RET_ADDED,
    D2F_RET_ERROR,
    D2F_RET_TIME_OUT,
    D2F_TAG_NEXT,
    RULE_TYPE_CHECK_D2F,
    Operation,
    TBObject,
)
from ..paths import Paths
from .checker import RuleChecker
from .db import ImageDb
from .events import CoreEvents
from .imagecache import ImageCache
from .links import LinkHandler
from .operator import Operator
from .scanner import Scanner, normalize_page_spec, parse_page_spec

LOG = logging.getLogger(__name__)


class TiebaCore:
    def __init__(self, paths: Optional[Paths] = None, cfg: Optional[ConfigManager] = None) -> None:
        self.paths = paths or Paths()
        self.cfg = cfg or ConfigManager(self.paths)
        self.events = CoreEvents()

        self.image_db = ImageDb(self.paths.db_path)
        self.image_cache = ImageCache(
            self.paths.image_cache_dir,
            db=self.image_db,
            data_root=self.paths.root,
        )
        self.image_cache._log_sink = self.events.log
        self.image_cache.base_dirs.insert(0, str(self.paths.root))

        self.api = TiebaApi(timeout=20.0)
        self.checker = RuleChecker(self.cfg, self.image_cache)
        self.operator = Operator(self.cfg, self.api, self.events)
        self.scanner = Scanner(self.cfg, self.api, self.checker, self.operator, self.events)
        self.links = LinkHandler(self.cfg, self.api, self.operator, self.events)

        # D2F checks go through the API unless a caller/UI overrides the hook
        self.events.on_check_d2f = self.api.get_user_anti_day

        self._started = False
        self._config_loaded = False
        self._maint_stop = threading.Event()
        self._maint_thread: Optional[threading.Thread] = None
        self._save_lock = threading.RLock()

        # ---- UI-injected hooks (C++ g_pMainWnd callbacks) ----------------
        # Timer tick only runs after a forum has been confirmed (C++
        # ``if (m_confirmButton.IsWindowEnabled()) return;``).  The default
        # keeps the core usable standalone (tests, headless tools).
        self.is_forum_confirmed: Callable[[], bool] = lambda: True
        # C++ calls ``m_settingDlg->m_blackListRulesPage->setRuleD2Y`` when
        # black-list D2F bookkeeping advances; the UI marshals this to the GUI
        # thread because maintenance runs in a worker thread here.
        self.on_rule_d2y: Optional[Callable[[str, str], None]] = None
        # Update check seam: ``update_checker(silent) -> (status, depend_files)``
        # with status in {"", "has_update", "need_restart"}; the matching
        # callback receives the same pair (C++ g_postUpdateInfoEvent).
        self.update_checker: Optional[Callable[[bool], Any]] = None
        self.update_info_callback: Optional[Callable[[str, list], None]] = None

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def load_config(self) -> None:
        self.cfg.load_all()
        self._config_loaded = True

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self.apply_cookie()
        self.operator.start()
        self._maint_stop.clear()
        self._maint_thread = threading.Thread(
            target=self._maintenance_loop, name="tbm-maintenance", daemon=True
        )
        self._maint_thread.start()

    def shutdown(self) -> None:
        if not self._started:
            self.save_all()
            return
        self._started = False
        try:
            self.scanner.stop()
        except Exception:
            pass
        t = self.scanner._scan_thread
        if t is not None and t.is_alive():
            t.join(timeout=5.0)
        self._maint_stop.set()
        if self._maint_thread is not None:
            self._maint_thread.join(timeout=3.0)
        try:
            self.operator.stop()
        except Exception:
            pass
        self.save_all()
        try:
            self.api.close()
        except Exception:
            pass
        try:
            self.image_db.close()
        except Exception:
            pass

    def apply_cookie(self) -> None:
        self.api.set_cookie(self.cfg.cookie.cookie)

    def save_all(self) -> None:
        with self._save_lock:
            try:
                self.cfg.save_all()
            except Exception:
                LOG.exception("failed to save configuration")

    # ------------------------------------------------------------------
    # maintenance (C++ OnTimer)
    # ------------------------------------------------------------------
    def _maintenance_loop(self) -> None:
        # C++ SetTimer(0, 24 * 60 * 60 * 1000, NULL): once every 24 hours.
        while not self._maint_stop.wait(24 * 60 * 60):
            try:
                self.run_maintenance()
            except Exception:
                LOG.exception("maintenance failed")

    def _run_update_check(self) -> tuple[str, list]:
        checker = self.update_checker
        if checker is None:
            return "", []
        try:
            result = checker(True)
        except Exception:
            LOG.exception("update check failed")
            return "", []
        if isinstance(result, tuple):
            status = str(result[0] or "") if len(result) >= 1 else ""
            deps = result[1] if len(result) >= 2 and result[1] is not None else []
            try:
                deps = list(deps)
            except TypeError:
                deps = []
        else:
            status = str(result or "")
            deps = []
        if status in ("has_update", "UPDATE_HAS_UPDATE", "UPDATE_HAS_UPDATE"):
            return "has_update", deps
        if status in ("need_restart", "UPDATE_NEED_RESTART"):
            return "need_restart", deps
        return "", deps

    def run_maintenance(self) -> None:
        # C++ CTiebaManagerDlg::OnTimer: 未确认贴吧时跳过整次定时器
        try:
            confirmed = bool(self.is_forum_confirmed())
        except Exception:
            confirmed = True
        if not confirmed:
            return

        # 清除封禁缓存
        try:
            self.cfg.cache.banned_user.clear()
        except Exception:
            pass

        # 清理 30 天未查询的数据库内容（无论条数都输出日志）
        n_deleted = 0
        try:
            n_deleted = self.image_db.delete_older_than(30)
        except Exception:
            LOG.exception("db cleanup failed")
        try:
            n_deleted = int(n_deleted)
        except (TypeError, ValueError):
            n_deleted = 0
        self.events.log(
            f"<font color=green>30 天未查询的数据库数据：已删除 {n_deleted} 条</font>"
        )

        # 定期保存缓存（C++ SaveCurrentUserConfig：仅当前账号）
        try:
            self.cfg.save_user()
        except Exception:
            LOG.exception("failed to save current user config")

        # 如果设置了自动更新，每天检查一次
        if self.cfg.global_config.auto_update:
            has_update, depend_files = self._run_update_check()
            callback = self.update_info_callback
            if callback is not None:
                try:
                    callback(has_update, depend_files)
                except Exception:
                    LOG.exception("update info callback failed")

        # 定期校验用户封禁状态
        try:
            if self.cfg.plan.aced_black_check_ban:
                self.add_user_d2f_check()
        except Exception:
            LOG.exception("auto d2f check failed")

    # ------------------------------------------------------------------
    # scanning
    # ------------------------------------------------------------------
    def start_scan(self, page_spec: str) -> None:
        page_spec = normalize_page_spec(page_spec)
        self.cfg.global_config.scan_page = page_spec
        self.scanner.start(page_spec)

    def stop_scan(self) -> None:
        self.scanner.stop()

    def is_scanning(self) -> bool:
        return self.scanner.is_scanning()

    # ------------------------------------------------------------------
    # D2F batch check (C++ CTiebaManagerDlg::addUserD2fCheck)
    # ------------------------------------------------------------------
    def _d2f_op(self, portrait: str) -> Operation:
        return Operation(obj=TBObject(), rule_name=portrait, rule_type=RULE_TYPE_CHECK_D2F)

    def add_user_d2f_check(
        self,
        total_check_num: int = 25,
        on_rule_d2y=None,
    ) -> None:
        log = self.events.log
        rules = self.cfg.plan.black_list_rules
        cb = on_rule_d2y if on_rule_d2y is not None else self.on_rule_d2y
        log(f"<font color=green>添加个人信息校验{total_check_num}</font>")
        total_users = len(rules)
        if 0 < total_users <= total_check_num:
            for info in rules:
                self.operator.add_confirm(self._d2f_op(info.portrait))
            log(f"<font color=green>添加完毕，共添加{total_users}</font>")
            return

        need = total_check_num
        state = 0  # 0 未开始 1 开始添加 2 等待添加TAG 3 完成

        # 第一轮，优先空白/抽风记录
        for info in rules:
            if (
                D2F_RET_TIME_OUT in info.day2_free
                or D2F_RET_ERROR in info.day2_free
                or info.day2_free == ""
            ):
                self.operator.add_confirm(self._d2f_op(info.portrait))
                info.day2_free = D2F_RET_ADDED
                need -= 1
            if need == 0:
                state = 3
                need = -1
                break

        if state != 3:
            # 搜索是否存在起点
            for info in rules:
                if state == 0 and D2F_TAG_NEXT in info.day2_free:
                    state = 1
                    info.day2_free = info.day2_free.replace(D2F_TAG_NEXT, "")
                    if cb is not None:
                        cb(info.portrait, info.day2_free)
                if state == 1:
                    self.operator.add_confirm(self._d2f_op(info.portrait))
                    need -= 1
                if need == 0:
                    state = 2
                    need = -1
                elif need == -1:
                    info.day2_free = D2F_TAG_NEXT + info.day2_free
                    state = 3
                    if cb is not None:
                        cb(info.portrait, info.day2_free)
                    break

        if state != 3:
            if state == 0:
                state = 1
            for info in rules:
                if state == 1:
                    self.operator.add_confirm(self._d2f_op(info.portrait))
                    need -= 1
                if need == 0:
                    state = 2
                    need = -1
                elif need == -1:
                    info.day2_free = D2F_TAG_NEXT + info.day2_free
                    state = 3
                    break
        log(f"<font color=green>添加完毕，共添加{total_check_num}</font>")

    # ------------------------------------------------------------------
    # misc helpers
    # ------------------------------------------------------------------
    def handle_link(self, url: str) -> bool:
        return self.links.handle(url)

    def check_login(self) -> tuple[bool, str]:
        self.apply_cookie()
        return self.api.check_login()

    def clear_scan_cache(self) -> None:
        self.cfg.cache.clear_scan_cache()
        self.save_all()

    def forum_endpoint(self):
        return self.operator._endpoint()
