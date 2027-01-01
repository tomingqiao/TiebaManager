"""aiotieba backed network layer.

Replaces ``TiebaAPI/TiebaOperate.cpp`` and the hand written protocol clients in
``TiebaAPI/TiebaClawerClient.cpp``.  ``aiotieba`` is asyncio based while the
scanner / operator engines are synchronous threads; :class:`TiebaApi` runs a
private event loop in a daemon thread and exposes blocking methods that return
either converted model objects or Tieba-style error code strings (``"0"`` is
success, everything else is an error code understood by :func:`get_error_text`).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from ..models import LzlInfo, PostInfo, ThreadInfo
from ..utils import AUTHOR_PORTRAIT_URL_PREFIX

LOG = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Error code -> text (port of GetTiebaErrorText in TiebaAPI/TiebaOperate.cpp)
# --------------------------------------------------------------------------
ERROR_TEXT: dict[str, str] = {
    "-65536": "超时",
    "-1": "权限不足，(如是吧务，尝试重新登录)",
    "1": "未登陆(重新登陆账号)",
    "4": "参数校验失败",
    "11": "度娘抽了",
    "12": "已被系统封禁",
    "14": "已被系统封禁",
    "72": "权限不足，(如是吧务，尝试重新登录)",
    "74": "用户不存在(可能帖子已被删且用户已退出本吧会员且用户已隐藏动态)",
    "77": "操作失败",
    "78": "参数错误",
    "308": "你被封禁或失去权限",
    "871": "高楼不能删",
    "872": "精品贴不能删",
    "890": "贴子已删",
    "1039": "这个帖子已经被删除了哦",
    "4011": "需要验证码(操作太快？)",
    "110001": "未知错误（百度返回就是这个说明）",
    "1211068": "正在封禁中/已有封禁正在操作，请稍后再试",
    "220034": "您的操作太频繁了",
    "224009": "帖子已被锁定",
    "230308": "没有权限（扫到跨吧广告或登录信息失效）",
    "230871": "发帖太频繁，停下来喝杯茶休息下吧（应该是删帖太频繁触发）",
    "300000": (
        "由于系统升级，烦请您更新至最新版客户端处理违规用户，感谢您的理解与支持！"
        "(暂时无法用旧版客户端api封禁用户名为空用户)"
    ),
    "300003": "对不起.您没有操作权限",
    "1211039": "删除主题失败/这个帖子已经被删除了哦",
    "1989005": "加载数据失败",
    "2210002": "系统错误",
}


def get_error_text(code: str) -> str:
    return ERROR_TEXT.get(str(code), "未收录错误")


# --------------------------------------------------------------------------
# Cookie helpers
# --------------------------------------------------------------------------
def parse_cookie(cookie: str) -> tuple[str, str]:
    """Extract ``BDUSS`` and ``STOKEN`` from a raw cookie string."""
    bduss = ""
    stoken = ""
    src = (cookie or "").replace("\r", "").replace("\n", ";")
    for node in src.split(";"):
        if "=" not in node:
            continue
        key, _, value = node.partition("=")
        key = key.strip()
        value = value.strip()
        if key == "BDUSS" and value:
            bduss = value
        elif key == "STOKEN" and value:
            stoken = value
    return bduss, stoken


# --------------------------------------------------------------------------
# Content fragment rendering (port of decodeContent)
# --------------------------------------------------------------------------
def _is_fragment(obj: Any, kind: str) -> bool:
    return type(obj).__name__ == kind


def _image_src(frag: Any) -> str:
    return getattr(frag, "origin_src", "") or getattr(frag, "big_src", "") or getattr(frag, "src", "")


def render_contents(contents: Any, text_only: bool = False) -> str:
    """Render an aiotieba ``Contents`` object into the HTML-ish string used by
    the original client (and therefore by keyword / image rules)."""
    if contents is None:
        return ""
    parts: list[str] = []
    for frag in getattr(contents, "objs", None) or []:
        # aiotieba uses API specific fragment classes such as ``FragImage_p``
        # (posts) or ``FragImage_c`` (comments); match by prefix so every
        # variant is rendered.
        name = type(frag).__name__
        if name.startswith("FragText") or name.startswith("FragItem"):
            parts.append(getattr(frag, "text", "") or "")
        elif name.startswith("FragEmoji"):
            if not text_only:
                emoji_id = getattr(frag, "id", "") or getattr(frag, "text", "")
                parts.append(
                    '<img class="BDE_Smiley" width="30" height="30" changedsize="false" '
                    f'src="http://static.tieba.baidu.com/tb/editor/images/client/{emoji_id}.png" >'
                )
        elif name.startswith("FragImage"):
            if not text_only:
                src = _image_src(frag)
                if src:
                    parts.append(
                        f'<img class="BDE_Image" pic_type="0" width="{getattr(frag, "show_width", 0)}" '
                        f'height="{getattr(frag, "show_height", 0)}" src="{src}" >'
                    )
        elif name.startswith("FragAt"):
            text = getattr(frag, "text", "") or ""
            if text_only:
                parts.append(text)
            else:
                uid = getattr(frag, "user_id", 0) or ""
                parts.append(f'<a href="" username="{uid}" class="at">{text}</a>')
        elif name.startswith("FragLink"):
            # FragLink.text is the raw link, FragLink.title is the display text
            href = getattr(frag, "text", "") or ""
            label = getattr(frag, "title", "") or href
            if text_only:
                parts.append(label)
            else:
                parts.append(f'<a href="{href}"  target="_blank">{label}</a>')
        elif name.startswith("FragVideo"):
            if not text_only:
                src = getattr(frag, "src", "") or ""
                if src:
                    parts.append(
                        '<embed class="BDE_Flash" type="application/x-shockwave-flash" '
                        'pluginspage="http://www.macromedia.com/go/getflashplayer" wmode="transparent" '
                        f'play="true" loop="false" menu="false" src="{src}" width="500" height="450" '
                        'allowscriptaccess="never" allowfullscreen="true" scale="noborder">'
                    )
        elif name.startswith("FragVoice"):
            if not text_only:
                seconds = int(getattr(frag, "duration", 0) or 0)
                parts.append(
                    '<div class="voice_player voice_player_pb"><a href="#" class="voice_player_inner">'
                    '<span class="before">&nbsp;</span><span class="middle"><span class="speaker speaker_animate">'
                    '&nbsp;</span><span class="time"><span class="second">'
                    f'{seconds}</span>&quot;</span></span><span class="after">&nbsp;</span></a></div>'
                    '<img class="j_voice_ad_gif" src="http://tb2.bdstatic.com/tb/static-pb/img/voice_ad.gif" '
                    'alt="下载贴吧客户端发语音！" /><br/>'
                )
        elif name.startswith("FragTiebaPlus"):
            text = getattr(frag, "text", "") or ""
            if not text_only:
                parts.append(f"{text}<tpcl>{getattr(frag, 'url', '')}</tpcl>")
        # unknown fragments are ignored (same as the C++ default branch)
    return "".join(parts)


# --------------------------------------------------------------------------
# aiotieba -> model conversion
# --------------------------------------------------------------------------
def _portrait_url(portrait: str) -> str:
    return (AUTHOR_PORTRAIT_URL_PREFIX + portrait) if portrait else ""


def _user_fields(user: Any) -> dict[str, Any]:
    user_name = getattr(user, "user_name", "") or ""
    show_name = getattr(user, "nick_name_new", "") or user_name
    portrait = getattr(user, "portrait", "") or ""
    return {
        "author": user_name,
        "author_show_name": show_name,
        "author_id": str(getattr(user, "user_id", "") or ""),
        "author_portrait_url": _portrait_url(portrait),
        "author_level": str(getattr(user, "level", 0) or 0),
        "author_g_level": str(getattr(user, "glevel", 0) or 0),
        "ip_address": getattr(user, "ip", "") or "",
    }


def thread_from_aiotieba(raw: Any) -> Optional[ThreadInfo]:
    tid = str(getattr(raw, "tid", "") or "")
    if not tid or tid == "0":
        return None
    contents = getattr(raw, "contents", None)
    title = getattr(raw, "title", "") or ""
    preview = render_contents(contents)
    if not title:
        title = render_contents(contents, text_only=True)[:30]
    user = getattr(raw, "user", None)
    fields = _user_fields(user)
    if not fields["author"] and not fields["author_show_name"]:
        fields["author"] = "[数据错误]"
        fields["author_show_name"] = "[数据错误]"
        fields["author_id"] = ""
        fields["author_portrait_url"] = "[数据错误]"
        fields["author_level"] = ""
    return ThreadInfo(
        tid=tid,
        title=title,
        preview=preview,
        reply=int(getattr(raw, "reply_num", 0) or 0),
        last_author="",
        fid=int(getattr(raw, "fid", 0) or 0),
        timestamp=int(getattr(raw, "create_time", 0) or 0),
        is_tid_author=True,
        **fields,
    )


_SIGN_SHARE = "\r\n[特殊贴处理]"


def post_from_aiotieba(raw: Any, thread_author_id: str = "") -> PostInfo:
    user = getattr(raw, "user", None)
    fields = _user_fields(user)
    tid = str(getattr(raw, "tid", "") or "")
    content = render_contents(getattr(raw, "contents", None))
    sign = getattr(raw, "sign", "") or ""
    if sign:
        content += "\r\n\r\n" + sign
    pid = str(getattr(raw, "pid", "") or "")
    author_id = str(getattr(raw, "author_id", "") or fields.get("author_id", ""))
    is_tid_author = bool(getattr(raw, "is_thread_author", False))
    if not is_tid_author and thread_author_id and author_id == thread_author_id:
        is_tid_author = True
    fields["author_id"] = author_id
    return PostInfo(
        tid=tid,
        pid=pid,
        floor=str(getattr(raw, "floor", "") or ""),
        content=content,
        timestamp=int(getattr(raw, "create_time", 0) or 0),
        is_tid_author=is_tid_author,
        **fields,
    )


def lzl_from_aiotieba(raw: Any, tid: str, floor: str, thread_author_id: str = "") -> LzlInfo:
    user = getattr(raw, "user", None)
    fields = _user_fields(user)
    content = render_contents(getattr(raw, "contents", None))
    author_id = str(getattr(raw, "author_id", "") or fields.get("author_id", ""))
    is_tid_author = bool(getattr(raw, "is_thread_author", False))
    if not is_tid_author and thread_author_id and author_id == thread_author_id:
        is_tid_author = True
    fields["author_id"] = author_id
    return LzlInfo(
        tid=tid,
        cid=str(getattr(raw, "pid", "") or ""),
        floor=str(floor),
        content=content,
        timestamp=int(getattr(raw, "create_time", 0) or 0),
        is_tid_author=is_tid_author,
        **fields,
    )


# --------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------
@dataclass
class ThreadsResult:
    threads: list[ThreadInfo] = field(default_factory=list)
    fid: str = ""
    forum_name: str = ""
    total_page: int = 0
    has_more: bool = False

    def __bool__(self) -> bool:
        return True


@dataclass
class PostsResult:
    ok: bool = False
    error: str = ""
    posts: list[PostInfo] = field(default_factory=list)
    lzls: list[LzlInfo] = field(default_factory=list)
    page_count: int = 1
    fid: str = ""
    tid: str = ""


# --------------------------------------------------------------------------
# TiebaApi
# --------------------------------------------------------------------------
class _TiebaApiError(RuntimeError):
    """Minimal error carrying a Tieba error code."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = str(code)


# aiotieba creates requests with ``ssl=False`` so aiohttp uses its built-in
# unverified SSL context, which advertises ALPN ``http/1.1``.  On some networks
# a TLS ClientHello carrying ALPN hangs until timeout for tieba hosts while a
# plain (non-ALPN) context connects immediately, so requests are patched to use
# a shared unverified context without ALPN.
_TRANSPORT_PATCH_INSTALLED = False
_unverified_ssl_context: Any = None


def _get_unverified_ssl_context() -> Any:
    global _unverified_ssl_context
    if _unverified_ssl_context is None:
        import ssl

        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        _unverified_ssl_context = ctx
    return _unverified_ssl_context


def install_transport_patch() -> None:
    """Patch aiotieba's ``NetCore.req2res`` to use an ALPN-less SSL context."""
    global _TRANSPORT_PATCH_INSTALLED
    if _TRANSPORT_PATCH_INSTALLED:
        return
    try:
        from aiotieba.core.net import NetCore
    except Exception:
        return
    original_req2res = NetCore.req2res

    async def req2res(self: Any, request: Any, read_until_eof: bool = True) -> Any:
        try:
            if request.url.scheme in ("https", "wss") and getattr(request, "ssl", None) is False:
                request._ssl = _get_unverified_ssl_context()
        except Exception:
            LOG.debug("SSL context patch failed", exc_info=True)
        return await original_req2res(self, request, read_until_eof)

    NetCore.req2res = req2res
    _TRANSPORT_PATCH_INSTALLED = True


class TiebaApi:
    """Blocking facade around an ``aiotieba.Client`` living on a private loop."""

    def __init__(self, cookie: str = "", timeout: float = 20.0) -> None:
        self._cookie = cookie or ""
        self._timeout = float(timeout)
        self._client: Any = None
        self._client_bduss = ""
        self._login_error: str = ""
        self._lock = threading.RLock()
        self._loop = asyncio.new_event_loop()
        self._client_lock = asyncio.Lock()
        self._loop_thread = threading.Thread(target=self._loop_main, name="tieba-api-loop", daemon=True)
        self._loop_thread.start()
        self._closed = False
        self._self_info: dict[str, str] = {}
        self._local = threading.local()

    @property
    def last_error(self) -> str:
        return getattr(self._local, "error", "")

    @last_error.setter
    def last_error(self, value: str) -> None:
        self._local.error = value

    # -- loop plumbing -----------------------------------------------------
    def _loop_main(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_forever()
        finally:
            try:
                self._loop.close()
            except Exception:
                pass

    def _run(self, coro: Any, timeout: Optional[float] = None) -> Any:
        if self._closed:
            raise RuntimeError("TiebaApi is closed")
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=timeout if timeout is not None else self._timeout + 10.0)

    def _submit(self, coro: Any, timeout: Optional[float] = None) -> Any:
        """Run a coroutine and swallow exceptions, returning None on failure."""
        try:
            return self._run(coro, timeout)
        except concurrent.futures.TimeoutError:
            try:
                coro.close()
            except Exception:
                pass
            self.last_error = "-65536"
            LOG.warning("Tieba request timed out")
            return None
        except Exception as exc:  # pragma: no cover - network dependent
            try:
                coro.close()
            except Exception:
                pass
            self.last_error = self._error_code(exc)
            LOG.debug("Tieba request failed: %r", exc)
            return None

    def _schedule_close(self, client: Any) -> None:
        """Fire and forget ``client.close()`` on the API loop."""
        if client is None or self._closed:
            return
        try:
            coro = client.close()
            asyncio.run_coroutine_threadsafe(coro, self._loop)
        except Exception:
            pass

    def close(self) -> None:
        if self._closed:
            return
        client = self._client
        self._client = None
        self._client_bduss = ""
        if client is not None:
            try:
                self._run(client.close(), timeout=5.0)
            except Exception:
                try:
                    client.close().close()
                except Exception:
                    pass
        self._closed = True
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except Exception:
            pass
        self._loop_thread.join(timeout=3.0)

    # -- client management -------------------------------------------------
    def set_cookie(self, cookie: str) -> None:
        """Replace the cookie; the client is recreated lazily on next use."""
        cookie = cookie or ""
        with self._lock:
            self._cookie = cookie
            client = self._client
            self._client = None
            self._client_bduss = ""
            self._login_error = ""
            self._self_info = {}
            self._schedule_close(client)

    def get_cookie(self) -> str:
        return self._cookie

    async def _a_ensure_client(self) -> Any:
        """Return an entered ``aiotieba.Client``.  Must run on the API loop."""
        bduss, stoken = parse_cookie(self._cookie)
        client = self._client
        if client is not None and self._client_bduss == bduss:
            return client
        async with self._client_lock:
            client = self._client
            if client is not None and self._client_bduss == bduss:
                return client
            if not bduss:
                raise RuntimeError("Cookie 中没有 BDUSS")
            if client is not None:
                self._client = None
                self._client_bduss = ""
                try:
                    await client.close()
                except Exception:
                    pass
            import aiotieba  # local import keeps import-time dependency light

            install_transport_patch()
            new_client = aiotieba.Client(BDUSS=bduss, STOKEN=stoken)
            await new_client.__aenter__()
            self._client = new_client
            self._client_bduss = bduss
            await self._a_http_login(new_client)
            return new_client

    async def _a_http_login(self, client: Any) -> None:
        """Fill ``client.account.user/tbs`` through the plain HTTP login API.

        aiotieba's built-in login request always targets
        ``https://tiebac.baidu.com/c/s/login``, which is unreachable on some
        networks; the identical signed request works over plain HTTP.  Server
        side failures (invalid cookie etc.) are remembered so later calls fail
        fast instead of retrying the slow built-in login path.
        """
        self._login_error = ""
        account = getattr(client, "account", None)
        try:
            import yarl
            from aiotieba.api import login as ai_login
            from aiotieba.const import APP_BASE_HOST, LATEST_VERSION

            http_core = getattr(client, "_http_core", None)
            if account is None or http_core is None:
                return
            data = [("_client_version", LATEST_VERSION), ("bdusstoken", account.BDUSS)]
            url = yarl.URL.build(scheme="http", host=APP_BASE_HOST, path="/c/s/login")
            request = http_core.pack_app_form_request(url, data)
            body = await http_core.net_core.send(request)
            user, tbs = ai_login.parse_body(body)
            account.user |= user
            account.tbs = tbs
        except Exception as exc:
            if getattr(exc, "code", None) is not None:
                self._login_error = self._error_code(exc)
            LOG.debug("HTTP login request failed: %r", exc)

    async def _a_ensure_login(self, client: Any) -> Any:
        """Return the logged-in user, logging in lazily when needed."""
        account = getattr(client, "account", None)
        if account is not None:
            user = getattr(account, "user", None)
            if int(getattr(user, "user_id", 0) or 0) and str(getattr(account, "tbs", "") or ""):
                return user
        if self._login_error:
            raise _TiebaApiError(self._login_error, "登录失败")
        user = await client.get_self_info()
        err = getattr(user, "err", None)
        if err is not None:
            raise err
        return user

    def _ensure_client(self) -> Any:
        """Deprecated synchronous accessor; prefer ``await _a_ensure_client()``."""
        return self._client

    @staticmethod
    def _error_code(exc: Optional[BaseException]) -> str:
        if exc is None:
            return "0"
        if isinstance(exc, asyncio.TimeoutError) or isinstance(exc, TimeoutError):
            return "-65536"
        if isinstance(exc, concurrent.futures.TimeoutError):
            return "-65536"
        name = type(exc).__name__
        if name == "HTTPStatusError":
            return "-65536"
        code = getattr(exc, "code", None)
        if code is not None:
            try:
                return str(int(code))
            except (TypeError, ValueError):
                return str(code)
        if name in ("TimeoutError", "CancelledError", "ClientError", "ClientConnectorError", "ServerDisconnectedError"):
            return "-65536"
        msg = str(exc)
        if "BDUSS" in msg or "Cookie" in msg:
            return "1"
        return "-1"

    @staticmethod
    def _code_from_response(resp: Any) -> str:
        err = getattr(resp, "err", None)
        if err is not None:
            return TiebaApi._error_code(err)
        if resp is None:
            return "-1"
        return "0"

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------
    async def _a_get_forum(self, fname: str) -> dict[str, Any]:
        client = await self._a_ensure_client()
        forum = await client.get_forum(fname)
        err = getattr(forum, "err", None)
        if err is not None:
            raise err
        return {"fid": str(forum.fid), "fname": getattr(forum, "fname", "") or ""}

    def get_forum(self, fname: str) -> Optional[dict[str, Any]]:
        """Look up a forum by name.

        Returns ``{"fid", "fname"}`` on success and ``None`` on failure;
        ``last_error`` carries the Tieba error code (``"-65536"`` on timeout).
        """
        self.last_error = ""
        res = self._submit(self._a_get_forum(fname))
        if not isinstance(res, dict):
            if not self.last_error:
                self.last_error = "-1"
            return None
        self.last_error = ""
        return res

    def get_fid(self, fname: str) -> str:
        """Return the forum id for ``fname`` (``""`` when unavailable)."""
        res = self.get_forum(fname)
        if not res:
            return ""
        return str(res.get("fid", "") or "")

    async def _a_get_tbs(self) -> dict[str, str]:
        client = await self._a_ensure_client()
        await self._a_ensure_login(client)
        account = getattr(client, "account", None)
        tbs = str(getattr(account, "tbs", "") or "")
        acc_user = getattr(account, "user", None)
        user_id = int(getattr(acc_user, "user_id", 0) or 0)
        return {"tbs": tbs, "is_login": "1" if user_id else "0"}

    def get_tbs(self) -> tuple[str, str]:
        """Fetch the operation token for the configured account.

        Port of ``CTiebaOperate::ApiGetTbs``: returns ``(tbs, is_login)`` where
        ``is_login`` is ``"1"`` for a logged-in account and ``"0"`` otherwise.
        On failure returns ``("", "0")`` and sets ``last_error``.
        """
        res = self._submit(self._a_get_tbs())
        if not isinstance(res, dict):
            if not self.last_error:
                self.last_error = "1"
            return "", "0"
        tbs = str(res.get("tbs", "") or "")
        is_login = str(res.get("is_login", "0") or "0")
        if not tbs:
            self.last_error = "1"
            return "", is_login if is_login == "0" else "0"
        self.last_error = ""
        return tbs, is_login

    async def _a_get_self_info(self) -> dict[str, str]:
        client = await self._a_ensure_client()
        user = await self._a_ensure_login(client)
        result = {
            "user_id": str(getattr(user, "user_id", "") or ""),
            "user_name": getattr(user, "user_name", "") or "",
            "show_name": getattr(user, "show_name", "") or "",
            "portrait": getattr(user, "portrait", "") or "",
        }
        self._self_info = result
        return result

    def get_self_info(self) -> Optional[dict[str, str]]:
        return self._submit(self._a_get_self_info())

    def check_login(self) -> tuple[bool, str]:
        info = self.get_self_info()
        if info and info.get("user_name"):
            return True, info.get("user_name", "")
        return False, get_error_text(self.last_error or "1")

    async def _a_get_threads(self, fname: str, pn: int, rn: int) -> Any:
        client = await self._a_ensure_client()
        return await client.get_threads(fname, pn, rn=rn)

    def get_threads(self, fname: str, page: int = 1, rn: int = 50) -> Optional[ThreadsResult]:
        page = max(1, int(page))
        res = self._submit(self._a_get_threads(fname, page, rn))
        if res is None:
            return None
        err = getattr(res, "err", None)
        if err is not None:
            self.last_error = self._error_code(err)
            return None
        out = ThreadsResult()
        forum = getattr(res, "forum", None)
        out.fid = str(getattr(forum, "fid", "") or "")
        out.forum_name = getattr(forum, "fname", "") or ""
        page_info = getattr(res, "page", None)
        out.total_page = int(getattr(page_info, "total_page", 0) or 0)
        out.has_more = bool(getattr(res, "has_more", False))
        for raw in getattr(res, "objs", None) or []:
            try:
                th = thread_from_aiotieba(raw)
            except Exception:  # pragma: no cover - defensive
                LOG.exception("Failed to convert thread")
                continue
            if th is not None:
                out.threads.append(th)
        return out

    async def _a_get_posts(self, tid: str, pn: int, rn: int, comment_rn: int) -> Any:
        client = await self._a_ensure_client()
        return await client.get_posts(
            int(tid), pn, rn=rn, with_comments=True, comment_rn=comment_rn
        )

    def get_posts(
        self,
        tid: str,
        page: int = 1,
        rn: int = 30,
        comment_rn: int = 5,
    ) -> PostsResult:
        result = PostsResult(tid=str(tid))
        page = max(1, int(page))
        try:
            raw = self._submit(self._a_get_posts(str(tid), page, rn, comment_rn))
        except Exception:
            raw = None
        if raw is None:
            result.error = self.last_error or "-1"
            return result
        err = getattr(raw, "err", None)
        if err is not None:
            result.error = self._error_code(err)
            return result
        forum = getattr(raw, "forum", None)
        result.fid = str(getattr(forum, "fid", "") or "")
        page_info = getattr(raw, "page", None)
        total_page = int(getattr(page_info, "total_page", 0) or 0)
        result.page_count = max(1, total_page)
        thread = getattr(raw, "thread", None)
        thread_author_id = str(getattr(thread, "author_id", "") or "")
        for raw_post in getattr(raw, "objs", None) or []:
            try:
                post = post_from_aiotieba(raw_post, thread_author_id)
            except Exception:  # pragma: no cover
                LOG.exception("Failed to convert post")
                continue
            result.posts.append(post)
            for raw_comment in getattr(raw_post, "comments", None) or []:
                try:
                    lzl = lzl_from_aiotieba(raw_comment, str(tid), post.floor, thread_author_id)
                except Exception:  # pragma: no cover
                    LOG.exception("Failed to convert lzl")
                    continue
                if lzl.cid:
                    result.lzls.append(lzl)
        result.ok = True
        return result

    # ------------------------------------------------------------------
    # Write operations (all return error code strings, "0" == success)
    # ------------------------------------------------------------------
    def _bool_call(self, coro_factory, timeout: Optional[float] = None) -> str:
        coro = None
        try:
            coro = coro_factory()
            resp = self._run(coro, timeout)
        except Exception as exc:
            if coro is not None:
                try:
                    coro.close()
                except Exception:
                    pass
            return self._error_code(exc)
        return self._code_from_response(resp)

    @staticmethod
    def _forum_id_arg(fname_or_fid: str | int) -> str | int:
        """Normalise a forum identifier for aiotieba.

        aiotieba treats ``str`` arguments as forum *names*; passing a numeric
        fid as a string (as the UI does) makes it look up a forum named
        ``"335495"`` and fail.  Numeric strings are therefore converted to int.
        """
        if isinstance(fname_or_fid, int):
            return fname_or_fid
        text = str(fname_or_fid or "").strip()
        if text.isdigit():
            return int(text)
        return text

    def del_thread(self, fname_or_fid: str | int, tid: str) -> str:
        fname_or_fid = self._forum_id_arg(fname_or_fid)

        async def _call():
            client = await self._a_ensure_client()
            return await client.del_thread(fname_or_fid, int(tid))

        return self._bool_call(_call)

    def del_post(self, fname_or_fid: str | int, tid: str, pid: str) -> str:
        fname_or_fid = self._forum_id_arg(fname_or_fid)

        async def _call():
            client = await self._a_ensure_client()
            return await client.del_post(fname_or_fid, int(tid), int(pid))

        return self._bool_call(_call)

    def del_lzl(self, fname_or_fid: str | int, tid: str, cid: str) -> str:
        # 楼中楼 are deleted through the same del_post endpoint
        return self.del_post(fname_or_fid, tid, cid)

    def block(
        self,
        fname_or_fid: str | int,
        user: str,
        day: int = 1,
        reason: str = "",
        portrait: str = "",
    ) -> str:
        """Ban a user (1/3/10 days).  ``user`` may be user name / user id."""
        fname_or_fid = self._forum_id_arg(fname_or_fid)

        async def _call():
            client = await self._a_ensure_client()
            ident: str | int = portrait or user
            if not portrait and str(user).isdigit() and len(str(user)) >= 5:
                ident = int(user)
            return await client.block(fname_or_fid, ident, day=int(day), reason=reason or "")

        return self._bool_call(_call)

    def set_blacklist(self, user: str, portrait: str = "") -> str:
        """Add a user to the account black list (屏蔽)."""

        async def _call():
            client = await self._a_ensure_client()
            ident: str | int = user
            if str(user).isdigit() and len(str(user)) >= 5:
                ident = int(user)
            try:
                from aiotieba.enums import BlacklistType

                return await client.set_blacklist(ident, btype=BlacklistType.ALL)
            except ImportError:
                return await client.set_blacklist(ident)

        return self._bool_call(_call)

    def del_blacklist(self, user: str) -> str:
        async def _call():
            client = await self._a_ensure_client()
            ident: str | int = int(user) if str(user).isdigit() else user
            return await client.del_blacklist_old(ident)

        return self._bool_call(_call)

    def add_blacklist_old(self, user: str) -> str:
        async def _call():
            client = await self._a_ensure_client()
            return await client.add_blacklist_old(user)

        return self._bool_call(_call)

    def defriend(self, fname_or_fid: str | int, user_id: str) -> str:
        """Port of ``CTiebaOperate::Defriend`` (bawu2/platform/addBlack).

        Adds the user to the forum's bawu black list (本吧黑名单).
        """
        fname_or_fid = self._forum_id_arg(fname_or_fid)

        async def _call():
            client = await self._a_ensure_client()
            ident: str | int = int(user_id) if str(user_id).isdigit() else user_id
            return await client.add_bawu_blacklist(fname_or_fid, ident)

        return self._bool_call(_call)

    def unblock(self, fname_or_fid: str | int, user: str, portrait: str = "") -> str:
        fname_or_fid = self._forum_id_arg(fname_or_fid)

        async def _call():
            client = await self._a_ensure_client()
            ident: str | int = portrait or user
            return await client.unblock(fname_or_fid, ident)

        return self._bool_call(_call)

    def get_unblock_appeals(self, fname_or_fid: str | int, page: int = 1, rn: int = 5) -> list[dict[str, str]]:
        fname_or_fid = self._forum_id_arg(fname_or_fid)

        async def _call():
            client = await self._a_ensure_client()
            return await client.get_unblock_appeals(fname_or_fid, page, rn=rn)

        res = self._submit(_call())
        result: list[dict[str, str]] = []
        if res is None:
            return result
        if getattr(res, "err", None) is not None:
            self.last_error = self._error_code(res.err)
            return result
        for item in getattr(res, "objs", None) or []:
            row: dict[str, str] = {}
            for attr in (
                "user_id", "portrait", "user_name", "nick_name", "appeal_id",
                "appeal_reason", "appeal_time", "punish_reason", "punish_time",
                "punish_day", "op_name",
            ):
                row[attr] = str(getattr(item, attr, "") or "")
            result.append(row)
        return result

    def handle_unblock_appeals(
        self, fname_or_fid: str | int, appeal_ids: Iterable[int], refuse: bool = True
    ) -> str:
        ids = [int(i) for i in appeal_ids]
        fname_or_fid = self._forum_id_arg(fname_or_fid)

        async def _call():
            client = await self._a_ensure_client()
            return await client.handle_unblock_appeals(fname_or_fid, ids, refuse=refuse)

        return self._bool_call(_call)

    # ------------------------------------------------------------------
    # D2F ("day to free") check -- port of GetUserAntiDay
    # ------------------------------------------------------------------
    def get_user_anti_day(self, portrait: str) -> tuple[int, str, str]:
        from ..models import (
            D2F_INT_DELETE,
            D2F_INT_ERROR,
            D2F_INT_TIME_OUT,
            D2F_RET_BAN,
            D2F_RET_DELETE,
            D2F_RET_ERROR,
            D2F_RET_NORMAL,
            D2F_RET_TIME_OUT,
        )

        try:
            import httpx

            body = _encode_profile_request(portrait)
            resp = httpx.post(
                "http://c.tieba.baidu.com/c/u/user/profile?cmd=303012",
                content=body,
                headers={"Content-Type": "application/x-protobuf"},
                timeout=15.0,
            )
            if resp.status_code != 200:
                return D2F_INT_TIME_OUT, D2F_RET_TIME_OUT, ""
            errno, _errmsg, name, name_show, u_portrait, days_tofree = _decode_profile_response(resp.content)
        except Exception:
            return D2F_INT_TIME_OUT, D2F_RET_TIME_OUT, ""

        if errno == 300003:
            return D2F_INT_DELETE, D2F_RET_DELETE, ""
        if u_portrait == "":
            return D2F_INT_ERROR, D2F_RET_ERROR, ""
        if days_tofree == 0:
            u_ret = D2F_RET_NORMAL
        elif days_tofree > 0:
            u_ret = D2F_RET_BAN + str(days_tofree)
        else:
            u_ret = ""
        u_name = name_show if name == "" else f"{name} - {name_show}"
        return days_tofree, u_ret, u_name

    # ------------------------------------------------------------------
    # User lookup by portrait (port of GetNameUsingPortrait)
    # ------------------------------------------------------------------
    def lookup_profile(self, portrait: str) -> dict[str, Any]:
        """Resolve a portrait id to a display name via the home panel API.

        Returns a dict ``{"ok", "error", "name", "uid", "show_nickname"}``.
        ``error`` is one of ``short``, ``timeout``, ``banned``, ``input``,
        ``format`` or ``""`` on success.
        """
        portrait = (portrait or "").strip()
        if len(portrait) < 33:
            return {"ok": False, "error": "short", "name": "", "uid": "", "show_nickname": ""}
        if len(portrait) > 36:
            return {"ok": False, "error": "short", "name": "", "uid": "", "show_nickname": ""}
        try:
            import httpx

            resp = httpx.get(
                "https://tieba.baidu.com/home/get/panel",
                params={"ie": "utf-8", "id": portrait},
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
                    )
                },
                timeout=15.0,
            )
            text = resp.text
        except Exception:
            return {"ok": False, "error": "timeout", "name": "", "uid": "", "show_nickname": ""}

        import json as _json

        try:
            payload = _json.loads(text)
        except Exception:
            # C++ parses the "no"/"code" fields before the JSON DOM; a reply
            # without any code field means an invalid/unknown portrait.
            code = get_string_between(text, 'no":', ",")
            if not code:
                code = get_string_between(text, 'code":"', '"')
            if code == "":
                return {"ok": False, "error": "input", "name": "", "uid": "", "show_nickname": ""}
            if code == "1130032":
                return {"ok": False, "error": "banned", "name": "", "uid": "", "show_nickname": ""}
            if code != "0":
                return {"ok": False, "error": "input", "name": "", "uid": "", "show_nickname": ""}
            return {"ok": False, "error": "format", "name": "", "uid": "", "show_nickname": ""}

        if not isinstance(payload, dict):
            return {"ok": False, "error": "format", "name": "", "uid": "", "show_nickname": ""}
        errno = payload.get("no", payload.get("error_code", payload.get("code", 0)))
        try:
            errno_int = int(errno)
        except (TypeError, ValueError):
            return {"ok": False, "error": "format", "name": "", "uid": "", "show_nickname": ""}
        if errno_int == 1130032:
            return {"ok": False, "error": "banned", "name": "", "uid": "", "show_nickname": ""}
        if errno_int != 0:
            return {"ok": False, "error": "input", "name": "", "uid": "", "show_nickname": ""}
        data = payload.get("data")
        if not isinstance(data, dict):
            # newer API wraps the user under data.data / userinfo
            inner = payload.get("data")
            if isinstance(inner, str):
                try:
                    inner = _json.loads(inner)
                except Exception:
                    inner = None
            if isinstance(inner, dict):
                data = inner
        if not isinstance(data, dict):
            return {"ok": False, "error": "format", "name": "", "uid": "", "show_nickname": ""}
        uid = str(data.get("name", "") or "")
        show_nickname = str(data.get("show_nickname", "") or "")
        if uid == "":
            display = show_nickname
        elif uid == show_nickname:
            display = show_nickname
        else:
            display = f"{show_nickname} - {uid}" if show_nickname else uid
        return {
            "ok": True,
            "error": "",
            "name": display,
            "uid": uid,
            "show_nickname": show_nickname,
        }

    # ------------------------------------------------------------------
    # Bawu info / forum details
    # ------------------------------------------------------------------
    _BAWU_ROLES = (
        "all",
        "admin",
        "manager",
        "voice_editor",
        "image_editor",
        "video_editor",
        "broadcast_editor",
        "journal_chief_editor",
        "journal_editor",
        "profess_admin",
        "fourth_admin",
    )

    def get_bawu_info(self, fname_or_fid: str | int) -> Optional[dict[str, Any]]:
        """Return the forum's 吧务 member lists grouped by role.

        The result maps every ``aiotieba.BawuInfo`` role list name to a list
        of member dicts ``{user_id, portrait, user_name, nick_name_new}``.
        """
        fname_or_fid = self._forum_id_arg(fname_or_fid)

        async def _call():
            client = await self._a_ensure_client()
            return await client.get_bawu_info(fname_or_fid)

        res = self._submit(_call())
        if res is None:
            return None
        err = getattr(res, "err", None)
        if err is not None:
            self.last_error = self._error_code(err)
            return None
        info: dict[str, Any] = {}
        for role in self._BAWU_ROLES:
            members: list[dict[str, str]] = []
            for member in getattr(res, role, None) or []:
                members.append(
                    {
                        "user_id": str(getattr(member, "user_id", "") or ""),
                        "portrait": str(getattr(member, "portrait", "") or ""),
                        "user_name": str(getattr(member, "user_name", "") or ""),
                        "nick_name_new": str(getattr(member, "nick_name_new", "") or ""),
                    }
                )
            info[role] = members
        return info

    @classmethod
    def has_bawu_power(cls, info: Optional[dict[str, Any]]) -> bool:
        """Whether ``info`` contains a role that can delete posts / ban users."""
        if not isinstance(info, dict):
            return False
        for role in ("all", "admin", "manager", "voice_editor"):
            if info.get(role):
                return True
        return False

    def get_blacklist(self) -> list[dict[str, str]]:
        async def _call():
            client = await self._a_ensure_client()
            res = await client.get_blacklist()
            return res

        res = self._submit(_call())
        result: list[dict[str, str]] = []
        if res is None:
            return result
        objs = getattr(res, "objs", None) or getattr(res, "users", None) or []
        for u in objs:
            if isinstance(u, dict):
                result.append({k: str(v) for k, v in u.items()})
                continue
            item: dict[str, str] = {}
            for attr in ("user_id", "portrait", "user_name", "nick_name_new", "show_name"):
                val = getattr(u, attr, None)
                if val is not None:
                    item[attr] = str(val)
            result.append(item)
        return result

    # ------------------------------------------------------------------
    # Convenience helpers used by UI tools / scanner
    # ------------------------------------------------------------------
    def endpoint(self, forum_id: str, forum_name: str) -> str | int:
        """Prefer numeric fid for write calls (avoids extra name lookups)."""
        if forum_id and str(forum_id).isdigit():
            return int(forum_id)
        return forum_name


# --------------------------------------------------------------------------
# Minimal protobuf wire helpers for the D2F (anti day) request
# --------------------------------------------------------------------------
def _pb_varint(value: int) -> bytes:
    if value < 0:
        value &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_tag(field: int, wire: int) -> bytes:
    return _pb_varint((field << 3) | wire)


def _pb_bytes(field: int, data: bytes) -> bytes:
    return _pb_tag(field, 2) + _pb_varint(len(data)) + data


def _pb_str(field: int, text: str) -> bytes:
    return _pb_bytes(field, text.encode("utf-8"))


def _pb_int(field: int, value: int) -> bytes:
    return _pb_tag(field, 0) + _pb_varint(value)


def _pb_read_varint(data: bytes, i: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        b = data[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, i
        shift += 7


def _pb_parse(data: bytes) -> dict[int, list[object]]:
    fields: dict[int, list[object]] = {}
    i = 0
    n = len(data)
    while i < n:
        key, i = _pb_read_varint(data, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _pb_read_varint(data, i)
        elif wire == 2:
            length, i = _pb_read_varint(data, i)
            value = data[i:i + length]
            i += length
        elif wire == 1:
            value = data[i:i + 8]
            i += 8
        elif wire == 5:
            value = data[i:i + 4]
            i += 4
        else:
            break
        fields.setdefault(field, []).append(value)
    return fields


def _pb_get(data: dict[int, list[object]], field: int, default=None):
    values = data.get(field)
    return values[0] if values else default


def _pb_text(raw) -> str:
    if not isinstance(raw, (bytes, bytearray)):
        return ""
    return bytes(raw).decode("utf-8", errors="replace")


def _encode_profile_request(portrait: str) -> bytes:
    common = _pb_int(1, 2) + _pb_str(2, "12.82.3.0")
    data_req = _pb_int(2, 0) + _pb_int(6, 1) + _pb_bytes(9, common) + _pb_str(16, portrait)
    return _pb_bytes(1, data_req)


def _decode_profile_response(data: bytes) -> tuple[int, str, str, str, str, int]:
    root = _pb_parse(data)
    errno = 0
    errmsg = ""
    err_raw = _pb_get(root, 1)
    if isinstance(err_raw, (bytes, bytearray)):
        err = _pb_parse(bytes(err_raw))
        errno = int(_pb_get(err, 1, 0) or 0)
        errmsg = _pb_text(_pb_get(err, 2, b""))
    name = name_show = portrait = ""
    days = 0
    data_raw = _pb_get(root, 2)
    if isinstance(data_raw, (bytes, bytearray)):
        data_res = _pb_parse(bytes(data_raw))
        user_raw = _pb_get(data_res, 1)
        if isinstance(user_raw, (bytes, bytearray)):
            user = _pb_parse(bytes(user_raw))
            name = _pb_text(_pb_get(user, 3, b""))
            name_show = _pb_text(_pb_get(user, 4, b""))
            portrait = _pb_text(_pb_get(user, 5, b""))
        anti_raw = _pb_get(data_res, 2)
        if isinstance(anti_raw, (bytes, bytearray)):
            anti = _pb_parse(bytes(anti_raw))
            days = int(_pb_get(anti, 9, 0) or 0)
    return errno, errmsg, name, name_show, portrait, days


