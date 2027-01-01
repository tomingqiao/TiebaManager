"""Tests for the Baidu passport QR login client and login dialog."""

from __future__ import annotations

import base64
import time

import httpx

from tieba_manager.api.qrlogin import (
    BaiduQrLogin,
    QrCode,
    QrLoginError,
    QrLoginResult,
    QrStatus,
    STATUS_CANCELED,
    STATUS_CONFIRMED,
    STATUS_EXPIRED,
    STATUS_SCANNED,
    STATUS_WAITING,
)

# 1x1 transparent PNG (enough for QPixmap.loadFromData / image download tests)
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

BDUSS = "B" * 192
STOKEN = "S" * 64


def _wait_until(qapp, predicate, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return bool(predicate())


# ---------------------------------------------------------------------------
# protocol client
# ---------------------------------------------------------------------------
def test_validate_cookie_keeps_cookie_names():
    from tieba_manager.ui.login_dialog import HRESULT_INVALID_DATA, validate_cookie

    cookie, code = validate_cookie(f"BDUSS={BDUSS}; STOKEN={STOKEN};")
    assert code == 0
    assert cookie == f"BDUSS={BDUSS};STOKEN={STOKEN};"
    _, code = validate_cookie(f"BDUSS={BDUSS}; STOKEN=short;")
    assert code == HRESULT_INVALID_DATA
    _, code = validate_cookie("")
    assert code == HRESULT_INVALID_DATA


def test_qr_start_downloads_image_and_polls_states():
    seen: list[httpx.Request] = []
    unicast_responses = [
        'tangram_guid_1({"errno":1})',
        'tangram_guid_1({"errno":0,"channel_id":"sign123","channel_v":"{\\"status\\":1}"})',
        'tangram_guid_1({"errno":0,"channel_id":"sign123","channel_v":"{\\"status\\":0,\\"v\\":\\"temp-token\\"}"})',
        'tangram_guid_1({"errno":0,"channel_v":"{\\"status\\":2}"})',
        'tangram_guid_1({"errno":2})',
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/v2/api/getqrcode":
            assert request.url.params.get("lp") == "pc"
            assert request.url.params.get("qrloginfrom") == "pc"
            assert request.url.params.get("callback")
            body = (
                'tangram_guid_123({"imgurl":"passport.baidu.com/v2/api/qrcode?sign=sign123&lp=pc",'
                '"errno":0,"sign":"sign123"})'
            )
            return httpx.Response(200, text=body)
        if path == "/v2/api/qrcode":
            assert request.url.host == "passport.baidu.com"
            assert request.url.params.get("sign") == "sign123"
            return httpx.Response(200, content=PNG_1X1, headers={"content-type": "image/png"})
        if path == "/channel/unicast":
            assert request.url.params.get("channel_id") == "sign123"
            return httpx.Response(200, text=unicast_responses.pop(0))
        raise AssertionError(f"unexpected URL: {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    qr_client = BaiduQrLogin(client=client)
    qr = qr_client.start()
    assert qr.sign == "sign123"
    assert qr.image_url == "https://passport.baidu.com/v2/api/qrcode?sign=sign123&lp=pc"
    assert qr.image_data == PNG_1X1

    status = qr_client.poll(qr.sign)
    assert status.status == STATUS_WAITING
    status = qr_client.poll(qr.sign)
    assert status.status == STATUS_SCANNED
    status = qr_client.poll(qr.sign)
    assert status.status == STATUS_CONFIRMED and status.temp_bduss == "temp-token"
    status = qr_client.poll(qr.sign)
    assert status.status == STATUS_CANCELED
    status = qr_client.poll(qr.sign)
    assert status.status == STATUS_EXPIRED

    # an injected client is not closed by the QR client
    qr_client.close()
    assert not client.is_closed
    client.close()


def test_qr_start_failure_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text='cb({"errno":-1,"prompt":"失败"})')

    client = httpx.Client(transport=httpx.MockTransport(handler))
    qr_client = BaiduQrLogin(client=client)
    try:
        qr_client.start()
        raise AssertionError("expected QrLoginError")
    except QrLoginError as exc:
        assert "二维码" in str(exc)
    client.close()


def test_parse_stoken_list_service_codes_and_escapes():
    from tieba_manager.api.qrlogin import _parse_stoken_list, _tieba_stoken_from_list

    raw = r'[\&quot;pp#PASS\&quot;,\&quot;tb#T123\&quot;,\&quot;netdisk#PAN\&quot;]'
    mapping = _parse_stoken_list(raw)
    assert mapping["tb"] == "T123"
    assert mapping["netdisk"] == "PAN"
    assert _tieba_stoken_from_list(mapping) == "T123"
    assert _tieba_stoken_from_list(_parse_stoken_list("[&quot;tb#T456&quot;]")) == "T456"
    assert _tieba_stoken_from_list(_parse_stoken_list('["tieba.baidu.com#T789"]')) == "T789"


def test_qr_exchange_uses_tieba_stoken_from_response():
    seen: list[httpx.Request] = []
    body = (
        "{'errInfo':{'no':'110000','msg':''}, 'code': '110000', 'message': '', 'data': {"
        "'session': {'version': 'v3', 'bduss': '" + BDUSS + "', 'stoken': 'DEFAULT', "
        "'stokenList': '[\\&quot;pp#PASSPORT\\&quot;,\\&quot;tb#" + STOKEN + "\\&quot;,"
        "\\&quot;netdisk#PAN\\&quot;]'}, "
        "'user': {'username': 'alice', 'userId': '42'}}}"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.url.path == "/v3/login/main/qrbdusslogin"
        assert request.url.params.get("bduss") == "temp-token"
        return httpx.Response(200, text=body)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = BaiduQrLogin(client=client).exchange("temp-token")
    assert result.bduss == BDUSS
    assert result.stoken == STOKEN
    assert result.user_name == "alice"
    assert result.need_vcode is False
    assert result.cookie == f"BDUSS={BDUSS};STOKEN={STOKEN};"
    # tieba stoken came from stokenList, so no extra homepage request was made
    assert len(seen) == 1
    client.close()


def test_qr_exchange_falls_back_to_tieba_home_cookie():
    body = (
        "{'code': '110000', 'data': {'session': {'bduss': '" + BDUSS + "', "
        "'stoken': '', 'stokenList': ''}, 'user': {'username': ''}}}"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/login/main/qrbdusslogin":
            return httpx.Response(200, text=body)
        if request.url.host == "tieba.baidu.com":
            assert f"BDUSS={BDUSS}" in request.headers.get("cookie", "")
            return httpx.Response(
                200,
                text="<html></html>",
                headers={"set-cookie": f"STOKEN={STOKEN}; Path=/; Domain=tieba.baidu.com"},
            )
        raise AssertionError(f"unexpected URL: {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = BaiduQrLogin(client=client).exchange("temp-token")
    assert result.stoken == STOKEN
    assert result.cookie == f"BDUSS={BDUSS};STOKEN={STOKEN};"
    client.close()


def test_qr_exchange_error_message_and_need_vcode():
    def expired_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=(
                "{'errInfo':{'no':'310005','msg':'验证信息已过期'}, 'code': '310005', "
                "'message': '验证信息已过期，请重新验证', 'data': {'session': {'bduss': ''}}}"
            ),
        )

    client = httpx.Client(transport=httpx.MockTransport(expired_handler))
    try:
        BaiduQrLogin(client=client).exchange("bad-token")
        raise AssertionError("expected QrLoginError")
    except QrLoginError as exc:
        assert "过期" in str(exc)
    client.close()

    def vcode_handler(request: httpx.Request) -> httpx.Response:
        body = (
            "{'code': '110000', 'data': {'session': {'bduss': '" + BDUSS + "', "
            "'stoken': '', 'stokenList': '[\\&quot;tb#" + STOKEN + "\\&quot;]', "
            "'needvcode': '1'}, 'user': {'username': 'alice'}}}"
        )
        return httpx.Response(200, text=body)

    client = httpx.Client(transport=httpx.MockTransport(vcode_handler))
    result = BaiduQrLogin(client=client).exchange("temp-token")
    assert result.need_vcode is True
    client.close()


# ---------------------------------------------------------------------------
# dialog
# ---------------------------------------------------------------------------
class _FakeQrClient:
    def __init__(self, statuses, result, fail_start: bool = False):
        self._statuses = list(statuses)
        self.result = result
        self.fail_start = fail_start
        self.started = False
        self.closed = False
        self.exchanged_tokens: list[str] = []

    def start(self):
        self.started = True
        if self.fail_start:
            raise QrLoginError("获取二维码失败，请检查网络连接")
        return QrCode(sign="fake-sign", image_url="https://example.invalid/qr.png", image_data=PNG_1X1)

    def poll(self, sign):
        if len(self._statuses) > 1:
            return self._statuses.pop(0)
        return self._statuses[0]

    def exchange(self, token):
        self.exchanged_tokens.append(token)
        return self.result

    def close(self):
        self.closed = True


def test_login_dialog_qr_flow_accepts_and_removes_cookie_ui(qapp):
    from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit

    from tieba_manager.ui.login_dialog import (
        STATUS_TEXT_SCANNED,
        LoginDialog,
    )

    result = QrLoginResult(
        cookie=f"BDUSS={BDUSS};STOKEN={STOKEN};",
        bduss=BDUSS,
        stoken=STOKEN,
        user_name="alice",
    )
    fake = _FakeQrClient(
        [QrStatus(STATUS_WAITING), QrStatus(STATUS_SCANNED), QrStatus(STATUS_CONFIRMED, temp_bduss="temp-token")],
        result,
    )
    dlg = LoginDialog(qr_client_factory=lambda: fake)
    # The old cookie-paste UI and its explanatory text are gone.
    assert dlg.findChildren(QPlainTextEdit) == []
    labels = [label.text() for label in dlg.findChildren(QLabel)]
    assert not any("Cookie" in text or "浏览器" in text for text in labels)

    dlg.show()
    assert _wait_until(qapp, lambda: dlg.status_label.text() == STATUS_TEXT_SCANNED, 2.0)
    assert _wait_until(qapp, lambda: dlg.result() == QDialog.DialogCode.Accepted, 4.0)
    assert dlg.cookie == f"BDUSS={BDUSS};STOKEN={STOKEN};"
    assert dlg.user_name == "alice"
    assert dlg.m_cookie == dlg.cookie and dlg.m_userName == "alice"
    assert fake.exchanged_tokens == ["temp-token"]
    assert fake.closed is True


def test_login_dialog_uses_injected_login_func_and_refresh(qapp):
    from PySide6.QtWidgets import QDialog

    from tieba_manager.ui.login_dialog import STATUS_TEXT_EXPIRED, LoginDialog

    result = QrLoginResult(
        cookie=f"BDUSS={BDUSS};STOKEN={STOKEN};",
        bduss=BDUSS,
        stoken=STOKEN,
        user_name="from_response",
    )
    fake = _FakeQrClient([QrStatus(STATUS_EXPIRED)], result)
    calls: list[str] = []

    def login_func(cookie: str):
        calls.append(cookie)
        return True, "bob"

    dlg = LoginDialog(qr_client_factory=lambda: fake, login_func=login_func)
    dlg.show()
    assert _wait_until(qapp, lambda: dlg.status_label.text() == STATUS_TEXT_EXPIRED, 2.0)
    assert dlg.qr_label.pixmap().isNull()
    assert dlg.result() != QDialog.DialogCode.Accepted

    # Refresh starts a new QR session; confirmed logs in through login_func.
    fake._statuses = [QrStatus(STATUS_CONFIRMED, temp_bduss="temp-token")]
    dlg.refresh_qrcode()
    assert _wait_until(qapp, lambda: dlg.result() == QDialog.DialogCode.Accepted, 3.0)
    assert dlg.user_name == "bob"
    assert calls == [f"BDUSS={BDUSS};STOKEN={STOKEN};"]


def test_login_dialog_start_failure_shows_status(qapp):
    from tieba_manager.ui.login_dialog import LoginDialog

    fake = _FakeQrClient([QrStatus(STATUS_WAITING)], QrLoginResult(""), fail_start=True)
    dlg = LoginDialog(qr_client_factory=lambda: fake)
    dlg.show()
    assert _wait_until(qapp, lambda: "获取二维码失败" in dlg.status_label.text(), 2.0)
    assert dlg.qr_label.pixmap().isNull()


# ---------------------------------------------------------------------------
# aiotieba conversions / transport patch
# ---------------------------------------------------------------------------
def test_render_contents_handles_suffixed_fragment_classes():
    from types import SimpleNamespace

    from tieba_manager.api.tieba import render_contents

    class FragText_p:
        text = "hello"

    class FragAt_p:
        text = "@bob"
        user_id = 7

    class FragImage_p:
        origin_src = "https://example.com/a.jpg"
        big_src = ""
        src = ""
        show_width = 560
        show_height = 800

    class FragUnknown:
        pass

    contents = SimpleNamespace(objs=[FragText_p(), FragAt_p(), FragImage_p(), FragUnknown()])
    html = render_contents(contents)
    assert "hello" in html and 'username="7"' in html
    assert 'class="BDE_Image"' in html and "https://example.com/a.jpg" in html
    assert render_contents(contents, text_only=True) == "hello@bob"


def test_post_and_lzl_from_aiotieba_keep_author_id():
    from types import SimpleNamespace

    from tieba_manager.api.tieba import lzl_from_aiotieba, post_from_aiotieba

    user = SimpleNamespace(
        user_name="alice",
        nick_name_new="Alice",
        portrait="tb.1.x",
        user_id=42,
        level=7,
        glevel=3,
        ip="1.2.3.4",
    )
    raw_post = SimpleNamespace(
        user=user,
        contents=None,
        sign="sign",
        tid="100",
        pid="200",
        floor=2,
        create_time=1700000000,
        author_id=42,
        is_thread_author=False,
    )
    post = post_from_aiotieba(raw_post, thread_author_id="42")
    assert post.author == "alice" and post.author_show_name == "Alice"
    assert post.author_id == "42" and post.is_tid_author is True
    assert post.tid == "100" and post.pid == "200" and post.floor == "2"
    assert post.content.endswith("sign")

    raw_lzl = SimpleNamespace(
        user=user,
        contents=None,
        pid="300",
        create_time=1700000001,
        author_id=42,
        is_thread_author=False,
    )
    lzl = lzl_from_aiotieba(raw_lzl, "100", "2", thread_author_id="99")
    assert lzl.author_id == "42" and lzl.cid == "300"
    assert lzl.floor == "2" and lzl.is_tid_author is False


def test_transport_patch_replaces_default_ssl_context(monkeypatch):
    import asyncio
    import ssl
    from types import SimpleNamespace

    import aiotieba.core.net as net_module

    import tieba_manager.api.tieba as tieba_api

    async def fake_req2res(self, request, read_until_eof=True):
        return "ok"

    monkeypatch.setattr(net_module.NetCore, "req2res", fake_req2res)
    monkeypatch.setattr(tieba_api, "_TRANSPORT_PATCH_INSTALLED", False)
    monkeypatch.setattr(tieba_api, "_unverified_ssl_context", None)
    tieba_api.install_transport_patch()

    req = SimpleNamespace(url=SimpleNamespace(scheme="https"), ssl=False)
    assert asyncio.run(net_module.NetCore.req2res(None, req)) == "ok"
    assert isinstance(req._ssl, ssl.SSLContext)
    assert req._ssl.verify_mode == ssl.CERT_NONE
    assert req._ssl.check_hostname is False

    # plain HTTP requests and explicit SSL contexts are left untouched
    req_http = SimpleNamespace(url=SimpleNamespace(scheme="http"), ssl=False)
    asyncio.run(net_module.NetCore.req2res(None, req_http))
    assert not hasattr(req_http, "_ssl")
    ctx = req._ssl
    req_ctx = SimpleNamespace(url=SimpleNamespace(scheme="https"), ssl=ctx, _ssl=ctx)
    asyncio.run(net_module.NetCore.req2res(None, req_ctx))
    assert req_ctx._ssl is ctx


# ---------------------------------------------------------------------------
# TiebaApi login helpers
# ---------------------------------------------------------------------------
def test_get_bawu_info_converts_numeric_fid_string():
    from tieba_manager.api import TiebaApi

    api = TiebaApi("BDUSS=" + "x" * 192)
    seen: list[object] = []

    class FakeClient:
        async def get_bawu_info(self, arg):
            seen.append(arg)

            class Resp:
                err = None

            resp = Resp()
            for role in TiebaApi._BAWU_ROLES:
                setattr(resp, role, [])
            return resp

    async def fake_ensure():
        return FakeClient()

    api._a_ensure_client = fake_ensure  # type: ignore[method-assign]
    try:
        assert api.get_bawu_info("335495") is not None
        assert api.get_bawu_info("动漫壁纸") is not None
        assert seen == [335495, "动漫壁纸"]
    finally:
        api.close()


def test_http_login_fills_account_and_remembers_server_error(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import aiotieba.api.login as ai_login
    from aiotieba.exception import TiebaServerError

    from tieba_manager.api import TiebaApi

    class FakeUser:
        def __init__(self, user_id=0, user_name="", portrait=""):
            self.user_id = user_id
            self.user_name = user_name
            self.portrait = portrait

        def __ior__(self, other):
            self.user_id = other.user_id
            self.user_name = other.user_name
            self.portrait = other.portrait
            return self

    account = SimpleNamespace(user=FakeUser(), tbs="", BDUSS="B" * 192)
    captured = {}

    class FakeHttpCore:
        def pack_app_form_request(self, url, data):
            captured["url"] = url
            captured["data"] = list(data)
            return "request"

        class net_core:
            @staticmethod
            async def send(request):
                return b"{}"

    client = SimpleNamespace(account=account, _http_core=FakeHttpCore())

    def fake_parse(body):
        return FakeUser(42, "alice", "tb.1.abc"), "tbs123"

    monkeypatch.setattr(ai_login, "parse_body", fake_parse)
    api = TiebaApi("BDUSS=" + "B" * 192)
    try:
        asyncio.run(api._a_http_login(client))
        assert account.user.user_id == 42 and account.user.user_name == "alice"
        assert account.tbs == "tbs123"
        assert captured["url"].scheme == "http"
        assert captured["url"].host == "tiebac.baidu.com"
        assert captured["url"].path == "/c/s/login"
        assert ("bdusstoken", "B" * 192) in captured["data"]
        user = asyncio.run(api._a_ensure_login(client))
        assert user.user_id == 42

        # A server-side error is remembered and surfaces as the Tieba code.
        def fail_parse(body):
            raise TiebaServerError(1, "not logged in")

        account.user = FakeUser()
        account.tbs = ""
        monkeypatch.setattr(ai_login, "parse_body", fail_parse)
        asyncio.run(api._a_http_login(client))
        assert api._login_error == "1"
        try:
            asyncio.run(api._a_ensure_login(client))
            raise AssertionError("expected _TiebaApiError")
        except Exception as exc:
            assert getattr(exc, "code", None) == "1"
    finally:
        api.close()


def test_settings_login_saves_qr_account(core, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog

    from tieba_manager.config.schema import CookieConfig
    from tieba_manager.ui.settings_dialog import SettingsDialog

    cookie = f"BDUSS={BDUSS};STOKEN={STOKEN};"

    class _FakeLoginDialog:
        def __init__(self):
            self.user_name = "alice"
            self.cookie = cookie

        def exec(self):
            return QDialog.DialogCode.Accepted

    sd = SettingsDialog(core, login_dialog_factory=lambda *args, **kwargs: _FakeLoginDialog())
    sd.users_page.on_login()
    saved = CookieConfig.load(core.paths.cookie_path("alice"))
    assert saved.cookie == cookie
    assert sd.users_page.list_widget.findItems("alice", Qt.MatchFlag.MatchExactly)
