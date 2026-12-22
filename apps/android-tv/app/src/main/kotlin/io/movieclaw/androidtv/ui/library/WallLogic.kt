package io.movieclaw.androidtv.ui.library

import io.movieclaw.androidtv.i18n.TvStrings
import io.movieclaw.androidtv.ui.shell.WallSource
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/** 排序选择：档位 + 是否反转了自然方向（WallSortState） */
data class WallSort(val sort: String, val reversed: Boolean = false)

/**
 * 一面墙怎么取数（与首页那一行同一套参数）：哪个接口 + 查询参数。界面按它调接口，单测按它核对参数。
 */
data class WallQuery(
    val endpoint: Endpoint,
    val id: Long? = null,
    val kind: String? = null,
    val sort: String? = null,
    val order: String? = null,
    val w: String? = null,
    val g: String? = null,
    val unwatchedFirst: Boolean? = null,
    val d: String? = null,
    val res: String? = null,
    val hdr: Boolean? = null,
    /** 演员名（只有媒体库墙用：本地/NFO 库详情页点演员进来） */
    val actor: String? = null,
) {
    enum class Endpoint { Library, MediaKind, Collection, Favorites }
}

/** 海报墙排序与取数的纯逻辑（LibraryShared.swift WallSortDirections / TVRowWallView.reload） */
object WallLogic {
    /** 电视上媒体库墙提供的排序档 */
    val LIBRARY_SORTS = listOf("added_at", "release_date", "rating", "title")

    /** 一档排序的自然方向是不是升序；null = 没有方向（随便看看、未看优先） */
    fun naturalAscending(sort: String): Boolean? = when (sort) {
        "title", "probing", "runtime" -> true
        "added_at", "release_date", "favorited_at", "rating", "size", "last_played" -> false
        else -> null
    }

    /** 反转了自然方向才带 order：自然升序（片名）反转是 desc，其余反转是 asc */
    fun orderParam(sort: String, reversed: Boolean): String? {
        if (!reversed) return null
        val asc = naturalAscending(sort) ?: return null
        return if (asc) "desc" else "asc"
    }

    /** 「最近观看」只要播过的（w=seen）；只看未看是 w=unwatched；否则不带 */
    fun watchParam(sort: String, unwatched: Boolean, unfinished: Boolean = false): String? = when {
        sort == "last_played" -> "seen"
        unfinished -> "unfinished"
        unwatched -> "unwatched"
        else -> null
    }

    /** 不带库名的短标签（HomeRows.preset(sort).short） */
    fun shortLabel(sort: String, reversed: Boolean = false): String = when (sort) {
        "release_date" -> if (reversed) TvStrings.homeSortEarliestReleased() else TvStrings.homeSortRecentlyReleased()
        "last_played" -> if (reversed) TvStrings.homeSortLeastRecentlyWatched() else TvStrings.homeSortRecentlyWatched()
        "rating" -> if (reversed) TvStrings.homeSortLowestRated() else TvStrings.homeSortHighestRated()
        "random" -> TvStrings.homeSortShuffle()
        "title" -> if (reversed) "Z–A" else "A–Z"
        else -> if (reversed) TvStrings.homeSortEarliestAdded() else TvStrings.homeSortRecentlyAdded()
    }

    /** 媒体库墙右上角按钮上的字：「排序与筛选 · 最近添加」（条件写在标题旁的摘要里） */
    fun sortButtonLabel(sort: String): String = TvStrings.wallSortAndFilterButton(shortLabel(sort))

    /** 媒体库墙的请求：排序、反转才带 order，再带上筛选条件（墙、索引、计数、放宽建议同一份展开） */
    fun libraryQuery(libraryId: Long, sort: WallSort, filter: WallFilter = WallFilter()) = WallQuery(
        WallQuery.Endpoint.Library,
        id = libraryId,
        sort = sort.sort,
        order = orderParam(sort.sort, sort.reversed),
        w = filter.w,
        g = filter.g,
        d = filter.d,
        res = filter.res,
        hdr = filter.hdr,
        actor = filter.actor,
    )

    /** 合集墙提供的排序：「合集顺序」= 不传排序，由服务端按合集自己的顺序给 */
    const val COLLECTION_ORDER = "collection"
    val COLLECTION_SORTS = listOf(COLLECTION_ORDER, "added_at", "release_date", "rating", "title")

    fun collectionLabel(sort: String): String = if (sort == COLLECTION_ORDER) TvStrings.wallCollectionOrder() else shortLabel(sort)

    fun collectionQuery(collectionId: Long, sort: WallSort): WallQuery {
        val key = sort.sort.takeIf { it != COLLECTION_ORDER }
        return WallQuery(WallQuery.Endpoint.Collection, id = collectionId, sort = key, order = key?.let { orderParam(it, sort.reversed) })
    }

    fun collectionSortKey(collectionId: Long) = "movieclaw.tv.collection-sort.$collectionId"

    /** 首页一行「查看全部」/ 按类型墙的请求（TVRowWallView.reload） */
    fun rowQuery(source: WallSource): WallQuery = when (source) {
        is WallSource.Library -> WallQuery(
            WallQuery.Endpoint.Library,
            id = source.id,
            sort = source.sort,
            order = orderParam(source.sort, source.reversed),
            w = watchParam(source.sort, source.unwatched, source.unfinished),
        )
        is WallSource.MediaKind -> WallQuery(
            WallQuery.Endpoint.MediaKind,
            kind = source.kind,
            sort = source.sort,
            order = orderParam(source.sort, source.reversed),
            w = watchParam(source.sort, source.unwatched, source.unfinished),
        )
        is WallSource.Collection -> WallQuery(
            WallQuery.Endpoint.Collection,
            id = source.id,
            sort = source.sort,
            order = orderParam(source.sort, source.reversed),
        )
        is WallSource.Genre -> WallQuery(WallQuery.Endpoint.MediaKind, kind = source.kind, sort = "added_at", g = source.genre.toString())
        is WallSource.Favorites -> {
            // 「未看优先」是首页收藏行的一档：同首页取数（sort 改成收藏时间、加 unwatched_first）
            val unwatchedFirst = source.sort == "unwatched_first"
            WallQuery(
                WallQuery.Endpoint.Favorites,
                sort = if (unwatchedFirst) "favorited_at" else source.sort,
                order = orderParam(source.sort, source.reversed),
                unwatchedFirst = unwatchedFirst,
            )
        }
    }

    /**
     * 标题旁的总数：只在确切知道时写——媒体库没加筛选（不是只看未看、不是最近观看）时用库的统计，收藏用接口给的总数，类型墙用色块上的部数。
     */
    fun rowCount(source: WallSource, libraryItemCount: Long?): Long? = when (source) {
        is WallSource.Library -> if (source.unfinished || source.unwatched || source.sort == "last_played") null else source.count ?: libraryItemCount
        is WallSource.Favorites -> source.total
        is WallSource.Genre -> source.count
        is WallSource.MediaKind, is WallSource.Collection -> null
    }

    /** 本机记忆的键（同 Apple 端 movieclaw.tv.wall-sort.{id} 与 .unwatched） */
    fun sortKey(libraryId: Long) = "movieclaw.tv.wall-sort.$libraryId"

    fun encodeSort(sort: WallSort): String = buildJsonObject {
        put("sort", sort.sort)
        put("reversed", sort.reversed)
    }.toString()

    /** 读记忆的排序；坏数据或电视上不提供的档位退回默认（最近添加） */
    fun decodeSort(raw: String?, allowed: List<String> = LIBRARY_SORTS, fallback: WallSort = WallSort("added_at")): WallSort {
        if (raw == null) return fallback
        return runCatching {
            val obj = Json.parseToJsonElement(raw).jsonObject
            val sort = (obj["sort"] as? JsonPrimitive)?.content ?: return fallback
            val reversed = obj["reversed"]?.jsonPrimitive?.booleanOrNull ?: false
            if (sort in allowed) WallSort(sort, reversed) else fallback
        }.getOrDefault(fallback)
    }
}
