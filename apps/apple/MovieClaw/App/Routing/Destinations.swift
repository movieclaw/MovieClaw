import SwiftUI

/// 路由 → 页面的唯一映射表。
///
/// 每个页面类型的名字和入参在这里固定下来，各模块在自己的目录里实现同名 View；
/// 这样并行开发的模块之间不需要改同一个文件。
///
/// 返回类型擦除成 AnyView：写成 `some View` 时，返回类型是把三十来个页面层层套进 `_ConditionalContent`
/// 的一个巨型泛型，每个页签的导航栈第一次建起来（冷启动落地页就在其中）都要为它实例化类型元数据、
/// 逐个做协议一致性检查——等于启动时把全部页面的类型过一遍。擦除后各页面只在真正打开时才实例化
extension AppRoute {
    var destination: AnyView {
        AnyView(page)
    }

    @ViewBuilder
    private var page: some View {
        switch self {
        // 发现
        case let .discover(kind): OfflineGate { DiscoverView(kind: kind) }
        case let .discoverCollection(kind, collectionId): DiscoverCollectionView(kind: kind, collectionId: collectionId)
        case let .mediaDetail(titleRef): OfflineGate { MediaDetailView(titleRef: titleRef) }
        case let .person(tmdbId): PersonDetailView(tmdbId: tmdbId)
        case let .discoveredPerson(tmdbId): DiscoveredPersonView(tmdbId: tmdbId)
        // 媒体库
        case .libraryHome: LibraryHomeView()
        // Router 把它改成弹出表单（AppSheet.customizeHome），不会真的压栈到这里；页面自带导航栈，所以不能压栈
        case .libraryCustomize: LibraryCustomizeView()
        case .favorites: FavoritesView()
        case .allCollections: AllCollectionsView()
        case let .collection(libraryId, collectionId): CollectionDetailView(libraryId: libraryId, collectionId: collectionId)
        case let .homeRow(row):
            switch row.kind {
            case let .library(library, _, _, _, _, _):
                LibraryDetailView(libraryId: library.id, homeRow: row)
            case let .mediaKind(kind, _, _, _, _, _, _):
                LibraryKindWallView(kind: kind, homeRow: row)
            default: EmptyView()
            }
        case let .library(id, view, pending, actor):
            LibraryDetailView(libraryId: id, initialView: view.flatMap(LibraryDetailView.WallView.init(rawValue:)) ?? .items, openPending: pending, actor: actor)
        case let .libraryKind(kind, genre): LibraryKindWallView(kind: kind, genre: genre)
        case let .libraryItem(libraryId, itemId, season, episode):
            LibraryItemDetailView(libraryId: libraryId, itemId: itemId, season: season, episode: episode)
        case let .libraryManage(create, tab, item): LibraryManageView(openCreate: create, initialTab: tab, initialItemId: item)
        case .reels: ReelsView()
        // 搜索
        case let .search(query): OfflineGate { LibrarySearchView(query: query) }
        // 活动
        case .activity: ActivityView()
        case let .activityPage(page): ActivityPageView(page: page)
        // AI 会话
        case .newSession: OfflineGate { AgentNewSessionView() }
        case let .session(id): OfflineGate { AgentConversationView(sessionId: id) }
        // 我的 / 设置
        case .my, .settings: MorePage()
        case .offlineStorage: OfflineStorageView()
        case let .settingsSection(section): OfflineGate { SettingsSectionView(section: section) }
        // Router 把它改成全屏呈现，不会真的压栈；这里只为穷举
        case let .deviceApproval(code, scannedHost): DeviceApprovalFlow(launch: DeviceApprovalLaunch(code: code, host: scannedHost))
        // 分享
        case let .share(slug): SharePageView(slug: slug)
        }
    }
}

extension AppSheet {
    @ViewBuilder
    var content: some View {
        switch self {
        case .accountSwitcher: AccountSwitcherSheet()
        case .customizeHome: LibraryCustomizeView()
        }
    }
}
