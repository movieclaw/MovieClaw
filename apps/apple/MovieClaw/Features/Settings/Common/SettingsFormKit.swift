import SwiftUI
import UIKit

// 设置分区共用的小组件（概览 / 个人信息 / 外观 / 成员 / 设备 / 播放 / AI 设定 / 更新与维护 / 网络 / 日志）。
//
// 设计取向：设置页一律用系统分组列表（insetGrouped List）承载——它自带液态玻璃分组底、
// 行分隔与键盘避让，信息与操作逐条对应 Web 的 `css-glass` 字段组；这里只补 Web 有而系统
// 列表没有的几样东西：提示条、ⓘ 说明气泡、复制按钮、状态点、胶囊页签。
// 类型名统一带 `Settings` 前缀，避免与其它模块的同名小组件冲突。

// MARK: - 提示条

// MARK: - ⓘ 说明气泡

// MARK: - 复制

// MARK: - 状态点

// MARK: - 胶囊页签

// MARK: - 行

/// 标题 + 说明的两行文字（Web 各分区「text-body + text-caption」的行头）
struct SettingsRowText: View {
    let title: String
    var detail: String?
    var detailColor: Color = Theme.textFaint

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).foregroundStyle(Theme.text)
            if let detail, !detail.isEmpty {
                Text(detail)
                    .font(.caption)
                    .foregroundStyle(detailColor)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

/// 列表里的「加载中…」一行（分区内某一块数据还没回来时）
struct SettingsLoadingRow: View {
    var text = String(localized: .commonLoadingProgress)

    var body: some View {
        HStack(spacing: 10) {
            ProgressView()
            Text(text).font(.subheadline).foregroundStyle(Theme.textMuted)
        }
    }
}

// MARK: - 时间口径

enum SettingsTime {
    /// 设备分区的相对时间口径（Web lib/devices-display.ts relativeTime）：分钟粒度、宁粗勿假
    static func deviceRelative(_ raw: String?, now: Date = .now) -> String {
        guard let raw else { return String(localized: .settingsDevicesLabelsNever) }
        guard let date = Formatters.date(raw) else { return String(localized: .settingsDevicesLabelsUnknownTime) }
        let minutes = Int(now.timeIntervalSince(date) / 60)
        if minutes < 1 { return String(localized: .settingsDevicesLabelsJustNow) }
        if minutes < 60 { return String(localized: .settingsDevicesLabelsMinutes(minutes)) }
        let hours = minutes / 60
        if hours < 24 { return String(localized: .settingsDevicesLabelsHours(hours)) }
        return String(localized: .settingsDevicesLabelsDays(hours / 24))
    }

    /// 最近 5 分钟内用过算在线（Web isLive）
    static func isLive(_ raw: String?, now: Date = .now) -> Bool {
        guard let date = Formatters.date(raw) else { return false }
        return now.timeIntervalSince(date) < 5 * 60
    }
}

// MARK: - 主按钮

extension View {
    /// 设置页的主操作按钮：液态玻璃强调样式 + 深色字。
    /// 全局 tint 是冷银（近白），直接用 `.glassProminent` 会白底白字看不清。
    func settingsProminentButton() -> some View {
        buttonStyle(.glassProminent)
            .tint(Theme.accentStrong)
            .foregroundStyle(Color.black.opacity(0.85))
    }
}
