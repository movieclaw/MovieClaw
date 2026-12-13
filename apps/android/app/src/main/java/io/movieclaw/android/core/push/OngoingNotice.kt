package io.movieclaw.android.core.push

import io.movieclaw.android.core.designsystem.McFormat
import io.movieclaw.android.i18n.MobileStrings
import io.movieclaw.core.i18n.AppLocale
import kotlin.math.roundToInt
import kotlinx.serialization.Serializable

/*
 * 常驻通知显示什么（纯逻辑，不碰 Android 组件，便于单测）：
 * 服务器在实时连接上发的状态快照（event: status，服务端 services/push/status.py）+ 用户选的显示方式
 * → 标题、正文、进度条、展开后的列表、要不要「打开下载」按钮。只用原生通知模板。
 */

/** 服务器的状态快照；[downloads] 为 null = 这个账号看不到下载（成员） */
@Serializable
data class StreamStatusSnapshot(
    val server: String = "",
    val today: Today = Today(),
    val downloads: Downloads? = null,
) {
    @Serializable
    data class Today(val imported: Int = 0, val updated: Int = 0)

    @Serializable
    data class Downloads(
        val active: Int = 0,
        /** 总下载速度（字节/秒） */
        val speed: Long = 0,
        /** 整体进度 0..1；算不出（没有体积）为 null */
        val progress: Double? = null,
        val items: List<Item> = emptyList(),
    )

    @Serializable
    data class Item(
        val title: String = "",
        /** 「E12」「E12 等 3 集」；电影、手动下载为空 */
        val episode: String = "",
        val progress: Double? = null,
        val eta: Long? = null,
        /** downloading / checking / stalled / queued / paused */
        val state: String = "",
    )
}

enum class OngoingMode(val key: String) {
    SMART("smart"),
    DOWNLOADS("downloads"),
    CUSTOM("custom"),
    ;

    val title: String
        get() = when (this) {
            SMART -> MobileStrings.coreOngoingModeSmartTitle()
            DOWNLOADS -> MobileStrings.coreOngoingModeDownloadsTitle()
            CUSTOM -> MobileStrings.coreOngoingModeCustomTitle()
        }

    val subtitle: String
        get() = when (this) {
            SMART -> MobileStrings.coreOngoingModeSmartSubtitle()
            DOWNLOADS -> MobileStrings.coreOngoingModeDownloadsSubtitle()
            CUSTOM -> MobileStrings.coreOngoingModeCustomSubtitle()
        }

    companion object {
        fun of(key: String?): OngoingMode = entries.firstOrNull { it.key == key } ?: SMART
    }
}

/** 一条常驻通知的内容 */
data class OngoingView(
    val title: String,
    val text: String,
    /** 展开后逐行列出（InboxStyle）；空 = 不展开 */
    val lines: List<String> = emptyList(),
    /** 进度条 0..100；null = 不画（[indeterminate] 时画不定进度） */
    val progress: Int? = null,
    val indeterminate: Boolean = false,
    /** 下载看板：带「打开下载」按钮，点按去活动页 */
    val openDownloads: Boolean = false,
)

object OngoingNotice {
    /** 没填自定义文字时用这句 */
    val DEFAULT_TEMPLATE: String
        get() = MobileStrings.coreOngoingDefaultTemplate()

    val VARIABLES: List<String>
        get() = listOf(
            MobileStrings.coreOngoingVarDownloads(),
            MobileStrings.coreOngoingVarSpeed(),
            MobileStrings.coreOngoingVarImportedToday(),
            MobileStrings.coreOngoingVarUpdatedToday(),
            MobileStrings.coreOngoingVarServerName(),
        )

    val EMOJIS = listOf("🦀", "🎬", "🍿", "📺", "✨", "🌙")

    /** 还没收到快照（或这个账号看不到下载）时变量显示成它，不拿 0 冒充 */
    private const val UNKNOWN = "–"

    /** 把模板里的变量换成快照里的值；不认识的花括号原样保留 */
    fun render(template: String, snapshot: StreamStatusSnapshot?): String {
        val downloads = snapshot?.downloads
        val activeVal = downloads?.active?.toString() ?: UNKNOWN
        val speedVal = downloads?.let { McFormat.speed(it.speed.toDouble()).ifEmpty { "0 KB/s" } } ?: UNKNOWN
        val importedVal = snapshot?.today?.imported?.toString() ?: UNKNOWN
        val updatedVal = snapshot?.today?.updated?.toString() ?: UNKNOWN
        val serverVal = snapshot?.server?.takeIf { it.isNotBlank() } ?: UNKNOWN
        val values = buildMap {
            put("{下载数}", activeVal) // i18n-ignore: legacy template token
            put("{速度}", speedVal) // i18n-ignore: legacy template token
            put("{今日入库}", importedVal) // i18n-ignore: legacy template token
            put("{今日更新}", updatedVal) // i18n-ignore: legacy template token
            put("{服务器名}", serverVal) // i18n-ignore: legacy template token
            for (loc in AppLocale.SUPPORTED) {
                put(MobileStrings.coreOngoingVarDownloads(loc), activeVal)
                put(MobileStrings.coreOngoingVarSpeed(loc), speedVal)
                put(MobileStrings.coreOngoingVarImportedToday(loc), importedVal)
                put(MobileStrings.coreOngoingVarUpdatedToday(loc), updatedVal)
                put(MobileStrings.coreOngoingVarServerName(loc), serverVal)
            }
        }
        return values.entries.fold(template) { text, (key, value) -> text.replace(key, value) }
    }

    /**
     * 连接不正常时只说连接状态（快照可能已经过时，不能拿来假装一切正常）；
     * 连着时按显示方式：智能 = 有下载显示看板，否则自定义文字；看板 = 一直显示下载（看不到下载的账号
     * 退回自定义文字）；自定义文字 = 一直显示用户的模板。
     */
    fun build(
        mode: OngoingMode,
        template: String,
        connection: PushStreamStatus,
        snapshot: StreamStatusSnapshot?,
    ): OngoingView {
        when (connection) {
            PushStreamStatus.Off, PushStreamStatus.Connecting ->
                return OngoingView(MobileStrings.coreOngoingConnectingTitle(), MobileStrings.coreOngoingConnectingSubtitle())
            is PushStreamStatus.Retrying ->
                return OngoingView(MobileStrings.coreOngoingDisconnectedTitle(), MobileStrings.coreOngoingRetryingText(connection.reason))
            is PushStreamStatus.Connected -> Unit
        }
        val downloads = snapshot?.downloads
        if (downloads != null) {
            val board = when (mode) {
                OngoingMode.SMART -> downloads.active > 0
                OngoingMode.DOWNLOADS -> true
                OngoingMode.CUSTOM -> false
            }
            if (board) return board(downloads, snapshot?.today?.imported ?: 0)
        }
        return OngoingView(
            title = render(template.ifBlank { DEFAULT_TEMPLATE }, snapshot),
            text = listOfNotNull(MobileStrings.coreOngoingConnected(), snapshot?.server?.takeIf { it.isNotBlank() }).joinToString(" · "),
        )
    }

    private fun board(downloads: StreamStatusSnapshot.Downloads, importedToday: Int): OngoingView {
        if (downloads.active == 0) {
            val text = if (importedToday > 0) {
                MobileStrings.coreOngoingAllCompletedWithImported(importedToday)
            } else {
                MobileStrings.coreOngoingAllCompletedIdle()
            }
            return OngoingView(MobileStrings.coreOngoingAllCompletedTitle(), text)
        }
        val speed = McFormat.speed(downloads.speed.toDouble())
        val more = downloads.active - downloads.items.size
        val progress = downloads.progress?.let { (it * 100).roundToInt().coerceIn(0, 100) }
        return OngoingView(
            title = MobileStrings.coreOngoingDownloadingCount(downloads.active) + if (speed.isEmpty()) "" else " · ↓ $speed",
            text = downloads.items.joinToString(" · ") { name(it) } +
                if (more > 0) MobileStrings.coreOngoingMoreTotalSuffix(downloads.active) else "",
            lines = downloads.items.map { MobileStrings.coreOngoingItemLine(name(it), detail(it)) } +
                if (more > 0) listOf(MobileStrings.coreOngoingMoreRemaining(more)) else emptyList(),
            progress = progress ?: 0,
            indeterminate = progress == null,
            openDownloads = true,
        )
    }

    private fun name(item: StreamStatusSnapshot.Item): String =
        listOf(item.title, item.episode).filter { it.isNotBlank() }.joinToString(" ")

    /** 剩余时间：一天以内按分钟，再长按天（「805 小时」没法读），超过 30 天就不报了 */
    internal fun etaText(seconds: Long): String? = when {
        seconds <= 0 -> null
        seconds < 86_400 -> McFormat.durationMinutes(maxOf(1, (seconds / 60).toInt()))
        seconds <= 30 * 86_400L -> MobileStrings.coreOngoingEtaDays((seconds + 43_200) / 86_400)
        else -> null
    }

    /** 「78% · 2 分钟」；没在下载的说状态 */
    private fun detail(item: StreamStatusSnapshot.Item): String = when (item.state) {
        "downloading" -> {
            val percent = item.progress?.let { "${(it * 100).toInt()}%" }
            val eta = item.eta?.let(::etaText)
            listOfNotNull(percent, eta).joinToString(" · ").ifEmpty { MobileStrings.coreOngoingStateDownloading() }
        }
        "stalled" -> MobileStrings.coreOngoingStateStalled()
        "queued" -> MobileStrings.coreOngoingStateQueued()
        "paused" -> MobileStrings.coreOngoingStatePaused()
        "checking" -> MobileStrings.coreOngoingStateChecking()
        else -> MobileStrings.coreOngoingStateDownloading()
    }
}
