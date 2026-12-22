package io.movieclaw.android.feature.detail

import io.movieclaw.android.core.model.SubtitleGenCandidateView
import io.movieclaw.android.i18n.MobileStrings
import io.movieclaw.core.i18n.AppLocale

/**
 * AI 字幕生成的文案与格式化（逐字照 iOS `TrackGenText` / Web `subtitle-gen-panel.tsx`，
 * 「同一条轨在三端叫同一个名字」）。这些是**用户可见文案**，不要在别处另写一套。
 */
internal object SubtitleGenText {

    /** 可选的输出语言（12 项，token → 本地化名称；与服务端 tasks.py 同一张表） */
    val outputLanguages: List<Pair<String, String>>
        get() = listOf(
            "chs" to MobileStrings.detailSubgenLangChs(),
            "cht" to MobileStrings.detailSubgenLangCht(),
            "eng" to MobileStrings.detailSubgenLangEng(),
            "jpn" to MobileStrings.detailSubgenLangJpn(),
            "kor" to MobileStrings.detailSubgenLangKor(),
            "fre" to MobileStrings.detailSubgenLangFre(),
            "ger" to MobileStrings.detailSubgenLangGer(),
            "spa" to MobileStrings.detailSubgenLangSpa(),
            "ita" to MobileStrings.detailSubgenLangIta(),
            "por" to MobileStrings.detailSubgenLangPor(),
            "rus" to MobileStrings.detailSubgenLangRus(),
            "tha" to MobileStrings.detailSubgenLangTha(),
        )

    /** 候选字幕的语言码 → 本地化名称（比输出语言多几个别名；未收录的原样大写） */
    private fun candidateLanguageName(code: String?): String? = when (code?.lowercase()) {
        "chi" -> MobileStrings.detailSubgenLangChi()
        "chs" -> MobileStrings.detailSubgenLangChs()
        "cht" -> MobileStrings.detailSubgenLangCht()
        "eng" -> MobileStrings.detailSubgenLangEng()
        "fre", "fra" -> MobileStrings.detailSubgenLangFre()
        "ger" -> MobileStrings.detailSubgenLangGer()
        "ita" -> MobileStrings.detailSubgenLangIta()
        "jpn" -> MobileStrings.detailSubgenLangJpn()
        "kor" -> MobileStrings.detailSubgenLangKor()
        "por" -> MobileStrings.detailSubgenLangPor()
        "rus" -> MobileStrings.detailSubgenLangRus()
        "spa" -> MobileStrings.detailSubgenLangSpa()
        "tha" -> MobileStrings.detailSubgenLangTha()
        else -> null
    }

    private val formatNames = mapOf(
        "hdmv_pgs_subtitle" to "PGS", "dvd_subtitle" to "VobSub",
        "subrip" to "SRT", "srt" to "SRT", "ass" to "ASS", "ssa" to "SSA",
        "webvtt" to "VTT", "vtt" to "VTT",
    )

    private fun provenanceName(provenance: String): String = when (provenance) {
        "original" -> MobileStrings.detailSubgenProvOriginal()
        "pgs_ocr" -> MobileStrings.detailSubgenProvPgsOcr()
        "ai" -> MobileStrings.detailSubgenProvAi()
        "ai_bilingual" -> MobileStrings.detailSubgenProvAiBilingual()
        else -> provenance
    }

    /** 五阶段清单（当前节点右侧标「进行中」）；OCR 任务首阶段改名 */
    val stages: List<String>
        get() = listOf(
            MobileStrings.detailSubgenStagePrepare(),
            MobileStrings.detailSubgenStageGlossary(),
            MobileStrings.detailSubgenStageTranslate(),
            MobileStrings.detailSubgenStageValidate(),
            MobileStrings.detailSubgenStageSave(),
        )
    val stageOcr: String get() = MobileStrings.detailSubgenStageOcr()

    private val phaseStages = mapOf(
        "preparing" to 0, "extracting" to 0, "ocr" to 0, "syncing" to 0,
        "glossary" to 1, "translating" to 2, "validating" to 3, "compressing" to 3,
        "writing" to 4, "refreshing" to 4,
    )

    /** 当前阶段下标（未命中记 0，同 iOS） */
    fun stageIndex(phase: String): Int = phaseStages[phase] ?: 0

    fun outputLanguage(token: String): String =
        outputLanguages.firstOrNull { it.first == token }?.second ?: token.uppercase()

    /** 输出语言标签：单选=语言名；双语=`{主} + {次}双语` */
    fun outputLabel(target: String, secondary: String?): String = if (secondary.isNullOrBlank()) {
        outputLanguage(target)
    } else {
        MobileStrings.detailSubgenBilingualLabel(outputLanguage(target), outputLanguage(secondary))
    }

    /** 候选字幕的显示名：`{语言} · {格式} · {来源} · {内封|外挂} {身份}[ · 需先识别]` */
    fun candidateLabel(candidate: SubtitleGenCandidateView): String {
        val language = candidateLanguageName(candidate.language)
            ?: candidate.language?.takeIf { it.isNotBlank() }?.uppercase() ?: MobileStrings.detailSubgenUnknownLanguage()
        val format = formatNames[candidate.format?.lowercase()]
            ?: candidate.format?.takeIf { it.isNotBlank() }?.uppercase() ?: MobileStrings.detailSubgenUnknownFormat()
        val provenance = provenanceName(candidate.provenance)
        val identity = if (candidate.kind == "embedded") {
            MobileStrings.detailSubgenEmbeddedTrack((candidate.key.toIntOrNull()?.plus(1) ?: candidate.key).toString())
        } else {
            MobileStrings.detailSubgenExternalTrack(candidate.key)
        }
        val ocr = if (candidate.requiresOcr) MobileStrings.detailSubgenOcrRequiredSuffix() else ""
        return "$language · $format · $provenance · $identity$ocr"
    }

    /** 参考字幕引用的短名（进度行用）：内封轨道 N / 文件名 */
    fun sourceKeyLabel(key: String?): String {
        if (key.isNullOrBlank()) return "—"
        if (key.startsWith("embedded:")) {
            val index = key.removePrefix("embedded:").toIntOrNull()
            return if (index == null) MobileStrings.detailSubgenEmbeddedSubtitle() else MobileStrings.detailSubgenSourceEmbeddedTrack(index + 1)
        }
        if (key.startsWith("external:")) return key.removePrefix("external:")
        return key
    }

    /** 运行中徽章的文案（phase + percent；逐字照 iOS `runningBadgeText`） */
    fun runningBadgeText(phase: String, percent: Float?, extractQueued: Boolean): String {
        val p = percent?.takeIf { it.isFinite() }?.coerceIn(0f, 100f)?.toInt()
        return when (phase) {
            "translating" -> if (p != null) MobileStrings.detailSubgenBadgeAiPercent(p) else MobileStrings.detailSubgenBadgeTranslating()
            "extracting" -> when {
                extractQueued -> MobileStrings.detailSubgenBadgeExtractQueued()
                p != null -> MobileStrings.detailSubgenBadgeReadPercent(p)
                else -> MobileStrings.detailSubgenBadgeReading()
            }
            "preparing" -> MobileStrings.detailSubgenBadgePreparing()
            "ocr" -> MobileStrings.detailSubgenBadgeRecognizing()
            "syncing" -> MobileStrings.detailSubgenBadgeSyncing()
            "glossary" -> MobileStrings.detailSubgenBadgeGlossary()
            "validating" -> MobileStrings.detailSubgenBadgeValidating()
            "compressing" -> MobileStrings.detailSubgenBadgeCompressing()
            "writing" -> MobileStrings.detailSubgenBadgeWriting()
            "refreshing" -> MobileStrings.detailSubgenBadgeRefreshing()
            else -> MobileStrings.detailSubgenBadgeGenerating()
        }
    }

    /** token 估算：约 1,234 token / 约 12.3k token / 约 45k token */
    fun tokenEstimate(tokens: Long): String = when {
        tokens < 1_000 -> MobileStrings.detailSubgenTokenEstimate(grouped(tokens))
        tokens < 10_000 -> MobileStrings.detailSubgenTokenEstimateDecimal(tokens / 1000.0)
        else -> MobileStrings.detailSubgenTokenEstimateK(tokens / 1000)
    }

    /** 时长：45 秒 / 3 分 20 秒 / 2 小时 5 分 */
    fun duration(seconds: Long): String = when {
        seconds < 60 -> MobileStrings.detailSubgenDurationSeconds(seconds)
        seconds < 3_600 -> MobileStrings.detailSubgenDurationMinutesSeconds(seconds / 60, seconds % 60)
        else -> MobileStrings.detailSubgenDurationHoursMinutes(seconds / 3_600, (seconds % 3_600) / 60)
    }

    /** 千分位（对白条数、token 数） */
    fun grouped(value: Long): String = "%,d".format(AppLocale.javaLocale(), value)

    /** 文件名是不是 AI 字幕产物（`{stem}.ai.srt` / `.ai-xxx.srt`；同 iOS/网页） */
    fun isAiSubtitle(fileName: String): Boolean = fileName.lowercase()
        .split('.')
        .any { it == "ai" || it.startsWith("ai-") }
}
