import SwiftUI

// 下载入口与删除入口（docs/design/offline-download.md §5、§8）：详情页的下载按钮（主入口）、选档 sheet、
// 一季批量下载 / 删除。删除一律二次确认，写明释放多少空间、「观看进度会保留」；离线时也能删（只动手机）。

/// 详情页播放键旁的下载按钮：下载 → 进度环（暂停 / 继续 / 取消）→ 已下载 ✓（删除 / 改下其他画质）
struct OfflineDownloadControl: View {
    let detail: API.LibraryItemDetailView
    let season: Int
    let episode: Int
    /// 这个单元能下的文件（在位文件，选中的版本在前）
    let files: [API.LibraryFileView]

    @Environment(\.permissions) private var permissions
    @State private var store = OfflineStore.shared
    @State private var reachability = ServerReachability.shared
    @State private var picking: Int?
    @State private var confirmDelete = false

    /// 只在下载没完成时出现（下载中 / 暂停 / 失败 / 文件损坏）；下完的副本在「文件」区里（本机那一行），
    /// 开始下载在右上角「⋯」
    var body: some View {
        if let unit = store.unit(mediaItemId: detail.mediaItemId, season: season, episode: episode), !unit.playable {
            existing(unit)
        }
    }

    private struct PickTarget: Identifiable { let id: Int }

    private var title: String {
        detail.kind == "tv" ? String(localized: .offlineTitleSeasonEpisode(detail.title, season, episode)) : detail.title
    }

    @ViewBuilder
    private func existing(_ unit: OfflineUnit) -> some View {
        let downloader = OfflineDownloader.shared
        Menu {
            // 只有操作：状态、进度、速度都在这条上
            if unit.state != .done, store.canPrioritize(fileId: unit.fileId) {
                Button(String(localized: .offlinePrioritize), systemImage: "arrow.up.to.line") { downloader.prioritize([unit.fileId]) }
            }
            switch unit.state {
            case .done:
                if unit.damaged, let media = store.mediaURL(unit),
                   let size = (try? media.resourceValues(forKeys: [.fileSizeKey]))?.fileSize, size > 0 {
                    Button(String(localized: .commonRetry), systemImage: "arrow.clockwise") { _ = store.clearDamage(fileId: unit.fileId) }
                }
                if !reachability.isOffline, permissions.canDownloadVideo, files.contains(where: { $0.id == unit.fileId }) {
                    Button(String(localized: .offlineChangeQuality), systemImage: "arrow.triangle.2.circlepath") { picking = unit.fileId }
                }
            case .preparing, .queued, .downloading:
                if unit.state != .preparing {
                    Button(String(localized: .playerControlsPause), systemImage: "pause") { downloader.pause(fileId: unit.fileId) }
                }
            case .paused:
                Button(String(localized: .offlineResumeDownload), systemImage: "play") { downloader.resume(fileId: unit.fileId) }
            case .failed:
                if !unit.waitingForTranscode {
                    Button(String(localized: .commonRetry), systemImage: "arrow.clockwise") { downloader.resume(fileId: unit.fileId) }
                }
            }
            Button(unit.state == .done ? String(localized: .offlineDeleteDownload) : String(localized: .offlineCancelDownload), systemImage: "trash", role: .destructive) { confirmDelete = true }
        } label: {
            OfflineDownloadStatusBar(unit: unit)
                .frame(maxWidth: .infinity)
        }
        .buttonStyle(.glass)
        .controlSize(.regular)
        .accessibilityIdentifier("item-download")
        .accessibilityValue("\(unit.state.rawValue)|\(unit.profile)")
        .confirmationDialog(unit.state == .done ? String(localized: .offlineDeleteThisTitle) : String(localized: .offlineCancelTitle), isPresented: $confirmDelete, titleVisibility: .visible) {
            Button(unit.state == .done ? String(localized: .offlineDeleteWithSize(Formatters.bytes(Int(unit.receivedBytes)))) : String(localized: .offlineCancelDownload), role: .destructive) {
                downloader.delete(fileId: unit.fileId)
            }
        } message: {
            Text(String(localized: .offlineDeleteCopyHint(ClientPlatform.deviceName)))
        }
        .sheet(item: Binding(mcGet: { picking.map(PickTarget.init) }, set: { picking = $0?.id })) { target in
            OfflineProfileSheet(fileId: target.id, title: title)
                .adaptiveDetents([.medium, .large])
        }
    }
}

/// 电影详情页播放键上方的下载状态条（与「收藏」「标为已看」同一种玻璃胶囊按钮，点它出操作菜单）：
/// 左边进度环、中间「下载中 47%」、右边实时速度；暂停 / 失败 / 损坏换图标与颜色
struct OfflineDownloadStatusBar: View {
    let unit: OfflineUnit
    @State private var store = OfflineStore.shared

    var body: some View {
        let warning = unit.needsAttention
        let tint = warning ? Theme.warning : Theme.info
        let speed = unit.state == .downloading && !store.waitingForWiFi ? store.speeds[unit.fileId].flatMap { $0 > 0 ? $0 : nil } : nil
        // 排队时这条够宽，写全「等待下载，前面还有 N 个」
        let text = unit.state == .failed && !unit.waitingForTranscode
            ? String(localized: .offlineTapToRetry(OfflineDownloadStrip.status(unit)))
            : unit.state == .queued ? OfflineUnitStatus.text(unit, ahead: store.queueAhead(of: unit.fileId), waitingForWiFi: store.waitingForWiFi)
            : OfflineDownloadStrip.status(unit, waitingForWiFi: store.waitingForWiFi)
        HStack(spacing: 10) {
            icon(tint)
            Text(text).lineLimit(1)
            Spacer(minLength: 6)
            if let speed {
                Text("\(Formatters.bytes(Int(speed)))/s").fontWeight(.regular).foregroundStyle(tint.opacity(0.75))
            }
        }
        .font(.subheadline.weight(.semibold))
        .monospacedDigit()
        .foregroundStyle(tint)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(speed.map { "\(text)，\(Formatters.bytes(Int($0)))/s" } ?? text)
    }

    @ViewBuilder
    private func icon(_ tint: Color) -> some View {
        switch unit.state {
        case .paused: Image(systemName: "pause.circle.fill")
        case .failed: Image(systemName: unit.waitingForTranscode ? "hourglass" : "exclamationmark.circle.fill")
        default:
            if unit.damaged {
                Image(systemName: "exclamationmark.circle.fill")
            } else {
                // 同 App Store 的下载环：知道总量画进度，不知道（准备中）转圈
                ProgressRing(fraction: unit.state == .downloading || unit.state == .queued ? unit.progressFraction : nil, color: tint)
                    .frame(width: 18, height: 18)
            }
        }
    }
}

/// 下载进度环：不知道总量时转圈
struct ProgressRing: View {
    var fraction: Double?
    var color: Color = .white

    var body: some View {
        if let fraction {
            ZStack {
                Circle().stroke(color.opacity(0.25), lineWidth: 2.5)
                Circle().trim(from: 0, to: max(0.02, fraction)).stroke(color, style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
                    .rotationEffect(.degrees(-90))
            }
        } else {
            ProgressView().controlSize(.mini).tint(color)
        }
    }
}

/// 剧集下载的一个范围（选中的这一集 / 未看的集 / 全部）：分段选择里一段
struct OfflineDownloadScope: Identifiable {
    let id: String
    /// 分段上的字，如「第 3 集」「接下来 5 集」「未看 8 集」「剩余 40 集」
    let label: String
    let fileIds: [Int]
    /// 范围下方的说明：「第 4～8 集，共 5 集」
    var detail: String?
    /// 打开时默认选中
    var preferred = false
}

/// 剧集右上角「下载」的可选范围，加一句为什么有些集不在里面（「第 3 集已下载 · 已下载 3 集，不会重复下载」）
struct OfflineDownloadChoices {
    var scopes: [OfflineDownloadScope]
    var note: String?
    /// 多季剧时标明当前操作的季（如「第 2 季」「特别篇」）；单季剧为空
    var seasonLabel: String?
    /// 当前季是否已有本机副本（已下载或下载中）：用于区分空态是「都已下载」还是「本季无片源」
    var hasLocal = false

    /// 一集在库的集与它在本机的状态
    struct Episode {
        enum Local { case done, active }
        let season: Int
        let episode: Int
        let file: Int?
        let played: Bool
        let local: Local?
    }

    /// 范围规则（docs/design/offline-download.md §8）。按当前季收敛，候选 = 本季有文件、手机上还没有的集（下完的、在下的都不算）：
    /// - 选中的集没下过：「第 N 集」；选中的集已下 / 在下：换成「接下来 5 集」（本季里它之后还没下的 5 集，追剧边看边下）
    /// - 「未看 N 集」：本季有没看的、且比剩余的少时才有，有它就默认选它
    /// - 「全部 N 集」（本季一集都没下过）/「剩余 N 集」（本季下过一些）
    /// 内容相同的范围只留一个；只剩一个时面板不显示分段。`episodes` 按季、集排好序
    static func make(
        episodes: [Episode], selected: (season: Int, episode: Int)?, selectedFile: Int?, multiSeason: Bool,
        season: Int? = nil, nextCount: Int = 5
    ) -> OfflineDownloadChoices {
        let targetSeason = season ?? selected?.season ?? episodes.first?.season
        let seasonEpisodes = targetSeason.map { s in episodes.filter { $0.season == s } } ?? episodes
        func seasonName(_ s: Int) -> String {
            s == 0 ? String(localized: .libraryItemSpecials) : String(localized: .libraryItemSeason(s))
        }
        func fullName(_ season: Int, _ episode: Int) -> String {
            guard multiSeason else { return String(localized: .mediaEpisodeNumber(episode)) }
            return season == 0
                ? String(localized: .offlineSpecialsEpisode(episode))
                : String(localized: .offlineSeasonEpisode(season, episode))
        }
        /// 范围下方的说明：哪几集、共几集
        func describe(_ list: [Episode]) -> String {
            guard let first = list.first, let last = list.last else { return "" }
            if list.count == 1 { return fullName(first.season, first.episode) }
            if first.season == last.season, last.episode - first.episode + 1 == list.count {
                if !multiSeason {
                    return String(localized: .offlineEpisodeRange(first.episode, last.episode, list.count))
                }
                return first.season == 0
                    ? String(localized: .offlineSpecialsEpisodeRange(first.episode, last.episode, list.count))
                    : String(localized: .offlineSeasonEpisodeRange(first.season, first.episode, last.episode, list.count))
            }
            return String(localized: .offlineFromEpisode(fullName(first.season, first.episode), list.count))
        }
        let candidates = seasonEpisodes.filter { $0.file != nil && $0.local == nil }
        let done = seasonEpisodes.filter { $0.local == .done }.count
        let active = seasonEpisodes.filter { $0.local == .active }.count
        var scopes: [OfflineDownloadScope] = []
        var notes: [String] = []
        if let selected, let index = seasonEpisodes.firstIndex(where: { $0.season == selected.season && $0.episode == selected.episode }) {
            let current = seasonEpisodes[index]
            if let local = current.local {
                notes.append(local == .done ? String(localized: .offlineEpisodeDownloaded(fullName(current.season, current.episode)))
                    : String(localized: .offlineEpisodeDownloading(fullName(current.season, current.episode))))
                let next = Array(seasonEpisodes[(index + 1)...].filter { $0.file != nil && $0.local == nil }.prefix(nextCount))
                if !next.isEmpty, next.count < candidates.count {  // 正好是本季剩下的全部：只留「剩余」
                    scopes.append(.init(id: "next", label: String(localized: .offlineNextEpisodes(next.count)), fileIds: next.compactMap(\.file), detail: describe(next)))
                }
            } else if let file = selectedFile ?? current.file {
                scopes.append(.init(id: "selected", label: String(localized: .mediaEpisodeNumber(current.episode)), fileIds: [file],
                                    detail: fullName(current.season, current.episode)))
            }
        }
        if done + active > 0 {
            let parts = [done > 0 ? String(localized: .offlineDownloadedCount(done)) : nil,
                         active > 0 ? String(localized: .offlineDownloadingCount(active)) : nil].compactMap { $0 }
            notes.append(String(localized: .offlineNoRedownload(AppFormatting.list(parts))))
        }
        let unwatched = candidates.filter { !$0.played }
        let hasWatched = seasonEpisodes.contains { $0.played }
        if !unwatched.isEmpty, unwatched.count < candidates.count {
            scopes.append(.init(id: "unwatched", label: String(localized: .offlineUnwatchedEpisodes(unwatched.count)), fileIds: unwatched.compactMap(\.file),
                                detail: describe(unwatched), preferred: true))
        }
        if !candidates.isEmpty {
            // 本季已有看过的集（例如已下且已看），剩下的待下载集恰好全未看时，直接叫「未看 N 集」而非「剩余 N 集」
            let label: String
            if hasWatched, unwatched.count == candidates.count {
                label = String(localized: .offlineUnwatchedEpisodes(candidates.count))
            } else if done + active == 0 {
                label = String(localized: .libraryItemAllEpisodeCount(candidates.count))
            } else {
                label = String(localized: .offlineRemainingEpisodes(candidates.count))
            }
            scopes.append(.init(id: "all", label: label, fileIds: candidates.compactMap(\.file), detail: describe(candidates)))
        }
        // 内容相同的只留前一个（比如只剩选中的这一集）
        var seen: Set<[Int]> = []
        scopes = scopes.filter { seen.insert($0.fileIds).inserted }
        // 默认：有「未看」选未看；否则「接下来」；剩下的都没看过时选全部 / 剩余；都不是就第一个
        if !scopes.contains(where: \.preferred) {
            let fallback = scopes.firstIndex { $0.id == "next" }
                ?? (unwatched.count == candidates.count ? scopes.firstIndex { $0.id == "all" } : nil)
            if let fallback { scopes[fallback].preferred = true }
        }
        let seasonLabel = multiSeason ? targetSeason.map(seasonName) : nil
        return OfflineDownloadChoices(scopes: scopes, note: notes.isEmpty ? nil : notes.joined(separator: " · "),
                                      seasonLabel: seasonLabel, hasLocal: done + active > 0)
    }
}

/// 下载选档（docs/design/offline-download.md §5）：点一行只是选中（打勾），右上角「下载」才开始——同系统的选择类表单。
/// 每一档显示整批的总大小，空间不够时说明并禁用「下载」。剧集从右上角菜单进来时顶部多一排范围（§8）。
///
/// 大小来自批量接口 `POST /offline/profiles`：打开时把所有范围的文件一次问完，切范围只是换个算法，不再发请求。
/// （逐集取完整清单时，43 集要十几秒：每份清单带整部剧详情与整季分集，服务端串行 0.3 秒一份。）
/// 点「下载」才取第一集的完整清单（存条目的展示数据），其余集先建「准备中」单元，由下载器逐集取清单。
/// 旧服务器没有批量接口：退回逐集取清单
struct OfflineProfileSheet: View {
    let title: String
    private let loadChoices: () async throws -> OfflineDownloadChoices
    /// 剧集按范围下（有「下载范围」分组）；单个文件（电影、分集长按）没有
    private let ranged: Bool

    init(fileId: Int, title: String) {
        self.title = title
        ranged = false
        loadChoices = { OfflineDownloadChoices(scopes: [OfflineDownloadScope(id: "file", label: title, fileIds: [fileId])]) }
    }

    init(title: String, choices: @escaping () async throws -> OfflineDownloadChoices) {
        self.title = title
        ranged = true
        loadChoices = choices
    }

    @Environment(\.api) private var api
    @Environment(\.dismiss) private var dismiss
    @Environment(Feedback.self) private var feedback
    @State private var scopes: [OfflineDownloadScope]?
    @State private var note: String?
    @State private var seasonLabel: String?
    @State private var hasLocal = false
    @State private var scopeId: String?
    /// 每个文件的可选档位（批量接口；旧服务器由逐集清单换算）
    @State private var entries: [Int: API.OfflineFileProfilesView] = [:]
    /// 已经问过的文件（问过却不在 `entries` 里 = 看不到 / 取不到，会跳过）
    @State private var asked: Set<Int> = []
    /// 旧服务器逐集取到的完整清单（开始下载时直接用）
    @State private var manifests: [Int: API.OfflineManifestView] = [:]
    @State private var legacy = false
    @State private var error: String?
    @State private var startError: String?
    @State private var choice: String?
    @State private var starting = false

    private var fileIds: [Int] { scopes?.first { $0.id == scopeId }?.fileIds ?? [] }
    private var batch: Bool { fileIds.count > 1 }
    private var ready: Bool { !fileIds.isEmpty && fileIds.allSatisfy(asked.contains) }
    private var missing: Int { fileIds.filter { entries[$0] == nil }.count }
    /// 当前范围里取到了的文件（按集的顺序）
    private var current: [API.OfflineFileProfilesView] { fileIds.compactMap { entries[$0] } }

    var body: some View {
        NavigationStack {
            Group {
                if let scopes, scopes.isEmpty {
                    if hasLocal {
                        let desc = seasonLabel.map { String(localized: .offlineSeasonEpisodesHere($0, ClientPlatform.deviceName)) }
                            ?? String(localized: .offlineAllEpisodesHere(ClientPlatform.deviceName))
                        ContentUnavailableView(String(localized: .offlineAllDownloaded), systemImage: "checkmark.circle", description: Text(desc))
                    } else {
                        let desc = seasonLabel.map { String(localized: .offlineSeasonNoDownloadableEpisodes($0)) }
                            ?? String(localized: .offlineNoDownloadableEpisodesHint)
                        ContentUnavailableView(String(localized: .offlineNoDownloadableEpisodes), systemImage: "film.stack", description: Text(desc))
                    }
                } else if let scopes {
                    content(scopes)
                } else if let error {
                    ContentUnavailableView(String(localized: .offlineNoDownloadInfo), systemImage: "exclamationmark.triangle", description: Text(error))
                } else {
                    ProgressView(String(localized: .offlineLoadingEpisodes)).frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
            .navigationTitle(String(localized: .offlineDownloadToDevice(ClientPlatform.deviceName)))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button(String(localized: .commonCancel)) { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    if starting {
                        ProgressView()
                    } else {
                        Button(String(localized: .searchDownloadIdle)) { Task { await start() } }
                            .fontWeight(.semibold)
                            .disabled(!canStart)
                            .accessibilityIdentifier("offline-profile-confirm")
                    }
                }
            }
        }
        .task {
            do {
                let choices = try await loadChoices()
                let scopes = choices.scopes
                note = choices.note
                seasonLabel = choices.seasonLabel
                hasLocal = choices.hasLocal
                scopeId = (scopes.first(where: \.preferred) ?? scopes.first)?.id
                self.scopes = scopes
                // 所有范围的文件一次问完：切范围不再发请求
                var all: [Int] = []
                for scope in scopes { for id in scope.fileIds where !all.contains(id) { all.append(id) } }
                await loadProfiles(all)
            } catch {
                self.error = error.localizedDescription
            }
        }
        // 只有旧服务器才按范围逐集取清单。闭包捕获的是这一次的范围：首次渲染时为空直接返回，
        // 范围定下来后才真正去取（不捕获的话首次那趟会读到刚设好的范围、马上又被取消重发）
        .task(id: "\(scopeId ?? "")|\(legacy)") { [scopeId, legacy] in
            guard legacy, let scopeId, let ids = scopes?.first(where: { $0.id == scopeId })?.fileIds else { return }
            await loadManifests(ids)
        }
    }

    @ViewBuilder
    private func content(_ scopes: [OfflineDownloadScope]) -> some View {
        let free = OfflineDisk.availableBytes
        let scope = scopes.first { $0.id == scopeId }
        List {
            Section {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.headline)
                    if let note {
                        Text(note).font(.footnote).foregroundStyle(Theme.textMuted)
                            .accessibilityIdentifier("offline-download-note")
                    }
                }
                .padding(.vertical, 2)
            }
            if ranged, let scope {
                let header = seasonLabel.map { String(localized: .offlineScopeForSeason($0)) } ?? String(localized: .offlineScope)
                Section(header) {
                    if scopes.count > 1 {
                        Picker(String(localized: .offlineScope), selection: Binding(mcGet: { scopeId ?? "" }, set: { scopeId = $0; startError = nil })) {
                            ForEach(scopes) { Text($0.label).tag($0.id) }
                        }
                        .pickerStyle(.segmented)
                        .accessibilityIdentifier("offline-scope")
                    } else {
                        Text(scope.label).accessibilityIdentifier("offline-scope-only")
                    }
                    if let detail = scope.detail {
                        let skipped = ready && missing > 0 ? String(localized: .offlineMissingInfoSkipped(missing)) : ""
                        Text(detail + skipped).font(.footnote).foregroundStyle(Theme.textMuted).monospacedDigit()
                            .accessibilityIdentifier("offline-scope-detail")
                    }
                }
            }
            if ready, let first = current.first {
                let empty = Self.emptySubtitleCount(current)
                if empty > 0 {
                    Section {
                        Label(batch ? String(localized: .offlineSubtitlesEmptyCount(empty)) : String(localized: .offlineSubtitlesEmpty), systemImage: "captions.bubble")
                            .font(.footnote).foregroundStyle(Theme.warning)
                            .accessibilityIdentifier("offline-subtitles-empty")
                    }
                }
                profiles(first, current, free: free)
            } else if ready {
                Section { Text(error ?? String(localized: .offlineNoDownloadInfo)).foregroundStyle(Theme.warning) }
            } else {
                Section {
                    ProgressView(batch ? String(localized: .offlineCalculatingSizes(fileIds.count)) : String(localized: .offlineLoadingQualities))
                        .frame(maxWidth: .infinity)
                }
            }
            if let startError {
                Section { Text(startError).foregroundStyle(Theme.danger) }
            }
        }
    }

    @ViewBuilder
    private func profiles(_ first: API.OfflineFileProfilesView, _ files: [API.OfflineFileProfilesView], free: Int64?) -> some View {
        if let reason = first.unavailableReason, !batch {
            Section { Text(reason).foregroundStyle(Theme.warning) }
        } else {
            Section {
                ForEach(first.profiles ?? [], id: \.profile) { profile in
                    let total = Self.totalBytes(profile.profile, files)
                    Button { choice = profile.profile } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(profile.label).foregroundStyle(Theme.text)
                                Text(profile.profile == "original" ? String(localized: .offlineOriginalHint) : String(localized: .offlineTranscodeHint))
                                    .font(.caption).foregroundStyle(Theme.textMuted)
                            }
                            Spacer()
                            // 原画是文件实际大小，写准数；转码档是预计，前面带 ≈
                            Text((batch ? String(localized: .offlineTotalPrefix) : "") + (Self.isEstimate(profile.profile, files) ? "≈ " : "") + Formatters.bytes(Int(total)))
                                .monospacedDigit().foregroundStyle(Theme.textMuted)
                            Image(systemName: "checkmark").fontWeight(.semibold).foregroundStyle(Theme.info)
                                .opacity(profile.profile == selected(first) ? 1 : 0)
                        }
                        .contentShape(.rect)
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(profile.profile == selected(first) ? .isSelected : [])
                    .accessibilityIdentifier("offline-profile-\(profile.profile)")
                }
            } header: {
                Text(String(localized: .libraryFiltersQuality))
            } footer: {
                if let free, needed(first, files) > free {
                    Text(String(localized: .offlineNotEnoughSpace((Self.isEstimate(selected(first), files) ? "≈ " : "") + Formatters.bytes(Int(needed(first, files))), ClientPlatform.deviceName, Formatters.bytes(Int(free)))))
                        .foregroundStyle(Theme.danger)
                } else {
                    let network = OfflineSettings.allowCellular ? String(localized: .offlineUsesCellular) : String(localized: .offlineWifiOnly)
                    Text(free.map { String(localized: .offlineFreeSpaceNetwork(ClientPlatform.deviceName, Formatters.bytes(Int($0)), network)) } ?? network)
                }
            }
        }
    }

    private var canStart: Bool {
        guard ready, let first = current.first, !starting else { return false }
        if !batch, first.unavailableReason != nil { return false }
        if let free = OfflineDisk.availableBytes, needed(first, current) > free { return false }
        return true
    }

    /// 选中的档位：用户点过的 → 上次用的（这个文件有的话）→ 原画
    private func selected(_ first: API.OfflineFileProfilesView) -> String {
        if let choice { return choice }
        let last = OfflineSettings.lastProfile
        return (first.profiles ?? []).contains { $0.profile == last } ? last ?? "original" : "original"
    }

    private func needed(_ first: API.OfflineFileProfilesView, _ files: [API.OfflineFileProfilesView]) -> Int64 {
        Self.totalBytes(selected(first), files) + OfflineSettings.reserveBytes
    }

    /// 某一集按这一档的档位：没有这一档就用它的原画（开始下载时同样退回）
    private static func pick(_ profile: String, in entry: API.OfflineFileProfilesView) -> API.OfflineProfileView? {
        let options = entry.profiles ?? []
        return options.first { $0.profile == profile } ?? options.first
    }

    /// 整批按这一档的大小里有没有预计值：有一集落在转码档上就是（没有这一档的集退回原画，原画是准数）
    static func isEstimate(_ profile: String, _ files: [API.OfflineFileProfilesView]) -> Bool {
        files.contains { entry in
            entry.unavailableReason == nil && (pick(profile, in: entry)?.profile ?? "original") != "original"
        }
    }

    /// 能下的文件里有几个没有可用字幕（内封是空壳、也没有外挂）：只提醒，不拦下载。旧服务器没有这个字段，当作没有
    static func emptySubtitleCount(_ files: [API.OfflineFileProfilesView]) -> Int {
        files.filter { $0.unavailableReason == nil && $0.subtitlesEmpty == true }.count
    }

    /// 整批按这一档的总大小
    static func totalBytes(_ profile: String, _ files: [API.OfflineFileProfilesView]) -> Int64 {
        files.reduce(0) { sum, entry in
            guard entry.unavailableReason == nil else { return sum }
            return sum + Int64(pick(profile, in: entry)?.expectedBytes ?? 0)
        }
    }

    /// 一次问完一批文件的档位（每次最多 500 个）。旧服务器（没有这个接口）改走逐集清单
    private func loadProfiles(_ ids: [Int]) async {
        do {
            for chunk in stride(from: 0, to: ids.count, by: 500).map({ Array(ids[$0 ..< min($0 + 500, ids.count)]) }) {
                let result = try await api.offlineProfiles(body: .init(fileIds: chunk))
                for entry in result.files ?? [] { entries[entry.fileId] = entry }
                asked.formUnion(chunk)
            }
        } catch let failure as APIError where failure.status == 404 || failure.status == 405 {
            legacy = true
        } catch is CancellationError {
        } catch {
            self.error = error.localizedDescription
            asked.formUnion(ids)
        }
    }

    /// 旧服务器：逐集取完整清单（并发 6 个，取过的不重取），换算成档位
    private func loadManifests(_ ids: [Int]) async {
        let pending = ids.filter { !asked.contains($0) }
        let api = self.api
        for chunk in stride(from: 0, to: pending.count, by: 6).map({ Array(pending[$0 ..< min($0 + 6, pending.count)]) }) {
            await withTaskGroup(of: (Int, Result<API.OfflineManifestView, Error>).self) { group in
                for id in chunk {
                    group.addTask {
                        do {
                            let manifest = try await api.offlineManifest(fileId: id)
                            return (id, .success(manifest))
                        } catch { return (id, .failure(error)) }
                    }
                }
                for await (id, result) in group {
                    switch result {
                    case let .success(manifest):
                        manifests[id] = manifest
                        entries[id] = API.OfflineFileProfilesView(
                            fileId: manifest.fileId, mediaItemId: manifest.mediaItemId, seasonNumber: manifest.seasonNumber,
                            episodeNumber: manifest.episodeNumber, container: manifest.container,
                            profiles: manifest.profiles, unavailableReason: manifest.unavailableReason
                        )
                    case let .failure(failure):
                        error = failure.localizedDescription
                    }
                }
            }
            // 切范围取消的不算取不到：下次切回来再取
            if Task.isCancelled { return }
            asked.formUnion(chunk)
        }
    }

    /// 第一集取完整清单开始下载（顺带存条目的展示数据），其余集先建「准备中」单元
    private func start() async {
        guard let first = current.first else { return }
        let profile = selected(first)
        let files = current.filter { $0.unavailableReason == nil }
        guard let lead = files.first else {
            startError = first.unavailableReason ?? String(localized: .offlineCouldNotStart)
            return
        }
        starting = true
        defer { starting = false }
        let manifest: API.OfflineManifestView
        do {
            if let known = manifests[lead.fileId] {
                manifest = known
            } else {
                manifest = try await api.offlineManifest(fileId: lead.fileId)
            }
        } catch {
            startError = error.localizedDescription
            return
        }
        guard let leadProfile = manifest.profiles.first(where: { $0.profile == profile }) ?? manifest.profiles.first else {
            startError = manifest.unavailableReason ?? String(localized: .offlineCouldNotStart)
            return
        }
        do {
            try OfflineDownloader.shared.start(manifest: manifest, profile: leadProfile)
        } catch {
            startError = error.localizedDescription
            return
        }
        if !batch {
            dismiss()
            return
        }
        var started = 1
        var failures: [String] = []
        for entry in files.dropFirst() {
            guard let chosen = Self.pick(profile, in: entry) else { continue }
            do {
                if let full = manifests[entry.fileId] {
                    try OfflineDownloader.shared.start(manifest: full, profile: full.profiles.first { $0.profile == chosen.profile } ?? chosen)
                } else {
                    try OfflineDownloader.shared.enqueue(entry, profile: chosen)
                }
                started += 1
            } catch {
                failures.append(error.localizedDescription)
            }
        }
        let skipped = failures.count + missing + (current.count - files.count)
        feedback.success(skipped > 0 ? String(localized: .offlineStartedSkipped(started, skipped)) : String(localized: .offlineStarted(started)))
        dismiss()
    }
}

/// 退出登录时问一句要不要连本机下载一起删（docs/design/offline-download.md §8、§9）：
/// 不问就留着——同一账号重新登录就回来；令牌被吊销（别处改了密码）时不自动删
@MainActor
enum OfflineDownloadCleanup {
    static func askOnLogout(feedback: Feedback) async {
        let store = OfflineStore.shared
        guard let owner = store.owner, !store.items.isEmpty else { return }
        let count = store.items.count
        let size = Formatters.bytes(Int(store.totalBytes))
        guard await feedback.confirm(String(localized: .offlineAlsoDeleteLocal(count, size)),
                                     message: String(localized: .offlineKeepHint),
                                     confirmTitle: String(localized: .offlineDeleteDownload), cancelTitle: String(localized: .offlineKeep), destructive: true) else { return }
        for item in store.items.keys { OfflineDownloader.shared.deleteItem(item) }
        OfflineOwners.remove(owner)
    }

    static func askOnLogoutEverywhere(feedback: Feedback) async {
        let owners = await Task.detached { OfflineOwners.scan() }.value
        guard !owners.isEmpty else { return }
        guard await feedback.confirm(String(localized: .offlineAlsoDeleteAll(ClientPlatform.deviceName)),
                                     message: String(localized: .offlineSharedDeviceHint),
                                     confirmTitle: String(localized: .offlineDeleteAll), cancelTitle: String(localized: .offlineKeep), destructive: true) else { return }
        for item in OfflineStore.shared.items.keys { OfflineDownloader.shared.deleteItem(item) }
        for owner in owners { OfflineOwners.remove(owner) }
    }
}

/// 海报卡长按菜单里的「删除下载」（已下载的条目才有；只进菜单，不加可见控件）
struct OfflineDeleteMenuButton: View {
    let itemId: Int
    let title: String
    @Environment(Feedback.self) private var feedback

    var body: some View {
        let store = OfflineStore.shared
        if store.downloadedItemIds.contains(itemId) || !store.units(ofItem: itemId).isEmpty {
            Button(String(localized: .offlineDeleteDownload), systemImage: "trash", role: .destructive) {
                Task {
                    let size = Formatters.bytes(Int(store.bytes(ofItem: itemId)))
                    guard await feedback.confirm(String(localized: .offlineDeleteTitleDownload(title)), message: String(localized: .offlineFreeAndDeleteHint(size, ClientPlatform.deviceName)),
                                                 confirmTitle: String(localized: .offlineDeleteDownload), destructive: true) else { return }
                    OfflineDownloader.shared.deleteItem(itemId)
                }
            }
        }
    }
}

