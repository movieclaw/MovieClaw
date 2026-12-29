import { MovieClawApi } from '../api/Endpoints';
import { ClientCapabilityIn, PlaybackSessionRequest, PlaybackSessionView, PlaybackDecisionView, PlaybackDecideRequest,
  VideoSupportIn, AudioSupportIn } from '../api/Models';
import { HdrCapabilityProbe } from '@movieclaw/player-engine';

/** Existing-server adapter. Each candidate is evaluated independently, never unioned. */
export class MovieClawPlaybackGateway {
  static capability(engine: string, pgsOverlay: boolean = false, isMobile: boolean = true): ClientCapabilityIn {
    const video: VideoSupportIn[] = [];
    const audio: AudioSupportIn[] = [];
    const videos = engine === 'mpv'
      ? ['h264', 'hevc', 'av1', 'vp8', 'vp9', 'mpeg2video', 'mpeg4', 'vc1']
      : ['h264', 'hevc', 'av1'];
    const audios = engine === 'mpv'
      ? ['aac', 'mp3', 'ac3', 'eac3', 'eac3_joc', 'av3a', 'dts', 'flac', 'opus', 'vorbis', 'alac', 'truehd', 'mp2',
        'pcm_s16le', 'pcm_s24le', 'pcm_bluray', 'pcm_dvd']
      : (isMobile ? ['aac', 'mp3', 'av3a'] : ['aac', 'mp3', 'ac3', 'eac3', 'eac3_joc', 'av3a']);
    const maxChannels: number | undefined = isMobile && engine !== 'mpv' ? 2 : 8;
    for (const codec of videos) { video.push({ codec: codec, max_height: 2160 }); }
    for (const codec of audios) { audio.push({ codec: codec, max_channels: maxChannels }); }
    const cap: ClientCapabilityIn = { video: video, audio: audio, containers: engine === 'mpv'
      ? ['mp4', 'mkv', 'ts', 'avi', 'mov', 'webm', 'flv'] : ['mp4', 'mkv', 'ts'],
      local_tracks: true, hdr_passthrough: HdrCapabilityProbe.hdrPassthrough,
      mse: 'full', native_hls: true, is_mobile: isMobile, universal: false,
      // B 方案：未烧录 PGS 由本端渲染——tier-0 直连走 mpv 原生内封 sid，其余档
      // 下载 .sup 旁挂后按次强制 mpv 渲染（对齐 0.49 网页/Android 的本地渲染
      // 路线）。申报是 app 级能力，与本次协商的投递引擎无关。
      pgs_overlay: pgsOverlay };
    // 杜比视界 P5：mpv 引擎走 OHCodec 硬解 + 包内 RPU 解析（AV_FRAME_DATA_
    // DOVI_METADATA），vo=gpu-next 交 libplacebo 做 DOVI reshape（IPT-PQc2→RGB）
    // 与 HDR→SDR 色调映射，直放原文件颜色正确。AVPlayer 没有杜比视界解码器，
    // 不申报（申报会被服务端直通出偏色）。
    if (engine === 'mpv') {
      cap.dolby_vision_profiles = [5];
    }
    // hevc_transcode 不申报：申报的契约是「HEVC 放不了就剥掉它重试同一硬件
    // 档、不把档记成失败」（#1008），客户端还没实现这层回退，先不领。
    return cap;
  }
  private api: MovieClawApi;
  private slug: string;
  private capabilityOf: (engine: string, pgsOverlay: boolean) => ClientCapabilityIn;
  constructor(api: MovieClawApi,
    slug: string,
    capabilityOf?: (engine: string, pgsOverlay: boolean) => ClientCapabilityIn) {
    this.api = api;
    this.slug = slug;
    this.capabilityOf = capabilityOf ?? ((engine: string, pgsOverlay: boolean): ClientCapabilityIn =>
      MovieClawPlaybackGateway.capability(engine, pgsOverlay));
  }
  private decide(body: PlaybackSessionRequest): Promise<PlaybackDecisionView> {
    const request: PlaybackDecideRequest = { file_id: body.file_id, media_item_id: body.media_item_id,
      season_number: body.season_number, episode_number: body.episode_number, capability: body.capability,
      failed_tiers: body.failed_tiers, audio_track: body.audio_track, subtitle_track: body.subtitle_track,
      max_height: body.max_height };
    return this.slug.length > 0 ? this.api.sharePlaybackDecide(this.slug, request) : this.api.playbackDecide(request);
  }
  async open(body: PlaybackSessionRequest, preference: string, pgsOverlay: boolean = false): Promise<PlaybackSessionView> {
    body.capability = this.capabilityOf(preference === 'mpv' ? 'mpv' : 'avplayer', pgsOverlay);
    if (preference === 'auto' && !(body.failed_tiers ?? []).includes(0)) {
      // Ask for a playable original before preparing any server conversion.
      // The local controller still tries AVPlayer first, regardless of this delivery capability.
      body.capability = this.capabilityOf('mpv', pgsOverlay);
      // Do not let a remembered embedded PGS force the preflight into a
      // transcode before the direct tier is known; the real request below
      // gets the native-PGS capability once tier 0 is established.
      const rememberedTrack: string | null = body.subtitle_track ?? null;
      const probeStripped: boolean = rememberedTrack !== null && rememberedTrack.startsWith('embedded:');
      if (probeStripped) { body.subtitle_track = null; }
      const original = await this.decide(body);
      if (probeStripped) { body.subtitle_track = rememberedTrack; }
      if (original.outcome === 'plan' && original.tier === 0) {
        // The preflight established a tier-0 direct file, so mpv may claim
        // native embedded PGS for the real session.
        body.capability = this.capabilityOf('mpv', true);
        if (original.file_id !== undefined && original.file_id !== null) { body.file_id = original.file_id; }
      } else {
        body.capability = this.capabilityOf('avplayer', pgsOverlay);
      }
    }
    return this.slug.length > 0 ? this.api.sharePlaybackSessionStart(this.slug, body) : this.api.playbackSessionStart(body);
  }
  async stop(view: PlaybackSessionView): Promise<void> {
    const id = view.session_id ?? '';
    if (id.length === 0) { return; }
    if (this.slug.length > 0) { await this.api.sharePlaybackSessionStop(id, this.slug); }
    else { await this.api.playbackSessionStop(id); }
  }
}
