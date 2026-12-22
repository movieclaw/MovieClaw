package io.movieclaw.androidtv.ui.detail

import android.app.Application
import android.view.KeyEvent
import androidx.activity.ComponentActivity
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasAnyDescendant
import androidx.compose.ui.test.isFocused
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.assert
import io.movieclaw.androidtv.ui.FakeTransport
import io.movieclaw.androidtv.ui.TV_QUALIFIERS
import io.movieclaw.androidtv.ui.focusedText
import io.movieclaw.androidtv.ui.press
import io.movieclaw.androidtv.ui.savePreview
import io.movieclaw.androidtv.ui.setTvContent
import io.movieclaw.androidtv.ui.shell.LocalRouter
import io.movieclaw.androidtv.ui.shell.Router
import io.movieclaw.core.model.generated.EpisodeView
import io.movieclaw.core.model.generated.LibraryFileView
import io.movieclaw.core.model.generated.LibraryItemDetailView
import io.movieclaw.core.model.generated.PlaybackStateView
import io.movieclaw.core.model.generated.SeasonEpisodesView
import io.movieclaw.core.network.generated.McApi
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * 详情页版本选择回归测试（issue #1369）：
 * - 在位文件 < 2 个时不显示「版本」按钮，起播 fileId 为 null；
 * - 电影与剧集当前分集在位文件 >= 2 个时显示可聚焦的「版本」按钮（分辨率 — 文件名）；
 * - 未显式选择版本或按返回取消时 fileId 保持 null（交由服务端择优）；
 * - 显式选择版本后「播放」与「从头播放」携带对应 fileId，选「自动（服务端择优）」可恢复 null；
 * - 切换分集时不跨集沿用已选版本，回到详情切换至新分集后版本选择重置为 null。
 */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [34], qualifiers = TV_QUALIFIERS)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class VersionPickerTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()

    private fun file(
        id: Long,
        name: String,
        resolution: String? = null,
        state: String = "in_place",
        season: Long = 0,
        episode: Long = 0,
    ) = LibraryFileView(
        id = id,
        fileName = name,
        resolution = resolution,
        state = state,
        seasonNumber = season,
        episodeNumber = episode,
    )

    @Test
    fun movieWithSingleInPlaceFileHidesVersionPicker() {
        val router = Router()
        val detail = LibraryItemDetailView(
            mediaItemId = 10,
            kind = "movie",
            title = "沙丘",
            year = 2021,
            files = listOf(
                file(101, "Dune.1080p.WEB-DL.mkv", resolution = "1080p", state = "in_place"),
                file(102, "Dune.2160p.Remux.mkv", resolution = "2160p", state = "missing"),
                file(103, "Dune.720p.mkv", resolution = "720p", state = "trashed"),
            ),
        )
        rule.setTvContent(mapOf("/libraries/1/items/10" to detail)) {
            CompositionLocalProvider(LocalRouter provides router) { ItemDetailScreen(1, 10) }
        }
        rule.mainClock.advanceTimeBy(1_000)
        rule.waitForIdle()

        rule.onNodeWithTag("version", useUnmergedTree = true).assertDoesNotExist()
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertNotNull(router.player)
        assertEquals(10L, router.player?.mediaItemId)
        assertNull("单在位文件起播应由服务端择优", router.player?.fileId)
    }

    @Test
    fun movieVersionSelectionControlsPlayAndRestartFileId() {
        val router = Router()
        val detail = LibraryItemDetailView(
            mediaItemId = 11,
            kind = "movie",
            title = "银翼杀手 2049",
            year = 2017,
            files = listOf(
                file(201, "Blade.Runner.1080p.WEB-DL.mkv", resolution = "1080p"),
                file(202, "Blade.Runner.2160p.Remux.mkv", resolution = "2160p"),
                file(203, "Blade.Runner.missing.mkv", resolution = "720p", state = "missing"),
            ),
        )
        val resume = PlaybackStateView(positionMs = 120_000, played = false)
        rule.setTvContent(
            mapOf(
                "/libraries/1/items/11" to detail,
                "/playback/resume" to resume,
            ),
        ) {
            CompositionLocalProvider(LocalRouter provides router) { ItemDetailScreen(1, 11) }
        }
        rule.mainClock.advanceTimeBy(1_000)
        rule.waitForIdle()

        // 1. 未显式选版本时起播：fileId 必须为 null（不锁默认第一项）
        rule.onNodeWithTag("version", useUnmergedTree = true).assertIsDisplayed()
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals(11L, router.player?.mediaItemId)
        assertNull("未手选版本时 fileId 应为 null", router.player?.fileId)
        router.closePlayer()
        rule.mainClock.advanceTimeBy(1_000)
        rule.waitForIdle()

        // 2. 遥控器向右移过「从头播放」落到「版本」按钮，打开后展示在位版本（分辨率 — 文件名），不含 missing
        rule.press(KeyEvent.KEYCODE_DPAD_RIGHT)
        assertEquals("从头播放", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_RIGHT)
        rule.onNodeWithTag("version", useUnmergedTree = true).assert(isFocused())
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)

        rule.onNodeWithTag("version-picker", useUnmergedTree = true).assertIsDisplayed()
        rule.onNodeWithText("1080p — Blade.Runner.1080p.WEB-DL.mkv", useUnmergedTree = true).assertIsDisplayed()
        rule.onNodeWithText("4K — Blade.Runner.2160p.Remux.mkv", useUnmergedTree = true).assertIsDisplayed()
        rule.onNodeWithTag("version-option:203", useUnmergedTree = true).assertDoesNotExist()
        rule.savePreview("detail-version-picker")

        // 3. 按返回取消不锁定版本，焦点回到「版本」按钮
        rule.press(KeyEvent.KEYCODE_BACK)
        rule.onNodeWithTag("version-picker", useUnmergedTree = true).assertDoesNotExist()
        rule.onNodeWithTag("version", useUnmergedTree = true).assert(isFocused())

        // 4. 再打开选择第 2 个版本（2160p Remux，id=202）
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        rule.press(KeyEvent.KEYCODE_DPAD_DOWN) // 201
        rule.press(KeyEvent.KEYCODE_DPAD_DOWN) // 202
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        rule.onNodeWithTag("version-picker", useUnmergedTree = true).assertDoesNotExist()
        rule.onNodeWithTag("version", useUnmergedTree = true).assert(isFocused())
        assertTrue("按钮应反映已选版本：${rule.focusedText()}", rule.focusedText().orEmpty().contains("4K"))

        // 5. 「从头播放」和主「继续」按钮均携带 fileId=202
        rule.press(KeyEvent.KEYCODE_DPAD_LEFT) // 从头播放
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals(0L, router.player?.startSeconds)
        assertEquals(202L, router.player?.fileId)
        router.closePlayer()
        rule.mainClock.advanceTimeBy(1_000)
        rule.waitForIdle()

        rule.press(KeyEvent.KEYCODE_DPAD_LEFT) // 主按钮
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertNull(router.player?.startSeconds)
        assertEquals(202L, router.player?.fileId)
        router.closePlayer()
        rule.mainClock.advanceTimeBy(1_000)
        rule.waitForIdle()

        // 6. 选第 1 个版本（id=201）也显式锁定；选「自动」恢复为 null
        rule.press(KeyEvent.KEYCODE_DPAD_RIGHT) // 从头播放
        rule.press(KeyEvent.KEYCODE_DPAD_RIGHT) // 版本
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        rule.press(KeyEvent.KEYCODE_DPAD_UP) // 从 202 上移到 201
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        rule.press(KeyEvent.KEYCODE_DPAD_LEFT)
        rule.press(KeyEvent.KEYCODE_DPAD_LEFT)
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals(201L, router.player?.fileId)
        router.closePlayer()
        rule.mainClock.advanceTimeBy(1_000)
        rule.waitForIdle()

        rule.press(KeyEvent.KEYCODE_DPAD_RIGHT)
        rule.press(KeyEvent.KEYCODE_DPAD_RIGHT)
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        rule.press(KeyEvent.KEYCODE_DPAD_UP) // 从 201 上移到 自动
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals("版本", rule.focusedText())
        rule.press(KeyEvent.KEYCODE_DPAD_LEFT)
        rule.press(KeyEvent.KEYCODE_DPAD_LEFT)
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertNull("切回自动后 fileId 应恢复为 null", router.player?.fileId)
    }

    @Test
    fun seriesVersionSelectionDoesNotLeakAcrossEpisodesAndResetsOnSwitch() {
        val router = Router()
        val detail = LibraryItemDetailView(
            mediaItemId = 20,
            kind = "tv",
            title = "三体",
            year = 2023,
            seasons = listOf(1),
            files = listOf(
                file(301, "ThreeBody.S01E01.1080p.mkv", resolution = "1080p", season = 1, episode = 1),
                file(302, "ThreeBody.S01E01.2160p.Remux.mkv", resolution = "2160p", season = 1, episode = 1),
                file(401, "ThreeBody.S01E02.1080p.mkv", resolution = "1080p", season = 1, episode = 2),
                file(402, "ThreeBody.S01E02.2160p.Remux.mkv", resolution = "2160p", season = 1, episode = 2),
            ),
        )
        val eps = listOf(
            EpisodeView(episodeNumber = 1, name = "第一集", owned = true, fileIds = listOf(301, 302)),
            EpisodeView(episodeNumber = 2, name = "第二集", owned = true, fileIds = listOf(401, 402)),
        )
        rule.setTvContent(
            mapOf(
                "/libraries/1/items/20" to detail,
                "/libraries/1/items/20/episodes" to SeasonEpisodesView(1, eps, resumeEpisode = 1),
            ),
        ) {
            CompositionLocalProvider(LocalRouter provides router) { ItemDetailScreen(1, 20) }
        }
        rule.mainClock.advanceTimeBy(1_000)
        rule.waitForIdle()

        // 第 1 集显式选择 2160p（id=302）
        rule.press(KeyEvent.KEYCODE_DPAD_RIGHT)
        rule.onNodeWithTag("version", useUnmergedTree = true).assert(isFocused())
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        rule.press(KeyEvent.KEYCODE_DPAD_DOWN) // 301
        rule.press(KeyEvent.KEYCODE_DPAD_DOWN) // 302
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertTrue(rule.focusedText().orEmpty().contains("4K"))

        // 首屏起播第 1 集：携带 fileId=302
        rule.press(KeyEvent.KEYCODE_DPAD_LEFT)
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals(1L, router.player?.seasonNumber)
        assertEquals(1L, router.player?.episodeNumber)
        assertEquals(302L, router.player?.fileId)
        router.closePlayer()
        rule.mainClock.advanceTimeBy(1_200)
        rule.waitForIdle()

        // 下滑到分集横排，切到第 2 集起播：绝不沿用第 1 集的 fileId=302
        rule.press(KeyEvent.KEYCODE_DPAD_DOWN, settleMs = 800)
        rule.onNodeWithTag("ep:1", useUnmergedTree = true).assert(hasAnyDescendant(isFocused()))
        rule.press(KeyEvent.KEYCODE_DPAD_RIGHT)
        rule.onNodeWithTag("ep:2", useUnmergedTree = true).assert(hasAnyDescendant(isFocused()))
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals(1L, router.player?.seasonNumber)
        assertEquals(2L, router.player?.episodeNumber)
        assertNull("跨集点播不能沿用上一集选中的版本", router.player?.fileId)

        // 播完退回详情：首屏切到第 2 集，版本选择器重置为未选状态
        router.closePlayer()
        rule.mainClock.advanceTimeBy(1_200)
        rule.waitForIdle()
        rule.press(KeyEvent.KEYCODE_DPAD_UP, settleMs = 800)
        rule.press(KeyEvent.KEYCODE_DPAD_RIGHT)
        rule.onNodeWithTag("version", useUnmergedTree = true).assert(isFocused())
        assertEquals("切换分集后应重置已选版本", "版本", rule.focusedText())

        rule.press(KeyEvent.KEYCODE_DPAD_LEFT)
        rule.press(KeyEvent.KEYCODE_DPAD_CENTER)
        assertEquals(1L, router.player?.seasonNumber)
        assertEquals(2L, router.player?.episodeNumber)
        assertNull("切集后未重选版本时 fileId 必须为 null", router.player?.fileId)
    }

    @Test
    fun detailStateResetsPickedVersionWhenAnchorAdvancesAndKeepsOnSameEpisodeRefresh() = runBlocking {
        var resumeEp = 1L
        val detail = LibraryItemDetailView(
            mediaItemId = 30,
            kind = "tv",
            title = "漫长的季节",
            seasons = listOf(1),
            files = listOf(
                file(501, "S01E01.1080p.mkv", resolution = "1080p", season = 1, episode = 1),
                file(502, "S01E01.2160p.mkv", resolution = "2160p", season = 1, episode = 1),
                file(601, "S01E02.1080p.mkv", resolution = "1080p", season = 1, episode = 2),
                file(602, "S01E02.2160p.mkv", resolution = "2160p", season = 1, episode = 2),
            ),
        )
        val eps = listOf(
            EpisodeView(episodeNumber = 1, owned = true, fileIds = listOf(501, 502)),
            EpisodeView(episodeNumber = 2, owned = true, fileIds = listOf(601, 602)),
        )
        val transport = FakeTransport(
            mapOf(
                "/libraries/1/items/30" to detail,
                "/libraries/1/items/30/episodes" to io.movieclaw.androidtv.ui.Responder {
                    SeasonEpisodesView(1, eps, resumeEpisode = resumeEp)
                },
            ),
        )
        val state = DetailState(McApi(transport), 1, 30, "dev")
        state.reload(null)
        assertEquals(1L, state.selectedEpisode?.episodeNumber)
        assertNull(state.pickedVersionFileId)

        // 手选第 1 集 2160p
        state.selectVersion(502L)
        assertEquals(502L, state.pickedVersionFileId)

        // 同一集刷新（锚点未变）：保留已选版本
        state.loadEpisodes(1, keepSelection = true)
        assertEquals(1L, state.selectedEpisode?.episodeNumber)
        assertEquals(502L, state.pickedVersionFileId)

        // 看完第 1 集后服务端锚点推进到第 2 集：自动清空已选版本
        resumeEp = 2L
        state.loadEpisodes(1, keepSelection = true)
        assertEquals(2L, state.selectedEpisode?.episodeNumber)
        assertNull("锚点切集后 selectedVersionFileId 必须重置", state.selectedVersionFileId)
        assertNull("锚点切集后 pickedVersionFileId 必须为 null", state.pickedVersionFileId)
    }
}
