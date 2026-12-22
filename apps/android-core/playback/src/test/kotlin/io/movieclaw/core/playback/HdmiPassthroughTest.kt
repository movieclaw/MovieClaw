@file:OptIn(UnstableApi::class)

package io.movieclaw.core.playback

import android.app.Application
import android.content.Intent
import android.media.AudioManager
import android.os.Looper
import androidx.media3.common.C
import androidx.media3.common.Format
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.audio.AudioSink
import io.movieclaw.core.model.McJson
import io.movieclaw.core.model.generated.PlaybackSessionRequest
import io.movieclaw.core.network.ClientIdentity
import io.movieclaw.core.network.OkHttpTransport
import io.movieclaw.core.network.ServerAddress
import io.movieclaw.core.network.generated.McApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import okhttp3.OkHttpClient
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.util.concurrent.CopyOnWriteArrayList

/**
 * 复现与验证 #1370：旧固件电视盒子（API < 29，如芝杜 Z9S / Android 7.1）
 * 不填 ACTION_HDMI_AUDIO_PLUG 粘性广播时，Media3 默认只认 PCM；
 * 开启强制 HDMI 透传后不传 Context 固定编码集，并在单格式 AudioTrack 失败时回退本机 PCM 解码。
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [25])
class HdmiPassthroughTest {

    private fun app(): Application = RuntimeEnvironment.getApplication()

    private fun audioFormat(mime: String, channels: Int = 6, sampleRate: Int = 48_000): Format =
        Format.Builder()
            .setSampleMimeType(mime)
            .setChannelCount(channels)
            .setSampleRate(sampleRate)
            .apply { if (mime == MimeTypes.AUDIO_RAW) setPcmEncoding(C.ENCODING_PCM_16BIT) }
            .build()

    @Test
    fun legacyApiWithoutHdmiPlugBroadcastIsDetectedAsUnreported() {
        val context = app()
        val status = HdmiPassthrough.probe(context)
        assertTrue(status.legacyApi)
        assertTrue(status.unreportedLegacy)
        assertTrue(status.shouldOfferOption)
        assertEquals("unreported_legacy", status.reportState)
        assertFalse(status.hdmiPlug.present)
        assertTrue(status.detectedEncodings.isEmpty())

        // 设备诊断快照明确标记 unreported_legacy 与粘性广播原文
        val audioJson = DeviceFacts(context).snapshot["audio"]!!.jsonObject
        assertEquals("unreported_legacy", audioJson["passthrough_report"]!!.jsonPrimitive.content)
        val plugJson = audioJson["hdmi_plug"]!!.jsonObject
        assertFalse(plugJson["present"]!!.jsonPrimitive.boolean)
        assertTrue(plugJson["encodings"]!!.jsonArray.isEmpty())

        // 复现现象：默认传 Context 构造的 AudioSink 在 API 25 无广播时全部透传格式都是 UNSUPPORTED
        val defaultSink = UnifiedExo.createAudioSink(context, enableFloatOutput = false, enableAudioTrackPlaybackParams = false, passthroughGate = null)
        assertEquals(AudioSink.SINK_FORMAT_UNSUPPORTED, defaultSink.getFormatSupport(audioFormat(MimeTypes.AUDIO_AC3)))
        assertEquals(AudioSink.SINK_FORMAT_UNSUPPORTED, defaultSink.getFormatSupport(audioFormat(MimeTypes.AUDIO_E_AC3)))
        assertEquals(AudioSink.SINK_FORMAT_UNSUPPORTED, defaultSink.getFormatSupport(audioFormat(MimeTypes.AUDIO_DTS)))
        assertEquals(AudioSink.SINK_FORMAT_UNSUPPORTED, defaultSink.getFormatSupport(audioFormat(MimeTypes.AUDIO_TRUEHD, channels = 8)))
    }

    @Test
    @Suppress("DEPRECATION")
    fun legacyApiWithHdmiPlugEncodingsIsReportedAndDoesNotOfferForcedOption() {
        val context = app()
        context.sendStickyBroadcast(
            Intent(AudioManager.ACTION_HDMI_AUDIO_PLUG).apply {
                putExtra(AudioManager.EXTRA_AUDIO_PLUG_STATE, 1)
                putExtra(AudioManager.EXTRA_ENCODINGS, intArrayOf(C.ENCODING_AC3, C.ENCODING_E_AC3, C.ENCODING_DTS))
                putExtra(AudioManager.EXTRA_MAX_CHANNEL_COUNT, 6)
            },
        )

        val status = HdmiPassthrough.probe(context)
        assertTrue(status.legacyApi)
        assertFalse(status.unreportedLegacy)
        assertFalse(status.shouldOfferOption)
        assertEquals("reported", status.reportState)
        assertTrue(status.hdmiPlug.present)
        assertTrue(status.hdmiPlug.plugged)
        assertEquals(listOf(C.ENCODING_AC3, C.ENCODING_E_AC3, C.ENCODING_DTS), status.hdmiPlug.encodings)

        val audioJson = DeviceFacts(context).snapshot["audio"]!!.jsonObject
        assertEquals("reported", audioJson["passthrough_report"]!!.jsonPrimitive.content)
        val plugEncodings = audioJson["hdmi_plug"]!!.jsonObject["encodings"]!!.jsonArray.map { it.jsonPrimitive.content }
        assertEquals(listOf("ac3", "eac3", "dts"), plugEncodings)
    }

    @Test
    @Config(sdk = [31])
    fun modernApiWithoutEncodingsIsNoneNotUnreportedLegacy() {
        val status = HdmiPassthrough.probe(app())
        assertFalse(status.legacyApi)
        assertFalse(status.unreportedLegacy)
        assertFalse(status.shouldOfferOption)
        assertEquals("none", status.reportState)
    }

    @Test
    fun forcedPassthroughSinkSupportsBitstreamFormatsAndFallsBackPerFormat() {
        val context = app()
        val gate = PassthroughGate()
        val sink = UnifiedExo.createAudioSink(context, enableFloatOutput = false, enableAudioTrackPlaybackParams = false, passthroughGate = gate)

        val ac3 = audioFormat(MimeTypes.AUDIO_AC3, 6)
        val eac3 = audioFormat(MimeTypes.AUDIO_E_AC3, 6)
        val eac3Joc = audioFormat(MimeTypes.AUDIO_E_AC3_JOC, 6)
        val dts = audioFormat(MimeTypes.AUDIO_DTS, 6)
        val dtsHd = audioFormat(MimeTypes.AUDIO_DTS_HD, 8)
        val truehd = audioFormat(MimeTypes.AUDIO_TRUEHD, 8)
        val ac4 = audioFormat(MimeTypes.AUDIO_AC4, 6)
        val pcm = audioFormat(MimeTypes.AUDIO_RAW, 2)

        for (format in listOf(ac3, eac3, eac3Joc, dts, dtsHd, truehd)) {
            assertEquals(
                "期望 ${format.sampleMimeType} 支持直接透传",
                AudioSink.SINK_FORMAT_SUPPORTED_DIRECTLY,
                sink.getFormatSupport(format),
            )
            assertTrue(sink.supportsFormat(format))
        }
        assertEquals(AudioSink.SINK_FORMAT_UNSUPPORTED, sink.getFormatSupport(ac4))
        assertTrue(sink.supportsFormat(pcm))

        // 模拟功放不支持 TrueHD，AudioTrack 初始化抛错 → 识别出失败格式并只屏蔽 TrueHD
        val initError = AudioSink.InitializationException(0, 48_000, 0, 0, 0, truehd, false, null)
        val playerError = PlaybackException("init failed", initError, PlaybackException.ERROR_CODE_AUDIO_TRACK_INIT_FAILED)
        val (isSinkError, mime) = HdmiPassthrough.failedPassthroughMime(playerError, fallbackMime = null)
        assertTrue(isSinkError)
        assertEquals(MimeTypes.AUDIO_TRUEHD, mime)

        assertTrue(gate.reject(mime))
        assertFalse("重复拒绝同一格式必须返回 false 防止死循环", gate.reject(mime))
        assertTrue(gate.hasRejections)

        // TrueHD 已屏蔽透传，但 PCM 与其他格式（如 AC-3）仍可用
        assertFalse(sink.supportsFormat(truehd))
        assertEquals(AudioSink.SINK_FORMAT_UNSUPPORTED, sink.getFormatSupport(truehd))
        assertFalse(sink.audioCapabilities!!.supportsEncoding(C.ENCODING_DOLBY_TRUEHD))
        assertTrue(sink.supportsFormat(pcm))
        assertTrue(sink.supportsFormat(ac3))
        assertTrue(sink.audioCapabilities!!.supportsEncoding(C.ENCODING_AC3))

        // PCM 本身出错不算透传失败
        val pcmError = PlaybackException(
            "pcm init failed",
            AudioSink.InitializationException(0, 48_000, 0, 0, 0, pcm, false, null),
            PlaybackException.ERROR_CODE_AUDIO_TRACK_INIT_FAILED,
        )
        assertEquals(false to null, HdmiPassthrough.failedPassthroughMime(pcmError, fallbackMime = MimeTypes.AUDIO_RAW))
        assertFalse(gate.reject(MimeTypes.AUDIO_RAW))
    }

    @Test
    fun diagnosticHintDistinguishesUnreportedLegacyBluetoothAndFallback() {
        val unreported = HdmiPassthroughStatus(
            sdkInt = 25,
            detectedEncodings = emptyList(),
            hdmiPlug = HdmiPlugBroadcast(present = false, plugged = false, encodings = emptyList(), maxChannels = 0),
            bluetoothActive = false,
        )
        assertEquals(
            "HDMI 透传 系统未上报能力（并非电视不支持；可在账号页开启强制透传）",
            HdmiPassthrough.diagnosticHint(unreported, audioPassthrough = false, forcedRequested = false, fallbackTriggered = false),
        )
        assertNull(HdmiPassthrough.diagnosticHint(unreported, audioPassthrough = true, forcedRequested = true, fallbackTriggered = false))
        assertEquals(
            "HDMI 透传 强制透传不受支持，已回退本机解码",
            HdmiPassthrough.diagnosticHint(unreported, audioPassthrough = false, forcedRequested = true, fallbackTriggered = true),
        )
        assertEquals(
            "HDMI 透传 蓝牙输出中，已跳过强制透传",
            HdmiPassthrough.diagnosticHint(unreported.copy(bluetoothActive = true), audioPassthrough = false, forcedRequested = true, fallbackTriggered = false),
        )
        assertNull(
            HdmiPassthrough.diagnosticHint(unreported.copy(sdkInt = 31), audioPassthrough = false, forcedRequested = false, fallbackTriggered = false),
        )
    }

    @Test
    fun controllerForcedPassthroughFallsBackToPcmWithoutServerDegrade() {
        val sessions = CopyOnWriteArrayList<RecordedRequest>()
        val server = MockWebServer().apply {
            dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.url.encodedPath
                    if (path.endsWith("/playback/sessions") && request.method == "POST") {
                        sessions += request
                        return MockResponse.Builder().code(200).body(
                            """{"data":{"decision":{"outcome":"play","tier":0,"file_id":7,"video":{"action":"copy"},"audio":{"action":"copy","track_ref":"embedded:1","codec":"truehd","channels":8}},"stream_url":"/stream?token=t","start_ms":10000,"watch":null}}""",
                        ).build()
                    }
                    return MockResponse.Builder().body("""{"data":{}}""").build()
                }
            }
            start()
        }
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
        val http = OkHttpClient()
        val address = ServerAddress.parse(server.url("/").toString())!!
        val backend = MemberBackend(McApi(OkHttpTransport(address.apiBase, http)))
        val prefs = object : PrefsStore {
            private val values = mutableMapOf(HdmiPassthrough.PREF_KEY to "on")
            override fun string(key: String) = values[key]
            override fun putString(key: String, value: String?) {
                if (value == null) values.remove(key) else values[key] = value
            }
        }
        val controller = PlaybackController(
            app(), backend, address, http,
            ClientIdentity("test", 1, "ZIDOO_Z9S", "7.1.1"), "z9s", null,
            prefs, scope, PlaybackTarget(mediaItemId = 42, startMs = 10_000),
            host = PlaybackHost(ownsMediaSession = false),
        )
        try {
            PlaybackController::class.java.getDeclaredMethod(
                "request", Long::class.javaObjectType, Phase::class.java, Boolean::class.javaPrimitiveType,
            ).apply { isAccessible = true }.invoke(controller, 10_000L, Phase.Deciding, false)

            val deadline = System.currentTimeMillis() + 5_000
            while ((sessions.isEmpty() || controller.state.value.phase != Phase.Buffering) && System.currentTimeMillis() < deadline) {
                shadowOf(Looper.getMainLooper()).idle()
                Thread.sleep(20)
            }
            shadowOf(Looper.getMainLooper()).idle()
            assertEquals(1, sessions.size)
            assertEquals(Phase.Buffering, controller.state.value.phase)

            // 强制透传开启时，申报的音频能力包含源码透传格式
            val req = McJson.decodeFromString<PlaybackSessionRequest>(sessions[0].body!!.utf8())
            val audioCodecs = req.capability.audio?.map { it.codec }.orEmpty().toSet()
            assertTrue(audioCodecs.containsAll(setOf("ac3", "eac3", "dts", "truehd")))

            val gate = PlaybackController::class.java.getDeclaredField("passthroughGate")
                .apply { isAccessible = true }.get(controller) as PassthroughGate?
            assertNotNull(gate)

            // 模拟功放不支持 TrueHD 抛出 AudioSink.InitializationException
            val truehd = audioFormat(MimeTypes.AUDIO_TRUEHD, 8)
            val initError = AudioSink.InitializationException(0, 48_000, 0, 0, 0, truehd, false, null)
            val playerError = PlaybackException("truehd failed", initError, PlaybackException.ERROR_CODE_AUDIO_TRACK_INIT_FAILED)
            val handled = PlaybackController::class.java.getDeclaredMethod(
                "tryFallbackForcedPassthrough", PlaybackException::class.java,
            ).apply { isAccessible = true }.invoke(controller, playerError) as Boolean
            shadowOf(Looper.getMainLooper()).idle()

            assertTrue(handled)
            assertEquals("未向服务端降档或重开会话", 1, sessions.size)
            assertTrue(gate!!.hasRejections)
            assertTrue(gate.isBlocked(truehd))
            assertFalse(gate.isBlocked(audioFormat(MimeTypes.AUDIO_RAW, 2)))
            assertFalse(gate.isBlocked(audioFormat(MimeTypes.AUDIO_AC3, 6)))
            assertEquals("当前音频格式不支持透传，已改用本机解码", controller.state.value.notice)

            val reading = PlaybackController::class.java.getDeclaredMethod("engineReading")
                .apply { isAccessible = true }.invoke(controller) as EngineReading
            assertTrue(reading.details.contains("HDMI 透传 强制透传不受支持，已回退本机解码"))
        } finally {
            controller.close()
            scope.cancel()
            server.close()
            http.dispatcher.executorService.shutdown()
        }
    }

    @Test
    fun controllerDiagnosticsShowsUnreportedLegacyHintWhenSwitchOff() {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
        val http = OkHttpClient()
        val address = ServerAddress.parse("http://127.0.0.1:9")!!
        val backend = MemberBackend(McApi(OkHttpTransport(address.apiBase, http)))
        val prefs = object : PrefsStore {
            override fun string(key: String): String? = null
            override fun putString(key: String, value: String?) = Unit
        }
        val controller = PlaybackController(
            app(), backend, address, http,
            ClientIdentity("test", 1, "ZIDOO_Z9S", "7.1.1"), "z9s", null,
            prefs, scope, PlaybackTarget(mediaItemId = 42),
            host = PlaybackHost(ownsMediaSession = false),
        )
        try {
            val gate = PlaybackController::class.java.getDeclaredField("passthroughGate")
                .apply { isAccessible = true }.get(controller)
            assertNull(gate)
            val reading = PlaybackController::class.java.getDeclaredMethod("engineReading")
                .apply { isAccessible = true }.invoke(controller) as EngineReading
            assertTrue(
                reading.details.contains("HDMI 透传 系统未上报能力（并非电视不支持；可在账号页开启强制透传）"),
            )
        } finally {
            controller.close()
            scope.cancel()
            http.dispatcher.executorService.shutdown()
        }
    }
}
