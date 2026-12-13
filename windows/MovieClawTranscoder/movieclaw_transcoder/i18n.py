"""纯标准库四语言国际化（``zh-Hans`` / ``en`` / ``de`` / ``es`` + ``auto``）。

中文（``zh-Hans``）是事实源；英语（``en``）、德语（``de``）、西班牙语（``es``）遵循
``docs/i18n/glossary.md``。Windows 上优先读系统界面语言（``GetUserDefaultUILanguage`` /
``LCIDToLocaleName``），其余平台回退到 ``MOVIECLAW_TRANSCODER_LANG`` / ``LC_ALL`` / ``LANG``。
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
from collections.abc import Sequence
from typing import Any

SUPPORTED_LOCALES: tuple[str, ...] = ("zh-Hans", "en", "de", "es")
LANGUAGE_PREFERENCES: tuple[str, ...] = ("auto", *SUPPORTED_LOCALES)

#: 语言选项始终使用自称，不使用国旗（docs/i18n/glossary.md）
LANGUAGE_AUTONYMS: dict[str, str] = {
    "zh-Hans": "简体中文",  # i18n-ignore
    "en": "English",  # i18n-ignore
    "de": "Deutsch",  # i18n-ignore
    "es": "Español",  # i18n-ignore
}

_LOCALE_NAME_MAX_LENGTH = 85
_LOCALE_ALLOW_NEUTRAL_NAMES = 0x08000000
_WIN_PRIMARY_LANG_MAP: dict[int, str] = {
    0x04: "zh-Hans",  # LANG_CHINESE
    0x07: "de",  # LANG_GERMAN
    0x09: "en",  # LANG_ENGLISH
    0x0A: "es",  # LANG_SPANISH
}

_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_PROTOCOL_VERSION_MISMATCH_RE = re.compile(
    r"Worker\s*协议版本[（(](\d+)[）)]与服务端[（(](\d+)[）)]不一致"  # i18n-ignore
)
_SERVER_CLOSED_PREFIX_RE = re.compile(
    r"^服务端关闭了连接[（(](\d+)[）)][：:]\s*(.+)$"  # i18n-ignore
)

_lock = threading.RLock()
_language_preference: str = "auto"


def contains_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def normalize_locale(raw: str | None, *, default: str = "zh-Hans") -> str:
    """把任意语言标签规整到 ``zh-Hans`` / ``en`` / ``de`` / ``es``。

    ``zh* -> zh-Hans``，``de* -> de``，``es* -> es``，``en* -> en``；
    其它非空语言（如 ``fr``、``ja``）统一回退到 ``en``；空值或 ``C`` / ``POSIX`` 取 ``default``。
    """
    if not isinstance(raw, str):
        return default
    cleaned = raw.strip()
    if not cleaned:
        return default
    base = cleaned.split(".", 1)[0].split("@", 1)[0].strip()
    if base.lower() in ("", "c", "posix"):
        return default
    tag = base.replace("_", "-").lower()
    primary = tag.split("-", 1)[0]
    if primary in ("zh", "zho", "chi") or tag.startswith("zh"):
        return "zh-Hans"
    if primary in ("de", "deu", "ger") or tag.startswith("de"):
        return "de"
    if primary in ("es", "spa") or (primary != "est" and tag.startswith("es")):
        return "es"
    if primary in ("en", "eng") or tag.startswith("en"):
        return "en"
    return "en"


def normalize_language_preference(raw: str | None) -> str:
    """规整用户配置的语言偏好：``auto | zh-Hans | en | de | es``。"""
    if not isinstance(raw, str):
        return "auto"
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() == "auto":
        return "auto"
    return normalize_locale(cleaned, default="en")


def _detect_windows_ui_locale(kernel32: Any = None) -> str | None:
    """读取 Windows 当前用户的显示语言（``GetUserDefaultUILanguage`` + ``LCIDToLocaleName``）。"""
    if kernel32 is None:
        windll = getattr(ctypes, "windll", None)
        kernel32 = getattr(windll, "kernel32", None) if windll is not None else None
    if kernel32 is None:
        return None
    try:
        lang_id = int(kernel32.GetUserDefaultUILanguage()) & 0xFFFF
    except Exception:  # noqa: BLE001
        return None
    if not lang_id:
        return None
    try:
        buf = ctypes.create_unicode_buffer(_LOCALE_NAME_MAX_LENGTH)
        length = int(
            kernel32.LCIDToLocaleName(
                lang_id, buf, _LOCALE_NAME_MAX_LENGTH, _LOCALE_ALLOW_NEUTRAL_NAMES
            )
        )
        if length > 0 and buf.value:
            return normalize_locale(buf.value, default="en")
    except Exception:  # noqa: BLE001
        pass
    return _WIN_PRIMARY_LANG_MAP.get(lang_id & 0x03FF, "en")


def detect_system_locale() -> str:
    """探测系统语言：环境变量优先；Windows 走 Win32 UI 语言；其余平台读 LC_ALL / LANG。"""
    override = (os.environ.get("MOVIECLAW_TRANSCODER_LANG") or "").strip()
    if override and override.lower() != "auto":
        return normalize_locale(override)
    if sys.platform == "win32":
        win_locale = _detect_windows_ui_locale()
        if win_locale:
            return win_locale
    for var in ("LC_ALL", "LANG"):
        raw = (os.environ.get(var) or "").strip()
        if raw and raw.lower() not in ("c", "posix", "c.utf-8", "c.utf8"):
            return normalize_locale(raw)
    return "zh-Hans"


def set_language(preference: str | None) -> str:
    """设置语言偏好（``auto | zh-Hans | en | de | es``），返回当前生效语言。"""
    global _language_preference
    normalized = normalize_language_preference(preference)
    with _lock:
        _language_preference = normalized
    return get_locale()


def get_language() -> str:
    """返回当前配置的语言偏好（``auto | zh-Hans | en | de | es``）。"""
    with _lock:
        return _language_preference


def get_locale() -> str:
    """返回当前实际生效的界面语言（``zh-Hans | en | de | es``）。"""
    pref = get_language()
    if pref != "auto":
        return pref
    return detect_system_locale()


def language_options(*, locale: str | None = None) -> list[tuple[str, str]]:
    """返回语言选择器选项 ``[(code, label), ...]``：``auto`` 本地化，其余四项固定使用自称。"""
    active = normalize_locale(locale) if locale else get_locale()
    return [
        ("auto", t("app.language.auto", locale=active)),
        *(
            (code, LANGUAGE_AUTONYMS[code])
            for code in SUPPORTED_LOCALES
        ),
    ]


def join_list(items: Sequence[str], *, locale: str | None = None) -> str:
    active = normalize_locale(locale) if locale else get_locale()
    separator = "、" if active == "zh-Hans" else ", "  # i18n-ignore
    return separator.join(items)


def t(key: str, *, locale: str | None = None, **kwargs: object) -> str:
    active = normalize_locale(locale) if locale else get_locale()
    entry = MESSAGES[key]
    template = entry.get(active) or entry["en"]
    return template.format(**kwargs) if kwargs else template


def localize_wire_reason(
    reason: str,
    *,
    rejection: str | None = None,
    locale: str | None = None,
) -> str:
    """把服务端 WebSocket 关闭帧里的固定中文理由映射为当前语言，消除非中文界面的协议文案泄漏。"""
    active = normalize_locale(locale) if locale else get_locale()
    text = (reason or "").strip()
    if rejection == "auth":
        return (
            text if (active == "zh-Hans" and text) else t("protocol.rejection.auth", locale=active)
        )
    if rejection == "remote_disabled":
        return (
            text
            if (active == "zh-Hans" and text)
            else t("protocol.rejection.remote_disabled", locale=active)
        )
    if not text or active == "zh-Hans":
        return text

    wrapped = _SERVER_CLOSED_PREFIX_RE.match(text)
    if wrapped:
        code, inner = wrapped.group(1), wrapped.group(2)
        translated_inner = localize_wire_reason(inner, locale=active)
        return t(
            "ws.error.server_closed_with_reason",
            locale=active,
            code=code,
            reason=translated_inner,
        )

    if any(word in text for word in ("凭证", "吊销", "注销")):  # i18n-ignore
        return t("protocol.rejection.auth", locale=active)
    if "尚未启用远程转码" in text or "未启用远程转码" in text:  # i18n-ignore
        return t("protocol.rejection.remote_disabled", locale=active)
    mismatch = _PROTOCOL_VERSION_MISMATCH_RE.search(text)
    if mismatch:
        return t(
            "protocol.rejection.version_mismatch",
            locale=active,
            worker=mismatch.group(1),
            server=mismatch.group(2),
        )
    bad_hello_words = ("hello 格式错误", "worker.hello", "首条消息", "消息格式")  # i18n-ignore
    if any(word in text for word in bad_hello_words):
        return t("protocol.rejection.bad_hello", locale=active)
    if "worker_id" in text and contains_cjk(text):
        return t("protocol.rejection.bad_worker_id", locale=active)
    if any(word in text for word in ("硬件转码", "编码器", "能力")):  # i18n-ignore
        return t("protocol.rejection.unsupported_capabilities", locale=active)
    if "连接已替换" in text:  # i18n-ignore
        return t("protocol.rejection.replaced", locale=active)
    if "握手超时" in text:  # i18n-ignore
        return t("protocol.rejection.handshake_timeout", locale=active)
    if any(word in text for word in ("正在关闭", "服务重启", "重启")):  # i18n-ignore
        return t("protocol.rejection.server_stopping", locale=active)
    if contains_cjk(text):
        return t("client.error.nas_rejected", locale=active)
    return text


MESSAGES: dict[str, dict[str, str]] = {
    # -- 通用白名单 (common.*) -------------------------------------------------
    "common.cancel": {
        "zh-Hans": "取消",
        "en": "Cancel",
        "de": "Abbrechen",
        "es": "Cancelar",
    },
    "common.retry": {
        "zh-Hans": "重试",
        "en": "Retry",
        "de": "Erneut versuchen",
        "es": "Reintentar",
    },
    "common.none": {
        "zh-Hans": "无",
        "en": "None",
        "de": "Keine",
        "es": "Ninguno",
    },
    "common.unknown": {
        "zh-Hans": "未知",
        "en": "Unknown",
        "de": "Unbekannt",
        "es": "Desconocido",
    },
    "common.error.already_running": {
        "zh-Hans": "MovieClaw 转码器已经在这台电脑上运行了（同机只允许一个）",
        "en": (
            "MovieClaw Transcoder is already running on this computer (only one instance is "
            "allowed)."
        ),
        "de": "MovieClaw Transcoder läuft bereits auf diesem Computer (nur eine Instanz erlaubt).",
        "es": (
            "MovieClaw Transcodificador ya se está ejecutando en este equipo (solo se permite "
            "una instancia)."
        ),
    },
    # -- 协议关闭理由本地化 (protocol.*) ----------------------------------------
    "protocol.rejection.auth": {
        "zh-Hans": "凭证无效或已被吊销",
        "en": "Credentials are invalid or have been revoked",
        "de": "Zugangsdaten sind ungültig oder wurden widerrufen",
        "es": "Las credenciales no son válidas o se han revocado",
    },
    "protocol.rejection.remote_disabled": {
        "zh-Hans": "服务端尚未启用远程转码",
        "en": "Remote transcoding is not enabled on the server",
        "de": "Ferntranskodierung ist auf dem Server noch nicht aktiviert",
        "es": "La transcodificación remota aún no está activada en el servidor",
    },
    "protocol.rejection.version_mismatch": {
        "zh-Hans": (
            "Worker 协议版本（{worker}）与服务端（{server}）不一致，"
            "请把 Worker 与服务端更新到同一版本"
        ),
        "en": (
            "Transcoder protocol version ({worker}) does not match the server ({server}). "
            "Update both to the same version."
        ),
        "de": (
            "Protokollversion des Transcoders ({worker}) stimmt nicht mit dem Server ({server}) "
            "überein. Aktualisiere beide auf dieselbe Version."
        ),
        "es": (
            "La versión de protocolo del transcodificador ({worker}) no coincide con la del "
            "servidor ({server}). Actualiza ambos a la misma versión."
        ),
    },
    "protocol.rejection.bad_hello": {
        "zh-Hans": "Worker hello 格式错误",
        "en": "Invalid transcoder handshake message",
        "de": "Ungültige Handshake-Nachricht vom Transcoder",
        "es": "Mensaje de saludo del transcodificador no válido",
    },
    "protocol.rejection.bad_worker_id": {
        "zh-Hans": "Worker 设备标识不合法",
        "en": "Invalid transcoder device identifier",
        "de": "Ungültige Gerätekennung des Transcoders",
        "es": "Identificador de dispositivo del transcodificador no válido",
    },
    "protocol.rejection.unsupported_capabilities": {
        "zh-Hans": "这台电脑不满足远程硬件转码条件",
        "en": "This computer does not meet the server's hardware transcoding requirements",
        "de": (
            "Dieser Computer erfüllt die Anforderungen des Servers für Hardware-Transkodierung "
            "nicht"
        ),
        "es": "Este equipo no cumple los requisitos de transcodificación por hardware del servidor",
    },
    "protocol.rejection.replaced": {
        "zh-Hans": "连接已替换",
        "en": "Connection was replaced by another session",
        "de": "Verbindung wurde durch eine andere Sitzung ersetzt",
        "es": "La conexión fue reemplazada por otra sesión",
    },
    "protocol.rejection.handshake_timeout": {
        "zh-Hans": "握手超时",
        "en": "Handshake timed out",
        "de": "Zeitüberschreitung beim Handshake",
        "es": "Tiempo de espera agotado durante el saludo",
    },
    "protocol.rejection.server_stopping": {
        "zh-Hans": "服务端正在重启",
        "en": "Server is restarting",
        "de": "Server wird neu gestartet",
        "es": "El servidor se está reiniciando",
    },
    # -- 配对 (pairing.*) ------------------------------------------------------
    "pairing.error.unreachable": {
        "zh-Hans": "连不上 {server}：{error}",
        "en": "Cannot reach {server}: {error}",
        "de": "{server} ist nicht erreichbar: {error}",
        "es": "No se puede conectar con {server}: {error}",
    },
    "pairing.error.unexpected_response": {
        "zh-Hans": "{server} 没有按预期应答（HTTP {status}），地址对吗？",
        "en": "{server} did not respond as expected (HTTP {status}). Is the address right?",
        "de": "{server} hat nicht wie erwartet geantwortet (HTTP {status}). Stimmt die Adresse?",
        "es": "{server} no respondió como se esperaba (HTTP {status}). ¿Es correcta la dirección?",
    },
    "pairing.error.not_movieclaw": {
        "zh-Hans": "{server} 看起来不是 MovieClaw（service={service}）",
        "en": "{server} does not look like MovieClaw (service={service})",
        "de": "{server} scheint kein MovieClaw zu sein (service={service})",
        "es": "{server} no parece ser MovieClaw (service={service})",
    },
    "pairing.error.request_failed": {
        "zh-Hans": "发起配对失败（HTTP {status}）：{message}",
        "en": "Failed to start pairing (HTTP {status}): {message}",
        "de": "Kopplung konnte nicht gestartet werden (HTTP {status}): {message}",
        "es": "No se pudo iniciar la vinculación (HTTP {status}): {message}",
    },
    "pairing.error.failed_http": {
        "zh-Hans": "配对失败（HTTP {status}）",
        "en": "Pairing failed (HTTP {status})",
        "de": "Kopplung fehlgeschlagen (HTTP {status})",
        "es": "Error de vinculación (HTTP {status})",
    },
    "pairing.error.cancelled": {
        "zh-Hans": "已取消配对",
        "en": "Pairing cancelled",
        "de": "Kopplung abgebrochen",
        "es": "Vinculación cancelada",
    },
    "pairing.error.expired": {
        "zh-Hans": "配对码已过期（5 分钟内没有批准），请重新运行",
        "en": "Pairing code expired (not approved within 5 minutes). Please try again.",
        "de": (
            "Kopplungscode abgelaufen (nicht innerhalb von 5 Minuten bestätigt). Bitte erneut "
            "versuchen."
        ),
        "es": (
            "El código de vinculación ha caducado (no se aprobó en 5 minutos). Inténtalo de "
            "nuevo."
        ),
    },
    # -- WebSocket (ws.*) ------------------------------------------------------
    "ws.error.server_closed": {
        "zh-Hans": "服务端关闭了连接（{code}）",
        "en": "Server closed the connection ({code})",
        "de": "Server hat die Verbindung geschlossen ({code})",
        "es": "El servidor cerró la conexión ({code})",
    },
    "ws.error.server_closed_with_reason": {
        "zh-Hans": "服务端关闭了连接（{code}）：{reason}",
        "en": "Server closed the connection ({code}): {reason}",
        "de": "Server hat die Verbindung geschlossen ({code}): {reason}",
        "es": "El servidor cerró la conexión ({code}): {reason}",
    },
    "ws.error.handshake_rejected": {
        "zh-Hans": "NAS 拒绝了连接（HTTP {status}）",
        "en": "NAS rejected the connection (HTTP {status})",
        "de": "NAS hat die Verbindung abgelehnt (HTTP {status})",
        "es": "El NAS rechazó la conexión (HTTP {status})",
    },
    "ws.error.invalid_url": {
        "zh-Hans": "不是 WebSocket 地址：{url}",
        "en": "Not a WebSocket URL: {url}",
        "de": "Keine WebSocket-Adresse: {url}",
        "es": "No es una dirección WebSocket: {url}",
    },
    "ws.error.handshake_timeout": {
        "zh-Hans": "WebSocket 握手超时",
        "en": "WebSocket handshake timed out",
        "de": "Zeitüberschreitung beim WebSocket-Handshake",
        "es": "Tiempo de espera agotado en el saludo WebSocket",
    },
    "ws.error.handshake_no_response": {
        "zh-Hans": "WebSocket 握手无响应",
        "en": "No response during WebSocket handshake",
        "de": "Keine Antwort beim WebSocket-Handshake",
        "es": "Sin respuesta durante el saludo WebSocket",
    },
    "ws.error.handshake_bad_accept": {
        "zh-Hans": "WebSocket 握手校验失败（Sec-WebSocket-Accept 不符）",
        "en": "WebSocket handshake verification failed (Sec-WebSocket-Accept mismatch)",
        "de": (
            "WebSocket-Handshake-Prüfung fehlgeschlagen (Sec-WebSocket-Accept stimmt nicht "
            "überein)"
        ),
        "es": "Falló la verificación del saludo WebSocket (Sec-WebSocket-Accept no coincide)",
    },
    "ws.error.connection_closed": {
        "zh-Hans": "连接已关闭",
        "en": "Connection closed",
        "de": "Verbindung geschlossen",
        "es": "Conexión cerrada",
    },
    # -- 控制连接 (client.*) ---------------------------------------------------
    "client.error.nas_rejected": {
        "zh-Hans": "NAS 拒绝了连接",
        "en": "NAS rejected the connection",
        "de": "NAS hat die Verbindung abgelehnt",
        "es": "El NAS rechazó la conexión",
    },
    "client.error.http_403": {
        "zh-Hans": (
            "NAS 拒绝了连接（HTTP 403）：请确认网页「应用 → 远程转码」已经打开；"
            "已经打开的话，说明这台电脑的授权已失效，请重新配对（--reset）"
        ),
        "en": (
            "NAS rejected the connection (HTTP 403): make sure Apps → Remote transcoding is "
            "enabled in the web app; if it is already enabled, authorization for this computer "
            "has expired—please re-pair (--reset)"
        ),
        "de": (
            "NAS hat die Verbindung abgelehnt (HTTP 403): Prüfe in der Weboberfläche, ob Apps → "
            "Ferntranskodierung aktiviert ist; falls ja, ist die Autorisierung dieses Computers "
            "abgelaufen – bitte neu koppeln (--reset)"
        ),
        "es": (
            "El NAS rechazó la conexión (HTTP 403): asegúrate de que Aplicaciones → "
            "Transcodificación remota esté activada en la web; si ya lo está, la autorización "
            "de este equipo ha caducado; vuelve a vincular (--reset)"
        ),
    },
    "client.error.http_404": {
        "zh-Hans": "NAS 上找不到远程转码接口（HTTP 404）：地址可能填错了，或 movieclaw 版本太旧",
        "en": (
            "Remote transcoding endpoint not found on NAS (HTTP 404): the address may be wrong, "
            "or MovieClaw is too old"
        ),
        "de": (
            "Ferntranskodierungs-Schnittstelle auf dem NAS nicht gefunden (HTTP 404): Die "
            "Adresse ist möglicherweise falsch oder die MovieClaw-Version zu alt"
        ),
        "es": (
            "No se encontró la interfaz de transcodificación remota en el NAS (HTTP 404): la "
            "dirección puede ser incorrecta o la versión de MovieClaw es demasiado antigua"
        ),
    },
    "client.error.http_5xx": {
        "zh-Hans": "NAS 暂时不可用（HTTP {status}），稍后自动重连",
        "en": "NAS is temporarily unavailable (HTTP {status}); will reconnect automatically",
        "de": (
            "NAS ist vorübergehend nicht erreichbar (HTTP {status}); automatische "
            "Wiederverbindung folgt"
        ),
        "es": (
            "El NAS no está disponible temporalmente (HTTP {status}); se reconectará "
            "automáticamente"
        ),
    },
    "client.error.handshake_timeout": {
        "zh-Hans": "{seconds} 秒内没有完成握手",
        "en": "Handshake did not complete within {seconds} seconds",
        "de": "Handshake wurde nicht innerhalb von {seconds} Sekunden abgeschlossen",
        "es": "El saludo no se completó en {seconds} segundos",
    },
    "client.error.server_silence": {
        "zh-Hans": "NAS 超过 {seconds} 秒没有任何响应，主动断开重连",
        "en": "No response from NAS for over {seconds} seconds; reconnecting",
        "de": "Seit über {seconds} Sekunden keine Antwort vom NAS; Verbindung wird neu aufgebaut",
        "es": "Sin respuesta del NAS durante más de {seconds} segundos; reconectando",
    },
    "client.error.max_jobs_reached": {
        "zh-Hans": "Worker 并发已满",
        "en": "Transcoder concurrency limit reached",
        "de": "Parallelitätsgrenze des Transcoders erreicht",
        "es": "Límite de concurrencia del transcodificador alcanzado",
    },
    # -- 能力探测 (probe.*) ----------------------------------------------------
    "probe.error.not_found": {
        "zh-Hans": (
            "找不到 ffmpeg：{ffmpeg}。请用 --ffmpeg 指定 ffmpeg.exe 的路径（推荐 jellyfin-ffmpeg）"
        ),
        "en": (
            "ffmpeg not found: {ffmpeg}. Specify the path to ffmpeg.exe with --ffmpeg "
            "(jellyfin-ffmpeg recommended)"
        ),
        "de": (
            "ffmpeg nicht gefunden: {ffmpeg}. Gib den Pfad zu ffmpeg.exe mit --ffmpeg an "
            "(jellyfin-ffmpeg empfohlen)"
        ),
        "es": (
            "No se encontró ffmpeg: {ffmpeg}. Indica la ruta de ffmpeg.exe con --ffmpeg (se "
            "recomienda jellyfin-ffmpeg)"
        ),
    },
    "probe.error.cannot_run": {
        "zh-Hans": "ffmpeg 无法运行：{error}（{ffmpeg}）",
        "en": "Failed to run ffmpeg: {error} ({ffmpeg})",
        "de": "ffmpeg konnte nicht ausgeführt werden: {error} ({ffmpeg})",
        "es": "No se pudo ejecutar ffmpeg: {error} ({ffmpeg})",
    },
    "probe.error.exit_code": {
        "zh-Hans": "ffmpeg 无法运行（退出码 {code}）：{ffmpeg}",
        "en": "Failed to run ffmpeg (exit code {code}): {ffmpeg}",
        "de": "ffmpeg konnte nicht ausgeführt werden (Exit-Code {code}): {ffmpeg}",
        "es": "No se pudo ejecutar ffmpeg (código de salida {code}): {ffmpeg}",
    },
    "probe.error.missing_nvenc": {
        "zh-Hans": (
            "这份 ffmpeg 没有 h264_nvenc 编码器，不能登记为硬件转码 Worker。"
            "请换一份带 NVENC 的构建（推荐 jellyfin-ffmpeg 的 Windows 版）"
        ),
        "en": (
            "This ffmpeg build lacks the h264_nvenc encoder and cannot register as a hardware "
            "transcoding worker. Use an NVENC-enabled build (jellyfin-ffmpeg for Windows "
            "recommended)."
        ),
        "de": (
            "Diesem ffmpeg-Build fehlt der Encoder h264_nvenc, daher kann er nicht als "
            "Hardware-Transcoder registriert werden. Verwende einen Build mit NVENC "
            "(jellyfin-ffmpeg für Windows empfohlen)."
        ),
        "es": (
            "Esta compilación de ffmpeg no incluye el codificador h264_nvenc y no puede "
            "registrarse como transcodificador por hardware. Usa una compilación con NVENC (se "
            "recomienda jellyfin-ffmpeg para Windows)."
        ),
    },
    "probe.error.missing_filters": {
        "zh-Hans": (
            "这份 ffmpeg 缺少滤镜 {filters}：NAS 的 NVENC 命令链与 HDR 色调映射要用到，"
            "请换 jellyfin-ffmpeg（上游 ffmpeg 没有这些）"
        ),
        "en": (
            "This ffmpeg build is missing filters ({filters}) required for the NAS NVENC "
            "pipeline and HDR tone mapping. Switch to jellyfin-ffmpeg (upstream ffmpeg does not "
            "include them)."
        ),
        "de": (
            "Diesem ffmpeg-Build fehlen Filter ({filters}), die für die NVENC-Pipeline des NAS "
            "und das HDR-Tonemapping benötigt werden. Wechsle zu jellyfin-ffmpeg "
            "(Upstream-ffmpeg enthält sie nicht)."
        ),
        "es": (
            "A esta compilación de ffmpeg le faltan filtros ({filters}) necesarios para la "
            "cadena NVENC del NAS y el mapeo de tonos HDR. Cambia a jellyfin-ffmpeg (el ffmpeg "
            "oficial no los incluye)."
        ),
    },
    "probe.error.scale_cuda_no_format": {
        "zh-Hans": (
            "这份 ffmpeg 的 scale_cuda 不认 format 选项，NAS 的命令链跑不起来，请换 jellyfin-ffmpeg"
        ),
        "en": (
            "scale_cuda in this ffmpeg build does not support the format option required by the "
            "NAS pipeline. Switch to jellyfin-ffmpeg."
        ),
        "de": (
            "scale_cuda in diesem ffmpeg-Build unterstützt die Option format nicht, die für die "
            "NAS-Pipeline erforderlich ist. Wechsle zu jellyfin-ffmpeg."
        ),
        "es": (
            "El filtro scale_cuda de esta compilación de ffmpeg no admite la opción format "
            "requerida por el NAS. Cambia a jellyfin-ffmpeg."
        ),
    },
    "probe.error.nvenc_self_test_failed": {
        "zh-Hans": (
            "NVENC 自检失败，这台机器现在转不了码：{detail}。"
            "请确认已安装 NVIDIA 驱动、显卡支持 NVENC，且没有被别的程序占满编码会话"
        ),
        "en": (
            "NVENC self-test failed; this computer cannot transcode right now: {detail}. Make "
            "sure the NVIDIA driver is installed, the GPU supports NVENC, and encoding sessions "
            "are not exhausted by other apps."
        ),
        "de": (
            "NVENC-Selbsttest fehlgeschlagen; dieser Computer kann derzeit nicht transkodieren: "
            "{detail}. Stelle sicher, dass der NVIDIA-Treiber installiert ist, die Grafikkarte "
            "NVENC unterstützt und keine anderen Programme alle Kodierungssitzungen belegen."
        ),
        "es": (
            "Falló la autoprueba de NVENC; este equipo no puede transcodificar ahora mismo: "
            "{detail}. Asegúrate de que el controlador NVIDIA esté instalado, la tarjeta "
            "gráfica admita NVENC y otros programas no hayan agotado las sesiones de "
            "codificación."
        ),
    },
    # -- 任务、上传与切段 (job.* / uploader.* / segmenter.*) -------------------
    "job.error.read_output_failed": {
        "zh-Hans": "读 ffmpeg 输出失败：{error}",
        "en": "Failed to read ffmpeg output: {error}",
        "de": "Ausgabe von ffmpeg konnte nicht gelesen werden: {error}",
        "es": "Error al leer la salida de ffmpeg: {error}",
    },
    "job.error.missing_ffmpeg_args": {
        "zh-Hans": "任务缺少 ffmpeg_args",
        "en": "Job is missing ffmpeg_args",
        "de": "Dem Auftrag fehlen ffmpeg_args",
        "es": "A la tarea le faltan ffmpeg_args",
    },
    "job.error.upload_timeout": {
        "zh-Hans": "产物回传超过 {seconds} 秒没有传完",
        "en": "Artifact upload did not finish within {seconds} seconds",
        "de": "Artefakt-Upload wurde nicht innerhalb von {seconds} Sekunden abgeschlossen",
        "es": "La subida de artefactos no terminó en {seconds} segundos",
    },
    "job.error.ffmpeg_exit_code": {
        "zh-Hans": "ffmpeg 退出码 {code}",
        "en": "ffmpeg exited with code {code}",
        "de": "ffmpeg beendet mit Exit-Code {code}",
        "es": "ffmpeg terminó con código de salida {code}",
    },
    "job.error.missing_stream_url": {
        "zh-Hans": "渐进式任务里找不到 stream.mp4 的产物地址",
        "en": "Progressive job is missing the stream.mp4 artifact URL",
        "de": "Im progressiven Auftrag fehlt die Artefaktadresse für stream.mp4",
        "es": "Falta la dirección del artefacto stream.mp4 en la tarea progresiva",
    },
    "job.error.stall": {
        "zh-Hans": "ffmpeg {seconds} 秒没有新的进度",
        "en": "ffmpeg made no progress for {seconds} seconds",
        "de": "ffmpeg hat seit {seconds} Sekunden keinen Fortschritt gemeldet",
        "es": "ffmpeg lleva {seconds} segundos sin progreso",
    },
    "job.error.stall_before_first_frame": {
        "zh-Hans": "ffmpeg {seconds} 秒没有新的进度（起转后一直没有出第一帧）",
        "en": "ffmpeg made no progress for {seconds} seconds (no first frame produced after start)",
        "de": (
            "ffmpeg hat seit {seconds} Sekunden keinen Fortschritt gemeldet (seit dem Start "
            "kein erster Frame ausgegeben)"
        ),
        "es": (
            "ffmpeg lleva {seconds} segundos sin progreso (no se generó el primer fotograma "
            "tras iniciar)"
        ),
    },
    "uploader.error.cancelled": {
        "zh-Hans": "上传已取消",
        "en": "Upload cancelled",
        "de": "Upload abgebrochen",
        "es": "Subida cancelada",
    },
    "uploader.error.nas_http": {
        "zh-Hans": "NAS 返回 HTTP {status}",
        "en": "NAS returned HTTP {status}",
        "de": "NAS antwortete mit HTTP {status}",
        "es": "El NAS devolvió HTTP {status}",
    },
    "uploader.error.connect_failed": {
        "zh-Hans": "连接 NAS 失败：{error}",
        "en": "Failed to connect to NAS: {error}",
        "de": "Verbindung zum NAS fehlgeschlagen: {error}",
        "es": "Error al conectar con el NAS: {error}",
    },
    "segmenter.error.invalid_box_size": {
        "zh-Hans": "分片化 MP4 里出现了长度不合理的盒子（{kind} {size} 字节）",
        "en": "Fragmented MP4 contains a box with an invalid size ({kind}, {size} bytes)",
        "de": "Fragmentiertes MP4 enthält eine Box mit ungültiger Größe ({kind}, {size} Byte)",
        "es": "El MP4 fragmentado contiene una caja con un tamaño no válido ({kind}, {size} bytes)",
    },
    # -- 命令行入口 (cli.*) ----------------------------------------------------
    "cli.description": {
        "zh-Hans": "MovieClaw 转码器（Windows）：把 NAS 的硬件转码交给这台电脑的 NVIDIA 显卡。",
        "en": (
            "MovieClaw Transcoder (Windows): offload NAS hardware transcoding to this "
            "computer's NVIDIA GPU."
        ),
        "de": (
            "MovieClaw Transcoder (Windows): Hardware-Transkodierung des NAS auf die "
            "NVIDIA-Grafikkarte dieses Computers auslagern."
        ),
        "es": (
            "MovieClaw Transcodificador (Windows): delega la transcodificación por hardware del "
            "NAS en la tarjeta NVIDIA de este equipo."
        ),
    },
    "cli.arg.server": {
        "zh-Hans": "NAS 地址，如 http://192.168.1.5:3000；记在配置里，只需给一次",
        "en": "NAS address, e.g. http://192.168.1.5:3000; saved in config, only needed once",
        "de": (
            "NAS-Adresse, z. B. http://192.168.1.5:3000; wird gespeichert und muss nur einmal "
            "angegeben werden"
        ),
        "es": (
            "Dirección del NAS, p. ej. http://192.168.1.5:3000; se guarda en la configuración y "
            "solo hace falta una vez"
        ),
    },
    "cli.arg.ffmpeg": {
        "zh-Hans": "ffmpeg.exe 的路径（推荐 jellyfin-ffmpeg）；缺省取配置或 PATH",
        "en": "Path to ffmpeg.exe (jellyfin-ffmpeg recommended); defaults to config or PATH",
        "de": (
            "Pfad zu ffmpeg.exe (jellyfin-ffmpeg empfohlen); standardmäßig aus Konfiguration "
            "oder PATH"
        ),
        "es": (
            "Ruta de ffmpeg.exe (se recomienda jellyfin-ffmpeg); por defecto usa la "
            "configuración o PATH"
        ),
    },
    "cli.arg.name": {
        "zh-Hans": "这台机器在 NAS 里的名字（字母数字与 ._:-，默认取主机名）",
        "en": "Name of this computer on the NAS (letters, digits, and ._:-; defaults to hostname)",
        "de": (
            "Name dieses Computers im NAS (Buchstaben, Ziffern und ._:-; Standard ist der "
            "Hostname)"
        ),
        "es": (
            "Nombre de este equipo en el NAS (letras, números y ._:-; por defecto usa el nombre "
            "del equipo)"
        ),
    },
    "cli.arg.max_jobs": {
        "zh-Hans": "并发任务数",
        "en": "Maximum concurrent jobs",
        "de": "Maximale gleichzeitige Aufträge",
        "es": "Número de tareas simultáneas",
    },
    "cli.arg.reset": {
        "zh-Hans": "断开配对：在 NAS 上注销本机凭证、清掉本机令牌，然后重新配对",
        "en": (
            "Unpair: revoke this computer's credentials on the NAS, clear the local token, and "
            "pair again"
        ),
        "de": (
            "Kopplung trennen: Zugangsdaten auf dem NAS widerrufen, lokales Token löschen und "
            "neu koppeln"
        ),
        "es": (
            "Desvincular: revoca las credenciales de este equipo en el NAS, borra el token "
            "local y vuelve a vincular"
        ),
    },
    "cli.arg.check": {
        "zh-Hans": "只检查 ffmpeg 与显卡能力、打印申报内容，不连接 NAS",
        "en": (
            "Check ffmpeg and GPU capabilities only, print declared capabilities, and exit "
            "without connecting"
        ),
        "de": (
            "Nur ffmpeg- und Grafikkartenfähigkeiten prüfen, gemeldete Fähigkeiten ausgeben und "
            "nicht mit dem NAS verbinden"
        ),
        "es": (
            "Comprobar solo las capacidades de ffmpeg y de la tarjeta gráfica, mostrar lo "
            "declarado y salir sin conectar al NAS"
        ),
    },
    "cli.error.invalid_name": {
        "zh-Hans": "--name 只能含字母、数字与 ._:-，且以字母或数字开头（最长 64 位）",
        "en": (
            "--name may only contain letters, digits, and ._:-, and must start with a letter or "
            "digit (max 64 characters)"
        ),
        "de": (
            "--name darf nur Buchstaben, Ziffern und ._:- enthalten und muss mit einem "
            "Buchstaben oder einer Ziffer beginnen (max. 64 Zeichen)"
        ),
        "es": (
            "--name solo puede contener letras, números y ._:-, y debe empezar por una letra o "
            "un número (máximo 64 caracteres)"
        ),
    },
    "cli.error.missing_server": {
        "zh-Hans": "还没有 NAS 地址：第一次请加 --server http://<NAS 地址>:<端口>",
        "en": "No NAS address configured yet: pass --server http://<nas-host>:<port> on first run",
        "de": (
            "Noch keine NAS-Adresse konfiguriert: Beim ersten Start --server "
            "http://<NAS-Adresse>:<Port> angeben"
        ),
        "es": (
            "Aún no hay dirección del NAS: la primera vez añade --server "
            "http://<dirección-NAS>:<puerto>"
        ),
    },
    "cli.reset.revoked": {
        "zh-Hans": "已在 NAS 上注销这台电脑的凭证",
        "en": "Revoked this computer's credentials on the NAS",
        "de": "Zugangsdaten dieses Computers wurden auf dem NAS widerrufen",
        "es": "Se revocaron las credenciales de este equipo en el NAS",
    },
    "cli.reset.local_only": {
        "zh-Hans": "NAS 连不上，只清了本机令牌；之后可以在网页「设置 → 设备」里手动注销",
        "en": (
            "Could not reach the NAS; cleared the local token only. You can revoke it later in "
            "the web app under Settings → Devices."
        ),
        "de": (
            "NAS nicht erreichbar; nur das lokale Token wurde gelöscht. Du kannst das Gerät "
            "später in der Weboberfläche unter Einstellungen → Geräte entfernen."
        ),
        "es": (
            "No se pudo conectar con el NAS; solo se borró el token local. Puedes revocarlo "
            "después en la web en Ajustes → Dispositivos."
        ),
    },
    "cli.pair.open_browser": {
        "zh-Hans": "请在浏览器里打开下面的地址，核对配对码后批准（需要管理员账号）：",
        "en": (
            "Open the URL below in your browser, verify the pairing code, and approve it "
            "(administrator account required):"
        ),
        "de": (
            "Öffne die folgende Adresse im Browser, prüfe den Kopplungscode und bestätige ihn "
            "(Administratorkonto erforderlich):"
        ),
        "es": (
            "Abre la siguiente dirección en el navegador, comprueba el código de vinculación y "
            "apruébalo (se requiere cuenta de administrador):"
        ),
    },
    "cli.pair.code_line": {
        "zh-Hans": "  配对码：{code}（{minutes} 分钟内有效）",
        "en": "  Pairing code: {code} (valid for {minutes} min)",
        "de": "  Kopplungscode: {code} ({minutes} Min. gültig)",
        "es": "  Código de vinculación: {code} (válido durante {minutes} min)",
    },
    "cli.pair.saved": {
        "zh-Hans": "配对成功，凭证已保存到 {path}",
        "en": "Paired successfully; credentials saved to {path}",
        "de": "Kopplung erfolgreich; Zugangsdaten gespeichert unter {path}",
        "es": "Vinculación completada; credenciales guardadas en {path}",
    },
    "cli.status.connecting": {
        "zh-Hans": "正在连接 NAS：{server}",
        "en": "Connecting to NAS: {server}",
        "de": "Verbinde mit NAS: {server}",
        "es": "Conectando con el NAS: {server}",
    },
    "cli.status.online": {
        "zh-Hans": "已连上 NAS，可以接单（并发上限 {max_jobs}）",
        "en": "Connected to NAS and ready for jobs (concurrency limit: {max_jobs})",
        "de": "Mit NAS verbunden und bereit für Aufträge (Parallelitätsgrenze: {max_jobs})",
        "es": "Conectado al NAS y listo para recibir tareas (límite de concurrencia: {max_jobs})",
    },
    "cli.status.offline_retry": {
        "zh-Hans": "与 NAS 的连接断开：{reason}；{seconds} 秒后重试",
        "en": "Disconnected from NAS: {reason}; retrying in {seconds} s",
        "de": "Verbindung zum NAS getrennt: {reason}; erneuter Versuch in {seconds} Sek.",
        "es": "Desconectado del NAS: {reason}; reintentando en {seconds} s",
    },
    "cli.status.offline_now": {
        "zh-Hans": "与 NAS 的连接断开：{reason}；立即重连",
        "en": "Disconnected from NAS: {reason}; reconnecting now",
        "de": "Verbindung zum NAS getrennt: {reason}; verbinde sofort neu",
        "es": "Desconectado del NAS: {reason}; reconectando ahora",
    },
    "cli.status.auth_hint": {
        "zh-Hans": "这台电脑的授权已失效：请加 --reset 重新配对",
        "en": "Authorization for this computer has expired: run with --reset to pair again",
        "de": (
            "Die Autorisierung für diesen Computer ist abgelaufen: Starte mit --reset, um neu "
            "zu koppeln"
        ),
        "es": (
            "La autorización de este equipo ha caducado: ejecuta con --reset para volver a "
            "vincular"
        ),
    },
    "cli.status.remote_disabled_hint": {
        "zh-Hans": "请在 NAS 网页「应用 → 远程转码」里打开开关",
        "en": "Enable remote transcoding in the NAS web app under Apps → Remote transcoding",
        "de": (
            "Aktiviere die Ferntranskodierung in der NAS-Weboberfläche unter Apps → "
            "Ferntranskodierung"
        ),
        "es": (
            "Activa la transcodificación remota en la web del NAS en Aplicaciones → "
            "Transcodificación remota"
        ),
    },
    # -- ffmpeg 下载安装 (ffmpeg_install.*) ------------------------------------
    "ffmpeg_install.error.bad_release_format": {
        "zh-Hans": "Jellyfin 官方发布的格式不对，稍后再试",
        "en": "Unexpected response format from official Jellyfin releases. Try again later.",
        "de": (
            "Unerwartetes Format der offiziellen Jellyfin-Veröffentlichung. Versuche es später "
            "erneut."
        ),
        "es": "El formato de la publicación oficial de Jellyfin no es válido. Inténtalo más tarde.",
    },
    "ffmpeg_install.error.missing_digest": {
        "zh-Hans": "发布页没有提供校验值，无法安全下载，稍后再试",
        "en": "Release checksum is missing; cannot download safely. Try again later.",
        "de": (
            "Die Veröffentlichungsseite enthält keine Prüfsumme; sicherer Download nicht "
            "möglich. Versuche es später erneut."
        ),
        "es": (
            "La publicación no incluye suma de verificación; no se puede descargar de forma "
            "segura. Inténtalo más tarde."
        ),
    },
    "ffmpeg_install.error.no_windows_asset": {
        "zh-Hans": "最新发布里没有 Windows 版的 jellyfin-ffmpeg",
        "en": "No Windows build of jellyfin-ffmpeg found in the latest release.",
        "de": (
            "In der neuesten Veröffentlichung wurde kein Windows-Build von jellyfin-ffmpeg "
            "gefunden."
        ),
        "es": (
            "No se encontró una versión para Windows de jellyfin-ffmpeg en la última "
            "publicación."
        ),
    },
    "ffmpeg_install.error.digest_mismatch": {
        "zh-Hans": "下载的 ffmpeg 校验不上（SHA256 与发布页不符），已丢弃；稍后再试",
        "en": (
            "Downloaded ffmpeg failed verification (SHA256 mismatch) and was discarded. Try "
            "again later."
        ),
        "de": (
            "Prüfsumme des heruntergeladenen ffmpeg stimmt nicht überein (SHA256-Fehler) – "
            "Datei verworfen. Versuche es später erneut."
        ),
        "es": (
            "La verificación del ffmpeg descargado falló (SHA256 no coincide) y se descartó. "
            "Inténtalo más tarde."
        ),
    },
    "ffmpeg_install.error.missing_exe_in_zip": {
        "zh-Hans": "下载的压缩包里没有 ffmpeg.exe，稍后再试",
        "en": "ffmpeg.exe was not found in the downloaded archive. Try again later.",
        "de": "Das heruntergeladene Archiv enthält keine ffmpeg.exe. Versuche es später erneut.",
        "es": "El archivo descargado no contiene ffmpeg.exe. Inténtalo más tarde.",
    },
    # -- 桌面应用外壳 (app.*) --------------------------------------------------
    "app.name": {
        "zh-Hans": "MovieClaw 转码器",
        "en": "MovieClaw Transcoder",
        "de": "MovieClaw Transcoder",
        "es": "MovieClaw Transcodificador",
    },
    "app.language.auto": {
        "zh-Hans": "跟随系统",
        "en": "Follow system",
        "de": "Wie System",
        "es": "Seguir al sistema",
    },
    "app.window.language": {
        "zh-Hans": "语言",
        "en": "Language",
        "de": "Sprache",
        "es": "Idioma",
    },
    "app.window.version_footer": {
        "zh-Hans": "MovieClaw 转码器 {version}",
        "en": "MovieClaw Transcoder {version}",
        "de": "MovieClaw Transcoder {version}",
        "es": "MovieClaw Transcodificador {version}",
    },
    "app.model.empty_server_error": {
        "zh-Hans": "请填 NAS 地址（如 http://192.168.1.5:3000）",
        "en": "Enter your NAS address (for example, http://192.168.1.5:3000)",
        "de": "Gib deine NAS-Adresse ein (z. B. http://192.168.1.5:3000)",
        "es": "Introduce la dirección del NAS (por ejemplo, http://192.168.1.5:3000)",
    },
    "app.model.release_unreachable": {
        "zh-Hans": "连不上 Jellyfin 官方发布页：{error}",
        "en": "Cannot reach official Jellyfin releases: {error}",
        "de": "Offizielle Jellyfin-Veröffentlichungsseite nicht erreichbar: {error}",
        "es": "No se puede conectar con las publicaciones oficiales de Jellyfin: {error}",
    },
    "app.model.hint.auth": {
        "zh-Hans": "这台电脑的授权已失效，请用托盘菜单「重新配对」",
        "en": "Authorization for this computer has expired. Choose “Re-pair…” from the tray menu.",
        "de": (
            "Die Autorisierung für diesen Computer ist abgelaufen. Wähle im Tray-Menü „Neu "
            "koppeln…“."
        ),
        "es": (
            "La autorización de este equipo ha caducado. Elige «Volver a vincular…» en el menú "
            "de la bandeja."
        ),
    },
    "app.model.hint.remote_disabled": {
        "zh-Hans": "请在 NAS 网页「应用 → 远程转码」里打开开关",
        "en": "Turn it on in the NAS web app under Apps → Remote transcoding.",
        "de": "Schalte sie in der NAS-Weboberfläche unter Apps → Ferntranskodierung ein.",
        "es": "Actívala en la web del NAS en Aplicaciones → Transcodificación remota.",
    },
    "app.tray.tooltip.starting": {
        "zh-Hans": "MovieClaw 转码器 启动中…",
        "en": "MovieClaw Transcoder: starting…",
        "de": "MovieClaw Transcoder: wird gestartet…",
        "es": "MovieClaw Transcodificador: iniciando…",
    },
    "app.tray.tooltip.onboarding": {
        "zh-Hans": "MovieClaw 转码器：还没有配对——双击图标开始",
        "en": "MovieClaw Transcoder: not paired yet — double-click the icon to start",
        "de": (
            "MovieClaw Transcoder: noch nicht gekoppelt – zum Starten auf das Symbol "
            "doppelklicken"
        ),
        "es": "MovieClaw Transcodificador: sin vincular — haz doble clic en el icono para empezar",
    },
    "app.tray.tooltip.approving": {
        "zh-Hans": "MovieClaw 转码器：等网页批准（{code}）",
        "en": "MovieClaw Transcoder: waiting for web approval ({code})",
        "de": "MovieClaw Transcoder: warte auf Bestätigung im Browser ({code})",
        "es": "MovieClaw Transcodificador: esperando aprobación en la web ({code})",
    },
    "app.tray.tooltip.transcoding": {
        "zh-Hans": "MovieClaw 转码器：正在转码 {count} 路",
        "en": "MovieClaw Transcoder: transcoding ({count} active)",
        "de": "MovieClaw Transcoder: transkodiert ({count} aktiv)",
        "es": "MovieClaw Transcodificador: transcodificando ({count} en curso)",
    },
    "app.tray.tooltip.online": {
        "zh-Hans": "MovieClaw 转码器：已连上 NAS",
        "en": "MovieClaw Transcoder: connected to NAS",
        "de": "MovieClaw Transcoder: mit NAS verbunden",
        "es": "MovieClaw Transcodificador: conectado al NAS",
    },
    "app.tray.tooltip.connecting": {
        "zh-Hans": "MovieClaw 转码器：正在连接 NAS…",
        "en": "MovieClaw Transcoder: connecting to NAS…",
        "de": "MovieClaw Transcoder: verbinde mit NAS…",
        "es": "MovieClaw Transcodificador: conectando con el NAS…",
    },
    "app.tray.tooltip.disconnected_default": {
        "zh-Hans": "连接断开",
        "en": "Disconnected",
        "de": "Verbindung getrennt",
        "es": "Desconectado",
    },
    "app.tray.tooltip.offline": {
        "zh-Hans": "MovieClaw 转码器：{reason}",
        "en": "MovieClaw Transcoder: {reason}",
        "de": "MovieClaw Transcoder: {reason}",
        "es": "MovieClaw Transcodificador: {reason}",
    },
    "app.tray.menu.open": {
        "zh-Hans": "打开 MovieClaw 转码器",
        "en": "Open MovieClaw Transcoder",
        "de": "MovieClaw Transcoder öffnen",
        "es": "Abrir MovieClaw Transcodificador",
    },
    "app.tray.menu.reconnect": {
        "zh-Hans": "立即重连",
        "en": "Reconnect now",
        "de": "Jetzt neu verbinden",
        "es": "Reconectar ahora",
    },
    "app.tray.menu.reset": {
        "zh-Hans": "重新配对…",
        "en": "Re-pair…",
        "de": "Neu koppeln…",
        "es": "Volver a vincular…",
    },
    "app.common.autostart": {
        "zh-Hans": "开机自启",
        "en": "Launch at sign-in",
        "de": "Beim Anmelden starten",
        "es": "Iniciar al abrir sesión",
    },
    "app.common.open_logs": {
        "zh-Hans": "打开日志",
        "en": "Open logs",
        "de": "Protokolle öffnen",
        "es": "Abrir registros",
    },
    "app.tray.menu.quit": {
        "zh-Hans": "退出",
        "en": "Quit",
        "de": "Beenden",
        "es": "Salir",
    },
    "app.cli.description": {
        "zh-Hans": "MovieClaw 转码器（Windows 应用）：托盘 + 窗口，打开就能配对。",
        "en": "MovieClaw Transcoder (Windows app): tray and window, ready to pair on launch.",
        "de": (
            "MovieClaw Transcoder (Windows-App): Tray und Fenster, direkt nach dem Öffnen "
            "koppelbar."
        ),
        "es": (
            "MovieClaw Transcodificador (aplicación Windows): bandeja y ventana, listo para "
            "vincular al abrir."
        ),
    },
    "app.cli.arg.server": {
        "zh-Hans": "直接指定 NAS 地址（跳过发现与填写，写进配置）",
        "en": "Specify NAS address directly (skips discovery and saves to config)",
        "de": "NAS-Adresse direkt angeben (überspringt Suche und speichert in Konfiguration)",
        "es": (
            "Indicar directamente la dirección del NAS (omite la búsqueda y la guarda en la "
            "configuración)"
        ),
    },
    "app.cli.arg.ffmpeg": {
        "zh-Hans": "直接指定 ffmpeg.exe（跳过官方下载）",
        "en": "Specify ffmpeg.exe path directly (skips official download)",
        "de": "Pfad zu ffmpeg.exe direkt angeben (überspringt offiziellen Download)",
        "es": "Indicar directamente ffmpeg.exe (omite la descarga oficial)",
    },
    "app.cli.arg.headless": {
        "zh-Hans": "不开窗口与托盘，配对码只打日志（自动化/排障用）",
        "en": (
            "Run without window or tray; write pairing code to logs only (for "
            "automation/troubleshooting)"
        ),
        "de": (
            "Ohne Fenster und Tray starten; Kopplungscode nur ins Protokoll schreiben (für "
            "Automatisierung/Fehlerbehebung)"
        ),
        "es": (
            "Ejecutar sin ventana ni bandeja; escribir el código de vinculación solo en el "
            "registro (para automatización/diagnóstico)"
        ),
    },
    "app.error.crash": {
        "zh-Hans": "MovieClaw 转码器启动失败，详情见 {path}\n\n{detail}",
        "en": "MovieClaw Transcoder failed to start. See {path} for details.\n\n{detail}",
        "de": (
            "MovieClaw Transcoder konnte nicht gestartet werden. Details unter {path}\n\n{detail}"
        ),
        "es": (
            "MovieClaw Transcodificador no pudo iniciarse. Consulta {path} para más "
            "detalles.\n\n{detail}"
        ),
    },
    "app.onboarding.title": {
        "zh-Hans": "连接你的 NAS",
        "en": "Connect to your NAS",
        "de": "Mit deinem NAS verbinden",
        "es": "Conecta tu NAS",
    },
    "app.onboarding.subtitle": {
        "zh-Hans": (
            "MovieClaw 转码器把这台电脑的 NVIDIA 显卡借给 NAS：4K HDR、字幕烧录这些"
            " NAS 扛不住的转码交给它，媒体文件不会存到这台电脑上。"
        ),
        "en": (
            "MovieClaw Transcoder lends this computer's NVIDIA GPU to your NAS for heavy jobs "
            "like 4K HDR and subtitle burn-in. Media files are never stored on this computer."
        ),
        "de": (
            "MovieClaw Transcoder stellt deinem NAS die NVIDIA-Grafikkarte dieses Computers zur "
            "Verfügung – für anspruchsvolle Aufgaben wie 4K HDR und das Einbrennen von "
            "Untertiteln. Mediendateien werden nicht auf diesem Computer gespeichert."
        ),
        "es": (
            "MovieClaw Transcodificador presta la tarjeta NVIDIA de este equipo a tu NAS para "
            "tareas pesadas como 4K HDR y quemado de subtítulos. Los archivos multimedia nunca "
            "se guardan en este equipo."
        ),
    },
    "app.onboarding.found_frame": {
        "zh-Hans": "在局域网里找到了",
        "en": "Found on local network",
        "de": "Im lokalen Netzwerk gefunden",
        "es": "Encontrado en la red local",
    },
    "app.onboarding.searching": {
        "zh-Hans": "正在搜索…",
        "en": "Searching…",
        "de": "Suche läuft…",
        "es": "Buscando…",
    },
    "app.onboarding.server_label": {
        "zh-Hans": "NAS 地址",
        "en": "NAS address",
        "de": "NAS-Adresse",
        "es": "Dirección del NAS",
    },
    "app.onboarding.pair_button": {
        "zh-Hans": "连接并配对",
        "en": "Connect and pair",
        "de": "Verbinden und koppeln",
        "es": "Conectar y vincular",
    },
    "app.onboarding.not_found": {
        "zh-Hans": "没找到。不在同一局域网，或 NAS 关了发现——直接填地址就行。",
        "en": (
            "No server found. If you are on a different network or discovery is turned off on "
            "the NAS, enter the address directly."
        ),
        "de": (
            "Nichts gefunden. Falls du in einem anderen Netzwerk bist oder die Erkennung auf "
            "dem NAS ausgeschaltet ist, gib die Adresse einfach direkt ein."
        ),
        "es": (
            "No se encontró ninguno. Si no estás en la misma red local o el NAS tiene "
            "desactivada la detección, escribe la dirección directamente."
        ),
    },
    "app.onboarding.discovered_named": {
        "zh-Hans": "{name}（{address}）",
        "en": "{name} ({address})",
        "de": "{name} ({address})",
        "es": "{name} ({address})",
    },
    "app.approving.title": {
        "zh-Hans": "等网页批准",
        "en": "Waiting for web approval",
        "de": "Auf Bestätigung im Browser warten",
        "es": "Esperando aprobación en la web",
    },
    "app.approving.instructions": {
        "zh-Hans": (
            "浏览器已打开批准页。用管理员账号核对上面的配对码并批准"
            "（转码器只能由管理员批准）。批准页没打开的话，到 NAS 网页"
            "「设置 → 设备」输入这个配对码。"
        ),
        "en": (
            "The approval page has opened in your browser. Verify the pairing code above with "
            "an administrator account and approve it (only administrators can approve "
            "transcoders). If the page did not open, enter this code in the NAS web app under "
            "Settings → Devices."
        ),
        "de": (
            "Die Bestätigungsseite wurde im Browser geöffnet. Prüfe den obigen Kopplungscode "
            "mit einem Administratorkonto und bestätige ihn (Transcoder können nur von "
            "Administratoren bestätigt werden). Falls sich die Seite nicht geöffnet hat, gib "
            "diesen Code in der NAS-Weboberfläche unter Einstellungen → Geräte ein."
        ),
        "es": (
            "Se ha abierto la página de aprobación en el navegador. Comprueba el código de "
            "vinculación anterior con una cuenta de administrador y apruébalo (solo un "
            "administrador puede aprobar transcodificadores). Si no se abrió, introduce este "
            "código en la web del NAS en Ajustes → Dispositivos."
        ),
    },
    "app.approving.waiting_short": {
        "zh-Hans": "等批准中…",
        "en": "Waiting for approval…",
        "de": "Warte auf Bestätigung…",
        "es": "Esperando aprobación…",
    },
    "app.approving.countdown": {
        "zh-Hans": "等待批准 · {minutes} 分 {seconds:02d} 秒后过期",
        "en": "Waiting for approval · expires in {minutes}m {seconds:02d}s",
        "de": "Warte auf Bestätigung · läuft in {minutes} Min. {seconds:02d} Sek. ab",
        "es": "Esperando aprobación · caduca en {minutes} min {seconds:02d} s",
    },
    "app.ready.choose_ffmpeg": {
        "zh-Hans": "手动选择 ffmpeg…",
        "en": "Select ffmpeg manually…",
        "de": "ffmpeg manuell auswählen…",
        "es": "Seleccionar ffmpeg manualmente…",
    },
    "app.ready.change_ffmpeg": {
        "zh-Hans": "更换 ffmpeg…",
        "en": "Change ffmpeg…",
        "de": "ffmpeg ändern…",
        "es": "Cambiar ffmpeg…",
    },
    "app.ready.reset_button": {
        "zh-Hans": "断开并重新配置…",
        "en": "Disconnect and reconfigure…",
        "de": "Trennen und neu konfigurieren…",
        "es": "Desconectar y reconfigurar…",
    },
    "app.ready.connected": {
        "zh-Hans": "● 已连上 {server}",
        "en": "● Connected to {server}",
        "de": "● Verbunden mit {server}",
        "es": "● Conectado a {server}",
    },
    "app.ready.max_jobs": {
        "zh-Hans": "并发上限 {max_jobs} 路（NAS 下发）",
        "en": "Concurrency limit: {max_jobs} (set by NAS)",
        "de": "Parallelitätsgrenze: {max_jobs} (vom NAS vorgegeben)",
        "es": "Límite de concurrencia: {max_jobs} (asignado por el NAS)",
    },
    "app.ready.connecting": {
        "zh-Hans": "○ 正在连接 NAS…",
        "en": "○ Connecting to NAS…",
        "de": "○ Verbinde mit NAS…",
        "es": "○ Conectando con el NAS…",
    },
    "app.ready.disconnected": {
        "zh-Hans": "● 连接断开：{reason}",
        "en": "● Disconnected: {reason}",
        "de": "● Verbindung getrennt: {reason}",
        "es": "● Desconectado: {reason}",
    },
    "app.ready.transcoding": {
        "zh-Hans": "正在转码：{count} 路",
        "en": "Transcoding: {count} active",
        "de": "Transkodierung: {count} aktiv",
        "es": "Transcodificando: {count} en curso",
    },
    "app.ready.transcoding_named": {
        "zh-Hans": "正在转码：{count} 路（{name}）",
        "en": "Transcoding: {count} active ({name})",
        "de": "Transkodierung: {count} aktiv ({name})",
        "es": "Transcodificando: {count} en curso ({name})",
    },
    "app.ready.idle": {
        "zh-Hans": "空闲——有播放需要硬件转码时会自动接单",
        "en": "Idle — jobs will start automatically when playback needs hardware transcoding",
        "de": (
            "Leerlauf – Aufträge werden automatisch übernommen, sobald eine Wiedergabe "
            "Hardware-Transkodierung benötigt"
        ),
        "es": (
            "Inactivo — aceptará tareas automáticamente cuando una reproducción necesite "
            "transcodificación por hardware"
        ),
    },
    "app.ready.downloading_ffmpeg": {
        "zh-Hans": "正在下载 jellyfin-ffmpeg {version}…",
        "en": "Downloading jellyfin-ffmpeg {version}…",
        "de": "Lade jellyfin-ffmpeg {version} herunter…",
        "es": "Descargando jellyfin-ffmpeg {version}…",
    },
    "app.ready.preparing_ffmpeg": {
        "zh-Hans": "正在准备 ffmpeg…",
        "en": "Preparing ffmpeg…",
        "de": "Bereite ffmpeg vor…",
        "es": "Preparando ffmpeg…",
    },
    "app.ready.checking_ffmpeg": {
        "zh-Hans": "正在检查 ffmpeg 与显卡…",
        "en": "Checking ffmpeg and GPU…",
        "de": "Prüfe ffmpeg und Grafikkarte…",
        "es": "Comprobando ffmpeg y tarjeta gráfica…",
    },
    "app.dialog.choose_ffmpeg_title": {
        "zh-Hans": "选择 ffmpeg.exe（推荐 jellyfin-ffmpeg）",
        "en": "Select ffmpeg.exe (jellyfin-ffmpeg recommended)",
        "de": "ffmpeg.exe auswählen (jellyfin-ffmpeg empfohlen)",
        "es": "Seleccionar ffmpeg.exe (se recomienda jellyfin-ffmpeg)",
    },
    "app.dialog.all_files": {
        "zh-Hans": "所有文件",
        "en": "All files",
        "de": "Alle Dateien",
        "es": "Todos los archivos",
    },
    "app.dialog.reset_title": {
        "zh-Hans": "断开并重新配置",
        "en": "Disconnect and reconfigure",
        "de": "Trennen und neu konfigurieren",
        "es": "Desconectar y reconfigurar",
    },
    "app.dialog.reset_confirm": {
        "zh-Hans": "会在 NAS 上注销这台电脑的凭证并清掉本机令牌，然后重新走一遍配对。继续吗？",
        "en": (
            "This will revoke this computer's credentials on the NAS, clear the local token, "
            "and start pairing again. Continue?"
        ),
        "de": (
            "Dadurch werden die Zugangsdaten dieses Computers auf dem NAS widerrufen, das "
            "lokale Token gelöscht und die Kopplung neu gestartet. Fortfahren?"
        ),
        "es": (
            "Esto revocará las credenciales de este equipo en el NAS, borrará el token local e "
            "iniciará la vinculación de nuevo. ¿Continuar?"
        ),
    },
}
