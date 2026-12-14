import SwiftUI

/// 控制条上方弹出的菜单面板（音轨 / 字幕 / 设置共用），外观向 iOS 26 系统菜单看齐：
/// 一块常规液态玻璃、大圆角、行首对勾表示选中、行尾放图标，按下时整行浅色高亮。
/// 由 PlayerScreen 以「从按下的那颗按钮处缩放长出」的过渡呈现。
///
/// 对齐：标题、对勾、说明文字、样式编辑器的左缘同在一条线上（`MenuMetrics.edge`），
/// 各行的标题在对勾列之后另起一条线（`MenuMetrics.titleLeading`）。
struct PlayerMenuPanel<HeaderAccessory: View, Content: View>: View {
    let title: String
    @ViewBuilder let headerAccessory: HeaderAccessory
    @ViewBuilder let content: Content
    @Environment(\.playerMenuMaxHeight) private var maxHeight
    @State private var headerHeight: CGFloat = 0
    @State private var contentHeight: CGFloat = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Text(title)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.white.opacity(0.55))
                Spacer(minLength: 0)
                headerAccessory
            }
            .padding(.horizontal, MenuMetrics.edge)
            .padding(.top, 14)
            .padding(.bottom, 4)
            .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { headerHeight = $0 }
            // 内容短就贴合内容高度；超出「顶栏与底栏之间的空隙」才在面板里滚动，面板永远不压住顶栏
            ScrollView {
                rows.onGeometryChange(for: CGFloat.self) { $0.size.height } action: { contentHeight = $0 }
            }
            .scrollBounceBehavior(.basedOnSize)
            .frame(height: min(max(contentHeight, 1), max(MenuMetrics.rowHeight, maxHeight - headerHeight)))
        }
        .frame(width: MenuMetrics.width)
        .clipShape(.rect(cornerRadius: MenuMetrics.radius))
        .glassEffect(PlayerGlass.panel, in: .rect(cornerRadius: MenuMetrics.radius))
    }

    private var rows: some View {
        VStack(alignment: .leading, spacing: 0) { content }
            .padding(.bottom, 8)
    }
}

extension PlayerMenuPanel where HeaderAccessory == EmptyView {
    init(title: String, @ViewBuilder content: () -> Content) {
        self.init(title: title, headerAccessory: { EmptyView() }, content: content)
    }
}

/// 菜单行：行首固定一列放对勾（系统菜单的选中样式），标题下可带一行说明，行尾放标记与图标
struct PlayerMenuRow<Badge: View>: View {
    let title: String
    var hint: String?
    let active: Bool
    var systemImage: String?
    var identifier: String?
    @ViewBuilder var badge: Badge
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: MenuMetrics.checkGap) {
                // 对勾靠列的左缘放，左缘与面板标题对齐
                Image(systemName: "checkmark")
                    .font(.footnote.weight(.bold))
                    .frame(width: MenuMetrics.checkColumn, alignment: .leading)
                    .opacity(active ? 1 : 0)
                VStack(alignment: .leading, spacing: 1) {
                    Text(title).lineLimit(identifier?.hasPrefix("subtitle-") == true ? nil : 1)
                        .fixedSize(horizontal: false, vertical: true)
                    if let hint { Text(hint).font(.caption).foregroundStyle(.white.opacity(0.45)).lineLimit(2) }
                }
                Spacer(minLength: 6)
                badge
                if let systemImage { Image(systemName: systemImage).frame(width: 20) }
            }
            .font(.body)
            .foregroundStyle(.white)
            .padding(.horizontal, MenuMetrics.edge)
            .padding(.vertical, 10)
            // 单行的行也不低于系统最小触控高度
            .frame(minHeight: MenuMetrics.rowHeight)
            .contentShape(.rect)
        }
        .buttonStyle(MenuRowButtonStyle())
        .accessibilityIdentifier(identifier ?? "menu-\(title)")
        .accessibilityAddTraits(active ? .isSelected : [])
    }
}

extension PlayerMenuRow where Badge == EmptyView {
    init(title: String, hint: String? = nil, active: Bool, systemImage: String? = nil, identifier: String? = nil, action: @escaping () -> Void) {
        self.init(title: title, hint: hint, active: active, systemImage: systemImage, identifier: identifier, badge: { EmptyView() }, action: action)
    }
}

/// 菜单的尺寸：面板、行、对勾列与高亮块的几何关系
private enum MenuMetrics {
    static let width = PlayerLayout.menuWidth
    static let radius: CGFloat = 26
    /// 面板内容的左右边距：标题、对勾、说明、样式编辑器都贴这条线
    static let edge: CGFloat = 16
    /// 对勾列宽（对勾字形约 14pt）与它到标题的间距
    static let checkColumn: CGFloat = 16
    static let checkGap: CGFloat = 8
    /// 标题起点 = 边距 + 对勾列 + 间距；不可点的说明行（不可用字幕、空状态）也从这里起，和可点行的标题对齐
    static let titleLeading: CGFloat = edge + checkColumn + checkGap
    /// 行的最小高度 = 系统最小触控尺寸
    static let rowHeight: CGFloat = 44
    /// 按下高亮块离面板左右的距离；它的圆角 = 面板圆角 − 这段距离，贴到面板角上时与面板同心
    static let highlightInset: CGFloat = 6
}

extension EnvironmentValues {
    /// 菜单面板的最大高度：PlayerScreen 按「顶栏下缘到底栏按钮行上缘」的空隙算好注入，超高的菜单在面板里滚动
    var playerMenuMaxHeight: CGFloat {
        get { self[PlayerMenuMaxHeightKey.self] }
        set { self[PlayerMenuMaxHeightKey.self] = newValue }
    }
}

private struct PlayerMenuMaxHeightKey: EnvironmentKey {
    static let defaultValue: CGFloat = 400
}

/// 按下时整行浅色高亮（同系统菜单），高亮块左右内缩、圆角与面板同心，松手即恢复
private struct MenuRowButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background {
                RoundedRectangle(cornerRadius: MenuMetrics.radius - MenuMetrics.highlightInset, style: .continuous)
                    .fill(.white.opacity(0.14))
                    .padding(.horizontal, MenuMetrics.highlightInset)
                    .opacity(configuration.isPressed ? 1 : 0)
            }
    }
}

/// 分节线：系统菜单的分节是一道较粗的暗缝，而不是细线
private struct MenuDivider: View {
    var body: some View {
        Rectangle().fill(.black.opacity(0.25)).frame(height: 6).padding(.vertical, 4)
    }
}

private struct MenuNote: View {
    let text: String
    var body: some View {
        Text(text)
            .font(.caption)
            .foregroundStyle(.white.opacity(0.5))
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, MenuMetrics.edge)
            .padding(.top, 8)
    }
}

// MARK: - 音轨

struct AudioMenu: View {
    let controller: PlaybackController
    let close: () -> Void

    var body: some View {
        PlayerMenuPanel(title: String(localized: .playerControlsAudio)) {
            ForEach(controller.audioOptions) { option in
                if let reason = option.unavailableReason {
                    // 放不了的轨置灰并写明原因（样式同字幕菜单的「不可用」）
                    VStack(alignment: .leading, spacing: 2) {
                        Text(option.label).lineLimit(1)
                        Text(reason).font(.caption)
                    }
                    .font(.subheadline)
                    .foregroundStyle(.white.opacity(0.35))
                    .padding(.leading, MenuMetrics.titleLeading)
                    .padding(.trailing, MenuMetrics.edge)
                    .padding(.vertical, 6)
                } else {
                    PlayerMenuRow(
                        title: option.label,
                        active: option.ref == controller.currentAudio || (controller.currentAudio == nil && option.isDefault)
                    ) {
                        controller.selectAudio(option.ref)
                        close()
                    }
                }
            }
            if controller.audioSwitchRestarts {
                MenuDivider()
                MenuNote(text: String(localized: .playerSubtitlesAudioRestartHint))
            }
        }
    }
}

// MARK: - 字幕

struct SubtitleMenu: View {
    let controller: PlaybackController
    let close: () -> Void

    var body: some View {
        PlayerMenuPanel(title: String(localized: .playerControlsSubtitles), headerAccessory: {
            refreshAccessory
        }) {
            if let feedback = controller.subtitleRefreshFeedback {
                Text(feedbackText(feedback))
                    .font(.caption)
                    .foregroundStyle(feedbackColor(feedback))
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, MenuMetrics.edge)
                    .padding(.top, 2)
                    .padding(.bottom, 4)
                    .accessibilityIdentifier("subtitle-refresh-status")
            }
            // 选完即关：换轨是一次决定，不是连续调节；要调样式的重新打开菜单（同 Web）
            PlayerMenuRow(title: String(localized: .commonOff), active: controller.selectedSubtitle == nil, identifier: "subtitle-off") {
                controller.selectSubtitle(nil)
                close()
            }
            ForEach(controller.subtitles.options) { option in
                PlayerMenuRow(title: option.displayTitle, hint: option.detail, active: controller.selectedSubtitle == option.ref, identifier: "subtitle-\(option.ref)", badge: {
                    if option.isAI { AIChip() }
                }) {
                    controller.selectSubtitle(option.ref)
                    close()
                }
            }
            ForEach(controller.subtitles.unavailable) { item in
                VStack(alignment: .leading, spacing: 2) {
                    Text(item.label).fixedSize(horizontal: false, vertical: true)
                    Text(item.reason).font(.caption)
                }
                .font(.subheadline)
                .foregroundStyle(.white.opacity(0.35))
                .padding(.leading, MenuMetrics.titleLeading)
                .padding(.trailing, MenuMetrics.edge)
                .padding(.vertical, 6)
            }
            if controller.subtitles.options.isEmpty, controller.subtitles.unavailable.isEmpty {
                Text(String(localized: .playerSubtitlesEmpty))
                    .font(.subheadline)
                    .foregroundStyle(.white.opacity(0.45))
                    .padding(.leading, MenuMetrics.titleLeading)
                    .padding(.trailing, MenuMetrics.edge)
                    .padding(.vertical, 8)
            }
            if controller.graphicSubtitlesBurnIn, controller.subtitles.options.contains(where: { $0.kind == "pgs" }) {
                // 用户点之前就该知道代价：系统播放器（放服务端流时）渲染不了图形字幕，要转码压制进画面
                MenuDivider()
                MenuNote(text: String(localized: .playerSubtitlesBitmapHint))
            }
            if controller.selectedSubtitle != nil {
                MenuDivider()
                SubtitleStyleEditor(controller: controller)
            }
        }
        .onAppear { controller.subtitleMenuOpened() }
    }

    @ViewBuilder
    private var refreshAccessory: some View {
        if controller.isRefreshingLocalSubtitles {
            ProgressView()
                .controlSize(.mini)
                .tint(.white.opacity(0.65))
                .frame(width: 24, height: 24)
                .accessibilityIdentifier("subtitle-refresh-progress")
                .accessibilityLabel(String(localized: .playerSubtitlesRefreshing))
        } else if controller.canRefreshLocalSubtitles {
            Button {
                controller.refreshLocalSubtitlesManually()
            } label: {
                Image(systemName: "arrow.clockwise")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.white.opacity(0.65))
                    .frame(width: 24, height: 24)
                    // 视觉上与面板标题保持克制，触控热区扩大到 44pt
                    .contentShape(Rectangle().inset(by: -10))
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("subtitle-refresh")
            .accessibilityLabel(String(localized: .playerSubtitlesRefresh))
        }
    }

    private func feedbackText(_ feedback: PlaybackController.SubtitleRefreshFeedback) -> String {
        switch feedback {
        case let .updated(downloads) where downloads > 0:
            String(localized: .playerSubtitlesRefreshedCount(downloads))
        case .updated:
            String(localized: .playerSubtitlesRefreshed)
        case .upToDate:
            String(localized: .playerSubtitlesUpToDate)
        case .failed:
            String(localized: .playerSubtitlesRefreshFailed)
        }
    }

    private func feedbackColor(_ feedback: PlaybackController.SubtitleRefreshFeedback) -> Color {
        switch feedback {
        case .updated: .white.opacity(0.75)
        case .upToDate: .white.opacity(0.55)
        case .failed: Theme.warning
        }
    }
}

/// 字幕样式：时间轴 ±0.1 秒（夹 ±30 秒）、字号、位置、背景——存本机
private struct SubtitleStyleEditor: View {
    let controller: PlaybackController

    var body: some View {
        let style = controller.subtitleStyle
        // 行距 12：32pt 的步进键各向外扩 6pt 成 44pt 触控区，上下两行正好首尾相接、互不抢点
        VStack(spacing: 12) {
            StepRow(id: "subtitle-时间轴-value", label: String(localized: .playerSubtitlesOffset), value: String(localized: .playerSubtitlesSignedOffset(style.offsetSeconds > 0 ? "+" : "", style.offsetSeconds))) { // i18n-ignore: UI test identifier
                controller.subtitleStyle.offsetSeconds = SubtitleStyle.clampOffset(style.offsetSeconds - SubtitleStyle.offsetStep)
            } plus: {
                controller.subtitleStyle.offsetSeconds = SubtitleStyle.clampOffset(style.offsetSeconds + SubtitleStyle.offsetStep)
            }
            StepRow(id: "subtitle-字号-value", label: String(localized: .playerSubtitlesFontSize), value: String(format: "%.1f", style.fontScale)) { // i18n-ignore: UI test identifier
                controller.subtitleStyle.fontScale = max(2, style.fontScale - 0.4)
            } plus: {
                controller.subtitleStyle.fontScale = min(10, style.fontScale + 0.4)
            }
            StepRow(id: "subtitle-位置-value", label: String(localized: .playerSubtitlesPosition), value: "\(Int(style.bottomPercent))%") { // i18n-ignore: UI test identifier
                controller.subtitleStyle.bottomPercent = max(0, style.bottomPercent - 2)
            } plus: {
                controller.subtitleStyle.bottomPercent = min(40, style.bottomPercent + 2)
            }
            HStack(spacing: 8) {
                StyleToggle(title: String(localized: .playerSubtitlesBackground), on: style.background) { controller.subtitleStyle.background.toggle() }
                Spacer()
            }
            .padding(.horizontal, MenuMetrics.edge)
        }
        .padding(.top, 4)
    }
}

private struct StepRow: View {
    let id: String
    let label: String
    let value: String
    let minus: () -> Void
    let plus: () -> Void

    var body: some View {
        HStack {
            Text(label).foregroundStyle(.white.opacity(0.65))
            Spacer()
            StepButton(symbol: "minus", label: String(localized: .playerSubtitlesDecrease(label)), action: minus)
            Text(value)
                .monospacedDigit()
                .foregroundStyle(.white.opacity(0.9))
                .frame(width: 72)
                .accessibilityIdentifier(id)
            StepButton(symbol: "plus", label: String(localized: .playerSubtitlesIncrease(label)), action: plus)
        }
        .font(.subheadline)
        .padding(.horizontal, MenuMetrics.edge)
    }
}

private struct StepButton: View {
    let symbol: String
    let label: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.caption.weight(.bold))
                .frame(width: 32, height: 32)
                .background(.white.opacity(0.14), in: .circle)
                .foregroundStyle(.white)
                .contentShape(Rectangle().inset(by: -6))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
    }
}

private struct StyleToggle: View {
    let title: String
    let on: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.caption.weight(.medium))
                .padding(.horizontal, 16)
                .frame(height: 36)
                .foregroundStyle(on ? .black : .white.opacity(0.75))
                .background(on ? Theme.accentStrong : .white.opacity(0.14), in: .capsule)
                // 看得见的胶囊 36pt，上下各扩 4pt 凑满 44pt 触控高度
                .contentShape(Capsule().inset(by: -4))
        }
        .buttonStyle(.plain)
    }
}

/// 「AI 生成」标记：AI 字幕的译文与时间轴都可能有偏差，用户有权在选中之前就知道
struct AIChip: View {
    var body: some View {
        Label(String(localized: .playerSubtitlesAi), systemImage: "sparkles")
            .font(.system(size: 10, weight: .semibold))
            .labelStyle(.titleAndIcon)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .foregroundStyle(.white)
            .background(LinearGradient(colors: [.purple, .blue], startPoint: .leading, endPoint: .trailing), in: .capsule)
    }
}
