const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const UI_DIR = path.join(__dirname, '../ui');
const LOCALES = ['zh-Hans', 'en', 'de', 'es'];
const HAN_RE = /[\u4e00-\u9fff]/;

function extractPlaceholders(template) {
  const names = new Set();
  const stack = [];
  for (let i = 0; i < template.length; i++) {
    if (template[i] === '{') stack.push(i);
    else if (template[i] === '}' && stack.length) {
      const open = stack.pop();
      const inner = template.slice(open + 1, i).trim();
      const firstToken = inner.split(',')[0].trim();
      if (/^[a-zA-Z0-9_]+$/.test(firstToken) && !inner.startsWith('{')) {
        names.add(firstToken);
      }
    }
  }
  return [...names].sort();
}

function createI18nEnv({ navigatorLanguages = ['en-US'], savedLocale = null, extraScripts = [] } = {}) {
  const storage = new Map();
  if (savedLocale) storage.set('mc_locale', savedLocale);
  const invokeCalls = [];
  const docRoot = { lang: '' };
  const window = {
    navigator: { languages: navigatorLanguages, language: navigatorLanguages[0] || '' },
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, val) => storage.set(key, String(val)),
    },
    __TAURI__: {
      core: {
        async invoke(command, args) {
          invokeCalls.push({ command, args });
          return args?.locale || 'en';
        },
      },
    },
    addEventListener() {},
  };
  const context = vm.createContext({
    window,
    navigator: window.navigator,
    localStorage: window.localStorage,
    Intl,
    console,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    queueMicrotask,
    AbortController,
    DOMException,
    Headers,
    URLSearchParams,
    Player: { async close() {} },
    document: {
      documentElement: docRoot,
      readyState: 'complete',
      addEventListener() {},
      querySelectorAll() { return []; },
      getElementById() { return null; },
      createElement() { return { innerHTML: '', textContent: '', style: {}, dataset: {}, addEventListener() {}, setAttribute() {} }; },
    },
  });
  for (const loc of LOCALES) {
    vm.runInContext(fs.readFileSync(path.join(UI_DIR, 'locales', `${loc}.js`), 'utf8'), context);
  }
  vm.runInContext(fs.readFileSync(path.join(UI_DIR, 'i18n.js'), 'utf8'), context);
  for (const rel of extraScripts) {
    vm.runInContext(fs.readFileSync(path.join(UI_DIR, rel), 'utf8'), context);
  }
  return { context, window, storage, invokeCalls, docRoot, i18n: context.MovieClawI18n };
}

test('4-locale catalogs have 100% key parity, placeholder parity, and zero Han leakage in en/de/es', () => {
  const { window } = createI18nEnv();
  const catalogs = window.MOVIECLAW_LOCALES;
  const zhKeys = Object.keys(catalogs['zh-Hans']).sort();
  assert.ok(zhKeys.length >= 900, `expected >=900 keys, got ${zhKeys.length}`);

  for (const loc of ['en', 'de', 'es']) {
    const keys = Object.keys(catalogs[loc]).sort();
    const missing = zhKeys.filter(k => !Object.prototype.hasOwnProperty.call(catalogs[loc], k));
    const extra = keys.filter(k => !Object.prototype.hasOwnProperty.call(catalogs['zh-Hans'], k));
    assert.deepEqual(missing, [], `missing keys in ${loc}`);
    assert.deepEqual(extra, [], `extra keys in ${loc}`);

    for (const key of zhKeys) {
      const val = catalogs[loc][key];
      assert.equal(typeof val, 'string', `${loc}:${key} must be string`);
      assert.ok(val.length > 0, `${loc}:${key} must not be empty`);
      assert.equal(HAN_RE.test(val), false, `Han character leaked in ${loc}:${key} -> ${val}`);
      assert.deepEqual(
        extractPlaceholders(val),
        extractPlaceholders(catalogs['zh-Hans'][key]),
        `placeholder mismatch in ${loc}:${key}`
      );
    }
  }
});

test('all 11 UI files have zero unmigrated Han literals and all static i18n keys exist', () => {
  const { window } = createI18nEnv();
  const zh = window.MOVIECLAW_LOCALES['zh-Hans'];
  const jsFiles = [
    'i18n.js',
    'connect.js',
    'desktop/api.js',
    'desktop/app.js',
    'desktop/catalog.js',
    'desktop/player.js',
    'desktop/subtitles.js',
    'desktop/friends.js',
    'desktop/shell.js',
    'desktop/platform.js',
  ];

  for (const rel of jsFiles) {
    const lines = fs.readFileSync(path.join(UI_DIR, rel), 'utf8').split(/\r?\n/);
    let inBlock = false;
    lines.forEach((rawLine, idx) => {
      if (rawLine.includes('i18n-ignore')) return;
      let clean = '';
      for (let i = 0; i < rawLine.length; i++) {
        if (inBlock) {
          const end = rawLine.indexOf('*/', i);
          if (end < 0) return;
          inBlock = false;
          i = end + 1;
          continue;
        }
        if (rawLine[i] === '/' && rawLine[i + 1] === '*') {
          inBlock = true;
          i++;
          continue;
        }
        if (rawLine[i] === '/' && rawLine[i + 1] === '/' && rawLine[i - 1] !== ':' && rawLine[i - 1] !== '\\') {
          break;
        }
        clean += rawLine[i];
      }
      assert.equal(HAN_RE.test(clean), false, `unmigrated Han in ${rel}:${idx + 1}: ${rawLine.trim()}`);
    });
  }

  const dynamicPrefixes = new Set([
    'catalog.status.',
    'catalog.upgradeState.',
    'languages.',
    'subtitles.state.',
  ]);
  const keyRe = /(?:\bt|playerTr)\(\s*['"]([a-zA-Z0-9_.-]+)['"]/g;
  const attrRe = /data-i18n(?:-(?:title|placeholder|aria-label))?=["']([a-zA-Z0-9_.-]+)["']/g;
  for (const rel of [...jsFiles, 'connect.html', 'desktop/index.html']) {
    const src = fs.readFileSync(path.join(UI_DIR, rel), 'utf8');
    for (const re of [keyRe, attrRe]) {
      let m;
      while ((m = re.exec(src))) {
        if (dynamicPrefixes.has(m[1])) continue;
        assert.ok(Object.prototype.hasOwnProperty.call(zh, m[1]), `missing key ${m[1]} referenced in ${rel}`);
      }
    }
  }
});

test('locale negotiation, fallback chain, ICU pluralization, and Intl formatters work across 4 locales', () => {
  const { i18n, window, docRoot } = createI18nEnv({ navigatorLanguages: ['fr-FR', 'ja-JP'] });
  // Unsupported non-empty tags negotiate to English
  assert.equal(i18n.getLocale(), 'en');
  assert.equal(docRoot.lang, 'en');
  assert.equal(i18n.negotiateLocale(['zh-CN']), 'zh-Hans');
  assert.equal(i18n.negotiateLocale(['zh-Hant-TW']), 'zh-Hans');
  assert.equal(i18n.negotiateLocale(['de-AT']), 'de');
  assert.equal(i18n.negotiateLocale(['es-419']), 'es');
  assert.equal(i18n.negotiateLocale(['en-GB']), 'en');
  assert.equal(i18n.negotiateLocale(['ko-KR']), 'en');
  assert.equal(i18n.negotiateLocale([]), 'zh-Hans');

  // ICU pluralization
  i18n.setLocale('en');
  assert.equal(i18n.t('connect.discoveredCount', { count: 1 }), 'Found 1 server');
  assert.equal(i18n.t('connect.discoveredCount', { count: 3 }), 'Found 3 servers');
  assert.equal(i18n.formatRuntime(132), '2 hr 12 min');
  assert.equal(i18n.formatList(['Nolan', 'Villeneuve']), 'Nolan and Villeneuve');

  i18n.setLocale('de');
  assert.equal(docRoot.lang, 'de');
  assert.equal(i18n.t('connect.discoveredCount', { count: 1 }), '1 Server gefunden');
  assert.equal(i18n.t('connect.discoveredCount', { count: 3 }), '3 Server gefunden');

  i18n.setLocale('es');
  assert.equal(docRoot.lang, 'es');
  assert.equal(i18n.t('connect.discoveredCount', { count: 1 }), 'Se encontró 1 servidor');
  assert.equal(i18n.t('connect.discoveredCount', { count: 4 }), 'Se encontraron 4 servidores');

  // Fallback chain: de -> en -> zh-Hans
  window.MOVIECLAW_LOCALES.en['__test.onlyEn'] = 'English fallback {name}';
  window.MOVIECLAW_LOCALES['zh-Hans']['__test.onlyZh'] = 'Zh fallback {name}';
  i18n.setLocale('de');
  assert.equal(i18n.t('__test.onlyEn', { name: 'MovieClaw' }), 'English fallback MovieClaw');
  assert.equal(i18n.t('__test.onlyZh', { name: 'MovieClaw' }), 'Zh fallback MovieClaw');
});

test('HomeRows titles, localized director matching, and dynamic lookups react live to locale changes', () => {
  const { context, i18n } = createI18nEnv({
    navigatorLanguages: ['en-US'],
    extraScripts: ['desktop/subtitles.js', 'desktop/api.js', 'desktop/app.js', 'desktop/catalog.js'],
  });
  vm.runInContext('globalThis.AppRef = App; globalThis.HomeRowsRef = HomeRows;', context);
  const App = context.AppRef;
  const HomeRows = context.HomeRowsRef;
  const Subtitles = context.window.DesktopSubtitles;
  const Catalog = context.window.DesktopCatalog;

  const libs = [{ id: 1, name: 'Movies', kind: 'movie' }];
  for (const [loc, expectedAdded] of [
    ['en', 'Recently added in Movies'],
    ['de', 'Kürzlich hinzugefügt in Movies'],
    ['es', 'Añadidos recientemente en Movies'],
    ['zh-Hans', '最近添加的Movies'],
  ]) {
    i18n.setLocale(loc);
    const rows = HomeRows.build([], libs, []);
    const libRow = rows.find(r => r.id === 'lib:1');
    assert.equal(libRow.title, expectedAdded);
    assert.equal(Subtitles.stateText('running'), i18n.t('subtitles.state.running'));
    assert.equal(Subtitles.language('eng'), i18n.t('languages.eng'));
    assert.equal(Catalog.statusName('downloading'), i18n.t('catalog.status.downloading'));
    const parsedTracks = Subtitles.tracks({ audio_streams: [{ language: 'eng', codec: 'aac', channels: 6 }] });
    assert.ok(parsedTracks.audio[0].label.startsWith(i18n.t('languages.eng')));
  }

  // Director credit matching supports all 4 localized server role labels + job field
  i18n.setLocale('en');
  for (const directorEntry of [
    { name: 'Christopher Nolan', role: 'Director' },
    { name: 'Wim Wenders', role: 'Regie' },
    { name: 'Pedro Almodóvar', role: 'Dirección' },
    { name: 'Zhang Yimou', role: '导演' },
    { name: 'Denis Villeneuve', job: 'Director', role: '' },
  ]) {
    const html = App.detailCreditsHtml([
      directorEntry,
      { name: 'Lead One', role: 'Character A', actor: true },
      { name: 'Lead Two', role: 'Director', actor: true },
    ]);
    assert.match(html, new RegExp(directorEntry.name));
    assert.match(html, /Lead One and Lead Two/);
  }
});
