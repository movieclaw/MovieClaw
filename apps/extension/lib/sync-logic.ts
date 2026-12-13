/**
 * 同步状态的纯决策逻辑（不碰 chrome.* API，便于 `node --test` 直接测试）。
 *
 * 关键原则：按钮文案、"已同步"提示只看【本扩展】是否真的把 Cookie 推送成功过
 * （本地记录的 lastSuccessAt），不看后端站点记录是否存在——后端有站点记录不代表
 * 扩展推过 Cookie，以前按 `configured` 显示「重新同步」会让用户误以为已同步。
 */

import {
  type AppLocale,
  type MessageKey,
  type MessageParams,
  isMessageKey,
  t,
} from './i18n.ts';

/** 某站点最近一次同步结果（存于 storage.local 的 syncState[domain]）。 */
export interface SyncState {
  ok: boolean;
  /** 最近一次尝试的时间戳（ms） */
  at: number;
  /** 结果说明（成功站点名 / 失败原因回退文案） */
  message?: string;
  /** 失败原因的国际化键（切换语言时据此实时重译，优先于静态 message） */
  errorKey?: MessageKey | string;
  /** 失败原因的插值参数 */
  errorParams?: MessageParams;
  /** 最近一次【成功】推送的时间戳；失败的尝试不会清掉它 */
  lastSuccessAt?: number;
  /** 最近一次成功时命中的站点展示名 */
  siteName?: string;
}

/**
 * 授权意图：弹窗展示「允许读取本站 Cookie」时先落库。Firefox 弹出权限提示会关掉弹窗，
 * 授权后的代码不会执行；后台在 permissions.onAdded 里据此替弹窗把同步做完，
 * 弹窗重开时也据此补做一次。
 */
export interface PendingGrant {
  domain: string;
  host: string;
  /** 读取 Cookie 用的页面 URL（保留协议） */
  url: string;
  /** Firefox 容器标签页的 cookieStoreId；Chrome 无此字段 */
  cookieStoreId?: string;
  at: number;
}

/** 授权意图的有效期：超过即视为放弃，不再自动同步 */
export const PENDING_GRANT_TTL_MS = 30 * 60 * 1000;

/** 最近一次成功推送的时间；兼容旧版本只记了 ok/at 的数据（旧版只在推送成功后记 ok:true）。 */
export function lastSuccessAt(state: SyncState | undefined): number | undefined {
  if (!state) return undefined;
  return state.lastSuccessAt ?? (state.ok ? state.at : undefined);
}

/** 本扩展是否成功推送过该站点的 Cookie */
export function hasPushed(state: SyncState | undefined): boolean {
  return lastSuccessAt(state) !== undefined;
}

/** 主按钮文案：推送成功过才叫「重新同步」 */
export function syncActionLabel(state: SyncState | undefined, locale: AppLocale = 'zh-Hans'): string {
  return t(hasPushed(state) ? 'popup.action.resync' : 'popup.action.syncNow', undefined, locale);
}

/** 写入新一次结果时保留上次成功时间（失败不覆盖成功记录） */
export function mergeSyncState(prev: SyncState | undefined, next: SyncState): SyncState {
  if (next.ok) {
    return { ...next, lastSuccessAt: next.at, siteName: next.siteName ?? prev?.siteName };
  }
  const success = lastSuccessAt(prev);
  return {
    ...next,
    ...(success !== undefined ? { lastSuccessAt: success } : {}),
    ...(prev?.siteName ? { siteName: prev.siteName } : {}),
  };
}

export function isPendingGrantFresh(pending: PendingGrant | undefined | null, now: number): boolean {
  return Boolean(pending && now - pending.at >= 0 && now - pending.at <= PENDING_GRANT_TTL_MS);
}

/**
 * 弹窗打开（已授权、已读到 Cookie）时是否自动同步一次：
 * - 有新鲜的授权意图（刚授权、弹窗被关掉、后台没接手成功）→ 同步；
 * - 本扩展从未推送成功过，且没有失败记录 → 同步（补上"授权了却从没推过"的情况）；
 * - 已推送过，或上次失败了 → 不自动（失败时展示错误，让用户手动重试，避免每次打开都重试）。
 */
export function shouldAutoSync(input: {
  cookieCount: number;
  state: SyncState | undefined;
  pending: PendingGrant | undefined | null;
  now: number;
}): boolean {
  if (input.cookieCount <= 0) return false;
  if (isPendingGrantFresh(input.pending, input.now)) return true;
  if (hasPushed(input.state)) return false;
  if (input.state && !input.state.ok) return false;
  return true;
}

/** cookies.getAll 的查询：有 cookieStoreId（Firefox 容器/隐私窗口）就带上，否则只按 URL */
export function cookieQuery(url: string, storeId?: string | null): { url: string; storeId?: string } {
  return storeId ? { url, storeId } : { url };
}

/**
 * 后台 cookies.onChanged 过滤：被管理站点记了同步时用的 cookie store，就只响应该 store 的变化；
 * 任一方没有 store 信息（Chrome / 旧数据）时不过滤。
 */
export function storeMatches(managedStoreId?: string, changedStoreId?: string): boolean {
  if (!managedStoreId || !changedStoreId) return true;
  return managedStoreId === changedStoreId;
}

/** 从 permissions.onAdded 给出的匹配模式里取主机名，如 `*://*.m-team.cc/*` → m-team.cc */
export function hostsFromOrigins(origins: readonly string[]): string[] {
  const hosts = new Set<string>();
  for (const origin of origins) {
    const m = /^[^:]+:\/\/([^/]+)\//.exec(origin);
    if (!m) continue;
    const host = m[1].replace(/^\*\./, '').split(':', 1)[0];
    if (!host || host.includes('*')) continue;
    hosts.add(host);
  }
  return [...hosts];
}

/** Cookie 读取条数徽标文案（区分单复数与 Firefox 容器标签页）。 */
export function formatCookieCountStatus(
  count: number,
  inContainer: boolean,
  locale: AppLocale = 'zh-Hans',
): string {
  if (inContainer) {
    return t(
      count === 1 ? 'popup.cookie.readCountContainerOne' : 'popup.cookie.readCountContainerOther',
      { count },
      locale,
    );
  }
  return t(
    count === 1 ? 'popup.cookie.readCountOne' : 'popup.cookie.readCountOther',
    { count },
    locale,
  );
}

/** 时间展示：相对时间 + 具体时刻 */
export function formatPushTime(at: number, now: number, locale: AppLocale = 'zh-Hans'): string {
  const d = new Date(at);
  const pad = (n: number) => String(n).padStart(2, '0');
  const clock = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const min = Math.floor((now - at) / 60000);
  if (min < 1) return t('sync.time.justNow', { clock }, locale);
  if (min < 60) {
    return t(
      min === 1 ? 'sync.time.minutesAgoOne' : 'sync.time.minutesAgoOther',
      { count: min, clock },
      locale,
    );
  }
  const hr = Math.floor(min / 60);
  if (hr < 24) {
    return t(
      hr === 1 ? 'sync.time.hoursAgoOne' : 'sync.time.hoursAgoOther',
      { count: hr, clock },
      locale,
    );
  }
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${clock}`;
}

/** 解析失败同步状态在指定语言下的错误原因（优先重译 errorKey，回退到服务端/原始 message）。 */
export function resolveSyncErrorReason(state: SyncState, locale: AppLocale): string {
  if (state.errorKey && isMessageKey(state.errorKey)) {
    return t(state.errorKey, state.errorParams, locale);
  }
  return state.message || t('sync.error.unknown', undefined, locale);
}

/** 生成同步成功后的底部提示文案。 */
export function formatSyncSuccessHint(input: {
  siteName?: string;
  at: number;
  now: number;
  autoSyncEnabled: boolean;
  locale: AppLocale;
}): string {
  const time = formatPushTime(input.at, input.now, input.locale);
  if (input.siteName) {
    return t(
      input.autoSyncEnabled ? 'sync.hint.syncedToAutoOn' : 'sync.hint.syncedToAutoOff',
      { site: input.siteName, time },
      input.locale,
    );
  }
  return t(
    input.autoSyncEnabled ? 'sync.hint.syncedAutoOn' : 'sync.hint.syncedAutoOff',
    { time },
    input.locale,
  );
}

/** 根据本地存储的 SyncState 在任意目标语言下重绘提示文案（支持语言切换即时重译）。 */
export function formatSyncStateHint(input: {
  state: SyncState | undefined;
  configured?: boolean;
  autoSyncEnabled: boolean;
  now: number;
  locale: AppLocale;
}): { text: string; kind: 'info' | 'ok' | 'error' } {
  const { state, configured, autoSyncEnabled, now, locale } = input;
  const success = lastSuccessAt(state);
  if (state && !state.ok) {
    const reason = resolveSyncErrorReason(state, locale);
    if (success !== undefined) {
      const time = formatPushTime(success, now, locale);
      return {
        text: t('sync.hint.failedWithLastOk', { reason, time }, locale),
        kind: 'error',
      };
    }
    return {
      text: t('sync.hint.failed', { reason }, locale),
      kind: 'error',
    };
  }
  if (success !== undefined) {
    return {
      text: formatSyncSuccessHint({
        siteName: state?.siteName,
        at: success,
        now,
        autoSyncEnabled,
        locale,
      }),
      kind: 'ok',
    };
  }
  return {
    text: t(
      configured ? 'sync.hint.backendConfiguredNotPushed' : 'sync.hint.notSyncedYet',
      undefined,
      locale,
    ),
    kind: 'info',
  };
}
