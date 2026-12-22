package io.movieclaw.android.feature.activity

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.blur
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.movieclaw.android.core.designsystem.Danger
import io.movieclaw.android.core.designsystem.Info
import io.movieclaw.android.core.designsystem.Ok
import io.movieclaw.android.core.designsystem.RemoteImage
import io.movieclaw.android.core.designsystem.TextFaint
import io.movieclaw.android.core.designsystem.TextMuted
import io.movieclaw.android.core.model.PlaybackStatsDayRow
import io.movieclaw.android.core.model.PlaybackStatsTitleRow
import io.movieclaw.android.core.model.PlaybackStatsTotals
import io.movieclaw.android.core.model.PlaybackWatchStatsView
import kotlin.math.abs
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import io.movieclaw.android.core.designsystem.mcCards
import io.movieclaw.android.i18n.MobileStrings

/**
 * 观看统计面板 —— 照网页 `components/watch-stats-panel.tsx` 逐块搬：
 * 四张指标卡（可点，选中项决定主图的量）→ TOP 3 最受欢迎 → 走势图（本期柱子 +
 * 上期虚线，宽度摆不下时按周折桶）→ 四块分解（成员 / 客户端 / 看得最多 / 播放方式）
 * → 星期 × 小时热力图。
 *
 * 服务端给的是「当前周期 + 上一周期」成对数据：没有参照系的数字只是数据，不是洞察，
 * 所以每张卡都带「较上一周期」的变化。
 */
@Composable
fun WatchStatsPanel(
    stats: PlaybackWatchStatsView,
    origin: String?,
    memberId: Int?,
    onDrillMember: (Int?) -> Unit,
    /** 范围外的作品「显示全部」出口；null = 不渲染那个按钮（当前只看得到自己范围时没有意义）*/
    onShowAll: (() -> Unit)? = null,
    onWidenDays: () -> Unit,
) {
    var metricKey by remember { mutableStateOf(MetricKey.WATCHED_MS) }

    // 两个周期都没有日志：整块用一个空状态承接，不摆一排 0
    if (stats.current.plays == 0 && !stats.previousAvailable) {
        EmptyNote(
            title = if (memberId != null) MobileStrings.exploreStatsNoMemberPlaysDays(stats.days) else MobileStrings.exploreStatsNoPlaysDays(stats.days),
            note = MobileStrings.exploreStatsEmptyHint(),
        )
        return
    }

    val totalWatched = stats.current.watchedMs
    val tierTotal = stats.byTier.sumOf { it.plays.toLong() }

    Column(Modifier.fillMaxWidth()) {
        // ── 指标卡（2×2；手机上不是四列并排）──
        Column(Modifier.padding(horizontal = mcCards.pagePadding), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                MetricCard(MetricKey.WATCHED_MS, stats, metricKey, Modifier.weight(1f)) { metricKey = MetricKey.WATCHED_MS }
                MetricCard(MetricKey.PLAYS, stats, metricKey, Modifier.weight(1f)) { metricKey = MetricKey.PLAYS }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                MetricCard(MetricKey.COMPLETION, stats, metricKey, Modifier.weight(1f)) { metricKey = MetricKey.COMPLETION }
                MetricCard(MetricKey.ACTIVE_MEMBERS, stats, metricKey, Modifier.weight(1f)) { metricKey = MetricKey.ACTIVE_MEMBERS }
            }
        }

        if (stats.current.plays == 0) {
            // 本期一场都没有、上期有：指标卡与主图仍有对照价值，其余分解没有内容
            Spacer(Modifier.height(14.dp))
            TrendChart(stats, metricKey)
            Spacer(Modifier.height(14.dp))
            EmptyNote(
                title = MobileStrings.exploreStatsNoCurrentPlays(),
                note = MobileStrings.exploreStatsOnlyPreviousPlays(stats.previous.plays),
            )
            return@Column
        }

        // ── TOP 3 紧跟指标卡：先给结论（谁在被看），走势与分解在后 ──
        Spacer(Modifier.height(14.dp))
        FavoritePodium(
            favorites = stats.favorites,
            previous = stats.previousFavorites,
            memberId = memberId,
            hiddenCount = stats.hiddenTitleCount,
            origin = origin,
            onShowAll = onShowAll,
        )

        Spacer(Modifier.height(14.dp))
        TrendChart(stats, metricKey)

        // ── 四块分解 ──
        Spacer(Modifier.height(14.dp))
        Column(Modifier.padding(horizontal = mcCards.pagePadding), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            BreakdownPanel(
                title = MobileStrings.exploreStatsByMember(),
                note = if (memberId != null) MobileStrings.exploreStatsMemberSelected() else MobileStrings.exploreStatsMemberDrill(),
                total = totalWatched,
                kind = BreakdownKind.MEMBERS,
                rows = stats.byMember.map { row ->
                    BreakdownRow(
                        key = "m-${row.memberId}",
                        label = row.memberName,
                        value = row.watchedMs,
                        valueLabel = formatWatched(row.watchedMs),
                        secondary = MobileStrings.exploreStatsPlaysCompleted(row.plays, row.completed),
                        selected = memberId == row.memberId,
                        onSelect = { onDrillMember(if (memberId == row.memberId) null else row.memberId) },
                    )
                },
            )
            BreakdownPanel(
                title = MobileStrings.exploreStatsByClient(),
                total = totalWatched,
                kind = BreakdownKind.CLIENTS,
                rows = stats.byClient.map { row ->
                    BreakdownRow(
                        key = "c-${row.client}",
                        label = row.client,
                        value = row.watchedMs,
                        valueLabel = formatWatched(row.watchedMs),
                        secondary = MobileStrings.exploreStatsPlayCount(row.plays),
                    )
                },
            )
            BreakdownPanel(
                title = MobileStrings.exploreStatsMostWatched(),
                total = totalWatched,
                kind = BreakdownKind.TITLES,
                foldExpand = true,
                rows = stats.topTitles.mapIndexed { index, row ->
                    BreakdownRow(
                        key = "t-$index-${row.media.mediaItemId}",
                        label = statsTitle(row.media),
                        value = row.watchedMs,
                        valueLabel = formatWatched(row.watchedMs),
                        secondary = MobileStrings.exploreStatsPlayCount(row.plays),
                        poster = row.media.posterUrl,
                        origin = origin,
                    )
                },
                emptyText = if (stats.hiddenTitleCount > 0) null else MobileStrings.exploreStatsDeletedItems(),
                footer = if (stats.hiddenTitleCount > 0) "hidden:${stats.hiddenTitleCount}" else null,
                onShowAll = onShowAll,
            )
            BreakdownPanel(
                title = MobileStrings.exploreStatsByDelivery(),
                note = MobileStrings.exploreStatsDeliveryHint(),
                total = tierTotal,
                kind = BreakdownKind.METHODS,
                rows = stats.byTier.map { row ->
                    BreakdownRow(
                        key = "tier-${row.tier}",
                        label = row.label,
                        value = row.plays.toLong(),
                        valueLabel = MobileStrings.exploreStatsPlayCount(row.plays),
                    )
                },
                emptyText = MobileStrings.exploreStatsNoDelivery(),
            )
        }

        // ── 星期 × 小时热力图 ──
        Spacer(Modifier.height(14.dp))
        HourHeatmap(stats.byHour)
    }
}

/* ------------------------------------------------------------ 指标卡 */

private enum class MetricKey(val deltaInPoints: Boolean = false) {
    WATCHED_MS,
    PLAYS,
    COMPLETION(deltaInPoints = true),
    ACTIVE_MEMBERS;

    val label: String
        get() = when (this) {
            WATCHED_MS -> MobileStrings.exploreStatsMetricWatched()
            PLAYS -> MobileStrings.exploreStatsMetricPlays()
            COMPLETION -> MobileStrings.exploreStatsMetricCompletion()
            ACTIVE_MEMBERS -> MobileStrings.exploreStatsMetricMembers()
        }

    fun ofTotals(t: PlaybackStatsTotals): Float = when (this) {
        WATCHED_MS -> t.watchedMs.toFloat()
        PLAYS -> t.plays.toFloat()
        COMPLETION -> if (t.plays > 0) t.completed.toFloat() / t.plays else 0f
        ACTIVE_MEMBERS -> t.activeMembers.toFloat()
    }

    fun ofDays(rows: List<PlaybackStatsDayRow>): Float = when (this) {
        WATCHED_MS -> rows.sumOf { it.watchedMs }.toFloat()
        PLAYS -> rows.sumOf { it.plays }.toFloat()
        COMPLETION -> {
            val plays = rows.sumOf { it.plays }
            if (plays > 0) rows.sumOf { it.completed }.toFloat() / plays else 0f
        }
        // 按天是当天去重人数；折成一周没法从日数据里去重，退而取日均
        ACTIVE_MEMBERS -> if (rows.isEmpty()) 0f else rows.sumOf { it.members }.toFloat() / rows.size
    }

    fun format(value: Float): String = when (this) {
        WATCHED_MS -> formatWatched(value.toLong())
        PLAYS -> MobileStrings.exploreStatsPlayCount(value.roundToInt())
        COMPLETION -> "${(value * 100).roundToInt()}%"
        ACTIVE_MEMBERS -> MobileStrings.exploreStatsMemberCountValue(round1(value).toString())
    }

    /** 指标卡上的大字与单位（「45.5 小时」占地太大，满一小时就改小数） */
    fun parts(value: Float): Pair<String, String> = when (this) {
        WATCHED_MS ->
            if (value >= 3_600_000) hours(value.toLong()) to MobileStrings.exploreActivityHoursUnit()
            else max(if (value > 0) 1 else 0, (value / 60_000).roundToInt()).toString() to MobileStrings.exploreActivityMinutesUnit()
        PLAYS -> value.roundToInt().toString() to MobileStrings.exploreStatsPlaysUnit()
        COMPLETION -> (value * 100).roundToInt().toString() to "%"
        ACTIVE_MEMBERS -> round1(value).toString() to MobileStrings.exploreStatsMembersUnit()
    }

    fun axis(value: Float): String = when (this) {
        WATCHED_MS -> "${hours(value.toLong(), forceOneDecimal = value < 36_000_000)}h"
        PLAYS -> value.roundToInt().toString()
        COMPLETION -> "${(value * 100).roundToInt()}%"
        ACTIVE_MEMBERS -> value.roundToInt().toString()
    }
}

private fun round1(value: Float): Float = (value * 10).roundToInt() / 10f

/** 「2 小时 6 分钟」；不足一分钟按一分钟，零显示「—」 */
internal fun formatWatched(ms: Long): String {
    if (ms <= 0) return "—"
    val minutes = max(1, (ms / 60_000).toInt())
    val h = minutes / 60
    val m = minutes % 60
    return when {
        h == 0 -> MobileStrings.exploreStatsWatchedMinutes(m)
        m == 0 -> MobileStrings.exploreStatsWatchedHours(h)
        else -> MobileStrings.exploreStatsWatchedHoursMinutes(h, m)
    }
}

/** 网页 `hours()`：够大就不带小数 */
private fun hours(ms: Long, forceOneDecimal: Boolean = false): String {
    val value = ms / 3_600_000.0
    return if (!forceOneDecimal && ms >= 360_000_000L) "%.0f".format(value) else "%.1f".format(value)
}

@Composable
private fun MetricCard(
    key: MetricKey,
    stats: PlaybackWatchStatsView,
    selectedKey: MetricKey,
    modifier: Modifier = Modifier,
    onSelect: () -> Unit,
) {
    val current = key.ofTotals(stats.current)
    val previous = key.ofTotals(stats.previous)
    val (value, unit) = key.parts(current)
    val selected = key == selectedKey
    Column(
        modifier
            .clip(RoundedCornerShape(16.dp))
            .background(if (selected) Info.copy(alpha = 0.07f) else Color.White.copy(alpha = 0.03f))
            .border(
                1.dp,
                if (selected) Info.copy(alpha = 0.6f) else Color.White.copy(alpha = 0.08f),
                RoundedCornerShape(16.dp),
            )
            .clickable(onClick = onSelect)
            .padding(horizontal = 14.dp, vertical = 12.dp),
    ) {
        Text(key.label, fontSize = 11.5.sp, color = Color.White.copy(alpha = 0.55f), maxLines = 1)
        Spacer(Modifier.height(8.dp))
        Row(verticalAlignment = Alignment.Bottom) {
            Text(value, fontSize = 26.sp, fontWeight = FontWeight.Bold, color = Color.White, maxLines = 1)
            Spacer(Modifier.width(4.dp))
            Text(unit, fontSize = 12.sp, color = Color.White.copy(alpha = 0.45f))
        }
        Spacer(Modifier.height(10.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            DeltaChip(
                current = current,
                previous = previous,
                available = stats.previousAvailable,
                inPoints = key.deltaInPoints,
            )
            Spacer(Modifier.width(8.dp))
            Text(
                if (stats.previousAvailable) MobileStrings.exploreStatsPreviousValue(key.format(previous)) else MobileStrings.exploreStatsNoPrevious(),
                fontSize = 10.5.sp,
                color = Color.White.copy(alpha = 0.35f),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

/** 较上一周期的变化：涨绿、跌红、持平灰；没有上期就不出 */
@Composable
private fun DeltaChip(current: Float, previous: Float, available: Boolean, inPoints: Boolean) {
    if (!available) return
    var text: String
    var direction: Int
    if (inPoints) {
        val points = ((current - previous) * 100).roundToInt()
        direction = points.compareTo(0)
        text = MobileStrings.exploreStatsPoints(abs(points))
    } else if (previous <= 0f) {
        if (current <= 0f) return
        direction = 1
        text = MobileStrings.exploreStatsDeltaNew()
    } else {
        val ratio = (current - previous) / previous
        direction = when {
            ratio > 0 -> 1
            ratio < 0 -> -1
            else -> 0
        }
        text = if (direction == 0) MobileStrings.exploreStatsDeltaFlat() else "${(abs(ratio) * 100).roundToInt()}%"
    }
    val tone = when {
        direction > 0 -> Ok
        direction < 0 -> Danger
        else -> Color.White.copy(alpha = 0.55f)
    }
    val arrow = if (direction > 0) "▲" else if (direction < 0) "▼" else ""
    Row(
        Modifier
            .clip(RoundedCornerShape(6.dp))
            .background(tone.copy(alpha = 0.15f))
            .padding(horizontal = 6.dp, vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (arrow.isNotEmpty()) Text(arrow, fontSize = 8.sp, fontWeight = FontWeight.Bold, color = tone)
        if (arrow.isNotEmpty()) Spacer(Modifier.width(2.dp))
        Text(text, fontSize = 10.5.sp, fontWeight = FontWeight.SemiBold, color = tone, maxLines = 1)
    }
}

/* ------------------------------------------------------------ 走势图 */

private const val CHART_HEIGHT_DP = 200f
private const val PAD_LEFT = 46f
private const val PAD_RIGHT = 12f
private const val PAD_TOP = 14f
private const val PAD_BOTTOM = 26f

/** 一根柱子（含间隙）至少占这么宽，摆不下就按周折桶 */
private const val MIN_SLOT = 6f

@Composable
private fun TrendChart(stats: PlaybackWatchStatsView, metric: MetricKey) {
    val measurer = rememberTextMeasurer()
    val labelStyle = TextStyle(fontSize = 9.sp, color = Color.White.copy(alpha = 0.4f))
    val density = androidx.compose.ui.platform.LocalDensity.current.density
    BoxWithConstraints(Modifier.padding(horizontal = mcCards.pagePadding)) {
        // constraints 给的是像素，而下面的几何量全按 dp 算，先换算回来——混着用会让
        // 每根柱子按密度的倍数往外跑（第一版就栽在这：整张图只剩坐标轴）
        val width = constraints.maxWidth / density
        val innerWidth = max(0f, width - PAD_LEFT - PAD_RIGHT)
        val weekly = stats.byDay.isNotEmpty() && innerWidth / stats.byDay.size < MIN_SLOT
        val buckets = bucketize(stats.byDay, if (weekly) 7 else 1)
        val prevBuckets = bucketize(stats.previousByDay, if (weekly) 7 else 1)
        val current = buckets.map { metric.ofDays(it) }
        val previous = prevBuckets.map { metric.ofDays(it) }
        val showPrevious = stats.previousAvailable && previous.size == current.size
        val count = current.size
        val yMax = niceMax(max(current.maxOrNull() ?: 0f, if (showPrevious) previous.maxOrNull() ?: 0f else 0f))
        val innerHeight = CHART_HEIGHT_DP - PAD_TOP - PAD_BOTTOM
        val slot = if (count > 0) innerWidth / count else 0f
        val gap = min(6f, max(1f, slot * 0.3f))
        val barWidth = max(1f, slot - gap)
        val baseline = PAD_TOP + innerHeight
        val tickTarget = max(2, min(6, (innerWidth / 70).toInt()))
        val tickEvery = max(1, (count.toFloat() / tickTarget).roundToInt())

        Column {
            Row(verticalAlignment = Alignment.Bottom) {
                Text(metric.label, fontSize = 11.5.sp, fontWeight = FontWeight.SemiBold, color = Color.White.copy(alpha = 0.55f))
                Spacer(Modifier.width(6.dp))
                Text(if (weekly) MobileStrings.exploreStatsBucketWeekly() else MobileStrings.exploreStatsBucketDaily(), fontSize = 10.5.sp, color = Color.White.copy(alpha = 0.35f))
            }
            Spacer(Modifier.height(4.dp))
            Canvas(
                Modifier
                    .fillMaxWidth()
                    .height(CHART_HEIGHT_DP.dp),
            ) {
                val pixelsPerDp = size.height / CHART_HEIGHT_DP
                fun x(i: Int) = PAD_LEFT * pixelsPerDp + slot * pixelsPerDp * i + slot * pixelsPerDp / 2
                fun y(v: Float) = (PAD_TOP + innerHeight - (if (yMax > 0) v / yMax * innerHeight else 0f)) * pixelsPerDp

                // 网格与 y 轴刻度
                for (i in 0..4) {
                    val v = yMax / 4 * i
                    val yy = y(v)
                    drawLine(
                        color = if (i == 0) Color.White.copy(alpha = 0.16f) else Color.White.copy(alpha = 0.07f),
                        start = Offset(PAD_LEFT * pixelsPerDp, yy),
                        end = Offset(size.width - PAD_RIGHT * pixelsPerDp, yy),
                        strokeWidth = 1f,
                    )
                    val text = measurer.measure(metric.axis(v), labelStyle)
                    drawText(
                        textLayoutResult = text,
                        topLeft = Offset(
                            PAD_LEFT * pixelsPerDp - 8f - text.size.width,
                            yy - text.size.height / 2f,
                        ),
                    )
                }

                // 本期柱子（顶部圆角、底边贴基线）
                current.forEachIndexed { i, v ->
                    if (v <= 0f) return@forEachIndexed
                    val left = x(i) - barWidth * pixelsPerDp / 2
                    val top = y(v)
                    drawRoundRect(
                        color = Info.copy(alpha = 0.95f),
                        topLeft = Offset(left, top),
                        size = Size(barWidth * pixelsPerDp, baseline * pixelsPerDp - top),
                        cornerRadius = CornerRadius(3f * pixelsPerDp, 3f * pixelsPerDp),
                    )
                }

                // 上一周期：同一坐标系里的虚线
                if (showPrevious && previous.isNotEmpty()) {
                    val path = Path()
                    previous.forEachIndexed { i, v ->
                        if (i == 0) path.moveTo(x(i), y(v)) else path.lineTo(x(i), y(v))
                    }
                    drawPath(
                        path = path,
                        color = Color.White.copy(alpha = 0.32f),
                        style = Stroke(width = 1.5f * pixelsPerDp, pathEffect = PathEffect.dashPathEffect(floatArrayOf(4f, 4f))),
                    )
                }

                // x 轴日期刻度
                buckets.forEachIndexed { i, bucket ->
                    if (i % tickEvery != 0 && i != count - 1) return@forEachIndexed
                    val label = bucket.firstOrNull()?.let { dayLabel(it.date) } ?: ""
                    if (label.isEmpty()) return@forEachIndexed
                    val text = measurer.measure(label, labelStyle)
                    val left = when {
                        i == 0 -> PAD_LEFT * pixelsPerDp
                        i == count - 1 -> size.width - PAD_RIGHT * pixelsPerDp - text.size.width
                        else -> x(i) - text.size.width / 2f
                    }
                    drawText(
                        textLayoutResult = text,
                        topLeft = Offset(left, (CHART_HEIGHT_DP - 16f) * pixelsPerDp),
                    )
                }
            }
        }
    }
}

/** 从末尾往前每 size 天一桶，最新的桶一定是满的，首桶可能不满 */
private fun bucketize(rows: List<PlaybackStatsDayRow>, size: Int): List<List<PlaybackStatsDayRow>> {
    if (size <= 1) return rows.map { listOf(it) }
    val out = mutableListOf<List<PlaybackStatsDayRow>>()
    var end = rows.size
    while (end > 0) {
        out.add(0, rows.subList(max(0, end - size), end))
        end -= size
    }
    return out
}

/** 2026-09-26 → 9月26日 */
internal fun dayLabel(date: String): String {
    val parts = date.split("-")
    if (parts.size < 3) return date
    val month = parts[1].toIntOrNull() ?: return date
    val day = parts[2].toIntOrNull() ?: return date
    return MobileStrings.exploreStatsMonthDay(month, day)
}

/** 坐标轴的整齐上限：1 / 2 / 5 × 10^n 里第一个不小于最大值的 */
private fun niceMax(max: Float): Float {
    if (max <= 0f) return 1f
    val exponent = kotlin.math.floor(log10(max.toDouble())).toInt()
    val base = 10.0.pow(exponent).toFloat()
    for (step in listOf(1, 2, 5, 10)) {
        if (max <= step * base) return step * base
    }
    return 10 * base
}

/* ------------------------------------------------------------ 分解面板 */

private data class BreakdownRow(
    val key: String,
    val label: String,
    /** 观看时长（毫秒）或场次，按面板而定 */
    val value: Long,
    val valueLabel: String,
    val secondary: String? = null,
    val poster: String? = null,
    val origin: String? = null,
    val muted: Boolean = false,
    val selected: Boolean = false,
    val onSelect: (() -> Unit)? = null,
)

private enum class BreakdownKind {
    MEMBERS,
    CLIENTS,
    TITLES,
    METHODS;

    fun otherLabel(count: Int): String = when (this) {
        MEMBERS -> MobileStrings.exploreStatsOtherMembers(count)
        CLIENTS -> MobileStrings.exploreStatsOtherClients(count)
        TITLES -> MobileStrings.exploreStatsOtherTitles(count)
        METHODS -> MobileStrings.exploreStatsOtherMethods(count)
    }

    fun expandLabel(count: Int): String = when (this) {
        MEMBERS -> MobileStrings.exploreStatsExpandMembers(count)
        CLIENTS -> MobileStrings.exploreStatsExpandClients(count)
        TITLES -> MobileStrings.exploreStatsExpandTitles(count)
        METHODS -> MobileStrings.exploreStatsExpandMethods(count)
    }
}

/**
 * 分解面板：同一个模板（名称 · 值 · 占比条）。行数封顶——成员三五个、客户端两三个、
 * 作品榜十个、播放方式最多五档，不封顶四块面板高矮参差。默认五行，多出来的：
 * `foldExpand` 留一个「展开全部」，否则合成一行「其他 N 个」（占比仍合计 100%）。
 */
@Composable
private fun BreakdownPanel(
    title: String,
    total: Long,
    kind: BreakdownKind,
    rows: List<BreakdownRow>,
    note: String? = null,
    foldExpand: Boolean = false,
    emptyText: String? = MobileStrings.exploreStatsNoData(),
    /** 「其他 N 部」之外还要说一句去向时用（如范围外折叠了几部作品） */
    footer: String? = null,
    onShowAll: (() -> Unit)? = null,
    limit: Int = 5,
) {
    var expanded by remember { mutableStateOf(false) }
    val visible = when {
        rows.size <= limit -> rows
        foldExpand && !expanded -> rows.take(limit)
        foldExpand -> rows
        else -> rows.take(limit) + BreakdownRow(
            key = "__other",
            label = kind.otherLabel(rows.size - limit),
            value = rows.drop(limit).sumOf { it.value },
            valueLabel = formatWatched(rows.drop(limit).sumOf { it.value }),
            muted = true,
        )
    }
    Column(Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.Bottom) {
            Text(title, fontSize = 11.5.sp, fontWeight = FontWeight.SemiBold, color = Color.White.copy(alpha = 0.55f))
            note?.let {
                Spacer(Modifier.width(8.dp))
                Text(it, fontSize = 10.5.sp, color = Color.White.copy(alpha = 0.3f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        Spacer(Modifier.height(6.dp))
        Column(
            Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(16.dp))
                .border(1.dp, Color.White.copy(alpha = 0.08f), RoundedCornerShape(16.dp))
                .background(Color.White.copy(alpha = 0.02f)),
        ) {
            if (rows.isEmpty() && emptyText != null) {
                Text(emptyText, fontSize = 11.5.sp, color = Color.White.copy(alpha = 0.4f), modifier = Modifier.padding(14.dp))
            }
            visible.forEach { row ->
                BreakdownRowView(row, total)
            }
            if (foldExpand && rows.size > limit) {
                Text(
                    if (expanded) MobileStrings.exploreCommonCollapse() else kind.expandLabel(rows.size),
                    fontSize = 11.5.sp,
                    fontWeight = FontWeight.Medium,
                    color = Info,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { expanded = !expanded }
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                )
            }
            footer?.let { text ->
                if (text.startsWith("hidden:")) {
                    val count = text.removePrefix("hidden:").toIntOrNull() ?: 0
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(MobileStrings.exploreStatsHiddenOutsideScope(count), fontSize = 11.5.sp, color = Color.White.copy(alpha = 0.4f))
                        Spacer(Modifier.weight(1f))
                        onShowAll?.let {
                            Text(MobileStrings.exploreStatsShowAll(), fontSize = 11.5.sp, fontWeight = FontWeight.SemiBold, color = Info, modifier = Modifier.clickable(onClick = it))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun BreakdownRowView(row: BreakdownRow, total: Long) {
    val share = if (total > 0) ((row.value.toDouble() / total) * 100).roundToInt() else 0
    Row(
        Modifier
            .fillMaxWidth()
            .then(if (row.onSelect != null) Modifier.clickable(onClick = row.onSelect) else Modifier)
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        row.poster?.let { poster ->
            Box(Modifier.width(24.dp).height(36.dp).clip(RoundedCornerShape(6.dp))) {
                RemoteImage(poster, row.origin, contentDescription = row.label, modifier = Modifier.fillMaxWidth())
            }
            Spacer(Modifier.width(10.dp))
        }
        Column(Modifier.weight(1f)) {
            // 名称吃掉剩余宽度、值靠右（网页里名称组是 flex-1、值是 shrink-0）：
            // 名称与附注先抢，抢不完再截断，右边的值不会被挤走
            Row(verticalAlignment = Alignment.Bottom) {
                Row(Modifier.weight(1f), verticalAlignment = Alignment.Bottom) {
                    Text(
                        row.label,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Medium,
                        color = if (row.muted) Color.White.copy(alpha = 0.5f) else Color.White.copy(alpha = 0.85f),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    row.secondary?.let {
                        Spacer(Modifier.width(8.dp))
                        Text(it, fontSize = 10.5.sp, color = Color.White.copy(alpha = 0.35f), maxLines = 1)
                    }
                }
                Spacer(Modifier.width(10.dp))
                Text(row.valueLabel, fontSize = 11.5.sp, color = Color.White.copy(alpha = 0.7f), maxLines = 1)
                Spacer(Modifier.width(6.dp))
                Text("$share%", fontSize = 11.5.sp, color = Color.White.copy(alpha = 0.35f))
            }
            Spacer(Modifier.height(6.dp))
            // 条的长度就是份额：与右边的百分比、与总量三者自洽
            Box(Modifier.fillMaxWidth().height(3.dp).clip(RoundedCornerShape(2.dp)).background(Color.White.copy(alpha = 0.06f))) {
                Box(
                    Modifier
                        .fillMaxWidth(max(1, share) / 100f)
                        .height(3.dp)
                        .clip(RoundedCornerShape(2.dp))
                        .background(
                            when {
                                row.selected -> Ok
                                row.muted -> Color.White.copy(alpha = 0.22f)
                                else -> Info.copy(alpha = 0.9f)
                            },
                        ),
                )
            }
        }
    }
}

/* ------------------------------------------------------- TOP 3 最受欢迎 */

private const val TOP_BADGE = "TOP 3"

@Composable
private fun FavoritePodium(
    favorites: List<PlaybackStatsTitleRow>,
    previous: List<PlaybackStatsTitleRow>,
    memberId: Int?,
    hiddenCount: Int,
    origin: String?,
    onShowAll: (() -> Unit)? = null,
) {
    if (favorites.isEmpty()) {
        // 有播放却没有上榜作品：要么都在范围外，要么条目已被删除；说清去向，不留空白
        EmptyNote(
            title = if (hiddenCount > 0) MobileStrings.exploreStatsPopularOutside() else MobileStrings.exploreStatsNoRankedTitles(),
            note = if (hiddenCount > 0) MobileStrings.exploreStatsHiddenTitles(hiddenCount) else MobileStrings.exploreStatsDeletedNoRanking(),
        )
        return
    }
    val drilled = memberId != null
    val first = favorites.first()
    Column(
        Modifier
            .padding(horizontal = mcCards.pagePadding)
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .border(1.dp, Color.White.copy(alpha = 0.08f), RoundedCornerShape(16.dp))
            .background(Color.White.copy(alpha = 0.02f)),
    ) {
        // 环境底：第一名海报放大糊在卡背上（网页的 blur-3xl + 深色渐变）
        Box {
            first.media.posterUrl?.let { poster ->
                Box(Modifier.matchParentSize()) {
                    RemoteImage(
                        poster,
                        origin,
                        contentDescription = null,
                        modifier = Modifier.matchParentSize().blur(48.dp),
                    )
                    Box(
                        Modifier
                            .matchParentSize()
                            .background(Color(0xF20B0D13)),
                    )
                }
            }
            Column(Modifier.padding(16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        TOP_BADGE,
                        fontSize = 9.5.sp,
                        fontWeight = FontWeight.Black,
                        color = Color(0xFF0B0D13),
                        modifier = Modifier
                            .clip(RoundedCornerShape(3.dp))
                            .background(Info)
                            .padding(horizontal = 6.dp, vertical = 3.dp),
                    )
                    Spacer(Modifier.width(10.dp))
                    Text(
                        if (drilled) MobileStrings.exploreStatsMostWatchedThis() else MobileStrings.exploreStatsMostPopularThis(),
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = Color.White.copy(alpha = 0.9f),
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        if (drilled) MobileStrings.exploreStatsByWatchTime() else MobileStrings.exploreStatsByAudience(),
                        fontSize = 10.5.sp,
                        color = Color.White.copy(alpha = 0.35f),
                    )
                }
                Spacer(Modifier.height(14.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.Bottom) {
                    TopEntry(first, 0, hero = true, previous = previous, origin = origin, modifier = Modifier.weight(1.5f))
                    favorites.drop(1).forEachIndexed { index, row ->
                        TopEntry(row, index + 1, hero = false, previous = previous, origin = origin, modifier = Modifier.weight(1f))
                    }
                }
            }
        }
    }
}

/** 一个名次：巨大的描边数字压在海报左后方，海报盖住数字的右侧（Netflix 的 TOP 10 式） */
@Composable
private fun TopEntry(
    row: PlaybackStatsTitleRow,
    rank: Int,
    hero: Boolean,
    previous: List<PlaybackStatsTitleRow>,
    origin: String?,
    modifier: Modifier = Modifier,
) {
    val change = rankChange(row, rank, previous)
    Column(modifier) {
        Box {
            Text(
                "${rank + 1}",
                fontSize = if (hero) 68.sp else 46.sp,
                fontWeight = FontWeight.Black,
                color = Color(0xFF0B0D13),
                modifier = Modifier.align(Alignment.BottomStart),
            )
            Box(
                Modifier
                    .padding(start = if (hero) 26.dp else 18.dp)
                    .width(if (hero) 84.dp else 64.dp)
                    .height(if (hero) 120.dp else 92.dp)
                    .clip(RoundedCornerShape(10.dp)),
            ) {
                RemoteImage(row.media.posterUrl, origin, contentDescription = row.media.title)
            }
        }
        Spacer(Modifier.height(8.dp))
        Text(
            row.media.title,
            fontSize = if (hero) 13.5.sp else 12.sp,
            fontWeight = FontWeight.SemiBold,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
        Spacer(Modifier.height(2.dp))
        Text(
            listOfNotNull(
                if (row.media.kind == "tv") MobileStrings.exploreCommonKindTv() else MobileStrings.exploreCommonKindMovie(),
                row.media.year?.toString(),
            ).joinToString(" · "),
            fontSize = 10.5.sp,
            color = TextFaint,
        )
        Spacer(Modifier.height(4.dp))
        Text(
            MobileStrings.exploreStatsAudiencePlays(row.members, row.plays),
            fontSize = 10.5.sp,
            color = TextMuted,
            maxLines = 1,
        )
        change?.let { (text, tone) ->
            Spacer(Modifier.height(6.dp))
            Text(
                text,
                fontSize = 10.sp,
                fontWeight = FontWeight.SemiBold,
                color = tone,
                modifier = Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .background(tone.copy(alpha = 0.15f))
                    .padding(horizontal = 6.dp, vertical = 2.dp),
            )
        }
    }
}

/** 与上一周期前三的对照：同名次「蝉联」，换了名次「上期第 n」，上期不在榜「新上榜」 */
private fun rankChange(row: PlaybackStatsTitleRow, rank: Int, previous: List<PlaybackStatsTitleRow>): Pair<String, Color>? {
    if (previous.isEmpty()) return null
    val was = previous.indexOfFirst { it.media.mediaItemId == row.media.mediaItemId }
    if (was == rank) return MobileStrings.exploreStatsSameRank() to Ok
    if (was == -1) return MobileStrings.exploreStatsNewRank() to Info
    val arrow = if (was > rank) "▲" else "▼"
    return MobileStrings.exploreStatsPreviousRank(arrow, was + 1) to if (was > rank) Ok else Color.White.copy(alpha = 0.55f)
}

/* ------------------------------------------------------------ 时段热力图 */

private fun heatmapWeekday(day: Int): String = when (day) {
    0 -> MobileStrings.exploreWeekdayMon()
    1 -> MobileStrings.exploreWeekdayTue()
    2 -> MobileStrings.exploreWeekdayWed()
    3 -> MobileStrings.exploreWeekdayThu()
    4 -> MobileStrings.exploreWeekdayFri()
    5 -> MobileStrings.exploreWeekdaySat()
    6 -> MobileStrings.exploreWeekdaySun()
    else -> ""
}

/** 星期 × 小时的观看时长，越深越多；没数据也把 7×24 的格子画出来 */
@Composable
private fun HourHeatmap(matrix: List<List<Long>>) {
    val total = matrix.sumOf { row -> row.sumOf { it } }
    val maxValue = max(1L, matrix.maxOfOrNull { row -> row.maxOrNull() ?: 0L } ?: 1L)
    Column(Modifier.padding(horizontal = mcCards.pagePadding)) {
        Row(verticalAlignment = Alignment.Bottom) {
            Text(MobileStrings.exploreStatsHeatmapTitle(), fontSize = 11.5.sp, fontWeight = FontWeight.SemiBold, color = Color.White.copy(alpha = 0.55f))
            Spacer(Modifier.width(8.dp))
            Text(MobileStrings.exploreStatsHeatmapHint(), fontSize = 10.5.sp, color = Color.White.copy(alpha = 0.3f))
        }
        Spacer(Modifier.height(6.dp))
        Column(
            Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(16.dp))
                .border(1.dp, Color.White.copy(alpha = 0.08f), RoundedCornerShape(16.dp))
                .background(Color.White.copy(alpha = 0.02f))
                .padding(14.dp),
        ) {
            if (total == 0L) {
                Text(
                    MobileStrings.exploreStatsHeatmapEmpty(),
                    fontSize = 11.5.sp,
                    color = Color.White.copy(alpha = 0.4f),
                )
                Spacer(Modifier.height(10.dp))
            }
            // 24 格的列头（每 6 小时标一个）
            Row(Modifier.fillMaxWidth().padding(start = 26.dp)) {
                (0 until 24).forEach { hour ->
                    Box(Modifier.weight(1f), contentAlignment = Alignment.Center) {
                        Text(if (hour % 6 == 0) "$hour" else "", fontSize = 8.sp, color = Color.White.copy(alpha = 0.35f))
                    }
                }
            }
            Spacer(Modifier.height(3.dp))
            matrix.forEachIndexed { day, row ->
                Row(Modifier.fillMaxWidth().padding(vertical = 1.dp), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.width(24.dp)) {
                        Text(heatmapWeekday(day), fontSize = 8.sp, color = Color.White.copy(alpha = 0.4f))
                    }
                    (0 until 24).forEach { hour ->
                        val value = row.getOrElse(hour) { 0L }
                        val alpha = if (value > 0) (0.18f + (value.toFloat() / maxValue) * 0.82f).coerceAtMost(1f) else 0f
                        Box(
                            Modifier
                                .weight(1f)
                                .padding(horizontal = 1.dp)
                                .height(16.dp)
                                .clip(RoundedCornerShape(3.dp))
                                .background(if (value > 0) Info.copy(alpha = alpha) else Color.White.copy(alpha = 0.04f)),
                        )
                    }
                }
            }
        }
    }
}

/* ------------------------------------------------------------------ 公共 */

/** 作品名（剧集带 S01E02，与播放流水里的写法一致；网页 `TitleText` 同款） */
internal fun statsTitle(media: io.movieclaw.android.core.model.MediaActivityTarget): String {
    if (media.title.isBlank()) return MobileStrings.exploreStatsUnidentifiedItem()
    return if (media.seasonNumber > 0 && media.episodeNumber > 0) {
        "%s S%02dE%02d".format(media.title, media.seasonNumber, media.episodeNumber)
    } else {
        media.title
    }
}
