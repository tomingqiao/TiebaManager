"""Baidu passport QR code login.

Implements the web QR login flow used by ``passport.baidu.com`` so the login
dialog can sign in without an embedded browser and without asking the user to
copy cookies by hand:

1. ``getqrcode`` returns a ``sign`` plus the URL of the QR code image.
2. ``channel/unicast`` long-polls the scan state (waiting / scanned /
   confirmed / canceled / expired).
3. ``qrbdusslogin`` exchanges the one-time token from step 2 for the
   ``BDUSS`` / ``STOKEN`` cookies consumed by the rest of the application.

The module is UI independent: :class:`BaiduQrLogin` is a small synchronous
client that can be driven from a worker thread or tested with an injected
``httpx.Client``.
"""

from __future__ import annotations

import html
import json
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import unquote

import httpx

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

GET_QRCODE_URL = "https://passport.baidu.com/v2/api/getqrcode"
UNICAST_URL = "https://passport.baidu.com/channel/unicast"
QRBDUSS_LOGIN_URL = "https://passport.baidu.com/v3/login/main/qrbdusslogin"
TIEBA_HOME_URL = "https://tieba.baidu.com/"

# Scan states returned by :meth:`BaiduQrLogin.poll`.
STATUS_WAITING = "waiting"      # QR code shown, not scanned yet
STATUS_SCANNED = "scanned"      # scanned on the phone, waiting for confirmation
STATUS_CONFIRMED = "confirmed"  # confirmed, ``temp_bduss`` is available
STATUS_CANCELED = "canceled"    # rejected/canceled on the phone
STATUS_EXPIRED = "expired"      # QR code no longer valid, needs a refresh
STATUS_ERROR = "error"

# Local expiry safeguard (Baidu expires codes after a few minutes anyway).
DEFAULT_QR_TIMEOUT = 180.0


class QrLoginError(Exception):
    """A QR login step failed; ``str(exc)`` is a short user-facing message."""


@dataclass
class QrCode:
    sign: str
    image_url: str
    image_data: bytes = b""


@dataclass
class QrStatus:
    status: str
    temp_bduss: str = ""
    message: str = ""


@dataclass
class QrLoginResult:
    cookie: str = ""
    bduss: str = ""
    stoken: str = ""
    user_name: str = ""
    need_vcode: bool = False


# ---------------------------------------------------------------------------
# Response parsing helpers
# ---------------------------------------------------------------------------
def _parse_jsonp(text: str) -> Any:
    """Strip a JSONP callback (``cb({...})``) and parse the JSON payload."""
    src = (text or "").strip()
    start = src.find("{")
    end = src.rfind("}")
    if start < 0 or end <= start:
        raise QrLoginError("服务器返回的数据格式不正确")
    try:
        return json.loads(src[start:end + 1])
    except Exception as exc:
        raise QrLoginError("服务器返回的数据格式不正确") from exc


def _json_string(value: str) -> str:
    """Decode a JSON-style string fragment (handles ``\\uXXXX`` escapes)."""
    try:
        return json.loads('"' + value + '"')
    except Exception:
        return html.unescape(value)


def _search_string(body: str, key: str) -> str:
    """Extract a string field from Baidu's pseudo-JSON login response.

    The response mixes JSON double quotes with single-quoted keys, so a plain
    ``json.loads`` is not reliable.  Both quote styles are accepted here.
    """
    body = body or ""
    pattern = r'["\']' + re.escape(key) + r'["\']\s*:\s*"((?:[^"\\]|\\.)*)"'
    match = re.search(pattern, body)
    if match is None:
        pattern = r"['\"]" + re.escape(key) + r"['\"]\s*:\s*'([^']*)'"
        match = re.search(pattern, body)
    return _json_string(match.group(1)) if match else ""


def _absolute_image_url(imgurl: str) -> str:
    url = (imgurl or "").strip()
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return "https://" + url.lstrip("/")


def _parse_stoken_list(raw: str) -> dict[str, str]:
    """Parse ``session.stokenList`` into a ``{service: token}`` mapping.

    On the wire the field looks like
    ``[\\&quot;tb#...\\&quot;,\\&quot;netdisk#...\\&quot;]``; after normalising
    the escapes it is either a JSON list of ``service#token`` strings or a
    delimited string.  Baidu uses short service codes (``tb`` is Tieba,
    ``pp`` is passport, ``netdisk`` is Pan, ...).
    """
    text = (raw or "").replace("\\&", "&")
    text = html.unescape(text)
    text = text.replace('\\"', '"').replace("\\/", "/").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except Exception:
        data = None
    items: list[str] = []
    if isinstance(data, list):
        items = [str(item) for item in data if isinstance(item, str)]
    elif isinstance(data, dict):
        return {str(k).strip().lower(): str(v) for k, v in data.items() if v}
    else:
        items = re.findall(r"[^\s\"',\[\]#\\]+#[^\s\"',\[\]\\]+", text)
    mapping: dict[str, str] = {}
    for item in items:
        service, sep, token = item.partition("#")
        if not sep:
            continue
        service = service.strip().lower()
        token = token.strip()
        if service and token:
            mapping[service] = token
    return mapping


_TIEBA_STOKEN_KEYS = ("tb", "tieba", "tieba.baidu.com", "tieba.com")


def _tieba_stoken_from_list(mapping: dict[str, str]) -> str:
    """Return the Tieba (``tb``) token from a parsed ``stokenList``."""
    for key in _TIEBA_STOKEN_KEYS:
        token = mapping.get(key)
        if token:
            return token
    return ""


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
class BaiduQrLogin:
    """Synchronous Baidu passport QR login client."""

    def __init__(
        self,
        timeout: float = 15.0,
        client: Optional[httpx.Client] = None,
    ) -> None:
        self._owns_client = client is None
        if client is not None:
            self._client = client
        else:
            self._client = httpx.Client(
                headers={
                    "User-Agent": USER_AGENT,
                    "Referer": "https://tieba.baidu.com/",
                },
                timeout=httpx.Timeout(timeout, read=max(timeout, 45.0)),
                follow_redirects=False,
            )
        self._gid = uuid.uuid4().hex.upper()
        self._callback = ""

    # -- lifecycle ---------------------------------------------------------
    def close(self) -> None:
        if self._owns_client:
            try:
                self._client.close()
            except Exception:
                pass

    def __enter__(self) -> "BaiduQrLogin":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # -- step 1: obtain a QR code -----------------------------------------
    def start(self) -> QrCode:
        """Request a new QR code and download its image."""
        now_ms = int(time.time() * 1000)
        self._callback = f"tangram_guid_{now_ms}"
        params = {
            "lp": "pc",
            "qrloginfrom": "pc",
            "gid": self._gid,
            "callback": self._callback,
            "apiver": "v3",
            "tt": str(now_ms),
            "tpl": "tb",
            "logPage": f"traceId:pc_loginv5_{now_ms // 1000},logPage:loginv5",
            "_": str(now_ms),
        }
        try:
            resp = self._client.get(GET_QRCODE_URL, params=params, timeout=15.0)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise QrLoginError("获取二维码失败，请检查网络连接") from exc
        data = _parse_jsonp(resp.text)
        if not isinstance(data, dict):
            raise QrLoginError("获取二维码失败")
        try:
            errno = int(data.get("errno", -1))
        except (TypeError, ValueError):
            errno = -1
        sign = str(data.get("sign", "") or "")
        if errno != 0 or not sign:
            raise QrLoginError("获取二维码失败")

        image_url = _absolute_image_url(str(data.get("imgurl", "") or ""))
        image_data = b""
        if image_url:
            try:
                img_resp = self._client.get(image_url, timeout=15.0)
                if img_resp.status_code == 200 and img_resp.content:
                    image_data = img_resp.content
            except httpx.HTTPError as exc:
                raise QrLoginError("二维码图片加载失败") from exc
        if not image_data:
            raise QrLoginError("二维码图片加载失败")
        return QrCode(sign=sign, image_url=image_url, image_data=image_data)

    # -- step 2: poll scan state ------------------------------------------
    def poll(self, sign: str) -> QrStatus:
        """Long-poll ``channel/unicast`` once and normalise the scan state."""
        now_ms = int(time.time() * 1000)
        params = {
            "channel_id": sign,
            "tpl": "tb",
            "_sdkFrom": "1",
            "callback": self._callback or f"tangram_guid_{now_ms}",
            "apiver": "v3",
            "tt": str(now_ms),
            "_": str(now_ms),
        }
        try:
            resp = self._client.get(
                UNICAST_URL,
                params=params,
                timeout=httpx.Timeout(15.0, read=45.0),
            )
            resp.raise_for_status()
        except httpx.TimeoutException:
            return QrStatus(STATUS_WAITING)
        except httpx.HTTPError as exc:
            return QrStatus(STATUS_ERROR, message="网络请求失败，请点击刷新二维码")
        data = _parse_jsonp(resp.text)
        if not isinstance(data, dict):
            return QrStatus(STATUS_ERROR, message="服务器返回的数据格式不正确")
        try:
            errno = int(data.get("errno", -1))
        except (TypeError, ValueError):
            errno = -1
        if errno == 1:
            return QrStatus(STATUS_WAITING)
        if errno != 0:
            return QrStatus(STATUS_EXPIRED)

        channel_v = data.get("channel_v")
        if isinstance(channel_v, str) and channel_v:
            try:
                channel_v = json.loads(channel_v)
            except Exception:
                return QrStatus(STATUS_WAITING)
        if not isinstance(channel_v, dict):
            return QrStatus(STATUS_WAITING)
        try:
            state = int(channel_v.get("status", -1))
        except (TypeError, ValueError):
            state = -1
        if state == 0:
            token = str(channel_v.get("v", "") or "")
            if token:
                return QrStatus(STATUS_CONFIRMED, temp_bduss=token)
            return QrStatus(STATUS_WAITING)
        if state == 1:
            return QrStatus(STATUS_SCANNED)
        if state == 2:
            return QrStatus(STATUS_CANCELED)
        return QrStatus(STATUS_WAITING)

    # -- step 3: exchange the temporary token for cookies ------------------
    def exchange(self, temp_bduss: str) -> QrLoginResult:
        """Trade the one-time token from :meth:`poll` for ``BDUSS``/``STOKEN``."""
        temp_bduss = (temp_bduss or "").strip()
        if not temp_bduss:
            raise QrLoginError("登录凭证为空")
        now = time.time()
        now_ms = int(now * 1000)
        params = {
            "v": str(now_ms),
            "bduss": temp_bduss,
            "u": "https://tieba.baidu.com/index.html",
            "loginVersion": "v4",
            "qrcode": "1",
            "tpl": "tb",
            "apiver": "v3",
            "tt": str(now_ms),
            "time": str(int(now)),
            "alg": "v3",
            "elapsed": "10",
        }
        try:
            resp = self._client.get(QRBDUSS_LOGIN_URL, params=params, timeout=20.0)
        except httpx.HTTPError as exc:
            raise QrLoginError("登录请求失败，请检查网络连接") from exc
        body = resp.text or ""

        bduss = resp.cookies.get("BDUSS") or ""
        if not bduss:
            bduss = _search_string(body, "bduss")
        if not bduss:
            message = _search_string(body, "message") or _search_string(body, "msg")
            raise QrLoginError(message or "登录失败，请刷新二维码重试")

        stoken = _tieba_stoken_from_list(
            _parse_stoken_list(_search_string(body, "stokenList"))
        )
        if not stoken:
            stoken = self._fetch_tieba_stoken(bduss)
        if not stoken:
            stoken = resp.cookies.get("STOKEN") or ""
        if not stoken:
            stoken = _search_string(body, "stoken")

        user_name = (
            _search_string(body, "username")
            or _search_string(body, "userName")
        )
        if "%" in user_name:
            user_name = unquote(user_name)
        need_vcode = _truthy(_search_string(body, "needvcode"))

        cookie = f"BDUSS={bduss};STOKEN={stoken};"
        return QrLoginResult(
            cookie=cookie,
            bduss=bduss,
            stoken=stoken,
            user_name=user_name,
            need_vcode=need_vcode,
        )

    def _fetch_tieba_stoken(self, bduss: str) -> str:
        """Obtain the tieba.baidu.com scoped ``STOKEN`` cookie.

        Loading the Tieba home page with the fresh ``BDUSS`` makes Baidu set
        the domain specific ``STOKEN``.  Failures are non fatal because the
        login response may already contain the token.
        """
        try:
            resp = self._client.get(
                TIEBA_HOME_URL,
                headers={
                    "Cookie": f"BDUSS={bduss}",
                    "Referer": "https://tieba.baidu.com/",
                },
                follow_redirects=True,
                timeout=10.0,
            )
        except Exception:
            return ""
        token = resp.cookies.get("STOKEN") or ""
        if token:
            return token
        for header in resp.headers.get_list("set-cookie"):
            match = re.search(r"(?:^|[;,]\s*)STOKEN=([^;,\s]+)", header)
            if match:
                return match.group(1).strip()
        try:
            token = self._client.cookies.get("STOKEN") or ""
        except Exception:
            token = ""
        return token


def _truthy(value: str) -> bool:
    text = (value or "").strip().lower()
    return text not in ("", "0", "false", "none", "null")


__all__ = [
    "BaiduQrLogin",
    "QrCode",
    "QrLoginError",
    "QrLoginResult",
    "QrStatus",
    "STATUS_CANCELED",
    "STATUS_CONFIRMED",
    "STATUS_ERROR",
    "STATUS_EXPIRED",
    "STATUS_SCANNED",
    "STATUS_WAITING",
    "DEFAULT_QR_TIMEOUT",
]
