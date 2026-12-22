/**
 * 扩展国际化单元测试与端到端场景测试：
 * - WebExtension `_locales` 清单元数据校验（含 zh_TW === zh_CN）
 * - 四语词表完整性、占位符一致性、零中文/全角标点残留校验
 * - 浏览器语言协商（zh-CN, zh-TW, en-US, de-DE, es-419, fr-FR -> en）
 * - t() 插值、DOM data-i18n 绑定、popup/index.html 键名完整性
 * - 本地真实 HTTP 服务 + 模拟 chrome.* 环境的端到端同步、Accept-Language 注入与语言切换重译
 */

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import path from 'node:path';
import { afterEach, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { api } from './api.ts';
import {
  type BackendConfig,
  loadConfig,
  loadManagedSites,
  loadSyncState,
  saveConfig,
  saveLanguagePreference,
} from './config.ts';
import {
  type AppLocale,
  type I18nDomElement,
  LANGUAGE_AUTONYMS,
  MESSAGES,
  type MessageKey,
  SUPPORTED_LOCALES,
  applyI18nToDom,
  detectBrowserLocale,
  isMessageKey,
  normalizeLanguagePreference,
  normalizeLocale,
  resetLocale,
  resolveLocale,
  setLocale,
  t,
} from './i18n.ts';
import {
  formatCookieCountStatus,
  formatPushTime,
  formatSyncStateHint,
  syncActionLabel,
} from './sync-logic.ts';
import { syncSiteCookies } from './sync.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const EXT_ROOT = path.resolve(__dirname, '..');

/** 匹配任何汉字或常见中文全角标点，确保非中文词表零中文残留 */
const CJK_LEAK_RE = /[\p{Script=Han}，。！？；：「」『』【】（）]/u;

const originalChrome = (globalThis as { chrome?: unknown }).chrome;

afterEach(() => {
  resetLocale();
  if (originalChrome === undefined) {
    delete (globalThis as { chrome?: unknown }).chrome;
  } else {
    (globalThis as { chrome?: unknown }).chrome = originalChrome;
  }
});

/** 构造一套内存版 chrome.* API，供配置持久化、权限、Cookie 读取与后台同步端到端验证使用 */
function installMockChrome(options?: {
  uiLanguage?: string;
  grantedOrigins?: string[];
  cookies?: Array<{ name: string; value: string; storeId?: string }>;
}) {
  const storageData: Record<string, unknown> = {};
  let uiLanguage = options?.uiLanguage ?? 'en-US';
  const granted = new Set<string>(options?.grantedOrigins ?? []);
  let cookies = [...(options?.cookies ?? [])];

  const chromeMock = {
    i18n: {
      getUILanguage: () => uiLanguage,
    },
    storage: {
      local: {
        async get(key: string) {
          return Object.prototype.hasOwnProperty.call(storageData, key)
            ? { [key]: structuredClone(storageData[key]) }
            : {};
        },
        async set(items: Record<string, unknown>) {
          for (const [k, v] of Object.entries(items)) {
            storageData[k] = structuredClone(v);
          }
        },
        async remove(key: string) {
          delete storageData[key];
        },
      },
    },
    permissions: {
      async contains({ origins }: { origins?: string[] }) {
        return (origins ?? []).every((o) => granted.has(o));
      },
      async request({ origins }: { origins?: string[] }) {
        for (const o of origins ?? []) granted.add(o);
        return true;
      },
    },
    cookies: {
      async getAll(query: { url: string; storeId?: string }) {
        return cookies.filter((c) => !query.storeId || !c.storeId || c.storeId === query.storeId);
      },
    },
  };

  (globalThis as { chrome?: unknown }).chrome = chromeMock;

  return {
    storageData,
    setUiLanguage(lang: string) {
      uiLanguage = lang;
    },
    setCookies(next: Array<{ name: string; value: string; storeId?: string }>) {
      cookies = [...next];
    },
    grantOrigin(pattern: string) {
      granted.add(pattern);
    },
    revokeOrigin(pattern: string) {
      granted.delete(pattern);
    },
  };
}

test('WebExtension _locales 清单文件齐全、键名合法、zh_TW 与 zh_CN 完全一致且无中文泄露', async () => {
  const dirs = ['en', 'zh_CN', 'zh_TW', 'de', 'es'] as const;
  const loaded: Record<string, Record<string, { message: string }>> = {};

  for (const dir of dirs) {
    const file = path.join(EXT_ROOT, 'public', '_locales', dir, 'messages.json');
    const raw = await readFile(file, 'utf8');
    const parsed = JSON.parse(raw) as Record<string, { message: string }>;
    loaded[dir] = parsed;

    for (const [key, entry] of Object.entries(parsed)) {
      assert.match(key, /^[A-Za-z0-9_]+$/, `${dir} message key "${key}" must match [A-Za-z0-9_]`);
      assert.equal(typeof entry?.message, 'string');
      assert.ok(entry.message.length > 0, `${dir}.${key} must be non-empty`);
    }
    assert.equal(parsed.extName?.message, 'MovieClaw');
    assert.ok(
      parsed.extDescription.message.length <= 132,
      `${dir}.extDescription exceeds 132 chars (${parsed.extDescription.message.length})`,
    );
  }

  // MovieClaw D5 规则：繁体中文浏览器解析到简体中文，避免回退英文
  assert.deepEqual(loaded.zh_TW, loaded.zh_CN);
  assert.equal(
    loaded.zh_CN.extDescription.message,
    '读取当前站点的 Cookie 并同步到 MovieClaw 主程序，用于站点模拟访问。',
  );

  for (const nonZh of ['en', 'de', 'es'] as const) {
    for (const [key, entry] of Object.entries(loaded[nonZh])) {
      assert.equal(
        CJK_LEAK_RE.test(entry.message),
        false,
        `_locales/${nonZh}/messages.json key "${key}" leaked CJK chars: ${entry.message}`,
      );
    }
  }
});

test('四语运行时词表键集合一致、占位符一致、en/de/es 零中文残留且语言自称符合规范', () => {
  assert.deepEqual(SUPPORTED_LOCALES, ['zh-Hans', 'en', 'de', 'es']);
  assert.equal(LANGUAGE_AUTONYMS['zh-Hans'], '简体中文');
  assert.equal(LANGUAGE_AUTONYMS.en, 'English');
  assert.equal(LANGUAGE_AUTONYMS.de, 'Deutsch');
  assert.equal(LANGUAGE_AUTONYMS.es, 'Español');

  const zhKeys = Object.keys(MESSAGES['zh-Hans']).sort() as MessageKey[];
  assert.ok(zhKeys.length >= 50);

  const extractPlaceholders = (s: string) =>
    [...s.matchAll(/\{([A-Za-z0-9_]+)\}/g)].map((m) => m[1]).sort();

  for (const locale of SUPPORTED_LOCALES) {
    const keys = Object.keys(MESSAGES[locale]).sort();
    assert.deepEqual(keys, zhKeys, `Key mismatch in locale ${locale}`);

    for (const key of zhKeys) {
      const msg = MESSAGES[locale][key];
      assert.ok(msg.length > 0, `Empty message for ${locale}:${key}`);
      assert.deepEqual(
        extractPlaceholders(msg),
        extractPlaceholders(MESSAGES['zh-Hans'][key]),
        `Placeholder mismatch for ${locale}:${key}`,
      );
      if (locale !== 'zh-Hans') {
        assert.equal(
          CJK_LEAK_RE.test(msg),
          false,
          `Catalog "${locale}" key "${key}" leaked CJK characters: "${msg}"`,
        );
      }
    }
  }

  // 核心术语表（docs/i18n/glossary.md）一致性校验
  assert.equal(t('popup.settings.languageAuto', undefined, 'zh-Hans'), '跟随浏览器');
  assert.equal(t('popup.settings.languageAuto', undefined, 'en'), 'Follow browser');
  assert.equal(t('popup.settings.languageAuto', undefined, 'de'), 'Wie Browser');
  assert.equal(t('popup.settings.languageAuto', undefined, 'es'), 'Seguir al navegador');

  assert.equal(t('common.back', undefined, 'zh-Hans'), '返回');
  assert.equal(t('common.back', undefined, 'en'), 'Back');
  assert.equal(t('common.back', undefined, 'de'), 'Zurück');
  assert.equal(t('common.back', undefined, 'es'), 'Volver');
});

test('浏览器语言归一化与偏好解析（zh-CN, zh-TW, en-US, de-DE, es-419, fr-FR -> en）', () => {
  assert.equal(normalizeLocale('zh-CN'), 'zh-Hans');
  assert.equal(normalizeLocale('zh_CN'), 'zh-Hans');
  assert.equal(normalizeLocale('zh-TW'), 'zh-Hans');
  assert.equal(normalizeLocale('zh_TW'), 'zh-Hans');
  assert.equal(normalizeLocale('zh-HK'), 'zh-Hans');
  assert.equal(normalizeLocale('zh-Hant'), 'zh-Hans');
  assert.equal(normalizeLocale('zh-Hans'), 'zh-Hans');
  assert.equal(normalizeLocale('en-US'), 'en');
  assert.equal(normalizeLocale('en-GB'), 'en');
  assert.equal(normalizeLocale('de-DE'), 'de');
  assert.equal(normalizeLocale('de-AT'), 'de');
  assert.equal(normalizeLocale('es-419'), 'es');
  assert.equal(normalizeLocale('es-ES'), 'es');
  assert.equal(normalizeLocale('fr-FR'), 'en');
  assert.equal(normalizeLocale('ja-JP'), 'en');
  assert.equal(normalizeLocale('est'), 'en'); // 爱沙尼亚语不应误判为 es
  assert.equal(normalizeLocale(''), 'en');
  assert.equal(normalizeLocale(undefined), 'en');

  assert.equal(normalizeLanguagePreference('de'), 'de');
  assert.equal(normalizeLanguagePreference('auto'), 'auto');
  assert.equal(normalizeLanguagePreference('invalid'), 'auto');

  const env = installMockChrome({ uiLanguage: 'zh-TW' });
  assert.equal(detectBrowserLocale(), 'zh-Hans');
  assert.equal(resolveLocale('auto'), 'zh-Hans');
  assert.equal(resolveLocale(undefined), 'zh-Hans');
  assert.equal(resolveLocale('de'), 'de');

  env.setUiLanguage('es-419');
  assert.equal(detectBrowserLocale(), 'es');
  assert.equal(setLocale('auto'), 'es');
  assert.equal(t('popup.conn.connected'), 'Conectado');

  env.setUiLanguage('fr-FR');
  assert.equal(setLocale('auto'), 'en');
  assert.equal(t('popup.conn.connected'), 'Connected');
});

test('t() 插值、syncActionLabel、formatPushTime 与 Cookie 计数在四语下渲染准确', () => {
  const expectedHttp502: Record<AppLocale, string> = {
    'zh-Hans': '请求失败（HTTP 502）',
    en: 'Request failed (HTTP 502)',
    de: 'Anfrage fehlgeschlagen (HTTP 502)',
    es: 'Error en la solicitud (HTTP 502)',
  };
  for (const locale of SUPPORTED_LOCALES) {
    assert.equal(t('api.error.httpFailed', { status: 502 }, locale), expectedHttp502[locale]);
  }

  assert.equal(syncActionLabel(undefined, 'zh-Hans'), '立即同步');
  assert.equal(syncActionLabel({ ok: true, at: 100 }, 'zh-Hans'), '重新同步');
  assert.equal(syncActionLabel(undefined, 'en'), 'Sync now');
  assert.equal(syncActionLabel({ ok: true, at: 100 }, 'en'), 'Resync');
  assert.equal(syncActionLabel(undefined, 'de'), 'Jetzt synchronisieren');
  assert.equal(syncActionLabel({ ok: true, at: 100 }, 'de'), 'Erneut synchronisieren');
  assert.equal(syncActionLabel(undefined, 'es'), 'Sincronizar ahora');
  assert.equal(syncActionLabel({ ok: true, at: 100 }, 'es'), 'Volver a sincronizar');

  // 构造本地时间 2026-05-10 14:05:00
  const base = new Date(2026, 4, 10, 14, 5, 0).getTime();
  assert.equal(formatPushTime(base, base + 10_000, 'zh-Hans'), '刚刚 14:05');
  assert.equal(formatPushTime(base, base + 10_000, 'en'), 'just now, 14:05');
  assert.equal(formatPushTime(base, base + 10_000, 'de'), 'gerade eben, 14:05');
  assert.equal(formatPushTime(base, base + 10_000, 'es'), 'justo ahora, 14:05');

  assert.equal(formatPushTime(base, base + 5 * 60_000, 'zh-Hans'), '5 分钟前 14:05');
  assert.equal(formatPushTime(base, base + 5 * 60_000, 'en'), '5 min ago, 14:05');
  assert.equal(formatPushTime(base, base + 5 * 60_000, 'de'), 'vor 5 Min., 14:05');
  assert.equal(formatPushTime(base, base + 5 * 60_000, 'es'), 'hace 5 min, 14:05');

  assert.equal(formatPushTime(base, base + 3 * 3600_000, 'zh-Hans'), '3 小时前 14:05');
  assert.equal(formatPushTime(base, base + 3 * 3600_000, 'en'), '3 hr ago, 14:05');
  assert.equal(formatPushTime(base, base + 3 * 3600_000, 'de'), 'vor 3 Std., 14:05');
  assert.equal(formatPushTime(base, base + 3 * 3600_000, 'es'), 'hace 3 h, 14:05');

  assert.equal(formatPushTime(base, base + 25 * 3600_000, 'de'), '2026-05-10 14:05');

  // 单复数与容器标签页
  assert.equal(formatCookieCountStatus(1, false, 'zh-Hans'), '已读取 1 条 Cookie');
  assert.equal(formatCookieCountStatus(3, true, 'zh-Hans'), '已读取 3 条 Cookie（容器标签页）');
  assert.equal(formatCookieCountStatus(1, false, 'en'), 'Read 1 cookie');
  assert.equal(formatCookieCountStatus(3, true, 'en'), 'Read 3 cookies (container tab)');
  assert.equal(formatCookieCountStatus(1, false, 'de'), '1 Cookie gelesen');
  assert.equal(formatCookieCountStatus(3, true, 'de'), '3 Cookies gelesen (Container-Tab)');
  assert.equal(formatCookieCountStatus(1, false, 'es'), '1 cookie leída');
  assert.equal(formatCookieCountStatus(3, true, 'es'), '3 cookies leídas (pestaña contenedora)');
});

test('popup/index.html 中所有 data-i18n* 绑定键均合法，且 applyI18nToDom 动态切换 html[lang] 与属性', async () => {
  const html = await readFile(path.join(EXT_ROOT, 'entrypoints', 'popup', 'index.html'), 'utf8');

  // 校验语言选择器及 5 个选项存在于设置面板
  assert.match(html, /id="language-select"/);
  for (const val of ['auto', 'zh-Hans', 'en', 'de', 'es']) {
    assert.match(html, new RegExp(`<option\\s+value="${val}"`));
  }

  const attrMatches = [
    ...html.matchAll(/data-i18n(?:-(placeholder|aria-label))?="([^"]+)"/g),
  ];
  assert.ok(attrMatches.length >= 12);

  const elements: Array<I18nDomElement & { attrs: Record<string, string> }> = [];
  for (const [, kind, key] of attrMatches) {
    assert.ok(isMessageKey(key), `Unknown i18n key "${key}" in popup/index.html`);
    const dataset: Record<string, string | undefined> = {};
    if (!kind) dataset.i18n = key;
    else if (kind === 'placeholder') dataset.i18nPlaceholder = key;
    else if (kind === 'aria-label') dataset.i18nAriaLabel = key;
    elements.push({
      textContent: '',
      placeholder: '',
      dataset,
      attrs: {},
      setAttribute(name: string, value: string) {
        this.attrs[name] = value;
      },
    });
  }

  const mockDoc = {
    documentElement: { lang: 'en' },
    querySelectorAll(selector: string) {
      if (selector === '[data-i18n]') return elements.filter((e) => e.dataset.i18n);
      if (selector === '[data-i18n-placeholder]') {
        return elements.filter((e) => e.dataset.i18nPlaceholder);
      }
      if (selector === '[data-i18n-aria-label]') {
        return elements.filter((e) => e.dataset.i18nAriaLabel);
      }
      return [];
    },
  };

  for (const locale of SUPPORTED_LOCALES) {
    applyI18nToDom(mockDoc, locale);
    assert.equal(mockDoc.documentElement.lang, locale);
    for (const el of elements) {
      if (el.dataset.i18n) {
        assert.equal(el.textContent, t(el.dataset.i18n as MessageKey, undefined, locale));
      }
      if (el.dataset.i18nPlaceholder) {
        assert.equal(
          el.placeholder,
          t(el.dataset.i18nPlaceholder as MessageKey, undefined, locale),
        );
      }
      if (el.dataset.i18nAriaLabel) {
        assert.equal(
          el.attrs['aria-label'],
          t(el.dataset.i18nAriaLabel as MessageKey, undefined, locale),
        );
      }
    }
  }
});

test('端到端场景：本地 HTTP 服务验证 Accept-Language 请求头注入、Cookie 同步与切换语言后 SyncState 无损重译', async () => {
  const receivedHeaders: Array<{ path: string; acceptLanguage: string | undefined; auth: string | undefined }> = [];
  let nextMode: 'ok' | 'localized-401' | 'raw-503' = 'ok';

  const serverErrorByLang: Record<string, string> = {
    'zh-Hans': '同步令牌无效',
    en: 'Invalid sync token',
    de: 'Ungültiges Sync-Token',
    es: 'Token de sincronización no válido',
  };

  const server = http.createServer((req, res) => {
    const lang = req.headers['accept-language'];
    receivedHeaders.push({
      path: req.url ?? '',
      acceptLanguage: Array.isArray(lang) ? lang[0] : lang,
      auth: req.headers.authorization,
    });

    // 读取完请求体再响应
    req.resume();
    req.on('end', () => {
      if (nextMode === 'raw-503') {
        res.writeHead(503, { 'Content-Type': 'text/plain' });
        res.end('Service Unavailable');
        return;
      }
      if (nextMode === 'localized-401') {
        const msg = serverErrorByLang[lang ?? 'en'] ?? serverErrorByLang.en;
        res.writeHead(401, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ success: false, code: 'INVALID_TOKEN', message: msg }));
        return;
      }
      if (req.url === '/api/v1/extension/ping') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ success: true, data: { ok: true, app_name: 'MovieClaw' } }));
        return;
      }
      if (req.url === '/api/v1/extension/cookies') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(
          JSON.stringify({
            success: true,
            data: {
              site_id: 'mteam',
              display_name: 'M-Team',
              domain: 'm-team.cc',
              status: 'active',
              usable: true,
            },
          }),
        );
        return;
      }
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ success: true, data: [] }));
    });
  });

  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address() as AddressInfo;
  const backendUrl = `http://127.0.0.1:${port}`;

  try {
    const env = installMockChrome({
      uiLanguage: 'zh-TW',
      grantedOrigins: ['http://127.0.0.1/*'],
      cookies: [
        { name: 'uid', value: '1001' },
        { name: 'pass', value: 'secret' },
      ],
    });

    // 1) 用户首次保存配置（language 默认为 auto，浏览器为 zh-TW → 归一化为 zh-Hans）
    await saveConfig({
      backendUrl,
      syncToken: 'tok_test_123',
      autoSyncEnabled: true,
    });
    let cfg: BackendConfig = await loadConfig();
    assert.equal(cfg.language, 'auto');

    await api.ping(cfg);
    assert.equal(receivedHeaders.at(-1)?.acceptLanguage, 'zh-Hans');
    assert.equal(receivedHeaders.at(-1)?.auth, 'Bearer tok_test_123');

    // 2) 用户在弹窗切换语言为 Deutsch / Español，立即落库并在请求头携带对应 Accept-Language
    cfg = await saveLanguagePreference('de');
    assert.equal((await loadConfig()).language, 'de');
    await api.ping(cfg);
    assert.equal(receivedHeaders.at(-1)?.acceptLanguage, 'de');

    cfg = await saveLanguagePreference('es');
    nextMode = 'localized-401';
    await assert.rejects(
      () => api.listSites(cfg),
      (err: Error) => {
        assert.equal(err.message, 'Token de sincronización no válido');
        return true;
      },
    );
    assert.equal(receivedHeaders.at(-1)?.acceptLanguage, 'es');

    // 3) 首次在中文环境下成功同步站点 Cookie，验证存储状态可在四语间即时切换重绘
    nextMode = 'ok';
    cfg = await saveLanguagePreference('zh-Hans');
    const target = {
      domain: 'm-team.cc',
      host: 'kp.m-team.cc',
      url: 'https://kp.m-team.cc/',
    };
    const outcome = await syncSiteCookies(cfg, target);
    assert.equal(outcome.displayName, 'M-Team');
    assert.equal(outcome.cookieCount, 2);
    assert.equal((await loadManagedSites())['m-team.cc']?.siteId, 'mteam');

    let storedState = (await loadSyncState())['m-team.cc'];
    assert.equal(storedState.ok, true);
    assert.equal(storedState.siteName, 'M-Team');

    const checkNow = outcome.at + 10_000;
    const okZh = formatSyncStateHint({
      state: storedState,
      autoSyncEnabled: true,
      now: checkNow,
      locale: 'zh-Hans',
    });
    assert.match(okZh.text, /^✓ 已同步到 M-Team（刚刚 \d{2}:\d{2}），后续自动保持最新。$/);

    for (const locale of ['en', 'de', 'es'] as const) {
      const okLocalized = formatSyncStateHint({
        state: storedState,
        autoSyncEnabled: true,
        now: checkNow,
        locale,
      });
      assert.equal(okLocalized.kind, 'ok');
      assert.ok(okLocalized.text.includes('M-Team'));
      assert.equal(CJK_LEAK_RE.test(okLocalized.text), false);
    }

    // 4) 模拟用户退出站点导致 Cookie 为空，中文环境下后台同步失败 → 切换语言到 en / de / es 后历史错误完整重译
    env.setCookies([]);
    await assert.rejects(() => syncSiteCookies(cfg, target), {
      message: '未读到 Cookie（可能尚未登录或已退出登录）',
    });

    storedState = (await loadSyncState())['m-team.cc'];
    assert.equal(storedState.ok, false);
    assert.equal(storedState.errorKey, 'sync.error.noCookies');
    assert.equal(storedState.lastSuccessAt, outcome.at);

    const errZh = formatSyncStateHint({
      state: storedState,
      autoSyncEnabled: true,
      now: checkNow,
      locale: 'zh-Hans',
    });
    assert.match(
      errZh.text,
      /^同步失败：未读到 Cookie（可能尚未登录或已退出登录）（上次成功：刚刚 \d{2}:\d{2}）$/,
    );

    const errEn = formatSyncStateHint({
      state: storedState,
      autoSyncEnabled: true,
      now: checkNow,
      locale: 'en',
    });
    assert.match(
      errEn.text,
      /^Sync failed: No cookies found \(you may not be signed in or your session expired\) \(last synced: just now, \d{2}:\d{2}\)$/,
    );
    assert.equal(CJK_LEAK_RE.test(errEn.text), false);

    const errDe = formatSyncStateHint({
      state: storedState,
      autoSyncEnabled: true,
      now: checkNow,
      locale: 'de',
    });
    assert.match(
      errDe.text,
      /^Synchronisierung fehlgeschlagen: Keine Cookies gefunden \(möglicherweise nicht angemeldet oder bereits abgemeldet\) \(zuletzt erfolgreich: gerade eben, \d{2}:\d{2}\)$/,
    );
    assert.equal(CJK_LEAK_RE.test(errDe.text), false);

    const errEs = formatSyncStateHint({
      state: storedState,
      autoSyncEnabled: true,
      now: checkNow,
      locale: 'es',
    });
    assert.match(
      errEs.text,
      /^Error de sincronización: No se encontraron cookies \(puede que no hayas iniciado sesión o que hayas cerrado sesión\) \(última sincronización: justo ahora, \d{2}:\d{2}\)$/,
    );
    assert.equal(CJK_LEAK_RE.test(errEs.text), false);

    // 5) 模拟网关返回无 JSON 体的 HTTP 503（带 errorParams: { status: 503 }），切换语言时插值参数同样重译
    env.setCookies([{ name: 'uid', value: '1001' }]);
    nextMode = 'raw-503';
    cfg = await saveLanguagePreference('de');
    await assert.rejects(() => syncSiteCookies(cfg, target), {
      message: 'Anfrage fehlgeschlagen (HTTP 503)',
    });

    storedState = (await loadSyncState())['m-team.cc'];
    assert.equal(storedState.errorKey, 'api.error.httpFailed');
    assert.deepEqual(storedState.errorParams, { status: 503 });

    assert.match(
      formatSyncStateHint({
        state: storedState,
        autoSyncEnabled: true,
        now: checkNow,
        locale: 'es',
      }).text,
      /^Error de sincronización: Error en la solicitud \(HTTP 503\) \(última sincronización: justo ahora, \d{2}:\d{2}\)$/,
    );
    assert.match(
      formatSyncStateHint({
        state: storedState,
        autoSyncEnabled: true,
        now: checkNow,
        locale: 'zh-Hans',
      }).text,
      /^同步失败：请求失败（HTTP 503）（上次成功：刚刚 \d{2}:\d{2}）$/,
    );
  } finally {
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});
