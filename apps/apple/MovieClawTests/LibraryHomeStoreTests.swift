import Foundation
import Testing
@testable import MovieClaw

/// 首页数据缓存与失败重试（`LibraryHomeStore`）：
/// 单行条目或类型色块瞬时失败时，不能把已有数据清空成 `[]`，也不能提交 `rowsFingerprint`
/// 导致后续轮询永远跳过重拉。
@MainActor
@Suite(.serialized)
struct LibraryHomeStoreTests {
    @Test func failedRowFetchDoesNotLockFingerprintAndRetriesOnNextReload() async throws {
        let host = "home-store-retry-\(UUID().uuidString.prefix(8)).test"
        let owner = "http://\(host)|alice"
        defer {
            HomeStoreStubRegistry.shared.remove(host: host)
            PageSnapshots.remove(owner: owner)
        }

        let stub = HomeStoreStub(
            libraries: [makeLibrary(id: 1, itemCount: 2)],
            itemsResult: .failure(500)
        )
        let (api, session) = try makeAPI(host: host, stub: stub)
        defer { session.invalidateAndCancel() }

        let store = LibraryHomeStore.shared
        await store.reload(api: api, owner: owner)

        let rowKey = "lib:1:added_at:false:false:false"
        #expect(store.libraries?.count == 1)
        #expect(store.itemsByKey[rowKey] == nil)

        // 服务端恢复后，即使媒体库状态未变，下一次 reload 也必须重拉失败的行
        stub.itemsResult = .success([makeItem(id: 101, libraryId: 1, title: "盗梦空间")])
        await store.reload(api: api, owner: owner)

        #expect(store.itemsByKey[rowKey]?.map(\.mediaItemId) == [101])
        #expect(stub.itemsFetchCount >= 2)
    }

    @Test func transientRowFailurePreservesExistingItemsUntilRecovery() async throws {
        let host = "home-store-preserve-\(UUID().uuidString.prefix(8)).test"
        let owner = "http://\(host)|bob"
        defer {
            HomeStoreStubRegistry.shared.remove(host: host)
            PageSnapshots.remove(owner: owner)
        }

        let stub = HomeStoreStub(
            libraries: [makeLibrary(id: 1, itemCount: 1)],
            itemsResult: .success([makeItem(id: 201, libraryId: 1, title: "星际穿越")])
        )
        let (api, session) = try makeAPI(host: host, stub: stub)
        defer { session.invalidateAndCancel() }

        let store = LibraryHomeStore.shared
        await store.reload(api: api, owner: owner)

        let rowKey = "lib:1:added_at:false:false:false"
        #expect(store.itemsByKey[rowKey]?.map(\.mediaItemId) == [201])

        // 库计数变化触发重拉，但条目接口瞬时失败：必须保留原有条目，且不锁死新指纹
        stub.libraries = [makeLibrary(id: 1, itemCount: 2)]
        stub.itemsResult = .failure(503)
        await store.reload(api: api, owner: owner)

        #expect(store.itemsByKey[rowKey]?.map(\.mediaItemId) == [201])

        // 恢复后再次 reload（库状态不再变化）应拉到最新条目
        stub.itemsResult = .success([
            makeItem(id: 202, libraryId: 1, title: "奥本海默"),
            makeItem(id: 201, libraryId: 1, title: "星际穿越"),
        ])
        await store.reload(api: api, owner: owner)

        #expect(store.itemsByKey[rowKey]?.map(\.mediaItemId) == [202, 201])
    }

    private func makeAPI(host: String, stub: HomeStoreStub) throws -> (APIClient, URLSession) {
        HomeStoreStubRegistry.shared.install(host: host, stub: stub)
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [HomeStoreStubProtocol.self]
        let session = URLSession(configuration: configuration)
        let origin = try #require(URL(string: "http://\(host)"))
        return (APIClient(server: ServerAddress(origin: origin), session: session), session)
    }

    private func makeLibrary(id: Int, itemCount: Int) -> [String: Any] {
        [
            "id": id, "name": "电影", "kind": "movie", "source": "local",
            "capabilities": [
                "scraped": true, "episodic": false, "naming": true, "subscribable": true, "write_nfo": false,
                "default_aspect": 0.667, "jellyfin_collection": "movies", "playable": true,
            ],
            "generate_thumbnails": false, "extract_chapter_images": false, "detect_media_segments": false,
            "exclude_from_home": false, "auto_series_collections": false, "access_mode": "all", "admin_visible": true,
            "member_ids": [Int](), "viewer_access": true, "root_paths": [String](), "primary_root": NSNull(), "is_default": true,
            "match_rules": [[String: Any]](), "auto_clear_missing": false, "realtime_watch": false, "network_mount": false,
            "custom_cover": false, "scrape_overrides": [String: Any](),
            "stats": ["item_count": itemCount, "file_count": itemCount, "total_size_bytes": 0, "unidentified_count": 0, "missing_count": 0, "ignored_count": 0],
            "scanning": false, "scan_progress": NSNull(), "last_scan": NSNull(), "organizing": false, "organize_progress": NSNull(),
            "last_organize": NSNull(), "metadata_refresh": NSNull(), "chapter_job": NSNull(),
            "created_at": "2026-10-01T00:00:00", "updated_at": "2026-10-01T00:00:00",
        ]
    }

    private func makeItem(id: Int, libraryId: Int, title: String) -> [String: Any] {
        [
            "media_item_id": id, "kind": "movie", "library_id": libraryId, "source": "tmdb",
            "tmdb_id": id, "title": title, "year": 2024,
            "poster_url": NSNull(), "backdrop_url": NSNull(), "primary_aspect": 0.667,
            "release_date": NSNull(), "rating": NSNull(), "poster_blur": NSNull(), "primary_file_id": id,
            "file_count": 1, "total_size_bytes": 1000, "seasons": [Int](), "episode_count": 0,
            "resolutions": ["1080p"], "missing_count": 0, "air_status": NSNull(), "missing_episode_count": 0,
            "added_at": "2026-10-01T00:00:00", "is_favorite": false, "recent_addition": NSNull(),
            "inventory_summary": NSNull(), "probe_pending_count": 0, "dynamic_range": NSNull(),
            "has_atmos": NSNull(), "has_chinese_subtitle": NSNull(), "progress_percent": NSNull(), "unplayed_count": NSNull(),
        ]
    }
}

private nonisolated final class HomeStoreStub: @unchecked Sendable {
    enum ItemsResult {
        case success([[String: Any]])
        case failure(Int)
    }

    private let lock = NSLock()
    private var _libraries: [[String: Any]]
    private var _itemsResult: ItemsResult
    private var _itemsFetchCount = 0

    init(libraries: [[String: Any]], itemsResult: ItemsResult) {
        _libraries = libraries
        _itemsResult = itemsResult
    }

    var libraries: [[String: Any]] {
        get { lock.withLock { _libraries } }
        set { lock.withLock { _libraries = newValue } }
    }

    var itemsResult: ItemsResult {
        get { lock.withLock { _itemsResult } }
        set { lock.withLock { _itemsResult = newValue } }
    }

    var itemsFetchCount: Int {
        lock.withLock { _itemsFetchCount }
    }

    func response(for path: String) -> (Int, Data) {
        if path.hasSuffix("/ui/preferences") {
            return envelope([
                "language": NSNull(),
                "theme": "silver",
                "theme_desktop": NSNull(),
                "theme_mobile": NSNull(),
                "sidebar": ["transparency": 0.5, "brightness": 0.0, "depth": 1.0],
                "scrim": ["blur": 0.0, "dark": 0.5],
                "nav": ["order": [] as [String], "hidden": NSNull()],
                "home": ["rows": [] as [Any]],
                "poster_badges": NSNull(),
                "reels": NSNull(),
            ])
        }
        if path.hasSuffix("/libraries") {
            return envelope(libraries)
        }
        if path.hasSuffix("/collections") {
            return envelope([] as [Any])
        }
        if path.hasSuffix("/playback/up-next") {
            return envelope(["items": [] as [Any]])
        }
        if path.hasSuffix("/playback/favorites") {
            return envelope(["items": [] as [Any], "total": 0])
        }
        if path.contains("/libraries/kinds/") && path.hasSuffix("/genres") {
            return envelope([] as [Any])
        }
        if path.contains("/libraries/") && path.hasSuffix("/items") {
            let result = lock.withLock {
                _itemsFetchCount += 1
                return _itemsResult
            }
            switch result {
            case let .success(items): return envelope(items)
            case let .failure(status): return (status, Data(#"{"success":false,"error":"temporary failure"}"#.utf8))
            }
        }
        return (404, Data(#"{"success":false,"error":"not found"}"#.utf8))
    }

    private func envelope(_ data: Any) -> (Int, Data) {
        let json = try! JSONSerialization.data(withJSONObject: ["success": true, "data": data])
        return (200, json)
    }
}

private nonisolated final class HomeStoreStubRegistry: @unchecked Sendable {
    static let shared = HomeStoreStubRegistry()
    private let lock = NSLock()
    private var stubs: [String: HomeStoreStub] = [:]

    func install(host: String, stub: HomeStoreStub) { lock.withLock { stubs[host] = stub } }
    func remove(host: String) { lock.withLock { stubs[host] = nil } }
    func stub(for host: String?) -> HomeStoreStub? {
        guard let host else { return nil }
        return lock.withLock { stubs[host] }
    }
}

private nonisolated final class HomeStoreStubProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool {
        HomeStoreStubRegistry.shared.stub(for: request.url?.host) != nil
    }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let url = request.url, let stub = HomeStoreStubRegistry.shared.stub(for: url.host) else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let (status, body) = stub.response(for: url.path)
        let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
