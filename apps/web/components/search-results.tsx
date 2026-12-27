"use client";

import { useLocale, useTranslations } from "next-intl";
import { appTranslator, type AppMessageKey } from "@/lib/i18n/translate";
import { formatList } from "@/lib/i18n/format";
import { useMessageState } from "@/lib/i18n/use-message-state";
import type { AppLocale } from "@/lib/i18n/negotiate";

import {
  createContext,
  memo,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import Link from "next/link";
import type { Route } from "next";

import { useToast } from "@/components/feedback";
import {
  CheckIcon,
  ChevronDownIcon,
  ChevronLeftIcon,
  LayersIcon,
  ListIcon,
  PhotoIcon,
  XIcon,
} from "@/components/icons";
import { Modal } from "@/components/modal";
import { useTileWindow } from "@/components/photo-wall";
import { PosterImage } from "@/components/poster-image";
import { Tooltip } from "@/components/tooltip";
import { ZoomLightbox, type ZoomLightboxSlide } from "@/components/zoom-lightbox";
import { categoryLabel, searchScopeLabel, type SearchScope, type TorrentCategory } from "@/lib/categories";
import {
  forgetDownloadTargetPref,
  listDownloadTargetPrefs,
  listDownloaders,
  type DownloadSubmitResult,
  type DownloadTargetPref,
} from "@/lib/api/downloaders";
import { platformLabel } from "@/lib/platforms";
import { noMorePages } from "@/lib/search-pages";
import {
  getTorrentSearchHistoryResults,
  streamSearchTorrents,
  type SiteSearchStatus,
  type TorrentAttrs,
  type TorrentHit,
} from "@/lib/api/search";
import {
  DownloadTargetConfirmBar,
  DownloadTargetDialog,
  submitRememberedTarget,
  type DownloadTargetRequest,
} from "@/components/download-target-dialog";
import {
  downloadSelectedTorrentForSubscription,
  getSubscription,
} from "@/lib/api/subscriptions";
import { cachedImageUrl, coverWidth, fullScreenImageWidth, screenImageWidth } from "@/lib/image-proxy";
import { layoutPosterGrid } from "@/lib/wall-window";
import { usePermissions } from "@/lib/permissions";
import { formatDateTime, formatRelativeTime } from "@/lib/time";
import { useLayout } from "@/lib/ui-prefs";
import { useIsMobile } from "@/lib/use-media-query";
import { useScrollRestoration } from "@/lib/use-scroll-restoration";

/**
 * 搜索结果页（主内容区）——消费 SSE 流式搜索，结果渐进渲染。
 *
 * 数据流：streamSearchTorrents 逐事件回调，快的站点先出结果先上屏，不被最慢的
 * 站点拖住。页头状态行右侧有站点状态聚合 chip（点开看逐站命中/耗时/失败原因），
 * 流式过程中的等待感由页头进度条与骨架屏承载。
 *
 * 筛选区采用「频率分层」的三层结构（Airbnb 式抽屉方案）：
 * 1. **常驻工具栏**（统一胶囊语言，随结果复杂度自适应收缩）：排序胶囊
 *    （SortDropdown，键+方向合一）+ 分辨率 chips（命中前 3 平铺）+ 年份/季/
 *    压制组单维度下拉（FacetDropdown，可选值 ≥2 才出现）+ 纯图标视图切换
 *    + 带角标的「筛选」按钮；
 * 2. **筛选弹层**：站点/年份/季/集/片源/编码/HDR/音频/字幕/压制组按组分区，
 *    chips 多选（组内=或，组间=且），底部实时显示命中数；服务重度组合场景；
 * 3. **已应用条件回显行**：弹层里激活的条件以可摘除 chip 回显在结果上方，
 *    用户不用打开弹层就知道列表被什么约束着。
 *
 * 银玻璃手机端换成原生 App 的形态（apps/apple/.../TorrentResultsView.swift 的 conditionChips）：
 * 一排可横滑的玻璃条件胶囊（ConditionChips）取代上面三层——排序 + 结果里出现过的每个维度
 * 各一颗单维度下拉，已启用的高亮写出所选值；有条件时最左钉一颗「清空」。关键词不在页头
 * 重复（结果页顶栏的关键词胶囊已写着），视图切换收成状态行右侧一颗图标菜单，站点状态详情
 * 改为底部弹层。桌面与 Netflix 主题维持原样。
 *
 * 筛选与排序都是纯前端操作，不重新发起搜索；新搜索重置筛选、保留排序偏好。
 * 流式期间新到的结果实时并入当前筛选/排序视图。
 */
export interface SearchQuery {
  keyword: string;
  /** 同搜词：与 keyword 一起搜、结果按站点合并（详情页「搜索资源」带上英文名/原名） */
  also?: string[];
  /** 搜索范围（标签换算而来）：展示名 + 分类/站点组合 */
  scope: SearchScope;
  /**
   * 快照预览：非空时不发起实时搜索，改为加载该条历史留存的结果快照
   * （页顶提示条标注快照年龄，可一键切回实时搜索）。
   */
  snapshotId?: number;
}

export interface SearchResultsProps {
  query: SearchQuery;
  /** 发起实时搜索（快照提示条的「重新搜索」按钮）；不传则不渲染该按钮。 */
  onResearch?: (keyword: string, scope: SearchScope, also?: string[]) => void;
  /**
   * 地址栏带着一次性 fresh=1（快照条「重新搜索」）：挂载时这次搜索不复用服务端刚跑完
   * 的同一个搜索。由页面从 useSearchParams 读入——客户端跳转时新页面先渲染、地址栏后更新，
   * 这里读 window.location 会读到上一页的地址。
   */
  fresh?: boolean;
  /** 手动选种模式（URL 的 for_sub 参数）：每条资源多一颗「投给订阅」按钮，
   *  点击直接投给该订阅（跳过规则组过滤，身份匹配照常）。 */
  grabForSubscriptionId?: number | null;
  /** 单文件手动换源模式（媒体库文件行「换源」进入）：锁定替换该文件对应的单一单元。 */
  replaceFileId?: number | null;
  replaceTitle?: string | null;
  replaceUnit?: string | null;
  replaceReturnTo?: string | null;
}

interface GrabTargetInfo {
  id: number;
  title: string;
  replaceFileId?: number | null;
  replaceUnit?: string | null;
  returnTo?: string | null;
}

/** 手动选种上下文：SearchResults 顶层拉取订阅标题后灌入，行组件按需消费。 */
const GrabContext = createContext<GrabTargetInfo | null>(null);

/**
 * 当前搜索关键词：下载弹窗在种子标题识别失败时拿它检索 TMDB 候选
 * （乱码/拼音命名的种子，用户自己输入的片名才是最可靠的线索）。
 */
const SearchKeywordContext = createContext("");

/**
 * 保存位置记忆上下文（docs/design/download-target-memory.md）。
 *
 * 整页只拉一次（最多 8 条），下载按钮按种子分类查表决定弹确认条还是完整弹窗。
 * 放 context 而不是每个按钮各拉一次：一页几十条结果，逐行请求毫无必要。
 */
const DownloadTargetPrefContext = createContext<{
  byCategory: Map<string, DownloadTargetPref>;
  /** 记忆指向的固定目录是否已不在候选里（库被删、路径映射改了）；非 dir 恒 false */
  isStaleDir: (pref: DownloadTargetPref) => boolean;
  forget: (category: string) => Promise<void>;
  refresh: () => Promise<void>;
}>({
  byCategory: new Map(),
  isStaleDir: () => false,
  forget: async () => {},
  refresh: async () => {},
});

/** 拉取并维护当前登录者的保存位置记忆。 */
function useDownloadTargetPrefs(enabled: boolean) {
  const [byCategory, setByCategory] = useState<Map<string, DownloadTargetPref>>(new Map());
  // 目录候选来自下载器配置（默认保存目录 + 各映射的 movieclaw 侧目录）。整页拉
  // 一次，确认条据此判断记住的目录还在不在——放到确认条里现拉会让它没法立刻出现
  const [dirs, setDirs] = useState<Set<string> | null>(null);

  const refresh = useCallback(async () => {
    if (!enabled) return;
    // 拉不到就当作没有记忆——退化成每次弹窗，是安全的一侧
    const rows = await listDownloadTargetPrefs().catch(() => [] as DownloadTargetPref[]);
    setByCategory(new Map(rows.map((r) => [r.category, r])));
  }, [enabled]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    void listDownloaders()
      .then((rows) => {
        if (cancelled) return;
        const usable = rows.filter((d) => d.usable);
        const all = new Set<string>();
        for (const d of usable) {
          if (d.save_path) all.add(d.save_path.replace(/\/+$/, ""));
          for (const m of d.path_mappings ?? []) all.add(m.local.replace(/\/+$/, ""));
        }
        setDirs(all);
      })
      // 拉不到就置空集合以外的 null：宁可不判失效，也不要误报把好记忆判死
      .catch(() => setDirs(null));
    return () => {
      cancelled = true;
    };
  }, [enabled]);

  const isStaleDir = useCallback(
    (pref: DownloadTargetPref) => {
      if (pref.kind !== "dir" || !pref.save_path || dirs === null) return false;
      return !dirs.has(pref.save_path.replace(/\/+$/, ""));
    },
    [dirs],
  );

  const forget = useCallback(async (category: string) => {
    // 先本地摘掉再打请求：用户点了「不再记住」就不该再看到这条默认
    setByCategory((prev) => {
      const next = new Map(prev);
      next.delete(category);
      return next;
    });
    await forgetDownloadTargetPref(category).catch(() => undefined);
  }, []);

  return useMemo(
    () => ({ byCategory, isStaleDir, forget, refresh }),
    [byCategory, isStaleDir, forget, refresh],
  );
}

/**
 * 整页搜索阶段：connecting=流尚未建立（start 事件未到），streaming=站点结果陆续
 * 到达中，done=全部站点已返回，error=流本身失败（网络/鉴权——单站失败不算）。
 */
type Phase = "connecting" | "streaming" | "done" | "error";

/** 单个站点的实时进度（由 start / site_result / site_error 事件逐步填充）。 */
interface SiteProgress {
  site_id: string;
  site_name: string;
  phase: "searching" | "ok" | "error";
  count: number;
  error: string | null;
  error_key?: string | null;
  error_params?: Record<string, string | number> | null;
  elapsed_ms: number | null;
}

/** 耗时展示：统一到秒（一位小数），站点状态弹层用。 */
function formatElapsed(ms: number, locale: AppLocale): string {
  const t = appTranslator(locale);
  return t("search.results.elapsed", { seconds: ms / 1000 });
}

/** 影视类型的展示文案（值与后端 TorrentAttrs.media_type 一致）。 */
const MEDIA_TYPE_LABEL: Record<string, AppMessageKey> = {
  movie: "search.kind.movie",
  tv: "search.kind.tv",
};

/* —— 排序 —— */

type SortKey =
  | "seeders"
  | "time"
  | "size"
  | "snatched"
  | "complete"
  | "quality"
  | "free";

const SORT_OPTIONS: { key: SortKey; label: AppMessageKey }[] = [
  { key: "seeders", label: "search.sort.seeders" },
  { key: "time", label: "search.sort.time" },
  { key: "size", label: "search.sort.size" },
  { key: "snatched", label: "search.sort.snatched" },
];

/**
 * 智能排序键：基于解析属性（attrs）的复合排序，按当前结果集的类型构成
 * 动态出现在菜单里（见 SearchResults 的 smartSortKeys）：剧集为主时给
 * 「全集优先」，电影为主时给「画质优先」，「免费优先」常驻。
 * 语义都是「优先」，选中即降序（升序无意义但仍可手动切换）。
 */
const SMART_SORT_OPTIONS: { key: SortKey; label: AppMessageKey }[] = [
  { key: "complete", label: "search.sort.complete" },
  { key: "quality", label: "search.sort.quality" },
  { key: "free", label: "search.sort.free" },
];

interface SortState {
  key: SortKey;
  dir: "desc" | "asc";
}

/** 从地址栏的 sort=key:dir 参数还原排序态，非法/缺失时回落到默认（做种数降序）。 */
function readSortFromUrl(): SortState {
  const fallback: SortState = { key: "seeders", dir: "desc" };
  if (typeof window === "undefined") return fallback;
  const [key, dir] = (new URLSearchParams(window.location.search).get("sort") ?? "").split(":");
  if (
    [...SORT_OPTIONS, ...SMART_SORT_OPTIONS].some((o) => o.key === key) &&
    (dir === "asc" || dir === "desc")
  ) {
    return { key: key as SortKey, dir };
  }
  return fallback;
}

/**
 * 抹掉地址栏的一次性 fresh=1（见 SearchResultsProps.fresh）：之后刷新/前进后退照常
 * 接上这次搜索，而不是又重新打站。
 */
function stripFreshFlag() {
  const params = new URLSearchParams(window.location.search);
  if (!params.has("fresh")) return;
  params.delete("fresh");
  const qs = params.toString();
  window.history.replaceState(
    window.history.state,
    "",
    qs ? `${window.location.pathname}?${qs}` : window.location.pathname,
  );
}

/** 结果展示视图：group=按作品分组（默认），list=平铺种子列表，poster=图览。 */
type ResultView = "group" | "list" | "poster";

/**
 * 视图初值：图览预设/地址栏 poster 参数优先，其次地址栏 view=list（平铺），
 * 默认分组。与 readSortFromUrl 同理，本组件仅在客户端渲染，可安全读 window。
 */
function initialView(posterPreset: boolean): ResultView {
  if (posterPreset) return "poster";
  if (
    typeof window !== "undefined" &&
    new URLSearchParams(window.location.search).get("view") === "list"
  ) {
    return "list";
  }
  return "group";
}

/**
 * 剧集完整度层级（越大越完整）：4=明确标注全集（"全N集"/COMPLETE 必置
 * complete=true，见 movieclaw_enrich.inference），3=整季包（有季无集，与
 * matcher 的整季 pack 判定同口径），2=多集区间，1=单集，0=无季集信息
 * （电影或解析失败）。同层内再比季数（多季合集靠前）、做种数，见 sortVector。
 */
function completenessTier(a: TorrentAttrs | null): number {
  if (!a) return 0;
  if (a.complete === true) return 4;
  if (a.seasons.length > 0 && a.episodes.length === 0) return 3;
  if (a.episodes.length > 1) return 2;
  if (a.episodes.length === 1) return 1;
  return 0;
}

/** 片源档位（画质排序第二级）：碟源 > WEB > 电视录制 > DVD；键是 enrich 归一化值。 */
const SOURCE_RANK: Record<string, number> = {
  "UHD Blu-ray": 7,
  "Blu-ray": 6,
  "WEB-DL": 5,
  BDRip: 4,
  WEBRip: 3,
  "HD-DVD": 3,
  HDTV: 2,
  HDTVRip: 2,
  HDRip: 2,
  TVRip: 1,
  DVDRip: 1,
  DVD: 1,
};

/**
 * 排序向量：逐级字典序比较（前级相等才看后级）。常规键单元素；智能键是
 * 「主指标 → 次指标 → 做种数决胜」，保证同档资源仍按热度稳定排列，且缺失
 * 解析属性的结果自然垫底、不干扰排序。
 */
function sortVector(hit: TorrentHit, key: SortKey): number[] {
  const a = hit.attrs;
  switch (key) {
    case "time":
      // 无发布时间的排最后（升降序都垫底更符合直觉，用 -Infinity 简化处理）
      return [hit.upload_time ? Date.parse(hit.upload_time) : -Infinity];
    case "size":
      return [hit.size_bytes];
    case "snatched":
      return [hit.snatched];
    case "complete":
      return [completenessTier(a), a?.seasons.length ?? 0, hit.seeders];
    case "quality":
      // 分辨率数值（"2160p"→2160）为主，片源档位次之（同源 Remux 加半档）
      return [
        a?.resolution ? parseInt(a.resolution, 10) || 0 : 0,
        (a?.media_source ? (SOURCE_RANK[a.media_source] ?? 0) : 0) + (a?.remux ? 0.5 : 0),
        hit.seeders,
      ];
    case "free":
      // 免费 > 折扣 > 原价；同档「明确无 H&R 考核」者优先（null=站点不提供，不加分）
      return [
        hit.free || hit.download_volume_factor === 0 ? 2 : hit.download_volume_factor < 1 ? 1 : 0,
        hit.hit_and_run === false ? 1 : 0,
        hit.seeders,
      ];
    default:
      return [hit.seeders];
  }
}

/* —— 筛选状态 —— */

interface Filters {
  resolution: Set<string>; // 常驻 chips
  // 以下维度收在筛选弹层里，全部多选（组内=或）
  site: Set<string>;
  year: Set<number>;
  season: Set<number>;
  episode: Set<number>;
  source: Set<string>; // media_source 值 + 特殊值 "Remux"
  platform: Set<string>; // 流媒体平台规范值（netflix/iqiyi…）
  codec: Set<string>;
  hdr: Set<string>;
  audio: Set<string>;
  subtitle: Set<string>;
  group: Set<string>;
}

function emptyFilters(): Filters {
  return {
    resolution: new Set(),
    site: new Set(),
    year: new Set(),
    season: new Set(),
    episode: new Set(),
    source: new Set(),
    platform: new Set(),
    codec: new Set(),
    hdr: new Set(),
    audio: new Set(),
    subtitle: new Set(),
    group: new Set(),
  };
}

/** 弹层内维度的键（回显行与角标计数只统计这些——类型/分辨率在工具栏上自明）。 */
const SHEET_KEYS = [
  "site", "year", "season", "episode", "source", "platform", "codec", "hdr", "audio",
  "subtitle", "group",
] as const;
type SheetKey = (typeof SHEET_KEYS)[number];

// 语言值来自 movieclaw_enrich.lang_decl（BCP 47）；zh 是"中字"类泛称声明，
// 刻意不猜简繁。未收录的语言码直接展示原值
const SUBTITLE_LANGUAGE_LABELS: Record<string, AppMessageKey> = {
  zh: "search.subtitle.chinese",
  "zh-Hans": "search.subtitle.simplified",
  "zh-Hant": "search.subtitle.traditional",
  en: "search.subtitle.english",
  ja: "search.subtitle.japanese",
  ko: "search.subtitle.korean",
  yue: "search.subtitle.cantonese",
};

function subtitleLanguageLabel(language: string, locale: AppLocale): string {
  const t = appTranslator(locale);
  return SUBTITLE_LANGUAGE_LABELS[language] ? t(SUBTITLE_LANGUAGE_LABELS[language]) : language;
}

// —— 结果行紧凑徽标：多语言聚合成单徽标（"字幕 简·繁·英"），全称留给筛选弹层
const SUB_LANG_SHORT: Record<string, AppMessageKey> = {
  "zh-Hans": "search.subtitleShort.simplified",
  "zh-Hant": "search.subtitleShort.traditional",
  zh: "search.subtitleShort.chinese",
  en: "search.subtitleShort.english",
  ja: "search.subtitleShort.japanese",
  ko: "search.subtitleShort.korean",
  yue: "search.subtitleShort.cantonese",
};
const AUDIO_LANG_SHORT: Record<string, AppMessageKey> = {
  cmn: "search.audioShort.mandarin",
  yue: "search.audioShort.cantonese",
  en: "search.audioShort.english",
  ja: "search.audioShort.japanese",
  ko: "search.audioShort.korean",
};

/** "字幕 简·繁·英［·硬］"；仅泛称时显示"中字"；无声明返回 null。 */
function compactSubtitleBadge(attrs: TorrentAttrs, locale: AppLocale): string | null {
  const t = appTranslator(locale);
  let langs = attrs.subtitle_languages ?? [];
  if (!langs.length) return null;
  // 有具体简繁时泛称 zh 被蕴含，不重复展示
  if (langs.some((v) => v.startsWith("zh-"))) langs = langs.filter((v) => v !== "zh");
  const hard = (attrs.subtitle_carriers ?? []).includes("hardcoded") ? "yes" : "no";
  if (langs.length === 1 && langs[0] === "zh") return t("search.subtitle.chineseBadge", { hard });
  return t("search.subtitle.badge", { languages: langs.map((v) => SUB_LANG_SHORT[v] ? t(SUB_LANG_SHORT[v]) : v).join("·"), hard });
}

/** "音轨 国·粤"；无声明返回 null。 */
function compactAudioBadge(attrs: TorrentAttrs, locale: AppLocale): string | null {
  const t = appTranslator(locale);
  const langs = attrs.audio_languages ?? [];
  if (!langs.length) return null;
  return t("search.audio.badge", { languages: langs.map((v) => AUDIO_LANG_SHORT[v] ? t(AUDIO_LANG_SHORT[v]) : v).join("·") });
}

function sheetSelectionCount(f: Filters): number {
  return SHEET_KEYS.reduce((sum, key) => sum + f[key].size, 0);
}

function hasActiveFilters(f: Filters): boolean {
  return f.resolution.size > 0 || sheetSelectionCount(f) > 0;
}

/** 筛选维度标识：与 Filters 的键一一对应（分面计数按维度做自排除时引用）。 */
type FilterDim = keyof Filters;

/** 作品分组里「未识别」桶的聚合键（解析不出片名的种子都归这里，按原始名平铺）。 */
const ENTITY_UNPARSED = "__unparsed__";

/**
 * 作品聚合键：解析主名（中文优先）定作品；电影按年份区分（沙丘 1984 vs 2021），
 * 剧集不按年拆（同一部剧的各季跨年）。别名归并（沙丘2 / Dune: Part Two 各自成组）
 * 留给 TMDB 回填后用 tmdb_id 解决。
 */
function entityKeyOf(hit: TorrentHit): string {
  const title = hit.attrs?.titles_zh?.[0] ?? hit.attrs?.titles_en?.[0];
  if (!title) return ENTITY_UNPARSED;
  const type = hit.attrs?.media_type ?? "?";
  if (type === "tv") return `tv|${title}`;
  return `${type}|${title}|${hit.attrs?.year ?? "?"}`;
}

/**
 * 逐维度的通过判定（维度未激活即通过）。过滤与分面计数共用这一份逻辑：
 * matchesFilters 要求全部维度通过；计数时则需要知道某条结果具体挂在哪个维度上
 * （见 aggregateFacets 的自排除计数），拆成表驱动两边才不会出现口径不一致。
 */
const FILTER_DIMENSIONS: { dim: FilterDim; pass: (hit: TorrentHit, f: Filters) => boolean }[] = [
  {
    dim: "resolution",
    pass: (hit, f) =>
      !f.resolution.size || (!!hit.attrs?.resolution && f.resolution.has(hit.attrs.resolution)),
  },
  { dim: "site", pass: (hit, f) => !f.site.size || f.site.has(hit.site_id) },
  {
    dim: "year",
    pass: (hit, f) => !f.year.size || (hit.attrs?.year != null && f.year.has(hit.attrs.year)),
  },
  {
    dim: "season",
    pass: (hit, f) => !f.season.size || (hit.attrs?.seasons ?? []).some((s) => f.season.has(s)),
  },
  {
    dim: "episode",
    // 全集包（complete）视为包含任意一集——它没逐集列出但语义上都有
    pass: (hit, f) =>
      !f.episode.size ||
      (hit.attrs?.episodes ?? []).some((e) => f.episode.has(e)) ||
      hit.attrs?.complete === true,
  },
  {
    dim: "source",
    pass: (hit, f) => {
      if (!f.source.size) return true;
      const a = hit.attrs;
      const bySource = a?.media_source ? f.source.has(a.media_source) : false;
      const byRemux = f.source.has("Remux") && a?.remux === true;
      return bySource || byRemux;
    },
  },
  {
    dim: "platform",
    pass: (hit, f) =>
      !f.platform.size || (hit.attrs?.platforms ?? []).some((v) => f.platform.has(v)),
  },
  {
    dim: "codec",
    pass: (hit, f) =>
      !f.codec.size || (!!hit.attrs?.video_codec && f.codec.has(hit.attrs.video_codec)),
  },
  { dim: "hdr", pass: (hit, f) => !f.hdr.size || (hit.attrs?.hdr ?? []).some((v) => f.hdr.has(v)) },
  {
    dim: "audio",
    pass: (hit, f) => !f.audio.size || (hit.attrs?.audio ?? []).some((v) => f.audio.has(v)),
  },
  {
    dim: "subtitle",
    // BCP 47 前缀语义与订阅选种规则一致：勾 "zh" 命中 zh/zh-Hans/zh-Hant，
    // 勾 "zh-Hans" 只命中简体（泛称"中字"资源不算简体）
    pass: (hit, f) =>
      !f.subtitle.size ||
      (hit.attrs?.subtitle_languages ?? []).some((v) =>
        f.subtitle.has(v) ||
        [...f.subtitle].some((sel) => v.startsWith(`${sel}-`)),
      ),
  },
  {
    dim: "group",
    pass: (hit, f) =>
      !f.group.size || (!!hit.attrs?.release_group && f.group.has(hit.attrs.release_group)),
  },
];

function matchesFilters(hit: TorrentHit, f: Filters): boolean {
  return FILTER_DIMENSIONS.every((d) => d.pass(hit, f));
}

/* —— 聚合：从当前结果集统计各维度可选值与计数 —— */

interface FacetValue {
  value: string;
  count: number;
}

/** 数值型枚举维度（季/集/年份）的可选值与命中计数。 */
interface NumericFacetValue {
  value: number;
  count: number;
}

interface Facets {
  resolution: FacetValue[];
  years: NumericFacetValue[]; // 降序
  seasons: NumericFacetValue[]; // 升序，观测到多少列多少
  episodes: NumericFacetValue[];
  source: FacetValue[];
  platform: FacetValue[];
  codec: FacetValue[];
  hdr: FacetValue[];
  audio: FacetValue[];
  subtitles: FacetValue[];
  groups: FacetValue[];
  /** 站点维度按 site_id 计数（chip 列表来自站点搜索状态，这里只供数字）。 */
  sites: Map<string, number>;
}

/** 各维度的值→命中数映射（一次遍历的原始计数，排序/截断在 aggregateFacets 里做）。 */
interface FacetMaps {
  resolution: Map<string, number>;
  source: Map<string, number>;
  platform: Map<string, number>;
  codec: Map<string, number>;
  hdr: Map<string, number>;
  audio: Map<string, number>;
  subtitles: Map<string, number>;
  groups: Map<string, number>;
  sites: Map<string, number>;
  years: Map<number, number>;
  seasons: Map<number, number>;
  episodes: Map<number, number>;
}

/**
 * 遍历结果集统计各维度计数。filters 为 null 时统计全量（决定 chip 的取值范围与
 * 展示顺序）；传入 filters 时做「自排除」计数——某条结果只有在通过了*其他所有*
 * 维度的筛选后，才计入某维度的数字。组内多选是"或"，所以本维度自身不设限，
 * 这样每个标签上的数字始终等于「选中它之后会看到的条数」。
 * 实现上按未通过的维度数分流：全通过 → 计入所有维度；只挂在一个维度 →
 * 只计入该维度（选中该维度里对应的值就能救回它）；挂两个以上 → 不计入任何维度。
 */
function collectFacetMaps(items: TorrentHit[], filters: Filters | null): FacetMaps {
  const maps: FacetMaps = {
    resolution: new Map(),
    source: new Map(),
    platform: new Map(),
    codec: new Map(),
    hdr: new Map(),
    audio: new Map(),
    subtitles: new Map(),
    groups: new Map(),
    sites: new Map(),
    years: new Map(),
    seasons: new Map(),
    episodes: new Map(),
  };
  const bump = (map: Map<string, number>, key: string) =>
    map.set(key, (map.get(key) ?? 0) + 1);
  const bumpNum = (map: Map<number, number>, key: number) =>
    map.set(key, (map.get(key) ?? 0) + 1);

  for (const hit of items) {
    // only 非空 = 这条结果只挂在该维度上，仅计入它；全通过时保持 null（计入所有维度）
    let only: FilterDim | null = null;
    if (filters) {
      // 手写循环而非 filter()：这里在每条结果上执行，千条结果 × 每批流式
      // 重算,避免每条都分配一个临时数组;失败超过 1 个维度即可提前退出
      let failedCount = 0;
      for (const d of FILTER_DIMENSIONS) {
        if (d.pass(hit, filters)) continue;
        failedCount += 1;
        if (failedCount > 1) break;
        only = d.dim;
      }
      if (failedCount > 1) continue;
      if (failedCount === 0) only = null;
    }
    const want = (dim: FilterDim) => only === null || only === dim;

    if (want("site")) bump(maps.sites, hit.site_id);
    const a = hit.attrs;
    if (!a) continue;
    if (want("year") && a.year !== null) bumpNum(maps.years, a.year);
    // 季/集：一个种子可能覆盖多季/多集（S01-S05 / E01-E06），逐值计数
    if (want("season")) for (const s of a.seasons) bumpNum(maps.seasons, s);
    if (want("episode")) for (const e of a.episodes) bumpNum(maps.episodes, e);
    if (want("resolution") && a.resolution) bump(maps.resolution, a.resolution);
    if (want("source")) {
      if (a.media_source) bump(maps.source, a.media_source);
      if (a.remux) bump(maps.source, "Remux");
    }
    if (want("platform")) for (const v of a.platforms ?? []) bump(maps.platform, v);
    if (want("codec") && a.video_codec) bump(maps.codec, a.video_codec);
    if (want("hdr")) for (const v of a.hdr) bump(maps.hdr, v);
    if (want("audio")) for (const v of a.audio) bump(maps.audio, v);
    if (want("subtitle")) {
      {
        // 分面计数与前缀筛选语义对齐："中文（不限简繁）"的计数要涵盖
        // 声明了 zh-Hans/zh-Hant 的资源（每条资源对每个分面键至多计一次）
        const langs = a.subtitle_languages ?? [];
        const keys = new Set(langs);
        if (langs.some((v) => v.startsWith("zh-"))) keys.add("zh");
        for (const v of keys) bump(maps.subtitles, v);
      }
    }
    if (want("group") && a.release_group) bump(maps.groups, a.release_group);
  }
  return maps;
}

function aggregateFacets(items: TorrentHit[], filters: Filters): Facets {
  // 全量计数定「有哪些 chip、按什么顺序排」——筛选变化时 chip 不增删、不换位，
  // 已选中的值也不会因为计数归零而消失（否则没法取消勾选）；数字才跟着筛选走。
  const full = collectFacetMaps(items, null);
  const counts = hasActiveFilters(filters) ? collectFacetMaps(items, filters) : full;

  const toSorted = (key: keyof FacetMaps & string, cap: number): FacetValue[] =>
    [...(full[key] as Map<string, number>).entries()]
      .sort((x, y) => y[1] - x[1] || x[0].localeCompare(y[0]))
      .slice(0, cap)
      .map(([value]) => ({
        value,
        count: (counts[key] as Map<string, number>).get(value) ?? 0,
      }));
  const toNumeric = (key: "years" | "seasons" | "episodes", order: 1 | -1): NumericFacetValue[] =>
    [...full[key].entries()]
      .sort((x, y) => (x[0] - y[0]) * order)
      .map(([value]) => ({ value, count: counts[key].get(value) ?? 0 }));

  return {
    // 分辨率是唯一的常驻 chips 维度，上限收紧防止挤爆一行；其余在弹层里，可放宽
    resolution: toSorted("resolution", 8),
    years: toNumeric("years", -1),
    seasons: toNumeric("seasons", 1),
    episodes: toNumeric("episodes", 1),
    source: toSorted("source", 50),
    platform: toSorted("platform", 50),
    codec: toSorted("codec", 50),
    hdr: toSorted("hdr", 50),
    audio: toSorted("audio", 50),
    subtitles: toSorted("subtitles", 50),
    groups: toSorted("groups", 50),
    sites: counts.sites,
  };
}

/* —— 作品聚合：分组视图的组头元数据 —— */

interface EntityGroup {
  key: string;
  /** 中文主名 / 外文主名：组头展示用，组内首个观测到的非空值 */
  nameZh: string | null;
  nameEn: string | null;
  year: number | null;
  mediaType: string | null;
  /** 题材轴（动漫/纪录片…），组内首个观测值 */
  contentType: string | null;
}

/**
 * 从全量结果收集各作品的组头元数据（键 → 名称/年份/类型）。
 * 组内字段取首个非空观测值：同组种子的解析结果一致性很高，缺失的由后来者补齐。
 */
function collectEntities(items: TorrentHit[]): Map<string, EntityGroup> {
  const groups = new Map<string, EntityGroup>();
  for (const hit of items) {
    const key = entityKeyOf(hit);
    if (key === ENTITY_UNPARSED) continue;
    const a = hit.attrs;
    const g = groups.get(key);
    if (g) {
      g.nameZh ??= a?.titles_zh?.[0] ?? null;
      g.nameEn ??= a?.titles_en?.[0] ?? null;
      g.year ??= a?.year ?? null;
      g.contentType ??= a?.content_type ?? null;
    } else {
      groups.set(key, {
        key,
        nameZh: a?.titles_zh?.[0] ?? null,
        nameEn: a?.titles_en?.[0] ?? null,
        year: a?.year ?? null,
        mediaType: a?.media_type ?? null,
        contentType: a?.content_type ?? null,
      });
    }
  }
  return groups;
}

export function SearchResults({
  query,
  fresh: freshOnMount = false,
  onResearch,
  grabForSubscriptionId,
  replaceFileId,
  replaceTitle,
  replaceUnit,
  replaceReturnTo,
}: SearchResultsProps) {
  const locale = useLocale();
  const t = useTranslations();
  // 保存位置记忆只对能一键下载的超管有意义：成员的落点弹窗不读写记忆（后端也只
  // 为超管记），记忆判失效还要拉下载器配置（超管接口），所以成员一律不拉
  const {
    canDirectDownload: pageCanDirectDownload,
    canGrabForSubscription,
    isAdmin: pageIsAdmin,
  } = usePermissions();
  // 银玻璃手机端：条件胶囊行 / 去掉关键词标题 / 站点详情走底部弹层（见文件头注释）
  const cinema = useLayout() === "cinema";
  const panelMobile = useIsMobile() && !cinema;
  const scrollRef = useScrollRestoration(
    `search:torrent:${query.keyword}:${(query.also ?? []).join("|")}:${query.scope.label ?? "all"}:${query.scope.categories.join(",")}:${query.scope.siteIds.join(",")}:${query.snapshotId ?? "live"}`,
  );
  const [phase, setPhase] = useState<Phase>("connecting");
  // 手动选种 / 单文件换源模式：拉一次订阅标题供横幅与按钮提示；单文件换源允许未订阅条目（id=0）
  const [grabTarget, setGrabTarget] = useState<GrabTargetInfo | null>(null);
  // 没有「手动选种」权限（订阅 + 资源搜索 + 一键下载）时不进入选种模式：
  // 上下文为空，「投给订阅」按钮与横幅都不出现
  useEffect(() => {
    if (!canGrabForSubscription) {
      setGrabTarget(null);
      return;
    }
    if (replaceFileId != null) {
      const subId = grabForSubscriptionId ?? 0;
      setGrabTarget({
        id: subId,
        title: replaceTitle || query.keyword,
        replaceFileId,
        replaceUnit,
        returnTo: replaceReturnTo,
      });
      if (subId > 0 && !replaceTitle) {
        let cancelled = false;
        getSubscription(subId)
          .then((d) => {
            if (!cancelled) {
              setGrabTarget((prev) => (prev ? { ...prev, title: d.media.title } : prev));
            }
          })
          .catch(() => undefined);
        return () => {
          cancelled = true;
        };
      }
      return;
    }
    if (!grabForSubscriptionId) {
      setGrabTarget(null);
      return;
    }
    let cancelled = false;
    getSubscription(grabForSubscriptionId)
      .then((d) => {
        if (!cancelled) setGrabTarget({ id: d.id, title: d.media.title });
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [
    canGrabForSubscription,
    grabForSubscriptionId,
    query.keyword,
    replaceFileId,
    replaceReturnTo,
    replaceTitle,
    replaceUnit,
  ]);
  const [fatalError, setFatalError] = useMessageState();
  // 结果按 site_result 事件到达顺序累加——快站先上屏，排序视图实时并入新结果
  const [items, setItems] = useState<TorrentHit[]>([]);
  const [siteProgress, setSiteProgress] = useState<SiteProgress[]>([]);
  // 整次搜索的总耗时（done 事件 / 快照回放），站点状态弹层的汇总行展示
  const [totalElapsedMs, setTotalElapsedMs] = useState<number | null>(null);
  // 实际同搜的词：以后端回显为准（URL 里的词经它去重后可能变少），标题旁写「另含」
  const [alsoSearched, setAlsoSearched] = useState<string[]>([]);
  // 快照预览态：非空 = 当前展示的是历史快照（值为快照生成时间，供提示条换算年龄）
  const [snapshotAt, setSnapshotAt] = useState<string | null>(null);
  const [filters, setFilters] = useState<Filters>(emptyFilters);
  // 排序偏好跨搜索保留（改排序不代表想对下一次搜索用别的排序）。
  // 初值优先取地址栏的 sort 参数（刷新 / 分享链接直达时恢复），否则默认做种数降序。
  // 本子树仅在登录确认后于客户端首次渲染（见 AuthGate 未登录返回 null），
  // 故可安全读取 window，不会有 SSR 水合不一致。
  const [sort, setSort] = useState<SortState>(readSortFromUrl);
  // 结果视图三选一：分组（默认）/ 列表（平铺种子）/ 图览。图览初值跟随本次搜索
  // 的范围——scope.posterMode 已由 parseSearchQuery 从地址栏 poster 参数解出，
  // 刷新时经这里自然恢复；平铺偏好走地址栏 view=list（见下方 URL 同步）。
  // 工具栏右侧的分段可随时切换，只影响展示，不写回任何设置。
  const [view, setView] = useState<ResultView>(() => initialView(query.scope.posterMode));

  // 分页（各站独立分页，后端 page 参数早已支持）：page = 已加载到第几页；
  // exhausted = 上一次「加载更多」全站都没有新结果，按钮就此收起
  const [page, setPage] = useState(1);
  const [loadingMore, setLoadingMore] = useState(false);
  const [exhausted, setExhausted] = useState(false);
  // 补充流（单站重试 / 加载更多）的中止句柄：新搜索发起时一并中止
  const auxAbortsRef = useRef<Set<AbortController>>(new Set());
  // fresh=1 只对挂载时的那次搜索生效：记下它对应的 query，dev 下 StrictMode 把搜索
  // effect 跑两遍（第一条流随即中止）时两遍都算 fresh，换了搜索就不再算
  const freshQueryRef = useRef(freshOnMount ? query : null);

  // 视图态（排序 / 展示视图）实时同步进地址栏：让「点一下就变」的操作也能刷新保留、分享还原。
  // 用原生 replaceState 而非 router.replace——只改地址不触发 Next 路由/useSearchParams 更新，
  // 因此不会误判为新搜索而重新发起流式请求；默认值（做种降序 / 分组视图）不写入，保持地址简洁。
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    if (sort.key === "seeders" && sort.dir === "desc") params.delete("sort");
    else params.set("sort", `${sort.key}:${sort.dir}`);
    if (view === "poster") params.set("poster", "1");
    else params.delete("poster");
    if (view === "list") params.set("view", "list");
    else params.delete("view");
    const qs = params.toString();
    window.history.replaceState(
      window.history.state,
      "",
      qs ? `${window.location.pathname}?${qs}` : window.location.pathname,
    );
  }, [sort, view]);

  // 查询（关键词/范围）变化即重新发起流式搜索；用 AbortController 中断上一条流，避免竞态。
  // 中断只是不再看：搜索在服务端后台跑完，同一个搜索再发起即接上它、从头回放（#920）。
  // 新搜索同时重置筛选条件——旧结果的筛选对新结果没有意义。
  // 依赖用 query 对象本身：app-shell 每次提交都会构造新对象，成员深比较无必要。
  useEffect(() => {
    const controller = new AbortController();
    setPhase("connecting");
    setFatalError(null);
    setItems([]);
    setSiteProgress([]);
    setTotalElapsedMs(null);
    setAlsoSearched([]);
    setSnapshotAt(null);
    setFilters(emptyFilters());
    setPage(1);
    setLoadingMore(false);
    setExhausted(false);
    // 上一轮搜索的补充流（单站重试/加载更多）随主流一起作废
    for (const aux of auxAbortsRef.current) aux.abort();
    auxAbortsRef.current.clear();
    // 图览跟随新搜索的范围预设；列表/分组是跨搜索保留的用户偏好（同排序），
    // 从图览预设离开时回到默认的分组视图
    setView((prev) =>
      query.scope.posterMode ? "poster" : prev === "poster" ? "group" : prev,
    );

    // 快照预览：不打扰任何站点，直接加载历史留存的结果集一次性上屏。
    // 站点状态（含逐站耗时/失败原因）从快照回放，过程面板/进度条自然不出现。
    if (query.snapshotId != null) {
      getTorrentSearchHistoryResults(query.snapshotId, { signal: controller.signal })
        .then((snap) => {
          setItems(snap.items);
          setSiteProgress(
            snap.sites.map((s) => ({
              site_id: s.site_id,
              site_name: s.site_name,
              phase: s.error ? "error" : "ok",
              count: s.count,
              error: s.error,
              error_key: s.error_key,
              error_params: s.error_params,
              elapsed_ms: s.elapsed_ms ?? null,
            })),
          );
          setTotalElapsedMs(snap.elapsed_ms ?? null);
          setAlsoSearched(snap.also_keywords ?? []);
          setSnapshotAt(snap.snapshot_at);
          setPhase("done");
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted) return;
          setPhase("error");
          setFatalError(
            err instanceof Error ? err.message : { key: "search.results.snapshotFailed" },
          );
        });
      return () => controller.abort();
    }

    const fresh = freshQueryRef.current === query;
    if (fresh) stripFreshFlag();

    // 用最新事件更新单个站点的进度
    const patchSite = (siteId: string, patch: Partial<SiteProgress>) =>
      setSiteProgress((prev) =>
        prev.map((s) => (s.site_id === siteId ? { ...s, ...patch } : s)),
      );

    streamSearchTorrents(
      { keyword: query.keyword, also: query.also, scope: query.scope, fresh },
      (event) => {
        switch (event.type) {
          case "start":
            setPhase("streaming");
            setAlsoSearched(event.data.also_keywords ?? []);
            setSiteProgress(
              event.data.sites.map((s) => ({
                ...s,
                phase: "searching",
                count: 0,
                error: null,
                elapsed_ms: null,
              })),
            );
            break;
          case "site_start":
            break; // 逐站进度由 start 事件建好的 siteProgress 承载，无需额外处理
          case "site_result": {
            const d = event.data;
            setItems((prev) => [...prev, ...d.items]);
            patchSite(d.site_id, { phase: "ok", count: d.count, elapsed_ms: d.elapsed_ms });
            break;
          }
          case "site_error": {
            const d = event.data;
            patchSite(d.site_id, { phase: "error", error: d.error, error_key: d.error_key, error_params: d.error_params, elapsed_ms: d.elapsed_ms });
            break;
          }
          case "done":
            setTotalElapsedMs(event.data.elapsed_ms);
            if (noMorePages(event.data.sites)) setExhausted(true);
            setPhase("done");
            break;
        }
      },
      { signal: controller.signal },
    ).catch((err: unknown) => {
      if (controller.signal.aborted) return; // 被新搜索中断，忽略
      setPhase("error");
      setFatalError(err instanceof Error ? err.message : { key: "search.results.failed" });
    });
    return () => controller.abort();
  }, [query, setFatalError]);

  /**
   * 单站重试（站点状态弹层的「重试」）：清掉该站旧结果，仅对它重发一次流。
   * 只搜当前第 1 页——重试的典型场景是修完 Cookie 回来验证，不必追平
   * 「加载更多」的页深。结果就地并入当前筛选/排序视图。
   */
  const retrySite = (siteId: string) => {
    setItems((prev) => prev.filter((h) => h.site_id !== siteId));
    setSiteProgress((prev) =>
      prev.map((s) =>
        s.site_id === siteId
          ? { ...s, phase: "searching", count: 0, error: null, error_key: null, error_params: null, elapsed_ms: null }
          : s,
      ),
    );
    const controller = new AbortController();
    auxAbortsRef.current.add(controller);
    streamSearchTorrents(
      // fresh：重试就是要重新打这个站（典型是修完 Cookie 回来验证），不能接上刚跑完的结果
      {
        keyword: query.keyword,
        also: query.also,
        scope: { ...query.scope, siteIds: [siteId] },
        fresh: true,
      },
      (event) => {
        if (event.type === "site_result") {
          const d = event.data;
          setItems((prev) => [...prev, ...d.items]);
          setSiteProgress((prev) =>
            prev.map((s) =>
              s.site_id === d.site_id
                ? { ...s, phase: "ok", count: d.count, error: null, error_key: null, error_params: null, elapsed_ms: d.elapsed_ms }
                : s,
            ),
          );
        } else if (event.type === "site_error") {
          const d = event.data;
          setSiteProgress((prev) =>
            prev.map((s) =>
              s.site_id === d.site_id
                ? { ...s, phase: "error", error: d.error, error_key: d.error_key, error_params: d.error_params, elapsed_ms: d.elapsed_ms }
                : s,
            ),
          );
        }
      },
      { signal: controller.signal },
    )
      .catch(() => {
        if (controller.signal.aborted) return;
        setSiteProgress((prev) =>
          prev.map((s) =>
            s.site_id === siteId && s.phase === "searching"
              ? { ...s, phase: "error", error: t("search.results.retryFailed"), error_key: "search.results.retryFailed", error_params: null }
              : s,
          ),
        );
      })
      .finally(() => auxAbortsRef.current.delete(controller));
  };

  /**
   * 加载更多（各站独立分页）：以 page+1 重发一次全范围流，新结果去重后追加。
   * 全部站点都没有带来新条目 → 视为到底，按钮收起。
   */
  const loadMore = () => {
    if (loadingMore || exhausted) return;
    const next = page + 1;
    setLoadingMore(true);
    const controller = new AbortController();
    auxAbortsRef.current.add(controller);
    let added = 0;
    let lastPage = false;
    streamSearchTorrents(
      { keyword: query.keyword, also: query.also, scope: query.scope, page: next },
      (event) => {
        if (event.type === "done") lastPage = noMorePages(event.data.sites);
        if (event.type !== "site_result") return;
        const d = event.data;
        setItems((prev) => {
          // 站点忽略 page 参数时会原样重发第一页，按 (站点, 种子) 去重兜住
          const seen = new Set(prev.map((h) => `${h.site_id}/${h.torrent_id}`));
          const fresh = d.items.filter((h) => !seen.has(`${h.site_id}/${h.torrent_id}`));
          added += fresh.length;
          return fresh.length > 0 ? [...prev, ...fresh] : prev;
        });
      },
      { signal: controller.signal },
    )
      .then(() => {
        if (controller.signal.aborted) return;
        setPage(next);
        if (added === 0 || lastPage) setExhausted(true);
      })
      .catch(() => undefined)
      .finally(() => {
        auxAbortsRef.current.delete(controller);
        setLoadingMore(false);
      });
  };

  const facets = useMemo(() => aggregateFacets(items, filters), [items, filters]);
  const entities = useMemo(() => collectEntities(items), [items]);
  const filtered = useMemo(
    () => items.filter((hit) => matchesFilters(hit, filters)),
    [items, filters],
  );
  const sorted = useMemo(() => {
    const dir = sort.dir === "asc" ? 1 : -1;
    // 先逐条算好排序向量再排序：比较函数里现算会在 N·logN 次比较中反复
    // 分配数组（千条结果约数万次），流式进结果期间每批都要全量重排，很可感
    const decorated = filtered.map((hit) => ({ hit, vector: sortVector(hit, sort.key) }));
    decorated.sort((x, y) => {
      for (let i = 0; i < x.vector.length; i++) {
        if (x.vector[i] !== y.vector[i]) return (x.vector[i] - y.vector[i]) * dir;
      }
      return 0;
    });
    return decorated.map((d) => d.hit);
  }, [filtered, sort]);

  // 智能排序键的动态注入：按全量结果（而非筛选后）的类型构成决定——
  // 剧集过半给「全集优先」，电影过半给「画质优先」，「免费优先」常驻。
  // 用全量口径可避免筛选把菜单项筛没导致选中项凭空消失。
  const smartSortKeys = useMemo(() => {
    let tv = 0;
    let movie = 0;
    for (const h of items) {
      if (h.attrs?.media_type === "tv") tv++;
      else if (h.attrs?.media_type === "movie") movie++;
    }
    const keys: SortKey[] = [];
    const typed = tv + movie;
    if (typed > 0 && tv >= typed / 2) keys.push("complete");
    if (typed > 0 && movie > typed / 2) keys.push("quality");
    keys.push("free");
    return keys;
  }, [items]);
  const filtering = hasActiveFilters(filters);

  // 已完成站点的状态视图：筛选弹层的「站点」组与条件回显只认已出结果的站点
  const settledStatuses: SiteSearchStatus[] = useMemo(
    () =>
      siteProgress
        .filter((s) => s.phase !== "searching")
        .map((s) => ({
          site_id: s.site_id,
          site_name: s.site_name,
          count: s.count,
          error: s.error,
              error_key: s.error_key,
              error_params: s.error_params,
          elapsed_ms: s.elapsed_ms,
        })),
    [siteProgress],
  );
  const settledCount = settledStatuses.length;
  const streaming = phase === "connecting" || phase === "streaming";
  const downloadTargetPrefs = useDownloadTargetPrefs(pageCanDirectDownload && pageIsAdmin);

  return (
    <GrabContext.Provider value={grabTarget}>
    <DownloadTargetPrefContext.Provider value={downloadTargetPrefs}>
    <SearchKeywordContext.Provider value={query.keyword}>
    <div className="relative flex h-full flex-col">
      {/* 手动选种横幅：从订阅详情页跳来时说明当前模式与退出方式。
          信息蓝走 --info-soft 系 token：银玻璃值 = 原 #6aa7ff 字面量（零变化），
          Netflix 主题整组收敛为白/灰（双主题拆色，见 globals.css token 注释） */}
      {grabTarget && (
        <div className={`page-inset-mx mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-[var(--info-soft)]/30 bg-[var(--info-soft)]/12 px-4 py-2.5 text-sub text-[var(--info-text)] backdrop-blur-sm`}>
          <span className="min-w-0">
            {grabTarget.replaceFileId != null
              ? t("search.results.replaceFile", {
                  title: grabTarget.title,
                  unit: grabTarget.replaceUnit ? ` ${grabTarget.replaceUnit}` : "",
                })
              : t("search.results.manualGrab", { title: grabTarget.title })}
          </span>
          {(grabTarget.returnTo || grabTarget.id > 0) && (
            <Link
              href={(grabTarget.returnTo ?? `/subscriptions/${grabTarget.id}`) as Route}
              className="ml-auto flex shrink-0 items-center gap-0.5 font-medium text-white/85 hover:underline"
            >
              <ChevronLeftIcon className="size-3.5" />
              {grabTarget.replaceFileId != null
                ? t("search.results.backItem")
                : t("search.results.backSubscription")}
            </Link>
          )}
        </div>
      )}
      {/* 顶部（常驻两行 + 按需一行）：
          状态行 = 搜索词/计数（左）+ 快照药丸/站点状态聚合 chip（右）
          工具栏 = 类型分段/分辨率（左）+ 筛选/排序/视图（右）
          条件回显行只在筛选激活时出现；流式期间再加一条 2px 进度线 */}
      {/* pt-4：上方还有 /search 页的垂直选项卡行（影视 | 站点资源），间距略收 */}
      <header className={`relative z-20 shrink-0 pb-3 pt-4 page-inset max-md:pt-3`}>
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
          {/* 银玻璃手机不重复关键词与范围：顶栏的关键词胶囊与范围菜单已写着 */}
          {!panelMobile && (
            <h1 className="text-on-image text-title-lg font-semibold tracking-[-0.01em] text-white">
              {/* 浏览模式（无关键词）标题落在动作上，具体范围由右边的分类药丸交代 */}
              {query.keyword ? `“${query.keyword}”` : t("search.results.latest")}
            </h1>
          )}
          {/* 详情页带来的同搜词（英文名/原名）：结果是几个词合并的，写明免得困惑 */}
          {alsoSearched.length > 0 && (
            <span
              title={t("search.results.alsoHint")}
              className="text-on-image min-w-0 truncate text-sub text-[rgba(243,245,249,0.6)]"
            >
              {t("search.results.also", { names: alsoSearched.join(" · ") })}
            </span>
          )}
          {!panelMobile && searchScopeLabel(query.scope, locale) && (
            <span className="rounded-full bg-black/30 px-2.5 py-0.5 text-caption text-[var(--accent)] backdrop-blur-sm">
              {searchScopeLabel(query.scope, locale)}
            </span>
          )}
          {phase === "streaming" && (
            <span className="text-on-image flex items-center gap-1.5 text-sub text-[rgba(243,245,249,0.75)]">
              <span className="size-1.5 animate-pulse rounded-full bg-[var(--accent)]" />
              {t("search.results.found", { count: items.length })}
            </span>
          )}
          {phase === "done" && (
            <span className="text-on-image text-sub text-[rgba(243,245,249,0.75)]">
              {filtering
                ? t("search.results.filteredCount", { filtered: filtered.length, count: items.length })
                : t("search.results.count", { count: items.length })}
            </span>
          )}

          {/* 右侧状态组：快照年龄 + 重搜、站点状态聚合（点开看逐站详情） */}
          <div className="ml-auto flex items-center gap-2">
            {snapshotAt && phase === "done" && (
              <>
                <span
                  title={t("search.results.snapshotHint")}
                  className="flex items-center gap-1.5 rounded-full border border-[var(--info-soft)]/30 bg-[var(--info-soft)]/12 px-2.5 py-1 text-caption text-[var(--info-text)] backdrop-blur-sm"
                >
                  <svg
                    viewBox="0 0 24 24"
                    className="size-[13px] shrink-0"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth={1.8}
                    strokeLinecap="round"
                    aria-hidden="true"
                  >
                    <circle cx="12" cy="12" r="8.5" />
                    <path d="M12 7.5V12l3 2" />
                  </svg>
                  {t("search.results.snapshotAge", { time: formatRelativeTime(snapshotAt, locale) })}
                </span>
                {onResearch && (
                  <button
                    type="button"
                    onClick={() => onResearch(query.keyword, query.scope, query.also)}
                    className="btn-accent rounded-full px-2.5 py-1 text-caption font-medium"
                  >
                    {t("search.results.research")}
                  </button>
                )}
              </>
            )}
            {panelMobile && siteProgress.length > 0 && (
              <ViewModeMenu view={view} onChange={setView} />
            )}
            <SiteStatusSummary
              sites={siteProgress}
              streaming={streaming}
              onRetrySite={snapshotAt ? undefined : retrySite}
              totalElapsedMs={totalElapsedMs}
              asSheet={panelMobile}
            />
          </div>
        </div>
        {phase === "done" && siteProgress.length === 0 && !snapshotAt && (
          <p className="text-on-image mt-2 text-sub text-[rgba(243,245,249,0.7)]">
            {t("search.results.noSites")}
          </p>
        )}
        {siteProgress.length > 0 && panelMobile && (
          <ConditionChips
            sites={settledStatuses}
            facets={facets}
            filters={filters}
            onChange={setFilters}
            sort={sort}
            smartSortKeys={smartSortKeys}
            onSortChange={setSort}
          />
        )}
        {siteProgress.length > 0 && !panelMobile && (
          <>
            <FilterToolbar
              sites={settledStatuses}
              facets={facets}
              filters={filters}
              onChange={setFilters}
              sort={sort}
              smartSortKeys={smartSortKeys}
              onSortChange={setSort}
              resultCount={filtered.length}
              view={view}
              onViewChange={setView}
            />
            <AppliedChips
              sites={settledStatuses}
              filters={filters}
              onChange={setFilters}
            />
          </>
        )}
        {streaming && (
          <SearchProgressBar settled={settledCount} total={siteProgress.length} />
        )}
      </header>

      {/* 主体：结果随 site_result 事件渐进出现，首批结果到达前保持骨架屏 */}
      <div
        ref={scrollRef}
        className={`scroll-thin scroll-safe relative z-0 min-h-0 flex-1 overflow-y-auto pb-6 page-inset`}
      >
        {streaming && items.length === 0 && (
          <SkeletonList siteCount={siteProgress.length} />
        )}
        {phase === "error" && (
          <EmptyHint title={t("search.results.errorTitle")} hint={fatalError ?? t("search.results.failed")} />
        )}
        {sorted.length > 0 ? (
          view === "poster" ? (
            <PosterResults hits={sorted} />
          ) : view === "group" && entities.size >= 2 ? (
            // 分组视图且识别出至少两部作品：按作品分组（组头 = 片名中英文 + 年份）
            <GroupedResults hits={sorted} entities={entities} />
          ) : (
            // 列表视图；分组视图下单作品/全未识别时也退回平铺
            <ul className="space-y-2">
              {sorted.map((hit) => (
                <TorrentRow
                  key={`${hit.site_id}:${hit.torrent_id}`}
                  hit={hit}
                  showRawTitles={view === "list"}
                />
              ))}
            </ul>
          )
        ) : items.length ? (
          <EmptyHint
            title={t("search.results.filteredEmpty")}
            hint={t("search.results.relaxFilters")}
          />
        ) : phase === "done" ? (
          <EmptyHint
            title={t("search.results.empty")}
            hint={
              query.keyword
                ? t("search.results.tryKeyword")
                : t("search.results.tryCategory")
            }
          />
        ) : null}

        {/* 加载更多：各站独立分页取下一页；快照回放没有"更深的页"可取，不出现 */}
        {phase === "done" && !snapshotAt && items.length > 0 && !exhausted && (
          <div className="mt-4 flex justify-center">
            <button
              type="button"
              disabled={loadingMore}
              onClick={loadMore}
              className="btn-glass px-5 py-2 text-sub font-medium disabled:opacity-50"
            >
              {loadingMore ? t("search.results.loading") : t("search.results.loadPage", { page: page + 1 })}
            </button>
          </div>
        )}
        {phase === "done" && exhausted && items.length > 0 && (
          <p className="mt-4 text-center text-caption text-[var(--text-faint)]">
            {t("search.results.allPages", { count: page })}
          </p>
        )}
      </div>

    </div>
    </SearchKeywordContext.Provider>
    </DownloadTargetPrefContext.Provider>
    </GrabContext.Provider>
  );
}

/* —— 通用小件 —— */

const CHIP_ACTIVE_CLS =
  "border-white/[0.2] bg-white/[0.14] text-[var(--text)] shadow-[inset_0_1px_0_rgba(255,255,255,0.1)]";
const CHIP_IDLE_CLS =
  "border-white/[0.08] bg-white/[0.035] text-[var(--text-muted)] hover:border-white/[0.15] hover:bg-white/[0.07] hover:text-[var(--text)]";
const SEGMENT_ACTIVE_CLS =
  "bg-white/[0.14] font-medium text-[var(--text)] shadow-[inset_0_1px_0_rgba(255,255,255,0.1)]";
const SEGMENT_IDLE_CLS =
  "text-[var(--text-muted)] hover:bg-white/[0.05] hover:text-[var(--text)]";

/** 可切换的筛选 chip（带命中计数）。 */
function FacetChip({
  label,
  count,
  active,
  onToggle,
}: {
  label: string;
  count: number;
  active: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-pressed={active}
      className={`h-7 rounded-full border px-2.5 text-caption transition-all ${active ? CHIP_ACTIVE_CLS : CHIP_IDLE_CLS}`}
    >
      {label}
      <span className="tnum ml-1 opacity-60">{count}</span>
    </button>
  );
}

/** 在 Set 型筛选维度上切换一个值（不可变更新）。 */
function toggleIn<T>(set: Set<T>, value: T): Set<T> {
  const next = new Set(set);
  if (next.has(value)) next.delete(value);
  else next.add(value);
  return next;
}

/* —— 作品分组视图 —— */

/** 组内默认展示的版本数上限；超出折叠成「展开其余 N 个版本」。 */
const GROUP_ROW_CAP = 4;

/**
 * 按作品分组的结果视图（识别出 ≥2 部作品时替代平铺，见调用处开关）。
 *
 * 分组顺序 = 按当前排序遍历结果时各作品的「首次出现」序——排序取做种数降序时，
 * 头部组自然是含最热种子的作品，全局排序的语义不丢；组内行序同理天然有序。
 * 未识别桶（解析不出片名）固定沉底，组内按原始种子名平铺。
 * 组头可点击折叠；组内超过 GROUP_ROW_CAP 条时余量收起，按需展开。
 */
function GroupedResults({
  hits,
  entities,
}: {
  hits: TorrentHit[];
  entities: Map<string, EntityGroup>;
}) {
  const t = useTranslations();
  // 折叠/展开状态按组键记忆：筛选与排序变化不清空；新搜索时组件整体重挂载自然重置
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const [uncapped, setUncapped] = useState<Set<string>>(() => new Set());

  // 分桶按 hits 缓存：折叠/展开等本地状态变化不必重新遍历全量结果
  const buckets = useMemo(() => {
    const buckets: { key: string; rows: TorrentHit[] }[] = [];
    const indexOf = new Map<string, number>();
    for (const hit of hits) {
      const key = entityKeyOf(hit);
      const i = indexOf.get(key);
      if (i === undefined) {
        indexOf.set(key, buckets.length);
        buckets.push({ key, rows: [hit] });
      } else {
        buckets[i].rows.push(hit);
      }
    }
    const unparsedAt = indexOf.get(ENTITY_UNPARSED);
    if (unparsedAt !== undefined && unparsedAt !== buckets.length - 1) {
      const [u] = buckets.splice(unparsedAt, 1);
      buckets.push(u);
    }
    return buckets;
  }, [hits]);

  return (
    <div className="space-y-4">
      {buckets.map(({ key, rows }) => {
        const meta = entities.get(key);
        const open = !collapsed.has(key);
        const showAll = uncapped.has(key) || rows.length <= GROUP_ROW_CAP;
        const shown = showAll ? rows : rows.slice(0, GROUP_ROW_CAP);
        return (
          <section key={key}>
            <GroupHeader
              meta={meta ?? null}
              rows={rows}
              open={open}
              onToggle={() => setCollapsed((prev) => toggleIn(prev, key))}
            />
            {open && (
              <>
                <ul className="mt-2 space-y-2 pl-4">
                  {shown.map((hit) => (
                    <TorrentRow key={`${hit.site_id}:${hit.torrent_id}`} hit={hit} grouped />
                  ))}
                </ul>
                {!showAll && (
                  <button
                    type="button"
                    onClick={() => setUncapped((prev) => toggleIn(prev, key))}
                    className="ml-4 mt-2 px-1 py-0.5 text-sub text-[var(--accent-2)] transition-colors hover:text-[var(--text)]"
                  >
                    {t("search.group.expand", { count: rows.length - GROUP_ROW_CAP })}
                  </button>
                )}
              </>
            )}
          </section>
        );
      })}
    </div>
  );
}

/** 组头：片名中英文 + 年份/类型/题材 + 组内聚合徽标（版本数、最高分辨率、免费数）。 */
function GroupHeader({
  meta,
  rows,
  open,
  onToggle,
}: {
  meta: EntityGroup | null;
  rows: TorrentHit[];
  open: boolean;
  onToggle: () => void;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const unparsed = meta === null;
  const freeCount = rows.filter((h) => h.free || h.download_volume_factor === 0).length;
  const topRes = maxResolution(rows);
  // 组内存在明确标注全集的资源（"全N集"/COMPLETE）——不切排序也能一眼看到
  // 哪部剧能一包带走；季包不算（连载中的整季包不等于全集）
  const hasCompletePack = rows.some((h) => h.attrs?.complete === true);
  const info = unparsed
    ? t("search.group.rawNames")
    : [
        meta.year,
        meta.mediaType && t(MEDIA_TYPE_LABEL[meta.mediaType]),
        meta.contentType && t(CONTENT_TYPE_LABEL[meta.contentType]),
      ]
        .filter(Boolean)
        .join(" · ");
  const header = (
    // solid-card：Netflix 换皮钩子接管描边/实底/投影/blur（银玻璃零变化），
    // 行卡圆角与 hover 形态照旧留给调用点
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      className={`solid-card flex w-full items-center gap-3 rounded-2xl border border-white/[0.09] bg-white/[0.045] px-4 py-2.5 text-left backdrop-blur-xl transition-colors hover:border-white/[0.16] hover:bg-white/[0.07] ${locale !== "zh-Hans" ? "max-sm:flex-wrap max-sm:gap-y-2" : ""}`}
    >
      <span
        className={`shrink-0 text-micro text-[var(--text-faint)] transition-transform ${open ? "rotate-90" : ""}`}
      >
        ▶
      </span>
      <span className={`min-w-0 flex-1 truncate ${locale !== "zh-Hans" ? "max-sm:basis-[calc(100%-2rem)]" : ""}`}>
        <span className="text-body font-semibold text-[var(--text)]">
          {unparsed ? t("search.group.unidentified") : (meta.nameZh ?? meta.nameEn)}
        </span>
        {!unparsed && meta.nameZh && meta.nameEn && (
          <span className="ml-2 text-sub text-[var(--text-muted)]">{meta.nameEn}</span>
        )}
        {info && (
          <span className="tnum ml-2 text-sub text-[var(--text-faint)]">{info}</span>
        )}
      </span>
      <span className={`flex shrink-0 items-center gap-1.5 ${locale !== "zh-Hans" ? "max-sm:ml-6 max-sm:w-[calc(100%-1.5rem)] max-sm:shrink max-sm:flex-wrap" : ""}`}>
        <span className="tnum rounded-md bg-white/[0.05] px-1.5 py-0.5 text-micro text-[var(--text-muted)]">
          {t("search.group.versions", { count: rows.length })}
        </span>
        {topRes && (
          <span className="rounded-md bg-white/[0.05] px-1.5 py-0.5 text-micro text-[var(--accent-2)]">
            {t("search.group.highest", { resolution: topRes })}
          </span>
        )}
        {hasCompletePack && <span className={COMPLETE_BADGE_CLS}>{t("search.group.completePack")}</span>}
        {freeCount > 0 && (
          <span className="tnum rounded-md bg-[var(--ok)]/15 px-1.5 py-0.5 text-micro font-semibold text-[#79d193]">
            {t("search.group.free", { count: freeCount })}
          </span>
        )}
      </span>
    </button>
  );
  // 悬停组头直接浮出 PT 站原始标题（主标题 + 中文副标题），不做任何加工——
  // 组头是解析结果，原始串在这里对照；取组内当前排序的第一条为代表
  const sample = rows[0];
  if (unparsed || !sample || (!sample.title && !sample.subtitle)) return header;
  return (
    <Tooltip
      placement="top-start"
      content={
        <div className="space-y-1">
          {sample.title && <p>{sample.title}</p>}
          {sample.subtitle && <p className="text-[var(--text-muted)]">{sample.subtitle}</p>}
        </div>
      }
    >
      {header}
    </Tooltip>
  );
}

/** 组内最高分辨率（按数字位比较，2160p > 1080p > 720p），无解析值返回 null。 */
function maxResolution(rows: TorrentHit[]): string | null {
  let best: string | null = null;
  let bestNum = -1;
  for (const hit of rows) {
    const res = hit.attrs?.resolution;
    if (!res) continue;
    const num = parseInt(res, 10);
    if (Number.isFinite(num) && num > bestNum) {
      bestNum = num;
      best = res;
    }
  }
  return best;
}

/* —— 第一层：常驻工具栏 —— */

function FilterToolbar({
  sites,
  facets,
  filters,
  onChange,
  sort,
  smartSortKeys,
  onSortChange,
  resultCount,
  view,
  onViewChange,
}: {
  sites: SiteSearchStatus[];
  facets: Facets;
  filters: Filters;
  onChange: (f: Filters) => void;
  sort: SortState;
  smartSortKeys: SortKey[];
  onSortChange: (s: SortState) => void;
  resultCount: number;
  view: ResultView;
  onViewChange: (v: ResultView) => void;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const [sheetOpen, setSheetOpen] = useState(false);
  const sheetRef = useRef<HTMLDivElement>(null);
  useDismiss(sheetRef, () => setSheetOpen(false), sheetOpen);
  const badge = sheetSelectionCount(filters);
  // 当前选中的智能键即使不在注入列表里（URL 还原/上次搜索的偏好残留）也要
  // 保留其选项，否则 select 会显示空白
  const smartOptions = smartSortOptions(locale).filter(
    (o) => smartSortKeys.includes(o.key) || o.key === sort.key,
  );

  return (
    // solid-popover：筛选工具条按浮层材质挂钩子（银玻璃零变化），inset 白
    // 高光在 Netflix 主题随钩子 box-shadow 覆盖自然消失
    <div className="solid-popover mt-3 flex flex-wrap items-center gap-3 rounded-2xl border border-white/[0.07] bg-black/[0.14] p-2.5 shadow-[inset_0_1px_0_rgba(255,255,255,0.04)] backdrop-blur-xl">
      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
        {/* 排序：高频操作，置于工具栏最前（键与方向合并成一颗胶囊） */}
        <SortDropdown sort={sort} smartOptions={smartOptions} onChange={onSortChange} />

        {/* 分辨率：最高频的筛选维度，直接平铺 chips；只放命中最多的前 3 个
            （聚合已按计数降序），长尾分辨率进「筛选」弹层 */}
        {facets.resolution.slice(0, 3).map(({ value, count }, i) => (
        <span key={value} className={i >= 2 ? "max-md:hidden" : undefined}>
        <FacetChip
          label={value}
          count={count}
          active={filters.resolution.has(value)}
          onToggle={() =>
            onChange({ ...filters, resolution: toggleIn(filters.resolution, value) })
          }
        />
        </span>
        ))}

        {/* 高频维度前置成单维度下拉（按重要性排：年份/季/压制组——年份直接
            区分同名不同作；站点属于来源信息，离下载决策远，留在「筛选」弹层）。
            只有可选值 ≥2（即真有区分度）才出现：搜具体片名时维度往往只剩单值，
            下拉毫无决策价值，隐去让工具栏随结果复杂度自适应收缩。
            全维度组合仍走右侧「筛选」弹层，两边共享同一份筛选状态 */}
        <div className="flex items-center gap-2 max-md:hidden">
        {facets.years.length >= 2 && (
          <FacetDropdown
            label={t("search.filters.year")}
            options={facets.years.map((y) => ({
              value: y.value,
              label: String(y.value),
              count: y.count,
            }))}
            active={filters.year}
            onToggle={(v) => onChange({ ...filters, year: toggleIn(filters.year, v) })}
          />
        )}
        {facets.seasons.length >= 2 && (
          <FacetDropdown
            label={t("search.filters.season")}
            options={facets.seasons.map((s) => ({
              value: s.value,
              label: t("search.filters.seasonValue", { value: s.value }),
              count: s.count,
            }))}
            active={filters.season}
            onToggle={(v) => onChange({ ...filters, season: toggleIn(filters.season, v) })}
          />
        )}
        {facets.groups.length >= 2 && (
          <FacetDropdown
            label={t("search.filters.group")}
            options={facets.groups.map((g) => ({
              value: g.value,
              label: g.value,
              count: g.count,
            }))}
            active={filters.group}
            onToggle={(v) => onChange({ ...filters, group: toggleIn(filters.group, v) })}
          />
        )}
        </div>
      </div>

      {/* 右侧：视图切换（分组/列表/图览）+ 筛选弹层入口（最后） */}
      <div className="relative ml-auto flex flex-wrap items-center justify-end gap-1.5">
        {/* 视图分段切换：只切换当次搜索的展示方式，图览的长期默认值在自定义分类里
            设置。纯图标 + tooltip：设置一次就不常动的偏好，不配占文字标签的宽度 */}
        <div className="flex items-center rounded-full border border-white/[0.08] bg-black/[0.16] p-0.5">
          {viewOptions(locale).map(({ v, label, Icon, hint }) => (
            <button
              key={v}
              type="button"
              aria-pressed={view === v}
              aria-label={label}
              title={hint}
              onClick={() => onViewChange(v)}
              className={`grid h-6 w-8 place-items-center rounded-full transition-all ${view === v ? SEGMENT_ACTIVE_CLS : SEGMENT_IDLE_CLS}`}
            >
              <Icon className="size-3.5" />
            </button>
          ))}
        </div>

        {/* 触发器与弹层同容器：useDismiss 以此为界判定「点外关闭」 */}
        <div ref={sheetRef} className="relative">
          <button
            type="button"
            onClick={() => setSheetOpen((v) => !v)}
            aria-expanded={sheetOpen}
            className={`flex h-7 items-center gap-1.5 rounded-full border px-3 text-caption transition-all ${
              badge > 0 ? CHIP_ACTIVE_CLS : CHIP_IDLE_CLS
            }`}
          >
            {t("search.filters.filter")}
            {badge > 0 && (
              <span className="tnum rounded-full bg-[var(--accent)]/25 px-1.5 text-micro">
                {badge}
              </span>
            )}
            <span className={`text-micro opacity-70 transition-transform ${sheetOpen ? "rotate-180" : ""}`}>▾</span>
          </button>

          {sheetOpen && (
            <FilterSheet
              sites={sites}
              facets={facets}
              filters={filters}
              onChange={onChange}
              resultCount={resultCount}
              onClose={() => setSheetOpen(false)}
            />
          )}
        </div>
      </div>
    </div>
  );
}

/* —— 第二层：筛选弹层 —— */

/**
 * 浮层退出交互：Esc 或点击 ref 区域（浮层+触发器）以外即关闭。
 * 不用全屏遮罩层实现"点外关闭"——工具栏容器带 backdrop-filter，是 fixed
 * 定位的包含块，遮罩会被困在容器内（只盖住工具栏、盖不住结果区，点结果区
 * 关不掉弹层，与 Modal 基座踩过的坑同源）；文档级 pointerdown 判定不受
 * 定位上下文影响，且点外关闭时点击还能落到目标元素上（少点一次）。
 */
function useDismiss(
  ref: React.RefObject<HTMLElement | null>,
  onClose: () => void,
  active = true,
) {
  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    const onDown = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    window.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onDown);
    };
  }, [ref, onClose, active]);
}

/**
 * 单维度筛选下拉（工具栏高频维度前置用）：点开小面板勾选即生效、点空白/Esc
 * 即收。多数筛选只碰 1-2 个维度，前置后不必进全维度的「筛选」大弹层——
 * 大弹层被收窄为重度组合场景的入口，二者共享同一份筛选状态。
 */
function FacetDropdown<T extends string | number>({
  label,
  options,
  active,
  onToggle,
}: {
  label: string;
  options: { value: T; label: string; count: number }[];
  active: Set<T>;
  onToggle: (value: T) => void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  useDismiss(rootRef, () => setOpen(false), open);
  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className={`flex h-7 items-center gap-1.5 rounded-full border px-3 text-caption transition-all ${
          active.size > 0 ? CHIP_ACTIVE_CLS : CHIP_IDLE_CLS
        }`}
      >
        {label}
        {active.size > 0 && (
          <span className="tnum rounded-full bg-[var(--accent)]/25 px-1.5 text-micro">
            {active.size}
          </span>
        )}
        <span className={`text-micro opacity-70 transition-transform ${open ? "rotate-180" : ""}`}>
          ▾
        </span>
      </button>
      {open && (
        <div className="solid-popover absolute left-0 top-full z-30 mt-2 max-h-[46dvh] w-max max-w-[420px] overflow-y-auto rounded-2xl border border-white/[0.12] bg-[rgba(14,16,22,0.96)] p-3 shadow-2xl backdrop-blur-2xl max-md:max-w-[calc(100vw-2rem)]">
          <div className="flex flex-wrap gap-1.5">
            {options.map((o) => (
              <FacetChip
                key={o.value}
                label={o.label}
                count={o.count}
                active={active.has(o.value)}
                onToggle={() => onToggle(o.value)}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * 排序胶囊：把「排序键 select + 独立方向按钮」合并成一个下拉。
 * 菜单里点新键 = 选中并重置为降序（所有键的直觉首选方向）；点当前键 = 翻转
 * 方向（表头排序惯例，菜单底部有文字提示）。胶囊标签实时显示「键名 + 箭头」。
 * 常规/智能两组，智能组按结果集类型动态注入（见 smartSortKeys）。
 */
function SortDropdown({
  sort,
  smartOptions,
  onChange,
}: {
  sort: SortState;
  smartOptions: { key: SortKey; label: string }[];
  onChange: (s: SortState) => void;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  useDismiss(rootRef, () => setOpen(false), open);
  const arrow = sort.dir === "desc" ? "↓" : "↑";
  const label =
    [...sortOptions(locale), ...smartSortOptions(locale)].find((o) => o.key === sort.key)?.label ?? sort.key;
  const pick = (key: SortKey) => {
    onChange(
      key === sort.key
        ? { key, dir: sort.dir === "desc" ? "asc" : "desc" }
        : { key, dir: "desc" },
    );
    setOpen(false);
  };
  const item = (o: { key: SortKey; label: string }) => (
    <button
      key={o.key}
      type="button"
      onClick={() => pick(o.key)}
      className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-caption transition-colors ${
        o.key === sort.key
          ? "bg-white/[0.09] text-[var(--text)]"
          : "text-[var(--text-muted)] hover:bg-white/[0.06] hover:text-[var(--text)]"
      }`}
    >
      {o.label}
      {o.key === sort.key && <span className="text-sub">{arrow}</span>}
    </button>
  );
  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-label={t("search.sort.accessible", { label, direction: sort.dir })}
        className={`flex h-7 items-center gap-1.5 rounded-full border px-3 text-caption transition-all ${CHIP_IDLE_CLS}`}
      >
        {label}
        <span className="text-sub">{arrow}</span>
        <span className={`text-micro opacity-70 transition-transform ${open ? "rotate-180" : ""}`}>
          ▾
        </span>
      </button>
      {open && (
        <div className="solid-popover absolute left-0 top-full z-30 mt-2 w-44 rounded-2xl border border-white/[0.12] bg-[rgba(14,16,22,0.96)] p-1.5 shadow-2xl backdrop-blur-2xl">
          <p className="px-2.5 pb-1 pt-1.5 text-micro text-[var(--text-faint)]">{t("search.sort.regular")}</p>
          {sortOptions(locale).map(item)}
          {smartOptions.length > 0 && (
            <>
              <p className="px-2.5 pb-1 pt-2 text-micro text-[var(--text-faint)]">{t("search.sort.smart")}</p>
              {smartOptions.map(item)}
            </>
          )}
          <p className="border-t border-white/[0.08] px-2.5 pb-1 pt-2 text-micro text-[var(--text-faint)]">
            {t("search.sort.directionHint")}
          </p>
        </div>
      )}
    </div>
  );
}

function SheetGroup({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="mb-1.5 text-caption font-medium text-[var(--text-faint)]">{title}</p>
      <div className="flex flex-wrap gap-1.5">{children}</div>
    </div>
  );
}

function FilterSheet({
  sites,
  facets,
  filters,
  onChange,
  resultCount,
  onClose,
}: {
  sites: SiteSearchStatus[];
  facets: Facets;
  filters: Filters;
  onChange: (f: Filters) => void;
  resultCount: number;
  onClose: () => void;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const toggle = (key: SheetKey, value: string | number) =>
    onChange({ ...filters, [key]: toggleIn(filters[key] as Set<string | number>, value) });

  const okSites = sites.filter((s) => !s.error);

  return (
    <>
      {/* 点外/Esc 关闭由 FilterToolbar 的 useDismiss 承担（触发器与弹层同容器） */}
      {/* 宽度收着点：右侧浮层少遮结果列表，让「选择即生效」的变化被看见 */}
      <div className="solid-popover absolute right-0 top-full z-30 mt-2 max-h-[60dvh] w-[480px] max-w-[82vw] overflow-y-auto rounded-2xl border border-white/[0.12] bg-[rgba(14,16,22,0.96)] p-4 shadow-2xl backdrop-blur-2xl">
        <div className="mb-4 flex items-center justify-between">
          <div className={locale !== "zh-Hans" ? "min-w-0 flex-1 pr-2" : undefined}>
            <p className="text-ui font-medium text-[var(--text)]">{t("search.filters.title")}</p>
            <p className="mt-0.5 text-caption text-[var(--text-faint)]">{t("search.filters.hint")}</p>
          </div>
          <button type="button" onClick={onClose} className={`grid size-7 place-items-center rounded-full border text-body ${CHIP_IDLE_CLS} ${locale !== "zh-Hans" ? "shrink-0" : ""}`} aria-label={t("search.filters.close")}>
            ×
          </button>
        </div>
        <div className="space-y-3.5">
          {okSites.length > 0 && (
            <SheetGroup title={t("search.filters.site")}>
              {okSites.map((s) => (
                <FacetChip
                  key={s.site_id}
                  label={s.site_name}
                  // 计数走分面统计而非站点原始结果数：跟随其他维度的筛选联动
                  count={facets.sites.get(s.site_id) ?? 0}
                  active={filters.site.has(s.site_id)}
                  onToggle={() => toggle("site", s.site_id)}
                />
              ))}
            </SheetGroup>
          )}
          {facets.years.length > 0 && (
            <SheetGroup title={t("search.filters.year")}>
              {facets.years.map((y) => (
                <FacetChip
                  key={y.value}
                  label={String(y.value)}
                  count={y.count}
                  active={filters.year.has(y.value)}
                  onToggle={() => toggle("year", y.value)}
                />
              ))}
            </SheetGroup>
          )}
          {facets.seasons.length > 0 && (
            <SheetGroup title={t("search.filters.season")}>
              {facets.seasons.map((s) => (
                <FacetChip
                  key={s.value}
                  label={t("search.filters.seasonValue", { value: s.value })}
                  count={s.count}
                  active={filters.season.has(s.value)}
                  onToggle={() => toggle("season", s.value)}
                />
              ))}
            </SheetGroup>
          )}
          {facets.episodes.length > 0 && (
            <SheetGroup title={t("search.filters.episode")}>
              {facets.episodes.map((ep) => (
                <FacetChip
                  key={ep.value}
                  label={t("search.filters.episodeValue", { value: ep.value })}
                  count={ep.count}
                  active={filters.episode.has(ep.value)}
                  onToggle={() => toggle("episode", ep.value)}
                />
              ))}
            </SheetGroup>
          )}
          {facets.source.length > 0 && (
            <SheetGroup title={t("search.filters.source")}>
              {facets.source.map((v) => (
                <FacetChip
                  key={v.value}
                  label={v.value}
                  count={v.count}
                  active={filters.source.has(v.value)}
                  onToggle={() => toggle("source", v.value)}
                />
              ))}
            </SheetGroup>
          )}
          {facets.platform.length > 0 && (
            <SheetGroup title={t("search.filters.platform")}>
              {facets.platform.map((v) => (
                <FacetChip
                  key={v.value}
                  label={platformLabel(v.value, locale)}
                  count={v.count}
                  active={filters.platform.has(v.value)}
                  onToggle={() => toggle("platform", v.value)}
                />
              ))}
            </SheetGroup>
          )}
          {facets.codec.length > 0 && (
            <SheetGroup title={t("search.filters.codec")}>
              {facets.codec.map((v) => (
                <FacetChip
                  key={v.value}
                  label={v.value}
                  count={v.count}
                  active={filters.codec.has(v.value)}
                  onToggle={() => toggle("codec", v.value)}
                />
              ))}
            </SheetGroup>
          )}
          {facets.hdr.length > 0 && (
            <SheetGroup title={t("search.filters.hdr")}>
              {facets.hdr.map((v) => (
                <FacetChip
                  key={v.value}
                  label={v.value}
                  count={v.count}
                  active={filters.hdr.has(v.value)}
                  onToggle={() => toggle("hdr", v.value)}
                />
              ))}
            </SheetGroup>
          )}
          {facets.audio.length > 0 && (
            <SheetGroup title={t("search.filters.audio")}>
              {facets.audio.map((v) => (
                <FacetChip
                  key={v.value}
                  label={v.value}
                  count={v.count}
                  active={filters.audio.has(v.value)}
                  onToggle={() => toggle("audio", v.value)}
                />
              ))}
            </SheetGroup>
          )}
          {facets.subtitles.length > 0 && (
            <SheetGroup title={t("search.filters.subtitle")}>
              {facets.subtitles.map((v) => (
                <FacetChip
                  key={v.value}
                  label={subtitleLanguageLabel(v.value, locale)}
                  count={v.count}
                  active={filters.subtitle.has(v.value)}
                  onToggle={() => toggle("subtitle", v.value)}
                />
              ))}
            </SheetGroup>
          )}
          {facets.groups.length > 0 && (
            <SheetGroup title={t("search.filters.group")}>
              {facets.groups.map((v) => (
                <FacetChip
                  key={v.value}
                  label={v.value}
                  count={v.count}
                  active={filters.group.has(v.value)}
                  onToggle={() => toggle("group", v.value)}
                />
              ))}
            </SheetGroup>
          )}
        </div>

        <div className="mt-4 flex items-center justify-between border-t border-white/[0.08] pt-3">
          <button
            type="button"
            onClick={() => onChange(emptyFilters())}
            className="btn-glass h-8 px-3 text-caption text-[var(--text-muted)]"
          >
            {t("search.filters.clear")}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="btn-accent h-8 rounded-full px-4 text-caption font-medium"
          >
            {t("search.filters.viewCount", { count: resultCount })}
          </button>
        </div>
      </div>
    </>
  );
}

/* —— 第三层：已应用条件回显行 —— */

function AppliedChips({
  sites,
  filters,
  onChange,
}: {
  sites: SiteSearchStatus[];
  filters: Filters;
  onChange: (f: Filters) => void;
}) {
  const locale = useLocale();
  const t = useTranslations();
  if (sheetSelectionCount(filters) === 0) return null;

  const siteName = (id: string) =>
    sites.find((s) => s.site_id === id)?.site_name ?? id;
  const labelOf = (key: SheetKey, value: string | number): string => {
    if (key === "site") return siteName(String(value));
    if (key === "season") return t("search.filters.seasonValue", { value });
    if (key === "episode") return t("search.filters.episodeValue", { value });
    if (key === "subtitle") return subtitleLanguageLabel(String(value), locale);
    return String(value);
  };

  const chips = SHEET_KEYS.flatMap((key) =>
    [...filters[key]].map((value) => ({ key, value })),
  );

  return (
    <div className="mt-2 flex flex-wrap items-center gap-1.5 px-1">
      <span className="text-caption text-[var(--text-faint)]">{t("search.filters.applied")}</span>
      {chips.map(({ key, value }) => (
        <button
          key={`${key}:${value}`}
          type="button"
          onClick={() =>
            onChange({ ...filters, [key]: toggleIn(filters[key] as Set<string | number>, value) })
          }
          className={`group flex h-6 items-center gap-1 rounded-full border px-2 text-caption transition-all hover:bg-white/[0.2] ${CHIP_ACTIVE_CLS}`}
        >
          {labelOf(key, value)}
          <span className="opacity-60 transition-opacity group-hover:opacity-100">×</span>
        </button>
      ))}
      <button
        type="button"
        onClick={() => onChange(emptyFilters())}
        className="ml-1 text-caption text-[var(--text-faint)] transition-colors hover:text-[var(--text)]"
      >
        {t("search.filters.clear")}
      </button>
    </div>
  );
}

/* —— 银玻璃手机端：条件胶囊行（取代上面三层） —— */

/** 条件胶囊行的维度顺序与标题（同 iOS TorrentFilterDim.allCases，与筛选弹层同口径）。 */
const CHIP_DIMS: { dim: FilterDim; title: AppMessageKey }[] = [
  { dim: "resolution", title: "search.filters.resolution" },
  { dim: "site", title: "search.filters.site" },
  { dim: "year", title: "search.filters.year" },
  { dim: "season", title: "search.filters.season" },
  { dim: "episode", title: "search.filters.episode" },
  { dim: "source", title: "search.filters.source" },
  { dim: "platform", title: "search.filters.platform" },
  { dim: "codec", title: "search.filters.codec" },
  { dim: "hdr", title: "search.filters.hdr" },
  { dim: "audio", title: "search.filters.audio" },
  { dim: "subtitle", title: "search.filters.subtitle" },
  { dim: "group", title: "search.filters.group" },
];

/** 某维度在当前结果里的可选值与计数；站点只列成功返回的站点（顺序同站点状态），同 iOS dimValues。 */
function dimOptions(
  dim: FilterDim,
  facets: Facets,
  okSites: SiteSearchStatus[],
): { value: string | number; count: number }[] {
  switch (dim) {
    case "resolution":
      return facets.resolution;
    case "site":
      return okSites.map((s) => ({ value: s.site_id, count: facets.sites.get(s.site_id) ?? 0 }));
    case "year":
      return facets.years;
    case "season":
      return facets.seasons;
    case "episode":
      return facets.episodes;
    case "source":
      return facets.source;
    case "platform":
      return facets.platform;
    case "codec":
      return facets.codec;
    case "hdr":
      return facets.hdr;
    case "audio":
      return facets.audio;
    case "subtitle":
      return facets.subtitles;
    case "group":
      return facets.groups;
  }
}

/** 取值的展示名（胶囊摘要与菜单项共用；与筛选弹层 / 条件回显行同一套叫法）。 */
function facetLabel(dim: FilterDim, value: string | number, siteName: (id: string) => string, locale: AppLocale): string {
  const t = appTranslator(locale);
  if (dim === "site") return siteName(String(value));
  if (dim === "season") return t("search.filters.seasonValue", { value });
  if (dim === "episode") return t("search.filters.episodeValue", { value });
  if (dim === "subtitle") return subtitleLanguageLabel(String(value), locale);
  if (dim === "platform") return platformLabel(String(value), locale);
  return String(value);
}

/** 玻璃条件胶囊的外观（与顶栏玻璃圆钮同一种材质）；启用态加粗、叠一层白。 */
const GLASS_CHIP_CLS =
  "flex h-[34px] shrink-0 items-center gap-1 rounded-full border px-3 text-sub backdrop-blur-md transition active:scale-[0.97]";
const GLASS_CHIP_IDLE_CLS =
  "border-white/[0.09] bg-black/30 text-[var(--text-muted)] data-[state=open]:bg-black/50";
const GLASS_CHIP_ACTIVE_CLS =
  "border-white/[0.2] bg-white/[0.16] font-semibold text-[var(--text)] data-[state=open]:bg-white/[0.22]";

/** 菜单项的公共类（menu-surface 里的行，与媒体库排序菜单同款）。 */
const MENU_ITEM_CLS =
  "glass-row nav-item flex cursor-pointer items-center justify-between gap-4 px-3 py-2 text-sub outline-none data-[highlighted]:!bg-[var(--glass-fill-hover)]";

/**
 * 横滑行里的 Radix 下拉：Radix 的 Trigger 在 pointerdown 就打开菜单，手指按在胶囊上横滑
 * 整排胶囊时会误开菜单。触屏改成「抬手成点击才开」：非鼠标的 pointerdown 先 preventDefault
 * （Radix 的处理随之跳过），click 再打开——横滑手势不产生 click。鼠标与键盘照旧由 Radix 处理。
 */
function useTouchSafeMenu() {
  const [open, setOpen] = useState(false);
  const touchRef = useRef(false);
  const triggerProps = {
    onPointerDown: (event: React.PointerEvent) => {
      touchRef.current = event.pointerType !== "mouse";
      if (touchRef.current) event.preventDefault();
    },
    onClick: () => {
      if (!touchRef.current) return;
      touchRef.current = false;
      setOpen(true);
    },
  };
  return { open, setOpen, triggerProps };
}

/**
 * 条件胶囊行（银玻璃手机端，对齐 iOS TorrentResultsView.conditionChips）。
 *
 * - 第一颗是排序，写当前键与方向；
 * - 其后按固定顺序列本次结果里出现过取值的维度，没有取值的不出（已选的例外，免得选中项凭空消失）；
 *   每颗点开是单维度菜单，选一项即生效并收起，已启用的高亮写出所选值、菜单末尾多「移除此条件」；
 * - 有筛选条件时，最左边钉一颗「✕ 清空」：在横滑容器外、不随胶囊滑走，条件再多也不用滑到末尾去找
 *   （排序不算筛选条件）。
 * 顺序固定、不按启用与否重排——改完一项胶囊原地变亮，手指下的东西不会跑位。
 * 横滑区域向两侧出血到屏幕边缘（page-inset-bleed），胶囊滑到屏幕边再消失，而不是在页边距处被一刀切掉。
 */
function ConditionChips({
  sites,
  facets,
  filters,
  onChange,
  sort,
  smartSortKeys,
  onSortChange,
}: {
  sites: SiteSearchStatus[];
  facets: Facets;
  filters: Filters;
  onChange: (f: Filters) => void;
  sort: SortState;
  smartSortKeys: SortKey[];
  onSortChange: (s: SortState) => void;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const okSites = sites.filter((s) => !s.error);
  const siteName = (id: string) => sites.find((s) => s.site_id === id)?.site_name ?? id;
  const clearing = hasActiveFilters(filters);
  const dims = chipDims(locale).filter(
    ({ dim }) => dimOptions(dim, facets, okSites).length > 0 || filters[dim].size > 0,
  );
  // 当前选中的智能键即使不在注入列表里（URL 还原的偏好残留）也要保留，同 FilterToolbar
  const smartOptions = smartSortOptions(locale).filter(
    (o) => smartSortKeys.includes(o.key) || o.key === sort.key,
  );

  return (
    <div className="page-inset-bleed mt-2 flex items-center">
      {clearing && (
        <div className="shrink-0 py-1 pl-[var(--page-inset)]">
          <button
            type="button"
            onClick={() => onChange(emptyFilters())}
            aria-label={t("search.filters.clearLabel")}
            className={`${GLASS_CHIP_CLS} ${GLASS_CHIP_IDLE_CLS}`}
          >
            <XIcon className="size-3.5" />
            {t("search.filters.clearShort")}
          </button>
        </div>
      )}
      <div
        className={`scroll-none flex min-w-0 flex-1 items-center gap-2 overflow-x-auto py-1 pr-[var(--page-inset)] ${
          clearing ? "pl-2" : "pl-[var(--page-inset)]"
        }`}
      >
        <SortChip sort={sort} smartOptions={smartOptions} onChange={onSortChange} />
        {dims.map(({ dim, title }) => (
          <FilterChip
            key={dim}
            title={title}
            options={dimOptions(dim, facets, okSites).map((o) => ({
              ...o,
              label: facetLabel(dim, o.value, siteName, locale),
            }))}
            selected={filters[dim] as Set<string | number>}
            labelOf={(value) => facetLabel(dim, value, siteName, locale)}
            onToggle={(value) =>
              onChange({ ...filters, [dim]: toggleIn(filters[dim] as Set<string | number>, value) })
            }
            onRemove={() => onChange({ ...filters, [dim]: new Set() })}
          />
        ))}
      </div>
    </div>
  );
}

/** 排序胶囊：写当前键与方向；菜单分「常规 / 智能」，点当前项翻转升降序（同 SortDropdown）。 */
function SortChip({
  sort,
  smartOptions,
  onChange,
}: {
  sort: SortState;
  smartOptions: { key: SortKey; label: string }[];
  onChange: (s: SortState) => void;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const menu = useTouchSafeMenu();
  const label =
    [...sortOptions(locale), ...smartSortOptions(locale)].find((o) => o.key === sort.key)?.label ?? sort.key;
  const arrow = sort.dir === "desc" ? "↓" : "↑";
  const isDefault = sort.key === "seeders" && sort.dir === "desc";
  const item = (o: { key: SortKey; label: string }) => (
    <DropdownMenu.Item
      key={o.key}
      onSelect={() =>
        onChange(
          o.key === sort.key
            ? { key: o.key, dir: sort.dir === "desc" ? "asc" : "desc" }
            : { key: o.key, dir: "desc" },
        )
      }
      className={MENU_ITEM_CLS}
    >
      {o.label}
      {o.key === sort.key && <span className="text-sub text-[var(--info)]">{arrow}</span>}
    </DropdownMenu.Item>
  );
  return (
    <DropdownMenu.Root open={menu.open} onOpenChange={menu.setOpen}>
      <DropdownMenu.Trigger asChild {...menu.triggerProps}>
        <button
          type="button"
          aria-label={t("search.sort.accessible", { label, direction: sort.dir })}
          className={`${GLASS_CHIP_CLS} ${isDefault ? GLASS_CHIP_IDLE_CLS : GLASS_CHIP_ACTIVE_CLS}`}
        >
          {label}
          <span>{arrow}</span>
          <ChevronDownIcon className="size-3 opacity-60" />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="start"
          sideOffset={6}
          collisionPadding={12}
          className="menu-surface z-50 min-w-[11rem] p-1"
        >
          <DropdownMenu.Label className="px-3 pb-1 pt-1.5 text-micro text-[var(--text-faint)]">
            {t("search.sort.regular")}
          </DropdownMenu.Label>
          {sortOptions(locale).map(item)}
          {smartOptions.length > 0 && (
            <>
              <DropdownMenu.Label className="px-3 pb-1 pt-2 text-micro text-[var(--text-faint)]">
                {t("search.sort.smart")}
              </DropdownMenu.Label>
              {smartOptions.map(item)}
            </>
          )}
          <DropdownMenu.Separator className="my-1 h-px bg-white/[0.08]" />
          <p className="px-3 pb-1 pt-0.5 text-micro text-[var(--text-faint)]">{t("search.sort.directionHintShort")}</p>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

/**
 * 单维度筛选胶囊：菜单里每个取值一行（右侧是命中条数），组内多选 = 或；选一项菜单即收起
 * （同 iOS，要再加一个就再点开一次）；已启用时末尾多一项「移除此条件」。
 * 胶囊上一两个值直接写名字，多了写「首个等 N 个」，不至于被撑成一长条。
 */
function FilterChip({
  title,
  options,
  selected,
  labelOf,
  onToggle,
  onRemove,
}: {
  title: string;
  options: { value: string | number; label: string; count: number }[];
  selected: Set<string | number>;
  labelOf: (value: string | number) => string;
  onToggle: (value: string | number) => void;
  onRemove: () => void;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const menu = useTouchSafeMenu();
  const labels = [...selected].map(labelOf).sort((a, b) => a.localeCompare(b));
  const summary =
    labels.length === 0
      ? null
      : labels.length <= 2
        ? formatList(labels, locale)
        : t("search.filters.selectedCount", { first: labels[0], count: labels.length });
  return (
    <DropdownMenu.Root open={menu.open} onOpenChange={menu.setOpen}>
      <DropdownMenu.Trigger asChild {...menu.triggerProps}>
        <button
          type="button"
          aria-label={summary ? t("search.filters.summaryLabel", { title, summary }) : title}
          className={`${GLASS_CHIP_CLS} ${summary ? GLASS_CHIP_ACTIVE_CLS : GLASS_CHIP_IDLE_CLS}`}
        >
          <span className="max-w-[12rem] truncate">{summary ?? title}</span>
          <ChevronDownIcon className="size-3 opacity-60" />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="start"
          sideOffset={6}
          collisionPadding={12}
          className="menu-surface z-50 max-h-[min(60dvh,var(--radix-dropdown-menu-content-available-height))] min-w-[11rem] overflow-y-auto p-1"
        >
          {options.map((o) => (
            <DropdownMenu.CheckboxItem
              key={o.value}
              checked={selected.has(o.value)}
              onCheckedChange={() => onToggle(o.value)}
              className={MENU_ITEM_CLS}
            >
              <span className="flex min-w-0 items-center gap-2">
                <span className="grid size-3.5 shrink-0 place-items-center">
                  <DropdownMenu.ItemIndicator>
                    <CheckIcon className="size-3.5 text-[var(--info)]" />
                  </DropdownMenu.ItemIndicator>
                </span>
                <span className="truncate">{o.label}</span>
              </span>
              <span className="tnum shrink-0 text-caption text-[var(--text-faint)]">{t("search.filters.optionCount", { count: o.count })}</span>
            </DropdownMenu.CheckboxItem>
          ))}
          {selected.size > 0 && (
            <>
              <DropdownMenu.Separator className="my-1 h-px bg-white/[0.08]" />
              <DropdownMenu.Item onSelect={onRemove} className={`${MENU_ITEM_CLS} text-[#ff9a9a]`}>
                <span className="flex items-center gap-2">
                  <XIcon className="size-3.5" />
                  {t("search.filters.remove")}
                </span>
              </DropdownMenu.Item>
            </>
          )}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

/** 结果视图三选一的文案与图标（桌面工具栏分段与手机视图菜单共用）。 */
const VIEW_OPTIONS = [
  { v: "group", label: "search.view.group", Icon: LayersIcon, hint: "search.view.groupHint" },
  { v: "list", label: "search.view.list", Icon: ListIcon, hint: "search.view.listHint" },
  { v: "poster", label: "search.view.poster", Icon: PhotoIcon, hint: "search.view.posterHint" },
] as const;

/**
 * 视图切换菜单（银玻璃手机端）：一颗写着当前视图图标的玻璃圆钮，点开选分组 / 列表 / 图览。
 * iOS 放在顶栏右上角（TorrentViewModeMenu）；网页顶栏右侧已挂范围菜单与全局搜索键，
 * 这里收在状态行右侧、站点状态胶囊旁边。
 */
function ViewModeMenu({ view, onChange }: { view: ResultView; onChange: (v: ResultView) => void }) {
  const locale = useLocale();
  const t = useTranslations();
  const current = viewOptions(locale).find((o) => o.v === view) ?? viewOptions(locale)[0];
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          aria-label={t("search.view.current", { label: current.label })}
          className="grid size-7 place-items-center rounded-full border border-white/[0.12] bg-white/[0.05] text-[var(--text-muted)] backdrop-blur-sm transition-colors data-[state=open]:text-[var(--text)]"
        >
          <current.Icon className="size-3.5" />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={6}
          collisionPadding={12}
          className="menu-surface z-50 min-w-[10rem] p-1"
        >
          <DropdownMenu.RadioGroup value={view} onValueChange={(v) => onChange(v as ResultView)}>
            {viewOptions(locale).map(({ v, label, Icon }) => (
              <DropdownMenu.RadioItem key={v} value={v} className={MENU_ITEM_CLS}>
                <span className="flex items-center gap-2">
                  <Icon className="size-3.5" />
                  {label}
                </span>
                <DropdownMenu.ItemIndicator>
                  <CheckIcon className="size-3.5 text-[var(--info)]" />
                </DropdownMenu.ItemIndicator>
              </DropdownMenu.RadioItem>
            ))}
          </DropdownMenu.RadioGroup>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

/* —— 站点状态：状态行右侧的聚合 chip + 逐站详情弹层 —— */

/**
 * 把逐站进度压缩成一枚聚合 chip（原来独占一行的逐站 chips 太占页头高度）：
 * 搜索中显示「x/N 站点」带脉冲点，完成后显示「N 站点（· M 失败）」，
 * 状态点颜色 = 整体健康度（搜索中琥珀脉冲 / 全部成功绿 / 有失败红）。
 *
 * 点击弹出逐站详情，每站一行三要素齐全：**状态**（色点+文字）、**命中条数**、
 * **耗时**——成功失败都有耗时，十几秒后才失败的一眼可辨是超时，秒失败的多半
 * 是认证/解析问题。底部汇总行给出整次搜索的总耗时；快照回放时数据同样齐全。
 *
 * 银玻璃手机端（asSheet）详情改为底部弹层（Modal 在手机上的贴底形态，同 iOS SiteStatusSheet），
 * 内容不变；桌面与 Netflix 主题仍是 chip 下方的浮层。
 */
function SiteStatusSummary({
  sites,
  streaming,
  totalElapsedMs,
  onRetrySite,
  asSheet = false,
}: {
  sites: SiteProgress[];
  streaming: boolean;
  totalElapsedMs: number | null;
  /** 单站重试（失败行的行动出口）；不传则失败行只读 */
  onRetrySite?: (siteId: string) => void;
  /** 详情用底部弹层呈现（银玻璃手机端） */
  asSheet?: boolean;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const [open, setOpen] = useState(false);
  // 站点设置是超管页面：成员看不到「去站点设置」，只留就地重试
  const { isAdmin } = usePermissions();

  if (sites.length === 0) return null;

  const settled = sites.filter((s) => s.phase !== "searching").length;
  const failed = sites.filter((s) => s.phase === "error").length;
  const dotCls = streaming
    ? "animate-pulse bg-[var(--accent)]"
    : failed > 0 || settled < sites.length
      ? "bg-[#ff6b6b]"
      : "bg-[var(--ok)]";

  // 逐站详情（浮层与底部弹层共用同一份内容）
  const details = (
    <>
      <ul className="flex flex-col">
        {sites.map((s) => (
          <li key={s.site_id} className="rounded-lg px-2 py-1.5">
            <div className="flex items-center gap-2">
              <span
                className={`size-1.5 shrink-0 rounded-full ${
                  s.phase === "searching"
                    ? "animate-pulse bg-[var(--accent)]"
                    : s.phase === "error"
                      ? "bg-[#ff6b6b]"
                      : "bg-[var(--ok)]"
                }`}
              />
              <span className="min-w-0 flex-1 truncate text-sub text-[var(--text)]">
                {s.site_name}
              </span>
              {/* 右侧固定：状态 + 条数/耗时。失败也带耗时——超时一眼可辨 */}
              {s.phase === "searching" && (
                <span className="shrink-0 text-caption text-[var(--text-faint)]">
                  {t("search.status.searching")}
                </span>
              )}
              {s.phase === "ok" && (
                <span className="tnum shrink-0 text-caption text-[var(--text-muted)]">
                  {t("search.status.resultCount", { count: s.count })}
                  {s.elapsed_ms !== null && (
                    <span className="text-[var(--text-faint)]">
                      {" "}· {formatElapsed(s.elapsed_ms, locale)}
                    </span>
                  )}
                </span>
              )}
              {s.phase === "error" && (
                <span className="tnum shrink-0 text-caption text-[#ff9a9a]">
                  {t("search.status.failed")}
                  {s.elapsed_ms !== null && (
                    <span className="opacity-75"> · {formatElapsed(s.elapsed_ms, locale)}</span>
                  )}
                </span>
              )}
            </div>
            {/* 失败原因独立成行，不再和站名挤在一行里被截断到没法读 */}
            {s.phase === "error" && (s.error || s.error_key) && (
              <p
                title={siteError(s, locale) ?? undefined}
                className={`mt-0.5 pl-3.5 text-caption leading-4 text-[#ff9a9a]/80 ${locale !== "zh-Hans" ? "" : "line-clamp-2"}`}
              >
                {siteError(s, locale)}
              </p>
            )}
            {/* 失败行的行动出口：就地重试 / 去站点设置修凭据——此前只能
                读完错误自己记住站名再去设置里翻（订阅体检早有 fix 跳转，
                这里拉齐同一标准） */}
            {s.phase === "error" && (
              <div className="mt-1 flex gap-2 pl-3.5">
                {onRetrySite && (
                  <button
                    type="button"
                    onClick={() => onRetrySite(s.site_id)}
                    className="rounded-md bg-white/[0.08] px-2 py-0.5 text-caption font-medium text-white/80 transition hover:bg-white/[0.15]"
                  >
                    {t("search.status.retry")}
                  </button>
                )}
                {isAdmin && (
                  <Link
                    href={"/settings/sites" as Route}
                    className="rounded-md bg-white/[0.08] px-2 py-0.5 text-caption font-medium text-white/80 transition hover:bg-white/[0.15]"
                  >
                    {t("search.status.settings")}
                  </Link>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
      {/* 汇总行：整次搜索的总耗时（≈ 最慢站点耗时）；快照回放同样有值 */}
      {totalElapsedMs !== null && (
        <div className="mt-1 border-t border-white/[0.08] px-2 pb-0.5 pt-1.5 text-caption text-[var(--text-faint)]">
          {t("search.status.totalTime", { time: formatElapsed(totalElapsedMs, locale) })}
          <span className="opacity-70">{t("search.status.slowest")}</span>
        </div>
      )}
    </>
  );

  return (
    <div className="relative">
      {/* solid-card：分区 chip 挂卡片材质钩子，胶囊形保留（银玻璃零变化） */}
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        title={t("search.status.detailsHint")}
        className="solid-card flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 text-caption text-[var(--text-muted)] backdrop-blur-sm transition-colors hover:border-white/[0.22] hover:text-[var(--text)]"
      >
        <span className={`size-1.5 rounded-full ${dotCls}`} />
        {streaming ? (
          <span className="tnum">{t("search.status.progress", { settled, count: sites.length })}</span>
        ) : (
          <>
            <span className="tnum">{t("search.status.siteCount", { count: sites.length })}</span>
            {failed > 0 && (
              <span className="tnum text-[#ff9a9a]">· {t("search.status.failureCount", { count: failed })}</span>
            )}
          </>
        )}
        <span className="text-micro opacity-70">▾</span>
      </button>

      {asSheet ? (
        <Modal open={open} onClose={() => setOpen(false)} label={t("search.status.details")}>
          <div className="p-3">
            <p className="px-2 pb-2 pt-1 text-body font-semibold text-[var(--text)]">{t("search.status.title")}</p>
            {details}
          </div>
        </Modal>
      ) : open && (
        <>
          {/* 点击空白处关闭（与筛选弹层同款交互） */}
          <div className="fixed inset-0 z-20" onClick={() => setOpen(false)} />
          <div className="solid-popover absolute right-0 top-full z-30 mt-2 max-h-[60dvh] w-[320px] max-w-[82vw] overflow-y-auto rounded-2xl border border-white/[0.12] bg-[rgba(14,16,22,0.94)] p-2 shadow-2xl backdrop-blur-2xl">
            {details}
          </div>
        </>
      )}
    </div>
  );
}

/* —— 图览模式：海报墙 + 无图结果回退列表 —— */

/**
 * 图览模式的结果主体：带海报的结果渲染成海报网格，没有海报的（多数站点
 * 不返回 poster_url）仍按普通列表排在其后——两种视图共享同一套筛选与排序。
 * 全部结果都无海报时不渲染空网格，整页自然退化为普通列表。
 */
function PosterResults({ hits }: { hits: TorrentHit[] }) {
  const t = useTranslations();
  // 流式期间每批结果都重渲染本组件，分桶结果按 hits 缓存
  const { withPoster, withoutPoster } = useMemo(() => {
    const withPoster: TorrentHit[] = [];
    const withoutPoster: TorrentHit[] = [];
    for (const h of hits) (h.poster_url ? withPoster : withoutPoster).push(h);
    return { withPoster, withoutPoster };
  }, [hits]);
  return (
    <div className="space-y-5">
      {withPoster.length > 0 && <PosterGrid hits={withPoster} />}
      {withoutPoster.length > 0 && (
        <div>
          {withPoster.length > 0 && (
            <p className="text-on-image mb-2 text-caption text-[rgba(243,245,249,0.7)]">
              {t("search.results.noPoster", { count: withoutPoster.length })}
            </p>
          )}
          <ul className="space-y-2">
            {withoutPoster.map((hit) => (
              <TorrentRow key={`${hit.site_id}:${hit.torrent_id}`} hit={hit} />
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/* —— 海报网格：只挂视口附近的卡片 ——
 *
 * PT 搜索一次动辄上千条结果，全部上墙就是上万个 DOM 节点、几百 MB 解码位图。
 * 实测（600 条、模拟 4× 降速的手机）：节点 13293、挂载阻塞 1141ms、INP 168ms、
 * 每来一批新结果重渲 51ms。`content-visibility` 试过，只省绘制，节点与 INP
 * 一点没动。
 *
 * 做法与媒体库那三面墙同一套（`lib/wall-window.ts` + `useTileWindow`）：列数与
 * 列宽照搬 CSS `auto-fill minmax()` 的口径，坐标自己算，只渲染窗口内的卡片。
 * 一格的高 = 海报框（列宽 × 1.5）+ 文字区；文字区有 2 行和 3 行两种（清晰度·
 * 体积那行是条件渲染），所以行高按「这一行里最高的那张」算，与 CSS `auto`
 * 行高同语义，观感不变。
 */
const POSTER_GRID_SPEC = { minColumn: 150, gapX: 12, gapY: 12 } as const;

function PosterGrid({ hits }: { hits: TorrentHit[] }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const gridRef = useRef<HTMLUListElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    setWidth(el.clientWidth);
    const observer = new ResizeObserver((entries) => {
      const next = Math.floor(entries[0]?.contentRect.width ?? el.clientWidth);
      setWidth((current) => (current === next ? current : next));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // 文字区高度只能实测：它是文字，随字号档位走，写死 px 既是魔法数字也扛不住
  // 断点切换。两枚隐藏探针（3 行 / 2 行各一），ResizeObserver 兜住后续变化
  const { metrics, probes } = usePosterCardMetrics(hits[0]);

  const layout = useMemo(() => {
    if (width === 0 || !metrics) return null;
    const columns = Math.max(
      1,
      Math.floor((width + POSTER_GRID_SPEC.gapX) / (POSTER_GRID_SPEC.minColumn + POSTER_GRID_SPEC.gapX)),
    );
    const cellWidth = (width - POSTER_GRID_SPEC.gapX * (columns - 1)) / columns;
    // 海报框是 aspect-[2/3]，高 = 宽 × 1.5
    const base = cellWidth * 1.5 + metrics.short;
    return layoutPosterGrid(hits.length, width, { ...POSTER_GRID_SPEC, cellHeight: base }, (i) =>
      hasSpecLine(hits[i]) ? metrics.tall - metrics.short : 0,
    );
  }, [hits, width, metrics]);

  const placements = useMemo(() => layout?.placements ?? [], [layout]);
  const [from, to] = useTileWindow(gridRef, placements);
  // 灯箱开着的那张必须留在墙上：它就渲染在卡片里，卡片一卸载灯箱跟着消失
  // （窗口只在滚动与改窗口大小时动，转屏正好会踩到）
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  const onViewerChange = useCallback(
    (index: number, open: boolean) => setOpenIndex(open ? index : null),
    [],
  );
  const visible = useMemo(() => {
    const range: number[] = [];
    for (let i = from; i < to; i += 1) range.push(i);
    if (openIndex !== null && (openIndex < from || openIndex >= to)) range.push(openIndex);
    return range;
  }, [from, to, openIndex]);

  return (
    <div ref={containerRef} className="relative">
      {probes}
      <ul ref={gridRef} className="relative" style={{ height: layout?.height ?? 0 }}>
        {layout &&
          visible.map((i) => {
            const hit = hits[i];
            const placement = placements[i];
            return (
              <TorrentPosterCard
                key={`${hit.site_id}:${hit.torrent_id}`}
                hit={hit}
                index={i}
                onViewerChange={onViewerChange}
                x={placement.x}
                y={placement.y}
                width={placement.width}
              />
            );
          })}
      </ul>
    </div>
  );
}

/** 这张卡的文字区有没有「清晰度 · 体积」那一行（决定它是 3 行还是 2 行） */
function hasSpecLine(hit: TorrentHit): boolean {
  return Boolean(hit.attrs?.resolution || hit.size || formatBytes(hit.size_bytes));
}

/**
 * 量一张卡有多高：两枚隐藏探针，一枚带「清晰度 · 体积」那行、一枚不带，
 * 差额就是那一行的高度。用 `visibility:hidden` 而不是 `display:none`——后者
 * 不参与布局，量不出高度。探针不给海报地址，渲染的是占位底，不多发请求。
 */
const PROBE_WIDTH = 150;
function usePosterCardMetrics(sample: TorrentHit | undefined) {
  const [metrics, setMetrics] = useState<{ short: number; tall: number } | null>(null);
  const tallRef = useRef<HTMLUListElement>(null);
  const shortRef = useRef<HTMLUListElement>(null);

  useLayoutEffect(() => {
    const tall = tallRef.current;
    const short = shortRef.current;
    if (!tall || !short) return;
    const measure = () => {
      // 海报框高是算得出来的（探针宽固定、比例 2:3），差额就是文字区
      const poster = PROBE_WIDTH * 1.5;
      const next = {
        short: short.getBoundingClientRect().height - poster,
        tall: tall.getBoundingClientRect().height - poster,
      };
      if (next.short <= 0) return; // 还没排上版
      setMetrics((current) =>
        current &&
        Math.abs(current.short - next.short) < 0.5 &&
        Math.abs(current.tall - next.tall) < 0.5
          ? current
          : next,
      );
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(tall);
    observer.observe(short);
    return () => observer.disconnect();
  }, [sample]);

  const probes = sample ? (
    <div
      aria-hidden="true"
      className="pointer-events-none invisible absolute left-0 top-0"
      style={{ width: PROBE_WIDTH }}
    >
      <ul ref={tallRef}>
        <TorrentPosterCard hit={{ ...sample, poster_url: null }} measuring />
      </ul>
      <ul ref={shortRef}>
        <TorrentPosterCard
          hit={{ ...sample, poster_url: null, size: "", size_bytes: 0, attrs: null }}
          measuring
        />
      </ul>
    </div>
  ) : null;

  return { metrics, probes };
}

/**
 * 种子海报卡片（issue #74 重设计）：参照媒体库 PosterCard 的「徽章贴图内、
 * 文字放图外」——海报内只留实底徽章（左上促销、右上张数、左下剧集季/集），
 * 标题/年份/清晰度/体积/站点等文字全部放在海报下方的实底文字区，
 * 不再压在海报渐变上（浅色海报下白字会糊进封面，且此前完全看不出集数）。
 * 与媒体条目的 PosterCard（components/poster-card.tsx）是两套东西——这里的数据
 * 是 TorrentHit，徽章是促销信息，点击弹多图灯箱而非进详情页，故不共用卡片层，
 * 仅通过 PosterImage 共用海报图片底座（懒加载 / no-referrer / 失败回退）。
 * 点击分区（用户反馈 2026-09-08：看图不该多点一次）：**海报归看图**——不分
 * 桌面触屏，点海报直接开灯箱（海报 + image_urls 里的截图等），右上角显示
 * 张数徽标；**图外文字区归操作**——触屏点它弹底部抽屉，桌面仍是海报上的
 * hover 操作层（详情/投订阅/下载，stopPropagation 不触发灯箱）。此前触屏是
 * 整卡进抽屉、抽屉里再点「浏览图片」，图片模式最主要的动作反而最远。
 * 灯箱用的就是媒体库那一个（ZoomLightbox）：缩放、捏合、滑动翻页、点画面
 * 收起控件，全站看图是同一套手感，这里不再另做一份简版；顶栏右侧塞的是
 * 详情/投订阅/下载——看完截图当场就能下，不用退出灯箱再找按钮。
 */
/**
 * 海报卡片左上角的促销徽标（免费 / 折扣 / 双倍上传 / H&R）。
 *
 * 与列表模式的 PromoBadges 同一判断口径，但样式为海报适配：用较实的底色
 * 保证叠在明亮海报上依然清晰（不用 backdrop-blur——海报墙每张卡多个模糊
 * 合成层会放大滚动 GPU 压力）；免费最醒目（实绿底深字），
 * 因为「是否免费」是海报模式下用户最关心的下载决策依据。
 * 左上只放促销（回答「值不值得下」）；全集信息挪到了左下季/集 chip
 * （seasonEpisodeChip，回答「是哪些内容」），两类信息各归各位。
 */
function posterPromoBadges(hit: TorrentHit, locale: AppLocale): { text: string; cls: string }[] {
  const t = appTranslator(locale);
  const badges: { text: string; cls: string }[] = [];
  if (hit.free || hit.download_volume_factor === 0) {
    badges.push({ text: t("search.torrent.free"), cls: "bg-[var(--ok)]/90 text-[#052e16]" });
  } else if (hit.download_volume_factor < 1) {
    badges.push({
      text: `${Math.round(hit.download_volume_factor * 100)}%`,
      // 折扣实底徽章：基色走 --info-soft，文字走 --info-on-solid——Netflix 下
      // 实底变白后压白字会不可读，转深色对齐「白底黑字」语言（银玻璃不变）
      cls: "bg-[var(--info-soft)]/85 text-[var(--info-on-solid)]",
    });
  }
  if (hit.upload_volume_factor > 1) {
    badges.push({ text: t("search.torrent.uploadFactor", { factor: hit.upload_volume_factor }), cls: "bg-[#c792ff]/85 text-white" });
  }
  if (hit.hit_and_run) {
    badges.push({ text: "H&R", cls: "bg-[#f59e0b]/90 text-[#3a2600]" });
  }
  return badges;
}

/** 数字列表 → 展示串：连续用区间（1-6），不连续用顿号（1、3）。 */
function formatNumList(nums: number[], locale: AppLocale): string {
  const sorted = [...nums].sort((a, b) => a - b);
  const contiguous = sorted.every((n, i) => i === 0 || n === sorted[i - 1] + 1);
  if (sorted.length > 1 && contiguous) return `${sorted[0]}-${sorted[sorted.length - 1]}`;
  return formatList(sorted.map(String), locale);
}

/**
 * 海报卡左下角的剧集季/集 chip（issue #74：图览模式看不出具体集数）。
 * 把解析出的季/集观测拼成一眼可读的一句话：「第2季 · 全12集」（全集包）/
 * 「第2季 · 第5集」（单集）/「第1-6集」（区间）/「第1-3季」（多季包）。
 * 电影或无任何季集信息返回 null，海报保持干净。
 * pack=true（全集 / 整季包，与 completenessTier 的 3+ 档同口径）时用醒目
 * 渐变底（与列表模式全集徽标 COMPLETE_BADGE_CLS 同视觉语言），
 * 单集/区间用黑底弱化——海报墙上扫一眼就能分辨「一包带走」和「零散单集」。
 */
function seasonEpisodeChip(attrs: TorrentAttrs | null, locale: AppLocale): { text: string; pack: boolean } | null {
  const t = appTranslator(locale);
  if (!attrs || attrs.media_type === "movie") return null;
  const season = attrs.seasons.length > 0 ? t("search.torrent.seasons", { count: attrs.seasons.length, values: formatNumList(attrs.seasons, locale) }) : null;
  // 明确标注全集时集数展示成「全N集」，否则列出观测到的集
  const episode =
    completeLabel(attrs, locale) ??
    (attrs.episodes.length > 0 ? t("search.torrent.episodes", { count: attrs.episodes.length, values: formatNumList(attrs.episodes, locale) }) : null);
  if (!season && !episode) return null;
  const pack = attrs.complete === true || (!!season && attrs.episodes.length === 0);
  return { text: [season, episode].filter(Boolean).join(" · "), pack };
}

/** 种子图集是一次给全的，没有下一页可要；引用稳定，免得灯箱里的 effect 白跑 */
const noop = () => {};

// memo：与 TorrentRow 同理，流式进结果时已有卡片的 hit 引用不变，整卡跳过
const TorrentPosterCard = memo(function TorrentPosterCard({
  hit,
  index,
  onViewerChange,
  x,
  y,
  width,
  measuring = false,
}: {
  hit: TorrentHit;
  /** 本卡在有海报的那一份列表里的下标；量高度的探针不传 */
  index?: number;
  /** 灯箱开合回报给墙：开着的卡不能被窗口卸载掉（见 PosterGrid） */
  onViewerChange?: (index: number, open: boolean) => void;
  /** 由墙算好的位置与宽度（虚拟化）；探针不传，走正常流 */
  x?: number;
  y?: number;
  width?: number;
  /** 只为量高度而渲染的探针 */
  measuring?: boolean;
}) {
  const locale = useLocale();
  const t = useTranslations();
  // 灯箱当前看的是第几张；null = 没打开（灯箱受控翻页，与媒体库那套一致）
  const [viewerIndex, setViewerIndex] = useState<number | null>(null);
  // 取图用的卡宽（CSS px）；量高度的探针没有宽度，按格子常见上沿 185 估
  const cardWidth = width ?? 185;
  const open = viewerIndex !== null;
  useEffect(() => {
    if (index === undefined || !onViewerChange) return;
    onViewerChange(index, open);
  }, [index, onViewerChange, open]);
  const [actionsOpen, setActionsOpen] = useState(false);
  const size = hit.size ?? formatBytes(hit.size_bytes);
  const name = parsedName(hit);
  const seChip = seasonEpisodeChip(hit.attrs, locale);
  // 灯箱图集：海报 + 全部图片（poster_url 通常是 image_urls 第一张，去重兜底）。
  // 三级地址与媒体库灯箱同一口径：缩略条取小图（格子 48 高，宽不过 96），舞台按
  // 屏宽像素取（WebP，比图床原图少几倍字节、翻页跟手），只有放大到 1:1
  // 时才拉图床原图。PT 图床本来就慢，这一层派生由后端缓存后人人受益。
  const slides = useMemo<ZoomLightboxSlide[]>(
    () =>
      Array.from(
        new Set([hit.poster_url, ...hit.image_urls].filter((u): u is string => !!u)),
      ).map((url, i) => ({
        key: `${i}:${url}`,
        title: hit.title,
        thumbUrl: cachedImageUrl(url, { width: screenImageWidth(96) }),
        screenUrl: cachedImageUrl(url, { width: fullScreenImageWidth() }),
        fullUrl: cachedImageUrl(url),
      })),
    [hit.poster_url, hit.image_urls, hit.title],
  );
  return (
    // 位置由墙算好（虚拟化）：用 left/top 而不是 transform——transform 会给卡片
    // 造一个合成层，里面的文字改走灰度抗锯齿，字形与改前不一样
    <li
      className={`group overflow-hidden rounded-xl border border-white/[0.08] bg-[rgba(14,16,22,0.75)] transition-colors hover:border-white/[0.2] ${
        measuring ? "relative" : "absolute"
      }`}
      style={measuring ? undefined : { left: x, top: y, width }}
    >
      <div
        role="button"
        tabIndex={0}
        // 标题展示解析片名后，原始种子名/副标题靠悬停提示查看（图外文字区同）
        title={rawTitleTooltip(hit)}
        aria-label={t("search.torrent.browseLabel", { title: hit.title, count: slides.length })}
        onClick={() => setViewerIndex(0)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            setViewerIndex(0);
          }
        }}
        className="relative aspect-[2/3] cursor-zoom-in outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-ring)]"
      >
        <PosterImage
          // 走后端派生而不是站点图床的原图：原图动辄几百 KB 到几 MB，几百张结果
          // 一屏就是几百 MB 解码位图；派生还顺带解决动图——后端只取首帧
          // （见 image_variants._render_webp），一墙缩略图不必各自播各自的动画。
          //
          // 宽度按「铺满 2:3 卡」算，但图片比例未知，按 4:3 折中估（卡宽的 2 倍）：
          //   1. 这个网格是 minmax(150px,1fr)，窄屏列数少、卡反而更宽（414 视口
          //      175 CSS px、834 视口 185），卡宽本身就要按实际宽取；
          //   2. **PT 的 poster_url 是种子图集的第一张**（见 tracker/models.py），
          //      很可能是宽幅截图而不是 2:3 海报。16:9 的源被这张卡的 aspect-[2/3]
          //      + object-cover 按高撑开，有效宽是卡宽的 2.7 倍；按 2:3 取就要放大
          //      2.7 倍（糊），按 16:9 取则真海报白拿 2.7 倍像素。折中按 2 倍：
          //      截图只放大约 1.3 倍，海报富余一档。
          src={hit.poster_url ? cachedImageUrl(hit.poster_url) : undefined}
          width={coverWidth(cardWidth, cardWidth * 1.5, 4 / 3)}
          zoom={1.04}
          // 挂上来的卡必然在窗口内（虚拟化就是按这个切的），直接取图，不必再让
          // PosterImage 自己等那个 400px 的观察器——那点提前量比窗口窄，滑快了
          // 会露出一小截占位。探针没有海报地址，这里对它无影响
          preload
          alt={hit.title}
          className="absolute inset-0 size-full transition-transform duration-500 ease-out group-hover:scale-[1.04]"
          fallback={
            // 占位：海报缺失/加载失败时的深色底 + 居中站点名
            <div className="absolute inset-0 flex items-center justify-center bg-gradient-to-b from-white/[0.05] to-black/40">
              <span className="px-3 text-center text-caption text-[var(--text-faint)]">
                {hit.site_name}
              </span>
            </div>
          }
        />
        {/* 顶部徽标：左上留给促销（免费最醒目，是下载与否的决策关键），右上图片张数。
            站点名不占这个最显眼的位置——它是次要的来源信息，下沉到底部弱化展示。 */}
        <div className="absolute inset-x-1.5 top-1.5 flex items-start justify-between gap-1">
          <span className="flex flex-col items-start gap-1">
            {posterPromoBadges(hit, locale).map((b) => (
              <span
                key={b.text}
                className={`rounded-md px-1.5 py-0.5 text-micro font-semibold ${b.cls}`}
              >
                {b.text}
              </span>
            ))}
          </span>
          {/* 张数常显（含 1 张）：点开前就知道里面有几张图，只有一张时不必特意点开 */}
          <span
            title={t("search.torrent.imageCountHint", { count: slides.length })}
            className="tnum flex shrink-0 items-center gap-1 rounded-md bg-black/70 px-1.5 py-0.5 text-micro font-medium text-white/85"
          >
            <PhotoIcon className="size-3" />
            {slides.length}
          </span>
        </div>
        {/* 左下：剧集季/集 chip。实底不受海报明暗影响；全集/整季包用渐变底
            醒目，单集/区间黑底弱化；电影不渲染，海报底部保持干净 */}
        {seChip && (
          <span
            className={`absolute bottom-1.5 left-1.5 rounded-md px-1.5 py-0.5 text-micro font-semibold ${
              seChip.pack
                ? // 蓝紫渐变（全集/整季包）走 --info-grad-a/b：Netflix 下两端同值
                  // 自然变成白平底，文字走 --info-on-solid 转深色保持可读
                  "bg-gradient-to-r from-[var(--info-grad-a)]/90 to-[var(--info-grad-b)]/90 text-[var(--info-on-solid)]"
                : "bg-black/70 text-[var(--info-text)]"
            }`}
          >
            {seChip.text}
          </span>
        )}
        {/* 桌面 hover：压暗 + 浮出操作（stopPropagation：点链接不触发灯箱）。
            手机端由整卡点击打开底部抽屉，不在海报上常驻操作。 */}
        {(hit.detail_url || hit.download_url) && (
          <div className="absolute inset-0 flex items-center justify-center gap-2 bg-black/0 opacity-0 transition duration-200 group-hover:bg-black/35 group-hover:opacity-100 max-md:hidden [@media(hover:none)]:hidden">
            {hit.detail_url && (
              <a
                href={hit.detail_url}
                target="_blank"
                rel="noreferrer"
                onClick={(e) => e.stopPropagation()}
                className="rounded-lg border border-white/40 bg-black/40 px-2.5 py-1 text-caption text-white backdrop-blur-sm transition-colors hover:bg-black/60"
              >
                {t("search.torrent.details")}
              </a>
            )}
            <GrabButton
              hit={hit}
              // 「投给订阅」蓝色操作钮走 --info-soft：Netflix 下变成白半透次级键
              // （银玻璃值 = 原 #6aa7ff 字面量，零变化），双主题拆色见 globals.css
              className="rounded-lg border border-[var(--info-soft)]/50 bg-[var(--info-soft)]/25 px-2.5 py-1 text-caption font-medium text-white backdrop-blur-sm transition-colors hover:bg-[var(--info-soft)]/40"
            />
            <DownloadButton
              hit={hit}
              className="btn-accent rounded-lg px-2.5 py-1 text-caption font-medium"
            />
          </div>
        )}
      </div>

      {/* 图外文字区（实底）：① 片名+年份 ② 清晰度·体积 ③ 站点·时间 + 右下角
          做种/下载数。任何海报明暗都不影响可读性；解析失败时回退原始种子名 */}
      <div title={rawTitleTooltip(hit)} className="relative px-2.5 pb-2.5 pt-2">
        {/* 手机/纯触摸设备的操作入口只盖住文字区这一块，不再盖住整张卡：
            海报归看图（点一下直接进灯箱，与桌面、与媒体库同一手感），文字区
            归操作。此前整卡进抽屉、抽屉里再点「浏览图片」，看图白白多一次点击。
            窄屏桌面预览走同一交互，方便响应式调试；桌面鼠标环境下按钮不参与
            布局与命中（海报上的 hover 操作层仍在）。 */}
        {(hit.detail_url || hit.download_url) && (
          <button
            type="button"
            aria-label={t("search.torrent.openActions", { title: hit.title })}
            onClick={() => setActionsOpen(true)}
            className="absolute inset-0 z-10 hidden cursor-pointer max-md:block [@media(hover:none)]:block"
          />
        )}
        <p
          className={`truncate text-sub font-medium ${
            name ? "text-[var(--text)]" : "text-[var(--text-muted)]"
          }`}
        >
          {name ? name.primary : hit.title}
          {name && hit.attrs?.year != null && (
            <span className="tnum ml-1.5 text-caption font-normal text-[var(--text-muted)]">
              {hit.attrs.year}
            </span>
          )}
        </p>
        {(hit.attrs?.resolution || size) && (
          <p className="tnum mt-0.5 truncate text-caption text-[var(--text-muted)]">
            {[hit.attrs?.resolution, size].filter(Boolean).join(" · ")}
          </p>
        )}
        <p className="mt-0.5 flex items-baseline gap-1.5 text-micro text-[var(--text-faint)]">
          <span className="min-w-0 truncate">
            {hit.site_name}
            {hit.upload_time ? ` · ${formatRelativeTime(hit.upload_time, locale)}` : ""}
          </span>
          <span className="tnum ml-auto shrink-0">
            <span className="text-[#a7d9b6]">↑{hit.seeders}</span>
            <span className="ml-1 text-[#e0c19f]">↓{hit.leechers}</span>
          </span>
        </p>
      </div>

      {viewerIndex !== null && slides.length > 0 && (
        // 与图片库 / 图廊同一个灯箱内核：缩放、手势翻页、点画面收起控件全一致。
        // 顶栏右侧的按钮换成种子该有的那几个：截图是「值不值得下」的判据，
        // 看完当场就能下，不必退出灯箱回卡片上再找一遍
        <ZoomLightbox
          label={t("search.torrent.imageTitle", { title: hit.title })}
          slides={slides}
          index={viewerIndex}
          hasMore={false}
          onIndexChange={setViewerIndex}
          onReachEnd={noop}
          onClose={() => setViewerIndex(null)}
          brokenHint={t("search.torrent.imagesUnavailable")}
          actions={
            <>
              {hit.detail_url && (
                <a
                  href={hit.detail_url}
                  target="_blank"
                  rel="noreferrer"
                  className="flex h-8 items-center rounded-full bg-white/[0.12] px-3.5 text-sub font-medium text-white/85 transition-colors hover:bg-white/[0.2] hover:text-white"
                >
                  {t("search.torrent.details")}
                </a>
              )}
              <GrabButton
                hit={hit}
                className="flex h-8 items-center rounded-full border border-[var(--info-soft)]/50 bg-[var(--info-soft)]/25 px-3.5 text-sub font-medium text-white transition-colors hover:bg-[var(--info-soft)]/40"
              />
              {/* 保存位置弹窗与命中记忆时的确认条都要压在灯箱（z-70）之上，
                  否则点了下载什么也看不见 */}
              <DownloadButton
                hit={hit}
                dialogTopmost
                className="btn-accent flex h-8 items-center rounded-full px-3.5 text-sub font-medium"
              />
            </>
          }
        />
      )}
      <TorrentActionsSheet
        hit={hit}
        open={actionsOpen}
        onClose={() => setActionsOpen(false)}
        onViewImages={
          slides.length > 0
            ? () => {
                setActionsOpen(false);
                setViewerIndex(0);
              }
            : undefined
        }
      />
    </li>
  );
});

/* —— 单条种子 —— */

/** 下载按钮的提交状态：终态（done/exists）不可再点，error 可点重试。 */
type DownloadState = "idle" | "submitting" | "done" | "exists" | "error";

const DOWNLOAD_LABEL: Record<DownloadState, AppMessageKey> = {
  idle: "search.download.idle",
  submitting: "search.download.submitting",
  done: "search.download.done",
  exists: "search.download.exists",
  error: "search.download.error",
};

/**
 * 下载按钮：点击先弹「选择保存位置」（download-target-dialog），用户确认
 * 文件落点后由弹窗提交到默认下载器（后端带站点登录态取回 .torrent）。
 * 种子解析出实体身份（类型+片名+年份）时，弹窗提供"智能入库"选项
 * （与订阅同源的三级兜底 + 预检警示）；同时列出下载器已配置目录双视角
 * 供手选。提交结果回填在按钮文字上；失败可悬停看原因、点击重试。
 */
function DownloadButton({
  hit,
  className,
  dialogTopmost = false,
}: {
  hit: TorrentHit;
  className: string;
  /** 按钮长在灯箱（z-70）里时置位：保存位置弹窗**与确认条**都要抬到灯箱之上才看得见 */
  dialogTopmost?: boolean;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const { canDirectDownload } = usePermissions();
  const toast = useToast();
  const [state, setState] = useState<DownloadState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [request, setRequest] = useState<DownloadTargetRequest | null>(null);
  // 命中记忆时先弹确认条；确认条里点「更改」/「不再记住」才升级成完整弹窗
  const [confirming, setConfirming] = useState<{
    request: DownloadTargetRequest;
    target: DownloadTargetPref;
  } | null>(null);
  // 记忆失效时展开弹窗要说清为什么——静默回落是原实现最让人困惑的地方
  const [fallbackReason, setFallbackReason] = useState<string | null>(null);
  const prefs = useContext(DownloadTargetPrefContext);
  const keyword = useContext(SearchKeywordContext);
  if (!canDirectDownload || !hit.download_url) return null;

  const settled = state === "done" || state === "exists";

  /** 提交结果统一收口：toast 文案 + 终态。 */
  function settle(result: DownloadSubmitResult) {
    setState(result.already_exists ? "exists" : "done");
    toast.success(
      result.already_exists
        ? t("search.download.existsHint")
        : t("search.download.submitted", { name: result.downloader_name, hasPath: result.save_path ? "yes" : "no", path: result.save_path ?? "" }),
    );
  }

  /** 确认条里点「确认下载」：按记忆直接提交。 */
  function confirmRemembered(req: DownloadTargetRequest, target: DownloadTargetPref) {
    setState("submitting");
    setConfirming(null);
    submitRememberedTarget(req, target)
      .then((result) => {
        if (result === null) {
          // 智能入库预检没收敛：绝不静默放进默认库，展开弹窗并说明原因
          setState("idle");
          setFallbackReason(t("search.download.confirmIdentity"));
          setRequest(req);
          return;
        }
        settle(result);
      })
      .catch((err) => {
        setState("error");
        setError(err instanceof Error ? err.message : t("search.download.submitFailed"));
        toast.error(err instanceof Error ? err.message : t("search.download.retryHint"));
      });
  }

  function openDialog(e: React.MouseEvent) {
    e.stopPropagation();
    if (state === "submitting" || settled || !hit.download_url) return;
    setError(null);
    setFallbackReason(null);
    // 实体身份三件套齐全才走自动识别（年份是防错挂的硬门槛）；不全时弹窗靠搜索词给候选
    const attrs = hit.attrs;
    const title = attrs?.titles_zh?.[0] ?? attrs?.titles_en?.[0];
    const mediaType =
      attrs?.media_type === "movie" || attrs?.media_type === "tv" ? attrs.media_type : null;
    const req: DownloadTargetRequest = {
      site_id: hit.site_id,
      download_url: hit.download_url,
      torrent_id: hit.torrent_id,
      identity:
        mediaType && title && attrs?.year != null
          ? { kind: mediaType, title, year: attrs.year }
          : null,
      subtitle: hit.subtitle || null,
      hint: keyword.trim() || null,
      // 记忆的桶键用站点声明的一级分类；站点没映射时归 other
      category: hit.category ?? "other",
    };
    const remembered = prefs.byCategory.get(req.category) ?? null;
    if (!remembered) {
      setRequest(req);
      return;
    }
    // 记忆存的是「智能入库」但这条种子没解析出身份：套不上，回落弹窗并说明
    if (remembered.kind === "smart" && !req.identity) {
      setFallbackReason(t("search.download.smartIdentity"));
      setRequest(req);
      return;
    }
    // 记住的下载器已被删除（后端解析不出名称）：目标已经不成立
    if (remembered.downloader_id != null && remembered.downloader_name === null) {
      setFallbackReason(t("search.download.downloaderUnavailable"));
      setRequest(req);
      return;
    }
    // 记住的目录已不在候选里（库被删、路径映射改了）
    if (prefs.isStaleDir(remembered)) {
      setFallbackReason(t("search.download.missingPath", { path: remembered.save_path ?? "" }));
      setRequest(req);
      return;
    }
    setConfirming({ request: req, target: remembered });
  }

  return (
    <>
      <button
        type="button"
        onClick={openDialog}
        disabled={state === "submitting"}
        title={error ?? undefined}
        className={`${className}${settled ? " cursor-default opacity-75" : ""}${
          state === "submitting" ? " cursor-wait opacity-75" : ""
        }`}
      >
        {t(DOWNLOAD_LABEL[state])}
      </button>
      {confirming && (
        <DownloadTargetConfirmBar
          request={confirming.request}
          target={confirming.target}
          // 灯箱里的下载按钮同样要把确认条抬到灯箱之上：漏了就是"点了没反应"
          // ——确认条按 z-50 渲染，被灯箱（z-70）的不透明底整条盖住
          topmost={dialogTopmost}
          onConfirm={() => confirmRemembered(confirming.request, confirming.target)}
          onChange={() => {
            setRequest(confirming.request);
            setConfirming(null);
          }}
          onForget={() => {
            const { request: req, target } = confirming;
            setConfirming(null);
            // 清除后不是"清完就没了"，而是展开完整弹窗让人重选——用户点它是因为
            // 这个默认不对，不是因为不想下载
            void prefs.forget(target.category);
            setFallbackReason(
              t("search.download.forgot", { category: categoryLabel(target.category as TorrentCategory, locale) }),
            );
            setRequest(req);
          }}
          onClose={() => setConfirming(null)}
        />
      )}
      <DownloadTargetDialog
        request={request}
        remembered={request ? (prefs.byCategory.get(request.category) ?? null) : null}
        reason={fallbackReason}
        topmost={dialogTopmost}
        onClose={() => {
          setRequest(null);
          setFallbackReason(null);
        }}
        onSubmitted={(result) => {
          setState(result.already_exists ? "exists" : "done");
          void prefs.refresh();
        }}
      />
    </>
  );
}

/** 「投给订阅」按钮的提交状态：done 终态不可再点，error 可点重试。 */
type GrabState = "idle" | "submitting" | "done" | "error";

const GRAB_LABEL: Record<GrabState, AppMessageKey> = {
  idle: "search.grab.idle",
  submitting: "search.grab.submitting",
  done: "search.grab.done",
  error: "search.grab.error",
};

/**
 * 手动选种按钮：仅在选种模式（GrabContext 非空）出现在下载按钮旁。
 * 把当前搜索结果行原样交给 subscriptions.download-selected-torrent；
 * 身份对不上/没有可满足缺口时后端给可读中文错误，进 toast 并可重试。
 */
function GrabButton({ hit, className }: { hit: TorrentHit; className: string }) {
  const t = useTranslations();
  const grabFor = useContext(GrabContext);
  const toast = useToast();
  const [state, setState] = useState<GrabState>("idle");
  if (!grabFor || !hit.download_url) return null;

  const grab = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (state === "submitting" || state === "done") return;
    setState("submitting");
    try {
      const { units } = await downloadSelectedTorrentForSubscription(grabFor.id, {
        site_id: hit.site_id,
        torrent_id: hit.torrent_id,
        title: hit.title,
        subtitle: hit.subtitle,
        category: hit.category,
        attrs: (hit.attrs as unknown as Record<string, unknown>) ?? null,
        download_url: hit.download_url,
        size_bytes: hit.size_bytes,
        seeders: hit.seeders,
        is_free: hit.free,
        hit_and_run: hit.hit_and_run,
        publish_time: hit.upload_time,
        ...(grabFor.replaceFileId != null ? { replace_file_id: grabFor.replaceFileId } : {}),
      });
      setState("done");
      toast.success(t("search.grab.success", { title: grabFor.title, count: units.length }));
    } catch (err) {
      setState("error");
      toast.error(err instanceof Error ? err.message : t("search.grab.failed"));
    }
  };

  return (
    <button
      type="button"
      onClick={(e) => void grab(e)}
      disabled={state === "submitting"}
      title={t("search.grab.directHint", { title: grabFor.title })}
      className={`${className}${state === "done" ? " cursor-default opacity-75" : ""}${
        state === "submitting" ? " cursor-wait opacity-75" : ""
      }`}
    >
      {state === "idle" && grabFor.replaceFileId != null
        ? t("search.grab.replaceIdle")
        : t(GRAB_LABEL[state])}
    </button>
  );
}

/**
 * 做种数的健康度着色：让"这个种还活不活跃"变成扫一眼即得的预注意特征，
 * 不用逐行读数字。0=死种警示红，<5=濒危琥珀，≥100=充沛绿加粗，其余常规绿。
 */
function seederTone(n: number): string {
  if (n === 0) return "text-[#ff9a9a]";
  if (n < 5) return "text-[#fbbf24]";
  if (n >= 100) return "font-semibold text-[var(--ok)]";
  return "text-[#79d193]";
}

/**
 * 解析展示名：优先小模型抽取的片名，中文主名在前、外文主名做次级标注；
 * 只有外文名时它就是主名。两者都提取不到返回 null，调用方回退原始种子名。
 */
function parsedName(hit: TorrentHit): { primary: string; secondary: string | null } | null {
  const zh = hit.attrs?.titles_zh?.[0] ?? null;
  const en = hit.attrs?.titles_en?.[0] ?? null;
  if (zh) return { primary: zh, secondary: en };
  if (en) return { primary: en, secondary: null };
  return null;
}

/** 悬停提示：原始种子名 + 站点副标题（片名展示成解析结果后，原始信息从这里看）。 */
function rawTitleTooltip(hit: TorrentHit): string {
  return [hit.title, hit.subtitle].filter(Boolean).join("\n");
}

/**
 * 版本规格摘要（分组模式的行标题）：片名已由组头承担，行内只描述这个版本
 * 与同组其他版本的差异——季集 + 分辨率 + 片源/Remux + 编码 + HDR + 字幕 + 音轨
 * + 压制组。
 */
function specSummary(attrs: TorrentAttrs, locale: AppLocale): string | null {
  const parts = [
    seasonEpLabel(attrs),
    attrs.resolution,
    ...(attrs.platforms ?? []).map(value => platformLabel(value, locale)),
    attrs.media_source,
    attrs.remux && "Remux",
    attrs.video_codec,
    ...attrs.hdr,
    compactSubtitleBadge(attrs, locale),
    compactAudioBadge(attrs, locale),
    ...attrs.audio.slice(0, 2),
    attrs.release_group,
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : null;
}

/**
 * 行布局采用「左弹性标题区 + 右固定数字网格 + 操作区」三段式：
 * 体积/做种/完成/时间锁定在固定宽度的 2×2 网格里右对齐，跨行位置完全一致——
 * 眼睛沿一条垂直线扫下来即可完成全列表对比（Kayak/qBittorrent 式扫描列），
 * 不再混在自由流动的 meta 文本里逐行找数字。
 *
 * memo 化：流式搜索每批新结果都会重渲染整个列表，已有行的 hit 引用不变，
 * 比对通过即整行跳过——上千行时这是流式期间卡顿与否的分界。
 */
const TorrentRow = memo(function TorrentRow({
  hit,
  grouped = false,
  showRawTitles = false,
}: {
  hit: TorrentHit;
  grouped?: boolean;
  /** 列表模式直接展示站点原始种子名与副标题，不使用扩充层解析出的片名。 */
  showRawTitles?: boolean;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const [actionsOpen, setActionsOpen] = useState(false);
  const size = hit.size ?? formatBytes(hit.size_bytes);
  const name = showRawTitles ? null : parsedName(hit);
  const complete = completeLabel(hit.attrs, locale);
  // 分组模式且片名已解析：片名由组头承担，行标题换成版本规格摘要
  const asSpecRow = grouped && name !== null;
  const spec = asSpecRow && hit.attrs ? specSummary(hit.attrs, locale) : null;
  return (
    // 行底不用 backdrop-filter：结果动辄上千行，每行一个独立的实时模糊合成层，
    // 滚动时 GPU 要逐层重采样背后内容，是搜索页掉帧的主因；页面蒙版本就压暗了
    // 背景，行底改用更实的半透明底色，观感几乎一致。content-visibility 让
    // 视口外的行跳过布局与绘制，长列表滚动/更新只付可见行的成本。
    <li className="group relative rounded-2xl border border-white/[0.06] bg-[rgba(16,18,25,0.82)] px-4 py-3.5 transition-all [contain-intrinsic-size:auto_72px] [content-visibility:auto] hover:-translate-y-px hover:border-white/[0.13] hover:bg-[rgba(22,25,33,0.9)] hover:shadow-[0_12px_30px_-18px_rgba(0,0,0,0.8)]">
      {/* 移动端把整行作为一个轻量操作入口，不再让详情/下载常驻盖住正文。
          按钮本身透明且只在窄屏存在，滚动手势仍交给浏览器原生处理。 */}
      {(hit.detail_url || hit.download_url) && (
        <button
          type="button"
          aria-label={t("search.torrent.openActions", { title: hit.title })}
          onClick={() => setActionsOpen(true)}
          className="absolute inset-0 z-10 hidden cursor-pointer rounded-2xl max-md:block [@media(hover:none)]:block"
        />
      )}
      <div className="flex items-center gap-5">
        {/* 标题优先，来源和属性下沉为辅助信息，避免徽标抢走首屏注意力。 */}
        <div className="min-w-0 flex-1">
          {asSpecRow ? (
            <p
              title={rawTitleTooltip(hit)}
              className="truncate text-ui font-medium leading-5 text-[var(--text)]"
            >
              {spec ?? hit.title}
            </p>
          ) : name ? (
            // 解析出片名：标题行 = 主名 + 外文名 + 年份，原始种子名/副标题收进悬停提示
            <p
              title={rawTitleTooltip(hit)}
              className="truncate text-ui font-medium leading-5 text-[var(--text)]"
            >
              {name.primary}
              {name.secondary && (
                <span className="ml-2 text-sub font-normal text-[var(--text-muted)]">
                  {name.secondary}
                </span>
              )}
              {hit.attrs?.year != null && (
                <span className="tnum ml-2 text-sub font-normal text-[var(--text-faint)]">
                  {hit.attrs.year}
                </span>
              )}
            </p>
          ) : (
            <p className="truncate text-ui font-medium leading-5 text-[var(--text)]">
              {hit.title}
            </p>
          )}
          {((!name && hit.subtitle) || hit.site_category_name) && (
            <p className="mt-0.5 flex items-baseline gap-2 text-sub text-[var(--text-muted)]">
              {!name && hit.subtitle && (
                <span className="min-w-0 truncate">{hit.subtitle}</span>
              )}
              {hit.site_category_name && (
                <span className="shrink-0 text-caption text-[var(--text-faint)]">
                  {hit.site_category_name}
                </span>
              )}
            </p>
          )}
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <span className="shrink-0 rounded-md bg-white/[0.06] px-1.5 py-0.5 text-micro font-medium text-[var(--accent-2)]">
              {hit.site_name}
            </span>
            {/* 全集徽标紧跟站点：属于资源身份而非促销，任何行模式都展示 */}
            {complete && <span className={COMPLETE_BADGE_CLS}>{complete}</span>}
            <PromoBadges hit={hit} />
            {/* 规格行模式下不再重复属性徽标（规格已在行标题里） */}
            {hit.attrs && !asSpecRow && <AttrBadges attrs={hit.attrs} />}
          </div>
        </div>

        {/* 固定指标列带短标签，数值的含义无需靠图标猜测，跨行仍可垂直比较。 */}
        <div className="tnum hidden shrink-0 grid-cols-[70px_78px_78px] gap-x-3 text-right text-caption lg:grid">
          <Metric label={t("search.torrent.size")} value={size || "—"} />
          <Metric label={t("search.torrent.peers")} value={<><span className={seederTone(hit.seeders)}>{hit.seeders}</span><span className="text-[var(--text-faint)]"> / {hit.leechers}</span></>} />
          <Metric
            label={hit.snatched > 0 ? t("search.torrent.completed", { count: hit.snatched }) : t("search.torrent.published")}
            value={hit.upload_time ? formatRelativeTime(hit.upload_time, locale) : "—"}
            title={hit.upload_time ? formatDateTime(hit.upload_time, locale) : undefined}
          />
        </div>

        {/* 操作区默认收起，hover 整行或键盘聚焦时再浮现：列表静止时专注内容，
            同时保留 focus-within，确保键盘用户可以访问操作。渐变遮罩覆盖下方指标列，
            避免按钮出现时文字相互叠压。手机端统一使用底部操作抽屉。 */}
        {(hit.detail_url || hit.download_url) && (
          <div className="pointer-events-none absolute inset-y-0 right-2 flex items-center gap-1.5 rounded-r-2xl bg-gradient-to-l from-[rgba(20,23,31,0.98)] from-65% to-transparent pl-16 pr-2 opacity-0 transition-opacity duration-150 group-hover:pointer-events-auto group-hover:opacity-100 group-focus-within:pointer-events-auto group-focus-within:opacity-100 max-md:hidden [@media(hover:none)]:hidden">
            {hit.detail_url && (
              <a
                href={hit.detail_url}
                target="_blank"
                rel="noreferrer"
                className="btn-glass h-7 px-3 text-caption text-[var(--text-muted)]"
              >
                {t("search.torrent.details")}
              </a>
            )}
            <GrabButton
              hit={hit}
              className="flex h-7 items-center rounded-full border border-[var(--info-soft)]/50 bg-[var(--info-soft)]/20 px-3 text-caption font-medium text-[var(--info-text)] transition-colors hover:bg-[var(--info-soft)]/35"
            />
            <DownloadButton
              hit={hit}
              className="btn-accent flex h-7 items-center rounded-full px-3 text-caption font-medium"
            />
          </div>
        )}
      </div>
      <TorrentActionsSheet
        hit={hit}
        open={actionsOpen}
        onClose={() => setActionsOpen(false)}
      />
    </li>
  );
});

/**
 * 移动端单条种子的操作抽屉。列表正文只承担比较信息，详情、投给订阅和下载
 * 收口到一次点按后的 bottom sheet；桌面端仍沿用行/海报 hover 操作层。
 * 抽屉复用 Modal，因此遮罩关闭、Esc 与安全区处理和全站其他移动弹窗一致。
 */
function TorrentActionsSheet({
  hit,
  open,
  onClose,
  onViewImages,
}: {
  hit: TorrentHit;
  open: boolean;
  onClose: () => void;
  /** 海报模式可从抽屉继续进入图片灯箱；列表模式不提供。 */
  onViewImages?: () => void;
}) {
  const locale = useLocale();
  const t = useTranslations();
  const name = parsedName(hit);
  const displayTitle = name?.primary ?? hit.title;
  const secondaryTitle = name ? hit.title : hit.subtitle;
  const size = hit.size ?? formatBytes(hit.size_bytes);

  return (
    <Modal open={open} onClose={onClose} label={t("search.torrent.actionsTitle", { title: displayTitle })}>
      <div className="px-4 pb-5 pt-2">
        <div className="mx-auto mb-3 h-1 w-10 rounded-full bg-white/20" aria-hidden="true" />
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <p className="truncate text-ui font-semibold text-[var(--text)]">{displayTitle}</p>
            {secondaryTitle && (
              <p className="mt-1 line-clamp-2 text-caption leading-5 text-[var(--text-muted)]">
                {secondaryTitle}
              </p>
            )}
            <p className="tnum mt-1 text-caption text-[var(--text-faint)]">
              {[
                hit.site_name,
                size,
                t("search.torrent.seederCount", { count: hit.seeders }),
                hit.upload_time ? formatRelativeTime(hit.upload_time, locale) : null,
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
          </div>
          <button
            type="button"
            aria-label={t("search.torrent.closeActions")}
            onClick={onClose}
            className="touch-target flex size-8 shrink-0 items-center justify-center rounded-full bg-white/[0.06] text-[var(--text-muted)]"
          >
            <XIcon className="size-4" />
          </button>
        </div>

        <div className="mt-5 grid gap-2">
          {onViewImages && (
            <button
              type="button"
              onClick={onViewImages}
              className="btn-glass flex h-11 w-full items-center justify-center gap-2 text-ui font-medium text-[var(--text)]"
            >
              <PhotoIcon className="size-4" />
              {t("search.torrent.browseImages")}
            </button>
          )}
          {hit.detail_url && (
            <a
              href={hit.detail_url}
              target="_blank"
              rel="noreferrer"
              onClick={onClose}
              className="btn-glass flex h-11 w-full items-center justify-center text-ui font-medium text-[var(--text)]"
            >
              {t("search.torrent.viewDetails")}
            </a>
          )}
          <GrabButton
            hit={hit}
            className="flex h-11 w-full items-center justify-center rounded-full border border-[var(--info-soft)]/50 bg-[var(--info-soft)]/20 text-ui font-medium text-[var(--info-text)] transition-colors active:bg-[var(--info-soft)]/35"
          />
          <DownloadButton
            hit={hit}
            className="btn-accent flex h-11 w-full items-center justify-center rounded-full text-ui font-medium"
          />
        </div>
      </div>
    </Modal>
  );
}

/** 列表指标单元：固定标签 + 数值的两级层次，让密集数字仍然可快速扫读。 */
function Metric({
  label,
  value,
  title,
}: {
  label: string;
  value: React.ReactNode;
  title?: string;
}) {
  return (
    <span title={title} className="flex min-w-0 flex-col gap-0.5">
      <span className="truncate text-micro text-[var(--text-faint)]">{label}</span>
      <span className="truncate text-[var(--text-muted)]">{value}</span>
    </span>
  );
}

/** 促销角标：免费 / 打折下载系数 / 双倍上传 / H&R 考核。 */
function PromoBadges({ hit }: { hit: TorrentHit }) {
  const t = useTranslations();
  const badges: { text: string; cls: string }[] = [];
  if (hit.free || hit.download_volume_factor === 0) {
    badges.push({ text: t("search.torrent.free"), cls: "bg-[var(--ok)]/15 text-[#79d193]" });
  } else if (hit.download_volume_factor < 1) {
    badges.push({
      text: `${Math.round(hit.download_volume_factor * 100)}%`,
      // 折扣软底徽章：基色/文字拆 --info-soft / --info-text-2（Netflix 收敛白/灰）
      cls: "bg-[var(--info-soft)]/15 text-[var(--info-text-2)]",
    });
  }
  if (hit.upload_volume_factor > 1) {
    badges.push({
      text: t("search.torrent.uploadFactor", { factor: hit.upload_volume_factor }),
      cls: "bg-[#c792ff]/15 text-[#c8a6ff]",
    });
  }
  if (hit.hit_and_run) {
    badges.push({ text: "H&R", cls: "bg-[#f59e0b]/15 text-[#fbbf24]" });
  }
  return (
    <>
      {badges.map((b) => (
        <span
          key={b.text}
          className={`rounded-md px-1.5 py-0.5 text-micro font-semibold ${b.cls}`}
        >
          {b.text}
        </span>
      ))}
    </>
  );
}

/** 每行常显的属性徽标上限；超出部分折叠成 +N（悬停看全部）。 */
const MAX_ATTR_BADGES = 4;

/**
 * 扩充属性徽标（降噪版）：按信息量优先级取前 4 个常显，其余折叠成 +N。
 *
 * 等权重小徽标超过 4-5 个后可读性反而下降（chip fatigue），且分辨率/片源/编码
 * 这些维度在顶部筛选栏已可见可筛。优先级：季集（剧集的关键标识）> 分辨率 >
 * Remux > HDR > 字幕 > 压制组（PT 用户在意）> 片源 > 编码 > 音频。
 * 影视类型不再入列——顶部的类型分段切换已表达同一信息，每行重复是纯冗余。
 * 标题串（release name）本身也完整携带这些属性，+N 悬停即见全部。
 */
/** 题材轴的中文标签（attrs.content_type → 徽标文案）。 */
const CONTENT_TYPE_LABEL: Record<string, AppMessageKey> = {
  anime: "search.contentType.anime",
  documentary: "search.contentType.documentary",
  variety: "search.contentType.variety",
  music: "search.contentType.music",
};

function AttrBadges({ attrs }: { attrs: TorrentAttrs }) {
  const locale = useLocale();
  const t = useTranslations();
  const chips: { text: string; cls?: string }[] = [];
  const seasonEp = seasonEpLabel(attrs);
  if (seasonEp) chips.push({ text: seasonEp, cls: "text-[var(--accent-2)]" });
  if (attrs.content_type && CONTENT_TYPE_LABEL[attrs.content_type]) {
    chips.push({ text: t(CONTENT_TYPE_LABEL[attrs.content_type]), cls: "text-[#f0b6d8]" });
  }
  if (attrs.resolution) chips.push({ text: attrs.resolution });
  if (attrs.remux) chips.push({ text: "Remux", cls: "text-[var(--info-text-2)]" });
  for (const v of attrs.hdr) chips.push({ text: v, cls: "text-[#c8a6ff]" });
  const subBadge = compactSubtitleBadge(attrs, locale);
  if (subBadge) chips.push({ text: subBadge, cls: "text-[#7ee2b8]" });
  const audioBadge = compactAudioBadge(attrs, locale);
  if (audioBadge) chips.push({ text: audioBadge, cls: "text-[#ffd08a]" });
  if (attrs.release_group) chips.push({ text: attrs.release_group, cls: "text-[var(--accent)]" });
  for (const v of attrs.platforms ?? []) {
    chips.push({ text: platformLabel(v, locale), cls: "text-[#8fd8ff]" });
  }
  if (attrs.media_source) chips.push({ text: attrs.media_source });
  if (attrs.video_codec) chips.push({ text: attrs.video_codec });
  for (const v of attrs.audio.slice(0, 2)) chips.push({ text: v });
  if (!chips.length) return null;

  const shown = chips.slice(0, MAX_ATTR_BADGES);
  const folded = chips.slice(MAX_ATTR_BADGES);
  return (
    <>
      {shown.map((c) => (
        <span
          key={c.text}
          className={`rounded-md bg-white/[0.05] px-1.5 py-0.5 text-micro ${c.cls ?? "text-[var(--text-muted)]"}`}
        >
          {c.text}
        </span>
      ))}
      {folded.length > 0 && (
        <span
          title={folded.map((c) => c.text).join(" · ")}
          className="tnum cursor-default rounded-md bg-white/[0.05] px-1.5 py-0.5 text-micro text-[var(--text-faint)]"
        >
          +{folded.length}
        </span>
      )}
    </>
  );
}

/**
 * 季集摘要："S02E03"、"S01-S05"、"E19-E20"。只描述观测值：seasons/episodes
 * 为空时不硬造；全集包的逐集列表是噪音，complete 时不列集（"全集"信息
 * 由独立的全集徽标承担，见 completeLabel）。
 */
function seasonEpLabel(attrs: TorrentAttrs): string | null {
  const pad = (n: number) => String(n).padStart(2, "0");
  const range = (nums: number[], prefix: string) =>
    nums.length === 1
      ? `${prefix}${pad(nums[0])}`
      : `${prefix}${pad(nums[0])}-${prefix}${pad(nums[nums.length - 1])}`;

  const parts: string[] = [];
  if (attrs.seasons.length === 1 && attrs.episodes.length) {
    parts.push(`S${pad(attrs.seasons[0])}${range(attrs.episodes, "E")}`);
  } else {
    if (attrs.seasons.length) parts.push(range(attrs.seasons, "S"));
    if (attrs.episodes.length && !attrs.complete) parts.push(range(attrs.episodes, "E"));
  }
  return parts.length ? parts.join(" ") : null;
}

/**
 * 全集徽标文案：明确标注全集（"全N集"/COMPLETE）的资源返回"全N集"/"全集"，
 * 其余返回 null。所有展示形态（分组行/列表行/海报卡/组头）共用此判定，
 * 徽标样式也统一走 COMPLETE_BADGE_CLS——全集包是"一把带走"的下载决策关键，
 * 用区别于普通属性 chip 的渐变描边样式让它跳出来。
 */
function completeLabel(attrs: TorrentAttrs | null, locale: AppLocale): string | null {
  const t = appTranslator(locale);
  if (attrs?.complete !== true) return null;
  return attrs.episodes_total ? t("search.torrent.completeCount", { count: attrs.episodes_total }) : t("search.torrent.complete");
}

/** 全集徽标的统一样式（列表/分组/组头）；海报卡用实底变体叠图可读。
 * 蓝紫渐变走 --info-grad-a/b、文字/描边走 --info-text / --info-soft：
 * 银玻璃保值（= 原字面量），Netflix 收敛为白平底白字（双主题拆色）。 */
const COMPLETE_BADGE_CLS =
  "rounded-md bg-gradient-to-r from-[var(--info-grad-a)]/25 to-[var(--info-grad-b)]/25 px-1.5 py-0.5 text-micro font-semibold text-[var(--info-text)] ring-1 ring-inset ring-[var(--info-soft)]/35";

/* —— 占位 / 空态 —— */

/**
 * 页头底部的搜索进度条：start 事件未到（不知道站点数）时是来回扫光的
 * 不定进度，之后按「已完成站点 / 总站点」比例填充；完成后随 header 收起。
 */
function SearchProgressBar({ settled, total }: { settled: number; total: number }) {
  return (
    <div className="relative mt-3 h-[2px] overflow-hidden rounded-full bg-white/[0.07]">
      {total === 0 ? (
        <span className="progress-sweep absolute inset-y-0 w-2/5 rounded-full bg-gradient-to-r from-transparent via-[var(--accent)] to-transparent" />
      ) : (
        <span
          className="absolute inset-y-0 left-0 rounded-full bg-gradient-to-r from-[var(--accent)] to-[var(--accent-2)] transition-[width] duration-500 ease-out"
          // 起步给 6% 的可见进度：0 个站点完成时进度条也不该是空的，用户要能看到"已经开始了"
          style={{ width: `${Math.max(6, (settled / total) * 100)}%` }}
        />
      )}
    </div>
  );
}

/** 骨架标题条的宽度序列：错落模拟真实标题长短不一，行数也由它决定。 */
const SKELETON_TITLE_WIDTHS = ["72%", "58%", "80%", "64%", "70%", "52%"];

/**
 * 首批结果到达前的等待态：状态行（旋转指示 + 正在搜索几个站点）+ 模拟结果行
 * 结构的 shimmer 骨架（徽标排 / 标题条 / 元信息条），逐行错峰扫光、透明度递减。
 * 结果是流式渐进的，通常最快的站点亚秒级就会替换掉这里。
 */
function SkeletonList({ siteCount }: { siteCount: number }) {
  const t = useTranslations();
  return (
    <div>
      <div className="text-on-image flex items-center gap-2 px-1 pb-3 text-sub text-[rgba(243,245,249,0.8)]">
        <svg
          viewBox="0 0 24 24"
          className="size-3.5 animate-spin text-[var(--accent)]"
          fill="none"
          stroke="currentColor"
          strokeWidth={2.5}
          strokeLinecap="round"
          aria-hidden="true"
        >
          <path d="M12 3a9 9 0 1 1-9 9" />
        </svg>
        {siteCount > 0
          ? t("search.results.searchingSites", { count: siteCount })
          : t("search.results.connecting")}
      </div>
      <ul className="space-y-2" aria-hidden="true">
        {SKELETON_TITLE_WIDTHS.map((width, i) => (
          <li
            key={i}
            className="solid-card rounded-2xl border border-white/[0.05] bg-[rgba(14,16,22,0.35)] px-4 py-3 backdrop-blur-xl"
            style={{ opacity: 1 - i * 0.13, "--stagger": `${i * 120}ms` } as React.CSSProperties}
          >
            {/* 徽标排：站点名 + 属性小徽标 */}
            <div className="flex items-center gap-1.5">
              <span className="skeleton-block h-[17px] w-14 rounded-md" />
              <span className="skeleton-block h-[17px] w-10 rounded-md" />
              <span className="skeleton-block h-[17px] w-12 rounded-md" />
            </div>
            {/* 标题条 */}
            <div className="skeleton-block mt-2.5 h-[13px] rounded-md" style={{ width }} />
            {/* 元信息条：体积 / 做种 / 下载 / 日期 */}
            <div className="mt-2.5 flex items-center gap-3">
              <span className="skeleton-block h-[10px] w-14 rounded" />
              <span className="skeleton-block h-[10px] w-9 rounded" />
              <span className="skeleton-block h-[10px] w-9 rounded" />
              <span className="skeleton-block h-[10px] w-16 rounded" />
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

function EmptyHint({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="flex min-h-[240px] flex-col items-center justify-center text-center">
      <p className="text-on-image text-body-lg font-medium text-white">{title}</p>
      <p className="text-on-image mt-1.5 max-w-sm text-ui leading-6 text-[rgba(243,245,249,0.82)]">
        {hint}
      </p>
    </div>
  );
}

/* —— 工具函数 —— */
function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "";
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let value = bytes;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return `${value.toFixed(value >= 100 || i === 0 ? 0 : 1)} ${units[i]}`;
}

function sortOptions(locale: AppLocale) {
  const t = appTranslator(locale);
  return SORT_OPTIONS.map(option => ({ ...option, label: t(option.label) }));
}

function smartSortOptions(locale: AppLocale) {
  const t = appTranslator(locale);
  return SMART_SORT_OPTIONS.map(option => ({ ...option, label: t(option.label) }));
}

function chipDims(locale: AppLocale) {
  const t = appTranslator(locale);
  return CHIP_DIMS.map(option => ({ ...option, title: t(option.title) }));
}

function viewOptions(locale: AppLocale) {
  const t = appTranslator(locale);
  return VIEW_OPTIONS.map(option => ({ ...option, label: t(option.label), hint: t(option.hint) }));
}

/** A marked site reason updates in place; unknown provider text remains verbatim. */
function siteError(site: SiteProgress, locale: AppLocale): string | null {
  const t = appTranslator(locale);
  const key = site.error_key as AppMessageKey | undefined;
  return key && t.has(key) ? t(key, site.error_params ?? {}) : site.error;
}
