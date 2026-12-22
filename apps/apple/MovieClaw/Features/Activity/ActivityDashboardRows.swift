import Charts
import SwiftUI

// 活动总览（系统分组列表）里除「正在播放」外的各种行。
// 共同约定：行只露一眼能看懂的摘要（标题 · 一行状态 · 进度条），完整过程与全部操作在二级页；
// 整行是 NavigationLink（系统的按压高亮与右箭头），常用操作放左滑，不在行上堆按钮。

/// 分组标题：「● 标题 数量 …… 查看全部 ›」。圆点只给需要处理（红）与正在播放（绿）这两类「此刻」分组
struct ActivitySectionHeader: View {
    let title: String
    var count: Int?
    var tint: Color?
    var trailing: String?
    var trailingIdentifier: String?
    /// 「查看全部」带右箭头（去往下一页）；「全部忽略」这类就地动作不带
    var chevron = true
    var action: (() -> Void)?

    var body: some View {
        HStack(spacing: 6) {
            if let tint { Circle().fill(tint).frame(width: 8, height: 8) }
            Text(title).foregroundStyle(Theme.text)
            if let count { Text("\(count)").foregroundStyle(Theme.textFaint).monospacedDigit() }
            Spacer(minLength: 8)
            if let trailing, let action {
                Button(action: action) {
                    HStack(spacing: 3) {
                        Text(trailing)
                        if chevron { Image(systemName: "chevron.right").font(.caption.weight(.semibold)) }
                    }
                    .font(.subheadline)
                    .foregroundStyle(Theme.textMuted)
                    .expandedHitArea(vertical: 10)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier(trailingIdentifier ?? "")
            }
        }
        .textCase(nil)
    }
}

// MARK: - 进行中

/// 进行中的后台作业（扫描、生成字幕、整理……）
struct ActivityActiveJobRow: View {
    let job: API.JobView

    var body: some View {
        let percent = job.progress.percent
        HStack(spacing: 12) {
            Image(systemName: "gearshape.2").font(.body.weight(.medium)).foregroundStyle(Theme.info).frame(width: 26)
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(TaskCenter.jobFeedIdentity(job) ?? TaskCenter.jobTypeLabel(job))
                        .font(.subheadline.weight(.semibold)).foregroundStyle(Theme.text).lineLimit(1)
                    Spacer(minLength: 4)
                    if let percent {
                        Text("\(Int(percent.rounded()))%").font(.footnote.weight(.semibold)).monospacedDigit().foregroundStyle(Theme.textMuted)
                    }
                }
                Text(WatchFormat.metaLine([TaskCenter.activeJobStatus(job), job.progress.message]))
                    .font(.footnote).foregroundStyle(Theme.textMuted).lineLimit(1)
                if let percent {
                    ProgressView(value: min(100, max(0, percent)), total: 100).tint(Theme.info).padding(.top, 2)
                }
            }
        }
        .padding(.vertical, 4)
    }
}

// MARK: - 最近播放 / 观看统计 / 最近完成

/// 最近播放一行：小海报 · 片名 / 成员 · 设备 · 右侧上下两行「看到哪 / 相对时间」。
/// 观看进度放右列且不截断：设备名（Jellyfin 客户端常带长长的型号与系统版本）只截断它自己那一行，
/// 不会再把「看到 42%」挤没。
struct ActivityRecentPlayRow: View {
    let entry: API.PlaybackLogEntryView
    @Environment(\.api) private var api

    var body: some View {
        let playing = entry.endedAt == nil
        HStack(spacing: 12) {
            RemoteImage(url: api.image(entry.media.posterUrl, width: ImageWidth.points(34)), placeholderSymbol: "film")
                .frame(width: 34, height: 50)
                .clipShape(.rect(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(Color.white.opacity(0.1)))
            VStack(alignment: .leading, spacing: 2) {
                title.font(.subheadline.weight(.semibold)).foregroundStyle(Theme.text).lineLimit(1)
                Text(WatchFormat.metaLine([entry.memberName, entry.deviceName.isEmpty ? entry.client : entry.deviceName]))
                    .font(.footnote).foregroundStyle(Theme.textMuted).lineLimit(1)
            }
            Spacer(minLength: 8)
            // 结果在上（与片名同一行、字重高一档），时间在下（与副标题同一行、更淡）
            VStack(alignment: .trailing, spacing: 2) {
                if playing {
                    Text(String(localized: .activityOverviewPlayingState)).fontWeight(.medium).foregroundStyle(Theme.success)
                } else if entry.completed {
                    Label(String(localized: .activityOverviewWatched), systemImage: "checkmark").labelStyle(.titleAndIcon).fontWeight(.medium).foregroundStyle(Theme.success)
                } else if let percent = entry.progressPercent {
                    Text(String(localized: .activityOverviewWatchProgress(percent))).fontWeight(.medium).foregroundStyle(Theme.textMuted)
                }
                if !playing {
                    Text(ActivityFormat.relative(entry.startedAt)).foregroundStyle(Theme.textFaint)
                }
            }
            .font(.footnote)
            .monospacedDigit()
            .fixedSize()
        }
    }

    private var title: Text {
        var text = Text(entry.media.title.isEmpty ? String(localized: .activityOverviewDeletedItem) : entry.media.title)
        if let unit = WatchFormat.unitLabel(entry.media) {
            text = text + Text(" \(unit)").fontWeight(.regular).foregroundStyle(Theme.textMuted)
        }
        return text
    }
}

/// 最近 7 天观看摘要：总时长 + 较前 7 天涨跌 + 按天柱状（今天高亮），点进观看统计
struct ActivityWeeklyWatchCard: View {
    let stats: API.PlaybackWatchStatsView

    /// 周日开头（与 Calendar.weekday 对齐）：中文「日…六」，其它语言用系统的短名
    private static let weekdays: [String] = {
        var calendar = Calendar(identifier: .gregorian)
        calendar.locale = AppLanguage.locale
        return AppLanguage.identifier == "zh-Hans" ? calendar.veryShortStandaloneWeekdaySymbols : calendar.shortStandaloneWeekdaySymbols
    }()

    var body: some View {
        // 服务端按「含今天往前 N 天」给，可能多出一天；只画最近 7 根。x 用日期（星期几会重名），轴上再换成星期
        let bars = stats.byDay.suffix(7).map { (date: $0.date, hours: Double($0.watchedMs) / 3_600_000) }
        let today = bars.last?.date
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(String(localized: .activityOverviewLastWeek)).font(.footnote).foregroundStyle(Theme.textMuted)
                    total
                }
                Spacer()
                if let delta { Text(delta.text).font(.footnote.weight(.semibold)).foregroundStyle(delta.color) }
            }
            Chart(bars, id: \.date) { bar in
                BarMark(x: .value(String(localized: .activityWatchStatsChartDate), bar.date), y: .value(String(localized: .activityOverviewHoursUnit), bar.hours), width: .ratio(0.55))
                    .foregroundStyle(bar.date == today ? Theme.info : Theme.info.opacity(0.45))
                    .clipShape(.rect(cornerRadius: 4))
            }
            .chartYAxis(.hidden)
            .chartXAxis {
                AxisMarks { value in
                    AxisValueLabel {
                        if let date = value.as(String.self) { Text(Self.weekday(date)).foregroundStyle(Theme.textFaint) }
                    }
                }
            }
            .frame(height: 84)
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("weekly-watch")
    }

    /// 「14 小时 18 分」，数字大、单位小
    private var total: some View {
        let minutes = Int((Double(stats.current.watchedMs) / 60_000).rounded())
        let hours = minutes / 60
        return HStack(alignment: .firstTextBaseline, spacing: 3) {
            if hours > 0 {
                Text("\(hours)").font(.system(size: 30, weight: .bold, design: .rounded))
                Text(String(localized: .activityOverviewHoursUnit)).font(.subheadline).foregroundStyle(Theme.textMuted)
            }
            if minutes % 60 > 0 || hours == 0 {
                Text("\(minutes % 60)").font(.system(size: 30, weight: .bold, design: .rounded))
                Text(String(localized: .activityOverviewMinutesUnit)).font(.subheadline).foregroundStyle(Theme.textMuted)
            }
        }
        .monospacedDigit()
    }

    private var delta: (text: String, color: Color)? {
        guard stats.previousAvailable else { return nil }
        let current = Double(stats.current.watchedMs), previous = Double(stats.previous.watchedMs)
        if previous <= 0 { return current > 0 ? (String(localized: .activityOverviewWeeklyNew), Theme.success) : nil }
        let ratio = Int(((current - previous) / previous * 100).rounded())
        if ratio == 0 { return (String(localized: .activityOverviewWeeklyFlat), Theme.textFaint) }
        return ratio > 0 ? (String(localized: .activityOverviewWeeklyUp(ratio)), Theme.success) : (String(localized: .activityOverviewWeeklyDown(-ratio)), Theme.textMuted)
    }

    /// "2026-09-26" → 「六」
    private static func weekday(_ date: String) -> String {
        let parts = date.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3,
              let day = Calendar(identifier: .gregorian).date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
        else { return date }
        return weekdays[Calendar(identifier: .gregorian).component(.weekday, from: day) - 1]
    }
}

/// 最近完成一行：结果图标 · 标题 / 摘要 · 右侧相对时间
struct ActivityFinishedJobRow: View {
    let job: API.JobView

    var body: some View {
        let dismissed = job.status == "failed" && TaskCenter.isDismissed(job)
        HStack(spacing: 12) {
            Image(systemName: job.status == "succeeded" ? "checkmark.circle.fill" : dismissed ? "eye.slash" : "xmark.circle")
                .font(.title3)
                .foregroundStyle(job.status == "succeeded" ? Theme.success : Theme.textFaint)
                .frame(width: 26)
            VStack(alignment: .leading, spacing: 2) {
                Text(TaskCenter.historicalJobTitle(job)).font(.subheadline.weight(.semibold)).foregroundStyle(Theme.text).lineLimit(1)
                Text(TaskCenter.historicalJobSummary(job))
                    .font(.footnote).foregroundStyle(Theme.textMuted).lineLimit(1)
            }
            Spacer(minLength: 8)
            Text(ActivityFormat.relative(job.finishedAt ?? job.createdAt)).font(.footnote).foregroundStyle(Theme.textFaint).fixedSize()
        }
        .padding(.vertical, 2)
    }
}
