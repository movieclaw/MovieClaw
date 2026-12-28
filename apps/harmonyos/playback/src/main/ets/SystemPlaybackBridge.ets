import { avSession } from '@kit.AVSessionKit';
import { backgroundTaskManager } from '@kit.BackgroundTasksKit';
import { common, wantAgent } from '@kit.AbilityKit';
import { image } from '@kit.ImageKit';

/** 投播源：远端投播设备拉流的地址与媒体元信息（由宿主按当前播放会话给出） */
export interface CastSource {
  assetId: string;
  title: string;
  subtitle: string;
  /** 完整取流 URL（服务端 stream_url 自带 token，投播设备可直接拉） */
  mediaUri: string;
  durationMs: number;
  positionMs: number;
  posterUrl: string;
}

/** 投播状态回调（PlaybackGuard → 宿主）：连接、远端播控状态、播完与断开 */
export interface CastListener {
  /** 已连上远端设备；hasSource=false 表示当前内容没有可投播的源（如本机副本） */
  onCastConnected: (deviceName: string, hasSource: boolean) => void;
  onCastPlayback: (playing: boolean, positionMs: number, durationMs: number) => void;
  onCastEnded: () => void;
  onCastNext: () => void;
  onCastPrevious: () => void;
  onCastDisconnected: (positionMs: number) => void;
  onCastError: (message: string) => void;
}

/** Serialized system lifecycle prevents a late start from resurrecting a stopped session. */
export class PlaybackGuard {
  private session: avSession.AVSession | null = null;
  private background: boolean = false;
  private wanted: boolean = false;
  private disposed: boolean = false;
  private tail: Promise<void> = Promise.resolve();
  private lastBucket: number = -1;
  private lastPlaying: boolean = false;
  private context: common.UIAbilityContext;
  private onPlay: () => void;
  private onPause: () => void;
  private onSeek: (positionMs: number) => void;
  private onPlayPrevious: (() => void) | null = null;
  private onPlayNext: (() => void) | null = null;
  private mediaImage: image.PixelMap | string | null = null;
  private subtitleText: string = '';
  // —— 投播（AVCastPicker 选设备后系统经 AVSession 连到远端设备）——
  private casting: boolean = false;
  private castDeviceName: string = '';
  private castController: avSession.AVCastController | null = null;
  private castSourceProvider: (() => CastSource | null) | null = null;
  private castListener: CastListener | null = null;
  private castPositionMs: number = 0;
  private castDurationMs: number = 0;
  private castPlaying: boolean = false;
  /** 投播代次：断开/重连后旧异步回调一律作废 */
  private castEpoch: number = 0;
  private outputHandler: ((state: avSession.ConnectionState, device: avSession.OutputDeviceInfo) => void) | null = null;
  private castStateHandler: ((state: avSession.AVPlaybackState) => void) | null = null;
  constructor(context: common.UIAbilityContext,
    onPlay: () => void,
    onPause: () => void,
    onSeek: (positionMs: number) => void) {
    this.context = context;
    this.onPlay = onPlay;
    this.onPause = onPause;
    this.onSeek = onSeek;
  }

  /** 注册系统播控中心 / 锁屏 / 手表 / 车机的上一集、下一集指令（start 前调用） */
  setEpisodeCommands(onPlayPrevious: () => void, onPlayNext: () => void): void {
    this.onPlayPrevious = onPlayPrevious;
    this.onPlayNext = onPlayNext;
  }

  /** 注册投播源提供者与投播状态回调（start 前调用） */
  setCastBridge(provider: () => CastSource | null, listener: CastListener): void {
    this.castSourceProvider = provider;
    this.castListener = listener;
  }

  /** 更新锁屏与超级终端播控卡片的海报与副标题（剧集季集号） */
  setArtwork(artwork: image.PixelMap | string | null, subtitle: string = ''): void {
    this.mediaImage = artwork;
    this.subtitleText = subtitle;
    this.lastBucket = -1;
  }

  private enqueue(action: () => Promise<void>): Promise<void> {
    const next = this.tail.then(action);
    this.tail = next.catch((): void => {});
    return next;
  }

  /** 支持发现 Cast+ 与 DLNA 两类投播设备（不设时系统只按默认 Cast+ 过滤） */
  private metadata(title: string, durationMs: number = -1): avSession.AVMetadata {
    const meta: avSession.AVMetadata = {
      assetId: 'movieclaw', title: title,
      filter: avSession.ProtocolType.TYPE_CAST_PLUS_STREAM | avSession.ProtocolType.TYPE_DLNA
    };
    if (durationMs >= 0) { meta.duration = durationMs; }
    if (this.subtitleText.length > 0) { meta.subtitle = this.subtitleText; }
    if (this.mediaImage !== null) { meta.mediaImage = this.mediaImage; }
    return meta;
  }

  start(title: string): Promise<void> {
    this.wanted = true;
    return this.enqueue(async (): Promise<void> => {
      if (this.disposed) { return; }
      if (this.session === null) {
        const session = await avSession.createAVSession(this.context, 'movieclaw-player', 'video');
        this.session = session;
        session.on('play', this.onPlay);
        session.on('pause', this.onPause);
        session.on('stop', this.onPause);
        session.on('seek', this.onSeek);
        if (this.onPlayPrevious !== null) {
          session.on('playPrevious', this.onPlayPrevious);
        }
        if (this.onPlayNext !== null) {
          session.on('playNext', this.onPlayNext);
        }
        this.outputHandler = (state: avSession.ConnectionState, device: avSession.OutputDeviceInfo): void => {
          this.handleOutputDeviceChange(state, device);
        };
        session.on('outputDeviceChange', this.outputHandler);
        await session.setAVMetadata(this.metadata(title));
        await session.activate();
        // 声明本会话支持资源投播（url-cast）：不设时投播面板发现不到任何可投播设备
        const extras: Record<string, Object> = { 'requireAbilityList': ['url-cast'] };
        try { await session.setExtras(extras); } catch (error) { /* 老系统无此能力时不阻塞本地播放 */ }
      }
      if (!this.background && !this.disposed && this.wanted) {
        const agent = await wantAgent.getWantAgent({
          wants: [{ bundleName: this.context.abilityInfo.bundleName, abilityName: this.context.abilityInfo.name }],
          actionType: wantAgent.OperationType.START_ABILITY, requestCode: 0,
          wantAgentFlags: [wantAgent.WantAgentFlags.UPDATE_PRESENT_FLAG]
        });
        if (this.disposed || !this.wanted) { return; }
        await backgroundTaskManager.startBackgroundRunning(this.context,
          backgroundTaskManager.BackgroundMode.AUDIO_PLAYBACK, agent);
        this.background = true;
      }
    });
  }
  pause(): Promise<void> {
    this.wanted = false;
    return this.enqueue(async (): Promise<void> => this.releaseBackground());
  }
  updatePlayback(title: string, durationMs: number, positionMs: number, playing: boolean, rate: number): void {
    // 投播中本机播放器只是停着，进度与状态以远端播控回调为准，别拿本机快照覆盖
    if (this.casting) { return; }
    const bucket = Math.floor(positionMs / 1000);
    if (bucket === this.lastBucket && playing === this.lastPlaying) { return; }
    this.lastBucket = bucket; this.lastPlaying = playing;
    this.enqueue(async (): Promise<void> => {
      const session = this.session;
      if (session === null || this.disposed) { return; }
      await session.setAVMetadata(this.metadata(title, durationMs));
      await session.setAVPlaybackState({
        state: playing ? avSession.PlaybackState.PLAYBACK_STATE_PLAY : avSession.PlaybackState.PLAYBACK_STATE_PAUSE,
        speed: rate, position: { elapsedTime: positionMs, updateTime: Date.now() }
      });
    }).catch((): void => {});
  }
  stop(): Promise<void> {
    this.disposed = true; this.wanted = false;
    return this.enqueue(async (): Promise<void> => {
      try {
        if (this.casting) {
          this.endCast();
          const active = this.session;
          if (active !== null) {
            try { await active.stopCasting(); } catch (error) { /* 系统已断开时忽略 */ }
          }
        }
        await this.releaseBackground();
      } finally {
        const session = this.session; this.session = null;
        if (session !== null) {
          const handler = this.outputHandler;
          this.outputHandler = null;
          if (handler !== null) {
            try { session.off('outputDeviceChange', handler); } catch (error) { /* ignore */ }
          }
          try { await session.deactivate(); } finally { await session.destroy(); }
        }
      }
    });
  }
  private async releaseBackground(): Promise<void> {
    // 投播中本地虽停播，长时任务仍要保活（应用进后台/锁屏时投播不被冻结）
    if (!this.background || this.casting) { return; }
    await backgroundTaskManager.stopBackgroundRunning(this.context);
    this.background = false;
  }

  // MARK: 投播

  isCasting(): boolean { return this.casting; }
  castDevice(): string { return this.castDeviceName; }

  /** 主动断开投播（系统投播面板「本机」/ 换设备由系统处理，这里给应用侧兜底） */
  stopCasting(): void {
    if (!this.casting) { return; }
    const session = this.session;
    if (session === null) { this.endCast(); return; }
    session.stopCasting().then((): void => { this.endCast(); }).catch((): void => { this.endCast(); });
  }

  /** 投播中换集：用新的投播源重新 prepare/start（已连上远端设备时直接换片） */
  castPlayCurrent(): void {
    const controller = this.castController;
    const provider = this.castSourceProvider;
    if (!this.casting || controller === null || provider === null) { return; }
    const source: CastSource | null = provider();
    if (source === null) { return; }
    this.castPositionMs = source.positionMs;
    this.startOnCast(controller, source).catch((): void => {
      const listener = this.castListener;
      if (listener !== null) { listener.onCastError('投屏切换失败'); }
    });
  }

  castPlay(): void { this.sendCast('play'); }
  castPause(): void { this.sendCast('pause'); }
  castSeek(positionMs: number): void {
    this.castPositionMs = Math.max(0, Math.round(positionMs));
    this.sendCast('seek', this.castPositionMs);
  }

  private sendCast(command: avSession.AVCastControlCommandType, parameter: number = -1): void {
    const controller = this.castController;
    if (!this.casting || controller === null) { return; }
    const cmd: avSession.AVCastControlCommand = { command: command };
    if (parameter >= 0) { cmd.parameter = parameter; }
    controller.sendControlCommand(cmd).catch((): void => {});
  }

  private handleOutputDeviceChange(state: avSession.ConnectionState, device: avSession.OutputDeviceInfo): void {
    if (this.disposed) { return; }
    const first: avSession.DeviceInfo | null = device.devices.length > 0 ? device.devices[0] : null;
    if (first !== null && first.castCategory === avSession.AVCastCategory.CATEGORY_REMOTE) {
      if (state === avSession.ConnectionState.STATE_CONNECTED) {
        this.beginCast(first.deviceName);
      } else if (state === avSession.ConnectionState.STATE_DISCONNECTED) {
        this.endCast();
      }
      return;
    }
    // 当前输出来到本机（断开投播 / 系统切回本机）
    if (this.casting) { this.endCast(); }
  }

  private beginCast(deviceName: string): void {
    if (this.casting) { return; }
    this.casting = true;
    this.castDeviceName = deviceName;
    this.castPositionMs = 0;
    this.castDurationMs = 0;
    this.castPlaying = false;
    const epoch: number = ++this.castEpoch;
    this.attachCastController(epoch).catch((): void => {});
  }

  private async attachCastController(epoch: number): Promise<void> {
    const session = this.session;
    if (session === null) { return; }
    try {
      const controller: avSession.AVCastController = await session.getAVCastController();
      if (epoch !== this.castEpoch || !this.casting || this.disposed) { return; }
      this.castController = controller;
      this.castStateHandler = (state: avSession.AVPlaybackState): void => {
        this.handleCastPlaybackState(state);
      };
      controller.on('playbackStateChange', 'all', this.castStateHandler);
      controller.on('playNext', (): void => {
        const listener = this.castListener;
        if (listener !== null) { listener.onCastNext(); }
      });
      controller.on('playPrevious', (): void => {
        const listener = this.castListener;
        if (listener !== null) { listener.onCastPrevious(); }
      });
      controller.on('endOfStream', (): void => {
        const listener = this.castListener;
        if (listener !== null) { listener.onCastEnded(); }
      });
      controller.on('seekDone', (position: number): void => {
        if (position >= 0) { this.castPositionMs = position; }
      });
      const source: CastSource | null = this.castSourceProvider !== null ? this.castSourceProvider() : null;
      const listener = this.castListener;
      if (listener !== null) { listener.onCastConnected(this.castDeviceName, source !== null); }
      if (source === null) {
        // 没有可投播的源（本机副本等）：断开投播，别让远端设备停在黑屏
        if (listener !== null) { listener.onCastError('当前播放不支持投屏'); }
        try { await session.stopCasting(); } catch (error) { /* ignore */ }
        if (epoch === this.castEpoch) { this.endCast(); }
        return;
      }
      await this.startOnCast(controller, source);
    } catch (error) {
      if (epoch !== this.castEpoch) { return; }
      const listener = this.castListener;
      if (listener !== null) { listener.onCastError('投屏连接失败'); }
      this.endCast();
    }
  }

  private async startOnCast(controller: avSession.AVCastController, source: CastSource): Promise<void> {
    const desc: avSession.AVMediaDescription = {
      assetId: source.assetId,
      title: source.title,
      mediaUri: source.mediaUri,
      mediaType: 'VIDEO'
    };
    if (source.subtitle.length > 0) { desc.subtitle = source.subtitle; }
    if (source.durationMs > 0) { desc.duration = source.durationMs; }
    if (source.positionMs > 0) { desc.startPosition = source.positionMs; }
    if (source.posterUrl.length > 0) { desc.albumCoverUri = source.posterUrl; }
    const item: avSession.AVQueueItem = { itemId: 0, description: desc };
    await controller.prepare(item);
    await controller.start(item);
  }

  private handleCastPlaybackState(state: avSession.AVPlaybackState): void {
    if (!this.casting) { return; }
    this.castPlaying = state.state === avSession.PlaybackState.PLAYBACK_STATE_PLAY;
    if (state.duration !== undefined && state.duration > 0) { this.castDurationMs = state.duration; }
    if (state.position !== undefined && state.position.elapsedTime >= 0) {
      this.castPositionMs = state.position.elapsedTime;
    }
    const listener = this.castListener;
    if (listener !== null) {
      listener.onCastPlayback(this.castPlaying, this.castPositionMs, this.castDurationMs);
    }
  }

  private endCast(): void {
    const wasCasting: boolean = this.casting;
    this.casting = false;
    this.castEpoch++;
    const controller: avSession.AVCastController | null = this.castController;
    this.castController = null;
    if (controller !== null) {
      try {
        const stateHandler = this.castStateHandler;
        this.castStateHandler = null;
        if (stateHandler !== null) { controller.off('playbackStateChange', stateHandler); }
        controller.off('playNext');
        controller.off('playPrevious');
        controller.off('endOfStream');
        controller.off('seekDone');
      } catch (error) { /* 控制器已随断开失效 */ }
    }
    this.castDeviceName = '';
    if (wasCasting) {
      const listener = this.castListener;
      if (listener !== null) { listener.onCastDisconnected(this.castPositionMs); }
    }
    if (!this.wanted && !this.disposed && !this.casting) {
      this.enqueue(async (): Promise<void> => this.releaseBackground()).catch((): void => {});
    }
  }
}
