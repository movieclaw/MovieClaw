import { preferences } from '@kit.ArkData';

/**
 * 首次启动的隐私政策同意记录（华为应用市场合规整改·问题 1）：
 * 首启未同意《隐私政策》前不进入任何业务界面（不触发会话恢复/联网），
 * 登录界面另行要求勾选。同意记在本机偏好，之后不再询问；
 * 政策版本升级需要重新征询时，换 key（_v2）即可。
 */
export class PrivacyConsent {
  /** 隐私政策全文链接（与「关于」页一致） */
  static readonly POLICY_URL: string = 'https://github.com/movieclaw/movieclaw/blob/main/docs/privacy-policy.md';
  private static readonly storeName: string = 'movieclaw_ui';
  private static readonly key: string = 'privacy_consent_v1';
  private static readonly agreedAtKey: string = 'privacy_consent_at_v1';
  private static store: preferences.Preferences | null = null;
  /**
   * 偏好打开的完成信号（同 AgentAIConsent 的坑）：
   * init 由 EntryAbility.onCreate 异步触发，读可能发生在它完成前，
   * 不等的话 store 还是 null、读到的永远是默认值。
   */
  private static ready: Promise<void> | null = null;

  static granted: boolean = false;

  /** EntryAbility.onCreate 时调用（同 AgentAIConsent.init 的时机） */
  static init(context: Context): Promise<void> {
    if (PrivacyConsent.ready === null) {
      PrivacyConsent.ready = PrivacyConsent.open(context);
    }
    return PrivacyConsent.ready;
  }

  private static async open(context: Context): Promise<void> {
    try {
      PrivacyConsent.store = await preferences.getPreferences(context, PrivacyConsent.storeName);
      PrivacyConsent.readGrant();
    } catch (error) {
      PrivacyConsent.store = null;
    }
  }

  private static readGrant(): void {
    const store: preferences.Preferences | null = PrivacyConsent.store;
    if (store === null) {
      return;
    }
    PrivacyConsent.granted = store.getSync(PrivacyConsent.key, false) === true;
  }

  private static async waitReady(): Promise<void> {
    const signal: Promise<void> | null = PrivacyConsent.ready;
    if (signal !== null) {
      await signal;
    }
  }

  /** 读当前状态（await 完成信号后刷新 granted；入口页 aboutToAppear 时调） */
  static async load(): Promise<void> {
    await PrivacyConsent.waitReady();
    PrivacyConsent.readGrant();
  }

  /** 记录同意（同意时刻一并落盘，供后续政策版本比对） */
  static async grant(): Promise<void> {
    PrivacyConsent.granted = true;
    const store: preferences.Preferences | null = PrivacyConsent.store;
    if (store === null) {
      return;
    }
    await store.put(PrivacyConsent.key, true);
    await store.put(PrivacyConsent.agreedAtKey, new Date().toISOString());
    await store.flush();
  }
}
