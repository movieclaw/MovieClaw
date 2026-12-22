package io.movieclaw.android.feature.library

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import io.movieclaw.android.core.designsystem.Accent
import io.movieclaw.android.core.designsystem.Bg
import io.movieclaw.android.core.designsystem.ErrorPane
import io.movieclaw.android.core.designsystem.LineSoft
import io.movieclaw.android.core.designsystem.LibraryItemCard
import io.movieclaw.android.core.designsystem.McTopBar
import io.movieclaw.android.core.designsystem.McTopBarVariant
import io.movieclaw.android.core.designsystem.McType
import io.movieclaw.android.core.designsystem.TextFaint
import io.movieclaw.android.core.designsystem.TextMuted
import io.movieclaw.android.core.designsystem.TextPrimary
import io.movieclaw.android.core.model.GenreLabels
import io.movieclaw.android.core.model.LibraryItemView
import io.movieclaw.android.core.network.ApiFactory
import io.movieclaw.android.core.network.dataOrThrow
import io.movieclaw.android.core.network.friendlyMessage
import io.movieclaw.android.core.session.SessionRepository
import io.movieclaw.android.i18n.MobileStrings
import javax.inject.Inject
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import io.movieclaw.android.core.designsystem.mcGridCells
import io.movieclaw.android.core.designsystem.mcCards

/**
 * 按类型的跨库海报墙（`/library/kind/{movie|tv|video}`，网页 `/library/kind/{类型}` 的对应物）：
 * 首页「全部电影 · 最近添加」那一行点「查看全部」进来的地方。
 *
 * 成员 = 当前身份可见、没被管理员排除出首页的同类型库，同一部片在 4K 库和普通库里
 * 各有一份时只出现一格；每格点进它自己的落点库。口径全在服务端（`/libraries/kinds/{kind}`）。
 *
 * 刻意比单库页薄（与网页同）：没有筛选条、没有索引条，只有排序。
 */

/** 一档排序：服务端 sort 键 + 展示名（不反转，一律走自然方向；方向文案见下） */
private data class KindSortOption(val sort: String, val label: String)

/** 其他视频没有评分与上映时间（列出来只会排出一面按 id 的墙，按类型裁掉） */
private fun sortOptionsFor(kind: String): List<KindSortOption> = listOf(
    // 默认档就是「最近添加」：从首页那一行点进来，顺序不该变
    KindSortOption("added_at", MobileStrings.libSortRecentlyAdded()),
    KindSortOption("title", MobileStrings.libSortByTitle()),
) + if (kind == "video") {
    listOf(
        KindSortOption("runtime", MobileStrings.libSortByRuntime()),
        KindSortOption("size", MobileStrings.libSortBySize()),
        KindSortOption("last_played", MobileStrings.libSortRecentlyWatched()),
    )
} else {
    listOf(
        KindSortOption("release_date", MobileStrings.libSortByReleaseDate()),
        KindSortOption("rating", MobileStrings.libSortByRating()),
        KindSortOption("runtime", MobileStrings.libSortByRuntime()),
        KindSortOption("size", MobileStrings.libSortBySize()),
        KindSortOption("last_played", MobileStrings.libSortRecentlyWatched()),
    )
}

/** 「全部电影」这类行的名字（网页 `MEDIA_KIND_LABELS` 同口径） */
internal fun mediaKindLabel(kind: String): String = when (kind) {
    "movie" -> MobileStrings.libMediaKindMovie()
    "tv" -> MobileStrings.libMediaKindTv()
    "video" -> MobileStrings.libMediaKindOtherVideo()
    else -> MobileStrings.libMediaKindTitles()
}

private fun allKindTitle(kind: String): String = when (kind) {
    "movie" -> MobileStrings.libKindWallAllMovies()
    "tv" -> MobileStrings.libKindWallAllTv()
    "video" -> MobileStrings.libKindWallAllVideos()
    else -> MobileStrings.libKindWallAllTitles()
}

private fun genreKindSummary(kind: String, total: Int, libraryCount: Int): String = when (kind) {
    "movie" -> MobileStrings.libKindWallGenreMovieSummary(total, libraryCount)
    "tv" -> MobileStrings.libKindWallGenreTvSummary(total, libraryCount)
    "video" -> MobileStrings.libKindWallGenreVideoSummary(total, libraryCount)
    else -> MobileStrings.libKindWallGenreTitleSummary(total, libraryCount)
}

@HiltViewModel
class KindWallViewModel @Inject constructor(
    savedStateHandle: androidx.lifecycle.SavedStateHandle,
    private val apiFactory: ApiFactory,
    private val repository: SessionRepository,
) : ViewModel() {

    val kind: String = savedStateHandle.get<String>("kind").orEmpty().ifBlank { "movie" }
    /**
     * TMDB genre id（首页类型色块点进来带的）；null = 不过滤。
     * 与网页同一条校验：只认纯数字 id，别的形状当没带。
     */
    val genre: String? = savedStateHandle.get<String>("genre")
        ?.takeIf { it.isNotBlank() && it.all(Char::isDigit) }

    data class UiState(
        val loading: Boolean = true,
        val error: String? = null,
        val items: List<LibraryItemView> = emptyList(),
        val total: Int = 0,
        val libraryCount: Int = 0,
        val sort: String = "added_at",
        val watch: String? = null,
        val loadingMore: Boolean = false,
    )

    private val _ui = MutableStateFlow(UiState())
    val ui = _ui.asStateFlow()

    val origin: String? get() = repository.ui.value.origin

    private var requestJob: kotlinx.coroutines.Job? = null

    init { load() }

    fun load() {
        requestJob?.cancel()
        requestJob = viewModelScope.launch {
            val origin = origin
            if (origin == null) { _ui.update { it.copy(loading = false, error = MobileStrings.libCommonServerNotConnected()) }; return@launch }
            _ui.update { it.copy(loading = true, error = null) }
            try {
                val api = apiFactory.forOrigin(origin)
                // 概况也要带 g：页头计数是「这面墙」的口径（带类型进来的墙不该报全类型的部数）
                val summary = api.libraryKindSummary(kind, watch = _ui.value.watch, genres = genre).dataOrThrow()
                val items = api.libraryKindItems(
                    kind = kind,
                    sort = _ui.value.sort,
                    limit = PAGE_SIZE,
                    offset = 0,
                    genres = genre,
                    watch = _ui.value.watch,
                ).dataOrThrow()
                _ui.update {
                    it.copy(
                        loading = false,
                        items = items,
                        total = summary.itemCount,
                        libraryCount = summary.libraryIds.size,
                    )
                }
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                _ui.update { it.copy(loading = false, error = friendlyMessage(e)) }
            }
        }
    }

    fun setWatch(watch: String?) {
        _ui.update { it.copy(watch = watch) }
        load()
    }

    fun setSort(sort: String) {
        if (sort == _ui.value.sort) return
        _ui.update { it.copy(sort = sort) }
        load()
    }

    fun loadMore() {
        val state = _ui.value
        if (state.loading || state.loadingMore || state.items.size >= state.total) return
        requestJob = viewModelScope.launch {
            val origin = origin ?: return@launch
            _ui.update { it.copy(loadingMore = true) }
            runCatching {
                apiFactory.forOrigin(origin).libraryKindItems(
                    kind = kind,
                    sort = state.sort,
                    limit = PAGE_SIZE,
                    offset = state.items.size,
                    genres = genre,
                    watch = state.watch,
                ).dataOrThrow()
            }
                .onSuccess { more -> _ui.update { it.copy(loadingMore = false, items = it.items + more) } }
                .onFailure { _ui.update { it.copy(loadingMore = false) } }
        }
    }

    private companion object {
        /** 每次向服务端要的格数，与单库海报墙同一页长 */
        const val PAGE_SIZE = 60
    }
}

/** 类型墙观看条件（值 → 文案）；"" = 全部 */
private val KIND_WALL_WATCH_OPTIONS: List<Pair<String, String>>
    get() = listOf(
        "" to MobileStrings.libCommonAll(),
        "unwatched" to MobileStrings.libCommonUnwatched(),
        "unfinished" to MobileStrings.libCommonUnfinished(),
    )

@Composable
fun KindWallScreen(
    onBack: () -> Unit,
    onOpenItem: (Long, Long) -> Unit,
    vm: KindWallViewModel = hiltViewModel(),
) {
    val state by vm.ui.collectAsStateWithLifecycle()
    val origin = vm.origin
    // 带类型（首页色块点进来）：标题是类型名——与 Web/iOS 同一张表按 id 反查，查不到用「类型 N」兜底；
    // 不带类型：「全部电影 / 全部剧集」。标题**只在顶栏写一遍**（与 iOS 同版式；
    // 此前页头大标题与顶栏各写一遍，看起来就是标题重复）
    val label = vm.genre?.toIntOrNull()?.let { GenreLabels.nameOf(it) } ?: allKindTitle(vm.kind)
    val gridState = androidx.compose.foundation.lazy.grid.rememberLazyGridState()

    androidx.compose.runtime.LaunchedEffect(gridState, state.items.size) {
        androidx.compose.runtime.snapshotFlow {
            gridState.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0
        }.collect { last ->
            val total = gridState.layoutInfo.totalItemsCount
            if (total > 0 && last >= total - 8) vm.loadMore()
        }
    }

    // 顶栏**随流排**（与合集详情等子页同版式）：浮层写法会让页头首行顶进顶栏里
    // ——此前大标题与顶栏标题叠着显示（看着就是「标题重复」）也有这一半原因
    Column(Modifier.fillMaxSize().background(Bg)) {
        McTopBar(
            variant = McTopBarVariant.Sub,
            title = label,
            onBack = onBack,
        )
        Column(Modifier.fillMaxSize()) {
            // 页头只有一行统计（标题在顶栏，与 iOS 同版式）：带类型写「N 部电影 · 来自 M 个库」
            // （计数走筛后口径），不带类型写「N 部作品」并说明去重口径——文案与 Web/iOS 逐字一致
            Column(Modifier.padding(horizontal = mcCards.pagePadding, vertical = 14.dp)) {
                if (state.total > 0) {
                    Text(
                        if (vm.genre == null) {
                            MobileStrings.libKindWallSummaryDedup(state.total, state.libraryCount)
                        } else {
                            genreKindSummary(vm.kind, state.total, state.libraryCount)
                        },
                        style = McType.body,
                        color = TextMuted,
                    )
                }
            }

            LazyRow(
                contentPadding = PaddingValues(horizontal = mcCards.pagePadding),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.selectableGroup(),
            ) {
                items(KIND_WALL_WATCH_OPTIONS) { (watch, label) ->
                    // 单选语义：TalkBack 要读出「已选中 / 未选中」，不能只靠颜色区分
                    val on = state.watch.orEmpty() == watch
                    Text(label, style = McType.caption, color = if (on) TextPrimary else TextMuted,
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .background(if (on) Color.White.copy(alpha = 0.14f) else Color.Transparent)
                            .selectable(selected = on, role = Role.RadioButton) { vm.setWatch(watch.ifBlank { null }) }
                            .padding(horizontal = 12.dp, vertical = 8.dp))
                }
            }

            // 排序档（横向 chips）：只有排序，没有筛选条与索引条（网页这面墙刻意做薄）
            LazyRow(
                contentPadding = PaddingValues(horizontal = mcCards.pagePadding),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items(sortOptionsFor(vm.kind), key = { it.sort }) { option ->
                    val on = option.sort == state.sort
                    Text(
                        option.label,
                        style = McType.caption,
                        color = if (on) TextPrimary else TextMuted,
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .background(if (on) Color.White.copy(alpha = 0.14f) else Color.White.copy(alpha = 0.05f))
                            .border(1.dp, if (on) Color.Transparent else LineSoft, RoundedCornerShape(999.dp))
                            .clickable { vm.setSort(option.sort) }
                            .padding(horizontal = 12.dp, vertical = 6.dp),
                    )
                }
            }
            Spacer(Modifier.height(12.dp))

            when {
                state.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(color = TextMuted)
                }
                state.error != null -> ErrorPane(message = state.error!!, onRetry = vm::load)
                state.items.isEmpty() -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    val watchLabel = KIND_WALL_WATCH_OPTIONS.firstOrNull { it.first == state.watch }?.second
                    if (watchLabel == null) {
                        Text(MobileStrings.libKindWallEmptyKind(), style = McType.body, color = TextFaint)
                    } else {
                        // 观看条件把墙筛空了：说清是筛选造成的，并给一键清除
                        val emptyWatchTitle = when (state.watch) {
                            "unwatched" -> MobileStrings.libKindWallEmptyUnwatched()
                            "unfinished" -> MobileStrings.libKindWallEmptyUnfinished()
                            else -> MobileStrings.libKindWallEmptyByWatch(watchLabel)
                        }
                        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(emptyWatchTitle, style = McType.body, color = TextPrimary)
                            Text(MobileStrings.libKindWallEmptyWatchHint(), style = McType.caption, color = TextFaint)
                            TextButton(onClick = { vm.setWatch(null) }) { Text(MobileStrings.libKindWallClearWatchFilter(), style = McType.caption, color = Accent) }
                        }
                    }
                }
                else -> LazyVerticalGrid(
                    state = gridState,
                    columns = mcGridCells(phoneColumns = 2),
                    contentPadding = PaddingValues(
                        start = mcCards.pagePadding,
                        end = mcCards.pagePadding,
                        bottom = 24.dp,
                    ),
                    verticalArrangement = Arrangement.spacedBy(18.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                    modifier = Modifier.fillMaxSize(),
                ) {
                    items(state.items, key = { it.mediaItemId }) { item ->
                        LibraryItemCard(
                            item = item,
                            origin = origin,
                            onClick = { onOpenItem(item.libraryId ?: -1L, item.mediaItemId) },
                        )
                    }
                    if (state.loadingMore) {
                        item(span = { GridItemSpan(maxLineSpan) }) {
                            Box(Modifier.fillMaxWidth().padding(14.dp), contentAlignment = Alignment.Center) {
                                CircularProgressIndicator(color = TextMuted, modifier = Modifier.size(20.dp))
                            }
                        }
                    }
                }
            }
        }

    }
}
