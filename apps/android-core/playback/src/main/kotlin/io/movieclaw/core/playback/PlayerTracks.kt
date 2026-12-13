package io.movieclaw.core.playback

import io.movieclaw.core.i18n.CoreStrings
import io.movieclaw.core.model.generated.AudioTrackView
import io.movieclaw.core.model.generated.SubtitlePlanView

// 轨道清单与菜单文案：逐条对照 Apple 端 Shared/Player/PlayerTracks.swift 与 TVPlayerPanel.swift 的 TVSubtitleSections。

/** 语言代码 → 中文名（同 Web `lib/language-labels.ts`：同一条轨在详情页与播放器里叫同一个名字） */
object LanguageLabel {
    /** 未知语言（und）与空值返回 null，由调用方决定占位文案；认不出的代码原样给 */
    fun of(code: String?): String? {
        if (code.isNullOrEmpty() || code == "und") return null
        return when (code.lowercase()) {
            "chs" -> CoreStrings.playbackLangChs()
            "cht" -> CoreStrings.playbackLangCht()
            "chi", "zho", "cmn" -> CoreStrings.playbackLangChi()
            "yue" -> CoreStrings.playbackLangYue()
            "eng" -> CoreStrings.playbackLangEng()
            "jpn" -> CoreStrings.playbackLangJpn()
            "kor" -> CoreStrings.playbackLangKor()
            "fre", "fra" -> CoreStrings.playbackLangFre()
            "ger", "deu" -> CoreStrings.playbackLangGer()
            "spa" -> CoreStrings.playbackLangSpa()
            "rus" -> CoreStrings.playbackLangRus()
            "ita" -> CoreStrings.playbackLangIta()
            "por" -> CoreStrings.playbackLangPor()
            "tha" -> CoreStrings.playbackLangTha()
            "hin" -> CoreStrings.playbackLangHin()
            else -> code
        }
    }
}

/** 字幕菜单里的一条可选轨。[ref] 是中性轨引用（embedded:N / external:文件名），同时用作轨记忆的值 */
data class SubtitleOption(
    val ref: String,
    val label: String,
    /** vtt（文本）/ ass（特效）/ pgs（图形） */
    val kind: String,
    /** 服务端地址（已带签名 token，原格式）；引擎自己读到的内封轨为空 */
    val path: String,
    val language: String?,
    val isDefault: Boolean,
    val isAi: Boolean,
    val title: String? = null,
    val isForced: Boolean = false,
) {
    /** 内封轨的数组下标（embedded:N → N）；外挂轨为 null */
    val embeddedIndex: Int? get() = embeddedIndexOf(ref)

    val displayTitle: String
        get() {
            title?.trim()?.takeIf { it.isNotEmpty() }?.let { return it }
            embeddedIndex?.let { return CoreStrings.playbackSubtitleEmbeddedTrack(it + 1) }
            if (ref.startsWith(EXTERNAL)) return ref.removePrefix(EXTERNAL)
            return label
        }

    val detail: String
        get() {
            val parts = mutableListOf(LanguageLabel.of(language) ?: CoreStrings.playbackSubtitleUnknownLanguage(), formatLabel(kind))
            val index = embeddedIndex
            if (index != null) {
                val trackLabel = CoreStrings.playbackSubtitleEmbeddedTrack(index + 1)
                val hasCustomTitle = !title?.trim().isNullOrEmpty() && title.trim() != trackLabel
                parts += if (!hasCustomTitle) CoreStrings.playbackSubtitleEmbedded() else trackLabel
            } else if (ref.startsWith(EXTERNAL)) {
                parts += CoreStrings.playbackSubtitleExternal()
            }
            if (isAi) parts += CoreStrings.playbackSubtitleAiTranslated()
            if (isDefault) parts += CoreStrings.playbackSubtitleDefault()
            if (isForced) parts += CoreStrings.playbackSubtitleForced()
            return parts.joinToString(" · ")
        }

    private companion object {
        fun formatLabel(kind: String): String = when (kind) {
            "vtt" -> "WebVTT"
            "ass" -> "ASS"
            "pgs" -> CoreStrings.playbackSubtitleFormatPgs()
            "text" -> CoreStrings.playbackSubtitleFormatText()
            else -> kind
        }
    }
}

/** 拿不到的轨（连同中文原因）：菜单里置灰展示，而不是给一个点了没反应的选项 */
data class UnavailableSubtitle(val ref: String, val label: String, val reason: String)

/** 引擎（Exo）读到的一条内封轨，用来把服务端清单里没有的轨补进菜单 */
data class EngineTrack(
    val title: String?,
    val language: String?,
    /** 字幕：MIME（application/pgs、text/x-ssa、application/cea-608……）；音轨：编码名 */
    val codec: String,
    val isDefault: Boolean = false,
    val isForced: Boolean = false,
    val channels: Int? = null,
)

/** Exo 读到的一条音轨，用于把服务端的 embedded:N 对回真正的分组。 */
data class EngineAudioTrack(
    val language: String?,
    val codec: String?,
    val channels: Int?,
    val id: String? = null,
)

data class SubtitleTracks(
    val options: List<SubtitleOption> = emptyList(),
    val unavailable: List<UnavailableSubtitle> = emptyList(),
) {
    /** 选哪条轨：优先上次记住的（"off" = 用户明确关掉，必须尊重），其次服务端裁决的默认轨；都没有就不自动开 */
    fun initialSelection(remembered: String?): String? {
        if (remembered == "off") return null
        if (remembered != null && options.any { it.ref == remembered }) return remembered
        return options.firstOrNull { it.isDefault }?.ref
    }

    /**
     * 把 Exo 读到、清单里还没有的内封字幕轨补进来（服务端不提供的 DVB / VobSub、视频里带的隐藏字幕）。
     * Exo 自己读容器、自己画内封字幕，这些轨不需要服务端地址。内封轨按编号排在前、外挂轨在后（同服务端口径）。
     * 返回补过之后的清单（没变返回 null）
     */
    fun adoptEngineSubtitles(tracks: List<EngineTrack>): SubtitleTracks? {
        var options = options
        var unavailable = unavailable
        var changed = false
        tracks.forEachIndexed { index, track ->
            val ref = "embedded:$index"
            val existing = options.indexOfFirst { it.ref == ref }
            if (existing >= 0) {
                val option = options[existing]
                val title = track.title?.trim()?.takeIf { it.isNotEmpty() }
                var updated = option
                if (option.title.isNullOrBlank() && title != null) {
                    updated = updated.copy(title = title, label = "$title · ${KIND_LABELS[option.kind] ?: option.kind}")
                }
                if (track.isForced && !option.isForced) updated = updated.copy(isForced = true)
                if (updated != option) {
                    options = options.toMutableList().also { it[existing] = updated }
                    changed = true
                }
                return@forEachIndexed
            }
            if (unavailable.any { it.ref == ref }) return@forEachIndexed
            val cea608 = track.codec.contains("cea-608") || track.codec.contains("cea-708")
            val title = track.title?.trim()?.takeIf { it.isNotEmpty() }
            val name = title ?: if (cea608) CoreStrings.playbackSubtitleClosedCaptions() else LanguageLabel.of(track.language) ?: CoreStrings.playbackSubtitleEmbeddedTrack(index + 1)
            val kind = engineKind(track.codec)
            options = options + SubtitleOption(
                ref = ref, label = "$name · ${KIND_LABELS[kind] ?: kind}", kind = kind, path = "",
                language = track.language, isDefault = track.isDefault, isAi = false,
                title = if (cea608) name else title, isForced = track.isForced,
            )
            changed = true
        }
        if (!changed) return null
        val embedded = options.filter { it.embeddedIndex != null }.sortedBy { it.embeddedIndex }
        return SubtitleTracks(embedded + options.filter { it.embeddedIndex == null }, unavailable)
    }

    companion object {
        val KIND_LABELS: Map<String, String>
            get() = mapOf(
                "vtt" to CoreStrings.playbackSubtitleKindText(),
                "ass" to CoreStrings.playbackSubtitleKindStyled(),
                "pgs" to CoreStrings.playbackSubtitleKindImage(),
            )

        /** 把决策里的字幕计划配上取流地址（与 subtitle_urls 严格一一对应，少一个就当那条没有地址） */
        fun plan(plans: List<SubtitlePlanView>, urls: List<String>): SubtitleTracks {
            val options = mutableListOf<SubtitleOption>()
            val unavailable = mutableListOf<UnavailableSubtitle>()
            plans.forEachIndexed { index, plan ->
                val label = trackLabel(plan)
                when {
                    index >= urls.size -> unavailable += UnavailableSubtitle(plan.trackRef, label, CoreStrings.playbackSubtitleNoUrl())
                    plan.kind !in setOf("vtt", "ass", "pgs") ->
                        unavailable += UnavailableSubtitle(plan.trackRef, label, CoreStrings.playbackSubtitleUnsupportedFormat(plan.kind))
                    else -> options += SubtitleOption(
                        ref = plan.trackRef, label = label, kind = plan.kind, path = urls[index],
                        language = plan.language, isDefault = plan.isDefault, isAi = plan.isAi,
                        title = plan.title, isForced = plan.isForced == true,
                    )
                }
            }
            return SubtitleTracks(options, unavailable)
        }

        private fun trackLabel(plan: SubtitlePlanView): String {
            val name = plan.title?.trim()?.takeIf { it.isNotEmpty() } ?: LanguageLabel.of(plan.language) ?: refLabel(plan.trackRef)
            return "$name · ${KIND_LABELS[plan.kind] ?: plan.kind}"
        }

        /** 没有语言标记时的兜底名：外挂轨用文件名，内封轨用序号 */
        private fun refLabel(ref: String): String {
            if (ref.startsWith(EXTERNAL)) return ref.removePrefix(EXTERNAL)
            embeddedIndexOf(ref)?.let { return CoreStrings.playbackSubtitleEmbeddedTrack(it + 1) }
            return CoreStrings.playbackSubtitleUnknownLanguage()
        }

        /** Exo 报的 MIME 归到菜单的三类：图形（位图字幕）、特效（ASS）、其余都算文本 */
        fun engineKind(mime: String): String = when {
            mime.contains("pgs") || mime.contains("vobsub") || mime.contains("dvbsubs") -> "pgs"
            mime.contains("ssa") || mime.contains("ass") -> "ass"
            else -> "vtt"
        }
    }
}

/** 音轨菜单项（同 Web `lib/player/audio-tracks.ts`）。只有一条轨时返回空——没得选的菜单是纯噪音 */
data class AudioOption(
    val ref: String,
    val label: String,
    val isDefault: Boolean,
    /** 放不了的原因：菜单里置灰并写明，不给选 */
    val unavailableReason: String? = null,
) {
    val embeddedIndex: Int? get() = embeddedIndexOf(ref)

    companion object {
        val UNRECOGNIZED_REASON: String
            get() = CoreStrings.playbackAudioUnrecognizedReason()

        private fun channelLabel(channels: Int): String = when (channels) {
            1 -> CoreStrings.playbackAudioMono()
            2 -> CoreStrings.playbackAudioStereo()
            6 -> "5.1"
            8 -> "7.1"
            else -> CoreStrings.playbackAudioChannels(channels)
        }

        /** 不经用户选择时会放的轨（同服务端 `_preferred_audio`）：放得了的轨里标了默认的，没有就第一条 */
        fun defaultRef(options: List<AudioOption>): String? {
            val playable = options.filter { it.unavailableReason == null }
            val pool = playable.ifEmpty { options }
            return (pool.firstOrNull { it.isDefault } ?: pool.firstOrNull())?.ref
        }

        fun plan(tracks: List<AudioTrackView>): List<AudioOption> {
            if (tracks.size < 2) return emptyList()
            val anyRecognized = tracks.any { !unrecognized(it.codec) }
            return tracks.map {
                AudioOption(
                    ref = it.ref,
                    label = label(it.ref, it.language, it.codec, it.channels?.toInt()),
                    isDefault = it.isDefault,
                    unavailableReason = if (anyRecognized && unrecognized(it.codec)) UNRECOGNIZED_REASON else null,
                )
            }
        }

        /** 服务端一条音轨都没给时，整份用 Exo 读到的内封音轨 */
        fun engineOptions(tracks: List<EngineTrack>): List<AudioOption> {
            if (tracks.size < 2) return emptyList()
            return tracks.mapIndexed { index, track ->
                val ref = "embedded:$index"
                AudioOption(ref, label(ref, track.language, track.codec, track.channels), track.isDefault)
            }
        }

        /** 探测认不出编码的轨（服务端记为空、none）：本机与服务端转码都没有它的解码器 */
        private fun unrecognized(codec: String?): Boolean {
            val c = codec?.lowercase()
            return c.isNullOrEmpty() || c == "none" || c == "unknown"
        }

        /** 语言 · 编码 · 声道（语言放最前：用户找的是「国语还是日语」） */
        fun label(ref: String, language: String?, codec: String?, channels: Int?): String {
            val name = LanguageLabel.of(language)
                ?: if (ref.startsWith(EMBEDDED)) CoreStrings.playbackAudioTrackIndex(ref.removePrefix(EMBEDDED)) else CoreStrings.playbackAudioUnknownTrack()
            val rest = mutableListOf<String>()
            if (!codec.isNullOrEmpty()) rest += codec.uppercase()
            if (channels != null && channels > 0) rest += channelLabel(channels)
            return (listOf(name) + rest).joinToString(" · ")
        }
    }
}

/** 轨道标签「语言 · 编码 · 声道」拆成主标题 + 一行小字 */
object TrackText {
    fun split(label: String): Pair<String, String?> {
        val parts = label.split(" · ")
        val rest = parts.drop(1).joinToString(" · ")
        return (parts.firstOrNull() ?: label) to rest.ifEmpty { null }
    }
}

/** 字幕栏的分组：关闭 → 正在使用 → 中文 → 英语 → 其他语言（多时折叠）。纯函数，便于单测 */
object SubtitleSections {
    sealed interface Row {
        val id: String

        data object Off : Row {
            override val id = "off"
        }

        data class Option(val option: SubtitleOption) : Row {
            override val id get() = option.ref
        }

        data class Unavailable(val item: UnavailableSubtitle) : Row {
            override val id get() = "x-${item.ref}"
        }

        /** 折叠起来的「其他语言」：条数 + 前几种语言名 */
        data class More(val count: Int, val names: String) : Row {
            override val id = "more"
        }
    }

    /** [id] 是固定身份（off / current / zh / en / other）：标题会在「正在使用」与「之前在用」间变，身份不能跟着变 */
    data class Section(val id: String, val title: String?, val rows: List<Row>)

    enum class Group { Chinese, English, Other }

    /** 轨道总数超过这么多、且「其他语言」至少这么多条时才折叠（少的时候全摆出来更直接） */
    const val COLLAPSE_TOTAL = 8
    const val COLLAPSE_OTHERS = 3

    /**
     * [selected]：排在「正在使用」里的那条（面板打开那一刻的选择）；[live]：此刻实际选中的。
     * 面板开着时换了字幕，这一组不挪位置（焦点不能丢），标题改叫「之前在用」
     */
    fun build(tracks: SubtitleTracks, selected: String?, live: String?, expanded: Boolean): List<Section> {
        val sections = mutableListOf(Section("off", null, listOf(Row.Off)))
        val current = tracks.options.firstOrNull { it.ref == selected }
        if (current != null) {
            sections += Section(
                "current",
                if (selected == live) CoreStrings.playbackSubtitleSectionInUse() else CoreStrings.playbackSubtitleSectionPreviouslyUsed(),
                listOf(Row.Option(current)),
            )
        }
        val rest = tracks.options.filter { it.ref != current?.ref }
        val chinese = rest.filter { group(it.language) == Group.Chinese }
        val english = rest.filter { group(it.language) == Group.English }
        val others = rest.filter { group(it.language) == Group.Other }
        if (chinese.isNotEmpty()) sections += Section("zh", CoreStrings.playbackLangChi(), chinese.map(Row::Option))
        if (english.isNotEmpty()) sections += Section("en", CoreStrings.playbackLangEng(), english.map(Row::Option))
        var otherRows: List<Row> = others.map(Row::Option) + tracks.unavailable.map(Row::Unavailable)
        val total = tracks.options.size + tracks.unavailable.size
        if (!expanded && total > COLLAPSE_TOTAL && otherRows.size >= COLLAPSE_OTHERS) {
            val names = (others.map { TrackText.split(it.label).first } + tracks.unavailable.map { TrackText.split(it.label).first }).distinct()
            val shown = names.take(4).joinToString(" · ")
            otherRows = listOf(Row.More(otherRows.size, if (names.size > 4) "$shown …" else shown))
        }
        if (otherRows.isNotEmpty()) sections += Section("other", CoreStrings.playbackSubtitleSectionOtherLanguages(), otherRows)
        return sections
    }

    /** 展开后焦点要落的那一条：其他语言的第一条 */
    fun firstOther(tracks: SubtitleTracks, selected: String?): SubtitleOption? =
        tracks.options.firstOrNull { it.ref != selected && group(it.language) == Group.Other }

    /** 语言标记 → 分组（各种写法：zh / chi / zho / chs / cht / zh-Hans / cmn / yue……） */
    fun group(language: String?): Group {
        val code = language?.lowercase()
        if (code.isNullOrEmpty()) return Group.Other
        if (code.startsWith("zh") || code in setOf("chi", "zho", "chs", "cht", "cmn", "yue", "chinese")) return Group.Chinese
        if (code.startsWith("en") || code == "english") return Group.English
        return Group.Other
    }
}

internal const val EMBEDDED = "embedded:"
internal const val EXTERNAL = "external:"

internal fun embeddedIndexOf(ref: String): Int? = if (ref.startsWith(EMBEDDED)) ref.removePrefix(EMBEDDED).toIntOrNull() else null

/**
 * Exo 读到的轨按**容器顺序**排（服务端的 `embedded:N` 是容器里同类轨的第 N 条）。
 *
 * Exo 给出的分组顺序不保证是容器顺序：实测一个「国语 AC3（2 号轨）+ 英语 AAC（3 号轨）」的 MKV，分组里 AAC 排在前面，
 * 按下标对应就把「国语」落成了英语轨。轨的 id 是容器里的轨道号（MKV 的 TrackNumber、MP4 的 track ID），按它排就是容器顺序；
 * 有一个不是纯数字（如 TS 的 `1/256`）就保持 Exo 的顺序。
 */
object ContainerTrackOrder {
    fun <T> sorted(items: List<T>, id: (T) -> String?): List<T> {
        val numbers = items.map { id(it)?.toIntOrNull() }
        if (numbers.any { it == null }) return items
        return items.zip(numbers).sortedBy { it.second }.map { it.first }
    }
}

/**
 * 服务端音轨清单与 Exo 分组的绑定。
 *
 * 轨号排序是常规路径，但部分设备上的 Media3 分组顺序仍可能与容器顺序不同；
 * 音轨清单已经带有编码、语言和声道数，优先用这些字段做唯一匹配，避免把 AC3 切成 TrueHD。
 */
object AudioTrackBinding {
    fun indexOf(
        track: AudioTrackView,
        groups: List<EngineAudioTrack>,
        preferTrackId: Boolean = false,
    ): Int? {
        val embeddedIndex = embeddedIndexOf(track.ref)?.takeIf { it >= 0 } ?: return null
        if (preferTrackId) {
            val targetId = embeddedIndex.toString()
            val byId = groups.indexOfFirst { it.id == targetId }
            if (byId >= 0) return byId
        }
        val fallback = embeddedIndex.takeIf { it in groups.indices }
        val matches = groups.mapIndexedNotNull { index, group ->
            index.takeIf { matches(track, group) }
        }
        return matches.singleOrNull() ?: fallback
    }

    private fun matches(track: AudioTrackView, group: EngineAudioTrack): Boolean {
        val targetCodec = track.codec.normalizeAudioCodec()
        val actualCodec = group.codec.normalizeAudioCodec()
        if (targetCodec != null && (actualCodec == null || targetCodec != actualCodec)) return false

        val targetLanguage = track.language.normalizeAudioLanguage()
        val actualLanguage = group.language.normalizeAudioLanguage()
        if (targetLanguage != null && actualLanguage != null && targetLanguage != actualLanguage) return false
        if (targetCodec == null && targetLanguage != null && actualLanguage == null) return false

        val targetChannels = track.channels?.toInt()?.takeIf { it > 0 }
        val actualChannels = group.channels?.takeIf { it > 0 }
        if (targetChannels != null && actualChannels != null && targetChannels != actualChannels) return false

        var matchedFields = 0
        if (targetCodec != null && actualCodec != null) matchedFields++
        if (targetLanguage != null && actualLanguage != null) matchedFields++
        if (targetChannels != null && actualChannels != null) matchedFields++
        return matchedFields > 0
    }

    private fun String?.normalizeAudioCodec(): String? {
        val raw = this
            ?.trim()
            ?.lowercase()
            ?.replace("-", "")
            ?.replace("_", "")
            ?.takeIf { it.isNotEmpty() && it != "none" && it != "unknown" }
            ?: return null
        return when {
            raw.startsWith("pcm") -> "pcm"
            raw.startsWith("dts") -> "dts"
            raw == "ec3" || raw == "eac3joc" -> "eac3"
            else -> raw
        }
    }

    private fun String?.normalizeAudioLanguage(): String? {
        val code = this?.trim()?.lowercase()?.substringBefore('-')?.substringBefore('_')
        return when (code) {
            null, "", "und" -> null
            "eng", "english" -> "en"
            "chi", "zho", "cmn", "chs", "cht", "chinese" -> "zh"
            "jpn" -> "ja"
            "kor" -> "ko"
            "fre", "fra" -> "fr"
            "ger", "deu" -> "de"
            "spa" -> "es"
            "ita" -> "it"
            "por" -> "pt"
            "rus" -> "ru"
            "tha" -> "th"
            "hin" -> "hi"
            else -> code
        }
    }
}

