import zhDownload from "../../locales/zh-Hans/download.json" with { type: "json" };
import enDownload from "../../locales/en/download.json" with { type: "json" };
import zhSearch from "../../locales/zh-Hans/search.json" with { type: "json" };
import enSearch from "../../locales/en/search.json" with { type: "json" };
import zhPlayer from "../../locales/zh-Hans/player.json" with { type: "json" };
import enPlayer from "../../locales/en/player.json" with { type: "json" };
import zhMedia from "../../locales/zh-Hans/media.json" with { type: "json" };
import enMedia from "../../locales/en/media.json" with { type: "json" };
import zhLibrary from "../../locales/zh-Hans/library.json" with { type: "json" };
import enLibrary from "../../locales/en/library.json" with { type: "json" };
import zhSubscription from "../../locales/zh-Hans/subscription.json" with { type: "json" };
import enSubscription from "../../locales/en/subscription.json" with { type: "json" };
import zhAuth from "../../locales/zh-Hans/auth.json" with { type: "json" };
import enAuth from "../../locales/en/auth.json" with { type: "json" };
import zhSetup from "../../locales/zh-Hans/setup.json" with { type: "json" };
import enSetup from "../../locales/en/setup.json" with { type: "json" };
import zhCommon from "../../locales/zh-Hans/common.json" with { type: "json" };
import enCommon from "../../locales/en/common.json" with { type: "json" };
import zhSettings from "../../locales/zh-Hans/settings.json" with { type: "json" };
import enSettings from "../../locales/en/settings.json" with { type: "json" };
import zhUnits from "../../locales/zh-Hans/units.json" with { type: "json" };
import enUnits from "../../locales/en/units.json" with { type: "json" };
import zhHome from "../../locales/zh-Hans/home.json" with { type: "json" };
import enHome from "../../locales/en/home.json" with { type: "json" };
import zhNav from "../../locales/zh-Hans/nav.json" with { type: "json" };
import enNav from "../../locales/en/nav.json" with { type: "json" };
import zhAgent from "../../locales/zh-Hans/agent.json" with { type: "json" };
import enAgent from "../../locales/en/agent.json" with { type: "json" };
import zhNotify from "../../locales/zh-Hans/notify.json" with { type: "json" };
import enNotify from "../../locales/en/notify.json" with { type: "json" };
import zhErrors from "../../locales/zh-Hans/errors.json" with { type: "json" };
import enErrors from "../../locales/en/errors.json" with { type: "json" };
import zhActivity from "../../locales/zh-Hans/activity.json" with { type: "json" };
import enActivity from "../../locales/en/activity.json" with { type: "json" };
import deDownload from "../../locales/de/download.json" with { type: "json" };
import deSearch from "../../locales/de/search.json" with { type: "json" };
import dePlayer from "../../locales/de/player.json" with { type: "json" };
import deMedia from "../../locales/de/media.json" with { type: "json" };
import deLibrary from "../../locales/de/library.json" with { type: "json" };
import deSubscription from "../../locales/de/subscription.json" with { type: "json" };
import deAuth from "../../locales/de/auth.json" with { type: "json" };
import deSetup from "../../locales/de/setup.json" with { type: "json" };
import deCommon from "../../locales/de/common.json" with { type: "json" };
import deSettings from "../../locales/de/settings.json" with { type: "json" };
import deUnits from "../../locales/de/units.json" with { type: "json" };
import deHome from "../../locales/de/home.json" with { type: "json" };
import deNav from "../../locales/de/nav.json" with { type: "json" };
import deAgent from "../../locales/de/agent.json" with { type: "json" };
import deNotify from "../../locales/de/notify.json" with { type: "json" };
import deErrors from "../../locales/de/errors.json" with { type: "json" };
import deActivity from "../../locales/de/activity.json" with { type: "json" };
import esDownload from "../../locales/es/download.json" with { type: "json" };
import esSearch from "../../locales/es/search.json" with { type: "json" };
import esPlayer from "../../locales/es/player.json" with { type: "json" };
import esMedia from "../../locales/es/media.json" with { type: "json" };
import esLibrary from "../../locales/es/library.json" with { type: "json" };
import esSubscription from "../../locales/es/subscription.json" with { type: "json" };
import esAuth from "../../locales/es/auth.json" with { type: "json" };
import esSetup from "../../locales/es/setup.json" with { type: "json" };
import esCommon from "../../locales/es/common.json" with { type: "json" };
import esSettings from "../../locales/es/settings.json" with { type: "json" };
import esUnits from "../../locales/es/units.json" with { type: "json" };
import esHome from "../../locales/es/home.json" with { type: "json" };
import esNav from "../../locales/es/nav.json" with { type: "json" };
import esAgent from "../../locales/es/agent.json" with { type: "json" };
import esNotify from "../../locales/es/notify.json" with { type: "json" };
import esErrors from "../../locales/es/errors.json" with { type: "json" };
import esActivity from "../../locales/es/activity.json" with { type: "json" };
import type { AppLocale } from "./negotiate.ts";

export const zhHans = { download: zhDownload, player: zhPlayer, media: zhMedia, library: zhLibrary, subscription: zhSubscription, auth: zhAuth, setup: zhSetup, common: zhCommon, settings: zhSettings, units: zhUnits, home: zhHome, nav: zhNav, search: zhSearch, agent: zhAgent, notify: zhNotify, errors: zhErrors, activity: zhActivity };
const en = { download: enDownload, player: enPlayer, media: enMedia, library: enLibrary, subscription: enSubscription, auth: enAuth, setup: enSetup, common: enCommon, settings: enSettings, units: enUnits, home: enHome, nav: enNav, search: enSearch, agent: enAgent, notify: enNotify, errors: enErrors, activity: enActivity };

// Merge by leaf, keeping the Chinese source as a migration fallback.
function merge(source: Record<string, unknown>, translated: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(source).map(([key, value]) => [key,
    typeof value === "object" && value !== null
      ? merge(value as Record<string, unknown>, (translated[key] ?? {}) as Record<string, unknown>)
      : translated[key] ?? value,
  ]));
}

const de = { download: deDownload, search: deSearch, player: dePlayer, media: deMedia, library: deLibrary, subscription: deSubscription, auth: deAuth, setup: deSetup, common: deCommon, settings: deSettings, units: deUnits, home: deHome, nav: deNav, agent: deAgent, notify: deNotify, errors: deErrors, activity: deActivity };
const es = { download: esDownload, search: esSearch, player: esPlayer, media: esMedia, library: esLibrary, subscription: esSubscription, auth: esAuth, setup: esSetup, common: esCommon, settings: esSettings, units: esUnits, home: esHome, nav: esNav, agent: esAgent, notify: esNotify, errors: esErrors, activity: esActivity };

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

declare module "next-intl" {
  interface AppConfig {
    Locale: AppLocale;
    Messages: typeof zhHans;
  }
}
