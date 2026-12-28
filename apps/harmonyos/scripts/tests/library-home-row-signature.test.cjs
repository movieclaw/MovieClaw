// Host regressions for LibraryHomeView.rowContentSignature, PosterRowItem.renderKey, and refreshUpNext.
// Executes the production ArkTS methods extracted/transpiled without the Harmony UI runtime.
'use strict';
const { test, describe } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const tsCandidates = [
  process.env.HARMONY_TYPESCRIPT_PATH,
  path.join(
    process.env.DEVECO_SDK_HOME || '/Applications/DevEco-Studio.app/Contents/sdk',
    'default/openharmony/ets/build-tools/ets-loader/node_modules/typescript',
  ),
  path.resolve(__dirname, '../../../../node_modules/typescript'),
  path.resolve(__dirname, '../../../../apps/web/node_modules/typescript'),
].filter(Boolean);
const tsPath = tsCandidates.find((p) => fs.existsSync(p));
assert.ok(tsPath, 'TypeScript compiler not found for host tests');
const ts = require(tsPath);

const ETS_ROOT = path.resolve(__dirname, '../../entry/src/main/ets');

function transpileEts(sourceText, fileName, deps = {}) {
  const js = ts.transpileModule(sourceText, {
    fileName,
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 },
  }).outputText;
  const mod = { exports: {} };
  function req(name) {
    if (Object.hasOwn(deps, name)) {
      return deps[name];
    }
    throw new Error(`Unmocked import "${name}" in ${fileName}`);
  }
  new Function('require', 'module', 'exports', js)(req, mod, mod.exports);
  return mod.exports;
}

function extractBalancedBlock(src, signaturePrefix, fromIndex = 0) {
  const start = src.indexOf(signaturePrefix, fromIndex);
  assert.ok(start >= 0, `Could not find "${signaturePrefix}"`);
  let depth = 0;
  let i = src.indexOf('{', start);
  assert.ok(i >= 0, `Could not find opening brace for "${signaturePrefix}"`);
  for (; i < src.length; i++) {
    if (src[i] === '{') {
      depth++;
    } else if (src[i] === '}') {
      depth--;
      if (depth === 0) {
        return src.slice(start, i + 1);
      }
    }
  }
  throw new Error(`Unbalanced braces for "${signaturePrefix}"`);
}

function loadProductionHarness() {
  const homeRowsMod = transpileEts(
    fs.readFileSync(path.join(ETS_ROOT, 'library/HomeRows.ets'), 'utf8'),
    'HomeRows.ts',
    { '../api/Models': {} },
  );
  const imageUrlsMod = transpileEts(
    fs.readFileSync(path.join(ETS_ROOT, 'common/ImageUrls.ets'), 'utf8'),
    'ImageUrls.ts',
  );
  const formattersMod = transpileEts(
    fs.readFileSync(path.join(ETS_ROOT, 'common/Formatters.ets'), 'utf8'),
    'Formatters.ts',
  );

  // Extract pure helper functions/classes from LibraryShared.ets before @Component structs.
  const sharedFull = fs.readFileSync(path.join(ETS_ROOT, 'library/LibraryShared.ets'), 'utf8');
  const sharedPureStart = sharedFull.indexOf('export class ScanPhase');
  const sharedPureEnd = sharedFull.indexOf('/** 首页 / 详情页的分区头');
  assert.ok(sharedPureStart >= 0 && sharedPureEnd > sharedPureStart, 'Expected pure helpers in LibraryShared.ets');
  const sharedMod = transpileEts(
    `import { Formatters } from '../common/Formatters';\n${sharedFull.slice(sharedPureStart, sharedPureEnd)}`,
    'LibrarySharedPure.ts',
    { '../common/Formatters': formattersMod },
  );

  const storeMod = transpileEts(
    fs.readFileSync(path.join(ETS_ROOT, 'library/LibraryHomeStore.ets'), 'utf8'),
    'LibraryHomeStore.ts',
    {
      '@kit.CoreFileKit': { fileIo: {} },
      '@kit.ArkTS': { util: {} },
      '@kit.AbilityKit': {},
      '../api/Endpoints': {},
      '../common/WidgetSync': { WidgetSync: { shared: { publishUpNext() {} } } },
      '../api/Models': {},
      './HomeRows': homeRowsMod,
    },
  );

  const homeSrc = fs.readFileSync(path.join(ETS_ROOT, 'library/LibraryHomeView.ets'), 'utf8');

  // Extract real PosterRowItem and HomeRowSource classes plus real signature/refresh methods from LibraryHomeView.
  const posterRowItemClass = extractBalancedBlock(homeSrc, 'class PosterRowItem');
  const homeRowSourceClass = extractBalancedBlock(homeSrc, 'class HomeRowSource implements IDataSource');

  const structStart = homeSrc.indexOf('export struct LibraryHomeView');
  assert.ok(structStart >= 0, 'Expected export struct LibraryHomeView');
  const methodNames = [
    'private genreTiles(',
    'private genreCoverUrl(',
    'private refreshUpNext(',
    'private rowPosterItems(',
    'private rowContentSignature(',
    'private upNextItemSignature(',
    'private libraryCardSignature(',
    'private libraryHasPosters(',
    'private libraryBusy(',
    'private busyProcessed(',
    'private busyTotal(',
    'private busyLabel(',
    'private refreshingActiveLine(',
    'private libraryImporting(',
  ];
  const methodsCode = methodNames
    .map((sig) => extractBalancedBlock(homeSrc, sig, structStart).replace(/^private\s+/, ''))
    .join('\n\n');

  const harnessTs = `
    import { ImageUrls, ImageVariant } from '../common/ImageUrls';
    import { ScanPhase, formatRecentAddition, favoriteLevelLabel, libraryFromNow } from './LibraryShared';
    import { LibraryHomeStore } from './LibraryHomeStore';
    import {
      CollectionRowKind,
      FavoritesKind,
      GenresKind,
      HomeRow,
      LibrariesKind,
      LibraryRowKind,
      MediaKindRowKind,
      UpNextKind
    } from './HomeRows';
    import { AppModel } from '../common/AppModel';

    export ${posterRowItemClass}
    export ${homeRowSourceClass}

    export class LibraryHomeHarness {
      visibleLibraries: any[] = [];
      collections: number[] = [];
      upNext: any[] = [];
      favoritesItems: PosterRowItem[] = [];
      favoritesTotal: number = 0;
      rowItems: Record<string, any[]> = {};
      genresByKind: Record<string, any[]> = {};
      rows: HomeRow[] = [];
      rowSource: HomeRowSource = new HomeRowSource();

      ${methodsCode}
    }
  `;

  let currentOrigin = 'https://mc.test';
  const appModelStub = {
    origin: () => currentOrigin,
    shared: { api: null },
  };
  const harnessMod = transpileEts(harnessTs, 'LibraryHomeHarness.ts', {
    '../common/ImageUrls': imageUrlsMod,
    './LibraryShared': sharedMod,
    './LibraryHomeStore': storeMod,
    './HomeRows': homeRowsMod,
    '../common/AppModel': { AppModel: appModelStub },
  });

  return {
    homeSrc,
    HomeRows: homeRowsMod.HomeRows,
    HomeRow: homeRowsMod.HomeRow,
    UpNextKind: homeRowsMod.UpNextKind,
    FavoritesKind: homeRowsMod.FavoritesKind,
    LibrariesKind: homeRowsMod.LibrariesKind,
    GenresKind: homeRowsMod.GenresKind,
    LibraryRowKind: homeRowsMod.LibraryRowKind,
    CollectionRowKind: homeRowsMod.CollectionRowKind,
    MediaKindRowKind: homeRowsMod.MediaKindRowKind,
    LibraryHomeStore: storeMod.LibraryHomeStore,
    PosterRowItem: harnessMod.PosterRowItem,
    HomeRowSource: harnessMod.HomeRowSource,
    LibraryHomeHarness: harnessMod.LibraryHomeHarness,
    appModelStub,
    setOrigin: (next) => { currentOrigin = next; },
  };
}

const H = loadProductionHarness();

function makeLibrary(overrides = {}) {
  return {
    id: 1,
    name: '电影库',
    kind: 'movie',
    source: 'tmdb',
    viewer_access: true,
    exclude_from_home: false,
    is_default: false,
    custom_cover: false,
    scanning: false,
    organizing: false,
    scan_progress: null,
    organize_progress: null,
    metadata_refresh: null,
    last_scan: null,
    stats: { item_count: 10, file_count: 10, total_size_bytes: 1024 },
    ...overrides,
  };
}

function makeLibraryItem(overrides = {}) {
  return {
    media_item_id: 101,
    library_id: 1,
    kind: 'movie',
    title: '沙丘',
    year: 2021,
    poster_url: '/images/assets/101/poster.jpg?v=1',
    primary_aspect: 0.66,
    dynamic_range: null,
    has_atmos: false,
    added_at: '2026-12-20T00:00:00Z',
    recent_addition: null,
    rating: 8.2,
    file_count: 1,
    ...overrides,
  };
}

function makeFavoriteItem(overrides = {}) {
  return {
    media_item_id: 201,
    library_id: 1,
    kind: 'tv',
    title: '三体',
    year: 2023,
    poster_url: '/images/assets/201/poster.jpg?v=1',
    primary_aspect: 0.66,
    favorite_season_number: 1,
    favorite_episode_number: null,
    ...overrides,
  };
}

function makeUpNextItem(overrides = {}) {
  return {
    media_item_id: 301,
    library_id: 2,
    kind: 'tv',
    title: '绝命毒师',
    year: 2008,
    poster_url: '/images/assets/301/poster.jpg',
    poster_aspect: 0.66,
    backdrop_url: '/images/assets/301/backdrop.jpg',
    episode_still_url: '/images/assets/301/s01e02.jpg',
    episode_still_original_url: null,
    overview: '化学老师的抉择',
    genres: ['剧情', '犯罪'],
    season_number: 1,
    episode_number: 2,
    episode_title: 'Cat in the Bag',
    unwatched_ahead_count: 5,
    position_ms: 600000,
    duration_ms: 3000000,
    progress_percent: 20,
    advanced: false,
    last_played_at: '2026-12-27T12:00:00Z',
    ...overrides,
  };
}

describe('LibraryHomeView rowContentSignature & LazyForEach key', () => {
  test('outer LazyForEach key includes row.id, row.title(), and rowContentSignature(row)', () => {
    assert.match(
      H.homeSrc,
      /LazyForEach\(this\.rowSource,[\s\S]*?\(row:\s*HomeRow\)\s*=>\s*`\$\{row\.id\}#\$\{row\.title\(\)\}#\$\{this\.rowContentSignature\(row\)\}`\)/,
    );
  });

  test('poster row signature derives from PosterRowItem.renderKey and reacts to all rendered fields', () => {
    const lib = makeLibrary();
    const row = new H.HomeRow('lib:1', false, new H.LibraryRowKind(lib, 'added_at', false, false, false, '', true));
    const fetchKey = H.LibraryHomeStore.fetchKey(row);
    const view = new H.LibraryHomeHarness();

    // Cold start: empty cache row -> network items arrive
    const emptySig = view.rowContentSignature(row);
    assert.equal(emptySig, '');

    const baseItem = makeLibraryItem({
      kind: 'tv',
      recent_addition: {
        season_count: 1,
        episode_count: 1,
        season_number: 1,
        complete_season: false,
        first_episode_number: 1,
        last_episode_number: 1,
      },
    });
    view.rowItems[fetchKey] = [baseItem];
    const baseSig = view.rowContentSignature(row);
    assert.notEqual(baseSig, emptySig);

    // Must match PosterRowItem.renderKey() directly
    const expectedRenderKey = H.PosterRowItem.fromItem(baseItem, lib.id, 'https://mc.test').renderKey();
    assert.equal(baseSig, expectedRenderKey);

    const mutations = [
      ['media_item_id', { media_item_id: 102 }],
      ['title', { title: '沙丘2' }],
      ['year', { year: 2024 }],
      ['poster_url', { poster_url: '/images/assets/101/poster.jpg?v=2' }],
      ['primary_aspect', { primary_aspect: 1.77 }],
      ['dynamic_range (HDR)', { dynamic_range: 'Dolby Vision' }],
      ['has_atmos (Atmos)', { has_atmos: true }],
      ['Dolby Vision + Atmos combo', { dynamic_range: 'Dolby Vision', has_atmos: true }],
      ['recent_addition badge', {
        recent_addition: {
          season_count: 1,
          episode_count: 2,
          season_number: 1,
          complete_season: false,
          first_episode_number: 1,
          last_episode_number: 2,
        },
      }],
      ['added_at badge', { added_at: '2026-12-27T00:00:00Z' }],
    ];

    for (const [label, patch] of mutations) {
      view.rowItems[fetchKey] = [{ ...baseItem, ...patch }];
      const nextSig = view.rowContentSignature(row);
      assert.notEqual(nextSig, baseSig, `poster row signature must change when ${label} changes`);
    }

    // Distinguishes Dolby Vision alone vs DV · Atmos
    view.rowItems[fetchKey] = [{ ...baseItem, dynamic_range: 'Dolby Vision', has_atmos: false }];
    const dvOnly = view.rowContentSignature(row);
    view.rowItems[fetchKey] = [{ ...baseItem, dynamic_range: 'Dolby Vision', has_atmos: true }];
    const dvAtmos = view.rowContentSignature(row);
    assert.notEqual(dvOnly, dvAtmos, 'DV alone vs DV · Atmos must produce distinct signatures');

    // CollectionRowKind and MediaKindRowKind share the same PosterRowItem.renderKey path
    const colRow = new H.HomeRow('col:9', false, new H.CollectionRowKind({ id: 9, name: '科幻', library_id: 1 }, 'added_at', false, ''));
    const kindRow = new H.HomeRow('kind:movie', false, new H.MediaKindRowKind('movie', 2, 'added_at', false, false, false, ''));
    view.rowItems[H.LibraryHomeStore.fetchKey(colRow)] = [baseItem];
    view.rowItems[H.LibraryHomeStore.fetchKey(kindRow)] = [baseItem];
    assert.equal(view.rowContentSignature(colRow), expectedRenderKey);
    assert.equal(view.rowContentSignature(kindRow), expectedRenderKey);
  });

  test('FavoritesKind signature reacts to favoritesTotal and PosterRowItem.renderKey fields', () => {
    const row = new H.HomeRow('favorites', false, new H.FavoritesKind('unwatched_first', false));
    const view = new H.LibraryHomeHarness();
    const baseFav = makeFavoriteItem();
    view.favoritesTotal = 5;
    view.favoritesItems = [H.PosterRowItem.fromFavorite(baseFav, 'https://mc.test')];
    const baseSig = view.rowContentSignature(row);

    view.favoritesTotal = 6;
    assert.notEqual(view.rowContentSignature(row), baseSig, 'favoritesTotal change must update signature');
    view.favoritesTotal = 5;

    const favMutations = [
      ['title', { title: '三体（重制）' }],
      ['year', { year: 2024 }],
      ['poster_url', { poster_url: '/images/assets/201/poster.jpg?v=2' }],
      ['primary_aspect', { primary_aspect: 1.5 }],
      ['favorite level (season -> episode)', { favorite_episode_number: 3 }],
    ];
    for (const [label, patch] of favMutations) {
      view.favoritesItems = [H.PosterRowItem.fromFavorite({ ...baseFav, ...patch }, 'https://mc.test')];
      assert.notEqual(view.rowContentSignature(row), baseSig, `favorites signature must change when ${label} changes`);
    }
  });

  test('LibrariesKind signature reacts to scan/organize/metadata_refresh progress, importing, cover, default, and collections', () => {
    const row = new H.HomeRow('libraries', false, new H.LibrariesKind());
    const view = new H.LibraryHomeHarness();
    const baseLib = makeLibrary();
    view.visibleLibraries = [baseLib];
    view.collections = [];
    const baseSig = view.rowContentSignature(row);

    // collections length changes ("全部合集 ›" header visibility)
    view.collections = [10, 11];
    assert.notEqual(view.rowContentSignature(row), baseSig, 'collections length change must update signature');
    view.collections = [];

    // libraryHasPosters changes
    const coverKey = H.LibraryHomeStore.coverKey(baseLib.id);
    view.rowItems[coverKey] = [makeLibraryItem()];
    assert.notEqual(view.rowContentSignature(row), baseSig, 'libraryHasPosters change must update signature');
    view.rowItems[coverKey] = [];

    const libMutations = [
      ['id', { id: 2 }],
      ['kind', { kind: 'tv' }],
      ['name', { name: '4K 电影' }],
      ['is_default', { is_default: true }],
      ['custom_cover', { custom_cover: true }],
      ['scanning', { scanning: true }],
      ['organizing', { organizing: true }],
      ['metadata_refresh.refreshing', {
        metadata_refresh: { refreshing: true, processed: 1, total: 10, failed: 0, stopping: false, active: [] },
      }],
      ['last_scan.deferred (libraryImporting)', { last_scan: { deferred: 4 } }],
    ];
    for (const [label, patch] of libMutations) {
      view.visibleLibraries = [{ ...baseLib, ...patch }];
      assert.notEqual(view.rowContentSignature(row), baseSig, `LibrariesKind signature must change when ${label} changes`);
    }

    // Scanning progress processed / total / phase (busyLabel) transitions
    view.visibleLibraries = [makeLibrary({
      scanning: true,
      scan_progress: { phase: 'walking', processed: 0, total: 100 },
    })];
    const scanWalking = view.rowContentSignature(row);
    view.visibleLibraries = [makeLibrary({
      scanning: true,
      scan_progress: { phase: 'ingesting', processed: 0, total: 100 },
    })];
    const scanIngesting = view.rowContentSignature(row);
    view.visibleLibraries = [makeLibrary({
      scanning: true,
      scan_progress: { phase: 'ingesting', processed: 25, total: 100 },
    })];
    const scanProgressed = view.rowContentSignature(row);
    view.visibleLibraries = [makeLibrary({
      scanning: true,
      scan_progress: { phase: 'ingesting', processed: 25, total: 200 },
    })];
    const scanTotalChanged = view.rowContentSignature(row);
    assert.notEqual(scanWalking, scanIngesting, 'scan phase (busyLabel) change must update signature');
    assert.notEqual(scanIngesting, scanProgressed, 'busyProcessed change must update signature');
    assert.notEqual(scanProgressed, scanTotalChanged, 'busyTotal change must update signature');

    // Metadata refresh active line & progress transitions
    view.visibleLibraries = [makeLibrary({
      metadata_refresh: {
        refreshing: true,
        processed: 2,
        total: 10,
        failed: 0,
        stopping: false,
        active: [{ title: '盗梦空间', phase: 'tmdb' }],
      },
    })];
    const metaA = view.rowContentSignature(row);
    view.visibleLibraries = [makeLibrary({
      metadata_refresh: {
        refreshing: true,
        processed: 2,
        total: 10,
        failed: 0,
        stopping: false,
        active: [{ title: '星际穿越', phase: 'assets' }],
      },
    })];
    const metaB = view.rowContentSignature(row);
    assert.notEqual(metaA, metaB, 'metadata_refresh active line change must update signature');
  });

  test('GenresKind signature reacts to value, label, count, and cover_url', () => {
    const row = new H.HomeRow('genres:movie', false, new H.GenresKind('movie'));
    const view = new H.LibraryHomeHarness();
    const baseGenre = { value: '878', label: '科幻', count: 12, cover_url: '/images/assets/1/bg.jpg?v=1' };
    view.genresByKind = { movie: [baseGenre] };
    const baseSig = view.rowContentSignature(row);

    const mutations = [
      ['value', { value: '28' }],
      ['label', { label: '科幻片' }],
      ['count', { count: 13 }],
      ['cover_url', { cover_url: '/images/assets/2/bg.jpg?v=2' }],
      ['cover_url cleared', { cover_url: null }],
    ];
    for (const [label, patch] of mutations) {
      view.genresByKind = { movie: [{ ...baseGenre, ...patch }] };
      assert.notEqual(view.rowContentSignature(row), baseSig, `GenresKind signature must change when ${label} changes`);
    }

    // Non-numeric genre values are filtered out by genreTiles() and must not change the signature
    view.genresByKind = { movie: [baseGenre, { value: 'invalid', label: '无效', count: 1, cover_url: null }] };
    assert.equal(view.rowContentSignature(row), baseSig);
  });

  test('UpNextKind signature reacts to playback progress, unwatched_ahead_count, and card metadata', () => {
    const row = new H.HomeRow('up_next', false, new H.UpNextKind());
    const view = new H.LibraryHomeHarness();
    const baseItem = makeUpNextItem();
    view.upNext = [baseItem];
    const baseSig = view.rowContentSignature(row);

    const mutations = [
      ['position_ms', { position_ms: 900000 }],
      ['progress_percent', { progress_percent: 35 }],
      ['progress_percent null vs 0', { progress_percent: null }],
      ['unwatched_ahead_count', { unwatched_ahead_count: 4 }],
      ['season_number', { season_number: 2 }],
      ['episode_number', { episode_number: 3 }],
      ['title', { title: '绝命毒师 S1' }],
      ['year', { year: 2009 }],
      ['overview', { overview: '新的简介' }],
      ['genres', { genres: ['剧情', '惊悚'] }],
      ['episode_still_url', { episode_still_url: '/images/assets/301/s01e03.jpg' }],
      ['episode_still_original_url', { episode_still_original_url: '/images/assets/301/s01e02-orig.jpg' }],
    ];
    for (const [label, patch] of mutations) {
      view.upNext = [{ ...baseItem, ...patch }];
      assert.notEqual(view.rowContentSignature(row), baseSig, `UpNextKind signature must change when ${label} changes`);
    }

    // progress_percent null vs 0 must not collide
    view.upNext = [{ ...baseItem, progress_percent: null }];
    const nullPct = view.rowContentSignature(row);
    view.upNext = [{ ...baseItem, progress_percent: 0 }];
    const zeroPct = view.rowContentSignature(row);
    assert.notEqual(nullPct, zeroPct, 'progress_percent null vs 0 must produce distinct signatures');
  });

  test('refreshUpNext updates upNext and notifies rowSource so LazyForEach re-evaluates keys', async () => {
    const upNextRow = new H.HomeRow('up_next', false, new H.UpNextKind());
    const lib = makeLibrary();
    const libRow = new H.HomeRow('lib:1', false, new H.LibraryRowKind(lib, 'added_at', false, false, false, '', true));
    const view = new H.LibraryHomeHarness();
    view.rows = [upNextRow, libRow];
    view.upNext = [makeUpNextItem({ position_ms: 100000, progress_percent: 10 })];
    view.rowItems[H.LibraryHomeStore.fetchKey(libRow)] = [makeLibraryItem()];
    view.rowSource.setRows(view.rows);

    let reloads = 0;
    view.rowSource.registerDataChangeListener({
      onDataReloaded() { reloads++; },
    });

    const beforeUpNextSig = view.rowContentSignature(upNextRow);
    const beforeLibSig = view.rowContentSignature(libRow);

    const freshItems = [makeUpNextItem({ position_ms: 1500000, progress_percent: 50, unwatched_ahead_count: 4 })];
    H.appModelStub.shared.api = {
      playbackUpNext: async (count) => {
        assert.equal(count, H.LibraryHomeStore.rowCount);
        return { items: freshItems };
      },
    };

    view.refreshUpNext();
    await new Promise((resolve) => setImmediate(resolve));

    assert.equal(reloads, 1, 'refreshUpNext must notify rowSource listeners via onDataReloaded');
    assert.deepEqual(view.upNext, freshItems);
    assert.deepEqual(H.LibraryHomeStore.shared.upNext, freshItems);
    assert.notEqual(view.rowContentSignature(upNextRow), beforeUpNextSig, 'UpNextKind signature must change after refreshUpNext');
    assert.equal(view.rowContentSignature(libRow), beforeLibSig, 'unrelated poster row signature must stay stable');
  });

  test('rowContentSignature stays stable when row content is unchanged across all row kinds', () => {
    const lib = makeLibrary();
    const rows = [
      new H.HomeRow('up_next', false, new H.UpNextKind()),
      new H.HomeRow('favorites', false, new H.FavoritesKind('unwatched_first', false)),
      new H.HomeRow('libraries', false, new H.LibrariesKind()),
      new H.HomeRow('genres:movie', false, new H.GenresKind('movie')),
      new H.HomeRow('lib:1', false, new H.LibraryRowKind(lib, 'added_at', false, false, false, '', true)),
    ];
    const view = new H.LibraryHomeHarness();
    view.upNext = [makeUpNextItem()];
    view.favoritesTotal = 3;
    view.favoritesItems = [H.PosterRowItem.fromFavorite(makeFavoriteItem(), 'https://mc.test')];
    view.visibleLibraries = [lib];
    view.collections = [1];
    view.genresByKind = { movie: [{ value: '878', label: '科幻', count: 12, cover_url: '/images/assets/1/bg.jpg' }] };
    view.rowItems[H.LibraryHomeStore.fetchKey(rows[4])] = [makeLibraryItem()];

    const firstPass = rows.map((r) => view.rowContentSignature(r));

    // Reassign cloned objects with identical rendered fields (simulating a no-op poll sync)
    view.upNext = [makeUpNextItem()];
    view.favoritesItems = [H.PosterRowItem.fromFavorite(makeFavoriteItem(), 'https://mc.test')];
    view.visibleLibraries = [makeLibrary({ stats: { item_count: 99, file_count: 99, total_size_bytes: 9999 } })];
    view.genresByKind = { movie: [{ value: '878', label: '科幻', count: 12, cover_url: '/images/assets/1/bg.jpg' }] };
    view.rowItems[H.LibraryHomeStore.fetchKey(rows[4])] = [makeLibraryItem({ rating: 9.5, file_count: 3 })];

    const secondPass = rows.map((r) => view.rowContentSignature(r));
    assert.deepEqual(secondPass, firstPass, 'signatures must remain identical when rendered content did not change');
  });
});
