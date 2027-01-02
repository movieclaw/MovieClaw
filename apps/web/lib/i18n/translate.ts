import { createTranslator } from "next-intl";
import { messagesFor } from "#i18n-messages";
import { requestLocale, type AppLocale } from "./negotiate.ts";

export const APP_FORMATS = { number: { elapsedSeconds: { useGrouping: false, minimumFractionDigits: 1, maximumFractionDigits: 1 }, oneDecimal: { minimumFractionDigits: 1, maximumFractionDigits: 1 } } };

const create = (locale: AppLocale) => createTranslator({
  locale, messages: messagesFor(locale), formats: APP_FORMATS,
});
// 按文字包和语言两级缓存：浏览器里问到没下载的语言会用手头这种顶上，两种语言的复数规则不能混用同一个
const translators = new WeakMap<object, Partial<Record<AppLocale, ReturnType<typeof create>>>>();

export function appTranslator(locale: AppLocale = requestLocale() ?? "zh-Hans") {
  const messages = messagesFor(locale);
  let byLocale = translators.get(messages);
  if (!byLocale) translators.set(messages, (byLocale = {}));
  return (byLocale[locale] ??= create(locale));
}

export type AppMessageKey = Parameters<ReturnType<typeof appTranslator>>[0];
