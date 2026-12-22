"use client";

import { useLocale, useTranslations } from "next-intl";
import { appTranslator } from "@/lib/i18n/translate";
import type { AppLocale } from "@/lib/i18n/negotiate";
import type { CSSProperties, ReactNode } from "react";
import { Children, Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";

import * as DropdownMenu from "@radix-ui/react-dropdown-menu";

import type { Route } from "next";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { DeleteFollowUps, DeleteOptions, useDeletePreview } from "@/components/library-delete-options";
import { AddToCollectionDialog } from "@/components/add-to-collection-dialog";
import { useHeroEdgeColor } from "@/lib/hero-edge-color";
import { ArtworkPickerDialog } from "@/components/artwork-picker-dialog";
import { AirScheduleDialog, AirScheduleSummary } from "@/components/library-air-schedule";
import { daysBetween, episodeTone, formatAirDay, formatWeekday } from "@/lib/air-schedule";
import { BrandLoader } from "@/components/brand-loader";
import { CastRow } from "@/components/cast-row";
import { ChapterStrip } from "@/components/chapter-strip";
import {
  ExternalPlayerEpisodeMenu,
  ExternalPlayerSplitButton,
} from "@/components/external-player-menu";
import { LibraryRelatedRows } from "@/components/library-related-rows";
import { MediaTrackRows } from "@/components/media-track-rows";
import { PAGE_NAV_BUTTON_CLASS } from "@/components/page-nav";
import { useResolvedTheme } from "@/themes/registry";
import { HScroller } from "@/components/h-scroller";
import {
  CheckIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  CloudDriveIcon,
  FolderIcon,
  HeartIcon,
  MoreIcon,
  PlayIcon,
  TrashIcon,
} from "@/components/icons";
import { useConfirm, useToast } from "@/components/feedback";
import { Modal } from "@/components/modal";
import { DetailAirStatusLabel } from "@/components/poster-badges";
import { PosterImage } from "@/components/poster-image";
import {
  markPlayIntent,
  pickedVersionFileId,
  playHref,
  rememberPlayerReturnPath,
} from "@/lib/player/play-links";
import { preloadHlsEngine } from "@/lib/player/engine";
import { getCapabilitySnapshot } from "@/lib/player/capability";
import { ReidentifyDialog } from "@/components/reidentify-dialog";
import { ShareDialog } from "@/components/share-dialog";
import { Tooltip } from "@/components/tooltip";
import {
  type FileCloudCopy,
  type ItemDeleteResult,
  type LibraryChapter,
  type LibraryEpisode,
  type LibraryItemDetail,
  type LibraryItemFile,
  type MediaLibrary,
  type SeasonAirSchedule,
  type SeasonEpisodes,
  type TransferPreview,
  type TransferStatus,
  deleteLibraryFile,
  deleteLibraryItem,
  getItemEpisodes,
  getLibrary,
  getLibraryItemDetail,
  getLibraryItemTransferStatus,
  listLibraries,
  previewItemTransfer,
  purgeLibraryFile,
  refreshItemMetadata,
  regenerateItemChapterImages,
  restoreLibraryFile,
  transferLibraryItem,
} from "@/lib/api/libraries";
import {
  type PlaybackExternalLinkRequest,
  type PlaybackUnit,
  type PlaybackWatchState,
  fetchPlaybackMarks,
  fetchResumeState,
  clearPlaybackHistory,
  setPlaybackMarks,
} from "@/lib/api/playback";
import { type ShareView, getItemShare } from "@/lib/api/shares";
import { useSubscribeEntry } from "@/components/subscribe-entry";
import { libraryKindLabels } from "@/lib/media-types";
import { getDiscoveryReturnPath } from "@/lib/discovery-return-path";
import { scopeOfMediaKind } from "@/lib/categories";
import { buildSearchPath, titleSearchAlso } from "@/lib/search-url";
import { formatBytes, formatRuntimeMinutes, formatVideoResolution } from "@/lib/format";
import { formatClock } from "@/lib/player/timeline";
import { USER_LOWEST_SOURCE, mediaSourceDisplayLabel } from "@/lib/media-source-annotation";
import { useDoubanAppHref } from "@/lib/douban-app-link";
import { useBackNavigation } from "@/lib/back-navigation";
import { useBackdrop } from "@/lib/backdrop";
import { useIsMobile } from "@/lib/use-media-query";
import { IMAGE_ASPECT, imageUrl, screenImageWidth } from "@/lib/image-proxy";
import { useDetailHeroImageWidth } from "@/lib/image-resolution";
import { languageLabel } from "@/lib/language-labels";
import { invalidateLibraryDetailSnapshot } from "@/lib/library-detail-snapshot";
import { refreshItemConfirm, rereadItemNfoConfirm } from "@/lib/library-confirm";
import { usePermissions } from "@/lib/permissions";
import { formatClockTime, formatDateTime, formatRelativeTime } from "@/lib/time";
import {
  type EpisodeRange,
  episodeRangeLabel,
  episodeRanges,
  rangeContaining,
  rangeEntry,
  seasonAnchor,
} from "@/lib/episode-ranges";
import { useLayout } from "@/lib/ui-prefs";
import { usePageTitle } from "@/lib/use-page-title";
import { useVisiblePolling } from "@/lib/use-visible-polling";

/** 剧集详情页当前选中的分集上下文，供 Hero 与分集区共享同一份数据。
    文件类型是泛型：影片分享页（components/share/）复用分集区时文件视图更窄。 */
export interface SelectedEpisodeContext<F = LibraryItemFile> {
  seasonNumber: number;
  episode: LibraryEpisode;
  files: F[];
}

/** 分集区需要的条目最小形状（详情视图与分享页的访客视图都满足）。 */
export interface EpisodeSectionItem<F extends { id: number; season_number: number }> {
  media_item_id: number;
  file_count: number;
  seasons: number[];
  files: F[];
}

/**
 * 媒体库条目详情页（/library/[id]/item/[mediaItemId]）——与发现页详情
 * （MediaDetailView，纯 TMDB 实时数据）职责不同：这里回答的是
 * 「**我拥有的这份拷贝**是什么」，全部信息来自本地刮削成果与文件本体：
 *
 *   1. 沉浸背景（全站背景临时换成本片剧照）优先条目目录里的 fanart（本地美术图接口），其次 TMDB 剧照；
 *   2. 简介 / 风格 / 片长 / 演职员来自条目目录的 NFO（TMM/Emby 刮削产物）；
 *   3. 片源规格来自 ffprobe 对文件本体的探测；基础信息展示当前文件的音轨 / 字幕，
 *      底部文件区按物理文件折叠尺寸 / 视频 / 码率，剧集只展示当前选中集；
 *   4. 底部文件区默认只列原始文件名，悬浮看物理路径——识别错了
 *      用户要能立刻知道"这是哪个文件"，同时不让技术信息压过影片本身；
 *   5. 条目级操作：重新识别（识别器升级后的翻案通道）与删除（唯一会
 *      真删磁盘的入口，整个刮削目录一起清，二次确认）。文件行与分集
 *      文件卡上另有单文件删除（多版本洗掉一个 / 删某集重下，同样二次
 *      确认；最后一个文件升级为整条目删除）。
 */
export function LibraryItemDetailView({
  libraryId,
  mediaItemId,
  returnTo,
  fromRecent = false,
  initialSeason,
  initialEpisode,
}: {
  libraryId: number;
  mediaItemId: number;
  returnTo?: string;
  /** 从媒体库首页最近观看进入：左上角返回首页，而不是条目所在的单库库存页。 */
  fromRecent?: boolean;
  initialSeason?: number;
  initialEpisode?: number;
}) {
  const t = useTranslations();
  const locale = useLocale();
  const { canGrabForSubscription, canManageLibraries, canSearchTorrents, isAdmin } = usePermissions();
  // 洗版入口（quality-upgrade.md §13.3/§13.5）：有订阅并入既有订阅，无订阅走
  // 订阅弹层的洗版变体（库存季预填、建完自动接一轮洗版）
  const { canSubscribe, subscriptionOf, open: openSubscribe } = useSubscribeEntry();
  const router = useRouter();
  const discoveryReturnPath = getDiscoveryReturnPath(returnTo);
  const confirm = useConfirm();
  const toast = useToast();
  const [detail, setDetail] = useState<LibraryItemDetail | null>(null);
  const [library, setLibrary] = useState<MediaLibrary | null>(null);
  const [failed, setFailed] = useState(false);
  // 「修正识别结果」弹窗：重走识别链出结论 → 用户拍板 → 才落库。
  // 拍板后不立刻重拉详情——文件全改挂走时本页会 404 翻成兜底态、把弹窗
  // 连同"✓ 已改挂为《X》"的回执一起卸掉，分裂成多组时更是没法接着处理
  // 剩下的组。改成记一个脏标记，关窗时再刷新
  const [reidentifyOpen, setReidentifyOpen] = useState(false);
  const [reidentifyDirty, setReidentifyDirty] = useState(false);
  // 元数据刷新的失败提示（原先与重识别共用一条横幅）
  const [refreshError, setRefreshError] = useState<string | null>(null);
  // 元数据刷新：**进行中的状态以服务端 detail.scraping 为准**（离开页面、
  // 刷新浏览器、换设备打开都能接着看到）；这个本地态只覆盖"点击到接口
  // 返回"这一小段，避免按钮闪一下没反应
  const [kicking, setKicking] = useState(false);
  // 「更换图片」弹层（手动选海报/背景，选后加锁）
  const [artworkOpen, setArtworkOpen] = useState(false);
  // 分享弹窗（docs/design/media-share.md）：打开前先查当前有效分享，按有无决定形态
  const [shareOpen, setShareOpen] = useState(false);
  const [addToCollectionOpen, setAddToCollectionOpen] = useState(false);
  const [shareInitial, setShareInitial] = useState<ShareView | null>(null);
  // 删除确认弹窗
  const [deleteOpen, setDeleteOpen] = useState(false);
  // 单文件删除确认弹窗（非 null 即打开；多版本洗版 / 删某集重下的入口）
  const [deleteFileTarget, setDeleteFileTarget] = useState<LibraryItemFile | null>(null);
  // 转移到其他库的弹窗（选库 → 预览 → 执行 → 进度 → 结论）
  const [transferOpen, setTransferOpen] = useState(false);
  // 剧集详情的 Hero 与分集区必须指向同一集；电影保持为 null。
  const [selectedSeriesEpisode, setSelectedSeriesEpisode] =
    useState<SelectedEpisodeContext | null>(null);
  // 顶部文件选择器由父级控制，分辨率才能与音轨、字幕同步切换。
  const [selectedTrackFileId, setSelectedTrackFileId] = useState<number | null>(null);
  // 当前播放单元的观看记录（上次看到哪 / 是否看完）。播放按钮据此在
  // 「播放 / 继续观看 / 重新播放」之间切换——null 表示还没问到，按钮先按
  // 「播放」渲染，不为一次可能是全零的查询留骨架。
  const [watched, setWatched] = useState<PlaybackWatchState | null>(null);
  // 整个条目（电影 / 整部剧）的收藏态——与 Jellyfin 客户端在条目页点的心是
  // 同一份数据。null = 还没问到，心先按未收藏渲染。
  const [favorite, setFavorite] = useState<boolean | null>(null);
  // 心 / 对勾的请求进行中：防连点，两个按钮共用一把锁（同一行数据）
  const [marking, setMarking] = useState(false);
  // 在页面内改写了观看状态（对勾）之后让分集区静默重拉：分集卡的绿色对勾
  // 与 Hero 的「已看完」必须同步，但不能重置当前选中的集
  const [episodesVersion, setEpisodesVersion] = useState(0);

  /**
   * 播放入口指向的播放单元（media_item + 季集三元组，与播放器同一套约定）。
   * 电影用 (0, 0) 哨兵；剧集跟随分集区当前选中的那一集，选集变了续播点也要跟着变。
   */
  const playUnit = useMemo<PlaybackUnit | null>(() => {
    if (!detail) return null;
    if (detail.kind !== "tv") {
      // 电影与其他库条目都是单一播放单元 (0, 0)
      return { media_item_id: detail.media_item_id, season_number: 0, episode_number: 0 };
    }
    if (!selectedSeriesEpisode) return null;
    return {
      media_item_id: detail.media_item_id,
      season_number: selectedSeriesEpisode.seasonNumber,
      episode_number: selectedSeriesEpisode.episode.episode_number,
    };
  }, [detail, selectedSeriesEpisode]);

  // 单元三元组的字符串形式：detail 每次轮询都是新对象，直接依赖 playUnit
  // 会让刮削期间每两秒重查一次续播点。
  const playUnitKey = playUnit
    ? `${playUnit.media_item_id}/${playUnit.season_number}/${playUnit.episode_number}`
    : null;

  // 播放键是 button 而不是 <Link>，Next 不会自动预取 /play 的路由包与 RSC
  // 载荷；条目一加载完成就预取，点播放时整整省掉一跳（§6.10 起播链路）。
  // 预取**播放键实际要去的那个地址**：剧集的 /play/{id}/sXXeYY 与电影形态的
  // /play/{id} 是两条路由缓存，只预取后者的话剧集点播放仍要现取一次 RSC 载荷，
  // 那一跳期间条目页原地卡着没有反馈。
  useEffect(() => {
    if (!playUnit) return;
    const season = playUnit.season_number ?? 0;
    const episode = playUnit.episode_number ?? 0;
    const episodic = season > 0 || episode > 0;
    router.prefetch(
      playHref(playUnit.media_item_id, episodic ? { season, episode } : undefined) as Route,
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps -- playUnit 每次轮询都是新对象，按内容键跟随
  }, [router, playUnitKey]);

  // 播放器要用的两样东西趁用户看简介时备好：hls.js 分包（首访约 0.6MB）与本机解码
  // 能力快照（首次要逐个问浏览器 34 次，结果缓存在 localStorage）。都是纯本地 / 静态
  // 资源，不碰服务端和片子
  useEffect(() => {
    if (!detail) return;
    preloadHlsEngine();
    void getCapabilitySnapshot().catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在条目首次加载时备一次
  }, [detail?.media_item_id]);
  useEffect(() => {
    if (!playUnit) {
      setWatched(null);
      return;
    }
    let cancelled = false;
    setWatched(null);
    fetchResumeState(playUnit)
      .then((state) => {
        if (!cancelled) setWatched(state);
      })
      // 查不到续播点不影响起播，按钮退回「播放」即可，不打扰用户
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
    // playUnit 是对象字面量，按内容（三元组）比较
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playUnitKey]);

  useEffect(() => {
    let cancelled = false;
    setFavorite(null);
    fetchPlaybackMarks({ media_item_id: mediaItemId })
      .then((marks) => {
        if (!cancelled) setFavorite(marks.is_favorite);
      })
      // 查不到收藏态不影响浏览，心按未收藏渲染即可
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [mediaItemId]);

  /** 收藏 / 取消收藏整个条目：先翻按钮再请求，失败翻回来并提示。 */
  const toggleFavorite = useCallback(async () => {
    if (marking) return;
    const next = !(favorite ?? false);
    setMarking(true);
    setFavorite(next);
    try {
      const marks = await setPlaybackMarks({ media_item_id: mediaItemId }, { favorite: next });
      setFavorite(marks.is_favorite);
    } catch (e) {
      setFavorite(!next);
      toast.error(e instanceof Error ? e.message : t("library.collections.favoriteFailed"));
    } finally {
      setMarking(false);
    }
  }, [favorite, marking, mediaItemId, toast, t]);

  /**
   * 标记当前播放单元已看 / 未看（电影，或剧集当前选中的那一集）。写完重查一次
   * 续播点而不是本地改字段：标已看会清零续播位置、取消会清零播放次数，这些
   * 结论以服务端为准（与 Jellyfin 客户端点对勾的语义完全一致）。
   */
  const togglePlayed = useCallback(async () => {
    if (marking || !playUnit) return;
    const next = !(watched?.played ?? false);
    setMarking(true);
    try {
      await setPlaybackMarks(playUnit, { played: next });
      setWatched(await fetchResumeState(playUnit));
      setEpisodesVersion((v) => v + 1);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("library.item.markFailed"));
    } finally {
      setMarking(false);
    }
  }, [marking, playUnit, toast, watched, t]);

  const handleTransferFinished = useCallback(
    (targetLibraryId: number) => {
      invalidateLibraryDetailSnapshot(libraryId);
      invalidateLibraryDetailSnapshot(targetLibraryId);
    },
    [libraryId],
  );

  const reload = useCallback(() => {
    setFailed(false);
    Promise.all([
      getLibraryItemDetail(libraryId, mediaItemId),
      getLibrary(libraryId).catch(() => null),
    ])
      .then(([data, lib]) => {
        setDetail(data);
        setLibrary(lib);
      })
      .catch(() => setFailed(true));
  }, [libraryId, mediaItemId]);

  useEffect(() => {
    setDetail(null);
    setRefreshError(null);
    setSelectedSeriesEpisode(null);
    setSelectedTrackFileId(null);
    reload();
  }, [reload]);

  // 沉浸背景：进入本页把全站背景临时换成该片剧照（侧栏、外壳留白一起透出，
  // 不再只铺详情卡片的局部），离开即恢复用户配置的背景——见 lib/backdrop.tsx
  // 的 setOverrideBackdrop。没有横幅剧照时退回海报，覆盖层自己会铺满作氛围色。
  const { setOverrideBackdrop } = useBackdrop();
  const isMobile = useIsMobile();
  const cinema = useLayout() === "cinema";
  const cinemaDesktop = cinema && !isMobile;
  // Netflix 桌面的滚动退场（与发现详情页同一套）：挂 html.hero-live 标记类，
  // 把滚动进度写进 --hero-recede，globals.css 据此给沉浸覆盖层加渐暗 + 模糊、
  // 左侧纯黑遮罩护住上移后的标题。仅桌面启用——手机的剧照是页内 Hero
  // （showMobileHero），滚动容器铺黑已把全站背景层整个挡住，标记类无处生效。
  const scrollRef = useRef<HTMLDivElement>(null);
  const hasDetail = detail !== null;
  useEffect(() => {
    if (!cinemaDesktop) return;
    const root = document.documentElement;
    root.classList.add("hero-live");
    const el = scrollRef.current;
    if (!el) return () => {
      root.classList.remove("hero-live");
      root.style.removeProperty("--hero-recede");
    };
    let frame = 0;
    const sync = () => {
      frame = 0;
      const range = Math.max(320, el.clientHeight * 0.75);
      const progress = Math.min(1, Math.max(0, el.scrollTop / range));
      root.style.setProperty("--hero-recede", progress.toFixed(3));
    };
    const onScroll = () => {
      if (!frame) frame = window.requestAnimationFrame(sync);
    };
    sync();
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      el.removeEventListener("scroll", onScroll);
      if (frame) window.cancelAnimationFrame(frame);
      root.classList.remove("hero-live");
      root.style.removeProperty("--hero-recede");
    };
  }, [cinemaDesktop, hasDetail]);
  // 大图宽度按公式算（桌面整窗铺满、手机按页内 Hero 框铺满，见 useDetailHeroImageWidth）；
  // 量到之前先不取图，免得白拉一张错档的
  const heroWidth = useDetailHeroImageWidth(
    isMobile,
    detail?.backdrop_url ? IMAGE_ASPECT.backdrop : IMAGE_ASPECT.poster,
  );
  const immersiveUrl =
    detail && heroWidth ? imageUrl(detail.backdrop_url ?? detail.poster_url, { width: heroWidth }) : "";
  // 片名 Logo（同 iOS 详情页）：只在银玻璃主题画，Netflix 主题保持文字片名；
  // 加载失败记下那条地址回落文字，换条目（地址变了）自然重试
  const [failedLogo, setFailedLogo] = useState<string | null>(null);
  // Logo 靠固有尺寸撑开（max-w 420 / 手机 260、高 120 / 96 封顶），不能用 srcset
  // （w 描述符会改它的固有尺寸），按最大显示宽 × 屏幕倍率拼一个固定 w
  const logoSrc =
    detail?.logo_url && !cinema && detail.logo_url !== failedLogo
      ? imageUrl(detail.logo_url, { width: screenImageWidth(isMobile ? 260 : 420) })
      : "";
  // 手机也换全站背景，但页面本身不靠它显示：横版剧照铺满又高又窄的整屏只能按高度放大、
  // 从正中裁一条竖条，所以手机上看到的剧照是页内 Hero（mobileHeroSrc），滚动容器铺黑把
  // 全站背景整个挡住。仍然要换，是因为侧栏的液态玻璃折射的就是全站背景
  // （useBackdrop().backdrop）：不换的话展开侧栏透出的是用户自己的壁纸，与页面上的剧照
  // 断成两截。两处是同一个 URL，浏览器只下载一次
  useEffect(() => {
    if (!immersiveUrl) return;
    setOverrideBackdrop(immersiveUrl);
    return () => setOverrideBackdrop(null);
  }, [immersiveUrl, setOverrideBackdrop]);
  // 手机 Hero 用剧照，与桌面同一张：海报在外面的海报墙上已经看过了，进详情页要的是另一张
  // 画面。没有剧照时才退回主图（其他库的抓帧、极少数没刮到剧照的条目）
  const mobileHeroSrc = immersiveUrl;
  // Hero 的框比剧照高：宽度撑满、高约 1.15 倍宽（封顶 62svh，390px 宽的屏上约 448px）。
  // 横版剧照按高度铺满、上下不裁，左右裁掉两边、居中留下人物主体——比按宽度塞下整张
  // （只有 219px 高）多一倍画面，又不像铺满整屏那样只剩中间一条
  const mobileHeroHeight = "min(115vw, 62svh)";
  const showMobileHero = isMobile && mobileHeroSrc !== "";
  // 银玻璃手机：整页底色取大图露出部分的底边色，Hero 底部渐变到同一个颜色
  // （lib/hero-edge-color.ts，与影片详情页、原生 App 同一套）；Netflix 维持纯黑
  const panelHero = showMobileHero && !cinema;
  const [heroEl, setHeroEl] = useState<HTMLDivElement | null>(null);
  const edgeColor = useHeroEdgeColor(panelHero ? mobileHeroSrc : undefined, heroEl);

  // 待回收行的恢复 / 立即清理（library-file-recycle.md §7）。
  // 恢复是可逆动作直接执行；清理真删磁盘，原地待回收的额外讲清断种风险
  const restoreTrashedFile = useCallback(
    async (file: LibraryItemFile) => {
      try {
        await restoreLibraryFile(libraryId, mediaItemId, file.id);
        toast.success(t("library.item.restored", { file: file.file_name }));
        reload();
      } catch (e) {
        toast.error(e instanceof Error ? e.message : t("library.item.restoreFailed"));
      }
    },
    [libraryId, mediaItemId, reload, toast, t],
  );
  const purgeTrashedFile = useCallback(
    async (file: LibraryItemFile) => {
      const seeding = !file.purge_after;
      const ok = await confirm({
        title: t("library.item.purgeTitle", { file: file.file_name }),
        description: seeding
          ? t("library.item.purgeOriginalHint")
          : t("library.item.purgeTrashHint"),
        confirmLabel: t("library.item.purgeNow"),
        cancelLabel: t("library.item.notNow"),
        tone: "danger",
      });
      if (!ok) return;
      try {
        await purgeLibraryFile(libraryId, mediaItemId, file.id);
        toast.success(t("library.item.purged", { file: file.file_name }));
        reload();
      } catch (e) {
        toast.error(e instanceof Error ? e.message : t("library.item.purgeFailed"));
      }
    },
    [confirm, libraryId, mediaItemId, reload, toast, t],
  );

  usePageTitle(detail?.title);
  // 与发现详情页保持同一外链行为：移动端优先唤起豆瓣 App，桌面回落网页。
  const doubanAppHref = useDoubanAppHref(detail?.douban_id);

  // 刮削进行中就轮询到它结束——状态在服务端（detail.scraping），所以
  // **无论刷新是从这个页面发起的、还是别处发起后你才打开这一页**，都会
  // 看到"正在刷新"并在结束时自动呈现新档案/新图；离开页面也不影响后台跑完
  const scrapingNow = Boolean(detail?.scraping) || kicking;
  // 章节场景图在后台生成（打开页面时懒触发）：每 3 秒重拉一次、最多 20 轮，
  // 图一张张补上；超出轮数就不再追（图缺几张不影响使用，下次打开继续）
  const chapterPolls = useRef(0);
  useEffect(() => {
    if (!detail?.chapters_pending) chapterPolls.current = 0;
  }, [detail?.chapters_pending]);
  const chaptersPolling =
    Boolean(detail?.chapters_pending) && !detail?.scraping && chapterPolls.current < 20;
  useVisiblePolling(
    () => {
      if (!detail?.scraping) chapterPolls.current += 1;
      getLibraryItemDetail(libraryId, mediaItemId)
        .then(setDetail)
        .catch(() => {});
    },
    detail?.scraping ? 2000 : chaptersPolling ? 3000 : null,
  );

  // 兜底态（加载中/失败）的顶栏：条目标题未知，末项留空——渲染 PageNav 是为了
  // 向外壳登记「本页自带顶栏」，否则移动端全局顶栏（☰ + logo）会先显示再消失，
  // 顶部闪一下；同时转圈期间就有返回键可点。加载态与正文共用同一兜底目标。
  const navFallback = discoveryReturnPath
    ? { label: t("library.item.discoveryDetails"), href: discoveryReturnPath }
    : fromRecent
      ? { label: t("nav.main.library"), href: "/library" as Route }
      : { label: library?.name ?? t("library.item.inventory"), href: `/library/${libraryId}` as Route };
  // 详情页返回导航走主题坑位：Netflix 桌面 = 悬浮返回键 + 页面操作簇
  // （fixed z-30，避开 z-40 顶栏的遮挡），银玻璃与移动端 = PageNav 工具条。
  const { slots } = useResolvedTheme();
  const DetailNav = slots.detailNav;
  const PageActions = slots.pageActions;
  const back = useBackNavigation(navFallback.href);

  if (failed) {
    return (
      // ambient-fallback：同 MediaDetailView——本页豁免全局蒙版，兜底态没有沉浸
      // 背景可铺，文案会压在用户壁纸上，自己带一层底才读得清
      <div className="ambient-fallback flex h-full flex-col">
        <DetailNav title="" fallback={navFallback} onBack={back} />
        <div className="flex flex-1 flex-col items-center justify-center gap-4 px-6 text-center">
          <p className="text-body-lg font-semibold text-[var(--text)]">{t("library.item.loadFailed")}</p>
          <p className="max-w-sm text-ui leading-6 text-[var(--text-muted)]">
            {t("library.item.unavailableHint")}
          </p>
          {/* 失败态的返回出口与全站同一语言：走 useBackNavigation（上方 back，
              有站内历史 router.back()，直达落地 replace 到结构父级），不再用
              <Link replace> 固定跳兜底地址——真实来路优先，兜底只补直达 */}
          <button
            type="button"
            onClick={back}
            className="btn-glass flex items-center gap-2 px-4 py-2 text-ui font-medium text-[var(--text)]"
          >
            <ChevronLeftIcon className="size-4" />
            {t("library.item.backTarget", { target: navFallback.label })}
          </button>
        </div>
      </div>
    );
  }

  if (!detail) {
    return (
      <div className="ambient-fallback flex h-full flex-col">
        <DetailNav title="" fallback={navFallback} onBack={back} />
        <div className="flex flex-1 items-center justify-center gap-2.5 text-ui text-[var(--text-muted)]">
          <BrandLoader className="size-5" />
          {t("library.item.loading")}
        </div>
      </div>
    );
  }

  // 「非剧集」= 单文件叶子：电影与其他库条目的分集区、文件区、播放单元都同一套
  const isMovie = detail.kind !== "tv";
  // 有 TMDB 锚点才有订阅/洗版/外链；本地条目（其他库、影视库里未识别的文件）没有
  const tmdbId = detail.tmdb_id ?? 0;
  // 条目所在库有刮削链，且条目本身来自 TMDB 才有「刷新元数据/更换图片」；
  // 影视库里尚未识别的本地条目只留「修正识别结果」这条转正通道
  const scrapedLibrary = library?.capabilities.scraped ?? detail.source === "tmdb";
  const meta = detail.local_meta;
  // 片长：NFO 的 runtime 优先，其次任意文件的实测时长
  const runtimeMinutes =
    meta?.runtime_minutes ??
    (() => {
      const probed = detail.files.find((f) => f.duration_seconds)?.duration_seconds;
      return probed ? Math.round(probed / 60) : null;
    })();
  const trackFiles = isMovie
    ? detail.files
    : (selectedSeriesEpisode?.files ?? []);
  // 音轨/规格只认在位文件：缺失与待回收的版本都不该被当作可播内容展示
  const availableTrackFiles = trackFiles.filter((file) => file.state === "in_place");
  // 重复文件入口（docs/design/library-duplicate-files.md §5）：同一单元（电影 = 条目，
  // 剧集 = 某季某集）有两个以上在位文件时，文件区标题旁给「处理重复」，跳到管理页
  // 重复文件标签并按本条目筛选——同一张表只有一处
  const duplicateUnits = (() => {
    const counts = new Map<string, number>();
    for (const file of detail.files) {
      if (file.state !== "in_place") continue;
      const key = `${file.season_number}:${file.episode_number}`;
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    return [...counts.values()].filter((n) => n > 1).length;
  })();
  const duplicateLabel =
    duplicateUnits === 0
      ? null
      : detail.kind === "tv"
        ? t("library.item.duplicates", { count: duplicateUnits })
        : t("library.item.versionCount", { count: detail.files.filter((f) => f.state === "in_place").length });
  const duplicateHref = `/library/manage?tab=duplicates&item=${mediaItemId}` as Route;
  const selectedTrackFile =
    availableTrackFiles.find((file) => file.id === selectedTrackFileId) ??
    availableTrackFiles[0] ??
    null;
  // 电影和剧集共用同一套基础信息层级：标题行只保留年份、片长、分辨率、HDR；
  // 帧率、编码、文件大小等技术细节留在文件区。电影概览全部在位版本，
  // 剧集只显示当前集当前文件的画面规格，并随文件选择器同步变化。
  const resolutionSources = isMovie
    ? detail.files.filter((file) => file.state === "in_place")
    : selectedTrackFile
      ? [selectedTrackFile]
      : [];
  const itemResolutions = [
    ...new Set(
      resolutionSources
        .map((file) => file.resolution)
        .filter((resolution): resolution is string => Boolean(resolution)),
    ),
  ]
    .sort((a, b) => b.localeCompare(a, undefined, { numeric: true }))
    .map(formatVideoResolution);
  const itemHdrFormats = [
    ...new Set(
      resolutionSources.map((file) => file.hdr).filter((hdr): hdr is string => Boolean(hdr)),
    ),
  ].sort((a, b) => {
    const priority = ["Dolby Vision", "HDR10+", "HDR10", "HLG", "HDR"];
    const aIndex = priority.indexOf(a);
    const bIndex = priority.indexOf(b);
    return (aIndex < 0 ? priority.length : aIndex) -
      (bIndex < 0 ? priority.length : bIndex);
  });
  const itemFacts = [
    detail.year ? String(detail.year) : null,
    runtimeMinutes != null ? formatRuntimeMinutes(runtimeMinutes) : null,
    // 评分：海报墙上默认不印，点进来想知道"这部好不好看"时，这里必须有
    meta?.rating ? `★ ${meta.rating.toFixed(1)}` : null,
  ].filter((fact): fact is string => Boolean(fact));
  const directorCast =
    meta
      ? meta.director_credits?.length > 0
        ? meta.director_credits.map((director) => ({
            name: director.name,
            credit: t("library.item.director"),
            avatarUrl: director.thumb_url ? imageUrl(director.thumb_url) : null,
            tmdbPersonId: director.tmdb_person_id,
          }))
        : [...new Set(meta.directors)].map((name) => ({ name, credit: t("library.item.director") }))
      : [];
  const itemPlot = isMovie
    ? meta?.plot
    : (selectedSeriesEpisode?.episode.overview ?? meta?.plot);

  const runMetadataRefresh = async () => {
    // 重操作先确认：单条目刷新是 force 语义（图片覆盖重下），说清再动手
    // 其他库的视频条目：刷新是重读 NFO + 重新生成封面，不套 TMDB 那份文案
    const ask = detail?.kind === "video" ? rereadItemNfoConfirm : refreshItemConfirm;
    if (!(await confirm(ask(detail?.title ?? t("library.item.thisItem"), locale)))) return;
    setKicking(true);
    try {
      await refreshItemMetadata(libraryId, mediaItemId);
      // 立刻重拉一次详情：服务端的 scraping 标志会接管后续状态展示，
      // 前端不再盲等固定秒数（那种写法一旦离开页面状态就丢了）
      reload();
      // 后台任务在响应发出后才起跑，上面那次 reload 可能抢在 scraping
      // 标志立起之前拉到 false——稍后再拉一次兜底，否则界面毫无动静、
      // 轮询也不会启动，用户会以为没点上
      setTimeout(reload, 1500);
    } catch (err) {
      setRefreshError(err instanceof Error ? err.message : t("library.item.refreshFailed"));
    } finally {
      setKicking(false);
    }
  };

  // 页面级操作（⋯ 菜单）：银玻璃/移动端排在 PageNav 吸顶行右端；Netflix 桌面
  // 没有 PageNav，由 NetflixPageActions 浮在顶栏下方右上角（与返回键对称）
  const itemActions = (
    <ItemActionsMenu
      canManage={canManageLibraries}
      canSearch={canSearchTorrents}
      onClearHistory={() => {
        void confirm({
          title: t("library.item.clearHistoryTitle", { title: detail.title }),
          description:
            t("library.item.clearHistoryHint"),
          confirmLabel: t("library.item.clear"),
          tone: "danger",
        }).then((ok) => {
          if (!ok) return;
          clearPlaybackHistory("item", { mediaItemId: detail.media_item_id })
            .then(({ message }) => toast.success(message))
            .catch((e) => toast.error((e as Error).message));
        });
      }}
      identifiable={scrapedLibrary}
      scraped={detail.source === "tmdb"}
      readsNfo={detail.kind === "video"}
      scraping={scrapingNow}
      searchHref={canSearchTorrents ? buildSearchPath({
        keyword: detail.title,
        also: titleSearchAlso(detail.english_title, detail.original_title, detail.chinese_title),
        scope: scopeOfMediaKind(detail.kind),
      }) as Route : undefined}
      // 加入合集：任何能看到这部片的人都能把它扔进自己的单子
      onAddToCollection={() => setAddToCollectionOpen(true)}
      // 分享仅超管（media-share.md §2.1）；照片库条目不分享（分享页是影片页）
      onShare={
        isAdmin && detail.kind !== "photo"
          ? () => {
              getItemShare(libraryId, mediaItemId)
                .then((existing) => {
                  setShareInitial(existing);
                  setShareOpen(true);
                })
                .catch((e) => toast.error((e as Error).message));
            }
          : undefined
      }
      onReidentify={() => setReidentifyOpen(true)}
      onRefreshMetadata={runMetadataRefresh}
      // 场景图与元数据刷新相互独立：库开了开关才给入口
      onRegenerateChapterImages={
        library?.extract_chapter_images
          ? () => {
              regenerateItemChapterImages(libraryId, mediaItemId)
                .then(() => {
                  toast.success(t("library.item.chaptersStarted"));
                  // 作业在响应发出前已经落库，立刻拉一次就能拿到
                  // chapters_pending=true，由它接管后续轮询
                  reload();
                })
                .catch((e) => toast.error((e as Error).message));
            }
          : undefined
      }
      chaptersPending={Boolean(detail.chapters_pending)}
      onChangeArtwork={() => setArtworkOpen(true)}
      onTransfer={() => setTransferOpen(true)}
      onDelete={() => setDeleteOpen(true)}
      // 未识别/本地条目没有订阅锚点，不给洗版入口
      onUpgrade={
        canSubscribe && tmdbId > 0 && detail.kind !== "video" && detail.kind !== "photo"
          ? () => {
              const existing = subscriptionOf({
                id: String(tmdbId),
                type: detail.kind === "tv" ? "tv" : "movie",
              });
              if (existing) {
                // 一部影片只有一个订阅：并入既有订阅，跳详情直接开弹层
                router.push(
                  `/subscriptions/${existing.id}?upgrade-run=1` as Route,
                );
                return;
              }
              void openSubscribe(
                {
                  id: String(tmdbId),
                  title: detail.title,
                  rating: 0,
                  posterUrl: detail.poster_url ?? "",
                  type: detail.kind === "tv" ? "tv" : "movie",
                  year: detail.year ?? undefined,
                },
                { upgradeIntent: true },
              );
            }
          : undefined
      }
    />
  );

  return (
    // rounded-2xl + overflow 裁切：顶部剧照渐变到纯黑内容板，方角
    // 会与全站"浮起圆角卡片"的形状语言冲突——按侧栏同规格圆角收尾。
    // max-md:rounded-none：这套圆角只在桌面成立——桌面外壳有 p-3.5 的留白，
    // 圆角落在留白里、背景大图从四周透出，才是一张"浮起的卡片"。窄屏是通栏
    // 满屏布局，没有留白，圆角直接压在屏幕边上：顶栏的吸顶雾层被这层
    // overflow 一裁，就成了贴在屏幕顶上的一块圆角色块（手机上肉眼可见的
    // 两个缺角），底边同理被 Home 指示条切掉。手机上一律方角、真通栏。
    <div
      ref={scrollRef}
      className={`detail-ambient scroll-thin scroll-safe relative isolate h-full overflow-y-auto rounded-2xl max-md:rounded-none ${
        showMobileHero ? "detail-ambient--hero" : ""
      }`}
      style={panelHero && edgeColor ? ({ "--detail-page-color": edgeColor } as CSSProperties) : undefined}
    >
      {/* 没有任何 Hero 图层：全站背景此刻就是本片剧照（沉浸覆盖 + 本页豁免
          全局蒙版，见 app-shell 的 isHome），大图直出、零边界；.detail-ambient
          在滚动容器上铺「透明 → 纯黑」的渐变板托住下方内容（见 globals.css）。
          顶栏首屏只有返回键与操作入口浮在剧照上。 */}
      <DetailNav title={detail.title} fallback={navFallback} onBack={back} actions={itemActions} />
      {PageActions && <PageActions>{itemActions}</PageActions>}

      {/* 手机 Hero（剧照）：宽度撑满，从状态栏底下起铺（绝对定位在滚动内容顶端，PageNav
          的返回键与吸顶雾层浮在它上面），随内容一起滚走，不固定在背景上。顶部一抹暗让状态栏
          与返回键落在亮图上也读得清；底部从中段开始压暗，到底边落成纯黑，与下方黑底无缝接上 */}
      {showMobileHero && (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 top-0 z-0 overflow-hidden"
          ref={setHeroEl}
          style={{ height: mobileHeroHeight }}
        >
          <img src={mobileHeroSrc} alt="" decoding="async" className="size-full object-cover object-center" />
          <div className="absolute inset-x-0 top-0 h-28 bg-gradient-to-b from-black/45 to-transparent" />
          {panelHero ? (
            <div className="detail-hero-fade absolute inset-x-0 bottom-0 h-[260px]" />
          ) : (
            <div className="absolute inset-x-0 bottom-0 h-[55%] bg-gradient-to-b from-transparent via-black/55 to-black" />
          )}
        </div>
      )}

      {/* 氛围留白：这一段什么都不放，让剧照完整呼吸。手机有 Hero 时 = Hero 高度减去吸顶
          顶栏的占位（52px + 安全区）与片名压进图里的那一截（150px），片名与信息落在剧照
          底部的渐变上；视口很矮时减到负数就不留白 */}
      <div
        className={showMobileHero ? undefined : "h-[var(--detail-hero-h)] min-h-[var(--detail-hero-min-h)]"}
        style={
          showMobileHero
            ? { height: `max(0px, calc(${mobileHeroHeight} - 52px - var(--safe-top) - 150px))` }
            : undefined
        }
      />

      {/* 内容层：-mt-28/pt-28 与 .detail-ambient 的渐变起点对齐——渐变从标题
          上方开始压暗，音轨附近已接近纯黑，下面保持全黑。detail-content 是
          Netflix 主题的标题上移钩子（globals.css 把它的 pt 收小、标题借左侧
          遮罩直接落在剧照上，与发现详情页同一构图）。 */}
      <div className="detail-content relative z-10 -mt-28 pb-12 pt-28">
      {/* —— 头部信息区 —— */}
      <div className={`relative z-10 pt-6 content-inset max-md:pt-3`}>
        <div className="min-w-0 max-w-5xl pb-1">
          {/* break-words：未识别条目的标题就是文件名（Some.Movie.2023.2160p…），
              整串无空格，不允许断词就会横向撑开整页 */}
          {logoSrc ? (
            // 高度固定：Logo 加载前后下面的集名 / 事实行不跳；片名留给读屏
            <h1 className="flex h-[120px] items-end max-md:h-24">
              <span className="sr-only">{detail.title}</span>
              <img
                src={logoSrc}
                alt=""
                aria-hidden="true"
                decoding="async"
                referrerPolicy="no-referrer"
                onError={() => setFailedLogo(detail.logo_url)}
                className="max-h-full max-w-[420px] object-contain object-left-bottom drop-shadow-[0_4px_14px_rgba(0,0,0,0.45)] max-md:max-w-[260px]"
              />
              {/* 剧集播出状态（海报角标里打开了「完结 / 更新中」才标） */}
              <DetailAirStatusLabel kind={detail.kind} airStatus={detail.air_status} />
            </h1>
          ) : (
            <h1 className="text-on-image break-words text-[42px] font-bold leading-[1.1] tracking-[-0.02em] text-white max-md:text-[28px]">
              {detail.title}
              <DetailAirStatusLabel kind={detail.kind} airStatus={detail.air_status} />
            </h1>
          )}
          {!isMovie && selectedSeriesEpisode && (
            <p className="text-on-image mt-2 text-body text-white/65 max-md:mt-1.5 max-md:text-ui">
              {t("library.item.selectedEpisode", { season: selectedSeriesEpisode.seasonNumber, episode: selectedSeriesEpisode.episode.episode_number, named: selectedSeriesEpisode.episode.name ? "yes" : "no", name: selectedSeriesEpisode.episode.name ?? "" })}
            </p>
          )}
          {(itemFacts.length > 0 ||
            itemResolutions.length > 0 ||
            itemHdrFormats.length > 0) && (
            <div className="tnum mt-3.5 flex flex-wrap items-center gap-x-3 gap-y-2 text-ui text-white/80 max-md:mt-2 max-md:gap-x-2 max-md:text-sub">
              {itemFacts.map((fact, index) => (
                <span key={fact} className="flex items-center gap-3 max-md:gap-2">
                  {index > 0 && <span aria-hidden="true">·</span>}
                  <span>{fact}</span>
                </span>
              ))}
              {itemResolutions.length > 0 && (
                <span className="flex items-center gap-3 max-md:gap-2">
                  {itemFacts.length > 0 && <span aria-hidden="true">·</span>}
                  <span>{itemResolutions.join(" / ")}</span>
                </span>
              )}
              {itemHdrFormats.length > 0 && (
                <span className="flex items-center gap-3 max-md:gap-2">
                  {(itemFacts.length > 0 || itemResolutions.length > 0) && (
                    <span aria-hidden="true">·</span>
                  )}
                  <span>{itemHdrFormats.join(" / ")}</span>
                </span>
              )}
            </div>
          )}
          {meta && meta.genres.length > 0 && (
            <p className="text-on-image mt-3 text-ui leading-6 text-white/72 max-md:mt-2 max-md:text-sub">
              {meta.genres.join(" · ")}
            </p>
          )}
          {/* 系列与合集**分两行、各带一个标签词**。两者长得一模一样、意思
              完全不同：系列是这部片的事实（片方就这么拍的，你改不了），合集
              是用户自己的归类。不加标签的话「新海诚系列」和「周末清单」在
              视觉上没有任何区别，读者分不清哪个是哪个。

              都用文字而不是海报卡：合集的身份是它的名字，不是封面——而封面
              恰恰是从成员海报里借的，在这部片的页面上很可能借到它自己。
              Netflix 的「关于本片」、Plex 的 COLLECTIONS 行都是同一个判断：
              归属用文字，推荐才用卡片。 */}
          {detail?.series_name && (
            <MetaLinkRow label={t("library.collections.series")}>
              {/* 只有本库真的生成了那个合集才给链接——一个点了 404 的入口比
                  不给更糟；没有合集时仍然把系列名说出来，那是这部片的事实 */}
              {detail.series_collection_id ? (
                <Link
                  href={`/library/${libraryId}/c/${detail.series_collection_id}` as Route}
                  className="underline-offset-4 hover:underline"
                >
                  {detail.series_name}
                </Link>
              ) : (
                <span>{detail.series_name}</span>
              )}
            </MetaLinkRow>
          )}
          {detail && detail.collections.length > 0 && (
            <MetaLinkRow label={t("library.detail.collections")}>
              {detail.collections.slice(0, COLLECTION_ROW_LIMIT).map((row) => (
                <Link
                  key={row.id}
                  href={`/library/${libraryId}/c/${row.id}` as Route}
                  className="underline-offset-4 hover:underline"
                >
                  {row.name}
                </Link>
              ))}
              {/* 一部片进了八个合集也不该把这一行撑爆；余下的交给合集视图 */}
              {detail.collections.length > COLLECTION_ROW_LIMIT && (
                <Link
                  href={`/library/${libraryId}?view=collections` as Route}
                  className="text-white/50 underline-offset-4 hover:underline"
                >
                  {t("library.item.moreCollections", { count: detail.collections.length - COLLECTION_ROW_LIMIT })}
                </Link>
              )}
            </MetaLinkRow>
          )}
          <MediaTrackRows
            files={trackFiles}
            selectedFileId={selectedTrackFile?.id ?? null}
            onSelectedFileIdChange={setSelectedTrackFileId}
            onChanged={reload}
          />

          {/* 播放入口：只在真有在位文件时出现。缺集/待回收的版本给一个点了
              必然报错的按钮，比不给更糟。剧集跟随分集区当前选中的那一集。

              位置刻意排在音轨 / 字幕之后：这一屏的动线是「先挑版本与轨道，
              再决定开播」，播放键作为这段选择的落点，而不是把它插在标题与
              轨道之间、把一次连续的阅读切成两截。 */}
          {availableTrackFiles.length > 0 && (isMovie || selectedSeriesEpisode) && (
            <PlayAction
              watched={watched}
              favorite={favorite}
              favoriteLabel={isMovie ? t("library.item.thisMovie") : t("library.item.thisSeries")}
              marking={marking}
              onToggleFavorite={toggleFavorite}
              onTogglePlayed={togglePlayed}
              externalLink={
                playUnit
                  ? {
                      ...playUnit,
                      file_id: pickedVersionFileId(
                        selectedTrackFileId,
                        availableTrackFiles.map((file) => file.id),
                      ),
                    }
                  : undefined
              }
              onPlay={() => {
                // 退出播放要回到用户离开的这一屏（含季集查询参数）。导航
                // 状态不进播放页地址（§6.10 地址就是分享凭证），走
                // sessionStorage。读 location 而不是 useSearchParams()：
                // 后者会把整页拖进「必须包 Suspense」的预渲染约束。
                rememberPlayerReturnPath(window.location.pathname + window.location.search);
                markPlayIntent();
                router.push(
                  playHref(detail.media_item_id, {
                    season:
                      !isMovie && selectedSeriesEpisode
                        ? selectedSeriesEpisode.seasonNumber
                        : undefined,
                    episode:
                      !isMovie && selectedSeriesEpisode
                        ? selectedSeriesEpisode.episode.episode_number
                        : undefined,
                    // 用户在版本选择器里明确选过：播放页锁定这个文件起播，
                    // 不做多版本自动择优（否则 720p 测试直出会压过 4K 转码）。
                    // 没碰过选择器（默认高亮的第一个）不锁：交给服务端按观看场景择优
                    fileId: pickedVersionFileId(
                      selectedTrackFileId,
                      availableTrackFiles.map((file) => file.id),
                    ),
                  }) as Route,
                );
              }}
            />
          )}

          {/* 刮削进行中的状态条：与库页的整库刷新面板同一套语言（阶段文案
              也同源），状态在服务端——离开页面/刷新浏览器回来照样看得到 */}
          {scrapingNow && (
            <div className="mt-4 flex max-w-2xl items-center gap-2 rounded-xl border border-[var(--info)]/25 bg-[var(--info)]/[0.07] px-4 py-2.5 text-sub font-medium text-[var(--info)]">
              <span className="size-3 shrink-0 animate-spin rounded-full border-[1.5px] border-[var(--info)]/30 border-t-[var(--info)]" />
              <span className="truncate">
                {t("library.item.refreshing")}
                {detail.scraping_phase ? ` · ${detail.scraping_phase}` : ""}
              </span>
              <span className="ml-auto shrink-0 text-caption font-normal text-white/45">
                {t("library.item.refreshingHint")}
              </span>
            </div>
          )}

          {/* 元数据刷新的失败提示（识别相关的结论都在「修正识别结果」弹窗里给） */}
          {refreshError && (
            // solid-card：Netflix 卡面钩子接管材质并关 blur（银玻璃零变化）；
            // 字色保留 #ff9f9f 浅红字面量——:root --danger=#ff6b6b 与之不同值，
            // 收口会让银玻璃可见变化，待设计决策
            <div className="solid-card mt-4 max-w-2xl rounded-xl border border-white/[0.1] bg-[rgba(14,16,22,0.6)] px-4 py-3 text-sub leading-6 text-[#ff9f9f] backdrop-blur-md">
              {refreshError}
            </div>
          )}
        </div>
      </div>

      {/* 简介承接标题、类型与介质轨信息；电影与剧集保持同一阅读路径。 */}
      {itemPlot && (
        <div className={`mt-4 content-inset`}>
          <ExpandablePlot text={itemPlot} />
        </div>
      )}

      <div className={`mt-9 space-y-8 max-md:mt-6 max-md:space-y-6 content-inset`}>
        {/* —— 剧集分集区：季选择 + 分集横滚卡 + 选中集的简介/规格/文件 —— */}
        {!isMovie && detail.seasons.length > 0 && (
          <SeasonEpisodesSection
            libraryId={libraryId}
            detail={detail}
            initialSeason={initialSeason}
            initialEpisode={initialEpisode}
            onEpisodeChange={setSelectedSeriesEpisode}
            refreshKey={episodesVersion}
            externalPlayer
            airCalendar={{
              title: detail.title,
              canSubscribe,
              onSubscribe:
                canSubscribe && tmdbId > 0
                  ? () =>
                      void openSubscribe({
                        id: String(tmdbId),
                        title: detail.title,
                        rating: 0,
                        posterUrl: detail.poster_url ?? "",
                        type: "tv",
                        year: detail.year ?? undefined,
                      })
                  : undefined,
            }}
          />
        )}

        {/* —— 章节横排：当前选中文件（电影随版本选择器、剧集随选中集）的章节。
            放在分集区之下：先选集、再看这一集的章节，阅读顺序才顺。
            点图看大图，从那一帧起播；原盘/strm 没有章节自然不渲染 —— */}
        {selectedTrackFile?.chapters && selectedTrackFile.chapters.length > 0 && (
          <ChapterStrip
            chapters={selectedTrackFile.chapters}
            pending={Boolean(detail.chapters_pending)}
            resumeMs={watched ? watched.position_ms : null}
            onPlay={(chapter: LibraryChapter) => {
              rememberPlayerReturnPath(window.location.pathname + window.location.search);
              markPlayIntent();
              router.push(
                playHref(detail.media_item_id, {
                  season:
                    !isMovie && selectedSeriesEpisode
                      ? selectedSeriesEpisode.seasonNumber
                      : undefined,
                  episode:
                    !isMovie && selectedSeriesEpisode
                      ? selectedSeriesEpisode.episode.episode_number
                      : undefined,
                  tSeconds: (chapter.frame_ms ?? chapter.start_ms) / 1000,
                }) as Route,
              );
            }}
          />
        )}

        {/* —— 演职员：与发现页条目详情共用同一个组件。头像来自 NFO 的 <thumb>，
            NFO 没写的按姓名回填库内档案的 profile_path（见后端 _fill_actor_thumbs）；
            TMDB 本就没有照片的人渲染姓名首字占位 —— */}
        {meta && (
          <CastRow
            cast={[
              // 导演与 Jellyfin People 同源；旧条目没有人物关系时才退回姓名占位。
              ...directorCast,
              ...meta.actors.map((actor) => ({
                name: actor.name,
                role: actor.role,
                avatarUrl: actor.thumb_url ? imageUrl(actor.thumb_url) : null,
                tmdbPersonId: actor.tmdb_person_id,
                // 没有 TMDB 影人 id 的（NFO / 本地库）点进去看同库里他的其他作品
                actorLibraryId: libraryId,
              })),
            ]}
          />
        )}

        {/* —— 相似推荐 → 作品系列：相似推荐只在自己库里挑（同主创、类型相近），有系列一行时排除同系列的片；
            系列一行按上映顺序列全（缺的压暗、可订阅）。没有就整行不出 —— */}
        <LibraryRelatedRows
          libraryId={libraryId}
          mediaItemId={detail.media_item_id}
          seriesCollectionId={isMovie ? (detail.series_collection_id ?? null) : null}
        />

        {/* 文件区固定收尾：电影列全部版本；剧集只列当前选中集的全部版本。
            两者共用同一套弱化、默认折叠样式，未入库集自然不渲染。 */}
        {(() => {
          const files = isMovie ? detail.files : (selectedSeriesEpisode?.files ?? []);
          if (files.length === 0) return null;
          const canReplace =
            canGrabForSubscription &&
            detail.source === "tmdb" &&
            tmdbId > 0 &&
            detail.kind !== "video" &&
            detail.kind !== "photo";
          const handleReplaceFile = canReplace
            ? (targetFile: LibraryItemFile) => {
                const sub = subscriptionOf({
                  id: String(tmdbId),
                  type: detail.kind === "tv" ? "tv" : "movie",
                });
                const base = buildSearchPath({
                  keyword: detail.title,
                  also: titleSearchAlso(
                    detail.english_title,
                    detail.original_title,
                    detail.chinese_title,
                  ),
                  scope: scopeOfMediaKind(detail.kind),
                });
                const unitLabel =
                  detail.kind === "tv"
                    ? `S${String(targetFile.season_number).padStart(2, "0")}E${String(targetFile.episode_number).padStart(2, "0")}`
                    : "";
                const back =
                  typeof window !== "undefined"
                    ? window.location.pathname + window.location.search
                    : `/libraries/${libraryId}/items/${mediaItemId}`;
                const extra = new URLSearchParams({
                  for_sub: String(sub?.id ?? 0),
                  replace_file: String(targetFile.id),
                  replace_title: detail.title,
                  return_to: back,
                });
                if (unitLabel) extra.set("replace_unit", unitLabel);
                router.push(`${base}&${extra.toString()}` as Route);
              }
            : undefined;
          return (
            <FileSection
              files={files}
              title={t("library.item.files")}
              duplicateHref={canManageLibraries ? duplicateHref : null}
              duplicateLabel={duplicateLabel}
              onReplaceFile={handleReplaceFile}
              onDeleteFile={canManageLibraries ? setDeleteFileTarget : undefined}
              onRestoreFile={canManageLibraries ? restoreTrashedFile : undefined}
              onPurgeFile={canManageLibraries ? purgeTrashedFile : undefined}
            />
          );
        })()}

        {/* 外部词条像友情链接一样固定在文件区之后，继续使用原有的新窗口跳转；
            豆瓣在移动端沿用 App 唤起逻辑。 */}
        {(tmdbId > 0 || detail.imdb_id || detail.douban_id) && (
          <nav
            aria-label={t("library.item.externalEntry")}
            className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-white/[0.04] pt-4 text-caption"
          >
            <span className="text-[var(--text-faint)]">{t("library.item.relatedLinks")}</span>
            {tmdbId > 0 && (
              <SourceLink
                href={`https://www.themoviedb.org/${detail.kind}/${tmdbId}`}
                label="TMDB"
              />
            )}
            {detail.imdb_id && (
              <SourceLink
                href={`https://www.imdb.com/title/${detail.imdb_id}/`}
                label="IMDb"
              />
            )}
            {detail.douban_id && (
              <SourceLink
                href={
                  doubanAppHref ??
                  `https://movie.douban.com/subject/${detail.douban_id}/`
                }
                label={t("library.item.douban")}
              />
            )}
          </nav>
        )}
      </div>
      </div>

      {canManageLibraries && <DeleteDialog
        open={deleteOpen}
        detail={detail}
        onClose={() => setDeleteOpen(false)}
        onDeleted={() => {
          invalidateLibraryDetailSnapshot(libraryId);
          router.replace(`/library/${libraryId}` as Route);
        }}
        libraryId={libraryId}
      />}

      {canManageLibraries && <DeleteFileDialog
        file={deleteFileTarget}
        detail={detail}
        libraryId={libraryId}
        onClose={() => setDeleteFileTarget(null)}
        onDeleted={(deletedItem) => {
          setDeleteFileTarget(null);
          invalidateLibraryDetailSnapshot(libraryId);
          if (deletedItem) {
            router.replace(`/library/${libraryId}` as Route);
          }
          else reload();
        }}
      />}

      {canManageLibraries && <TransferDialog
        open={transferOpen}
        detail={detail}
        libraryId={libraryId}
        sourceLibrary={library}
        onClose={() => setTransferOpen(false)}
        onFinished={handleTransferFinished}
        onTransferred={(targetLibraryId) => {
          router.replace(`/library/${targetLibraryId}/item/${mediaItemId}` as Route);
        }}
      />}

      {canManageLibraries && <ReidentifyDialog
        open={reidentifyOpen}
        libraryId={libraryId}
        mediaItemId={mediaItemId}
        onClose={() => {
          setReidentifyOpen(false);
          // 条目可能已经不在了（文件全改挂走 / 全标为非独立作品）：重拉
          // 失败会落到本页的兜底态，引导用户回库存页
          if (reidentifyDirty) {
            setReidentifyDirty(false);
            reload();
          }
        }}
        onApplied={() => {
          invalidateLibraryDetailSnapshot(libraryId);
          setReidentifyDirty(true);
        }}
      />}

      {canManageLibraries && <ArtworkPickerDialog
        open={artworkOpen}
        libraryId={libraryId}
        mediaItemId={mediaItemId}
        onClose={() => setArtworkOpen(false)}
        onChanged={reload}
      />}

      {isAdmin && (
        <ShareDialog
          open={shareOpen}
          onClose={() => setShareOpen(false)}
          libraryId={libraryId}
          mediaItemId={mediaItemId}
          title={detail.title}
          kind={detail.kind}
          year={detail.year}
          posterUrl={detail.poster_url}
          seasonSummary={
            isMovie
              ? null
              : t("library.item.ownedSummary", { seasons: new Set(detail.files.map((f) => f.season_number)).size, episodes: new Set(detail.files.map((f) => `${f.season_number}-${f.episode_number}`)).size })
          }
          initialShare={shareInitial}
        />
      )}

      {addToCollectionOpen && (
        <AddToCollectionDialog
          libraryId={libraryId}
          mediaItemId={mediaItemId}
          title={detail.title}
          onClose={() => setAddToCollectionOpen(false)}
        />
      )}
    </div>
  );
}

/**
 * 播放键旁的心 / 对勾的骨架：桌面端是与播放键**等高**（48px）的圆形玻璃键，
 * 只放图标（说明走悬停提示）；窄屏没有悬停，改成「图标 + 文字」的胶囊，两枚
 * 平分播放键下面的一整行（Netflix / Apple TV 手机端的做法）。
 *
 * 曾经直接复用顶栏 ⋯ 键的 36px 规格：与 48px 的播放键排在同一行，一大两小，
 * 看起来像播放键旁边挂了两个页面工具，而不是同一组动作。
 *
 * 外壳在所有状态下都是同一副深色玻璃：状态只落在**图标颜色**上（红心 / 绿勾），
 * 不给按钮铺红底绿底——试过一版整块上色，两枚重色大键压在白色播放键旁边，
 * 比播放键还抢眼，把这一行的主次弄反了。图标颜色写在 svg 自己身上，与按钮的
 * 文字色不在同一个元素，不存在工具类互相覆盖的问题。
 */
const MARK_BUTTON_CLASS =
  // page-nav-btn：圆钮主题钩子（与返回键/顶栏操作键同一族，银玻璃下无基样式
  // 零变化）——Netflix 主题压成 --line 描边 + 实底深灰 + 关 blur，圆形按
  // §2.3「圆形按钮除外」保留。不用 .btn-glass：其银玻璃基样式（胶囊+白透底）
  // 会改变本组圆钮的银玻璃外观
  "page-nav-btn inline-flex h-12 shrink-0 items-center justify-center gap-2 rounded-full border border-white/[0.12] bg-white/[0.08] text-white/85 backdrop-blur-md transition duration-200 hover:bg-white/[0.14] hover:text-white active:scale-[0.96] disabled:pointer-events-none disabled:opacity-60 md:size-12 max-md:h-11 max-md:px-4";

/**
 * 播放入口（主行动按钮 + 续播进度）。
 *
 * 三态一个按钮，而不是并排铺三个入口：
 *   - 从未播过 → 「播放」
 *   - 播到一半 → 「继续观看」，右侧补一条细进度条与「看到 xx:xx · 剩余 xx」
 *   - 已看完   → 「重新播放」，右侧换成一枚对勾与观看次数
 *
 * 主流媒体产品（Netflix / Apple TV / Disney+）在详情页都是这么处理的：
 * 一个页面只保留一个「现在就看」的落点，进度信息挂在按钮旁边做解释，
 * 而不是让用户先在「播放」和「继续播放」两个按钮之间做一次选择题。
 *
 * 尺寸也按这套规格给：整页标题 42px、正文栏宽 max-w-4xl，原来 px-6/py-2.5
 * 的小胶囊放在这样的版面里明显不像主行动按钮，因此抬到 h-12 + text-body，
 * 窄屏改为整行铺满（拇指区最容易命中的形状）。
 *
 * 播放键右侧是两枚等高的圆键：心（收藏整个条目）与对勾（标记当前单元已看 /
 * 未看）——Jellyfin 客户端条目页上那两个按钮的网页对应物，点的是同一份数据
 * （同一张 playback_state 表），在 Infuse 里点过的这里立刻能看到。已看态由
 * 对勾自己变绿表达，不再另写一行「已看完」；只有看过不止一次时才在
 * 旁边补一句次数。传了 onToggle* 才渲染；影片分享页的访客没有成员身份，
 * 不传就没有这两枚键。
 */
export function PlayAction({
  watched,
  onPlay,
  favorite = null,
  favoriteLabel = "",
  marking = false,
  onToggleFavorite,
  onTogglePlayed,
  externalLink,
}: {
  watched: PlaybackWatchState | null;
  onPlay: () => void;
  /** 整个条目的收藏态；null = 还没问到，按未收藏渲染 */
  favorite?: boolean | null;
  /** 收藏对象的称呼（「这部电影」/「这部剧」），进提示文案 */
  favoriteLabel?: string;
  /** 标记请求进行中：两枚键一起禁用，防连点 */
  marking?: boolean;
  onToggleFavorite?: () => void;
  onTogglePlayed?: () => void;
  /** 传了才渲染外部播放器入口；分享页不传 */
  externalLink?: PlaybackExternalLinkRequest;
}) {
  const t = useTranslations();
  const locale = useLocale();
  const positionMs = watched?.position_ms ?? 0;
  const durationMs = watched?.duration_ms ?? null;
  const finished = watched?.played ?? false;
  // 「能续播」与服务端起播同一口径：有续播点就接着播。看完后重看到一半的也算
  // （已看标记保留），否则点进去从头放，这次的进度就丢了。
  const resumable = positionMs > 0;
  // 进度条至少留 2%：真按比例画，刚开头几分钟的记录在条上是看不见的一根线。
  const percent =
    resumable && durationMs && durationMs > 0
      ? Math.min(100, Math.max(2, Math.round((positionMs / durationMs) * 100)))
      : null;
  const remainingMinutes =
    resumable && durationMs && durationMs > positionMs
      ? Math.round((durationMs - positionMs) / 60000)
      : null;
  const label = resumable ? t("library.item.resume") : finished ? t("library.item.replay") : t("player.controls.play");
  // 窄屏禁用两枚标记钮的 Tooltip：按钮自己已带文字（下方 md:hidden 标签），
  // 且实测 Tooltip 在窄屏未交互即自开、悬停叠压白色主按钮文案（视觉验收
  // 实测，双主题复现）；桌面悬停提示保留
  const isMobile = useIsMobile();
  const progressText = resumable
    ? [
        t("library.item.position", { time: formatClock(positionMs) }),
        remainingMinutes && remainingMinutes >= 1
          ? t("library.item.remaining", { duration: formatRuntimeMinutes(remainingMinutes, locale) })
          : durationMs
            ? t("library.item.nearlyFinished")
            : null,
      ]
        .filter(Boolean)
        .join(" · ")
    : null;

  return (
    <div className="mt-5 flex max-w-4xl flex-wrap items-center gap-x-5 gap-y-3 max-md:mt-4">
      <button
        type="button"
        onClick={onPlay}
        aria-label={progressText ? `${label}，${progressText}` : label}
        // media-cta 钩子类：媒体主行动键的主题换皮入口，Netflix 主题下
        // 白底黑字 → 品牌红（见 plugins/netflix/src/theme.css）；银玻璃维持白键
        className="media-cta inline-flex h-12 shrink-0 items-center justify-center gap-2.5 rounded-full bg-white px-8 text-body font-semibold text-black shadow-[0_10px_30px_rgba(0,0,0,0.35)] transition duration-200 hover:bg-white/90 active:scale-[0.985] max-md:h-11 max-md:w-full max-md:px-6"
      >
        <PlayIcon className="size-5" />
        {label}
      </button>

      {externalLink && <ExternalPlayerSplitButton request={externalLink} />}

      {(onToggleFavorite || onTogglePlayed) && (
        <div className="flex items-center gap-2.5">
          {onToggleFavorite && (
            <Tooltip
              content={favorite ? t("library.item.unfavoriteTitle", { title: favoriteLabel }) : t("library.item.favoriteTitle", { title: favoriteLabel })}
              dismissOnReferencePress
              disabled={isMobile}
            >
              <button
                type="button"
                onClick={onToggleFavorite}
                disabled={marking}
                aria-pressed={Boolean(favorite)}
                aria-label={favorite ? t("library.gallery.unfavorite") : t("library.gallery.favorite")}
                className={MARK_BUTTON_CLASS}
              >
                <HeartIcon
                  className={favorite ? "size-5 text-[var(--danger)]" : "size-5"}
                  fill={favorite ? "currentColor" : "none"}
                />
                {/* 窄屏没有悬停提示，按钮自己带文字；文字随状态变，一眼知道现在是什么 */}
                <span className="text-ui font-medium md:hidden">{favorite ? t("library.item.favorited") : t("library.gallery.favorite")}</span>
              </button>
            </Tooltip>
          )}
          {onTogglePlayed && (
            <Tooltip
              content={finished ? t("library.item.markUnwatched") : t("library.item.markWatched")}
              dismissOnReferencePress
              disabled={isMobile}
            >
              <button
                type="button"
                onClick={onTogglePlayed}
                disabled={marking}
                aria-pressed={finished}
                aria-label={finished ? t("library.item.markUnwatched") : t("library.item.markWatched")}
                className={MARK_BUTTON_CLASS}
              >
                <CheckIcon
                  className={
                    finished ? "size-5 stroke-[2.4] text-[var(--ok)]" : "size-5 stroke-[2.4]"
                  }
                />
                <span className="text-ui font-medium md:hidden">
                  {finished ? t("library.item.watched") : t("library.item.setWatched")}
                </span>
              </button>
            </Tooltip>
          )}
        </div>
      )}

      {progressText && (
        <div className="min-w-0 max-md:w-full">
          <div
            className="h-1 w-44 overflow-hidden rounded-full bg-white/[0.18] max-md:w-full"
            role="progressbar"
            aria-valuenow={percent ?? 0}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label={t("library.item.watchProgress")}
          >
            <div className="h-full rounded-full bg-white/85" style={{ width: `${percent ?? 0}%` }} />
          </div>
          <p className="tnum mt-1.5 text-caption text-white/60">{progressText}</p>
        </div>
      )}

      {/* 已看态已由对勾变绿表达；只有看过不止一次才值得多说一句 */}
      {finished && !resumable && watched && watched.play_count > 1 && (
        <p className="tnum text-caption text-white/55">{t("library.item.playCount", { count: watched.play_count })}</p>
      )}
    </div>
  );
}

/**
 * 条目操作 ⋯ 菜单：修正识别结果 / 刷新元数据 / 更换图片 / 转移 / 删除。
 *
 * 这几个都是低频且不可逆（改身份锚、重下全套图、搬目录、删文件）的操作，
 * 摆成常驻大按钮既压着正文，又把「误点」的成本摊在最显眼的位置。收进顶栏
 * 右上角的 ⋯ 后，页面主区只剩内容；跑起来之后的状态仍由正文里的进度条
 * 完整交代（与媒体库页「操作进 ⋯、状态看正文」的分工一致）。
 *
 * 「转移到其他库」与「修正识别结果」是**两种不同的错**的补救，菜单里紧挨着
 * 摆：前者是"片子认对了、库放错了"（韩剧进了大陆剧库），后者是"片子认错了"。
 *
 * 「修正识别结果」带省略号是有意的——它开的是一个拍板面板（重跑识别链、
 * 摆出结论让人选），不是点下去就改身份的一次性动作。
 */
function ItemActionsMenu({
  canManage,
  canSearch,
  identifiable,
  scraped,
  readsNfo,
  scraping,
  searchHref,
  onReidentify,
  onRefreshMetadata,
  onRegenerateChapterImages,
  chaptersPending,
  onChangeArtwork,
  onTransfer,
  onDelete,
  onUpgrade,
  onClearHistory,
  onShare,
  onAddToCollection,
}: {
  /** 媒体库管理权限：识别/刮削/图片/转移/删除这些条目管理项按它显隐 */
  canManage: boolean;
  /** 资源搜索权限：「搜索资源」按它显隐（与发现详情同口径），不跟管理权绑定 */
  canSearch: boolean;
  /** 分享给不登录的人（docs/design/media-share.md）；仅超管时传 */
  onShare?: () => void;
  /** 所在库有识别链（影视库）：给「修正识别结果」；其他库没有可认领的外部身份 */
  identifiable: boolean;
  /** 条目本身来自 TMDB：给刷新元数据/更换图片；本地条目只有封面 */
  scraped: boolean;
  /** 其他库的视频条目：刷新会先重读视频旁的 NFO（照片、影视库里的临时条目只重建封面） */
  readsNfo: boolean;
  scraping: boolean;
  /** 站点资源搜索直达（预填片名）：手动补版本/换版本的入口；无资源搜索权限时不传 */
  searchHref?: Route;
  onReidentify: () => void;
  onRefreshMetadata: () => void;
  /** 重新生成章节场景图（与刷新元数据独立）；所在库关了开关时不传 */
  onRegenerateChapterImages?: () => void;
  /** 场景图正在后台生成：菜单项置灰 */
  chaptersPending: boolean;
  onChangeArtwork: () => void;
  onTransfer: () => void;
  onDelete: () => void;
  /** 洗版入口（quality-upgrade.md §13.5）；无订阅权限或条目未识别时不传 */
  onUpgrade?: () => void;
  /** 清除当前登录身份自己对这部作品的观看记录：个人数据，与管理权无关 */
  onClearHistory: () => void;
  /** 加进手动合集（F4）：这是"我要把这部片扔进那个单子"最自然的落点 */
  onAddToCollection?: () => void;
}) {
  const t = useTranslations();
  const router = useRouter();
  const itemClass =
    "glass-row nav-item cursor-pointer px-3 py-2 text-ui font-medium outline-none " +
    "data-[highlighted]:!bg-[var(--glass-fill-hover)] data-[highlighted]:!text-[var(--text)] " +
    "data-[disabled]:pointer-events-none data-[disabled]:opacity-40";
  const running = scraping;

  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          aria-label={t("library.detail.moreActions")}
          className={`${PAGE_NAV_BUTTON_CLASS} relative data-[state=open]:bg-black/55 data-[state=open]:text-white`}
        >
          <MoreIcon className="size-[18px] max-md:size-[22px]" />
          {/* 任务在跑时给触发键点一个小点：菜单收起后也知道后台还在忙 */}
          {running && (
            <span className="absolute right-1 top-1 size-1.5 animate-pulse rounded-full bg-[var(--info)]" />
          )}
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={6}
          collisionPadding={12}
          className="menu-surface z-50 min-w-[11rem] p-1"
        >
          {canSearch && searchHref && (
            <DropdownMenu.Item
              onSelect={() => router.push(searchHref)}
              className={itemClass}
            >
              {t("library.item.searchReleases")}
            </DropdownMenu.Item>
          )}
          {onAddToCollection && (
            <DropdownMenu.Item onSelect={onAddToCollection} className={itemClass}>
              {t("library.item.addToCollection")}
            </DropdownMenu.Item>
          )}
          {onShare && (
            <DropdownMenu.Item onSelect={onShare} className={itemClass}>
              {t("library.collections.share")}
            </DropdownMenu.Item>
          )}
          {onUpgrade && (
            <DropdownMenu.Item onSelect={onUpgrade} className={itemClass}>
              {t("library.item.upgrade")}
            </DropdownMenu.Item>
          )}
          {canManage && (
            <>
              <DropdownMenu.Separator className="my-1 h-px bg-white/[0.07]" />
              {identifiable && (
                <DropdownMenu.Item onSelect={onReidentify} className={itemClass}>
                  {t("library.item.reidentify")}
                </DropdownMenu.Item>
              )}
              {scraped && (
              <DropdownMenu.Item
                onSelect={onRefreshMetadata}
                disabled={scraping}
                className={itemClass}
              >
                {scraping ? t("library.item.refreshingMenu") : t("library.item.refreshMetadata")}
              </DropdownMenu.Item>
              )}
              {!scraped && (
                <DropdownMenu.Item
                  onSelect={onRefreshMetadata}
                  disabled={scraping}
                  className={itemClass}
                >
                  {scraping
                    ? readsNfo
                      ? t("library.item.readingNfo")
                      : t("library.item.generatingCover")
                    : readsNfo
                      ? t("library.item.rereadNfo")
                      : t("library.item.regenerateCover")}
                </DropdownMenu.Item>
              )}
              {onRegenerateChapterImages && (
                <DropdownMenu.Item
                  onSelect={onRegenerateChapterImages}
                  disabled={chaptersPending}
                  className={itemClass}
                >
                  {chaptersPending ? t("library.item.generatingChapters") : t("library.item.regenerateChapters")}
                </DropdownMenu.Item>
              )}
              {scraped && (
              <DropdownMenu.Item onSelect={onChangeArtwork} className={itemClass}>
                {t("library.item.changeArtwork")}
              </DropdownMenu.Item>
              )}
              <DropdownMenu.Item onSelect={onTransfer} className={itemClass}>
                {t("library.item.transferMenu")}
              </DropdownMenu.Item>
              <DropdownMenu.Separator className="my-1 h-px bg-white/[0.07]" />
              <DropdownMenu.Item
                onSelect={onDelete}
                className={`${itemClass} !text-[#ff9f9f] data-[highlighted]:!bg-[rgba(255,90,90,0.16)] data-[highlighted]:!text-[#ffb4b4]`}
              >
                {t("library.item.deleteMovie")}
              </DropdownMenu.Item>
            </>
          )}
          {(canManage || canSearch || onUpgrade || onShare) && (
            <DropdownMenu.Separator className="my-1 h-px bg-white/[0.07]" />
          )}
          <DropdownMenu.Item onSelect={onClearHistory} className={itemClass}>
            {t("library.item.clearHistory")}
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

/* ------------------------------------------------------------------------ */
/* 展示格式化：ffprobe 原始值 → 用户认知的规格语言                              */
/* ------------------------------------------------------------------------ */

const VIDEO_CODEC_LABELS: Record<string, string> = {
  hevc: "HEVC",
  h264: "H.264",
  h265: "HEVC",
  av1: "AV1",
  vc1: "VC-1",
  mpeg2video: "MPEG-2",
  vp9: "VP9",
};

function videoCodecLabel(codec: string | null): string | null {
  if (!codec) return null;
  return VIDEO_CODEC_LABELS[codec.toLowerCase()] ?? codec.toUpperCase();
}

/** ffprobe 小数帧率保留行业常用精度，如 23.976 / 29.97 / 59.94 fps。 */
function frameRateLabel(frameRate: number | null): string | null {
  if (frameRate == null || frameRate <= 0) return null;
  return `${Math.round(frameRate * 1000) / 1000} fps`;
}

/* ------------------------------------------------------------------------ */
/* 子组件                                                                     */
/* ------------------------------------------------------------------------ */

/**
 * 电影与分集简介共用的四行摘要。只有真实发生溢出时才出现展开入口；剧集
 * 切换分集会先恢复折叠，再按新文案重新测量，避免沿用上一集的展开状态。
 */
export function ExpandablePlot({ text }: { text: string }) {
  const t = useTranslations();
  const paragraphRef = useRef<HTMLParagraphElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [hasOverflow, setHasOverflow] = useState(false);

  useEffect(() => {
    setExpanded(false);
    setHasOverflow(false);
  }, [text]);

  useEffect(() => {
    if (expanded) return;
    const paragraph = paragraphRef.current;
    if (!paragraph) return;

    const measure = () => {
      setHasOverflow(paragraph.scrollHeight > paragraph.clientHeight + 1);
    };
    const frame = window.requestAnimationFrame(measure);
    const observer =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(paragraph);
    return () => {
      window.cancelAnimationFrame(frame);
      observer?.disconnect();
    };
  }, [expanded, text]);

  return (
    <div className="max-w-3xl">
      <p
        ref={paragraphRef}
        className={`text-on-image text-body-lg leading-7 text-white/78 ${
          expanded ? "" : "line-clamp-4"
        }`}
      >
        {text}
      </p>
      {(hasOverflow || expanded) && (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((value) => !value)}
          className="mt-1.5 inline-flex items-center gap-1 text-sub font-medium text-white/55 transition hover:text-white/85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-2)]"
        >
          {expanded ? t("library.item.collapse") : t("library.item.expandPlot")}
          <ChevronRightIcon
            className={`size-3.5 transition-transform ${expanded ? "-rotate-90" : "rotate-90"}`}
          />
        </button>
      )}
    </div>
  );
}

/** 外部信息源链接：新窗口打开站点词条，样式与「在 TMDB 打开核对」保持一致。 */
export function SourceLink({ href, label }: { href: string; label: string }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="text-caption text-[var(--text-muted)] underline decoration-white/20 underline-offset-2 transition hover:text-white/80"
    >
      {label} ↗
    </a>
  );
}

/**
 * 季号 → 展示名（0 是特别篇，TMDB 的 specials 惯例）。整季一个文件都没有的
 * 季标"未入库"：季选择器里元数据的季和实有的季混在一起，不标出来用户会以为
 * 自己本地存了那么多季。原生 select 收起时显示的就是选中项的文本，所以这个
 * 后缀在展开和收起两种状态下都看得到。
 */
function seasonLabel(season: number, owned: boolean, locale: AppLocale): string {
  const t = appTranslator(locale);
  const name = season === 0 ? t("library.item.specials") : t("library.item.season", { season });
  return owned ? name : t("library.item.seasonNotOwned", { name });
}

/**
 * 剧集分集区（播放器式）：季选择器 + 分集横滚缩略图卡（剧照 + 集名，
 * 缺集置灰）。本区只负责选择，当前集的简介与轨道回到 Hero，物理文件回到
 * 页面底部的统一折叠文件区。分集信息本地刮削优先，TMDB 分季兜底。
 */
export function SeasonEpisodesSection<F extends { id: number; season_number: number }>({
  libraryId,
  detail,
  initialSeason,
  initialEpisode,
  onEpisodeChange,
  fetchEpisodes,
  refreshKey = 0,
  airCalendar,
  externalPlayer = false,
}: {
  libraryId: number;
  detail: EpisodeSectionItem<F>;
  initialSeason?: number;
  initialEpisode?: number;
  onEpisodeChange?: (selection: SelectedEpisodeContext<F> | null) => void;
  /** 分集数据源；缺省按库详情接口拉。影片分享页传访客通道的取数函数 */
  fetchEpisodes?: (mediaItemId: number, season: number) => Promise<SeasonEpisodes>;
  /** 变化即静默重拉本季分集（页面内改了观看状态后），不重置选中集与滚动位置 */
  refreshKey?: number;
  /** 播出日历（issue #547）：只有库详情页传；分享页没有订阅与入库的语境 */
  airCalendar?: { title: string; canSubscribe: boolean; onSubscribe?: () => void };
  /** 只有成员详情页传 true；分享页不传 */
  externalPlayer?: boolean;
}) {
  const t = useTranslations();
  const locale = useLocale();
  const seasons = detail.seasons;
  // 季选择器列的是「元数据的季 ∪ 库里实有的季」，本地没有的季也在里面（看得到
  // 缺口）。所以要单独算出哪些季真在库——口径与后端 owned_seasons 一致：台账
  // 文件的季号集合。
  const ownedSeasons = useMemo(
    () => new Set(detail.files.map((f) => f.season_number)),
    [detail.files],
  );
  // 默认落在第一个在库的季，而不是季号最小的那一季：只存了第 5、6 季的剧，
  // 打开详情页就停在满屏置灰的第 1 季，第一眼像"我的片子没了"
  const defaultSeason = seasons.find((s) => ownedSeasons.has(s)) ?? seasons[0];
  // 最近观看入口只有在目标季仍有在位文件时才采纳；记录过期则回退普通详情。
  const requestedSeason =
    initialSeason != null && ownedSeasons.has(initialSeason) ? initialSeason : undefined;
  const [season, setSeason] = useState(() => requestedSeason ?? defaultSeason);
  const [data, setData] = useState<SeasonEpisodes | null>(null);
  const [failed, setFailed] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [airOpen, setAirOpen] = useState(false);
  const sectionRef = useRef<HTMLElement>(null);
  const initialEpisodeScrolled = useRef(false);
  // 程序改选中集（进页、换段、面板点格子、锚点变了）后要把横排滚到它；
  // 用户在横排里直接点卡不滚
  const rowScrollTarget = useRef<number | null>(null);
  const [rowScrollNonce, setRowScrollNonce] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setFailed(false);
    (fetchEpisodes
      ? fetchEpisodes(detail.media_item_id, season)
      : getItemEpisodes(libraryId, detail.media_item_id, season)
    )
      .then((result) => {
        if (cancelled) return;
        setData(result);
        // 最近观看入口优先选中目标集；目标已不在库时落在接着看的那一集（锚点）。
        const requested =
          season === requestedSeason && initialEpisode != null
            ? result.episodes.find(
                (episode) => episode.episode_number === initialEpisode && episode.owned,
              )
            : undefined;
        const target = requested?.episode_number ?? seasonAnchor(result);
        rowScrollTarget.current = target;
        setSelected(target);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
    // detail.file_count：单文件删除后详情重拉，分集的 owned/file_ids 也要
    // 跟着刷新（用文件数而不是整个 detail 做依赖——刮削轮询也会换 detail
    // 对象，不该每轮都重拉分集）
  }, [
    libraryId,
    detail.media_item_id,
    detail.file_count,
    season,
    requestedSeason,
    initialEpisode,
    fetchEpisodes,
  ]);

  // Hero 的对勾改了当前集的观看状态：只换分集数据（进度条 / 绿色对勾跟上），
  // 不走上面那条会重置选中集的加载路径。首次渲染（refreshKey=0）不拉。
  // 锚点变了（看完 1050 → 1051）就选中新锚点、段跟过去；没变不动用户的浏览。
  useEffect(() => {
    if (!refreshKey) return;
    let cancelled = false;
    const previousResume = data?.season_number === season ? data.resume_episode : undefined;
    (fetchEpisodes
      ? fetchEpisodes(detail.media_item_id, season)
      : getItemEpisodes(libraryId, detail.media_item_id, season)
    )
      .then((result) => {
        if (cancelled || result.season_number !== season) return;
        setData(result);
        if (previousResume !== undefined && result.resume_episode !== previousResume) {
          const anchor = seasonAnchor(result);
          rowScrollTarget.current = anchor;
          setSelected(anchor);
        }
      })
      // 拉不到就保持旧数据，下次换季自然刷新
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
    // 只响应 refreshKey：其余依赖变化由上面的加载效果处理
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshKey]);

  // 分集数据异步到达后，把最近观看对应的集卡横向滚到中间；只执行一次，
  // 后续用户手动换季/选集不抢滚动位置。
  useEffect(() => {
    if (
      initialEpisodeScrolled.current ||
      season !== requestedSeason ||
      selected == null ||
      selected !== initialEpisode
    ) {
      return;
    }
    const frame = window.requestAnimationFrame(() => {
      sectionRef.current
        ?.querySelector<HTMLElement>(`[data-episode-number="${selected}"]`)
        ?.scrollIntoView({ behavior: "smooth", inline: "center", block: "nearest" });
      initialEpisodeScrolled.current = true;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [initialEpisode, requestedSeason, season, selected]);

  const filesById = useMemo(
    () => new Map(detail.files.map((f) => [f.id, f])),
    [detail.files],
  );
  const current =
    data?.season_number === season
      ? (data.episodes.find((e) => e.episode_number === selected) ?? null)
      : null;
  const currentFiles = useMemo(
    () =>
      (current?.file_ids ?? [])
        .map((id) => filesById.get(id))
        .filter((f): f is F => Boolean(f)),
    [current, filesById],
  );
  const ownedCount = data ? data.episodes.filter((e) => e.owned).length : 0;
  const airSchedule = airCalendar && data?.season_number === season ? (data.air_schedule ?? null) : null;

  // 长季分段（超过 50 集）：横排只放选中集所在的那一段；≤50 集 ranges 为空，一切照旧
  const ranges = useMemo(
    () => (data ? episodeRanges(data.episodes.map((e) => e.episode_number)) : []),
    [data],
  );
  const anchor = useMemo(() => (data ? seasonAnchor(data) : null), [data]);
  // 「接着看」只标有观看记录的季：一集都没碰过的季，锚点只是退回规则落的第一集，标了是噪音
  const watched = data?.episodes.some((e) => e.played || e.position_ms > 0) ?? false;
  const currentRange =
    ranges.length > 0
      ? ((selected != null ? rangeContaining(ranges, selected) : undefined) ?? ranges[0])
      : null;
  const currentRangePos = currentRange ? ranges.indexOf(currentRange) : -1;
  // 站点季号说明（issue #1155）：去重后整行列出，与分集横滚卡分开排
  const siteSeasonNotes = useMemo(
    () =>
      Array.from(
        new Set(
          (data?.episodes ?? [])
            .map((e) => e.site_season_note)
            .filter((note): note is string => Boolean(note)),
        ),
      ),
    [data],
  );
  const rowEpisodes = useMemo(
    () =>
      data && currentRange
        ? data.episodes.filter(
            (e) => e.episode_number >= currentRange.first && e.episode_number <= currentRange.last,
          )
        : (data?.episodes ?? []),
    [data, currentRange],
  );
  const selectEpisode = (episodeNumber: number) => {
    rowScrollTarget.current = episodeNumber;
    setSelected(episodeNumber);
    // 选的就是当前集（面板里点回原来那一格）时 selected 不变，靠它触发滚动
    setRowScrollNonce((n) => n + 1);
  };
  // 手动换段：段里有锚点选锚点，否则段首
  const selectRange = (range: EpisodeRange) => selectEpisode(rangeEntry(range, anchor));

  // 程序改了选中集：横排（只横向，不带动整页纵向滚动）把那张卡滚到中间
  useEffect(() => {
    const target = rowScrollTarget.current;
    if (target == null || target !== selected) return;
    const card = sectionRef.current?.querySelector<HTMLElement>(
      `[data-episode-number="${target}"]`,
    );
    if (!card) return;
    rowScrollTarget.current = null;
    centerInScroller(card);
  }, [selected, rowEpisodes, rowScrollNonce]);

  // Hero 的简介、文件、分辨率和轨道必须与分集区保持同一选择；数据加载或
  // 换季期间先清空，避免短暂显示上一季上一集的信息。
  useEffect(() => {
    onEpisodeChange?.(
      current
        ? {
            seasonNumber: season,
            episode: current,
            files: currentFiles,
          }
        : null,
    );
  }, [current, currentFiles, onEpisodeChange, season]);

  return (
    <section ref={sectionRef}>
      <div className="mb-3 flex items-center gap-3">
        <h2 className="text-on-image text-body-lg font-semibold tracking-[-0.01em] text-[var(--text)]">
          {t("library.item.episodes")}
        </h2>
        {seasons.length > 1 ? (
          <select
            value={season}
            onChange={(e) => setSeason(Number(e.target.value))}
            className="rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-1.5 text-sub text-white/90 outline-none focus:border-white/25 [&>option]:bg-[#181c28]"
          >
            {seasons.map((s) => (
              <option key={s} value={s}>
                {seasonLabel(s, ownedSeasons.has(s), locale)}
              </option>
            ))}
          </select>
        ) : (
          <span className="text-sub text-[var(--text-muted)]">
            {seasonLabel(season, ownedSeasons.has(season), locale)}
          </span>
        )}
        {data &&
          (ranges.length > 0 ? (
            <button
              type="button"
              onClick={() => setPanelOpen(true)}
              className="tnum ml-auto flex shrink-0 items-center gap-0.5 text-sub text-[var(--text-muted)] transition hover:text-white"
            >
              {t("library.item.allEpisodeCount", { count: data.episodes.length })}
              <ChevronRightIcon className="size-3.5" />
            </button>
          ) : airSchedule ? (
            <button
              type="button"
              onClick={() => setAirOpen(true)}
              className="ml-auto flex shrink-0 items-center gap-0.5 text-sub text-[var(--text-muted)] transition hover:text-white"
            >
              {t("library.item.airCalendar")}
              <ChevronRightIcon className="size-3.5" />
            </button>
          ) : (
            <span className="tnum text-sub text-[var(--text-faint)]">
              {t("library.item.ownedEpisodeCount", { owned: ownedCount, total: data.episodes.length })}
            </span>
          ))}
      </div>

      {/* 集段胶囊：选中段实心，锚点段右上角橙点 */}
      {data && ranges.length > 0 && (
        <EpisodeRangeChips
          ranges={ranges}
          active={currentRange}
          anchor={anchor}
          onSelect={selectRange}
          className="mb-3"
        />
      )}

      {data && airSchedule && (
        <AirScheduleSummary episodes={data.episodes} schedule={airSchedule} onOpen={() => setAirOpen(true)} />
      )}

      {/* 站点季号说明（issue #1155）：站点把 TMDB 的一季拆成两季发布时，这一季
          里会有几段来自不同"站点季"。整行说明一次讲清，不打断下面的横滚卡节奏 */}
      {data && siteSeasonNotes.length > 0 && (
        <ul className="-mt-2 mb-3.5 flex flex-col gap-1 text-sub leading-5 text-[var(--text-faint)]">
          {siteSeasonNotes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}

      {failed && (
        <p className="text-sub text-[var(--text-muted)]">{t("library.item.episodesFailed")}</p>
      )}
      {!data && !failed && (
        <div className="flex items-center gap-2.5 py-6 text-sub text-[var(--text-muted)]">
          <BrandLoader className="size-5" />
          {t("library.item.loadingEpisodes")}
        </div>
      )}

      {/* 分集横滚卡：16:9 剧照 + "N. 集名"；缺集置灰，选中亮环。
          走 HScroller 以复用发现页海报行的左右翻页钮，避免用户看不出这行可横滑。 */}
      {data && (
        <HScroller className="-mx-1 gap-3 px-1 pb-1 pt-1">
          {currentRangePos > 0 && (
            <RangeEdgeCard
              dir={-1}
              range={ranges[currentRangePos - 1]}
              onSelect={selectRange}
            />
          )}
          {rowEpisodes.map((episode) => (
            <EpisodeCard
              key={episode.episode_number}
              episode={episode}
              selected={episode.episode_number === selected}
              resume={watched && episode.episode_number === anchor}
              schedule={airSchedule}
              externalLink={
                externalPlayer && episode.owned
                  ? {
                      media_item_id: detail.media_item_id,
                      season_number: data.season_number,
                      episode_number: episode.episode_number,
                    }
                  : undefined
              }
              onSelect={() => setSelected(episode.episode_number)}
            />
          ))}
          {currentRangePos >= 0 && currentRangePos < ranges.length - 1 && (
            <RangeEdgeCard
              dir={1}
              range={ranges[currentRangePos + 1]}
              onSelect={selectRange}
            />
          )}
        </HScroller>
      )}

      {panelOpen && data && (
        <AllEpisodesPanel
          episodes={data.episodes}
          ranges={ranges}
          anchor={anchor}
          selected={selected}
          ownedCount={ownedCount}
          onClose={() => setPanelOpen(false)}
          onPick={(episodeNumber) => {
            setPanelOpen(false);
            selectEpisode(episodeNumber);
          }}
        />
      )}

      {airOpen && data && airSchedule && airCalendar && (
        <AirScheduleDialog
          title={airCalendar.title}
          seasonLabel={seasonLabel(season, true, locale)}
          episodes={data.episodes}
          schedule={airSchedule}
          canSubscribe={airCalendar.canSubscribe}
          onSubscribe={
            airCalendar.onSubscribe &&
            (() => {
              setAirOpen(false);
              airCalendar.onSubscribe?.();
            })
          }
          onClose={() => setAirOpen(false)}
        />
      )}
    </section>
  );
}

/** 把横滚容器里的某一项滚到容器中间；只动容器自己的 scrollLeft，不带动整页 */
function centerInScroller(item: HTMLElement) {
  const scroller = item.parentElement;
  if (!scroller) return;
  const box = scroller.getBoundingClientRect();
  const rect = item.getBoundingClientRect();
  scroller.scrollLeft += rect.left - box.left - (box.width - rect.width) / 2;
}

/** 集段胶囊横排：选中段实心，锚点所在段右上角橙点（只标这一种状态） */
function EpisodeRangeChips({
  ranges,
  active,
  anchor,
  onSelect,
  className = "",
}: {
  ranges: EpisodeRange[];
  active: EpisodeRange | null;
  anchor: number | null;
  onSelect: (range: EpisodeRange) => void;
  className?: string;
}) {
  const t = useTranslations();
  const anchorRange = anchor != null ? rangeContaining(ranges, anchor) : undefined;
  const rowRef = useRef<HTMLDivElement>(null);
  // 选中段的胶囊滚到中间（打开、换段都跟上）
  useEffect(() => {
    const chip = rowRef.current?.querySelector<HTMLElement>(
      `[data-range-index="${active?.index}"]`,
    );
    if (chip) centerInScroller(chip);
  }, [active?.index]);
  return (
    <div ref={rowRef} className={className}>
      <HScroller className="-mx-1 gap-2 px-1 py-0.5">
        {ranges.map((range) => {
          const on = range.index === active?.index;
          return (
            <button
              key={range.index}
              type="button"
              data-range-index={range.index}
              aria-pressed={on}
              onClick={() => onSelect(range)}
              className={`tnum relative shrink-0 whitespace-nowrap rounded-full px-3 py-1.5 text-sub transition ${
                on
                  ? "bg-white font-semibold text-black"
                  : "bg-white/[0.06] text-[var(--text-muted)] hover:bg-white/[0.1] hover:text-white"
              }`}
            >
              {episodeRangeLabel(range)}
              {range.index === anchorRange?.index && (
                <span
                  aria-label={t("library.item.resumeRange")}
                  className="absolute right-1.5 top-1 size-1.5 rounded-full bg-[#ffb340]"
                />
              )}
            </button>
          );
        })}
      </HScroller>
    </div>
  );
}

/** 横排首尾的「← 上一段 / 下一段 →」小卡，高度与分集剧照对齐 */
function RangeEdgeCard({
  dir,
  range,
  onSelect,
}: {
  dir: -1 | 1;
  range: EpisodeRange;
  onSelect: (range: EpisodeRange) => void;
}) {
  const t = useTranslations();
  return (
    <button
      type="button"
      onClick={() => onSelect(range)}
      className="tnum flex h-[112.5px] w-[96px] shrink-0 flex-col items-center justify-center gap-0.5 self-start rounded-xl bg-white/[0.04] text-caption text-[var(--text-muted)] ring-1 ring-white/[0.08] transition hover:text-white hover:ring-white/35"
    >
      <span>{dir === -1 ? t("library.item.previousRange") : t("library.item.nextRange")}</span>
      <span className="text-[var(--text-faint)]">{episodeRangeLabel(range)}</span>
    </button>
  );
}

/**
 * 「全部分集」面板：一排段胶囊 + 数字宫格（网页 10 列、手机 5 列）。
 * 打开时落在锚点所在的段，锚点格子描橙边并滚到可见；点格子由调用方关面板、选中那一集。
 */
function AllEpisodesPanel({
  episodes,
  ranges,
  anchor,
  selected,
  ownedCount,
  onClose,
  onPick,
}: {
  episodes: LibraryEpisode[];
  ranges: EpisodeRange[];
  anchor: number | null;
  selected: number | null;
  ownedCount: number;
  onClose: () => void;
  onPick: (episodeNumber: number) => void;
}) {
  const t = useTranslations();
  const [range, setRange] = useState(
    () => (anchor != null ? rangeContaining(ranges, anchor) : undefined) ?? ranges[0],
  );
  const gridRef = useRef<HTMLDivElement>(null);
  const cells = episodes.filter(
    (e) => e.episode_number >= range.first && e.episode_number <= range.last,
  );

  // 锚点在这一段就把它滚到宫格中间（第 50 集在宫格最底下，不滚看不见）
  useEffect(() => {
    const grid = gridRef.current;
    const hit = grid?.querySelector<HTMLElement>("[data-anchor]");
    if (!grid) return;
    if (!hit) {
      grid.scrollTop = 0;
      return;
    }
    const box = grid.getBoundingClientRect();
    const rect = hit.getBoundingClientRect();
    grid.scrollTop += rect.top - box.top - (box.height - rect.height) / 2;
  }, [range]);

  return (
    <Modal open onClose={onClose} label={t("library.item.allEpisodes")} width="2xl" panelClassName="flex max-h-[80vh] flex-col">
      <div className="flex items-center gap-2 px-5 pb-1 pt-4">
        <h2 className="text-body-lg font-semibold text-[var(--text)]">{t("library.item.allEpisodes")}</h2>
        <span className="tnum text-caption text-[var(--text-faint)]">
          {t("library.item.ownedEpisodeFraction", { owned: ownedCount, total: episodes.length })}
        </span>
        <button
          type="button"
          onClick={onClose}
          className="ml-auto text-sub text-[var(--text-muted)] transition hover:text-white"
        >
          {t("common.done")}
        </button>
      </div>
      <EpisodeRangeChips
        ranges={ranges}
        active={range}
        anchor={anchor}
        onSelect={setRange}
        className="px-5 pt-2"
      />
      <div
        ref={gridRef}
        className="grid min-h-0 flex-1 grid-cols-10 content-start gap-2 overflow-y-auto scroll-thin px-5 pb-5 pt-3 max-md:grid-cols-5"
      >
        {cells.map((episode) => (
          <EpisodeCell
            key={episode.episode_number}
            episode={episode}
            anchor={episode.episode_number === anchor}
            selected={episode.episode_number === selected}
            onPick={() => onPick(episode.episode_number)}
          />
        ))}
      </div>
    </Modal>
  );
}

/** 宫格的一格：已看 ✓、看了一半底部进度条、缺集虚线、锚点橙边、选中实心 */
function EpisodeCell({
  episode,
  anchor,
  selected,
  onPick,
}: {
  episode: LibraryEpisode;
  anchor: boolean;
  selected: boolean;
  onPick: () => void;
}) {
  const t = useTranslations();
  const progress = episode.position_ms > 0 ? (episode.progress_percent ?? null) : null;
  return (
    <button
      type="button"
      data-cell-episode={episode.episode_number}
      data-anchor={anchor ? "" : undefined}
      aria-pressed={selected}
      aria-label={t("library.item.episodeStatus", { episode: episode.episode_number, owned: episode.owned ? "yes" : "no", played: episode.played ? "yes" : "no" })}
      onClick={onPick}
      className={`tnum relative h-11 overflow-hidden rounded-[10px] text-ui transition ${
        selected
          ? "bg-white font-semibold text-black"
          : !episode.owned
            ? "border border-dashed border-white/[0.18] text-[var(--text-faint)] hover:border-white/35"
            : episode.played
              ? "bg-white/[0.03] text-[var(--text-muted)] hover:bg-white/[0.08]"
              : "bg-white/[0.07] text-[var(--text)] hover:bg-white/[0.12]"
      } ${anchor ? "shadow-[inset_0_0_0_2px_#ffb340]" : ""}`}
    >
      {episode.episode_number}
      {episode.played && (
        <CheckIcon className="pointer-events-none absolute right-1 top-1 size-2.5 stroke-[3] text-[var(--ok)]" />
      )}
      {progress != null && (
        <span
          className="pointer-events-none absolute bottom-0 left-0 h-[3px] bg-[var(--accent-2)]"
          style={{ width: `${progress}%` }}
        />
      )}
    </button>
  );
}

/** 分集横滚卡：16:9 剧照缩略图 + 集号集名；缺集置灰。

    观看状态与首页「最近观看」卡同一套视觉语言（同一张 playback_state 表，
    Jellyfin 客户端里看的进度也在内）：看了一半底部细进度条，看完右上角
    绿色对勾——用户扫一眼分集行就知道追到哪了。 */
function EpisodeCard({
  episode,
  selected,
  resume = false,
  schedule = null,
  externalLink,
  onSelect,
}: {
  episode: LibraryEpisode;
  selected: boolean;
  /** 接着看的那一集（只在分段的长季标）：左上角「接着看」 */
  resume?: boolean;
  /** 播出日历：有它才分得清「还没播」与「缺集」；没有时库里没有的集一律按缺集 */
  schedule?: SeasonAirSchedule | null;
  /** 外部播放器拉起目标；传了才在剧照右下角渲染独立菜单，分享页与缺集不传 */
  externalLink?: PlaybackExternalLinkRequest;
  onSelect: () => void;
}) {
  const t = useTranslations();
  const locale = useLocale();
  const tone = schedule && !episode.owned ? episodeTone(episode, schedule) : null;
  const airsToday = tone === "today" || tone === "todayFree";
  const unaired = airsToday || tone === "upcoming";
  // 看完 = 满条绿；看一半 = 百分比蓝；有记录但算不出百分比（无时长）给
  // 一根 60% 透明的整条兜底——三种形态与 RecentWatchCard 逐一对应。
  // 看完后重看到一半：对勾保留，进度条按这次看到哪画蓝条
  const resuming = episode.position_ms > 0;
  const progress = resuming ? episode.progress_percent : episode.played ? 100 : null;
  return (
    <div
      data-episode-number={episode.episode_number}
      className="group/episode relative w-[200px] shrink-0"
    >
      <button
        type="button"
        onClick={onSelect}
        aria-pressed={selected}
        className={`w-full rounded-xl text-left outline-none transition ${
          episode.owned || unaired ? "" : "opacity-45 saturate-50"
        }`}
      >
      <div
        className={`relative aspect-video overflow-hidden rounded-xl bg-[var(--poster-placeholder)] transition ${
          selected
            ? "ring-2 ring-white/85 shadow-[0_10px_30px_rgba(0,0,0,0.5)]"
            : "ring-1 ring-white/[0.08] hover:ring-white/35"
        }`}
      >
        {unaired ? (
          <UnairedStill episode={episode} schedule={schedule!} today={airsToday} locale={locale} />
        ) : (
          <PosterImage
            src={imageUrl(episode.still_url)}
            // 分集卡 200 宽、16:9 框
            width={200}
            alt={t("library.item.episodeStill", { episode: episode.episode_number })}
            className="size-full object-cover"
            fallback={
              <span className="tnum flex size-full items-center justify-center text-[22px] font-bold text-white/20">
                {episode.episode_number}
              </span>
            }
          />
        )}
        {resume && (
          <span className="pointer-events-none absolute left-1.5 top-1.5 rounded bg-[#ffb340] px-1.5 py-px text-micro font-bold text-black">
            {t("library.item.continue")}
          </span>
        )}
        {/* 右上角状态位：缺集与已看对勾同排（看过之后文件丢了两者会同时出现） */}
        {((!episode.owned && !unaired) || episode.played) && (
          <div className="pointer-events-none absolute right-1.5 top-1.5 flex items-center gap-1">
            {!episode.owned && !unaired && (
              <span className="rounded bg-black/60 px-1.5 py-px text-micro font-semibold text-[var(--warn)]">
                {t("library.item.missingBadge")}
              </span>
            )}
            {episode.played && (
              <span
                aria-label={t("library.item.watched")}
                className="flex size-5 items-center justify-center rounded-full bg-[var(--ok)] text-[#07120c] shadow-lg"
              >
                <CheckIcon className="size-3 stroke-[2.5]" />
              </span>
            )}
          </div>
        )}
        {progress != null ? (
          <div className="pointer-events-none absolute inset-x-1.5 bottom-1.5 h-[3px] overflow-hidden rounded-full bg-white/25">
            <div
              className={`h-full rounded-full ${resuming ? "bg-[var(--accent-2)]" : "bg-[var(--ok)]"}`}
              style={{ width: `${progress}%` }}
            />
          </div>
        ) : (
          episode.position_ms > 0 && (
            <div className="pointer-events-none absolute inset-x-1.5 bottom-1.5 h-[3px] rounded-full bg-[var(--accent-2)]/60" />
          )
        )}
      </div>
      <p
        className={`tnum mt-1.5 truncate text-sub ${
          selected ? "font-semibold text-white" : "text-[var(--text)]"
        }`}
      >
        {episode.episode_number}. {episode.name ?? t("library.item.episode", { episode: episode.episode_number })}
      </p>
      </button>
      {externalLink && (
        <ExternalPlayerEpisodeMenu
          request={externalLink}
          episodeNumber={episode.episode_number}
        />
      )}
    </div>
  );
}

/** 还没播的集的剧照位：今天播出描蓝边，之后的虚线框写播出日，没日期写待定档 */
function UnairedStill({
  episode,
  schedule,
  today,
  locale,
}: {
  episode: LibraryEpisode;
  schedule: SeasonAirSchedule;
  today: boolean;
  locale: AppLocale;
}) {
  const t = useTranslations();
  if (today) {
    const arrival = schedule.arrivals.find((a) => a.episode_number === episode.episode_number);
    return (
      <span className="flex size-full flex-col items-center justify-center gap-1 rounded-xl bg-[#11151d] shadow-[inset_0_0_0_1.5px_rgba(59,130,246,0.75)]">
        <span className="text-sub font-bold text-[var(--text)]">{t("library.item.airAirsToday")}</span>
        <span className={`text-micro ${schedule.subscription_id != null ? "text-[var(--info)]" : "text-[var(--text-muted)]"}`}>
          {schedule.subscription_id == null
            ? t("library.item.airNotSubscribed")
            : arrival?.stage === "downloading"
              ? t("library.item.airDownloading")
              : arrival?.stage === "organizing"
                ? t("library.item.airOrganizing")
                : arrival?.expected_at
                  ? t("library.item.airExpected", { time: formatClockTime(arrival.expected_at, locale) })
                  : t("library.item.airWaiting")}
        </span>
      </span>
    );
  }
  const date = episode.air_date;
  return (
    <span className="flex size-full flex-col items-center justify-center gap-1 rounded-xl border border-dashed border-white/25 bg-[#0e0f13]">
      <span className="tnum text-sub font-semibold text-[var(--text)]/85">
        {date
          ? t("library.item.airDateWeekday", { date: formatAirDay(date, locale), weekday: formatWeekday(date, locale) })
          : t("library.item.airUnscheduled")}
      </span>
      {date && (
        <span className="text-micro text-[var(--text-muted)]">
          {daysBetween(schedule.today, date) === 1
            ? t("library.item.airTomorrow")
            : t("library.item.airInDays", { count: daysBetween(schedule.today, date) })}
        </span>
      )}
    </span>
  );
}

/** 从完整文件路径提取保存目录，同时兼容 NAS/POSIX 与 Windows 分隔符。 */
function fileDirectory(filePath: string): string {
  const normalized = filePath.replace(/[\\/]+$/, "");
  const separatorIndex = Math.max(
    normalized.lastIndexOf("/"),
    normalized.lastIndexOf("\\"),
  );
  if (separatorIndex < 0) return "—";
  if (separatorIndex === 0) return normalized.slice(0, 1);
  return normalized.slice(0, separatorIndex);
}

/**
 * 文件区：详情正文的最后一块。电影与剧集当前集完全共用一套弱化样式，
 * 默认只露出文件名，点击后按物理文件展开尺寸、视频与码率。
 */
function FileSection({
  files,
  title,
  duplicateHref,
  duplicateLabel,
  onReplaceFile,
  onDeleteFile,
  onRestoreFile,
  onPurgeFile,
}: {
  files: LibraryItemFile[];
  title: string;
  /** 条目有多文件单元时的「处理重复」入口（管理页重复文件标签，按本条目筛选）；null 不显示 */
  duplicateHref?: Route | null;
  duplicateLabel?: string | null;
  onReplaceFile?: (file: LibraryItemFile) => void;
  onDeleteFile?: (file: LibraryItemFile) => void;
  /** 待回收行的恢复/立即清理（library-file-recycle.md §7）；未传则只读展示 */
  onRestoreFile?: (file: LibraryItemFile) => void;
  onPurgeFile?: (file: LibraryItemFile) => void;
}) {
  const t = useTranslations();
  return (
    <section>
      <h2 className="mb-3 flex items-center gap-2 text-ui font-medium tracking-[-0.01em] text-[var(--text-muted)]">
        <span>
          {title}{" "}
          <span className="tnum text-caption font-normal text-[var(--text-faint)]">
            {files.length}
          </span>
        </span>
        {duplicateHref && duplicateLabel && (
          <Link
            href={duplicateHref}
            className="ml-auto inline-flex items-center gap-1.5 rounded-full border border-[var(--warn)]/35 px-2.5 py-0.5 text-caption font-medium text-[var(--warn)] transition hover:bg-[var(--warn)]/10"
          >
            {duplicateLabel} {t("library.item.manageDuplicates")}
          </Link>
        )}
      </h2>
      <div className="overflow-hidden rounded-xl border border-white/[0.04] bg-white/[0.015]">
        {files.map((file) => (
          <FileRow
            key={file.id}
            file={file}
            onReplace={onReplaceFile && file.state === "in_place" && !file.missing ? () => onReplaceFile(file) : undefined}
            onDelete={onDeleteFile ? () => onDeleteFile(file) : undefined}
            onRestore={onRestoreFile ? () => onRestoreFile(file) : undefined}
            onPurge={onPurgeFile ? () => onPurgeFile(file) : undefined}
          />
        ))}
      </div>
    </section>
  );
}

/** 待回收行的倒计时文案：直读 purge_after，展示精度与清理周期无关。 */
/** 文件位置标签：在哪、传到哪一步了（cloud-storage.md §2「界面一律陈述事实」） */
function cloudLocationLabel(cloud: FileCloudCopy, locale: AppLocale): string {
  const t = appTranslator(locale);
  const where = cloud.backend_title;
  if (cloud.state === "uploading") return t("library.item.uploading", { where });
  if (cloud.state === "failed") return t("library.item.uploadFailed", { where });
  if (cloud.state === "lost") return cloud.local ? t("library.item.local") : t("library.item.cloudMissing", { where });
  return cloud.local ? t("library.item.localAndCloud", { where }) : where;
}

function purgeCountdown(purgeAfter: string | null, locale: AppLocale): string {
  const t = appTranslator(locale);
  if (!purgeAfter) return t("library.item.noAutoPurge");
  const ms = new Date(purgeAfter).getTime() - Date.now();
  if (ms <= 0) return t("library.item.purgeSoon");
  const days = Math.floor(ms / 86_400_000);
  const hours = Math.floor((ms % 86_400_000) / 3_600_000);
  if (days > 0) return t("library.item.purgeInDays", { days, hours });
  if (hours > 0) return t("library.item.purgeInHours", { hours });
  return t("library.item.purgeWithinHour");
}

function FileRow({
  file,
  onReplace,
  onDelete,
  onRestore,
  onPurge,
}: {
  file: LibraryItemFile;
  onReplace?: () => void;
  onDelete?: () => void;
  onRestore?: () => void;
  onPurge?: () => void;
}) {
  const t = useTranslations();
  const locale = useLocale();
  // 每个物理文件独立展开，多版本无需再维护额外的版本切换状态。
  const [expanded, setExpanded] = useState(false);
  const pictureInfo = [
    file.resolution ? formatVideoResolution(file.resolution) : null,
    file.hdr,
  ]
    .filter((value): value is string => Boolean(value))
    .join(" · ");
  const codec = videoCodecLabel(file.video_codec);
  const frameRate = frameRateLabel(file.frame_rate);
  const bitRate = file.bit_rate
    ? `${(file.bit_rate / 1_000_000).toFixed(1)} Mbps`
    : t("library.item.notProbed");
  const detailsId = `file-details-${file.id}`;

  return (
    <div className="border-b border-white/[0.035] last:border-b-0">
      <div className="group/filerow flex items-center gap-2 px-4 py-2.5 transition-colors hover:bg-white/[0.025]">
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={detailsId}
          onClick={() => setExpanded((value) => !value)}
          className="flex min-w-0 flex-1 items-center gap-2.5 text-left text-[var(--text-muted)] outline-none transition-colors hover:text-[var(--text)] focus-visible:text-[var(--text)]"
        >
          <ChevronRightIcon
            className={`size-3.5 shrink-0 transition-transform ${expanded ? "rotate-90" : ""}`}
          />
          <Tooltip
            content={
              <span className="tnum break-all font-mono text-caption leading-5">
                {/* 只在网盘上的文件本地路径是虚拟位置，悬浮给网盘上的路径 */}
                {file.cloud && !file.cloud.local && file.cloud.remote_path
                  ? `${file.cloud.account_name} › ${file.cloud.remote_path}`
                  : file.file_path}
              </span>
            }
            maxWidth={520}
          >
            <span
              className={`min-w-0 truncate text-sub ${
                file.state === "trashed" ? "text-[var(--text-faint)] line-through" : ""
              }`}
            >
              {file.file_name}
            </span>
          </Tooltip>
        </button>
        {/* 位置标签：只有网盘副本的文件才标（纯本地的保持原样） */}
        {file.cloud && (
          <span
            title={file.cloud.state === "failed" ? (file.cloud.error ?? undefined) : undefined}
            className={`flex shrink-0 items-center gap-1 rounded border px-1.5 py-px text-micro ${
              file.cloud.state === "failed"
                ? "border-[var(--warn)]/30 text-[var(--warn)]/80"
                : "border-white/15 text-[var(--text-muted)]"
            }`}
          >
            <CloudDriveIcon className="size-3" />
            {cloudLocationLabel(file.cloud, locale)}
          </span>
        )}
        {file.missing && (
          <span className="shrink-0 rounded border border-[var(--warn)]/30 px-1.5 py-px text-micro text-[var(--warn)]/80">
            {t("library.item.fileMissing")}
          </span>
        )}
        {file.state === "trashed" && (
          <span className="shrink-0 rounded border border-white/15 px-1.5 py-px text-micro text-[var(--text-faint)]">
            {t("library.item.awaitingRecycle")}
          </span>
        )}
        {file.state === "trashed" && onRestore && (
          <button
            type="button"
            onClick={onRestore}
            className="touch-target shrink-0 rounded-md px-2 py-1 text-caption font-medium text-[var(--text-muted)] transition hover:bg-white/[0.06] hover:text-white"
          >
            {t("library.item.restore")}
          </button>
        )}
        {file.state === "trashed" && onPurge && (
          <button
            type="button"
            onClick={onPurge}
            className="touch-target shrink-0 rounded-md px-2 py-1 text-caption font-medium text-[var(--text-faint)] transition hover:bg-white/[0.06] hover:text-[#ff9f9f]"
          >
            {t("library.item.purgeNow")}
          </button>
        )}
        {file.state === "in_place" && !file.missing && onReplace && (
          <button
            type="button"
            onClick={onReplace}
            className="touch-reveal touch-target shrink-0 rounded-md px-2 py-1 text-caption font-medium text-[var(--text-faint)] opacity-0 transition group-hover/filerow:opacity-100 hover:bg-white/[0.06] hover:text-white"
          >
            {t("library.item.replaceSource")}
          </button>
        )}
        {file.state !== "trashed" && onDelete && (
          <button
            type="button"
            aria-label={t("library.item.deleteFileLabel")}
            title={t("library.item.deleteFileLabel")}
            onClick={onDelete}
            className="touch-reveal touch-target shrink-0 rounded-md p-1.5 text-[var(--text-faint)] opacity-0 transition group-hover/filerow:opacity-100 hover:bg-white/[0.05] hover:text-[#ff9f9f]"
          >
            <TrashIcon className="size-4" />
          </button>
        )}
      </div>
      {file.state === "trashed" && (
        <p className="-mt-1 px-10 pb-2 text-caption leading-5 text-[var(--text-faint)] max-md:px-4">
          {purgeCountdown(file.purge_after, locale)}
          {file.trash_note ? ` · ${file.trash_note}` : ""}
        </p>
      )}
      {expanded && (
        <div
          id={detailsId}
          className="border-t border-white/[0.035] bg-black/[0.08] px-10 py-4 max-md:px-4"
        >
          <dl className="grid max-w-2xl grid-cols-[72px_minmax(0,1fr)] gap-x-5 gap-y-3 text-sub max-md:grid-cols-[64px_minmax(0,1fr)]">
            <dt className="text-[var(--text-faint)]">{t("library.item.saveDirectory")}</dt>
            <dd className="min-w-0 break-all font-mono text-caption leading-5 text-[var(--text-muted)]">
              {fileDirectory(file.file_path)}
            </dd>
            <dt className="text-[var(--text-faint)]">{t("library.item.addedAt")}</dt>
            <dd className="tnum text-[var(--text-muted)]">
              {formatDateTime(file.added_at)}
              <span className="ml-2 text-[var(--text-faint)]">
                · {formatRelativeTime(file.added_at)}
              </span>
            </dd>
            <dt className="text-[var(--text-faint)]">{t("library.item.source")}</dt>
            <dd className="min-w-0 text-[var(--text-muted)]">
              <span className="text-[var(--text)]">{file.origin.label}</span>
              {file.origin.detail && (
                <span className="block break-all font-mono text-caption leading-5 text-[var(--text-faint)]">
                  {file.origin.detail}
                </span>
              )}
            </dd>
            {file.kept_at && (
              <>
                <dt className="text-[var(--text-faint)]">{t("library.item.versions")}</dt>
                <dd className="text-[var(--text-muted)]">
                  {t("library.item.keptByYou")} {formatDateTime(file.kept_at)}
                  <span className="ml-1.5 text-[var(--text-faint)]">{t("library.item.notDuplicate")}</span>
                </dd>
              </>
            )}
            <dt className="text-[var(--text-faint)]">{t("library.item.fileSize")}</dt>
            <dd className="tnum text-[var(--text-muted)]">{formatBytes(file.size_bytes)}</dd>
            <dt className="text-[var(--text-faint)]">{t("library.item.releaseSource")}</dt>
            <dd className="text-[var(--text-muted)]">
              {mediaSourceDisplayLabel(file.media_source) || t("library.item.unidentified")}
              {file.media_source_manual && file.media_source !== USER_LOWEST_SOURCE && (
                <span className="ml-1.5 text-[var(--text-faint)]">{t("library.item.userAnnotated")}</span>
              )}
            </dd>
            <dt className="text-[var(--text-faint)]">{t("library.item.videoSpec")}</dt>
            <dd className="tnum text-[var(--text-muted)]">
              {pictureInfo || t("library.item.probeUnavailable")}
            </dd>
            <dt className="text-[var(--text-faint)]">{t("library.item.videoCodec")}</dt>
            <dd className="tnum text-[var(--text-muted)]">{codec || t("library.item.notProbed")}</dd>
            <dt className="text-[var(--text-faint)]">{t("library.item.bitDepth")}</dt>
            <dd className="tnum text-[var(--text-muted)]">
              {file.bit_depth ? `${file.bit_depth}-bit` : t("library.item.notProbed")}
            </dd>
            <dt className="text-[var(--text-faint)]">{t("library.item.frameRate")}</dt>
            <dd className="tnum text-[var(--text-muted)]">{frameRate || t("library.item.notProbed")}</dd>
            <dt className="text-[var(--text-faint)]">{t("library.item.colorSpace")}</dt>
            <dd className="tnum text-[var(--text-muted)]">
              {file.color_space || t("library.item.notProbed")}
            </dd>
            <dt className="text-[var(--text-faint)]">{t("library.item.videoBitrate")}</dt>
            <dd className="tnum text-[var(--text-muted)]">{bitRate}</dd>
          </dl>
        </div>
      )}
    </div>
  );
}

/**
 * 转移到其他库的弹窗：选库 → 预览 → 确认 → 进度 → 结论，四步走完一条路。
 *
 * 存在的理由：入库选库要么靠收藏范围自动路由、要么靠订阅时手选，两条路
 * 都会错——最典型的是韩剧被判进了「大陆华语剧」。此前对这种错分没有任何
 * 补救手段，只能手工挪目录再两边重扫。
 *
 * 界面上必须讲清的三件事（都在预览步骤里）：
 * 1. **搬的是磁盘目录**，不是"从列表里挪一下"——把源目录与目标目录并排列出；
 * 2. **跨盘要复制**：目标与源不在同一块盘时是完整复制而非改名，耗时按体积
 *    走，且会断开与做种目录的硬链接（磁盘占用翻倍）——这条必须显式警示；
 * 3. **目标已有同名目录就不干**：宁可让用户自己决断，绝不覆盖或合并。
 */
function TransferDialog({
  open,
  detail,
  libraryId,
  sourceLibrary,
  onFinished,
  onClose,
  onTransferred,
}: {
  open: boolean;
  detail: LibraryItemDetail;
  libraryId: number;
  /** 当前所在库；候选目标库与文案都按它的形态 × 来源决定 */
  sourceLibrary: MediaLibrary | null;
  onFinished: (targetLibraryId: number) => void;
  onClose: () => void;
  onTransferred: (targetLibraryId: number) => void;
}) {
  const t = useTranslations();
  const locale = useLocale();
  // 可选目标库：同类型、非当前库（类型不同是"认错了片子"，该走重新识别）
  const [candidates, setCandidates] = useState<MediaLibrary[] | null>(null);
  const [targetId, setTargetId] = useState<number | null>(null);
  const [preview, setPreview] = useState<TransferPreview | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 进行中/已完成的转移状态（后台任务，轮询同一个接口一路走到结论）
  const [status, setStatus] = useState<TransferStatus | null>(null);
  const [starting, setStarting] = useState(false);

  // 一文件一条目的库（其他 / 图片）：搬的是文件本身，不是"条目目录"
  const fileEntries = sourceLibrary != null && !sourceLibrary.capabilities.scraped;
  // 候选目标库的口径必须与后端 assert_transferable 一致：比的是**库**的来源，
  // 不是条目的来源——影视库里认不出的文件条目来源也是 local，拿它去筛会把
  // 同类型的影视库全筛掉，弹窗只剩一句"没有其他库可选"
  const sourceKind = sourceLibrary?.kind ?? detail.kind;
  const librarySource = sourceLibrary?.source ?? detail.source;
  useEffect(() => {
    if (!open) return;
    setTargetId(null);
    setPreview(null);
    setStatus(null);
    setError(null);
    listLibraries(sourceKind)
      // 同形态且同来源才能收（其他库 ↔ 其他库）
      .then((libs) =>
        setCandidates(libs.filter((l) => l.id !== libraryId && l.source === librarySource)),
      )
      .catch(() => setError(t("library.transfer.librariesFailed")));
  }, [open, sourceKind, librarySource, libraryId, t]);

  // 选中目标库就立刻算预览：用户要先看清"搬到哪、搬多少"才谈得上确认
  useEffect(() => {
    if (!open || targetId == null) return;
    let alive = true;
    setLoadingPreview(true);
    setPreview(null);
    setError(null);
    previewItemTransfer(libraryId, detail.media_item_id, targetId)
      .then((data) => alive && setPreview(data))
      .catch((err) => alive && setError(err instanceof Error ? err.message : t("library.transfer.previewFailed")))
      .finally(() => alive && setLoadingPreview(false));
    return () => {
      alive = false;
    };
  }, [open, targetId, libraryId, detail.media_item_id, t]);

  // 转移进行中：每秒拉一次进度，跑完自动切到结论页（不用 useVisiblePolling——
  // 这是用户正盯着看的短任务，页面切后台也该继续走完，回来直接看到结果）
  const running = status?.running ?? false;
  useEffect(() => {
    if (!open || !running) return;
    const timer = setInterval(() => {
      getLibraryItemTransferStatus(libraryId)
        .then((next) => {
          setStatus(next);
          if (!next.running && next.errors.length === 0 && next.target_library_id != null) {
            onFinished(next.target_library_id);
          }
        })
        .catch(() => {});
    }, 1000);
    return () => clearInterval(timer);
  }, [open, running, libraryId, onFinished]);

  const run = async () => {
    if (targetId == null) return;
    setStarting(true);
    setError(null);
    try {
      await transferLibraryItem(libraryId, detail.media_item_id, targetId);
      const next = await getLibraryItemTransferStatus(libraryId);
      setStatus(next);
      if (!next.running && next.errors.length === 0 && next.target_library_id != null) {
        onFinished(next.target_library_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : t("library.transfer.failed"));
    } finally {
      setStarting(false);
    }
  };

  const busy = starting || running;
  const finished = status != null && !status.running;
  const canRun =
    preview != null && preview.blocked.length === 0 && preview.moves.length > 0 && !busy;

  return (
    <Modal
      open={open}
      onClose={busy ? () => {} : onClose}
      label={t("library.transfer.title")}
      width="2xl"
      panelClassName="flex max-h-[80vh] flex-col"
    >
      <div className="scroll-thin flex-1 overflow-y-auto p-6">
        {finished ? (
          <TransferResult status={status!} />
        ) : (
          <>
            <h3 className="flex items-center gap-2 text-title-sm font-semibold text-[var(--text)]">
              <FolderIcon className="size-4.5 text-[var(--accent-2)]" />
              {t("library.transfer.heading", { title: detail.title })}
            </h3>
            {/* 搬运单元按库的能力档案分叉，文案必须跟着分叉：本地内容库
                （其他 / 图片）一文件一条目，搬的是文件本身而不是条目目录，
                照抄影视库的说法只会让用户以为整个分组目录都要被搬走 */}
            {fileEntries ? (
              <p className="mt-2 text-sub leading-6 text-[var(--text-muted)]">
                {t.rich("library.transfer.fileHint", { em: (chunks) => <span className="text-white/80">{chunks}</span> })}
              </p>
            ) : (
              <p className="mt-2 text-sub leading-6 text-[var(--text-muted)]">
                {t.rich("library.transfer.directoryHint", { em: (chunks) => <span className="text-white/80">{chunks}</span> })}
              </p>
            )}

            {/* —— 第一步：选目标库 —— */}
            <p className="mt-5 text-caption font-semibold uppercase tracking-[0.16em] text-[var(--text-faint)]">
              {t("library.transfer.target")}
            </p>
            {candidates == null ? (
              <p className="mt-2 text-sub text-[var(--text-muted)]">{t("library.transfer.loadingLibraries")}</p>
            ) : candidates.length === 0 ? (
              <p className="mt-2 text-sub leading-6 text-[#ffd08a]">
                {t("library.transfer.noTarget", { kind: libraryKindLabels(locale)[sourceKind] })}
              </p>
            ) : (
              <div className="mt-2 space-y-1.5">
                {candidates.map((lib) => (
                  <button
                    key={lib.id}
                    type="button"
                    disabled={busy}
                    onClick={() => setTargetId(lib.id)}
                    className={`flex w-full items-center gap-3 rounded-xl border px-3.5 py-2.5 text-left transition disabled:cursor-not-allowed disabled:opacity-50 ${
                      targetId === lib.id
                        ? "border-[var(--accent-2)]/60 bg-[var(--accent-2)]/[0.1]"
                        : "border-white/[0.08] bg-white/[0.03] hover:bg-white/[0.06]"
                    }`}
                  >
                    <span
                      className={`size-3.5 shrink-0 rounded-full border-2 ${
                        targetId === lib.id
                          ? "border-[var(--accent-2)] bg-[var(--accent-2)]"
                          : "border-white/25"
                      }`}
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block text-ui font-medium text-[var(--text)]">
                        {lib.name}
                        {lib.is_default && (
                          <span className="ml-2 text-caption font-normal text-[var(--text-faint)]">
                            {t("library.transfer.defaultLibrary")}
                          </span>
                        )}
                      </span>
                      <span className="block truncate font-mono text-caption text-white/45">
                        {lib.primary_root ?? t("library.transfer.noRoot")}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            )}

            {/* —— 第二步：预览「将要发生什么」 —— */}
            {loadingPreview && (
              <p className="mt-4 flex items-center gap-2 text-sub text-[var(--text-muted)]">
                <span className="size-3.5 animate-spin rounded-full border-2 border-white/20 border-t-white/70" />
                {t("library.transfer.calculating")}
              </p>
            )}
            {preview && (
              <TransferPlanPreview preview={preview} sourceName={sourceLibrary?.name ?? null} />
            )}
            {error && <p className="mt-3 text-sub leading-6 text-[#ff9f9f]">{error}</p>}
          </>
        )}
      </div>

      {/* —— 底栏：进行中只留进度，不给"取消"（搬到一半停不下来）—— */}
      <div className="flex items-center gap-3 border-t border-white/[0.07] px-6 py-4">
        {running && (
          <span className="flex min-w-0 flex-1 items-center gap-2 text-sub text-[var(--info)]">
            <span className="size-3.5 shrink-0 animate-spin rounded-full border-2 border-[var(--info)]/30 border-t-[var(--info)]" />
            <span className="truncate">
              {t("library.transfer.moving")}
              {status && status.total > 0 ? ` · ${status.processed}/${status.total}` : ""}
              {t("library.transfer.crossDiskProgress")}
            </span>
          </span>
        )}
        <div className="ml-auto flex gap-3">
          {finished ? (
            <>
              <button
                type="button"
                onClick={onClose}
                className="btn-glass px-4 py-2 text-ui font-medium text-[var(--text)]"
              >
                {t("library.transfer.stay")}
              </button>
              {status!.errors.length === 0 && status!.target_library_id != null && (
                <button
                  type="button"
                  onClick={() => onTransferred(status!.target_library_id!)}
                  className="btn-accent rounded-full px-5 py-2 text-ui font-semibold"
                >
                  {t("library.transfer.openTarget")}
                </button>
              )}
            </>
          ) : (
            <>
              <button
                type="button"
                onClick={onClose}
                disabled={busy}
                className="btn-glass px-4 py-2 text-ui font-medium text-[var(--text)] disabled:opacity-40"
              >
                {t("common.cancel")}
              </button>
              <button
                type="button"
                onClick={run}
                disabled={!canRun}
                className="btn-accent flex items-center gap-2 rounded-full px-5 py-2 text-ui font-semibold disabled:cursor-not-allowed disabled:opacity-40"
              >
                {starting && (
                  <span className="size-3.5 animate-spin rounded-full border-2 border-white/30 border-t-white" />
                )}
                {t("library.transfer.confirm")}
              </button>
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}

/** 转移计划预览：目标位置、体积、跨盘警示、阻断原因与跳过说明。 */
function TransferPlanPreview({
  preview,
  sourceName,
}: {
  preview: TransferPreview;
  sourceName: string | null;
}) {
  const t = useTranslations();
  return (
    <div className="mt-4 space-y-3">
      {preview.blocked.length > 0 && (
        <div className="rounded-xl border border-[#ff6b6b]/30 bg-[#ff6b6b]/[0.08] px-4 py-3 text-sub leading-6 text-[#ffb4b4]">
          {preview.blocked.map((b) => (
            <p key={b}>{b}</p>
          ))}
        </div>
      )}

      {preview.cross_device && preview.moves.length > 0 && (
        <div className="rounded-xl border border-[#ffd08a]/30 bg-[#ffd08a]/[0.08] px-4 py-3 text-sub leading-6 text-[#ffd08a]">
          {t.rich("library.transfer.crossDiskHint", { size: formatBytes(preview.total_bytes), em: (chunks) => <span className="font-semibold">{chunks}</span> })}
        </div>
      )}

      {preview.moves.length > 0 && (
        <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3.5">
          <p className="text-caption text-[var(--text-faint)]">
            {t("library.transfer.previewSummary", { paths: preview.moves.length, size: formatBytes(preview.total_bytes), missing: preview.missing_count })}
          </p>
          <div className="scroll-thin mt-2 max-h-44 space-y-2 overflow-y-auto">
            {preview.moves.map((m) => (
              <div key={m.source_path} className="tnum font-mono text-caption leading-5">
                <p className="break-all text-white/45">
                  {sourceName ? `${sourceName} · ` : ""}
                  {m.source_path}
                </p>
                <p className="break-all text-white/80">
                  ↳ {preview.target_library_name} · {m.target_path}
                </p>
              </div>
            ))}
          </div>
        </div>
      )}

      {preview.skips.length > 0 && (
        <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-3.5 text-caption leading-5 text-white/60">
          {preview.skips.map((s) => (
            <p key={s.file_path} className="break-all py-0.5">
              <span className="font-mono">{s.file_path}</span>：{s.reason}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

/** 转移结论页：搬了哪些路径、随迁多少台账、订阅是否跟着改挂。 */
function TransferResult({ status }: { status: TransferStatus }) {
  const t = useTranslations();
  const failed = status.errors.length > 0;
  return (
    <>
      <h3 className="text-title-sm font-semibold text-[var(--text)]">
        {failed ? t("library.transfer.partial") : t("library.transfer.done", { title: status.title ?? "", library: status.target_library_name ?? "" })}
      </h3>
      <div className="scroll-thin mt-4 max-h-56 overflow-y-auto rounded-xl border border-white/[0.08] bg-white/[0.03] p-3.5">
        {status.moved_paths.map((p) => (
          <p
            key={p}
            className="tnum break-all py-0.5 font-mono text-caption leading-5 text-white/70"
          >
            {p}
          </p>
        ))}
        {status.moved_paths.length === 0 && (
          <p className="text-sub text-[var(--text-muted)]">{t("library.transfer.noPathsMoved")}</p>
        )}
      </div>
      {failed && (
        <div className="mt-3 space-y-1 text-sub leading-5 text-[#ff9f9f]">
          {status.errors.map((e) => (
            <p key={e}>{e}</p>
          ))}
        </div>
      )}
      <p className="mt-3 text-sub leading-6 text-[var(--text-muted)]">
        {t("library.transfer.resultSummary", { files: status.files_relocated, size: formatBytes(status.bytes_moved), removed: status.removed_dirs, subscription: status.subscription_moved ? "yes" : "no" })}
      </p>
    </>
  );
}

/**
 * 删除确认弹窗：全站唯一真删磁盘的操作，把后果一次性讲透——
 * 列出将被清掉的目录、文件数与体积，勾选确认后才放开红色按钮；
 * 完成后展示实际删除的路径清单，让用户对"删了什么"有完整凭据。
 */
function DeleteDialog({
  open,
  detail,
  libraryId,
  onClose,
  onDeleted,
}: {
  open: boolean;
  detail: LibraryItemDetail;
  libraryId: number;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const t = useTranslations();
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ItemDeleteResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const deletePreview = useDeletePreview(open, libraryId, detail.media_item_id);

  useEffect(() => {
    if (open) {
      setConfirmed(false);
      setResult(null);
      setError(null);
      setSelected(new Set());
    }
  }, [open]);

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(await deleteLibraryItem(libraryId, detail.media_item_id, [...selected]));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("library.item.deleteFailedRetry"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} onClose={busy ? () => {} : onClose} label={t("library.item.deleteMovie")} width="lg">
      <div className="p-6">
        {result ? (
          <>
            <h3 className="text-title-sm font-semibold text-[var(--text)]">
              {result.errors.length > 0 ? t("library.item.deletePartial") : t("library.item.deletedPermanently")}
            </h3>
            <div className="scroll-thin mt-4 max-h-56 overflow-y-auto rounded-xl border border-white/[0.08] bg-white/[0.03] p-3.5">
              {result.removed_paths.map((p) => (
                <p key={p} className="tnum break-all py-0.5 font-mono text-caption leading-5 text-white/70">
                  {p}
                </p>
              ))}
              {result.removed_paths.length === 0 && (
                <p className="text-sub text-[var(--text-muted)]">{t("library.item.noPathsDeleted")}</p>
              )}
            </div>
            {result.errors.length > 0 && (
              <div className="mt-3 space-y-1 text-sub leading-5 text-[#ff9f9f]">
                {result.errors.map((e) => (
                  <p key={e}>{e}</p>
                ))}
              </div>
            )}
            <p className="mt-3 text-sub text-[var(--text-muted)]">
              {t("library.item.deleteResult", { count: result.rows_deleted, size: formatBytes(result.freed_bytes) })}
            </p>
            <DeleteFollowUps items={result.follow_ups ?? []} />
            <div className="mt-5 flex justify-end">
              <button
                type="button"
                onClick={onDeleted}
                className="btn-accent rounded-full px-5 py-2 text-ui font-semibold"
              >
                {t("library.item.backToInventory")}
              </button>
            </div>
          </>
        ) : deletePreview.preview?.cloud?.read_only ? (
          <ReadOnlyDeleteNotice
            heading={t("library.item.deleteHeading", { title: detail.title })}
            backend={deletePreview.preview.cloud.backend_title}
            onClose={onClose}
          />
        ) : (
          <>
            <h3 className="flex items-center gap-2 text-title-sm font-semibold text-[var(--text)]">
              <TrashIcon className="size-4.5 text-[#ff9f9f]" />
              {t("library.item.deleteHeading", { title: detail.title })}
            </h3>
            <p className="mt-3 text-ui leading-6 text-white/80">
              {t.rich("library.item.deleteWarning", {
                count: detail.file_count, size: formatBytes(detail.total_size_bytes),
                em: (chunks) => <span className="font-semibold text-[#ff9f9f]">{chunks}</span>,
                amount: (chunks) => <span className="tnum font-semibold">{chunks}</span>,
                bytes: (chunks) => <span className="tnum font-semibold">{chunks}</span>,
              })}
            </p>
            <div className="scroll-thin mt-4 max-h-40 overflow-y-auto rounded-xl border border-white/[0.08] bg-white/[0.03] p-3.5">
              {(detail.entry_dirs.length > 0
                ? detail.entry_dirs
                : detail.files.map((f) => f.file_path)
              ).map((p) => (
                <p key={p} className="tnum flex items-start gap-1.5 break-all py-0.5 font-mono text-caption leading-5 text-white/70">
                  <FolderIcon className="mt-0.5 size-3.5 shrink-0 text-white/40" />
                  {p}
                </p>
              ))}
            </div>
            <DeleteOptions
              preview={deletePreview.preview}
              error={deletePreview.error}
              selected={selected}
              onToggle={(key) => setSelected((prev) => toggled(prev, key))}
              disabled={busy}
            />
            <label className="mt-4 flex cursor-pointer items-start gap-2.5 text-sub leading-6 text-white/80">
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
                className="mt-1 size-4 accent-[#ff6b6b]"
              />
              {t("library.item.deleteAcknowledge")}
            </label>
            {error && <p className="mt-3 text-sub text-[#ff9f9f]">{error}</p>}
            <div className="mt-5 flex justify-end gap-3">
              <button
                type="button"
                onClick={onClose}
                disabled={busy}
                className="btn-glass px-4 py-2 text-ui font-medium text-[var(--text)]"
              >
                {t("common.cancel")}
              </button>
              <button
                type="button"
                onClick={run}
                disabled={!confirmed || busy}
                className="flex items-center gap-2 rounded-full bg-[var(--danger-solid)] px-5 py-2 text-ui font-semibold text-white transition hover:bg-[var(--danger-solid-hover)] disabled:cursor-not-allowed disabled:opacity-40"
              >
                {busy && (
                  <span className="size-3.5 animate-spin rounded-full border-2 border-white/30 border-t-white" />
                )}
                {busy ? t("library.item.deleting") : t("library.item.deletePermanently")}
              </button>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}

/**
 * 单文件删除确认弹窗：条目删除的文件级姊妹（多版本洗掉一个 / 删某集重下）。
 * 与 DeleteDialog 同一套三段式：讲透后果 → 勾选确认 → 红色按钮；
 * 完成后展示实际删除的路径清单。两条必须讲清的规则：
 * 1. 最后一个文件会升级为整条目删除（后端行为，不留只剩 NFO/海报的空目录）；
 * 2. 该单元有订阅盯着时，删掉最后一份拷贝订阅会自动重新下载补齐。
 */
function DeleteFileDialog({
  file,
  detail,
  libraryId,
  onClose,
  onDeleted,
}: {
  file: LibraryItemFile | null;
  detail: LibraryItemDetail;
  libraryId: number;
  onClose: () => void;
  onDeleted: (deletedItem: boolean) => void;
}) {
  const t = useTranslations();
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ItemDeleteResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const deletePreview = useDeletePreview(file != null, libraryId, detail.media_item_id, file?.id);
  // 条目在本库只剩这一行台账（含 missing 行）→ 后端会升级为整条目删除
  const isLast = detail.files.length === 1;

  useEffect(() => {
    if (file) {
      setConfirmed(false);
      setResult(null);
      setError(null);
      setSelected(new Set());
    }
  }, [file]);

  if (!file) return null;

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(await deleteLibraryFile(libraryId, detail.media_item_id, file.id, [...selected]));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("library.item.deleteFailedRetry"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open onClose={busy ? () => {} : onClose} label={t("library.item.deleteFile")} width="lg">
      <div className="p-6">
        {result ? (
          <>
            <h3 className="text-title-sm font-semibold text-[var(--text)]">
              {result.errors.length > 0 ? t("library.item.deleteFailed") : t("library.item.deleted")}
            </h3>
            <div className="scroll-thin mt-4 max-h-56 overflow-y-auto rounded-xl border border-white/[0.08] bg-white/[0.03] p-3.5">
              {result.removed_paths.map((p) => (
                <p key={p} className="tnum break-all py-0.5 font-mono text-caption leading-5 text-white/70">
                  {p}
                </p>
              ))}
              {result.removed_paths.length === 0 && (
                <p className="text-sub text-[var(--text-muted)]">
                  {t("library.item.deleteNoPaths", { missing: file.missing ? "yes" : "no" })}
                </p>
              )}
            </div>
            {result.errors.length > 0 && (
              <div className="mt-3 space-y-1 text-sub leading-5 text-[#ff9f9f]">
                {result.errors.map((e) => (
                  <p key={e}>{e}</p>
                ))}
              </div>
            )}
            <p className="mt-3 text-sub text-[var(--text-muted)]">
              {t("library.item.deleteResult", { count: result.rows_deleted, size: formatBytes(result.freed_bytes) })}
            </p>
            <DeleteFollowUps items={result.follow_ups ?? []} />
            <div className="mt-5 flex justify-end">
              <button
                type="button"
                onClick={() => onDeleted(isLast && result.errors.length === 0)}
                className="btn-accent rounded-full px-5 py-2 text-ui font-semibold"
              >
                {t("common.done")}
              </button>
            </div>
          </>
        ) : deletePreview.preview?.cloud?.read_only ? (
          <ReadOnlyDeleteNotice
            heading={t("library.item.deleteFile")}
            backend={deletePreview.preview.cloud.backend_title}
            onClose={onClose}
          />
        ) : (
          <>
            <h3 className="flex items-center gap-2 text-title-sm font-semibold text-[var(--text)]">
              <TrashIcon className="size-4.5 text-[#ff9f9f]" />
              {t("library.item.deleteFile")}
            </h3>
            <p className="mt-3 text-ui leading-6 text-white/80">
              {file.missing ? (
                <>{t("library.item.deleteMissingHint")}</>
              ) : (
                <>
                  {t.rich("library.item.deleteFileWarning", { em: (chunks) => <span className="font-semibold text-[#ff9f9f]">{chunks}</span> })}
                </>
              )}
            </p>
            <div className="mt-4 rounded-xl border border-white/[0.08] bg-white/[0.03] p-3.5">
              <p className="text-ui text-[var(--text)]">
                {detail.kind !== "movie" &&
                  (file.episode_number > 0 || file.season_number > 0) && (
                    <span className="tnum mr-2 text-sub font-semibold text-[var(--accent-2)]">
                      S{String(file.season_number).padStart(2, "0")}E
                      {String(file.episode_number).padStart(2, "0")}
                    </span>
                  )}
                {file.file_name}
                <span className="tnum ml-2 text-sub text-[var(--text-muted)]">
                  {formatBytes(file.size_bytes)}
                </span>
              </p>
              <p className="tnum mt-1 break-all font-mono text-caption leading-5 text-white/50">
                {file.file_path}
              </p>
            </div>
            {isLast && (
              <p className="mt-3 rounded-xl border border-[var(--warn)]/30 bg-[var(--warn)]/[0.06] px-3.5 py-2.5 text-sub leading-6 text-[var(--warn)]">
                {t("library.item.deleteLastWarning", { title: detail.title })}
              </p>
            )}
            <p className="mt-3 text-caption leading-5 text-[var(--text-faint)]">
              {t("library.item.redownloadHint")}
            </p>
            {!file.missing && (
              <DeleteOptions
                preview={deletePreview.preview}
                error={deletePreview.error}
                selected={selected}
                onToggle={(key) => setSelected((prev) => toggled(prev, key))}
                disabled={busy}
              />
            )}
            <label className="mt-4 flex cursor-pointer items-start gap-2.5 text-sub leading-6 text-white/80">
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
                className="mt-1 size-4 accent-[#ff6b6b]"
              />
              {t("library.item.deleteFileAcknowledge", { last: isLast ? "yes" : "no" })}
            </label>
            {error && <p className="mt-3 text-sub text-[#ff9f9f]">{error}</p>}
            <div className="mt-5 flex justify-end gap-3">
              <button
                type="button"
                onClick={onClose}
                disabled={busy}
                className="btn-glass px-4 py-2 text-ui font-medium text-[var(--text)]"
              >
                {t("common.cancel")}
              </button>
              <button
                type="button"
                onClick={run}
                disabled={!confirmed || busy}
                className="flex items-center gap-2 rounded-full bg-[var(--danger-solid)] px-5 py-2 text-ui font-semibold text-white transition hover:bg-[var(--danger-solid-hover)] disabled:cursor-not-allowed disabled:opacity-40"
              >
                {busy && (
                  <span className="size-3.5 animate-spin rounded-full border-2 border-white/30 border-t-white" />
                )}
                {busy ? t("library.item.deleting") : t("library.item.deletePermanently")}
              </button>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}

/** 文件在只读的后端上（媒体服务器）：没有可确认的删除，只说清楚原因（media-server-plugins.md §4）。 */
function ReadOnlyDeleteNotice({
  heading,
  backend,
  onClose,
}: {
  heading: string;
  backend: string;
  onClose: () => void;
}) {
  const t = useTranslations();
  return (
    <>
      <h3 className="flex items-center gap-2 text-title-sm font-semibold text-[var(--text)]">
        <TrashIcon className="size-4.5 text-[#ff9f9f]" />
        {heading}
      </h3>
      <p className="mt-3 text-ui leading-6 text-white/80">
        {t("library.deletion.cloudReadOnly", { backend })}
      </p>
      <div className="mt-5 flex justify-end">
        <button
          type="button"
          onClick={onClose}
          className="btn-glass px-4 py-2 text-ui font-medium text-[var(--text)]"
        >
          {t("common.close")}
        </button>
      </div>
    </>
  );
}

function toggled(set: Set<string>, key: string): Set<string> {
  const next = new Set(set);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  return next;
}

/** 「合集」那一行最多摆几个，再多的收进「还有 N 个」。 */
const COLLECTION_ROW_LIMIT = 3;

/**
 * 元数据区的一行「标签 + 若干链接」：系列、合集共用。
 *
 * 标签列宽与紧随其后的音轨 / 字幕行**逐字同款**（`w-10` + `gap-4` +
 * `text-sub text-[var(--text-faint)]`）——这四行是连着排的，标签列差几个像素
 * 就会看出来。第一版自作主张用了另一套间距，截图上四行分成两段，一眼就歪。
 *
 * 值之间用 `·` 分隔，与上方的类型行同一套读法。
 */
function MetaLinkRow({ label, children }: { label: string; children: ReactNode }) {
  const items = Children.toArray(children);
  return (
    <div className="text-on-image mt-2 flex items-baseline gap-4 text-ui leading-6 text-white/72 max-md:text-sub">
      <span className="w-10 shrink-0 text-sub text-[var(--text-faint)]">{label}</span>
      <span className="min-w-0">
        {items.map((child, index) => (
          <Fragment key={index}>
            {index > 0 && <span className="text-white/30"> · </span>}
            {child}
          </Fragment>
        ))}
      </span>
    </div>
  );
}
