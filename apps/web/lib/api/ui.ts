import type { AppLocale, LanguagePreference } from "@/lib/i18n/negotiate";

import { request } from "@/lib/http";
import type { HomeUiPrefs } from "@/lib/home-rows";
import {
  DEFAULT_POSTER_BADGES,
  normalizePosterBadges,
  type PosterBadgePrefs,
} from "@/lib/poster-badges";
import type { PluginApp } from "@/lib/plugin-apps";
import type { CatalogTheme } from "@/lib/theme-catalog";
import { isValidThemeId, normalizeThemeId } from "@/lib/themes";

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

// ---------------------------------------------------------------------------
// 界面偏好：按页面分组的样式设定（见 settings.schemas.UiPreferencesSetting）
// ---------------------------------------------------------------------------
// 全站样式设定集中在一个对象里，应用启动时拉一次（见 lib/ui-prefs.tsx）。
// 新增页面/设定时：这里加类型字段 + DEFAULT_UI_PREFS 加默认值，与后端模型对齐。

/** 侧边栏（液态玻璃面板）的样式偏好，参数含义见 lib/glass.ts。
 *  基底为 LiquidGlassCard 同款材质，三个值是在其上微调的滑杆。 */
export interface SidebarUiPrefs {
  /** 玻璃透明程度：0 Card 标准玻璃，1 玻璃完全隐去 */
  transparency: number;
  /** 玻璃明暗：-1 最暗 ~ 1 最亮，0 不加暗不提亮 */
  brightness: number;
  /** 玻璃厚度（边缘曲率带宽度，px）：10~90 */
  depth: number;
}

/** 全站背景蒙版（.page-scrim）的样式偏好，参数含义见 globals.css 的 .page-scrim。 */
export interface ScrimUiPrefs {
  /** 蒙版高斯模糊半径（px）：0 不模糊、背景清晰透出，越大背景越朦胧 */
  blur: number;
  /** 蒙版压暗程度：0 完全不压暗，1 全黑 */
  dark: number;
}

/** 侧栏主导航的个人排序。合并规则与"为什么只存顺序"见 lib/sidebar-nav.ts。 */
export interface NavUiPrefs {
  /** 导航项 id 的展示顺序；空数组 = 用内置默认顺序 */
  order: string[];
  /**
   * 从侧栏移出的插件网页项（`app:<插件 id>:<序号>`，docs/design/plugin-web-pages.md §4.2）；
   * 内置项不能移出。旧服务端没有这个字段，读成 null。
   */
  hidden?: string[] | null;
}

/** 刷片与首页大图预告的个人偏好（每个成员一份，默认关闭）。 */
export interface ReelsUiPrefs {
  /** 是否在刷片与首页大图预告中优先播放服务端预切好的 1080p 小片 */
  use_clips: boolean;
}

export interface UiPreferences {
  language: LanguagePreference;
  /** 主题 id，取值来自 lib/themes.ts 的注册表；未知值由 normalizeThemeId 兜底为 silver */
  theme: string;
  /**
   * 桌面端（≥768px 视口）的主题 id 覆盖；null = 跟随 theme（老账号 / 未单独
   * 设置时的唯一来源）。两端解析见 lib/ui-prefs.tsx 的 resolveThemeId。
   */
  theme_desktop: string | null;
  /** 移动端（<768px 视口）的主题 id 覆盖；null = 跟随 theme。 */
  theme_mobile: string | null;
  sidebar: SidebarUiPrefs;
  scrim: ScrimUiPrefs;
  nav: NavUiPrefs;
  /** 媒体库首页的行清单。合并规则与"为什么空清单即默认"见 lib/home-rows.ts */
  home: HomeUiPrefs;
  /** 媒体库海报墙的角标开关（默认全关），见 lib/poster-badges.ts */
  poster_badges: PosterBadgePrefs;
  /** 刷片与大图预告的个人使用偏好（默认不启用预切小片） */
  reels: ReelsUiPrefs;
}

/** 各页面的默认样式（与后端模型默认值一致），拉取失败时前端以此兜底；
 *  设置页「恢复默认」也回到这一组值。改动时须同步后端
 *  SidebarUiPrefs / ScrimUiPrefs 与 globals.css 里 .page-scrim 的变量兜底值。 */
export const DEFAULT_UI_PREFS: UiPreferences = {
  language: "auto",
  // 默认主题 = 银玻璃（现有观感）。主题列表见 lib/themes.ts 的 THEMES。
  theme: "silver",
  // 按端覆盖未设置（null = 跟随 theme）；见 lib/ui-prefs.tsx 的 resolveThemeId
  theme_desktop: null,
  theme_mobile: null,
  sidebar: { transparency: 0.49, brightness: -0.36, depth: 28 },
  scrim: { blur: 13, dark: 0.69 },
  // 空顺序 = 内置默认顺序（导航项在 components/sidebar.tsx 的 SIDEBAR_NAV_ITEMS）
  nav: { order: [] },
  // 空清单 = 出厂布局（接下来继续 → 我的收藏 → 我的媒体库 → 每库一行最近添加）
  home: { rows: [] },
  // 海报角标默认全关：改版前的库存墙只有收藏的心
  poster_badges: DEFAULT_POSTER_BADGES,
  // 片段预切的个人偏好默认关闭（需管理员开启服务端开关且本人打开才生效）
  reels: { use_clips: false },
};

/** 按端主题覆盖的归一化：合法 id 原样保留；垃圾值 / 老后端缺项一律视为
 *  「未设置」（null = 跟随 theme），不能像 theme 那样兜成默认主题——兜了
 *  就再也回落不回通用主题了。 */
function normalizeThemeOverride(value: unknown): string | null {
  return isValidThemeId(value) ? value : null;
}

/** 把偏好与内置默认逐分组合并：老版本后端（不认识新分组/新字段）返回的数据会
 *  缺项，缺什么补什么的默认值，保证消费者拿到的结构永远完整。
 *  首帧缓存（lib/ui-prefs-cache.ts）读出的旧版本数据同样走这里补齐。 */
export function normalizeUiPreferences(
  data: Partial<UiPreferences> | null | undefined,
): UiPreferences {
  return {
    // 老后端不认识 theme 字段时返回 undefined，兜底为默认主题（天然向前兼容）
    language: data?.language === "en" || data?.language === "zh-Hans" || data?.language === "de" || data?.language === "es" ? data.language : "auto",
    theme: normalizeThemeId(data?.theme),
    theme_desktop: normalizeThemeOverride(data?.theme_desktop),
    theme_mobile: normalizeThemeOverride(data?.theme_mobile),
    sidebar: { ...DEFAULT_UI_PREFS.sidebar, ...data?.sidebar },
    scrim: { ...DEFAULT_UI_PREFS.scrim, ...data?.scrim },
    // order 必须兜住非数组：老后端不认识这个分组时返回的是 undefined，
    // 消费者（applyNavOrder）拿到的必须永远是可迭代的数组
    nav: {
      order: Array.isArray(data?.nav?.order) ? data.nav.order : [],
      hidden: Array.isArray(data?.nav?.hidden) ? data.nav.hidden : null,
    },
    home: { rows: Array.isArray(data?.home?.rows) ? data.home.rows : [] },
    poster_badges: normalizePosterBadges(data?.poster_badges),
    reels: { use_clips: data?.reels?.use_clips === true },
  };
}

/** 读取全站界面偏好（从未配置的页面返回默认值），存服务端、跨设备一致。 */
export async function fetchUiPreferences(init?: RequestInit): Promise<UiPreferences> {
  return normalizeUiPreferences(
    await unwrap(request<ApiEnvelope<Partial<UiPreferences>>>("/ui/preferences", init)),
  );
}

/** 整体覆盖式保存界面偏好，返回保存后的值。 */
export async function updateUiPreferences(prefs: UiPreferences): Promise<UiPreferences> {
  return normalizeUiPreferences(
    await unwrap(
      request<ApiEnvelope<Partial<UiPreferences>>>("/ui/preferences", {
        method: "PUT",
        body: JSON.stringify(prefs),
      }),
    ),
  );
}

// ---------------------------------------------------------------------------
// 插件网页（docs/design/plugin-web-pages.md）
// ---------------------------------------------------------------------------

/** 当前用户可见的插件网页与它们的侧边栏入口。失败时抛错，由调用方决定沿用上一份还是当作没有。 */
/** 已安装的网页主题（docs/design/theme-plugins.md §4.6）：设置页选择卡与加载器都认它。 */
export async function fetchThemes(locale?: AppLocale): Promise<CatalogTheme[]> {
  return unwrap(request<ApiEnvelope<CatalogTheme[]>>("/ui/themes", locale ? { headers: { "Accept-Language": locale } } : undefined));
}

export async function fetchPluginApps(): Promise<PluginApp[]> {
  return unwrap(request<ApiEnvelope<PluginApp[]>>("/ui/apps"));
}

/** 插件页面里没接住的报错：交给服务端写进系统日志（按插件 id 可查），失败不再管。 */
export async function reportPluginAppError(appId: string, message: string, detail: string): Promise<void> {
  try {
    await request(`/ui/apps/${encodeURIComponent(appId)}/errors`, {
      method: "POST",
      body: JSON.stringify({ message, detail }),
    });
  } catch {
    // 上报失败不影响页面
  }
}
