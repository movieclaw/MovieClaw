import { common } from '@kit.AbilityKit';
import { BusinessError } from '@kit.BasicServicesKit';
import { Theme } from '../theme/AppTheme';
import { GlassButtonModifier, GlassTone } from '../common/GlassControls';
import { WindowInsets } from '../common/WindowInsets';
import { PrivacyConsent } from '../common/PrivacyConsent';

/**
 * 首次启动的隐私政策同意页（华为应用市场合规整改·问题 1）：
 * 未同意《隐私政策》前，应用不出现任何业务界面（外壳 Index 也不触发会话恢复/联网）。
 * 「不同意」先二次挽留；仍不同意则退出应用——不同意则不可使用是合规底线。
 * 视觉复用欢迎页的「深空渐晕 + 玻璃按钮」语言，让这一屏像产品的一部分而不是系统弹窗。
 */
@Component
export struct PrivacyGateView {
  /** 用户点「同意并继续」后，由外壳记录同意并继续启动流程 */
  onAgree: () => void = () => {
  };

  build() {
    Stack({ alignContent: Alignment.Top }) {
      // 背景：纯黑 + 顶部一点冷银渐晕（同欢迎页）
      Column()
        .width('100%')
        .height('100%')
        .linearGradient({
          angle: 180,
          colors: [['rgba(120, 140, 175, 0.16)', 0], [Theme.bg, 0.45]]
        })
        .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])

      Column() {
        Blank()

        Column({ space: 14 }) {
          Text('欢迎使用')
            .fontFamily('serif')
            .fontSize(15)
            .fontColor(Theme.textMuted)
            .letterSpacing(6)
          Row() {
            Text('Movie')
              .fontFamily('serif')
              .fontSize(40)
              .fontWeight(FontWeight.Lighter)
              .fontColor(Theme.accentStrong)
            Text('Claw')
              .fontFamily('serif')
              .fontSize(40)
              .fontWeight(FontWeight.Lighter)
              .fontStyle(FontStyle.Italic)
              .fontColor(Theme.accentStrong)
          }
        }
        .alignItems(HorizontalAlign.Center)

        Column({ space: 12 }) {
          Text('MovieClaw 是自托管影音服务器的客户端。'
            + '使用本应用前，请阅读并同意《隐私政策》：')
            .fontSize(14)
            .fontColor(Theme.text)
            .lineHeight(24)
          Text('· 你的媒体、账号与观看记录保存在你自己部署的服务器上；\n'
            + '· App 不向开发者或任何第三方上传这些数据；\n'
            + '· 登录凭据与使用偏好仅存储在本机。')
            .fontSize(13)
            .fontColor(Theme.textMuted)
            .lineHeight(22)
          Text('《隐私政策》')
            .fontSize(14)
            .fontColor(Theme.accent)
            .margin({ top: 4 })
            .onClick(() => {
              this.openPolicy();
            })
        }
        .alignItems(HorizontalAlign.Start)
        .margin({ top: 30 })

        Blank()

        Button() {
          Text('同意并继续')
            .fontSize(16)
            .fontWeight(600)
            .fontColor('#0b0d12')
        }
        .attributeModifier(new GlassButtonModifier(GlassTone.Primary))
        .width('72%')
        .height(46)
        .borderRadius(23)
        .onClick(() => {
          this.onAgree();
        })

        Text('不同意')
          .fontSize(14)
          .fontColor(Theme.textMuted)
          .margin({ top: 14, bottom: 18 })
          .onClick(() => {
            this.confirmDisagree();
          })
      }
      .width('100%')
      .height('100%')
      .padding({ left: 32, right: 32, top: '10%', bottom: WindowInsets.shared().bottom })
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.bg)
    .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }

  /** 二次挽留：仍不同意只能退出（合规要求不同意则不可使用） */
  private confirmDisagree(): void {
    this.getUIContext().showAlertDialog({
      title: '提示',
      message: '不同意《隐私政策》将无法使用 MovieClaw。',
      primaryButton: {
        value: '仍不同意',
        action: (): void => {
          this.exitApp();
        }
      },
      secondaryButton: {
        value: '同意并继续',
        action: (): void => {
          this.onAgree();
        }
      }
    });
  }

  /** 打开隐私政策全文（与「关于」页同一链接、同一方式） */
  private openPolicy(): void {
    const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
    context?.openLink(PrivacyConsent.POLICY_URL).catch((error: BusinessError): void => {
      try {
        this.getUIContext().getPromptAction().showToast({ message: `打不开链接（${error.code}）` });
      } catch (e2) {
      }
    });
  }

  private exitApp(): void {
    const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
    context?.terminateSelf();
  }
}
