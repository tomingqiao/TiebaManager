"""Port of TBMOperate.cpp -- confirmation queue, operation queue and workers."""

from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Optional

from ..api import get_error_text
from ..models import (
    D2F_INT_DELETE,
    D2F_INT_ERROR,
    D2F_RET_TIME_OUT,
    D2F_TAG_TIME,
    RULE_TYPE_BAN_DIRECTLY,
    RULE_TYPE_BLACK_LIST,
    RULE_TYPE_CHECK_D2F,
    RULE_TYPE_DELETE_ONLY,
    RULE_TYPE_IGNORE_POR,
    RULE_TYPE_IGNORE_TID,
    RULE_TYPE_ILLEGA_RULE,
    RULE_TYPE_ILLEGA_RULE_CANCEL_DEL_LZ,
    ObjType,
    Operation,
)
from ..utils import format_yyyymmdd, html_escape

LOG = logging.getLogger(__name__)

_STOP = object()


class Operator:
    """Runs the confirm thread and the operate thread (C++ CTBMOperate)."""

    def __init__(self, cfg, api, events) -> None:
        self.cfg = cfg
        self.api = api
        self.events = events
        self._confirm_queue: "queue.Queue[object]" = queue.Queue()
        self._operate_queue: "queue.Queue[object]" = queue.Queue()
        self._stop_event = threading.Event()
        self._confirm_thread: Optional[threading.Thread] = None
        self._operate_thread: Optional[threading.Thread] = None
        self._started = False
        self._forum_id: str = ""
        self._forum_name: str = ""
        self._user_name: str = ""
        self._state_lock = threading.RLock()

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._stop_event.clear()
        self._confirm_thread = threading.Thread(
            target=self._confirm_loop, name="tbm-confirm", daemon=True
        )
        self._operate_thread = threading.Thread(
            target=self._operate_loop, name="tbm-operate", daemon=True
        )
        self._confirm_thread.start()
        self._operate_thread.start()

    def stop(self) -> None:
        if not self._started:
            return
        self._stop_event.set()
        self._confirm_queue.put(_STOP)
        self._operate_queue.put(_STOP)
        for t in (self._confirm_thread, self._operate_thread):
            if t is not None and t.is_alive():
                t.join(timeout=5.0)
        self._started = False

    def set_forum(self, forum_id: str, forum_name: str = "") -> None:
        with self._state_lock:
            if forum_id:
                self._forum_id = str(forum_id)
            if forum_name:
                self._forum_name = forum_name

    def set_user(self, user_name: str) -> None:
        with self._state_lock:
            self._user_name = str(user_name or "")

    def get_forum_name(self) -> str:
        with self._state_lock:
            return self._forum_name

    def get_forum_id(self) -> str:
        with self._state_lock:
            return self._forum_id

    def get_user_name(self) -> str:
        with self._state_lock:
            return self._user_name

    def _endpoint(self) -> "str | int":
        with self._state_lock:
            if self._forum_id and self._forum_id.isdigit():
                ident: "str | int" = int(self._forum_id)
            else:
                ident = self._forum_name or self.cfg.user_config.forum_name
        # C++ always passes fid; if we only have a name aiotieba resolves it
        return ident or self.cfg.user_config.forum_name

    # ------------------------------------------------------------------
    # queues
    # ------------------------------------------------------------------
    def add_confirm(self, op: Operation) -> None:
        """Port of CTBMOperate::AddConfirm."""
        plan = self.cfg.plan
        if op.rule_type == RULE_TYPE_ILLEGA_RULE and (plan.confirm or op.force_to_confirm):
            self._confirm_queue.put(op)
            self._notify_confirm_size()
        elif op.rule_type == RULE_TYPE_BLACK_LIST and op.force_to_confirm:
            self._confirm_queue.put(op)
            self._notify_confirm_size()
        else:
            self.add_operation(op)

    def add_operation(self, op: Operation) -> None:
        """Port of CTBMOperate::AddOperation."""
        self._operate_queue.put(op)
        self._notify_operate_size()
        try:
            self.events.fire_extra("operation_queued", op)
        except Exception:
            pass

    def _notify_confirm_size(self) -> None:
        try:
            self.events.on_confirm_queue_change(self._confirm_queue.qsize())
            self.events.fire_extra("confirm_queue_change", self._confirm_queue.qsize())
        except Exception:
            pass

    def _notify_operate_size(self) -> None:
        try:
            self.events.on_operate_queue_change(self._operate_queue.qsize())
            self.events.fire_extra("operate_queue_change", self._operate_queue.qsize())
        except Exception:
            pass

    def confirm_queue_size(self) -> int:
        return self._confirm_queue.qsize()

    def operate_queue_size(self) -> int:
        return self._operate_queue.qsize()

    # ------------------------------------------------------------------
    # confirm thread
    # ------------------------------------------------------------------
    def _confirm_loop(self) -> None:
        while True:
            op = self._confirm_queue.get()
            self._notify_confirm_size()
            if op is _STOP:
                break
            try:
                self._process_confirm(op)  # type: ignore[arg-type]
            except Exception:
                LOG.exception("confirm worker failed")
            finally:
                self._confirm_queue.task_done()

    def _process_confirm(self, op: Operation) -> None:
        cfg = self.cfg
        plan = cfg.plan
        cache = cfg.cache
        events = self.events

        if self._confirm_queue.qsize() <= 0:
            # 确认队列为 0 清空临时规则
            cache.temp_ignore_rules.clear()

        # 没有操作
        if op.rule_type == RULE_TYPE_ILLEGA_RULE:
            if not plan.delete and not plan.ban_id and not plan.defriend:
                return
        if op.rule_type == RULE_TYPE_BLACK_LIST:
            if not plan.black_list_ban and not plan.black_list_delete:
                return

        needs_confirm = (
            op.rule_type == RULE_TYPE_ILLEGA_RULE and (plan.confirm or op.force_to_confirm)
        ) or (
            op.rule_type == RULE_TYPE_BLACK_LIST and (plan.black_list_confirm or op.force_to_confirm)
        )
        if needs_confirm:
            res = True  # 是否处理 Flag
            obj = op.obj

            # 是否属于本次确认队列临时忽略规则
            for tid, portrait in list(cache.temp_ignore_rules):
                if tid:
                    if tid == obj.tid:
                        op.rule_type = RULE_TYPE_IGNORE_TID
                        res = False
                elif portrait:
                    if portrait == obj.portrait:
                        op.rule_type = RULE_TYPE_IGNORE_POR
                        res = False

            # 重新查验是否属于黑名单用户
            tmp_note = ""
            if plan.black_list_enable and res:
                if plan.black_list_ban or plan.black_list_delete:
                    for info in plan.black_list_rules:
                        if info.match(obj.author, obj.portrait):
                            op.is_bl_user = True
                            tmp_note = info.note
                            break
            op.confirm_queue_left = self._confirm_queue.qsize()
            op.rule_break_count = int(cache.user_trig_count.get(obj.portrait, 0))

            if not res:
                # 命中临时忽略规则，跳过确认窗口
                pass
            elif (
                plan.black_list_enable
                and (not plan.black_list_confirm)
                and plan.black_list_recheck
                and op.is_bl_user
            ):
                # 黑名单对确认窗口生效
                events.log(
                    f"<font color=pink>用户:{obj.author_show_name} 备注:{tmp_note} "
                    "已在黑名单列表，自动确认处理</font>"
                )
                res = True
            else:
                try:
                    accepted, new_type = events.on_confirm(op, op.rule_type)
                except Exception:
                    LOG.exception("confirm callback failed")
                    accepted, new_type = False, op.rule_type
                op.rule_type = int(new_type)
                res = bool(accepted)
                if self._confirm_queue.qsize() <= 0:
                    cache.temp_ignore_rules.clear()
                try:
                    events.fire_extra("confirm_result", op, res)
                except Exception:
                    pass

            if not res:
                if op.rule_type == RULE_TYPE_IGNORE_TID:
                    events.log(
                        "<font color='#32CD32'>本次确认队列：忽略 </font>"
                        + html_escape(op.title)
                        + "<font color='#32CD32'> 主题帖所有内容</font>"
                    )
                elif op.rule_type == RULE_TYPE_IGNORE_POR:
                    events.log(
                        "<font color='#32CD32'>本次确认队列：忽略 </font>"
                        + html_escape(op.obj.author_show_name)
                        + "<font color='#32CD32'> 作者所有内容</font>"
                    )
                if op.obj.type == ObjType.THREAD:
                    try:
                        cache.ignored_tid.add(int(op.obj.tid))
                    except (TypeError, ValueError):
                        pass
                    events.log(
                        '<font color=green>忽略 </font><a href="https://tieba.baidu.com/p/'
                        + op.obj.tid
                        + '">'
                        + html_escape(op.title)
                        + "</a>"
                    )
                elif op.obj.type == ObjType.POST:
                    post = op.obj
                    try:
                        cache.ignored_pid.add(int(post.pid))
                    except (AttributeError, TypeError, ValueError):
                        pass
                    events.log(
                        '<font color=green>忽略 </font><a href="https://tieba.baidu.com/p/'
                        + post.tid
                        + '">'
                        + html_escape(op.title)
                        + "</a> "
                        + getattr(post, "floor", "")
                        + "楼"
                    )
                elif op.obj.type == ObjType.LZL:
                    lzl = op.obj
                    try:
                        cache.ignored_lzl_id.add(int(lzl.cid))
                    except (AttributeError, TypeError, ValueError):
                        pass
                    events.log(
                        '<font color=green>忽略 </font><a href="https://tieba.baidu.com/p/'
                        + lzl.tid
                        + '">'
                        + html_escape(op.title)
                        + "</a> "
                        + getattr(lzl, "floor", "")
                        + "楼回复"
                    )
                return

        self.add_operation(op)

    # ------------------------------------------------------------------
    # operate thread
    # ------------------------------------------------------------------
    def _operate_loop(self) -> None:
        while True:
            op = self._operate_queue.get()
            self._notify_operate_size()
            if op is _STOP:
                break
            try:
                self._process_operation(op)  # type: ignore[arg-type]
            except Exception:
                LOG.exception("operate worker failed")
            finally:
                self._operate_queue.task_done()

    def _sleep_interval(self) -> None:
        interval = float(self.cfg.plan.delete_interval)
        if interval > 0:
            self._stop_event.wait(interval)

    def _play(self, sound: str) -> None:
        if self.cfg.plan.play_sound:
            try:
                self.events.on_play_sound(sound)
            except Exception:
                pass

    def _process_operation(self, op: Operation) -> None:
        cfg = self.cfg
        plan = cfg.plan
        cache = cfg.cache
        events = self.events
        obj = op.obj

        # 取消联动删除
        if op.rule_type == RULE_TYPE_ILLEGA_RULE_CANCEL_DEL_LZ:
            events.log("<font color=Orange>取消联动删除 只删违规回复</font>")
            op.rule_type = RULE_TYPE_ILLEGA_RULE
            op.is_delete_thread = False

        # 没有操作
        if op.rule_type == RULE_TYPE_ILLEGA_RULE:
            if not plan.delete and not plan.ban_id and not plan.defriend:
                return
        if op.rule_type == RULE_TYPE_BLACK_LIST:
            if not plan.black_list_ban and not plan.black_list_delete:
                return

        try:
            if not events.on_pre_operate(op):
                return
        except Exception:
            LOG.exception("pre_operate listener failed")
        events.fire_extra("pre_operate", op)

        # 校验 用户 全吧封禁状态 day to free
        if op.rule_type == RULE_TYPE_CHECK_D2F:
            self._handle_d2f(op)
            self._sleep_interval()
            return

        is_ban = False
        is_delete = False

        if op.rule_type == RULE_TYPE_DELETE_ONLY:
            is_delete = True
            events.log("<font color=Orange>使用 只删不封 模式</font>")
        elif op.rule_type == RULE_TYPE_BAN_DIRECTLY:
            is_ban = True
            is_delete = True
            events.log("<font color=Orange>使用 立即删封 模式</font>")

        portrait = obj.portrait
        if op.rule_type == RULE_TYPE_ILLEGA_RULE:
            # 增加违规次数
            count = int(cache.user_trig_count.get(portrait, 0)) + 1
            cache.user_trig_count[portrait] = count

            if (
                plan.ban_id
                and count >= plan.ban_trig_count
                and portrait not in cache.banned_user
            ):
                is_ban = True

            # 拉黑 只有常规违规有拉黑
            if (
                plan.defriend
                and count >= plan.defriend_trig_count
                and obj.author not in cache.defriended_user
            ):
                if self._safe_hook(events.on_pre_defriend, op):
                    result = False
                    code = self.api.defriend(self._endpoint(), obj.author_id or obj.author)
                    if code != "0":
                        events.log(
                            f"<font color=red>拉黑 </font>{obj.author_show_name}"
                            f"<font color=red> 失败！错误代码：{code}({get_error_text(code)})</font>"
                            f'<a href="df:{obj.author_id}">重试</a>'
                        )
                    else:
                        result = True
                        self._play("封号.wav")
                        cache.defriended_user.add(obj.author)
                        events.log(f"<font color=red>拉黑 </font>{obj.author_show_name}")
                    self._safe_post(events.on_post_defriend, op, result)
                    self._fire_post("post_defriend", op, result)

        # 黑名单只有一个总开关控制
        if (
            op.rule_type == RULE_TYPE_BLACK_LIST
            and plan.black_list_ban
            and portrait not in cache.banned_user
        ):
            is_ban = True

        # 封禁
        if is_ban:
            do_ban = self._safe_hook(events.on_pre_ban, op)
            if portrait in cache.banned_user:
                # 封禁前集中判断一次是否已经封禁
                do_ban = False
            if do_ban:
                result = False
                code = self.api.block(
                    self._endpoint(),
                    obj.author,
                    day=plan.ban_duration,
                    reason=plan.ban_reason,
                    portrait=portrait,
                )
                if code != "0":
                    events.log(
                        f"<font color=red>封禁 </font>{obj.author_show_name}"
                        f"<font color=red> 失败！错误代码：{code}({get_error_text(code)})</font>"
                        f'<a href="bd:{obj.author},,{obj.author_portrait_url},{obj.author_show_name},Dog194">重试</a>'
                    )
                else:
                    result = True
                    self._play("封号.wav")
                    cache.banned_user.add(portrait)
                    events.log(f"<font color=red>封禁 </font>{obj.author_show_name}")
                self._safe_post(events.on_post_ban, op, result)
                self._fire_post("post_ban", op, result)

        # 主题已被删则不再删帖
        tid = obj.tid
        try:
            tid_int = int(tid)
        except (TypeError, ValueError):
            tid_int = 0
        if tid_int in cache.deleted_tid:
            return

        # 删帖
        if op.rule_type == RULE_TYPE_ILLEGA_RULE and plan.delete:
            is_delete = True
        elif op.rule_type == RULE_TYPE_BLACK_LIST and plan.black_list_delete:
            is_delete = True

        if is_delete:
            if self._safe_hook(events.on_pre_delete, op):
                result = False
                if obj.type == ObjType.THREAD:
                    result = self._delete_thread(op)
                elif obj.type == ObjType.POST:
                    post = obj
                    if post.floor == "1":
                        result = self._delete_thread(op)
                    else:
                        code = self.api.del_post(self._endpoint(), tid, post.pid)
                        if code != "0":
                            events.log(
                                f'<a href="https://tieba.baidu.com/p/{tid}">{html_escape(op.title)}</a> '
                                f"{post.floor}楼<font color=red> 删除失败！错误代码：{code}"
                                f"({get_error_text(code)})</font>"
                                f'<a href="dp:{tid},{post.pid}">重试</a>'
                            )
                        else:
                            result = True
                            self._play("删贴.wav")
                            events.log(
                                f'<font color=red>删除 </font><a href="https://tieba.baidu.com/p/{tid}">'
                                f"{html_escape(op.title)}</a> {post.floor}楼"
                            )
                        if op.is_delete_thread:
                            events.log("<font color=Orange>违规用户是楼主 执行联动删除</font>")
                            result = self._delete_thread(op)
                elif obj.type == ObjType.LZL:
                    lzl = obj
                    code = self.api.del_lzl(self._endpoint(), tid, lzl.cid)
                    if code != "0":
                        events.log(
                            f'<a href="https://tieba.baidu.com/p/{tid}">{html_escape(op.title)}</a> '
                            f"{lzl.floor}楼回复<font color=red> 删除失败！错误代码：{code}"
                            f"({get_error_text(code)})</font>"
                            f'<a href="dl:{tid},{lzl.cid}">重试</a>'
                        )
                    else:
                        result = True
                        self._play("删贴.wav")
                        events.log(
                            f'<font color=red>删除 </font><a href="https://tieba.baidu.com/p/{tid}">'
                            f"{html_escape(op.title)}</a> {lzl.floor}楼回复"
                        )
                    if op.is_delete_thread:
                        events.log("<font color=Orange>违规用户是楼主 执行联动删除</font>")
                        result = self._delete_thread(op)
                self._safe_post(events.on_post_delete, op, result)
                self._fire_post("post_delete", op, result)

        if is_delete or is_ban:
            self._sleep_interval()

    # ------------------------------------------------------------------
    def _delete_thread(self, op: Operation) -> bool:
        """Port of the ``CaseThread`` block.  Returns success flag."""
        events = self.events
        cache = self.cfg.cache
        tid = op.obj.tid
        code = self.api.del_thread(self._endpoint(), tid)
        if code != "0":
            events.log(
                f'<a href="https://tieba.baidu.com/p/{tid}">{html_escape(op.title)}</a>'
                f"<font color=red> 删除失败！错误代码：{code}({get_error_text(code)})</font>"
                f'<a href="dt:{tid}">重试</a>'
            )
            return False
        self._play("删贴.wav")
        try:
            cache.deleted_tid.add(int(tid))
        except (TypeError, ValueError):
            pass
        events.log(
            f'<font color=red>删除 </font><a href="https://tieba.baidu.com/p/{tid}">'
            f"{html_escape(op.title)}</a>"
        )
        return True

    def _handle_d2f(self, op: Operation) -> None:
        events = self.events
        plan = self.cfg.plan
        u_portrait = op.rule_name
        for info in plan.black_list_rules:
            if info.portrait != u_portrait:
                continue
            try:
                d2f_code, d2f, u_name = events.on_check_d2f(u_portrait)
            except Exception:
                d2f_code, d2f, u_name = -2, "[百度抽风/参数错误]", ""
            if d2f != D2F_RET_TIME_OUT:
                d2f = d2f + (D2F_TAG_TIME % format_yyyymmdd())
                info.day2_free = d2f
                if d2f_code == 0:
                    content = (
                        f"<font color=green>校验封禁状态 </font>{u_name}"
                        "<font color=green> 账号正常！</font>"
                    )
                elif d2f_code > 0:
                    content = (
                        f"<font color=red>校验封禁状态 </font>{u_name}"
                        f"<font color=red> 全吧封禁：{d2f_code}</font>"
                    )
                elif d2f_code == D2F_INT_ERROR:
                    content = (
                        f"<font color=purple>校验封禁状态 </font>{info.uid}"
                        "<font color=red> 失败！临时抽风、或参数错误</font>"
                    )
                elif d2f_code == D2F_INT_DELETE:
                    content = (
                        f"<font color=purple>校验封禁状态 </font>{info.uid}"
                        "<font color=purple> 账号注销，账号回复记录不会消失</font>"
                    )
                else:
                    content = (
                        f"<font color=red>校验封禁状态 </font>{info.uid}"
                        "<font color=red> 未知结果</font>"
                    )
            else:
                content = (
                    f"<font color=red>校验封禁状态 </font>{info.uid}"
                    "<font color=red> 失败！请求超时</font>"
                )
            events.log(content)
            try:
                events.on_post_d2y(u_portrait, d2f)
                events.fire_extra("post_d2y", u_portrait, d2f)
            except Exception:
                pass
            break

    # ------------------------------------------------------------------
    @staticmethod
    def _safe_hook(fn, op: Operation) -> bool:
        try:
            res = fn(op)
            return True if res is None else bool(res)
        except Exception:
            LOG.exception("operate listener failed")
            return True

    @staticmethod
    def _safe_post(fn, op: Operation, result: bool) -> None:
        try:
            fn(op, result)
        except Exception:
            LOG.exception("operate listener failed")

    def _fire_post(self, name: str, op: Operation, result: bool) -> None:
        try:
            self.events.fire_extra(name, op, result)
        except Exception:
            pass
