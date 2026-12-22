package io.movieclaw.androidtv.ui.detail

import io.movieclaw.androidtv.ui.shell.Route
import io.movieclaw.core.model.generated.ActorView
import io.movieclaw.core.model.generated.AudioStreamView
import io.movieclaw.core.model.generated.DirectorView
import io.movieclaw.core.model.generated.EpisodeView
import io.movieclaw.core.model.generated.LibraryFileView
import io.movieclaw.core.model.generated.LibraryItemDetailView
import io.movieclaw.core.model.generated.LocalMetaView
import io.movieclaw.core.model.generated.PersonCreditView
import io.movieclaw.core.model.generated.PersonView
import io.movieclaw.androidtv.ui.stage.StageBadge
import io.movieclaw.androidtv.ui.stage.episodeLine
import io.movieclaw.androidtv.ui.stage.episodeTitle
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class DetailLogicTest {
    private fun file(
        resolution: String? = null,
        hdr: String? = null,
        audio: List<AudioStreamView>? = null,
        state: String = "in_place",
        season: Long = 0,
        duration: Long? = null,
    ) = LibraryFileView(resolution = resolution, hdr = hdr, audioStreams = audio, state = state, seasonNumber = season, durationSeconds = duration)

    private fun movie(vararg files: LibraryFileView, meta: LocalMetaView? = null, year: Long? = 2023) =
        LibraryItemDetailView(kind = "movie", title = "片", year = year, files = files.toList(), localMeta = meta)

    // ---- 主按钮 ----

    @Test
    fun mainButtonLabel() {
        assertEquals("继续 46:56", DetailLogic.mainButtonLabel(true, (46 * 60 + 56) * 1000L, false, null))
        assertEquals("继续 第 1 季第 5 集 · 7:48", DetailLogic.mainButtonLabel(true, (7 * 60 + 48) * 1000L, false, "第 1 季第 5 集"))
        assertEquals("继续 1:02:03", DetailLogic.mainButtonLabel(true, 3723_000L, true, null))
        assertEquals("播放 第 1 季第 1 集", DetailLogic.mainButtonLabel(true, 0, false, "第 1 季第 1 集"))
        assertEquals("重新播放", DetailLogic.mainButtonLabel(true, 0, true, null))
        assertEquals("重新播放 第 2 季第 3 集", DetailLogic.mainButtonLabel(true, 0, true, "第 2 季第 3 集"))
        assertEquals("播放", DetailLogic.mainButtonLabel(true, 0, false, null))
        // 不能播时有进度也不写「继续」
        assertEquals("播放", DetailLogic.mainButtonLabel(false, 5000, false, null))
    }

    @Test
    fun unitLabel() {
        assertEquals("第 1 季第 3 集", DetailLogic.unitLabel(1, 3))
        assertEquals("特别篇第 2 集", DetailLogic.unitLabel(0, 2))
        assertNull(DetailLogic.unitLabel(null, 2))
        assertNull(DetailLogic.unitLabel(1, null))
    }

    // ---- 信息行 ----

    @Test
    fun metaLineMovieUsesRuntimeOrFileDuration() {
        val meta = LocalMetaView(genres = listOf("古装", "喜剧", "爱情"), runtimeMinutes = 118)
        assertEquals("2023 · 古装 · 喜剧 · 1 小时 58 分钟", DetailLogic.metaLine(movie(meta = meta)))
        // 没有 NFO 片长：用第一个有时长的文件四舍五入成分钟
        assertEquals("2023 · 45 分钟", DetailLogic.metaLine(movie(file(), file(duration = 2690))))
        assertEquals("2023 · 2 小时", DetailLogic.metaLine(movie(meta = LocalMetaView(runtimeMinutes = 120))))
        assertEquals("", DetailLogic.metaLine(movie(year = null)))
    }

    @Test
    fun metaLineTvCountsRealSeasons() {
        val tv = LibraryItemDetailView(kind = "tv", year = 2020, seasons = listOf(0, 1, 2), localMeta = LocalMetaView(genres = listOf("剧情"), runtimeMinutes = 40))
        assertEquals("2020 · 剧情 · 共 2 季", DetailLogic.metaLine(tv))
        assertEquals("2020", DetailLogic.metaLine(tv.copy(seasons = listOf(0, 1), localMeta = null)))
    }

    // ---- 片源标签 ----

    @Test
    fun resolutionBadges() {
        assertEquals(listOf(StageBadge("8K", true)), DetailLogic.mediaBadges(movie(file("8k"))))
        assertEquals(listOf(StageBadge("4K", true)), DetailLogic.mediaBadges(movie(file("1080p"), file("2160p"))))
        assertEquals(listOf(StageBadge("4K", true)), DetailLogic.mediaBadges(movie(file("UHD"))))
        assertEquals(listOf(StageBadge("HD", true)), DetailLogic.mediaBadges(movie(file("720p"))))
        assertEquals(emptyList<StageBadge>(), DetailLogic.mediaBadges(movie(file("480p"))))
        // 不在位的文件不算
        assertEquals(listOf(StageBadge("HD", true)), DetailLogic.mediaBadges(movie(file("1080p"), file("2160p", state = "missing"))))
        assertEquals(1440, DetailLogic.resolutionHeight("2k"))
        assertEquals(1080, DetailLogic.resolutionHeight(" 1080P "))
        assertNull(DetailLogic.resolutionHeight("sd"))
    }

    @Test
    fun hdrBadgePicksBest() {
        assertEquals(StageBadge("DOLBY VISION", false), DetailLogic.mediaBadges(movie(file(hdr = "HDR10"), file(hdr = "Dolby Vision"))).single())
        assertEquals(StageBadge("HDR10+", false), DetailLogic.mediaBadges(movie(file(hdr = "HLG"), file(hdr = "HDR10+"))).single())
        assertEquals(StageBadge("HDR10", false), DetailLogic.mediaBadges(movie(file(hdr = "HDR10"), file(hdr = "HDR"))).single())
        assertEquals(StageBadge("HLG", false), DetailLogic.mediaBadges(movie(file(hdr = "HLG"))).single())
        assertEquals(StageBadge("HDR", false), DetailLogic.mediaBadges(movie(file(hdr = "HDR"))).single())
    }

    @Test
    fun audioBadgePriority() {
        fun audio(vararg streams: AudioStreamView) = DetailLogic.mediaBadges(movie(file(audio = streams.toList()))).single()
        assertEquals(StageBadge("DOLBY ATMOS", false), audio(AudioStreamView(codec = "truehd", profile = "TrueHD + Atmos", channels = 8)))
        assertEquals(StageBadge("DOLBY ATMOS", false), audio(AudioStreamView(codec = "eac3", title = "Dolby Atmos 5.1"), AudioStreamView(codec = "dts", profile = "DTS:X")))
        assertEquals(StageBadge("DTS:X", false), audio(AudioStreamView(codec = "dts", profile = "DTS-X", channels = 8)))
        assertEquals(StageBadge("7.1", false), audio(AudioStreamView(codec = "aac", channels = 2), AudioStreamView(codec = "dts", profile = "DTS-HD MA", channels = 8)))
        assertEquals(StageBadge("5.1", false), audio(AudioStreamView(codec = "ac3", channels = 6)))
        assertEquals(emptyList<StageBadge>(), DetailLogic.mediaBadges(movie(file(audio = listOf(AudioStreamView(codec = "aac", channels = 2))))))
    }

    @Test
    fun badgesOrderResolutionHdrAudio() {
        val badges = DetailLogic.mediaBadges(movie(file("2160p", "Dolby Vision", listOf(AudioStreamView(profile = "TrueHD Atmos", channels = 8)))))
        assertEquals(listOf("4K", "DOLBY VISION", "DOLBY ATMOS"), badges.map { it.text })
        assertEquals(listOf(true, false, false), badges.map { it.filled })
    }

    // ---- 季与集 ----

    private fun tv(seasons: List<Long>, ownedSeasons: List<Long>) = LibraryItemDetailView(
        kind = "tv",
        seasons = seasons,
        files = ownedSeasons.map { file(season = it) } + file(season = 9, state = "missing"),
    )

    @Test
    fun startingSeason() {
        // 「接下来继续」的那一季优先（得是这部剧有的季）
        assertEquals(3L, DetailLogic.startingSeason(tv(listOf(1, 2, 3), listOf(1)), 3))
        assertEquals(1L, DetailLogic.startingSeason(tv(listOf(1, 2, 3), listOf(1)), 7))
        // 第一个有片源的正季（综艺只收了最新一季）
        assertEquals(10L, DetailLogic.startingSeason(tv(listOf(0, 1, 10), listOf(0, 10)), null))
        // 只有特别篇有片源
        assertEquals(0L, DetailLogic.startingSeason(tv(listOf(0, 1, 2), listOf(0)), null))
        // 一季都没有片源：第一个正季
        assertEquals(1L, DetailLogic.startingSeason(tv(listOf(0, 1, 2), emptyList()), null))
        assertEquals(0L, DetailLogic.startingSeason(tv(listOf(0), emptyList()), null))
        // 缺失（missing）的文件不算有片源
        assertEquals(1L, DetailLogic.startingSeason(tv(listOf(1, 9), emptyList()), null))
        assertNull(DetailLogic.startingSeason(tv(emptyList(), emptyList()), null))
    }

    private fun ep(n: Long, owned: Boolean = true, position: Long = 0, played: Boolean = false) =
        EpisodeView(episodeNumber = n, owned = owned, positionMs = position, played = played)

    @Test
    fun resumeEpisode() {
        assertEquals(3L, DetailLogic.resumeEpisode(listOf(ep(1, played = true), ep(2), ep(3, position = 1000), ep(4, owned = false, position = 5)))?.episodeNumber)
        assertEquals(2L, DetailLogic.resumeEpisode(listOf(ep(1, played = true), ep(2), ep(3)))?.episodeNumber)
        assertEquals(2L, DetailLogic.resumeEpisode(listOf(ep(1, owned = false), ep(2, played = true), ep(3, played = true)))?.episodeNumber)
        assertEquals(1L, DetailLogic.resumeEpisode(listOf(ep(1, owned = false), ep(2, owned = false)))?.episodeNumber)
        assertNull(DetailLogic.resumeEpisode(emptyList()))
    }

    @Test
    fun chooseEpisodePrefersRequested() {
        val list = listOf(ep(1, played = true), ep(2), ep(6))
        assertEquals(6L, DetailLogic.chooseEpisode(list, 6)?.episodeNumber)
        assertEquals(2L, DetailLogic.chooseEpisode(list, 9)?.episodeNumber)
        assertEquals(2L, DetailLogic.chooseEpisode(list, null)?.episodeNumber)
        // 服务端锚点优先于客户端扫描；指定的那一集仍在它前面
        assertEquals(6L, DetailLogic.chooseEpisode(list, null, resume = 6)?.episodeNumber)
        assertEquals(1L, DetailLogic.chooseEpisode(list, 1, resume = 6)?.episodeNumber)
    }

    @Test
    fun canPlayAndNote() {
        val tvItem = tv(listOf(1), listOf(1))
        assertEquals(true, DetailLogic.canPlay(tvItem, ep(1)))
        assertEquals(false, DetailLogic.canPlay(tvItem, ep(1, owned = false)))
        assertEquals(false, DetailLogic.canPlay(tvItem, null))
        assertEquals(true, DetailLogic.canPlay(movie(file()), null))
        assertEquals(false, DetailLogic.canPlay(movie(file(state = "trashed")), null))
        assertEquals("这部剧还没有可播放的分集", DetailLogic.noteLine(tv(emptyList(), emptyList()), false, emptyList()))
        assertEquals("这一集还没有片源，往下挑别的集", DetailLogic.noteLine(tvItem, false, listOf(ep(1, owned = false))))
        assertNull(DetailLogic.noteLine(tvItem, false, listOf(ep(1, owned = false), ep(2))))
        assertNull(DetailLogic.noteLine(tvItem, true, emptyList()))
        assertNull(DetailLogic.noteLine(movie(), false, emptyList()))
    }

    @Test
    fun episodeLineDropsGenericNames() {
        assertEquals("第 2 季 第 6 集 · 归来", episodeLine(2, 6, "归来"))
        assertEquals("第 2 季 第 6 集", episodeLine(2, 6, "第 6 集"))
        assertEquals("第 2 季 第 6 集", episodeLine(2, 6, "episode 6"))
        assertEquals("第 2 季 第 6 集", episodeLine(2, 6, "  "))
        assertEquals("第 1 季 第 1 集", episodeLine(1, 1, null))
        // 分集卡、全部分集、下一集卡片共用：占位名不算名字
        assertEquals("归来", episodeTitle(" 归来 "))
        assertNull(episodeTitle("第 1 集"))
        assertNull(episodeTitle("第1集"))
        assertNull(episodeTitle("Episode 12"))
        assertNull(episodeTitle(null))
    }

    @Test
    fun episodeBand() {
        assertEquals("看到 7:48", DetailLogic.episodeBandText(ep(1, position = 468_000), 45))
        assertEquals("45 分钟", DetailLogic.episodeBandText(ep(1), 45))
        assertNull(DetailLogic.episodeBandText(ep(1), null))
        assertNull(DetailLogic.episodeBandText(ep(1), 0))
    }

    // ---- 演职员与版式 ----

    @Test
    fun castAndCredits() {
        val meta = LocalMetaView(
            directors = listOf("诺兰"),
            directorCredits = listOf(DirectorView("克里斯托弗·诺兰", "d.jpg", 525)),
            actors = listOf(ActorView("莱昂纳多", "柯布", "a.jpg", 6193), ActorView("约瑟夫", null, null, null), ActorView("艾伦", "阿德里安")),
        )
        val item = movie(meta = meta)
        val people = DetailLogic.castPeople(item)
        assertEquals(CastPerson("克里斯托弗·诺兰", "导演", "d.jpg", 525), people[0])
        assertEquals(CastPerson("莱昂纳多", "饰 柯布", "a.jpg", 6193, actor = true), people[1])
        assertEquals(CastPerson("约瑟夫", null, null, null, actor = true), people[2])
        assertEquals("克里斯托弗·诺兰" to listOf("莱昂纳多", "约瑟夫"), DetailLogic.stageCredits(item))
        // 没有结构化导演：退回姓名（去重），没有影人 id
        val names = movie(meta = LocalMetaView(directors = listOf("甲", "甲", "乙")))
        assertEquals(listOf(CastPerson("甲", "导演", null, null), CastPerson("乙", "导演", null, null)), DetailLogic.castPeople(names))
        assertEquals("甲" to emptyList<String>(), DetailLogic.stageCredits(names))
        assertEquals(emptyList<CastPerson>(), DetailLogic.castPeople(movie()))
    }

    @Test
    fun castRouteSendsLocalActorsToTheLibraryWall() {
        val meta = LocalMetaView(
            directors = listOf("王导"),
            actors = listOf(ActorView(" 张三 ", "主角"), ActorView("莱昂纳多", "柯布", "a.jpg", 6193), ActorView("  ")),
        )
        val people = DetailLogic.castPeople(movie(meta = meta))
        // 导演没有影人 id：静态（按演员表筛，导演点进去是空墙）
        assertNull(DetailLogic.castRoute(people[0], 7, 99))
        // 没有影人 id 的演员：同库按演员名筛，名字去首尾空白
        assertEquals(Route.Library(7, actor = "张三"), DetailLogic.castRoute(people[1], 7, 99))
        // 有影人 id：影人页照旧
        assertEquals(Route.Person(6193, "莱昂纳多", "a.jpg", 99), DetailLogic.castRoute(people[2], 7, 99))
        // 没有名字的空格子哪儿也不去
        assertNull(DetailLogic.castRoute(people[3], 7, 99))
    }

    @Test
    fun lowerGeometry() {
        assertEquals(82, DetailLogic.lowerGap(isMovie = false))
        // 电影露演职员一行的上沿（竖版人物卡，与原先露系列一行同样多）
        assertEquals(20, DetailLogic.lowerGap(isMovie = true))
        assertEquals(330, DetailLogic.lowerScreenTop(true))
        assertEquals(250, DetailLogic.lowerScreenTop(false))
        assertEquals(330, DetailLogic.lowerScreenTop(false, hasRangeTabs = true))
        assertEquals(410, DetailLogic.lowerScreenTop(true, hasRangeTabs = true))
        assertEquals("特别篇", DetailLogic.seasonLabel(0))
        assertEquals("第 3 季", DetailLogic.seasonLabel(3))
    }

    @Test
    fun scrollSpecs() {
        // 已在留边之内：不动；越过右边：右沿对齐到可见区 - 边距；越过左边：左沿对齐到边距
        assertEquals(0f, minimalScroll(100f, 200f, 1000f, 80f))
        assertEquals(80f, minimalScroll(800f, 200f, 1000f, 80f))
        assertEquals(-60f, minimalScroll(20f, 200f, 1000f, 80f))
        var zone = DetailZone.Stage
        var scroll = 300f
        val spec = DetailSnapSpec({ zone }, { scroll }, { 2000f }, { 670f }, 30f)
        assertEquals(-300f, spec.calculateScrollDistance(0f, 100f, 1080f))
        zone = DetailZone.Top
        assertEquals(370f, spec.calculateScrollDistance(900f, 100f, 1080f))
        zone = DetailZone.Below
        scroll = 670f
        // 下面的行露全即可，但不高于下半截的顶
        assertEquals(50f, spec.calculateScrollDistance(1000f, 100f, 1080f))
        assertEquals(0f, spec.calculateScrollDistance(-200f, 100f, 1080f))
    }

    // ---- 版本选择 ----

    @Test
    fun availableFilesFiltersInPlaceAndOrdersEpisodeVersions() {
        val movieDetail = LibraryItemDetailView(
            kind = "movie",
            files = listOf(
                LibraryFileView(id = 1, fileName = "a.mkv", state = "in_place"),
                LibraryFileView(id = 2, fileName = "b.mkv", state = "missing"),
                LibraryFileView(id = 3, fileName = "c.mkv", state = "trashed"),
                LibraryFileView(id = 4, fileName = "d.mkv", state = "in_place"),
            ),
        )
        assertEquals(listOf(1L, 4L), DetailLogic.availableFiles(movieDetail, null, null).map { it.id })

        val tvDetail = LibraryItemDetailView(
            kind = "tv",
            seasons = listOf(1),
            files = listOf(
                LibraryFileView(id = 11, fileName = "s01e01-1080p.mkv", seasonNumber = 1, episodeNumber = 1, state = "in_place"),
                LibraryFileView(id = 12, fileName = "s01e01-4k.mkv", seasonNumber = 1, episodeNumber = 1, state = "in_place"),
                LibraryFileView(id = 13, fileName = "s01e01-missing.mkv", seasonNumber = 1, episodeNumber = 1, state = "missing"),
                LibraryFileView(id = 21, fileName = "s01e02-1080p.mkv", seasonNumber = 1, episodeNumber = 2, state = "in_place"),
            ),
        )
        // 按 episode.fileIds 排优先序（12 在 11 前），自动剔除 missing
        val ep1 = EpisodeView(episodeNumber = 1, owned = true, fileIds = listOf(12, 11, 13))
        assertEquals(listOf(12L, 11L), DetailLogic.availableFiles(tvDetail, 1, ep1).map { it.id })
        // 切到第 2 集只返回第 2 集的文件
        val ep2 = EpisodeView(episodeNumber = 2, owned = true, fileIds = listOf(21))
        assertEquals(listOf(21L), DetailLogic.availableFiles(tvDetail, 1, ep2).map { it.id })
        // 无季集匹配时按 fileIds 兜底
        val fallbackDetail = LibraryItemDetailView(
            kind = "tv",
            files = listOf(
                LibraryFileView(id = 91, fileName = "x.mkv", state = "in_place"),
                LibraryFileView(id = 92, fileName = "y.mkv", state = "in_place"),
            ),
        )
        val epFallback = EpisodeView(episodeNumber = 5, owned = true, fileIds = listOf(92, 91, 92))
        assertEquals(listOf(92L, 91L), DetailLogic.availableFiles(fallbackDetail, 2, epFallback).map { it.id })
        assertEquals(emptyList<LibraryFileView>(), DetailLogic.availableFiles(tvDetail, null, ep1))
        assertEquals(emptyList<LibraryFileView>(), DetailLogic.availableFiles(tvDetail, 1, null))
    }

    @Test
    fun versionOptionAndButtonLabels() {
        assertEquals("4K — Movie.2160p.Remux.mkv", DetailLogic.versionOptionLabel(LibraryFileView(id = 1, fileName = "Movie.2160p.Remux.mkv", resolution = "2160p")))
        assertEquals("8K — Demo.mkv", DetailLogic.versionOptionLabel(LibraryFileView(id = 2, fileName = "Demo.mkv", resolution = "4320p")))
        assertEquals("2K — Demo.mkv", DetailLogic.versionOptionLabel(LibraryFileView(id = 3, fileName = "Demo.mkv", resolution = "1440")))
        assertEquals("1080p — Show.S01E01.mkv", DetailLogic.versionOptionLabel(LibraryFileView(id = 4, fileName = "Show.S01E01.mkv", resolution = " 1080P ")))
        assertEquals("720p — Show.mkv", DetailLogic.versionOptionLabel(LibraryFileView(id = 5, fileName = "Show.mkv", resolution = "720")))
        assertEquals("Show.mkv", DetailLogic.versionOptionLabel(LibraryFileView(id = 6, fileName = "Show.mkv", resolution = null)))
        assertEquals("Show.mkv", DetailLogic.versionOptionLabel(LibraryFileView(id = 7, fileName = "Show.mkv", resolution = "   ")))

        assertEquals("版本", DetailLogic.versionButtonLabel(null))
        assertEquals("版本 · 4K", DetailLogic.versionButtonLabel(LibraryFileView(id = 1, fileName = "a.mkv", resolution = "2160p")))
        assertEquals("版本 · 1080p", DetailLogic.versionButtonLabel(LibraryFileView(id = 2, fileName = "b.mkv", resolution = "1080p")))
        assertEquals("版本 · 已选", DetailLogic.versionButtonLabel(LibraryFileView(id = 3, fileName = "c.mkv", resolution = null)))
    }

    @Test
    fun pickedVersionFileIdAndEpisodeCardScoping() {
        val files = listOf(
            LibraryFileView(id = 743, fileName = "1080p.mkv", state = "in_place"),
            LibraryFileView(id = 4260, fileName = "2160p.mkv", state = "in_place"),
        )
        // 未选过：返回 null，交给服务端择优
        assertNull(DetailLogic.pickedVersionFileId(null, files))
        // 显式选了任意一个（包括第一项）：锁定
        assertEquals(743L, DetailLogic.pickedVersionFileId(743L, files))
        assertEquals(4260L, DetailLogic.pickedVersionFileId(4260L, files))
        // 已选文件不在当前单元的在位列表中（切集或被删）：不锁
        assertNull(DetailLogic.pickedVersionFileId(1795L, files))
        assertNull(DetailLogic.pickedVersionFileId(743L, emptyList()))

        // 分集横排卡片：同一季同一集才沿用，跨集或跨季为 null
        assertEquals(4260L, DetailLogic.episodeCardFileId(1, 1, 1, 1, 4260L))
        assertNull(DetailLogic.episodeCardFileId(1, 1, 1, 2, 4260L))
        assertNull(DetailLogic.episodeCardFileId(1, 1, 2, 1, 4260L))
        assertNull(DetailLogic.episodeCardFileId(1, 1, null, 1, 4260L))
        assertNull(DetailLogic.episodeCardFileId(1, 1, 1, 1, null))
    }
}

class PersonLogicTest {
    private fun credit(id: Long, department: String = "cast", kind: String = "movie", year: Long? = 2010, character: String? = null, library: Long? = 1, title: String = "盗梦空间") =
        PersonCreditView(mediaItemId = id, kind = kind, title = title, year = year, department = department, character = character, libraryId = library)

    @Test
    fun focusDetail() {
        assertEquals("饰 柯布 · 2010", PersonLogic.focusDetail(credit(1, character = "柯布")))
        assertEquals("导演 · 2010", PersonLogic.focusDetail(credit(1, "director")))
        assertEquals("主创 · 2010", PersonLogic.focusDetail(credit(1, "director", kind = "tv")))
        assertEquals("2010", PersonLogic.focusDetail(credit(1, character = "")))
        assertEquals("饰 柯布 · 2010 · 片源已移除", PersonLogic.focusDetail(credit(1, character = "柯布", library = null)))
        assertEquals("片源已移除", PersonLogic.focusDetail(credit(1, year = null, library = null)))
        // 什么都没有又能点：写片名
        assertEquals("盗梦空间", PersonLogic.focusDetail(credit(1, year = null)))
    }

    @Test
    fun sectionsAndSummary() {
        val actorOnly = PersonView(credits = listOf(credit(1), credit(2)))
        assertEquals(listOf("参演"), PersonLogic.sections(actorOnly).map { it.title })
        assertEquals("库内 2 部", PersonLogic.summary(actorOnly))
        val both = PersonView(credits = listOf(credit(1), credit(2), credit(2, "director"), credit(3, "director")))
        assertEquals(listOf("参演", "执导"), PersonLogic.sections(both).map { it.title })
        assertEquals("库内 3 部 · 参演 2 · 执导 2", PersonLogic.summary(both))
        assertEquals("库内 0 部", PersonLogic.summary(PersonView()))
    }
}
