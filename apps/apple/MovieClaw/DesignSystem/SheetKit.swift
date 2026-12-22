import SwiftUI

// 表单弹层的通用积木：骨架、贴合高度、提示行。

// MARK: - 弹层骨架

/// 表单弹层骨架（iOS 26 原生形态）：导航栏左上 ✕ 关闭、右上 ✓ 确认，正文是原生分组列表（`Form`），
/// 调用方往 `content` 里直接放 `Section`。
///
/// 为什么这样搭：
/// - 不自设弹层背景：系统只在半高 / 自定义高度时给弹层悬浮的液态玻璃材质，自设 `presentationBackground` 会把它盖掉；
/// - 高度贴合内容（`SheetFittedDetents`）：弹层大多只是确认一两项，内容多高弹层就开多高，上拉仍可到全高；
/// - 确认放右上角 ✓（`role: .confirm`）而不是底部满宽大按钮：弹层停在半高时右上角离拇指并不远，也和系统日历、提醒事项一致；
///   破坏性动作（删除、清理）不放 ✓，由调用方在列表末尾放一组红色行按钮，与系统「删除」类操作同一形态。
struct SheetScaffold<Content: View>: View {
    let title: String
    /// 顶部说明：一段不带底色的说明文字（替代 Web 弹层标题下的副标题）
    var subtitle: String?
    /// 关闭键的读屏名（界面上显示 ✕）
    var closeTitle = String(localized: .commonCancel)
    var onClose: (() -> Void)?
    /// 是否显示左上 ✕：结果页只留右上「完成」，两个键做同一件事反而让人犹豫
    var closable = true
    /// 右上角确认；nil = 只有关闭（纯展示或确认动作在列表行里）
    var confirm: SheetConfirm?
    /// 内容是否已加载好：加载中弹层停在半高，免得先缩成一条再涨回去
    var ready = true
    /// 直接开到全高（报告类长内容）
    var fullHeight = false
    @ViewBuilder let content: () -> Content
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                if let subtitle {
                    Section {
                        Text(subtitle)
                            .font(.subheadline)
                            .foregroundStyle(Theme.text.opacity(0.75))
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .sheetBareRow()
                }
                content()
            }
            .sheetFormStyle()
            .modifier(SheetFittedDetents(ready: ready, fullHeight: fullHeight))
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if closable {
                    ToolbarItem(placement: .cancellationAction) {
                        Button(closeTitle, systemImage: "xmark", role: .close) {
                            if let onClose { onClose() } else { dismiss() }
                        }
                        .accessibilityIdentifier("sheet-close")
                    }
                }
                if let confirm {
                    ToolbarItem(placement: .confirmationAction) {
                        if confirm.busy {
                            ProgressView().accessibilityLabel(confirm.title)
                        } else {
                            Button(confirm.title, systemImage: "checkmark", role: .confirm, action: confirm.action)
                                .discoverProminentButton()
                                .disabled(!confirm.enabled)
                                .accessibilityIdentifier(confirm.identifier ?? confirm.title)
                        }
                    }
                }
            }
        }
    }
}

/// 右上角确认键：界面上是 ✓，`title` 作读屏名；忙碌时换成转圈
struct SheetConfirm {
    let title: String
    var enabled = true
    var busy = false
    var identifier: String?
    let action: () -> Void
}

/// 弹层高度贴合表单内容：量出「内容 + 导航栏 + 底部安全区」的总高度作为自定义档位，另留全高档可上拉。
///
/// 两个实测过的坑：
/// - 要的高度超过弹层能开的最大值时系统虽会截断，但每次重设都会把列表往底部带（长表单停在最底下，顶部内容被滚出视野），
///   所以封顶到「窗口高度 − 顶部安全区」；
/// - 加载中内容很矮，贴合过去再随数据涨回来是两段动画，所以 `ready` 之前停在半高。
/// 用户已手动拉到全高时不再跟随内容变化去抢。
struct SheetFittedDetents: ViewModifier {
    var ready = true
    var fullHeight = false
    /// 导航弹窗由根表单提供尺寸，避免把子页的 ScrollView 当作根页面测量。
    var contentHeight: CGFloat?
    @State private var measured: CGFloat = 0
    @State private var fitHeight: CGFloat?
    @State private var detent: PresentationDetent = .medium
    @State private var previousDetent: PresentationDetent?

    private var fitDetent: PresentationDetent { fitHeight.map { .height($0) } ?? .medium }

    func body(content: Content) -> some View {
        Group {
            if contentHeight == nil {
                content.onScrollGeometryChange(for: CGFloat.self) { geometry in
                    geometry.contentSize.height + geometry.contentInsets.top + geometry.contentInsets.bottom
                } action: { _, height in
                    measured = height
                    fit()
                }
            } else {
                content
            }
        }
            .onChange(of: contentHeight, initial: true) { _, height in
                if let height {
                    measured = height
                    fit()
                }
            }
            .onChange(of: ready) { fit() }
            .onChange(of: fullHeight, initial: true) { _, full in
                if full {
                    previousDetent = detent
                    detent = .large
                } else if let previousDetent {
                    // 子页临时占满高度，返回时恢复原来的档位，不让简短的内容留下整屏空白。
                    detent = previousDetent == .large ? .large : fitDetent
                    self.previousDetent = nil
                    fit()
                }
            }
            .adaptiveDetents([fitDetent, .large], selection: $detent)
    }

    private func fit() {
        guard ready, !fullHeight else { return }
        let height = min(measured.rounded(.up), Self.maxSheetHeight)
        guard height > 0, height != fitHeight else { return }
        let following = detent != .large
        fitHeight = height
        if following { detent = .height(height) }
    }

    /// 弹层能开的最大高度 = 窗口高度 − 顶部安全区（iPhone Air 实测 912 − 68 = 844）
    private static var maxSheetHeight: CGFloat {
        let window = UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.keyWindow }.first
        guard let window else { return .greatestFiniteMagnitude }
        return window.bounds.height - window.safeAreaInsets.top
    }
}

extension View {
    /// 玻璃弹层里的表单统一样式：透出弹层材质、收紧首尾留白、内容变化时守住顶部
    func sheetFormStyle() -> some View {
        scrollContentBackground(.hidden)
            .scrollBounceBehavior(.basedOnSize)
            .contentMargins(.top, 4, for: .scrollContent)
            .contentMargins(.bottom, 8, for: .scrollContent)
            .defaultScrollAnchor(.top, for: .sizeChanges)
    }

    /// 不要行底色的「裸行」：说明文字、条目卡、海报墙这类自带版式的内容放进表单时用
    func sheetBareRow() -> some View {
        listRowBackground(Color.clear)
            .listRowInsets(EdgeInsets(top: 2, leading: 4, bottom: 2, trailing: 4))
    }
}

// MARK: - 提示条

enum SheetTone {
    case error, warn, info, ok, neutral, upgrade

    var color: Color {
        switch self {
        case .error: Color(red: 1, green: 0.42, blue: 0.42)
        case .warn: Color(red: 0xF5 / 255, green: 0xC4 / 255, blue: 0x51 / 255)
        case .info: Color(red: 0x7F / 255, green: 0xB0 / 255, blue: 1)
        case .ok: Color(red: 0x4A / 255, green: 0xDE / 255, blue: 0x80 / 255)
        case .neutral: Color.white
        case .upgrade: Color(red: 0x2D / 255, green: 0xD4 / 255, blue: 0xBF / 255)
        }
    }
}

/// 表单里的提示行：带语义图标的一行字（错误、注意、信息），放进自己的 Section；
/// 比彩色圆角提示条更贴近系统表单，文字用主色保证在玻璃弹层上看得清
struct SheetNoticeRow: View {
    let text: String
    var tone: SheetTone = .info
    var systemImage: String?

    private var icon: String {
        if let systemImage { return systemImage }
        switch tone {
        case .error: return "exclamationmark.octagon.fill"
        case .warn: return "exclamationmark.triangle.fill"
        case .ok: return "checkmark.circle.fill"
        case .upgrade: return "sparkles"
        case .info, .neutral: return "info.circle.fill"
        }
    }

    var body: some View {
        Label {
            Text(text)
                .font(.subheadline)
                .foregroundStyle(tone == .error ? tone.color.mix(with: .white, by: 0.3) : Theme.text.opacity(0.88))
                .fixedSize(horizontal: false, vertical: true)
        } icon: {
            Image(systemName: icon).foregroundStyle(tone == .neutral ? Theme.textMuted : tone.color)
        }
    }
}
