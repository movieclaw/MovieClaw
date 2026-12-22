import SwiftUI

/// 设置分区 → 分区页面的派发。成员打开管理员分区时改为显示「个人信息」
/// （路由层 Router.guarded 已先改道，这里兜住直接构造本页的情况）。
struct SettingsSectionView: View {
    let section: SettingsSection
    @Environment(\.permissions) private var permissions

    var body: some View {
        let effective = permissions.isAdmin || section.memberVisible ? section : .profile
        Group {
            switch effective {
            case .profile: ProfileSettingsView()
            case .devices: DevicesSettingsView()
            case .notifications: NotificationSettingsView()
            case .cloud: CloudSettingsView()
            }
        }
        .navigationTitle(effective.title)
        .navigationBarTitleDisplayMode(.inline)
    }
}
