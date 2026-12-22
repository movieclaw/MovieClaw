import SwiftUI

/// 活动总览的二级页：从分组标题「查看全部」、行尾箭头或站内链接 `/activity?view=` 压栈进来。
enum ActivityPage: String, Hashable {
    /// 进行中的全部任务（时间线，可取消）
    case active
    /// 已结束的后台作业（按天分组，可撤销忽略 / 重新执行）
    case finished
    /// 最近播放（按场、游标分页，可按成员筛选）
    case plays
    /// 观看统计（可按周期、成员筛选）
    case stats

    /// Web `/activity?view=` → 二级页；需要处理 / 正在播放 / 全部 / 缺省都落在总览本身，返回 nil
    init?(webView: String?) {
        switch webView {
        case "active": self = .active
        case "history": self = .finished
        case "plays": self = .plays
        case "stats": self = .stats
        default: return nil
        }
    }

    var title: String {
        switch self {
        case .active: String(localized: .activityJobStatusRunning)
        case .finished: String(localized: .activityNavHistory)
        case .plays: String(localized: .activityNavPlays)
        case .stats: String(localized: .activityNavStats)
        }
    }
}

struct ActivityPageView: View {
    let page: ActivityPage

    var body: some View {
        switch page {
        case .active: ActivityTasksPage(mode: .active)
        case .finished: ActivityTasksPage(mode: .history)
        case .plays, .stats: ActivityWatchPage(page: page)
        }
    }
}

// MARK: - 任务

/// 进行中 / 已结束：沿用任务中心的时间线与历史分组（完整过程与全部操作都在这里）
private struct ActivityTasksPage: View {
    @Environment(\.cardMetrics) private var cards
    let mode: TaskCenterPanel.Mode

    @Environment(ShellBadges.self) private var badges
    @State private var actions = TaskCenterActions()

    var body: some View {
        let store = badges.tasks
        ScrollView {
            TaskCenterPanel(store: store, mode: mode, actions: actions)
                .padding(.horizontal, cards.edge)
                .padding(.top, 8)
                .padding(.bottom, 48)
        }
        .refreshable { store.refreshJobs() }
        .navigationTitle(mode == .history ? String(localized: .activityNavHistory) : String(localized: .activityJobStatusRunning))
        .navigationBarTitleDisplayMode(.inline)
        .appBackground()
    }
}

// MARK: - 观看

/// 最近播放 / 观看统计：筛选（周期、成员、范围）收进右上角的筛选菜单，当前条件写在标题下方
private struct ActivityWatchPage: View {
    @Environment(\.cardMetrics) private var cards
    let page: ActivityPage

    @Environment(ShellBadges.self) private var badges
    @Environment(\.api) private var api
    @State private var memberId: Int?
    @State private var days = 30
    @State private var members: [API.MemberView] = []

    private static let periods = [7, 30, 90]
    /// 成员筛选里「超级管理员」的取值（同 Web：0 表示超管自己）
    private static let adminMember = 0

    var body: some View {
        let media = badges.media
        ScrollView {
            Group {
                if page == .plays {
                    PlaybackHistoryList(
                        scope: media.scope, memberId: memberId, memberLabel: memberLabel,
                        onClearMember: { memberId = nil }, onShowAll: { media.setScope("all") }
                    )
                } else {
                    WatchStatsPanel(
                        scope: media.scope, days: days, memberId: memberId, memberLabel: memberLabel,
                        onMemberSelect: { memberId = $0 }, onDaysChange: { days = $0 },
                        onShowAll: { media.setScope("all") }
                    )
                }
            }
            .padding(.horizontal, cards.edge)
            .padding(.top, 8)
            .padding(.bottom, 48)
        }
        .navigationTitle(page.title)
        .navigationSubtitle(filterSummary)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) { filterMenu }
        }
        .appBackground()
        .task { members = (try? await api.membersList()) ?? members }
    }

    private var memberLabel: String? {
        guard let memberId else { return nil }
        if memberId == Self.adminMember { return String(localized: .activityOverviewAdmin) }
        return members.first { $0.id == memberId }.map { $0.nickname.isEmpty ? $0.username : $0.nickname }
    }

    /// 标题下的当前条件：「最近 30 天 · 全部成员 · 我的浏览范围」
    private var filterSummary: String {
        var parts: [String] = []
        if page == .stats { parts.append(String(localized: .activityOverviewDays(days))) }
        parts.append(memberLabel ?? String(localized: .activityOverviewAllMembers))
        parts.append(badges.media.scope == "all" ? String(localized: .activityOverviewIncludeHidden) : String(localized: .activityOverviewScopeMine))
        return parts.joined(separator: " · ")
    }

    private var filterMenu: some View {
        let media = badges.media
        let filtered = memberId != nil || media.scope == "all" || (page == .stats && days != 30)
        return Menu {
            if page == .stats {
                Picker(String(localized: .activityOverviewPeriod), selection: $days) {
                    ForEach(Self.periods, id: \.self) { Text(String(localized: .activityOverviewDays($0))).tag($0) }
                }
                .pickerStyle(.inline)
            }
            Picker(String(localized: .activityOverviewMember), selection: Binding(mcGet: { memberId ?? -1 }, set: { memberId = $0 < 0 ? nil : $0 })) {
                Text(String(localized: .activityOverviewAllMembers)).tag(-1)
                Text(String(localized: .authRoleSuperAdmin)).tag(Self.adminMember)
                ForEach(members, id: \.id) { member in
                    Text(member.nickname.isEmpty ? member.username : member.nickname).tag(member.id)
                }
            }
            .pickerStyle(.menu)
            Picker(String(localized: .activityOverviewScope), selection: Binding(mcGet: { media.scope }, set: { media.setScope($0) })) {
                Text(String(localized: .activityOverviewScopeMine)).tag("visible")
                Text(String(localized: .activityOverviewScopeAll)).tag("all")
            }
            .pickerStyle(.inline)
        } label: {
            Image(systemName: filtered ? "line.3.horizontal.decrease.circle.fill" : "line.3.horizontal.decrease")
        }
        .accessibilityLabel(String(localized: .activityOverviewFilters))
        .accessibilityIdentifier("activity-filter")
    }
}
