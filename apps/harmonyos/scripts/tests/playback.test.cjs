// Host regressions execute the production ArkTS with mocked platform boundaries.
// Use the TypeScript compiler shipped with DevEco; no project dependencies change.
const assert = require('node:assert/strict');
const { existsSync, readFileSync } = require('node:fs');
const path = require('node:path');
const { test, describe } = require('node:test');

const root = path.resolve(__dirname, '../..');
const compilerPath = process.env.HARMONY_TYPESCRIPT_PATH || path.join(
  process.env.DEVECO_SDK_HOME || '/Applications/DevEco-Studio.app/Contents/sdk',
  'default/openharmony/ets/build-tools/ets-loader/node_modules/typescript');
const ts = require(compilerPath);
const pending = () => new Promise(() => {});
const gate = () => {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
};
async function drain() { for (let i = 0; i < 80; i++) { await Promise.resolve(); } }

// Fold/orientation enums mirror the SDK values PhonePlaybackHost and FoldState read.
const windowOrientations = { UNSPECIFIED: 0, PORTRAIT: 1, LANDSCAPE: 2, AUTO_ROTATION: 3,
  AUTO_ROTATION_PORTRAIT: 4, AUTO_ROTATION_LANDSCAPE: 5, AUTO_ROTATION_RESTRICTED: 6, UNLOCKED: 7, LOCKED: 8 };
function foldDisplayMock(hdrFormats = undefined) {
  const foldStatus = { FOLD_STATUS_UNKNOWN: 0, FOLD_STATUS_EXPANDED: 1, FOLD_STATUS_HALF_FOLDED: 2, FOLD_STATUS_FOLDED: 3 };
  return { FoldStatus: foldStatus, getFoldStatus: () => foldStatus.FOLD_STATUS_EXPANDED,
    on() {}, off() {}, getDefaultDisplaySync: () => ({ width: 1216, height: 2688, hdrFormats }) };
}

// The ets-loader transpiler keeps V2 decorators and two ArkUI globals as bare
// identifiers; the on-device runtime provides them. Inert stand-ins let
// @ObservedV2 classes load and construct here (no observation needed — host
// tests read plain fields and call methods).
globalThis.Observed = (cls) => cls;
globalThis.ObservedV2 = (cls) => cls;
globalThis.Trace = () => {};
globalThis.Track = () => {};
globalThis.Type = () => {};
globalThis.Monitor = () => () => {};
globalThis.Computed = () => () => {};
globalThis.NavPathStack = class { size() { return 0; } pop() {} };
globalThis.XComponentController = class {};

function runtime(overrides = {}, timers = globalThis) {
  const cache = new Map();
  const kits = {
    '@kit.MediaKit': {}, '@kit.AudioKit': {}, '@kit.BasicServicesKit': { deviceInfo: { productModel: 'host-test' } },
    '@kit.NetworkKit': {}, '@kit.CoreFileKit': {}, '@kit.ArkData': {},
    '@kit.ArkTS': (() => {
      class TextDecoderShim {
        decodeToString(bytes) { return new globalThis.TextDecoder().decode(bytes); }
        decodeWithStream(bytes) { return new globalThis.TextDecoder().decode(bytes); }
      }
      TextDecoderShim.create = () => new TextDecoderShim();
      class TextEncoderShim {
        encode(text) { return new globalThis.TextEncoder().encode(text); }
        encodeInto(text, destination) { return new globalThis.TextEncoder().encodeInto(text, destination); }
      }
      return { util: { TextDecoder: TextDecoderShim, TextEncoder: TextEncoderShim,
        generateRandomUUID: () => globalThis.crypto.randomUUID(),
        Base64Helper: class { encodeToString(text) { return Buffer.from(text).toString('base64'); } } } };
    })(),
    '@kit.AbilityKit': {}, '@kit.AVSessionKit': {}, '@kit.BackgroundTasksKit': {},
    '@kit.PerformanceAnalysisKit': { hilog: { info() {}, warn() {}, error() {} } },
    '@kit.ArkGraphics2D': {
      // SDK 真实值（@ohos.graphics.hdrCapability）：NONE=0、VIDEO_HLG=1、
      // VIDEO_HDR10=2、VIDEO_HDR_VIVID=3、IMAGE_HDR_*(4..7)。
      hdrCapability: { HDRFormat: { VIDEO_HLG: 1, VIDEO_HDR10: 2, VIDEO_HDR_VIVID: 3 } },
    },
    '@kit.ArkUI': {
      display: foldDisplayMock(),
      window: { getLastWindow: async () => ({ setPreferredOrientation: async () => {} }), Orientation: windowOrientations },
      UIContext: class {}, PiPWindow: {},
    },
    '@kit.ImageKit': { image: {} },
    '@kit.AssetStoreKit': { asset: {} },
    '@kit.CryptoArchitectureKit': { cryptoFramework: {} },
    '@kit.LiveViewKit': { liveViewManager: {} },
    '@kit.ScanKit': { scanBarcode: {}, scanCore: {} },
    '@ohos/hypium': {
      describe,
      it: (name, level, run) => test(name, run),
      expect: (value) => ({
        assertEqual: (other) => assert.equal(value, other),
        assertTrue: () => assert.equal(value, true),
        assertFalse: () => assert.equal(value, false),
        assertContain: (other) => assert.ok(value.includes(other)),
        assertNull: () => assert.equal(value, null),
        assertNotNull: () => assert.notEqual(value, null),
        assertUndefined: () => assert.equal(value, undefined),
        assertNotEquals: (other) => assert.notEqual(value, other),
        assertLarger: (other) => assert.ok(value > other),
        assertLargerOrEqual: (other) => assert.ok(value >= other),
        assertLess: (other) => assert.ok(value < other),
        assertLessOrEqual: (other) => assert.ok(value <= other),
      }),
    },
    ...overrides,
  };
  function load(file) {
    file = path.resolve(root, file);
    if (file.replace(/\\/g, '/').endsWith('/offline/OfflineDisk.ets')) { return { OfflineDisk: { fileSize: () => 100 } }; }
    if (file.replace(/\\/g, '/').endsWith('/common/DevConfig.ets') && !existsSync(file)) {
      return { DevConfig: { isDev: false, lanServer: '', lanUsername: '', lanPassword: '', wanServer: '', wanUsername: '', wanPassword: '', forceTvMode: false } };
    }
    if (cache.has(file)) { return cache.get(file).exports; }
    const module = { exports: {} };
    cache.set(file, module);
    const source = ts.transpileModule(readFileSync(file, 'utf8'), {
      fileName: file.replace(/\.ets$/, '.ts'),
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 },
    }).outputText;
    function importModule(name) {
      if (Object.hasOwn(kits, name)) { return kits[name]; }
      if (name === '@movieclaw/player-engine') { return load('player_engine/Index.ets'); }
      if (name === '@movieclaw/playback') { return load('playback/Index.ets'); }
      if (name.startsWith('.')) { return load(path.resolve(path.dirname(file), `${name}.ets`)); }
      throw new Error(`Unmocked platform boundary: ${name}`);
    }
    new Function('require', 'module', 'exports', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', source)(
      importModule, module, module.exports,
      (...args) => timers.setTimeout(...args), (id) => timers.clearTimeout(id),
      (...args) => timers.setInterval(...args), (id) => timers.clearInterval(id));
    return module.exports;
  }
  return load;
}

// Run the same shared suites registered by the on-device Hypium runner.
const shared = runtime();
for (const suite of ['PlaybackController', 'PlaybackSession', 'PlaybackGateway', 'HomeRows', 'StaleLoadGuard', 'PgsPrepareGuard', 'PlayerInteraction', 'PlaybackTrackSelection', 'AppLanguage', 'Chapters', 'PlayerDiagnostics', 'HarmonyUpgrades', 'HarmonyPhase2']) {
  shared(`entry/src/test/${suite}.test.ets`).default();
}

function clock() {
  let now = 0; let sequence = 0;
  const tasks = new Map();
  return {
    setTimeout(fn, ms) { const id = ++sequence; tasks.set(id, { fn, at: now + ms }); return id; },
    clearTimeout(id) { tasks.delete(id); },
    setInterval() { return ++sequence; }, clearInterval() {},
    async advance(ms) {
      const end = now + ms;
      for (;;) {
        const next = [...tasks].filter(([, task]) => task.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!next) { break; }
        now = next[1].at; tasks.delete(next[0]); next[1].fn(); await drain();
      }
      now = end; await drain();
    },
  };
}

function playerFixture({ engineId = 'avplayer', play = async () => {}, release = async () => {} } = {}) {
  const timers = clock(); const load = runtime({}, timers);
  const { PlaybackController, PlaybackIntent } = load('playback/Index.ets');
  const { EngineEvent } = load('player_engine/Index.ets');
  let closes = 0;
  const engine = {
    id: engineId, onEvent() {}, open: async () => {}, play, pause: async () => {},
    seek: async () => {}, setRate: async () => {}, setGain: async () => {},
    setSubtitleStyle: async () => {}, release,
    // c4f8604e8 起 avp 的 restoreTracks 无条件反选内核字幕轨（宿主自绘防双字
    // 幕），fixture 必须实现完整 PlayerEngine 接口，否则首帧后的延迟恢复任务
    // 抛 TypeError → recover('internal')，startup deadline 系列全挂。
    tracks: async () => [], selectTrack: async () => {},
  };
  const media = {
    originMs: 0, durationMs: 100000,
    acquire: async () => ({ source: { fd: -1, subtitleFd: -1, url: 'fixture', subtitleUrl: '', length: 0 },
      close: async () => { closes++; } }),
  };
  const controller = new PlaybackController({ create: async () => engine });
  const emit = (type, fields = {}) => engine.onEvent(Object.assign(new EngineEvent(), { type }, fields));
  return { timers, engine, media, controller, intent: new PlaybackIntent(), emit, closes: () => closes };
}

test('startup deadline covers a play call that never acknowledges, then permits retry', async () => {
  const f = playerFixture({ play: pending }); const failures = [];
  f.controller.onFailure = (failure) => failures.push(failure.kind);
  const opening = f.controller.open(f.media, 'surface', f.intent);
  await drain(); assert.equal(f.controller.current().phase, 'ready');
  await f.timers.advance(25000); await opening;
  assert.equal(f.controller.current().phase, 'failed'); assert.deepEqual(failures, ['timeout']);
  assert.equal(f.closes(), 1);
  f.engine.play = async () => f.emit('firstFrame');
  await f.controller.open(f.media, 'retry', f.intent);
  assert.equal(f.controller.current().firstFrame, true);
  await f.timers.advance(25000); assert.equal(failures.length, 1);
  await f.controller.release();
});

test('playing state alone does not satisfy the first-frame deadline', async () => {
  const f = playerFixture();
  await f.controller.open(f.media, 'surface', f.intent);
  f.emit('state', { state: 'playing' });
  await f.timers.advance(24999); assert.equal(f.controller.current().failure, null);
  await f.timers.advance(1); assert.equal(f.controller.current().failure.kind, 'timeout');
  await f.controller.release();
});

test('first frame cancels the startup deadline', async () => {
  const f = playerFixture();
  await f.controller.open(f.media, 'surface', f.intent);
  f.emit('firstFrame'); await f.timers.advance(30000);
  assert.equal(f.controller.current().failure, null);
  await f.controller.release();
});

for (const action of ['pause', 'interrupt', 'release']) {
  test(`after first frame, ${action} cancels an unacknowledged resume`, async () => {
    const f = playerFixture();
    await f.controller.open(f.media, 'surface', f.intent); f.emit('firstFrame');
    await f.controller.pause(); f.engine.play = pending;
    let resumed = false;
    const resuming = f.controller.play().then(() => { resumed = true; }); await drain();
    const stopping = action === 'interrupt' ? f.emit('interrupt', { hint: 'pause' }) : f.controller[action]();
    await drain(); assert.equal(resumed, true); await stopping; await resuming;
    await f.timers.advance(30000);
    assert.equal(f.controller.current().failure, null);
    assert.equal(f.controller.current().phase === 'failed', false);
    await f.controller.release();
  });
}

test('after first frame, acknowledged resume clears its deadline but a blocked resume still times out', async () => {
  const f = playerFixture();
  await f.controller.open(f.media, 'surface', f.intent); f.emit('firstFrame');
  await f.controller.pause(); await f.controller.play(); await f.timers.advance(30000);
  assert.equal(f.controller.current().failure, null);
  await f.controller.pause(); f.engine.play = pending;
  const resuming = f.controller.play(); await drain();
  f.emit('firstFrame'); // A duplicate frame callback cannot acknowledge the play command.
  await f.timers.advance(25000); await resuming;
  assert.equal(f.controller.current().failure.kind, 'timeout'); await f.controller.release();
});

test('late rejection of a cancelled resume cannot fail a replacement episode', async () => {
  const f = playerFixture(); let rejectPlay;
  await f.controller.open(f.media, 'old', f.intent); f.emit('firstFrame'); await f.controller.pause();
  f.engine.play = () => new Promise((resolve, reject) => { rejectPlay = reject; });
  const resuming = f.controller.play(); await drain();
  const pausing = f.controller.pause(); await drain();
  await f.timers.advance(30000); await pausing; await resuming;
  assert.equal(f.controller.current().failure, null);
  f.engine.play = async () => f.emit('firstFrame');
  await f.controller.open(f.media, 'new', f.intent); rejectPlay(new Error('old play rejected'));
  await drain(); await f.timers.advance(30000);
  assert.equal(f.controller.current().failure, null); await f.controller.release();
});

test('MPV requires clock advancement and never invents a first-frame event', async () => {
  const f = playerFixture({ engineId: 'mpv' }); f.intent.positionMs = 42000;
  await f.controller.open(f.media, 'surface', f.intent, 'mpv');
  f.emit('time', { positionMs: 42000 }); await f.timers.advance(24000);
  assert.equal(f.controller.current().failure, null);
  f.emit('time', { positionMs: 42500 }); await f.timers.advance(30000);
  assert.equal(f.controller.current().failure, null); assert.equal(f.controller.current().firstFrame, false);
  await f.controller.release();
});

test('MPV frozen clock reaches the startup deadline', async () => {
  const f = playerFixture({ engineId: 'mpv' });
  await f.controller.open(f.media, 'surface', f.intent, 'mpv');
  f.emit('time', { positionMs: 0 }); await f.timers.advance(25000);
  assert.equal(f.controller.current().failure.kind, 'timeout'); await f.controller.release();
});

for (const stage of ['create', 'acquire', 'previous release']) {
  test(`HLS startup drag during ${stage} reopens at the latest target and keeps later seeks exact`, async () => {
    const f = playerFixture(); const waiting = gate(); const opened = []; const seeks = [];
    const load = runtime({}, f.timers);
    const { PhonePlaybackHost } = load('entry/src/main/ets/playback/PhonePlaybackHost.ets');
    const { PlaybackIntent } = load('playback/Index.ets');
    const host = new PhonePlaybackHost(); host.controller = f.controller; host.bindController();
    const acquire = f.media.acquire;
    f.media.acquire = async () => {
      if (stage === 'acquire') { await waiting.promise; }
      const lease = await acquire(); lease.source.isHls = true;
      lease.source.url = 'https://fixture.invalid/old/index.m3u8'; return lease;
    };
    f.engine.open = async (source) => { opened.push(source.url); };
    f.engine.seek = async (ms) => { seeks.push(ms); };
    if (stage === 'create') { f.controller.factory.create = async () => { await waiting.promise; return f.engine; }; }
    if (stage === 'previous release') {
      await f.controller.open(f.media, 'previous', f.intent);
      f.engine.release = () => waiting.promise; opened.length = 0;
    }
    const requests = []; let reopening;
    // Replace only the server negotiation boundary. The production host's seek,
    // outside-window callback and snapshot binding drive the real controller.
    host.negotiate = async () => {
      requests.push([host.startMs, host.resumeExplicit]);
      const intent = new PlaybackIntent(); intent.positionMs = host.startMs;
      const media = { ...f.media, acquire: async () => {
        const lease = await acquire(); lease.source.isHls = true;
        lease.source.url = `https://fixture.invalid/start-${intent.positionMs}/index.m3u8`; return lease;
      } };
      reopening = f.controller.open(media, 'surface', intent); await reopening;
    };
    const opening = f.controller.open(f.media, 'surface', f.intent);
    await drain(); host.seekTo(50000); host.seekTo(70000); await drain();
    assert.deepEqual(requests, []);
    waiting.resolve(); await opening; await drain(); await reopening;
    try {
      assert.deepEqual(requests, [[70000, true]]);
      assert.deepEqual(opened, ['https://fixture.invalid/start-70000/index.m3u8']);
      f.emit('firstFrame'); await drain(); f.emit('time', { positionMs: 71000 });
      assert.equal(host.positionMs, 71000);
      host.seekTo(30000); await drain(); await reopening;
      f.emit('firstFrame'); await drain(); f.emit('time', { positionMs: 31000 });
      assert.deepEqual(requests, [[70000, true], [30000, true]]);
      assert.equal(host.positionMs, 31000); assert.deepEqual(seeks, []);
    } finally { await f.controller.release(); }
    assert.equal(f.closes(), stage === 'previous release' ? 4 : 3);
  });
}

test('pause cancels startup and resume receives a fresh deadline', async () => {
  const f = playerFixture();
  await f.controller.open(f.media, 'surface', f.intent);
  await f.controller.pause(); await f.timers.advance(30000);
  assert.equal(f.controller.current().failure, null);
  await f.controller.play(); await f.timers.advance(25000);
  assert.equal(f.controller.current().failure.kind, 'timeout'); await f.controller.release();
});

test('opening paused waits for explicit play before starting its deadline', async () => {
  const f = playerFixture(); f.intent.paused = true;
  await f.controller.open(f.media, 'surface', f.intent); await f.timers.advance(30000);
  assert.equal(f.controller.current().phase, 'paused');
  await f.controller.play(); f.emit('firstFrame'); await f.timers.advance(30000);
  assert.equal(f.controller.current().failure, null); await f.controller.release();
});

test('release while the paused-open pause is unacknowledged cannot hijack the next session', async () => {
  const f = playerFixture();
  let resolvePause;
  f.engine.pause = () => new Promise((resolve) => { resolvePause = resolve; });
  let seekTarget = -1;
  f.engine.seek = async (ms) => { seekTarget = ms; };
  const acquire = f.media.acquire;
  f.media.acquire = async () => { const lease = await acquire(); lease.source.isHls = false; return lease; };
  f.intent.paused = true;
  const opening = f.controller.open(f.media, 'old', f.intent);
  await drain(); assert.ok(resolvePause !== undefined);
  await f.controller.release();
  f.intent.paused = false; f.intent.positionMs = 5000;
  const reopening = f.controller.open(f.media, 'new', f.intent);
  await drain(); assert.equal(f.controller.current().phase, 'ready');
  resolvePause(); await drain();
  // The stale continuation must neither publish 'paused' over the new session
  // nor replace its first-frame waiter with one that can never settle.
  assert.equal(f.controller.current().phase, 'ready');
  f.emit('firstFrame'); await drain();
  assert.equal(seekTarget, 5000); // the new session's deferred resume ran
  f.emit('time', { positionMs: 6000 });
  assert.equal(f.controller.current().positionMs, 6000);
  await f.timers.advance(30000);
  assert.equal(f.controller.current().failure, null);
  await opening; await reopening; await f.controller.release();
});

test('a released attempt cannot time out its successor', async () => {
  const f = playerFixture();
  await f.controller.open(f.media, 'old', f.intent); await f.timers.advance(10000);
  const stale = f.engine.onEvent;
  await f.controller.open(f.media, 'new', f.intent);
  stale({ type: 'firstFrame' }); await f.timers.advance(15000);
  assert.equal(f.controller.current().firstFrame, false); assert.equal(f.controller.current().failure, null);
  f.emit('firstFrame'); await f.timers.advance(30000);
  assert.equal(f.controller.current().failure, null); await f.controller.release();
});

test('close finishes at the release bound, retaining descriptors until native teardown completes', async () => {
  const teardown = gate(); const f = playerFixture({ engineId: 'mpv', release: () => teardown.promise });
  await f.controller.open(f.media, 'surface', f.intent, 'mpv');
  let closed = false;
  const closing = f.controller.release().then(() => { closed = true; });
  await drain(); await f.timers.advance(2999); assert.equal(closed, false); assert.equal(f.closes(), 0);
  await f.timers.advance(1); await closing;
  assert.equal(closed, true); assert.equal(f.controller.current().phase, 'idle'); assert.equal(f.closes(), 0);
  teardown.resolve(); await drain(); assert.equal(f.closes(), 1);
});

test('a failed native teardown still lets the host close its session', async () => {
  const f = playerFixture({ release: async () => { throw new Error('release failed'); } });
  await f.controller.open(f.media, 'surface', f.intent);
  await f.controller.release(); assert.equal(f.controller.current().phase, 'idle'); assert.equal(f.closes(), 0);
});

function mpvSurfaceFixture() {
  const timers = clock(); const teardown = gate(); const owners = new Map(); const bindings = [];
  const closed = []; const callbacks = new Map(); let handle = 0; let fd = 10;
  const load = runtime({
    '@kit.CoreFileKit': { fileIo: { OpenMode: {}, openSync: () => ({ fd: ++fd }),
      closeSync: (file) => closed.push(file.fd) } },
    'libmovieclaw_mpv.so': {
      createEngine: () => ++handle,
      initEngine: async (id, options, callback) => {
        assert.equal(owners.has(options.wid), false, 'native Surface already has a producer');
        owners.set(options.wid, id); bindings.push(options.wid); callbacks.set(id, callback);
        callback({ type: 'ready' });
      },
      command: async () => {},
      setProperty: async (id, name, value) => {
        if (name === 'pause' && value === false) {
          callbacks.get(id)({ type: 'property', name: 'pause', value: 0 });
          callbacks.get(id)({ type: 'property', name: 'time-pos', value: 1 });
        }
      },
      destroyEngine: async (id) => {
        if (id === 1) { await teardown.promise; }
        for (const [surface, owner] of owners) { if (owner === id) { owners.delete(surface); } }
      },
    },
  }, timers);
  const { PlaybackController, PlaybackIntent } = load('playback/Index.ets');
  const { PhoneMedia } = load('entry/src/main/ets/playback/PhoneMedia.ets');
  return { timers, teardown, owners, bindings, closed, callbacks, controller: new PlaybackController(),
    intent: () => new PlaybackIntent(), media: new PhoneMedia(0, 100000, '', '/episode.mp4') };
}

for (const replacement of ['switch', 'retry', 'after-close']) {
  test(`native MPV ${replacement} uses a fresh Surface while old teardown retains its fd`, async () => {
    const f = mpvSurfaceFixture(); let resets = 0;
    f.controller.onSurfaceReset = async () => { resets++; return 'fresh'; };
    await f.controller.open(f.media, 'old', f.intent(), 'mpv');
    if (replacement === 'after-close') {
      const closing = f.controller.release(); await drain(); await f.timers.advance(3000); await closing;
    } else if (replacement === 'retry') {
      f.callbacks.get(1)({ type: 'end', reason: 4, code: -13 });
      await drain(); await f.timers.advance(3000);
      assert.equal(f.controller.current().phase, 'failed');
    }
    const opening = f.controller.open(f.media, 'old', f.intent(), 'mpv');
    await drain(); if (replacement === 'switch') { await f.timers.advance(3000); }
    await opening;
    assert.equal(resets, 1); assert.deepEqual(f.bindings, ['old', 'fresh']);
    assert.equal(f.controller.current().failure, null); assert.equal(f.controller.current().playing, true);
    assert.equal(f.owners.get('old'), 1); assert.deepEqual(f.closed, []);
    f.teardown.resolve(); await drain();
    assert.equal(f.owners.has('old'), false); assert.deepEqual(f.closed, [11]);
    await f.controller.release(); assert.deepEqual(f.closed, [11, 12]);
  });
}

for (const reset of ['missing', 'unchanged', 'empty']) {
  test(`unsafe Surface is never rebound when reset is ${reset}`, async () => {
    const f = mpvSurfaceFixture();
    if (reset !== 'missing') { f.controller.onSurfaceReset = async () => reset === 'empty' ? '' : 'old'; }
    await f.controller.open(f.media, 'old', f.intent(), 'mpv');
    const opening = f.controller.open(f.media, 'old', f.intent(), 'mpv');
    await drain(); await f.timers.advance(3000); await opening;
    assert.equal(f.controller.current().phase, 'failed'); assert.deepEqual(f.bindings, ['old']);
    assert.deepEqual(f.closed, []); f.teardown.resolve(); await drain(); await f.controller.release();
  });
}

test('completed native teardown allows Surface reuse without reset', async () => {
  const f = mpvSurfaceFixture(); f.teardown.resolve();
  await f.controller.open(f.media, 'same', f.intent(), 'mpv');
  await f.controller.open(f.media, 'same', f.intent(), 'mpv');
  assert.equal(f.controller.current().failure, null); assert.deepEqual(f.bindings, ['same', 'same']);
  await f.controller.release();
});

test('an independent Surface can start immediately after the release bound, while the original stays reserved', async () => {
  const f = mpvSurfaceFixture(); let resets = 0;
  f.controller.onSurfaceReset = async () => { resets++; return 'fresh'; };
  await f.controller.open(f.media, 'old', f.intent(), 'mpv');
  const switching = f.controller.open(f.media, 'independent', f.intent(), 'mpv');
  await drain(); await f.timers.advance(3000); await switching;
  assert.equal(resets, 0); assert.deepEqual(f.bindings, ['old', 'independent']);
  await f.controller.open(f.media, 'old', f.intent(), 'mpv');
  assert.equal(resets, 1); assert.deepEqual(f.bindings, ['old', 'independent', 'fresh']);
  assert.deepEqual(f.closed, [12]);
  f.teardown.resolve(); await drain(); await f.controller.release();
  assert.deepEqual(f.closed, [12, 11, 13]);
});

test('Surface replacement timeout fails without binding another native producer', async () => {
  const f = mpvSurfaceFixture(); f.controller.onSurfaceReset = pending;
  await f.controller.open(f.media, 'old', f.intent(), 'mpv');
  const opening = f.controller.open(f.media, 'old', f.intent(), 'mpv');
  await drain(); await f.timers.advance(8000); await opening;
  assert.equal(f.controller.current().failure.kind, 'timeout'); assert.deepEqual(f.bindings, ['old']);
  f.teardown.resolve(); await drain(); await f.controller.release();
});

test('late Surface replacement cannot overwrite a newer episode Surface', async () => {
  const f = mpvSurfaceFixture(); const surface = gate(); f.controller.onSurfaceReset = () => surface.promise;
  await f.controller.open(f.media, 'old', f.intent(), 'mpv');
  const opening = f.controller.open(f.media, 'old', f.intent(), 'mpv');
  await drain(); await f.timers.advance(3000);
  await f.controller.open(f.media, 'newer', f.intent(), 'mpv');
  surface.resolve('stale'); await opening;
  assert.deepEqual(f.bindings, ['old', 'newer']); assert.equal(f.controller.current().playing, true);
  f.teardown.resolve(); await drain(); await f.controller.release();
});

test('exit during Surface replacement cannot reopen a stale episode', async () => {
  const f = mpvSurfaceFixture(); const surface = gate();
  f.controller.onSurfaceReset = () => surface.promise;
  await f.controller.open(f.media, 'old', f.intent(), 'mpv');
  const opening = f.controller.open(f.media, 'old', f.intent(), 'mpv');
  await drain(); await f.timers.advance(3000); await f.controller.release();
  surface.resolve('stale'); await opening;
  assert.deepEqual(f.bindings, ['old']); assert.equal(f.controller.current().phase, 'idle');
  f.teardown.resolve(); await drain();
});

test('MPV invalidates its native handle without waiting for a blocked command tail', async () => {
  const commandGate = gate(); const teardown = gate(); let destroyed = 0;
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7, command: () => commandGate.promise, setProperty: () => commandGate.promise,
    destroyEngine: () => { destroyed++; return teardown.promise; },
  } });
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  const playing = engine.play(); await drain(); const releasing = engine.release();
  assert.equal(destroyed, 1); assert.equal(engine.release(), releasing);
  teardown.resolve(); await releasing; commandGate.resolve(); await playing;
});

test('MPV skips a rejected optional subtitle command and still plays', async () => {
  const calls = []; const sets = []; const diagnostics = [];
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7, initEngine: async (handle, options, callback) => callback({ type: 'ready' }),
    command: async (handle, args) => { calls.push(args[0]); if (args[0] === 'sub-add') { throw new Error('subtitle'); } },
    setProperty: async (handle, name, value) => { sets.push([name, value]); },
    tracks: async () => '[]',
    destroyEngine: async () => {},
  } });
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  engine.onEvent = (event) => diagnostics.push(event.type);
  await engine.open({ fd: -1, url: 'fixture', subtitleFd: 20, subtitleUrl: '' }, 'surface');
  await engine.play();
  assert.deepEqual(calls, ['loadfile', 'sub-add']);
  assert.deepEqual(sets.map((entry) => entry[0]), ['sub-visibility', 'sub-delay', 'pause']);
  assert.equal(sets[0][1], 'yes');
  assert.deepEqual(diagnostics, ['diagnostic']); await engine.release();
});

test('MPV swaps live sidecar subtitles in place without reopening the stream', async () => {
  const commands = []; const sets = []; let nextId = 0; let subTracks = [];
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7, initEngine: async (handle, options, callback) => callback({ type: 'ready' }),
    command: async (handle, args) => {
      commands.push(args.join(' '));
      if (args[0] === 'sub-add') {
        nextId += 1;
        subTracks.push({ id: nextId, type: 'sub', codec: args[1].endsWith('.sup') ? 'hdmv_pgs_subtitle' : 'subrip' });
      } else if (args[0] === 'sub-remove') {
        subTracks = subTracks.filter((track) => track.id !== Number(args[1]));
      }
    },
    setProperty: async (handle, name, value) => { sets.push([name, value]); },
    getProperty: async (handle, name) => (name === 'sid' ? 'no' : name === 'sub-visibility' ? 'no' : '0'),
    tracks: async () => JSON.stringify(subTracks),
    destroyEngine: async () => {},
  } });
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  const empty = { url: '', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1 };
  await engine.open({ url: '', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1 }, 'surface');
  assert.deepEqual(commands, ['loadfile  replace']);

  // Text sidecar: attach live, overlay layer off, timeline shifted by sub-delay.
  await engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-sub-1.srt', subtitleFormat: 'srt', subtitleOffsetMs: 15000 }));
  assert.deepEqual(commands, ['loadfile  replace', 'sub-add /cache/playback-sub-1.srt select']);
  assert.deepEqual(sets.map((entry) => entry[0]), ['sub-visibility', 'sub-delay', 'sub-visibility', 'sub-delay']);
  assert.equal(sets[2][1], 'no');
  assert.equal(sets[3][1], -15);

  // Bitmap sidecar: the new track is added first, the old one removed only after success.
  await engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-pgs-1.sup', subtitleFormat: 'sup', subtitleOffsetMs: 0 }));
  assert.deepEqual(commands.slice(-2), ['sub-add /cache/playback-pgs-1.sup select', 'sub-remove 1']);
  assert.equal(sets[sets.length - 2][0], 'sub-visibility'); assert.equal(sets[sets.length - 2][1], 'yes');

  // Bare playback while PGS is prepared in the background: unload without re-adding.
  await engine.attachSubtitle(Object.assign({}, empty));
  assert.deepEqual(commands.slice(-1), ['sub-remove 2']);
  assert.deepEqual(sets.slice(-1), [['sid', 'no']]);

  // fd sidecars (offline attach path) and URL sidecars still mount after an unload.
  await engine.attachSubtitle(Object.assign({}, empty, { subtitleFd: 20, subtitleFormat: 'srt' }));
  assert.deepEqual(commands.slice(-1), ['sub-add fd://20 select']);
  await engine.attachSubtitle(Object.assign({}, empty,
    { subtitleUrl: 'https://fixture.invalid/subtitle.vtt', subtitleFormat: 'vtt' }));
  assert.deepEqual(commands.slice(-2), ['sub-add https://fixture.invalid/subtitle.vtt select', 'sub-remove 3']);

  // The stream was never reloaded: one loadfile across every subtitle switch.
  assert.equal(commands.filter((entry) => entry.startsWith('loadfile')).length, 1);
  await engine.release();
});

// The freeze watchdog polls via setInterval; host tests step it manually.
function watchdogTimers() {
  let sequence = 0;
  const intervals = new Map();
  return {
    intervals,
    setTimeout: () => ++sequence,
    clearTimeout: () => {},
    setInterval(fn) { const id = ++sequence; intervals.set(id, fn); return id; },
    clearInterval(id) { intervals.delete(id); },
    async tick() { for (const fn of [...intervals.values()]) { fn(); await drain(); } },
  };
}

test('MPV watchdog reports a frozen picture while the clock keeps advancing', async () => {
  const timers = watchdogTimers(); const events = [];
  const timePosValues = [10, 12, 14, 16, 18, 20, 22];
  const voPtsValues = [10, 12, 12, 12, 12, 12, 12];
  let timePick = 0; let voPick = 0; let notify = () => {};
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7,
    initEngine: async (handle, options, callback) => { notify = callback; callback({ type: 'ready' }); },
    command: async () => {},
    setProperty: async (handle, name, value) => {
      if (name === 'pause' && value === false) { notify({ type: 'property', name: 'pause', value: 0 }); }
    },
    getProperty: async (handle, name) => name === 'time-pos'
      ? timePosValues[Math.min(timePick++, timePosValues.length - 1)]
      : voPtsValues[Math.min(voPick++, voPtsValues.length - 1)],
    tracks: async () => '[{"id":1,"type":"video"}]',
    destroyEngine: async () => {},
  } }, timers);
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  engine.onEvent = (event) => events.push(event);
  await engine.open({ fd: -1, url: 'fixture', subtitleUrl: '', subtitleFd: -1, isHls: true }, 'surface');
  await engine.play();
  // Healthy ticks: the clock and the displayed PTS advance together.
  await timers.tick(); await timers.tick();
  assert.deepEqual(events.filter((event) => event.type === 'frozen'), []);
  // The video pipeline dies: time-pos keeps advancing, video-out-pts freezes.
  await timers.tick(); await timers.tick(); await timers.tick(); await timers.tick();
  const frozen = events.filter((event) => event.type === 'frozen');
  assert.equal(frozen.length, 1);
  assert.equal(frozen[0].positionMs, 20000);
  // The watchdog latches: the timer is gone and later ticks emit nothing.
  assert.equal(timers.intervals.size, 0);
  await timers.tick();
  assert.equal(events.filter((event) => event.type === 'frozen').length, 1);
  await engine.release();
});

test('MPV watchdog stays quiet while paused, buffering, or before playback starts', async () => {
  const timers = watchdogTimers(); const events = [];
  const timePosValues = [10, 14, 18, 20];
  const voPtsValues = [10, 10, 18, 20];
  let timePick = 0; let voPick = 0; let notify = () => {};
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7,
    initEngine: async (handle, options, callback) => { notify = callback; callback({ type: 'ready' }); },
    command: async () => {},
    setProperty: async (handle, name, value) => {
      if (name === 'pause') { notify({ type: 'property', name: 'pause', value: value === true ? 1 : 0 }); }
    },
    getProperty: async (handle, name) => name === 'time-pos'
      ? timePosValues[Math.min(timePick++, timePosValues.length - 1)]
      : voPtsValues[Math.min(voPick++, voPtsValues.length - 1)],
    tracks: async () => '[{"id":1,"type":"video"}]',
    destroyEngine: async () => {},
  } }, timers);
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  engine.onEvent = (event) => events.push(event);
  await engine.open({ fd: -1, url: 'fixture', subtitleUrl: '', subtitleFd: -1, isHls: true }, 'surface');
  // Before play() the engine is paused: sampling resets without consuming values.
  await timers.tick(); await timers.tick();
  assert.deepEqual(events.filter((event) => event.type === 'frozen'), []);
  await engine.play();
  // Baseline tick, then one frozen-looking sample (not yet enough to fire).
  await timers.tick(); await timers.tick();
  assert.deepEqual(events.filter((event) => event.type === 'frozen'), []);
  // A paused-for-cache spell and a user pause both reset the baseline.
  notify({ type: 'property', name: 'paused-for-cache', value: 1 });
  await timers.tick();
  notify({ type: 'property', name: 'paused-for-cache', value: 0 });
  await engine.pause();
  await timers.tick();
  await engine.play();
  await timers.tick(); await timers.tick();
  assert.deepEqual(events.filter((event) => event.type === 'frozen'), []);
  await engine.release();
});

test('MPV watchdog reads through the string format when the number format fails', async () => {
  const timers = watchdogTimers(); const events = [];
  const timePosValues = [10, 12, 14, 16, 18, 20];
  const voPtsValues = [10, 12, 12, 12, 12, 12];
  let timePick = 0; let voPick = 0; let notify = () => {};
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7,
    initEngine: async (handle, options, callback) => { notify = callback; callback({ type: 'ready' }); },
    command: async () => {},
    setProperty: async (handle, name, value) => {
      if (name === 'pause' && value === false) { notify({ type: 'property', name: 'pause', value: 0 }); }
    },
    // MPV_FORMAT_DOUBLE rejects on device: every read must retry as a string and parse.
    getProperty: async (handle, name, format) => {
      if (format === 'number') { throw new Error('MPV_FORMAT_DOUBLE unavailable'); }
      const values = name === 'time-pos' ? timePosValues : voPtsValues;
      const pick = name === 'time-pos' ? timePick++ : voPick++;
      return `${values[Math.min(pick, values.length - 1)]}`;
    },
    tracks: async () => '[{"id":1,"type":"video"}]',
    destroyEngine: async () => {},
  } }, timers);
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  engine.onEvent = (event) => events.push(event);
  await engine.open({ fd: -1, url: 'fixture', subtitleUrl: '', subtitleFd: -1, isHls: true }, 'surface');
  await engine.play();
  // Healthy ticks parse through the string fallback: clock and displayed PTS advance.
  await timers.tick(); await timers.tick();
  assert.deepEqual(events.filter((event) => event.type === 'frozen'), []);
  // Frozen detection still works end to end when values only arrive as strings.
  await timers.tick(); await timers.tick(); await timers.tick(); await timers.tick();
  const frozen = events.filter((event) => event.type === 'frozen');
  assert.equal(frozen.length, 1);
  assert.equal(frozen[0].positionMs, 20000);
  await engine.release();
});

test('MPV watchdog self-heals a stuck paused flag when time-pos events keep flowing', async () => {
  const timers = watchdogTimers(); const events = [];
  const timePosValues = [10, 12, 14, 16, 18, 20];
  const voPtsValues = [10, 12, 12, 12, 12, 12];
  let timePick = 0; let voPick = 0; let notify = () => {};
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7,
    initEngine: async (handle, options, callback) => { notify = callback; callback({ type: 'ready' }); },
    command: async () => {},
    // The unpause property event was dropped by the flooded event queue: the engine
    // stays paused from the watchdog's point of view even though playback runs.
    setProperty: async () => {},
    getProperty: async (handle, name) => name === 'time-pos'
      ? timePosValues[Math.min(timePick++, timePosValues.length - 1)]
      : voPtsValues[Math.min(voPick++, voPtsValues.length - 1)],
    tracks: async () => '[{"id":1,"type":"video"}]',
    destroyEngine: async () => {},
  } }, timers);
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  engine.onEvent = (event) => events.push(event);
  await engine.open({ fd: -1, url: 'fixture', subtitleUrl: '', subtitleFd: -1, isHls: true }, 'surface');
  await engine.play();
  // Property time-pos events keep arriving: the clock is provably running, so the
  // stuck paused flag must be overridden and the frozen picture still detected.
  for (const value of [10, 12, 14, 16, 18, 20]) {
    notify({ type: 'property', name: 'time-pos', value });
    await timers.tick();
  }
  const frozen = events.filter((event) => event.type === 'frozen');
  assert.equal(frozen.length, 1);
  assert.equal(frozen[0].positionMs, 20000);
  await engine.release();
});

test('MPV watchdog falls back to decoded frame counts when video-out-pts is unavailable', async () => {
  const timers = watchdogTimers(); const events = [];
  const timePosValues = [10, 12, 14, 16, 18, 20];
  const decodedValues = [100, 110, 110, 110, 110, 110];
  let timePick = 0; let decodedPick = 0; let notify = () => {};
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7,
    initEngine: async (handle, options, callback) => { notify = callback; callback({ type: 'ready' }); },
    command: async () => {},
    setProperty: async (handle, name, value) => {
      if (name === 'pause' && value === false) { notify({ type: 'property', name: 'pause', value: 0 }); }
    },
    // video-out-pts rejects in both formats; the decoder-starved frame counter freezes.
    getProperty: async (handle, name) => {
      if (name === 'video-out-pts') { throw new Error('property unavailable'); }
      const values = name === 'time-pos' ? timePosValues : decodedValues;
      const pick = name === 'time-pos' ? timePick++ : decodedPick++;
      return values[Math.min(pick, values.length - 1)];
    },
    tracks: async () => '[{"id":1,"type":"video"}]',
    destroyEngine: async () => {},
  } }, timers);
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  engine.onEvent = (event) => events.push(event);
  await engine.open({ fd: -1, url: 'fixture', subtitleUrl: '', subtitleFd: -1, isHls: true }, 'surface');
  await engine.play();
  // Baseline and a healthy spell through the frame-count proxy.
  await timers.tick(); await timers.tick();
  assert.deepEqual(events.filter((event) => event.type === 'frozen'), []);
  // The counter stops advancing while the clock runs: frozen fires through the proxy.
  await timers.tick(); await timers.tick(); await timers.tick(); await timers.tick();
  const frozen = events.filter((event) => event.type === 'frozen');
  assert.equal(frozen.length, 1);
  assert.equal(frozen[0].positionMs, 20000);
  await engine.release();
});

test('MPV trusts the host CA bundle for https playback', async () => {
  for (const caPath of ['/mock/ca.pem', '']) {
    let seen;
    const load = runtime({ 'libmovieclaw_mpv.so': {
      createEngine: () => 7,
      initEngine: async (handle, options, callback) => { seen = options; callback({ type: 'ready' }); },
      command: async () => {},
      setProperty: async () => {},
      getProperty: async () => 0,
      tracks: async () => '[]',
      destroyEngine: async () => {},
    } });
    const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)(caPath);
    await engine.open({ fd: -1, url: 'https://fixture.invalid/index.m3u8', subtitleUrl: '', subtitleFd: -1 }, 'surface');
    // A non-empty path installs the trust anchor; an empty one keeps the old behavior (no option).
    assert.equal(seen['tls-ca-file'], caPath.length > 0 ? caPath : undefined);
    await engine.release();
  }
});

test('DefaultEngineFactory forwards the CA bundle into MPV', async () => {
  let seen;
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7,
    initEngine: async (handle, options, callback) => { seen = options; callback({ type: 'ready' }); },
    command: async () => {},
    setProperty: async () => {},
    getProperty: async () => 0,
    tracks: async () => '[]',
    destroyEngine: async () => {},
  } });
  const factory = new (load('player_engine/src/main/ets/DefaultEngineFactory.ets').DefaultEngineFactory)('/mock/ca.pem');
  const engine = await factory.create('mpv');
  await engine.open({ fd: -1, url: 'https://fixture.invalid/index.m3u8', subtitleUrl: '', subtitleFd: -1 }, 'surface');
  assert.equal(seen['tls-ca-file'], '/mock/ca.pem');
  await engine.release();
});

test('MPV watchdog stays off for local files, direct URLs, and audio-only HLS', async () => {
  const cases = [
    { name: 'local fd source', source: { fd: 7, url: '', isHls: false }, tracks: '[{"id":1,"type":"video"}]' },
    { name: 'direct url source', source: { fd: -1, url: 'https://fixture.invalid/stream', isHls: false }, tracks: '[{"id":1,"type":"video"}]' },
    { name: 'unlabeled source', source: { fd: -1, url: 'https://fixture.invalid/stream' }, tracks: '[{"id":1,"type":"video"}]' },
    { name: 'audio-only hls', source: { fd: -1, url: 'https://fixture.invalid/index.m3u8', isHls: true }, tracks: '[]' },
    { name: 'video track unconfirmed', source: { fd: -1, url: 'https://fixture.invalid/index.m3u8', isHls: true }, tracks: null },
  ];
  for (const fixture of cases) {
    const timers = watchdogTimers(); const events = [];
    let timePos = 10; let voPts = 10; let notify = () => {};
    const load = runtime({ 'libmovieclaw_mpv.so': {
      createEngine: () => 7,
      initEngine: async (handle, options, callback) => { notify = callback; callback({ type: 'ready' }); },
      command: async () => {},
      setProperty: async (handle, name, value) => {
        if (name === 'pause' && value === false) { notify({ type: 'property', name: 'pause', value: 0 }); }
      },
      // Frozen-looking values: the clock keeps advancing while the picture stands still.
      getProperty: async (handle, name) => {
        if (name === 'time-pos') { timePos += 2; return timePos; }
        return voPts;
      },
      tracks: async () => {
        if (fixture.tracks === null) { throw new Error('track query failed'); }
        return fixture.tracks;
      },
      destroyEngine: async () => {},
    } }, timers);
    const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
    engine.onEvent = (event) => events.push(event);
    await engine.open(Object.assign({ subtitleUrl: '', subtitleFd: -1 }, fixture.source), 'surface');
    await engine.play();
    // Many frozen-looking samples: no timer was ever armed, nothing fires.
    for (let i = 0; i < 8; i++) { await timers.tick(); }
    assert.equal(timers.intervals.size, 0, fixture.name);
    assert.deepEqual(events.filter((event) => event.type === 'frozen'), []);
    await engine.release();
  }
});

test('MPV watchdog holds off while a seek is in flight and resumes after playback restarts', async () => {
  const timers = watchdogTimers(); const events = [];
  let timePos = 10; let voPts = 10; let videoFrozen = false; let notify = () => {};
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7,
    initEngine: async (handle, options, callback) => { notify = callback; callback({ type: 'ready' }); },
    command: async () => {},
    setProperty: async (handle, name, value) => {
      if (name === 'pause' && value === false) { notify({ type: 'property', name: 'pause', value: 0 }); }
    },
    getProperty: async (handle, name) => {
      if (name === 'time-pos') { timePos += 2; return timePos; }
      if (!videoFrozen) { voPts = timePos; }
      return voPts;
    },
    tracks: async () => '[{"id":1,"type":"video"}]',
    destroyEngine: async () => {},
  } }, timers);
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  engine.onEvent = (event) => events.push(event);
  await engine.open({ fd: -1, url: 'fixture', subtitleUrl: '', subtitleFd: -1, isHls: true }, 'surface');
  await engine.play();
  // Healthy baseline: clock and displayed PTS advance together.
  await timers.tick(); await timers.tick();
  // The video pipeline dies while a long seek is still in flight (no playback-restart
  // yet): frozen-looking samples must not accumulate into a report.
  videoFrozen = true;
  await engine.seek(60000);
  for (let i = 0; i < 6; i++) { await timers.tick(); }
  assert.deepEqual(events.filter((event) => event.type === 'frozen'), []);
  // playback-restart confirms the seek landed: counting resumes from a fresh baseline.
  notify({ type: 'playbackRestart' });
  await timers.tick();
  for (let i = 0; i < 4; i++) { await timers.tick(); }
  assert.equal(events.filter((event) => event.type === 'frozen').length, 1);
  await engine.release();
});

test('MPV watchdog reconciles a seek whose playback-restart confirmation was dropped', async () => {
  const timers = watchdogTimers(); const events = [];
  let timePos = 10; let voPts = 10; let videoFrozen = false; let notify = () => {};
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7,
    initEngine: async (handle, options, callback) => { notify = callback; callback({ type: 'ready' }); },
    command: async () => {},
    setProperty: async (handle, name, value) => {
      if (name === 'pause' && value === false) { notify({ type: 'property', name: 'pause', value: 0 }); }
    },
    getProperty: async (handle, name) => {
      if (name === 'time-pos') { timePos += 2; return timePos; }
      if (!videoFrozen) { voPts = timePos; }
      return voPts;
    },
    tracks: async () => '[{"id":1,"type":"video"}]',
    destroyEngine: async () => {},
  } }, timers);
  const { MpvEngine } = load('player_engine/src/main/ets/MpvEngine.ets');
  // Shrink the reconciliation window so the drop plays out in real milliseconds.
  MpvEngine.seekInFlightTimeoutMs = 50;
  const engine = new MpvEngine();
  engine.onEvent = (event) => events.push(event);
  await engine.open({ fd: -1, url: 'fixture', subtitleUrl: '', subtitleFd: -1, isHls: true }, 'surface');
  await engine.play();
  // Healthy baseline: clock and displayed PTS advance together.
  await timers.tick(); await timers.tick();
  // The video pipeline dies mid-seek and the seek's playback-restart confirmation is
  // dropped by the flooded event queue: the in-flight hold-off must expire by timeout
  // instead of blinding the watchdog forever.
  videoFrozen = true;
  await engine.seek(60000);
  for (let i = 0; i < 5; i++) { await timers.tick(); }
  assert.deepEqual(events.filter((event) => event.type === 'frozen'), []);
  await new Promise((resolve) => setTimeout(resolve, 60));
  // The reconciliation clears the in-flight flag and resets the baseline; the frozen
  // picture is then detected from the fresh baseline.
  for (let i = 0; i < 8; i++) { await timers.tick(); }
  const frozen = events.filter((event) => event.type === 'frozen');
  assert.equal(frozen.length, 1);
  await engine.release();
  // Restore the production default: later tests in this process share the class.
  MpvEngine.seekInFlightTimeoutMs = 10000;
});

test('MPV watchdog does not arm when release lands during the video-track probe', async () => {
  const timers = watchdogTimers(); const events = [];
  const probeGate = gate(); let notify = () => {}; let trackQueries = 0;
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7,
    initEngine: async (handle, options, callback) => { notify = callback; callback({ type: 'ready' }); },
    command: async () => {},
    setProperty: async () => {},
    getProperty: async () => 10,
    // open() queries the track table twice (sidecar baseline + diff) before the
    // watchdog probes for a video track: the third query is the probe, parked here.
    tracks: async () => {
      trackQueries++;
      if (trackQueries === 3) { await probeGate.promise; }
      return '[{"id":1,"type":"video"}]';
    },
    destroyEngine: async () => {},
  } }, timers);
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  engine.onEvent = (event) => events.push(event);
  const opening = engine.open({ fd: -1, url: 'fixture', subtitleUrl: '', subtitleFd: -1, isHls: true }, 'surface');
  await drain();
  // release() races the probe's await: the watchdog must re-check released after the
  // await instead of arming a timer nobody will ever clear.
  const releasing = engine.release();
  probeGate.resolve();
  await opening; await releasing; await drain();
  assert.equal(timers.intervals.size, 0);
  assert.deepEqual(events.filter((event) => event.type === 'frozen'), []);
});

test('a slow watchdog sample does not overlap the next tick', async () => {
  const timers = watchdogTimers(); const events = [];
  const parked = pending(); let reads = 0; let notify = () => {};
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7,
    initEngine: async (handle, options, callback) => { notify = callback; callback({ type: 'ready' }); },
    command: async () => {},
    setProperty: async (handle, name, value) => {
      if (name === 'pause' && value === false) { notify({ type: 'property', name: 'pause', value: 0 }); }
    },
    getProperty: async (handle, name) => {
      reads++;
      if (name === 'time-pos') { await parked; }
      return 10;
    },
    tracks: async () => '[{"id":1,"type":"video"}]',
    destroyEngine: async () => {},
  } }, timers);
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  engine.onEvent = (event) => events.push(event);
  await engine.open({ fd: -1, url: 'fixture', subtitleUrl: '', subtitleFd: -1, isHls: true }, 'surface');
  await engine.play();
  // The first sample parks inside its time-pos read; the next tick must be gated
  // off instead of crossing into the same baseline.
  await timers.tick();
  assert.equal(reads, 1);
  await timers.tick();
  assert.equal(reads, 1);
  await engine.release();
});

test('a failed sidecar switch keeps the previous subtitle track playing', async () => {
  const commands = []; const sets = []; let subTracks = [];
  let nextId = 0; let rejectNextAdd = false;
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7, initEngine: async (handle, options, callback) => callback({ type: 'ready' }),
    command: async (handle, args) => {
      if (args[0] === 'sub-add' && rejectNextAdd) { rejectNextAdd = false; throw new Error('sub-add rejected'); }
      commands.push(args.join(' '));
      if (args[0] === 'sub-add') {
        nextId += 1;
        subTracks.push({ id: nextId, type: 'sub', codec: args[1].endsWith('.sup') ? 'hdmv_pgs_subtitle' : 'subrip' });
      } else if (args[0] === 'sub-remove') {
        subTracks = subTracks.filter((track) => track.id !== Number(args[1]));
      }
    },
    setProperty: async (handle, name, value) => { sets.push([name, value]); },
    getProperty: async (handle, name) => (name === 'sid' ? 'no' : name === 'sub-visibility' ? 'no' : '0'),
    tracks: async () => JSON.stringify(subTracks),
    destroyEngine: async () => {},
  } });
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  const empty = { url: '', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1 };
  await engine.open(empty, 'surface');
  // First switch mounts a text sidecar.
  await engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-sub-1.srt', subtitleFormat: 'srt', subtitleOffsetMs: 0 }));
  const baseline = commands.slice();
  const baselineSets = sets.slice();
  // The second switch fails at sub-add: the old track must survive untouched —
  // no removal, no visibility/delay churn.
  rejectNextAdd = true;
  await assert.rejects(engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-pgs-1.sup', subtitleFormat: 'sup', subtitleOffsetMs: 0 })));
  assert.deepEqual(commands, baseline);
  assert.deepEqual(sets, baselineSets);
  assert.deepEqual(subTracks.map((track) => track.id), [1]);
  // The engine still plays with the old track mounted; a later switch replaces it.
  await engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-pgs-2.sup', subtitleFormat: 'sup', subtitleOffsetMs: 0 }));
  assert.deepEqual(commands.slice(-2), ['sub-add /cache/playback-pgs-2.sup select', 'sub-remove 1']);
  assert.deepEqual(subTracks.map((track) => track.id), [2]);
  await engine.release();
});

test('an opaque track table aborts a live sidecar switch without touching the old track', async () => {
  const commands = []; const sets = []; let subTracks = [];
  let nextId = 0; let failTracks = false;
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7, initEngine: async (handle, options, callback) => callback({ type: 'ready' }),
    command: async (handle, args) => {
      commands.push(args.join(' '));
      if (args[0] === 'sub-add') {
        nextId += 1;
        subTracks.push({ id: nextId, type: 'sub', codec: args[1].endsWith('.sup') ? 'hdmv_pgs_subtitle' : 'subrip' });
      } else if (args[0] === 'sub-remove') {
        subTracks = subTracks.filter((track) => track.id !== Number(args[1]));
      }
    },
    setProperty: async (handle, name, value) => { sets.push([name, value]); },
    getProperty: async (handle, name) => (name === 'sid' ? 'no' : name === 'sub-visibility' ? 'no' : '0'),
    tracks: async () => {
      if (failTracks) { throw new Error('track-list unavailable'); }
      return JSON.stringify(subTracks);
    },
    destroyEngine: async () => {},
  } });
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  const empty = { url: '', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1 };
  await engine.open(empty, 'surface');
  // First switch mounts a text sidecar.
  await engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-sub-1.srt', subtitleFormat: 'srt', subtitleOffsetMs: 0 }));
  const baseline = commands.slice();
  const baselineSets = sets.slice();
  // The track table goes opaque mid-switch: with no baseline there is no safe way to
  // tell sidecar tracks from embedded ones — abort before touching anything rather
  // than risk a later sub-remove on an embedded track.
  failTracks = true;
  await assert.rejects(engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-pgs-1.sup', subtitleFormat: 'sup', subtitleOffsetMs: 0 })));
  assert.deepEqual(commands, baseline);
  assert.deepEqual(sets, baselineSets);
  assert.deepEqual(subTracks.map((track) => track.id), [1]);
  // The table recovers: the next switch replaces the old track normally.
  failTracks = false;
  await engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-pgs-2.sup', subtitleFormat: 'sup', subtitleOffsetMs: 0 }));
  assert.deepEqual(commands.slice(-2), ['sub-add /cache/playback-pgs-2.sup select', 'sub-remove 1']);
  assert.deepEqual(subTracks.map((track) => track.id), [2]);
  await engine.release();
});

test('a failed render-state switch rolls the sidecar back to the previous track', async () => {
  const commands = []; const sets = []; let subTracks = [];
  let nextId = 0; let failNextVisibility = false;
  const load = runtime({ 'libmovieclaw_mpv.so': {
    createEngine: () => 7, initEngine: async (handle, options, callback) => callback({ type: 'ready' }),
    command: async (handle, args) => {
      commands.push(args.join(' '));
      if (args[0] === 'sub-add') {
        nextId += 1;
        subTracks.push({ id: nextId, type: 'sub', codec: args[1].endsWith('.sup') ? 'hdmv_pgs_subtitle' : 'subrip' });
      } else if (args[0] === 'sub-remove') {
        subTracks = subTracks.filter((track) => track.id !== Number(args[1]));
      }
    },
    setProperty: async (handle, name, value) => {
      if (name === 'sub-visibility' && failNextVisibility) {
        failNextVisibility = false;
        throw new Error('render state rejected');
      }
      sets.push([name, value]);
    },
    getProperty: async (handle, name) => (name === 'sid' ? 'no' : name === 'sub-visibility' ? 'no' : '0'),
    tracks: async () => JSON.stringify(subTracks),
    destroyEngine: async () => {},
  } });
  const engine = new (load('player_engine/src/main/ets/MpvEngine.ets').MpvEngine)();
  const empty = { url: '', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1 };
  await engine.open(empty, 'surface');
  // First switch mounts a text sidecar.
  await engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-sub-1.srt', subtitleFormat: 'srt', subtitleOffsetMs: 0 }));
  // The new track mounts but the render-state update rejects: the new track must be
  // removed, the pre-switch selection/visibility/delay restored, and the exception
  // surfaced — the old subtitle keeps playing throughout.
  failNextVisibility = true;
  await assert.rejects(engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-pgs-1.sup', subtitleFormat: 'sup', subtitleOffsetMs: 0 })));
  assert.deepEqual(commands.slice(-2), ['sub-add /cache/playback-pgs-1.sup select', 'sub-remove 2']);
  assert.deepEqual(subTracks.map((track) => track.id), [1]);
  assert.deepEqual(sets.slice(-3), [['sub-visibility', 'no'], ['sub-delay', '0'], ['sid', 'no']]);
  // The registration still points at the old track: a later switch replaces it.
  await engine.attachSubtitle(Object.assign({}, empty,
    { subtitlePath: '/cache/playback-pgs-2.sup', subtitleFormat: 'sup', subtitleOffsetMs: 0 }));
  assert.deepEqual(commands.slice(-2), ['sub-add /cache/playback-pgs-2.sup select', 'sub-remove 1']);
  assert.deepEqual(subTracks.map((track) => track.id), [3]);
  await engine.release();
});

test('AVPlayer prepares and plays after optional subtitle attachment rejects', async () => {
  const handlers = new Map(); const diagnostics = []; const calls = [];
  const player = {
    state: 'idle', duration: 100000,
    on: (name, fn) => handlers.set(name, fn),
    set url(value) { this.state = 'initialized'; handlers.get('stateChange')('initialized'); },
    addSubtitleFromFd: async () => { throw new Error('subtitle'); },
    prepare: async () => { calls.push('prepare'); player.state = 'prepared'; handlers.get('stateChange')('prepared'); },
    play: async () => { calls.push('play'); player.state = 'playing'; handlers.get('stateChange')('playing'); },
    release: async () => {},
  };
  const load = runtime({ '@kit.MediaKit': { media: { createAVPlayer: async () => player } } });
  const { AVPlayerEngine } = load('player_engine/src/main/ets/AVPlayerEngine.ets');
  const engine = new AVPlayerEngine(); engine.onEvent = (event) => diagnostics.push(event.type);
  await engine.open({ fd: -1, url: 'fixture', subtitleFd: 20, subtitleUrl: '' }, 'surface');
  await engine.play(); assert.deepEqual(calls, ['prepare', 'play']); assert.ok(diagnostics.includes('diagnostic'));
  await engine.release();
});

test('AVPlayer ignores focus-gain churn and forwards only explicit interrupt hints', async () => {
  const handlers = new Map(); const hints = [];
  const player = {
    state: 'idle', duration: 100000,
    on: (name, fn) => handlers.set(name, fn),
    set url(value) { this.state = 'initialized'; handlers.get('stateChange')('initialized'); },
    prepare: async () => { player.state = 'prepared'; handlers.get('stateChange')('prepared'); },
    play: async () => {}, release: async () => {},
  };
  const load = runtime({
    '@kit.MediaKit': { media: { createAVPlayer: async () => player } },
    '@kit.AudioKit': { audio: { InterruptHint: { INTERRUPT_HINT_NONE: 0, INTERRUPT_HINT_RESUME: 1,
      INTERRUPT_HINT_PAUSE: 2, INTERRUPT_HINT_STOP: 3, INTERRUPT_HINT_DUCK: 4, INTERRUPT_HINT_UNDUCK: 5 } } },
  });
  const { AVPlayerEngine } = load('player_engine/src/main/ets/AVPlayerEngine.ets');
  const engine = new AVPlayerEngine();
  engine.onEvent = (event) => { if (event.type === 'interrupt') { hints.push(event.hint); } };
  await engine.open({ fd: -1, url: 'fixture', subtitleFd: -1, subtitleUrl: '' }, 'surface');
  const interrupt = handlers.get('audioInterrupt');
  interrupt({ hintType: 0 });
  interrupt({ hintType: 2 });
  interrupt({ hintType: 4 });
  assert.deepEqual(hints, ['pause', 'duck']);
  await engine.release();
});

function avpSeekFixture(seek) {
  const handlers = new Map();
  const player = {
    state: 'idle', duration: 100000, currentTime: 5000,
    on: (name, fn) => handlers.set(name, fn),
    off: (name) => handlers.delete(name),
    set url(value) { this.state = 'initialized'; handlers.get('stateChange')('initialized'); },
    prepare: async () => { player.state = 'prepared'; handlers.get('stateChange')('prepared'); },
    play: async () => { player.state = 'playing'; handlers.get('stateChange')('playing'); },
    seek,
    release: async () => {},
  };
  const load = runtime({ '@kit.MediaKit': { media: { createAVPlayer: async () => player, SeekMode: { SEEK_CLOSEST: 1 } } } });
  const { AVPlayerEngine } = load('player_engine/src/main/ets/AVPlayerEngine.ets');
  return { player, handlers, engine: new AVPlayerEngine(), AVPlayerEngine };
}

test('AVPlayer seek resolves once the position reaches the target', async () => {
  const { player, handlers, engine } = avpSeekFixture((ms) => {
    player.currentTime = ms;
    handlers.get('seekDone')();
    // A fresh timeUpdate after the command is what makes currentTime trustworthy.
    handlers.get('timeUpdate')(ms);
  });
  await engine.open({ fd: -1, url: 'fixture', subtitleFd: -1, subtitleUrl: '' }, 'surface');
  await engine.play();
  await engine.seek(90000);
  assert.equal(player.currentTime, 90000);
  await engine.release();
});

test('AVPlayer seek rejects as timeout when the position never reaches the target', async () => {
  const { handlers, engine, AVPlayerEngine } = avpSeekFixture((ms) => { handlers.get('seekDone')(); });
  AVPlayerEngine.seekVerifyWindowMs = 50;
  await engine.open({ fd: -1, url: 'fixture', subtitleFd: -1, subtitleUrl: '' }, 'surface');
  await engine.play();
  await assert.rejects(engine.seek(90000), (error) => error.kind === 'timeout');
  await engine.release();
});

test('AVPlayer backward seek rejects as timeout when the position never falls back', async () => {
  // Review round 5: the old landing check (`currentTime >= target - tolerance`)
  // accepted backward seeks vacuously — the pre-seek position always sat above the
  // floor. A backward seek must wait for a fresh timeUpdate proving the position
  // actually came down.
  const { player, handlers, engine, AVPlayerEngine } = avpSeekFixture((ms) => { handlers.get('seekDone')(); });
  AVPlayerEngine.seekVerifyWindowMs = 50;
  player.currentTime = 90000;
  await engine.open({ fd: -1, url: 'fixture', subtitleFd: -1, subtitleUrl: '' }, 'surface');
  await engine.play();
  const seeking = engine.seek(7000);
  // Fresh ticks keep flowing, but only at the un-seeked position: no landing.
  handlers.get('timeUpdate')(90000);
  await assert.rejects(seeking, (error) => error.kind === 'timeout');
  await engine.release();
});

test('AVPlayer backward seek lands once a fresh time update reaches the target', async () => {
  const { player, handlers, engine } = avpSeekFixture((ms) => { handlers.get('seekDone')(); });
  player.currentTime = 90000;
  await engine.open({ fd: -1, url: 'fixture', subtitleFd: -1, subtitleUrl: '' }, 'surface');
  await engine.play();
  const seeking = engine.seek(7000);
  player.currentTime = 7200;
  handlers.get('timeUpdate')(7200);
  await seeking;
  assert.equal(player.currentTime, 7200);
  await engine.release();
});

test('AVPlayer paused seek trusts seekDone without landing verification', async () => {
  const { player, handlers, engine } = avpSeekFixture((ms) => { handlers.get('seekDone')(); });
  await engine.open({ fd: -1, url: 'fixture', subtitleFd: -1, subtitleUrl: '' }, 'surface');
  await engine.play();
  player.state = 'paused';
  await engine.seek(90000);
  assert.equal(player.currentTime, 5000);
  await engine.release();
});

test('an old blocked command queue cannot stall commands on the next episode', async () => {
  const f = playerFixture();
  await f.controller.open(f.media, 'old', f.intent);
  const commandGate = gate(); f.engine.setRate = () => commandGate.promise;
  const oldCommand = f.controller.setRate(1.5); await drain(); await f.controller.release();
  let applied = 0; f.engine.setRate = async () => { applied++; };
  await f.controller.open(f.media, 'new', f.intent); await f.controller.setRate(2);
  assert.equal(applied, 2); commandGate.resolve(); await oldCommand; await f.controller.release();
});

for (const backgroundFails of [false, true]) {
  for (const deactivateFails of [false, true]) {
    test(`AVSession is destroyed with background failure=${backgroundFails}, deactivate failure=${deactivateFails}`, async () => {
      const calls = [];
      const session = { on() {}, off() {}, setAVMetadata: async () => {}, setExtras: async () => {},
        stopCasting: async () => {}, activate: async () => {},
        deactivate: async () => { calls.push('deactivate'); if (deactivateFails) { throw new Error('deactivate'); } },
        destroy: async () => { calls.push('destroy'); } };
      const load = runtime({
        '@kit.AVSessionKit': { avSession: { createAVSession: async () => session,
          ProtocolType: { TYPE_CAST_PLUS_STREAM: 2, TYPE_DLNA: 4 } } },
        '@kit.AbilityKit': { wantAgent: { getWantAgent: async () => ({}), OperationType: {}, WantAgentFlags: {} } },
        '@kit.BackgroundTasksKit': { backgroundTaskManager: { BackgroundMode: {},
          startBackgroundRunning: async () => {},
          stopBackgroundRunning: async () => { calls.push('background'); if (backgroundFails) { throw new Error('stop'); } },
        } },
      });
      const { PlaybackGuard } = load('playback/Index.ets');
      const guard = new PlaybackGuard({ abilityInfo: {} }, () => {}, () => {}, () => {});
      await guard.start('fixture');
      if (backgroundFails || deactivateFails) { await assert.rejects(guard.stop()); } else { await guard.stop(); }
      assert.deepEqual(calls, ['background', 'deactivate', 'destroy']);
      await guard.stop().catch(() => {}); assert.equal(calls.filter((call) => call === 'destroy').length, 1);
    });
  }
}

for (const engine of ['avplayer', 'mpv']) {
  for (const status of [404, 'timeout', 200, 'bitmap']) {
    test(`${engine}: optional subtitle ${status} preserves video acquisition and playback`, async () => {
      const files = new Map(); const closed = []; const removed = []; const warnings = [];
      let destroyed = 0; let options;
      const load = runtime({
        '@kit.NetworkKit': { http: { RequestMethod: {}, HttpDataType: {}, createHttp: () => ({
          request: async (url, value) => { options = value;
            if (status === 'timeout') { throw new Error('https://signed.invalid/private?token=secret'); }
            return { responseCode: status === 'bitmap' ? 200 : status,
              result: status === 'bitmap' ? new Uint8Array([0x50, 0x47, 0, 0xff]).buffer
                : new TextEncoder().encode('00:00:32,500 --> 00:00:34,000\nHello').buffer };
          }, destroy: () => { destroyed++; },
        }) } },
        '@kit.PerformanceAnalysisKit': { hilog: { info: () => {}, warn: (...args) => warnings.push(args.join(' ')) } },
        '@kit.CoreFileKit': { fileIo: { OpenMode: { READ_ONLY: 1, CREATE: 2, WRITE_ONLY: 4, TRUNC: 8 },
          openSync: (name, mode) => ({ fd: name === '/movie.mp4' ? 10 : mode === 1 ? 20 : 30 }),
          writeSync: (fd, data) => files.set(fd, data), closeSync: (file) => closed.push(file.fd),
          unlinkSync: (name) => removed.push(name),
        } },
      });
      const { PhoneMedia } = load('entry/src/main/ets/playback/PhoneMedia.ets');
      const media = new PhoneMedia(30000, 100000, '', '/movie.mp4', 'https://signed.invalid/sub?token=secret', '', '/cache');
      const lease = await media.acquire(engine);
      assert.equal(lease.source.fd, 10); assert.equal(lease.source.subtitleUrl, '');
      // 1ada1ad43 起 avplayer 的文本旁挂一律由宿主自下载解析自绘，acquire 不碰
      // 网络与文件；mpv 照旧走 acquire 内下载（HTTP 客户端用完即毁）。
      const fetched = engine === 'mpv';
      assert.equal(destroyed, fetched ? 1 : 0);
      if (fetched) {
        assert.equal(options.connectTimeout, 10000); assert.equal(options.readTimeout, 60000);
      }
      const available = fetched && (status === 200 || status === 'bitmap');
      assert.equal(lease.source.subtitleFd, available ? 20 : -1);
      if (status === 200 && fetched) {
        const content = files.get(30);
        assert.ok((typeof content === 'string' ? content : new TextDecoder().decode(content))
          .startsWith('00:00:32,500'));
        assert.equal(lease.source.subtitleOffsetMs, 30000);
      } else if (available) {
        assert.deepEqual([...new Uint8Array(files.get(30))], [0x50, 0x47, 0, 0xff]);
      } else if (fetched) {
        assert.equal(warnings.length, 1); assert.ok(!warnings[0].includes('secret'));
      } else { assert.equal(warnings.length, 0); }
      const { PlaybackController, PlaybackIntent } = load('playback/Index.ets');
      const controller = new PlaybackController({ create: async () => ({ id: engine, onEvent() {},
        open: async () => {}, setRate: async () => {}, setGain: async () => {}, setSubtitleStyle: async () => {},
        play: async () => {}, release: async () => {},
      }) });
      await controller.open({ ...media, acquire: async () => lease }, 'surface', new PlaybackIntent(), engine);
      assert.equal(controller.current().failure, null);
      await controller.release(); await lease.close();
      assert.deepEqual(closed, available ? [30, 10, 20] : [10]);
      assert.equal(removed.length, available ? 1 : 0);
    });
  }
}

test('episode switch carries immutable choices through the real API report adapter', async () => {
  const load = runtime();
  const { PlaybackSessionCoordinator } = load('playback/Index.ets');
  const { MovieClawPlaybackSession } = load('entry/src/main/ets/playback/MovieClawPlaybackSession.ets');
  const { PlayerParams } = load('entry/src/main/ets/player/PlayerParams.ets');
  const gateFirst = gate(); const bodies = []; const stops = [];
  const api = {
    playbackProgress: async (body) => { if (body.episode_number === 1 && body.event === 'start') { await gateFirst.promise; }
      bodies.push(body); return { ended_by_admin: false }; },
    playbackSessionStop: async (id) => stops.push(id),
  };
  const port = (episode) => new MovieClawPlaybackSession(api, { session_id: `session-${episode}`, decision: { file_id: episode } },
    new PlayerParams(42, episode, 1, episode));
  const coordinator = new PlaybackSessionCoordinator();
  coordinator.bind(port(1)); coordinator.update(42000, 100000, true, 'embedded:1', 'off'); await drain();
  coordinator.update(45000, 100000, false, 'embedded:2', 'external:old');
  coordinator.bind(port(2)); coordinator.update(2000, 100000, true, 'embedded:3', 'external:new');
  gateFirst.resolve(); await drain();
  const old = bodies.filter((body) => body.episode_number === 1);
  assert.deepEqual(old.map((body) => [body.event, body.audio_track, body.subtitle_track, body.position_ms]),
    [['start', 'embedded:1', 'off', null], ['stop', 'embedded:2', 'external:old', 45000]]);
  assert.deepEqual(stops, ['session-1']);
  coordinator.close(); await drain(); assert.deepEqual(stops, ['session-1', 'session-2']);
});

test('a transient genre failure keeps the old tiles, retries next round, and never touches the rows gate', async () => {
  const load = runtime();
  const { HomeRows } = load('entry/src/main/ets/library/HomeRows.ets');
  const { LibraryHomeStore } = load('entry/src/main/ets/library/LibraryHomeStore.ets');
  const library = { id: 1, name: 'Movies', kind: 'movie', viewer_access: true,
    exclude_from_home: false, scanning: false, organizing: false,
    stats: { item_count: 5, file_count: 6 } };
  // The default layout is exactly these rows: using it as the row prefs keeps build() from appending anything.
  const prefs = HomeRows.build([], [library], []).map((row) => ({ id: row.id, hidden: row.hidden }));
  const rowCalls = [];
  let genreCalls = 0;
  let genreFails = true;
  const api = {
    uiPrefsShow: async () => ({ home: { rows: prefs } }),
    libraryList: async () => [library],
    collectionList: async () => [],
    playbackUpNext: async () => ({ items: [] }),
    playbackFavorites: async () => ({ items: [], total: 0 }),
    libraryItemsList: async () => { rowCalls.push('items'); return []; },
    uiLibraryKindItems: async () => { rowCalls.push('kindItems'); return []; },
    uiLibraryKindGenres: async () => {
      genreCalls++;
      if (genreFails) { throw new Error('genre 503'); }
      return [{ name: 'Drama', count: 2 }];
    },
  };
  const store = new LibraryHomeStore();
  // Round 1: the genre endpoint 503s — rows still commit, genres keep the old value and no fingerprint lands.
  await store.reload(api, 'owner');
  assert.equal(store.rowsLoaded, true);
  assert.equal(genreCalls, 1);
  assert.deepEqual(store.genresByKind, {});
  const rowsAfterFirst = rowCalls.length;
  // Round 2: still failing — the rows gate stays shut, the genre gate keeps retrying.
  await store.reload(api, 'owner');
  assert.equal(rowCalls.length, rowsAfterFirst);
  assert.equal(genreCalls, 2);
  assert.deepEqual(store.genresByKind, {});
  // Round 3: recovered — only the genre distribution refetches and lands its fingerprint.
  genreFails = false;
  await store.reload(api, 'owner');
  assert.equal(rowCalls.length, rowsAfterFirst);
  assert.equal(genreCalls, 3);
  assert.deepEqual(store.genresByKind, { movie: [{ name: 'Drama', count: 2 }] });
  // Round 4: both gates shut — nothing is requested at all.
  await store.reload(api, 'owner');
  assert.equal(rowCalls.length, rowsAfterFirst);
  assert.equal(genreCalls, 3);
});

test('a genre answer landed mid-scan does not outlive the scan', async () => {
  const load = runtime();
  const { HomeRows } = load('entry/src/main/ets/library/HomeRows.ets');
  const { LibraryHomeStore } = load('entry/src/main/ets/library/LibraryHomeStore.ets');
  // Review round 2: while a scan runs the genre endpoint can legitimately answer an
  // empty list and still commit its fingerprint. Once the scan lands files and ends,
  // the fingerprint has to move so the next poll brings the tiles back — an empty
  // answer must never be remembered as the final verdict.
  let scanning = true;
  let itemCount = 0;
  const library = () => ({ id: 7, name: 'Movies', kind: 'movie', viewer_access: true,
    exclude_from_home: false, scanning, organizing: false,
    stats: { item_count: itemCount, file_count: itemCount } });
  const prefs = HomeRows.build([], [library()], []).map((row) => ({ id: row.id, hidden: row.hidden }));
  let genreCalls = 0;
  const api = {
    uiPrefsShow: async () => ({ home: { rows: prefs } }),
    libraryList: async () => [library()],
    collectionList: async () => [],
    playbackUpNext: async () => ({ items: [] }),
    playbackFavorites: async () => ({ items: [], total: 0 }),
    libraryItemsList: async () => [],
    uiLibraryKindItems: async () => [],
    uiLibraryKindGenres: async () => {
      genreCalls++;
      return scanning ? [] : [{ name: 'Drama', count: 2 }];
    },
  };
  const store = new LibraryHomeStore();
  // Round 1: mid-scan the endpoint succeeds with an empty list — the fingerprint commits.
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 1);
  assert.deepEqual(store.genresByKind, { movie: [] });
  // Round 2: still scanning and the ledger has not moved — the genre gate stays shut.
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 1);
  assert.deepEqual(store.genresByKind, { movie: [] });
  // Round 3: the scan batch has landed and the scan ended — the fingerprint moves, the tiles come back.
  scanning = false;
  itemCount = 2;
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 2);
  assert.deepEqual(store.genresByKind, { movie: [{ name: 'Drama', count: 2 }] });
  // Round 4: the world is stable again — nothing is requested.
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 2);
  assert.deepEqual(store.genresByKind, { movie: [{ name: 'Drama', count: 2 }] });
});

test('the genre fingerprint moves with exclude, viewer access, and metadata refresh', async () => {
  const load = runtime();
  const { HomeRows } = load('entry/src/main/ets/library/HomeRows.ets');
  const { LibraryHomeStore } = load('entry/src/main/ets/library/LibraryHomeStore.ets');
  // Review round 5: the genre aggregate is served per kind, and the server folds each
  // library in or out by its home visibility, viewer access, and metadata refresh. Those
  // transitions must move the fingerprint even when the ledger (item/file counts) stands
  // still, or the tiles go stale until an unrelated counter ticks. A stable sibling
  // library keeps the genres row itself alive through every flip — a single flipping
  // library would drag the row down (and the kind list with it) instead.
  const world = { excluded: false, viewer: true, refreshing: false };
  const stable = { id: 1, name: 'Movies', kind: 'movie', viewer_access: true,
    exclude_from_home: false, scanning: false, organizing: false,
    stats: { item_count: 5, file_count: 6 } };
  const flipping = () => ({ id: 2, name: 'Archive', kind: 'movie', viewer_access: world.viewer,
    exclude_from_home: world.excluded, scanning: false, organizing: false,
    metadata_refresh: world.refreshing
      ? { refreshing: true, processed: 1, total: 2, failed: 0, stopping: false, active: [] }
      : undefined,
    stats: { item_count: 3, file_count: 4 } });
  const prefs = HomeRows.build([], [stable, flipping()], []).map((row) => ({ id: row.id, hidden: row.hidden }));
  let genreCalls = 0;
  const api = {
    uiPrefsShow: async () => ({ home: { rows: prefs } }),
    libraryList: async () => [stable, flipping()],
    collectionList: async () => [],
    playbackUpNext: async () => ({ items: [] }),
    playbackFavorites: async () => ({ items: [], total: 0 }),
    libraryItemsList: async () => [],
    uiLibraryKindItems: async () => [],
    uiLibraryKindGenres: async () => {
      genreCalls++;
      return [{ name: 'Drama', count: 2 }];
    },
  };
  const store = new LibraryHomeStore();
  // Round 1: the baseline lands.
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 1);
  assert.deepEqual(store.genresByKind, { movie: [{ name: 'Drama', count: 2 }] });
  // Round 2: the ledger and every state bit are unchanged — the gate stays shut.
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 1);
  // Round 3: the library is excluded from home — the server's aggregate changes.
  world.excluded = true;
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 2);
  // Round 4: back in — refetch again.
  world.excluded = false;
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 3);
  // Round 5: viewer access drops (locked admin card) — the library leaves the aggregate.
  world.viewer = false;
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 4);
  // Round 6: browsable again — refetch.
  world.viewer = true;
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 5);
  // Round 7: a whole-library metadata refresh starts — genre names can change mid-run.
  world.refreshing = true;
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 6);
  // Round 8: the refresh ends — the final verdict can differ from the mid-run answer.
  world.refreshing = false;
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 7);
  assert.deepEqual(store.genresByKind, { movie: [{ name: 'Drama', count: 2 }] });
  // Round 9: the world is stable — nothing is requested.
  await store.reload(api, 'owner');
  assert.equal(genreCalls, 7);
  assert.deepEqual(store.genresByKind, { movie: [{ name: 'Drama', count: 2 }] });
});

// —— Pura X 折叠竞态（PR #1289 审查 P2-1/P2-2 的宿主回归覆盖）——
// toggleLandscape 是异步的：等窗口、写偏好都可能横跨一次折叠事件。过期的
// 横屏请求不得把锁写上外屏；普通手机的原有锁定/解锁行为保持不变。

test('toggleLandscape on a normal phone locks landscape and toggles back to portrait', async () => {
  const writes = [];
  const load = runtime({ '@kit.ArkUI': {
    display: foldDisplayMock(),
    window: { getLastWindow: async () => ({ setPreferredOrientation: async (o) => { writes.push(o); } }),
      Orientation: windowOrientations },
  } });
  const { PhonePlaybackHost } = load('entry/src/main/ets/playback/PhonePlaybackHost.ets');
  const host = new PhonePlaybackHost();
  host.bindUI({ getHostContext: () => ({}) });
  await host.toggleLandscape();
  assert.equal(host.landscapeLocked, true);
  await host.toggleLandscape();
  assert.equal(host.landscapeLocked, false);
  assert.deepEqual(writes, [windowOrientations.AUTO_ROTATION_LANDSCAPE, windowOrientations.PORTRAIT]);
});

test('a fold landing while toggleLandscape still waits for the window never locks the cover into landscape', async () => {
  const writes = [];
  const windowGate = gate();
  const load = runtime({ '@kit.ArkUI': {
    display: foldDisplayMock(),
    window: { getLastWindow: async () => {
      await windowGate.promise;
      return { setPreferredOrientation: async (o) => { writes.push(o); } };
    }, Orientation: windowOrientations },
  } });
  const { PhonePlaybackHost } = load('entry/src/main/ets/playback/PhonePlaybackHost.ets');
  const { FoldState } = load('entry/src/main/ets/common/FoldState.ets');
  const host = new PhonePlaybackHost();
  host.bindUI({ getHostContext: () => ({}) });
  const toggling = host.toggleLandscape();
  await drain();
  // 折叠事件在 getLastWindow 释放前到达：这次过期的切换必须整体作废，
  // 落地后既不锁横屏、也不碰方向偏好（外屏保持竖屏）。
  FoldState.shared().coverActive = true;
  windowGate.resolve();
  await toggling;
  assert.equal(host.landscapeLocked, false);
  assert.deepEqual(writes, []);
});

test('a fold landing while the landscape write is in flight is corrected back to portrait', async () => {
  const writes = [];
  const writeGate = gate();
  const load = runtime({ '@kit.ArkUI': {
    display: foldDisplayMock(),
    window: { getLastWindow: async () => ({ setPreferredOrientation: async (o) => {
      if (o === windowOrientations.AUTO_ROTATION_LANDSCAPE) { await writeGate.promise; }
      writes.push(o);
    } }), Orientation: windowOrientations },
  } });
  const { PhonePlaybackHost } = load('entry/src/main/ets/playback/PhonePlaybackHost.ets');
  const { FoldState } = load('entry/src/main/ets/common/FoldState.ets');
  const host = new PhonePlaybackHost();
  host.bindUI({ getHostContext: () => ({}) });
  const toggling = host.toggleLandscape();
  await drain();
  assert.equal(host.landscapeLocked, true);
  // 横屏写入还在途时折叠：写入落地后必须复查折叠态，把锁摘掉并补正竖屏
  // （两次写入都收敛竖屏，幂等）。
  FoldState.shared().coverActive = true;
  writeGate.resolve();
  await toggling;
  assert.equal(host.landscapeLocked, false);
  assert.deepEqual(writes, [windowOrientations.AUTO_ROTATION_LANDSCAPE, windowOrientations.PORTRAIT]);
});

// —— HDR 直通门控（PR #1396 第二轮复审）——
// HDR 输出只跟真实 HDR 流 + AVPlayer 渲染路径走：屏幕探测只认视频 HDR
// 格式（NONE / IMAGE_HDR_* 是照片口径）；SDR 源、tone-map 成 SDR、mpv 渲染
// 一律不进广色域；退出时排在途 enable 后面的 disable 必须把窗口还原。

const colorSpaces = { WIDE_GAMUT: 1, DEFAULT: 0 };

function hdrWindowMock(writes, wideGate = null) {
  return { getLastWindow: async () => ({ setWindowColorSpace: async (cs) => {
    if (wideGate !== null && cs === colorSpaces.WIDE_GAMUT) { await wideGate.promise; }
    writes.push(cs);
  } }), ColorSpace: colorSpaces };
}

function hdrHost({ hdrFormats = [2], sourceHdr = 'HDR10', toneMap = false } = {}) {
  const writes = [];
  const load = runtime({ '@kit.ArkUI': {
    display: foldDisplayMock(hdrFormats),
    window: hdrWindowMock(writes),
  } });
  const { PhonePlaybackHost } = load('entry/src/main/ets/playback/PhonePlaybackHost.ets');
  const { PlaybackSnapshot } = load('playback/Index.ets');
  const host = new PhonePlaybackHost();
  host.bindUI({ getHostContext: () => ({}) });
  host.bindController(); // aboutToAppear 才接线，裸构造的宿主要手动接
  host.session = {
    decision: { tier: 0, video: { tone_map: toneMap }, audio_tracks: [], subtitles: [], reason: '' },
    source: { hdr: sourceHdr },
    progressive_segments: false, start_ms: 0, timeline: 'file', subtitle_urls: [], chapters: [],
  };
  const snap = (engine) => {
    const snapshot = new PlaybackSnapshot();
    snapshot.engine = engine; snapshot.phase = 'ready';
    host.controller.onSnapshot(snapshot);
  };
  return { host, writes, snap };
}

test('a screen reporting only photo HDR or NONE never claims video HDR passthrough', async () => {
  const load = runtime({ '@kit.ArkUI': { display: foldDisplayMock([0, 6]) } });
  const { HdrCapabilityProbe } = load('player_engine/Index.ets');
  assert.equal(HdrCapabilityProbe.hdrPassthrough, false);
  const { MovieClawPlaybackGateway } = load('entry/src/main/ets/playback/MovieClawPlaybackGateway.ets');
  assert.equal(MovieClawPlaybackGateway.capability('avplayer').hdr_passthrough, false);
});

test('a vivid-capable screen reports passthrough without dolby vision or hevc transcode claims', async () => {
  const load = runtime({ '@kit.ArkUI': { display: foldDisplayMock([3]) } });
  const { HdrCapabilityProbe } = load('player_engine/Index.ets');
  assert.equal(HdrCapabilityProbe.hdrPassthrough, true);
  const { MovieClawPlaybackGateway } = load('entry/src/main/ets/playback/MovieClawPlaybackGateway.ets');
  const cap = MovieClawPlaybackGateway.capability('avplayer');
  assert.equal(cap.hdr_passthrough, true);
  // HDR Vivid 屏 ≠ 杜比视界解码器；HEVC 无惩罚回退（#1008）未实现前不申报。
  assert.equal(cap.dolby_vision_profiles, undefined);
  assert.equal(cap.dolby_vision_base_layer_profiles, undefined);
  assert.equal(cap.hevc_transcode, undefined);
  // mpv 引擎经 OHCodec 硬解 P5（解码器转 BT.2020 PQ）+ libplacebo 色调映射，可直通。
  const mpvCap = MovieClawPlaybackGateway.capability('mpv');
  assert.deepEqual(mpvCap.dolby_vision_profiles, [5]);
});

test('HDR output follows the actual engine: only avplayer playing an HDR stream goes wide gamut', async () => {
  const { host, writes, snap } = hdrHost();
  snap('mpv');
  await drain();
  assert.deepEqual(writes, []);
  snap('avplayer');
  await drain();
  assert.deepEqual(writes, [colorSpaces.WIDE_GAMUT]);
  assert.equal(host.isHdrActive, true);
  // 冻结回退/换引擎切到 mpv：必须立刻还原默认色彩空间
  snap('mpv');
  await drain();
  assert.deepEqual(writes, [colorSpaces.WIDE_GAMUT, colorSpaces.DEFAULT]);
  assert.equal(host.isHdrActive, false);
});

test('SDR sources, tone-mapped streams and photo-only screens never enter wide gamut', async () => {
  const sdr = hdrHost({ sourceHdr: null });
  sdr.snap('avplayer');
  await drain();
  assert.deepEqual(sdr.writes, []);

  const mapped = hdrHost({ toneMap: true });
  mapped.snap('avplayer');
  await drain();
  assert.deepEqual(mapped.writes, []);

  const photoOnly = hdrHost({ hdrFormats: [6] });
  photoOnly.snap('avplayer');
  await drain();
  assert.deepEqual(photoOnly.writes, []);
});

test('exiting while the wide-gamut write is still in flight still restores the default color space', async () => {
  const wideGate = gate();
  const writes = [];
  const load = runtime({ '@kit.ArkUI': {
    display: foldDisplayMock([2]),
    window: hdrWindowMock(writes, wideGate),
  } });
  const { PhonePlaybackHost } = load('entry/src/main/ets/playback/PhonePlaybackHost.ets');
  const host = new PhonePlaybackHost();
  host.bindUI({ getHostContext: () => ({}) });
  const enabling = host.enableHdrOutput();
  const disabling = host.disableHdrOutput(); // 排在途 enable 后面，不许被吞
  wideGate.resolve();
  await enabling;
  await disabling;
  assert.deepEqual(writes, [colorSpaces.WIDE_GAMUT, colorSpaces.DEFAULT]);
  assert.equal(host.isHdrActive, false);
});

function volumeHost({ maxVolume = 15, initialVolume = 7, ready = true } = {}) {
  const timers = clock();
  const listeners = [];
  let volume = initialVolume;
  const audioKit = {
    StreamUsage: { STREAM_USAGE_MUSIC: 1, STREAM_USAGE_MOVIE: 10 },
    AudioVolumeType: { MEDIA: 1 },
    DEFAULT_VOLUME_GROUP_ID: 0,
    getAudioManager: () => ({
      getVolumeManager: () => ({
        getVolumeGroupManagerSync: () => {
          if (!ready) { throw new Error('volume group unavailable'); }
          return {
            getMaxVolumeSync: () => maxVolume,
            getVolumeSync: () => volume,
          };
        },
        on: (type, usage, handler) => {
          if (type === 'streamVolumeChange') { listeners.push({ usage, handler }); }
        },
        off: (type, handler) => {
          if (type !== 'streamVolumeChange') { return; }
          for (let i = listeners.length - 1; i >= 0; i--) {
            if (handler === undefined || listeners[i].handler === handler) { listeners.splice(i, 1); }
          }
        },
      }),
    }),
  };
  const load = runtime({ '@kit.AudioKit': { audio: audioKit } }, timers);
  const { PhonePlaybackHost } = load('entry/src/main/ets/playback/PhonePlaybackHost.ets');
  const host = new PhonePlaybackHost();
  host.layerHeight = 1000;
  host.aboutToAppear();
  const emitVolume = (event) => {
    const targetUsage = event.streamUsage ?? audioKit.StreamUsage.STREAM_USAGE_MUSIC;
    volume = event.volume;
    for (const sub of [...listeners]) {
      if (sub.usage === targetUsage) { sub.handler({ streamUsage: targetUsage, ...event }); }
    }
  };
  return { host, timers, listeners, audioKit, emitVolume };
}

test('hardware volume keys show and refresh the capsule across MUSIC and MOVIE streams, then auto-hide after 0.9s', async () => {
  const { host, timers, listeners, audioKit, emitVolume } = volumeHost({ maxVolume: 15, initialVolume: 5 });
  assert.deepEqual(listeners.map((l) => l.usage), [audioKit.StreamUsage.STREAM_USAGE_MUSIC, audioKit.StreamUsage.STREAM_USAGE_MOVIE]);

  emitVolume({ streamUsage: audioKit.StreamUsage.STREAM_USAGE_MUSIC, volume: 9, updateUi: false });
  assert.equal(host.volumeLevel, 9);
  assert.equal(host.adjustSide, 'volume');
  assert.equal(host.adjustValue, 9 / 15);

  // 500ms 后由 mpv MOVIE 流再按一次：刷新数值并重算 0.9s 倒计时
  await timers.advance(500);
  emitVolume({ streamUsage: audioKit.StreamUsage.STREAM_USAGE_MOVIE, volume: 12, updateUi: false });
  assert.equal(host.volumeLevel, 12);
  assert.equal(host.adjustValue, 12 / 15);

  await timers.advance(899);
  assert.equal(host.adjustSide, 'volume');
  await timers.advance(1);
  assert.equal(host.adjustSide, '');

  // updateUi=true 时只同步数值不弹自绘胶囊
  emitVolume({ streamUsage: audioKit.StreamUsage.STREAM_USAGE_MUSIC, volume: 6, updateUi: true });
  assert.equal(host.volumeLevel, 6);
  assert.equal(host.adjustSide, '');
  host.aboutToDisappear();
});

test('in-flight streamVolumeChange callbacks during vertical volume swipe do not overwrite volumeLevel or adjustValue', async () => {
  const { host, timers, emitVolume } = volumeHost({ maxVolume: 15, initialVolume: 5 });
  host.adjustBegan('volume');
  // 连续上滑：fullSweepRatio = 0.6，layerHeight = 1000 => sweep = 600；dy = -170 => value = 5/15 + 170/600 ≈ 0.6167 -> round(9.25) = 9
  host.adjustChanged(-170);
  const expectedValue = host.adjustValue;
  assert.equal(host.volumeLevel, 9);

  // 手指未松开时到达滞后的系统回执（例如旧档位 7）
  emitVolume({ volume: 7, updateUi: false });
  assert.equal(host.volumeLevel, 9);
  assert.equal(host.adjustValue, expectedValue);
  assert.equal(host.adjustSide, 'volume');

  // 滑动中不应因回执提前触发 0.9s 自动收起
  await timers.advance(1200);
  assert.equal(host.adjustSide, 'volume');

  host.adjustEnded();
  await timers.advance(900);
  assert.equal(host.adjustSide, '');
  host.aboutToDisappear();
});

test('late self-echo after releasing vertical swipe does not jump adjustValue, overwrite volumeLevel, or reset 0.9s timer', async () => {
  const { host, timers, emitVolume } = volumeHost({ maxVolume: 15, initialVolume: 5 });
  host.adjustBegan('volume');
  host.adjustChanged(-170);
  const smoothValue = host.adjustValue;
  assert.equal(host.volumeLevel, 9);
  host.adjustEnded();

  // 松手 100ms 后由 AVVolumePanel 引发的异步回执到达：不得把 smoothValue 覆盖成 9/15 或把 volumeLevel 改写为 8
  await timers.advance(100);
  emitVolume({ volume: 8, updateUi: false });
  assert.equal(host.volumeLevel, 9);
  assert.equal(host.adjustValue, smoothValue);
  assert.equal(host.adjustSide, 'volume');

  // 0.9s 倒计时不被迟到回执重置：距 adjustEnded 满 900ms 即收起
  await timers.advance(799);
  assert.equal(host.adjustSide, 'volume');
  await timers.advance(1);
  assert.equal(host.adjustSide, '');

  // 落定窗口（300ms）之后按下真实硬件音量键：正常弹出胶囊并更新数值
  emitVolume({ volume: 11, updateUi: false });
  assert.equal(host.volumeLevel, 11);
  assert.equal(host.adjustSide, 'volume');
  assert.equal(host.adjustValue, 11 / 15);
  host.aboutToDisappear();
});

test('volume key events are ignored in pipActive, detached, disposed, and unbound after aboutToDisappear', () => {
  const pipCase = volumeHost({ maxVolume: 15, initialVolume: 5 });
  pipCase.host.pipActive = true;
  pipCase.emitVolume({ volume: 12, updateUi: false });
  assert.equal(pipCase.host.volumeLevel, 5);
  assert.equal(pipCase.host.adjustSide, '');
  // 带 pipActive 离开页面也要解绑监听
  pipCase.host.aboutToDisappear();
  assert.equal(pipCase.listeners.length, 0);

  const detachedCase = volumeHost({ maxVolume: 15, initialVolume: 5 });
  detachedCase.host.detached = true;
  detachedCase.emitVolume({ volume: 12, updateUi: false });
  assert.equal(detachedCase.host.volumeLevel, 5);
  assert.equal(detachedCase.host.adjustSide, '');

  const disposedCase = volumeHost({ maxVolume: 15, initialVolume: 5 });
  disposedCase.host.disposed = true;
  disposedCase.emitVolume({ volume: 12, updateUi: false });
  assert.equal(disposedCase.host.volumeLevel, 5);
  assert.equal(disposedCase.host.adjustSide, '');

  // 亮度手势激活期间只同步 volumeLevel，不抢胶囊；若 initSystemVolume 失败也不按 15 截断
  const unreadyCase = volumeHost({ ready: false });
  unreadyCase.host.adjustBegan('brightness');
  unreadyCase.emitVolume({ volume: 20, updateUi: false });
  assert.equal(unreadyCase.host.volumeLevel, 20);
  assert.equal(unreadyCase.host.adjustSide, 'brightness');
  unreadyCase.host.adjustEnded();
  unreadyCase.host.adjustSide = '';
  unreadyCase.emitVolume({ volume: 18, updateUi: false });
  assert.equal(unreadyCase.host.volumeLevel, 18);
  assert.equal(unreadyCase.host.adjustValue, 18 / 20);
  unreadyCase.host.aboutToDisappear();
  assert.equal(unreadyCase.listeners.length, 0);
});
