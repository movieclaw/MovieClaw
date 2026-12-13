/**
 * TV 播放引擎兼容导出：统一路由到双内核（AVPlayer + libmpv）的 `TvPlaybackHost`。
 * 车机端通过 `CarPlaybackHost` 复用同一套双引擎底座。
 */
export {
  TvPlaybackHost as TvAvPlayerEngine,
  TvPlaybackHost,
  TvPlayPhase,
  TvSkipSegments,
  TvPlayback,
  PlayRequest
} from '../playback/TvPlaybackHost';
