import type { zhHans } from "./messages.ts";
import type { AppLocale } from "./negotiate.ts";

type Messages = typeof zhHans;

// 每种语言单独成包：四种加起来压缩后有 500 KB，而用户只用得到一种。
// 各语言的条目由 scripts/i18n/check.py 保证齐全，不需要再带一份中文兜底。
const catalogs: Record<AppLocale, () => Promise<{ default: unknown }>> = {
  "zh-Hans": () => import("./catalogs/zh-Hans.ts"),
  en: () => import("./catalogs/en.ts"),
  de: () => import("./catalogs/de.ts"),
  es: () => import("./catalogs/es.ts"),
};
const loaded: Partial<Record<AppLocale, Messages>> = {};
const pending: Partial<Record<AppLocale, Promise<void>>> = {};

/**
 * 下载一种语言的文字，下载过的直接可用。下载不到就隔一会儿再试，不报错：报错的话 React 会立刻
 * 重来，断网时一秒能发出上千个请求；一直等着，网络恢复后页面自己就好了。
 */
export function loadMessages(locale: AppLocale): Promise<void> {
  return (pending[locale] ??= download(locale));
}

async function download(locale: AppLocale) {
  for (let wait = 1_000; ; wait = Math.min(wait * 2, 30_000)) {
    try {
      loaded[locale] = (await catalogs[locale]()).default as Messages;
      return;
    } catch {
      await new Promise((resolve) => setTimeout(resolve, wait));
    }
  }
}

/** 正在用的语言由 LanguageProvider 保证已经下载；万一问到别的语言，用手头这种顶上，不让整页报错。 */
export function messagesFor(locale: AppLocale): Messages {
  return loaded[locale] ?? Object.values(loaded)[0];
}
