"use client";

import { createContext, use, useCallback, useContext, useEffect, useRef, useState } from "react";
import { NextIntlClientProvider } from "next-intl";
import { useRouter } from "next/navigation";

import { loadMessages, messagesFor } from "#i18n-messages";

import { APP_FORMATS } from "./translate";
import { writeLanguageCookie, type AppLocale, type LanguagePreference } from "./negotiate";

const LanguageContext = createContext<{
  browserLocale: AppLocale;
  setLanguage: (language: LanguagePreference) => void;
} | null>(null);

export function LanguageProvider({ locale: initialLocale, browserLocale, children }: {
  locale: AppLocale;
  browserLocale: AppLocale;
  children: React.ReactNode;
}) {
  // 浏览器里等这一种语言的文字到齐才接管页面，这期间显示的是服务端渲染好的内容
  use(loadMessages(initialLocale));
  const [locale, setLocale] = useState(initialLocale);
  /** 正在换过去、文字还没下载完的语言 */
  const switching = useRef<AppLocale | null>(null);
  const [timeZone, setTimeZone] = useState("UTC");
  const router = useRouter();
  const [debugMessages, setDebugMessages] = useState<ReturnType<typeof messagesFor> | null>(null);
  useEffect(() => {
    setTimeZone(Intl.DateTimeFormat().resolvedOptions().timeZone);
    if (process.env.NODE_ENV === "development") {
      void import("./pseudo").then(async ({ pseudoEnabled, pseudoMessages }) => {
        if (pseudoEnabled(process.env.NODE_ENV, window.location.search)) {
          await loadMessages("en");
          setDebugMessages(pseudoMessages(messagesFor("en")));
        }
      });
    }
  }, []);
  const effectiveLocale = debugMessages ? "en" : locale;
  useEffect(() => { document.documentElement.lang = effectiveLocale; }, [effectiveLocale]);
  const messages = debugMessages ?? messagesFor(locale);
  useEffect(() => setLocale(initialLocale), [initialLocale]);
  const setLanguage = useCallback((language: LanguagePreference) => {
    const next = language === "auto" ? browserLocale : language;
    writeLanguageCookie(language);
    // 每次打开页面拿到账号偏好都会走到这里，多半就是正在用的语言，不必让服务端重出一遍页面
    if (next === (switching.current ?? document.documentElement.lang)) return;
    switching.current = next;
    // 先下载再切换，切换本身仍是一次到位。下载不到时保持现在的语言，网络恢复后自己换过去
    void loadMessages(next).then(() => {
      if (switching.current !== next) return;
      switching.current = null;
      document.documentElement.lang = next;
      setLocale(next);
      router.refresh();
    });
  }, [browserLocale, router]);

  return (
    <LanguageContext.Provider value={{ browserLocale, setLanguage }}>
      <NextIntlClientProvider locale={effectiveLocale} messages={messages} formats={APP_FORMATS} timeZone={timeZone}>
        {children}
      </NextIntlClientProvider>
    </LanguageContext.Provider>
  );
}

export function useLanguage() {
  const value = useContext(LanguageContext);
  if (!value) throw new Error("LanguageProvider is required");
  return value;
}
