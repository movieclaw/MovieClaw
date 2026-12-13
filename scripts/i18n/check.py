"""Validate catalogs and the migration ratchet. Run from any directory with the dev environment."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
from pathlib import Path

from pyicumessageformat import Parser

# The checker is also imported directly by its tests.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from apple_catalogs import check_apple  # noqa: E402
from metadata_sources import (  # noqa: E402
    check_builtin_sources,
    check_channel_sources,
    check_manifest_sources,
)
from swift_strings import literals as swift_literals  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
HAN = re.compile(r"[\u3400-\u9fff]")


def flatten(value: dict, prefix: str = "") -> dict[str, str]:
    result = {}
    for key, child in value.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(child, dict):
            result.update(flatten(child, name))
        else:
            if not isinstance(child, str):
                raise ValueError(f"Non-string message: {name}")
            result[name] = child
    return result


def parse_message(message: str) -> list:
    try:
        return Parser({"allow_tags": True}).parse(message)
    except SyntaxError:
        # Server messages render without rich-text tags, so "<placeholder>" is literal text there.
        return Parser().parse(message)


def message_parameters(nodes: list) -> set[str]:
    result = set()
    for node in nodes:
        if isinstance(node, dict):
            result.add(node["name"])
            result.update(message_parameters(node.get("contents", [])))
            for option in node.get("options", {}).values():
                result.update(message_parameters(option))
    return result


def parameters(message: str) -> set[str]:
    return message_parameters(parse_message(message))


def message_variations(nodes: list) -> frozenset:
    """Keep ICU branch structure, allowing repeated selectors for translated word order."""
    result = set()
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if "options" in node:
            branches = frozenset(
                (key, message_variations(value)) for key, value in node["options"].items()
            )
            result.add((node["name"], node["type"], node.get("offset", 0), branches))
        result.update(message_variations(node.get("contents", [])))
    return frozenset(result)


def call_parameters(node: ast.Call) -> tuple[str, set[str]] | None:
    """Check explicit call arguments; dynamic **params remain runtime-validated."""
    name = getattr(node.func, "id", "")
    if name in {"t", "stored_fields", "reference", "source_text"} and node.args:
        key = node.args[0]
        if any(kw.arg is None for kw in node.keywords):
            return None
        names = {kw.arg for kw in node.keywords}
    elif name in {"keyed_error", "keyed"} and len(node.args) >= 2:
        # keyed_error(ExceptionClass, "key", *constructor_args, **params)
        key = node.args[1]
        if any(kw.arg is None for kw in node.keywords):
            return None
        names = {kw.arg for kw in node.keywords}
    else:
        key = next((kw.value for kw in node.keywords if kw.arg == "message_key"), None)
        params = next(
            (kw.value for kw in node.keywords if kw.arg in {"params", "message_params"}), None
        )
        if params is None:
            names = set()
        elif isinstance(params, ast.Dict) and all(
            isinstance(name, ast.Constant) and isinstance(name.value, str) for name in params.keys
        ):
            names = {name.value for name in params.keys}
        else:
            return None
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        return key.value, names
    return None


TARGET_LOCALES = (("en", "English"), ("de", "German"), ("es", "Spanish"))


def check_catalogs(warnings: list[str] | None = None) -> list[str]:
    errors = []
    all_translations: dict[str, dict[str, str]] = {lang: {} for lang, _ in TARGET_LOCALES}
    web_source = {}
    server_source = {}
    web_locales: dict[str, dict[str, str]] = {lang: {} for lang, _ in TARGET_LOCALES}
    web_parameters = {}
    terms_path = ROOT / "scripts/i18n/terms.json"
    terms = json.loads(terms_path.read_text()) if terms_path.exists() else {}
    for directory in (ROOT / "apps/web/locales", ROOT / "src/movieclaw_api/locales"):
        paths = list((directory / "zh-Hans").glob("*.json"))
        is_web = directory.parts[-2] == "web"
        for lang, _ in TARGET_LOCALES:
            if {p.name for p in paths} != {p.name for p in (directory / lang).glob("*.json")}:
                errors.append(f"{directory}: namespace sets differ ({lang})")
        for path in paths:
            source = flatten(json.loads(path.read_text()))
            meta = json.loads((directory / "_meta" / path.name).read_text())
            per_lang = {}
            for lang, _ in TARGET_LOCALES:
                lang_path = directory / lang / path.name
                per_lang[lang] = (
                    flatten(json.loads(lang_path.read_text())) if lang_path.exists() else {}
                )
            if source.keys() != meta.keys() or any(
                source.keys() != per_lang[lang].keys() for lang, _ in TARGET_LOCALES
            ):
                errors.append(f"{path}: message/metadata key sets differ")
            for key, text in source.items():
                name = f"{path.stem}.{key}"
                if not re.fullmatch(r"[a-z][a-zA-Z0-9]*(?:\.[a-z][a-zA-Z0-9]*){1,3}", name):
                    errors.append(f"Invalid semantic key: {name}")
                if meta.get(key, {}).get("sourceHash") != hashlib.sha256(text.encode()).hexdigest():
                    errors.append(f"Stale English: {name}")
                source_parameters = None
                try:
                    source_parameters = parameters(text)
                    if is_web:
                        web_parameters[name] = source_parameters
                except (ValueError, SyntaxError) as exc:
                    errors.append(f"Invalid ICU: {name}: {exc}")
                for lang, label in TARGET_LOCALES:
                    translated = per_lang[lang].get(key, "")
                    if text.strip() and not translated.strip():
                        errors.append(f"{label} translation is empty: {name}")
                    if lang == "en":
                        allowed_terms = terms.get(name, terms.get(text))
                        if allowed_terms is not None and translated.lower() not in allowed_terms:
                            errors.append(f"Glossary mismatch: {name}")
                    if is_web:
                        web_locales[lang][name] = translated
                    if HAN.search(translated) or re.search(r"[，。！？：；「」《》、]", translated):
                        errors.append(f"{label} contains Chinese text/punctuation: {name}")
                    if source_parameters is not None:
                        try:
                            nodes = parse_message(translated)
                            if source_parameters != message_parameters(nodes):
                                suffix = "" if lang == "en" else f" ({lang})"
                                errors.append(f"Parameter mismatch{suffix}: {name}")
                        except (ValueError, SyntaxError) as exc:
                            errors.append(f"Invalid ICU ({lang}): {name}: {exc}")
                    if (
                        lang == "en"
                        and name in all_translations[lang]
                        and all_translations[lang][name] != translated
                    ):
                        errors.append(f"Cross-platform {label} mismatch: {name}")
                    all_translations[lang][name] = translated
                (web_source if is_web else server_source)[name] = text
    errors.extend(check_builtin_sources(ROOT, server_source))
    errors.extend(check_manifest_sources(ROOT))
    errors.extend(check_channel_sources(ROOT))
    originals = json.loads((ROOT / "scripts/i18n/migrations.json").read_text())
    for key, original in originals.items():
        if web_source.get(key) != original:
            errors.append(f"Chinese changed during migration: {key}")
    server_originals = ROOT / "scripts/i18n/server-migrations.json"
    if server_originals.exists():
        for key, original in json.loads(server_originals.read_text()).items():
            if server_source.get(key) != original:
                errors.append(f"Server Chinese changed during migration: {key}")
    server_paths = [
        path
        for package in (
            "movieclaw_api",
            "movieclaw_playback",
            "movieclaw_jellyfin",
            "movieclaw_media",
            "movieclaw_matcher",
            "movieclaw_scheduler",
            "movieclaw_downloader",
            "movieclaw_tracker",
            "movieclaw_mcp",
        )
        for path in (ROOT / "src" / package).rglob("*.py")
    ]
    for name, message in server_source.items():
        # t(key, **params) takes the message key positionally: a "{key}" parameter can't be passed.
        if "key" in parameters(message):
            errors.append(f"{name}: rename the {{key}} parameter (it collides with t(key, ...))")
    for path in server_paths:
        for node in ast.walk(ast.parse(path.read_text())):
            keys = []
            fields = {"message_key", "title_key", "description_key", "label_key", "separator_key"}
            if isinstance(node, ast.Call):
                arguments = call_parameters(node)
                if arguments and arguments[0] in server_source:
                    name, supplied = arguments
                    for locale, catalog in (
                        ("zh-Hans", server_source),
                        ("en", all_translations["en"]),
                        ("de", all_translations["de"]),
                        ("es", all_translations["es"]),
                    ):
                        expected = parameters(catalog[name])
                        for keyword in node.keywords:
                            if (
                                keyword.arg in {"title_key", "label_key"}
                                and isinstance(keyword.value, ast.Constant)
                                and keyword.value.value in catalog
                            ):
                                expected |= parameters(catalog[keyword.value.value])
                        if supplied != expected:
                            errors.append(
                                f"{path.relative_to(ROOT)}:{node.lineno}: "
                                f"{locale} call parameters differ: {name}"
                            )
                if (
                    isinstance(node.func, ast.Name)
                    and node.func.id in {"t", "stored_fields", "reference"}
                    and node.args
                ):
                    keys.append(node.args[0])
                keys.extend(kw.value for kw in node.keywords if kw.arg in fields)
                if getattr(node.func, "id", "") in {"Rule", "Aggregator"}:
                    keys.extend(
                        kw.value
                        for kw in node.keywords
                        if kw.arg in {"title", "description", "group"}
                        and isinstance(kw.value, ast.Constant)
                        and str(kw.value.value).startswith("notify.")
                    )
            elif isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Attribute) and target.attr == "extent_key"
                for target in node.targets
            ):
                keys.extend(
                    value
                    for value in ast.walk(node.value)
                    if isinstance(value, ast.Constant) and isinstance(value.value, str)
                )
            elif isinstance(node, ast.Dict):
                keys.extend(
                    value
                    for name, value in zip(node.keys, node.values, strict=True)
                    if isinstance(name, ast.Constant) and name.value in fields
                )
            for key in keys:
                if (
                    isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    and key.value not in server_source
                ):
                    errors.append(f"{path.relative_to(ROOT)}: unknown key {key.value}")
    apple_originals = ROOT / "scripts/i18n/apple-migrations.json"
    if apple_originals.exists():
        catalogs = {}
        for identifier, original in json.loads(apple_originals.read_text()).items():
            path, key = (
                identifier.split(":", 1)
                if ":" in identifier
                else ("Shared/Localizable.xcstrings", identifier)
            )
            if path not in catalogs:
                catalogs[path] = json.loads((ROOT / "apps/apple" / path).read_text())
            catalog = catalogs[path]
            value = catalog["strings"].get(key, {}).get("localizations", {}).get("zh-Hans", {})
            if value.get("stringUnit", {}).get("value") != original:
                errors.append(f"Apple Chinese changed during migration: {key}")
    errors.extend(
        check_apple(
            ROOT,
            web_locales["en"],
            web_parameters,
            terms,
            warnings=warnings,
            web_locales=web_locales,
        )
    )
    errors.extend(check_client_catalogs())
    return errors


def _parse_desktop_locale_js(path: Path) -> dict[str, str]:
    match = re.search(
        r"root\.MOVIECLAW_LOCALES\[['\"][^'\"]+['\"]\]\s*=\s*(\{.*\})\s*;",
        path.read_text(encoding="utf-8"),
        re.S,
    )
    if not match:
        raise ValueError(f"{path}: missing MOVIECLAW_LOCALES assignment")
    data = json.loads(match.group(1))
    if not isinstance(data, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in data.items()
    ):
        raise ValueError(f"{path}: locale catalog must map strings to strings")
    return data


def check_client_catalogs() -> list[str]:
    errors: list[str] = []
    gen_script = ROOT / "apps/android-core/scripts/gen_i18n.py"
    if gen_script.is_file():
        spec = importlib.util.spec_from_file_location("android_gen_i18n", gen_script)
        if spec and spec.loader:
            gen_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(gen_mod)
            core_kt = (
                "apps/android-core/i18n/src/main/kotlin/"
                "io/movieclaw/core/i18n/generated/CoreStrings.kt"
            )
            tv_kt = (
                "apps/android-tv/core/session/src/main/kotlin/"
                "io/movieclaw/androidtv/i18n/generated/TvStrings.kt"
            )
            mob_kt = (
                "apps/android/app/src/main/java/"
                "io/movieclaw/android/i18n/generated/MobileStrings.kt"
            )
            android_targets = (
                (
                    ROOT / "apps/android-core/i18n/locales",
                    ROOT / core_kt,
                    "io.movieclaw.core.i18n",
                    "CoreStrings",
                    None,
                ),
                (
                    ROOT / "apps/android-tv/locales",
                    ROOT / tv_kt,
                    "io.movieclaw.androidtv.i18n",
                    "TvStrings",
                    ROOT / "apps/android-tv/app/src/main/res",
                ),
                (
                    ROOT / "apps/android/locales",
                    ROOT / mob_kt,
                    "io.movieclaw.android.i18n",
                    "MobileStrings",
                    ROOT / "apps/android/app/src/main/res",
                ),
            )
            for locales_dir, kotlin_out, pkg, obj, res_dir in android_targets:
                if (locales_dir / "zh-Hans.json").is_file():
                    try:
                        with contextlib.redirect_stdout(io.StringIO()):
                            gen_mod.generate_target(
                                locales_dir, kotlin_out, pkg, obj, res_dir, check=True
                            )
                    except (ValueError, FileNotFoundError, SystemExit) as exc:
                        errors.append(f"Android i18n ({obj}): {exc}")

    desktop_locales_dir = ROOT / "apps/desktop/ui/locales"
    if desktop_locales_dir.is_dir():
        zh_path = desktop_locales_dir / "zh-Hans.js"
        if not zh_path.is_file():
            errors.append("Desktop UI missing zh-Hans.js")
        else:
            try:
                zh_desktop = _parse_desktop_locale_js(zh_path)
            except ValueError as exc:
                errors.append(str(exc))
                zh_desktop = {}
            for lang, label in TARGET_LOCALES:
                lang_path = desktop_locales_dir / f"{lang}.js"
                if not lang_path.is_file():
                    errors.append(f"Desktop UI missing {lang}.js")
                    continue
                try:
                    catalog = _parse_desktop_locale_js(lang_path)
                except ValueError as exc:
                    errors.append(str(exc))
                    continue
                if catalog.keys() != zh_desktop.keys():
                    errors.append(f"Desktop UI key sets differ ({lang})")
                for key, zh_text in zh_desktop.items():
                    translated = catalog.get(key, "")
                    if HAN.search(translated) or re.search(r"[，。！？：；「」《》、]", translated):
                        errors.append(
                            f"Desktop UI {label} contains Chinese text/punctuation: {key}"
                        )
                    try:
                        if parameters(zh_text) != parameters(translated):
                            errors.append(f"Desktop UI parameter mismatch ({lang}): {key}")
                    except (ValueError, SyntaxError) as exc:
                        errors.append(f"Desktop UI invalid ICU ({lang}): {key}: {exc}")

    ext_locales_dir = ROOT / "apps/extension/public/_locales"
    if ext_locales_dir.is_dir():
        ext_catalogs: dict[str, dict] = {}
        for folder in ("zh_CN", "zh_TW", "en", "de", "es"):
            msg_path = ext_locales_dir / folder / "messages.json"
            if not msg_path.is_file():
                errors.append(f"Extension _locales missing {folder}/messages.json")
                continue
            ext_catalogs[folder] = json.loads(msg_path.read_text(encoding="utf-8"))
        if "zh_CN" in ext_catalogs:
            base = ext_catalogs["zh_CN"]
            if "zh_TW" in ext_catalogs and ext_catalogs["zh_TW"] != base:
                errors.append("Extension _locales zh_TW must mirror zh_CN")
            for lang, label in TARGET_LOCALES:
                if lang not in ext_catalogs:
                    continue
                cat = ext_catalogs[lang]
                if cat.keys() != base.keys():
                    errors.append(f"Extension _locales key sets differ ({lang})")
                for key, entry in cat.items():
                    msg = entry.get("message", "") if isinstance(entry, dict) else ""
                    if HAN.search(msg) or re.search(r"[，。！？：；「」《》、]", msg):
                        errors.append(
                            f"Extension _locales {label} contains Chinese text/punctuation: {key}"
                        )
    return errors


def unused_keys() -> list[str]:
    """Conservative hints only: dynamic keys and generated/system consumers need review."""
    warnings = []
    for base, resources, extension in (
        (ROOT / "apps/web", "locales/zh-Hans", ".tsx"),
        (ROOT / "src/movieclaw_api", "locales/zh-Hans", ".py"),
    ):
        directories = [base / part for part in ("app", "components", "lib", "themes", "theme-sdk")]
        if extension == ".tsx":
            directories.append(ROOT / "plugins/netflix/src")
        paths = (
            [
                p
                for directory in directories
                for p in directory.rglob("*")
                if p.suffix in {".ts", extension}
            ]
            if extension == ".tsx"
            else list(base.rglob("*.py"))
        )
        if base.name == "movieclaw_api":
            paths += [
                path
                for package in (
                    "movieclaw_playback",
                    "movieclaw_jellyfin",
                    "movieclaw_media",
                    "movieclaw_matcher",
                    "movieclaw_scheduler",
                    "movieclaw_downloader",
                    "movieclaw_tracker",
                    "movieclaw_mcp",
                )
                for path in (ROOT / "src" / package).rglob("*.py")
            ]
        source = "\n".join(path.read_text() for path in paths)
        # Index quoted references once instead of rescanning every source file for every key.
        references = set(re.findall(r"(?=[\"']([^\"'\n]*)[\"'])", source))
        for catalog in (base / resources).glob("*.json"):
            for key in flatten(json.loads(catalog.read_text())):
                name = f"{catalog.stem}.{key}"
                # Translation functions can be scoped to any namespace depth.
                suffixes = [
                    ".".join(name.split(".")[index:]) for index in range(len(name.split(".")))
                ]
                if not any(suffix in references for suffix in suffixes):
                    warnings.append(f"Possibly unused key: {base.relative_to(ROOT)}:{name}")
    base = ROOT / "apps/apple"
    source = "\n".join(
        path.read_text()
        for path in base.rglob("*.swift")
        if not any(
            part.endswith("Tests") or part in {".build", "DerivedData", "SourcePackages"}
            for part in path.parts
        )
    )
    for catalog in base.glob("*/Localizable.xcstrings"):
        for key in json.loads(catalog.read_text())["strings"]:
            pieces = key.split(".")
            symbol = pieces[0] + "".join(piece[0].upper() + piece[1:] for piece in pieces[1:])
            if f".{symbol}" not in source and f'"{key}"' not in source:
                warnings.append(f"Possibly unused key: {catalog.relative_to(ROOT)}:{key}")
    return warnings


API_DOC_CALLS = {
    "Field",
    "Query",
    "Path",
    "Body",
    "Header",
    "Form",
    "File",
    "Cookie",
    "APIRouter",
    "FastAPI",
}
ROUTE_METHODS = {
    "get",
    "post",
    "put",
    "patch",
    "delete",
    "head",
    "options",
    "api_route",
    "websocket",
}
API_DOC_ARGUMENTS = {"description", "summary", "examples", "response_description"}


def api_doc_nodes(tree: ast.AST) -> set[int]:
    """OpenAPI documentation (schema field and route descriptions) is developer- and model-facing.

    It feeds the API docs and the generated agent tool catalog, which stay in the source language
    (docs/design/i18n.md §8.4), so it is not counted as untranslated interface text.
    """
    found: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = (
            func.id
            if isinstance(func, ast.Name)
            else func.attr
            if isinstance(func, ast.Attribute)
            else ""
        )
        if name not in API_DOC_CALLS and not (
            isinstance(func, ast.Attribute) and name in ROUTE_METHODS
        ):
            continue
        for keyword in node.keywords:
            if keyword.arg in API_DOC_ARGUMENTS:
                found.update(id(child) for child in ast.walk(keyword.value))
    return found


def keyed_fallback_nodes(tree: ast.AST) -> set[int]:
    """Chinese fallback text passed beside its catalog key (`title=` with `title_key=`,
    a message with `message_key=`) is the rollback copy of a migrated message."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            # The same pairing in a dict literal: {"label": "重试", "label_key": "..."}.
            # A reference beside the text ("label_ref", "_title_ref") is the same pairing.
            keys = {key.value for key in node.keys if isinstance(key, ast.Constant)}
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and keys & {
                    f"{key.value}_key",
                    f"{key.value}_ref",
                    f"_{key.value}_ref",
                }:
                    found.update(id(child) for child in ast.walk(value))
            continue
        if not isinstance(node, ast.Call):
            continue
        names = {keyword.arg for keyword in node.keywords if keyword.arg}
        for keyword in node.keywords:
            if keyword.arg and f"{keyword.arg}_key" in names:
                found.update(id(child) for child in ast.walk(keyword.value))
        if "message_key" in names and node.args:
            found.update(id(child) for child in ast.walk(node.args[0]))
    return found


REGEX_FUNCTIONS = {
    "compile",
    "search",
    "match",
    "fullmatch",
    "sub",
    "subn",
    "findall",
    "finditer",
    "split",
}
LOG_NAMES = {"logger", "logging", "log", "_logger", "_log"}


def excluded_nodes(tree: ast.AST) -> set[int]:
    """String constants that are not interface text: docstrings and bare string statements,
    log calls, regex patterns (parsing data), OpenAPI documentation, setting-domain and built-in
    plugin titles, and keyed fallbacks."""
    found = api_doc_nodes(tree) | keyed_fallback_nodes(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            found.add(id(node.value))
        # A setting domain's title only labels the descriptor in code; no view renders it. A
        # built-in plugin's declared title is its identity: views render plugins.builtins.*
        # (BUILTIN_MESSAGE_KEYS, guarded by test_i18n_builtin_metadata)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id
            in (
                "register_setting",
                "plugin",
            )
        ):
            for keyword in node.keywords:
                if keyword.arg == "title":
                    found.add(id(keyword.value))
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        owner = node.func.value
        if isinstance(owner, ast.Name) and owner.id.lower() in LOG_NAMES:
            found.update(id(child) for child in ast.walk(node))
        if (
            isinstance(owner, ast.Name)
            and owner.id == "re"
            and node.func.attr in REGEX_FUNCTIONS
            and node.args
        ):
            found.update(id(child) for child in ast.walk(node.args[0]))
    return found


def _c_style_cjk_count(source: str, *, log_pattern: str | None = None) -> int:
    """Count bare-Chinese literals in Kotlin / JS sources, ignoring comments and logs."""
    i, n = 0, len(source)
    count = 0
    lines = source.splitlines()
    log_re = re.compile(log_pattern) if log_pattern else None
    while i < n:
        if source.startswith("/*", i):
            depth = 1
            i += 2
            while i < n and depth > 0:
                if source.startswith("/*", i):
                    depth += 1
                    i += 2
                elif source.startswith("*/", i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
            continue
        if source.startswith("//", i):
            nl = source.find("\n", i)
            i = n if nl < 0 else nl + 1
            continue
        if source.startswith('"""', i):
            start = i
            i += 3
            while i < n and not source.startswith('"""', i):
                i += 1
            end = min(n, i + 3)
            lit = source[start + 3 : i]
            i = end
            if HAN.search(lit):
                lineno = source[:start].count("\n") + 1
                end_lineno = source[:end].count("\n") + 1
                window = lines[max(0, lineno - 2) : min(len(lines), end_lineno)]
                if not any("i18n-ignore" in ln for ln in window):
                    count += 1
            continue
        if source[i] in ('"', "'", "`"):
            quote = source[i]
            start = i
            i += 1
            buf = []
            while i < n and source[i] != quote and (quote == "`" or source[i] != "\n"):
                if source[i] == "\\" and i + 1 < n:
                    buf.append(source[i + 1])
                    i += 2
                else:
                    buf.append(source[i])
                    i += 1
            if i < n and source[i] == quote:
                i += 1
            end = i
            lit = "".join(buf)
            if HAN.search(lit):
                lineno = source[:start].count("\n") + 1
                end_lineno = source[:end].count("\n") + 1
                window = lines[max(0, lineno - 2) : min(len(lines), end_lineno)]
                line_text = lines[lineno - 1] if lineno - 1 < len(lines) else ""
                if not any("i18n-ignore" in ln for ln in window) and not (
                    log_re and log_re.search(line_text)
                ):
                    count += 1
            continue
        i += 1
    return count


def _python_cjk_count(path: Path) -> int:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    docstrings = excluded_nodes(tree)
    lines = source.splitlines()
    return sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
        and HAN.search(node.value)
        and not any("i18n-ignore" in line for line in lines[max(0, node.lineno - 2) : node.lineno])
    )


def _swift_cjk_count(path: Path) -> int:
    source = path.read_text(encoding="utf-8")
    count = 0
    for literal in swift_literals(source):
        line_start = source.rfind("\n", 0, literal.start) + 1
        previous_start = source.rfind("\n", 0, max(0, line_start - 1)) + 1
        line_end = source.find("\n", literal.end)
        if (
            HAN.search(literal.text)
            and "i18n-ignore" not in source[previous_start : line_end if line_end >= 0 else None]
        ):
            count += 1
    return count


def baseline() -> dict[str, int]:
    counts = json.loads(
        subprocess.check_output(["node", str(ROOT / "scripts/i18n/web-baseline.mjs")])
    )
    for path in (ROOT / "src/movieclaw_api").rglob("*.py"):
        count = _python_cjk_count(path)
        if count:
            counts[str(path.relative_to(ROOT))] = count
    for path in (ROOT / "apps/apple").rglob("*.swift"):
        if any(part in path.parts for part in (".build", "DerivedData", "SourcePackages")) or any(
            part.endswith("Tests") for part in path.parts
        ):
            continue
        count = _swift_cjk_count(path)
        if count:
            counts[str(path.relative_to(ROOT))] = count
    for android_base in ("apps/android-core", "apps/android-tv", "apps/android"):
        base_dir = ROOT / android_base
        if not base_dir.is_dir():
            continue
        for path in base_dir.rglob("*.kt"):
            if set(path.parts) & {"test", "androidTest", "build", "generated"}:
                continue
            count = _c_style_cjk_count(
                path.read_text(encoding="utf-8"), log_pattern=r"\bLog\.[vdiwe]\s*\("
            )
            if count:
                counts[str(path.relative_to(ROOT))] = count
    desktop_ui_dir = ROOT / "apps/desktop/ui"
    if desktop_ui_dir.is_dir():
        for path in desktop_ui_dir.rglob("*.js"):
            if "locales" in path.parts:
                continue
            count = _c_style_cjk_count(
                path.read_text(encoding="utf-8"),
                log_pattern=r"\bconsole\.(?:log|info|warn|error|debug)\s*\(",
            )
            if count:
                counts[str(path.relative_to(ROOT))] = count
    mac_transcoder_dir = ROOT / "macos/MovieClawTranscoder/Sources"
    if mac_transcoder_dir.is_dir():
        for path in mac_transcoder_dir.rglob("*.swift"):
            if path.name.startswith("I18nCatalog"):
                continue
            count = _swift_cjk_count(path)
            if count:
                counts[str(path.relative_to(ROOT))] = count
    for win_sub in (
        "windows/MovieClawTranscoder/movieclaw_transcoder",
        "windows/MovieClawTranscoder/app",
    ):
        win_dir = ROOT / win_sub
        if not win_dir.is_dir():
            continue
        for path in win_dir.rglob("*.py"):
            if path.name == "i18n.py":
                continue
            count = _python_cjk_count(path)
            if count:
                counts[str(path.relative_to(ROOT))] = count
    return dict(sorted(counts.items()))


def main() -> int:
    warnings = []
    errors = check_catalogs(warnings)
    current = baseline()
    baseline_path = ROOT / "scripts/i18n/baseline.json"
    if "--write-baseline" in sys.argv:
        baseline_path.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n")
    else:
        previous = json.loads(baseline_path.read_text())
        for path, count in current.items():
            if count > previous.get(path, 0):
                errors.append(f"Bare Chinese increased: {path}: {previous.get(path, 0)} -> {count}")
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    for warning in unused_keys():
        print(warning, file=sys.stderr)
    print("i18n catalogs, Chinese preservation and ratchet passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
