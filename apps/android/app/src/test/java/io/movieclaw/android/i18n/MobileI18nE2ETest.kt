package io.movieclaw.android.i18n

import android.app.Application
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.Text
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import io.movieclaw.android.R
import io.movieclaw.android.core.designsystem.MovieClawTheme
import io.movieclaw.android.core.network.friendlyMessage
import io.movieclaw.core.i18n.AppLocale
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import retrofit2.HttpException
import retrofit2.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import java.util.TimeZone

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [34])
class MobileI18nE2ETest {

    @get:Rule
    val composeRule = createAndroidComposeRule<ComponentActivity>()

    @After
    fun tearDown() {
        val app = RuntimeEnvironment.getApplication()
        PhoneLocale.setSystemLocaleForTest(null, app)
        PhoneLocale.setPreference(app, AppLocale.AUTO, recreateActivity = false)
        AppLocale.set(AppLocale.ZH_HANS, syncJvmDefault = true)
    }

    @Test
    fun localeNormalizationAndWrappedAndroidXmlResourcesWorkAcrossAllFourLanguages() {
        val app = RuntimeEnvironment.getApplication()
        assertEquals("zh-Hans", AppLocale.normalize("zh-CN"))
        assertEquals("zh-Hans", AppLocale.normalize("zh-Hant-TW"))
        assertEquals("en", AppLocale.normalize("en-GB"))
        assertEquals("de", AppLocale.normalize("de-AT"))
        assertEquals("es", AppLocale.normalize("es-419"))
        assertEquals("en", AppLocale.normalize("fr-FR"))

        val expectations = listOf(
            "zh-Hans" to "语言", // i18n-ignore: test assertion
            "en" to "Language",
            "de" to "Sprache",
            "es" to "Idioma",
        )
        for ((tag, expectedTitle) in expectations) {
            PhoneLocale.setPreference(app, tag, recreateActivity = false)
            val wrapped = PhoneLocale.wrapContext(app)
            assertEquals(tag, AppLocale.current)
            assertEquals(expectedTitle, MobileStrings.languageTitle())
            assertEquals(expectedTitle, wrapped.getString(R.string.language_title))
        }

        // Unsupported OS locale with AUTO preference falls back to English
        PhoneLocale.setSystemLocaleForTest("fr-FR", app)
        PhoneLocale.setPreference(app, AppLocale.AUTO, recreateActivity = false)
        val frWrapped = PhoneLocale.wrapContext(app)
        assertEquals("en", AppLocale.current)
        assertEquals("Language", frWrapped.getString(R.string.language_title))
        assertEquals("Follow system · English", PhoneLocale.followSystemOptionLabel(app))
    }

    @Test
    fun interactiveComposeLanguagePickerSwitchesLiveAcrossZhEnDeEs() {
        val app = RuntimeEnvironment.getApplication()
        PhoneLocale.setPreference(app, AppLocale.ZH_HANS, recreateActivity = false)

        composeRule.setContent {
            val activeLocale by AppLocale.flow.collectAsState()
            CompositionLocalProvider(LocalAppLocale provides activeLocale) {
                key(activeLocale) {
                    MovieClawTheme {
                        Column {
                            LanguagePickerPill()
                            Text(
                                text = MobileStrings.languageTitle(activeLocale),
                                modifier = Modifier.testTag("sample-title"),
                            )
                        }
                    }
                }
            }
        }

        composeRule.onNodeWithTag("sample-title").assertTextEquals("语言") // i18n-ignore

        // Switch to Español via UI dialog
        composeRule.onNodeWithTag("language-picker-pill").performClick()
        composeRule.onNodeWithTag("language-option-es").performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithTag("sample-title").assertTextEquals("Idioma")
        assertEquals("es", PhoneLocale.readStoredPreference(app))

        // Switch to Deutsch via UI dialog
        composeRule.onNodeWithTag("language-picker-pill").performClick()
        composeRule.onNodeWithTag("language-option-de").performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithTag("sample-title").assertTextEquals("Sprache")
        assertEquals("de", PhoneLocale.readStoredPreference(app))

        // Switch to English via UI dialog
        composeRule.onNodeWithTag("language-picker-pill").performClick()
        composeRule.onNodeWithTag("language-option-en").performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithTag("sample-title").assertTextEquals("Language")
        composeRule.onNodeWithText("English").assertExists()
    }

    @Test
    fun httpInterceptorSendsAcceptLanguageAndFriendlyMessageSurfacesServerLocalizedErrors() = runBlocking {
        val server = MockWebServer()
        server.start()
        try {
            val client = OkHttpClient.Builder()
                .addInterceptor { chain ->
                    val b = chain.request().newBuilder()
                    if (chain.request().header("Accept-Language") == null) {
                        b.header("Accept-Language", AppLocale.current)
                    }
                    if (chain.request().header("X-MovieClaw-Timezone") == null) {
                        b.header("X-MovieClaw-Timezone", TimeZone.getDefault().id)
                    }
                    chain.proceed(b.build())
                }
                .build()

            for (lang in listOf("es", "de", "en", "zh-Hans")) {
                AppLocale.withLocale(lang) {
                    server.enqueue(MockResponse().setResponseCode(200).setBody("""{"success":true}"""))
                    client.newCall(Request.Builder().url(server.url("/api/v1/auth/me")).build()).execute().close()
                    val recorded = server.takeRequest()
                    assertEquals(lang, recorded.getHeader("Accept-Language"))
                    assertNotNull(recorded.getHeader("X-MovieClaw-Timezone"))
                }
            }

            // Verify friendlyMessage extracts non-2xx localized server error body instead of generic HTTP code
            AppLocale.withLocale("es") {
                val errBody = """{"code":"BAD_REQUEST","message_key":"errors.auth.wrongPassword","message":"Nombre de usuario o contraseña incorrectos"}"""
                    .toResponseBody("application/json".toMediaType())
                val httpEx = HttpException(Response.error<Any>(401, errBody))
                assertEquals("Nombre de usuario o contraseña incorrectos", friendlyMessage(httpEx))

                val emptyBody = "".toResponseBody("text/plain".toMediaType())
                val fallbackMsg = friendlyMessage(HttpException(Response.error<Any>(503, emptyBody)))
                assertFalse("Fallback Spanish HTTP error must not contain Chinese: $fallbackMsg", Regex("[\\u3400-\\u9fff]").containsMatchIn(fallbackMsg))
                assertTrue(fallbackMsg.contains("503"))
            }
        } finally {
            server.shutdown()
        }
    }
}
