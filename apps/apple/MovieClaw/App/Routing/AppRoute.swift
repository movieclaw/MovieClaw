import SwiftUI

/// App 内所有可压栈的页面，与 Web 路由一一对应（见 docs/design/ios-app/parity-inventory.md）。
///
/// 设计要点：
/// - 路由是**纯数据**（Hashable），放进 NavigationStack 的 path；页面由 `AppRoute.destination` 统一映射，
///   各模块只实现自己的 View，不改这里的枚举——并行开发时互不冲突；
/// - `init?(webPath:)` 能把后端/网页里的站内链接（通知跳转、AI 卡片里的链接）
///   解析成原生路由，避免到处手拼；
/// - 标签页根页面（发现、媒体库首页、活动、更多）不作为路由压栈，由 MainTabView 直接承载；
///   但它们也有对应 case，便于从别处「切到某个标签并定位」。
enum AppRoute: Hashable {
    // MARK: 发现
    /// /discover/{movie|tv}（标签根）
    case discover(kind: String = "movie")
    /// /discover/{type}/collections/tmdb/{collectionId}
    case discoverCollection(kind: String, collectionId: String)
    /// /media/{type}/{id}；titleRef 形如 `tmdb:movie:123`
    case mediaDetail(titleRef: String)
    /// /people/{id}：库内影人
    case person(tmdbId: Int)
    /// /discover/people/{id}：TMDB 影人
    case discoveredPerson(tmdbId: Int)

    // MARK: 媒体库
    /// /library（标签根）
    case libraryHome
    case libraryCustomize
    case homeRow(HomeRows.Row)
    case favorites
    case allCollections
    /// /library/{id}/c/{cid} 或 /library/c/{cid}
    case collection(libraryId: Int?, collectionId: Int)
    /// /library/{id}?view=collections&pending=1：view 为合集视图，pending 为进页即开待处理抽屉；
    /// /library/{id}?actor=姓名：进页即按这位演员筛好（本地/NFO 库的演员卡没有影人页，点下去落到这里）
    case library(id: Int, view: String? = nil, pending: Bool = false, actor: String? = nil)
    /// /library/kind/{movie|tv|video}?g={TMDB genre id}：按类型的跨库海报墙（首页「全部电影」行的查看全部）；
    /// 带 genre 是首页「按类型找电影 / 剧集」色块的落点，墙按这个 TMDB 类型筛好
    case libraryKind(kind: String, genre: Int? = nil)
    /// /library/{id}/item/{mediaItemId}?season=&episode=
    case libraryItem(libraryId: Int, itemId: Int, season: Int? = nil, episode: Int? = nil)
    /// /library/manage?create=1&tab=duplicates&item={mediaItemId}
    case libraryManage(create: Bool = false, tab: String? = nil, item: Int? = nil)
    /// /library/reels：片段（上下滑动看片段，docs/design/reels.md）。App 独有，网页暂时没有
    case reels

    // MARK: 搜索
    /// /search?q=：搜媒体库，边输边出结果；各标签根页右上角的放大镜压栈打开
    case search(query: String = "")

    // MARK: 活动（管理员）
    /// /activity?view=（标签根）：view 点名二级页（plays / stats / history / active）时，总览会接着压栈打开它
    case activity(view: String? = nil)
    /// 活动页的二级页（进行中全部 / 已结束 / 最近播放 / 观看统计），从总览分组标题的「查看全部」压栈
    case activityPage(ActivityPage)

    // MARK: AI 会话（管理员）
    case newSession
    case session(id: String)

    // MARK: 我的 / 设置
    case my
    /// /my/downloads：下载（「我的」里的入口与页面都叫「下载」；docs/design/offline-download.md §8）
    case offlineStorage
    /// /settings：「我的」的「设置」页签（标签根）
    case settings
    /// /settings/{section}
    case settingsSection(SettingsSection)
    /// /activate?code=…：批准设备登录（独立页，「我的」页右上角扫码直达）。
    /// scannedHost 是扫到的二维码里的服务器，查不到请求时用来提示「设备连的可能是另一台服务器」
    case deviceApproval(code: String? = nil, scannedHost: String? = nil)

    // MARK: 分享（访客页）
    case share(slug: String)
}

/// 设置分区：只有账号、设备与通知。服务器的配置在网页端管理，App 不提供
enum SettingsSection: String, CaseIterable, Hashable, Identifiable {
    case profile, devices, notifications, cloud

    var id: String { rawValue }

    var title: String {
        switch self {
        case .profile: String(localized: .settingsProfileTitle)
        case .devices: String(localized: .settingsDevicesTitle)
        case .notifications: String(localized: .settingsNotificationsTitle)
        case .cloud: String(localized: .settingsCloudTitle)
        }
    }

    var systemImage: String {
        switch self {
        case .profile: "person.crop.circle"
        case .devices: "laptopcomputer.and.iphone"
        case .notifications: "bell.badge"
        case .cloud: "cloud"
        }
    }

    /// 推送账号连的是整台服务器，仅管理员可见；其余人人可用
    var memberVisible: Bool { self != .cloud }

    /// 「设置」页签列出的分区。「个人信息」的入口是「我的」页头像卡，「推送账号」的入口在通知页，都不重复列
    static let listed: [SettingsSection] = [.devices, .notifications]
}

// MARK: - 站内链接解析

extension AppRoute {
    /// 把 Web 站内路径（可带查询串）解析成原生路由。无法识别返回 nil。
    /// 只认 App 有的页面；网页独有的页面（服务器设置等）一律返回 nil，由调用方忽略。
    init?(webPath raw: String) {
        guard let components = URLComponents(string: raw.hasPrefix("/") ? raw : "/\(raw)") else { return nil }
        let parts = components.path.split(separator: "/").map(String.init)
        var query: [String: String] = [:]
        for item in components.queryItems ?? [] { query[item.name] = item.value ?? "" }
        func int(_ s: String?) -> Int? { s.flatMap { Int($0) } }

        switch parts.first {
        case nil:
            self = .libraryHome
        case "discover":
            if parts.count >= 3, parts[1] == "people", let id = int(parts[2]) {
                self = .discoveredPerson(tmdbId: id)
            } else if parts.count >= 5, parts[2] == "collections" {
                guard parts[3] == "tmdb" else { return nil }
                self = .discoverCollection(kind: parts[1], collectionId: parts[4])
            } else {
                let kind = parts.count > 1 ? parts[1] : "movie"
                // 筛选参数随类型一起带过去（「地址即状态」，见 DiscoverViewpoint）
                if let q = components.percentEncodedQuery, !q.isEmpty {
                    self = .discover(kind: "\(kind)?\(q)")
                } else {
                    self = .discover(kind: kind)
                }
            }
        case "media":
            guard parts.count >= 3, ["movie", "tv"].contains(parts[1]) else { return nil }
            self = .mediaDetail(titleRef: "tmdb:\(parts[1]):\(parts[2])")
        case "people":
            guard parts.count >= 2, let id = int(parts[1]) else { return nil }
            self = .person(tmdbId: id)
        case "library":
            if parts.count == 1 { self = .libraryHome; return }
            switch parts[1] {
            case "customize": self = .libraryCustomize
            case "favorites": self = .favorites
            case "reels": self = .reels
            case "collections": self = .allCollections
            case "kind":
                guard parts.count >= 3, HomeRows.mediaKinds.contains(parts[2]) else { return nil }
                self = .libraryKind(kind: parts[2], genre: int(query["g"]))
            case "manage": self = .libraryManage(create: query["create"] == "1", tab: query["tab"], item: int(query["item"]))
            case "c":
                guard parts.count >= 3, let cid = int(parts[2]) else { return nil }
                self = .collection(libraryId: nil, collectionId: cid)
            default:
                guard let lib = int(parts[1]) else { return nil }
                if parts.count >= 4, parts[2] == "item", let item = int(parts[3]) {
                    self = .libraryItem(libraryId: lib, itemId: item, season: int(query["season"]), episode: int(query["episode"]))
                } else if parts.count >= 4, parts[2] == "c", let cid = int(parts[3]) {
                    self = .collection(libraryId: lib, collectionId: cid)
                } else {
                    self = .library(id: lib, view: query["view"], pending: query["pending"] == "1",
                                    actor: LibraryFilter.normalizedActor(query["actor"]))
                }
            }
        case "search":
            // App 里只搜媒体库
            guard query["tab"] == "library" else { return nil }
            self = .search(query: query["q"] ?? "")
        case "activity", "tasks":
            self = .activity(view: query["view"])
        case "new":
            self = .newSession
        case "sessions":
            guard parts.count >= 2 else { return nil }
            self = .session(id: parts[1])
        case "my":
            self = parts.count >= 2 && parts[1] == "downloads" ? .offlineStorage : .my
        case "activate":
            self = .deviceApproval(code: query["code"])
        case "settings":
            guard parts.count >= 2 else { self = .settings; return }
            switch parts[1] {
            // 旧版服务端发给设备的批准链接：批准已独立成 /activate
            case "devices" where !(query["code"] ?? "").isEmpty: self = .deviceApproval(code: query["code"])
            default:
                guard let section = SettingsSection(rawValue: parts[1]) else { return nil }
                self = .settingsSection(section)
            }
        case "s":
            guard parts.count >= 2 else { return nil }
            self = .share(slug: parts[1])
        default:
            return nil
        }
    }

    /// 该路由归属的标签页（切标签定位用）
    /// nil = 不属于任何标签（搜索、AI 会话、分享等），在当前标签打开
    var tab: MainTab? {
        switch self {
        case .discover, .discoverCollection, .mediaDetail, .person, .discoveredPerson: .discover
        case .libraryHome, .libraryCustomize, .homeRow, .favorites, .allCollections, .collection, .library, .libraryKind, .libraryItem, .libraryManage, .reels: .library
        case .activity, .activityPage: .activity
        case .my, .offlineStorage, .settings, .settingsSection: .more
        case .search, .newSession, .session, .deviceApproval, .share: nil
        }
    }
}
