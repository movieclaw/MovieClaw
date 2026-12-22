import SwiftUI

/// 「我的 → 设置」页签的内容：语言、设备、通知、关于，直接铺在「我的」的列表里（只有几项，不再单独一页）。
/// 服务器的配置在网页端管理，App 不提供
struct SettingsSections: View {
    @Environment(AppModel.self) private var model
    @ScaledMetric(relativeTo: .body) private var iconSize: CGFloat = 18
    @ScaledMetric(relativeTo: .body) private var iconColumn: CGFloat = 28

    var body: some View {
        Group {
            Section {
                // 用列表默认的按钮样式：整行都能点（.plain 时中间空白处点不动）
                AppLanguageSettings()
                    .tint(Theme.text)
                ForEach(SettingsSection.listed) { section in
                    NavigationLink(value: AppRoute.settingsSection(section)) {
                        label(section.title, systemImage: section.systemImage)
                    }
                    .accessibilityIdentifier("settings-\(section.rawValue)")
                }
                // 版本、开源许可与数据来源声明（上架必需，人人可见）：低频，放在最底部
                NavigationLink {
                    AboutView()
                } label: {
                    label(String(localized: .settingsIndexAbout), systemImage: "info.circle")
                }
                .accessibilityIdentifier("settings-about")
            }
            Section {
                VStack(alignment: .leading, spacing: 12) {
                    Text(.settingsAppearanceSystemHint)
                    // 演示里没有「自己的服务器」，不提地址
                    if let server = model.server, !model.isDemo {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(String(localized: .navMoreCurrentServerValue(server.hostLabel)))
                                .textSelection(.enabled)
                                .accessibilityIdentifier("more-server-address")
                            ServerRouteLabel(server: server)
                        }
                    }
                }
                .font(.footnote)
                .foregroundStyle(Theme.textMuted)
                .fixedSize(horizontal: false, vertical: true)
            }
        }
        .foregroundStyle(Theme.text)
        .listRowInsets(EdgeInsets(top: 8, leading: 20, bottom: 8, trailing: 20))
        .listRowSeparator(.hidden)
        .listSectionSeparator(.hidden)
        .listRowBackground(Color.clear)
    }

    private func label(_ title: String, systemImage: String) -> some View {
        Label {
            Text(title)
        } icon: {
            Image(systemName: systemImage)
                .resizable()
                .scaledToFit()
                .frame(width: iconColumn, height: iconSize)
        }
    }
}
