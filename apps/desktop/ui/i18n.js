// MovieClaw Desktop — Zero-bundler, CSP-safe i18n runtime
(() => {
  const rootScope = typeof globalThis !== 'undefined' ? globalThis : window;
  const win = typeof window === 'object' && window ? window : rootScope;
  const SUPPORTED_LOCALES = ['zh-Hans', 'en', 'de', 'es'];
  const SUPPORTED_PREFERENCES = ['auto', ...SUPPORTED_LOCALES];
  const STORAGE_KEY = 'mc_locale';
  const AUTONYMS = {
    'zh-Hans': '简体中文', // i18n-ignore
    en: 'English', // i18n-ignore
    de: 'Deutsch', // i18n-ignore
    es: 'Español', // i18n-ignore
  };

  function getCatalogs() {
    return win.MOVIECLAW_LOCALES || rootScope.MOVIECLAW_LOCALES || {};
  }

  function matchDirectLocale(rawTag) {
    const cleaned = String(rawTag || '')
      .trim()
      .split('.')[0]
      .split('@')[0]
      .replace(/_/g, '-');
    if (!cleaned || /^(c|posix)$/i.test(cleaned)) return null;
    if (/^zh(?:[-]|$)/i.test(cleaned)) return 'zh-Hans';
    if (/^de(?:[-]|$)/i.test(cleaned)) return 'de';
    if (/^es(?:[-]|$)/i.test(cleaned)) return 'es';
    if (/^en(?:[-]|$)/i.test(cleaned)) return 'en';
    return 'unsupported';
  }

  function negotiateLocale(candidates) {
    let list;
    if (candidates !== undefined) {
      list = Array.isArray(candidates) ? candidates : [candidates];
    } else {
      const nav = typeof navigator === 'object' && navigator ? navigator : win.navigator;
      list = [];
      if (Array.isArray(nav?.languages)) list.push(...nav.languages);
      if (nav?.language) list.push(nav.language);
    }
    let sawNonEmpty = false;
    for (const entry of list) {
      const matched = matchDirectLocale(entry);
      if (!matched) continue;
      if (matched !== 'unsupported') return matched;
      sawNonEmpty = true;
    }
    return sawNonEmpty ? 'en' : 'zh-Hans';
  }

  function normalizePreference(value) {
    const raw = String(value || '').trim();
    if (!raw || raw === 'auto') return 'auto';
    if (SUPPORTED_LOCALES.includes(raw)) return raw;
    const direct = matchDirectLocale(raw);
    return direct && direct !== 'unsupported' ? direct : 'auto';
  }

  function readStoredPreference() {
    try {
      const storage = typeof localStorage === 'object' && localStorage ? localStorage : win.localStorage;
      const saved = storage?.getItem?.(STORAGE_KEY);
      return saved ? normalizePreference(saved) : 'auto';
    } catch (_) {
      return 'auto';
    }
  }

  function writeStoredPreference(pref) {
    try {
      const storage = typeof localStorage === 'object' && localStorage ? localStorage : win.localStorage;
      storage?.setItem?.(STORAGE_KEY, pref);
    } catch (_) {}
  }

  let preference = readStoredPreference();
  let activeLocale = preference === 'auto' ? negotiateLocale() : preference;
  const listeners = new Set();

  function intlTag(loc = activeLocale) {
    return loc === 'zh-Hans' ? 'zh-CN' : loc;
  }

  function fallbackChain(loc = activeLocale) {
    if (loc === 'de' || loc === 'es') return [loc, 'en', 'zh-Hans'];
    if (loc === 'en') return ['en', 'zh-Hans'];
    return ['zh-Hans'];
  }

  function lookupMessage(key, loc = activeLocale) {
    const catalogs = getCatalogs();
    for (const candidate of fallbackChain(loc)) {
      const dict = catalogs[candidate];
      if (!dict) continue;
      if (Object.prototype.hasOwnProperty.call(dict, key) && typeof dict[key] === 'string') {
        return { message: dict[key], locale: candidate };
      }
      if (key.includes('.')) {
        let cur = dict;
        for (const part of key.split('.')) {
          cur = cur && typeof cur === 'object' ? cur[part] : undefined;
        }
        if (typeof cur === 'string') return { message: cur, locale: candidate };
      }
    }
    return { message: String(key), locale: loc };
  }

  function findClosingBrace(text, openIndex) {
    let depth = 0;
    for (let i = openIndex; i < text.length; i++) {
      if (text[i] === '{') depth++;
      else if (text[i] === '}') {
        depth--;
        if (depth === 0) return i;
      }
    }
    return -1;
  }

  function parseIcuBranches(body) {
    const branches = new Map();
    let i = 0;
    while (i < body.length) {
      while (i < body.length && /\s/.test(body[i])) i++;
      if (i >= body.length) break;
      const keyStart = i;
      while (i < body.length && !/[\s{]/.test(body[i])) i++;
      const selector = body.slice(keyStart, i);
      while (i < body.length && /\s/.test(body[i])) i++;
      if (!selector || body[i] !== '{') break;
      const close = findClosingBrace(body, i);
      if (close < 0) break;
      branches.set(selector, body.slice(i + 1, close));
      i = close + 1;
    }
    return branches;
  }

  function formatTemplate(template, params, locale, pluralNumber) {
    let out = '';
    let i = 0;
    while (i < template.length) {
      const ch = template[i];
      if (ch === '#' && pluralNumber !== undefined) {
        out += String(pluralNumber);
        i++;
        continue;
      }
      if (ch !== '{') {
        out += ch;
        i++;
        continue;
      }
      const close = findClosingBrace(template, i);
      if (close < 0) {
        out += template.slice(i);
        break;
      }
      const expr = template.slice(i + 1, close);
      const firstComma = expr.indexOf(',');
      if (firstComma < 0) {
        const name = expr.trim();
        const val = params && Object.prototype.hasOwnProperty.call(params, name) ? params[name] : undefined;
        out += val == null ? '' : String(val);
      } else {
        const name = expr.slice(0, firstComma).trim();
        const rest = expr.slice(firstComma + 1).trim();
        const secondComma = rest.indexOf(',');
        const kind = (secondComma < 0 ? rest : rest.slice(0, secondComma)).trim();
        const body = secondComma < 0 ? '' : rest.slice(secondComma + 1).trim();
        const rawVal = params ? params[name] : undefined;
        if (kind === 'number') {
          out += formatNumber(rawVal, undefined, locale);
        } else if (kind === 'plural') {
          const num = Number(rawVal ?? 0);
          const branches = parseIcuBranches(body);
          let chosen = branches.get(`=${num}`);
          if (chosen === undefined) {
            let category = 'other';
            try {
              category = new Intl.PluralRules(intlTag(locale)).select(num);
            } catch (_) {
              category = Math.abs(num) === 1 ? 'one' : 'other';
            }
            chosen = branches.get(category) ?? branches.get('other') ?? '';
          }
          out += formatTemplate(chosen, params, locale, num);
        } else if (kind === 'select') {
          const branches = parseIcuBranches(body);
          const chosen = branches.get(String(rawVal ?? '')) ?? branches.get('other') ?? '';
          out += formatTemplate(chosen, params, locale, pluralNumber);
        } else {
          out += rawVal == null ? '' : String(rawVal);
        }
      }
      i = close + 1;
    }
    return out;
  }

  function t(key, params = {}, overrideLocale) {
    const targetLocale = overrideLocale || activeLocale;
    const { message, locale } = lookupMessage(key, targetLocale);
    if (!message.includes('{')) return message;
    return formatTemplate(message, params, locale, undefined);
  }

  function formatNumber(value, options, loc = activeLocale) {
    const num = Number(value ?? 0);
    if (!Number.isFinite(num)) return '0';
    try {
      return new Intl.NumberFormat(intlTag(loc), options).format(num);
    } catch (_) {
      return String(num);
    }
  }

  function formatDateTime(value, options, loc = activeLocale) {
    if (!value && value !== 0) return '—';
    const d = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(d.getTime())) return '—';
    try {
      return options
        ? new Intl.DateTimeFormat(intlTag(loc), options).format(d)
        : d.toLocaleString(intlTag(loc));
    } catch (_) {
      return d.toISOString();
    }
  }

  function formatDate(value, options = { year: 'numeric', month: 'short', day: 'numeric' }, loc = activeLocale) {
    return formatDateTime(value, options, loc);
  }

  function formatTimeOfDay(value = new Date(), options, loc = activeLocale) {
    const d = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(d.getTime())) return '—';
    try {
      return options
        ? new Intl.DateTimeFormat(intlTag(loc), options).format(d)
        : d.toLocaleTimeString(intlTag(loc));
    } catch (_) {
      return d.toTimeString().slice(0, 8);
    }
  }

  function formatRelativeTime(value, unit = 'second', options = { numeric: 'auto' }, loc = activeLocale) {
    try {
      return new Intl.RelativeTimeFormat(intlTag(loc), options).format(Number(value || 0), unit);
    } catch (_) {
      return `${value} ${unit}`;
    }
  }

  function formatList(items, { style = 'long', type = 'conjunction', compactZh = true } = {}, loc = activeLocale) {
    const list = (items || []).filter(v => v != null && String(v) !== '').map(String);
    if (!list.length) return '';
    if (loc === 'zh-Hans' && compactZh) return list.join('、'); // i18n-ignore
    try {
      return new Intl.ListFormat(intlTag(loc), { style, type }).format(list);
    } catch (_) {
      return list.join(', ');
    }
  }

  function formatRuntime(minutes) {
    if (!minutes || minutes <= 0) return '';
    const h = Math.floor(minutes / 60);
    const m = minutes % 60;
    if (!h) return t('units.runtimeMinutes', { minutes: m });
    return m > 0
      ? t('units.runtimeHoursMinutes', { hours: h, minutes: m })
      : t('units.runtimeHours', { hours: h });
  }

  function formatEta(seconds) {
    if (seconds == null || seconds < 0) return t('common.unknown');
    if (seconds < 60) return t('units.etaSeconds', { count: Math.ceil(seconds) });
    return t('units.etaMinutes', { count: Math.ceil(seconds / 60) });
  }

  function resolvedTimezone() {
    try {
      return Intl.DateTimeFormat().resolvedOptions().timeZone || '';
    } catch (_) {
      return '';
    }
  }

  function syncToNative() {
    const invoke = win.__TAURI__?.core?.invoke || win.__TAURI_INTERNALS__?.invoke;
    if (typeof invoke !== 'function') return Promise.resolve(activeLocale);
    try {
      return Promise.resolve(invoke('set_app_locale', {
        locale: activeLocale,
        preference,
        timezone: resolvedTimezone(),
      })).catch(() => activeLocale);
    } catch (_) {
      return Promise.resolve(activeLocale);
    }
  }

  function applyDomI18n(root) {
    const doc = typeof document === 'object' && document ? document : win.document;
    const target = root || doc;
    if (doc?.documentElement) {
      doc.documentElement.lang = activeLocale;
    }
    if (!target || typeof target.querySelectorAll !== 'function') return;
    const applyOne = el => {
      if (!el?.getAttribute) return;
      const textKey = el.getAttribute('data-i18n');
      if (textKey) el.textContent = t(textKey);
      const titleKey = el.getAttribute('data-i18n-title');
      if (titleKey) el.setAttribute('title', t(titleKey));
      const placeholderKey = el.getAttribute('data-i18n-placeholder');
      if (placeholderKey) el.setAttribute('placeholder', t(placeholderKey));
      const ariaKey = el.getAttribute('data-i18n-aria-label');
      if (ariaKey) el.setAttribute('aria-label', t(ariaKey));
    };
    if (target.getAttribute) applyOne(target);
    const nodes = target.querySelectorAll('[data-i18n],[data-i18n-title],[data-i18n-placeholder],[data-i18n-aria-label]');
    for (const el of nodes) applyOne(el);
  }

  function getLanguageOptions() {
    return [
      ['auto', t('settings.appearance.followSystem')],
      ['zh-Hans', AUTONYMS['zh-Hans']],
      ['en', AUTONYMS.en],
      ['de', AUTONYMS.de],
      ['es', AUTONYMS.es],
    ];
  }

  function setPreference(nextPref, { persist = true, notify = true, syncNative = true } = {}) {
    const normalized = normalizePreference(nextPref);
    const resolved = normalized === 'auto' ? negotiateLocale() : normalized;
    const changed = normalized !== preference || resolved !== activeLocale;
    preference = normalized;
    activeLocale = resolved;
    if (persist) writeStoredPreference(preference);
    applyDomI18n();
    if (syncNative) syncToNative();
    if (notify && changed) {
      for (const listener of listeners) {
        try { listener(activeLocale, preference); } catch (_) {}
      }
    }
    return activeLocale;
  }

  function setLocale(nextLocale, options) {
    return setPreference(nextLocale, options);
  }

  function onChange(listener) {
    if (typeof listener !== 'function') return () => {};
    listeners.add(listener);
    return () => listeners.delete(listener);
  }

  const api = {
    SUPPORTED_LOCALES,
    SUPPORTED_PREFERENCES,
    AUTONYMS,
    STORAGE_KEY,
    t,
    getLocale: () => activeLocale,
    getPreference: () => preference,
    setPreference,
    setLocale,
    negotiateLocale,
    normalizePreference,
    getLanguageOptions,
    applyDomI18n,
    syncToNative,
    onChange,
    formatNumber,
    formatDateTime,
    formatDate,
    formatTimeOfDay,
    formatRelativeTime,
    formatList,
    formatRuntime,
    formatEta,
    resolvedTimezone,
  };

  rootScope.MovieClawI18n = api;
  rootScope.t = t;
  win.MovieClawI18n = api;
  win.t = t;

  const doc = typeof document === 'object' && document ? document : win.document;
  if (doc) applyDomI18n(doc);
  if (doc?.addEventListener && doc.readyState === 'loading') {
    doc.addEventListener('DOMContentLoaded', () => applyDomI18n(doc), { once: true });
  }
})();
