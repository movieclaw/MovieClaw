package io.movieclaw.androidtv.ui.accounts

import android.app.Application
import android.content.Intent
import android.media.AudioManager
import androidx.activity.ComponentActivity
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performSemanticsAction
import androidx.media3.common.C
import io.movieclaw.androidtv.AppGraph
import io.movieclaw.androidtv.ui.TV_QUALIFIERS
import io.movieclaw.androidtv.ui.setTvContent
import io.movieclaw.androidtv.ui.shell.LocalRouter
import io.movieclaw.androidtv.ui.shell.Router
import io.movieclaw.core.playback.HdmiPassthrough
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/**
 * 账号页「强制 HDMI 透传」开关（#1370）：
 * - 现代 Android TV（API >= 29）默认不显示；
 * - 旧固件（API < 29）未通过粘性广播报出透传编码时显示，默认关、按设备记住；
 * - 旧固件已正常报出 HDMI 透传编码时不显示。
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [34], qualifiers = TV_QUALIFIERS)
class ForceHdmiPassthroughTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()

    @Test
    fun hiddenOnModernTvByDefault() {
        val env = rule.setTvContent(emptyMap()) {
            CompositionLocalProvider(LocalRouter provides Router()) { AccountsScreen() }
        }
        rule.waitForIdle()
        assertFalse(env.graph.showForceHdmiPassthrough)
        assertFalse(env.graph.forceHdmiPassthrough)
        rule.onNodeWithText("强制 HDMI 透传：关").assertDoesNotExist()
        rule.onNodeWithText("强制 HDMI 透传：开").assertDoesNotExist()
    }

    @Test
    @Config(sdk = [25])
    fun shownOnLegacyUnreportedBoxTogglesAndPersists() {
        val env = rule.setTvContent(emptyMap()) {
            CompositionLocalProvider(LocalRouter provides Router()) { AccountsScreen() }
        }
        rule.waitForIdle()
        assertTrue(env.graph.showForceHdmiPassthrough)
        assertFalse(env.graph.forceHdmiPassthrough)

        rule.onNodeWithText("强制 HDMI 透传：关").performSemanticsAction(SemanticsActions.OnClick)
        rule.waitForIdle()
        assertTrue(env.graph.forceHdmiPassthrough)
        assertEquals("on", env.graph.store.string(HdmiPassthrough.PREF_KEY))
        rule.onNodeWithText("强制 HDMI 透传：开").assertExists()

        // 重启后仍保持开启
        val restarted = AppGraph(rule.activity.application)
        assertTrue(restarted.forceHdmiPassthrough)
        assertTrue(restarted.showForceHdmiPassthrough)

        // 再点一次关闭并清除偏好
        rule.onNodeWithText("强制 HDMI 透传：开").performSemanticsAction(SemanticsActions.OnClick)
        rule.waitForIdle()
        assertFalse(env.graph.forceHdmiPassthrough)
        assertNull(env.graph.store.string(HdmiPassthrough.PREF_KEY))
        rule.onNodeWithText("强制 HDMI 透传：关").assertExists()
    }

    @Test
    @Config(sdk = [25])
    @Suppress("DEPRECATION")
    fun hiddenOnLegacyBoxWhenSystemReportsHdmiEncodings() {
        rule.activity.application.sendStickyBroadcast(
            Intent(AudioManager.ACTION_HDMI_AUDIO_PLUG).apply {
                putExtra(AudioManager.EXTRA_AUDIO_PLUG_STATE, 1)
                putExtra(AudioManager.EXTRA_ENCODINGS, intArrayOf(C.ENCODING_AC3, C.ENCODING_E_AC3))
                putExtra(AudioManager.EXTRA_MAX_CHANNEL_COUNT, 6)
            },
        )
        val env = rule.setTvContent(emptyMap()) {
            CompositionLocalProvider(LocalRouter provides Router()) { AccountsScreen() }
        }
        rule.waitForIdle()
        assertFalse(env.graph.showForceHdmiPassthrough)
        rule.onNodeWithText("强制 HDMI 透传：关").assertDoesNotExist()
    }
}
