import { hilog } from '@kit.PerformanceAnalysisKit';
import { BusinessError } from '@kit.BasicServicesKit';
import { Theme } from '../theme/AppTheme';
import { GlassButtonModifier, GlassTone } from '../common/GlassControls';
import { AppModel, AppPhase, SavedAccount } from '../common/AppModel';
import { PrivacyConsent } from '../common/PrivacyConsent';
import { PrivacyGateView } from './PrivacyGateView';
import { WelcomePage } from './WelcomePage';
import { MainTabsPage } from './MainTabsPage';

/**
 * 应用入口（对应 iOS 端 `RootView` 的职责）：按 `AppModel.phase` 切页。
 *
 * 7 个 phase 与 iOS 一一对应——`launching` 出加载、`unreachable` 出「连不上」重试卡、
 * `needsServer`/`needsSetup`/`needsLogin` 进欢迎页（后两者分别预填用户名、走建管理员流程）、
 * `chooseAccount` 出账号列表、`ready` 进主界面。
 *
 * **状态管理 V2**：本组件是 `@ComponentV2`，直接读 `AppModel.shared` 上的 `@Trace` 字段，
 * phase 一变自动重绘——不再需要 `kickToWelcome` 这种回调把状态手工搬进 `@State`。
 */
@Entry
@ComponentV2
struct Index {
  /**
   * 用 `@Local` **持有**这个 `@ObservedV2` 单例。
   *
   * 这是 V2 的关键约束：`@Trace` 字段要经由 `@Local`/`@Param` 持有的对象被读到才会建立订阅；
   * 直接读一个静态单例（哪怕是 `@ObservedV2`）**不会**触发重绘——实测踩过：
   * `phase` 已经是 `ready` 了，界面还停在启动转圈上。
   */
  @Local private model: AppModel = AppModel.shared;
  /**
   * 合规（应用市场整改·问题 1）：首次启动先征得《隐私政策》同意。
   * `consentPending` 是加载期（偏好异步打开，几毫秒）——期间出启动字标，
   * 避免已同意的老用户闪现同意页；`privacyConsented` 为最终结论。
   */
  @Local private consentPending: boolean = true;
  @Local private privacyConsented: boolean = false;
  /** 启动页最短停留：快照秒进时也展示满这一段，避免品牌页一闪而过 */
  @Local private splashHold: boolean = true;
  /** 品牌标淡入：onAppear 首帧后从 0 → 1 */
  @Local private splashOpacity: number = 0;

  aboutToAppear(): void {
    setTimeout((): void => {
      this.splashHold = false;
    }, 700);
    this.boot();
  }

  /** 启动序列：隐私同意状态 → （已同意才）会话恢复；未同意停在同意页 */
  private async boot(): Promise<void> {
    await PrivacyConsent.load();
    this.consentPending = false;
    this.privacyConsented = PrivacyConsent.granted;
    if (!this.privacyConsented) {
      return;
    }
    this.restoreModel();
  }

  private restoreModel(): void {
    // 冷启动：读回本机的服务器与账号快照，再决定落到哪个 phase
    this.model.restore().catch((error: Error): void => {
      hilog.error(0x0000, 'Boot', 'restore 抛异常: %{public}s', `${error}`);
      // 兜底：不能让启动流程把界面永远留在转圈上
      this.model.phase = AppPhase.needsServer;
    });
  }

  /** 同意页点「同意并继续」：记录后继续正常启动（偏好写失败不拦用户，下次启动再征询） */
  private onPrivacyAgreed(): void {
    PrivacyConsent.grant().then((): void => {
      this.privacyConsented = true;
      this.restoreModel();
    }).catch((error: BusinessError): void => {
      hilog.warn(0x0000, 'Boot', '记录隐私同意失败: %{public}s', `${error}`);
      this.privacyConsented = true;
      this.restoreModel();
    });
  }

  build() {
    Stack() {
      if (this.privacyConsented) {
        if (this.model.phase === AppPhase.launching || this.splashHold) {
          this.LaunchSplash()
        } else if (this.model.phase === AppPhase.unreachable) {
          this.UnreachableCard()
        } else if (this.model.phase === AppPhase.chooseAccount) {
          this.AccountPicker()
        } else if (this.model.phase === AppPhase.ready) {
          MainTabsPage()
        } else {
          // needsServer / needsSetup / needsLogin 都进欢迎页
          WelcomePage({
            openFormFirst: this.model.phase === AppPhase.needsLogin,
            prefillServer: this.serverLabel(),
            prefillUsername: this.model.expiredUsername ?? ''
          })
        }
      } else if (this.consentPending) {
        // 同意状态加载中：出启动字标，不闪同意页
        this.LaunchSplash()
      } else {
        // 合规（问题 1）：未同意《隐私政策》前不出现任何业务界面
        PrivacyGateView({
          onAgree: () => {
            this.onPrivacyAgreed();
          }
        })
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.bg)
  }

  /** 品牌启动页（launching 期与同意状态加载期共用） */
  @Builder
  LaunchSplash() {
    // 渐变爪标 + 字标。刻意不放 LoadingProgress（无限转圈）：上架自检的「启动加载完成快」用
    // 光流法看截图，画面在动＝「占位符还没加载完」。
    // splashHold 保证最短停留 700ms——restore 秒进时不会一闪而过；restore 慢时它也不添延迟。
    Column({ space: 18 }) {
      Image($r('app.media.brand_mark'))
        .width(88)
        .height(88)
      Row({ space: 1 }) {
        Text('Movie')
          .fontFamily('serif')
          .fontSize(34)
          .fontWeight(FontWeight.Lighter)
          .fontColor(Theme.textMuted)
        Text('Claw')
          .fontFamily('serif')
          .fontSize(34)
          .fontWeight(FontWeight.Lighter)
          .fontStyle(FontStyle.Italic)
          .fontColor(Theme.textMuted)
      }
    }
    .opacity(this.splashOpacity)
    .onAppear((): void => {
      this.getUIContext().animateTo({ duration: 450, curve: Curve.EaseOut }, (): void => {
        this.splashOpacity = 1;
      });
    })
    .transition(TransitionEffect.OPACITY.animation({ duration: 200 }))
  }

  /** 服务器连不上：令牌还在，恢复后点重试就能进（对应 iOS 的 unreachable 卡片） */
  @Builder
  UnreachableCard() {
    Column({ space: 14 }) {
      Text('连不上服务器')
        .fontSize(19)
        .fontWeight(600)
        .fontColor(Theme.text)
      Text(this.serverLabel())
        .fontSize(15)
        .fontColor(Theme.textMuted)
      if (this.model.launchError !== null) {
        Text(this.model.launchError)
          .fontSize(13)
          .fontColor(Theme.textFaint)
          .textAlign(TextAlign.Center)
      }
      Text('已登录的账号还在这台设备上，服务器恢复后直接重试即可。')
        .fontSize(13)
        .fontColor(Theme.textFaint)
        .textAlign(TextAlign.Center)
      Row({ space: 12 }) {
        Button() {
          Text('重试')
            .fontSize(15)
            .fontWeight(600)
            .fontColor('#0b0d12')
        }
        .attributeModifier(new GlassButtonModifier(GlassTone.Primary))
        .padding({ left: 22, right: 22, top: 10, bottom: 10 })
        .borderRadius(20)
        .onClick(() => {
          this.model.reconnect();
        })
        Button() {
          Text('换个服务器')
            .fontSize(15)
            .fontWeight(600)
            .fontColor(Theme.text)
        }
        .attributeModifier(new GlassButtonModifier(GlassTone.Secondary))
        .padding({ left: 22, right: 22, top: 10, bottom: 10 })
        .borderRadius(20)
        .onClick(() => {
          this.model.phase = AppPhase.needsServer;
        })
      }
      .margin({ top: 6 })
    }
    .width('100%')
    .height('100%')
    .padding(24)
    .justifyContent(FlexAlign.Center)
  }

  /**
   * 本机还有别的服务器的账号：列出来让用户挑（对应 iOS 的 chooseAccount）。
   * 点一个就切过去——**切号不联网登录**，本机换一枚令牌即可。
   */
  @Builder
  AccountPicker() {
    Column({ space: 10 }) {
      Text('选择账号')
        .fontSize(24)
        .fontWeight(600)
        .fontColor(Theme.text)
        .margin({ bottom: 6 })
      Text('这台设备上登录过的账号')
        .fontSize(13)
        .fontColor(Theme.textFaint)
        .margin({ bottom: 10 })
      ForEach(this.flatAccounts(), (entry: SavedAccount) => {
        Button() {
          Row({ space: 12 }) {
            Text(this.initialOf(entry))
              .fontSize(18)
              .fontColor(Theme.text)
              .width(40)
              .height(40)
              .textAlign(TextAlign.Center)
              .backgroundColor(Theme.surface)
              .borderRadius(20)
            Column({ space: 3 }) {
              Text(entry.account.nickname.length > 0 ? entry.account.nickname : entry.account.username)
                .fontSize(16)
                .fontColor(Theme.text)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
              Text(entry.server.hostLabel)
                .fontSize(12)
                .fontColor(Theme.textFaint)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
            }
            .layoutWeight(1)
            .alignItems(HorizontalAlign.Start)
          }
          .width('100%')
          .padding({ left: 14, right: 14, top: 12, bottom: 12 })
        }
        .attributeModifier(new GlassButtonModifier(GlassTone.Secondary))
        .padding(0)
        .clip(true)
        .borderRadius(14)
        .onClick(() => {
          this.switchTo(entry);
        })
      }, (entry: SavedAccount) => entry.key())
      Text('用其他账号登录')
        .fontSize(14)
        .fontColor(Theme.accentStrong)
        .margin({ top: 10 })
        .onClick(() => {
          this.model.phase = AppPhase.needsServer;
        })
    }
    .width('100%')
    .height('100%')
    .padding({ left: 24, right: 24 })
    .justifyContent(FlexAlign.Center)
  }

  /** 当前服务器的展示地址（@Builder 里不能声明局部变量，抽成方法） */
  private serverLabel(): string {
    const server = AppModel.shared.server;
    return server !== null ? server.displayString : '';
  }

  private flatAccounts(): SavedAccount[] {
    const out: SavedAccount[] = [];
    for (const saved of this.model.savedServers) {
      for (const account of saved.accounts) {
        out.push(new SavedAccount(saved.address, account));
      }
    }
    return out;
  }

  private initialOf(entry: SavedAccount): string {
    const name: string = entry.account.nickname.length > 0 ? entry.account.nickname : entry.account.username;
    return name.length > 0 ? name.substring(0, 1).toUpperCase() : '?';
  }

  private switchTo(entry: SavedAccount): void {
    this.model.switchAccount(entry.account.username, entry.server).catch((error: Error): void => {
      // 令牌失效等：回欢迎页让它重新输密码（账号快照还在，用户名会预填）
      this.getUIContext().getPromptAction().showToast({
        message: error.message.length > 0 ? error.message : '切换失败'
      });
      this.model.expiredUsername = entry.account.username;
      this.model.phase = AppPhase.needsLogin;
    });
  }
}
