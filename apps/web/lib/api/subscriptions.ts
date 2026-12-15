import { HttpError, request } from "@/lib/http";
import type { MediaType } from "@/lib/media-types";

/** 后端统一响应信封（见 movieclaw_api.schemas.response.ApiResponse） */
interface ApiEnvelope<T> {
  success: boolean;
  code: string;
  message: string;
  data: T;
}

async function unwrap<T>(promise: Promise<ApiEnvelope<T>>): Promise<T> {
  return (await promise).data;
}

/** 订阅状态（见 movieclaw_db SubscriptionStatus）：completed 是派生值 */
export type SubscriptionStatus = "active" | "paused" | "completed";

/** 工单状态机（见 movieclaw_db WantedStatus） */
export type WantedStatus = "wanted" | "grabbed" | "downloaded" | "imported";

/** 条目摘要（见 schemas.subscription.MediaBrief） */
export interface SubscriptionMedia {
  media_item_id: number;
  kind: MediaType;
  tmdb_id: number;
  douban_id: string | null;
  title: string;
  original_title: string;
  /** 国际英文名：「手动选种」与中文名、原名一起搜；老服务端没有该字段 */
  english_title?: string | null;
  year: number | null;
  poster_url: string | null;
  /** 宽幅剧照（TMDB w1280，沉浸场景可升 original）；老版本服务端没有这个字段 */
  backdrop_url?: string | null;
  /** 片名 Logo（透明底 PNG）；没有时前端显示文字片名。老版本服务端没有这个字段 */
  logo_url?: string | null;
  status: string | null;
}

/** 弹层季选择器的一行 */
export interface SeasonOverview {
  season_number: number;
  name: string;
  air_date: string | null;
  episode_count: number | null;
  /** 已播集数（air_date<=今天） */
  aired_count: number;
  /** 媒体库已有的集数（库存 H） */
  owned_count: number;
}

/** 豆瓣收敛歧义时的确认候选 */
export interface ResolveCandidate {
  tmdb_id: number;
  /** 选定该候选后用于创建订阅的稳定引用 */
  title_ref: string;
  title: string;
  original_title: string;
  year: number | null;
  poster_url: string | null;
}

/** 订阅预检结果：ready 可直接渲染弹层 / ambiguous 先选候选 / not_found 无法订阅 */
export interface PrepareResult {
  status: "ready" | "ambiguous" | "not_found";
  media: SubscriptionMedia | null;
  seasons: SeasonOverview[];
  existing_subscription_id: number | null;
  /** 电影：媒体库里已有本片（弹层提示，不拦订阅） */
  movie_owned: boolean;
  /**
   * 建议预勾选的季号：豆瓣把剧集按季拆条目，点进「中餐厅 第十季」要订的就是那一季。
   * 服务端只在条目确实季专属时给出（且季号是 TMDB 的，与豆瓣季号未必相同）；
   * 为空表示无结论，按「全部已播正季」的原默认规则勾选。
   */
  suggested_seasons: number[];
  candidates: ResolveCandidate[];
  /** 从豆瓣条目订阅、且豆瓣集数多于 TMDB 已录集数时给出（issue #640）；旧服务端没有 */
  douban_episodes?: DoubanEpisodes | null;
  /** 智能选择摘要：按设置、记忆和作品信息解析出的结果与整句文案。旧服务端没有 */
  smart?: SmartPlan | null;
}

/** 第一次碰到某种语言时问的那一句；文案由服务端生成。 */
export interface SmartQuestion {
  language: string;
  prompt: string;
  subtitles_label: string;
  understood_label: string;
}

export interface SmartScopeOption {
  /** 回传给创建接口的 smart_scope；only = 只这部 */
  value: string;
  label: string;
}

export interface SmartPlan {
  configured: boolean;
  allow_upgrade?: boolean;
  profile_revision: number;
  memory_revision: number;
  resolution: SmartPreferences["resolution"] | null;
  source: SmartPreferences["source"] | null;
  /** 如「优先 4K WEB-DL」 */
  quality_label: string | null;
  /** 如「按「韩国的剧」的习惯」 */
  quality_note: string | null;
  /** 被更具体的习惯盖住的那条，如「「韩国的剧」是 1080p」 */
  quality_shadow: string | null;
  wait_label: string | null;
  subtitle_language: string | null;
  subtitle_language_label: string | null;
  subtitle_understood: boolean | null;
  /** 如「英语 · 只下带中文字幕的」；中文或未知语言为空 */
  subtitle_line: string | null;
  /** 仅管理员、且这种语言还没回答过时给出 */
  question: SmartQuestion | null;
  subtitle_edit_question?: SmartQuestion | null;
  scope_options: SmartScopeOption[];
  can_edit: boolean;
}

/** 订阅弹层的豆瓣集数提示：豆瓣说本季比 TMDB 录的多。 */
export interface DoubanEpisodes {
  season_number: number;
  douban_count: number;
  /** TMDB 已录到的最大集号 */
  tmdb_count: number;
}

export interface SubscriptionProgress {
  total: number;
  /** 缺口：还没搞到的单元数 */
  wanted: number;
  grabbed: number;
  downloaded: number;
  /** 已整理入库（终态） */
  imported: number;
  /** 已入库但仍在洗版中的单元数（详情与列表接口同口径计算；海报墙青点据此显示） */
  upgrading: number;
}

/** 单元的洗版派生状态（见 movieclaw_api WantedUpgradeView）；标签由后端生成。 */
export interface WantedUpgrade {
  /** 是否洗版中（可证明低于目标且未熔断） */
  active: boolean;
  /** 当前版本档位标签（如「1080p WEB-DL」） */
  current_label: string;
  /** 洗版目标档位标签（如「1080p Remux」） */
  target_label: string;
  /** 已洗版搜索次数 */
  search_attempts: number;
  /** 无法确认档位（证明不了低于目标也证明不了达标）：不参与自动洗版，可手动选种替换 */
  indeterminate: boolean;
}

/**
 * 被订阅窗口截断的一季：从第 start 集起到 end（null=不设上界，之后播出的
 * 新集照常纳入），本季已录 total 集。
 */
export interface EpisodeWindow {
  season_number: number;
  start: number;
  end: number | null;
  total: number;
  /** 这一季是否在播：end 为 null 时在播读作「最新 N 集」，完结读作「从第 N 集起」。旧服务端没有 */
  airing?: boolean | null;
}

export interface Subscription {
  id: number;
  media: SubscriptionMedia;
  status: SubscriptionStatus;
  selected_seasons: number[];
  follow_future: boolean;
  /** 智能模式为 0（兼容旧客户端整数契约）；模式以 selection_mode 为准。 */
  rule_set_id: number;
  selection_mode?: "rules" | "smart";
  smart_policy?: SmartPreferences | null;
  smart_status?: string | null;
  /** 入库目标库；null = 该类型的默认库 */
  library_id: number | null;
  progress: SubscriptionProgress;
  /** 剧集按季收录统计；电影为空数组 */
  season_collection: SeasonOverview[];
  /**
   * 被订阅窗口截断的季（只订阅了一季的一段）；没有窗口为空。有内容时订阅
   * 不会判「已收齐」，用户可以继续订阅。旧服务端没有
   */
  episode_windows?: EpisodeWindow[] | null;
  created_at: string;
  updated_at: string;
}

/** 订阅首页的一行待入库摘要（今天，或今天没有安排时窗口内最近的一天）。 */
export interface TodaySubscriptionArrival {
  subscription_id: number;
  wanted_id: number;
  media_title: string;
  media_kind: "movie" | "tv";
  season_number: number;
  episode_number: number;
  status: Extract<WantedStatus, "wanted" | "grabbed" | "downloaded">;
  air_date: string | null;
  /** 预计入库/播出的站点日历日（YYYY-MM-DD），用于展示日期。 */
  expected_day: string;
  /** expected_day 距今天几天（0=今天）。站点日历口径由后端算好，前端不复制时区规则。 */
  days_ahead: number;
  release_forecast: ReleaseForecast | null;
  /** 后端按站点游标和礼貌间隔计算的下一次有效预测探测时间。 */
  next_probe_at: string | null;
  info_hash: string | null;
  grabbed_at: string | null;
  downloaded_at: string | null;
  estimated_release_to_import_minutes: number;
  estimated_download_to_import_minutes: number;
}

export interface ReleaseForecastSite {
  site_id: string;
  predicted_at: string;
  window_start: string;
  window_end: string;
  lag_minutes: number;
  coverage_count: number;
  probe_times: string[];
}

/** 单集资源发布时间预测快照；它是可重算的调度结论，不是新的观测事实源。 */
export interface ReleaseForecast {
  version: number;
  generated_at: string;
  target_air_date: string;
  predicted_at: string;
  window_start: string;
  window_end: string;
  confidence: "bootstrap" | "growing" | "stable" | "volatile";
  sample_count: number;
  cadence_days: number;
  basis_units: [number, number][];
  basis_torrent_row_ids: number[];
  sites: ReleaseForecastSite[];
  first: {
    generated_at: string;
    predicted_at: string;
    window_start: string;
    window_end: string;
    confidence: string;
    sample_count: number;
  };
}

/** 一集最近一次成功投递所用资源的发布→索引→提交时间链。 */
export interface ResourceTiming {
  site_id: string;
  torrent_id: string;
  publish_time: string | null;
  first_seen_at: string | null;
  submitted_at: string;
  publish_to_seen_seconds: number | null;
  seen_to_submit_seconds: number | null;
  publish_to_submit_seconds: number | null;
  dry_run: boolean;
}

export interface WantedItem {
  selection_state?: SmartSelectionState | null;
  selection_version?: number;
  id: number;
  season_number: number;
  episode_number: number;
  status: WantedStatus;
  air_date: string | null;
  priority: number;
  next_search_at: string | null;
  search_attempts: number;
  last_search_at: string | null;
  release_forecast: ReleaseForecast | null;
  resource_timing: ResourceTiming | null;
  grabbed_at: string | null;
  downloaded_at: string | null;
  imported_at: string | null;
  /** 在途工单锚定的种子 hash；据此与 listActiveSubscriptionDownloads 的进度组对上 */
  info_hash: string | null;
  /** 单集履历注解：最近一次候选被拒原因（含站点与种子名）；null=从未被拒 */
  last_reject_reason: string | null;
  /** 单集履历注解：最近一次投递的种子（站点 · 标题）；null=未投递 */
  grab_title: string | null;
  /** 洗版派生状态；规则组未配洗版目标或单元未入库时为 null */
  upgrade: WantedUpgrade | null;
  /** 集数下限展开的占位集：TMDB 还没录这一集（issue #640） */
  provisional?: boolean | null;
}

/** 「调整集数」编辑器的一行：订阅范围内的一季。 */
export interface EpisodeSeason {
  season_number: number;
  /** TMDB 已录到的最大集号 */
  tmdb_count: number;
  /** 已设的集数下限；null=以 TMDB 为准 */
  floor: number | null;
  /** 已设的订阅窗口；null=订阅整季。旧服务端没有 */
  window?: { start: number; end: number | null } | null;
}

/** 待确认的集数提示：站点或豆瓣显示本季比现在追的更多集。 */
export interface EpisodeHint {
  season_number: number;
  tmdb_count: number;
  floor: number | null;
  /** 建议集数（站点与豆瓣证据取大） */
  suggested: number;
  site_episode: number | null;
  site_title: string | null;
  douban_count: number | null;
}

export interface SubscriptionDetail extends Subscription {
  wanted: WantedItem[];
  /**
   * 资源发布时间预测正在后台刷新（订阅创建/调整/恢复后的几秒内）。
   * 为 true 时 wanted[].release_forecast 可能还是旧值或空值，稍后重取即可。
   */
  forecast_pending: boolean;
  /** 当前观看者能否调整这条订阅：超管与发起人为 true，只关注的成员为 false（只能取消关注） */
  can_manage: boolean;
  /** 剧集订阅范围内各季的 TMDB 集数与集数下限；电影为空。旧服务端没有 */
  episode_seasons?: EpisodeSeason[] | null;
  /** 待确认的集数提示；有提示时订阅不会判「已收齐」。旧服务端没有 */
  episode_hints?: EpisodeHint[] | null;
  /** 智能订阅的字幕要求；中文、语言未知或规则模式为空。旧服务端没有 */
  smart_subtitle?: SmartSubtitle | null;
  /** 智能订阅的画质按哪条习惯 */
  smart_quality_note?: string | null;
}

export interface SmartSubtitle {
  language: string;
  language_label: string;
  line: string;
  understood: boolean;
}

/** 规则组过滤条件（见 movieclaw_matcher.RuleSetSpec）：全部键可缺省=不限。 */
export interface RuleSetSpec {
  /** 允许的分辨率；列表顺序即偏好顺序（排前面的评分更高） */
  resolutions?: string[];
  /** 允许的片源档（remux/blu-ray/web-dl/rip/tv）；顺序即偏好，与分辨率一样参与选优 */
  media_sources?: string[];
  video_codecs?: string[];
  /** 流媒体平台白名单（规范值，见 lib/platforms.ts）；空=不限。与制作组各自独立生效 */
  platforms?: string[];
  /** 流媒体平台黑名单（规范值）；命中即排除，优先于白名单 */
  platforms_block?: string[];
  release_groups_allow?: string[];
  release_groups_block?: string[];
  /** HDR 白名单兼偏好序（DV/HDR10+/HDR10/HLG/SDR，SDR=未标注）；任一命中即过 */
  hdr_levels?: string[];
  /** HDR 黑名单：资源带其中任一格式即排除 */
  hdr_block?: string[];
  /** [兼容层] 旧的 HDR 三态；hdr_levels/hdr_block 为空时后端才消费它 */
  hdr?: "any" | "require" | "forbid";
  /** [兼容层] 旧的 DV 三态；同上 */
  dv?: "any" | "require" | "forbid";
  free_only?: boolean;
  min_seeders?: number | null;
  /** 体积区间按「每集均摊」评估：整季包用总体积 ÷ 集数比较 */
  size_min_mb?: number | null;
  size_max_mb?: number | null;
  exclude_hr?: boolean;
  hr_unknown_policy?: "lenient" | "strict";
  /** 要求的字幕语言（BCP 47，任一命中即过；"zh" 含简/繁/未标简繁）；空=不限 */
  subtitle_languages_require?: string[];
  /** 要求的音轨语言（cmn=国语、yue=粤语…）；空=不限 */
  audio_languages_require?: string[];
  /** 洗版目标片源档；缺省=不洗版（docs/design/quality-upgrade.md §3.2） */
  upgrade_source?: "web-dl" | "blu-ray" | "remux" | null;
  /** 洗版目标分辨率；缺省=分辨率偏好首选（都缺省则 1080p），须在 resolutions 内 */
  cutoff_resolution?: string | null;
  /** 洗到新版本后保留旧版本（多版本共存，收藏家模式）；缺省=旧版本进回收站 */
  upgrade_keep_old?: boolean;
  /** 参与洗版比较的维度及优先级（顺序即位次）；缺省 ["resolution","source"] */
  upgrade_ladder?: string[];
  /** 站点白名单兼优先级（站点 id）；顺序即优先级，排在评分之前比较；空=全部启用站点 */
  sites?: string[];
  /** 站点黑名单（站点 id）；命中即排除 */
  sites_block?: string[];
}

/**
 * 规则组适用范围的一条条件（与媒体库收藏范围同构，外加 kind）。
 * 条件间「且」、条件内任一命中；新订阅未指定规则组时据此自动选组。
 */
export interface ScopeRule {
  field: "kind" | "genres" | "origin_countries";
  op: "any_of";
  values: (number | string)[];
}

export interface RuleSet {
  id: number;
  name: string;
  name_key?: string | null;
  is_default: boolean;
  spec: RuleSetSpec;
  /** 适用范围；空 = 未声明（只能手选或作为默认兜底） */
  match_rules: ScopeRule[];
  /** 正在引用本组的订阅数；>0 时后端禁删 */
  reference_count: number;
}

export interface SubscriptionTargetPreviewPayload {
  /** Discover 返回的影视条目稳定引用 */
  title_ref: string;
}

export interface CreateSubscriptionPayload {
  selection_mode?: "rules" | "smart";
  smart_profile_revision?: number;
  /** 管理员对字幕问题的回答，写入「看得懂的语言」 */
  smart_language_answer?: "subtitles" | "understood";
  /** 管理员在弹层里改过的画质 */
  smart_resolution?: SmartPreferences["resolution"];
  smart_source?: SmartPreferences["source"];
  /** 改过的画质记在哪：only=只这部，或 SmartPlan.scope_options 的 value */
  smart_scope?: string;
  smart_memory_revision?: number;
  /** Discover 返回或歧义候选确认后的稳定引用 */
  title_ref: string;
  /** 从豆瓣候选改选 TMDB 条目时保留原始豆瓣身份 */
  source_title_ref?: string | null;
  selected_seasons?: number[];
  follow_future?: boolean;
  rule_set_id?: number | null;
  /** 入库目标库；缺省用该类型的默认库 */
  library_id?: number | null;
  /** 每季集数下限 {季号: 集数}：确认「按豆瓣集数追」时带上 */
  episode_floors?: Record<number, number>;
  /** 每季订阅窗口 {季号: {start, end}}：完结季前 N 集 / 在播季最新 N 集起 */
  episode_caps?: Record<number, { start: number; end: number | null }>;
}

export interface CreateSubscriptionResult {
  subscription: SubscriptionDetail;
  /** 管理员可见的下载与入库路由预检；成员调用时为空 */
  download_routing: DispatchPreview | null;
}

/** 投递路由预检（见 schemas.subscription.DispatchPreviewView）。 */
export interface DispatchPreview {
  /** watch=投监听导入目录 / inplace=直接下载进库 / downloader_default=下载器默认目录 */
  mode: "watch" | "inplace" | "downloader_default";
  /** movieclaw 视角的投递基底目录 */
  path: string | null;
  /**
   * 条目目录的完整路径预览（后端按生效的命名模板渲染）。
   * 展示"直接下载到 …"时用它，**不要**自己拼 `${title} (${year})`：
   * 命名模板可全局/按库自定义，自己拼会与真实落点不一致。
   */
  entry_dir: string | null;
  /** 命中自定义目录规则时的整理落点：完成后整理到该目录（不直接入库），外部流转回库根后入账 */
  staging_path: string | null;
  /** 解析出的目标库（未选库时=收藏范围路由的结论，弹窗据此预选） */
  library_id: number | null;
  library_name: string | null;
  downloader_name: string | null;
  /** 收藏范围路由结论：true=命中声明库 / false=默认库兜底；未走路由为 null */
  route_matched: boolean | null;
  /** 路由理由（中文整句，徽标直接展示） */
  route_reason: string | null;
  /** 按规则组适用范围自动选出的组（与 route_* 同条件：走了路由才有） */
  rule_set_id?: number | null;
  rule_set_name?: string | null;
  /** true=命中某组适用范围 / false=默认规则组兜底 */
  rule_set_matched?: boolean | null;
  /** 选组理由（中文整句） */
  rule_set_reason?: string | null;
  /** 按当前配置投递能否顺利入库 */
  ok: boolean;
  /** 不 ok 时的中文指引 */
  warning: string | null;
}

/**
 * 投递路由预检：订阅弹窗选库时调用，预演下载会落到哪、能否自动入库。
 * `libraryId` 为 null 且带 `tmdbId` 时由后端按收藏范围路由选库并返回理由。
 */
export function previewSubscriptionDownloadRouting(
  kind: string,
  libraryId: number | null,
  tmdbId?: number | null,
  identity?: { title?: string | null; year?: number | null },
): Promise<DispatchPreview> {
  const params = new URLSearchParams({ kind });
  if (libraryId !== null) params.set("library_id", String(libraryId));
  if (tmdbId != null) params.set("tmdb_id", String(tmdbId));
  // 标题/年份只用于渲染 entry_dir（条目目录预览），不影响路由与投递目录
  if (identity?.title) params.set("title", identity.title);
  if (identity?.year != null) params.set("year", String(identity.year));
  return unwrap(
    request<ApiEnvelope<DispatchPreview>>(`/subscriptions/download-routing-preview?${params}`),
  );
}

/** 订阅链路体检里的一段检查结论。 */
export interface PipelineCheck {
  key: string;
  /** 段落名（「下载器」「路径映射」「硬链接同盘」…） */
  label: string;
  /** ok=正常 / warn=能转但降级 / error=会失败，必须修 */
  status: "ok" | "warn" | "error";
  /** 中文事实陈述，直接展示 */
  detail: string;
  /** 修复去处：设置分区 id（downloaders/import-watch）或 libraries（媒体库页） */
  fix_section: string | null;
}

/** 一个库的完整入库链路结论。 */
export interface LibraryPipeline {
  library_id: number;
  library_name: string;
  kind: "movie" | "tv";
  is_default: boolean;
  /** watch=投监听目录 / inplace=直下库根 / downloader_default=下载器默认目录 */
  mode: "watch" | "inplace" | "downloader_default";
  path: string | null;
  /** 库主根（入库节点的落点展示） */
  library_root: string | null;
  /** 命中自定义目录规则时的整理落点：非空时转移段不直接入库，外部流转后回库根入账 */
  staging_path: string | null;
  status: "ok" | "warn" | "error";
  /** 「订阅命中本库会发生什么」的一句话叙事（全绿时的正向可预期） */
  narrative: string;
  checks: PipelineCheck[];
}

/** 修复卡里的一个可选修法。 */
export interface FixOption {
  title: string;
  /** 为什么这么做 / 适合谁（帮用户在多个选项间取舍；可为空串） */
  why: string;
  /** 具体做什么，含建议值 */
  steps: string;
  /** 修复去处（与 PipelineCheck.fix_section 同词表，前端映射到路由） */
  fix_section: string;
  fix_label: string;
  /** 跳转预填参数：目标设置页读取后自动填表单，免去誊写路径 */
  fix_params: Record<string, string> | null;
}

/** 按根因聚合的问题卡：一个根因 = 一张卡，不随受影响的库数膨胀。 */
export interface PipelineIssue {
  /** 与被聚合检查项的 PipelineCheck.key 同词表（库卡片据此隐藏重复红项） */
  key: string;
  status: "warn" | "error";
  title: string;
  detail: string;
  affected_libraries: string[];
  options: FixOption[];
}

/** 订阅链路体检整体结论（订阅设定页与订阅列表警示横幅共用）。 */
export interface PipelineHealth {
  /** 整体状态：库链路 + 全局段（站点/下载器）的最坏值 */
  status: "ok" | "warn" | "error";
  /** 链路有 error 的库数 */
  error_count: number;
  warn_count: number;
  /** 资源搜索段（全局，链路第一环） */
  site_check: PipelineCheck;
  /** 是否有可用的默认下载器 */
  downloader_ok: boolean;
  /** 是否配置过站点（无论当前可用与否）——开局清单只看它 */
  sites_configured: boolean;
  /** 是否配置过下载器（同上语义） */
  downloaders_configured: boolean;
  /** 按根因聚合的问题卡（error 在前）——置顶展示为「需要处理 N 件事」 */
  issues: PipelineIssue[];
  libraries: LibraryPipeline[];
}

/** 订阅链路体检：逐库预演「投递 → 转移 → 入库」，与真实投递同源判定。 */
export function checkSubscriptionAutomationReadiness(
  init?: RequestInit,
): Promise<PipelineHealth> {
  return unwrap(request<ApiEnvelope<PipelineHealth>>("/subscriptions/automation-readiness", init));
}

/** Web 表单内部预览：按 Discover title_ref 返回季集、库存和现有订阅状态。 */
export function previewSubscriptionTitle(
  payload: SubscriptionTargetPreviewPayload,
): Promise<PrepareResult> {
  return unwrap(
    request<ApiEnvelope<PrepareResult>>("/subscriptions/title-preview", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  );
}

/** 创建订阅（同条目重复订阅幂等返回已有）。 */
export function createSubscription(
  payload: CreateSubscriptionPayload,
): Promise<SubscriptionDetail> {
  return unwrap(
    request<ApiEnvelope<CreateSubscriptionResult>>("/subscriptions", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  ).then((result) => result.subscription);
}

/** 订阅列表（含工单进度）。kind 缺省返回全部。 */
export function listSubscriptions(
  kind?: MediaType,
  init?: RequestInit,
): Promise<Subscription[]> {
  const query = kind ? `?kind=${kind}` : "";
  return unwrap(request<ApiEnvelope<Subscription[]>>(`/subscriptions${query}`, init));
}

/**
 * 最近一次可能入库的订阅内容；预计耗时已按各订阅历史校准。
 *
 * - ``focus``（默认）：只回最近有安排的那一天——今天没有安排时后端自动回退到
 *   一周内最近的那一天（``days_ahead`` > 0），Netflix 布局的预告行用它；
 * - ``week``：整周按日期原样返回，银玻璃订阅首页的 Hero 与「日程」日期条用它。
 *   老版本服务端不认这个参数，照旧回 focus 的结果（日程只剩一天，不报错）。
 */
export function listTodaySubscriptionArrivals(
  init?: RequestInit,
  window: "focus" | "week" = "focus",
): Promise<TodaySubscriptionArrival[]> {
  const query = window === "week" ? "?window=week" : "";
  return unwrap(
    request<ApiEnvelope<TodaySubscriptionArrival[]>>(
      `/subscriptions/today-arrivals${query}`,
      init,
    ),
  );
}

/** 「刚刚入库」一批里的一个季集单元（电影是哨兵 0/0） */
export interface RecentSubscriptionArrivalUnit {
  season_number: number;
  episode_number: number;
}

/**
 * 订阅首页「刚刚入库」的一张卡（见 schemas.subscription.RecentArrivalView）：
 * 一部作品最近入库、当前账号还没看完的那一批；整批看完即不再返回。
 */
export interface RecentSubscriptionArrival {
  subscription_id: number;
  media: SubscriptionMedia;
  /** 播放入口：这一批里第一个没看完的单元；电影 = 0 */
  season_number: number;
  episode_number: number;
  /** 播放入口那一集的集名；电影或缺档案为空 */
  episode_name: string | null;
  /** 播放入口那一集的剧照；可能是相对地址（本地刮削资产），要经 imageUrl() 解析 */
  still_url: string | null;
  /** 这一批里还没看完、文件在位的全部单元（季集正序，第一个即播放入口） */
  units: RecentSubscriptionArrivalUnit[];
  /** 播放入口看了一半时的进度（1~99）；没看过为空 */
  progress_percent: number | null;
  /** 这一批最近一次整理入库的时间 */
  imported_at: string;
}

/**
 * 订阅首页「刚刚入库」：最近 ``days`` 天入库、当前账号还没看完的作品（一部一张）。
 * 老版本服务端没有这个接口时静默当空——这一行直接不出现，不算错误。老服务端会把
 * 这个路径当成 ``/subscriptions/{id}`` 去解析，回的是 422（id 不是整数）而不是 404，两种都认。
 */
export async function listRecentSubscriptionArrivals(
  options: { days?: number; limit?: number } = {},
  init?: RequestInit,
): Promise<RecentSubscriptionArrival[]> {
  const params = new URLSearchParams();
  if (options.days != null) params.set("days", String(options.days));
  if (options.limit != null) params.set("limit", String(options.limit));
  const query = params.size ? `?${params}` : "";
  try {
    return await unwrap(
      request<ApiEnvelope<RecentSubscriptionArrival[]>>(
        `/subscriptions/recent-arrivals${query}`,
        init,
      ),
    );
  } catch (error) {
    if (error instanceof HttpError && (error.status === 404 || error.status === 422)) return [];
    throw error;
  }
}

/** 订阅详情（含工单明细）。 */
export function getSubscription(id: number): Promise<SubscriptionDetail> {
  return unwrap(request<ApiEnvelope<SubscriptionDetail>>(`/subscriptions/${id}`));
}

/** 修改订阅（季选择/自动续订/规则组，后端 diff 重算工单）。 */
export function updateSubscription(
  id: number,
  payload: {
    selected_seasons?: number[];
    follow_future?: boolean;
    rule_set_id?: number;
    /** 换入库目标库；显式传 null=清除指定、改回按默认库路由；缺省不变 */
    library_id?: number | null;
    /** 整体替换每季集数下限 {季号: 集数}；{} 清除、改回以 TMDB 为准；缺省不变 */
    episode_floors?: Record<number, number>;
    /** 整体替换每季订阅窗口 {季号: {start, end}}；{} 清除、改回订阅整季；缺省不变 */
    episode_caps?: Record<number, { start: number; end: number | null }>;
  },
): Promise<SubscriptionDetail> {
  return unwrap(
    request<ApiEnvelope<SubscriptionDetail>>(`/subscriptions/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  );
}

/** 立即搜索：缺口工单跳过冷却重新排队（暂停中/无可搜缺口时后端报可读错误）。 */
export function searchMissingSubscriptionResources(
  id: number,
): Promise<{ reset_count: number }> {
  return unwrap(
    request<ApiEnvelope<{ reset_count: number }>>(
      `/subscriptions/${id}/missing-resource-searches`,
      { method: "POST" },
    ),
  );
}

/** 一轮洗版体检里单个单元的结论（见 schemas.subscription.UpgradeRunUnitView）。 */
export interface UpgradeRunUnit {
  season_number: number;
  episode_number: number;
  /** upgradable=已排入立即搜索 / at_cutoff=已达目标 / in_flight=已在洗 /
   *  not_comparable=无法识别当前版本 / missing=缺失（照常走缺口下载） */
  state: "upgradable" | "at_cutoff" | "in_flight" | "not_comparable" | "missing";
  current_label: string | null;
  target_label: string;
}

/** 一轮洗版的体检报告（见 schemas.subscription.UpgradeRunView）。 */
export interface UpgradeRunReport {
  target_label: string;
  rule_set_id: number;
  /** 中文整句摘要，直接展示 */
  summary: string;
  counts: Record<UpgradeRunUnit["state"], number>;
  units: UpgradeRunUnit[];
}

/**
 * 触发一轮洗版：可选先换规则组（组必须配置洗版目标），随后物化存量工单、
 * 逐集体检并把可洗单元排入立即搜索。暂停中的订阅后端报可读错误。
 */
export function runSubscriptionUpgradeRound(
  id: number,
  ruleSetId?: number | null,
): Promise<UpgradeRunReport> {
  return unwrap(
    request<ApiEnvelope<UpgradeRunReport>>(`/subscriptions/${id}/upgrade-runs`, {
      method: "POST",
      body: JSON.stringify(ruleSetId != null ? { rule_set_id: ruleSetId } : {}),
    }),
  );
}

/** 手动选种的种子字段（搜索结果行原样回传，attrs 即搜索链路的服务端解析）。 */
export interface GrabPayload {
  site_id: string;
  torrent_id: string;
  title: string;
  subtitle?: string;
  category?: string | null;
  attrs?: Record<string, unknown> | null;
  download_url?: string | null;
  size_bytes?: number | null;
  seeders?: number | null;
  is_free?: boolean | null;
  hit_and_run?: boolean | null;
  publish_time?: string | null;
  replace_file_id?: number | null;
}

/** 手动选种：把一条搜索结果直接投给订阅（跳过规则组过滤；身份匹配照常）。 */
export function downloadSelectedTorrentForSubscription(
  id: number,
  payload: GrabPayload,
): Promise<{ units: { season_number: number; episode_number: number }[] }> {
  return unwrap(
    request<ApiEnvelope<{ units: { season_number: number; episode_number: number }[] }>>(
      `/subscriptions/${id}/selected-torrent-downloads`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  );
}

/** 暂停 / 恢复订阅。 */
export function setSubscriptionTrackingState(
  id: number,
  state: "active" | "paused",
): Promise<SubscriptionDetail> {
  return unwrap(
    request<ApiEnvelope<SubscriptionDetail>>(`/subscriptions/${id}/tracking-state`, {
      method: "PATCH",
      body: JSON.stringify({ state }),
    }),
  );
}

/** 独立开启 / 关闭剧集自动续订。 */
export function setSubscriptionFollowFuture(
  id: number,
  enabled: boolean,
): Promise<SubscriptionDetail> {
  return unwrap(
    request<ApiEnvelope<SubscriptionDetail>>(`/subscriptions/${id}/follow-future`, {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    }),
  );
}

/** 忽略某季的集数提示，继续以 TMDB 集数为准（更大的新证据仍会再提示）。 */
export function dismissSubscriptionEpisodeHint(
  id: number,
  seasonNumber: number,
): Promise<SubscriptionDetail> {
  return unwrap(
    request<ApiEnvelope<SubscriptionDetail>>(`/subscriptions/${id}/episode-hints/dismiss`, {
      method: "POST",
      body: JSON.stringify({ season_number: seasonNumber }),
    }),
  );
}

/** 成员停止关注；服务端保证不影响仍在追踪的其他成员。 */
export function unsubscribeFromSubscription(id: number): Promise<Record<string, never>> {
  return unwrap(
    request<ApiEnvelope<Record<string, never>>>(`/subscriptions/${id}/following`, {
      method: "DELETE",
    }),
  );
}

/** 按季清理时被有意保留的跨季种子（整季包仍被保留的季使用）。 */
export interface RetainedCrossSeasonTorrent {
  title: string;
  /** 该种子覆盖到的季号；空 = 无从按季定位的存量数据 */
  seasons: number[];
}

/** 可一并清理的内容（见 schemas.subscription.SubscriptionRemovalPreviewView）。 */
export interface SubscriptionRemovalPreview {
  torrent_count: number;
  torrent_titles: string[];
  hit_and_run_count: number;
  library_file_count: number;
  library_bytes: number;
  recycle_retention_days: number;
  retained_cross_season: RetainedCrossSeasonTorrent[];
}

/** 联动清理选项；两项都不勾 = 什么都不删（默认）。 */
export interface SubscriptionRemovalOptions {
  deleteTorrents: boolean;
  deleteLibraryFiles: boolean;
}

/**
 * 确认弹窗打开时拉取：能一起删掉多少种子与媒体库文件。
 *
 * `seasons`：只看这几季（减季后的按季清理）；不传 = 整条退订的范围——后端按
 * 「这条订阅覆盖过的季」收口，不是条目下的一切。
 */
export function getSubscriptionRemovalPreview(
  id: number,
  seasons?: number[],
): Promise<SubscriptionRemovalPreview> {
  const query = seasons?.length
    ? `?${new URLSearchParams(seasons.map((s) => ["seasons", String(s)]))}`
    : "";
  return unwrap(
    request<ApiEnvelope<SubscriptionRemovalPreview>>(
      `/subscriptions/${id}/removal-preview${query}`,
    ),
  );
}

/**
 * 清理已移出订阅范围的那几季的内容（减季后的可选收尾）。
 *
 * 订阅不会被删——它还在追别的季。后端会拒绝仍在范围内的季，并把退出那几季
 * 已入库的单元退回缺口（以后重新勾选该季会重新下载）。
 */
export function cleanupSubscriptionSeasons(
  id: number,
  seasons: number[],
  options: SubscriptionRemovalOptions,
): Promise<{ cleanup_job_id: string | null }> {
  return unwrap(
    request<ApiEnvelope<{ cleanup_job_id: string | null }>>(
      `/subscriptions/${id}/season-cleanup`,
      {
        method: "POST",
        body: JSON.stringify({
          seasons,
          delete_torrents: options.deleteTorrents,
          delete_library_files: options.deleteLibraryFiles,
        }),
      },
    ),
  );
}

/**
 * 管理员永久删除订阅与追踪工单。
 *
 * 默认不动任何已有内容；勾了联动清理时后端立刻返回并把删种子/回收文件交给
 * 后台任务（cleanup_job_id 可在任务中心查看进度）。
 */
export function deleteSubscriptionPermanently(
  id: number,
  options?: SubscriptionRemovalOptions,
): Promise<{ cleanup_job_id: string | null }> {
  const query = new URLSearchParams({
    delete_torrents: String(options?.deleteTorrents ?? false),
    delete_library_files: String(options?.deleteLibraryFiles ?? false),
  });
  return unwrap(
    request<ApiEnvelope<{ cleanup_job_id: string | null }>>(`/subscriptions/${id}?${query}`, {
      method: "DELETE",
    }),
  );
}

/** 订阅在途种子的实时下载快照（详情页轮询展示进度/速度/ETA）。 */
export interface SubscriptionDownload {
  info_hash: string;
  /** 下载器中的任务名；missing 时为空，成员视角恒为空（精简口径不含种子名） */
  name: string | null;
  /** 0.0 ~ 1.0；missing 时为空 */
  progress: number | null;
  size_bytes: number | null;
  dlspeed_bytes: number | null;
  eta_seconds: number | null;
  /** missing = 种子已不在任何可用下载器中（救援巡检稍后会退回工单重找） */
  state: "downloading" | "stalled" | "paused" | "completed" | "error" | "missing" | "unknown";
  /** state 为 error 时下载器给出的可读原因（文件缺失 / 出错详情）；其余为 null，成员视角恒为 null */
  error_message: string | null;
  /** 所在下载器名；成员视角恒为 null（不暴露下载器配置） */
  downloader_name: string | null;
  units: { season_number: number; episode_number: number }[];
}

/** 订阅在途种子的实时下载进度（纯读快照，逐个查询下载器）。 */
export function listActiveSubscriptionDownloads(
  id: number,
  init?: RequestInit,
): Promise<SubscriptionDownload[]> {
  return unwrap(
    request<ApiEnvelope<SubscriptionDownload[]>>(
      `/subscriptions/${id}/active-downloads`,
      init,
    ),
  );
}

/** 订阅活动记录：message 是完整中文句子，时间线直接展示。 */
export interface SubscriptionActivity {
  id: number;
  type:
    | "created"
    | "adjusted"
    | "paused"
    | "resumed"
    | "completed"
    | "reopened"
    | "searched"
    | "match_accepted"
    | "match_rejected"
    | "grabbed"
    | "dispatch_failed"
    | "wanted_added"
    | "downloaded"
    | "imported"
    | "import_failed"
    | "download_stalled"
    | "replacement_searched"
    | "replacement_trial"
    | "replacement_promoted"
    | "replacement_cleanup"
    | "upgrade_grabbed"
    | "upgraded"
    | "upgrade_verify_failed"
    | "spec_mismatch"
    | "episode_hint";
  message: string;
  payload: Record<string, unknown>;
  created_at: string;
  /** 管线类活动所属工单；生命周期变更、搜索轮次等订阅级活动为 null */
  wanted_item_id: number | null;
}

/** 订阅活动时间线（系统对该订阅做过的每个动作，时间倒序）。 */
export function listSubscriptionActivities(
  id: number,
  limit = 100,
): Promise<SubscriptionActivity[]> {
  return unwrap(
    request<ApiEnvelope<SubscriptionActivity[]>>(
      `/subscriptions/${id}/activities?limit=${limit}`,
    ),
  );
}

/** 规则组列表（首次访问后端自动创建默认组）。 */
export function listRuleSets(init?: RequestInit): Promise<RuleSet[]> {
  return unwrap(request<ApiEnvelope<RuleSet[]>>("/rule-sets", init));
}

export function createRuleSet(
  name: string,
  spec: RuleSetSpec,
  matchRules: ScopeRule[] = [],
): Promise<RuleSet> {
  return unwrap(
    request<ApiEnvelope<RuleSet>>("/rule-sets", {
      method: "POST",
      body: JSON.stringify({ name, spec, match_rules: matchRules }),
    }),
  );
}

/** 更新规则组（只影响之后的匹配评估，不追溯已投递的工单）。
 *  `matchRules` 不传 = 不改适用范围，传 [] = 清空。 */
export function updateRuleSet(
  id: number,
  name: string,
  spec: RuleSetSpec,
  matchRules?: ScopeRule[],
): Promise<RuleSet> {
  return unwrap(
    request<ApiEnvelope<RuleSet>>(`/rule-sets/${id}`, {
      method: "PUT",
      body: JSON.stringify({ name, spec, match_rules: matchRules }),
    }),
  );
}

/** 设为默认规则组（新订阅未指定规则组时使用；不改已有订阅的挂靠）。 */
export function setDefaultRuleSet(id: number): Promise<RuleSet> {
  return unwrap(
    request<ApiEnvelope<RuleSet>>(`/rule-sets/${id}/default`, { method: "POST" }),
  );
}

/** 删除规则组（默认组与被订阅引用的组后端会拒绝，错误信息可直接展示）。 */
export function deleteRuleSet(id: number): Promise<void> {
  return unwrap(request<ApiEnvelope<void>>(`/rule-sets/${id}`, { method: "DELETE" }));
}

export interface SmartPreferences {
  resolution: "1080p" | "2160p";
  source: "web-dl" | "blu-ray" | "remux";
  wait_seconds: number;
  allow_upgrade: boolean;
  strict_resolution: boolean;
}
export interface SmartProfile {
  kind: "movie" | "tv";
  revision: number;
  preferences: SmartPreferences | null;
}
export interface SmartSelectionState {
  identity_explanation?: string | null;
  anchor_source?: "first_seen" | "published_at";
  first_observed_at?: string | null;
  wait_explanation?: string | null;
  manual_extended?: boolean;
  choice_explanation?: string | null;
  anchor: string;
  deadline: string;
  observation_end: string;
  reason: string;
  candidate_key: string | null;
  candidate_title: string | null;
  following: string | null;
  target_reached: boolean;
  prediction?: { start: string; end: string; episodes: number[]; lag_seconds: number } | null;
  /** 因字幕或音轨看不懂而跳过的资源数 */
  subtitle_blocked?: number;
}

/** 智能设置只有一套：画质、洗版、最低要求共用，等待时间电影和剧集各一个。 */
export interface SmartDefaults {
  configured: boolean;
  movie_revision: number;
  tv_revision: number;
  resolution: SmartPreferences["resolution"];
  source: SmartPreferences["source"];
  allow_upgrade: boolean;
  strict_resolution: boolean;
  movie_wait_seconds: number;
  tv_wait_seconds: number;
}
export type SmartDefaultsInput = Omit<SmartDefaults, "configured">;

export interface SmartMemory {
  revision: number;
  /** 看得懂的语言，中文在最前且不可移除 */
  languages: { key: string; label: string; source_title: string | null; removable: boolean }[];
  addable_languages: { key: string; label: string }[];
  habits: { key: string; label: string; quality_label: string; source_title: string | null }[];
}

export function getSmartDefaults(): Promise<SmartDefaults> {
  return unwrap(request<ApiEnvelope<SmartDefaults>>("/subscriptions/smart-defaults"));
}
export function saveSmartDefaults(input: SmartDefaultsInput): Promise<SmartDefaults> {
  return unwrap(request<ApiEnvelope<SmartDefaults>>("/subscriptions/smart-defaults", { method: "PUT", body: JSON.stringify(input) }));
}
export function getSmartMemory(): Promise<SmartMemory> {
  return unwrap(request<ApiEnvelope<SmartMemory>>("/subscriptions/smart-memory"));
}
export function updateSmartMemory(change: { revision: number; language?: string; understood?: boolean; remove_habit?: string }): Promise<SmartMemory> {
  return unwrap(request<ApiEnvelope<SmartMemory>>("/subscriptions/smart-memory", { method: "PATCH", body: JSON.stringify(change) }));
}
export function getSmartProfile(kind: "movie" | "tv"): Promise<SmartProfile> {
  return unwrap(request<ApiEnvelope<SmartProfile>>(`/subscriptions/smart-profiles/${kind}`));
}
export function saveSmartProfile(kind: "movie" | "tv", preferences: SmartPreferences, revision: number): Promise<SmartProfile> {
  return unwrap(request<ApiEnvelope<SmartProfile>>(`/subscriptions/smart-profiles/${kind}`, { method: "PUT", body: JSON.stringify({ preferences, revision }) }));
}
export function changeSmartWait(subscriptionId: number, wantedId: number, version: number, action: { extend_seconds?: number; candidate_key?: string }): Promise<unknown> {
  return unwrap(request<ApiEnvelope<unknown>>(`/subscriptions/${subscriptionId}/wanted/${wantedId}/smart-wait`, { method: "POST", body: JSON.stringify({ version, ...action }) }));
}
