import { describe, it, expect } from '@ohos/hypium';
import { EngineEvent, EngineFactory, EngineFailure, EngineId, EngineSource, EngineTrack,
  PlayerEngine, SubtitleStyle } from '@movieclaw/player-engine';
import { assToSrt, MediaLease, PlaybackController, PlaybackIntent, PlaybackMedia, shiftSubtitleTimeline } from '@movieclaw/playback';

class FakeEngine implements PlayerEngine {
  onEvent: (event: EngineEvent) => void = (): void => {};
  calls: string[] = [];
  source: EngineSource | null = null;
  fixtureTracks: EngineTrack[] | null = null;
  failure: EngineFailure | null = null;
  gate: Promise<void> = Promise.resolve();
  seekGate: Promise<void> = Promise.resolve();
  playGate: Promise<void> = Promise.resolve();
  releaseGate: Promise<void> = Promise.resolve();
  tracksGate: Promise<void> = Promise.resolve();
  afterSeek: () => void = (): void => {};
  public id: EngineId;
  private order: string[];
  constructor(id: EngineId,
    order: string[]) {
    this.id = id;
    this.order = order;
  }
  async open(source: EngineSource, surface: string): Promise<void> {
    this.source = source; this.calls.push(`open:${surface}`);
    await this.gate;
    if (this.failure !== null) { throw this.failure; }
  }
  async play(): Promise<void> { this.calls.push('play'); await this.playGate; this.state('playing'); }
  async pause(): Promise<void> { this.calls.push('pause'); this.state('paused'); }
  async seek(ms: number): Promise<void> { this.calls.push(`seek:${ms}`); await this.seekGate; this.afterSeek(); }
  async setRate(rate: number): Promise<void> { this.calls.push(`rate:${rate}`); }
  async setGain(gain: number): Promise<void> { this.calls.push(`gain:${gain}`); }
  async setSubtitleStyle(style: SubtitleStyle): Promise<void> {}
  attachFailure: EngineFailure | null = null;
  async attachSubtitle(source: EngineSource): Promise<void> {
    this.calls.push(`attachSub:${source.subtitlePath ?? source.subtitleUrl}`);
    if (this.attachFailure !== null) { throw this.attachFailure; }
  }
  async tracks(): Promise<EngineTrack[]> {
    await this.tracksGate;
    if (this.fixtureTracks !== null) { return this.fixtureTracks; }
    return [{ id: this.id === 'avplayer' ? 2 : 17, kind: 'audio', language: 'jpn', title: '', selected: false }];
  }
  async selectTrack(kind: string, id: number): Promise<void> { this.calls.push(`${kind}:${id}`); }
  async release(): Promise<void> {
    this.calls.push('release'); this.order.push(`${this.id}:release`); await this.releaseGate;
  }
  state(state: 'playing' | 'paused' | 'ended'): void {
    const event = new EngineEvent(); event.type = 'state'; event.state = state; this.onEvent(event);
  }
  time(ms: number): void {
    const event = new EngineEvent(); event.type = 'time'; event.positionMs = ms; event.durationMs = 100000; this.onEvent(event);
  }
  frame(): void {
    const event = new EngineEvent(); event.type = 'firstFrame'; this.onEvent(event);
  }
  interrupt(hint: string): void {
    const event = new EngineEvent(); event.type = 'interrupt'; event.hint = hint; this.onEvent(event);
  }
  frozen(ms: number): void {
    const event = new EngineEvent(); event.type = 'frozen'; event.positionMs = ms; this.onEvent(event);
  }
}
class FakeFactory implements EngineFactory {
  order: string[] = [];
  created: string[] = [];
  avp: FakeEngine = new FakeEngine('avplayer', this.order);
  mpv: FakeEngine = new FakeEngine('mpv', this.order);
  creation: Promise<void> = Promise.resolve();
  async create(id: EngineId): Promise<PlayerEngine> {
    this.created.push(id); await this.creation;
    return id === 'avplayer' ? this.avp : this.mpv;
  }
}
class FakeLease implements MediaLease {
  public source: EngineSource;
  private order: string[];
  private number: number;
  constructor(source: EngineSource,
    order: string[],
    number: number) {
    this.source = source;
    this.order = order;
    this.number = number;
  }
  async close(): Promise<void> { this.order.push(`lease:${this.number}:close`); }
}
class FakeMedia implements PlaybackMedia {
  originMs: number = 0;
  durationMs: number = 100000;
  acquired: number = 0;
  private order: string[];
  constructor(order: string[]) {
    this.order = order;
  }
  async acquire(): Promise<MediaLease> {
    this.acquired++;
    return new FakeLease({ url: 'https://fixture.invalid/movie', fd: this.acquired,
      length: 100, subtitleFd: -1, subtitleUrl: '' }, this.order, this.acquired);
  }
}
class FakeRemoteMedia implements PlaybackMedia {
  originMs: number = 0;
  durationMs: number = 100000;
  acquired: number = 0;
  private order: string[];
  constructor(order: string[]) {
    this.order = order;
  }
  async acquire(): Promise<MediaLease> {
    this.acquired++;
    return new FakeLease({ url: 'https://fixture.invalid/stream', fd: -1,
      length: 0, subtitleFd: -1, subtitleUrl: '', isHls: true }, this.order, this.acquired);
  }
}
/** 远程直连（/stream 一类 Range 可 seek 的 URL）：续播 seek 走 prepared 态，in-session 拖动转 mpv。 */
class FakeDirectRemoteMedia implements PlaybackMedia {
  originMs: number = 0;
  durationMs: number = 100000;
  acquired: number = 0;
  private order: string[];
  constructor(order: string[]) {
    this.order = order;
  }
  async acquire(): Promise<MediaLease> {
    this.acquired++;
    return new FakeLease({ url: 'https://fixture.invalid/stream', fd: -1,
      length: 0, subtitleFd: -1, subtitleUrl: '', isHls: false }, this.order, this.acquired);
  }
}
/** 带会话 key 的远程媒体：宿主标注文件 id 后，冻结重开上限跨 open 累计。 */
class FakeSessionMedia implements PlaybackMedia {
  originMs: number = 0;
  durationMs: number = 100000;
  sessionKey: string = 'file:7';
  acquired: number = 0;
  private order: string[];
  constructor(order: string[]) {
    this.order = order;
  }
  async acquire(): Promise<MediaLease> {
    this.acquired++;
    return new FakeLease({ url: 'https://fixture.invalid/stream', fd: -1,
      length: 0, subtitleFd: -1, subtitleUrl: '', isHls: true }, this.order, this.acquired);
  }
}
class Gate {
  release: () => void = (): void => {};
  promise: Promise<void> = new Promise<void>((resolve): void => { this.release = resolve; });
}
async function microtasks(): Promise<void> {
  for (let i = 0; i < 30; i++) { await Promise.resolve(); }
}

export default function playbackControllerTest() {
  describe('PlaybackController', () => {
    it('release_completes_while_play_is_unacknowledged', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate(); factory.avp.playGate = gate.promise;
      const controller = new PlaybackController(factory);
      const opening = controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      await microtasks(); await controller.release(); await opening;
      expect(controller.current().phase).assertEqual('idle');
      gate.release(); await microtasks();
      expect(controller.current().phase).assertEqual('idle');
    });
    it('release_deadline_keeps_the_lease_until_native_teardown_finishes', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate(); factory.mpv.releaseGate = gate.promise;
      const controller = new PlaybackController(factory);
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent(), 'mpv');
      await controller.release();
      expect(controller.current().phase).assertEqual('idle');
      expect(factory.order.join(',')).assertEqual('mpv:release');
      gate.release(); await microtasks();
      expect(factory.order.join(',')).assertEqual('mpv:release,lease:1:close');
    });
    it('timed_out_teardown_recreates_surface_before_episode_reopen', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate(); factory.mpv.releaseGate = gate.promise;
      const controller = new PlaybackController(factory); const media = new FakeMedia(factory.order);
      controller.onSurfaceReset = async (): Promise<string> => {
        expect(factory.order.join(',')).assertEqual('mpv:release'); return 'replacement';
      };
      await controller.open(media, 'original', new PlaybackIntent(), 'mpv');
      await controller.release();
      await controller.open(media, 'original', new PlaybackIntent(), 'avplayer');
      expect(factory.avp.calls.includes('open:replacement')).assertTrue();
      expect(factory.order.join(',')).assertEqual('mpv:release');
      gate.release(); await microtasks(); await controller.release();
      expect(factory.order.join(',')).assertEqual('mpv:release,lease:1:close,avplayer:release,lease:2:close');
    });
    for (const action of ['pause', 'interrupt', 'release']) {
      it(`confirmed_startup_${action}_cancels_unacknowledged_resume`, 0, async () => {
        const factory = new FakeFactory(); const controller = new PlaybackController(factory);
        await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
        const frame = new EngineEvent(); frame.type = 'firstFrame'; factory.avp.onEvent(frame);
        await controller.pause(); const gate = new Gate(); factory.avp.playGate = gate.promise;
        let resumed = false;
        const resuming = controller.play().then((): void => { resumed = true; }); await microtasks();
        if (action === 'interrupt') { factory.avp.interrupt('pause'); }
        else if (action === 'release') { await controller.release(); }
        else { controller.pause(); }
        await microtasks(); expect(resumed).assertTrue(); await resuming;
        gate.release(); await microtasks(); await controller.release();
        expect(controller.current().failure === null).assertTrue();
      });
    }
    it('defaults_to_AVPlayer_without_creating_MPV', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(controller.current().playing).assertTrue();
      expect(controller.current().firstFrame).assertFalse();
      await controller.release();
    });
    it('fallback_does_not_keep_the_failed_engines_buffering_state', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate(); factory.avp.gate = gate.promise;
      factory.avp.failure = new EngineFailure('unsupported', 5400106, 'fixture');
      const controller = new PlaybackController(factory);
      const opening = controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      await microtasks();
      const buffering = new EngineEvent(); buffering.type = 'buffering'; buffering.hint = 'start';
      factory.avp.onEvent(buffering);
      expect(controller.current().buffering).assertTrue();
      gate.release(); await opening;
      expect(controller.current().engine).assertEqual('mpv');
      expect(controller.current().buffering).assertFalse();
      await controller.release();
    });
    it('fallback_waits_for_a_fresh_surface_after_releasing_the_native_producer', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate();
      factory.avp.failure = new EngineFailure('unsupported', 5400106, 'fixture');
      const controller = new PlaybackController(factory);
      controller.onSurfaceReset = async (): Promise<string> => {
        expect(factory.order.join(',')).assertEqual('avplayer:release,lease:1:close');
        await gate.promise; return 'replacement';
      };
      const opening = controller.open(new FakeMedia(factory.order), 'original', new PlaybackIntent());
      await microtasks(); expect(factory.created.join(',')).assertEqual('avplayer');
      gate.release(); await opening;
      expect(factory.mpv.calls.includes('open:replacement')).assertTrue();
      await controller.release();
    });
    it('exiting_while_surface_is_recreated_does_not_start_a_stale_fallback', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate();
      factory.avp.failure = new EngineFailure('unsupported', 5400106, 'fixture');
      const controller = new PlaybackController(factory);
      controller.onSurfaceReset = async (): Promise<string> => { await gate.promise; return 'stale'; };
      const opening = controller.open(new FakeMedia(factory.order), 'original', new PlaybackIntent());
      await microtasks(); await controller.release(); gate.release(); await opening;
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(controller.current().phase).assertEqual('idle');
    });
    it('unsupported_reopens_same_media_with_independent_lease_and_preserves_intent', 0, async () => {
      const factory = new FakeFactory(); const media = new FakeMedia(factory.order);
      factory.avp.failure = new EngineFailure('unsupported', 5400106, 'fixture');
      const intent = new PlaybackIntent(); intent.positionMs = 42000; intent.paused = true; intent.rate = 1.5;
      const controller = new PlaybackController(factory);
      await controller.open(media, 'surface', intent);
      expect(factory.created.join(',')).assertEqual('avplayer,mpv');
      expect(factory.order.join(',')).assertEqual('avplayer:release,lease:1:close');
      expect(factory.mpv.source?.fd).assertEqual(2);
      expect(factory.mpv.calls.includes('seek:42000')).assertTrue();
      expect(factory.mpv.calls.includes('rate:1.5')).assertTrue();
      expect(factory.mpv.calls.includes('play')).assertFalse();
      await controller.release();
      expect(factory.order.join(',')).assertEqual('avplayer:release,lease:1:close,mpv:release,lease:2:close');
    });
    it('first_deferred_failure_survives_secondary_state_errors', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      factory.avp.afterSeek = (): void => {
        const first = new EngineEvent(); first.type = 'error';
        first.failure = new EngineFailure('decode', 5400103, 'demux failure');
        factory.avp.onEvent(first);
        const secondary = new EngineEvent(); secondary.type = 'error';
        secondary.failure = new EngineFailure('internal', 5400102, 'state error');
        factory.avp.onEvent(secondary);
      };
      let code = 0;
      controller.onEvent = (event: EngineEvent): void => {
        if (event.type === 'fallback') { code = event.failure?.code ?? 0; }
      };
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeMedia(factory.order), 'surface', intent);
      factory.avp.frame(); await microtasks(); await microtasks();
      expect(factory.created.join(',')).assertEqual('avplayer,mpv');
      expect(code).assertEqual(5400103);
      expect(controller.current().playing).assertTrue();
      await controller.release();
    });
    it('runtime_service_death_reopens_MPV_at_current_position', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      factory.avp.frame(); await microtasks();
      factory.avp.time(42000);
      const failure = new EngineEvent(); failure.type = 'error';
      failure.failure = new EngineFailure('unavailable', 5400105, 'service died fixture');
      factory.avp.onEvent(failure);
      await microtasks(); await microtasks();
      expect(factory.created.join(',')).assertEqual('avplayer,mpv');
      expect(factory.order.join(',')).assertEqual('avplayer:release,lease:1:close');
      expect(factory.mpv.calls.includes('seek:42000')).assertTrue();
      expect(controller.current().playing).assertTrue();
      await controller.release();
    });
    it('network_failure_does_not_trigger_codec_fallback', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      factory.avp.failure = new EngineFailure('network', 5411010, 'certificate fixture');
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(controller.current().failure?.kind).assertEqual('network');
      await controller.release();
    });
    it('both_engines_failing_emits_one_terminal_failure', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      factory.avp.failure = new EngineFailure('unsupported', 1, 'fixture');
      factory.mpv.failure = new EngineFailure('unsupported', 2, 'fixture');
      let failures = 0; controller.onFailure = (): void => { failures++; };
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      expect(failures).assertEqual(1); expect(factory.created.length).assertEqual(2);
      await controller.release();
    });
    it('explicit_engine_selection_is_respected', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent(), 'mpv');
      expect(factory.created.join(',')).assertEqual('mpv'); await controller.release();
    });
    it('text_subtitles_follow_nonzero_session_origin', 0, () => {
      expect(shiftSubtitleTimeline('00:00:32,500 --> 00:00:34,000\nHello', 30000))
        .assertEqual('00:00:02,500 --> 00:00:04,000\nHello');
      expect(shiftSubtitleTimeline('Dialogue: 0,0:00:32.50,0:00:34.00,Default,,0,0,0,,Hello', 30000))
        .assertContain('00:00:02.50,00:00:04.00');
    });
    it('ass_events_convert_to_plain_srt_cues', 0, () => {
      const ass = '[Script Info]\nScriptType: v4.00+\n\n[Events]\n'
        + 'Format: Marked, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
        + 'Dialogue: Marked=0,0:01:02.03,0:01:03.00,Default,,0,0,0,,<i>bye</i>&amp;more\n'
        + 'Dialogue: Marked=0,0:00:32.50,0:00:34.00,Default,,0,0,0,,{\\pos(100,200)}Hello, world\\Nsecond line\n';
      expect(assToSrt(ass)).assertEqual(
        '1\n00:00:32,500 --> 00:00:34,000\nHello, world\nsecond line\n\n'
        + '2\n00:01:02,030 --> 00:01:03,000\nbye&more');
    });
    it('ass_without_events_or_format_yields_empty_srt', 0, () => {
      expect(assToSrt('[Script Info]\nTitle: only')).assertEqual('');
      expect(assToSrt('[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,orphan')).assertEqual('');
    });
    it('seek_before_server_window_requests_a_new_source', 0, async () => {
      const factory = new FakeFactory(); const media = new FakeMedia(factory.order); media.originMs = 30000;
      const controller = new PlaybackController(factory); let requested = -1;
      controller.onSeekOutsideWindow = (ms: number): void => { requested = ms; };
      const intent = new PlaybackIntent(); intent.positionMs = 30000;
      await controller.open(media, 'surface', intent); await controller.seek(10000);
      expect(requested).assertEqual(10000);
      expect(factory.avp.calls.includes('seek:0')).assertFalse(); await controller.release();
    });
    it('file_and_stream_time_are_converted_once', 0, async () => {
      const factory = new FakeFactory(); const media = new FakeMedia(factory.order); media.originMs = 30000;
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      const controller = new PlaybackController(factory); await controller.open(media, 'surface', intent);
      factory.avp.frame(); await microtasks();
      expect(factory.avp.calls.includes('seek:12000')).assertTrue();
      factory.avp.time(15000); expect(controller.current().positionMs).assertEqual(45000);
      expect(controller.current().durationMs).assertEqual(100000);
      await controller.seek(50000); expect(factory.avp.calls.includes('seek:20000')).assertTrue();
      await controller.release();
    });
    it('released_while_factory_pending_disposes_orphan_without_acquiring_file', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate(); factory.creation = gate.promise;
      const media = new FakeMedia(factory.order); const controller = new PlaybackController(factory);
      const opening = controller.open(media, 'old-surface', new PlaybackIntent());
      await microtasks(); await controller.release(); gate.release(); await opening;
      expect(factory.avp.calls.includes('release')).assertTrue(); expect(media.acquired).assertEqual(0);
    });
    it('released_while_open_pending_does_not_play_after_late_ready', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate(); factory.avp.gate = gate.promise;
      const controller = new PlaybackController(factory);
      const opening = controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      await microtasks(); await controller.release(); gate.release(); await opening;
      expect(factory.avp.calls.includes('play')).assertFalse();
      expect(factory.order.join(',')).assertEqual('avplayer:release,lease:1:close');
    });
    it('pause_during_open_is_applied_before_play', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate(); factory.avp.gate = gate.promise;
      const controller = new PlaybackController(factory);
      const opening = controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      await microtasks(); await controller.pause(); gate.release(); await opening;
      expect(factory.avp.calls.includes('play')).assertFalse(); await controller.release();
    });
    it('user_pause_cancels_interruption_resume', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      factory.avp.interrupt('pause'); await microtasks(); await controller.pause();
      const plays = factory.avp.calls.filter((call: string): boolean => call === 'play').length;
      factory.avp.interrupt('resume'); await microtasks();
      expect(factory.avp.calls.filter((call: string): boolean => call === 'play').length).assertEqual(plays);
      await controller.release();
    });
    it('avplayer_seeks_after_the_first_frame_but_mpv_seeks_at_open', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeMedia(factory.order), 'surface', intent);
      const playAt = factory.avp.calls.indexOf('play');
      expect(playAt >= 0).assertTrue();
      expect(factory.avp.calls.includes('seek:42000')).assertFalse();
      factory.avp.frame(); await microtasks();
      expect(factory.avp.calls.includes('seek:42000')).assertTrue();
      expect(factory.avp.calls.indexOf('seek:42000') > playAt).assertTrue();
      const mpvIntent = new PlaybackIntent(); mpvIntent.positionMs = 42000;
      await controller.open(new FakeMedia(factory.order), 'surface', mpvIntent, 'mpv');
      expect(factory.mpv.calls.includes('seek:42000')).assertTrue();
      expect(factory.mpv.calls.indexOf('seek:42000') < factory.mpv.calls.indexOf('play')).assertTrue();
      await controller.release();
    });
    it('remote_hls_resume_lands_via_session_start_without_in_player_seek', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', intent);
      // timeline='file'（v0.51 copyts 全片绝对列表）：续播落点由会话起播点
      // （EXT-X-START）决定——avplayer 直接打开、流内零 seek、不换 mpv。
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(factory.avp.calls.includes('open:surface')).assertTrue();
      expect(factory.avp.calls.filter((call: string): boolean => call.startsWith('seek:')).length)
        .assertEqual(0);
      expect(factory.mpv.calls.length).assertEqual(0);
      expect(controller.current().engine).assertEqual('avplayer');
      expect(controller.current().playing).assertTrue();
      await controller.release();
    });
    it('remote_hls_user_seek_reopens_the_session_at_the_target', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      let reopenedAt = -1;
      controller.onSeekOutsideWindow = (ms: number): void => { reopenedAt = ms; };
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', new PlaybackIntent());
      expect(factory.created.join(',')).assertEqual('avplayer');
      await controller.seek(70000);
      // 流内跳转全拒（histreamer 假 seekDone 真冻结）：拖动交宿主按目标重开
      // 会话——不换 mpv、不发流内 seek。
      expect(reopenedAt).assertEqual(70000);
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(factory.avp.calls.filter((call: string): boolean => call.startsWith('seek:')).length)
        .assertEqual(0);
      expect(factory.mpv.calls.length).assertEqual(0);
      expect(controller.current().positionMs).assertEqual(70000);
      await controller.release();
    });
    it('remote_hls_seek_during_opening_reopens_immediately', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate(); factory.avp.gate = gate.promise;
      const controller = new PlaybackController(factory);
      let reopenedAt = -1;
      controller.onSeekOutsideWindow = (ms: number): void => { reopenedAt = ms; };
      const opening = controller.open(new FakeRemoteMedia(factory.order), 'surface', new PlaybackIntent());
      await microtasks();
      await controller.seek(50000);
      // 打开中的拖动不等首帧、也不并入延迟目标：流内跳转全拒，立即按目标重开。
      expect(reopenedAt).assertEqual(50000);
      gate.release(); await opening;
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(factory.mpv.calls.length).assertEqual(0);
      await controller.release();
    });
    it('remote_hls_seek_before_engine_creation_reopens_once_the_source_is_known', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate(); factory.creation = gate.promise;
      const controller = new PlaybackController(factory);
      const targets: number[] = [];
      controller.onSeekOutsideWindow = (ms: number): void => { targets.push(ms); };
      const opening = controller.open(new FakeRemoteMedia(factory.order), 'surface', new PlaybackIntent());
      await microtasks();
      await controller.seek(50000); await controller.seek(70000);
      expect(targets.length).assertEqual(0);
      gate.release(); await opening;
      await controller.release();
      expect(targets.join(',')).assertEqual('70000');
      expect(factory.avp.calls.includes('open:surface')).assertFalse();
      expect(factory.mpv.calls.length).assertEqual(0);
    });
    it('remote_hls_fixed_avplayer_preference_stays_on_avplayer', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', intent, 'avplayer');
      // 不再「拒开保平安」：落点由会话起播点保证，流内零跳转即零冻结面。
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(controller.current().playing).assertTrue();
      expect(factory.avp.calls.filter((call: string): boolean => call.startsWith('seek:')).length)
        .assertEqual(0);
      expect(factory.mpv.calls.length).assertEqual(0);
      await controller.release();
    });
    it('remote_fresh_start_stays_on_avplayer', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', new PlaybackIntent());
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(factory.avp.calls.includes('open:surface')).assertTrue();
      expect(factory.mpv.calls.length).assertEqual(0);
      expect(controller.current().playing).assertTrue();
      await controller.release();
    });
    for (const hint of ['pause', 'stop']) {
      it(`${hint}_interrupt_during_engine_switching_is_latched_and_blocks_autoplay`, 0, async () => {
        const factory = new FakeFactory(); const gate = new Gate();
        factory.avp.gate = gate.promise;
        const controller = new PlaybackController(factory);
        const opening = controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
        await microtasks();
        // 来电落在切换中：锁存 interrupted，open 完成停在 paused，绝不自动起播。
        factory.avp.interrupt(hint);
        gate.release(); await opening;
        expect(factory.avp.calls.includes('play')).assertFalse();
        expect(controller.current().playing).assertFalse();
        expect(controller.current().phase).assertEqual('paused');
        // 系统下发 RESUME：锁存解除，恢复起播。
        factory.avp.interrupt('resume'); await microtasks(); await microtasks();
        expect(factory.avp.calls.includes('play')).assertTrue();
        expect(factory.avp.calls.filter((call: string): boolean => call === 'play').length)
          .assertEqual(1);
        expect(controller.current().playing).assertTrue();
        await controller.release();
      });
    }
    it('paused_open_defers_the_resume_seek_until_the_first_play_reaches_the_resume_point', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000; intent.paused = true;
      await controller.open(new FakeMedia(factory.order), 'surface', intent);
      // 暂停打开：prepare 态不发 resume-seek（会卡死 FLUSHED），停在 paused。
      expect(factory.avp.calls.includes('seek:42000')).assertFalse();
      expect(controller.current().phase).assertEqual('paused');
      await controller.play();
      expect(factory.avp.calls.includes('seek:42000')).assertFalse();
      // 首帧证明解码器在跑，续播点才落地。
      factory.avp.frame(); await microtasks(); await microtasks();
      expect(factory.avp.calls.includes('seek:42000')).assertTrue();
      expect(factory.avp.calls.indexOf('seek:42000') > factory.avp.calls.indexOf('play')).assertTrue();
      expect(controller.current().positionMs).assertEqual(42000);
      await controller.release();
    });
    it('drag_while_paused_before_the_first_frame_merges_into_the_deferred_target', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeMedia(factory.order), 'surface', intent);
      await controller.pause();
      // 首帧前拖动：并入延迟恢复目标，不单独发 seek。
      await controller.seek(60000);
      expect(factory.avp.calls.includes('seek:60000')).assertFalse();
      factory.avp.frame(); await microtasks(); await microtasks();
      expect(factory.avp.calls.includes('seek:60000')).assertTrue();
      expect(factory.avp.calls.includes('seek:42000')).assertFalse();
      expect(controller.current().positionMs).assertEqual(60000);
      await controller.release();
    });
    it('remote_direct_out_resume_seeks_in_prepared_state_and_lands_once', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeDirectRemoteMedia(factory.order), 'surface', intent);
      // 直连远程流（Range 可 seek）不转 mpv；续播 seek 提前到 open 刚返回的
      // prepared 态发出（起播后前读塞满缓存再 seek 会楔死 histreamer），先于 play。
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(factory.mpv.calls.length).assertEqual(0);
      expect(factory.avp.calls.includes('seek:42000')).assertTrue();
      expect(factory.avp.calls.indexOf('seek:42000') < factory.avp.calls.indexOf('play')).assertTrue();
      // 首帧落地后不原地补 seek（prepared 态已 seek 且窗口内无拖动）。
      factory.avp.frame(); await microtasks(); await microtasks();
      expect(factory.avp.calls.filter((call: string): boolean => call === 'seek:42000').length)
        .assertEqual(1);
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(controller.current().engine).assertEqual('avplayer');
      expect(controller.current().positionMs).assertEqual(42000);
      await controller.release();
    });
    it('remote_direct_out_user_seek_converts_to_mpv_at_the_target', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeDirectRemoteMedia(factory.order), 'surface', new PlaybackIntent());
      expect(factory.created.join(',')).assertEqual('avplayer');
      factory.avp.frame(); await microtasks();
      // 首帧后的拖动不再赌流内 seek：起播前读已塞满 histreamer 缓存，出缓存的
      // seek 假 seekDone 真冻结（2026-11-20 Pura X 拖到 7:42 冻 46s 实测），按
      // 目标直接转 mpv 就地重开。
      await controller.seek(70000);
      expect(factory.created.join(',')).assertEqual('avplayer,mpv');
      expect(factory.avp.calls.includes('seek:70000')).assertFalse();
      expect(factory.avp.calls.includes('release')).assertTrue();
      expect(factory.mpv.calls.includes('open:surface')).assertTrue();
      expect(factory.mpv.calls.includes('seek:70000')).assertTrue();
      expect(controller.current().engine).assertEqual('mpv');
      expect(controller.current().positionMs).assertEqual(70000);
      // 转换后的再拖动走 mpv 原生 seek，不再换引擎。
      await controller.seek(30000);
      expect(factory.created.join(',')).assertEqual('avplayer,mpv');
      expect(factory.mpv.calls.includes('seek:30000')).assertTrue();
      expect(controller.current().positionMs).assertEqual(30000);
      await controller.release();
    });
    it('remote_direct_drag_before_the_first_frame_converts_to_mpv_immediately', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeDirectRemoteMedia(factory.order), 'surface', new PlaybackIntent());
      // 首帧前拖动：同样直接转 mpv——并入延迟恢复会在满缓存上 post-first-frame
      // 补 seek，正是死锁路径，绝不走。
      await controller.seek(60000);
      expect(factory.created.join(',')).assertEqual('avplayer,mpv');
      expect(factory.avp.calls.includes('seek:60000')).assertFalse();
      expect(factory.mpv.calls.includes('seek:60000')).assertTrue();
      expect(controller.current().engine).assertEqual('mpv');
      expect(controller.current().positionMs).assertEqual(60000);
      await controller.release();
    });
    it('frozen_avp_with_mpv_unavailable_reopens_the_session_on_avp', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      // x86_64 模拟器：libmpv 是 stub，mpv open 必以 unavailable 失败（init -3）。
      factory.mpv.failure = new EngineFailure('unavailable', -3, 'MPV 初始化失败');
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      const reopened: number[] = [];
      controller.onSeekOutsideWindow = (positionMs: number): void => { reopened.push(positionMs); };
      await controller.open(new FakeDirectRemoteMedia(factory.order), 'surface', intent);
      factory.avp.frame(); await microtasks();
      factory.avp.time(45000);
      // 冻结救援撞上结构性不可用的 mpv：绝不终态报错废掉会话——按冻结位置回退
      // 会话重开，宿主 renegotiate 后 avp 继续播（暂停后点播放卡死的模拟器实测）。
      factory.avp.frozen(45000);
      await microtasks(); await microtasks();
      expect(reopened.join(',')).assertEqual('45000');
      expect(factory.created.join(',')).assertEqual('avplayer,mpv');
      expect(controller.current().failure).assertNull();
      await controller.release();
    });
    it('remote_direct_drag_with_mpv_unavailable_reopens_at_the_target_on_avp', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      factory.mpv.failure = new EngineFailure('unavailable', -3, 'MPV 初始化失败');
      const reopened: number[] = [];
      controller.onSeekOutsideWindow = (positionMs: number): void => { reopened.push(positionMs); };
      await controller.open(new FakeDirectRemoteMedia(factory.order), 'surface', new PlaybackIntent());
      factory.avp.frame(); await microtasks();
      // 拖动转换撞上 stub：同路回退会话重开，重开位置就是拖动目标。
      await controller.seek(70000);
      await microtasks(); await microtasks();
      expect(reopened.join(',')).assertEqual('70000');
      expect(factory.mpv.calls.includes('open:surface')).assertTrue();
      expect(controller.current().failure).assertNull();
      await controller.release();
    });
    it('second_freeze_with_mpv_unavailable_skips_the_mpv_attempt', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      factory.mpv.failure = new EngineFailure('unavailable', -3, 'MPV 初始化失败');
      const reopened: number[] = [];
      controller.onSeekOutsideWindow = (positionMs: number): void => { reopened.push(positionMs); };
      const media = new FakeDirectRemoteMedia(factory.order);
      await controller.open(media, 'surface', new PlaybackIntent());
      factory.avp.frame(); await microtasks();
      factory.avp.frozen(10000);
      await microtasks(); await microtasks();
      expect(reopened.join(',')).assertEqual('10000');
      // 宿主按冻结位置重开会话（同引擎 avp 重新起播）：mpv 已判不可用，再次冻结
      // 直接走会话重开，不再浪费一次 mpv 尝试。
      await controller.open(media, 'surface', new PlaybackIntent());
      factory.avp.frame(); await microtasks();
      factory.avp.frozen(20000);
      await microtasks(); await microtasks();
      expect(reopened.join(',')).assertEqual('10000,20000');
      expect(factory.created.filter((id: string): boolean => id === 'mpv').length).assertEqual(1);
      await controller.release();
    });
    it('mpv_unavailable_fallback_happens_once_then_avp_failures_are_terminal', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      // avp 与 mpv 都起不来（decode + stub 不可用）：首次 avp 自动回退撞上 stub 转
      // 一次会话重开；mpv 已判不可用后 avp 再失败直接终态，绝不无限 renegotiate。
      factory.avp.failure = new EngineFailure('decode', 0, 'avp 打不开');
      factory.mpv.failure = new EngineFailure('unavailable', -3, 'MPV 初始化失败');
      const reopened: number[] = [];
      controller.onSeekOutsideWindow = (positionMs: number): void => { reopened.push(positionMs); };
      const failures: string[] = [];
      controller.onFailure = (failure: EngineFailure): void => { failures.push(failure.kind); };
      await controller.open(new FakeDirectRemoteMedia(factory.order), 'surface', new PlaybackIntent());
      expect(reopened.length).assertEqual(1);
      expect(failures.join(',')).assertEqual('');
      await controller.open(new FakeDirectRemoteMedia(factory.order), 'surface', new PlaybackIntent());
      expect(reopened.length).assertEqual(1);
      expect(failures.join(',')).assertEqual('decode');
      expect(controller.current().phase).assertEqual('failed');
      await controller.release();
    });
    it('progress_reporting_resumes_after_landing_while_track_selection_is_still_pending', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const gate = new Gate();
      factory.avp.tracksGate = gate.promise;
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      intent.subtitle = { language: 'jpn', title: '', ordinal: 0 };
      await controller.open(new FakeMedia(factory.order), 'surface', intent);
      factory.avp.frame(); await microtasks(); await microtasks();
      expect(factory.avp.calls.includes('seek:42000')).assertTrue();
      // 落点已确认、选轨仍在途（track 描述抽取可达 35s）：时间照走，不再冻结上报。
      factory.avp.time(45000);
      expect(controller.current().positionMs).assertEqual(45000);
      gate.release(); await microtasks();
      await controller.release();
    });
    it('release_unblocks_a_deferred_resume_still_waiting_for_the_first_frame', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeMedia(factory.order), 'surface', intent);
      // 首帧没到就退出：等待被 abort（不得挂起、不得未处理拒绝），重开照常。
      await controller.release();
      expect(controller.current().phase).assertEqual('idle');
      expect(factory.avp.calls.includes('release')).assertTrue();
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      expect(controller.current().phase).assertEqual('playing');
      expect(factory.avp.calls.filter((call: string): boolean => call.startsWith('open:')).length)
        .assertEqual(2);
      await controller.release();
    });
    it('same_language_audio_tracks_keep_the_chosen_ordinal_after_fallback', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      factory.avp.failure = new EngineFailure('unsupported', 5400106, 'fixture');
      factory.mpv.fixtureTracks = [
        { id: 17, kind: 'audio', language: 'eng', title: '', selected: false },
        { id: 18, kind: 'audio', language: 'eng', title: '', selected: false }
      ];
      const intent = new PlaybackIntent(); intent.audio = { language: 'eng', title: '', ordinal: 1 };
      await controller.open(new FakeMedia(factory.order), 'surface', intent);
      expect(factory.mpv.calls.includes('audio:18')).assertTrue();
      await controller.release();
    });
    it('incomplete_native_audio_list_falls_back_instead_of_playing_the_wrong_track', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      factory.avp.fixtureTracks = [{ id: 1, kind: 'audio', language: 'eng', title: '', selected: true }];
      factory.mpv.fixtureTracks = [
        { id: 1, kind: 'audio', language: 'eng', title: '', selected: false },
        { id: 2, kind: 'audio', language: 'eng', title: '', selected: false }
      ];
      const intent = new PlaybackIntent(); intent.audio = { language: 'eng', title: '', ordinal: 1, sourceCount: 2, explicit: true };
      await controller.open(new FakeMedia(factory.order), 'surface', intent);
      factory.avp.frame(); await microtasks(); await microtasks();
      expect(factory.created.join(',')).assertEqual('avplayer,mpv');
      expect(factory.mpv.calls.includes('audio:2')).assertTrue();
      await controller.release();
    });
    it('inherited_audio_preference_skips_instead_of_falling_back', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      // 观看状态继承的偏好（无 explicit）：内核少报一条音轨也不整引擎回退——
      // 跳过选轨继续播（内核默认轨），不把用户锁进 mpv。
      factory.avp.fixtureTracks = [{ id: 1, kind: 'audio', language: 'eng', title: '', selected: true }];
      factory.mpv.fixtureTracks = [
        { id: 1, kind: 'audio', language: 'eng', title: '', selected: false },
        { id: 2, kind: 'audio', language: 'eng', title: '', selected: false }
      ];
      const intent = new PlaybackIntent(); intent.audio = { language: 'eng', title: '', ordinal: 1, sourceCount: 2 };
      await controller.open(new FakeMedia(factory.order), 'surface', intent);
      factory.avp.frame(); await microtasks(); await microtasks();
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(factory.avp.calls.filter((call: string): boolean => call.startsWith('audio:')).length)
        .assertEqual(0);
      expect(controller.current().phase).assertEqual('playing');
      await controller.release();
    });
    it('track_preferences_are_mapped_to_each_engines_ids', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.audio = { language: 'jpn', title: '', ordinal: 0 };
      factory.avp.failure = new EngineFailure('unsupported', 1, 'fixture');
      await controller.open(new FakeMedia(factory.order), 'surface', intent);
      expect(factory.mpv.calls.includes('audio:17')).assertTrue(); await controller.release();
    });
    it('replay_seeks_to_the_beginning_before_playing', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      factory.avp.frame(); await microtasks();
      factory.avp.time(100000); factory.avp.state('ended');
      await controller.play();
      expect(factory.avp.calls.slice(-2).join(',')).assertEqual('seek:0,play');
      await controller.release();
    });
    it('on_demand_segment_seek_can_take_more_than_five_seconds', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      factory.avp.frame(); await microtasks();
      factory.avp.seekGate = new Promise<void>((resolve): void => { setTimeout(resolve, 6000); });
      await controller.seek(30000);
      expect(controller.current().phase === 'failed').assertFalse();
      expect(controller.current().positionMs).assertEqual(30000);
      await controller.release();
    });
    it('duck_restores_stream_gain_without_changing_system_volume', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      factory.avp.interrupt('duck'); await microtasks(); factory.avp.interrupt('unduck'); await microtasks();
      expect(factory.avp.calls.includes('gain:0.2')).assertTrue();
      expect(factory.avp.calls[factory.avp.calls.length - 1]).assertEqual('gain:1'); await controller.release();
    });
    it('live_subtitle_attach_swaps_the_sidecar_without_reopening_mpv', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', intent, 'mpv');
      const opens = factory.mpv.calls.filter((call: string): boolean => call.startsWith('open:')).length;
      const source: EngineSource = { url: '', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1,
        subtitlePath: '/cache/playback-sub-1.srt', subtitleFormat: 'srt', subtitleOffsetMs: 0 };
      await controller.attachSubtitle(source);
      expect(factory.mpv.calls.includes('attachSub:/cache/playback-sub-1.srt')).assertTrue();
      expect(factory.mpv.calls.filter((call: string): boolean => call.startsWith('open:')).length).assertEqual(opens);
      expect(factory.order.length).assertEqual(0);
      expect(controller.desired().subtitle?.ordinal).assertEqual(-1);
      expect(controller.current().engine).assertEqual('mpv');
      await controller.release();
    });
    it('live_subtitle_attach_failure_keeps_the_engine_running', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', new PlaybackIntent(), 'mpv');
      factory.mpv.attachFailure = new EngineFailure('source', 0, 'sub-add fixture');
      let thrown = false;
      try { await controller.attachSubtitle({ url: '', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1 }); }
      catch (error) { thrown = true; }
      expect(thrown).assertTrue();
      expect(controller.current().phase).assertEqual('playing');
      expect(controller.current().engine).assertEqual('mpv');
      expect(factory.order.length).assertEqual(0);
      expect(controller.desired().subtitle === null).assertTrue();
      await controller.release();
    });
    it('live_subtitle_attach_without_a_live_engine_throws', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      let thrown = false;
      try { await controller.attachSubtitle({ url: '', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1 }); }
      catch (error) { thrown = true; }
      expect(thrown).assertTrue();
    });
    it('frozen_video_reopens_mpv_at_the_audio_clock_position', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', intent, 'mpv');
      factory.mpv.time(45000);
      factory.mpv.frozen(45000);
      await microtasks(); await microtasks();
      expect(factory.created.join(',')).assertEqual('mpv,mpv');
      expect(factory.order.join(',')).assertEqual('mpv:release,lease:1:close');
      expect(factory.mpv.calls.includes('seek:45000')).assertTrue();
      expect(controller.current().phase).assertEqual('playing');
      await controller.release();
    });
    it('frozen_avp_direct_remote_switches_to_mpv', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeDirectRemoteMedia(factory.order), 'surface', intent);
      factory.avp.frame(); await microtasks();
      factory.avp.time(45000);
      // AVP 远程直连源（非 HLS、无 fd）冻结也直转 mpv：实测冻结根因是服务端中
      // 继的上游断流，同引擎重开只会把全新实例再撞死在同一个断流窗口里（三次
      // 重开全部只播 59~87ms）；mpv 缓冲有耐心、熬到上游恢复就能接着播。
      factory.avp.frozen(45000);
      await microtasks(); await microtasks();
      expect(factory.created.join(',')).assertEqual('avplayer,mpv');
      expect(factory.mpv.calls.includes('seek:45000')).assertTrue();
      expect(controller.current().phase).assertEqual('playing');
      await controller.release();
    });
    it('manual_avplayer_frozen_fails_with_hint_without_switching_engines', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeDirectRemoteMedia(factory.order), 'surface', intent, 'avplayer');
      factory.avp.frame(); await microtasks();
      factory.avp.time(45000);
      factory.avp.frozen(45000);
      await microtasks(); await microtasks();
      // 手动 avplayer 冻结：不切换引擎，终态报错；引导文案由 recover() 拼一次，
      // 不再出现 recoverFrozen 预拼 + recover 追加的双括号。
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(factory.mpv.calls.length).assertEqual(0);
      expect(controller.current().phase).assertEqual('failed');
      expect(controller.current().failure?.message).assertEqual(
        '视频画面卡死（当前使用AVPlayer内核，可前往设置切换至MPV内核重试）');
      await controller.release();
    });
    it('manual_avplayer_failure_reports_the_switch_hint_once', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      factory.avp.failure = new EngineFailure('decode', 0, 'avp 打不开');
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent(), 'avplayer');
      expect(factory.created.join(',')).assertEqual('avplayer');
      expect(controller.current().phase).assertEqual('failed');
      expect(controller.current().failure?.message).assertEqual(
        'avp 打不开（当前使用AVPlayer内核，可前往设置切换至MPV内核重试）');
      await controller.release();
    });
    it('frozen_recovery_is_capped_and_fails_as_decode', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', new PlaybackIntent(), 'mpv');
      for (let round = 1; round <= 4; round++) {
        factory.mpv.time(40000 + round * 1000);
        factory.mpv.frozen(40000 + round * 1000);
        await microtasks(); await microtasks();
      }
      expect(factory.created.length).assertEqual(4);
      expect(controller.current().phase).assertEqual('failed');
      expect(controller.current().failure?.kind).assertEqual('decode');
      await controller.release();
    });
    it('frozen_during_engine_switching_is_ignored', 0, async () => {
      const factory = new FakeFactory(); const gate = new Gate(); factory.mpv.gate = gate.promise;
      const controller = new PlaybackController(factory);
      const opening = controller.open(new FakeRemoteMedia(factory.order), 'surface', new PlaybackIntent(), 'mpv');
      await microtasks();
      factory.mpv.frozen(0);
      gate.release(); await opening;
      expect(factory.created.join(',')).assertEqual('mpv');
      expect(controller.current().phase).assertEqual('playing');
      await controller.release();
    });
    it('frozen_reopen_prefers_the_watchdog_position_when_time_events_were_dropped', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', intent, 'mpv');
      // 404 风暴把 time 事件整段丢弃：intent 停在旧位置，看门狗实测的冻结位置更靠前，
      // 重开必须以实测为准——位置回退等于重放已看过的片段、让服务端重新产段。
      factory.mpv.frozen(58000);
      await microtasks(); await microtasks();
      expect(factory.created.join(',')).assertEqual('mpv,mpv');
      expect(factory.mpv.calls.includes('seek:58000')).assertTrue();
      expect(controller.current().positionMs).assertEqual(58000);
      await controller.release();
    });
    it('frozen_reopen_reattaches_the_live_sidecar_subtitle', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      const intent = new PlaybackIntent(); intent.positionMs = 42000;
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', intent, 'mpv');
      const source: EngineSource = { url: '', fd: -1, length: 0, subtitleUrl: '',
        subtitleFd: -1, subtitlePath: '/cache/playback-sub-1.srt', subtitleFormat: 'srt', subtitleOffsetMs: 0 };
      await controller.attachSubtitle(source);
      factory.mpv.calls.length = 0;
      // 冻结重开绕过 open()，host 不会重走挂载流程：重开后的 mpv 必须按控制器
      // 记录补挂同一旁挂，位置恢复照常进行。
      factory.mpv.frozen(45000);
      await microtasks(); await microtasks();
      expect(factory.mpv.calls.includes('seek:45000')).assertTrue();
      expect(factory.mpv.calls.includes('attachSub:/cache/playback-sub-1.srt')).assertTrue();
      expect(controller.current().phase).assertEqual('playing');
      await controller.release();
    });
    it('frozen_recovery_cap_accumulates_per_session_not_per_open', 0, async () => {
      // 无 key（旧调用方）：每次 open 清零，换引擎/换档后重新计数，两次冻结后
      // 重开仍能继续恢复。
      const plainFactory = new FakeFactory(); const plainController = new PlaybackController(plainFactory);
      await plainController.open(new FakeRemoteMedia(plainFactory.order), 'surface', new PlaybackIntent(), 'mpv');
      plainFactory.mpv.frozen(10000); await microtasks(); await microtasks();
      plainFactory.mpv.frozen(20000); await microtasks(); await microtasks();
      await plainController.open(new FakeRemoteMedia(plainFactory.order), 'surface', new PlaybackIntent(), 'mpv');
      plainFactory.mpv.frozen(30000); await microtasks(); await microtasks();
      expect(plainController.current().phase).assertEqual('playing');
      await plainController.release();
      // 有 key（宿主标注会话）：同 key 的 open 不清零，累计到上限转 decode 失败。
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeSessionMedia(factory.order), 'surface', new PlaybackIntent(), 'mpv');
      factory.mpv.frozen(10000); await microtasks(); await microtasks();
      factory.mpv.frozen(20000); await microtasks(); await microtasks();
      await controller.open(new FakeSessionMedia(factory.order), 'surface', new PlaybackIntent(), 'mpv');
      factory.mpv.frozen(30000); await microtasks(); await microtasks();
      expect(controller.current().phase).assertEqual('playing');
      factory.mpv.frozen(40000); await microtasks(); await microtasks();
      expect(controller.current().phase).assertEqual('failed');
      expect(controller.current().failure?.kind).assertEqual('decode');
      await controller.release();
    });
    it('bare_detach_survives_a_frozen_reopen_without_resurrecting_subtitles', 0, async () => {
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      // 内封字幕轨在轨表末尾：restoreTracks 的 ordinal=-1 会选中它——正是裸播
      // 重开绝不能踩中的复活路径。
      factory.mpv.fixtureTracks = [{ id: 31, kind: 'subtitle', language: 'chi', title: '', selected: false }];
      await controller.open(new FakeRemoteMedia(factory.order), 'surface', new PlaybackIntent(), 'mpv');
      // 未缓存 PGS 裸播：空源卸载旧旁挂（宿主「先卸后补」路径）。
      await controller.attachSubtitle({ url: '', fd: -1, length: 0, subtitleUrl: '', subtitleFd: -1 });
      expect(controller.desired().subtitlesOff).assertTrue();
      factory.mpv.calls.length = 0;
      factory.mpv.frozen(45000);
      await microtasks(); await microtasks();
      // 冻结重开重放空源卸载并走 sid=no：内封轨 31 绝不被选中复活。
      expect(factory.mpv.calls.includes('attachSub:')).assertTrue();
      expect(factory.mpv.calls.includes('subtitle:-1')).assertTrue();
      expect(factory.mpv.calls.includes('subtitle:31')).assertFalse();
      expect(controller.current().phase).assertEqual('playing');
      await controller.release();
    });
    it('avp_deselects_the_kernel_subtitle_track_because_the_host_draws_text', 0, async () => {
      // histreamer 会自动选中直连源内封文本轨自渲染，宿主旁挂 cue 再自绘一层就
      // 是双字幕——avp 的 restore 无论字幕开关都必须反选内核轨。
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      factory.avp.fixtureTracks = [
        { id: 1, kind: 'audio', language: 'chi', title: '', selected: true },
        { id: 2, kind: 'subtitle', language: 'chi', title: '', selected: true }
      ];
      await controller.open(new FakeMedia(factory.order), 'surface', new PlaybackIntent());
      factory.avp.frame(); await microtasks(); await microtasks();
      expect(factory.avp.calls.includes('subtitle:-1')).assertTrue();
      expect(factory.mpv.calls.length).assertEqual(0);
      expect(controller.current().phase).assertEqual('playing');
      await controller.release();
    });
    it('frozen_recovery_budget_survives_release_and_reopen_of_the_same_session', 0, async () => {
      // 跨档切换走 release→同 key 重进：预算随会话存活，不因 release 清零
      // （P2-1）——重进后第三次冻结仍能恢复，第四次才转 decode 失败。
      const factory = new FakeFactory(); const controller = new PlaybackController(factory);
      await controller.open(new FakeSessionMedia(factory.order), 'surface', new PlaybackIntent(), 'mpv');
      factory.mpv.frozen(10000); await microtasks(); await microtasks();
      factory.mpv.frozen(20000); await microtasks(); await microtasks();
      await controller.release();
      await controller.open(new FakeSessionMedia(factory.order), 'surface', new PlaybackIntent(), 'mpv');
      factory.mpv.frozen(30000); await microtasks(); await microtasks();
      expect(controller.current().phase).assertEqual('playing');
      factory.mpv.frozen(40000); await microtasks(); await microtasks();
      expect(controller.current().phase).assertEqual('failed');
      expect(controller.current().failure?.kind).assertEqual('decode');
      await controller.release();
    });
  });
}
