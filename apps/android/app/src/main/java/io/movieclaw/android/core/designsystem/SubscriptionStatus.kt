package io.movieclaw.android.core.designsystem

import androidx.compose.ui.graphics.Color
import io.movieclaw.android.core.model.SubscriptionView
import io.movieclaw.android.i18n.MobileStrings

/**
 * 订阅状态的**唯一说法与配色**（iOS `SubscriptionStatusMeta` 的对应物）：
 * 发现页详情、订阅列表、订阅详情页说的必须是同一套词，否则同一个订阅在三处三个叫法。
 */
fun SubscriptionView.statusLabel(): String = when (status) {
    "completed" -> if (media.kind == "tv") MobileStrings.coreSubStatusCollected() else MobileStrings.coreUiRibbonOwned()
    "paused" -> MobileStrings.coreSubStatusPaused()
    else -> MobileStrings.coreSubStatusTracking()
}

fun SubscriptionView.statusColor(): Color = when (status) {
    "completed" -> Ok
    "paused" -> Warning
    // iOS：追踪中用 #6AA7FF（不是纯强调色，蓝色更「进行中」）
    else -> Color(0xFF6AA7FF)
}

/**
 * 进度一句话：回答「还缺多少 / 入库了多少」（iOS `SubscriptionStatusMeta.progressNote` 的对应物）。
 * 订阅弹层的管理态与订阅列表都用它，避免同一件事两处两种说法。
 */
fun progressNote(sub: SubscriptionView): String {
    val p = sub.progress
    if (sub.status == "paused") return MobileStrings.coreSubNotePaused()
    val inPipeline = p.grabbed + p.downloaded
    val isMovie = sub.media.kind == "movie"
    if (p.wanted == 0) {
        if (isMovie) {
            return when {
                p.imported > 0 -> MobileStrings.coreUiRibbonOwned()
                inPipeline > 0 -> MobileStrings.coreSubNoteSchedulingDownload()
                else -> MobileStrings.coreSubStatusCollected()
            }
        }
        if (inPipeline > 0) return MobileStrings.coreSubNoteDownloadingAndImported(inPipeline, p.imported)
        if (sub.status == "active") return MobileStrings.coreSubNoteWaitingNewEpisodes()
        return if (p.imported > 0) {
            MobileStrings.coreSubNoteAllEpisodesImported(p.total)
        } else {
            MobileStrings.coreSubNoteAllEpisodesScheduled(p.total)
        }
    }
    if (isMovie) return MobileStrings.coreSubNoteSearchingReleases()
    return MobileStrings.coreSubNoteMissingAndImported(p.wanted, p.imported)
}
