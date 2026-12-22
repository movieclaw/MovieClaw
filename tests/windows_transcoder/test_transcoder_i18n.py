"""四语言国际化（``zh-Hans`` / ``en`` / ``de`` / ``es``）：目录完整性、系统语言探测、
HTTP / WebSocket ``Accept-Language`` 头、1008 拒绝本地化与 NSIS 安装包校验。
"""

from __future__ import annotations

import ast
import http.server
import json
import re
import string
import struct
import threading
import types
from pathlib import Path

import pytest
from fmp4 import fragment, init_segment
from miniserver import FakeWebSocketServer, close_frame
from movieclaw_transcoder import cli, i18n
from movieclaw_transcoder import client as client_module
from movieclaw_transcoder.client import TranscoderClient, describe_rejection
from movieclaw_transcoder.config import Config, config_path, load_config
from movieclaw_transcoder.i18n import (
    LANGUAGE_AUTONYMS,
    MESSAGES,
    SUPPORTED_LOCALES,
    detect_system_locale,
    get_language,
    get_locale,
    join_list,
    language_options,
    normalize_language_preference,
    normalize_locale,
    set_language,
)
from movieclaw_transcoder.pairing import (
    PairingError,
    PairingRequest,
    check_server,
    http_json,
    wait_for_approval,
)
from movieclaw_transcoder.probe import Capabilities, FfmpegProblem, probe
from movieclaw_transcoder.segmenter import FragmentSegmenter
from movieclaw_transcoder.uploader import ArtifactClient
from movieclaw_transcoder.websocket import HandshakeRejected, ServerClosed, WebSocketClient

CJK_OR_FULLWIDTH_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
WINDOWS_ROOT = Path(__file__).resolve().parents[2] / "windows" / "MovieClawTranscoder"

CAPS = Capabilities(
    ffmpeg_version="7.1.1-Jellyfin",
    encoders=("h264_nvenc",),
    filters=("scale_cuda", "tonemapx"),
    hw_decoders=("h264",),
    read_options=(),
)


def _placeholders(template: str) -> set[str]:
    return {
        field_name
        for _, field_name, _, _ in string.Formatter().parse(template)
        if field_name is not None
    }


# -- 1. 词表完整性与零中文泄漏 --------------------------------------------------


def test_every_catalog_entry_covers_four_locales_with_matching_placeholders_and_zero_cjk_leaks():
    assert SUPPORTED_LOCALES == ("zh-Hans", "en", "de", "es")
    assert MESSAGES, "词表不能为空"

    for key, translations in MESSAGES.items():
        assert set(translations) == set(SUPPORTED_LOCALES), f"{key} 缺少语言项"
        expected_fields = _placeholders(translations["zh-Hans"])
        assert translations["zh-Hans"].strip(), f"{key} [zh-Hans] 为空"
        for locale in ("en", "de", "es"):
            text = translations[locale]
            assert text.strip(), f"{key} [{locale}] 为空"
            assert _placeholders(text) == expected_fields, f"{key} [{locale}] 占位符不一致"
            leaked = CJK_OR_FULLWIDTH_RE.search(text)
            assert leaked is None, (
                f"{key} [{locale}] 泄漏了中文或全角标点 {leaked.group(0)!r}: {text!r}"
            )


def test_language_selector_options_use_fixed_autonyms_and_localize_follow_system():
    assert LANGUAGE_AUTONYMS == {
        "zh-Hans": "简体中文",
        "en": "English",
        "de": "Deutsch",
        "es": "Español",
    }
    expected_auto = {
        "zh-Hans": "跟随系统",
        "en": "Follow system",
        "de": "Wie System",
        "es": "Seguir al sistema",
    }
    for locale, auto_label in expected_auto.items():
        options = language_options(locale=locale)
        assert options == [
            ("auto", auto_label),
            ("zh-Hans", "简体中文"),
            ("en", "English"),
            ("de", "Deutsch"),
            ("es", "Español"),
        ]


def test_source_packages_have_no_unmarked_cjk_string_literals_outside_i18n():
    """除 i18n.py 与文档字符串外，源码包不得残留未标记 # i18n-ignore 的中文字面量。"""

    def docstring_ids(tree: ast.AST) -> set[int]:
        ids: set[int] = set()
        for node in ast.walk(tree):
            if (
                isinstance(
                    node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                )
                and node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                ids.add(id(node.body[0].value))
        return ids

    packages = [
        WINDOWS_ROOT / "movieclaw_transcoder",
        WINDOWS_ROOT / "app" / "movieclaw_transcoder_app",
    ]
    offenders: list[str] = []
    for pkg in packages:
        for path in sorted(pkg.rglob("*.py")):
            if path.name == "i18n.py":
                continue
            source = path.read_text(encoding="utf-8")
            lines = source.splitlines()
            tree = ast.parse(source, filename=str(path))
            docs = docstring_ids(tree)
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in docs
                    and CJK_OR_FULLWIDTH_RE.search(node.value)
                    and "i18n-ignore" not in lines[node.lineno - 1]
                ):
                    rel = path.relative_to(WINDOWS_ROOT)
                    offenders.append(f"{rel}:{node.lineno}: {node.value!r}")
    assert offenders == []


# -- 2. 语言标签规整与系统语言探测 ----------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("zh", "zh-Hans"),
        ("zh-CN", "zh-Hans"),
        ("zh_CN.UTF-8", "zh-Hans"),
        ("zh-Hans", "zh-Hans"),
        ("zh-Hant-TW", "zh-Hans"),
        ("de", "de"),
        ("de-DE", "de"),
        ("de_AT.UTF-8", "de"),
        ("de_CH@euro", "de"),
        ("es", "es"),
        ("es-ES", "es"),
        ("es_MX.UTF-8", "es"),
        ("es-419", "es"),
        ("en", "en"),
        ("en-US", "en"),
        ("en_GB.UTF-8", "en"),
        ("fr", "en"),
        ("fr_FR.UTF-8", "en"),
        ("ja-JP", "en"),
        ("ko_KR.UTF-8", "en"),
        ("pt-BR", "en"),
    ],
)
def test_locale_normalization_maps_four_languages_and_falls_back_unsupported_to_english(
    raw, expected
):
    assert normalize_locale(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, "auto"),
        ("", "auto"),
        ("  AUTO  ", "auto"),
        ("zh_CN", "zh-Hans"),
        ("zh-Hans", "zh-Hans"),
        ("en-US", "en"),
        ("de-DE", "de"),
        ("es-ES", "es"),
        ("fr-FR", "en"),
    ],
)
def test_language_preference_normalization(raw, expected):
    assert normalize_language_preference(raw) == expected


def test_env_detection_on_non_windows(monkeypatch):
    monkeypatch.setattr(i18n.sys, "platform", "linux")
    monkeypatch.delenv("MOVIECLAW_TRANSCODER_LANG", raising=False)
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert detect_system_locale() == "de"

    monkeypatch.setenv("LANG", "fr_FR.UTF-8")
    assert detect_system_locale() == "en"

    monkeypatch.setenv("LC_ALL", "es_ES.UTF-8")
    assert detect_system_locale() == "es"

    monkeypatch.setenv("MOVIECLAW_TRANSCODER_LANG", "zh_CN")
    assert detect_system_locale() == "zh-Hans"

    monkeypatch.delenv("MOVIECLAW_TRANSCODER_LANG", raising=False)
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.setenv("LANG", "C.UTF-8")
    assert detect_system_locale() == "zh-Hans"


@pytest.mark.parametrize(
    ("lang_id", "locale_name", "expected"),
    [
        (0x0804, "zh-CN", "zh-Hans"),
        (0x0407, "de-DE", "de"),
        (0x0C0A, "es-ES", "es"),
        (0x0409, "en-US", "en"),
        (0x040C, "fr-FR", "en"),
    ],
)
def test_windows_ui_language_detection_uses_win32_display_language(
    monkeypatch, lang_id, locale_name, expected
):
    class FakeKernel32:
        def GetUserDefaultUILanguage(self):  # noqa: N802
            return lang_id

        def LCIDToLocaleName(self, _lcid, buf, _size, _flags):  # noqa: N802
            buf.value = locale_name
            return len(locale_name) + 1

    monkeypatch.delenv("MOVIECLAW_TRANSCODER_LANG", raising=False)
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.setattr(i18n.sys, "platform", "win32")
    monkeypatch.setattr(
        i18n.ctypes,
        "windll",
        types.SimpleNamespace(kernel32=FakeKernel32()),
        raising=False,
    )

    assert detect_system_locale() == expected


def test_windows_ui_language_falls_back_to_primary_langid_when_lcid_to_name_fails(monkeypatch):
    class MinimalKernel32:
        def GetUserDefaultUILanguage(self):  # noqa: N802
            return 0x0407  # German

        def LCIDToLocaleName(self, *_args):  # noqa: N802
            return 0

    monkeypatch.delenv("MOVIECLAW_TRANSCODER_LANG", raising=False)
    monkeypatch.setattr(i18n.sys, "platform", "win32")
    monkeypatch.setattr(
        i18n.ctypes,
        "windll",
        types.SimpleNamespace(kernel32=MinimalKernel32()),
        raising=False,
    )
    assert detect_system_locale() == "de"


def test_config_persists_user_language_preference(tmp_path, monkeypatch):
    monkeypatch.setenv("MOVIECLAW_TRANSCODER_HOME", str(tmp_path / "home"))
    for choice in ("auto", "zh-Hans", "en", "de", "es"):
        Config(server="http://nas:3000", language=choice).save()
        loaded = load_config()
        assert loaded.language == choice
        assert json.loads(config_path().read_text(encoding="utf-8"))["language"] == choice

    config_path().write_text(json.dumps({"language": "zh_CN"}), encoding="utf-8")
    assert load_config().language == "zh-Hans"


# -- 3. HTTP / WebSocket Accept-Language 头与端到端 1008 拒绝本地化 --------------


class _HeaderEcho(http.server.BaseHTTPRequestHandler):
    seen_accept_languages: list[str | None] = []

    def log_message(self, *_args):
        pass

    def _reply(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self.seen_accept_languages.append(self.headers.get("Accept-Language"))
        payload = json.dumps({"status": "ok", "service": "Plex"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = do_DELETE = _reply  # noqa: N815


def test_pairing_http_requests_send_accept_language_and_localize_errors_in_all_four_locales():
    _HeaderEcho.seen_accept_languages = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HeaderEcho)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        for locale in SUPPORTED_LOCALES:
            set_language(locale)
            assert get_language() == locale and get_locale() == locale
            http_json("GET", f"{base_url}/ping")
            problem = check_server(base_url)
            assert problem is not None and "Plex" in problem
            if locale != "zh-Hans":
                assert not CJK_OR_FULLWIDTH_RE.search(problem)
        assert _HeaderEcho.seen_accept_languages == [
            "zh-Hans",
            "zh-Hans",
            "en",
            "en",
            "de",
            "de",
            "es",
            "es",
        ]
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("locale", ["zh-Hans", "en", "de", "es"])
def test_websocket_handshake_sends_accept_language_and_client_localizes_1008_rejections_e2e(
    locale, monkeypatch
):
    """端到端：真实 WebSocket 收到中文 1008 关闭帧时输出本地化 offline 状态。"""
    set_language(locale)
    wire_reasons = [
        ("凭证无效或已被吊销，请在网页「设置 → 设备」重新配对", "auth", 300.0),
        (
            "服务端尚未启用远程转码，请在网页「应用 → 远程转码」打开开关并确认地址",
            "remote_disabled",
            60.0,
        ),
        (
            "Worker 协议版本（2）与服务端（1）不一致，请把 Worker 与服务端更新到同一版本",
            "other",
            60.0,
        ),
    ]
    for wire_reason, expected_kind, expected_retry in wire_reasons:
        statuses: list[tuple[str, dict]] = []
        client = TranscoderClient(
            server="http://nas:3000",
            token="tok",
            worker_id="win-pc",
            ffmpeg="ffmpeg",
            capabilities=CAPS,
            max_jobs=1,
            on_status=lambda kind, _s=statuses, **fields: _s.append((kind, fields)),
        )

        def handler(peer, reason=wire_reason):
            peer.read_json()  # hello
            peer.send(close_frame(1008, reason))

        with FakeWebSocketServer(handler) as ws_server:
            monkeypatch.setattr(client_module, "ws_url", lambda _s, u=ws_server.url: u)
            monkeypatch.setattr(
                client._stop,
                "wait",
                lambda _seconds=None, _c=client: (_c._stop.set(), True)[1],
            )
            client.run_forever()

        assert ws_server.peer is not None
        assert ws_server.peer.headers["accept-language"] == locale
        offline_events = [fields for kind, fields in statuses if kind == "offline"]
        assert len(offline_events) == 1
        offline = offline_events[0]
        assert offline["rejection"] == expected_kind
        assert offline["retry_seconds"] == expected_retry
        assert offline["reason"]
        if locale != "zh-Hans":
            assert not CJK_OR_FULLWIDTH_RE.search(
                offline["reason"]
            ), f"[{locale}] 1008 原因泄漏了中文: {offline['reason']!r}"


@pytest.mark.parametrize("locale", ["en", "de", "es"])
def test_core_errors_and_cli_help_contain_zero_cjk_in_non_chinese_locales(locale):
    set_language(locale)

    assert join_list(["scale_cuda", "tonemapx"]) == "scale_cuda, tonemapx"

    help_text = cli._parser().format_help()
    assert not CJK_OR_FULLWIDTH_RE.search(help_text)

    with pytest.raises(FfmpegProblem) as probe_err:
        probe(
            "/nonexistent/ffmpeg.exe",
            runner=lambda args, _timeout: (_ for _ in ()).throw(FileNotFoundError(args[0])),
        )
    assert not CJK_OR_FULLWIDTH_RE.search(str(probe_err.value))

    req = PairingRequest("ABCD-1234", "dev", "http://nas/activate", 0.01, 0.0)
    with pytest.raises(PairingError) as pair_err:
        wait_for_approval("http://nas:3000", req, sleep=lambda _s: None)
    assert not CJK_OR_FULLWIDTH_RE.search(str(pair_err.value))

    for exc in (
        HandshakeRejected(403),
        HandshakeRejected(404),
        HandshakeRejected(503),
        ServerClosed(1012, "连接已替换"),
    ):
        reason, _ = describe_rejection(exc)
        assert not CJK_OR_FULLWIDTH_RE.search(reason)

    segmenter = FragmentSegmenter(4.0, 0)
    segmenter.append(init_segment(with_audio=False) + fragment(start_ms=0))
    segmenter.append(struct.pack(">I", 3) + b"free")
    assert segmenter.failure is not None
    assert not CJK_OR_FULLWIDTH_RE.search(segmenter.failure)

    upload_res = ArtifactClient("http://127.0.0.1:9", "token=t", cancelled=lambda: True).put(
        "init.mp4", b"x"
    )
    assert upload_res.message is not None
    assert not CJK_OR_FULLWIDTH_RE.search(upload_res.message)

    with pytest.raises(ValueError) as ws_err:
        WebSocketClient("http://127.0.0.1:1/ws", "tok")
    assert not CJK_OR_FULLWIDTH_RE.search(str(ws_err.value))


# -- 4. NSIS 安装包四语言完整性 -------------------------------------------------


def test_nsis_installer_defines_four_languages_and_has_no_hardcoded_cjk_outside_simpchinese():
    nsis_path = WINDOWS_ROOT / "scripts" / "installer.nsis"
    content = nsis_path.read_text(encoding="utf-8")

    languages = re.findall(r'!insertmacro\s+MUI_LANGUAGE\s+"([^"]+)"', content)
    assert languages == ["SimpChinese", "English", "German", "Spanish"]

    lang_strings: dict[str, dict[str, str]] = {}
    for name, lang_const, value in re.findall(
        r'^LangString\s+(\w+)\s+\$\{(LANG_\w+)\}\s+"([^"]*)"', content, flags=re.MULTILINE
    ):
        lang_strings.setdefault(name, {})[lang_const] = value

    expected_consts = {"LANG_SIMPCHINESE", "LANG_ENGLISH", "LANG_GERMAN", "LANG_SPANISH"}
    assert {"AppName", "FinishAutostart", "SectionInstall", "UninstallShortcut"} <= set(
        lang_strings
    )
    for name, by_lang in lang_strings.items():
        assert set(by_lang) == expected_consts, f"LangString {name} 未覆盖全部 4 种语言"
        for lang_const in ("LANG_ENGLISH", "LANG_GERMAN", "LANG_SPANISH"):
            assert not CJK_OR_FULLWIDTH_RE.search(
                by_lang[lang_const]
            ), f"LangString {name} [{lang_const}] 含中文字符: {by_lang[lang_const]!r}"

    # 除注释行与 SimpChinese 的 LangString 外，脚本其余行不得硬编码中文
    for lineno, raw_line in enumerate(content.splitlines(), start=1):
        code_part = raw_line.split(";", 1)[0]
        if "${LANG_SIMPCHINESE}" in code_part:
            continue
        assert not CJK_OR_FULLWIDTH_RE.search(
            code_part
        ), f"installer.nsis:{lineno} 残留硬编码中文: {code_part!r}"

    # 与 build-app.ps1 及托盘退出的契约保持一致
    for contract_token in (
        "${VERSION}",
        "${PAYLOAD}",
        "${OUTFILE}",
        "${ICON}",
        "MovieClawTranscoder.pyw",
        "MovieClawTranscoderTray",
        'Section "Uninstall"',
    ):
        assert contract_token in content
