from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

CHECK = Path(__file__).resolve().parents[2] / "scripts/i18n/check.py"
spec = importlib.util.spec_from_file_location("i18n_check", CHECK)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    def write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False))

    for directory in ("apps/web/locales", "src/movieclaw_api/locales"):
        base = tmp_path / directory
        write(base / "zh-Hans/common.json", {"greeting": "你好 {count}"})
        write(base / "en/common.json", {"greeting": "Hello {count}"})
        write(base / "de/common.json", {"greeting": "Hallo {count}"})
        write(base / "es/common.json", {"greeting": "Hola {count}"})
        write(
            base / "_meta/common.json",
            {
                "greeting": {"sourceHash": hashlib.sha256("你好 {count}".encode()).hexdigest()},
            },
        )
    write(tmp_path / "scripts/i18n/migrations.json", {"common.greeting": "你好 {count}"})
    monkeypatch.setattr(check, "ROOT", tmp_path)
    assert check.check_catalogs() == []
    return tmp_path, write


def test_rejects_stale_english_and_changed_chinese(catalog):
    root, write = catalog
    write(root / "apps/web/locales/zh-Hans/common.json", {"greeting": "您好 {count}"})
    errors = check.check_catalogs()
    assert "Stale English: common.greeting" in errors
    assert "Chinese changed during migration: common.greeting" in errors


def test_rejects_missing_keys_parameters_and_chinese_in_english(catalog):
    root, write = catalog
    write(root / "apps/web/locales/en/common.json", {"greeting": "你好，{name}", "extra": "Extra"})
    errors = check.check_catalogs()
    assert any("key sets differ" in error for error in errors)
    assert "Parameter mismatch: common.greeting" in errors
    assert "English contains Chinese text/punctuation: common.greeting" in errors
    assert "Cross-platform English mismatch: common.greeting" in errors


@pytest.mark.parametrize("missing_file", [False, True])
def test_missing_german_web_translation_is_rejected(catalog, missing_file):
    root, write = catalog
    path = root / "apps/web/locales/de/common.json"
    if missing_file:
        path.unlink()
    else:
        write(path, {})
    errors = check.check_catalogs()
    assert any("namespace sets differ (de)" in e or "key sets differ" in e for e in errors)


@pytest.mark.parametrize(
    "german,expected",
    [
        ({"greeting": "Hallo {name}"}, "Parameter mismatch (de): common.greeting"),
        ({"greeting": " "}, "German translation is empty: common.greeting"),
        ({"greeting": "Hallo {count}", "extra": "Extra"}, "key sets differ"),
    ],
)
def test_rejects_invalid_german_web_translations(catalog, german, expected):
    root, write = catalog
    write(root / "apps/web/locales/de/common.json", german)
    assert any(expected in error for error in check.check_catalogs())


def test_rejects_unknown_server_key(catalog):
    root, _ = catalog
    (root / "src/movieclaw_api/example.py").write_text('t("common.missing")')
    assert any("unknown key common.missing" in error for error in check.check_catalogs())


@pytest.mark.parametrize(
    "source",
    [
        'stored_fields("common.missing")',
        'reference("common.missing")',
        'upsert_notice(title_key="common.missing")',
        'register_task("task", description_key="common.missing")',
        '{"message_key": "common.missing"}',
        '{"label_key": "common.missing"}',
        'Rule(title="notify.missing")',
    ],
)
def test_stored_and_notification_references_are_checked(catalog, source):
    root, _ = catalog
    (root / "src/movieclaw_api/example.py").write_text(source)
    assert any("unknown key" in error for error in check.check_catalogs())


def test_server_chinese_migration_is_locked(catalog):
    root, write = catalog
    write(root / "scripts/i18n/server-migrations.json", {"common.greeting": "原文"})
    assert "Server Chinese changed during migration: common.greeting" in check.check_catalogs()


def test_unused_keys_are_review_hints_and_glossary_is_enforced(catalog):
    root, write = catalog
    assert any("common.greeting" in warning for warning in check.unused_keys())
    (root / "src/movieclaw_api/example.py").write_text('t("common.greeting", count=1)')
    assert not any("src/movieclaw_api" in warning for warning in check.unused_keys())
    write(root / "scripts/i18n/terms.json", {"你好 {count}": ["greetings {count}"]})
    assert "Glossary mismatch: common.greeting" in check.check_catalogs()


def test_ratchet_excludes_logs_and_honors_swift_data_exemptions(catalog, monkeypatch):
    root, _ = catalog
    monkeypatch.setattr(check.subprocess, "check_output", lambda *args, **kwargs: b"{}")
    (root / "src/movieclaw_api/example.py").write_text(
        'logger.info("中文日志")\nraise BadRequestException("需要登录")\n'
    )
    swift = root / "apps/apple/Shared/UI.swift"
    swift.parent.mkdir(parents=True)
    swift.write_text('Text("展示")\n// i18n-ignore: protocol data\nlet data = "中文数据"\n')
    tests = root / "apps/apple/MovieClawTests/Example.swift"
    tests.parent.mkdir(parents=True)
    tests.write_text('let expected = "中文断言"')
    assert check.baseline() == {"apps/apple/Shared/UI.swift": 1, "src/movieclaw_api/example.py": 1}


@pytest.mark.parametrize(
    "path,prefix",
    [
        ("Shared/Localizable.xcstrings", ""),
        ("AetherCore/Localizable.xcstrings", "AetherCore/Localizable.xcstrings:"),
    ],
)
def test_apple_chinese_migration_is_locked(catalog, path, prefix):
    root, write = catalog
    write(
        root / "apps/apple" / path,
        {
            "strings": {
                "common.confirm": {
                    "localizations": {
                        "zh-Hans": {"stringUnit": {"value": "确认"}},
                    }
                }
            },
        },
    )
    write(root / "scripts/i18n/apple-migrations.json", {prefix + "common.confirm": "确定"})
    assert "Apple Chinese changed during migration: common.confirm" in check.check_catalogs()


@pytest.mark.parametrize(
    "source",
    [
        't("common.greeting")',
        'reference("common.greeting", wrong=1)',
        'BadRequestException(message_key="common.greeting", params={"wrong": 1})',
    ],
)
def test_literal_call_parameters_are_checked(catalog, source):
    root, _ = catalog
    (root / "src/movieclaw_api/example.py").write_text(source)
    assert any(
        "call parameters differ: common.greeting" in error for error in check.check_catalogs()
    )


def test_provider_extent_references_are_checked(catalog):
    root, _ = catalog
    provider = root / "src/movieclaw_media/example.py"
    provider.parent.mkdir(parents=True)
    provider.write_text('card.extent_key = "common.missing"')
    assert any("unknown key common.missing" in error for error in check.check_catalogs())


@pytest.mark.parametrize(
    "source", ['reference("common.missing")', 'reference("common.greeting", wrong=1)']
)
def test_matcher_presentation_references_are_checked(catalog, source):
    root, _ = catalog
    path = root / "src/movieclaw_matcher/example.py"
    path.parent.mkdir(parents=True)
    path.write_text(source)
    assert any(
        "unknown key" in error or "call parameters differ" in error
        for error in check.check_catalogs()
    )


def test_scheduler_description_references_are_checked(catalog):
    root, _ = catalog
    folder = root / "src/movieclaw_scheduler"
    folder.mkdir(parents=True)
    (folder / "tasks.py").write_text('register_task("task", description_key="common.missing")')
    assert any("unknown key common.missing" in error for error in check.check_catalogs())


@pytest.mark.parametrize("package", ["movieclaw_downloader", "movieclaw_tracker"])
@pytest.mark.parametrize("source", [
    'DomainError("raw", message_key="common.missing")',
    'DomainError("raw", message_key="common.greeting", params={"wrong": 1})',
])
def test_domain_error_provenance_keys_and_parameters_are_checked(catalog, package, source):
    root, _ = catalog
    folder = root / "src" / package
    folder.mkdir(parents=True)
    (folder / "errors.py").write_text(source)
    assert any(
        "unknown key" in error or "call parameters differ" in error
        for error in check.check_catalogs()
    )


@pytest.mark.parametrize("reference", ["common.greeting", "greeting"])
def test_unused_hints_recognize_scoped_references(catalog, reference):
    root, _ = catalog
    (root / "src/movieclaw_api/example.py").write_text(f't("{reference}", count=1)')
    assert not any("src/movieclaw_api" in warning for warning in check.unused_keys())


def test_unused_hints_require_a_whole_quoted_reference(catalog):
    root, _ = catalog
    (root / "src/movieclaw_api/example.py").write_text(
        't("common.greetingExtra")\nt("notcommon.greeting")'
    )
    assert any("src/movieclaw_api:common.greeting" in warning for warning in check.unused_keys())


def test_unused_hints_recognize_references_inside_another_quoted_string(catalog):
    root, _ = catalog
    (root / "src/movieclaw_api/example.py").write_text('source = "t(\'greeting\')"')
    assert not any("src/movieclaw_api" in warning for warning in check.unused_keys())


def test_desktop_and_extension_client_catalogs_are_validated(catalog):
    root, write = catalog
    desktop_dir = root / "apps/desktop/ui/locales"
    desktop_dir.mkdir(parents=True)
    for loc, msg in (
        ("zh-Hans", "第 {page} 页"),
        ("en", "Page {page}"),
        ("de", "Seite {page}"),
        ("es", "Página {page}"),
    ):
        (desktop_dir / f"{loc}.js").write_text(
            f'(() => {{ root.MOVIECLAW_LOCALES["{loc}"] = {{"common.page": "{msg}"}}; }})();',
            encoding="utf-8",
        )
    for folder, msg in (
        ("zh_CN", "同步 Cookie"),
        ("zh_TW", "同步 Cookie"),
        ("en", "Sync cookies"),
        ("de", "Cookies synchronisieren"),
        ("es", "Sincronizar cookies"),
    ):
        write(
            root / f"apps/extension/public/_locales/{folder}/messages.json",
            {"extDesc": {"message": msg}},
        )

    assert check.check_catalogs() == []

    # Introduce CJK leak & parameter mismatch in Desktop es.js and zh_TW divergence in Extension
    (desktop_dir / "es.js").write_text(
        '(() => { root.MOVIECLAW_LOCALES["es"] = {"common.page": "页 {wrong}"}; })();',
        encoding="utf-8",
    )
    write(
        root / "apps/extension/public/_locales/zh_TW/messages.json",
        {"extDesc": {"message": "繁體"}},
    )

    errors = check.check_catalogs()
    assert "Desktop UI Spanish contains Chinese text/punctuation: common.page" in errors
    assert "Desktop UI parameter mismatch (es): common.page" in errors
    assert "Extension _locales zh_TW must mirror zh_CN" in errors


def test_ratchet_covers_android_desktop_and_transcoder_clients(catalog, monkeypatch):
    root, _ = catalog
    monkeypatch.setattr(check.subprocess, "check_output", lambda *args, **kwargs: b"{}")

    kt = root / "apps/android/app/src/main/java/Example.kt"
    kt.parent.mkdir(parents=True)
    kt.write_text(
        "/* KDoc 中文注释 */\n"
        'Log.w("Tag", "中文日志")\n'
        "// i18n-ignore\n"
        'val exempt = "中文豁免"\n'
        'val leak = "未迁移按钮"\n',
        encoding="utf-8",
    )

    js = root / "apps/desktop/ui/app.js"
    js.parent.mkdir(parents=True)
    js.write_text('console.error("中文控制台");\nconst title = "未迁移标题";\n', encoding="utf-8")

    mac_catalog = root / "macos/MovieClawTranscoder/Sources/I18nCatalogUI.swift"
    mac_catalog.parent.mkdir(parents=True)
    mac_catalog.write_text('let zh = "简体中文目录"', encoding="utf-8")
    mac_ui = root / "macos/MovieClawTranscoder/Sources/MenuBar.swift"
    mac_ui.write_text('let label = "未迁移菜单"', encoding="utf-8")

    win_catalog = root / "windows/MovieClawTranscoder/app/i18n.py"
    win_catalog.parent.mkdir(parents=True)
    win_catalog.write_text('ZH = {"k": "简体中文"}', encoding="utf-8")
    win_ui = root / "windows/MovieClawTranscoder/app/tray.py"
    win_ui.write_text('"""中文模块说明"""\nlabel = "未迁移托盘"\n', encoding="utf-8")

    assert check.baseline() == {
        "apps/android/app/src/main/java/Example.kt": 1,
        "apps/desktop/ui/app.js": 1,
        "macos/MovieClawTranscoder/Sources/MenuBar.swift": 1,
        "windows/MovieClawTranscoder/app/tray.py": 1,
    }
