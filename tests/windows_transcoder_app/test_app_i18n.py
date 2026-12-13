"""桌面应用外壳四语言国际化与端到端用户场景验证（``zh-Hans`` / ``en`` / ``de`` / ``es``）。

覆盖完整真实链路：语言切换持久化 → 配对 HTTP ``Accept-Language`` → WebSocket ``Accept-Language``
→ 服务端固定中文 1008 关闭帧（凭证失效 / 远程转码未开启 / 协议版本不符）在 ``AppModel.snapshot``、
托盘 Tooltip 与托盘菜单中的四语言本地化展示（非中文界面零中文字符泄漏）。
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from movieclaw_transcoder import client as client_module
from movieclaw_transcoder.config import Config, config_path, load_config
from movieclaw_transcoder.i18n import SUPPORTED_LOCALES, set_language, t
from movieclaw_transcoder.probe import Capabilities
from movieclaw_transcoder_app import __main__ as app_main
from movieclaw_transcoder_app import ffmpeg_install
from movieclaw_transcoder_app.model import AppModel

CORE_TESTS = str(Path(__file__).resolve().parents[1] / "windows_transcoder")
if CORE_TESTS not in sys.path:
    sys.path.insert(0, CORE_TESTS)

from miniserver import FakeWebSocketServer, close_frame  # noqa: E402

CJK_OR_FULLWIDTH_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
AUTONYMS = {"简体中文", "English", "Deutsch", "Español"}  # i18n-ignore

CAPS_STUB = Capabilities(
    ffmpeg_version="8.1.3-Jellyfin",
    encoders=("h264_nvenc",),
    filters=("scale_cuda", "tonemapx"),
    hw_decoders=("h264",),
    read_options=(),
    hardware={"chip": "NVIDIA GeForce RTX 4070"},
)


class _PairingNasServer:
    """真实 HTTP 配对服务端，记录每个请求收到的 Accept-Language 头。"""

    def __init__(self) -> None:
        self.accept_languages: list[tuple[str, str | None]] = []
        self.approved = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def _record(self) -> None:
                outer.accept_languages.append((self.path, self.headers.get("Accept-Language")))

            def _json(self, status: int, body: dict) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                self._record()
                if self.path == "/api/v1/health":
                    self._json(200, {"service": "MovieClaw API"})
                else:
                    self._json(404, {})

            def do_POST(self) -> None:  # noqa: N802
                self._record()
                if self.path == "/api/v1/auth/device/authorize":
                    self._json(
                        200,
                        {
                            "data": {
                                "user_code": "PAIR-2026",
                                "device_code": "dev-2026",
                                "verification_uri_complete": "http://nas/activate?code=PAIR-2026",
                                "interval": 0.05,
                                "expires_in": 300,
                            }
                        },
                    )
                elif self.path == "/api/v1/auth/device/token":
                    if outer.approved:
                        self._json(200, {"data": {"token": "tok-live-2026"}})
                    else:
                        self._json(202, {"data": None})
                else:
                    self._json(404, {})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def _wait_snapshot(model: AppModel, predicate, *, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    last = model.snapshot()
    while time.monotonic() < deadline:
        last = model.snapshot()
        if predicate(last):
            return last
        time.sleep(0.02)
    raise AssertionError(f"等待快照超时：{last}")


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MOVIECLAW_TRANSCODER_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def _assert_no_cjk_in_ui(locale: str, *texts: str) -> None:
    if locale == "zh-Hans":
        return
    for text in texts:
        assert not CJK_OR_FULLWIDTH_RE.search(
            text
        ), f"[{locale}] 界面文案泄漏了中文或全角标点: {text!r}"


# -- 1. 1008 协议中文理由在 AppModel + 托盘中的四语言本地化 ---------------------


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
@pytest.mark.parametrize(
    ("wire_reason", "rejection", "expect_hint"),
    [
        ("凭证无效或已被吊销，请在网页「设置 → 设备」重新配对", "auth", True),
        (
            "服务端尚未启用远程转码，请在网页「应用 → 远程转码」打开开关并确认地址",
            "remote_disabled",
            True,
        ),
        (
            "Worker 协议版本（2）与服务端（1）不一致，请把 Worker 与服务端更新到同一版本",
            "other",
            False,
        ),
        ("Worker hello 格式错误", "other", False),
    ],
)
def test_1008_chinese_server_reasons_never_leak_into_model_snapshot_or_tray_tooltip(
    locale, wire_reason, rejection, expect_hint
):
    set_language(locale)
    Config(language=locale).save()
    model = AppModel(probe_fn=lambda *a, **k: CAPS_STUB, headless=True)
    model.start()
    model._phase = "ready"  # 已配对进入 ready 后收到控制连接 1008 拒绝

    model._on_status("offline", reason=wire_reason, rejection=rejection)
    snap = model.snapshot()
    tooltip = app_main._tooltip(snap)
    menu = app_main._menu_items(snap)

    assert snap.locale == locale
    assert snap.language == locale
    assert snap.phase == "ready"
    assert snap.connection == "offline"
    assert snap.connection_reason != ""
    assert (snap.connection_hint != "") is expect_hint
    assert tooltip == (
        t("app.tray.tooltip.offline", locale=locale, reason=snap.connection_reason)[:127]
    )

    _assert_no_cjk_in_ui(locale, snap.connection_reason, snap.connection_hint, tooltip)
    for item in menu:
        if item.label and item.label not in AUTONYMS:
            _assert_no_cjk_in_ui(locale, item.label)


def test_live_language_switch_via_tray_menu_persists_and_retranslates_active_1008_state():
    """收到 1008 拒绝后直接通过托盘菜单切换语言：无需重启或重连，快照与配置立即同步为目标语言。"""
    model = AppModel(probe_fn=lambda *a, **k: CAPS_STUB, headless=True)
    model.start()
    model.pair("")  # 触发空地址错误
    assert "请填 NAS 地址" in model.snapshot().pairing_error

    handle = app_main._handle_menu(model)
    for target in ("en", "de", "es", "zh-Hans"):
        handle(f"lang:{target}")
        snap = model.snapshot()
        assert snap.language == target
        assert snap.locale == target
        assert load_config().language == target
        assert snap.pairing_error == t("app.model.empty_server_error", locale=target)
        _assert_no_cjk_in_ui(target, snap.pairing_error, app_main._tooltip(snap))

    # 进入离线 1008 状态后再连续切换四种语言，验证双向切换均不残留旧语言文案
    model._on_status(
        "offline",
        reason="凭证无效或已被吊销，请在网页「设置 → 设备」重新配对",
        rejection="auth",
    )
    for target in ("de", "es", "en", "zh-Hans"):
        handle(f"lang:{target}")
        snap = model.snapshot()
        assert snap.connection_reason == t("protocol.rejection.auth", locale=target)
        assert snap.connection_hint == t("app.model.hint.auth", locale=target)
        _assert_no_cjk_in_ui(
            target, snap.connection_reason, snap.connection_hint, app_main._tooltip(snap)
        )
        checked = [item.action for item in app_main._menu_items(snap) if item.checked]
        assert f"lang:{target}" in checked


# -- 2. 完整真实用户链路端到端验证（配对 HTTP + 真实 WebSocket 握手与 1008 拒绝） --


@pytest.mark.parametrize("locale", ["de", "es", "en", "zh-Hans"])
def test_end_to_end_user_journey_from_pairing_to_real_websocket_1008_rejection(
    tmp_path, monkeypatch, locale
):
    """端到端模拟真实用户在非中文/中文系统上首次打开应用：
    选择语言 → 配对（校验 HTTP Accept-Language）→ 网页批准 → 启动真实 TranscoderClient
    → 连接真实 WebSocket 服务端（校验握手 Accept-Language）→ 服务端回固定中文 1008 关闭帧
    → 验证界面快照与托盘提示完整本地化且零中文泄漏。
    """
    ffmpeg_exe = tmp_path / "ffmpeg.exe"
    ffmpeg_exe.write_bytes(b"MZ")
    Config(ffmpeg=str(ffmpeg_exe), language=locale).save()

    nas_http = _PairingNasServer()
    ws_closed = threading.Event()

    def ws_handler(peer):
        peer.read_json()  # worker.hello
        peer.send(
            close_frame(
                1008,
                "服务端尚未启用远程转码，请在网页「应用 → 远程转码」打开开关并确认地址",
            )
        )
        ws_closed.set()

    with FakeWebSocketServer(ws_handler) as ws_server:
        monkeypatch.setattr(client_module, "ws_url", lambda _server: ws_server.url)
        model = AppModel(probe_fn=lambda *a, **k: CAPS_STUB, headless=True)
        try:
            model.start()
            assert model.snapshot().phase == "onboarding"
            assert model.snapshot().locale == locale
            _assert_no_cjk_in_ui(locale, app_main._tooltip(model.snapshot()))

            model.pair(nas_http.url)
            approving = _wait_snapshot(model, lambda s: s.phase == "approving")
            assert approving.pairing_code == "PAIR-2026"
            _assert_no_cjk_in_ui(locale, app_main._tooltip(approving))

            nas_http.approved = True
            offline = _wait_snapshot(
                model,
                lambda s: (
                    s.phase == "ready"
                    and s.ffmpeg_state == "ready"
                    and s.connection == "offline"
                    and s.connection_hint != ""
                ),
            )
            assert ws_closed.is_set()

            # 1) 配对期间所有 HTTP 请求都带上了当前语言的 Accept-Language
            assert nas_http.accept_languages
            assert all(header == locale for _path, header in nas_http.accept_languages)

            # 2) WebSocket 握手请求同样带上了当前语言的 Accept-Language
            assert ws_server.peer is not None
            assert ws_server.peer.headers["accept-language"] == locale

            # 3) 服务端发来的中文 1008 关闭帧在模型快照与托盘中已被翻成目标语言，无任何中文泄漏
            assert offline.connection_reason == t(
                "protocol.rejection.remote_disabled", locale=locale
            )
            assert offline.connection_hint == t("app.model.hint.remote_disabled", locale=locale)
            tooltip = app_main._tooltip(offline)
            _assert_no_cjk_in_ui(
                locale, offline.connection_reason, offline.connection_hint, tooltip
            )

            # 4) 配置文件完整保存了令牌与用户语言偏好
            saved = json.loads(config_path().read_text(encoding="utf-8"))
            assert saved["token"] == "tok-live-2026"
            assert saved["language"] == locale
        finally:
            model.shutdown()
            nas_http.close()


@pytest.mark.parametrize("locale", ["en", "de", "es"])
def test_ffmpeg_install_errors_and_app_cli_help_are_localized_without_cjk(locale):
    set_language(locale)
    assert not CJK_OR_FULLWIDTH_RE.search(app_main._parser().format_help())

    for payload in (
        {"assets": "bad"},
        {"assets": [{"name": "jellyfin-ffmpeg_8.1.3-1_portable_linux64-gpl.tar.xz"}]},
        {"assets": [{"name": "jellyfin-ffmpeg_8.1.3-1_portable_win64-clang-gpl.zip"}]},
    ):
        with pytest.raises(ffmpeg_install.FfmpegInstallError) as err:
            ffmpeg_install.latest_release(fetch_json=lambda _url, p=payload: p)
        assert not CJK_OR_FULLWIDTH_RE.search(str(err.value))
