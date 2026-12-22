package io.movieclaw.core.playback

import io.movieclaw.core.i18n.CoreStrings
import io.movieclaw.core.model.generated.PlaybackArtifactUploadView
import io.movieclaw.core.model.generated.PlaybackDiagnosticsView
import io.movieclaw.core.model.generated.PlaybackSessionView
import java.util.Locale

/**
 * 播放诊断面板的内容（对照 Apple 端 PlayerDiagnosticsPanel 与 Web diagnostics-panel.tsx）。
 *
 * 用户报「放不出来 / 很卡」时截这一张：源规格、处理方式、有没有走显卡、掉帧、会话 id、判定理由，
 * 以及本机用的哪个解码器。每一节先摆「源是什么」（[DiagLine.Kind.Source]），下一行「→ 做了什么」
 * （[DiagLine.Kind.Action]）。纯函数：手机、电视只负责画，内容单测直接覆盖。
 */
data class DiagLine(val text: String, val kind: Kind = Kind.Plain, val alert: Boolean = false) {
    enum class Kind { Source, Action, Plain, Muted }
}

data class DiagSection(val title: String?, val lines: List<DiagLine>)

/** 本机引擎此刻的读数（控制器每秒采一次） */
data class EngineReading(
    val engine: String,
    /** 「→」下面的细节：通路、解码器、画面、音频交付…… */
    val details: List<String> = emptyList(),
    val droppedFrames: Long? = null,
    val totalFrames: Long? = null,
    val bitrateBps: Long? = null,
    val downlinkBps: Long? = null,
    val bufferedSeconds: Double = 0.0,
    val positionSeconds: Double = 0.0,
)

/** 起播状态与本次播放累计的卡顿（同 Web qoe.ts 口径：不含跳转造成的等待） */
data class PlaybackLive(
    val phase: Phase,
    val paused: Boolean,
    val activeSessionId: String?,
    val playsOriginalFile: Boolean,
    val currentAudio: String?,
    val rebufferCount: Long = 0,
    val rebufferMs: Long = 0,
)

object DiagnosticsReport {
    private fun tierLabelOf(tier: Long?): String = when (tier) {
        0L -> CoreStrings.diagTierDirect()
        1L -> CoreStrings.diagTierRemux()
        2L -> CoreStrings.diagTierAudioTranscode()
        3L -> CoreStrings.diagTierHardware()
        4L -> CoreStrings.diagTierSoftware()
        else -> CoreStrings.diagTierUnknown()
    }

    private fun processingLabelOf(mode: String): String = when (mode) {
        "direct" -> CoreStrings.diagProcessingDirect()
        "remux" -> CoreStrings.diagProcessingRemux()
        "audio-transcode" -> CoreStrings.diagProcessingAudioTranscode()
        "transcode-pending" -> CoreStrings.diagProcessingTranscodePending()
        "local-hardware" -> CoreStrings.diagProcessingLocalHardware()
        "local-software" -> CoreStrings.diagProcessingLocalSoftware()
        "remote-hardware" -> CoreStrings.diagProcessingRemoteHardware()
        else -> mode
    }

    private fun locationLabelOf(loc: String): String = when (loc) {
        "client" -> CoreStrings.diagLocationClient()
        "nas" -> CoreStrings.diagLocationNas()
        "remote_worker" -> CoreStrings.diagLocationRemoteWorker()
        else -> loc
    }

    private fun jobStateLabelOf(state: String): String = when (state) {
        "job.pending" -> CoreStrings.diagJobPending()
        "job.accepted" -> CoreStrings.diagJobAccepted()
        "job.progress" -> CoreStrings.diagJobProgress()
        "job.failed" -> CoreStrings.diagJobFailed()
        "job.finished" -> CoreStrings.diagJobFinished()
        else -> state
    }

    fun build(
        session: PlaybackSessionView?,
        server: PlaybackDiagnosticsView?,
        engine: EngineReading,
        live: PlaybackLive,
    ): List<DiagSection> {
        if (session == null) return listOf(DiagSection(null, listOf(DiagLine(CoreStrings.diagEstablishingSession(), DiagLine.Kind.Muted))))
        val decision = session.decision
        val source = session.source
        val tierLabel = tierLabelOf(decision.tier)
        val sections = mutableListOf<DiagSection>()

        sections += DiagSection(CoreStrings.diagSectionEngine(), listOf(src(engine.engine)) + engine.details.map(::act))

        sections += DiagSection(
            CoreStrings.diagSectionStream(),
            buildList {
                add(src(listOfNotNull((source?.container ?: decision.container ?: CoreStrings.diagUnknown()).uppercase(Locale.ROOT), mbps(source?.bitRate)).joinToString(" · ")))
                add(
                    act(
                        when {
                            live.playsOriginalFile && decision.tier != 0L -> CoreStrings.diagStreamLocalOverride(tierLabel)
                            decision.tier == 0L -> CoreStrings.diagTierDirect()
                            else -> CoreStrings.diagStreamHlsTarget(tierLabel)
                        },
                    ),
                )
                if (decision.degradedFrom != null) add(act(CoreStrings.diagStreamDegraded(), alert = true))
            },
        )

        sections += DiagSection(
            CoreStrings.diagSectionExecution(),
            buildList {
                val direct = live.activeSessionId == null
                val fallbackMode = when {
                    direct -> "direct"
                    decision.tier == 1L -> "remux"
                    decision.tier == 2L -> "audio-transcode"
                    session.hwBackend != null -> "transcode-pending"
                    else -> "local-software"
                }
                val mode = server?.processingMode?.takeIf { it.isNotEmpty() } ?: fallbackMode
                add(src(processingLabelOf(mode)))
                val locationText = server?.let { locationLabelOf(it.executionLocation) }
                    ?: if (direct) CoreStrings.diagLocationClientDirect() else CoreStrings.diagLocationReading()
                add(act(CoreStrings.diagExecLocation(locationText)))
                (server?.backend ?: session.hwBackend)?.let { backend ->
                    add(act(CoreStrings.diagExecBackend(backend + (server?.encoder?.let { " · $it" } ?: ""))))
                }
                server?.workerId?.let { worker ->
                    val statusSuffix = when (server.workerOnline) {
                        true -> CoreStrings.diagExecWorkerOnline()
                        false -> CoreStrings.diagExecWorkerOffline()
                        null -> CoreStrings.diagExecWorkerSwitching()
                    }
                    add(act(CoreStrings.diagExecWorkerLine(worker + statusSuffix)))
                }
                if (server?.workerVersion != null || server?.ffmpegVersion != null) {
                    add(act(listOfNotNull(server.workerVersion?.let { "Worker $it" }, server.ffmpegVersion?.let { "ffmpeg $it" }).joinToString(" · ")))
                }
                server?.jobId?.let { job ->
                    val jobBody = job + (server.jobState?.let { " · ${jobStateLabelOf(it)}" } ?: "") + (server.jobSpeed?.let { " · $it" } ?: "")
                    add(act(CoreStrings.diagExecJobLine(jobBody)))
                }
                server?.jobExitCode?.let { add(act(CoreStrings.diagExecFfmpegExitCode(it), alert = true)) }
                server?.jobError?.takeIf { it != server.sessionError }?.let { add(act(CoreStrings.diagExecWorkerLine(it), alert = true)) }
                server?.jobStderrTail?.let { add(act(CoreStrings.diagExecFfmpegStderr(it), alert = true)) }
                server?.sessionError?.let { add(act(it, alert = true)) }
            },
        )

        sections += DiagSection(
            CoreStrings.diagSectionVideo(),
            buildList {
                if (source != null) {
                    add(src(listOfNotNull(source.resolution, source.videoCodec?.uppercase(Locale.ROOT), source.hdr, source.frameRate?.let { "%s fps".format(Locale.US, trim(it)) }).joinToString(" · ")))
                }
                decision.video?.let { video ->
                    if (video.action == "copy" || live.playsOriginalFile) {
                        add(act(CoreStrings.diagDirectCopy()))
                    } else {
                        val parts = buildString {
                            append((video.codec ?: "h264").uppercase(Locale.ROOT))
                            video.height?.let { append(" ${it}p") }
                            append(session.hwBackend?.let { " · $it" } ?: CoreStrings.diagVideoSoftwareSuffix())
                            if (video.toneMap) append(CoreStrings.diagVideoToneMapSuffix())
                            video.bitrateCapBps?.let { append(CoreStrings.diagVideoBitrateCapSuffix(it / 1_000_000.0)) }
                        }
                        add(act(CoreStrings.diagTranscodeFormat(parts)))
                    }
                    if (video.burnSubtitle != null) add(act(CoreStrings.diagVideoBurnedSubtitles()))
                }
                val dropped = engine.droppedFrames
                val total = engine.totalFrames
                val ratio = if (dropped != null && total != null && total > 0) dropped.toDouble() / total else 0.0
                add(DiagLine(CoreStrings.diagVideoDroppedFrames(dropped?.let { "$it / ${total ?: "?"}" } ?: "—"), alert = ratio > 0.02))
            },
        )

        val track = decision.audioTracks.firstOrNull { it.ref == (live.currentAudio ?: decision.audio?.trackRef) }
        sections += DiagSection(
            CoreStrings.diagSectionAudio(),
            buildList {
                track?.let {
                    add(src(listOfNotNull(LanguageLabel.of(it.language), it.codec?.uppercase(Locale.ROOT), it.channels?.let { c -> CoreStrings.diagAudioChannels(c) }).joinToString(" ") + if (it.isDefault) CoreStrings.diagAudioDefaultSuffix() else ""))
                }
                decision.audio?.let { audio ->
                    add(
                        act(
                            if (audio.action == "copy" || live.playsOriginalFile) {
                                CoreStrings.diagDirectCopy()
                            } else {
                                val fmt = (audio.codec ?: "aac").uppercase(Locale.ROOT) +
                                    (audio.channels?.let { " ${CoreStrings.diagAudioChannels(it)}" } ?: "") +
                                    (if (audio.downmix) CoreStrings.diagAudioDownmixSuffix() else "")
                                CoreStrings.diagTranscodeFormat(fmt)
                            },
                        ),
                    )
                }
            },
        )

        sections += DiagSection(
            CoreStrings.diagSectionTransfer(),
            listOf(
                DiagLine(
                    listOfNotNull(
                        mbps(engine.bitrateBps)?.let { CoreStrings.diagTransferLiveBitrate(it) },
                        // 「带宽」是线路能跑多快（缓冲满了也保持实测值），不是此刻在下多快
                        bandwidth(engine.downlinkBps)?.let { CoreStrings.diagTransferBandwidth(it) },
                        CoreStrings.diagTransferBuffered(engine.bufferedSeconds),
                        CoreStrings.diagTransferPlayhead(engine.positionSeconds),
                    ).joinToString(" · "),
                ),
                DiagLine(
                    when {
                        live.phase == Phase.Buffering -> CoreStrings.diagTransferStateBuffering()
                        live.paused -> CoreStrings.diagTransferStatePaused()
                        else -> CoreStrings.diagTransferStatePlaying()
                    },
                ),
                DiagLine(
                    CoreStrings.diagTransferRebufferCount(live.rebufferCount) +
                        if (live.rebufferCount > 0) CoreStrings.diagTransferRebufferTotalSuffix(live.rebufferMs / 1000.0) else "",
                ),
                DiagLine(CoreStrings.diagTransferSession(live.activeSessionId ?: CoreStrings.diagTransferNoSession()), DiagLine.Kind.Muted),
            ),
        )

        val total = server?.totalSegments
        if (server != null && total != null) {
            sections += DiagSection(
                CoreStrings.diagSectionSegments(),
                buildList {
                    add(
                        src(
                            server.pendingSegments.firstOrNull()?.let { CoreStrings.diagSegmentsPending(segment(it)) }
                                ?: server.requestedSegment?.let { CoreStrings.diagSegmentsRequested(segment(it)) }
                                ?: CoreStrings.diagSegmentsNoPending(),
                        ),
                    )
                    add(act(CoreStrings.diagSegmentsProduced(segment(server.highestProducedSegment), segment(server.headSegment), total)))
                    server.leadSeconds?.let { lead ->
                        add(
                            act(
                                CoreStrings.diagSegmentsLead(Math.round(lead)) + when {
                                    "lead" in server.pauseReasons -> CoreStrings.diagSegmentsPauseLeadSuffix()
                                    "disk" in server.pauseReasons -> CoreStrings.diagSegmentsPauseDiskSuffix()
                                    else -> ""
                                },
                            ),
                        )
                    }
                    add(
                        act(
                            CoreStrings.diagSegmentsCache(bytes(server.cacheBytes)) +
                                if (server.cacheHit) CoreStrings.diagSegmentsCacheHitSuffix(server.cachedSegments) else "",
                        ),
                    )
                    server.failedSegments.firstOrNull()?.let { failed ->
                        val suffix = if (server.failedSegments.size > 1) CoreStrings.diagSegmentsMultipleSuffix(server.failedSegments.size) else CoreStrings.diagSegmentsRetryUploadSuffix()
                        add(act(CoreStrings.diagSegmentsCurrentGap(segment(failed)) + suffix, alert = true))
                    }
                    server.historicalFailedSegments.firstOrNull()?.let { historical ->
                        val suffix = if (server.historicalFailedSegments.size > 1) CoreStrings.diagSegmentsMultipleSuffix(server.historicalFailedSegments.size) else CoreStrings.diagSegmentsBehindPlayheadSuffix()
                        add(act(CoreStrings.diagSegmentsHistoricalFailure(segment(historical)) + suffix))
                    }
                    server.recentUploads.firstOrNull()?.let { add(act(CoreStrings.diagSegmentsRecentUpload(uploadLabel(it)), alert = it.status >= 400)) }
                    server.segmentWaitMs?.let { wait ->
                        add(act(CoreStrings.diagSegmentsRecentWait(wait / 1000.0) + (server.segmentStatus?.let { " · HTTP $it" } ?: "")))
                    }
                },
            )
        }

        if (decision.reason.isNotBlank()) sections += DiagSection(null, listOf(DiagLine(decision.reason, DiagLine.Kind.Muted)))
        return sections
    }

    private fun src(text: String) = DiagLine(text, DiagLine.Kind.Source)
    private fun act(text: String, alert: Boolean = false) = DiagLine(text, DiagLine.Kind.Action, alert)

    internal fun mbps(bps: Long?): String? {
        if (bps == null || bps <= 0) return null
        return if (bps >= 10_000_000) "%.0f Mbps".format(Locale.US, bps / 1_000_000.0) else "%.1f Mbps".format(Locale.US, bps / 1_000_000.0)
    }

    private fun bandwidth(bps: Long?): String? = mbps(bps)

    private fun trim(value: Double): String = if (value % 1.0 == 0.0) value.toLong().toString() else "%.3f".format(Locale.US, value).trimEnd('0').trimEnd('.')

    internal fun segment(index: Long?): String = if (index == null || index < 0) "—" else "seg%05d".format(Locale.US, index)

    internal fun bytes(value: Long): String = when {
        value >= 1L shl 30 -> "%.1f GB".format(Locale.US, value / (1L shl 30).toDouble())
        value >= 1L shl 20 -> "%.1f MB".format(Locale.US, value / (1L shl 20).toDouble())
        value >= 1L shl 10 -> "%.0f KB".format(Locale.US, value / (1L shl 10).toDouble())
        else -> "$value B"
    }

    /** 「seg00012.m4s · 成功 · 2.1 MB · 2.1 MB 期望」（同 Web uploadLabel） */
    private fun uploadLabel(upload: PlaybackArtifactUploadView): String {
        val status = if (upload.status == 201L) CoreStrings.diagUploadSuccess() else "HTTP ${upload.status}"
        val expected = upload.contentLength?.let { CoreStrings.diagUploadExpected(bytes(it)) } ?: if (upload.transferEncoding == "chunked") "chunked" else null
        return listOfNotNull(upload.name, status, bytes(upload.receivedBytes), expected).joinToString(" · ")
    }
}
