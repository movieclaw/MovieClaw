import { bundleManager, common } from '@kit.AbilityKit';
import { BusinessError } from '@kit.BasicServicesKit';
import { hilog } from '@kit.PerformanceAnalysisKit';
import { HdsNavDestination, HdsNavDestinationTitleMode } from '@kit.UIDesignKit';
import { Theme } from '../theme/AppTheme';
import { AppNavBar } from '../common/AppNavBar';
import { AppFooter } from '../common/AppFooter';
import { AppIconStore, appLogoResource } from '../common/AppIcon';
import { PerfTelemetry } from '../common/PerfTelemetry';
import { RemoteImageStats, remoteImageStats } from '../common/RemoteImage';

/** 一条开源组件 */
class OssComponent {
  readonly name: string;
  readonly license: string;
  readonly note: string;

  constructor(name: string, license: string, note: string = '') {
    this.name = name;
    this.license = license;
    this.note = note;
  }
}

/** 路由表注册用（router_map.json 的 buildMethod） */
@Builder
export function AboutBuilder() {
  AboutPage()
}

/**
 * 关于（对应 iOS `Features/About/AboutView.swift`）。
 *
 * **不照抄 iOS 的组件清单**：iOS 那份列的是 AetherEngine / FFmpeg / Nuke 这些
 * **Apple 端专有**的依赖（`apps/apple/Shared/About/OpenSourceComponent.swift`）。
 * 鸿蒙端是纯 ArkTS、只用系统 Kit 与 HDS 设计套件，**没有随包分发的第三方库**，
 * 所以如实写「无第三方组件」——照抄一份不属于这个平台的清单是错的。
 *
 * 版本号从 `bundleManager` 读真实值，**不写死**（「我的」页那行原先硬编码了「版本 0.1.0」）。
 */
@ComponentV2
export struct AboutPage {
  private navStack: NavPathStack = new NavPathStack();
  /** 滚动器：标题栏的渐变模糊 / 滑动显隐靠它驱动（同根页签） */
  private scroller: Scroller = new Scroller();
  @Local private version: string = '—';
  @Local private buildNo: string = '';
  /** 设置 → 图标 里选的应用内图标（-1 = 默认） */
  @Local private logoIndex: number = -1;
  /** 性能打点最近值（进页时快照；详见 common/PerfTelemetry） */
  @Local private coldStartMs: number = -1;
  @Local private sessionReadyMs: number = -1;
  @Local private playbackOpenMs: number = -1;
  @Local private imageStats: RemoteImageStats | null = null;

  aboutToAppear(): void {
    this.coldStartMs = PerfTelemetry.lastValueOf('cold_start');
    this.sessionReadyMs = PerfTelemetry.lastValueOf('session_ready');
    this.playbackOpenMs = PerfTelemetry.lastValueOf('playback_open');
    this.imageStats = remoteImageStats();
    AppIconStore.load().then((): void => {
      this.logoIndex = AppIconStore.selected;
    });
  }

  private list: OssComponent[] = [
    new OssComponent('libmpv', 'LGPL-2.1-or-later',
      '原盘直出、多声道音频与 ASS/PGS 特效字幕渲染播放内核'),
    new OssComponent('FFmpeg', 'LGPL-2.1-or-later',
      '容器解封装与音视频软硬协同解码管线'),
    new OssComponent('libass · FreeType · HarfBuzz · FriBidi', 'ISC / FTL / MIT / LGPL-2.1-or-later',
      'ASS/SSA 特效字幕排版与多语种字形塑形渲染'),
    new OssComponent('dav1d', 'BSD-2-Clause',
      '高性能 AV1 视频解码器'),
    new OssComponent('OpenHarmony / HarmonyOS SDK & HDS', 'Apache-2.0 / 随 HarmonyOS SDK',
      'ArkUI 空间光感材质、AVPlayer / AVSession 播控、HDR Vivid 与 Audio Vivid 系统能力'),
    new OssComponent('HarmonyOS Sans / 思源黑体', 'SIL Open Font License 1.1',
      '随系统提供，App 不分发字体文件')
  ];

  /**
   * 读真实版本号（以前「我的」页那行是硬编码的「版本 0.1.0」）。
   *
   * 先试**同步**接口：异步的 `getBundleInfoForSelf` 在这里实测拿不到值
   * （屏幕上一直显示 `—`，而 ArkCompiler 的日志里明明写着 `entry|entry|1.0.0`）。
   * 两个都失败才显示 `—`，**绝不编一个数**。
   */
  private loadVersion(): void {
    try {
      const info: bundleManager.BundleInfo = bundleManager.getBundleInfoForSelfSync(
        bundleManager.BundleFlag.GET_BUNDLE_INFO_DEFAULT);
      this.version = info.versionName;
      const code: number = info.versionCode;
      this.buildNo = Number.isFinite(code) ? `${code}` : '';
      return;
    } catch (error) {
      const e = error as BusinessError;
      hilog.error(0x0000, 'AboutPage', 'sync failed code=%{public}d msg=%{public}s',
        e.code ?? -1, e.message ?? '');
    }
    // 兜底：`ApplicationInfo` 上没有版本字段（版本在 `BundleInfo` 上），所以这里只能放弃
    this.version = '—';
  }

  private openUrl(url: string): void {
    const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
    context?.openLink(url).catch((error: BusinessError): void => {
      try {
        this.getUIContext().getPromptAction().showToast({ message: `打不开链接（${error.code}）` });
      } catch (e2) {
      }
    });
  }

  build() {
    HdsNavDestination() {
      Column() {
        Scroll(this.scroller) {
          Column({ space: 16 }) {
            this.BasicSection()
            this.OssSection()
            this.DataSourceSection()
            this.PerfSection()
            AppFooter()
          }
          .width('100%')
          // 内容从 y=0 铺到标题栏下面：首屏让开标题栏，滚动时产生渐变
          .padding({ left: 16, right: 16, top: AppNavBar.contentTop, bottom: Theme.tabBarInset })
        }
        .layoutWeight(1)
        .scrollBar(BarState.Off)
      }
      .width('100%')
      .height('100%')
      .backgroundColor(Theme.bg)
    }
    // 二级页标题栏：与根页签同一套「沉浸光感渐变模糊 + 自适应材质」（见 common/AppNavBar）
    .titleMode(HdsNavDestinationTitleMode.MINI)
    .titleBar(AppNavBar.subPageTitleBar('关于'))
    .bindToScrollable([this.scroller])
    .dynamicHideTitleBar(AppNavBar.dynamicHide())
    .onReady((ctx: NavDestinationContext) => {
      this.navStack = ctx.pathStack;
      this.loadVersion();
    })
  }

  @Builder
  BasicSection() {
    Column({ space: 0 }) {
      // 应用内图标（设置 → 图标 里选的那个）+ 应用名：关于页的头部
      Row({ space: 12 }) {
        Image(appLogoResource(this.logoIndex))
          .width(46)
          .height(46)
          .borderRadius(11)
          .clip(true)
        Text('MovieClaw')
          .fontSize(17)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.text)
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)
      .padding({ left: 16, right: 16, top: 14, bottom: 12 })
      Divider().color(Theme.line).margin({ left: 16, right: 16 })
      this.Line('版本', this.buildNo.length > 0 ? `${this.version}（${this.buildNo}）` : this.version)
      Divider().color(Theme.line).margin({ left: 16, right: 16 })
      this.LinkLine('项目主页（开源）', (): void => {
        this.openUrl('https://github.com/movieclaw/movieclaw');
      })
      Divider().color(Theme.line).margin({ left: 16, right: 16 })
      this.LinkLine('隐私政策', (): void => {
        this.openUrl('https://github.com/movieclaw/movieclaw/blob/main/docs/privacy-policy.md');
      })
      Divider().color(Theme.line).margin({ left: 16, right: 16 })
      Text('MovieClaw 是自托管服务的客户端：你的媒体、账号与观看记录都在你自己部署的服务器上，'
        + 'App 不向开发者或任何第三方上传数据。')
        .fontSize(12)
        .fontColor(Theme.textFaint)
        .width('100%')
        .padding({ left: 16, right: 16, top: 10, bottom: 12 })
    }
    .width('100%')
    .backgroundColor(Theme.surface)
    .borderRadius(Theme.cardRadius)
    .border({ width: 1, color: Theme.line })
  }

  @Builder
  OssSection() {
    Column({ space: 0 }) {
      Text('开源组件')
        .fontSize(13)
        .fontColor(Theme.textMuted)
        .width('100%')
        .padding({ left: 4, bottom: 6 })
      Column({ space: 0 }) {
        ForEach(this.list, (component: OssComponent, index: number) => {
          Column({ space: 0 }) {
            Column({ space: 2 }) {
              Text(component.name)
                .fontSize(15)
                .fontColor(Theme.text)
                .width('100%')
              Text(component.license)
                .fontSize(12)
                .fontColor(Theme.textMuted)
                .width('100%')
              if (component.note.length > 0) {
                Text(component.note)
                  .fontSize(11)
                  .fontColor(Theme.textFaint)
                  .width('100%')
              }
            }
            .width('100%')
            .alignItems(HorizontalAlign.Start)
            .padding({ left: 16, right: 16, top: 11, bottom: 11 })
            if (index < this.list.length - 1) {
              Divider().color(Theme.line).margin({ left: 16, right: 16 })
            }
          }
          .width('100%')
        }, (component: OssComponent) => component.name)
        Divider().color(Theme.line).margin({ left: 16, right: 16 })
        Text('鸿蒙端采用双擎自适应播放架构：流媒体优先调用系统 `AVPlayer` 硬解以获得最低功耗与双 Vivid 直通，'
          + 'MKV/原盘/多音轨与 ASS/PGS 字幕自动切换内置 `libmpv` 引擎渲染。')
          .fontSize(12)
          .fontColor(Theme.textFaint)
          .width('100%')
          .padding({ left: 16, right: 16, top: 10, bottom: 12 })
      }
      .width('100%')
      .backgroundColor(Theme.surface)
      .borderRadius(Theme.cardRadius)
      .border({ width: 1, color: Theme.line })
    }
    .width('100%')
  }

  @Builder
  DataSourceSection() {
    Column({ space: 0 }) {
      Text('数据来源')
        .fontSize(13)
        .fontColor(Theme.textMuted)
        .width('100%')
        .padding({ left: 4, bottom: 6 })
      Column({ space: 0 }) {
        /*
         * 用 TMDB 真实 logo（`base/media/TMDB.png`，256×256 原图显示为 20vp）。
         * iOS 这行是系统 SF Symbol `film.stack`——它那边没有品牌图，是拿通用图标凑的；
         * 鸿蒙这边放真实 logo 更贴合「数据来源」这一节的署名意图，不算分叉。
         */
        this.LinkLine('The Movie Database (TMDB)', (): void => {
          this.openUrl('https://www.themoviedb.org');
        }, $r('app.media.TMDB'))
        Divider().color(Theme.line).margin({ left: 16, right: 16 })
        Text('影视资料与图片由你的服务器从 TMDB 等来源获取。'
          + '本产品使用 TMDB API，但未经 TMDB 认可或认证。')
          .fontSize(12)
          .fontColor(Theme.textFaint)
          .width('100%')
          .padding({ left: 16, right: 16, top: 10, bottom: 12 })
      }
      .width('100%')
      .backgroundColor(Theme.surface)
      .borderRadius(Theme.cardRadius)
      .border({ width: 1, color: Theme.line })
    }
    .width('100%')
  }

  @Builder
  Line(label: string, value: string) {
    Row({ space: 12 }) {
      Text(label).fontSize(15).fontColor(Theme.text)
      Blank()
      Text(value).fontSize(14).fontColor(Theme.textMuted)
    }
    .width('100%')
    .padding({ left: 16, right: 16, top: 13, bottom: 13 })
  }

  /** 性能诊断：关键链路最近耗时 + 图片管线命中计数（进页快照，见 common/PerfTelemetry） */
  @Builder
  PerfSection() {
    Column({ space: 0 }) {
      Text('性能')
        .fontSize(13)
        .fontColor(Theme.textMuted)
        .width('100%')
        .padding({ left: 4, bottom: 6 })
      Column({ space: 0 }) {
        this.Line('冷启动', this.msLine(this.coldStartMs))
        Divider().color(Theme.line).margin({ left: 16, right: 16 })
        this.Line('会话就绪', this.msLine(this.sessionReadyMs))
        Divider().color(Theme.line).margin({ left: 16, right: 16 })
        this.Line('起播耗时', this.msLine(this.playbackOpenMs))
        Divider().color(Theme.line).margin({ left: 16, right: 16 })
        this.Line('图片缓存', this.imageCacheLine())
        Divider().color(Theme.line).margin({ left: 16, right: 16 })
        Text('打点经 hiAppEvent 上报（事件域 movieclaw_perf，DeviceCompass 可查）；'
          + '此处为本次会话的最近值，图片缓存计数为累计值。')
          .fontSize(12)
          .fontColor(Theme.textFaint)
          .width('100%')
          .padding({ left: 16, right: 16, top: 10, bottom: 12 })
      }
      .width('100%')
      .backgroundColor(Theme.surface)
      .borderRadius(Theme.cardRadius)
      .border({ width: 1, color: Theme.line })
    }
    .width('100%')
  }

  /** 耗时行文案：-1（尚未记录）与正常值分开表达，不把哨兵值显示给用户 */
  private msLine(value: number): string {
    return value >= 0 ? `${value} ms` : '尚未记录';
  }

  /** 图片缓存行：内存 / 磁盘 / 网络三路命中计数（三级管线的直观测度） */
  private imageCacheLine(): string {
    const stats: RemoteImageStats | null = this.imageStats;
    if (stats === null) {
      return '—';
    }
    return `内存 ${stats.memoryHits} · 磁盘 ${stats.diskHits} · 网络 ${stats.networkFetches}`;
  }

  /**
   * 一行可点链接。`icon` 是可选的：只有需要品牌标识的行才传（现在只有数据来源的 TMDB）。
   *
   * 图标固定 20vp、`flexShrink(0)`——`Row` 里有 `Blank()`，不给它锁住会被长标题挤变形。
   */
  @Builder
  LinkLine(label: string, onTap: () => void, icon?: Resource) {
    Row({ space: 8 }) {
      if (icon !== undefined) {
        Image(icon)
          .width(20)
          .height(20)
          .borderRadius(4)
          .flexShrink(0)
      }
      Text(label).fontSize(15).fontColor(Theme.accentStrong)
      Blank()
      SymbolGlyph($r('sys.symbol.arrow_up_right'))
        .fontSize(14)
        .fontColor([Theme.textFaint])
    }
    .width('100%')
    .padding({ left: 16, right: 16, top: 13, bottom: 13 })
    .onClick(() => {
      onTap();
    })
  }
}
