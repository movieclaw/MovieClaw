/**
 * 扩展运行时国际化（Popup、MV3 Service Worker 与 Node 单元测试共用）。
 *
 * 规范：
 * - 支持四语：简体中文（zh-Hans）、英语（en）、德语（de）、西班牙语（es）。
 * - 浏览器语言归一化：zh*（含 zh-TW/zh-HK 等）→ zh-Hans；de* → de；es* → es；其余 → en。
 * - zh-Hans 文案为唯一事实源，与重构前中文 UI 逐字一致。
 */

export type AppLocale = 'zh-Hans' | 'en' | 'de' | 'es';
export type LanguagePreference = AppLocale | 'auto';
export type MessageParams = Readonly<Record<string, string | number>>;

export const SUPPORTED_LOCALES: readonly AppLocale[] = ['zh-Hans', 'en', 'de', 'es'] as const;
export const LANGUAGE_PREFERENCES: readonly LanguagePreference[] = [
  'auto',
  'zh-Hans',
  'en',
  'de',
  'es',
] as const;

// i18n-ignore
export const LANGUAGE_AUTONYMS: Readonly<Record<AppLocale, string>> = {
  'zh-Hans': '简体中文', // i18n-ignore
  en: 'English', // i18n-ignore
  de: 'Deutsch', // i18n-ignore
  es: 'Español', // i18n-ignore
};

const ZH_HANS_MESSAGES = {
  'common.back': '返回',
  'popup.nav.settings': '设置',
  'popup.conn.checking': '检测中…',
  'popup.conn.unconfigured': '未配置',
  'popup.conn.connecting': '连接中…',
  'popup.conn.connected': '已连接',
  'popup.conn.disconnected': '后端未连接',
  'popup.site.loading': '读取中…',
  'popup.site.unsupportedPage': '不支持的页面',
  'popup.cookie.checking': '检测中…',
  'popup.cookie.siteUnsupported': '该站点不支持同步',
  'popup.cookie.permissionNeeded': '需要授权访问本站',
  'popup.cookie.readFailed': '读取失败',
  'popup.cookie.noneDetected': '未检测到 Cookie',
  'popup.cookie.readCountOne': '已读取 {count} 条 Cookie',
  'popup.cookie.readCountOther': '已读取 {count} 条 Cookie',
  'popup.cookie.readCountContainerOne': '已读取 {count} 条 Cookie（容器标签页）',
  'popup.cookie.readCountContainerOther': '已读取 {count} 条 Cookie（容器标签页）',
  'popup.action.syncNow': '立即同步',
  'popup.action.resync': '重新同步',
  'popup.action.syncing': '同步中…',
  'popup.action.goSettings': '去设置后端',
  'popup.action.grantCookieAccess': '允许读取本站 Cookie',
  'popup.hint.openOnSitePage': '请在站点网页上打开本扩展。',
  'popup.hint.configureFirst': '先在设置里填后端地址与令牌。',
  'popup.hint.siteNotInCatalog': 'MovieClaw 未收录该站点。',
  'popup.hint.grantFirstTime': '首次读取需授权，仅本站生效。',
  'popup.hint.signInSiteFirst': '可能尚未登录该站点，请先登录后再试。',
  'popup.hint.grantCancelled': '已取消授权，点按钮可再次尝试。',
  'popup.hint.grantFailed': '申请权限失败：{reason}',
  'popup.hint.syncingToMovieClaw': '正在同步到 MovieClaw…',
  'popup.settings.backendUrlLabel': '后端地址',
  'popup.settings.syncTokenLabel': '同步令牌',
  'popup.settings.syncTokenPlaceholder': '在后台「浏览器扩展」中生成后粘贴到这里',
  'popup.settings.autoSyncTitle': '自动同步',
  'popup.settings.autoSyncDesc': 'Cookie 变化时自动同步',
  'popup.settings.languageLabel': '界面语言',
  'popup.settings.languageAuto': '跟随浏览器',
  'popup.settings.saveAndConnect': '保存并连接',
  'popup.settings.errorEmptyUrl': '请填写后端地址',
  'popup.settings.errorInvalidUrl': '后端地址格式不正确，请以 http:// 或 https:// 开头',
  'popup.settings.errorEmptyToken': '请填写同步令牌',
  'popup.settings.connecting': '正在连接…',
  'popup.settings.permissionDenied': '未授权访问该地址',
  'popup.settings.savedAndConnected': '✓ 已连接并保存',
  'sync.status.syncedTo': '已同步到 {site}',
  'sync.error.noBackendPermission': '未授权访问后端地址，请到设置里重新保存',
  'sync.error.noCookies': '未读到 Cookie（可能尚未登录或已退出登录）',
  'sync.error.unknown': '未知错误',
  'sync.hint.failed': '同步失败：{reason}',
  'sync.hint.failedWithLastOk': '同步失败：{reason}（上次成功：{time}）',
  'sync.hint.syncedToAutoOn': '✓ 已同步到 {site}（{time}），后续自动保持最新。',
  'sync.hint.syncedToAutoOff': '✓ 已同步到 {site}（{time}），自动同步未开启。',
  'sync.hint.syncedAutoOn': '✓ 已同步（{time}），后续自动保持最新。',
  'sync.hint.syncedAutoOff': '✓ 已同步（{time}），自动同步未开启。',
  'sync.hint.backendConfiguredNotPushed': '后台已有该站点，但本扩展尚未推送过 Cookie。',
  'sync.hint.notSyncedYet': '尚未同步。',
  'sync.time.justNow': '刚刚 {clock}',
  'sync.time.minutesAgoOne': '{count} 分钟前 {clock}',
  'sync.time.minutesAgoOther': '{count} 分钟前 {clock}',
  'sync.time.hoursAgoOne': '{count} 小时前 {clock}',
  'sync.time.hoursAgoOther': '{count} 小时前 {clock}',
  'api.error.unreachable': '无法连接后端，请检查地址与服务',
  'api.error.httpFailed': '请求失败（HTTP {status}）',
} as const;

export type MessageKey = keyof typeof ZH_HANS_MESSAGES;

const EN_MESSAGES: Record<MessageKey, string> = {
  'common.back': 'Back',
  'popup.nav.settings': 'Settings',
  'popup.conn.checking': 'Checking…',
  'popup.conn.unconfigured': 'Not configured',
  'popup.conn.connecting': 'Connecting…',
  'popup.conn.connected': 'Connected',
  'popup.conn.disconnected': 'Backend disconnected',
  'popup.site.loading': 'Loading…',
  'popup.site.unsupportedPage': 'Unsupported page',
  'popup.cookie.checking': 'Checking…',
  'popup.cookie.siteUnsupported': 'Sync not supported for this site',
  'popup.cookie.permissionNeeded': 'Permission required for this site',
  'popup.cookie.readFailed': 'Failed to read cookies',
  'popup.cookie.noneDetected': 'No cookies found',
  'popup.cookie.readCountOne': 'Read {count} cookie',
  'popup.cookie.readCountOther': 'Read {count} cookies',
  'popup.cookie.readCountContainerOne': 'Read {count} cookie (container tab)',
  'popup.cookie.readCountContainerOther': 'Read {count} cookies (container tab)',
  'popup.action.syncNow': 'Sync now',
  'popup.action.resync': 'Resync',
  'popup.action.syncing': 'Syncing…',
  'popup.action.goSettings': 'Set up backend',
  'popup.action.grantCookieAccess': 'Allow reading cookies on this site',
  'popup.hint.openOnSitePage': 'Open this extension on a website tab.',
  'popup.hint.configureFirst': 'Enter the backend URL and sync token in settings first.',
  'popup.hint.siteNotInCatalog': 'This site is not supported by MovieClaw.',
  'popup.hint.grantFirstTime': 'One-time permission required, scoped to this site only.',
  'popup.hint.signInSiteFirst': 'You may not be signed in to this site yet. Sign in and try again.',
  'popup.hint.grantCancelled': 'Permission request canceled. Click the button to try again.',
  'popup.hint.grantFailed': 'Failed to request permission: {reason}',
  'popup.hint.syncingToMovieClaw': 'Syncing to MovieClaw…',
  'popup.settings.backendUrlLabel': 'Backend URL',
  'popup.settings.syncTokenLabel': 'Sync token',
  'popup.settings.syncTokenPlaceholder': 'Generate in MovieClaw under Browser extension and paste here',
  'popup.settings.autoSyncTitle': 'Auto-sync',
  'popup.settings.autoSyncDesc': 'Sync automatically when cookies change',
  'popup.settings.languageLabel': 'Language',
  'popup.settings.languageAuto': 'Follow browser',
  'popup.settings.saveAndConnect': 'Save and connect',
  'popup.settings.errorEmptyUrl': 'Enter the backend URL',
  'popup.settings.errorInvalidUrl': 'Invalid backend URL. Must start with http:// or https://',
  'popup.settings.errorEmptyToken': 'Enter the sync token',
  'popup.settings.connecting': 'Connecting…',
  'popup.settings.permissionDenied': 'Permission denied for this URL',
  'popup.settings.savedAndConnected': '✓ Connected and saved',
  'sync.status.syncedTo': 'Synced to {site}',
  'sync.error.noBackendPermission': 'Backend access not authorized. Save your settings again.',
  'sync.error.noCookies': 'No cookies found (you may not be signed in or your session expired)',
  'sync.error.unknown': 'Unknown error',
  'sync.hint.failed': 'Sync failed: {reason}',
  'sync.hint.failedWithLastOk': 'Sync failed: {reason} (last synced: {time})',
  'sync.hint.syncedToAutoOn': '✓ Synced to {site} ({time}), kept up to date automatically.',
  'sync.hint.syncedToAutoOff': '✓ Synced to {site} ({time}), auto-sync is off.',
  'sync.hint.syncedAutoOn': '✓ Synced ({time}), kept up to date automatically.',
  'sync.hint.syncedAutoOff': '✓ Synced ({time}), auto-sync is off.',
  'sync.hint.backendConfiguredNotPushed': 'This site exists in MovieClaw, but this extension has not pushed cookies yet.',
  'sync.hint.notSyncedYet': 'Not synced yet.',
  'sync.time.justNow': 'just now, {clock}',
  'sync.time.minutesAgoOne': '{count} min ago, {clock}',
  'sync.time.minutesAgoOther': '{count} min ago, {clock}',
  'sync.time.hoursAgoOne': '{count} hr ago, {clock}',
  'sync.time.hoursAgoOther': '{count} hr ago, {clock}',
  'api.error.unreachable': 'Cannot reach backend. Check the URL and make sure the server is running.',
  'api.error.httpFailed': 'Request failed (HTTP {status})',
};

const DE_MESSAGES: Record<MessageKey, string> = {
  'common.back': 'Zurück',
  'popup.nav.settings': 'Einstellungen',
  'popup.conn.checking': 'Wird geprüft …',
  'popup.conn.unconfigured': 'Nicht konfiguriert',
  'popup.conn.connecting': 'Verbinde …',
  'popup.conn.connected': 'Verbunden',
  'popup.conn.disconnected': 'Backend getrennt',
  'popup.site.loading': 'Wird geladen …',
  'popup.site.unsupportedPage': 'Nicht unterstützte Seite',
  'popup.cookie.checking': 'Wird geprüft …',
  'popup.cookie.siteUnsupported': 'Synchronisierung für diese Seite nicht unterstützt',
  'popup.cookie.permissionNeeded': 'Berechtigung für diese Seite erforderlich',
  'popup.cookie.readFailed': 'Auslesen fehlgeschlagen',
  'popup.cookie.noneDetected': 'Keine Cookies gefunden',
  'popup.cookie.readCountOne': '{count} Cookie gelesen',
  'popup.cookie.readCountOther': '{count} Cookies gelesen',
  'popup.cookie.readCountContainerOne': '{count} Cookie gelesen (Container-Tab)',
  'popup.cookie.readCountContainerOther': '{count} Cookies gelesen (Container-Tab)',
  'popup.action.syncNow': 'Jetzt synchronisieren',
  'popup.action.resync': 'Erneut synchronisieren',
  'popup.action.syncing': 'Synchronisiere …',
  'popup.action.goSettings': 'Backend einrichten',
  'popup.action.grantCookieAccess': 'Cookie-Zugriff für diese Seite erlauben',
  'popup.hint.openOnSitePage': 'Öffne diese Erweiterung auf einer Webseite.',
  'popup.hint.configureFirst': 'Trage zuerst Backend-Adresse und Sync-Token in den Einstellungen ein.',
  'popup.hint.siteNotInCatalog': 'Diese Seite wird von MovieClaw nicht unterstützt.',
  'popup.hint.grantFirstTime': 'Einmalige Berechtigung erforderlich, gilt nur für diese Seite.',
  'popup.hint.signInSiteFirst': 'Du bist auf dieser Seite möglicherweise noch nicht angemeldet. Bitte melde dich an und versuche es erneut.',
  'popup.hint.grantCancelled': 'Berechtigung abgebrochen. Klicke auf die Schaltfläche, um es erneut zu versuchen.',
  'popup.hint.grantFailed': 'Berechtigungsanfrage fehlgeschlagen: {reason}',
  'popup.hint.syncingToMovieClaw': 'Synchronisiere mit MovieClaw …',
  'popup.settings.backendUrlLabel': 'Backend-Adresse',
  'popup.settings.syncTokenLabel': 'Sync-Token',
  'popup.settings.syncTokenPlaceholder': 'In MovieClaw unter „Browser-Erweiterung“ erzeugen und hier einfügen',
  'popup.settings.autoSyncTitle': 'Automatische Synchronisierung',
  'popup.settings.autoSyncDesc': 'Bei Cookie-Änderungen automatisch synchronisieren',
  'popup.settings.languageLabel': 'Sprache',
  'popup.settings.languageAuto': 'Wie Browser',
  'popup.settings.saveAndConnect': 'Speichern und verbinden',
  'popup.settings.errorEmptyUrl': 'Bitte gib die Backend-Adresse ein',
  'popup.settings.errorInvalidUrl': 'Ungültige Backend-Adresse. Muss mit http:// oder https:// beginnen',
  'popup.settings.errorEmptyToken': 'Bitte gib das Sync-Token ein',
  'popup.settings.connecting': 'Verbinde …',
  'popup.settings.permissionDenied': 'Zugriff auf diese Adresse nicht erlaubt',
  'popup.settings.savedAndConnected': '✓ Verbunden und gespeichert',
  'sync.status.syncedTo': 'Mit {site} synchronisiert',
  'sync.error.noBackendPermission': 'Kein Zugriff auf die Backend-Adresse. Bitte speichere die Einstellungen erneut.',
  'sync.error.noCookies': 'Keine Cookies gefunden (möglicherweise nicht angemeldet oder bereits abgemeldet)',
  'sync.error.unknown': 'Unbekannter Fehler',
  'sync.hint.failed': 'Synchronisierung fehlgeschlagen: {reason}',
  'sync.hint.failedWithLastOk': 'Synchronisierung fehlgeschlagen: {reason} (zuletzt erfolgreich: {time})',
  'sync.hint.syncedToAutoOn': '✓ Mit {site} synchronisiert ({time}), wird automatisch aktuell gehalten.',
  'sync.hint.syncedToAutoOff': '✓ Mit {site} synchronisiert ({time}), automatische Synchronisierung ist aus.',
  'sync.hint.syncedAutoOn': '✓ Synchronisiert ({time}), wird automatisch aktuell gehalten.',
  'sync.hint.syncedAutoOff': '✓ Synchronisiert ({time}), automatische Synchronisierung ist aus.',
  'sync.hint.backendConfiguredNotPushed': 'Diese Seite ist in MovieClaw vorhanden, aber diese Erweiterung hat noch keine Cookies übertragen.',
  'sync.hint.notSyncedYet': 'Noch nicht synchronisiert.',
  'sync.time.justNow': 'gerade eben, {clock}',
  'sync.time.minutesAgoOne': 'vor {count} Min., {clock}',
  'sync.time.minutesAgoOther': 'vor {count} Min., {clock}',
  'sync.time.hoursAgoOne': 'vor {count} Std., {clock}',
  'sync.time.hoursAgoOther': 'vor {count} Std., {clock}',
  'api.error.unreachable': 'Backend nicht erreichbar. Bitte prüfe Adresse und Dienst.',
  'api.error.httpFailed': 'Anfrage fehlgeschlagen (HTTP {status})',
};

const ES_MESSAGES: Record<MessageKey, string> = {
  'common.back': 'Volver',
  'popup.nav.settings': 'Ajustes',
  'popup.conn.checking': 'Comprobando…',
  'popup.conn.unconfigured': 'Sin configurar',
  'popup.conn.connecting': 'Conectando…',
  'popup.conn.connected': 'Conectado',
  'popup.conn.disconnected': 'Backend desconectado',
  'popup.site.loading': 'Cargando…',
  'popup.site.unsupportedPage': 'Página no compatible',
  'popup.cookie.checking': 'Comprobando…',
  'popup.cookie.siteUnsupported': 'Este sitio no admite sincronización',
  'popup.cookie.permissionNeeded': 'Se requiere permiso para este sitio',
  'popup.cookie.readFailed': 'Error al leer las cookies',
  'popup.cookie.noneDetected': 'No se detectaron cookies',
  'popup.cookie.readCountOne': '{count} cookie leída',
  'popup.cookie.readCountOther': '{count} cookies leídas',
  'popup.cookie.readCountContainerOne': '{count} cookie leída (pestaña contenedora)',
  'popup.cookie.readCountContainerOther': '{count} cookies leídas (pestaña contenedora)',
  'popup.action.syncNow': 'Sincronizar ahora',
  'popup.action.resync': 'Volver a sincronizar',
  'popup.action.syncing': 'Sincronizando…',
  'popup.action.goSettings': 'Configurar backend',
  'popup.action.grantCookieAccess': 'Permitir leer cookies de este sitio',
  'popup.hint.openOnSitePage': 'Abre esta extensión en la pestaña de un sitio web.',
  'popup.hint.configureFirst': 'Introduce primero la URL del backend y el token en los ajustes.',
  'popup.hint.siteNotInCatalog': 'MovieClaw no incluye este sitio.',
  'popup.hint.grantFirstTime': 'Se requiere permiso la primera vez, solo para este sitio.',
  'popup.hint.signInSiteFirst': 'Es posible que aún no hayas iniciado sesión en este sitio. Inicia sesión e inténtalo de nuevo.',
  'popup.hint.grantCancelled': 'Permiso cancelado. Haz clic en el botón para intentarlo de nuevo.',
  'popup.hint.grantFailed': 'Error al solicitar permiso: {reason}',
  'popup.hint.syncingToMovieClaw': 'Sincronizando con MovieClaw…',
  'popup.settings.backendUrlLabel': 'URL del backend',
  'popup.settings.syncTokenLabel': 'Token de sincronización',
  'popup.settings.syncTokenPlaceholder': 'Genéralo en «Extensión del navegador» de MovieClaw y pégalo aquí',
  'popup.settings.autoSyncTitle': 'Sincronización automática',
  'popup.settings.autoSyncDesc': 'Sincronizar automáticamente cuando cambien las cookies',
  'popup.settings.languageLabel': 'Idioma',
  'popup.settings.languageAuto': 'Seguir al navegador',
  'popup.settings.saveAndConnect': 'Guardar y conectar',
  'popup.settings.errorEmptyUrl': 'Introduce la URL del backend',
  'popup.settings.errorInvalidUrl': 'Formato de URL no válido. Debe comenzar por http:// o https://',
  'popup.settings.errorEmptyToken': 'Introduce el token de sincronización',
  'popup.settings.connecting': 'Conectando…',
  'popup.settings.permissionDenied': 'Permiso denegado para esta dirección',
  'popup.settings.savedAndConnected': '✓ Conectado y guardado',
  'sync.status.syncedTo': 'Sincronizado con {site}',
  'sync.error.noBackendPermission': 'Acceso al backend no autorizado. Vuelve a guardar los ajustes.',
  'sync.error.noCookies': 'No se encontraron cookies (puede que no hayas iniciado sesión o que hayas cerrado sesión)',
  'sync.error.unknown': 'Error desconocido',
  'sync.hint.failed': 'Error de sincronización: {reason}',
  'sync.hint.failedWithLastOk': 'Error de sincronización: {reason} (última sincronización: {time})',
  'sync.hint.syncedToAutoOn': '✓ Sincronizado con {site} ({time}), se mantendrá al día automáticamente.',
  'sync.hint.syncedToAutoOff': '✓ Sincronizado con {site} ({time}), la sincronización automática está desactivada.',
  'sync.hint.syncedAutoOn': '✓ Sincronizado ({time}), se mantendrá al día automáticamente.',
  'sync.hint.syncedAutoOff': '✓ Sincronizado ({time}), la sincronización automática está desactivada.',
  'sync.hint.backendConfiguredNotPushed': 'Este sitio ya existe en MovieClaw, pero esta extensión aún no ha enviado cookies.',
  'sync.hint.notSyncedYet': 'Aún no sincronizado.',
  'sync.time.justNow': 'justo ahora, {clock}',
  'sync.time.minutesAgoOne': 'hace {count} min, {clock}',
  'sync.time.minutesAgoOther': 'hace {count} min, {clock}',
  'sync.time.hoursAgoOne': 'hace {count} h, {clock}',
  'sync.time.hoursAgoOther': 'hace {count} h, {clock}',
  'api.error.unreachable': 'No se puede conectar con el backend. Comprueba la dirección y el servicio.',
  'api.error.httpFailed': 'Error en la solicitud (HTTP {status})',
};

export const MESSAGES: Readonly<Record<AppLocale, Readonly<Record<MessageKey, string>>>> = {
  'zh-Hans': ZH_HANS_MESSAGES,
  en: EN_MESSAGES,
  de: DE_MESSAGES,
  es: ES_MESSAGES,
};

export function isAppLocale(value: unknown): value is AppLocale {
  return typeof value === 'string' && (SUPPORTED_LOCALES as readonly string[]).includes(value);
}

export function normalizeLanguagePreference(value: unknown): LanguagePreference {
  if (value === 'auto') return 'auto';
  if (isAppLocale(value)) return value;
  return 'auto';
}

export function isMessageKey(key: unknown): key is MessageKey {
  return typeof key === 'string' && Object.prototype.hasOwnProperty.call(ZH_HANS_MESSAGES, key);
}

/**
 * 将浏览器/系统语言标签归一化为受支持的四语之一：
 * zh*（含 zh-TW、zh-HK、zh_CN 等）→ zh-Hans；de* → de；es* → es；其余 → en。
 */
export function normalizeLocale(raw?: string | null): AppLocale {
  if (!raw || typeof raw !== 'string') return 'en';
  const primary = raw.trim().toLowerCase().replace(/_/g, '-').split('-')[0];
  if (primary === 'zh') return 'zh-Hans';
  if (primary === 'de') return 'de';
  if (primary === 'es') return 'es';
  return 'en';
}

/** 读取当前运行环境的浏览器 UI 语言（Popup / MV3 Service Worker / Node 测试均安全）。 */
export function detectBrowserLocale(): AppLocale {
  const chromeLang =
    typeof chrome !== 'undefined' ? chrome?.i18n?.getUILanguage?.() : undefined;
  const navLang =
    typeof navigator !== 'undefined' ? navigator?.language : undefined;
  return normalizeLocale(chromeLang || navLang);
}

/** 由用户偏好（'auto' 或指定语言）解析出最终生效语言。 */
export function resolveLocale(
  preference?: LanguagePreference | null,
  browserLanguage?: string | null,
): AppLocale {
  if (preference && isAppLocale(preference)) return preference;
  if (browserLanguage !== undefined && browserLanguage !== null) {
    return normalizeLocale(browserLanguage);
  }
  return detectBrowserLocale();
}

let activeLocale: AppLocale | null = null;

/** 设置当前上下文的生效语言（根据用户偏好解析）。 */
export function setLocale(preference?: LanguagePreference | null): AppLocale {
  activeLocale = resolveLocale(preference);
  return activeLocale;
}

/** 重置显式设置的语言状态（恢复每次动态探测浏览器语言，便于测试）。 */
export function resetLocale(): void {
  activeLocale = null;
}

/** 获取当前上下文的生效语言。 */
export function getLocale(): AppLocale {
  return activeLocale ?? detectBrowserLocale();
}

/** 按键名翻译并替换 `{name}` 占位符。 */
export function t(key: MessageKey, params?: MessageParams, locale?: AppLocale): string {
  const target = locale ?? getLocale();
  const catalog = MESSAGES[target] ?? MESSAGES.en;
  const template = catalog[key] ?? MESSAGES.en[key] ?? key;
  if (!params) return template;
  return template.replace(/\{([A-Za-z0-9_]+)\}/g, (match, name: string) =>
    Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : match,
  );
}

/**
 * 携带国际化键与参数的错误对象：
 * - `message` 已按构造时有效语言格式化；
 * - `key` / `params` 可落库到 `SyncState`（errorKey / errorParams），切换语言时无损重新渲染。
 */
export class I18nError extends Error {
  readonly key: MessageKey;
  readonly params?: MessageParams;

  constructor(key: MessageKey, params?: MessageParams, locale?: AppLocale) {
    super(t(key, params, locale));
    this.name = 'I18nError';
    this.key = key;
    this.params = params;
  }
}

export interface I18nDomElement {
  textContent: string | null;
  placeholder?: string;
  dataset: Record<string, string | undefined>;
  setAttribute(name: string, value: string): void;
}

export interface I18nDomRoot {
  documentElement?: { lang: string };
  querySelectorAll(selector: string): Iterable<I18nDomElement>;
}

/** 将静态 DOM 上的 `data-i18n*` 属性与 `<html lang>` 同步为目标语言。 */
export function applyI18nToDom(root: I18nDomRoot, locale?: AppLocale): AppLocale {
  const effective = locale ?? getLocale();
  if (root.documentElement) {
    root.documentElement.lang = effective;
  }
  for (const el of root.querySelectorAll('[data-i18n]')) {
    const key = el.dataset.i18n;
    if (isMessageKey(key)) el.textContent = t(key, undefined, effective);
  }
  for (const el of root.querySelectorAll('[data-i18n-placeholder]')) {
    const key = el.dataset.i18nPlaceholder;
    if (isMessageKey(key) && 'placeholder' in el) {
      el.placeholder = t(key, undefined, effective);
    }
  }
  for (const el of root.querySelectorAll('[data-i18n-aria-label]')) {
    const key = el.dataset.i18nAriaLabel;
    if (isMessageKey(key)) {
      el.setAttribute('aria-label', t(key, undefined, effective));
    }
  }
  return effective;
}
