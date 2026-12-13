package io.movieclaw.android.core.offline

import android.content.Context
import io.movieclaw.android.core.designsystem.McFormat
import io.movieclaw.android.i18n.MobileStrings

/** 离线下载界面共用的说法（与 iOS 同一套文案） */
object OfflineFormat {
    fun bytes(value: Long): String = McFormat.bytes(value)

    /** 「iPhone」在安卓上的说法：手机 / 平板 */
    fun deviceName(context: Context): String =
        if (context.resources.configuration.smallestScreenWidthDp >= 600) {
            MobileStrings.coreOfflineDeviceTablet()
        } else {
            MobileStrings.coreOfflineDevicePhone()
        }

    fun seasonEpisode(season: Int, episode: Int): String = MobileStrings.coreOfflineSeasonEpisode(season, episode)
}

/** 单元状态的一句话（存储页「下载中」、详情页下载状态条共用；iOS `OfflineUnitStatus`） */
object OfflineUnitStatus {
    /**
     * [ahead]：下载队列里排在它前面的个数（「下一个下载」「等待下载，前面还有 N 个」）；
     * [waitingForWiFi]：只许 Wi-Fi 下、眼下是计费网络，排队和下着的都在等 Wi-Fi
     */
    fun text(unit: OfflineUnit, ahead: Int = 0, waitingForWiFi: Boolean = false): String = when {
        waitingForWiFi && unit.runnable -> MobileStrings.coreOfflineWaitingWifi()
        unit.state == OfflineUnit.State.queued && ahead == 1 -> MobileStrings.coreOfflineUpNext()
        unit.state == OfflineUnit.State.queued && ahead > 1 -> MobileStrings.coreOfflineWaitingAhead(ahead)
        else -> text(unit)
    }

    private fun text(unit: OfflineUnit): String = when (unit.state) {
        OfflineUnit.State.preparing -> MobileStrings.coreOfflinePreparingEllipsis()
        OfflineUnit.State.queued -> MobileStrings.coreOfflineWaitingDownload()
        OfflineUnit.State.downloading ->
            if (unit.expectedBytes > 0) {
                MobileStrings.coreOfflineDownloadingPercent((unit.progressFraction * 100).toInt())
            } else {
                MobileStrings.coreOfflineDownloadingBytes(OfflineFormat.bytes(unit.receivedBytes))
            }
        OfflineUnit.State.paused -> MobileStrings.coreOfflinePaused()
        OfflineUnit.State.failed -> when {
            unit.waitingForTranscode -> unit.transcodeWait ?: MobileStrings.coreOfflineWaitingTranscode()
            unit.retryable -> MobileStrings.coreOfflineInterruptedAutoRetry()
            else -> unit.error ?: MobileStrings.coreOfflineDownloadFailed()
        }
        OfflineUnit.State.done -> if (unit.damaged) MobileStrings.coreOfflineFileDamagedRedownload() else MobileStrings.coreOfflineDownloaded()
    }

    /** 一行状态（卡片窄，比通用文案短；iOS `OfflineDownloadStrip.status`）。参数同 [text] */
    fun short(unit: OfflineUnit, ahead: Int = 0, waitingForWiFi: Boolean = false): String {
        if (unit.damaged) return MobileStrings.coreOfflineFileDamagedRedownload()
        if (waitingForWiFi && unit.runnable) return MobileStrings.coreOfflineWaitingWifi()
        return when (unit.state) {
            OfflineUnit.State.preparing -> MobileStrings.coreOfflineShortPreparing()
            OfflineUnit.State.queued -> when {
                ahead == 1 -> MobileStrings.coreOfflineUpNext()
                ahead > 1 -> MobileStrings.coreOfflineShortAhead(ahead)
                else -> MobileStrings.coreOfflineWaitingDownload()
            }
            OfflineUnit.State.downloading ->
                if (unit.expectedBytes > 0) {
                    MobileStrings.coreOfflineDownloadingPercent((unit.progressFraction * 100).toInt())
                } else {
                    MobileStrings.coreOfflineShortDownloading()
                }
            OfflineUnit.State.paused ->
                if (unit.expectedBytes > 0) {
                    MobileStrings.coreOfflinePausedPercent((unit.progressFraction * 100).toInt())
                } else {
                    MobileStrings.coreOfflinePaused()
                }
            OfflineUnit.State.failed -> when {
                unit.waitingForTranscode -> unit.transcodeWait ?: MobileStrings.coreOfflineWaitingTranscode()
                unit.retryable -> MobileStrings.coreOfflineInterruptedRetryLater()
                else -> MobileStrings.coreOfflineDownloadFailed()
            }
            OfflineUnit.State.done -> MobileStrings.coreOfflineDownloaded()
        }
    }
}

/** 进行中的下载汇总成一句话（首页提示条、下载通知；iOS `OfflineDownloadSummary`） */
data class OfflineDownloadSummary(
    val title: String,
    val detail: String,
    /** 已下字节 ÷ 预计总字节（大小都还不知道时为 null） */
    val fraction: Double?,
    /** 只剩中断的：警告色 */
    val warning: Boolean,
    val allPaused: Boolean,
) {
    companion object {
        /** [waitingForWiFi]：只许 Wi-Fi 下、眼下是计费网络，明说在等 Wi-Fi */
        fun make(units: List<OfflineUnit>, speeds: Map<Long, Double>, titles: Map<Long, String> = emptyMap(), waitingForWiFi: Boolean = false): OfflineDownloadSummary {
            val downloading = units.filter { it.state == OfflineUnit.State.downloading }
            val failed = units.filter { it.needsAttention }
            val waitingTranscode = units.filter { it.waitingForTranscode }
            val speed = downloading.sumOf { speeds[it.fileId] ?: 0.0 }
            val sized = units.filter { it.expectedBytes > 0 }
            val expected = sized.sumOf { it.expectedBytes }
            val received = sized.sumOf { minOf(it.receivedBytes, it.expectedBytes) }
            val fraction = if (expected > 0) received.toDouble() / expected else null
            val allPaused = units.isNotEmpty() && units.all { it.state == OfflineUnit.State.paused }
            val parts = mutableListOf<String>()
            when {
                waitingForWiFi && !allPaused && units.any { it.runnable } -> parts += MobileStrings.coreOfflineWaitingWifi()
                speed > 0 -> parts += "${OfflineFormat.bytes(speed.toLong())}/s"
                failed.isNotEmpty() && downloading.isEmpty() -> parts += MobileStrings.coreOfflineSummaryInterruptedCount(failed.size)
                waitingTranscode.isNotEmpty() && downloading.isEmpty() -> parts += MobileStrings.coreOfflineWaitingTranscode()
                !allPaused && downloading.isEmpty() -> parts += MobileStrings.coreOfflineWaitingDownload()
            }
            if (fraction != null) parts += "${(fraction * 100).toInt()}%"
            return OfflineDownloadSummary(
                title = title(units, titles, allPaused),
                detail = if (parts.isEmpty()) MobileStrings.coreOfflineTapToView() else parts.joinToString(" · "),
                fraction = fraction,
                warning = failed.isNotEmpty() && downloading.isEmpty(),
                allPaused = allPaused,
            )
        }

        /**
         * 标题写清在下什么：「正在下载《沙丘》」「正在下载《兰香如故》5 集」「3 部电影正在下载」
         * 「2 部剧共 5 集正在下载」「3 部电影、5 集剧集正在下载」；全暂停时「正在下载」换成「已暂停」
         */
        fun title(units: List<OfflineUnit>, titles: Map<Long, String>, paused: Boolean): String {
            val movies = units.filter { it.isMovie }.map { it.mediaItemId }.toSet()
            val episodes = units.filter { !it.isMovie }
            val shows = episodes.map { it.mediaItemId }.toSet()
            if (movies.size == 1 && shows.isEmpty()) {
                titles[movies.first()]?.let {
                    return if (paused) MobileStrings.coreOfflineSummaryPausedMovie(it) else MobileStrings.coreOfflineSummaryDownloadingMovie(it)
                }
            }
            if (movies.isEmpty() && shows.size == 1) {
                titles[shows.first()]?.let {
                    return if (paused) {
                        MobileStrings.coreOfflineSummaryPausedShowEpisodes(it, episodes.size)
                    } else {
                        MobileStrings.coreOfflineSummaryDownloadingShowEpisodes(it, episodes.size)
                    }
                }
            }
            val subject = when {
                shows.isEmpty() -> MobileStrings.coreOfflineSummarySubjectMovies(movies.size)
                movies.isEmpty() && shows.size == 1 -> MobileStrings.coreOfflineSummarySubjectEpisodes(episodes.size)
                movies.isEmpty() -> MobileStrings.coreOfflineSummarySubjectShowsEpisodes(shows.size, episodes.size)
                else -> MobileStrings.coreOfflineSummarySubjectMoviesAndEpisodes(movies.size, episodes.size)
            }
            return if (paused) MobileStrings.coreOfflineSummaryPausedSubject(subject) else MobileStrings.coreOfflineSummaryDownloadingSubject(subject)
        }
    }
}
