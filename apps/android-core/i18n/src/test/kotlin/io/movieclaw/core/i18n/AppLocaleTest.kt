package io.movieclaw.core.i18n

import org.junit.Assert.assertEquals
import org.junit.Test
import java.util.Locale

class AppLocaleTest {
    @Test
    fun normalizeMapsSupportedAndUnsupportedTags() {
        assertEquals("zh-Hans", AppLocale.normalize("zh"))
        assertEquals("zh-Hans", AppLocale.normalize("zh-CN"))
        assertEquals("zh-Hans", AppLocale.normalize("zh_CN"))
        assertEquals("zh-Hans", AppLocale.normalize("zh-TW"))
        assertEquals("zh-Hans", AppLocale.normalize("zh-Hant-HK"))
        assertEquals("zh-Hans", AppLocale.normalize("zh-Hans"))
        assertEquals("en", AppLocale.normalize("en"))
        assertEquals("en", AppLocale.normalize("en-US"))
        assertEquals("en", AppLocale.normalize("en_GB"))
        assertEquals("de", AppLocale.normalize("de"))
        assertEquals("de", AppLocale.normalize("de-DE"))
        assertEquals("de", AppLocale.normalize("de_AT"))
        assertEquals("es", AppLocale.normalize("es"))
        assertEquals("es", AppLocale.normalize("es-ES"))
        assertEquals("es", AppLocale.normalize("es-419"))
        assertEquals("en", AppLocale.normalize("fr-FR"))
        assertEquals("en", AppLocale.normalize("ja-JP"))
        assertEquals("en", AppLocale.normalize("est"))
        assertEquals("en", AppLocale.normalize(""))
        assertEquals("en", AppLocale.normalize("   "))
        assertEquals("en", AppLocale.normalize(null))
    }

    @Test
    fun autonymsAndSeparatorsMatchGlossary() {
        assertEquals("简体中文", AppLocale.autonym("zh-CN")) // i18n-ignore
        assertEquals("English", AppLocale.autonym("en-US"))
        assertEquals("Deutsch", AppLocale.autonym("de-DE"))
        assertEquals("Español", AppLocale.autonym("es-ES"))
        assertEquals("、", AppLocale.listSeparatorFor("zh-Hans")) // i18n-ignore
        assertEquals(", ", AppLocale.listSeparatorFor("en"))
        assertEquals(", ", AppLocale.listSeparatorFor("de"))
        assertEquals(", ", AppLocale.listSeparatorFor("es"))
    }

    @Test
    fun withLocaleSwitchesAndRestoresCleanly() {
        val initial = AppLocale.current
        val initialJvm = Locale.getDefault()
        // Default test runner runs under zh-CN
        assertEquals("zh-Hans", initial)
        AppLocale.withLocale("de-DE") {
            assertEquals("de", AppLocale.current)
            assertEquals(Locale.GERMAN, AppLocale.javaLocale())
            assertEquals("A, B", AppLocale.joinList(listOf("A", "B")))
        }
        assertEquals(initial, AppLocale.current)
        assertEquals(initialJvm, Locale.getDefault())
    }

    @Test
    fun coreStringsRenderAllFourLocalesWithFallback() {
        assertEquals("服务器出错了（502）", CoreStrings.networkHttpError(502, "zh-Hans")) // i18n-ignore
        assertEquals("Server error (502)", CoreStrings.networkHttpError(502, "en"))
        assertEquals("Serverfehler (502)", CoreStrings.networkHttpError(502, "de"))
        assertEquals("Error del servidor (502)", CoreStrings.networkHttpError(502, "es"))
        // Unsupported language falls back to English
        assertEquals("Server error (502)", CoreStrings.networkHttpError(502, "fr-FR"))

        assertEquals("正在缓冲…", CoreStrings.playbackBusyBuffering("zh-Hans")) // i18n-ignore
        assertEquals("Buffering…", CoreStrings.playbackBusyBuffering("en"))
        assertEquals("Puffern …", CoreStrings.playbackBusyBuffering("de"))
        assertEquals("Cargando búfer…", CoreStrings.playbackBusyBuffering("es"))
    }
}
