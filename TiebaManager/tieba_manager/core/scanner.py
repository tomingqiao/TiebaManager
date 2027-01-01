"""Port of TBMScan.cpp -- periodic thread / post / lzl scanner."""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

from ..models import (
    RULE_TYPE_ILLEGA_RULE,
    Operation,
    PostInfo,
    ThreadInfo,
)
from ..utils import format_yyyymmdd, html_escape

LOG = logging.getLogger(__name__)


def parse_page_spec(spec: str) -> tuple[int, int]:
    """Parse the main window page range ("1", "3", "2-5")."""
    spec = (spec or "").strip()
    parts = spec.split("-")
    if len(parts) == 2:
        try:
            start, end = int(parts[0]), int(parts[1])
        except ValueError:
            return 1, 1
        if start < 1 or end < 1 or start >= end:
            return 1, 1
        return start, end
    try:
        page = int(spec)
    except ValueError:
        page = 1
    if page < 1:
        page = 1
    return page, page


def normalize_page_spec(spec: str) -> str:
    start, end = parse_page_spec(spec)
    return f"{start}-{end}" if start != end else str(start)


class Scanner:
    """C++ ``CTBMScan``."""

    def __init__(self, cfg, api, checker, operator, events) -> None:
        self.cfg = cfg
        self.api = api
        self.checker = checker
        self.operator = operator
        self.events = events
        self._scan_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._last_scan_time = ""
        self._threads: list[ThreadInfo] = []
        self._thread_index = 0
        self._state_lock = threading.RLock()
        self._no_new_reply = True
        self._stop_event.set()

    # ------------------------------------------------------------------
    def is_scanning(self) -> bool:
        t = self._scan_thread
        return t is not None and t.is_alive()

    def start(self, page_spec: str) -> None:
        self.stop()
        t = self._scan_thread
        if t is not None and t.is_alive():
            t.join(timeout=10.0)
        self._scan_thread = threading.Thread(
            target=self._scan_thread_main, args=(page_spec,), name="tbm-scan", daemon=True
        )
        self._scan_thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    # ------------------------------------------------------------------
    def _scan_thread_main(self, page_spec: str) -> None:
        events = self.events
        try:
            if not events.on_scan_thread_start():
                return
        except Exception:
            LOG.exception("on_scan_thread_start failed")
        self._stop_event.clear()
        try:
            self.events.fire_extra("scan_thread_start")
            self._scan_loop(page_spec)
        except Exception:
            LOG.exception("scan thread crashed")
        finally:
            self._stop_event.set()
            try:
                events.on_scan_thread_end()
                events.fire_extra("scan_thread_end")
            except Exception:
                pass

    def _scan_loop(self, page_spec: str) -> None:
        cfg = self.cfg
        api = self.api
        events = self.events
        page_s, page_e = parse_page_spec(page_spec)

        while not self._stop_event.is_set():
            for i_page in range(page_s, page_e + 1):
                if self._stop_event.is_set():
                    break

                # 记录扫描时间
                today = format_yyyymmdd()
                if self._last_scan_time == "":
                    self._last_scan_time = today
                elif self._last_scan_time != today:
                    self._last_scan_time = today
                    events.log(f"<font color=#FE007F>========{today}========</font>")

                pass_once = True
                try:
                    pass_once = events.on_scan_once_start()
                    events.fire_extra("scan_once_start", i_page)
                except Exception:
                    pass_once = True
                if not pass_once:
                    self._fire_scan_once_end()
                    continue

                start_time = time.monotonic()
                plan = cfg.plan

                # 开始扫描
                if not plan.brief_log:
                    events.log(f"<font color=green>开始扫描：第 {i_page} 页</font>")

                # 获取主题列表（C++ 的 ignoreThread = (page-1)*50 换算后 pn 就是 page）
                forum_name = cfg.user_config.forum_name
                result = api.get_threads(forum_name, i_page, rn=50)
                if result is None:
                    if self._stop_event.is_set():
                        break
                    if not cfg.plan.brief_log:
                        events.log("<font color=red>获取主题列表失败，稍后重新开始本轮</font>")
                    # goto ScanDelay
                    self._fire_scan_once_end()
                    self._delay()
                    continue

                if result.fid:
                    self.operator.set_forum(result.fid, result.forum_name or forum_name)
                    try:
                        cfg.user_config.forum_name = result.forum_name or forum_name
                    except Exception:
                        pass

                with self._state_lock:
                    self._threads = list(result.threads)
                if result.total_page:
                    # kept for diagnostics / tools; C++ relies on GetPosts page count
                    pass

                cache = cfg.cache
                # 扫描主题
                for thread in self._threads:
                    if self._stop_event.is_set():
                        break
                    try:
                        tid_int = int(thread.tid)
                    except (TypeError, ValueError):
                        continue
                    if tid_int not in cache.runtime_ignored_tid:
                        chk = self.checker.check_thread(thread)
                        if chk is not None:
                            op = Operation(
                                obj=thread,
                                title=thread.title,
                                rule_name=chk.rule_name,
                                rule_type=chk.rule_type,
                                force_to_confirm=chk.force_to_confirm,
                                pos=chk.pos,
                                length=chk.length,
                            )
                            self.operator.add_confirm(op)
                            events.log(
                                f'<a href="https://tieba.baidu.com/p/{thread.tid}">'
                                f"{html_escape(thread.title)}</a>{chk.msg}"
                            )
                            cache.runtime_ignored_tid.add(tid_int)

                # 扫描帖子
                with self._state_lock:
                    self._no_new_reply = True
                if not cfg.plan.only_scan_title:
                    pass_all = True
                    try:
                        pass_all = events.on_pre_scan_all_threads()
                    except Exception:
                        pass_all = True
                    if pass_all:
                        thread_count = max(1, int(cfg.plan.thread_count))
                        with self._state_lock:
                            self._thread_index = 0
                        workers: list[threading.Thread] = []
                        for i in range(thread_count):
                            w = threading.Thread(
                                target=self._scan_post_thread,
                                args=(i,),
                                name=f"tbm-scan-post-{i}",
                                daemon=True,
                            )
                            workers.append(w)
                            w.start()
                        for w in workers:
                            w.join()

                # 结束扫描
                if not cfg.plan.brief_log:
                    elapsed = time.monotonic() - start_time
                    suffix = "，没有发现新帖子" if self._no_new_reply else ""
                    events.log(
                        f"<font color=green>本轮(页)扫描结束，用时{elapsed:.3f}秒{suffix}</font>"
                    )
                if i_page != page_e:
                    self._fire_scan_once_end()

            self._fire_scan_once_end()
            self._delay()

        self._stop_event.set()
        if not cfg.plan.brief_log:
            events.log("<font color=green>扫描结束</font>")

    def _fire_scan_once_end(self) -> None:
        try:
            self.events.on_scan_once_end()
            self.events.fire_extra("scan_once_end")
        except Exception:
            pass

    def _delay(self) -> None:
        # 延时（每 100ms 检查停止标志）
        events = self.events
        try:
            events.emit_state("延时中")
        except Exception:
            pass
        interval = max(0, int(self.cfg.plan.scan_interval))
        self._stop_event.wait(interval)

    # ------------------------------------------------------------------
    # post scanning worker
    # ------------------------------------------------------------------
    def _next_thread(self) -> Optional[ThreadInfo]:
        with self._state_lock:
            if self._stop_event.is_set() or self._thread_index >= len(self._threads):
                return None
            thread = self._threads[self._thread_index]
            self._thread_index += 1
            return thread

    def _scan_post_thread(self, thread_id: int) -> None:
        events = self.events
        cfg = self.cfg
        cache = cfg.cache
        try:
            while not self._stop_event.is_set():
                thread = self._next_thread()
                if thread is None:
                    break
                try:
                    tid = int(thread.tid)
                except (TypeError, ValueError):
                    continue
                if tid in cache.deleted_tid:
                    continue

                # 判断是否有历史回复
                history_it = cache.reply.get(tid)
                has_history_reply = history_it is not None
                if (
                    has_history_reply
                    and thread.reply == history_it
                    and thread.last_author == cache.last_author.get(tid)
                ):
                    # 无新回复，跳过
                    cache.reply[tid] = thread.reply
                    continue

                with self._state_lock:
                    self._no_new_reply = False

                # g_preScanThreadEvent (trusted threads ⇒ pass = FALSE)
                try:
                    if not events.on_pre_scan_thread(thread_id, thread):
                        continue
                    if not self.checker.pre_scan_thread(thread):
                        continue
                except Exception:
                    LOG.exception("pre_scan_thread listener failed")
                try:
                    events.on_thread_state(thread_id, f"{thread.tid} {thread.title}")
                except Exception:
                    pass

                # 获取第一页
                first = self.api.get_posts(thread.tid, 1, rn=30, comment_rn=5)
                if not first.ok:
                    if not cfg.plan.brief_log:
                        events.log(
                            f'<a href="https://tieba.baidu.com/p/{thread.tid}">'
                            f"{thread.title}</a> "
                            "<font color=red>获取贴子列表失败，暂时跳过</font>"
                        )
                    continue

                page_count = max(1, int(first.page_count))
                last = None
                res = self._scan_post_page(thread, 1, has_history_reply, 0, thread_id)
                if page_count > 1 and not self._stop_event.is_set():
                    last = self.api.get_posts(thread.tid, page_count, rn=30, comment_rn=5)
                    res = self._scan_post_page_with_result(
                        thread, page_count, has_history_reply, 0, thread_id, last
                    )

                # 记录历史回复
                if res:
                    cache.reply[tid] = thread.reply
                    cache.last_author[tid] = thread.last_author
        except Exception:
            LOG.exception("scan post thread failed")
        finally:
            try:
                events.on_thread_state(thread_id, "线程结束")
                events.fire_extra("scan_post_thread_end", thread_id)
            except Exception:
                pass

    # ------------------------------------------------------------------
    def _scan_post_page(
        self, thread: ThreadInfo, page: int, has_history_reply: bool, scaned_count: int, thread_id: int
    ) -> bool:
        result = self.api.get_posts(thread.tid, page, rn=30, comment_rn=5)
        return self._scan_post_page_with_result(
            thread, page, has_history_reply, scaned_count, thread_id, result
        )

    def _scan_post_page_with_result(
        self,
        thread: ThreadInfo,
        page: int,
        has_history_reply: bool,
        scaned_count: int,
        thread_id: int,
        result,
    ) -> bool:
        events = self.events
        cfg = self.cfg
        cache = cfg.cache

        try:
            if not events.on_scan_post_page(thread_id, thread, page):
                return False
        except Exception:
            LOG.exception("on_scan_post_page failed")
        try:
            events.on_thread_state(thread_id, f"{thread.tid}:{page} {thread.title}")
            events.fire_extra("scan_post_page", thread, page)
        except Exception:
            pass

        if not result.ok:
            reason = "超时" if result.error == "-65536" else "可能已被删"
            events.log(
                f'<a href="https://tieba.baidu.com/p/{thread.tid}">{thread.title}</a> '
                f"<font color=red>获取贴子列表失败({reason})，暂时跳过</font>"
            )
            return False

        if result.fid:
            self.operator.set_forum(result.fid)

        # 扫描帖子
        for post in result.posts:
            if self._stop_event.is_set():
                return False
            try:
                pid = int(post.pid)
            except (TypeError, ValueError):
                pid = 0
            if pid not in cache.runtime_ignored_pid:
                chk = self.checker.check_post(post)
                if chk is not None:
                    op = Operation(
                        obj=post,
                        title=thread.title,
                        rule_name=chk.rule_name,
                        rule_type=chk.rule_type,
                        force_to_confirm=chk.force_to_confirm,
                        pos=chk.pos,
                        length=chk.length,
                    )
                    self.operator.add_confirm(op)
                    events.log(
                        f'<a href="https://tieba.baidu.com/p/{thread.tid}">'
                        f"{html_escape(thread.title)}</a> {post.floor}楼{chk.msg}"
                    )
                    cache.runtime_ignored_pid.add(pid)

        # 扫描楼中楼
        for lzl in result.lzls:
            if self._stop_event.is_set():
                return False
            chk = self.checker.check_lzl(lzl)
            if chk is not None:
                try:
                    cid = int(lzl.cid)
                except (TypeError, ValueError):
                    cid = 0
                if cid not in cache.runtime_ignored_lzl_id:
                    op = Operation(
                        obj=lzl,
                        title=thread.title,
                        rule_name=chk.rule_name,
                        rule_type=chk.rule_type,
                        force_to_confirm=chk.force_to_confirm,
                        pos=chk.pos,
                        length=chk.length,
                    )
                    self.operator.add_confirm(op)
                    events.log(
                        f'<a href="https://tieba.baidu.com/p/{thread.tid}">'
                        f"{html_escape(thread.title)}</a> {lzl.floor}楼回复{chk.msg}"
                    )
                    cache.runtime_ignored_lzl_id.add(cid)

        # 递归扫描上一页
        if not has_history_reply:
            scaned_count += 1
            if scaned_count < int(cfg.plan.scan_page_count):
                page -= 1
                if page < 2:
                    return True
                return self._scan_post_page(thread, page, False, scaned_count, thread_id)
        return True
