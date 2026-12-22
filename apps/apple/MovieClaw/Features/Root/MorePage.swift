import SwiftUI

/// 「我的」页：居中个人信息 + 会话 / 下载 / 设置胶囊切换。
/// 会话保持单行标题、时间、分页、左滑和长按操作；下载管理与设置项直接显示在页签中。
/// 入口按权限与在线状态裁剪。
struct MorePage: View {
    @Environment(AppModel.self) private var model
    @Environment(Router.self) private var router
    @Environment(Feedback.self) private var feedback
    @Environment(\.permissions) private var permissions
    @Environment(\.api) private var api

    @State private var reachability = ServerReachability.shared
    @State private var offlineStore = OfflineStore.shared
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var selectedSection: MorePageSection = .conversations
    @State private var sessions: [API.SessionSummary] = []
    /// 还有更早的会话没取回（上一页取满了一整页）
    @State private var hasMoreSessions = false
    @State private var loadingMoreSessions = false
    /// 会话列表每页条数（Web agent-conversations 的 PAGE_SIZE）
    private static let pageSize = 20

    private var availableSections: [MorePageSection] {
        MorePageSection.available(isAdmin: permissions.isAdmin,
                                  canDownload: permissions.canDownloadVideo,
                                  hasDownloads: !offlineStore.items.isEmpty,
                                  isOffline: reachability.isOffline)
    }

    private var visibleSection: MorePageSection? {
        availableSections.contains(selectedSection) ? selectedSection : availableSections.first
    }

    var body: some View {
        List {
            Section {
                VStack(spacing: 26) {
                    if let session = model.session { profile(session) }
                    if model.isDemo { demoCard }
                    if availableSections.count > 1 { sectionPicker }
                }
                .padding(.top, 8)
            }
            .listRowSeparator(.hidden)
            .listRowBackground(Color.clear)

            switch visibleSection {
            case .conversations: conversations
            case .downloads: OfflineStorageSections(embedded: true)
            case .settings: SettingsSections()
            case nil: EmptyView()
            }
        }
        .listStyle(.plain)
        .listSectionSpacing(8)
        .contentMargins(.top, 0, for: .scrollContent)
        .listRowInsets(EdgeInsets(top: 10, leading: 20, bottom: 10, trailing: 20))
        .listSectionSeparator(.hidden)
        // 限宽居中（手机比 820 窄，不受影响）。不用 padReadableWidth：plain 列表的分组小标题不吃 contentMargins
        .frame(maxWidth: 820)
        .frame(maxWidth: .infinity)
        .environment(\.defaultMinListRowHeight, visibleSection == .conversations ? 44 : 60)
        .appBackground()
        .navigationTitle(String(localized: .navTabsMy))
        .toolbarTitleDisplayMode(.inlineLarge)
        .task { await loadSessions() }
        // 从别处打开设置（站内链接 /settings、通知直达某个设置分区）时切到「设置」页签
        .onChange(of: router.rootParameter, initial: true) { _, parameter in
            guard let parameter, parameter.tab == .more else { return }
            if let section = MorePageSection(rawValue: parameter.value) { selectedSection = section }
            router.rootParameter = nil
        }
    }

    private func profile(_ session: API.SessionView) -> some View {
        Button {
            // 个人信息直接压栈，返回仍是「我的」，不垫服务器设置页。
            router.push(.settingsSection(.profile))
        } label: {
            VStack(spacing: 8) {
                AvatarBadge(session: session, size: 80)
                    .overlay(alignment: .bottomTrailing) {
                        Image(systemName: "pencil")
                            .font(.system(size: 12, weight: .medium))
                            .frame(width: 28, height: 28)
                            .background(Color(uiColor: .secondarySystemGroupedBackground), in: .circle)
                            .overlay(Circle().stroke(Theme.background, lineWidth: 3))
                            .offset(x: 4, y: 2)
                    }
                    .padding(.bottom, 6)
                Text(session.nickname)
                    .font(.title2.weight(.semibold))
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                Text(identityLine(session))
                    .font(.caption)
                    .foregroundStyle(Theme.textMuted)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .foregroundStyle(Theme.text)
        .accessibilityElement(children: .ignore)
        .accessibilityAddTraits(.isButton)
        .accessibilityLabel("\(session.nickname)，\(identityLine(session))")
        .accessibilityIdentifier("more-profile-card")
        .accessibilityHint(String(localized: .navMoreProfileHint))
    }

    /// 体验演示时说明这是演示内容，并给出回到欢迎页连自己服务器的出口
    private var demoCard: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(.authDemoActiveTitle).font(.subheadline.weight(.semibold)).foregroundStyle(Theme.text)
                Text(.authDemoActiveHint).font(.footnote).foregroundStyle(Theme.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Button(String(localized: .authDemoExit)) { Task { await model.logout() } }
                .buttonStyle(.bordered)
                .buttonBorderShape(.capsule)
                .accessibilityIdentifier("demo-exit")
        }
        .padding(16)
        .background(Theme.surfaceInset, in: .rect(cornerRadius: 16))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("demo-card")
    }

    private var sectionPicker: some View {
        HStack(spacing: 4) {
            ForEach(availableSections, id: \.self) { section in
                Button { selectedSection = section } label: {
                    let layout = dynamicTypeSize.isAccessibilitySize
                        ? AnyLayout(VStackLayout(spacing: 6)) : AnyLayout(HStackLayout(spacing: 7))
                    layout {
                        Image(systemName: section.systemImage)
                            .accessibilityHidden(true)
                        Text(section.title).multilineTextAlignment(.center)
                    }
                    .font(.subheadline.weight(.medium))
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .padding(.horizontal, 6)
                    .padding(.vertical, dynamicTypeSize.isAccessibilitySize ? 8 : 0)
                    .background(visibleSection == section ? Color.white.opacity(0.09) : .clear, in: .capsule)
                    .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .foregroundStyle(visibleSection == section ? Theme.text : Theme.textMuted)
                .accessibilityIdentifier("more-tab-\(section.rawValue)")
                .accessibilityAddTraits(visibleSection == section ? .isSelected : [])
            }
        }
        .padding(5)
        .background(Color(uiColor: .secondarySystemGroupedBackground), in: .capsule)
    }

    private var conversations: some View {
        let now = Date()
        return Group {
            if sessions.isEmpty {
                Section {
                    VStack(alignment: .leading, spacing: 6) {
                        // 旧服务器没有媒体库助手：说明要先升级，此时下方也没有输入框
                        Text(String(localized: permissions.canUseAssistant ? .navMoreNoSessionsYet : .navMoreAssistantUpgradeTitle))
                            .font(.body.weight(.medium)).foregroundStyle(Theme.text)
                        Text(String(localized: permissions.canUseAssistant ? .navMoreAskBelow : .navMoreAssistantUpgradeHint))
                            .font(.subheadline).foregroundStyle(Theme.textMuted)
                    }
                    .padding(.vertical, 8)
                }
            }
            ForEach(MoreConversationPeriod.allCases, id: \.self) { period in
                let items = sessions.filter { MoreConversationPeriod.of(Formatters.date($0.updatedAt), now: now) == period }
                if !items.isEmpty {
                    Section {
                        ForEach(items, id: \.id) { item in
                            sessionRow(item)
                                .onAppear {
                                    if item.id == sessions.last?.id { Task { await loadMoreSessions() } }
                                }
                        }
                    } header: {
                        Text(period.label)
                            .font(.footnote.weight(.semibold))
                            .foregroundStyle(Theme.textMuted)
                            .textCase(nil)
                            .accessibilityIdentifier("more-conversation-period")
                    }
                }
            }
            if loadingMoreSessions {
                HStack { Spacer(); ProgressView(); Spacer() }
            }
        }
        .listRowInsets(EdgeInsets(top: 0, leading: 20, bottom: 0, trailing: 20))
        .listRowSeparator(.hidden)
        .listRowBackground(Color.clear)
    }

    /// 账户卡的身份小字：昵称和用户名不同时带上「@用户名」（相同就不重复），再带角色
    private func identityLine(_ session: API.SessionView) -> String {
        session.nickname != session.username ? "@\(session.username) · \(session.roleLabel)" : session.roleLabel
    }


    /// 会话行按 iOS 列表惯例处理操作（同邮件 / 信息）：行上不放「⋯」，左滑出三个纯图标按钮——
    /// 分支（在新会话中继续）/ 铅笔（重命名）/ 垃圾桶（删除）；续接与删除点了先确认、重命名先弹输入框，
    /// 所以不带文字也不怕误触。长按出同样三项的完整菜单（与会话页右上角同图标、同顺序）。
    /// 删除不允许一滑到底直接触发。
    ///
    /// 行的样子仿「信息」（2026-10-12 用户要求美化）：标题 + 右侧最近活动时间，运行中时右侧换成「进行中」+ 呼吸点。
    /// 试过第二行灰字放最近一次提问，用户觉得多余，只留一行。时间已在右侧，不再要箭头
    private func sessionRow(_ item: API.SessionSummary) -> some View {
        MoreRouteRow(route: .session(id: item.id)) {
            let layout = dynamicTypeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
                : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
            layout {
                Text(title(of: item))
                    .font(.body.weight(.medium))
                    .foregroundStyle(.white)
                    .lineLimit(dynamicTypeSize.isAccessibilitySize ? nil : 1)
                    .fixedSize(horizontal: false, vertical: true)
                if !dynamicTypeSize.isAccessibilitySize { Spacer(minLength: 0) }
                if item.running {
                    HStack(spacing: 5) {
                        MoreRunningDot()
                        Text(String(localized: .librarySubtitleGenerationInProgress))
                    }
                    .font(.footnote)
                    .foregroundStyle(Theme.info)
                    .fixedSize()
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(Theme.info.opacity(0.1), in: .capsule)
                } else if let updated = Formatters.date(item.updatedAt) {
                    Text(MoreConversationPeriod.of(updated) == .earlier
                         ? AgentTimeline.listTime(updated)
                         : updated.formatted(.dateTime.hour(.twoDigits(amPM: .omitted)).minute(.twoDigits)))
                        .font(.footnote)
                        .monospacedDigit()
                        .foregroundStyle(Theme.textMuted)
                        .fixedSize()
                }
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .padding(.vertical, dynamicTypeSize.isAccessibilitySize ? 6 : 0)
        }
        .listRowInsets(EdgeInsets(top: 0, leading: 20, bottom: 0, trailing: 20))
        .accessibilityIdentifier("more-session-row")
        .swipeActions(edge: .trailing, allowsFullSwipe: false) {
            // 不用 role: .destructive：那会让系统先把行从列表里删掉，而这里还要等确认框和删除请求，
            // 之后数据再删一次时行数对不上，UICollectionView 断言闪退（TestFlight 0.13.0 删除会话闪退）
            Button { Task { await remove(item) } } label: { Image(systemName: "trash") }
                .tint(.red)
                .accessibilityLabel(String(localized: .navSessionsDelete))
            Button { Task { await rename(item) } } label: { Image(systemName: "pencil") }
                .tint(.gray)
                .accessibilityLabel(String(localized: .navSessionsRename))
            Button { Task { await fork(item) } } label: { Image(systemName: "arrow.triangle.branch") }
                .tint(.blue)
                .accessibilityLabel(String(localized: .navSessionsContinue))
        }
        .contextMenu { sessionActions(item) }
    }

    @ViewBuilder
    private func sessionActions(_ item: API.SessionSummary) -> some View {
        Button(String(localized: .navSessionsContinue), systemImage: "arrow.triangle.branch") { Task { await fork(item) } }
        Button(String(localized: .navSessionsRename), systemImage: "pencil") { Task { await rename(item) } }
        Divider()
        Button(String(localized: .navSessionsDelete), systemImage: "trash", role: .destructive) { Task { await remove(item) } }
    }

    private func title(of item: API.SessionSummary) -> String {
        if let title = item.title, !title.isEmpty { return title }
        if let prompt = item.lastPrompt, !prompt.isEmpty { return prompt }
        return String(localized: .agentSessionUnnamed)
    }

    /// 取第一页（进页、从会话里回来时刷新）；失败保留上次结果
    private func loadSessions() async {
        guard permissions.canUseAssistant, let first = try? await api.sessionList(limit: Self.pageSize, scope: AgentScope.library) else { return }
        sessions = first
        hasMoreSessions = first.count == Self.pageSize
    }

    /// 接着取下一页；按 id 去重（翻页期间有新会话插到最前，偏移会错开一条）
    private func loadMoreSessions() async {
        guard hasMoreSessions, !loadingMoreSessions else { return }
        loadingMoreSessions = true
        defer { loadingMoreSessions = false }
        guard let page = try? await api.sessionList(limit: Self.pageSize, offset: sessions.count, scope: AgentScope.library) else { return }
        let known = Set(sessions.map(\.id))
        sessions += page.filter { !known.contains($0.id) }
        hasMoreSessions = page.count == Self.pageSize
    }

    private func fork(_ item: API.SessionSummary) async {
        guard await feedback.confirm(
            String(localized: .agentConversationForkTitle(title(of: item))),
            message: String(localized: .agentConversationForkHint),
            confirmTitle: String(localized: .agentConversationForkConfirm)
        ) else { return }
        do {
            let forked = try await api.sessionFork(sessionId: item.id)
            router.open(.session(id: forked.session.id))
        } catch {
            feedback.error(String(localized: .navSessionsForkFailed(error.localizedDescription)))
        }
    }

    private func rename(_ item: API.SessionSummary) async {
        // 初值是界面上显示的标题；去空白、截 80 字，没变化就不发请求（同 Web）
        let current = title(of: item)
        guard let input = await feedback.prompt(String(localized: .navSessionsRenameTitle), placeholder: String(localized: .agentConversationTitlePlaceholder), initial: current, maxLength: 80) else { return }
        let name = String(input.trimmingCharacters(in: .whitespacesAndNewlines).prefix(80))
        guard !name.isEmpty, name != current else { return }
        do {
            let updated = try await api.sessionRename(sessionId: item.id, body: .init(title: name))
            if let index = sessions.firstIndex(where: { $0.id == item.id }) { sessions[index] = updated }
        } catch {
            feedback.error(String(localized: .navSessionsRenameFailed(error.localizedDescription)))
        }
    }

    private func remove(_ item: API.SessionSummary) async {
        guard await feedback.confirm(
            String(localized: .navSessionsDeleteTitle(title(of: item))),
            message: String(localized: .navSessionsDeleteDescription),
            confirmTitle: String(localized: .libraryItemDeletePermanently), destructive: true
        ) else { return }
        do {
            _ = try await api.sessionDelete(sessionId: item.id)
            sessions.removeAll { $0.id == item.id }
        } catch {
            feedback.error(String(localized: .navSessionsDeleteFailed(error.localizedDescription)))
        }
    }
}

/// 以用户当地的自然日分组，跨午夜与夏令时不按固定 24 小时倒推。
enum MoreConversationPeriod: CaseIterable {
    case today, yesterday, earlier

    var label: String {
        switch self {
        case .today: String(localized: .commonToday)
        case .yesterday: String(localized: .commonYesterday)
        case .earlier: String(localized: .navMoreEarlier)
        }
    }

    static func of(_ date: Date?, now: Date = .now, calendar: Calendar = .current) -> Self {
        guard let date else { return .earlier }
        if calendar.isDate(date, inSameDayAs: now) { return .today }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now),
           calendar.isDate(date, inSameDayAs: yesterday) { return .yesterday }
        return .earlier
    }
}

/// 只有当前账号可用的内容才进入切换栏；旧服务器没有下载能力时也不显示空入口。
enum MorePageSection: String {
    case conversations, downloads, settings

    var title: String {
        switch self {
        case .conversations: String(localized: .navMoreSessions)
        case .downloads: String(localized: .settingsMembersUiDownload)
        case .settings: String(localized: .settingsIndexTitle)
        }
    }

    var systemImage: String {
        switch self {
        case .conversations: "bubble.left.and.bubble.right"
        case .downloads: "arrow.down.to.line"
        case .settings: "gearshape"
        }
    }

    static func available(isAdmin: Bool, canDownload: Bool, hasDownloads: Bool, isOffline: Bool) -> [Self] {
        var sections: [Self] = []
        if isAdmin && !isOffline { sections.append(.conversations) }
        if canDownload || hasDownloads { sections.append(.downloads) }
        if !isOffline { sections.append(.settings) }
        return sections
    }
}

/// 运行中会话的提示点：信息蓝 + 呼吸（Web `bg-[var(--info)] animate-pulse`）
private struct MoreRunningDot: View {
    var body: some View {
        // PhaseAnimator 循环（同 AgentPulse）：列表行滚出再滚回不会停在半透明
        Circle()
            .fill(Theme.info)
            .frame(width: 7, height: 7)
            .phaseAnimator([false, true]) { dot, dim in
                dot.opacity(dim ? 0.35 : 1)
            } animation: { _ in .easeInOut(duration: 1) }
            .accessibilityLabel(String(localized: .settingsMcpControlsRunning))
    }
}

/// 「我的」页的跳转行：经 Router 在主导航里打开目标页（会话不归属任何标签，就压在「我的」标签自己的栈里）。
private struct MoreRouteRow<Content: View>: View {
    let route: AppRoute
    @ViewBuilder let label: () -> Content
    @Environment(Router.self) private var router

    var body: some View {
        Button {
            router.open(route)
        } label: {
            label().contentShape(Rectangle())
        }
        .foregroundStyle(Theme.text)
    }
}
