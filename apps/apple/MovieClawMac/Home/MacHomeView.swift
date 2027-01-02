import AppKit
import Nuke
import SwiftUI

/// 首页（docs/design/macos-app.md §4.1）：首屏是「接下来继续」的大图区，下面接用户在网页自定义的行。
///
/// 数据与 iPhone、Apple TV 版、网页同一份：`LibraryHomeStore`（快照秒开、静默刷新）按 `ui.preferences.home.rows`
/// 合并出行清单（`HomeRows`）。
/// - 大图区讲「接下来继续」里的一部：默认第一部；鼠标在下面那一行的卡片上停稳 0.3 秒，大图就换成那一部
///   （同 Apple TV 版「跟着焦点走」，Mac 上焦点就是鼠标）；右下角一排小圆点也能点着换。不自动轮播：
///   按「继续播放」播的一定是眼前这部；
/// - 剧照铺满大图区并延伸到侧边栏与工具栏底下（同 Apple Music 的专辑页头图），往下渐隐进剧照的边缘色，
///   边缘色再往下过渡到页面底色；
/// - 下面的行是 Apple Music 式的「架子」：标题可点进完整的海报墙（`MacRowWallView`），悬停两端出翻页键。
struct MacHomeView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @Environment(MacRouter.self) private var router
    @Environment(MacLibraryDirectory.self) private var directory

    private var store: LibraryHomeStore { .shared }
    /// 大图区正在讲的那一部（条目 id）
    @State private var stageId: Int?
    /// 鼠标正停在哪张「接下来继续」卡上（停稳才换大图）
    @State private var hover = MacStageHover()
    /// 用箭头、圆点、轻扫换了大图：「接下来继续」那一行滚到这一张（悬停换大图时不滚，卡片不能在指针底下跑开）
    @State private var shelfTarget: Int?
    /// 剧照边缘色（大图区以下的底色从它过渡到页面底色）
    @State private var tint = MacStageTint()
    @State private var scroll = MacScrollActivity()

    /// 预载相邻两部的剧照：整张大图几百 KB 起，等鼠标移过去才下载会闪一下空底
    private static let prefetcher = ImagePrefetcher()

    private var owner: String {
        PageSnapshots.owner(server: api.server, username: model.session?.username ?? "")
    }

    fileprivate static var rows: [HomeRows.Row] {
        let store = LibraryHomeStore.shared
        guard let libraries = store.libraries else { return [] }
        return HomeRows.build(prefs: LibraryHomePrefs.shared.rows ?? store.snapshotRows ?? [], libraries: libraries, collections: store.collections)
            .filter { !$0.hidden }
    }

    fileprivate static var collections: [API.CollectionView] { HomeRows.pinnedCollections(rows) }

    var body: some View {
        Group {
            if !FirstFrameGate.state.opened {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if store.libraries == nil {
                if store.failed {
                    MacStateView(symbol: "wifi.exclamationmark", title: String(localized: .authServerUnreachable), message: String(localized: .libraryHomeLoadFailedRetry),
                                 actionTitle: String(localized: .commonRetry)) { Task { await reload() } }
                } else {
                    ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            } else if Self.rows.allSatisfy(isEmpty) {
                MacStateView(symbol: "film.stack", title: String(localized: .libraryMediaEmpty),
                             message: String(localized: .libraryAddOnWebHint))
            } else {
                content
            }
        }
        .background(Color.macPage)
        .navigationTitle(String(localized: .libraryCollectionsHomeTab))
        .toolbar(removing: .title)
        .task {
            await FirstFrameGate.wait()
            await reload()
        }
        .polling(every: 60) { await reload() }
        // 播放器关掉、服务端收下「停止」后刷新：「接下来继续」立刻跟上刚才看到的位置
        .onReceive(NotificationCenter.default.publisher(for: .playbackStopReported)) { _ in
            Task { await reload() }
        }
        .accessibilityIdentifier("mac-home")
    }

    private var content: some View {
        WorkCounter.add("home.refresh")
        let upNext = Self.rows.contains { $0.kind == .upNext } ? (store.upNext ?? []) : []
        let stage = upNext.first { $0.mediaItemId == stageId } ?? upNext.first
        return GeometryReader { window in
            let heroHeight = MacStageLayout.height(for: window.size.width, windowHeight: window.size.height + window.safeAreaInsets.top)
            ScrollView(.vertical) {
                VStack(alignment: .leading, spacing: MacMetrics.rowSpacing) {
                    if let stage {
                        hero(stage, items: upNext, height: heroHeight, width: window.size.width)
                        upNextShelf(upNext, stage: stage)
                            .padding(.top, -MacMetrics.rowSpacing * 0.8)
                    }
                    MacHomeRows()
                }
                .padding(.top, stage == nil ? 16 : 0)
                .padding(.bottom, 48)
                .modifier(MacScrollQuiet(scroll: scroll))
            }
            .onScrollPhaseChange { _, phase in
                PerfTrace.record("scroll.phase", ["axis": "vertical", "phase": String(describing: phase)])
                if scroll.active != phase.isScrolling {
                    WorkCounter.add("scroll.page")
                    scroll.active = phase.isScrolling
                }
            }
            .ignoresSafeArea(edges: stage == nil ? [] : .top)
            .background(alignment: .top) {
                // 大图区以下的底色：剧照边缘色往下 520 点渐变到页面底色，行与行落在这片颜色上，不是一条硬边
                if stage != nil {
                    MacStageTinted(tint: tint) { color in
                        LinearGradient(stops: [.init(color: color ?? .macPage, location: 0),
                                               .init(color: color ?? .macPage, location: 0.55),
                                               .init(color: .macPage, location: 1)],
                                       startPoint: .top, endPoint: .bottom)
                            .frame(height: heroHeight + 520)
                            .ignoresSafeArea()
                            .animation(.easeInOut(duration: 0.8), value: color?.description)
                    }
                }
            }
        }
        .background {
            MacStageHoverDwell(hover: hover, page: scroll) { id in
                guard id != stageId else { return }
                PerfTrace.record("home.stage.hover", ["item": id])
                withAnimation(.easeInOut(duration: 0.45)) { stageId = id }
            }
        }
        .task(id: stage.map { stageImageURL($0) } ?? nil) {
            guard let stage else { return }
            if let index = upNext.firstIndex(where: { $0.mediaItemId == stage.mediaItemId }) {
                let neighbours = [index - 1, index + 1].filter { upNext.indices.contains($0) }
                Self.prefetcher.startPrefetching(with: neighbours.compactMap { stageImageURL(upNext[$0]) })
            }
            guard let url = stageImageURL(stage), let color = await MacStageEdgeColor.color(for: url), !Task.isCancelled else { return }
            tint.color = color
        }
    }

    // MARK: 大图区

    /// 剧照渐隐越过大图区下沿的长度：到「接下来继续」卡片的顶边（行间距 40 − 上提 32 + 标题 24 + 间隔 10 + 卡片上边距 6）
    private static let fadeOverhang: CGFloat = 48

    private func hero(_ stage: API.UpNextItemView, items: [API.UpNextItemView], height: CGFloat, width: CGFloat) -> some View {
        ZStack(alignment: .bottomLeading) {
            Color.clear.frame(height: height)
            VStack(alignment: .leading, spacing: 20) {
                MacStageInfo(
                    title: stage.title,
                    logoURL: api.image(stage.logoUrl),
                    headline: stage.kind == "tv"
                        ? MacStageInfo.episodeLine(season: stage.seasonNumber, episode: stage.episodeNumber, name: stage.episodeTitle)
                        : nil,
                    meta: Self.stageMeta(stage),
                    overview: stage.overview,
                    overviewLines: 2,
                    logoSize: MacStageLayout.logoSize(for: width)
                )
                .id(stage.mediaItemId)
                .transition(.opacity)
                .accessibilityIdentifier("mac-home-stage")
                heroActions(stage)
            }
            .padding(.horizontal, MacMetrics.edge + 8)
            .padding(.bottom, 44)
            .frame(maxWidth: 720, alignment: .leading)
        }
        .frame(height: height)
        .frame(maxWidth: .infinity, alignment: .leading)
        // 剧照比大图区多画一截，一直淡到「接下来继续」的卡片顶边：标题压在渐隐的尾巴上，大图与下面的行连成一片
        // （同 Apple TV App、Apple Music）。渐隐起点不动（按钮与简介背后照旧压暗），只把终点挪下去；
        // 布局高度不变，下面的行不被推开，多出的这截画在行的底下
        .background(alignment: .top) {
            MacStageTinted(tint: tint) { color in
                MacStageBackdrop(url: stageImageURL(stage), tint: color, fadeFrom: 0.6 * height / (height + Self.fadeOverhang),
                                 animatesZoom: false)
                    .frame(height: height + Self.fadeOverhang)
            }
        }
        .overlay(alignment: .bottomTrailing) {
            if items.count > 1 {
                stagePager(items, current: stage.mediaItemId)
                    .padding(.trailing, MacMetrics.edge + 8)
                    .padding(.bottom, 50)
            }
        }
        .overlay {
            MacStageArrows(hover: hover, index: items.firstIndex { $0.mediaItemId == stage.mediaItemId } ?? 0, count: items.count) { step in
                moveStage(by: step, in: items, current: stage.mediaItemId)
            }
        }
        .onHover { inside in withAnimation(.easeOut(duration: 0.2)) { hover.overStage = inside } }
        // 触控板在大图上左右轻扫：换前一部 / 后一部
        .modifier(MacHorizontalSwipe { step in moveStage(by: step, in: items, current: stage.mediaItemId) })
    }

    private func moveStage(by step: Int, in items: [API.UpNextItemView], current: Int) {
        guard let index = items.firstIndex(where: { $0.mediaItemId == current }), items.indices.contains(index + step) else { return }
        let target = items[index + step].mediaItemId
        withAnimation(.easeInOut(duration: 0.45)) { stageId = target }
        shelfTarget = target
    }

    /// 「继续播放」「详情」：主按钮是醒目的玻璃（同 Apple Music 的「播放」），次按钮普通玻璃
    private func heroActions(_ stage: API.UpNextItemView) -> some View {
        HStack(spacing: 12) {
            Button { resume(stage) } label: {
                Label(stage.positionMs > 0 ? String(localized: .libraryItemContinuePlaying) : String(localized: .libraryHeroPlay), systemImage: "play.fill")
                    .padding(.horizontal, 6)
            }
            .buttonStyle(MacPrimaryButtonStyle())
            .accessibilityIdentifier("mac-home-hero-play")
            Button {
                router.push(.item(libraryId: stage.libraryId, itemId: stage.mediaItemId))
            } label: {
                Label(String(localized: .commonDetails), systemImage: "info.circle")
                    .padding(.horizontal, 4)
            }
            .buttonStyle(.glass)
            .controlSize(.extraLarge)
            .accessibilityIdentifier("mac-home-hero-details")
            if let remaining = Self.upNextBand(stage) {
                Text(remaining)
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(.white.opacity(0.75))
                    .padding(.leading, 6)
            }
        }
    }

    /// 右下角一排小圆点：「接下来继续」里有几部，点一下大图换过去（不自动轮播）
    private func stagePager(_ items: [API.UpNextItemView], current: Int) -> some View {
        HStack(spacing: 7) {
            ForEach(items.prefix(12), id: \.mediaItemId) { item in
                Button {
                    withAnimation(.easeInOut(duration: 0.45)) { stageId = item.mediaItemId }
                    shelfTarget = item.mediaItemId
                } label: {
                    Capsule()
                        .fill(.white.opacity(item.mediaItemId == current ? 0.95 : 0.35))
                        .frame(width: item.mediaItemId == current ? 18 : 7, height: 7)
                        .contentShape(.rect.inset(by: -4))
                }
                .buttonStyle(.plain)
                .help(item.title)
                .accessibilityLabel(item.title)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .glassEffect(.regular, in: .capsule)
        .animation(.easeInOut(duration: 0.25), value: current)
    }

    /// 「接下来继续」一行：剧照卡，点一下直接续播；鼠标停在哪张，大图就讲哪一部
    private func upNextShelf(_ items: [API.UpNextItemView], stage: API.UpNextItemView) -> some View {
        MacShelf(title: String(localized: .libraryRowsUpNext), artHeight: MacMetrics.landscapeWidth * 9 / 16,
                 scrollTo: shelfTarget, scrollAnchor: nil,
                 scrollingChanged: { hover.shelfScrolling = $0 }) {
            ForEach(Array(items.enumerated()), id: \.element.mediaItemId) { index, item in
                upNextCard(item)
                    .id(item.mediaItemId)
                    // 大图正讲的这一部描一圈亮边，看得出上面讲的是哪张（卡片自己画，聚焦放大时跟着走）
                    .environment(\.macCardSelected, item.mediaItemId == stage.mediaItemId && items.count > 1)
                    .environment(\.macCardControlsInFocus, true)
                    .onHover { inside in
                        if inside { hover.id = item.mediaItemId } else if hover.id == item.mediaItemId { hover.id = nil }
                    }
                    .accessibilityIdentifier("mac-home-continue-\(index)")
            }
        }
    }

    private func upNextCard(_ item: API.UpNextItemView) -> some View {
        let isEpisode = item.kind == "tv"
        let still = isEpisode ? (item.episodeStillUrl ?? item.backdropUrl) : (item.backdropUrl ?? item.posterUrl)
        return MacLandscapeCard(
            title: item.title,
            subtitle: isEpisode ? item.episodeTitle.flatMap { $0.isEmpty ? nil : $0 } : item.year.map(String.init),
            imageURL: api.image(still, width: ImageWidth.macCard(MacMetrics.landscapeWidth)),
            progress: item.progressPercent.map { Double($0) / 100 },
            badge: item.advanced ? String(localized: .playerControlsNextEpisode) : nil,
            detail: Self.upNextBand(item),
            play: { resume(item) },
            menu: { [
                MacCardAction(title: item.positionMs > 0 ? String(localized: .libraryItemContinuePlaying) : String(localized: .libraryHeroPlay), symbol: "play.fill") { resume(item) },
                MacCardAction(title: String(localized: .commonViewDetails), symbol: "info.circle") {
                    router.push(.item(libraryId: item.libraryId, itemId: item.mediaItemId))
                },
            ] }
        ) {
            // 点封面进详情（悬停停稳已把大图换成这一部）；起播走悬停时浮出的播放键、右键菜单或大图的「继续播放」
            router.push(.item(libraryId: item.libraryId, itemId: item.mediaItemId))
        }
    }
}

// MARK: - 其余的行

/// 大图区以下的各行。单独成一个视图：换大图、取到剧照的边缘色都会重算首页，不必带着各行的卡片一起重画
private struct MacHomeRows: View {
    @Environment(\.api) private var api
    @Environment(MacRouter.self) private var router
    @Environment(MacLibraryDirectory.self) private var directory

    private var store: LibraryHomeStore { .shared }

    var body: some View {
        ForEach(MacHomeView.rows) { rowView($0) }
    }

    @ViewBuilder
    private func rowView(_ row: HomeRows.Row) -> some View {
        switch row.kind {
        case .upNext:
            EmptyView()
        case let .genres(kind, _):
            // 「按类型找电影 / 剧集」：每个有片的类型一格（按部数倒序，服务端排好），点进按这个类型筛好的跨库墙；一格都没有时整行不出
            if let genres = store.genresByKind[kind], !genres.isEmpty {
                MacShelf(title: row.title, artHeight: MacMetrics.genreHeight) {
                    ForEach(genres, id: \.value) { genre in
                        if let id = Int(genre.value) {
                            MacGenreCard(label: genre.label, count: genre.count, mediaKind: kind,
                                         coverURL: api.image(genre.coverUrl, width: ImageWidth.macCard(MacMetrics.genreWidth))) {
                                router.push(.rowWall(title: genre.label, source: .genre(kind: kind, genre: id, count: genre.count)))
                            }
                            .accessibilityIdentifier("mac-genre-\(kind)-\(id)")
                        }
                    }
                }
                .id(row.id)
            }
        case .favorites:
            if let items = store.favorites?.items, !items.isEmpty {
                posterShelf(row, items: items.map(\.asLibraryItem), total: store.favorites?.total)
            }
        case .libraries:
            let collections = MacHomeView.collections
            if !directory.browsable.isEmpty || !collections.isEmpty {
                MacShelf(title: row.title) {
                    ForEach(directory.browsable, id: \.id) { library in
                        MacLibraryCard(name: library.name, count: library.stats.itemCount,
                                       imageURL: api.image("/libraries/\(library.id)/cover", width: ImageWidth.macCard(MacMetrics.libraryWidth))) {
                            // 压进首页的栈：左上角有返回，回到首页（侧边栏点库才是换到那个库的根页面）
                            router.push(.library(library.id))
                        }
                        .accessibilityIdentifier("mac-home-library-\(library.id)")
                    }
                    ForEach(collections, id: \.id) { collection in
                        MacLibraryCard(name: collection.name, count: collection.itemCount, collection: true,
                                       imageURL: collection.covers.isEmpty ? nil : api.image("/collections/\(collection.id)/cover", width: ImageWidth.macCard(MacMetrics.libraryWidth))) {
                            router.push(.collection(id: collection.id, name: collection.name))
                        }
                    }
                }
            }
        case .library, .mediaKind, .collection:
            let items = store.itemsByKey[LibraryHomeStore.fetchKey(row)] ?? []
            if !items.isEmpty {
                posterShelf(row, items: items, total: MacHomeView.rowTotal(row))
            }
        }
    }

    private func posterShelf(_ row: HomeRows.Row, items: [API.LibraryItemView], total: Int?) -> some View {
        let source = MacWallSource(row.kind, unfinished: row.unfinished)
        let seeAll: (() -> Void)? = source.map { source in { router.push(.rowWall(title: row.title, source: source)) } }
        return MacShelf(title: row.title, seeAll: seeAll, artHeight: MacMetrics.posterWidth * 1.5) {
            ForEach(items, id: \.mediaItemId) { item in
                let libraryId = item.libraryId ?? MacHomeView.libraryId(of: row)
                MacPosterCard(
                    title: item.title,
                    subtitle: item.year.map(String.init),
                    imageURL: api.image(item.posterUrl, width: ImageWidth.macCard(MacMetrics.posterWidth)),
                    play: { router.play(PlayRequest(mediaItemId: item.mediaItemId)) },
                    menu: { MacItemMenu.actions(item: item, libraryId: libraryId, router: router) }
                ) {
                    if let libraryId { router.push(.item(libraryId: libraryId, itemId: item.mediaItemId)) }
                }
                .accessibilityIdentifier("mac-home-poster-\(item.mediaItemId)")
            }
            if let seeAll, items.count >= LibraryHomeStore.rowCount {
                MacSeeAllCard(total: total, action: seeAll)
            }
        }
        .id(row.id)
    }
}

// MARK: - 派生

extension MacHomeView {
    /// 「2023 · 古装 · 喜剧」，电影再加片长；类型只取前两个
    private static func stageMeta(_ item: API.UpNextItemView) -> String {
        var parts: [String] = []
        if let year = item.year { parts.append(String(year)) }
        parts += (item.genres ?? []).prefix(2)
        if item.kind != "tv", let durationMs = item.durationMs, durationMs >= 60_000 {
            parts.append(Formatters.runtime(Int((Double(durationMs) / 60_000).rounded())))
        }
        return parts.joined(separator: " · ")
    }

    /// 大图：条目的背景图按屏宽像素取；剧集用整部剧的背景图（单集剧照分辨率低、也容易剧透），没有再退回剧照、海报
    private func stageImageURL(_ item: API.UpNextItemView) -> URL? {
        api.image(item.backdropUrl ?? item.episodeStillUrl ?? item.posterUrl, width: ImageWidth.screen)
    }

    /// 卡片暗带里的紧凑写法：「S2 E6 · 剩 18 分钟」；还没开始看的写全长
    static func upNextBand(_ item: API.UpNextItemView) -> String? {
        var parts: [String] = []
        if item.kind == "tv" { parts.append("S\(item.seasonNumber) E\(item.episodeNumber)") }
        if item.positionMs > 0, let remaining = Formatters.remaining(positionMs: item.positionMs, durationMs: item.durationMs) {
            parts.append(remaining)
        } else if let durationMs = item.durationMs, durationMs >= 60_000 {
            parts.append(Formatters.duration(minutes: durationMs / 60_000))
        }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// 「查看全部」上写的总数：只在确切知道时写
    static func rowTotal(_ row: HomeRows.Row) -> Int? {
        if case let .library(library, sort, _, unwatched, _, _) = row.kind, !row.unfinished, !unwatched, sort != "last_played" {
            return library.stats.itemCount
        }
        return nil
    }

    static func libraryId(of row: HomeRows.Row) -> Int? {
        if case let .library(library, _, _, _, _, _) = row.kind { return library.id }
        return nil
    }

    private func resume(_ item: API.UpNextItemView) {
        let isEpisode = item.kind == "tv"
        router.play(PlayRequest(mediaItemId: item.mediaItemId,
                                season: isEpisode ? item.seasonNumber : nil,
                                episode: isEpisode ? item.episodeNumber : nil))
    }

    private func isEmpty(_ row: HomeRows.Row) -> Bool {
        switch row.kind {
        case .upNext: (store.upNext ?? []).isEmpty
        case let .genres(kind, _): (store.genresByKind[kind] ?? []).isEmpty
        case .favorites: (store.favorites?.items ?? []).isEmpty
        case .libraries: directory.browsable.isEmpty && Self.collections.isEmpty
        case .library, .mediaKind, .collection: (store.itemsByKey[LibraryHomeStore.fetchKey(row)] ?? []).isEmpty
        }
    }

    private func reload() async {
        await store.reload(api: api, owner: owner)
    }
}

/// 触控板左右轻扫（一次手势只算一下）：指针在这块上时才接，横向为主的滚动吞掉，竖向的照常交给页面滚动。
/// 方向同内容跟手：手指往左划 = 看后一个（+1）
private struct MacHorizontalSwipe: ViewModifier {
    let onSwipe: (Int) -> Void
    @State private var tracker = Tracker()

    func body(content: Content) -> some View {
        // 每次重绘换上新的回调：回调里的「现在是第几部」是这一次渲染的值（只在出现时装一次，会一直从第一部算）
        let _ = tracker.onSwipe = onSwipe
        content
            .onHover { tracker.hovering = $0 }
            .onAppear { tracker.install() }
            .onDisappear { tracker.remove() }
    }

    @MainActor
    private final class Tracker {
        var hovering = MacCardDebug.forceHover
        var onSwipe: ((Int) -> Void)?
        private var monitor: Any?
        private var travelled: CGFloat = 0
        private var fired = false
        private var lastEvent: TimeInterval = 0

        func install() {
            remove()
            monitor = NSEvent.addLocalMonitorForEvents(matching: .scrollWheel) { [weak self] event in
                guard let self, hovering, event.hasPreciseScrollingDeltas else { return event }
                // 新的一次手势：触控板有 began 标记；没有阶段信息的（横向滚轮鼠标等）按停顿 0.3 秒以上算
                let now = ProcessInfo.processInfo.systemUptime
                if event.phase == .began || now - lastEvent > 0.3 { travelled = 0; fired = false }
                lastEvent = now
                // 松手后的惯性：这一下已经算过就一并吞掉，免得带着页面晃
                if !event.momentumPhase.isEmpty { return fired ? nil : event }
                guard abs(event.scrollingDeltaX) > abs(event.scrollingDeltaY) else { return event }
                travelled += event.scrollingDeltaX
                if !fired, abs(travelled) > 60 {
                    fired = true
                    onSwipe?(travelled < 0 ? 1 : -1)
                }
                return nil
            }
        }

        func remove() {
            if let monitor { NSEvent.removeMonitor(monitor) }
            monitor = nil
        }
    }
}

/// 大图区与「接下来继续」的悬停状态。单独放、只由 `MacStageHoverDwell` 与 `MacStageArrows` 读：
/// 放在首页视图上，鼠标每进出一次整个首页都要重算一遍
@Observable
final class MacStageHover {
    /// 指针停在「接下来继续」的哪一张上
    var id: Int?
    var shelfScrolling = false
    /// 指针在大图上
    var overStage = MacCardDebug.forceHover
}

/// 鼠标停稳 0.3 秒才报出来：一路划过一排卡片时不逐张换大图；滚动中不算，停下后重新计时
struct MacStageHoverDwell: View {
    let hover: MacStageHover
    let page: MacScrollActivity
    let settled: (Int) -> Void

    var body: some View {
        let target = page.active || hover.shelfScrolling ? nil : hover.id
        Color.clear.task(id: target) {
            guard let target else { return }
            try? await Task.sleep(for: .milliseconds(300))
            guard !Task.isCancelled else { return }
            settled(target)
        }
    }
}

/// 大图的剧照边缘色。单独放、只由铺底色的两处经 `MacStageTinted` 读：颜色总比剧照晚到，别为它把首页再重算一遍
@Observable
final class MacStageTint { var color: Color? }

private struct MacStageTinted<Content: View>: View {
    let tint: MacStageTint
    @ViewBuilder let content: (Color?) -> Content

    var body: some View { content(tint.color) }
}

/// 大图两侧的箭头：指针在大图上、那一侧还有片子时浮出，点一下换过去（到头不绕回）
private struct MacStageArrows: View {
    let hover: MacStageHover
    let index: Int
    let count: Int
    let move: (Int) -> Void

    var body: some View {
        HStack {
            if hover.overStage, index > 0 {
                arrow("chevron.left", help: String(localized: .libraryPreviousTitle)) { move(-1) }
                    .transition(.opacity)
            }
            Spacer(minLength: 0)
            if hover.overStage, index < count - 1 {
                arrow("chevron.right", help: String(localized: .libraryNextTitle)) { move(1) }
                    .transition(.opacity)
            }
        }
        .padding(.horizontal, 16)
    }

    private func arrow(_ symbol: String, help: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 17, weight: .semibold))
                .foregroundStyle(.white)
                .frame(width: 44, height: 44)
                .contentShape(.circle)
        }
        .buttonStyle(.plain)
        .glassEffect(.regular.interactive(), in: .circle)
        .help(help)
        .accessibilityLabel(help)
    }
}
