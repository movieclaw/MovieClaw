package io.movieclaw.androidtv.ui.detail

import io.movieclaw.androidtv.i18n.TvStrings
import io.movieclaw.core.model.generated.EpisodeView
import io.movieclaw.core.model.generated.LibraryFileView
import io.movieclaw.core.model.generated.LibraryItemDetailView
import io.movieclaw.core.model.generated.PersonCreditView
import io.movieclaw.core.model.generated.PersonView
import io.movieclaw.androidtv.ui.shell.Route
import io.movieclaw.androidtv.ui.stage.StageBadge
import io.movieclaw.androidtv.ui.theme.Formatters
import kotlin.math.roundToLong

/** 演职员一格：姓名、身份（导演 / 饰 X）、头像、TMDB 影人 id（没有就进不了影人页）、是否演员（导演为 false） */
data class CastPerson(val name: String, val role: String?, val avatar: String?, val personId: Long?, val actor: Boolean = false)

/**
 * 详情页的纯逻辑（TVItemDetailView.swift 里的派生计算），单独放这里方便单测。
 */
object DetailLogic {
    /** 「2160p」「4k」「1080」→ 画面高度 */
    fun resolutionHeight(raw: String): Int? = when (val normalized = raw.trim().lowercase()) {
        "8k" -> 4320
        "4k", "uhd" -> 2160
        "2k" -> 1440
        else -> normalized.filter(Char::isDigit).toIntOrNull()
    }

    private val hdrPriority = listOf("Dolby Vision", "HDR10+", "HDR10", "HLG", "HDR")

    /**
     * 画质、HDR、音频小标签：在位文件里各挑最好的一档。
     * 分辨率 8K / 4K / HD；HDR 杜比视界 > HDR10+ > HDR10 > HLG > HDR；音频杜比全景声 > DTS:X > 7.1 > 5.1
     */
    fun mediaBadges(detail: LibraryItemDetailView): List<StageBadge> {
        val sources = detail.files.filter { it.state == "in_place" }
        val badges = mutableListOf<StageBadge>()
        sources.mapNotNull { it.resolution?.let(::resolutionHeight) }.maxOrNull()?.let { best ->
            when {
                best >= 4320 -> badges += StageBadge("8K", true)
                best >= 2160 -> badges += StageBadge("4K", true)
                best >= 720 -> badges += StageBadge("HD", true)
            }
        }
        sources.mapNotNull { it.hdr }
            .minByOrNull { hdr -> hdrPriority.indexOf(hdr).let { if (it < 0) 99 else it } }
            ?.let { badges += StageBadge(if (it == "Dolby Vision") "DOLBY VISION" else it.uppercase(), false) }
        val audio = sources.flatMap { it.audioStreams.orEmpty() }
        val described = audio.map { listOfNotNull(it.profile, it.title, it.codec).joinToString(" ").lowercase() }
        val channels = audio.mapNotNull { it.channels }.maxOrNull()
        when {
            described.any { "atmos" in it } -> badges += StageBadge("DOLBY ATMOS", false)
            described.any { "dts:x" in it || "dts-x" in it } -> badges += StageBadge("DTS:X", false)
            channels != null && channels >= 6 -> badges += StageBadge(if (channels >= 8) "7.1" else "5.1", false)
        }
        return badges
    }

    /** 片名下第一行：年份 · 类型（前两个） · 电影写片长、剧集两季以上写「共 N 季」；不放评分 */
    fun metaLine(detail: LibraryItemDetailView): String {
        val meta = detail.localMeta
        val facts = mutableListOf<String>()
        detail.year?.let { facts += it.toString() }
        facts += meta?.genres.orEmpty().take(2)
        if (detail.kind != "tv") {
            val runtime = meta?.runtimeMinutes
                ?: detail.files.firstOrNull { it.durationSeconds != null }?.durationSeconds?.let { (it / 60.0).roundToLong() }
            if (runtime != null && runtime > 0) facts += Formatters.runtime(runtime.toInt())
        } else {
            val seasons = detail.seasons.count { it > 0 }
            if (seasons >= 2) facts += TvStrings.detailTotalSeasons(seasons)
        }
        return facts.joinToString(" · ")
    }

    /** 主按钮上的「第 1 季第 3 集」；特别篇（第 0 季）写「特别篇第 2 集」；电影没有 */
    fun unitLabel(season: Long?, episode: Long?): String? {
        if (season == null || episode == null) return null
        return if (season == 0L) TvStrings.detailUnitSpecialEpisode(episode) else TvStrings.detailUnitSeasonEpisode(season, episode)
    }

    /**
     * 主按钮文字：「继续 第 1 季第 5 集 · 7:48」「继续 46:56」「播放 第 1 季第 1 集」「重新播放」「播放」。
     * 有续播点（且能播）就「继续」，看完了是「重新播放」，否则「播放」。
     */
    fun mainButtonLabel(canPlay: Boolean, positionMs: Long, played: Boolean, unit: String?): String {
        val resumable = canPlay && positionMs > 0
        val verb = if (resumable) TvStrings.detailVerbResume() else if (played) TvStrings.detailVerbReplay() else TvStrings.detailVerbPlay()
        val parts = listOfNotNull(verb, unit, if (resumable) Formatters.clock(positionMs / 1000.0) else null)
        return if (parts.size > 2) "${parts[0]} ${parts[1]} · ${parts[2]}" else parts.joinToString(" ")
    }

    /**
     * 剧集打开时首屏讲哪一季：「接下来继续」里的那一季 → 第一个有片源的正季 → 任一有片源的季 → 第一个正季 → 第一季
     */
    fun startingSeason(detail: LibraryItemDetailView, upNextSeason: Long?): Long? {
        val owned = detail.files.filter { it.state == "in_place" }.map { it.seasonNumber }.toSet()
        return upNextSeason?.takeIf { it in detail.seasons }
            ?: detail.seasons.firstOrNull { it > 0 && it in owned }
            ?: detail.seasons.firstOrNull { it in owned }
            ?: detail.seasons.firstOrNull { it > 0 }
            ?: detail.seasons.firstOrNull()
    }

    /** 一季里「接着看的那一集」：看了一半的 → 第一集没看过的 → 第一集有片源的 → 第一集 */
    fun resumeEpisode(episodes: List<EpisodeView>): EpisodeView? {
        val owned = episodes.filter { it.owned }
        return owned.firstOrNull { it.positionMs > 0 }
            ?: owned.firstOrNull { !it.played }
            ?: owned.firstOrNull()
            ?: episodes.firstOrNull()
    }

    /** 首屏讲哪一集：指定的那一集（「接下来继续」给的 / 刚播的）→ 接着看的那一集（服务端给的锚点 [resume] 优先） */
    fun chooseEpisode(episodes: List<EpisodeView>, preferred: Long?, resume: Long? = null): EpisodeView? =
        preferred?.let { number -> episodes.firstOrNull { it.episodeNumber == number } } ?: EpisodeRanges.anchor(episodes, resume)

    /** 能不能播：电影看有没有在位文件，剧集看首屏这一集有没有片源 */
    fun canPlay(detail: LibraryItemDetailView, selectedEpisode: EpisodeView?): Boolean =
        if (detail.kind != "tv") detail.files.any { it.state == "in_place" } else selectedEpisode?.owned == true

    /**
     * 当前单元（电影或指定季/集）的在位文件列表（`state == "in_place"`）。
     * 剧集优先按 `(seasonNumber, episodeNumber)` 匹配并沿用 `episode.fileIds` 排序，
     * 无匹配时按 `episode.fileIds` 兜底（同 iOS `LibraryItemDetailView.resolvedTrackFiles`）。
     */
    fun availableFiles(detail: LibraryItemDetailView, season: Long?, episode: EpisodeView?): List<LibraryFileView> {
        val unitFiles = if (detail.kind != "tv") {
            detail.files
        } else {
            if (season == null || episode == null) return emptyList()
            val byEpisode = detail.files.filter { it.seasonNumber == season && it.episodeNumber == episode.episodeNumber }
            if (byEpisode.isNotEmpty()) {
                val order = HashMap<Long, Int>(episode.fileIds.size)
                episode.fileIds.forEachIndexed { index, id -> if (id !in order) order[id] = index }
                byEpisode.withIndex()
                    .sortedWith(compareBy<IndexedValue<LibraryFileView>> { order[it.value.id] ?: Int.MAX_VALUE }.thenBy { it.index })
                    .map { it.value }
            } else {
                val byId = detail.files.associateBy { it.id }
                episode.fileIds.distinct().mapNotNull { byId[it] }
            }
        }
        return unitFiles.filter { it.state == "in_place" }
    }

    /** 同 Web / iOS `formatVideoResolution` */
    fun formatVideoResolution(resolution: String): String {
        val trimmed = resolution.trim()
        val normalized = trimmed.lowercase()
        val key = if (normalized.isNotEmpty() && normalized.all(Char::isDigit)) "${normalized}p" else normalized
        return when (key) {
            "4320p", "8k" -> "8K"
            "2160p", "4k", "uhd" -> "4K"
            "1440p", "2k" -> "2K"
            "1080p" -> "1080p"
            "720p" -> "720p"
            else -> trimmed
        }
    }

    /** 版本选择器条目文案：「分辨率 — 文件名」，无分辨率时仅文件名（同 Web / iOS `fileOptionLabel`） */
    fun versionOptionLabel(file: LibraryFileView): String {
        val res = file.resolution?.trim()?.takeIf { it.isNotEmpty() }?.let(::formatVideoResolution)
        return if (res != null) "$res — ${file.fileName}" else file.fileName
    }

    /**
     * 起播是否锁定文件（同 Web `pickedVersionFileId`）：
     * 仅当用户显式选过且该文件仍在当前单元的在位列表里才返回 `fileId`，否则 `null` 交由服务端择优。
     */
    fun pickedVersionFileId(selectedFileId: Long?, availableFiles: List<LibraryFileView>): Long? =
        if (selectedFileId != null && availableFiles.any { it.id == selectedFileId }) selectedFileId else null

    /** 首屏「版本」按钮文字：未手选时写「版本」，手选后补紧凑分辨率提示（无分辨率时写「版本 · 已选」） */
    fun versionButtonLabel(pickedFile: LibraryFileView?): String {
        if (pickedFile == null) return TvStrings.detailVersion()
        val res = pickedFile.resolution?.trim()?.takeIf { it.isNotEmpty() }?.let(::formatVideoResolution)
        return if (res != null) TvStrings.detailVersionSelectedRes(res) else TvStrings.detailVersionSelected()
    }

    /** 分集横排卡片点播时是否携带首屏已选版本：仅与首屏同一季同一集时沿用，跨集一律为 null */
    fun episodeCardFileId(
        stageSeason: Long?,
        stageEpisode: Long?,
        browseSeason: Long?,
        episodeNumber: Long,
        pickedVersionFileId: Long?,
    ): Long? = if (browseSeason != null && browseSeason == stageSeason && episodeNumber == stageEpisode) {
        pickedVersionFileId
    } else {
        null
    }

    /** 按钮上方的提示：剧集、这一集不能播，且一季都没有或这一季全缺 */
    fun noteLine(detail: LibraryItemDetailView, canPlay: Boolean, episodes: List<EpisodeView>): String? {
        if (canPlay || detail.kind != "tv") return null
        if (detail.seasons.isEmpty()) return TvStrings.detailNoPlayableEpisodes()
        return if (episodes.all { !it.owned }) TvStrings.detailEpisodeMissingPickAnother() else null
    }

    /** 首屏右下角的导演（结构化的优先，没有退回姓名）与前两位主演 */
    fun stageCredits(detail: LibraryItemDetailView): Pair<String?, List<String>> {
        val meta = detail.localMeta ?: return null to emptyList()
        val directors = meta.directorCredits.map { it.name }.ifEmpty { meta.directors }
        return directors.firstOrNull() to meta.actors.take(2).map { it.name }
    }

    /** 演职员：导演在前（结构化的优先，没有退回姓名、去重），演员跟着写「饰 X」 */
    fun castPeople(detail: LibraryItemDetailView): List<CastPerson> {
        val meta = detail.localMeta ?: return emptyList()
        val directorRole = TvStrings.detailDirector()
        val directors = if (meta.directorCredits.isEmpty()) {
            meta.directors.distinct().map { CastPerson(it, directorRole, null, null) }
        } else {
            meta.directorCredits.map { CastPerson(it.name, directorRole, it.thumbUrl, it.tmdbPersonId) }
        }
        return directors + meta.actors.map { CastPerson(it.name, it.role?.let(TvStrings::detailCharacterAs), it.thumbUrl, it.tmdbPersonId, actor = true) }
    }

    /**
     * 点演职员一格去哪：有 TMDB 影人 id → 影人页；没有的演员（本地/NFO 库）→ 同库按演员名筛的海报墙
     * （网页 CastRow 同款）；没有 id 的导演 → 哪儿也不去（后端按演员表筛，导演点进去是空墙）
     */
    fun castRoute(person: CastPerson, libraryId: Long, itemId: Long): Route? = when {
        person.personId != null -> Route.Person(person.personId, person.name, person.avatar, itemId)
        person.actor && person.name.isNotBlank() -> Route.Library(libraryId, actor = person.name.trim())
        else -> null
    }

    /** 季的胶囊上的字 */
    fun seasonLabel(number: Long): String = if (number == 0L) TvStrings.commonSpecials() else TvStrings.commonSeasonNumber(number)

    /**
     * 首屏下沿（918）到下半截的距离：剧集 82（露分集剧照上沿）；电影 20，露演职员一行的标题与竖版人物卡上沿约 60 点
     * （同 Apple TV，2026-10-12 用户定：让人知道往下还有东西）
     */
    fun lowerGap(isMovie: Boolean): Int = if (isMovie) 20 else 82

    /** 下半截滑上来后第一行在屏幕上的 y：250，有选季、有集段页签各往下让 80，有播出日历再让一条 */
    fun lowerScreenTop(hasSeasonTabs: Boolean, hasRangeTabs: Boolean = false, hasAirStrip: Boolean = false): Int =
        250 + (if (hasSeasonTabs) 80 else 0) + (if (hasRangeTabs) 80 else 0) + (if (hasAirStrip) AirStripHeight + 2 * AirStripMargin else 0)

    /** 分集卡剧照左下的字：看了一半写「看到 m:ss」，否则片长 */
    fun episodeBandText(episode: EpisodeView, runtimeMinutes: Long?): String? = when {
        episode.positionMs > 0 -> TvStrings.detailWatchedAtClock(Formatters.clock(episode.positionMs / 1000.0))
        runtimeMinutes != null && runtimeMinutes > 0 -> Formatters.runtime(runtimeMinutes.toInt())
        else -> null
    }
}

/** 影人页的纯逻辑（TVPersonView.swift） */
object PersonLogic {
    data class Section(val title: String, val credits: List<PersonCreditView>)

    /** 参演在前、执导在后（接口已排好序，这里不再排）；空的段不出 */
    fun sections(person: PersonView): List<Section> = listOf(
        Section(TvStrings.personActedSection(), person.credits.filter { it.department == "cast" }),
        Section(TvStrings.personDirectedSection(), person.credits.filter { it.department == "director" }),
    ).filter { it.credits.isNotEmpty() }

    /** 「库内 12 部 · 参演 10 · 执导 2」：只有一种身份时只写总数 */
    fun summary(person: PersonView): String {
        val all = TvStrings.commonInLibraryCount(person.credits.map { it.mediaItemId }.toSet().size)
        val parts = sections(person)
        if (parts.size <= 1) return all
        return (listOf(all) + parts.map { "${it.title} ${it.credits.size}" }).joinToString(" · ")
    }

    /** 海报底部暗带那一行：「饰 柯布 · 2010」「导演 · 2010」（剧集写主创）；文件已删的补「片源已移除」 */
    fun focusDetail(credit: PersonCreditView): String {
        val role = if (credit.department == "director") {
            if (credit.kind == "tv") TvStrings.detailCreator() else TvStrings.detailDirector()
        } else {
            credit.character?.takeIf { it.isNotEmpty() }?.let(TvStrings::detailCharacterAs)
        }
        val line = listOfNotNull(role, credit.year?.toString()).joinToString(" · ")
        if (credit.libraryId == null) {
            val removed = TvStrings.personSourceRemoved()
            return if (line.isEmpty()) removed else "$line · $removed"
        }
        return line.ifEmpty { credit.title }
    }
}
