import SwiftUI

/// 权限快照（同 Web `lib/permissions.ts`）：客户端据此裁剪入口，安全边界仍在后端 403。
struct Permissions: Equatable {
    var isAdmin: Bool
    /// 下载影片到设备（docs/design/offline-download.md §9）：旧服务器没有这个字段 = 不支持离线下载，入口不出现
    var canDownloadVideo: Bool
    /// 服务器支持媒体库版 App（只查媒体库的助手、只发媒体库相关的通知）；旧服务器没有这个字段 = 不支持，
    /// 助手和通知设置都换成「升级服务器」的说明
    var serverSupportsLibraryApp: Bool
    var canUseAssistant: Bool { isAdmin && serverSupportsLibraryApp }
    var canManageLibraries: Bool { isAdmin }

    init(session: API.SessionView) {
        isAdmin = session.role == "admin"
        canDownloadVideo = session.capabilities.allowVideoDownload == true
        serverSupportsLibraryApp = session.capabilities.libraryAssistant == true
    }

    static let none = Permissions()
    private init() {
        isAdmin = false
        canDownloadVideo = false
        serverSupportsLibraryApp = false
    }
}

extension API.SessionView {
    var roleLabel: String { role == "admin" ? String(localized: .authRoleSuperAdmin) : String(localized: .authRoleMember) }

    /// 头像徽标字：中文取首字，拉丁字母取前两位大写（同 Web initialsOf）
    var initials: String {
        let name = nickname.trimmingCharacters(in: .whitespaces)
        guard let first = name.first else { return "?" }
        if first.unicodeScalars.first.map({ (0x4E00 ... 0x9FFF).contains($0.value) }) == true {
            return String(first)
        }
        return String(name.prefix(2)).uppercased()
    }
}

private struct PermissionsKey: EnvironmentKey {
    static let defaultValue = Permissions.none
}

extension EnvironmentValues {
    /// 当前账号权限；由 MainTabView 注入
    var permissions: Permissions {
        get { self[PermissionsKey.self] }
        set { self[PermissionsKey.self] = newValue }
    }
}
