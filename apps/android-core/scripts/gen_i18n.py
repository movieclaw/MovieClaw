#!/usr/bin/env python3
"""Generate compile-time type-safe Kotlin string catalogs and Android XML locale resources.

Reusable across:
  - apps/android-core/i18n/locales -> CoreStrings.kt
  - apps/android-tv/locales        -> TvStrings.kt + values*/strings.xml + locales_config.xml
  - apps/android/locales           -> MobileStrings.kt + values*/strings.xml + locales_config.xml
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re

LOCALES = ("zh-Hans", "en", "de", "es")
LEAKED_CJK_RE = re.compile(r"[\u3400-\u9fff，。！？：；「」《》、（）【】]")
TOKEN_RE = re.compile(r"%%|%(\d+\$)?(\.\d+|0\d+)?([sdf])|%")

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]


def parse_specifiers(locale: str, key: str, text: str) -> dict[int, tuple[str, str]]:
    """Validate printf specifiers in `text` and return {1-based index: (modifier, conversion)}."""
    specs: dict[int, tuple[str, str]] = {}
    implicit_count = 0
    explicit_count = 0
    for m in TOKEN_RE.finditer(text):
        raw = m.group(0)
        if raw == "%%":
            continue
        if raw == "%":
            snippet = text[max(0, m.start() - 10) : min(len(text), m.end() + 10)]
            raise ValueError(
                f"[{locale}] {key}: invalid bare '%' near {snippet!r} "
                "(use '%%' for literal percent)"
            )
        pos_group, mod_group, conv = m.group(1), m.group(2) or "", m.group(3)
        if pos_group is None:
            implicit_count += 1
            idx = implicit_count
        else:
            explicit_count += 1
            idx = int(pos_group[:-1])
        if implicit_count > 0 and explicit_count > 0:
            raise ValueError(
                f"[{locale}] {key}: cannot mix positional (%1$s) and non-positional (%s) specifiers"
            )
        if implicit_count > 1:
            raise ValueError(
                f"[{locale}] {key}: multiple format specifiers must be positional (%1$s, %2$d, ...)"
            )
        if idx < 1:
            raise ValueError(f"[{locale}] {key}: specifier index must be >= 1, got {idx}")
        prev = specs.get(idx)
        if prev is not None and prev != (mod_group, conv):
            raise ValueError(
                f"[{locale}] {key}: conflicting specifiers for argument %{idx}$: "
                f"{prev} vs {(mod_group, conv)}"
            )
        specs[idx] = (mod_group, conv)
    if specs:
        expected = list(range(1, max(specs) + 1))
        actual = sorted(specs)
        if actual != expected:
            raise ValueError(
                f"[{locale}] {key}: non-contiguous specifier indices {actual}, expected {expected}"
            )
    return specs


def load_and_validate(
    locales_dir: pathlib.Path,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[int, tuple[str, str]]]]:
    catalogs: dict[str, dict[str, str]] = {}
    for loc in LOCALES:
        path = locales_dir / f"{loc}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Missing locale catalog: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{path}: root must be a JSON object")
        clean: dict[str, str] = {}
        for k, v in data.items():
            if not isinstance(k, str) or not k.strip():
                raise ValueError(f"{path}: invalid empty key {k!r}")
            if not isinstance(v, str):
                raise ValueError(f"{path}: key {k!r} must map to a string, got {type(v).__name__}")
            clean[k] = v
        catalogs[loc] = clean

    base_keys = set(catalogs["zh-Hans"].keys())
    for loc in LOCALES[1:]:
        loc_keys = set(catalogs[loc].keys())
        missing = sorted(base_keys - loc_keys)
        extra = sorted(loc_keys - base_keys)
        if missing or extra:
            parts = []
            if missing:
                parts.append(f"missing={missing[:10]}")
            if extra:
                parts.append(f"extra={extra[:10]}")
            raise ValueError(
                f"[{loc}] key set mismatch vs zh-Hans in {locales_dir}: " + ", ".join(parts)
            )

    specs_by_key: dict[str, dict[int, tuple[str, str]]] = {}
    for key in sorted(base_keys):
        zh_specs = parse_specifiers("zh-Hans", key, catalogs["zh-Hans"][key])
        specs_by_key[key] = zh_specs
        for loc in ("en", "de", "es"):
            val = catalogs[loc][key]
            m = LEAKED_CJK_RE.search(val)
            if m:
                raise ValueError(
                    f"[{loc}] {key}: leaked Chinese character/punctuation "
                    f"{m.group(0)!r} (U+{ord(m.group(0)):04X}) in {val!r}"
                )
            loc_specs = parse_specifiers(loc, key, val)
            zh_convs = {idx: conv for idx, (_, conv) in zh_specs.items()}
            loc_convs = {idx: conv for idx, (_, conv) in loc_specs.items()}
            if loc_convs != zh_convs:
                raise ValueError(
                    f"[{loc}] {key}: printf specifier mismatch vs zh-Hans: "
                    f"{loc_convs} != {zh_convs} ({val!r} vs {catalogs['zh-Hans'][key]!r})"
                )

    return catalogs, specs_by_key


def to_camel_case(key: str) -> str:
    parts = [p for p in re.split(r"[._-]+", key) if p]
    if not parts:
        raise ValueError(f"Cannot convert key {key!r} to identifier")
    first = parts[0].lower() if parts[0].isupper() else parts[0][:1].lower() + parts[0][1:]
    rest = [
        p[:1].upper() + p[1:].lower() if p.isupper() else p[:1].upper() + p[1:] for p in parts[1:]
    ]
    ident = first + "".join(rest)
    if ident[0].isdigit():
        ident = "_" + ident
    if ident in {
        "object",
        "class",
        "val",
        "var",
        "fun",
        "in",
        "is",
        "when",
        "for",
        "return",
        "package",
        "interface",
        "get",
        "format",
    }:
        ident += "Text"
    return ident


def to_xml_name(key: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9_]", "_", key).strip("_").lower()
    if not name or name[0].isdigit():
        name = "s_" + name
    return name


def kotlin_escape(s: str) -> str:
    out = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "$":
            out.append("\\$")
        else:
            out.append(ch)
    return "".join(out)


def xml_escape(s: str) -> str:
    # Normalize any single implicit specifier to positional for Android AAPT2 safety
    def _pos(m: re.Match[str]) -> str:
        raw = m.group(0)
        if raw in ("%%", "%") or m.group(1) is not None:
            return raw
        return f"%1${m.group(2) or ''}{m.group(3)}"

    s = TOKEN_RE.sub(_pos, s)
    preserve_ws = len(s) > 0 and (s[0].isspace() or s[-1].isspace())
    escaped = (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    if not preserve_ws and escaped.startswith(("@", "?")):
        escaped = "\\" + escaped
    if preserve_ws:
        return f'"{escaped}"'
    return escaped


def render_kotlin(
    package_name: str,
    object_name: str,
    catalogs: dict[str, dict[str, str]],
    specs_by_key: dict[str, dict[int, tuple[str, str]]],
) -> str:
    keys = sorted(catalogs["zh-Hans"].keys())
    seen_methods: dict[str, str] = {}
    for k in keys:
        m = to_camel_case(k)
        if m in seen_methods:
            raise ValueError(
                f"Kotlin method name collision: {k!r} and {seen_methods[m]!r} both map to {m!r}"
            )
        seen_methods[m] = k

    lines: list[str] = [
        "// GENERATED BY apps/android-core/scripts/gen_i18n.py — DO NOT EDIT MANUALLY.",
        f"package {package_name}",
        "",
        "import io.movieclaw.core.i18n.AppLocale",
        "",
        f"object {object_name} {{",
        (
            "    fun get(key: String, locale: String = AppLocale.current): String = "
            "when (AppLocale.normalize(locale)) {"
        ),
        "        AppLocale.ZH_HANS -> ZH_HANS[key] ?: EN[key]",
        "        AppLocale.DE -> DE[key] ?: EN[key] ?: ZH_HANS[key]",
        "        AppLocale.ES -> ES[key] ?: EN[key] ?: ZH_HANS[key]",
        "        else -> EN[key] ?: ZH_HANS[key]",
        "    } ?: key",
        "",
        "    fun format(key: String, locale: String, vararg args: Any?): String =",
        "        String.format(AppLocale.javaLocale(locale), get(key, locale), *args)",
        "",
    ]

    for k in keys:
        method = to_camel_case(k)
        specs = specs_by_key[k]
        if not specs:
            lines.append(
                f"    fun {method}(locale: String = AppLocale.current): String = "
                f'get("{kotlin_escape(k)}", locale)'
            )
        else:
            params: list[str] = []
            call_args: list[str] = []
            for idx in sorted(specs):
                _, conv = specs[idx]
                pname = f"arg{idx}"
                if conv == "s":
                    params.append(f"{pname}: String")
                    call_args.append(pname)
                elif conv == "d":
                    params.append(f"{pname}: Number")
                    call_args.append(f"{pname}.toLong()")
                elif conv == "f":
                    params.append(f"{pname}: Number")
                    call_args.append(f"{pname}.toDouble()")
                else:
                    raise ValueError(f"Unsupported format conversion {conv!r} in {k}")
            params.append("locale: String = AppLocale.current")
            joined_params = ", ".join(params)
            joined_args = ", ".join(call_args)
            lines.append(
                f"    fun {method}({joined_params}): String = "
                f'format("{kotlin_escape(k)}", locale, {joined_args})'
            )

    lines.append("")
    loc_vars = [
        ("zh-Hans", "ZH_HANS", True),
        ("en", "EN", False),
        ("de", "DE", False),
        ("es", "ES", False),
    ]
    chunk_size = 200
    for loc_tag, const_name, ignore_cjk in loc_vars:
        cat = catalogs[loc_tag]
        chunks = [keys[i : i + chunk_size] for i in range(0, len(keys), chunk_size)] or [[]]
        chunk_calls = []
        for c_idx, chunk in enumerate(chunks):
            fn_name = f"build_{const_name.lower()}_{c_idx}"
            chunk_calls.append(f"{fn_name}(map)")
            lines.append(f"    private fun {fn_name}(map: MutableMap<String, String>) {{")
            suffix = " // i18n-ignore" if ignore_cjk else ""
            for k in chunk:
                raw_val = cat[k].replace("%%", "%") if not specs_by_key[k] else cat[k]
                lines.append(
                    f'        map["{kotlin_escape(k)}"] = "{kotlin_escape(raw_val)}"{suffix}'
                )
            lines.append("    }")
            lines.append("")
        lines.append(
            f"    private val {const_name}: Map<String, String> = "
            f"HashMap<String, String>({len(keys) * 2}).also {{ map ->"
        )
        for call in chunk_calls:
            lines.append(f"        {call}")
        lines.append("    }")
        lines.append("")

    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def render_strings_xml(
    catalog: dict[str, str], specs_by_key: dict[str, dict[int, tuple[str, str]]]
) -> str:
    keys = sorted(catalog.keys())
    seen_xml: dict[str, str] = {}
    for k in keys:
        xname = to_xml_name(k)
        if xname in seen_xml:
            raise ValueError(
                f"XML string name collision: {k!r} and {seen_xml[xname]!r} both map to {xname!r}"
            )
        seen_xml[xname] = k

    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        "<!-- GENERATED BY apps/android-core/scripts/gen_i18n.py — DO NOT EDIT MANUALLY. -->",
        (
            '<resources xmlns:tools="http://schemas.android.com/tools" '
            'tools:ignore="UnusedResources,TypographyDashes,TypographyQuotes,TypographyEllipsis">'
        ),
    ]
    for k in keys:
        xname = to_xml_name(k)
        raw_val = catalog[k].replace("%%", "%") if not specs_by_key[k] else catalog[k]
        fmt_attr = ' formatted="false"' if (not specs_by_key[k] and "%" in raw_val) else ""
        lines.append(f'    <string name="{xname}"{fmt_attr}>{xml_escape(raw_val)}</string>')
    lines.append("</resources>")
    lines.append("")
    return "\n".join(lines)


def render_locales_config_xml() -> str:
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        "<!-- GENERATED BY apps/android-core/scripts/gen_i18n.py — DO NOT EDIT MANUALLY. -->",
        '<locale-config xmlns:android="http://schemas.android.com/apk/res/android">',
    ]
    for loc in LOCALES:
        lines.append(f'    <locale android:name="{loc}" />')
    lines.append("</locale-config>")
    lines.append("")
    return "\n".join(lines)


def write_or_check(path: pathlib.Path, content: str, check: bool) -> None:
    if check:
        if not path.is_file() or path.read_text(encoding="utf-8") != content:
            raise SystemExit(
                f"Out-of-date generated file: {path} (re-run apps/android-core/scripts/gen_i18n.py)"
            )
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def generate_target(
    locales_dir: pathlib.Path,
    kotlin_out: pathlib.Path,
    package_name: str,
    object_name: str,
    res_dir: pathlib.Path | None = None,
    check: bool = False,
) -> int:
    catalogs, specs_by_key = load_and_validate(locales_dir)
    kt_code = render_kotlin(package_name, object_name, catalogs, specs_by_key)
    write_or_check(kotlin_out, kt_code, check)

    if res_dir is not None:
        # values/ = en fallback, values-en/ = explicit en (prevents multi-locale
        # [en-US, zh-CN] skipping values/ to values-zh/)
        xml_targets = [
            ("values", "en"),
            ("values-en", "en"),
            ("values-zh", "zh-Hans"),
            ("values-de", "de"),
            ("values-es", "es"),
        ]
        for folder, loc in xml_targets:
            write_or_check(
                res_dir / folder / "strings.xml",
                render_strings_xml(catalogs[loc], specs_by_key),
                check,
            )
        write_or_check(res_dir / "xml" / "locales_config.xml", render_locales_config_xml(), check)

    count = len(catalogs["zh-Hans"])
    mode = "Verified" if check else "Generated"
    print(
        f"{mode} {object_name} ({count} keys x 4 locales) -> {kotlin_out}"
        + (f" + {res_dir}" if res_dir else "")
    )
    return count


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--locales-dir", type=pathlib.Path, help="Directory containing {zh-Hans,en,de,es}.json"
    )
    parser.add_argument("--kotlin-out", type=pathlib.Path, help="Output Kotlin file path")
    parser.add_argument(
        "--package", dest="package_name", help="Kotlin package name for generated object"
    )
    parser.add_argument("--object-name", help="Kotlin object name (e.g. CoreStrings, TvStrings)")
    parser.add_argument(
        "--res-dir",
        type=pathlib.Path,
        help="Optional Android res/ directory for values*/strings.xml and xml/locales_config.xml",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify generated outputs match JSON catalogs without writing",
    )
    args = parser.parse_args(argv)

    if args.locales_dir:
        if not (args.kotlin_out and args.package_name and args.object_name):
            parser.error("--locales-dir requires --kotlin-out, --package, and --object-name")
        generate_target(
            args.locales_dir,
            args.kotlin_out,
            args.package_name,
            args.object_name,
            args.res_dir,
            args.check,
        )
        return

    # Default workspace targets
    core_kt = (
        "apps/android-core/i18n/src/main/kotlin/io/movieclaw/core/i18n/generated/CoreStrings.kt"
    )
    tv_kt = (
        "apps/android-tv/core/session/src/main/kotlin/"
        "io/movieclaw/androidtv/i18n/generated/TvStrings.kt"
    )
    mob_kt = "apps/android/app/src/main/java/io/movieclaw/android/i18n/generated/MobileStrings.kt"
    targets = [
        (
            REPO_ROOT / "apps/android-core/i18n/locales",
            REPO_ROOT / core_kt,
            "io.movieclaw.core.i18n",
            "CoreStrings",
            None,
        ),
        (
            REPO_ROOT / "apps/android-tv/locales",
            REPO_ROOT / tv_kt,
            "io.movieclaw.androidtv.i18n",
            "TvStrings",
            REPO_ROOT / "apps/android-tv/app/src/main/res",
        ),
        (
            REPO_ROOT / "apps/android/locales",
            REPO_ROOT / mob_kt,
            "io.movieclaw.android.i18n",
            "MobileStrings",
            REPO_ROOT / "apps/android/app/src/main/res",
        ),
    ]
    ran = 0
    for locales_dir, kotlin_out, pkg, obj, res_dir in targets:
        if (locales_dir / "zh-Hans.json").is_file():
            generate_target(locales_dir, kotlin_out, pkg, obj, res_dir, args.check)
            ran += 1
    if ran == 0:
        raise SystemExit(
            "No locale catalogs found; pass --locales-dir or create locales/zh-Hans.json"
        )


if __name__ == "__main__":
    main()
