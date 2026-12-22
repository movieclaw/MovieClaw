package io.movieclaw.android.feature.discover

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.Layers
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.Timeline
import androidx.compose.material.icons.rounded.Timer
import androidx.compose.material.icons.rounded.Tv
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.movieclaw.android.core.designsystem.Info
import io.movieclaw.android.core.designsystem.McMetrics
import io.movieclaw.android.core.designsystem.McType
import io.movieclaw.android.core.designsystem.MenuAppear
import io.movieclaw.android.core.designsystem.MenuSurface
import io.movieclaw.android.core.designsystem.TextFaint
import io.movieclaw.android.core.designsystem.TextMuted
import io.movieclaw.android.core.designsystem.TextPrimary
import io.movieclaw.android.i18n.MobileStrings

/**
 * 发现页的筛选状态 —— 口径与移动端网页 lib/discovery-filters.ts 一致：
 * 类型传 **TMDB 数字 ID**、国家传 **ISO 码**，其余传原始值；URL 是筛选状态的唯一来源。
 * 「全部」胶囊的文案规则也来自那里：没选 = 全部；选一项 = 该项值；多选 = 首项 +N。
 *
 * 字段名同网页 / iOS 的 `DiscoveryFilters`（`originCountry` / `ratingGte` / `runtimeLte`）：
 * 与服务端参数一一对应，翻译层（`McApi.discoverTitles`）就是纯搬运——此前叫
 * `country` / `rating` / `runtime`，翻译时对成了不存在的参数名，条件全部静默失效。
 */
data class DiscoveryFilter(
    val genreIds: List<String> = emptyList(),
    val originCountry: String? = null,
    val year: String? = null,
    val ratingGte: String? = null,
    val runtimeLte: String? = null,
    val sort: String? = null,
) {
    /**
     * 已启用的维度数（iOS `DiscoveryFilters.activeCount` 同口径）：排序停在默认的
     * 「热门优先」**不算**启用——它不是条件，勾了它不该把首页翻成筛选结果页。
     */
    val activeCount: Int
        get() = listOf(
            genreIds.isNotEmpty(),
            originCountry != null,
            year != null,
            ratingGte != null,
            runtimeLte != null,
            sort != null && sort != DEFAULT_SORT,
        ).count { it }

    /**
     * 顶栏筛选键的按钮文字（iOS `DiscoverFilterMenu.buttonTitle`）：顶栏寸土寸金，
     * 只写**首个类型**（多个再带个数）；没选类型就是「全部」——不写国家 / 年份那些
     * （那一格的完整条件在结果页的胶囊行里）。
     */
    fun label(): String {
        val first = genreIds.firstOrNull() ?: return MobileStrings.exploreCommonAll()
        val name = genreLabel(first) ?: MobileStrings.exploreDiscoverOneGenreFallback()
        return if (genreIds.size == 1) name else "$name +${genreIds.size - 1}"
    }
}

/** TMDB 类型 ID → 本地化名称（每次访问动态读取，支持运行时即时切换语言） */
private fun genreOptions(): List<Pair<String, String>> = listOf(
    "28" to MobileStrings.exploreDiscoverGenreAction(),
    "12" to MobileStrings.exploreDiscoverGenreAdventure(),
    "16" to MobileStrings.exploreDiscoverGenreAnimation(),
    "35" to MobileStrings.exploreDiscoverGenreComedy(),
    "80" to MobileStrings.exploreDiscoverGenreCrime(),
    "99" to MobileStrings.exploreDiscoverGenreDocumentary(),
    "18" to MobileStrings.exploreDiscoverGenreDrama(),
    "10751" to MobileStrings.exploreDiscoverGenreFamily(),
    "14" to MobileStrings.exploreDiscoverGenreFantasy(),
    "36" to MobileStrings.exploreDiscoverGenreHistory(),
    "27" to MobileStrings.exploreDiscoverGenreHorror(),
    "10402" to MobileStrings.exploreDiscoverGenreMusic(),
    "9648" to MobileStrings.exploreDiscoverGenreMystery(),
    "10749" to MobileStrings.exploreDiscoverGenreRomance(),
    "878" to MobileStrings.exploreDiscoverGenreSciFi(),
    "10770" to MobileStrings.exploreDiscoverGenreTvMovie(),
    "53" to MobileStrings.exploreDiscoverGenreThriller(),
    "10752" to MobileStrings.exploreDiscoverGenreWar(),
    "37" to MobileStrings.exploreDiscoverGenreWestern(),
)

private fun countryOptions(): List<Pair<String, String>> = listOf(
    "CN" to MobileStrings.exploreDiscoverCountryCn(),
    "US" to MobileStrings.exploreDiscoverCountryUs(),
    "JP" to MobileStrings.exploreDiscoverCountryJp(),
    "KR" to MobileStrings.exploreDiscoverCountryKr(),
    "GB" to MobileStrings.exploreDiscoverCountryGb(),
    "FR" to MobileStrings.exploreDiscoverCountryFr(),
    "HK" to MobileStrings.exploreDiscoverCountryHk(),
    "TW" to MobileStrings.exploreDiscoverCountryTw(),
    "IN" to MobileStrings.exploreDiscoverCountryIn(),
)

private val YEAR_OPTIONS = (2026 downTo 2016).map { it.toString() to it.toString() }

private fun ratingOptions(): List<Pair<String, String>> =
    listOf("9", "8", "7", "6").map { it to MobileStrings.exploreDiscoverRatingAbove(it) }

private fun runtimeOptions(): List<Pair<String, String>> =
    listOf("60", "90", "120", "150").map { it to MobileStrings.exploreDiscoverRuntimeWithin(it) }

private fun sortOptions(): List<Pair<String, String>> = listOf(
    "popular" to MobileStrings.exploreDiscoverSortPopular(),
    "rating" to MobileStrings.exploreDiscoverSortRating(),
    "newest" to MobileStrings.exploreDiscoverSortNewest(),
    "most-rated" to MobileStrings.exploreDiscoverSortMostRated(),
)

private fun genreLabel(id: String): String? = genreOptions().firstOrNull { it.first == id }?.second
private fun countryLabel(code: String): String? = countryOptions().firstOrNull { it.first == code }?.second

private class Dim(
    val key: String,
    val title: String,
    val icon: ImageVector,
    val options: List<Pair<String, String>>,
    val multi: Boolean = false,
)

private fun dims(): List<Dim> = listOf(
    Dim("genres", MobileStrings.exploreDiscoverDimGenres(), Icons.Rounded.Layers, genreOptions(), multi = true),
    Dim("country", MobileStrings.exploreDiscoverDimCountry(), Icons.Rounded.Language, countryOptions()),
    Dim("year", MobileStrings.exploreDiscoverDimYear(), Icons.Rounded.Timeline, YEAR_OPTIONS),
    Dim("rating", MobileStrings.exploreDiscoverDimRating(), Icons.Rounded.Star, ratingOptions()),
    Dim("runtime", MobileStrings.exploreDiscoverDimRuntime(), Icons.Rounded.Timer, runtimeOptions()),
    Dim("sort", MobileStrings.exploreDiscoverDimSort(), Icons.Rounded.Timeline, sortOptions()),
)

/**
 * 数据源菜单 —— 实测：192 宽、圆角 14、内边距 4、底色 rgba(21,23,29,.96)；
 * 分组标签 13/400 36%（内边距 6/12/4）；行 184×38、圆角 14、14px 62% 白；
 * 「类型」那组行首有 16px 图标，选中项行尾一枚 **#7fb0ff 的对勾**（不是白色）。
 */
@Composable
fun SourceMenu(
    mediaType: String,
    source: String,
    onPickMediaType: (String) -> Unit,
    onPickSource: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    MenuPanel(width = 192.dp, modifier = modifier) {
        MenuGroupLabel(MobileStrings.exploreDiscoverMenuType())
        MenuRow(MobileStrings.exploreDiscoverTitleMovie(), icon = Icons.Rounded.Movie, selected = mediaType != "tv") { onPickMediaType("movie") }
        MenuRow(MobileStrings.exploreDiscoverTitleTv(), icon = Icons.Rounded.Tv, selected = mediaType == "tv") { onPickMediaType("tv") }
        MenuGroupLabel(MobileStrings.exploreDiscoverMenuSource())
        MenuRow("TMDB", selected = source.equals("tmdb", ignoreCase = true)) { onPickSource("tmdb") }
        MenuRow(MobileStrings.exploreDiscoverSourceDouban(), selected = source.equals("douban", ignoreCase = true)) { onPickSource("douban") }
    }
}

/**
 * 「全部」筛选菜单 —— 实测：272 宽；六行（类型 / 国家·地区 / 上映年份 / 最低评分 / 最长片长 / 排序），
 * 每行 264×38、行首 16 图标、行尾当前值 + 箭头；点进去**原地换成该维度的选项列表**
 * （顶部是「‹ 维度名」的高亮返回行），整个面板封顶 416；类型多选，其余单选且每项带「不限」复位。
 *
 * 有条件时末尾多一行「清空条件」（同 iOS `DiscoverFilterMenu`），选择即生效（没有「查看结果」这一步）。
 */
@Composable
fun DiscoveryFilterMenu(
    filter: DiscoveryFilter,
    onApply: (DiscoveryFilter) -> Unit,
    modifier: Modifier = Modifier,
) {
    var openDimKey by remember { mutableStateOf<String?>(null) }
    val allDims = dims()
    val dim = openDimKey?.let { key -> allDims.firstOrNull { it.key == key } }
    // 出现动画由**调用点**包（DiscoverScreen 的 MenuAppear，带对齐）：菜单本身不管动画，
    // 两层包裹会把起始缩放叠成 0.82²=0.67，而且 align 得挂在同一层才不掉
    MenuPanel(width = 272.dp, maxHeight = 416.dp, modifier = modifier) {
        if (dim == null) {
            allDims.forEach { d ->
                MenuRow(d.title, value = dimValue(d, filter), icon = d.icon, chevron = true) { openDimKey = d.key }
            }
            if (filter.activeCount > 0) {
                Spacer(Modifier.height(4.dp))
                Box(Modifier.fillMaxWidth().height(1.dp).background(Color.White.copy(alpha = 0.07f)))
                MenuRow(MobileStrings.exploreDiscoverClearFilters(), icon = Icons.Rounded.Close, danger = true) { onApply(DiscoveryFilter()) }
            }
        } else {
            // 结果页头部的条件胶囊点开也走这一份（见 DiscoverFilterChips 的调用）
            DiscoveryFilterOptionsPanel(
                dimKey = dim.key,
                filter = filter,
                onApply = onApply,
                onBack = { openDimKey = null },
            )
        }
    }
}

/** 某一维度当前的显示值（菜单行与条件胶囊共用同一套文案） */
private fun dimValue(dim: Dim, filter: DiscoveryFilter): String = when (dim.key) {
    "genres" -> when {
        filter.genreIds.isEmpty() -> MobileStrings.exploreDiscoverUnlimited()
        filter.genreIds.size == 1 -> genreLabel(filter.genreIds.first()) ?: MobileStrings.exploreDiscoverOneGenreFallback()
        else -> "${genreLabel(filter.genreIds.first()).orEmpty()} +${filter.genreIds.size - 1}"
    }
    "country" -> filter.originCountry?.let { countryLabel(it) ?: it } ?: MobileStrings.exploreDiscoverUnlimited()
    "year" -> filter.year ?: MobileStrings.exploreDiscoverUnlimited()
    "rating" -> filter.ratingGte?.let { MobileStrings.exploreDiscoverRatingAbove(it) } ?: MobileStrings.exploreDiscoverUnlimited()
    "runtime" -> filter.runtimeLte?.let { MobileStrings.exploreDiscoverRuntimeWithin(it) } ?: MobileStrings.exploreDiscoverUnlimited()
    else -> filter.sort?.takeIf { it != DEFAULT_SORT }
        ?.let { s -> sortOptions().firstOrNull { it.first == s }?.second ?: s } ?: MobileStrings.exploreDiscoverSortPopular()
}

/** 维度名（筛选结果页的条件胶囊上用它 + 当前值） */
internal fun discoveryDimTitle(key: String): String =
    dims().firstOrNull { it.key == key }?.title ?: key

/** 六个维度固定顺序的 key（结果页的条件胶囊按这个顺序排，不按启用与否重排） */
internal val discoveryDimKeys: List<String> = listOf("genres", "country", "year", "rating", "runtime", "sort")

/** 一个维度的当前值摘要（未启用返回 null；排序停在「热门优先」也算未启用，与角标口径一致） */
internal fun discoveryDimSummary(key: String, filter: DiscoveryFilter): String? {
    val dim = dims().firstOrNull { it.key == key } ?: return null
    if (!dimEnabled(dim, filter)) return null
    return dimValue(dim, filter)
}

private const val DEFAULT_SORT = "popular"

private fun dimEnabled(dim: Dim, filter: DiscoveryFilter): Boolean = when (dim.key) {
    "genres" -> filter.genreIds.isNotEmpty()
    "country" -> filter.originCountry != null
    "year" -> filter.year != null
    "rating" -> filter.ratingGte != null
    "runtime" -> filter.runtimeLte != null
    // 默认档「热门优先」不算启用（与 activeCount 同口径）
    else -> filter.sort != null && filter.sort != DEFAULT_SORT
}

/**
 * 单维度的选项面板（二级菜单的内容）：顶部「‹ 维度名」高亮返回行，下面是非多选维度的「不限」
 * 与各选项（当前项带对勾）。**从主菜单与结果页条件胶囊两处复用**——两处的取值、文案、
 * 选中态永远一致。
 */
@Composable
fun DiscoveryFilterOptionsPanel(
    dimKey: String,
    filter: DiscoveryFilter,
    onApply: (DiscoveryFilter) -> Unit,
    onBack: (() -> Unit)? = null,
) {
    val dim = dims().firstOrNull { it.key == dimKey } ?: return
    Column(Modifier.fillMaxWidth()) {
        if (onBack != null) {
            MenuRow(dim.title, icon = Icons.AutoMirrored.Rounded.ArrowBack, highlight = true, onClick = onBack)
        }
        Column(Modifier.heightIn(max = 370.dp).verticalScroll(rememberScrollState())) {
            // 排序没有「不限」语义（默认档就是「热门优先」）；类型是多选，也不给「不限」
            if (dim.key != "sort" && !dim.multi) {
                OptionRow(MobileStrings.exploreDiscoverUnlimited(), selected = !dimEnabled(dim, filter)) { onApply(clear(dim.key, filter)) }
            }
            dim.options.forEach { (value, label) ->
                val on = when (dim.key) {
                    "genres" -> filter.genreIds.contains(value)
                    "country" -> filter.originCountry == value
                    "year" -> filter.year == value
                    "rating" -> filter.ratingGte == value
                    "runtime" -> filter.runtimeLte == value
                    else -> filter.sort == value
                }
                OptionRow(label, selected = on) { onApply(toggle(dim.key, value, filter)) }
            }
        }
    }
}

private fun clear(key: String, f: DiscoveryFilter): DiscoveryFilter = when (key) {
    "genres" -> f.copy(genreIds = emptyList())
    "country" -> f.copy(originCountry = null)
    "year" -> f.copy(year = null)
    "rating" -> f.copy(ratingGte = null)
    "runtime" -> f.copy(runtimeLte = null)
    else -> f.copy(sort = null)
}

private fun toggle(key: String, value: String, f: DiscoveryFilter): DiscoveryFilter = when (key) {
    "genres" -> f.copy(genreIds = if (f.genreIds.contains(value)) f.genreIds - value else f.genreIds + value)
    "country" -> f.copy(originCountry = if (f.originCountry == value) null else value)
    "year" -> f.copy(year = if (f.year == value) null else value)
    "rating" -> f.copy(ratingGte = if (f.ratingGte == value) null else value)
    "runtime" -> f.copy(runtimeLte = if (f.runtimeLte == value) null else value)
    else -> f.copy(sort = if (f.sort == value) null else value)
}

@Composable
private fun MenuPanel(
    width: Dp,
    maxHeight: Dp? = null,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    Column(
        modifier
            .width(width)
            .then(if (maxHeight != null) Modifier.heightIn(max = maxHeight) else Modifier)
            .clip(RoundedCornerShape(McMetrics.menuRadius))
            .background(MenuSurface)
            .border(1.dp, Color.White.copy(alpha = 0.08f), RoundedCornerShape(McMetrics.menuRadius))
            .padding(4.dp),
    ) { content() }
}

@Composable
private fun MenuGroupLabel(text: String) {
    Text(
        text,
        style = McType.caption,
        color = TextFaint,
        modifier = Modifier.padding(start = 12.dp, end = 12.dp, top = 6.dp, bottom = 4.dp),
    )
}

@Composable
private fun MenuRow(
    title: String,
    value: String? = null,
    icon: ImageVector? = null,
    selected: Boolean = false,
    highlight: Boolean = false,
    chevron: Boolean = false,
    /** 破坏性动作（「清空条件」）：文字用危险色，同 iOS 的 destructive 角色 */
    danger: Boolean = false,
    onClick: () -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .height(38.dp)
            .clip(RoundedCornerShape(14.dp))
            .then(if (highlight) Modifier.background(Color.White.copy(alpha = 0.075f)) else Modifier)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (icon != null) {
            Icon(
                icon,
                contentDescription = null,
                tint = if (danger) io.movieclaw.android.core.designsystem.Danger else Color.White.copy(alpha = 0.55f),
                modifier = Modifier.size(16.dp),
            )
            Spacer(Modifier.width(12.dp))
        }
        Text(
            title,
            style = McType.sub.copy(fontWeight = if (highlight) FontWeight.SemiBold else null),
            color = when {
                danger -> io.movieclaw.android.core.designsystem.Danger
                highlight -> TextPrimary
                else -> TextMuted
            },
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Spacer(Modifier.weight(1f))
        if (value != null) {
            Text(value, style = McType.sub, color = TextMuted, maxLines = 1)
            if (chevron) {
                Spacer(Modifier.width(6.dp))
                Icon(
                    Icons.AutoMirrored.Rounded.KeyboardArrowRight,
                    contentDescription = null,
                    tint = Color.White.copy(alpha = 0.4f),
                    modifier = Modifier.size(14.dp),
                )
            }
        }
        if (selected) {
            Icon(Icons.Rounded.Check, contentDescription = null, tint = Info, modifier = Modifier.size(14.dp))
        }
    }
}

@Composable
private fun OptionRow(text: String, selected: Boolean, onClick: () -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .height(38.dp)
            .clip(RoundedCornerShape(14.dp))
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(text, style = McType.sub, color = TextMuted, maxLines = 1, modifier = Modifier.weight(1f))
        if (selected) {
            Icon(Icons.Rounded.Check, contentDescription = null, tint = Info, modifier = Modifier.size(14.dp))
        }
    }
}
