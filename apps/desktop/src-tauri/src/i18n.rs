//! Native-layer 4-language internationalization (`zh-Hans`, `en`, `de`, `es`).
//! Holds the active application locale and IANA timezone, synchronizes with the
//! WebView language selector, and updates system tray menu items live.

#[cfg(not(test))]
use serde::{Deserialize, Serialize};
use std::sync::{LazyLock, Mutex, RwLock};
use tauri::Manager;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AppLocale {
    ZhHans,
    En,
    De,
    Es,
}

impl AppLocale {
    pub const fn as_tag(self) -> &'static str {
        match self {
            Self::ZhHans => "zh-Hans",
            Self::En => "en",
            Self::De => "de",
            Self::Es => "es",
        }
    }
}

#[cfg(not(test))]
#[derive(Debug, Default, Serialize, Deserialize)]
struct PersistedLocaleConfig {
    #[serde(default)]
    locale: String,
    #[serde(default)]
    preference: String,
    #[serde(default)]
    timezone: String,
}

fn match_single_tag(raw: &str) -> Option<Result<AppLocale, ()>> {
    let cleaned = raw
        .trim()
        .split('.')
        .next()
        .unwrap_or("")
        .split('@')
        .next()
        .unwrap_or("")
        .replace('_', "-");
    if cleaned.is_empty()
        || cleaned.eq_ignore_ascii_case("c")
        || cleaned.eq_ignore_ascii_case("posix")
        || cleaned.eq_ignore_ascii_case("auto")
    {
        return None;
    }
    let lower = cleaned.to_ascii_lowercase();
    let primary = lower.split('-').next().unwrap_or("");
    Some(match primary {
        "zh" => Ok(AppLocale::ZhHans),
        "de" => Ok(AppLocale::De),
        "es" => Ok(AppLocale::Es),
        "en" => Ok(AppLocale::En),
        _ => Err(()),
    })
}

/// Negotiates a list of candidate BCP 47 / POSIX tags into one of the 4 supported
/// locales. Unsupported non-empty tags (e.g. `fr-FR`, `ja-JP`) fall back to `En`;
/// empty / `C` / `POSIX` lists fall back to `ZhHans`.
pub fn negotiate_locale<'a>(candidates: impl IntoIterator<Item = &'a str>) -> AppLocale {
    let mut saw_non_empty = false;
    for candidate in candidates {
        match match_single_tag(candidate) {
            Some(Ok(locale)) => return locale,
            Some(Err(())) => saw_non_empty = true,
            None => {}
        }
    }
    if saw_non_empty {
        AppLocale::En
    } else {
        AppLocale::ZhHans
    }
}

#[cfg(windows)]
fn os_locale_tag() -> Option<String> {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetUserDefaultLocaleName(lpLocaleName: *mut u16, cchLocaleName: i32) -> i32;
    }
    let mut buf = [0u16; 85];
    let len = unsafe { GetUserDefaultLocaleName(buf.as_mut_ptr(), buf.len() as i32) };
    if len > 1 {
        let slice = &buf[..(len as usize - 1)];
        let tag = String::from_utf16_lossy(slice).trim().to_owned();
        if !tag.is_empty() {
            return Some(tag);
        }
    }
    None
}

#[cfg(not(windows))]
fn os_locale_tag() -> Option<String> {
    None
}

pub fn detect_os_locale() -> AppLocale {
    let mut tags = Vec::new();
    if let Some(win_tag) = os_locale_tag() {
        tags.push(win_tag);
    }
    for var in ["LC_ALL", "LC_MESSAGES", "LANG"] {
        if let Ok(val) = std::env::var(var) {
            if !val.trim().is_empty() {
                tags.push(val);
            }
        }
    }
    let refs: Vec<&str> = tags.iter().map(String::as_str).collect();
    negotiate_locale(refs)
}

fn sanitize_timezone(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > 64 {
        return None;
    }
    if trimmed.bytes().all(|b| {
        b.is_ascii_alphanumeric() || matches!(b, b'/' | b'_' | b'-' | b'+')
    }) {
        Some(trimmed.to_owned())
    } else {
        None
    }
}

#[cfg(not(test))]
fn locale_config_path() -> std::path::PathBuf {
    crate::connect::config_dir().join("locale.json")
}

#[cfg(not(test))]
fn load_persisted_config() -> PersistedLocaleConfig {
    std::fs::read(locale_config_path())
        .ok()
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .unwrap_or_default()
}

fn initial_locale() -> AppLocale {
    #[cfg(test)]
    {
        return AppLocale::ZhHans;
    }
    #[cfg(not(test))]
    {
        let persisted = load_persisted_config();
        let pref = persisted.preference.trim();
        if !pref.is_empty() && !pref.eq_ignore_ascii_case("auto") {
            return negotiate_locale([pref]);
        }
        if !persisted.locale.trim().is_empty() && pref.is_empty() {
            return negotiate_locale([persisted.locale.as_str()]);
        }
        detect_os_locale()
    }
}

fn initial_timezone() -> String {
    #[cfg(not(test))]
    {
        let persisted = load_persisted_config();
        if let Some(tz) = sanitize_timezone(&persisted.timezone) {
            return tz;
        }
    }
    if let Ok(env_tz) = std::env::var("TZ") {
        if let Some(tz) = sanitize_timezone(&env_tz) {
            return tz;
        }
    }
    "UTC".to_owned()
}

static ACTIVE_LOCALE: LazyLock<RwLock<AppLocale>> = LazyLock::new(|| RwLock::new(initial_locale()));
static ACTIVE_TIMEZONE: LazyLock<Mutex<String>> = LazyLock::new(|| Mutex::new(initial_timezone()));

#[cfg(test)]
tokio::task_local! {
    static TEST_TASK_LOCALE: AppLocale;
}

#[cfg(test)]
thread_local! {
    static TEST_THREAD_LOCALE: std::cell::Cell<Option<AppLocale>> = const { std::cell::Cell::new(None) };
}

#[cfg(test)]
pub fn with_test_locale<T>(locale: AppLocale, f: impl FnOnce() -> T) -> T {
    struct Guard(Option<AppLocale>);
    impl Drop for Guard {
        fn drop(&mut self) {
            TEST_THREAD_LOCALE.with(|cell| cell.set(self.0));
        }
    }
    let prev = TEST_THREAD_LOCALE.with(|cell| {
        let old = cell.get();
        cell.set(Some(locale));
        old
    });
    let _guard = Guard(prev);
    f()
}

#[cfg(test)]
pub async fn with_test_locale_async<F: std::future::Future>(locale: AppLocale, fut: F) -> F::Output {
    TEST_TASK_LOCALE.scope(locale, fut).await
}

pub fn active_locale() -> AppLocale {
    #[cfg(test)]
    {
        if let Ok(loc) = TEST_TASK_LOCALE.try_with(|loc| *loc) {
            return loc;
        }
        if let Some(loc) = TEST_THREAD_LOCALE.with(|cell| cell.get()) {
            return loc;
        }
    }
    *ACTIVE_LOCALE.read().unwrap()
}

pub fn active_timezone() -> String {
    ACTIVE_TIMEZONE.lock().unwrap().clone()
}

pub fn apply_locale_update(
    locale: &str,
    preference: Option<&str>,
    timezone: Option<&str>,
) -> AppLocale {
    let trimmed = locale.trim();
    let resolved = if trimmed.is_empty() || trimmed.eq_ignore_ascii_case("auto") {
        detect_os_locale()
    } else {
        negotiate_locale([trimmed])
    };
    *ACTIVE_LOCALE.write().unwrap() = resolved;

    let mut current_tz = ACTIVE_TIMEZONE.lock().unwrap();
    if let Some(tz) = timezone.and_then(sanitize_timezone) {
        *current_tz = tz;
    }
    let tz_snapshot = current_tz.clone();
    drop(current_tz);

    #[cfg(not(test))]
    {
        let cfg = PersistedLocaleConfig {
            locale: resolved.as_tag().to_owned(),
            preference: preference.unwrap_or(trimmed).trim().to_owned(),
            timezone: tz_snapshot,
        };
        if let Ok(json) = serde_json::to_vec(&cfg) {
            let _ = std::fs::write(locale_config_path(), json);
        }
    }
    #[cfg(test)]
    let _ = (preference, tz_snapshot);

    resolved
}

#[tauri::command]
pub fn set_app_locale(
    app: tauri::AppHandle,
    locale: String,
    preference: Option<String>,
    timezone: Option<String>,
) -> Result<String, String> {
    let resolved = apply_locale_update(&locale, preference.as_deref(), timezone.as_deref());
    if let Some(handles) = app.try_state::<crate::TrayMenuHandles>() {
        handles.refresh_texts();
    }
    Ok(resolved.as_tag().to_owned())
}

struct Entry {
    key: &'static str,
    zh: &'static str,
    en: &'static str,
    de: &'static str,
    es: &'static str,
}

const CATALOG: &[Entry] = &[
    // main.rs & system tray
    Entry {
        key: "main.diag_write_failed",
        zh: "无法写入启动诊断",
        en: "Failed to write startup diagnostics",
        de: "Startdiagnose konnte nicht geschrieben werden",
        es: "No se pudo escribir el diagnóstico de inicio",
    },
    Entry {
        key: "main.hwnd_unavailable",
        zh: "无法获取窗口句柄",
        en: "Unable to obtain window handle",
        de: "Fenster-Handle konnte nicht abgerufen werden",
        es: "No se pudo obtener el identificador de ventana",
    },
    Entry {
        key: "main.hwnd_failed",
        zh: "获取窗口句柄失败: {0}",
        en: "Failed to obtain window handle: {0}",
        de: "Abrufen des Fenster-Handles fehlgeschlagen: {0}",
        es: "Error al obtener el identificador de ventana: {0}",
    },
    Entry {
        key: "main.windows_only",
        zh: "仅支持 Windows",
        en: "Windows only",
        de: "Nur unter Windows unterstützt",
        es: "Solo compatible con Windows",
    },
    Entry {
        key: "tray.show_main",
        zh: "显示主窗口",
        en: "Show main window",
        de: "Hauptfenster anzeigen",
        es: "Mostrar ventana principal",
    },
    Entry {
        key: "tray.change_server",
        zh: "更改服务器",
        en: "Change server",
        de: "Server wechseln",
        es: "Cambiar servidor",
    },
    Entry {
        key: "tray.check_updates",
        zh: "检查更新",
        en: "Check for updates",
        de: "Nach Updates suchen",
        es: "Buscar actualizaciones",
    },
    Entry {
        key: "tray.quit",
        zh: "退出",
        en: "Quit",
        de: "Beenden",
        es: "Salir",
    },
    Entry {
        key: "tray.update_check_failed",
        zh: "检查更新失败: {0}",
        en: "Failed to check for updates: {0}",
        de: "Updateprüfung fehlgeschlagen: {0}",
        es: "Error al buscar actualizaciones: {0}",
    },
    // about.rs
    Entry {
        key: "about.mpv_copyright_name",
        zh: "mpv / FFmpeg — 版权与源码",
        en: "mpv / FFmpeg — Copyright and source",
        de: "mpv / FFmpeg — Urheberrecht und Quellcode",
        es: "mpv / FFmpeg — Derechos de autor y código fuente",
    },
    Entry {
        key: "about.jassub_name",
        zh: "JASSUB — JavaScript MIT / 原生依赖许可",
        en: "JASSUB — JavaScript MIT / Native dependency licenses",
        de: "JASSUB — JavaScript MIT / Lizenzen nativer Abhängigkeiten",
        es: "JASSUB — JavaScript MIT / Licencias de dependencias nativas",
    },
    // connect.rs
    Entry {
        key: "connect.invalid_server_url_short",
        zh: "服务器地址无效",
        en: "Invalid server URL",
        de: "Ungültige Serveradresse",
        es: "Dirección del servidor no válida",
    },
    Entry {
        key: "connect.open_browser_failed",
        zh: "打开浏览器失败: {0}",
        en: "Failed to open browser: {0}",
        de: "Browser konnte nicht geöffnet werden: {0}",
        es: "No se pudo abrir el navegador: {0}",
    },
    Entry {
        key: "connect.unsupported_catalog_link",
        zh: "此链接不是支持的服务器配置或影视资料页面",
        en: "This link is not a supported server settings or media info page",
        de: "Dieser Link ist keine unterstützte Serverkonfigurations- oder Medienseite",
        es: "Este enlace no es una página compatible de configuración del servidor o de información multimedia",
    },
    Entry {
        key: "connect.invalid_server_address",
        zh: "无效的服务器地址",
        en: "Invalid server address",
        de: "Ungültige Serveradresse",
        es: "Dirección del servidor no válida",
    },
    Entry {
        key: "connect.url_must_be_https_clean",
        zh: "地址必须是 HTTP(S)，且不能包含用户名、密码或片段",
        en: "Address must use HTTP(S) and must not include username, password, or fragment",
        de: "Die Adresse muss HTTP(S) verwenden und darf keinen Benutzernamen, kein Passwort und kein Fragment enthalten",
        es: "La dirección debe usar HTTP(S) y no incluir usuario, contraseña ni fragmento",
    },
    Entry {
        key: "connect.url_empty",
        zh: "URL 不能为空",
        en: "URL cannot be empty",
        de: "URL darf nicht leer sein",
        es: "La URL no puede estar vacía",
    },
    Entry {
        key: "connect.url_no_query",
        zh: "服务器地址不能包含查询参数",
        en: "Server address cannot include query parameters",
        de: "Serveradresse darf keine Abfrageparameter enthalten",
        es: "La dirección del servidor no puede contener parámetros de consulta",
    },
    Entry {
        key: "connect.write_config_failed",
        zh: "写入配置失败: {0}",
        en: "Failed to write configuration: {0}",
        de: "Konfiguration konnte nicht geschrieben werden: {0}",
        es: "Error al guardar la configuración: {0}",
    },
    Entry {
        key: "connect.read_config_failed",
        zh: "读取服务器配置失败: {0}",
        en: "Failed to read server configuration: {0}",
        de: "Serverkonfiguration konnte nicht gelesen werden: {0}",
        es: "Error al leer la configuración del servidor: {0}",
    },
    Entry {
        key: "connect.delete_config_failed",
        zh: "删除配置失败: {0}",
        en: "Failed to delete configuration: {0}",
        de: "Konfiguration konnte nicht gelöscht werden: {0}",
        es: "Error al eliminar la configuración: {0}",
    },
    Entry {
        key: "connect.server_disconnected",
        zh: "已断开服务器",
        en: "Disconnected from server",
        de: "Verbindung zum Server getrennt",
        es: "Desconectado del servidor",
    },
    Entry {
        key: "connect.probe_ok",
        zh: "连接成功",
        en: "Connected",
        de: "Verbindung erfolgreich",
        es: "Conexión correcta",
    },
    Entry {
        key: "connect.probe_http_status",
        zh: "服务返回 {0}",
        en: "Server returned {0}",
        de: "Server antwortete mit {0}",
        es: "El servidor devolvió {0}",
    },
    Entry {
        key: "connect.probe_unreachable",
        zh: "无法连接: {0}",
        en: "Unable to connect: {0}",
        de: "Verbindung nicht möglich: {0}",
        es: "No se pudo conectar: {0}",
    },
    // lan_discovery.rs
    Entry {
        key: "lan.bind_failed",
        zh: "无法使用局域网发现，请检查防火墙权限或手动输入服务器地址",
        en: "LAN discovery is unavailable. Check firewall permissions or enter the server URL manually",
        de: "LAN-Erkennung nicht verfügbar. Prüfen Sie die Firewall-Berechtigungen oder geben Sie die Serveradresse manuell ein",
        es: "El descubrimiento en red local no está disponible. Compruebe los permisos del firewall o introduzca la dirección manualmente",
    },
    Entry {
        key: "lan.broadcast_failed",
        zh: "无法发送局域网发现，请手动输入服务器地址",
        en: "Unable to send LAN discovery broadcast. Please enter the server URL manually",
        de: "LAN-Erkennungsanfrage konnte nicht gesendet werden. Bitte geben Sie die Serveradresse manuell ein",
        es: "No se pudo enviar la búsqueda en red local. Introduzca la dirección del servidor manualmente",
    },
    Entry {
        key: "lan.configure_failed",
        zh: "无法配置局域网发现",
        en: "Failed to configure LAN discovery",
        de: "LAN-Erkennung konnte nicht konfiguriert werden",
        es: "No se pudo configurar el descubrimiento en red local",
    },
    Entry {
        key: "lan.task_interrupted",
        zh: "局域网发现任务中断",
        en: "LAN discovery task was interrupted",
        de: "LAN-Erkennung wurde unterbrochen",
        es: "La búsqueda en red local se interrumpió",
    },
    Entry {
        key: "lan.client_config_failed",
        zh: "无法配置服务器检测",
        en: "Failed to configure server probe",
        de: "Serverprüfung konnte nicht konfiguriert werden",
        es: "No se pudo configurar la comprobación del servidor",
    },
    // api_proxy.rs
    Entry {
        key: "proxy.save_session_failed",
        zh: "保存登录状态失败: {0}",
        en: "Failed to save sign-in state: {0}",
        de: "Anmeldestatus konnte nicht gespeichert werden: {0}",
        es: "No se pudo guardar el estado de sesión: {0}",
    },
    Entry {
        key: "proxy.invalid_request_id",
        zh: "无效的请求标识",
        en: "Invalid request identifier",
        de: "Ungültige Anfragekennung",
        es: "Identificador de solicitud no válido",
    },
    Entry {
        key: "proxy.request_id_in_use",
        zh: "请求标识正在使用",
        en: "Request identifier is already in use",
        de: "Anfragekennung wird bereits verwendet",
        es: "El identificador de solicitud ya está en uso",
    },
    Entry {
        key: "proxy.missing_resource_url",
        zh: "缺少资源地址",
        en: "Missing resource URL",
        de: "Ressourcenadresse fehlt",
        es: "Falta la dirección del recurso",
    },
    Entry {
        key: "proxy.path_must_start_with_slash",
        zh: "API 路径必须以 / 开头",
        en: "API path must start with /",
        de: "API-Pfad muss mit / beginnen",
        es: "La ruta de la API debe comenzar con /",
    },
    Entry {
        key: "proxy.request_cancelled",
        zh: "请求已取消",
        en: "Request cancelled",
        de: "Anfrage abgebrochen",
        es: "Solicitud cancelada",
    },
    Entry {
        key: "proxy.context_changed",
        zh: "服务器或账号已更改",
        en: "Server or account changed",
        de: "Server oder Konto wurde geändert",
        es: "El servidor o la cuenta han cambiado",
    },
    Entry {
        key: "proxy.request_timeout",
        zh: "请求超时",
        en: "Request timed out",
        de: "Zeitüberschreitung der Anfrage",
        es: "Tiempo de espera agotado",
    },
    Entry {
        key: "proxy.invalid_method",
        zh: "无效的请求方法",
        en: "Invalid HTTP method",
        de: "Ungültige Anfragemethode",
        es: "Método de solicitud no válido",
    },
    Entry {
        key: "proxy.unsupported_method",
        zh: "不支持的请求方法",
        en: "Unsupported HTTP method",
        de: "Nicht unterstützte Anfragemethode",
        es: "Método de solicitud no compatible",
    },
    Entry {
        key: "proxy.disallowed_header",
        zh: "不允许的请求头: {0}",
        en: "Disallowed request header: {0}",
        de: "Nicht erlaubter Anfrage-Header: {0}",
        es: "Encabezado de solicitud no permitido: {0}",
    },
    Entry {
        key: "proxy.request_failed",
        zh: "请求失败: {0}",
        en: "Request failed: {0}",
        de: "Anfrage fehlgeschlagen: {0}",
        es: "Error en la solicitud: {0}",
    },
    Entry {
        key: "proxy.too_many_redirects",
        zh: "重定向次数过多",
        en: "Too many redirects",
        de: "Zu viele Weiterleitungen",
        es: "Demasiadas redirecciones",
    },
    Entry {
        key: "proxy.invalid_redirect_url",
        zh: "无效的重定向地址",
        en: "Invalid redirect URL",
        de: "Ungültige Weiterleitungsadresse",
        es: "Dirección de redirección no válida",
    },
    Entry {
        key: "proxy.cross_origin_body_redirect_refused",
        zh: "拒绝向另一服务器重定向请求正文",
        en: "Refused to redirect request body to another server",
        de: "Weiterleitung des Anfrageinhalts an einen anderen Server verweigert",
        es: "Se rechazó redirigir el cuerpo de la solicitud a otro servidor",
    },
    Entry {
        key: "proxy.https_downgrade_refused",
        zh: "拒绝 HTTPS 降级重定向",
        en: "Refused HTTPS downgrade redirect",
        de: "HTTPS-Downgrade-Weiterleitung verweigert",
        es: "Se rechazó la redirección que degrada HTTPS",
    },
    Entry {
        key: "proxy.read_response_failed",
        zh: "读取响应失败: {0}",
        en: "Failed to read response: {0}",
        de: "Antwort konnte nicht gelesen werden: {0}",
        es: "Error al leer la respuesta: {0}",
    },
    Entry {
        key: "proxy.response_too_large",
        zh: "响应超过大小限制",
        en: "Response exceeds size limit",
        de: "Antwort überschreitet das Größenlimit",
        es: "La respuesta supera el límite de tamaño",
    },
    // native_auth.rs
    Entry {
        key: "auth.app_shutting_down",
        zh: "应用正在退出",
        en: "Application is shutting down",
        de: "Anwendung wird beendet",
        es: "La aplicación se está cerrando",
    },
    Entry {
        key: "auth.select_server_first",
        zh: "请先选择服务器",
        en: "Please select a server first",
        de: "Bitte wählen Sie zuerst einen Server aus",
        es: "Seleccione primero un servidor",
    },
    Entry {
        key: "auth.context_changed_retry",
        zh: "服务器或账号已更改，请重试",
        en: "Server or account changed. Please try again",
        de: "Server oder Konto wurde geändert. Bitte erneut versuchen",
        es: "El servidor o la cuenta han cambiado. Inténtelo de nuevo",
    },
    Entry {
        key: "auth.save_account_failed",
        zh: "账号信息无法保存",
        en: "Unable to save account information",
        de: "Kontoinformationen konnten nicht gespeichert werden",
        es: "No se pudo guardar la información de la cuenta",
    },
    Entry {
        key: "auth.server_unreachable_retry",
        zh: "服务器暂时无法连接，请重试",
        en: "Server is temporarily unreachable. Please try again",
        de: "Server ist vorübergehend nicht erreichbar. Bitte erneut versuchen",
        es: "No se puede conectar con el servidor temporalmente. Inténtelo de nuevo",
    },
    Entry {
        key: "auth.redirect_not_allowed",
        zh: "认证接口不能重定向，请检查服务器地址",
        en: "Authentication endpoint must not redirect. Check your server URL",
        de: "Authentifizierungsendpunkt darf nicht weiterleiten. Prüfen Sie die Serveradresse",
        es: "El punto de autenticación no puede redirigir. Compruebe la dirección del servidor",
    },
    Entry {
        key: "auth.response_interrupted",
        zh: "服务器响应中断",
        en: "Server response was interrupted",
        de: "Serverantwort wurde unterbrochen",
        es: "La respuesta del servidor se interrumpió",
    },
    Entry {
        key: "auth.response_too_large",
        zh: "认证响应过大",
        en: "Authentication response is too large",
        de: "Authentifizierungsantwort ist zu groß",
        es: "La respuesta de autenticación es demasiado grande",
    },
    Entry {
        key: "auth.invalid_auth_data",
        zh: "服务器返回的认证数据无效",
        en: "Server returned invalid authentication data",
        de: "Server hat ungültige Authentifizierungsdaten zurückgegeben",
        es: "El servidor devolvió datos de autenticación no válidos",
    },
    Entry {
        key: "auth.pair_cancelled",
        zh: "配对已取消",
        en: "Pairing cancelled",
        de: "Kopplung abgebrochen",
        es: "Vinculación cancelada",
    },
    Entry {
        key: "auth.request_failed",
        zh: "认证请求失败",
        en: "Authentication request failed",
        de: "Authentifizierungsanfrage fehlgeschlagen",
        es: "Error en la solicitud de autenticación",
    },
    Entry {
        key: "auth.invalid_server_data",
        zh: "服务器返回的数据无效",
        en: "Server returned invalid data",
        de: "Server hat ungültige Daten zurückgegeben",
        es: "El servidor devolvió datos no válidos",
    },
    Entry {
        key: "auth.not_valid_movieclaw_server",
        zh: "该地址不是有效的 MovieClaw 服务器",
        en: "This address is not a valid MovieClaw server",
        de: "Diese Adresse ist kein gültiger MovieClaw-Server",
        es: "Esta dirección no corresponde a un servidor MovieClaw válido",
    },
    Entry {
        key: "auth.server_unreachable",
        zh: "服务器暂时无法连接",
        en: "Server is temporarily unreachable",
        de: "Server ist vorübergehend nicht erreichbar",
        es: "No se puede conectar con el servidor temporalmente",
    },
    Entry {
        key: "auth.missing_account_identity",
        zh: "服务器未返回账号身份",
        en: "Server did not return an account identity",
        de: "Server hat keine Kontoidentität zurückgegeben",
        es: "El servidor no devolvió la identidad de la cuenta",
    },
    Entry {
        key: "auth.compat_cookie_reason",
        zh: "服务器尚未支持 Windows 设备登录，当前使用兼容登录；升级服务器后可使用设备配对。",
        en: "This server does not yet support Windows device sign-in; using compatibility sign-in. Upgrade the server to enable device pairing.",
        de: "Dieser Server unterstützt die Windows-Geräteanmeldung noch nicht; Kompatibilitätsanmeldung ist aktiv. Aktualisieren Sie den Server für die Gerätekopplung.",
        es: "Este servidor aún no admite el inicio de sesión de dispositivo Windows; se usa el modo compatible. Actualice el servidor para habilitar la vinculación.",
    },
    Entry {
        key: "auth.server_not_initialized",
        zh: "服务器尚未完成初始化",
        en: "Server setup is not complete yet",
        de: "Servereinrichtung ist noch nicht abgeschlossen",
        es: "La configuración inicial del servidor aún no se ha completado",
    },
    Entry {
        key: "auth.missing_device_token",
        zh: "服务器未返回设备凭证",
        en: "Server did not return a device credential",
        de: "Server hat keinen Geräteberechtigungsnachweis zurückgegeben",
        es: "El servidor no devolvió la credencial del dispositivo",
    },
    Entry {
        key: "auth.account_needs_relogin",
        zh: "这个账号需要重新登录",
        en: "This account needs to sign in again",
        de: "Für dieses Konto ist eine erneute Anmeldung erforderlich",
        es: "Esta cuenta requiere iniciar sesión de nuevo",
    },
    Entry {
        key: "auth.revocation_queue_full",
        zh: "待撤销设备较多，请连接服务器后重试",
        en: "Too many pending device revocations. Connect to the server and try again",
        de: "Zu viele ausstehende Gerätewiderrufe. Verbinden Sie sich mit dem Server und versuchen Sie es erneut",
        es: "Hay demasiadas revocaciones de dispositivos pendientes. Conéctese al servidor e inténtelo de nuevo",
    },
    Entry {
        key: "auth.windows_pair_unsupported",
        zh: "请升级并初始化服务器后使用 Windows 配对登录",
        en: "Upgrade and initialize the server before using Windows pairing sign-in",
        de: "Aktualisieren und initialisieren Sie den Server, bevor Sie die Windows-Kopplungsanmeldung verwenden",
        es: "Actualice e inicialice el servidor antes de usar el inicio de sesión por vinculación en Windows",
    },
    Entry {
        key: "auth.missing_pair_code",
        zh: "服务器未返回配对凭据",
        en: "Server did not return a pairing code",
        de: "Server hat keinen Kopplungscode zurückgegeben",
        es: "El servidor no devolvió el código de vinculación",
    },
    Entry {
        key: "auth.missing_pair_uri",
        zh: "服务器未返回配对地址",
        en: "Server did not return a pairing URL",
        de: "Server hat keine Kopplungsadresse zurückgegeben",
        es: "El servidor no devolvió la dirección de vinculación",
    },
    // credential_vault.rs
    Entry {
        key: "vault.invalid_credential",
        zh: "无效的原生凭证",
        en: "Invalid native credential",
        de: "Ungültiger nativer Berechtigungsnachweis",
        es: "Credencial nativa no válida",
    },
    Entry {
        key: "vault.data_too_large",
        zh: "凭证数据过大",
        en: "Credential data is too large",
        de: "Anmeldedaten sind zu groß",
        es: "Los datos de la credencial son demasiado grandes",
    },
    Entry {
        key: "vault.dpapi_failed",
        zh: "Windows 凭证保护失败: {0}",
        en: "Windows credential protection failed: {0}",
        de: "Windows-Anmeldedatenschutz fehlgeschlagen: {0}",
        es: "Error en la protección de credenciales de Windows: {0}",
    },
    Entry {
        key: "vault.random_id_failed",
        zh: "无法生成随机标识",
        en: "Failed to generate random identifier",
        de: "Zufallskennung konnte nicht erzeugt werden",
        es: "No se pudo generar un identificador aleatorio",
    },
    Entry {
        key: "vault.manager_unavailable",
        zh: "Windows 凭证管理器不可用: {0}",
        en: "Windows Credential Manager is unavailable: {0}",
        de: "Windows-Anmeldeinformationsverwaltung ist nicht verfügbar: {0}",
        es: "El Administrador de credenciales de Windows no está disponible: {0}",
    },
    Entry {
        key: "vault.invalid_data",
        zh: "Windows 凭证数据无效",
        en: "Invalid Windows credential data",
        de: "Ungültige Windows-Anmeldedaten",
        es: "Datos de credenciales de Windows no válidos",
    },
    Entry {
        key: "vault.invalid_encoding",
        zh: "Windows 凭证编码无效",
        en: "Invalid Windows credential encoding",
        de: "Ungültige Kodierung der Windows-Anmeldedaten",
        es: "Codificación de credenciales de Windows no válida",
    },
    Entry {
        key: "vault.windows_only",
        zh: "原生凭证仅支持 Windows",
        en: "Native credentials are only supported on Windows",
        de: "Native Anmeldedaten werden nur unter Windows unterstützt",
        es: "Las credenciales nativas solo son compatibles con Windows",
    },
    // media_stream.rs
    Entry {
        key: "stream.start_failed",
        zh: "无法启动本地媒体传输",
        en: "Failed to start local media transport",
        de: "Lokaler Medientransport konnte nicht gestartet werden",
        es: "No se pudo iniciar el transporte multimedia local",
    },
    Entry {
        key: "stream.configure_failed",
        zh: "无法配置本地媒体传输",
        en: "Failed to configure local media transport",
        de: "Lokaler Medientransport konnte nicht konfiguriert werden",
        es: "No se pudo configurar el transporte multimedia local",
    },
    Entry {
        key: "stream.port_failed",
        zh: "无法读取本地媒体端口",
        en: "Failed to read local media port",
        de: "Lokaler Medienport konnte nicht gelesen werden",
        es: "No se pudo leer el puerto multimedia local",
    },
    Entry {
        key: "stream.server_unconfigured",
        zh: "未配置服务器",
        en: "Server is not configured",
        de: "Kein Server konfiguriert",
        es: "Servidor no configurado",
    },
    Entry {
        key: "stream.too_many_leases",
        zh: "媒体传输句柄过多，请关闭旧播放后重试",
        en: "Too many active media streams. Close previous playback and try again",
        de: "Zu viele aktive Medienstreams. Schließen Sie die vorherige Wiedergabe und versuchen Sie es erneut",
        es: "Demasiadas transmisiones activas. Cierre la reproducción anterior e inténtelo de nuevo",
    },
    // player_embedded.rs
    Entry {
        key: "mpv.lifecycle_lock_unavailable",
        zh: "播放器生命周期锁不可用",
        en: "Player lifecycle lock is unavailable",
        de: "Player-Lebenszyklussperre nicht verfügbar",
        es: "El bloqueo del ciclo de vida del reproductor no está disponible",
    },
    Entry {
        key: "mpv.not_found",
        zh: "未找到 mpv",
        en: "mpv executable not found",
        de: "mpv wurde nicht gefunden",
        es: "No se encontró mpv",
    },
    Entry {
        key: "mpv.write_input_conf_failed",
        zh: "写播放器输入配置失败: {0}",
        en: "Failed to write player input configuration: {0}",
        de: "Eingabekonfiguration des Players konnte nicht geschrieben werden: {0}",
        es: "Error al escribir la configuración de entrada del reproductor: {0}",
    },
    Entry {
        key: "mpv.create_child_window_failed",
        zh: "创建视频子窗口失败",
        en: "Failed to create video child window",
        de: "Video-Unterfenster konnte nicht erstellt werden",
        es: "No se pudo crear la subventana de vídeo",
    },
    Entry {
        key: "mpv.spawn_failed",
        zh: "启动 mpv 失败: {0}",
        en: "Failed to launch mpv: {0}",
        de: "mpv konnte nicht gestartet werden: {0}",
        es: "Error al iniciar mpv: {0}",
    },
    Entry {
        key: "mpv.process_lock_unavailable",
        zh: "播放器进程锁不可用",
        en: "Player process lock is unavailable",
        de: "Player-Prozesssperre nicht verfügbar",
        es: "El bloqueo del proceso del reproductor no está disponible",
    },
    Entry {
        key: "mpv.request_replaced",
        zh: "播放请求已被替换",
        en: "Playback request was replaced",
        de: "Wiedergabeanfrage wurde ersetzt",
        es: "La solicitud de reproducción fue reemplazada",
    },
    Entry {
        key: "mpv.not_running",
        zh: "mpv 未运行",
        en: "mpv is not running",
        de: "mpv läuft nicht",
        es: "mpv no se está ejecutando",
    },
    // mpv_ipc.rs
    Entry {
        key: "mpv_ipc.invalid_command",
        zh: "无效的 mpv 命令",
        en: "Invalid mpv command",
        de: "Ungültiger mpv-Befehl",
        es: "Comando de mpv no válido",
    },
    Entry {
        key: "mpv_ipc.command_not_allowed",
        zh: "播放器命令不在允许范围内",
        en: "Player command is not in the allowed list",
        de: "Player-Befehl liegt außerhalb des erlaubten Bereichs",
        es: "El comando del reproductor no está permitido",
    },
    Entry {
        key: "mpv_ipc.queue_full_or_closed",
        zh: "mpv 命令队列已满或已关闭",
        en: "mpv command queue is full or closed",
        de: "mpv-Befehlswarteschlange ist voll oder geschlossen",
        es: "La cola de comandos de mpv está llena o cerrada",
    },
    Entry {
        key: "mpv_ipc.playback_cancelled",
        zh: "播放请求已取消",
        en: "Playback request cancelled",
        de: "Wiedergabeanfrage abgebrochen",
        es: "Solicitud de reproducción cancelada",
    },
    Entry {
        key: "mpv_ipc.timeout",
        zh: "mpv IPC 超时",
        en: "mpv IPC timed out",
        de: "Zeitüberschreitung bei mpv-IPC",
        es: "Tiempo de espera agotado en IPC de mpv",
    },
    Entry {
        key: "mpv_ipc.closed",
        zh: "mpv IPC 已关闭",
        en: "mpv IPC is closed",
        de: "mpv-IPC wurde geschlossen",
        es: "IPC de mpv cerrado",
    },
    Entry {
        key: "mpv_ipc.write_closed",
        zh: "mpv IPC 写入已关闭",
        en: "mpv IPC write channel is closed",
        de: "mpv-IPC-Schreibkanal ist geschlossen",
        es: "El canal de escritura IPC de mpv está cerrado",
    },
    Entry {
        key: "mpv_ipc.write_failed",
        zh: "写 mpv IPC 失败: {0}",
        en: "Failed to write to mpv IPC: {0}",
        de: "Schreiben in mpv-IPC fehlgeschlagen: {0}",
        es: "Error al escribir en IPC de mpv: {0}",
    },
    Entry {
        key: "mpv_ipc.write_timeout",
        zh: "mpv IPC 写入超时",
        en: "mpv IPC write timed out",
        de: "Zeitüberschreitung beim Schreiben in mpv-IPC",
        es: "Tiempo de espera agotado al escribir en IPC de mpv",
    },
    Entry {
        key: "mpv_ipc.connect_failed",
        zh: "连接 mpv IPC 失败: {0}",
        en: "Failed to connect to mpv IPC: {0}",
        de: "Verbindung zu mpv-IPC fehlgeschlagen: {0}",
        es: "Error al conectar con IPC de mpv: {0}",
    },
    Entry {
        key: "mpv_ipc.connect_timeout",
        zh: "mpv IPC 连接超时",
        en: "mpv IPC connection timed out",
        de: "Zeitüberschreitung bei der Verbindung zu mpv-IPC",
        es: "Tiempo de espera agotado al conectar con IPC de mpv",
    },
    Entry {
        key: "mpv_ipc.read_failed",
        zh: "读 mpv IPC 失败: {0}",
        en: "Failed to read from mpv IPC: {0}",
        de: "Lesen aus mpv-IPC fehlgeschlagen: {0}",
        es: "Error al leer desde IPC de mpv: {0}",
    },
    Entry {
        key: "mpv_ipc.response_too_large",
        zh: "mpv IPC 响应超过大小限制",
        en: "mpv IPC response exceeds size limit",
        de: "mpv-IPC-Antwort überschreitet das Größenlimit",
        es: "La respuesta IPC de mpv supera el límite de tamaño",
    },
    Entry {
        key: "mpv_ipc.command_failed",
        zh: "mpv 命令失败: {0}",
        en: "mpv command failed: {0}",
        de: "mpv-Befehl fehlgeschlagen: {0}",
        es: "Error en el comando de mpv: {0}",
    },
    // native_playback_platform.rs
    Entry {
        key: "platform.closed",
        zh: "平台服务已关闭",
        en: "Platform service is closed",
        de: "Plattformdienst wurde beendet",
        es: "El servicio de la plataforma está cerrado",
    },
    Entry {
        key: "platform.invalid_identity",
        zh: "播放身份无效",
        en: "Invalid playback session identity",
        de: "Ungültige Wiedergabekennung",
        es: "Identidad de reproducción no válida",
    },
    Entry {
        key: "platform.request_stale",
        zh: "播放请求已失效",
        en: "Playback request is no longer active",
        de: "Wiedergabeanfrage ist nicht mehr gültig",
        es: "La solicitud de reproducción ya no es válida",
    },
    Entry {
        key: "platform.read_scale_failed",
        zh: "无法读取窗口缩放",
        en: "Failed to read window scale factor",
        de: "Fensterskalierung konnte nicht gelesen werden",
        es: "No se pudo leer la escala de la ventana",
    },
    Entry {
        key: "platform.read_size_failed",
        zh: "无法读取窗口大小",
        en: "Failed to read window size",
        de: "Fenstergröße konnte nicht gelesen werden",
        es: "No se pudo leer el tamaño de la ventana",
    },
    Entry {
        key: "platform.read_position_failed",
        zh: "无法读取窗口位置",
        en: "Failed to read window position",
        de: "Fensterposition konnte nicht gelesen werden",
        es: "No se pudo leer la posición de la ventana",
    },
    Entry {
        key: "platform.set_on_top_failed",
        zh: "无法更改窗口置顶",
        en: "Failed to update always-on-top state",
        de: "Fensterstatus „Immer im Vordergrund“ konnte nicht geändert werden",
        es: "No se pudo cambiar el estado de ventana siempre visible",
    },
    Entry {
        key: "platform.exit_fullscreen_failed",
        zh: "无法退出全屏",
        en: "Failed to exit fullscreen",
        de: "Vollbildmodus konnte nicht verlassen werden",
        es: "No se pudo salir de pantalla completa",
    },
    Entry {
        key: "platform.restore_window_failed",
        zh: "无法恢复窗口",
        en: "Failed to restore window",
        de: "Fenster konnte nicht wiederhergestellt werden",
        es: "No se pudo restaurar la ventana",
    },
    Entry {
        key: "platform.set_pip_min_size_failed",
        zh: "无法设置小窗尺寸",
        en: "Failed to set mini-player minimum size",
        de: "Mindestgröße für Bild-in-Bild konnte nicht festgelegt werden",
        es: "No se pudo establecer el tamaño mínimo de la miniventana",
    },
    Entry {
        key: "platform.resize_pip_failed",
        zh: "无法调整小窗",
        en: "Failed to resize mini-player window",
        de: "Größe des Bild-in-Bild-Fensters konnte nicht angepasst werden",
        es: "No se pudo redimensionar la miniventana",
    },
    Entry {
        key: "platform.topmost_pip_failed",
        zh: "无法置顶小窗",
        en: "Failed to pin mini-player on top",
        de: "Bild-in-Bild-Fenster konnte nicht im Vordergrund fixiert werden",
        es: "No se pudo fijar la miniventana siempre visible",
    },
    Entry {
        key: "platform.position_pip_failed",
        zh: "无法定位小窗",
        en: "Failed to position mini-player window",
        de: "Bild-in-Bild-Fenster konnte nicht positioniert werden",
        es: "No se pudo posicionar la miniventana",
    },
    Entry {
        key: "platform.read_hwnd_failed",
        zh: "无法读取窗口句柄",
        en: "Failed to read window handle",
        de: "Fenster-Handle konnte nicht gelesen werden",
        es: "No se pudo leer el identificador de ventana",
    },
    Entry {
        key: "platform.read_placement_failed",
        zh: "无法读取窗口还原状态",
        en: "Failed to read window placement state",
        de: "Fensterplatzierung konnte nicht gelesen werden",
        es: "No se pudo leer el estado de restauración de la ventana",
    },
    // updater.rs
    Entry {
        key: "updater.invalid_release_version",
        zh: "发布版本无效",
        en: "Invalid release version",
        de: "Ungültige Release-Version",
        es: "Versión de lanzamiento no válida",
    },
    Entry {
        key: "updater.manifest_repo_mismatch",
        zh: "发布构建信息的仓库不匹配",
        en: "Release build manifest repository does not match",
        de: "Repository der Release-Build-Informationen stimmt nicht überein",
        es: "El repositorio del manifiesto de compilación no coincide",
    },
    Entry {
        key: "updater.invalid_build_info",
        zh: "发布构建信息无效",
        en: "Invalid release build manifest",
        de: "Release-Build-Informationen sind ungültig",
        es: "La información de compilación del lanzamiento no es válida",
    },
    Entry {
        key: "updater.invalid_build_revision",
        zh: "发布构建标识无效",
        en: "Invalid release build revision",
        de: "Release-Build-Kennung ist ungültig",
        es: "El identificador de compilación del lanzamiento no es válido",
    },
    Entry {
        key: "updater.build_version_tag_mismatch",
        zh: "发布构建版本与标签不一致",
        en: "Release build version does not match release tag",
        de: "Release-Build-Version stimmt nicht mit dem Tag überein",
        es: "La versión de compilación no coincide con la etiqueta del lanzamiento",
    },
    Entry {
        key: "updater.invalid_release_metadata",
        zh: "更新发布信息无效",
        en: "Invalid update release metadata",
        de: "Update-Release-Informationen sind ungültig",
        es: "Los metadatos de la actualización no son válidos",
    },
    Entry {
        key: "updater.found_new_build",
        zh: "发现 {0} 的新构建 {1}（当前 {2}）",
        en: "New build {1} available for {0} (current {2})",
        de: "Neuer Build {1} für {0} verfügbar (aktuell {2})",
        es: "Nueva compilación {1} disponible para {0} (actual {2})",
    },
    Entry {
        key: "updater.found_new_version",
        zh: "发现新版本 {0}（当前 {1}）",
        en: "New version {0} available (current {1})",
        de: "Neue Version {0} verfügbar (aktuell {1})",
        es: "Nueva versión {0} disponible (actual {1})",
    },
    Entry {
        key: "updater.up_to_date",
        zh: "已是最新版本 ({0})",
        en: "Up to date ({0})",
        de: "Bereits auf dem neuesten Stand ({0})",
        es: "Ya tienes la última versión ({0})",
    },
    // updater/verified.rs
    Entry {
        key: "verified.shutting_down",
        zh: "程序正在退出，不能开始更新下载",
        en: "Application is exiting; cannot start update download",
        de: "Anwendung wird beendet; Update-Download kann nicht gestartet werden",
        es: "La aplicación se está cerrando; no se puede iniciar la descarga de la actualización",
    },
    Entry {
        key: "verified.already_downloading",
        zh: "已有更新正在下载",
        en: "An update download is already in progress",
        de: "Ein Update wird bereits heruntergeladen",
        es: "Ya hay una actualización descargándose",
    },
    Entry {
        key: "verified.invalid_download_url",
        zh: "更新下载地址无效",
        en: "Invalid update download URL",
        de: "Ungültige Update-Download-Adresse",
        es: "Dirección de descarga de actualización no válida",
    },
    Entry {
        key: "verified.untrusted_github_source",
        zh: "更新地址不属于受信任的 GitHub 发布源",
        en: "Update URL does not belong to a trusted GitHub release host",
        de: "Update-Adresse gehört zu keiner vertrauenswürdigen GitHub-Release-Quelle",
        es: "La dirección de actualización no pertenece a un origen de lanzamientos de GitHub de confianza",
    },
    Entry {
        key: "verified.asset_missing_url",
        zh: "发布资源缺少下载地址",
        en: "Release asset is missing a download URL",
        de: "Dem Release-Asset fehlt die Download-Adresse",
        es: "Falta la dirección de descarga en el recurso del lanzamiento",
    },
    Entry {
        key: "verified.asset_mismatch",
        zh: "发布资源的仓库或文件名不匹配",
        en: "Release asset repository or filename does not match",
        de: "Repository oder Dateiname des Release-Assets stimmt nicht überein",
        es: "El repositorio o el nombre de archivo del recurso no coinciden",
    },
    Entry {
        key: "verified.server_timeout",
        zh: "更新服务器响应超时",
        en: "Update server timed out",
        de: "Zeitüberschreitung beim Update-Server",
        es: "Tiempo de espera agotado en el servidor de actualizaciones",
    },
    Entry {
        key: "verified.server_unreachable",
        zh: "更新服务器暂时无法连接",
        en: "Update server is temporarily unreachable",
        de: "Update-Server ist vorübergehend nicht erreichbar",
        es: "No se puede conectar temporalmente con el servidor de actualizaciones",
    },
    Entry {
        key: "verified.too_many_redirects",
        zh: "更新下载重定向过多",
        en: "Too many redirects while downloading update",
        de: "Zu viele Weiterleitungen beim Update-Download",
        es: "Demasiadas redirecciones al descargar la actualización",
    },
    Entry {
        key: "verified.invalid_redirect",
        zh: "更新重定向无效",
        en: "Invalid update redirect",
        de: "Ungültige Update-Weiterleitung",
        es: "Redirección de actualización no válida",
    },
    Entry {
        key: "verified.asset_not_found",
        zh: "发布资源不存在",
        en: "Release asset not found",
        de: "Release-Asset wurde nicht gefunden",
        es: "El recurso del lanzamiento no existe",
    },
    Entry {
        key: "verified.asset_unavailable",
        zh: "发布资源暂时不可用，请稍后重试",
        en: "Release asset is temporarily unavailable. Please try again later",
        de: "Release-Asset ist vorübergehend nicht verfügbar. Bitte später erneut versuchen",
        es: "El recurso del lanzamiento no está disponible temporalmente. Inténtelo más tarde",
    },
    Entry {
        key: "verified.response_interrupted",
        zh: "更新响应中断",
        en: "Update response was interrupted",
        de: "Update-Antwort wurde unterbrochen",
        es: "La respuesta de actualización se interrumpió",
    },
    Entry {
        key: "verified.response_too_large",
        zh: "更新响应超过大小限制",
        en: "Update response exceeds size limit",
        de: "Update-Antwort überschreitet das Größenlimit",
        es: "La respuesta de actualización supera el límite de tamaño",
    },
    Entry {
        key: "verified.invalid_checksum_manifest",
        zh: "发布校验清单无效",
        en: "Invalid release checksum manifest",
        de: "Prüfsummenliste des Releases ist ungültig",
        es: "El manifiesto de sumas de verificación no es válido",
    },
    Entry {
        key: "verified.missing_checksum_manifest",
        zh: "该版本缺少 SHA-256 校验清单，请使用发布页手动下载",
        en: "This release is missing a SHA-256 checksum manifest. Please download manually from the release page",
        de: "Für diese Version fehlt die SHA-256-Prüfsummenliste. Bitte manuell über die Release-Seite herunterladen",
        es: "A esta versión le falta el manifiesto SHA-256. Descárguela manualmente desde la página de lanzamientos",
    },
    Entry {
        key: "verified.only_newer_stable",
        zh: "只能下载较新的正式版本",
        en: "Only newer stable releases can be downloaded",
        de: "Es können nur neuere stabile Versionen heruntergeladen werden",
        es: "Solo se pueden descargar versiones estables más recientes",
    },
    Entry {
        key: "verified.invalid_release_info",
        zh: "发布信息无效",
        en: "Invalid release metadata",
        de: "Ungültige Release-Informationen",
        es: "Información de lanzamiento no válida",
    },
    Entry {
        key: "verified.not_installable_stable",
        zh: "该版本不是可安装的正式发布",
        en: "This version is not an installable stable release",
        de: "Diese Version ist kein installierbares stabiles Release",
        es: "Esta versión no es un lanzamiento estable instalable",
    },
    Entry {
        key: "verified.no_newer_build",
        zh: "该版本没有较新的构建",
        en: "No newer build is available for this version",
        de: "Für diese Version liegt kein neuerer Build vor",
        es: "No hay una compilación más reciente para esta versión",
    },
    Entry {
        key: "verified.empty_assets",
        zh: "发布资源为空",
        en: "Release has no assets",
        de: "Keine Release-Assets vorhanden",
        es: "El lanzamiento no contiene archivos",
    },
    Entry {
        key: "verified.missing_win_x64_asset",
        zh: "发布没有 Windows x64 安装包",
        en: "Release does not include a Windows x64 package",
        de: "Release enthält kein Windows-x64-Installationspaket",
        es: "El lanzamiento no incluye un paquete para Windows x64",
    },
    Entry {
        key: "verified.invalid_package_size",
        zh: "更新包大小无效",
        en: "Invalid update package size",
        de: "Ungültige Größe des Update-Pakets",
        es: "Tamaño del paquete de actualización no válido",
    },
    Entry {
        key: "verified.digest_mismatch",
        zh: "GitHub 资源摘要与发布校验清单不一致",
        en: "GitHub asset digest does not match the release checksum manifest",
        de: "GitHub-Asset-Prüfsumme stimmt nicht mit der Prüfsummenliste überein",
        es: "El resumen del archivo en GitHub no coincide con el manifiesto de verificación",
    },
    Entry {
        key: "verified.create_cache_failed",
        zh: "无法创建更新缓存",
        en: "Failed to create update cache directory",
        de: "Update-Cache konnte nicht erstellt werden",
        es: "No se pudo crear la caché de actualización",
    },
    Entry {
        key: "verified.sha256_mismatch",
        zh: "更新包 SHA-256 校验失败，文件已丢弃",
        en: "Update package SHA-256 verification failed; file discarded",
        de: "SHA-256-Prüfung des Update-Pakets fehlgeschlagen; Datei wurde verworfen",
        es: "Falló la verificación SHA-256 del paquete; el archivo fue descartado",
    },
    Entry {
        key: "verified.commit_cache_failed",
        zh: "无法提交更新缓存",
        en: "Failed to finalize cached update file",
        de: "Update-Cache konnte nicht abgeschlossen werden",
        es: "No se pudo confirmar el archivo en la caché de actualización",
    },
    Entry {
        key: "verified.signature_incomplete",
        zh: "签名验证无法完成",
        en: "Signature verification could not be completed",
        de: "Signaturprüfung konnte nicht abgeschlossen werden",
        es: "No se pudo completar la verificación de la firma",
    },
    Entry {
        key: "verified.download_cancelled",
        zh: "更新下载已取消",
        en: "Update download cancelled",
        de: "Update-Download abgebrochen",
        es: "Descarga de actualización cancelada",
    },
    Entry {
        key: "verified.content_length_mismatch",
        zh: "更新包长度与发布信息不符",
        en: "Update package content length does not match release metadata",
        de: "Größe des Update-Pakets stimmt nicht mit den Release-Angaben überein",
        es: "La longitud del paquete no coincide con la información del lanzamiento",
    },
    Entry {
        key: "verified.create_file_failed",
        zh: "无法创建更新文件",
        en: "Failed to create update file",
        de: "Update-Datei konnte nicht erstellt werden",
        es: "No se pudo crear el archivo de actualización",
    },
    Entry {
        key: "verified.download_interrupted",
        zh: "更新下载中断",
        en: "Update download was interrupted",
        de: "Update-Download wurde unterbrochen",
        es: "La descarga de la actualización se interrumpió",
    },
    Entry {
        key: "verified.exceeded_declared_size",
        zh: "更新包超过声明大小",
        en: "Update package exceeds declared size",
        de: "Update-Paket überschreitet die angegebene Größe",
        es: "El paquete de actualización supera el tamaño declarado",
    },
    Entry {
        key: "verified.save_file_failed",
        zh: "更新文件无法保存",
        en: "Failed to write update file",
        de: "Update-Datei konnte nicht gespeichert werden",
        es: "No se pudo guardar el archivo de actualización",
    },
    Entry {
        key: "verified.download_incomplete",
        zh: "更新包下载不完整",
        en: "Update package download is incomplete",
        de: "Update-Paket wurde unvollständig heruntergeladen",
        es: "La descarga del paquete de actualización está incompleta",
    },
    Entry {
        key: "verified.sync_file_failed",
        zh: "更新文件无法同步",
        en: "Failed to flush update file to disk",
        de: "Update-Datei konnte nicht synchronisiert werden",
        es: "No se pudo sincronizar el archivo de actualización en disco",
    },
    Entry {
        key: "verified.cache_expired",
        zh: "更新缓存已失效，请重新下载",
        en: "Cached update has expired. Please download again",
        de: "Update-Cache ist abgelaufen. Bitte erneut herunterladen",
        es: "La caché de actualización ha caducado. Vuelva a descargarla",
    },
    Entry {
        key: "verified.file_unavailable",
        zh: "更新文件已不可用",
        en: "Downloaded update file is no longer available",
        de: "Update-Datei ist nicht mehr verfügbar",
        es: "El archivo de actualización ya no está disponible",
    },
    Entry {
        key: "verified.read_file_failed",
        zh: "更新文件无法读取",
        en: "Failed to read downloaded update file",
        de: "Update-Datei konnte nicht gelesen werden",
        es: "No se pudo leer el archivo de actualización",
    },
    Entry {
        key: "verified.cache_tampered",
        zh: "更新缓存已被更改，不能安装",
        en: "Cached update file was modified and cannot be installed",
        de: "Update-Cache wurde verändert und kann nicht installiert werden",
        es: "El archivo en caché fue modificado y no puede instalarse",
    },
    Entry {
        key: "verified.portable_manual_extract",
        zh: "便携包请关闭程序后手动解压替换",
        en: "For portable packages, quit MovieClaw and extract the archive manually",
        de: "Für die portable Version schließen Sie bitte MovieClaw und entpacken das Archiv manuell",
        es: "Para el paquete portátil, cierre MovieClaw y extraiga el archivo manualmente",
    },
    Entry {
        key: "verified.install_windows_only",
        zh: "安装更新仅支持 Windows",
        en: "Installing updates is only supported on Windows",
        de: "Die Installation von Updates wird nur unter Windows unterstützt",
        es: "La instalación de actualizaciones solo es compatible con Windows",
    },
    Entry {
        key: "verified.unsigned_confirm_required",
        zh: "此更新没有发行者签名，请确认后再安装",
        en: "This update package is not signed by a publisher. Confirm before installing",
        de: "Dieses Update besitzt keine Herausgebersignatur. Bitte vor der Installation bestätigen",
        es: "Esta actualización no tiene firma del editor. Confirme antes de instalar",
    },
    Entry {
        key: "verified.launch_installer_failed",
        zh: "无法启动安装程序",
        en: "Failed to launch installer",
        de: "Installationsprogramm konnte nicht gestartet werden",
        es: "No se pudo iniciar el instalador",
    },
    Entry {
        key: "verified.reveal_file_failed",
        zh: "无法显示下载的更新",
        en: "Failed to reveal downloaded update file",
        de: "Heruntergeladenes Update konnte nicht angezeigt werden",
        es: "No se pudo mostrar el archivo de actualización descargado",
    },
    Entry {
        key: "verified.feature_windows_only",
        zh: "此功能仅支持 Windows",
        en: "This feature is only supported on Windows",
        de: "Diese Funktion wird nur unter Windows unterstützt",
        es: "Esta función solo es compatible con Windows",
    },
    Entry {
        key: "verified.locate_system_dir_failed",
        zh: "无法定位 Windows 系统目录",
        en: "Failed to locate Windows system directory",
        de: "Windows-Systemverzeichnis konnte nicht gefunden werden",
        es: "No se pudo localizar el directorio del sistema de Windows",
    },
    Entry {
        key: "verified.signature_failed",
        zh: "Windows 签名验证失败",
        en: "Windows signature verification failed",
        de: "Windows-Signaturprüfung fehlgeschlagen",
        es: "Falló la verificación de firma de Windows",
    },
    Entry {
        key: "verified.signature_status_failed",
        zh: "无法读取签名验证进程状态",
        en: "Failed to read signature verifier process status",
        de: "Prozessstatus der Signaturprüfung konnte nicht gelesen werden",
        es: "No se pudo leer el estado del proceso de verificación de firma",
    },
    Entry {
        key: "verified.signature_timeout",
        zh: "Windows 签名验证超时",
        en: "Windows signature verification timed out",
        de: "Zeitüberschreitung bei der Windows-Signaturprüfung",
        es: "Tiempo de espera agotado en la verificación de firma de Windows",
    },
    Entry {
        key: "verified.signature_response_invalid",
        zh: "签名验证响应无效",
        en: "Invalid signature verification response",
        de: "Antwort der Signaturprüfung ist ungültig",
        es: "Respuesta de verificación de firma no válida",
    },
    Entry {
        key: "verified.signature_windows_only",
        zh: "签名验证仅支持 Windows",
        en: "Signature verification is only supported on Windows",
        de: "Signaturprüfung wird nur unter Windows unterstützt",
        es: "La verificación de firma solo es compatible con Windows",
    },
    Entry {
        key: "verified.signature_start_failed",
        zh: "无法启动 Windows 签名验证",
        en: "Failed to start Windows signature verification",
        de: "Windows-Signaturprüfung konnte nicht gestartet werden",
        es: "No se pudo iniciar la verificación de firma de Windows",
    },
    Entry {
        key: "verified.signature_invalid",
        zh: "更新包的签名无效，不能安装",
        en: "Update package signature is invalid and cannot be installed",
        de: "Die Signatur des Update-Pakets ist ungültig; Installation abgebrochen",
        es: "La firma del paquete de actualización no es válida y no se puede instalar",
    },
];

pub fn tr_for(locale: AppLocale, key: &'static str) -> &'static str {
    for entry in CATALOG {
        if entry.key == key {
            return match locale {
                AppLocale::ZhHans => entry.zh,
                AppLocale::En => entry.en,
                AppLocale::De => entry.de,
                AppLocale::Es => entry.es,
            };
        }
    }
    debug_assert!(false, "missing Rust i18n key: {key}");
    key
}

pub fn tr(key: &'static str) -> &'static str {
    tr_for(active_locale(), key)
}

pub fn tr_arg(key: &'static str, arg0: impl std::fmt::Display) -> String {
    tr(key).replace("{0}", &arg0.to_string())
}

pub fn tr_args(key: &'static str, args: &[&str]) -> String {
    let mut out = tr(key).to_owned();
    for (idx, val) in args.iter().enumerate() {
        out = out.replace(&format!("{{{idx}}}"), val);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashSet;

    fn contains_han(text: &str) -> bool {
        text.chars().any(|c| ('\u{4e00}'..='\u{9fff}').contains(&c))
    }

    fn extract_placeholders(text: &str) -> Vec<String> {
        let mut out = Vec::new();
        let mut rest = text;
        while let Some(open) = rest.find('{') {
            if let Some(close) = rest[open + 1..].find('}') {
                out.push(rest[open..=open + 1 + close].to_owned());
                rest = &rest[open + 2 + close..];
            } else {
                break;
            }
        }
        out.sort();
        out
    }

    #[test]
    fn negotiates_bcp47_and_posix_locales_across_four_languages() {
        assert_eq!(negotiate_locale(["zh-CN"]), AppLocale::ZhHans);
        assert_eq!(negotiate_locale(["zh_TW.UTF-8"]), AppLocale::ZhHans);
        assert_eq!(negotiate_locale(["zh-Hans-SG"]), AppLocale::ZhHans);
        assert_eq!(negotiate_locale(["en-US"]), AppLocale::En);
        assert_eq!(negotiate_locale(["en_GB.UTF-8"]), AppLocale::En);
        assert_eq!(negotiate_locale(["de-DE"]), AppLocale::De);
        assert_eq!(negotiate_locale(["de_AT.UTF-8"]), AppLocale::De);
        assert_eq!(negotiate_locale(["es-ES"]), AppLocale::Es);
        assert_eq!(negotiate_locale(["es-419"]), AppLocale::Es);
        // Unsupported non-empty tags fall back to English; empty/C/POSIX fall back to zh-Hans.
        assert_eq!(negotiate_locale(["fr-FR", "ja-JP"]), AppLocale::En);
        assert_eq!(negotiate_locale(["", "C", "POSIX"]), AppLocale::ZhHans);
        assert_eq!(negotiate_locale(["fr-FR", "de-CH"]), AppLocale::De);
    }

    #[test]
    fn catalog_has_unique_keys_placeholder_parity_and_zero_han_leakage() {
        let mut seen = HashSet::new();
        assert!(CATALOG.len() >= 130);
        for entry in CATALOG {
            assert!(seen.insert(entry.key), "duplicate key: {}", entry.key);
            assert!(!entry.zh.is_empty(), "empty zh for {}", entry.key);
            assert!(!entry.en.is_empty(), "empty en for {}", entry.key);
            assert!(!entry.de.is_empty(), "empty de for {}", entry.key);
            assert!(!entry.es.is_empty(), "empty es for {}", entry.key);
            assert!(!contains_han(entry.en), "Han leaked in en {}: {}", entry.key, entry.en);
            assert!(!contains_han(entry.de), "Han leaked in de {}: {}", entry.key, entry.de);
            assert!(!contains_han(entry.es), "Han leaked in es {}: {}", entry.key, entry.es);

            let zh_ph = extract_placeholders(entry.zh);
            assert_eq!(zh_ph, extract_placeholders(entry.en), "en placeholder mismatch: {}", entry.key);
            assert_eq!(zh_ph, extract_placeholders(entry.de), "de placeholder mismatch: {}", entry.key);
            assert_eq!(zh_ph, extract_placeholders(entry.es), "es placeholder mismatch: {}", entry.key);
        }
    }

    #[test]
    fn thread_local_override_switches_translations_without_global_race() {
        assert_eq!(tr("tray.quit"), "退出");
        with_test_locale(AppLocale::En, || {
            assert_eq!(tr("tray.quit"), "Quit");
            assert_eq!(tr_arg("proxy.disallowed_header", "X-Evil"), "Disallowed request header: X-Evil");
        });
        with_test_locale(AppLocale::De, || {
            assert_eq!(tr("tray.quit"), "Beenden");
        });
        with_test_locale(AppLocale::Es, || {
            assert_eq!(tr("tray.quit"), "Salir");
        });
        assert_eq!(tr("tray.quit"), "退出");
    }
}
