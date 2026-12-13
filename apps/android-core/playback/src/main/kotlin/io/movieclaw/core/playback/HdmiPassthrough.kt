@file:OptIn(UnstableApi::class)

package io.movieclaw.core.playback

import android.content.Context
import android.content.IntentFilter
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Build
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.Format
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.audio.AudioCapabilities
import androidx.media3.exoplayer.audio.AudioOffloadSupport
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.ForwardingAudioSink
import io.movieclaw.core.i18n.CoreStrings
import java.util.concurrent.ConcurrentHashMap

/** `AudioManager.ACTION_HDMI_AUDIO_PLUG` 粘性广播快照（API < 29 时 Media3 判透传的主要依据） */
data class HdmiPlugBroadcast(
    val present: Boolean,
    val plugged: Boolean,
    val encodings: List<Int>,
    val maxChannels: Int,
)

/** HDMI 音频透传探测结果：区分「系统已报」「旧版系统未报（非电视不支持）」「新版系统无透传」 */
data class HdmiPassthroughStatus(
    val sdkInt: Int,
    val detectedEncodings: List<Int>,
    val hdmiPlug: HdmiPlugBroadcast,
    val bluetoothActive: Boolean,
) {
    /** Android 9 及以下（API < 29）不直接探测 AudioTrack 直通，只靠广播或厂商开关 */
    val legacyApi: Boolean get() = sdkInt < Build.VERSION_CODES.Q

    /** 旧固件未上报任何透传编码：不等于电视 / 功放不支持 */
    val unreportedLegacy: Boolean get() = legacyApi && detectedEncodings.isEmpty()

    /** 上报给诊断快照的状态口径：reported / unreported_legacy / none */
    val reportState: String
        get() = when {
            detectedEncodings.isNotEmpty() -> "reported"
            legacyApi -> "unreported_legacy"
            else -> "none"
        }

    /** 是否在电视端展示「强制 HDMI 透传」开关（只对旧系统未上报能力的设备出现，免得干扰新电视） */
    val shouldOfferOption: Boolean get() = unreportedLegacy
}

/**
 * 旧固件电视盒子（API < 29，如芝杜 Z9S / Android 7.1）的 HDMI 音频透传支持。
 *
 * API 29 以前 Media3 判透传只看 `ACTION_HDMI_AUDIO_PLUG` 粘性广播的 `EXTRA_ENCODINGS`；
 * 自带播放器 / 私有 HAL 的盒子常不填这份广播，导致 ExoPlayer 把所有 AC3 / E-AC-3 / DTS / TrueHD
 * 退回成 PCM。开启「强制 HDMI 透传」后，用不传 Context 的 `DefaultAudioSink.Builder()` 固定
 * 透传编码（否则 Media3 的广播监听器会把手动能力覆盖回 PCM），并在 AudioTrack 初始化失败时经
 * [PassthroughGate] 自动回退本机解码，避免整场播放报错或降档转码。
 */
object HdmiPassthrough {
    /** 本机偏好键（电视端「谁在看」页记住，默认关） */
    const val PREF_KEY = "audio_force_hdmi_passthrough"

    const val FORCED_MAX_CHANNELS = 8

    /** 诊断口径里算「透传」的编码 */
    val PASSTHROUGH_ENCODINGS = listOf(
        C.ENCODING_AC3,
        C.ENCODING_E_AC3,
        C.ENCODING_E_AC3_JOC,
        C.ENCODING_AC4,
        C.ENCODING_DTS,
        C.ENCODING_DTS_HD,
        C.ENCODING_DOLBY_TRUEHD,
    )

    /** 强制透传固定的编码集合（同 NuvioTV PR#4746：保留 PCM 16-bit + 常见 HDMI 源码格式，不含 AC-4） */
    val FORCED_ENCODINGS = intArrayOf(
        C.ENCODING_PCM_16BIT,
        C.ENCODING_AC3,
        C.ENCODING_E_AC3,
        C.ENCODING_E_AC3_JOC,
        C.ENCODING_DTS,
        C.ENCODING_DTS_HD,
        C.ENCODING_DOLBY_TRUEHD,
    )

    fun probe(context: Context, sdkInt: Int = Build.VERSION.SDK_INT): HdmiPassthroughStatus {
        val intent = runCatching {
            context.registerReceiver(null, IntentFilter(AudioManager.ACTION_HDMI_AUDIO_PLUG))
        }.getOrNull()
        val hdmiPlug = HdmiPlugBroadcast(
            present = intent != null,
            plugged = intent?.getIntExtra(AudioManager.EXTRA_AUDIO_PLUG_STATE, 0) == 1,
            encodings = intent?.getIntArrayExtra(AudioManager.EXTRA_ENCODINGS)?.toList().orEmpty(),
            maxChannels = intent?.getIntExtra(AudioManager.EXTRA_MAX_CHANNEL_COUNT, 0) ?: 0,
        )
        val caps = runCatching { AudioCapabilities.getCapabilities(context, AudioAttributes.DEFAULT, null) }.getOrNull()
        val detected = if (caps != null) PASSTHROUGH_ENCODINGS.filter { caps.supportsEncoding(it) } else emptyList()
        return HdmiPassthroughStatus(
            sdkInt = sdkInt,
            detectedEncodings = detected,
            hdmiPlug = hdmiPlug,
            bluetoothActive = isBluetoothOutput(context),
        )
    }

    fun shouldOfferOption(context: Context, sdkInt: Int = Build.VERSION.SDK_INT): Boolean =
        probe(context, sdkInt).shouldOfferOption

    fun isBluetoothOutput(context: Context): Boolean {
        val manager = context.getSystemService(AudioManager::class.java) ?: return false
        val devices = runCatching { manager.getDevices(AudioManager.GET_DEVICES_OUTPUTS) }.getOrNull().orEmpty()
        return devices.any { device ->
            device.type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP ||
                device.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO ||
                (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                    (device.type == AudioDeviceInfo.TYPE_BLE_HEADSET || device.type == AudioDeviceInfo.TYPE_BLE_SPEAKER))
        }
    }

    @Suppress("DEPRECATION")
    fun forcedCapabilities(excludedEncodings: Set<Int> = emptySet()): AudioCapabilities {
        val encodings = FORCED_ENCODINGS.filter { it == C.ENCODING_PCM_16BIT || it !in excludedEncodings }.toIntArray()
        return AudioCapabilities(encodings, FORCED_MAX_CHANNELS)
    }

    fun encodingForMime(mime: String?): Int? = when (mime) {
        MimeTypes.AUDIO_AC3 -> C.ENCODING_AC3
        MimeTypes.AUDIO_E_AC3 -> C.ENCODING_E_AC3
        MimeTypes.AUDIO_E_AC3_JOC -> C.ENCODING_E_AC3_JOC
        MimeTypes.AUDIO_DTS, MimeTypes.AUDIO_DTS_EXPRESS -> C.ENCODING_DTS
        MimeTypes.AUDIO_DTS_HD -> C.ENCODING_DTS_HD
        MimeTypes.AUDIO_TRUEHD -> C.ENCODING_DOLBY_TRUEHD
        else -> null
    }

    /**
     * 判断播放器报错是不是强制透传打开 AudioTrack 失败引起的。
     * 返回 `(是否是可回退的透传失败, 失败的音频 MIME)`；若失败的是 PCM 本身，不算透传失败。
     */
    fun failedPassthroughMime(error: PlaybackException, fallbackMime: String?): Pair<Boolean, String?> {
        var sinkError = error.errorCode == PlaybackException.ERROR_CODE_AUDIO_TRACK_INIT_FAILED ||
            error.errorCode == PlaybackException.ERROR_CODE_AUDIO_TRACK_WRITE_FAILED
        var formatMime: String? = null
        var current: Throwable? = error
        var depth = 0
        while (current != null && depth < 8) {
            when (current) {
                is AudioSink.InitializationException -> {
                    sinkError = true
                    formatMime = current.format.sampleMimeType
                    break
                }
                is AudioSink.ConfigurationException -> {
                    sinkError = true
                    formatMime = current.format.sampleMimeType
                    break
                }
                is AudioSink.WriteException -> {
                    sinkError = true
                    formatMime = current.format.sampleMimeType
                    break
                }
            }
            current = current.cause
            depth += 1
        }
        if (!sinkError) return false to null
        val mime = formatMime ?: fallbackMime
        if (mime == MimeTypes.AUDIO_RAW) return false to null
        return true to mime
    }

    /** 诊断面板「引擎」节里补充的 HDMI 透传状态说明（不干扰已正常透传或新系统设备） */
    fun diagnosticHint(
        status: HdmiPassthroughStatus,
        audioPassthrough: Boolean,
        forcedRequested: Boolean,
        fallbackTriggered: Boolean,
    ): String? {
        if (audioPassthrough) return null
        return when {
            fallbackTriggered -> CoreStrings.diagHdmiFallbackLocalDecode()
            forcedRequested && status.bluetoothActive -> CoreStrings.diagHdmiSkippedBluetooth()
            !forcedRequested && status.unreportedLegacy -> CoreStrings.diagHdmiUnreportedLegacy()
            else -> null
        }
    }
}

/**
 * 强制透传的运行期闸门：某格式打开 AudioTrack 失败时把该 MIME 加入拒绝名单，
 * 重新 prepare 后 ExoPlayer 会自动跳过透传、改走本机解码输出 PCM，不连累其余格式。
 */
class PassthroughGate {
    private val rejectedMimes = ConcurrentHashMap.newKeySet<String>()

    @Volatile
    private var allDisabled = false

    val hasRejections: Boolean get() = allDisabled || rejectedMimes.isNotEmpty()

    fun isBlocked(format: Format): Boolean {
        val mime = format.sampleMimeType ?: return false
        if (mime == MimeTypes.AUDIO_RAW) return false
        return allDisabled || mime in rejectedMimes
    }

    /** 屏蔽单个失败的透传格式；传 null 时退回关闭全部强制透传。返回 true 表示本次有新增屏蔽 */
    fun reject(mime: String?): Boolean {
        if (mime == MimeTypes.AUDIO_RAW) return false
        if (mime == null) return disableAll()
        if (allDisabled) return false
        return rejectedMimes.add(mime)
    }

    fun disableAll(): Boolean {
        if (allDisabled) return false
        allDisabled = true
        return true
    }

    fun capabilities(): AudioCapabilities {
        if (allDisabled) return AudioCapabilities.DEFAULT_AUDIO_CAPABILITIES
        val excluded = rejectedMimes.mapNotNull(HdmiPassthrough::encodingForMime).toSet()
        return HdmiPassthrough.forcedCapabilities(excluded)
    }

    fun wrap(sink: AudioSink): AudioSink = PassthroughGateAudioSink(sink, this)
}

private class PassthroughGateAudioSink(
    delegate: AudioSink,
    private val gate: PassthroughGate,
) : ForwardingAudioSink(delegate) {
    override fun supportsFormat(format: Format): Boolean =
        if (gate.isBlocked(format)) false else super.supportsFormat(format)

    override fun getFormatSupport(format: Format): Int =
        if (gate.isBlocked(format)) AudioSink.SINK_FORMAT_UNSUPPORTED else super.getFormatSupport(format)

    override fun getFormatOffloadSupport(format: Format): AudioOffloadSupport =
        if (gate.isBlocked(format)) AudioOffloadSupport.DEFAULT_UNSUPPORTED else super.getFormatOffloadSupport(format)

    override fun getAudioCapabilities(): AudioCapabilities = gate.capabilities()
}
