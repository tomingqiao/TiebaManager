"""Port of TBMListeners::OnOpenLinkInLog -- clickable retry / retry links in log."""

from __future__ import annotations

from typing import Callable, Optional

from ..api import get_error_text


class LinkHandler:
    """Executes ``dt:``/``dp:``/``dl:``/``bd:``/``df:``/``rb:``/``rn:`` log links."""

    def __init__(
        self,
        cfg,
        api,
        operator,
        events,
        on_open_blacklist: Optional[Callable[[str], None]] = None,
        on_open_rule: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.cfg = cfg
        self.api = api
        self.operator = operator
        self.events = events
        self.on_open_blacklist = on_open_blacklist
        self.on_open_rule = on_open_rule

    def _endpoint(self):
        return self.operator._endpoint()

    def _log(self, html: str) -> None:
        self.events.log(html)

    def handle(self, url: str) -> bool:
        """Handle a log link.  Returns True when the URL was consumed."""
        url = url or ""
        prefix = url[:3]
        rest = url[3:]
        try:
            if prefix == "dt:":  # 删主题
                code = self.api.del_thread(self._endpoint(), rest)
                if code == "0":
                    self._log("<font color=green>删除成功！</font>")
                else:
                    self._log(
                        f"<font color=red>删除失败！错误代码：{code}({get_error_text(code)})</font>"
                    )
                return True
            if prefix == "dp:":  # 删帖子
                args = rest.split(",")
                code = self.api.del_post(self._endpoint(), args[0], args[1] if len(args) > 1 else "")
                if code == "0":
                    self._log("<font color=green>删除成功！</font>")
                else:
                    self._log(
                        f"<font color=red>删除失败！错误代码：{code}({get_error_text(code)})</font>"
                    )
                return True
            if prefix == "dl:":  # 删楼中楼
                args = rest.split(",")
                code = self.api.del_lzl(self._endpoint(), args[0], args[1] if len(args) > 1 else "")
                if code == "0":
                    self._log("<font color=green>删除成功！</font>")
                else:
                    self._log(
                        f"<font color=red>删除失败！错误代码：{code}({get_error_text(code)})</font>"
                    )
                return True
            if prefix == "bd:":  # 封 ID
                args = rest.split(",")
                plan = self.cfg.plan
                if len(args) == 5 and args[4] == "Dog194":
                    user, _unused, portrait, nick = args[0], args[1], args[2], args[3]
                else:
                    user, portrait, nick = args[0], "", ""
                code = self.api.block(
                    self._endpoint(),
                    user,
                    day=plan.ban_duration,
                    reason=plan.ban_reason,
                    portrait=portrait,
                )
                if code == "0":
                    self._log("<font color=green>封禁成功！</font>")
                else:
                    self._log(
                        f"<font color=red>封禁失败！错误代码：{code}({get_error_text(code)})</font>"
                    )
                return True
            if prefix == "df:":  # 拉黑
                code = self.api.defriend(self._endpoint(), rest)
                if code == "0":
                    self._log("<font color=green>拉黑成功！</font>")
                else:
                    self._log("<font color=red>拉黑失败！</font>")
                return True
            if prefix == "rb:":  # 黑名单规则快捷跳转
                if self.on_open_blacklist is not None:
                    try:
                        self.on_open_blacklist(rest)
                    except Exception:
                        pass
                return True
            if prefix == "rn:":  # 违规规则快捷跳转
                if self.on_open_rule is not None:
                    try:
                        self.on_open_rule(rest)
                    except Exception:
                        pass
                return True
        except Exception as exc:  # network call might fail unexpectedly
            self._log(f"<font color=red>操作失败：{exc}</font>")
            return True
        return False
