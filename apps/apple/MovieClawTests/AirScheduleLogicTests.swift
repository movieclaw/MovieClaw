import Foundation
import Testing
@testable import MovieClaw

/// 播出日历的口径（`AirSchedule`、`AirSummary`，iPhone、Mac、Apple TV 共用；issue #547）。
/// 日期都相对 2026-11-05（周四），文案断言不写死语言的部分比结构，写死的只跑中文（默认测试计划是中文）
struct AirScheduleLogicTests {
    private let today = "2026-11-05"

    private func date(_ offset: Int) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(identifier: "UTC")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.string(from: AirSchedule.date(today)!.addingTimeInterval(TimeInterval(offset) * 86400))
    }

    private func episode(_ number: Int, _ offset: Int?, owned: Bool = false) -> API.EpisodeView {
        API.EpisodeView(episodeNumber: number, name: nil, overview: nil, airDate: offset.map(date), stillUrl: nil, owned: owned,
                        fileIds: owned ? [number] : [], positionMs: 0, played: false, progressPercent: nil)
    }

    private func schedule(weekdays: [Int] = [], last: Int? = nil, region: String? = nil) -> API.SeasonAirScheduleView {
        API.SeasonAirScheduleView(today: today, region: region, weekdays: weekdays, lastAirDate: last.map(date))
    }

    @Test func unairedEpisodesAreNotMissing() {
        let plain = schedule()
        #expect(AirSchedule.tone(episode(1, -3, owned: true), plain) == .owned)
        #expect(AirSchedule.tone(episode(8, -3), plain) == .absent)
        #expect(AirSchedule.tone(episode(9, 0), plain) == .today)
        #expect(AirSchedule.tone(episode(10, 2), plain) == .upcoming)
        #expect(AirSchedule.tone(episode(11, nil), plain) == .upcoming)

        #expect(AirSchedule.isUnaired(episode(9, 0), plain))
        #expect(AirSchedule.isUnaired(episode(10, 2), plain))
        #expect(AirSchedule.isUnaired(episode(11, nil), plain))
        #expect(!AirSchedule.isUnaired(episode(9, 0, owned: true), plain), "库里有的不算")
        #expect(!AirSchedule.isUnaired(episode(7, -3), plain), "播过没有的不算")
        #expect(!AirSchedule.isUnaired(episode(10, 2), nil), "没有日历时库里没有的一律按缺集")
        #expect(AirSchedule.airsToday(episode(9, 0), plain))
        #expect(!AirSchedule.airsToday(episode(10, 2), plain))
        #expect(!AirSchedule.airsToday(episode(9, 0), nil))
    }

    @Test func rowsInsertGroupsAndGapsInOrder() {
        let weekly = schedule(weekdays: [3, 4])
        let days = AirSchedule.airDays([episode(1, 0), episode(2, 1), episode(3, 7), episode(4, 14), episode(5, 28)], weekly)
        let shape: [String] = AirSchedule.rows(days, weekly, grouped: true).map {
            switch $0 {
            case let .group(group): "group\(group)"
            case .gap: "gap"
            case let .day(day): "day\(day.episodes[0].episodeNumber)"
            }
        }
        // 周四、周五、下周四；再往后都算「之后」；跳过了更新日的两处标停更（周五到下周四之间的周更空档不算）
        #expect(shape == ["group0", "day1", "day2", "group1", "day3", "group2", "gap", "day4", "gap", "day5"])
        #expect(!AirSchedule.rows(days, weekly, grouped: false).contains { if case .group = $0 { true } else { false } }, "已播展开时不分组")
        #expect(Set(AirSchedule.rows(days, weekly, grouped: true).map(\.id)).count == 10, "行的标识不重复（SwiftUI ForEach、焦点都靠它）")
    }

    @Test func gapOnlyMarksSkippedUpdateDays() {
        #expect(AirSchedule.gap(date(0), date(7), weekdays: [3]) == nil, "周更的下一周不算停更")
        #expect(AirSchedule.gap(date(0), date(14), weekdays: [3]) != nil)
        let daily = Array(0...6)
        #expect(AirSchedule.gap(date(0), date(1), weekdays: daily) == nil)
        #expect(AirSchedule.gap(date(0), date(2), weekdays: daily) != nil)
    }

    @Test func statusAndDotFollowDayState() {
        let tracked = schedule(last: 2)
        func day(_ item: API.EpisodeView) -> AirDay { AirSchedule.airDays([item], tracked)[0] }
        func status(_ item: API.EpisodeView) -> String { String(describing: AirSchedule.status(day(item), tracked)) }
        #expect(status(episode(1, -2, owned: true)) == "owned")
        #expect(AirSchedule.dot(day(episode(1, -2, owned: true)), tracked) == .owned)
        #expect(status(episode(8, -2)) == "absent")
        #expect(status(episode(9, 1)).hasPrefix("relative"))
        #expect(AirSchedule.dot(day(episode(9, 1)), tracked) == .upcoming)
        #expect(AirSchedule.dot(day(episode(10, 2)), tracked) == .finale)
        #expect(AirSchedule.dot(day(episode(11, 0)), tracked) == .today)
    }

    @Test func pastSummaryFoldsAiredDays() {
        let tracked = schedule()
        let summary = AirPastSummary(AirSchedule.airDays([episode(1, -3, owned: true), episode(2, -2), episode(3, -1, owned: true)], tracked))
        #expect(summary.owned == 2)
        #expect(summary.total == 3)
        #expect(AirPastSummary([]).aired.isEmpty)
    }

    @Test func summaryPicksNextDayAndSide() {
        let later = AirSummary(episodes: [episode(1, -7, owned: true), episode(2, 6)], schedule: schedule(weekdays: [2], last: 6, region: "US"))
        #expect(later.next?.date == date(6))
        #expect(later.next?.finale == true)
        #expect(later.side?.caption?.contains(AirSchedule.regionName("US")) == true)
        #expect(later.metaShort != later.metaFull, "写得下时带上节奏与完结日")

        let owned = AirSummary(episodes: [episode(13, 0, owned: true)], schedule: schedule())
        #expect(owned.next?.today == true)
        #expect(owned.side?.value == String(localized: .libraryItemAirLegendOwned))
    }
}
