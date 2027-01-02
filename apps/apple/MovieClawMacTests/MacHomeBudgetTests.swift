import AppKit
import Foundation
import SwiftUI
import Testing
@testable import MovieClaw

/// 首页工作量预算（docs/design/performance.md §3.1）：把真的首页放进离屏窗口、接假接口，数它做了多少事。
/// 数字是实测值：改动让它变少就顺手调小；确有必要变多，在 PR 里说明换来了什么。
@Suite(.serialized)
struct MacHomeBudgetTests {
    /// 打开首页到数据全部上屏。屏幕外的卡片不该建，所以一行 20 部与 200 部是同一份预算
    @Test(arguments: [20, 200]) func openingHome(itemsPerRow: Int) async throws {
        // 先开一次热身：每种视图在进程里头一次参与比较时，SwiftUI 一律当作变了，会多画几张
        _ = try await openHome(libraries: 2, itemsPerRow: 20)
        let work = try await openHome(libraries: 2, itemsPerRow: itemsPerRow)
        // 库、「接下来继续」到货各刷新一次；各行到货只画那一行，不牵动首页
        #expect(work["home.refresh", default: 0] <= 2, "\(work)")
        // 屏上的卡片每张只画一遍：海报 2 行 × 8 张、剧照 5 张、库 2 张
        #expect(work["card.poster", default: 0] <= 16, "\(work)")
        #expect(work["card.landscape", default: 0] <= 5, "\(work)")
        #expect(work["card.label", default: 0] <= 23, "\(work)")
        // 没打开过菜单
        #expect(work["card.menu", default: 0] == 0, "\(work)")
    }

    /// 60 秒一次的静默刷新，数据没变就什么都不该重画
    @Test func refreshingUnchangedDataDrawsNothing() async throws {
        var refreshed: [String: Int] = [:]
        _ = try await openHome(libraries: 2, itemsPerRow: 20) { _, api, owner in
            WorkCounter.reset()
            await LibraryHomeStore.shared.reload(api: api, owner: owner)
            try await Task.sleep(for: .milliseconds(300))
            refreshed = WorkCounter.counts
        }
        #expect(refreshed.isEmpty, "\(refreshed)")
    }

    /// 滚动只是挪画面：开始、停下各通知一次，首页不重算，已经在屏上的卡片也不重画（原来 50 多张全重画，M1 上每次卡 60 毫秒）
    @Test func scrollingDrawsNothing() async throws {
        var page: [String: Int] = [:], shelf: [String: Int] = [:]
        _ = try await openHome(libraries: 2, itemsPerRow: 20) { window, _, _ in
            page = try await scroll(window, dx: 0, dy: 12)
            shelf = try await scroll(window, dx: 12, dy: 0)
        }
        #expect(page == ["scroll.page": 2], "\(page)")
        #expect(shelf["scroll.shelf"] == 2, "\(shelf)")
        // 横排往右挪，最多画新露出来的第 6 张（系统有时提前画好）
        #expect(shelf["card.landscape", default: 0] <= 1, "\(shelf)")
        #expect(shelf["home.refresh"] == nil, "\(shelf)")
    }

    /// 合成一次触控板滚动（落指、滚、抬手）交给指针下的滚动视图，返回期间做了哪些事。
    /// 锁屏时这些事件不会真的挪动画面，途中直接把滚动视图挪一段
    private func scroll(_ window: NSWindow, dx: Int32, dy: Int32) async throws -> [String: Int] {
        let content = try #require(window.contentView)
        let target = try #require(content.hitTest(NSPoint(x: 720, y: 120)))
        let scrollView = try #require(sequence(first: target, next: \.superview).lazy.compactMap { $0 as? NSScrollView }
            .first { dx == 0 ? $0.documentView!.frame.height > $0.contentSize.height : $0.documentView!.frame.width > $0.contentSize.width })
        WorkCounter.reset()
        for phase in [1, 2, 4] as [Int64] {
            let event = try #require(CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 2,
                                             wheel1: phase == 4 ? 0 : -dy, wheel2: phase == 4 ? 0 : -dx, wheel3: 0))
            event.setIntegerValueField(.scrollWheelEventIsContinuous, value: 1)
            event.setIntegerValueField(.scrollWheelEventScrollPhase, value: phase)
            target.scrollWheel(with: try #require(NSEvent(cgEvent: event)))
            if phase == 2 {
                let clip = scrollView.contentView
                clip.scroll(to: NSPoint(x: clip.bounds.minX + CGFloat(dx) * 10, y: clip.bounds.minY + CGFloat(dy) * 10))
                scrollView.reflectScrolledClipView(clip)
            }
            try await Task.sleep(for: .milliseconds(100))
        }
        try await Task.sleep(for: .milliseconds(300))
        return WorkCounter.counts
    }

    private func openHome(libraries: Int, itemsPerRow: Int,
                          then: (NSWindow, APIClient, String) async throws -> Void = { _, _, _ in }) async throws -> [String: Int] {
        HomeStub.libraries = libraries
        HomeStub.itemsPerRow = itemsPerRow
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [HomeStub.self]
        let session = URLSession(configuration: configuration)
        defer { session.invalidateAndCancel() }
        // 每次换一个服务器地址：首页数据按「服务器 + 账号」存快照，不读上一次的
        let server = ServerAddress(origin: URL(string: "http://\(UUID().uuidString.lowercased()).home.test")!)
        let api = APIClient(server: server, session: session)
        let owner = PageSnapshots.owner(server: server, username: "")
        let directory = MacLibraryDirectory()
        await directory.load(api: api)
        // 首页数据是全局共用的：同正式 App 登录时那样先换到这个账号，否则第一帧画的是上一次的数据
        LibraryHomeStore.shared.adopt(owner: owner, synchronously: true)
        FirstFrameGate.observeNextCommit()
        WorkCounter.reset()
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1440, height: 900), styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        // 内容也要拆掉：只关窗口的话，这份首页还活着，会跟着后面的测试一起刷新、多算次数
        defer { window.contentView = nil; window.close() }
        window.contentView = NSHostingView(rootView: NavigationStack { MacHomeView() }
            .environment(AppModel())
            .environment(MacRouter(selection: .home))
            .environment(directory)
            .environment(\.api, api))
        window.orderBack(nil)
        for _ in 0 ..< 100 where !(LibraryHomeStore.shared.rowsLoaded && WorkCounter.counts["card.poster"] != nil) {
            try await Task.sleep(for: .milliseconds(50))
        }
        try await Task.sleep(for: .milliseconds(500))
        let work = WorkCounter.counts
        try #require(work["card.poster"] != nil, "首页没有画出来：\(work)")
        try await then(window, api, owner)
        return work
    }
}

/// 首页要的几个接口：电影、剧集库交替，每库一行，「接下来继续」6 部。
/// 三批数据隔开返回：同时到的话，碰巧合并成几次刷新每轮都不一样
private nonisolated final class HomeStub: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var libraries = 2
    nonisolated(unsafe) static var itemsPerRow = 20

    override class func canInit(with request: URLRequest) -> Bool { request.url?.host?.hasSuffix(".home.test") == true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}

    override func startLoading() {
        let path = request.url!.path.replacingOccurrences(of: "/api/v1", with: "")
        let delay = switch path {
        case "/libraries", "/collections", "/ui/preferences": 0.0
        case "/playback/up-next", "/playback/favorites": 0.2
        default: 0.4
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + delay) { [self] in
            let body = Self.data(path)
            let response = HTTPURLResponse(url: request.url!, statusCode: body == nil ? 404 : 200, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            let envelope: [String: Any] = ["success": body != nil, "data": body ?? NSNull()]
            client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: envelope))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    private static func data(_ path: String) -> Any? {
        switch path {
        case "/libraries": return (1 ... libraries).map(library)
        case "/collections": return [Any]()
        case "/ui/preferences": return preferences
        case "/playback/up-next": return ["items": (1 ... 6).map(upNext)]
        case "/playback/favorites": return ["items": [Any](), "total": 0]
        case "/libraries/kinds/movie/genres", "/libraries/kinds/tv/genres":
            return (1 ... 8).map { ["value": "\($0)", "label": "类型\($0)", "count": 3] as [String: Any] }
        default:
            let parts = path.split(separator: "/")
            guard parts.count == 3, parts[0] == "libraries", parts[2] == "items", let id = Int(parts[1]) else { return nil }
            return (1 ... itemsPerRow).map { item(library: id, $0) }
        }
    }

    private static func kind(_ library: Int) -> String { library.isMultiple(of: 2) ? "tv" : "movie" }

    private static func library(_ id: Int) -> [String: Any] {
        ["id": id, "name": "库\(id)", "kind": kind(id), "source": "tmdb", "source_configured": false,
         "capabilities": ["scraped": true, "episodic": id.isMultiple(of: 2), "naming": true, "subscribable": true, "write_nfo": true,
                          "default_aspect": 0.6667, "jellyfin_collection": "movies", "playable": true],
         "generate_thumbnails": true, "extract_chapter_images": false, "detect_media_segments": true, "exclude_from_home": false,
         "auto_series_collections": true, "access_mode": "everyone", "admin_visible": true, "member_ids": [Int](), "viewer_access": true,
         "root_paths": ["/\(id)"], "primary_root": "/\(id)", "is_default": true, "match_rules": [Any](), "auto_clear_missing": false,
         "realtime_watch": true, "keep_local": false, "network_mount": false, "custom_cover": false, "scrape_overrides": [String: Any](),
         "stats": ["item_count": 20, "file_count": 20, "total_size_bytes": 1, "unidentified_count": 0, "missing_count": 0, "ignored_count": 0],
         "scanning": false, "organizing": false, "created_at": "2027-01-02T06:19:27+00:00", "updated_at": "2027-01-02T06:19:27+00:00"]
    }

    private static func item(library: Int, _ index: Int) -> [String: Any] {
        ["media_item_id": library * 1000 + index, "kind": kind(library), "library_id": library, "source": "tmdb", "title": "片\(index)",
         "year": 2024, "primary_aspect": 0.6667, "file_count": 1, "total_size_bytes": 1, "seasons": [Int](), "episode_count": 0,
         "resolutions": [String](), "missing_count": 0, "missing_episode_count": 0, "added_at": "2027-01-02T06:19:27+00:00",
         "is_favorite": false, "probe_pending_count": 0]
    }

    private static func upNext(_ index: Int) -> [String: Any] {
        ["media_item_id": index, "library_id": 1, "kind": "movie", "title": "续播\(index)", "year": 2024, "poster_aspect": 0.6667,
         "genres": ["剧情"], "season_number": 0, "episode_number": 0, "unwatched_ahead_count": 0, "position_ms": 60000,
         "duration_ms": 6_000_000, "progress_percent": 1, "advanced": false, "last_played_at": "2027-01-02T06:19:27+00:00"]
    }

    private static var preferences: [String: Any] { [
        "language": "auto", "theme": "silver", "sidebar": ["transparency": 0.49, "brightness": -0.36, "depth": 28.0],
        "scrim": ["blur": 13.0, "dark": 0.69], "nav": ["order": [String]()], "home": ["rows": [Any]()],
        "poster_badges": ["rating": false, "year": false, "resolution": false, "format": false, "ended": false, "airing": false,
                          "chinese_subtitle": false, "progress": false, "unwatched": false, "hover_only": false, "min_rating": 0.0],
        "reels": ["use_clips": false],
    ] }
}
