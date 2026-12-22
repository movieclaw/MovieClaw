import Foundation

/// 路由级的权限判断（`Router.guarded` 用）。依赖 iPhone 的路由表，所以放在 iPhone 界面层；
/// `Permissions` 本身在 Shared/，Apple TV 版按自己的入口另行裁剪（docs/design/tvos-app.md §3）。
extension Permissions {
    /// 同 Web `accessiblePathFor`：成员进不了的页面落回媒体库
    func allows(_ route: AppRoute) -> Bool {
        switch route {
        case .newSession, .session: canUseAssistant
        case .activity, .activityPage: isAdmin
        case let .settingsSection(section): isAdmin || section.memberVisible
        case .libraryManage: isAdmin
        default: true
        }
    }
}
