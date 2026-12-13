package io.movieclaw.androidtv.core.session

import io.movieclaw.core.i18n.AppLocale
import io.movieclaw.core.model.generated.LibraryItemView
import io.movieclaw.core.model.generated.LibrarySearchHit
import io.movieclaw.core.model.generated.LibrarySearchMatch
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SessionI18nTest {
    private val cjkRegex = Regex("[\\u3400-\\u9fff，。！？：；「」《》、]")

    @Test
    fun welcomeScenesLocalizeQuotesAndCreditsAcrossFourLanguages() {
        val scenes = WelcomeScene.all
        assertEquals(68, scenes.size)

        AppLocale.withLocale("zh-Hans") {
            assertEquals("毕竟，明天又是新的一天。", scenes.first().line)
            assertEquals("After all, tomorrow is another day.", scenes.first().original)
            assertEquals("《乱世佳人》1939", scenes.first().credit)
            assertEquals("《流浪地球》2019", scenes.last().credit)
            assertNull(scenes.last().original)
        }

        for (locale in listOf("en", "de", "es")) {
            AppLocale.withLocale(locale) {
                assertEquals("After all, tomorrow is another day.", scenes.first().line)
                assertNull(scenes.first().original)
                assertEquals("Gone with the Wind · 1939", scenes.first().credit)
                assertEquals("The Wandering Earth · 2019", scenes.last().credit)
                assertEquals("Wherever this leads human history,\nwe have chosen hope.", scenes.last().line)
                for (scene in scenes) {
                    assertNull("$locale scene ${scene.id} should not duplicate original subline", scene.original)
                    assertFalse("$locale scene ${scene.id} leaked CJK in line: ${scene.line}", cjkRegex.containsMatchIn(scene.line))
                    assertFalse("$locale scene ${scene.id} leaked CJK in credit: ${scene.credit}", cjkRegex.containsMatchIn(scene.credit))
                }
            }
        }
    }

    @Test
    fun searchSubtitlesAndSessionErrorsRenderInFourLocales() {
        val movieHit = LibrarySearchHit(
            item = LibraryItemView(mediaItemId = 1, title = "Interstellar", kind = "movie", year = 2014),
            match = LibrarySearchMatch(label = "title"),
        )
        val tvHit = LibrarySearchHit(
            item = LibraryItemView(mediaItemId = 2, title = "Dark", kind = "tv", year = 2017),
            match = LibrarySearchMatch(label = "title"),
        )

        val expectedMovie = mapOf(
            "zh-Hans" to "2014 · 电影",
            "en" to "2014 · Movie",
            "de" to "2014 · Film",
            "es" to "2014 · Película",
        )
        val expectedTv = mapOf(
            "zh-Hans" to "2017 · 剧集",
            "en" to "2017 · TV show",
            "de" to "2017 · Serie",
            "es" to "2017 · Serie",
        )

        for (locale in AppLocale.SUPPORTED) {
            AppLocale.withLocale(locale) {
                assertEquals(expectedMovie[locale], SearchResults.subtitle(movieHit))
                assertEquals(expectedTv[locale], SearchResults.subtitle(tvHit))
                val tooOld = AppModel.serverTooOld("0.20.0")
                assertTrue(tooOld.contains("0.20.0"))
                if (locale != "zh-Hans") {
                    assertFalse("$locale leaked CJK: $tooOld", cjkRegex.containsMatchIn(tooOld))
                    assertFalse("$locale leaked CJK: ${Pairing.EXPIRED}", cjkRegex.containsMatchIn(Pairing.EXPIRED))
                    assertFalse("$locale leaked CJK: ${Pairing.DENIED}", cjkRegex.containsMatchIn(Pairing.DENIED))
                }
            }
        }
    }
}
