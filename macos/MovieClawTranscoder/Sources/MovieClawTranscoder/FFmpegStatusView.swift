import AppKit

/// Jellyfin-ffmpeg 的状态条：图标 + 一句结论 + 细节 + 一个按钮，处理中时下面多一条进度。
///
/// 取代原来单独弹出的「Jellyfin-ffmpeg」窗口：下载、校验、失败重试都就地显示在
/// 设置的「转码」页（以及首次引导的最后一步）里。多弹一个窗口的问题是它和设置窗
/// 各说各的——设置里看不到正在下载，下载窗里又没法改路径。
@MainActor
final class FFmpegStatusView: NSView {
    enum Action {
        /// 下载 / 检查更新 / 重试。
        case start
        case cancel
    }

    var onAction: ((Action) -> Void)?

    private let icon = NSImageView()
    private let titleLabel = NSTextField(labelWithString: "")
    private let detailLabel: NSTextField
    private let button = NSButton(title: "", target: nil, action: nil)
    private let progress = NSProgressIndicator()
    private var buttonAction: Action = .start

    init(width: CGFloat) {
        detailLabel = PanelText.wrapping("", size: 11.5, lines: 3, width: width - 26 - 110, color: .secondaryLabelColor)
        super.init(frame: .zero)
        translatesAutoresizingMaskIntoConstraints = false

        icon.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            icon.widthAnchor.constraint(equalToConstant: 18),
            icon.heightAnchor.constraint(equalToConstant: 18),
        ])
        titleLabel.font = .systemFont(ofSize: 13, weight: .medium)
        titleLabel.lineBreakMode = .byTruncatingTail
        titleLabel.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)

        let texts = NSStackView(views: [titleLabel, detailLabel])
        texts.orientation = .vertical
        texts.alignment = .leading
        texts.spacing = 2
        texts.setContentHuggingPriority(.defaultLow, for: .horizontal)

        button.target = self
        button.action = #selector(clicked)
        button.bezelStyle = .rounded
        button.setContentHuggingPriority(.required, for: .horizontal)
        button.setContentCompressionResistancePriority(.required, for: .horizontal)

        let row = NSStackView(views: [icon, texts, SettingsStyle.flexibleSpacer(), button])
        row.orientation = .horizontal
        row.alignment = .centerY
        row.spacing = 8

        progress.style = .bar
        progress.controlSize = .small
        // 用 0…1 的比例喂 doubleValue，量程要跟着改（默认 0…100，完成会显示成 1%）
        progress.minValue = 0
        progress.maxValue = 1

        let column = NSStackView(views: [row, progress])
        column.orientation = .vertical
        column.alignment = .leading
        column.spacing = 8
        row.widthAnchor.constraint(equalTo: column.widthAnchor).isActive = true
        progress.widthAnchor.constraint(equalTo: column.widthAnchor).isActive = true
        pin(column, padding: 0)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    /// - Parameters:
    ///   - installedVersion: 本 App 管理的 Jellyfin-ffmpeg 版本（没下过为 nil）。
    ///   - waitingForJobs: 要更新但手上还有任务，正在等它们转完。
    func apply(_ state: FFmpegDownloadState, installedVersion: String?, waitingForJobs: Bool = false) {
        detailLabel.textColor = .secondaryLabelColor
        detailLabel.toolTip = nil
        var symbol = "shippingbox"
        var tint: NSColor = .secondaryLabelColor
        var detail = ""
        var fraction: Double??  // nil = 不显示进度条；.some(nil) = 不确定进度
        button.isHidden = false
        button.isEnabled = true

        switch state {
        case .idle, .cancelled:
            if let installedVersion {
                titleLabel.stringValue = "Jellyfin-ffmpeg \(installedVersion)"
                detail = state == .cancelled ? I18n.tr(.ffmpegUpdateCancelledDetail) : I18n.tr(.ffmpegManagedDetail)
                symbol = "checkmark.seal.fill"
                tint = .systemGreen
                setButton(I18n.tr(.ffmpegCheckUpdatesButton), .start)
            } else {
                titleLabel.stringValue = state == .cancelled ? I18n.tr(.ffmpegDownloadCancelledTitle) : I18n.tr(.ffmpegNotDownloadedTitle)
                detail = I18n.tr(.ffmpegNotDownloadedDetail)
                symbol = "arrow.down.circle"
                tint = .controlAccentColor
                setButton(I18n.tr(.commonDownload), .start)
            }
        case .checking:
            titleLabel.stringValue = I18n.tr(.ffmpegCheckingTitle)
            symbol = "magnifyingglass"
            fraction = .some(nil)
            setButton(I18n.tr(.commonCancel), .cancel)
        case let .downloading(version, received, total):
            titleLabel.stringValue = I18n.ffmpegDownloadingTitle(version)
            symbol = "arrow.down.circle"
            tint = .controlAccentColor
            if let total, total > 0 {
                detail = "\(Self.bytes(received)) / \(Self.bytes(total))"
                fraction = .some(min(1, Double(received) / Double(total)))
            } else {
                detail = Self.bytes(received)
                fraction = .some(nil)
            }
            setButton(I18n.tr(.commonCancel), .cancel)
        case let .installing(version):
            titleLabel.stringValue = I18n.ffmpegInstallingTitle(version)
            detail = I18n.tr(.ffmpegInstallingDetail)
            symbol = "checkmark.shield"
            tint = .controlAccentColor
            fraction = .some(nil)
            button.isHidden = true
        case let .ready(version):
            titleLabel.stringValue = I18n.ffmpegReadyTitle(version)
            detail = I18n.tr(.ffmpegReadyDetail)
            symbol = "checkmark.seal.fill"
            tint = .systemGreen
            setButton(I18n.tr(.ffmpegCheckUpdatesButton), .start)
        case let .latest(version):
            titleLabel.stringValue = I18n.ffmpegLatestTitle(version)
            detail = I18n.tr(.ffmpegManagedDetail)
            symbol = "checkmark.seal.fill"
            tint = .systemGreen
            setButton(I18n.tr(.ffmpegCheckUpdatesButton), .start)
        case let .failed(message):
            titleLabel.stringValue = I18n.tr(.ffmpegFailedTitle)
            detail = message
            detailLabel.textColor = .systemRed
            detailLabel.toolTip = message
            symbol = "exclamationmark.triangle.fill"
            tint = .systemRed
            setButton(I18n.tr(.commonRetry), .start)
        }

        if waitingForJobs, !state.isProcessing {
            titleLabel.stringValue = I18n.tr(.ffmpegWaitingJobsTitle)
            detail = I18n.tr(.ffmpegWaitingJobsDetail)
            symbol = "hourglass"
            tint = .secondaryLabelColor
            fraction = .some(nil)
            setButton(I18n.tr(.commonCancel), .cancel)
        }

        icon.image = Symbols.image(symbol, pointSize: 15, weight: .medium)
        icon.contentTintColor = tint
        detailLabel.stringValue = detail
        detailLabel.isHidden = detail.isEmpty
        switch fraction {
        case .none:
            progress.isHidden = true
            progress.stopAnimation(nil)
        case let .some(value?):
            progress.isHidden = false
            progress.isIndeterminate = false
            progress.stopAnimation(nil)
            progress.doubleValue = value
        case .some(nil):
            progress.isHidden = false
            progress.isIndeterminate = true
            progress.startAnimation(nil)
        }
    }

    private func setButton(_ title: String, _ action: Action) {
        button.title = title
        buttonAction = action
    }

    @objc private func clicked() {
        onAction?(buttonAction)
    }

    private static func bytes(_ value: Int64) -> String {
        ByteCountFormatter.string(fromByteCount: max(0, value), countStyle: .file)
    }
}
