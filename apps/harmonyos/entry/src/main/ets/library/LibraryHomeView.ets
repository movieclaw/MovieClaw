import { connection } from '@kit.NetworkKit';
import { accessibility } from '@kit.AccessibilityKit';
import { curves } from '@kit.ArkUI';
import { AppNavBar } from '../common/AppNavBar';
import { TipsStore } from '../common/TipsStore';
import {
  REELS_FLOOR_REFRESH_AT,
  ReelsFloorDim,
  ReelsFloorGap,
  ReelsFloorState,
  ReelsFloorTipCard
} from './ReelsFloor';
import { Theme } from '../theme/AppTheme';
import { TabBarCollapse } from '../common/TabBarCollapse';
import { GlassButtonModifier, GlassTone } from '../common/GlassControls';
import { AppModel } from '../common/AppModel';
import { Permissions } from '../common/Permissions';
import { ApiClient, ApiError, ApiQuery, QueryPair } from '../api/ApiClient';
import { MovieClawApi } from '../api/Endpoints';
import { RemoteImage, RemoteImagePrefetch } from '../common/RemoteImage';
import { ImageUrls, ImageVariant } from '../common/ImageUrls';
import { AppFooter } from '../common/AppFooter';
import { Formatters } from '../common/Formatters';
import {
  FavoriteItemView,
  HomeRowPref,
  LibraryItemView,
  LibraryKindGenreView,
  LibraryView,
  PlaybackHistoryClearView,
  UpNextItemView,
  UpNextView
} from '../api/Models';
import { LibraryHomePrefs, LibraryHomeStore } from './LibraryHomeStore';
import { LibraryCustomizeSheet, LibraryHomePrefsHolder } from './LibraryCustomizeSheet';
import { LibraryRouteParams } from './LibraryRouteParams';
import { KindWallParams } from './LibraryKindWallPage';
import { CollectionRouteParams } from './CollectionDetailPage';
import { PlayerParams } from '../player/PlayerParams';
import { ChatParams } from '../agent/ChatParams';
import { TorrentParams } from '../search/TorrentResultsPage';
import { ReelsParams } from '../reels/ReelsPage';
import { RecycleParams } from './RecycleBinPage';
import { HeroBanner } from './HeroBanner';
import { SubscriptionParams } from '../subscriptions/SubscriptionDetailPage';
import { ItemRouteParams } from './LibraryItemDetailPage';
import {
  CollectionRowKind,
  FavoritesKind,
  GenresKind,
  HomeRow,
  HomeRows,
  LibrariesKind,
  LibraryRowKind,
  MediaKindRowKind,
  UpNextKind
} from './HomeRows';
import {
  EmptyState,
  LibraryArtwork,
  LibraryKindMeta,
  LibraryPosterCell,
  LibraryProgressRing,
  LibrarySectionHeader,
  ScanPhase,
  episodeCode,
  favoriteLevelLabel,
  formatRecentAddition,
  libraryBytes,
  libraryFromNow
} from './LibraryShared';
import { SpatialMaterial } from '../common/SpatialMaterial';

/** UpNextCard 的空默认值（ArkTS 组件属性必须有初值；父组件一定会覆盖） */
const EMPTY_UP_NEXT: UpNextItemView = {
  media_item_id: 0,
  library_id: 0,
  kind: 'movie',
  title: '',
  year: null,
  poster_url: null,
  poster_aspect: 0.66,
  backdrop_url: null,
  episode_still_url: null,
  season_number: 0,
  episode_number: 0,
  episode_title: null,
  unwatched_ahead_count: 0,
  position_ms: 0,
  duration_ms: null,
  progress_percent: null,
  advanced: false,
  last_played_at: ''
};

/** 横滚海报行里的一格（库行 / 合集行 / 收藏行统一形态，对应 iOS 端 PosterRowItem） */
class PosterRowItem {
  readonly id: number;
  readonly libraryId: number;
  readonly title: string;
  readonly year: number | null;
  /** 已解析成可请求的 URL；null = 无图 */
  readonly url: string | null;
  readonly aspect: number;
  /** 长按信息（最近添加的季集范围、入库时间、收藏层级） */
  readonly info: string[];
  /** 海报左下角金色徽章（杜比视界 / HDR / Atmos 规格） */
  readonly goldBadge: string | null;

  constructor(id: number, libraryId: number, title: string, year: number | null,
    url: string | null, aspect: number, info: string[], goldBadge: string | null = null) {
    this.id = id;
    this.libraryId = libraryId;
    this.title = title;
    this.year = year;
    this.url = url;
    this.aspect = aspect;
    this.info = info;
    this.goldBadge = goldBadge;
  }

  private static badgeFromSpec(dynamicRange?: string | null, hasAtmos?: boolean | null): string | null {
    const dr: string = dynamicRange ?? '';
    if (dr === 'Dolby Vision') {
      return hasAtmos === true ? 'DV · Atmos' : '杜比视界';
    }
    if (dr === 'HDR10+' || dr === 'HDR Vivid') {
      return dr;
    }
    if (hasAtmos === true) {
      return 'Atmos';
    }
    return null;
  }

  /** LazyForEach 渲染键：条目元数据或封面变化时键随内容变，避免同 id 复用旧显示。 */
  renderKey(): string {
    return `${this.id}|${this.title}|${this.year ?? ''}|${this.url ?? ''}|${this.aspect}|${this.goldBadge ?? ''}|${this.info.join('\u0001')}`;
  }

  static fromItem(item: LibraryItemView, fallbackLibrary: number, origin: string): PosterRowItem {
    const info: string[] = [];
    if (item.kind === 'tv' && item.recent_addition !== null && item.recent_addition !== undefined) {
      const label: string | null = formatRecentAddition(item.recent_addition);
      if (label !== null) {
        info.push(label);
      }
    }
    if (item.added_at !== null && item.added_at !== undefined) {
      info.push(`${libraryFromNow(item.added_at)}入库`);
    }
    const badge: string | null = PosterRowItem.badgeFromSpec(
      item.dynamic_range ?? null, item.has_atmos ?? null);
    return new PosterRowItem(item.media_item_id, item.library_id ?? fallbackLibrary, item.title,
      item.year ?? null, ImageUrls.resolve(origin, item.poster_url, ImageVariant.posterCard),
      item.primary_aspect, info, badge);
  }

  static fromFavorite(item: FavoriteItemView, origin: string): PosterRowItem {
    const level: string | null = favoriteLevelLabel(item.kind,
      item.favorite_season_number ?? null, item.favorite_episode_number ?? null);
    const info: string[] = level !== null ? [level] : [];
    return new PosterRowItem(item.media_item_id, item.library_id, item.title, item.year ?? null,
      ImageUrls.resolve(origin, item.poster_url, ImageVariant.posterCard), item.primary_aspect, info, null);
  }
}

/**
 * 首页行清单的数据源（LazyForEach 用）。
 *
 * 首页竖向外层是 List：每一行（接下来继续 / 收藏 / 我的媒体库 / 每个库一行「最近添加」/
 * 每个合集一行）都是一个 ListItem。行数 = 3 内置 + N 个可见库 + M 条自定义合集，
 * 一个库几十部时全量建树会一次建出几百个海报格——所以外层改成 List + LazyForEach，
 * 只建可视区附近的行。
 *
 * rows 每次 reload 整体重赋值（syncFromStore 里 HomeRows.build 返回全新数组，不是就地改字段），
 * 这里跟着整体换 + onDataReloaded；行组件是否重建由外层 LazyForEach 的键值决定，
 * 键里拼了 rowContentSignature（见 LibraryHomeView.rowContentSignature），条目一变键就变。
 */
class HomeRowSource implements IDataSource {
  private rows: HomeRow[] = [];
  private listeners: DataChangeListener[] = [];

  totalCount(): number {
    return this.rows.length;
  }

  getData(index: number): HomeRow {
    return this.rows[index];
  }

  registerDataChangeListener(listener: DataChangeListener): void {
    if (this.listeners.indexOf(listener) < 0) {
      this.listeners.push(listener);
    }
  }

  unregisterDataChangeListener(listener: DataChangeListener): void {
    const at: number = this.listeners.indexOf(listener);
    if (at >= 0) {
      this.listeners.splice(at, 1);
    }
  }

  /** 整批换成这一批首页行 */
  setRows(rows: HomeRow[]): void {
    this.rows = rows;
    for (const listener of this.listeners) {
      listener.onDataReloaded();
    }
  }
}

/**
 * 横滚海报行的数据源（行内 LazyForEach 用）：一行的海报只建视区附近的格子，
 * 百部片子的库行不再整行全量建 100 个组件。
 */
class PosterRowSource implements IDataSource {
  private items: PosterRowItem[] = [];
  private listeners: DataChangeListener[] = [];

  totalCount(): number {
    return this.items.length;
  }

  getData(index: number): PosterRowItem {
    return this.items[index];
  }

  registerDataChangeListener(listener: DataChangeListener): void {
    if (this.listeners.indexOf(listener) < 0) {
      this.listeners.push(listener);
    }
  }

  unregisterDataChangeListener(listener: DataChangeListener): void {
    const at: number = this.listeners.indexOf(listener);
    if (at >= 0) {
      this.listeners.splice(at, 1);
    }
  }

  setItems(items: PosterRowItem[]): void {
    this.items = items;
    for (const listener of this.listeners) {
      listener.onDataReloaded();
    }
  }
}

/**
 * 横滚海报行组件（收藏行 / 库行 / 合集行统一形态）。
 *
 * 之前是 `Scroll + Row + ForEach`：一行 100 部就一次建 100 个海报格，行进入视区那一帧
 * 集中建树直接掉帧。改成横向 `List + LazyForEach + cachedCount`：只建视区 ±4 格，
 * 滚动复用走格子的 @Reusable 池（LibraryPosterCell）。
 */
@Component
struct PosterRowView {
  @Prop rowId: string = '';
  @Prop title: string = '';
  @Prop moreTitle: string = '';
  @Prop hasMore: boolean = true;
  @Prop @Watch('onItemsChanged') items: PosterRowItem[] = [];
  onMore: (rowId: string) => void = (_rowId: string): void => {
  };
  onOpenItem: (item: PosterRowItem) => void = (_item: PosterRowItem): void => {
  };

  private source: PosterRowSource = new PosterRowSource();

  aboutToAppear(): void {
    this.source.setItems(this.items);
  }

  private onItemsChanged(): void {
    this.source.setItems(this.items);
  }

  build() {
    Column({ space: 12 }) {
      LibrarySectionHeader({
        title: this.title,
        trailingText: this.hasMore ? this.moreTitle : '',
        onTrailing: this.hasMore ? (): void => {
          this.onMore(this.rowId);
        } : null
      })
      List({ space: 12 }) {
        LazyForEach(this.source, (item: PosterRowItem) => {
          ListItem() {
            Column() {
              LibraryPosterCell({
                title: item.title,
                year: item.year,
                url: item.url ?? '',
                imageAspect: item.aspect,
                frameAspect: Theme.posterAspect,
                goldBadge: item.goldBadge,
                geometryId: `mc-item-${item.id}`
              })
            }
            .width(124)
            .onClick(() => {
              this.onOpenItem(item);
            })
            .bindContextMenu(this.PosterInfoMenu(item), ResponseType.LongPress)
          }
        }, (item: PosterRowItem) => item.renderKey())
      }
      .listDirection(Axis.Horizontal)
      .scrollBar(BarState.Off)
      .cachedCount(4)
      .padding({ left: Theme.pagePadding, right: Theme.pagePadding })
      .width('100%')
    }
    .padding({ top: 24 })
    .width('100%')
    .alignItems(HorizontalAlign.Start)
  }

  /** 长按海报：最近添加的季集范围、入库时间、收藏层级 */
  @Builder
  PosterInfoMenu(item: PosterRowItem) {
    Menu() {
      ForEach(item.info, (line: string) => {
        MenuItem({ content: line })
      }, (line: string) => line)
    }
  }
}

/**
 * 「接下来继续」横卡（对应 iOS 端 UpNextCard / Web up-next-row）：
 * 分集剧照或背景图、续播进度、「还有 N 集」，中央常驻空心播放键直接进播放器
 * （触摸屏没有悬停，藏起来等于不存在）；点卡片进条目详情。
 */
@Component
struct UpNextCard {
  item: UpNextItemView = EMPTY_UP_NEXT;
  origin: string = '';
  /** 点卡片进条目详情（本组件是独立 struct，拿不到 navStack，由首页压栈） */
  onOpen: (item: UpNextItemView) => void = () => {
  };
  /** 中央播放键：直接开播（宿主负责压栈） */
  onPlay: (item: UpNextItemView) => void = () => {
  };
  /** 剧照地址在、但图加载失败：剧集印集号、电影退回海报模糊铺底（同 Web 的 fallback） */
  @State private artFailed: boolean = false;

  private isEpisode(): boolean {
    return this.item.kind === 'tv';
  }

  private code(): string | null {
    return this.isEpisode() ? episodeCode(this.item.season_number, this.item.episode_number) : null;
  }

  private context(): string {
    if (this.isEpisode()) {
      const parts: string[] = [];
      const code: string | null = this.code();
      if (code !== null) {
        parts.push(code);
      }
      const title: string | null = this.item.episode_title ?? null;
      if (title !== null && title.length > 0) {
        parts.push(title);
      }
      return parts.join(' · ');
    }
    const year: number | null = this.item.year ?? null;
    return year === null ? '' : `${year}`;
  }

  private artUrl(): string | null {
    const raw: string | null = this.isEpisode()
      ? (this.item.episode_still_url ?? null)
      : (this.item.backdrop_url ?? null);
    return ImageUrls.resolve(this.origin, raw, ImageVariant.landscapeCard);
  }

  private posterFallbackUrl(): string | null {
    return ImageUrls.resolve(this.origin, this.item.poster_url, ImageVariant.card(this.item.poster_aspect));
  }

  /** 「已播 / 总时长」：只在看了一半时出现（四舍五入到秒，同 Web） */
  private clockText(): string | null {
    const duration: number | null = this.item.duration_ms ?? null;
    if (this.item.position_ms <= 0 || duration === null || duration <= 0) {
      return null;
    }
    return `${Formatters.clock(Math.round(this.item.position_ms / 1000))} / ${Formatters.clock(Math.round(duration / 1000))}`;
  }

  /** 第三行：为什么它在这儿 */
  private stateLabel(): string {
    const ago: string = libraryFromNow(this.item.last_played_at);
    if (this.item.advanced) {
      return `${ago}看完上一集`;
    }
    const percent: number | null = this.item.progress_percent ?? null;
    if (this.item.position_ms > 0 && percent !== null && this.clockText() === null) {
      return `${ago}看到 ${percent}%`;
    }
    if (this.item.position_ms > 0) {
      return `${ago}看过一段`;
    }
    return `${ago}打开过`;
  }

  private comingSoon(feature: string): void {
    try {
      this.getUIContext().getPromptAction().showToast({ message: `「${feature}」建设中` });
    } catch (e) {
    }
  }

  @Builder
  FallbackArtwork() {
    if (this.isEpisode()) {
      LibraryArtwork({ url: '', frameAspect: 16 / 9, fallbackText: this.code() })
    } else {
      LibraryArtwork({
        url: this.posterFallbackUrl() ?? '',
        imageAspect: this.item.poster_aspect,
        frameAspect: 16 / 9,
        fallbackText: (this.item.poster_url ?? null) === null ? this.item.title : null
      })
    }
  }

  build() {
    Column() {
      Stack({ alignContent: Alignment.Bottom }) {
        if (this.artUrl() !== null && !this.artFailed) {
          RemoteImage({
            url: this.artUrl() ?? '',
            onResult: (ok: boolean): void => {
              // 失败兜底要等渲染周期外再切，避免构建中改状态
              if (!ok) {
                setTimeout((): void => {
                  this.artFailed = true;
                }, 0);
              }
            }
          })
            .width('100%')
            .height('100%')
        } else {
          this.FallbackArtwork()
        }
        // 底部渐变，衬托时钟与进度条
        Column()
          .width('100%')
          .height(56)
          .linearGradient({ angle: 180, colors: [['rgba(0,0,0,0)', 0], ['rgba(0,0,0,0.75)', 1]] })
        // 左下角：时钟 + 续播进度
        Column({ space: 4 }) {
          if (this.clockText() !== null) {
            Text(this.clockText() ?? '')
              .fontSize(11)
              .fontWeight(600)
              .fontColor('rgba(255, 255, 255, 0.85)')
          }
          if ((this.item.progress_percent ?? null) !== null) {
            Stack({ alignContent: Alignment.Start }) {
              Column()
                .width('100%')
                .height(3)
                .borderRadius(1.5)
                .backgroundColor('rgba(255, 255, 255, 0.25)')
              Column()
                .width(`${this.item.progress_percent}%`)
                .height(3)
                .borderRadius(1.5)
                .backgroundColor(Theme.accent2)
            }
            .width('100%')
          } else if (this.item.position_ms > 0) {
            Column()
              .width('100%')
              .height(3)
              .borderRadius(1.5)
              .backgroundColor('rgba(159, 176, 201, 0.6)')
          }
        }
        .width('100%')
        .alignItems(HorizontalAlign.Start)
        .padding(8)
        // 右上角：还有 N 集
        Row() {
          if (this.isEpisode() && this.item.unwatched_ahead_count > 0) {
            Text(`还有 ${this.item.unwatched_ahead_count} 集`)
              .fontSize(11)
              .fontWeight(600)
              .fontColor('#D1FAE5')
              .padding({ left: 8, right: 8, top: 3, bottom: 3 })
              .backgroundColor('rgba(5, 46, 34, 0.76)')
              .borderRadius(11)
              .border({ width: 1, color: 'rgba(166, 242, 209, 0.25)' })
          }
        }
        .width('100%')
        .height('100%')
        .justifyContent(FlexAlign.End)
        .alignItems(VerticalAlign.Top)
        .padding(8)
        // 中央常驻播放键
        Row() {
          Column() {
            SymbolGlyph($r('sys.symbol.play_fill'))
              .fontSize(17)
              .fontColor(['#ffffff'])
          }
          .width(42)
          .height(42)
          .justifyContent(FlexAlign.Center)
          .alignItems(HorizontalAlign.Center)
          .borderRadius(21)
          .border({ width: 1.5, color: 'rgba(255, 255, 255, 0.75)' })
          .shadow({ radius: 5, color: 'rgba(0, 0, 0, 0.45)', offsetY: 2 })
          .onClick(() => {
            // 「接下来继续」点开直接看：带上季集与续播位置
            this.onPlay(this.item);
          })
        }
        .width('100%')
        .height('100%')
        .justifyContent(FlexAlign.Center)
        .alignItems(VerticalAlign.Center)
      }
      .width('100%')
      .aspectRatio(16 / 9)
      .borderRadius(Theme.cardRadius)
      .clip(true)
      .border({ width: 1, color: 'rgba(255, 255, 255, 0.08)' })
      .shadow({ radius: 14, color: 'rgba(0, 0, 0, 0.38)', offsetY: 10 })
      .onClick(() => {
        this.onOpen(this.item);
      })

      Column({ space: 2 }) {
        Text(this.item.title)
          .fontSize(15)
          .fontWeight(600)
          .fontColor(Theme.text)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
        if (this.context().length > 0) {
          Text(this.context())
            .fontSize(13)
            .fontColor(Theme.textMuted)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
        }
        Text(this.stateLabel())
          .fontSize(12)
          .fontColor(Theme.textFaint)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)
      .padding({ top: 8 })
    }
    .width(200)
    .alignItems(HorizontalAlign.Start)
    .onClick(() => {
      this.onOpen(this.item);
    })
  }
}

/**
 * 媒体库首页（对应 iOS 端 LibraryHomeView，Web library-view.tsx）：
 * 标题统计 + 按偏好合并出的行清单——接下来继续 / 我的收藏 / 我的媒体库（库卡片 +
 * 扫描进度环）/ 每库一行 / 合集行。只负责「看」，排序与行的增删改收进自定义页。
 *
 * 刷新策略同 Web：扫描/整理中 3 秒一轮（结束后再保持 12 秒快轮询），元数据刷新 5 秒，
 * 有文件等待入账 10 秒，空闲 30 秒。瞬时失败不清已有数据，只挂提示条；
 * 一次都没成功过才整页报错。
 */
@Component
export struct LibraryHomeView {
  /** 页签内导航栈（LibraryNavHost 注入）：库卡片 → 单库页，全部合集等 */
  navStack: NavPathStack = new NavPathStack();
  /** 菜单里点「自定义首页」时宿主把它加一；这里接住并弹层 */
  @Prop @Watch('onCustomizeSignal') customizeSignal: number = 0;
  /** 退回根页（宿主导航栏重新可见）时加一；接住后轻刷「接下来继续」——刚看完的那条立即上/下卡 */
  @Prop @Watch('onHomeShown') homeShownSignal: number = 0;
  private permissions: Permissions = Permissions.none();
  /** 整页数据在跟着账号走的共享对象里；这里只持 @State 副本，reload 后整体重赋值 */
  @State private libraries: LibraryView[] | null = null;
  @State private visibleLibraries: LibraryView[] = [];
  @State private collections: number[] = [];
  @State private upNext: UpNextItemView[] = [];
  @State private favoritesItems: PosterRowItem[] = [];
  @State private favoritesTotal: number = 0;
  @State private rowItems: Record<string, LibraryItemView[]> = {};
  /** 「按类型找」行各自的类型格子（Store 里跟着行条目同一道闸刷新，这里只是渲染副本） */
  @State private genresByKind: Record<string, LibraryKindGenreView[]> = {};
  @State private rows: HomeRow[] = [];
  @State private failed: boolean = false;
  /** 扫描/整理结束后的 12 秒快轮询窗口还没过（同 Web recentlyBusy） */
  @State private recentlyBusy: boolean = false;
  @State private refreshing: boolean = false;
  /** 「清空某个媒体库的观看记录」选择框 */
  @State private pickerLibraryId: number | null = null;
  @State private clearingBusy: boolean = false;
  /** 轮询定时器句柄；-1 = 没在轮询 */
  private pollTimer: number = -1;
  /** 首页 List 的滚动器（宿主 bindToScrollable 要用同一个实例驱动标题栏显隐） */
  scroller: Scroller = new Scroller();
  /** 首页行清单的懒加载数据源（LazyForEach 只建可视区附近的行） */
  private rowSource: HomeRowSource = new HomeRowSource();

  // —— 下拉二楼（35mm 胶片放映门 + Rich Haptics）——
  @State private floor: ReelsFloorState = new ReelsFloorState();
  @State private floorStills: string[] = [];
  private floorSeed: number = Math.floor(Math.random() * 2147483647);
  private floorEntering: boolean = false;
  private static readonly FLOOR_TIP: string = 'library.reels-floor';
  @State private floorTipLoaded: boolean = false;
  @State private floorTipVisible: boolean = false;
  private floorTipRecorded: boolean = false;
  private floorTipDismissed: boolean = false;

  aboutToAppear(): void {
    this.permissions = Permissions.fromSession(AppModel.shared.session);
    LibraryHomePrefsHolder.register((updatedRows: HomeRowPref[]): void => {
      LibraryHomePrefs.shared.rows = updatedRows;
      this.syncFromStore();
      this.reload();
    });
    this.loadFloorTip();
    this.reload();
  }

  aboutToDisappear(): void {
    this.stopPolling();
  }

  // MARK: 加载与轮询

  private async reload(): Promise<void> {
    this.stopPolling();
    const api = AppModel.shared.api;
    if (api === null) {
      return;
    }
    const client = AppModel.shared.client;
    const session = AppModel.shared.session;
    const key: string = LibraryHomePrefs.ownerKey(client !== null ? client.origin : '',
      session === null ? null : session.username);
    // 缓存先上屏（restore 是同步的），网络完成后再刷一遍（stale-while-revalidate）
    const settled: Promise<void> = LibraryHomeStore.shared.reload(api, key);
    this.syncFromStore();
    await settled;
    this.syncFromStore();
    this.scheduleNextPoll();
  }

  /** 把共享 Store 的数据抄进 @State 副本（整页重赋值触发刷新） */
  private syncFromStore(): void {
    const store = LibraryHomeStore.shared;
    const origin: string = AppModel.origin();
    this.libraries = store.libraries;
    this.visibleLibraries = (store.libraries ?? [])
      .filter((library: LibraryView): boolean => library.viewer_access);
    this.collections = store.collections.map((collection): number => collection.id);
    this.upNext = store.upNext ?? [];
    this.favoritesItems = store.favorites !== null
      ? store.favorites.items.map((item: FavoriteItemView): PosterRowItem => PosterRowItem.fromFavorite(item, origin))
      : [];
    this.favoritesTotal = store.favorites !== null ? store.favorites.total : 0;
    this.failed = store.failed;
    this.recentlyBusy = store.busyUntil > Date.now();
    const prefsRows: HomeRowPref[] | null = LibraryHomePrefs.shared.rows;
    this.rows = HomeRows.build(prefsRows ?? [], store.libraries ?? [], store.collections)
      .filter((row: HomeRow): boolean => !row.hidden);
    const record: Record<string, LibraryItemView[]> = {};
    store.itemsByKey.forEach((items: LibraryItemView[], key: string) => {
      record[key] = items;
    });
    this.rowItems = record;
    this.genresByKind = store.genresByKind;
    this.rowSource.setRows(this.rows);
    this.floorStills = this.computeFloorStills();
    this.maybeShowFloorTip();
    // 首屏海报先灌磁盘缓存：滚到时只剩内存命中 + 解码，零网络等待
    this.prefetchUpcomingRows(0);
  }

  private computeFloorStills(): string[] {
    const paths: string[] = [];
    for (const item of this.upNext) {
      if (item.backdrop_url !== null && item.backdrop_url !== undefined && item.backdrop_url.length > 0) {
        paths.push(item.backdrop_url);
      }
    }
    for (const key of Object.keys(this.rowItems)) {
      for (const item of this.rowItems[key]) {
        if (item.backdrop_url !== null && item.backdrop_url !== undefined && item.backdrop_url.length > 0) {
          paths.push(item.backdrop_url);
        }
      }
    }
    const seen: Set<string> = new Set<string>();
    const distinct: string[] = [];
    for (const path of paths) {
      if (!seen.has(path)) {
        seen.add(path);
        distinct.push(path);
      }
    }
    const seed: number = this.floorSeed;
    distinct.sort((a: string, b: string): number => {
      return ((LibraryHomeView.hashString(a) + seed) % 1000003) - ((LibraryHomeView.hashString(b) + seed) % 1000003);
    });
    const origin: string = AppModel.origin();
    const out: string[] = [];
    for (const path of distinct.slice(0, 8)) {
      const url: string | null = ImageUrls.resolve(origin, path, ImageVariant.reelStill);
      if (url !== null) {
        out.push(url);
      }
    }
    return out;
  }

  private static hashString(value: string): number {
    let hash: number = 2166136261;
    for (let i: number = 0; i < value.length; i++) {
      hash = hash ^ value.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    return hash >>> 0;
  }

  /**
   * 预取「即将进入视区的行」的前若干张海报进磁盘缓存：
   * onScrollIndex 的 last 是最后可见行，把 last+1..last+3 的行首批 URL 丢给预取门面；
   * 管线内部对在途/已缓存的 URL 幂等跳过，重复触发无副作用。
   */
  private prefetchUpcomingRows(lastIndex: number): void {
    const rowTotal: number = this.rowSource.totalCount();
    const urls: (string | null)[] = [];
    for (let index = Math.max(0, lastIndex - 1); index <= lastIndex + 3 && index < rowTotal; index++) {
      const items: PosterRowItem[] = this.rowPosterItems(this.rowSource.getData(index));
      const take: number = Math.min(10, items.length);
      for (let slot = 0; slot < take; slot++) {
        urls.push(items[slot].url);
      }
    }
    if (urls.length > 0) {
      RemoteImagePrefetch.posterUrls(urls);
    }
  }

  // MARK: 「按类型找」行

  /** 这一行要显示的类型格（服务端按部数排好；TMDB id 解析不出的不显示，同 iOS Int(genre.value)） */
  private genreTiles(kind: string): LibraryKindGenreView[] {
    const list: LibraryKindGenreView[] = this.genresByKind[kind] ?? [];
    return list.filter((genre: LibraryKindGenreView): boolean => {
      return Number.isFinite(Number.parseInt(genre.value, 10));
    });
  }

  private genreId(genre: LibraryKindGenreView): number {
    const parsed: number = Number.parseInt(genre.value, 10);
    return Number.isFinite(parsed) ? parsed : 0;
  }

  /** 「N 部电影 / N 部剧集」（iOS GenreCardFace 的计数文案） */
  private genreCountLabel(kind: string, count: number): string {
    return kind === 'tv' ? `${count} 部剧集` : `${count} 部电影`;
  }

  private genreCoverUrl(genre: LibraryKindGenreView): string {
    return ImageUrls.resolve(AppModel.origin(), genre.cover_url ?? null,
      ImageVariant.landscapeCard) ?? '';
  }

  private stopPolling(): void {
    if (this.pollTimer >= 0) {
      clearTimeout(this.pollTimer);
      this.pollTimer = -1;
    }
  }

  private scheduleNextPoll(): void {
    this.stopPolling();
    this.pollTimer = setTimeout((): void => {
      this.pollTimer = -1;
      this.reload();
    }, this.pollInterval() * 1000);
  }

  /** 轮询间隔：忙 3s / 刷元数据 5s / 有待入账 10s / 空闲 30s（同 Web） */
  private pollInterval(): number {
    const libs: LibraryView[] = this.libraries ?? [];
    for (const lib of libs) {
      if (lib.scanning || lib.organizing) {
        return 3;
      }
    }
    if (this.recentlyBusy) {
      return 3;
    }
    for (const lib of libs) {
      if (lib.metadata_refresh !== null && lib.metadata_refresh !== undefined && lib.metadata_refresh.refreshing) {
        return 5;
      }
    }
    for (const lib of libs) {
      if (!lib.scanning && !lib.organizing && (lib.last_scan?.deferred ?? 0) > 0) {
        return 10;
      }
    }
    return 30;
  }

  // MARK: 小工具

  private toast(message: string): void {
    try {
      this.getUIContext().getPromptAction().showToast({ message: message, duration: 2500 });
    } catch (e) {
    }
  }

  /** 弹层槽位：空串=关，libraryPicker=选媒体库，customize=自定义首页 */
  @State private sheetKind: string = '';
  @State private showSheet: boolean = false;

  onCustomizeSignal(): void {
    if (this.customizeSignal > 0) {
      this.sheetKind = 'customize';
      this.showSheet = true;
    }
  }

  /** 退回根页：只重取「接下来继续」，整页数据仍交给轮询的 reload */
  onHomeShown(): void {
    if (this.homeShownSignal > 0) {
      this.refreshUpNext();
    }
  }

  /** 轻刷「接下来继续」：播放器退回首页后，看完的那条进度立即更新（HeroBanner 卡片），不用等 30 秒轮询 */
  private refreshUpNext(): void {
    const api: MovieClawApi | null = AppModel.shared.api;
    if (api === null) {
      return;
    }
    api.playbackUpNext(LibraryHomeStore.rowCount)
      .then((view: UpNextView): void => {
        LibraryHomeStore.shared.upNext = view.items;
        this.upNext = view.items;
        this.rowSource.setRows(this.rows);
      })
      .catch((): void => {
      });
  }

  /** 唯一的弹层内容：按 sheetKind 切换 */
  @Builder
  SheetContent() {
    if (this.sheetKind === 'customize') {
      LibraryCustomizeSheet({
        onClose: (): void => {
          this.showSheet = false;
          this.syncFromStore();
        }
      })
    } else {
      this.LibraryPickerSheet()
    }
  }

  /** 新建媒体库（对应 iOS 的 `ManageCreateLibraryForm` 向导） */
  private openCreateLibrary(): void {
    this.navStack.pushPathByName('libraryCreate', null);
  }

  /** 尚未建成的子页面统一以「建设中」承接 */
  private comingSoon(feature: string): void {
    this.toast(`「${feature}」建设中，将在后续版本开放`);
  }

  private canManageLibraries(): boolean {
    return this.permissions.canManageLibraries;
  }

  /** 某类型的条目总数（底部统计按钮的计数） */
  private kindCount(kind: string): number {
    let total: number = 0;
    for (const library of this.visibleLibraries) {
      if (library.kind === kind) {
        total += library.stats.item_count;
      }
    }
    return total;
  }

  /** 统计按钮的数值：类型条目数 / 库数 / 存储占用 */
  private statValue(stat: string): string {
    if (stat === 'libraries') {
      return `${this.visibleLibraries.length}`;
    }
    if (stat === 'storage') {
      let bytes: number = 0;
      for (const library of this.visibleLibraries) {
        bytes += library.stats.total_size_bytes;
      }
      return libraryBytes(bytes);
    }
    return `${this.kindCount(stat)}`;
  }

  /** 库行 / 合集行各自的条目（已换成海报格要的形态） */
  private rowPosterItems(row: HomeRow): PosterRowItem[] {
    const items: LibraryItemView[] = this.rowItems[LibraryHomeStore.fetchKey(row)] ?? [];
    const origin: string = AppModel.origin();
    let fallback: number = 0;
    if (row.kind instanceof LibraryRowKind) {
      fallback = row.kind.library.id;
    } else if (row.kind instanceof CollectionRowKind) {
      fallback = row.kind.collection.library_id ?? 0;
    }
    return items.map((item: LibraryItemView): PosterRowItem => PosterRowItem.fromItem(item, fallback, origin));
  }

  /**
   * 行内容签名，拼进外层 LazyForEach 的键值：键值只写 row.id 时，同键行组件被框架按 key
   * 复用、itemGenerator 不重跑，行内容停在首次构建（冷启动先上屏缓存的空行，网络数据到了
   * 也不刷新——「最近添加」行只剩标题就是这么来的）。内容一变键跟着变、该行重建拿新数据；
   * 没变的行键值不变，已建组件与横向滚动位置原样保留。
   */
  private rowContentSignature(row: HomeRow): string {
    if (row.kind instanceof UpNextKind) {
      return this.upNext.map((item: UpNextItemView): string =>
        this.upNextItemSignature(item)).join('\u0002');
    }
    if (row.kind instanceof FavoritesKind) {
      return `${this.favoritesTotal}#${this.favoritesItems.map((item: PosterRowItem): string =>
        item.renderKey()).join('\u0002')}`;
    }
    if (row.kind instanceof LibrariesKind) {
      return `${this.collections.length}#${this.visibleLibraries.map((library: LibraryView): string =>
        this.libraryCardSignature(library)).join('\u0002')}`;
    }
    if (row.kind instanceof GenresKind) {
      return this.genreTiles((row.kind as GenresKind).kind).map((genre: LibraryKindGenreView): string =>
        `${genre.value}|${genre.label}|${genre.count}|${this.genreCoverUrl(genre)}`).join('\u0002');
    }
    return this.rowPosterItems(row).map((item: PosterRowItem): string =>
      item.renderKey()).join('\u0002');
  }

  /** 「接下来继续」单条卡片内容签名，覆盖 HeroBanner 实际渲染的全部字段与进度。 */
  private upNextItemSignature(item: UpNextItemView): string {
    const rawArt: string | null | undefined = item.kind === 'tv'
      ? (item.episode_still_original_url ?? item.episode_still_url ?? item.backdrop_url)
      : item.backdrop_url;
    const art: string = ImageUrls.resolve(AppModel.origin(), rawArt, ImageVariant.reelStill) ?? '';
    const genres: string[] = item.genres ?? [];
    return `${item.media_item_id}|${item.library_id}|${item.kind}|${item.season_number}|${item.episode_number}` +
      `|${item.position_ms}|${item.progress_percent ?? -1}|${item.unwatched_ahead_count}` +
      `|${item.title}|${item.year ?? ''}|${item.overview ?? ''}|${genres.slice(0, 3).join('\u0001')}|${art}`;
  }

  /** 「我的媒体库」单张库卡片内容签名，覆盖名称/图标/封面开关/扫描整理刷新进度与待入库提示。 */
  private libraryCardSignature(library: LibraryView): string {
    const busy: boolean = this.libraryBusy(library);
    const refreshing: boolean = library.metadata_refresh !== null
      && library.metadata_refresh !== undefined
      && library.metadata_refresh.refreshing;
    const processed: number | null = this.busyProcessed(library);
    const total: number | null = this.busyTotal(library);
    const label: string = busy ? this.busyLabel(library) : '';
    const active: string = this.refreshingActiveLine(library) ?? '';
    return `${library.id}|${library.kind}|${library.name}|${library.is_default ? 1 : 0}` +
      `|${library.custom_cover ? 1 : 0}|${this.libraryHasPosters(library) ? 1 : 0}` +
      `|${library.scanning ? 1 : 0}|${library.organizing ? 1 : 0}|${refreshing ? 1 : 0}` +
      `|${processed ?? ''}|${total ?? ''}|${label}|${active}|${this.libraryImporting(library)}`;
  }

  /** 库卡片封面与默认「最近添加」行共用一份条目：有素材才请求服务端拼贴 */
  private libraryHasPosters(library: LibraryView): boolean {
    const items: LibraryItemView[] = this.rowItems[LibraryHomeStore.coverKey(library.id)] ?? [];
    return items.length > 0;
  }

  private libraryBusy(library: LibraryView): boolean {
    return library.scanning || library.organizing
      || (library.metadata_refresh !== null && library.metadata_refresh !== undefined
        && library.metadata_refresh.refreshing);
  }

  private busyProcessed(library: LibraryView): number | null {
    if (library.scanning && library.scan_progress !== null && library.scan_progress !== undefined) {
      return library.scan_progress.processed;
    }
    if (library.organizing && library.organize_progress !== null && library.organize_progress !== undefined) {
      return library.organize_progress.processed;
    }
    if (library.metadata_refresh !== null && library.metadata_refresh !== undefined
      && library.metadata_refresh.refreshing) {
      return library.metadata_refresh.processed;
    }
    return null;
  }

  private busyTotal(library: LibraryView): number | null {
    if (library.scanning && library.scan_progress !== null && library.scan_progress !== undefined) {
      return library.scan_progress.total;
    }
    if (library.organizing && library.organize_progress !== null && library.organize_progress !== undefined) {
      return library.organize_progress.total;
    }
    if (library.metadata_refresh !== null && library.metadata_refresh !== undefined
      && library.metadata_refresh.refreshing) {
      return library.metadata_refresh.total;
    }
    return null;
  }

  private busyLabel(library: LibraryView): string {
    if (library.scanning) {
      return ScanPhase.label(library.scan_progress?.phase ?? null);
    }
    if (library.organizing) {
      return '整理中';
    }
    return '刷新元数据';
  }

  /** 元数据刷新进行中时，正在处理的那一条（「标题 · 阶段」） */
  private refreshingActiveLine(library: LibraryView): string | null {
    const refresh = library.metadata_refresh;
    if (refresh === null || refresh === undefined || !refresh.refreshing || refresh.active.length === 0) {
      return null;
    }
    return `${refresh.active[0].title} · ${refresh.active[0].phase}`;
  }

  /** 扫描结束后有待入账文件时挂「N 个新文件入库中」 */
  private libraryImporting(library: LibraryView): number {
    if (this.libraryBusy(library)) {
      return 0;
    }
    return library.last_scan?.deferred ?? 0;
  }

  // MARK: 清空观看记录

  private confirmClearHistory(which: number): void {
    const now = new Date();
    let label: string = '';
    let description: string = '';
    let sinceIso: string | null = null;
    if (which === 0) {
      label = '今天的观看记录';
      sinceIso = new Date(now.getFullYear(), now.getMonth(), now.getDate()).toISOString();
      description = '今天播放过的作品，续播进度、已看标记和播放次数都会清除，无法恢复。只影响你自己的记录。';
    } else if (which === 1) {
      label = '最近一周的观看记录';
      sinceIso = new Date(now.getTime() - 7 * 86400 * 1000).toISOString();
      description = '最近 7 天播放过的作品，续播进度、已看标记和播放次数都会清除，无法恢复。只影响你自己的记录。';
    } else {
      label = '全部观看记录';
      description = '所有作品的续播进度、已看标记和播放次数都会清除，无法恢复。只影响你自己的记录；应用更新前的自动备份仍包含历史记录。';
    }
    this.getUIContext().getPromptAction().showDialog({
      title: `清空${label}？`,
      message: description,
      buttons: [
        { text: '取消', color: Theme.accent2 },
        { text: '清空', color: Theme.danger }
      ]
    }).then((result: Object): void => {
      const idx: number = (result as Record<string, number>)['index'] ?? 0;
      if (idx === 1) {
        this.performClearHistory(label, sinceIso);
      }
    }).catch((): void => {
    });
  }

  private async performClearHistory(label: string, sinceIso: string | null): Promise<void> {
    const client: ApiClient | null = AppModel.shared.client;
    if (client === null) {
      return;
    }
    const pairs: QueryPair[] = [{ key: 'scope', value: 'all' }];
    if (sinceIso !== null) {
      pairs.push({ key: 'since', value: sinceIso });
    }
    try {
      const result = await client.delWithMessage<PlaybackHistoryClearView>(
        '/playback/history' + ApiQuery.build(pairs), null);
      if (sinceIso !== null) {
        this.toast(result.data.deleted_states > 0 ? `已清空${label}` : `${label}里没有可清除的记录`);
      } else {
        this.toast(result.message.length > 0 ? result.message : '已清空全部观看记录');
      }
      await this.reload();
    } catch (error) {
      const err = error as Error;
      this.toast(err instanceof ApiError ? err.message : '清空观看记录失败，请稍后重试');
    }
  }

  private openLibraryPicker(): void {
    this.pickerLibraryId = this.visibleLibraries.length > 0 ? this.visibleLibraries[0].id : null;
    this.clearingBusy = false;
    this.sheetKind = 'libraryPicker';
                this.showSheet = true;
  }

  private pickerButtonTitle(): string {
    if (this.clearingBusy) {
      return '清空中…';
    }
    for (const library of this.visibleLibraries) {
      if (library.id === this.pickerLibraryId) {
        return `清空「${library.name}」`;
      }
    }
    return '清空';
  }

  private async submitLibraryClear(): Promise<void> {
    const client: ApiClient | null = AppModel.shared.client;
    const libraryId: number | null = this.pickerLibraryId;
    if (client === null || libraryId === null || this.clearingBusy) {
      return;
    }
    this.clearingBusy = true;
    const pairs: QueryPair[] = [
      { key: 'scope', value: 'library' },
      { key: 'library_id', value: libraryId }
    ];
    try {
      const result = await client.delWithMessage<PlaybackHistoryClearView>(
        '/playback/history' + ApiQuery.build(pairs), null);
      this.toast(result.message.length > 0 ? result.message : '已清空该库的观看记录');
      this.showSheet = false;
      await this.reload();
    } catch (error) {
      const err = error as Error;
      this.toast(err instanceof ApiError ? err.message : '清空观看记录失败，请稍后重试');
    } finally {
      this.clearingBusy = false;
    }
  }

  // MARK: 下拉二楼与片段入口

  private async loadFloorTip(): Promise<void> {
    await TipsStore.shared.ensureLoaded();
    if (AppModel.shared.api === null) {
      return;
    }
    this.floorTipLoaded = true;
    this.maybeShowFloorTip();
  }

  private maybeShowFloorTip(): void {
    if (!this.floorTipLoaded || this.floorTipVisible || this.floorTipDismissed) {
      return;
    }
    if (this.visibleLibraries.length === 0) {
      return;
    }
    if (this.screenReaderOpen()) {
      return;
    }
    if (!TipsStore.shared.eligible(LibraryHomeView.FLOOR_TIP)) {
      return;
    }
    this.floorTipVisible = true;
    if (!this.floorTipRecorded) {
      this.floorTipRecorded = true;
      TipsStore.shared.recordDisplay(LibraryHomeView.FLOOR_TIP);
    }
  }

  private screenReaderOpen(): boolean {
    try {
      return accessibility.isScreenReaderOpenSync();
    } catch (_error) {
      return false;
    }
  }

  private closeFloorTip(): void {
    this.floorTipDismissed = true;
    this.floorTipVisible = false;
    TipsStore.shared.invalidate(LibraryHomeView.FLOOR_TIP, 'closed');
  }

  private onFloorStateChange(status: RefreshStatus): void {
    if (status === RefreshStatus.Drag) {
      this.floor.begin();
      return;
    }
    if (status === RefreshStatus.Refresh) {
      if (this.floor.release()) {
        this.enterReelsByFloor();
      } else {
        this.floor.reset();
      }
      return;
    }
    if (status === RefreshStatus.Inactive || status === RefreshStatus.Done) {
      this.floor.release();
      this.floor.reset();
    }
  }

  private onFloorOffset(offset: number): void {
    if (!this.floor.dragging) {
      return;
    }
    this.floor.drag(offset);
  }

  private enterReelsByFloor(): void {
    if (this.floorEntering) {
      return;
    }
    this.floorEntering = true;
    this.floorTipDismissed = true;
    this.floorTipVisible = false;
    TipsStore.shared.invalidate(LibraryHomeView.FLOOR_TIP, 'action_performed');
    this.floor.reset();
    this.refreshing = false;
    setTimeout((): void => {
      try {
        this.scroller.scrollToIndex(0);
      } catch (_error) {
      }
      this.openReels();
      this.refreshing = false;
      this.floorEntering = false;
    }, 0);
  }

  /** 片段直接播原片，蜂窝/计费网络先确认一次（一期鸿蒙只识别蜂窝） */
  private openReels(): void {
    this.checkCellular().then((cellular: boolean): void => {
      if (cellular) {
        this.getUIContext().getPromptAction().showDialog({
          title: '正在使用移动网络',
          message: '片段直接播放原片，可能很耗流量：4K 影片看完一段约 300MB。确定进入吗？',
          buttons: [
            { text: '取消', color: Theme.accent2 },
            { text: '进入', color: Theme.accentStrong }
          ]
        }).then((result: Object): void => {
          const idx: number = (result as Record<string, number>)['index'] ?? 0;
          if (idx === 1) {
            this.enterReels();
          }
        }).catch((): void => {
        });
      } else {
        this.enterReels();
      }
    });
  }

  /** 真正进片段页：`ReelsParams` 的 libraryId 传 0 = 全库混排（这里是多库首页，没有单个库） */
  private enterReels(): void {
    this.navStack.pushPathByName('reels', new ReelsParams(0));
  }

  private async checkCellular(): Promise<boolean> {
    try {
      const netHandle: connection.NetHandle = await connection.getDefaultNet();
      const capabilities: connection.NetCapabilities = await connection.getNetCapabilities(netHandle);
      return capabilities.bearerTypes.includes(connection.NetBearType.BEARER_CELLULAR);
    } catch (error) {
      // 拿不到网络能力时不拦人
      return false;
    }
  }

  // MARK: 布局

  @Builder
  EmptyFloorIndicator() {
    Column()
      .width('100%')
      .height(0)
  }

  build() {
    Stack({ alignContent: Alignment.TopStart }) {
      Column() {
        Refresh({
          refreshing: $$this.refreshing,
          builder: this.EmptyFloorIndicator()
        }) {
          List({ scroller: this.scroller }) {
            ListItem() {
              Column()
                .width('100%')
                .height(AppNavBar.contentTop - 24)
            }
            if (this.floorTipVisible) {
              ListItem() {
                ReelsFloorTipCard({
                  onClose: (): void => {
                    this.closeFloorTip();
                  }
                })
                  .padding({ left: Theme.pagePadding, right: Theme.pagePadding, top: 28 })
              }
            }
            this.Content()
            ListItem() {
              this.StatsFooter()
            }
            ListItem() {
              AppFooter()
            }
          }
          .scrollBar(BarState.Off)
          .width('100%')
          .height('100%')
          .edgeEffect(EdgeEffect.None, { alwaysEnabled: true })
          .onDidScroll((xOffset: number, yOffset: number) => {
            TabBarCollapse.shared().onScroll(this.scroller.currentOffset().yOffset, this.scroller.isAtEnd());
          })
          .onScrollIndex((_first: number, last: number) => {
            this.prefetchUpcomingRows(last);
          })
          .cachedCount(4)
          .id('app-library-list')
          .contentEndOffset(Theme.tabBarInset)
        }
        .onOffsetChange((offset: number): void => {
          this.onFloorOffset(offset);
        })
        .onStateChange((status: RefreshStatus): void => {
          this.onFloorStateChange(status);
        })
        .refreshOffset(REELS_FLOOR_REFRESH_AT)
        .pullDownRatio(1)
        .maxPullDownDistance(320)
        .onRefreshing(() => {
          if (this.floorEntering) {
            this.refreshing = false;
            return;
          }
          if (this.floor.armed) {
            this.enterReelsByFloor();
            return;
          }
          this.floor.reset();
          this.reload().then((): void => {
            this.refreshing = false;
          });
        })
        .layoutWeight(1)
        .width('100%')
      }
      .width('100%')
      .height('100%')

      // 暗层做 Stack 普通子节点而不是挂 .overlay()：overlay 的包装层是 Default，
      // 会整层挡住 List 里兄弟条目（卡片）的点击；ReelsFloorDim 根节点自带 None，不挡兄弟
      ReelsFloorDim({ floor: this.floor })

      ReelsFloorGap({
        floor: this.floor,
        stills: this.floorStills,
        topInset: AppNavBar.contentTop
      })
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.bg)
    .bindSheet($$this.showSheet, this.SheetContent(), {
      height: SheetSize.MEDIUM,
      dragBar: true,
      showClose: false,
      systemMaterial: SpatialMaterial.sheet(),
      backgroundColor: Theme.bg
    })
  }


  /** 底部统计区：电影 / 剧集 / 其他视频点按直达跨库墙，媒体库与存储占用只做展示 */
  @Builder
  StatsFooter() {
    if (this.libraries === null) {
      Text(this.failed ? '暂时无法获取媒体库统计，正在自动重试' : '正在汇总媒体库统计…')
        .fontSize(13)
        .fontColor(Theme.textMuted)
        .width('100%')
        .textAlign(TextAlign.Center)
        .padding({ left: Theme.pagePadding, right: Theme.pagePadding, top: 16 })
    } else if (this.visibleLibraries.length === 0) {
      Text('还没有媒体库，创建后会在这里显示库存统计')
        .fontSize(13)
        .fontColor(Theme.textMuted)
        .width('100%')
        .textAlign(TextAlign.Center)
        .padding({ left: Theme.pagePadding, right: Theme.pagePadding, top: 16 })
    } else {
      // 外屏宽度有限，放不下时换行（Flex 换行），不挤压按钮文字
      Flex({
        wrap: FlexWrap.Wrap,
        justifyContent: FlexAlign.Center
      }) {
        this.StatsButton('电影', 'movie')
        this.StatsButton('剧集', 'tv')
        if (this.kindCount('video') > 0) {
          this.StatsButton('其他视频', 'video')
        }
        this.StatsButton('媒体库', 'libraries')
        this.StatsButton('存储空间', 'storage')
      }
      .width('100%')
      .padding({ left: Theme.pagePadding, right: Theme.pagePadding, top: 20 })
    }
  }

  /** 统计按钮：数值在上（大）、名称在下（小）；类型三项点按进跨库墙，数值直读状态、轮询刷新会跟着更新 */
  @Builder
  StatsButton(label: string, stat: string) {
    Button() {
      Column({ space: 2 }) {
        Text(this.statValue(stat))
          .fontSize(18)
          .fontWeight(600)
          .fontColor(Theme.accentStrong)
          .maxLines(1)
        Text(label)
          .fontSize(10)
          .fontColor(Theme.textMuted)
          .maxLines(1)
      }
    }
    .attributeModifier(new GlassButtonModifier(GlassTone.Secondary))
    .padding({ left: 16, right: 16, top: 10, bottom: 8 })
    .borderRadius(18)
    .margin({ left: 5, right: 5, bottom: 10 })
    .onClick(() => {
      if (stat === 'movie' || stat === 'tv' || stat === 'video') {
        this.navStack.pushPathByName('libraryKindWall', new KindWallParams(stat, null, null));
      }
    })
  }

  @Builder
  Content() {
    if (this.libraries === null && !this.failed) {
      ListItem() {
        Row({ space: 10 }) {
          LoadingProgress()
            .width(20)
            .height(20)
            .color(Theme.textMuted)
          Text('正在加载媒体库…')
            .fontSize(15)
            .fontColor(Theme.textMuted)
        }
        .width('100%')
        .justifyContent(FlexAlign.Center)
        .padding({ top: 64 })
      }
    } else if (this.libraries === null && this.failed) {
      ListItem() {
        Column({ space: 12 }) {
          Text('媒体库加载失败')
            .fontSize(15)
            .fontColor(Theme.textMuted)
          Button() {
            Text('重试')
              .fontSize(15)
              .fontWeight(600)
              .fontColor(Theme.accentStrong)
          }
          .attributeModifier(new GlassButtonModifier(GlassTone.Secondary))
          .padding({ left: 20, right: 20, top: 10, bottom: 10 })
          .borderRadius(20)
          .onClick(() => {
            this.reload();
          })
        }
        .width('100%')
        .padding({ top: 64 })
      }
    } else {
      if (this.failed) {
        ListItem() {
          this.FailedBanner()
        }
      }
      if ((this.libraries ?? []).length === 0) {
        ListItem() {
          EmptyState({
            systemImage: $r('sys.symbol.film'),
            title: this.canManageLibraries() ? '为收藏准备一个家' : '还没有可浏览的媒体库',
            message: this.canManageLibraries()
              ? '创建电影库或剧集库，选好根目录后，订阅完成的内容会自动整理到这里。'
              : '当前账号暂时没有可浏览的媒体库，请联系管理员分配媒体库权限。',
            actionTitle: this.canManageLibraries() ? '创建第一个媒体库' : null,
            onAction: this.canManageLibraries()
              ? (): void => {
                this.openCreateLibrary();
              }
              : null
          })
            .padding({ top: 40 })
        }
      } else if (this.rows.length === 0) {
        ListItem() {
          this.AllHiddenBox()
        }
      } else {
        // 首页各分节行：LazyForEach 只建可视区附近的行（外层是 List，见 build）
        LazyForEach(this.rowSource, (row: HomeRow) => {
          ListItem() {
            this.RowView(row)
          }
        }, (row: HomeRow) => `${row.id}#${row.title()}#${this.rowContentSignature(row)}`)
      }
    }
  }

  /** 瞬时失败提示条：已有数据继续显示，自动重试 */
  @Builder
  FailedBanner() {
    Column() {
      Text('与后端通信失败，正在自动重试；下方显示的是最近一次成功加载的数据')
        .fontSize(13)
        .fontColor('#FCE68A')
        .padding({ left: 16, right: 16, top: 12, bottom: 12 })
        .width('100%')
        .backgroundColor('rgba(251, 191, 36, 0.1)')
        .borderRadius(12)
        .border({ width: 1, color: 'rgba(251, 191, 36, 0.25)' })
    }
    // 顶部留白跟着 spacer 的 -24 补齐：提示条别钻进标题栏底下
    .padding({ left: Theme.pagePadding, right: Theme.pagePadding, top: 24 })
    .width('100%')
  }

  /** 所有行都被隐藏了 */
  @Builder
  AllHiddenBox() {
    Column() {
      Column({ space: 6 }) {
        Text('首页空空如也')
          .fontSize(15)
          .fontWeight(600)
          .fontColor(Theme.text)
        Text('所有行都被隐藏了。到「自定义首页」挑几行回来，或恢复默认。')
          .fontSize(13)
          .fontColor(Theme.textMuted)
          .textAlign(TextAlign.Center)
        Button() {
          Text('自定义首页')
            .fontSize(15)
            .fontWeight(600)
            .fontColor(Theme.accentStrong)
        }
        .attributeModifier(new GlassButtonModifier(GlassTone.Secondary))
        .padding({ left: 20, right: 20, top: 10, bottom: 10 })
        .borderRadius(20)
        .margin({ top: 10 })
        .onClick(() => {
          this.sheetKind = 'customize';
          this.showSheet = true;
        })
      }
      .padding({ left: 24, right: 24, top: 32, bottom: 32 })
      .width('100%')
      .alignItems(HorizontalAlign.Center)
      .border({ width: 1, color: 'rgba(255, 255, 255, 0.15)', radius: 16, style: BorderStyle.Dashed })
    }
    .padding({ left: Theme.pagePadding, right: Theme.pagePadding, top: 64 })
    .width('100%')
  }

  /**
   * 「查看全部」的去处。
   *
   * 抽成方法而不是在 `@Builder` 里写闭包，是因为**闭包会丢掉 `instanceof` 的类型收窄**
   * （`@Builder` 里又不许写 `const` 存一份），写成方法就能把收窄后的类型当参数传进来。
   */
  private moreForLibrary(kind: LibraryRowKind): () => void {
    return (): void => {
      this.navStack.pushPathByName('libraryDetail', new LibraryRouteParams(kind.library.id, kind.sort === 'last_played' ? 'seen' : kind.unfinished ? 'unfinished' : kind.unwatched ? 'unwatched' : null, kind.sort, kind.reversed));
    };
  }

  private moreForCollection(kind: CollectionRowKind): () => void {
    return (): void => {
      this.navStack.pushPathByName('collectionDetail',
        new CollectionRouteParams(kind.collection.id, kind.collection.library_id ?? 0));
    };
  }

  /** 「全部电影 / 全部剧集」行的「查看全部」→ 跨库墙（不带类型筛选） */
  private moreForMediaKind(kind: MediaKindRowKind): () => void {
    return (): void => {
      this.navStack.pushPathByName('libraryKindWall', new KindWallParams(kind.kind, null, null));
    };
  }

  /** 按最新行配置打开「查看全部」，避免外层 LazyForEach 复用 PosterRowView 后持有旧行闭包。 */
  private openMoreForRow(rowId: string): void {
    for (let index = 0; index < this.rows.length; index++) {
      const row: HomeRow = this.rows[index];
      if (row.id !== rowId) {
        continue;
      }
      if (row.kind instanceof FavoritesKind) {
        this.navStack.pushPathByName('favorites', null);
      } else if (row.kind instanceof LibraryRowKind) {
        this.moreForLibrary(row.kind as LibraryRowKind)();
      } else if (row.kind instanceof CollectionRowKind) {
        this.moreForCollection(row.kind as CollectionRowKind)();
      } else if (row.kind instanceof MediaKindRowKind) {
        this.moreForMediaKind(row.kind as MediaKindRowKind)();
      }
      return;
    }
  }

  @Builder
  RowView(row: HomeRow) {
    if (row.kind instanceof UpNextKind) {
      this.UpNextRow(row)
    } else if (row.kind instanceof FavoritesKind) {
      this.FavoritesRow(row)
    } else if (row.kind instanceof LibrariesKind) {
      this.LibrariesRow(row)
    } else if (row.kind instanceof LibraryRowKind) {
      // @Builder 里不能写 const，直接内联
      this.PosterRow(row.id, row.title(), '查看全部', this.rowPosterItems(row))
    } else if (row.kind instanceof CollectionRowKind) {
      this.PosterRow(row.id, row.title(), '查看全部', this.rowPosterItems(row))
    } else if (row.kind instanceof MediaKindRowKind) {
      // 没条目不占一行（同 iOS：items 为空整行不出现）
      if (this.rowPosterItems(row).length > 0) {
        this.PosterRow(row.id, row.title(), '查看全部', this.rowPosterItems(row))
      }
    } else if (row.kind instanceof GenresKind) {
      this.GenresRow(row.kind as GenresKind)
    }
  }

  @Builder
  UpNextRow(row: HomeRow) {
    if (this.upNext.length > 0) {
      Column({ space: 12 }) {
        this.UpNextHeader(row.title())
        // 华为视频同款大图轮播：剧照 + 片名 + 简介 + 进度 + 播放/详情
        HeroBanner({
          items: this.upNext,
          origin: AppModel.origin(),
          onOpen: (picked: UpNextItemView): void => {
            this.navStack.pushPathByName('libraryItem',
              new ItemRouteParams(picked.library_id, picked.media_item_id));
          },
          onPlay: (picked: UpNextItemView): void => {
            this.navStack.pushPathByName('player', new PlayerParams(
              picked.media_item_id, 0, picked.season_number, picked.episode_number,
              picked.position_ms));
          }
        })
      }
      .padding({ top: 24 })
      .width('100%')
      .alignItems(HorizontalAlign.Start)
    }
  }

  /** 「接下来继续」标题 + 右侧 ⋯（清空观看记录菜单） */
  @Builder
  UpNextHeader(title: string) {
    Row() {
      Text(title)
        .fontSize(17)
        .fontWeight(600)
        .fontColor(Theme.text)
        .maxLines(1)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .layoutWeight(1)
      SymbolGlyph($r('sys.symbol.more'))
        .fontSize(17)
        .fontWeight(600)
        .fontColor([Theme.textMuted])
        .width(30)
        .height(30)
        .bindMenu(this.WatchHistoryMenu())
    }
    .width('100%')
    .padding({ left: Theme.pagePadding, right: Theme.pagePadding })
    .alignItems(VerticalAlign.Bottom)
  }

  /** ⋯：今天 / 最近一周 / 全部 / 某个媒体库（同 Web WatchHistoryMenu） */
  @Builder
  WatchHistoryMenu() {
    Menu() {
      MenuItemGroup() {
        MenuItem({ content: '清空今天的观看记录…' })
          .onClick(() => {
            this.confirmClearHistory(0);
          })
        MenuItem({ content: '清空最近一周的观看记录…' })
          .onClick(() => {
            this.confirmClearHistory(1);
          })
        MenuItem({ content: '清空全部观看记录…' })
          .onClick(() => {
            this.confirmClearHistory(2);
          })
      }
      MenuItemGroup() {
        MenuItem({ content: '清空某个媒体库的观看记录…' })
          .onClick(() => {
            this.openLibraryPicker();
          })
      }
    }
  }

  @Builder
  FavoritesRow(row: HomeRow) {
    if (this.favoritesItems.length > 0) {
      this.PosterRow(row.id, row.title(), `查看全部 ${this.favoritesTotal} 部`, this.favoritesItems)
    }
  }

  @Builder
  LibrariesRow(row: HomeRow) {
    if (this.visibleLibraries.length > 0) {
      Column({ space: 12 }) {
        LibrarySectionHeader({
          title: row.title(),
          trailingText: this.collections.length > 0 ? '全部合集 ›' : '',
          onTrailing: this.collections.length > 0
            ? (): void => {
              this.navStack.pushPathByName('allCollections', null);
            }
            : null
        })
        Scroll() {
          Row({ space: 14 }) {
            ForEach(this.visibleLibraries, (library: LibraryView) => {
              Column() {
                this.LibraryCard(library)
              }
              .width(230)
              .onClick(() => {
                this.navStack.pushPathByName('libraryDetail', new LibraryRouteParams(library.id));
              })
            }, (library: LibraryView) => `${library.id}`)
          }
          .padding({ left: Theme.pagePadding, right: Theme.pagePadding })
        }
        .scrollable(ScrollDirection.Horizontal)
        .scrollBar(BarState.Off)
        .width('100%')
      }
      .padding({ top: 24 })
      .width('100%')
      .alignItems(HorizontalAlign.Start)
    }
  }

  /** 「按类型找电影 / 剧集」：横排类型色块（对应 iOS case .genres；一格都没有时整段隐藏） */
  @Builder
  GenresRow(kind: GenresKind) {
    if (this.genreTiles(kind.kind).length > 0) {
      Column({ space: 12 }) {
        LibrarySectionHeader({ title: kind.kind === 'tv' ? '按类型找剧集' : '按类型找电影' })
        Scroll() {
          Row({ space: 14 }) {
            ForEach(this.genreTiles(kind.kind), (genre: LibraryKindGenreView) => {
              this.GenreTile(kind.kind, genre)
            }, (genre: LibraryKindGenreView) => `${kind.kind}:${genre.value}`)
          }
          .padding({ left: Theme.pagePadding, right: Theme.pagePadding })
        }
        .scrollable(ScrollDirection.Horizontal)
        .scrollBar(BarState.Off)
        .width('100%')
      }
      .padding({ top: 24 })
      .width('100%')
      .alignItems(HorizontalAlign.Start)
    }
  }

  /** 类型色块（对应 iOS GenreCardFace）：横版剧照铺满、左下压暗写类型名与部数；点进跨库墙 */
  @Builder
  GenreTile(kind: string, genre: LibraryKindGenreView) {
    Stack({ alignContent: Alignment.BottomStart }) {
      if (this.genreCoverUrl(genre).length > 0) {
        RemoteImage({ url: this.genreCoverUrl(genre) })
          .width('100%')
          .height('100%')
      } else {
        Stack({ alignContent: Alignment.TopEnd }) {
          Column()
            .width('100%')
            .height('100%')
            .linearGradient({ angle: 135, colors: [['rgba(72, 72, 82, 1)', 0], ['rgba(30, 30, 38, 1)', 1]] })
          SymbolGlyph($r('sys.symbol.film'))
            .fontSize(36)
            .fontColor(['rgba(255, 255, 255, 0.13)'])
            .margin(12)
        }
        .width('100%')
        .height('100%')
      }
      // 文字保护：左下压一层由深到浅的暗渐变（缓落、无可见边界），右上保持剧照原本的亮度
      Column()
        .width('100%')
        .height('100%')
        .linearGradient({
          angle: 270,
          colors: [['rgba(0, 0, 0, 0.55)', 0], ['rgba(0, 0, 0, 0.3)', 0.4], ['rgba(0, 0, 0, 0)', 0.72]]
        })
      Column({ space: 3 }) {
        Text(genre.label)
          .fontSize(20)
          .fontWeight(600)
          .fontColor('#FFFFFF')
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
        Text(this.genreCountLabel(kind, genre.count))
          .fontSize(11)
          .fontColor('rgba(255, 255, 255, 0.72)')
      }
      .alignItems(HorizontalAlign.Start)
      .padding({ left: 14, right: 14, bottom: 13 })
    }
    // 手机端 196pt 宽的横版卡（iOS cards.genreTile；高按 GenreCardFace 236:150 的比例）
    .width(196)
    .aspectRatio(236 / 150)
    .borderRadius(12)
    .clip(true)
    .border({ width: 1, color: 'rgba(255, 255, 255, 0.1)' })
    .onClick(() => {
      this.navStack.pushPathByName('libraryKindWall',
        new KindWallParams(kind, this.genreId(genre), genre.label));
    })
  }

  /** 库卡片：服务端拼贴封面 + 库名 +「默认」；扫描/整理/刷元数据时封面归进度环 */
  @Builder
  LibraryCard(library: LibraryView) {
    Column({ space: 10 }) {
      Stack() {
        Column()
          .width('100%')
          .height('100%')
          .linearGradient({ angle: 135, colors: [['#1C212E', 0], ['#0F121C', 1]] })
        SymbolGlyph(LibraryKindMeta.symbol(library.kind))
          .fontSize(40)
          .fontColor(['rgba(255, 255, 255, 0.13)'])
        if (this.libraryHasPosters(library) || library.custom_cover) {
          RemoteImage({
            url: ImageUrls.resolve(AppModel.origin(), `/libraries/${library.id}/cover`, null) ?? '',
            placeholderSymbol: LibraryKindMeta.symbol(library.kind)
          })
            .width('100%')
            .height('100%')
        }
        if (this.libraryBusy(library)) {
          Column({ space: 4 }) {
            LibraryProgressRing({
              processed: this.busyProcessed(library),
              total: this.busyTotal(library),
              ringSize: 62
            })
            Text(this.busyLabel(library))
              .fontSize(12)
              .fontWeight(600)
              .fontColor('rgba(255, 255, 255, 0.85)')
            if (this.refreshingActiveLine(library) !== null) {
              Text(this.refreshingActiveLine(library) ?? '')
                .fontSize(11)
                .fontColor('rgba(255, 255, 255, 0.6)')
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .padding({ left: 12, right: 12 })
            }
          }
          .width('100%')
          .height('100%')
          .justifyContent(FlexAlign.Center)
          .backgroundColor('rgba(0, 0, 0, 0.55)')
        } else if (this.libraryImporting(library) > 0) {
          Row() {
            Row({ space: 6 }) {
              Circle()
                .width(6)
                .height(6)
                .backgroundColor(Theme.info)
              Text(`${this.libraryImporting(library)} 个新文件入库中`)
                .fontSize(11)
                .fontWeight(600)
                .fontColor(Theme.info)
            }
            .padding({ left: 8, right: 8, top: 3, bottom: 3 })
            .backgroundColor('rgba(0, 0, 0, 0.55)')
            .borderRadius(11)
            .border({ width: 1, color: 'rgba(127, 176, 255, 0.35)' })
          }
          .width('100%')
          .height('100%')
          .alignItems(VerticalAlign.Bottom)
          .justifyContent(FlexAlign.Start)
          .padding(8)
        }
      }
      .width('100%')
      .aspectRatio(2.1)
      .borderRadius(Theme.cardRadius)
      .clip(true)
      .border({ width: 1, color: 'rgba(255, 255, 255, 0.1)' })
      Row({ space: 8 }) {
        Text(library.name)
          .fontSize(17)
          .fontWeight(600)
          .fontColor('#ffffff')
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1)
        if (library.is_default) {
          Text('默认')
            .fontSize(11)
            .fontWeight(600)
            .fontColor('rgba(255, 255, 255, 0.8)')
            .padding({ left: 8, right: 8, top: 2, bottom: 2 })
            .backgroundColor('rgba(255, 255, 255, 0.1)')
            .borderRadius(9)
            .border({ width: 1, color: 'rgba(255, 255, 255, 0.14)' })
        }
      }
      .padding({ left: 8, right: 8 })
      .width('100%')
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
  }

  /** 横滚海报行（收藏行 / 高分行 / 库行 / 合集行统一形态）：行内只建视区附近的格子（见 PosterRowView） */
  @Builder
  PosterRow(rowId: string, title: string, moreTitle: string, items: PosterRowItem[], hasMore: boolean = true) {
    PosterRowView({
      rowId: rowId,
      title: title,
      moreTitle: moreTitle,
      hasMore: hasMore,
      items: items,
      onMore: (id: string): void => {
        this.openMoreForRow(id);
      },
      onOpenItem: (item: PosterRowItem): void => {
        this.getUIContext().animateTo({ curve: curves.springMotion(0.42, 0.82) }, (): void => {
          this.navStack.pushPathByName('libraryItem', new ItemRouteParams(item.libraryId, item.id));
        });
      }
    })
  }

  /** 「清空某个媒体库的观看记录」选择框（同 Web ClearLibraryHistoryDialog） */
  @Builder
  LibraryPickerSheet() {
    Column() {
      Row() {
        Text('清空某个媒体库的观看记录')
          .fontSize(17)
          .fontWeight(600)
          .fontColor(Theme.text)
          .layoutWeight(1)
          .maxLines(1)
        Text('取消')
          .fontSize(15)
          .fontColor(Theme.textMuted)
          .onClick(() => {
            this.showSheet = false;
          })
      }
      .width('100%')
      .padding({ left: 20, right: 20, top: 16, bottom: 8 })

      Column() {
        if (this.visibleLibraries.length === 0) {
          Text('没有可浏览的媒体库')
            .fontSize(15)
            .fontColor(Theme.textMuted)
            .padding({ left: 20, right: 20, top: 10, bottom: 10 })
        }
        ForEach(this.visibleLibraries, (library: LibraryView) => {
          Row({ space: 10 }) {
            Text(library.name)
              .fontSize(15)
              .fontColor(Theme.text)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .layoutWeight(1)
            if (this.pickerLibraryId === library.id) {
              SymbolGlyph($r('sys.symbol.checkmark'))
                .fontSize(16)
                .fontColor([Theme.accentStrong])
            }
          }
          .width('100%')
          .padding({ left: 20, right: 20, top: 12, bottom: 12 })
          .onClick(() => {
            this.pickerLibraryId = library.id;
          })
        }, (library: LibraryView) => `${library.id}-${this.pickerLibraryId === library.id ? '1' : '0'}`)
      }
      .width('100%')

      Text('选中库里所有作品的续播进度、已看标记和播放次数都会清除，无法恢复。只影响你自己的记录。')
        .fontSize(12)
        .fontColor(Theme.textMuted)
        .padding({ left: 20, right: 20, top: 12 })
        .width('100%')

      Button() {
        Text(this.pickerButtonTitle())
          .fontSize(15)
          .fontWeight(600)
          .fontColor(Theme.danger)
          .textAlign(TextAlign.Center)
      }
      .attributeModifier(new GlassButtonModifier(GlassTone.Secondary))
      .width('100%')
      .padding({ top: 12, bottom: 12 })
      .margin({ left: 20, right: 20, top: 8 })
      .borderRadius(12)
      .opacity(this.pickerLibraryId !== null && !this.clearingBusy ? 1 : 0.4)
      .enabled(this.pickerLibraryId !== null && !this.clearingBusy)
      .onClick(() => {
        this.submitLibraryClear();
      })
    }
    .width('100%')
    .padding({ bottom: 24 })
  }
}
