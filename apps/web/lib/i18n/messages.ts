import zhHans from "./catalogs/zh-Hans.ts";
import en from "./catalogs/en.ts";
import de from "./catalogs/de.ts";
import es from "./catalogs/es.ts";
import type { AppLocale } from "./negotiate.ts";

// 服务端与测试用：四种语言一次全有。浏览器里换成 messages.client.ts，只下载正在用的一种
// （package.json 的 imports 按运行环境选择），两边的导出要保持一致。
export { zhHans };

// Merge by leaf, keeping the Chinese source as a migration fallback.
function merge(source: Record<string, unknown>, translated: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(source).map(([key, value]) => [key,
    typeof value === "object" && value !== null
      ? merge(value as Record<string, unknown>, (translated[key] ?? {}) as Record<string, unknown>)
      : translated[key] ?? value,
  ]));
}

const english = merge(zhHans, en) as typeof zhHans;
// German and Spanish fall back to English (then Chinese) for any key not yet translated.
const german = merge(english, de) as typeof zhHans;
const spanish = merge(english, es) as typeof zhHans;

export function messagesFor(locale: AppLocale) {
  if (locale === "zh-Hans") return zhHans;
  if (locale === "de") return german;
  if (locale === "es") return spanish;
  return english;
}

const ready = Promise.resolve();
/** 与浏览器端同名：那边要先下载，这里随时都有。 */
export const loadMessages: (locale: AppLocale) => Promise<void> = () => ready;

declare module "next-intl" {
  interface AppConfig {
    Locale: AppLocale;
    Messages: typeof zhHans;
  }
}
