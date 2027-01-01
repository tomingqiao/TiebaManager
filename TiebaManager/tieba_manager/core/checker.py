"""Port of TBMCoreListeners.cpp -- rule evaluation against scanned objects."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Optional

from ..models import (
    RULE_TYPE_BLACK_LIST,
    RULE_TYPE_ILLEGA_RULE,
    RULE_TYPE_ILLEGA_RULE_DEL_LZ,
    TBObject,
)
from ..utils import html_escape


@dataclass
class CheckResult:
    """Result of ``OnCheckIllegal`` (matched flag implied by existence)."""

    msg: str = ""
    force_to_confirm: bool = False
    pos: int = 0
    length: int = 0
    rule_name: str = ""
    rule_type: int = RULE_TYPE_ILLEGA_RULE


class RuleChecker:
    """Evaluates trusted / black-list / illegal rules for a scanned object.

    The checker always reads ``config_manager.plan`` (and user cache) at call
    time so edits in the settings dialog take effect immediately, matching the
    C++ behaviour where listeners lock ``m_optionsLock`` and read globals.
    """

    def __init__(self, config_manager, image_ctx=None, lock: Optional[threading.RLock] = None) -> None:
        self.cfg = config_manager
        self.image_ctx = image_ctx
        self.lock = lock or threading.RLock()

    def set_image_context(self, image_ctx) -> None:
        self.image_ctx = image_ctx

    # ------------------------------------------------------------------
    def check(self, obj: TBObject) -> Optional[CheckResult]:
        """Port of ``CTBMCoreListeners::OnCheckIllegal``.

        ``obj`` is a :class:`~tieba_manager.models.ThreadInfo`,
        :class:`~tieba_manager.models.PostInfo` or
        :class:`~tieba_manager.models.LzlInfo`.
        """
        with self.lock:
            plan = self.cfg.plan

            # 扫描主题：检查信任主题
            if obj.type == 0 and obj.tid in plan.trusted_threads:  # ObjType.THREAD
                return None

            # 信任规则
            for rule in plan.trusted_rules:
                ok, _pos, _length = rule.match(obj, self.image_ctx)
                if ok:
                    return None

            # 黑名单规则
            if plan.black_list_enable and (plan.black_list_ban or plan.black_list_delete):
                for info in plan.black_list_rules:
                    if info.match_object(obj):
                        info.trig_count += 1
                        return CheckResult(
                            msg=(
                                "<font color=pink> 触发用户黑名单规则 </font>"
                                f'<a href="rb:{html_escape(info.portrait)}">'
                                f"{html_escape(info.uid)}</a>"
                                f"<font color=pink> 备注:</font>{html_escape(info.note)}"
                            ),
                            force_to_confirm=bool(plan.black_list_confirm),
                            pos=0,
                            length=0,
                            rule_name=f"{info.uid} : {info.note}",
                            rule_type=RULE_TYPE_BLACK_LIST,
                        )

            # 违规规则
            for rule in plan.illegal_rules:
                ok, pos, length = rule.match(obj, self.image_ctx)
                if not ok:
                    continue
                rule.trig_count += 1
                rule_name = rule.name
                rule_type = (
                    RULE_TYPE_ILLEGA_RULE_DEL_LZ
                    if (rule.delete_if_is_lz and obj.is_tid_author)
                    else RULE_TYPE_ILLEGA_RULE
                )
                return CheckResult(
                    msg=(
                        "<font color=red> 触发违规规则 </font>"
                        f'<a href="rn:{html_escape(rule_name)}">{html_escape(rule_name)}</a>'
                    ),
                    force_to_confirm=bool(rule.force_to_confirm),
                    pos=int(pos),
                    length=int(length),
                    rule_name=rule_name,
                    rule_type=rule_type,
                )
            return None

    # C++ fires three separate events with the same listener function
    def check_thread(self, obj: TBObject) -> Optional[CheckResult]:
        return self.check(obj)

    def check_post(self, obj: TBObject) -> Optional[CheckResult]:
        return self.check(obj)

    def check_lzl(self, obj: TBObject) -> Optional[CheckResult]:
        return self.check(obj)

    def pre_scan_thread(self, thread) -> bool:
        """Port of ``OnPreScanThread``: trusted threads are skipped."""
        with self.lock:
            return thread.tid not in self.cfg.plan.trusted_threads
