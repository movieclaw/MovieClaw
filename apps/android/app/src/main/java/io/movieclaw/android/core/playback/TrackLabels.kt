package io.movieclaw.android.core.playback

import io.movieclaw.android.i18n.MobileStrings

/**
 * 语言代码 → 本地化语言名（对应 Web `lib/language-labels.ts` / iOS `LanguageLabel`）：
 * **同一条轨在详情页与播放器里必须叫同一个名字**，否则用户会觉得「跟服务端不一致」。
 */
object LanguageLabel {
    /** 未知语言（und）与空值返回 null，由调用方决定占位文案 */
    fun of(code: String?): String? {
        val c = code?.trim().orEmpty()
        if (c.isEmpty() || c.equals("und", ignoreCase = true)) return null
        return when (c.lowercase()) {
            "chs" -> MobileStrings.coreLangChs()
            "cht" -> MobileStrings.coreLangCht()
            "chi", "zho", "cmn" -> MobileStrings.coreLangChi()
            "yue" -> MobileStrings.coreLangYue()
            "eng" -> MobileStrings.coreLangEng()
            "jpn" -> MobileStrings.coreLangJpn()
            "kor" -> MobileStrings.coreLangKor()
            "fre", "fra" -> MobileStrings.coreLangFre()
            "ger", "deu" -> MobileStrings.coreLangGer()
            "spa" -> MobileStrings.coreLangSpa()
            "rus" -> MobileStrings.coreLangRus()
            "ita" -> MobileStrings.coreLangIta()
            "por" -> MobileStrings.coreLangPor()
            "tha" -> MobileStrings.coreLangTha()
            "hin" -> MobileStrings.coreLangHin()
            else -> c
        }
    }
}

/**
 * 播放器里一条可选轨的名字与可用性，与 iOS `PlayerTracks` 同口径：
 *   · 音轨：`语言 · 编码 · 声道`（语言放最前——用户找的是「国语还是日语」）
 *   · 字幕：`语言 · 类型`（文本/特效/图形），语言缺失时退回轨引用
 *   · 放不了/拿不到的轨**不藏起来**，而是置灰写明原因：点了没反应比置灰更让人困惑
 */
object TrackLabels {

    private fun channelLabel(channels: Int): String = when (channels) {
        1 -> MobileStrings.coreTrackMono()
        2 -> MobileStrings.coreTrackStereo()
        6 -> "5.1"
        8 -> "7.1"
        else -> MobileStrings.coreTrackChannels(channels)
    }

    private fun subtitleKindLabel(kind: String?): String? = when (kind?.lowercase()) {
        "vtt" -> MobileStrings.coreTrackSubText()
        "ass", "ssa" -> MobileStrings.coreTrackSubStyled()
        "pgs" -> MobileStrings.coreTrackSubImage()
        else -> null
    }

    fun audio(language: String?, codec: String?, channels: Int?, ref: String): String {
        val name = LanguageLabel.of(language) ?: refLabel(ref, MobileStrings.coreTrackAudioPrefix(), MobileStrings.coreTrackUnknownAudio())
        val rest = buildList {
            if (!codec.isNullOrBlank()) add(codec.uppercase())
            if (channels != null && channels > 0) add(channelLabel(channels))
        }
        return (listOf(name) + rest).joinToString(" · ")
    }

    /**
     * 字幕轨的名字。**优先用文件自带的标题**（服务端把 `title` 贯通到客户端，iOS / 网页同口径）：
     * 文件里常写「简体中文」「简英双语」「SDH」这类比语言码更准的名字；没有标题才退回
     * 语言码 → 轨引用。强制轨在末尾打「强制」（iOS `SubtitleOption.detail` 同款）。
     */
    fun subtitle(
        language: String?,
        kind: String?,
        ref: String,
        isAi: Boolean,
        title: String? = null,
        isForced: Boolean = false,
    ): String {
        val name = title?.trim()?.takeIf { it.isNotEmpty() }
            ?: LanguageLabel.of(language)
            ?: refLabel(ref, MobileStrings.coreTrackEmbeddedPrefix(), MobileStrings.coreTrackUnknownLanguage())
        val kindLabel = subtitleKindLabel(kind)
        return (
            listOfNotNull(name, kindLabel) +
                listOfNotNull(
                    if (isAi) MobileStrings.coreTrackAiGenerated() else null,
                    if (isForced) MobileStrings.coreTrackForced() else null,
                )
            ).joinToString(" · ")
    }

    /** 没有语言标记时的兜底名：外挂轨用文件名，内封轨用序号 */
    private fun refLabel(ref: String, embeddedPrefix: String, fallback: String): String = when {
        ref.startsWith("external:") -> ref.removePrefix("external:")
        ref.startsWith("embedded:") -> "$embeddedPrefix ${ref.removePrefix("embedded:")}"
        else -> fallback
    }
}
