import SwiftUI

/// 媒体库搜索（`GET /search/library`）：边输边出结果。各标签根页右上角的放大镜压栈打开。
///
/// - 按相关度平铺、不按库分组：旧版按库分组再按拼音重排，搜「ST」时演员 Stephen Lang
///   带出的「阿凡达」会压过首字母正中的「三体」，分组本身就丢掉了相关度。
/// - 不是直接按片名命中的结果，格下注明原因（如「演员：史蒂芬·朗」）。
/// - 命中的演员/导演单独一行，点头像进库内影人页（与详情页演职员同一个入口，三端一致）。
/// - 服务端游标分页，滚到底自动续页。
/// - 右上角 ✕（系统的取消搜索）直接关闭搜索页回到来处，不留一页空的搜索页。
struct LibrarySearchView: View {
    @Environment(Router.self) private var router
    @State private var keyword: String
    @FocusState private var focused: Bool
    @State private var searchPresented = false
    /// 首次进页直接弹键盘；看完结果返回时不再抢焦点
    @State private var didFocus = false
    /// 本页是否在栈顶可见：区分「点右上角 ✕ 取消搜索」与「压栈进详情页时搜索栏跟着失活」
    @State private var visible = false

    init(query: String = "") {
        _keyword = State(initialValue: query)
    }

    private var trimmedKeyword: String { keyword.trimmingCharacters(in: .whitespaces) }

    var body: some View {
        Group {
            if trimmedKeyword.isEmpty {
                ContentUnavailableView {
                    Label(String(localized: .commonSearch), systemImage: "magnifyingglass")
                } description: {
                    Text(String(localized: .searchModeHintLibrary))
                }
            } else {
                LibrarySearchResultsView(keyword: trimmedKeyword) { keyword = $0 }
                    .contentMargins(.top, 8, for: .scrollContent)
                    .scrollDismissesKeyboard(.immediately)
            }
        }
        .appBackground()
        .navigationTitle(String(localized: .commonSearch))
        .navigationBarTitleDisplayMode(.inline)
        .searchable(text: $keyword, isPresented: $searchPresented, placement: .navigationBarDrawer(displayMode: .always),
                    prompt: String(localized: .searchPromptLibrary))
        .searchFocused($focused)
        .onChange(of: searchPresented) { _, presented in
            if !presented { Task { @MainActor in await closeAfterCancel() } }
        }
        .autocorrectionDisabled()
        .textInputAutocapitalization(.never)
        .onAppear {
            visible = true
            guard !didFocus else { return }
            didFocus = true
            if keyword.isEmpty { focused = true }
        }
        .onDisappear { visible = false }
        .accessibilityIdentifier("search-home")
    }

    /// 取消搜索后关闭本页。几处实测得来的约束：
    /// - 压栈进详情页时搜索栏也可能跟着失活：先等一下，本页已离开栈顶（`visible` 为 false）就不是取消；
    /// - 系统收起搜索栏的动画（约 0.4 秒）期间改导航路径会被 NavigationStack 吞掉——路径空了、页面却还在
    ///   （模拟器实测 350ms 吞、500ms 成功）：等 600ms 再出栈，仍没退成就把路径补回原样再出一次；
    /// - 搜索页由 Router 的路径压栈，环境里的 dismiss 弹不掉它；只在栈顶确实是本页时出栈
    private func closeAfterCancel() async {
        try? await Task.sleep(for: .milliseconds(600))
        let tab = router.selection
        guard visible, !searchPresented, let top = router.paths[tab]?.last,
              case .search = top else { return }
        router.pop()
        try? await Task.sleep(for: .milliseconds(600))
        if visible, router.selection == tab, router.paths[tab]?.last != top {
            router.paths[tab, default: []].append(top)
            router.pop()
        }
    }
}

extension EnvironmentValues {
    /// 有没有可搜的媒体库（管理员恒有；成员由 MainTabView 查一次可见库后注入），顶栏放大镜读它决定显隐
    @Entry var canSearchLibrary = false
}

/// 搜索结果。关键词停顿 300ms 再请求；换词时保留上一轮结果直到新结果到达，不每敲一个字闪一次骨架屏
private struct LibrarySearchResultsView: View {
    @Environment(\.cardMetrics) private var cards
    let keyword: String
    /// 点了搜索联想（片名）：把这个词填进搜索框
    let onPickSuggestion: (String) -> Void

    @Environment(\.api) private var api
    @Environment(Router.self) private var router
    @State private var model = LibrarySearchModel()

    var body: some View {
        ScrollView {
            // 外层懒加载：底部「更多结果」进入可视区才触发续页
            LazyVStack(alignment: .leading, spacing: 24) {
                if model.hits == nil, model.error == nil {
                    LazyVGrid(columns: DiscoverGrid.wideColumns, spacing: 28) {
                        ForEach(0 ..< cards.skeletonGridCount(phone: 6), id: \.self) { _ in
                            DiscoverSkeletonBlock(cornerRadius: Theme.posterRadius).aspectRatio(2 / 3, contentMode: .fit)
                        }
                    }
                }
                if model.error != nil || model.isEmpty {
                    VStack(spacing: 8) {
                        Text(model.error != nil ? String(localized: .searchLibraryErrorTitle) : String(localized: .searchLibraryEmpty)).font(.headline).foregroundStyle(.white)
                        Text(model.error ?? String(localized: .searchLibraryEmptyHintApp))
                            .font(.subheadline).foregroundStyle(Theme.textMuted).multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.top, 60)
                    .discoverContainer("library-empty")
                }
                if model.error == nil, !suggestions.isEmpty {
                    suggestionRow(suggestions, onPick: onPickSuggestion)
                }
                if model.error == nil, !model.people.isEmpty {
                    VStack(alignment: .leading, spacing: 12) {
                        Text(String(localized: .searchPalettePerson)).font(.headline).foregroundStyle(.white)
                        ScrollView(.horizontal, showsIndicators: false) {
                            LazyHStack(alignment: .top, spacing: 12) {
                                ForEach(model.people, id: \.id) { person in
                                    personChip(person)
                                }
                            }
                        }
                    }
                    .discoverContainer("library-people")
                }
                if model.error == nil, let hits = model.hits, !hits.isEmpty {
                    VStack(alignment: .leading, spacing: 12) {
                        if !model.people.isEmpty {
                            Text(String(localized: .searchPaletteTitle)).font(.headline).foregroundStyle(.white)
                        }
                        LazyVGrid(columns: DiscoverGrid.wideColumns, spacing: 28) {
                            ForEach(hits, id: \.item.mediaItemId) { hit in
                                cell(hit)
                            }
                        }
                    }
                    .discoverContainer("library-items")
                    if model.nextCursor != nil {
                        Button(model.loadingMore ? String(localized: .commonLoadingActive) : String(localized: .searchLibraryMore)) {
                            Task { await model.loadMore(api: api) }
                        }
                        .disabled(model.loadingMore)
                        .frame(maxWidth: .infinity)
                        // 续页任务不挂在 .task 上：懒加载行滚出屏会取消 .task，翻页就丢了
                        .onAppear { Task { await model.loadMore(api: api) } }
                        .accessibilityIdentifier("library-search-more")
                    }
                }
            }
            .padding(.horizontal, cards.edge)
            .padding(.bottom, 40)
        }
        .task(id: keyword) {
            try? await Task.sleep(for: .milliseconds(300))
            guard !Task.isCancelled else { return }
            await model.load(keyword: keyword, api: api)
        }
        .accessibilityIdentifier("library-results")
    }

    /// 搜索联想（同 Apple TV 的系统联想）：从本次结果里提取的片名，不纠错、不按热度。
    /// 人名联想不列：正下方就是带头像的人物行，同一个人出现两遍只会更挤。
    /// 与当前输入完全相同的词不列，重复的去掉
    private var suggestions: [API.LibrarySearchSuggestion] {
        var seen: Set<String> = [keyword.lowercased()]
        return model.suggestions.filter { suggestion in
            let key = suggestion.text.trimmingCharacters(in: .whitespaces).lowercased()
            return suggestion.type == "title" && !key.isEmpty && seen.insert(key).inserted
        }
    }

    /// 联想的命中原因只在有信息量时写：直接按片名命中（「名称匹配」）就是用户在输入的那几个字，不必解释；
    /// 人物带出（「演员：李一桐」）、拼音、首字母、别名才写
    private func suggestionReason(_ suggestion: API.LibrarySearchSuggestion) -> String? {
        guard let label = suggestion.label, label != "名称匹配" else { return nil } // i18n-ignore: server label
        return label
    }

    /// 一排横滑的液态玻璃胶囊（与发现页筛选胶囊同一套玻璃）：单行，片名在前，
    /// 有信息量的命中原因以小一号的淡色字跟在后面；点一下把词填进搜索框（结果随之实时刷新）
    private func suggestionRow(_ items: [API.LibrarySearchSuggestion], onPick: @escaping (String) -> Void) -> some View {
        ScrollView(.horizontal) {
            GlassEffectContainer(spacing: 8) {
                HStack(spacing: 8) {
                    ForEach(items, id: \.self) { suggestion in
                        let reason = suggestionReason(suggestion)
                        Button { onPick(suggestion.text) } label: {
                            HStack(spacing: 6) {
                                Text(suggestion.text)
                                    .font(.subheadline)
                                    .foregroundStyle(Theme.text)
                                if let reason {
                                    Text(reason)
                                        .font(.caption)
                                        .foregroundStyle(Theme.textFaint)
                                }
                            }
                            .lineLimit(1)
                            .padding(.horizontal, 14)
                            .frame(height: 34)
                            .glassEffect(.regular.interactive(), in: .capsule)
                            .contentShape(.capsule)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(reason.map { String(localized: .searchPaletteSuggestionReason(suggestion.text, $0)) } ?? String(localized: .searchPaletteSearchSuggestion(suggestion.text)))
                        .accessibilityIdentifier("library-search-suggestion")
                    }
                }
                .padding(.horizontal, cards.edge)
                .padding(.vertical, 4)
            }
        }
        .scrollIndicators(.hidden)
        // 横滑出页边距：胶囊能滑到屏幕边缘再消失，而不是在页边距处被一刀切掉
        .padding(.horizontal, -cards.edge)
        .discoverContainer("library-suggestions")
    }

    /// 命中的人物：圆形头像 + 姓名 + 库内作品数；点按进库内影人页。
    /// 旧服务端不返回 TMDB 影人 id，没有影人页可进：画成不可点的静态块，而不是点了没反应的按钮
    @ViewBuilder
    private func personChip(_ person: API.LibrarySearchPerson) -> some View {
        let body = VStack(spacing: 4) {
            ZStack {
                LinearGradient(colors: [.white.opacity(0.07), .white.opacity(0.02)], startPoint: .top, endPoint: .bottom)
                Text(String(person.name.prefix(1))).font(.system(size: 22, weight: .semibold)).foregroundStyle(.white.opacity(0.35))
                if person.avatarUrl != nil {
                    MeasuredRemoteImage(raw: person.avatarUrl, placeholderSymbol: "person.fill")
                }
            }
            .frame(width: 72, height: 72)
            .clipShape(.circle)
            Text(person.name).font(.subheadline.weight(.medium)).foregroundStyle(Theme.text).lineLimit(1)
            Text(String(localized: .searchLibraryPersonCount(person.itemCount))).font(.caption).foregroundStyle(Theme.textFaint).lineLimit(1)
        }
        .frame(width: 96)
        .contentShape(.rect)
        if let tmdbId = person.tmdbPersonId {
            Button { router.push(.person(tmdbId: tmdbId)) } label: { body }
                .buttonStyle(.plain)
                .accessibilityLabel(String(localized: .searchLibraryPersonLabel(person.name)))
                .accessibilityIdentifier("library-search-person-\(person.id)")
        } else {
            body
        }
    }

    /// 命中原因：直接按片名的文字命中不必解释，别名/原名/拼音/人物带出的结果写明原因
    private func matchHint(_ match: API.LibrarySearchMatch) -> String? {
        if match.personId == nil, match.sourceField == "title", match.type.hasPrefix("text") { return nil }
        return match.label
    }

    private func cell(_ hit: API.LibrarySearchHit) -> some View {
        let item = hit.item
        // 落点库：服务端给的详情落点库优先，其次取所在库里的第一个
        let libraryId = item.libraryId ?? hit.libraryIds.first ?? 0
        let visual = DiscoverPosterItem(
            externalId: item.tmdbId.map(String.init) ?? "local:\(item.mediaItemId)",
            source: "tmdb",
            mediaType: item.kind == "movie" || item.kind == "tv" ? item.kind : nil,
            title: item.title,
            year: item.year,
            posterUrl: item.posterUrl,
            aspect: CGFloat(item.primaryAspect)
        )
        var parts: [String] = []
        if item.kind == "tv", !item.seasons.isEmpty {
            parts.append(item.seasons.count == 1 ? String(localized: .searchLibrarySeasonSummary(item.seasons[0], item.episodeCount)) : String(localized: .searchLibraryMultiSeasonSummary(item.seasons.count, item.episodeCount)))
        }
        if !item.resolutions.isEmpty { parts.append(item.resolutions.joined(separator: "/")) }
        return VStack(alignment: .leading, spacing: 2) {
            DiscoverPosterCard(
                item: visual,
                onOpen: { router.push(.libraryItem(libraryId: libraryId, itemId: item.mediaItemId)) },
                footnote: parts.isEmpty ? nil : parts.joined(separator: " · ")
            )
            if let hint = matchHint(hit.match) {
                Text(hint).font(.caption).foregroundStyle(Theme.textFaint).lineLimit(1)
            }
        }
    }
}

/// 媒体库搜索的一轮浏览状态。请求代次保护搜索与翻页：旧请求的响应一律丢弃；翻页按作品去重。
@Observable
private final class LibrarySearchModel {
    var hits: [API.LibrarySearchHit]?
    var people: [API.LibrarySearchPerson] = []
    var suggestions: [API.LibrarySearchSuggestion] = []
    var nextCursor: String?
    var loadingMore = false
    var error: String?
    private var keyword = ""
    /// 已搜过（或正在搜）的关键词
    private var loadedKeyword: String?
    private var generation = 0

    var isEmpty: Bool { hits?.isEmpty == true && people.isEmpty }

    /// 关键词变了才搜：看完详情返回时不重搜
    func load(keyword: String, api: APIClient) async {
        guard keyword != loadedKeyword else { return }
        loadedKeyword = keyword
        self.keyword = keyword
        await search(api: api)
    }

    /// 换词时不清空旧结果（实时输入不闪骨架屏），只丢掉旧游标：它绑定的是上一个关键词
    private func search(api: APIClient) async {
        generation += 1
        let request = generation
        nextCursor = nil
        loadingMore = false
        error = nil
        do {
            let result = try await fetch(api: api, cursor: nil)
            guard generation == request else { return }
            hits = result.items
            people = result.people
            suggestions = result.suggestions
            nextCursor = result.nextCursor
        } catch is CancellationError {
            // 视图消失或换词把请求取消了：下次出现时按同一关键词重搜，别卡在加载中
            if generation == request { loadedKeyword = nil }
        } catch {
            guard generation == request else { return }
            // 任务被取消时网络层抛的是 URLError.cancelled 而不是 CancellationError：同样不算失败
            if Task.isCancelled {
                loadedKeyword = nil
                return
            }
            self.error = error.localizedDescription.isEmpty ? String(localized: .searchLibraryFailed) : error.localizedDescription
        }
    }

    func loadMore(api: APIClient) async {
        guard let cursor = nextCursor, !loadingMore, hits != nil else { return }
        let request = generation
        loadingMore = true
        defer { if generation == request { loadingMore = false } }
        do {
            let result = try await fetch(api: api, cursor: cursor)
            guard generation == request else { return }
            let existing = Set((hits ?? []).map(\.item.mediaItemId))
            hits = (hits ?? []) + result.items.filter { !existing.contains($0.item.mediaItemId) }
            nextCursor = result.nextCursor
        } catch is CancellationError {
        } catch {
            guard generation == request else { return }
            self.error = error.localizedDescription.isEmpty ? String(localized: .searchLibraryFailed) : error.localizedDescription
        }
    }

    private func fetch(api: APIClient, cursor: String?) async throws -> API.LibrarySearchView {
        try await api.searchLibrary(q: keyword, cursor: cursor)
    }
}
