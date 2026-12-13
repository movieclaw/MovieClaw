// Host regressions for PR #1351 blocking review fixes:
// 1. Car mini-player dual-engine surface lifecycle & AUDIO_ONLY_SURFACE background playback.
// 2. LiveViewBridge async serialization / epoch cancellation & ensureEnabled probe caching.
// 3. OfflineSubtitleSync & OfflineSmartCache cross-account race + strict same-origin Bearer guard.
// 4. OfflineSmartCache zero main-thread network Binder IPC when disabled or below 40%.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test, describe } = require('node:test');

const root = path.resolve(__dirname, '../..');
const compilerPath = process.env.HARMONY_TYPESCRIPT_PATH || path.join(
  process.env.DEVECO_SDK_HOME || '/Applications/DevEco-Studio.app/Contents/sdk',
  'default/openharmony/ets/build-tools/ets-loader/node_modules/typescript');
const ts = require(compilerPath);

function gate() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

async function drain() {
  for (let i = 0; i < 60; i++) {
    await Promise.resolve();
  }
}

globalThis.Observed = (cls) => cls;
globalThis.ObservedV2 = (cls) => cls;
globalThis.Trace = () => {};
globalThis.Track = () => {};
globalThis.Type = () => {};
globalThis.Monitor = () => () => {};
globalThis.Computed = () => () => {};
globalThis.NavPathStack = class { size() { return 0; } pop() {} };
let xComponentSeq = 0;
globalThis.XComponentController = class {
  constructor() {
    this._id = `surface-${++xComponentSeq}`;
  }
  getXComponentSurfaceId() {
    return this._id;
  }
};

function createRuntime(overrides = {}, fileStubs = {}, timers = globalThis) {
  const cache = new Map();
  const kits = {
    '@kit.MediaKit': {},
    '@kit.AudioKit': {},
    '@kit.BasicServicesKit': { deviceInfo: { productModel: 'host-test' } },
    '@kit.NetworkKit': {},
    '@kit.CoreFileKit': {},
    '@kit.ArkData': {},
    '@kit.ArkTS': {
      util: {
        TextDecoder: class {
          static create() { return new this(); }
          decodeToString(bytes) { return new globalThis.TextDecoder().decode(bytes); }
        },
        TextEncoder: class {
          encode(text) { return new globalThis.TextEncoder().encode(text); }
        },
        generateRandomUUID: () => globalThis.crypto.randomUUID(),
      },
    },
    '@kit.AbilityKit': {
      wantAgent: {
        OperationType: { START_ABILITY: 2 },
        WantAgentFlags: { UPDATE_PRESENT_FLAG: 1 },
        getWantAgent: async () => ({ id: 'agent' }),
      },
    },
    '@kit.AVSessionKit': {},
    '@kit.BackgroundTasksKit': {},
    '@kit.PerformanceAnalysisKit': { hilog: { info() {}, warn() {}, error() {} } },
    '@kit.ArkGraphics2D': {
      hdrCapability: { HDRFormat: { VIDEO_HLG: 1, VIDEO_HDR10: 2, VIDEO_HDR_VIVID: 3 } },
    },
    '@kit.ArkUI': {
      display: {
        FoldStatus: { FOLD_STATUS_UNKNOWN: 0, FOLD_STATUS_EXPANDED: 1 },
        getFoldStatus: () => 1,
        on() {},
        off() {},
        getDefaultDisplaySync: () => ({ width: 1920, height: 1080 }),
      },
      window: { getLastWindow: async () => ({ setPreferredOrientation: async () => {} }), Orientation: {} },
      UIContext: class {},
      PiPWindow: {},
    },
    '@kit.ImageKit': { image: {} },
    '@kit.AssetStoreKit': { asset: {} },
    '@kit.CryptoArchitectureKit': { cryptoFramework: {} },
    '@kit.LiveViewKit': {
      liveViewManager: {
        LayoutType: { LAYOUT_TYPE_PROGRESS: 1 },
        IndicatorType: { INDICATOR_TYPE_UP: 1 },
        LineType: { LINE_TYPE_NORMAL_SOLID_LINE: 1 },
        CapsuleType: { CAPSULE_TYPE_TEXT: 1 },
        isLiveViewEnabled: async () => true,
        startLiveView: async () => {},
        updateLiveView: async () => {},
        stopLiveView: async () => {},
      },
    },
    '@kit.ScanKit': { scanBarcode: {}, scanCore: {} },
    ...overrides,
  };

  function load(file) {
    const resolved = path.resolve(root, file);
    const normalized = resolved.replace(/\\/g, '/');
    for (const [suffix, exportsObj] of Object.entries(fileStubs)) {
      if (normalized.endsWith(suffix)) {
        return exportsObj;
      }
    }
    if (cache.has(resolved)) {
      return cache.get(resolved).exports;
    }
    const module = { exports: {} };
    cache.set(resolved, module);
    const source = ts.transpileModule(readFileSync(resolved, 'utf8'), {
      fileName: resolved.replace(/\.ets$/, '.ts'),
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 },
    }).outputText;

    function importModule(name) {
      if (Object.hasOwn(kits, name)) { return kits[name]; }
      if (name === '@movieclaw/player-engine') { return load('player_engine/Index.ets'); }
      if (name === '@movieclaw/playback') { return load('playback/Index.ets'); }
      if (name.startsWith('.')) { return load(path.resolve(path.dirname(resolved), `${name}.ets`)); }
      throw new Error(`Unmocked module: ${name}`);
    }

    new Function('require', 'module', 'exports', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', source)(
      importModule, module, module.exports,
      (...args) => timers.setTimeout(...args), (id) => timers.clearTimeout(id),
      (...args) => timers.setInterval(...args), (id) => timers.clearInterval(id));
    return module.exports;
  }

  return { load };
}

describe('Blocking #1: Car mini-player dual-engine surface & background audio lifecycle', () => {
  test('AVPlayerEngine skips surfaceId and HDR strategy when opened with AUDIO_ONLY_SURFACE', async () => {
    const stateListeners = [];
    let assignedSurface = 'UNSET';
    let strategyCalled = 0;
    const fakePlayer = {
      state: 'idle',
      duration: 60000,
      set surfaceId(v) { assignedSurface = v; },
      get surfaceId() { return assignedSurface; },
      on(evt, cb) {
        if (evt === 'stateChange') { stateListeners.push(cb); }
      },
      off() {},
      async setPlaybackStrategy() { strategyCalled++; },
      async prepare() {
        this.state = 'prepared';
        stateListeners.forEach((cb) => cb('prepared'));
      },
      async release() {},
      set url(_v) {
        this.state = 'initialized';
        stateListeners.forEach((cb) => cb('initialized'));
      },
    };
    const { load } = createRuntime({
      '@kit.MediaKit': {
        media: { createAVPlayer: async () => fakePlayer, BufferingInfoType: {} },
      },
    });
    const { AUDIO_ONLY_SURFACE, HdrCapabilityProbe } = load('player_engine/Index.ets');
    const { AVPlayerEngine } = load('player_engine/src/main/ets/AVPlayerEngine.ets');
    HdrCapabilityProbe.hdrPassthrough = true;

    const engine = new AVPlayerEngine();
    await engine.open({ url: 'http://nas:8000/stream.mp4', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1 },
      AUDIO_ONLY_SURFACE);
    assert.equal(assignedSurface, 'UNSET');
    assert.equal(strategyCalled, 0);
  });

  test('MpvEngine uses vo=null/vid=no and disables frozen watchdog in AUDIO_ONLY_SURFACE mode', async () => {
    let initOptions = null;
    let mpvCallback = null;
    let intervalCalls = 0;
    const { load } = createRuntime({
      'libmovieclaw_mpv.so': {
        createEngine: () => 42,
        initEngine: async (_h, opts, cb) => { initOptions = opts; mpvCallback = cb; },
        destroyEngine: async () => {},
        command: async (_h, args) => {
          if (args[0] === 'loadfile') {
            queueMicrotask(() => mpvCallback({ type: 'ready' }));
          }
        },
        setProperty: async () => {},
        getProperty: async () => '[]',
        tracks: async () => '[{"id":1,"type":"video"}]',
      },
    }, {}, {
      setTimeout,
      clearTimeout,
      setInterval: (...args) => { intervalCalls++; return setInterval(...args); },
      clearInterval,
    });
    const { AUDIO_ONLY_SURFACE } = load('player_engine/Index.ets');
    const { MpvEngine } = load('player_engine/src/main/ets/MpvEngine.ets');

    const engine = new MpvEngine('');
    await engine.open(
      { url: 'http://nas:8000/index.m3u8', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1, isHls: true },
      AUDIO_ONLY_SURFACE);
    assert.equal(initOptions.vo, 'null');
    assert.equal(initOptions.vid, 'no');
    assert.equal(initOptions.ao, 'ohaudio');
    assert.equal(initOptions.wid, undefined);
    // Watchdog timer must never be armed in audio-only mode
    assert.equal(intervalCalls, 0);
    await engine.release();
  });

  test('PlaybackController ignores mpv frozen, skips onSurfaceReset, and confirms startup on time in AUDIO_ONLY_SURFACE', async () => {
    const { load } = createRuntime();
    const { AUDIO_ONLY_SURFACE, EngineEvent, EngineFailure } = load('player_engine/Index.ets');
    const { PlaybackController, PlaybackIntent } = load('playback/Index.ets');

    const opened = [];
    const engines = [];
    const factory = {
      async create(id) {
        const eng = {
          id,
          onEvent: () => {},
          seeks: [],
          async open(_src, surfaceId) { opened.push({ id, surfaceId }); },
          async attachSubtitle() {},
          async play() {},
          async pause() {},
          async seek(ms) { this.seeks.push(ms); },
          async setRate() {},
          async setGain() {},
          async tracks() { return []; },
          async selectTrack() {},
          async setSubtitleStyle() {},
          async release() {},
        };
        engines.push(eng);
        return eng;
      },
    };
    const media = {
      originMs: 0,
      durationMs: 120000,
      async acquire() {
        return {
          source: { url: '', fd: 7, length: 1000, subtitleUrl: '', subtitleFd: -1 },
          async close() {},
        };
      },
    };

    const controller = new PlaybackController(factory);
    let surfaceResetCalls = 0;
    controller.onSurfaceReset = async () => { surfaceResetCalls++; return 'new-surface'; };

    const intent = new PlaybackIntent();
    intent.positionMs = 15000;
    await controller.open(media, AUDIO_ONLY_SURFACE, intent, 'auto');
    assert.equal(opened.length, 1);
    assert.equal(opened[0].id, 'avplayer');
    assert.equal(opened[0].surfaceId, AUDIO_ONLY_SURFACE);

    // Emit advancing time without firstFrame -> unblocks deferred seek & confirms startup
    const timeEvt = new EngineEvent();
    timeEvt.type = 'time';
    timeEvt.positionMs = 500;
    timeEvt.durationMs = 120000;
    engines[0].onEvent(timeEvt);
    await drain();
    assert.deepEqual(engines[0].seeks, [15000]);

    // Trigger fallback from avplayer -> mpv in AUDIO_ONLY_SURFACE: must NOT call onSurfaceReset
    const errEvt = new EngineEvent();
    errEvt.type = 'error';
    errEvt.failure = new EngineFailure('decode', 5400106, 'decode failed');
    engines[0].onEvent(errEvt);
    await drain();
    assert.equal(surfaceResetCalls, 0);
    assert.equal(opened.length, 2);
    assert.equal(opened[1].id, 'mpv');
    assert.equal(opened[1].surfaceId, AUDIO_ONLY_SURFACE);

    // Spurious frozen event on mpv in AUDIO_ONLY_SURFACE must be ignored (no reopen, no surface reset)
    const frozenEvt = new EngineEvent();
    frozenEvt.type = 'frozen';
    frozenEvt.positionMs = 16000;
    engines[1].onEvent(frozenEvt);
    await drain();
    assert.equal(opened.length, 2);
    assert.equal(surfaceResetCalls, 0);

    await controller.release();
  });

  test('TvPlaybackHost detaches to background audio without deadlocking onSurfaceReset and reattaches fresh surface on reopen', async () => {
    const openCalls = [];
    let currentPhase = 'playing';
    let currentEngine = 'mpv';
    let detachedToAudioOnly = 0;

    const { load } = createRuntime({}, {
      '/playback/Index.ets': {
        PlaybackController: class {
          constructor() {
            this.onSnapshot = () => {};
            this.onEvent = () => {};
            this.onSeekOutsideWindow = () => {};
            this.onFailure = () => {};
            this.onSurfaceReset = null;
          }
          current() { return { phase: currentPhase, engine: currentEngine, playing: true, durationMs: 60000, positionMs: 12000 }; }
          async open(_media, surface, intent, pref) { openCalls.push({ surface, pos: intent.positionMs, pref }); }
          detachSurfaceToAudioOnly() { detachedToAudioOnly++; }
          setSubtitleStyle() {}
          async release() {}
        },
        PlaybackGuard: class { setEpisodeCommands() {} async stop() {} },
        PlaybackIntent: class { constructor() { this.positionMs = 0; this.paused = false; this.rate = 1; } },
        PlaybackOwnership: { claim() {}, release() {} },
        PlaybackSessionCoordinator: class { close() {} },
        PlaybackSnapshot: class {},
        SkipSegments: class {},
        SubtitleCue: class {},
        assToSrt: (s) => s,
        parseSubtitleCues: () => [],
        subtitleCueTextAt: () => '',
      },
      '/common/AppModel.ets': { AppModel: { shared: { api: null }, origin: () => 'http://nas:8000' } },
      '/common/ContinuationBridge.ets': { ContinuationBridge: { shared: () => ({ clearActive() {}, setActive() {} }) } },
      '/common/ImageUrls.ets': { ImageUrls: { resolve: () => null } },
      '/player/PlayerPrefs.ets': {
        PlayerPrefs: {
          engine: () => 'auto',
          subtitleStyle: async () => ({ fontScale: 5.2, bottomPercent: 8, background: true, nativeAss: false }),
        },
      },
      '/offline/OfflineStore.ets': { OfflineStore: { shared: { key: () => null, unit: () => null, spec: () => null } } },
      '/offline/OfflineSmartCache.ets': { OfflineSmartCache: { shared: { maybePrefetchNext() {}, maybeEvictWatched() { return 0; } } } },
      '/offline/OfflineSubtitleSync.ets': { OfflineSubtitleSync: { shared: { syncWaiting: async () => {} } } },
      '/offline/OfflineViewingRecorder.ets': { OfflineViewingRecorder: class {} },
      '/playback/MpvTrust.ets': { MpvTrust: { caBundlePath: () => '' } },
      '/playback/PhoneMedia.ets': {
        PhoneMedia: class {},
        playbackUrl: (origin, u) => `${origin}${u}`,
        downloadPgsSidecar: async () => '',
        readSubtitleTextFile: () => '',
        removePgsSidecar: () => {},
      },
      '/playback/PgsPrepareGuard.ets': { PgsPrepareGuard: class {}, PgsPrepareTracker: class { reset() {} } },
    });

    const { AUDIO_ONLY_SURFACE } = load('player_engine/Index.ets');
    const { TvPlaybackHost } = load('entry/src/main/ets/tv/playback/TvPlaybackHost.ets');
    const { PlayRequest } = load('entry/src/main/ets/playback/PlayRequest.ets');

    const host = new TvPlaybackHost(new PlayRequest(1, 10, 1, 1, 100, 0, 'Demo', 'S1E1', '', true), 'harmony_car');
    host.session = {
      decision: { outcome: 'plan', tier: 0, file_id: 100, audio_tracks: [], subtitles: [] },
      stream_url: '/api/stream/100',
      subtitle_urls: [],
      start_ms: 0,
      timeline: 'file',
      watch: { duration_ms: 60000 },
    };
    host.positionMs = 12000;

    // 1. Mount page -> prepareSurfaceForPageMount bumps gen & creates fresh controller
    const gen0 = host.surfaceGeneration;
    const ctrl0 = host.surfaceController;
    host.prepareSurfaceForPageMount();
    assert.equal(host.surfaceGeneration, gen0 + 1);
    assert.notEqual(host.surfaceController, ctrl0);

    // Stale generation onLoad is ignored
    host.surfaceReady(gen0);
    assert.equal(openCalls.length, 0);

    // Matching generation attaches live surface
    const surface1 = host.surfaceController.getXComponentSurfaceId();
    host.surfaceReady(host.surfaceGeneration);
    await drain();
    assert.equal(openCalls.length, 1);
    assert.equal(openCalls[0].surface, surface1);

    // 2. Minimize CarPlayerPage -> detachSurfaceForBackgroundAudio switches mpv to AUDIO_ONLY_SURFACE
    host.detachSurfaceForBackgroundAudio();
    await drain();
    assert.equal(detachedToAudioOnly, 1);
    assert.equal(openCalls.length, 2);
    assert.equal(openCalls[1].surface, AUDIO_ONLY_SURFACE);
    assert.equal(openCalls[1].pos, 12000);

    // 3. onSurfaceReset in background audio mode returns AUDIO_ONLY_SURFACE immediately (no hang)
    const resetResult = await host.controller.onSurfaceReset();
    assert.equal(resetResult, AUDIO_ONLY_SURFACE);

    // 4. Reopen CarPlayerPage -> fresh controller + new generation -> reattaches onto live surface
    const ctrl1 = host.surfaceController;
    host.prepareSurfaceForPageMount();
    assert.notEqual(host.surfaceController, ctrl1);
    const surface2 = host.surfaceController.getXComponentSurfaceId();
    assert.notEqual(surface2, surface1);
    host.positionMs = 24000;
    host.surfaceReady(host.surfaceGeneration);
    await drain();
    assert.equal(openCalls.length, 3);
    assert.equal(openCalls[2].surface, surface2);
    assert.equal(openCalls[2].pos, 24000);
  });
});

describe('Blocking #2: LiveViewBridge async race and ensureEnabled probe caching', () => {
  const fakeCtx = { abilityInfo: { bundleName: 'com.movieclaw.app', name: 'EntryAbility' } };

  test('stopDownload racing in-flight syncDownload prevents orphaned LiveView', async () => {
    const probeGate = gate();
    const calls = [];
    const { load } = createRuntime({
      '@kit.LiveViewKit': {
        liveViewManager: {
          LayoutType: { LAYOUT_TYPE_PROGRESS: 1 },
          IndicatorType: { INDICATOR_TYPE_UP: 1 },
          LineType: { LINE_TYPE_NORMAL_SOLID_LINE: 1 },
          CapsuleType: { CAPSULE_TYPE_TEXT: 1 },
          isLiveViewEnabled: () => probeGate.promise,
          startLiveView: async () => { calls.push('start'); },
          updateLiveView: async () => { calls.push('update'); },
          stopLiveView: async () => { calls.push('stop'); },
        },
      },
    });
    const { LiveViewBridge } = load('entry/src/main/ets/common/LiveViewBridge.ets');
    const { DownloadLiveSnapshot } = load('entry/src/main/ets/common/LiveViewModel.ets');

    const snap = new DownloadLiveSnapshot('Dune', '', 100, 1000, 50, 0, false);
    const syncP = LiveViewBridge.shared.syncDownload(fakeCtx, snap, true);
    const stopP = LiveViewBridge.shared.stopDownload(fakeCtx);
    probeGate.resolve(true);
    await Promise.all([syncP, stopP]);
    assert.deepEqual(calls, []);
  });

  test('stopDownload during active startLiveView immediately compensates with stopLiveView', async () => {
    const startGate = gate();
    const calls = [];
    const { load } = createRuntime({
      '@kit.LiveViewKit': {
        liveViewManager: {
          LayoutType: { LAYOUT_TYPE_PROGRESS: 1 },
          IndicatorType: { INDICATOR_TYPE_UP: 1 },
          LineType: { LINE_TYPE_NORMAL_SOLID_LINE: 1 },
          CapsuleType: { CAPSULE_TYPE_TEXT: 1 },
          isLiveViewEnabled: async () => true,
          startLiveView: async () => { calls.push('start'); await startGate.promise; },
          updateLiveView: async () => { calls.push('update'); },
          stopLiveView: async () => { calls.push('stop'); },
        },
      },
    });
    const { LiveViewBridge } = load('entry/src/main/ets/common/LiveViewBridge.ets');
    const { DownloadLiveSnapshot } = load('entry/src/main/ets/common/LiveViewModel.ets');

    const snap = new DownloadLiveSnapshot('Dune', '', 100, 1000, 50, 0, false);
    const syncP = LiveViewBridge.shared.syncDownload(fakeCtx, snap, true);
    await drain();
    assert.deepEqual(calls, ['start']);

    // Cancel/finish arrives while startLiveView is still awaiting system IPC
    const stopP = LiveViewBridge.shared.stopDownload(fakeCtx);
    startGate.resolve();
    await Promise.all([syncP, stopP]);
    assert.deepEqual(calls, ['start', 'stop']);
  });

  test('ensureEnabled caches in-flight promise and re-probes on next download epoch after false', async () => {
    let probeCount = 0;
    let probeResult = false;
    const calls = [];
    const { load } = createRuntime({
      '@kit.LiveViewKit': {
        liveViewManager: {
          LayoutType: { LAYOUT_TYPE_PROGRESS: 1 },
          IndicatorType: { INDICATOR_TYPE_UP: 1 },
          LineType: { LINE_TYPE_NORMAL_SOLID_LINE: 1 },
          CapsuleType: { CAPSULE_TYPE_TEXT: 1 },
          isLiveViewEnabled: async () => { probeCount++; return probeResult; },
          startLiveView: async () => { calls.push('start'); },
          updateLiveView: async () => { calls.push('update'); },
          stopLiveView: async () => { calls.push('stop'); },
        },
      },
    });
    const { LiveViewBridge } = load('entry/src/main/ets/common/LiveViewBridge.ets');
    const { DownloadLiveSnapshot } = load('entry/src/main/ets/common/LiveViewModel.ets');

    const snap = new DownloadLiveSnapshot('Dune', '', 100, 1000, 50, 0, false);
    // Epoch 0: returns false; second sync in same epoch does not re-probe
    await LiveViewBridge.shared.syncDownload(fakeCtx, snap, true);
    await LiveViewBridge.shared.syncDownload(fakeCtx, snap, true);
    assert.equal(probeCount, 1);
    assert.deepEqual(calls, []);

    // End download -> bumps epoch -> user enables Live View -> next download re-probes & starts
    await LiveViewBridge.shared.stopDownload(fakeCtx);
    probeResult = true;
    await LiveViewBridge.shared.syncDownload(fakeCtx, snap, true);
    assert.equal(probeCount, 2);
    assert.deepEqual(calls, ['start']);
  });
});

describe('Blocking #3: OfflineSubtitleSync & OfflineSmartCache cross-account race and Bearer token guard', () => {
  test('isSameOrigin enforces strict scheme+host+port equality and rejects spoofed URLs', () => {
    const { load } = createRuntime({}, {
      '/common/AppModel.ets': { AppModel: { shared: { client: null }, origin: () => '' } },
      '/offline/OfflineDisk.ets': { OfflineDisk: {} },
      '/offline/OfflineStore.ets': { OfflineStore: { shared: { key: () => null } } },
    });
    const { OfflineSubtitleSync } = load('entry/src/main/ets/offline/OfflineSubtitleSync.ets');

    assert.equal(OfflineSubtitleSync.isSameOrigin('http://nas:8000/api/sub.srt', 'http://nas:8000'), true);
    assert.equal(OfflineSubtitleSync.isSameOrigin('https://NAS.example.com/sub.srt', 'https://nas.example.com:443'), true);
    assert.equal(OfflineSubtitleSync.isSameOrigin('http://[::1]:8000/sub.srt', 'http://[::1]:8000'), true);
    // Spoof & cross-origin cases must all be rejected
    assert.equal(OfflineSubtitleSync.isSameOrigin('http://nas:8000.evil.com/sub.srt', 'http://nas:8000'), false);
    assert.equal(OfflineSubtitleSync.isSameOrigin('http://nas.evil.com:8000/sub.srt', 'http://nas:8000'), false);
    assert.equal(OfflineSubtitleSync.isSameOrigin('http://nas:8000@evil.com/sub.srt', 'http://nas:8000'), false);
    assert.equal(OfflineSubtitleSync.isSameOrigin('https://nas:8000/sub.srt', 'http://nas:8000'), false);
    assert.equal(OfflineSubtitleSync.isSameOrigin('https://cdn.thirdparty.net/sub.srt', 'http://nas:8000'), false);
  });

  test('OfflineSubtitleSync only sends Bearer token to same-origin URLs and aborts disk write on account switch', async () => {
    const httpCalls = [];
    const diskWrites = [];
    let activeOwner = 'acct-A';
    let currentOrigin = 'http://nas-a:8000';
    let currentToken = 'token-A';
    const manifestGate = gate();
    const fetchGate = gate();

    const { OfflinePlaybackSpec, OfflineUnit, OfflineUnitState } = createRuntime().load(
      'entry/src/main/ets/offline/OfflineModels.ets');
    const unit = new OfflineUnit(10, 1, 0, 0, '1080p', '1080p', OfflineUnitState.done, 1000, 'mp4', 1000);
    unit.completedAt = 2000;
    const spec = new OfflinePlaybackSpec(1000, '[]', '[]', '[{"ref":"a0"}]', 'a0', [], [], '1080p', 'h264', 'mp4');

    const { load } = createRuntime({
      '@kit.NetworkKit': {
        http: {
          RequestMethod: { GET: 'GET' },
          HttpDataType: { ARRAY_BUFFER: 1, STRING: 0 },
          createHttp: () => ({
            async request(url, opts) {
              httpCalls.push({ url, auth: opts.header?.Authorization ?? null });
              if (url.includes('wait-switch')) {
                await fetchGate.promise;
              }
              return { responseCode: 200, result: new ArrayBuffer(8) };
            },
            destroy() {},
          }),
        },
      },
    }, {
      '/common/AppModel.ets': {
        AppModel: {
          shared: { client: { getToken: () => currentToken } },
          origin: () => currentOrigin,
        },
      },
      '/offline/OfflineStore.ets': {
        OfflineStore: { shared: { key: () => activeOwner } },
      },
      '/offline/OfflineDisk.ets': {
        OfflineDisk: {
          unitFile: (owner, item, file) => `/${owner}/${item}/${file}/unit.json`,
          playbackFile: (owner, item, file) => `/${owner}/${item}/${file}/playback.json`,
          unitDir: (owner, item, file) => `/${owner}/${item}/${file}`,
          readUnit: () => unit,
          readSpec: () => spec,
          exists: () => false,
          writeBuffer: (p) => diskWrites.push(p),
          writeJSON: (p) => diskWrites.push(p),
          remove: (p) => diskWrites.push(`rm:${p}`),
        },
      },
    });
    const { OfflineSubtitleSync } = load('entry/src/main/ets/offline/OfflineSubtitleSync.ets');

    // Scenario A: mixed same-origin & cross-origin subtitle URLs while active owner stays acct-A
    const apiA = {
      offlineManifest: async () => ({
        file_id: 10,
        audio_tracks: [{ ref: 'a0' }],
        default_audio: 'a0',
        subtitles: [
          { track_ref: 'external:local.srt', format: 'srt', language: 'zho', title: 'Local', is_default: false, is_forced: false, is_ai: false, embedded: false, url: '/api/subs/local.srt' },
          { track_ref: 'external:cdn.srt', format: 'srt', language: 'eng', title: 'CDN', is_default: false, is_forced: false, is_ai: false, embedded: false, url: 'https://cdn.evil.test/cdn.srt' },
        ],
      }),
    };
    await OfflineSubtitleSync.shared.syncWaiting(unit, 'acct-A', apiA, 5000);
    assert.equal(httpCalls.length, 2);
    assert.equal(httpCalls[0].url, 'http://nas-a:8000/api/subs/local.srt');
    assert.equal(httpCalls[0].auth, 'Bearer token-A');
    assert.equal(httpCalls[1].url, 'https://cdn.evil.test/cdn.srt');
    assert.equal(httpCalls[1].auth, null);
    assert.ok(diskWrites.length > 0);

    // Scenario B: account switches mid-fetch -> must abort with ZERO disk writes
    httpCalls.length = 0;
    diskWrites.length = 0;
    const unit2 = new OfflineUnit(11, 1, 0, 0, '1080p', '1080p', OfflineUnitState.done, 1000, 'mp4', 1001);
    unit2.completedAt = 2001;
    const apiB = {
      offlineManifest: () => manifestGate.promise,
    };
    const syncP = OfflineSubtitleSync.shared.syncWaiting(unit2, 'acct-A', apiB, 5000);
    manifestGate.resolve({
      file_id: 11,
      audio_tracks: [{ ref: 'a0' }],
      default_audio: 'a0',
      subtitles: [
        { track_ref: 'external:slow.srt', format: 'srt', language: 'zho', title: 'Slow', is_default: false, is_forced: false, is_ai: false, embedded: false, url: '/api/subs/wait-switch.srt' },
      ],
    });
    await drain();
    // Switch account while subtitle download is in flight
    activeOwner = 'acct-B';
    currentOrigin = 'http://nas-b:9000';
    currentToken = 'token-B';
    fetchGate.resolve();
    await syncP;
    assert.equal(httpCalls.length, 1);
    assert.equal(httpCalls[0].auth, 'Bearer token-A');
    assert.deepEqual(diskWrites, []);
  });
});

describe('Blocking #4 & #3b: OfflineSmartCache zero Binder IPC on hot path & cross-account prefetch guard', () => {
  test('maybePrefetchNext performs 0 network IPC calls when disabled or below 40%, and aborts enqueue after account switch', async () => {
    let defaultNetCalls = 0;
    let netCapsCalls = 0;
    let downloaderStarts = 0;
    let activeOwner = 'acct-A';
    const manifestGate = gate();

    const { load } = createRuntime({
      '@kit.NetworkKit': {
        connection: {
          NetBearType: { BEARER_WIFI: 1 },
          getDefaultNetSync: () => { defaultNetCalls++; return { netId: 1 }; },
          getNetCapabilitiesSync: () => { netCapsCalls++; return { bearerTypes: [1] }; },
        },
      },
    }, {
      '/offline/OfflineStore.ets': {
        OfflineStore: {
          shared: {
            get owner() { return activeOwner ? { key: activeOwner } : null; },
            key: () => activeOwner,
            serverSupported: true,
            units: new Map(),
          },
        },
      },
      '/offline/OfflineDownloader.ets': {
        OfflineDownloader: {
          shared: {
            start: () => { downloaderStarts++; },
            delete: () => {},
          },
        },
      },
    });
    const { OfflineSmartCache } = load('entry/src/main/ets/offline/OfflineSmartCache.ets');
    const cache = OfflineSmartCache.shared;
    const api = { offlineManifest: () => manifestGate.promise };

    // Default wifiPrefetchNext === false: hot path must NOT touch NetworkKit IPC
    cache.maybePrefetchNext(api, 200, 600000, 1000000);
    assert.equal(defaultNetCalls, 0);
    assert.equal(netCapsCalls, 0);

    // Enabled, but progress < 40% or short duration: still 0 IPC calls
    cache.wifiPrefetchNext = true;
    cache.maybePrefetchNext(api, 200, 300000, 1000000);
    cache.maybePrefetchNext(api, 200, 30000, 45000);
    assert.equal(defaultNetCalls, 0);
    assert.equal(netCapsCalls, 0);

    // Enabled & past 40%: performs 1 Wi-Fi check and fires offlineManifest
    cache.maybePrefetchNext(api, 200, 500000, 1000000);
    assert.equal(defaultNetCalls, 1);
    assert.equal(netCapsCalls, 1);

    // Switch account before offlineManifest resolves -> must NOT enqueue into OfflineDownloader
    activeOwner = 'acct-B';
    manifestGate.resolve({ profiles: [{ profile: '1080p', label: '1080p', expected_bytes: 1000 }] });
    await drain();
    assert.equal(downloaderStarts, 0);
  });
});
