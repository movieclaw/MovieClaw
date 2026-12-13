package io.movieclaw.androidtv.i18n

import android.app.Application
import android.view.KeyEvent
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import com.sun.net.httpserver.HttpServer
import io.movieclaw.androidtv.AppGraph
import io.movieclaw.androidtv.R
import io.movieclaw.androidtv.core.session.AppModel
import io.movieclaw.androidtv.ui.LaunchArgs
import io.movieclaw.androidtv.ui.Responder
import io.movieclaw.androidtv.ui.TV_QUALIFIERS
import io.movieclaw.androidtv.ui.detail.ItemDetailScreen
import io.movieclaw.androidtv.ui.episodes
import io.movieclaw.androidtv.ui.focusedText
import io.movieclaw.androidtv.ui.library.LibraryWallScreen
import io.movieclaw.androidtv.ui.player.ConsentDialog
import io.movieclaw.androidtv.ui.player.PausedTitle
import io.movieclaw.androidtv.ui.player.QualityOfferCard
import io.movieclaw.androidtv.ui.player.TvDiagnosticsPanel
import io.movieclaw.androidtv.ui.press
import io.movieclaw.androidtv.ui.setTvContent
import io.movieclaw.androidtv.ui.shell.LocalRouter
import io.movieclaw.androidtv.ui.shell.MainShell
import io.movieclaw.androidtv.ui.shell.Router
import io.movieclaw.androidtv.ui.welcome.WelcomeRoot
import io.movieclaw.core.i18n.AppLocale
import io.movieclaw.core.model.generated.ActorView
import io.movieclaw.core.model.generated.AudioPlanView
import io.movieclaw.core.model.generated.FacetValueView
import io.movieclaw.core.model.generated.LibraryFacetsView
import io.movieclaw.core.model.generated.LibraryIndexEntryView
import io.movieclaw.core.model.generated.LibraryItemDetailView
import io.movieclaw.core.model.generated.LibraryItemView
import io.movieclaw.core.model.generated.LibraryStats
import io.movieclaw.core.model.generated.LibraryView
import io.movieclaw.core.model.generated.LocalMetaView
import io.movieclaw.core.model.generated.PlaybackDecisionView
import io.movieclaw.core.model.generated.PlaybackSessionView
import io.movieclaw.core.model.generated.SeasonEpisodesView
import io.movieclaw.core.model.generated.VideoPlanView
import io.movieclaw.core.network.OkHttpTransport
import io.movieclaw.core.network.ServerAddress
import io.movieclaw.core.network.generated.McApi
import io.movieclaw.core.playback.DiagnosticsReport
import io.movieclaw.core.playback.EngineReading
import io.movieclaw.core.playback.Phase
import io.movieclaw.core.playback.PlaybackLive
import io.movieclaw.core.playback.QualitySuggestion
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.net.InetSocketAddress
import java.util.TimeZone
import java.util.concurrent.CopyOnWriteArrayList

/**
 * End-to-end 4-language (`zh-Hans`, `en`, `de`, `es`) verification for Android TV:
 * - WelcomeScreen 4-locale rendering & D-pad `🌐` language picker dialog flow
 * - AccountsScreen ("Who's watching?") D-pad language switching, SharedPreferences persistence & Context wrapping
 * - PosterWall (`LibraryWallScreen`), `ItemDetailScreen`, and Player overlays across all 4 languages
 * - `AppGraph.http` `Accept-Language` and `X-MovieClaw-Timezone` HTTP headers against a live local HTTP server
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [34], qualifiers = TV_QUALIFIERS)
class TvI18nE2ETest {
    @get:Rule
    val rule = createAndroidComposeRule<ComponentActivity>()

    private val cjkRegex = Regex("[\\u3400-\\u9fff，。！？：；「」《》、]")

    @Before
    fun setUp() {
        val app = rule.activity.application
        TvLocale.setSystemLocaleForTest("zh-CN", app)
        TvLocale.setPreference(app, AppLocale.AUTO, recreateActivity = false)
    }

    @After
    fun tearDown() {
        val app = rule.activity.application
        TvLocale.setSystemLocaleForTest(null)
        TvLocale.setPreference(app, AppLocale.AUTO, recreateActivity = false)
        AppLocale.set(AppLocale.ZH_HANS, syncJvmDefault = true)
    }

    @Test
    fun welcomeScreenRendersFourLanguagesAndSwitchesViaDpadGlobeDialog() {
        rule.setTvContent(emptyMap()) {
            WelcomeRoot(AppModel.Phase.NeedsServer)
        }
        rule.mainClock.advanceTimeBy(600)
        rule.waitForIdle()

        // Default system locale is zh-CN -> primary CTA is "连接服务器" and top-right globe button shows "简体中文"
        assertEquals("连接服务器", rule.focusedText())
        rule.onNodeWithTag("welcome_language_button").assertIsDisplayed()

        // Press D-pad Up -> focus moves to the top-right 🌐 button; press OK/Center -> opens LanguagePickerDialog
        rule.press(KeyEvent.KEYCODE_DPAD_UP)
        assertEquals("简体中文", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        rule.onNodeWithTag("language_picker_dialog").assertIsDisplayed()
        assertEquals("跟随系统 · 简体中文", rule.focusedText())

        // Navigate Down twice (auto -> zh-Hans -> en) and press Center to switch to English
        rule.press(KeyEvent.KEYCODE_DPAD_DOWN)
        assertEquals("简体中文", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_DOWN)
        assertEquals("English", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)

        assertEquals(AppLocale.EN, AppLocale.current)
        assertEquals(AppLocale.EN, TvLocale.readStoredPreference(rule.activity))
        rule.onNodeWithText("Connect to server").assertIsDisplayed()

        // Switch via D-pad to Deutsch
        if (rule.focusedText() != "English") rule.press(KeyEvent.KEYCODE_DPAD_UP)
        assertEquals("English", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals("English", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_DOWN)
        assertEquals("Deutsch", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals(AppLocale.DE, AppLocale.current)
        rule.onNodeWithText("Mit Server verbinden").assertIsDisplayed()

        // Switch via D-pad to Español (Globe button still holds focus or reachable via Up)
        if (rule.focusedText() != "Deutsch") rule.press(KeyEvent.KEYCODE_DPAD_UP)
        assertEquals("Deutsch", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals("Deutsch", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_DOWN)
        assertEquals("Español", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals(AppLocale.ES, AppLocale.current)
        assertEquals(AppLocale.ES, TvLocale.readStoredPreference(rule.activity))
        rule.onNodeWithText("Conectar al servidor").assertIsDisplayed()
    }

    @Test
    fun accountsScreenSwitchesLanguagesViaDpadPersistsAndWrapsAndroidResources() {
        rule.setTvContent(
            mapOf(
                "/libraries" to listOf(LibraryView(id = 1, name = "Movies", kind = "movie", viewerAccess = true)),
            ),
        ) {
            MainShell(LaunchArgs(tab = "account"))
        }
        rule.mainClock.advanceTimeBy(1_000)
        rule.waitForIdle()

        rule.onNodeWithText("谁在看？").assertIsDisplayed()
        rule.onNodeWithText("添加账号").assertIsDisplayed()
        rule.onNodeWithText("语言：跟随系统").assertIsDisplayed()

        // D-pad Down from profile tile -> lands on "关于", D-pad Right -> lands on "语言：跟随系统"
        rule.press(KeyEvent.KEYCODE_DPAD_DOWN)
        assertEquals("关于", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_RIGHT)
        assertEquals("语言：跟随系统", rule.focusedText())

        // Open LanguagePickerDialog and pick Deutsch via D-pad (auto -> zh-Hans -> en -> de)
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        rule.onNodeWithTag("language_picker_dialog").assertIsDisplayed()
        assertEquals("跟随系统 · 简体中文", rule.focusedText())
        repeat(3) { rule.press(KeyEvent.KEYCODE_DPAD_DOWN) }
        assertEquals("Deutsch", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)

        // Stays on AccountsScreen, live-recomposed in German
        assertEquals(AppLocale.DE, AppLocale.current)
        assertEquals(AppLocale.DE, TvLocale.readStoredPreference(rule.activity))
        rule.onNodeWithText("Wer schaut gerade?").assertIsDisplayed()
        rule.onNodeWithText("Konto hinzufügen").assertIsDisplayed()
        rule.onNodeWithText("Sprache: Deutsch").assertIsDisplayed()
        rule.onNodeWithText("Vorschau automatisch abspielen: Aus").assertIsDisplayed()
        rule.onNodeWithText("Nach Updates suchen").assertIsDisplayed()
        rule.onNodeWithText("Abmelden").assertIsDisplayed()

        // Verify Android XML resources via TvLocale.wrapContext across all 4 locales + Follow system normalization
        val expectedDreamLabels = mapOf(
            AppLocale.ZH_HANS to "MovieClaw 海报墙",
            AppLocale.EN to "MovieClaw Poster Wall",
            AppLocale.DE to "MovieClaw-Posterwand",
            AppLocale.ES to "Muro de pósters de MovieClaw",
        )
        for ((loc, expectedDream) in expectedDreamLabels) {
            rule.runOnUiThread { TvLocale.setPreference(rule.activity, loc, recreateActivity = false) }
            rule.waitForIdle()
            val wrapped = TvLocale.wrapContext(rule.activity)
            assertEquals(expectedDream, wrapped.getString(R.string.dream_library))
        }

        // Simulate French OS locale with "auto" preference -> normalizes to English
        rule.runOnUiThread {
            TvLocale.setSystemLocaleForTest("fr-FR", rule.activity)
            TvLocale.setPreference(rule.activity, AppLocale.AUTO, recreateActivity = false)
        }
        rule.waitForIdle()
        assertEquals(AppLocale.EN, AppLocale.current)
        rule.onNodeWithText("Who's watching?").assertIsDisplayed()
        rule.onNodeWithText("Language: Follow system").assertIsDisplayed()
    }

    @Test
    fun posterWallDetailAndPlayerOverlaysRenderCleanlyInAllFourLocales() {
        val wallItems = listOf(
            LibraryItemView(mediaItemId = 101, libraryId = 1, title = "Blade Runner", year = 1982),
            LibraryItemView(mediaItemId = 102, libraryId = 1, title = "Arrival", year = 2016),
        )
        val facets = LibraryFacetsView(
            total = 2,
            genres = listOf(FacetValueView(value = "1", label = "Sci-Fi", count = 2)),
            decades = listOf(FacetValueView(value = "1980s", label = "1980s", count = 1)),
            resolutions = listOf(FacetValueView(value = "2160p", label = "2160p", count = 2)),
        )
        val ratingIndex = listOf(
            LibraryIndexEntryView(initial = "9+", count = 1, offset = 0),
            LibraryIndexEntryView(initial = "更低", count = 1, offset = 1),
            LibraryIndexEntryView(initial = "未评分", count = 0, offset = 2),
        )
        val detail = LibraryItemDetailView(
            mediaItemId = 7,
            kind = "tv",
            title = "Dark",
            year = 2017,
            seasons = listOf(1, 2),
            localMeta = LocalMetaView(
                directors = listOf("Baran bo Odar"),
                actors = listOf(ActorView(name = "Louis Hofmann", role = "Jonas")),
            ),
        )
        val offer = QualitySuggestion.Offer(maxHeight = 1080, measuredBps = 4_000_000.0, requiredBps = 20_000_000.0)
        val consent = PlaybackDecisionView(
            outcome = "consent_required",
            tier = 3,
            reason = "HEVC 10-bit software decode required",
            costHint = "High CPU load on NAS",
            canSelfEnable = true,
        )

        val expectedByLocale = listOf(
            Quad(
                locale = AppLocale.ZH_HANS,
                sortBtn = "排序与筛选 · 最近添加",
                playBtn = "播放 第 1 季第 1 集",
                castTitle = "演职员",
                paused = "已暂停",
                consentBtn = "开启并播放",
                diagTitle = "播放诊断",
            ),
            Quad(
                locale = AppLocale.EN,
                sortBtn = "Sort & filter · Recently added",
                playBtn = "Play S1 E1",
                castTitle = "Cast & crew",
                paused = "Paused",
                consentBtn = "Enable and play",
                diagTitle = "Playback diagnostics",
            ),
            Quad(
                locale = AppLocale.DE,
                sortBtn = "Sortieren & Filtern · Kürzlich hinzugefügt",
                playBtn = "Abspielen S1 F1",
                castTitle = "Besetzung & Crew",
                paused = "Pausiert",
                consentBtn = "Aktivieren und abspielen",
                diagTitle = "Wiedergabediagnose",
            ),
            Quad(
                locale = AppLocale.ES,
                sortBtn = "Ordenar y filtrar · Añadidas recientemente",
                playBtn = "Reproducir T1 E1",
                castTitle = "Reparto y equipo",
                paused = "En pausa",
                consentBtn = "Activar y reproducir",
                diagTitle = "Diagnóstico de reproducción",
            ),
        )

        val router = Router()
        var mode = androidx.compose.runtime.mutableStateOf("wall")
        rule.setTvContent(
            mapOf(
                "/libraries" to listOf(LibraryView(id = 1, name = "Sci-Fi", kind = "movie", viewerAccess = true, stats = LibraryStats(itemCount = 2))),
                "/libraries/1/items" to Responder { wallItems },
                "/libraries/1/items/facets" to Responder { facets },
                "/ui/v1/libraries/1/items/index" to Responder { ratingIndex },
                "/libraries/1/items/7" to detail,
                "/libraries/1/items/7/episodes" to SeasonEpisodesView(1, listOf(io.movieclaw.core.model.generated.EpisodeView(episodeNumber = 1, name = "Secrets", owned = true)), resumeEpisode = 1),
            ),
        ) {
            CompositionLocalProvider(LocalRouter provides router) {
                when (mode.value) {
                    "wall" -> LibraryWallScreen(1)
                    "detail" -> ItemDetailScreen(1, 7)
                    "consent" -> {
                        val focus2 = remember { FocusRequester() }
                        ConsentDialog(consent, grant = {}, cancel = {}, primaryFocus = focus2)
                    }
                    else -> {
                        val focus1 = remember { FocusRequester() }
                        val reportSections = sampleDiagnostics()
                        Box(Modifier.fillMaxSize()) {
                            PausedTitle("Dark", "S1 E1", Modifier.align(Alignment.TopStart))
                            TvDiagnosticsPanel(reportSections, Modifier.align(Alignment.TopEnd))
                            QualityOfferCard(offer, onAccept = {}, onDismiss = {}, acceptFocus = focus1, modifier = Modifier.align(Alignment.BottomEnd))
                        }
                    }
                }
            }
        }

        for (item in expectedByLocale) {
            rule.runOnUiThread {
                TvLocale.setPreference(rule.activity, item.locale, recreateActivity = false)
                mode.value = "wall"
            }
            rule.mainClock.advanceTimeBy(800)
            rule.waitForIdle()
            rule.onNodeWithText(item.sortBtn).assertIsDisplayed()

            rule.runOnUiThread { mode.value = "detail" }
            rule.mainClock.advanceTimeBy(800)
            rule.waitForIdle()
            rule.onNodeWithText(item.playBtn).assertIsDisplayed()
            rule.onNodeWithText(item.castTitle).assertExists()
            // Scroll down via D-pad (Hero -> Episodes -> Cast & crew) so Cast & crew is visible on screen
            rule.press(KeyEvent.KEYCODE_DPAD_DOWN, settleMs = 800)
            rule.press(KeyEvent.KEYCODE_DPAD_DOWN, settleMs = 800)
            rule.onNodeWithText(item.castTitle).assertIsDisplayed()

            rule.runOnUiThread { mode.value = "player" }
            rule.mainClock.advanceTimeBy(400)
            rule.waitForIdle()
            rule.onNodeWithText(item.paused).assertIsDisplayed()
            rule.onNodeWithText(item.diagTitle).assertIsDisplayed()

            rule.runOnUiThread { mode.value = "consent" }
            rule.mainClock.advanceTimeBy(400)
            rule.waitForIdle()
            rule.onNodeWithText(item.consentBtn).assertIsDisplayed()

            if (item.locale != AppLocale.ZH_HANS) {
                val diagLines = sampleDiagnostics().flatMap { sec -> listOfNotNull(sec.title) + sec.lines.map { it.text } }
                for (line in diagLines) {
                    assertFalse("${item.locale} diagnostics leaked CJK: $line", cjkRegex.containsMatchIn(line))
                }
            }
        }
    }

    @Test
    fun appGraphHttpInjectsLiveAcceptLanguageAndTimezoneHeaders() {
        val captured = CopyOnWriteArrayList<Pair<String?, String?>>()
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/api/v1/auth/bootstrap") { exchange ->
            val acceptLang = exchange.requestHeaders.getFirst("Accept-Language")
            val tz = exchange.requestHeaders.getFirst("X-MovieClaw-Timezone")
            captured += acceptLang to tz
            val body = """{"success":true,"code":"OK","message":"ok","data":{"initialized":true}}""".toByteArray()
            exchange.responseHeaders.add("Content-Type", "application/json")
            exchange.sendResponseHeaders(200, body.size.toLong())
            exchange.responseBody.use { it.write(body) }
        }
        server.start()
        try {
            val app = rule.activity.application
            val graph = AppGraph(app)
            val address = ServerAddress.parse("http://127.0.0.1:${server.address.port}")!!
            val api = McApi(OkHttpTransport(address.apiBase, graph.http))
            val expectedTz = TimeZone.getDefault().id

            for (locale in AppLocale.SUPPORTED) {
                TvLocale.setPreference(app, locale, recreateActivity = false)
                runBlocking {
                    assertTrue(api.authBootstrapStatus().initialized)
                }
            }

            assertEquals(4, captured.size)
            assertEquals(AppLocale.SUPPORTED, captured.map { it.first })
            assertTrue(captured.all { it.second == expectedTz && !it.second.isNullOrBlank() })
        } finally {
            server.stop(0)
        }
    }

    private fun sampleDiagnostics() = DiagnosticsReport.build(
        session = PlaybackSessionView(
            sessionId = "s-test",
            decision = PlaybackDecisionView(tier = 1, video = VideoPlanView(action = "copy"), audio = AudioPlanView(action = "copy")),
        ),
        server = null,
        engine = EngineReading(engine = "ExoPlayer", details = emptyList(), bitrateBps = 8_000_000, bufferedSeconds = 12.0, positionSeconds = 60.0),
        live = PlaybackLive(phase = Phase.Playing, paused = false, activeSessionId = "s-test", playsOriginalFile = true, currentAudio = null),
    )

    private data class Quad(
        val locale: String,
        val sortBtn: String,
        val playBtn: String,
        val castTitle: String,
        val paused: String,
        val consentBtn: String,
        val diagTitle: String,
    )
}
