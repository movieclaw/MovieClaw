#if os(iOS)
import CryptoKit
import Darwin
import Foundation
import Observation
import OSLog

/// 打包一个单元视频之外的东西（docs/design/offline-download.md §5.4「准备中」）：
/// 展示数据（详情、库、这一季的分集）、播放数据（片段、章节、轨道）、字幕、字体、图片。
/// 都在前台、普通接口会话里拉（体积小）；图片缺了不影响完成，其余失败整次准备失败、对账时重来。
struct OfflinePackager {
    let api: APIClient
    let ownerKey: String
    let manifest: API.OfflineManifestView
    let unit: OfflineUnit

    /// 字幕抽取（内封轨要服务端通读整个容器）、字体抽取可能很慢
    private static let slowTimeout: TimeInterval = 600
    /// 离线图片单张超时与连续传输失败上限（图片缺了不影响视频下载，避免切网/不可达时串行卡死准备阶段）
    private static let imageTimeout: TimeInterval = 15
    private static let maxConsecutiveImageNetworkErrors = 2

    func run() async throws {
        let itemId = manifest.mediaItemId
        let key = ownerKey
        let unitDir = OfflineDisk.unitDir(key, itemId, unit.fileId)
        try await OfflineDisk.perform { [manifest] in
            try OfflineDisk.writeAPI(manifest.item, to: OfflineDisk.detailFile(key, itemId))
            try OfflineDisk.writeAPI(manifest.library, to: OfflineDisk.libraryFile(key, itemId))
            if let season = manifest.season {
                try OfflineDisk.writeAPI(season, to: OfflineDisk.seasonFile(key, itemId, season.seasonNumber))
            }
            try FileManager.default.createDirectory(at: unitDir, withIntermediateDirectories: true)
        }

        // 打包时服务器上的续播点：本机还没有进度时先用它（离线时从这里接着看）
        if let resume = manifest.resumePositionMs, resume > 0,
           OfflineStore.shared.localProgress(itemId: itemId, season: unit.season, episode: unit.episode) == nil {
            OfflineStore.shared.recordProgress(
                itemId: itemId, season: unit.season, episode: unit.episode,
                positionMs: resume, played: false, durationMs: manifest.durationMs, at: .distantPast
            )
        }

        // 字幕：原画档的内封轨在文件里，引擎自己读；外挂轨、转码档的全部文字轨存成旁挂文件
        var subtitles: [OfflinePlaybackSpec.Subtitle] = []
        let original = unit.profile == "original"
        for (index, sub) in manifest.subtitles.enumerated() where !(original && sub.embedded) {
            let name = "\(index)-\(Self.safeName(sub.language ?? "und")).\(sub.format)"
            let data = try await fetch(sub.url, timeout: Self.slowTimeout)
            try await write(data, to: unitDir.appending(path: "subs/\(name)"))
            subtitles.append(.init(
                ref: "external:\(name)", fileName: name, kind: sub.format == "srt" ? "vtt" : "ass",
                language: sub.language, title: sub.title, isDefault: sub.isDefault,
                isForced: sub.isForced, isAi: sub.isAi, sourceRef: sub.trackRef
            ))
        }

        // 字体：有 ASS 轨才要（番剧的特效字幕不配字体会走样）
        var fonts: [String] = []
        if let fontsUrl = manifest.fontsUrl, subtitles.contains(where: { $0.kind == "ass" }) {
            let list = try APIClient.decoder.decode(APIEnvelope<API.PlaybackFontsView>.self, from: try await fetch(fontsUrl, timeout: Self.slowTimeout)).data
            for url in list.fonts {
                let raw = URL(string: url)?.lastPathComponent.removingPercentEncoding ?? "font"
                let name = Self.safeName(raw)
                let data = try await fetch(url, timeout: Self.slowTimeout)
                try await write(data, to: unitDir.appending(path: "fonts/\(name)"))
                fonts.append(name)
            }
        }

        let file = manifest.item.files.first { $0.id == unit.fileId }
        let spec = OfflinePlaybackSpec(
            durationMs: manifest.durationMs,
            chapters: manifest.chapters,
            segments: manifest.segments,
            audioTracks: original ? manifest.audioTracks : manifest.audioTracks.filter { $0.ref == manifest.defaultAudio },
            defaultAudio: manifest.defaultAudio,
            subtitles: subtitles,
            fonts: fonts,
            resolution: original ? file?.resolution : unit.profile,
            videoCodec: original ? file?.videoCodec : "h264",
            container: original ? manifest.container : "mp4"
        )
        try await OfflineDisk.perform {
            try OfflineDisk.write(spec, to: OfflineDisk.playbackFile(key, itemId, unit.fileId))
        }

        await saveImages()
    }

    // MARK: 图片

    /// 详情页、海报格、分集卡、演职员要的图，每张存一份（按图片键，任何显示宽度都用它）
    private func saveImages() async {
        let itemId = manifest.mediaItemId
        let item = manifest.item
        var wanted: [(raw: String, width: Int)] = []
        func add(_ raw: String?, _ width: Int) {
            if let raw, !raw.isEmpty { wanted.append((raw, width)) }
        }
        add(item.posterUrl, 780)
        add(item.backdropUrl, 1920)
        add(item.logoUrl, 780)
        for actor in item.localMeta?.actors.prefix(20) ?? [] { add(actor.thumbUrl, 300) }
        for director in item.localMeta?.directorCredits.prefix(5) ?? [] { add(director.thumbUrl, 300) }
        for episode in manifest.season?.episodes.prefix(80) ?? [] { add(episode.stillUrl, 600) }

        let dir = OfflineDisk.imagesDir(ownerKey, itemId)
        let indexFile = dir.appending(path: "index.json")
        var index = await Task.detached { OfflineDisk.read([String: String].self, from: indexFile) ?? [:] }.value
        var consecutiveNetworkErrors = 0
        for (raw, width) in wanted {
            if Task.isCancelled { break }
            guard let url = api.server.imageURL(raw, width: width), let key = OfflineImages.key(for: url),
                  index[key] == nil else { continue }
            var request = URLRequest(url: ServerRoutes.shared.rewrite(url), timeoutInterval: Self.imageTimeout)
            request = api.authorized(request)
            let data: Data
            let response: URLResponse
            do {
                (data, response) = try await api.session.data(for: request)
            } catch let error as URLError {
                if error.code == .cancelled { break }
                consecutiveNetworkErrors += 1
                if consecutiveNetworkErrors >= Self.maxConsecutiveImageNetworkErrors { break }
                continue
            } catch is CancellationError {
                break
            } catch {
                consecutiveNetworkErrors += 1
                if consecutiveNetworkErrors >= Self.maxConsecutiveImageNetworkErrors { break }
                continue
            }
            consecutiveNetworkErrors = 0
            guard (response as? HTTPURLResponse)?.statusCode == 200, !data.isEmpty else { continue }
            let ext = (response.mimeType?.contains("png") ?? false) ? "png" : (response.mimeType?.contains("webp") ?? false) ? "webp" : "jpg"
            let name = OfflineImages.fileName(for: key, ext: ext)
            let target = dir.appending(path: name)
            guard (try? await write(data, to: target)) != nil else { continue }
            index[key] = name
            OfflineImages.shared.register(key: key, file: target, itemId: itemId)
        }
        let snapshot = index
        OfflineDisk.queue.async { try? OfflineDisk.write(snapshot, to: indexFile) }
    }

    // MARK: 工具

    /// 清单里的地址是 `/api/v1/...` 的绝对路径（字幕、字体带了签名 token）
    private func fetch(_ path: String, timeout: TimeInterval) async throws -> Data {
        try await Self.fetch(path, api: api, timeout: timeout)
    }

    nonisolated static func fetch(_ path: String, api: APIClient, timeout: TimeInterval) async throws -> Data {
        guard let url = api.server.resolve(path) else {
            throw APIError.decoding(String(localized: .offlineErrorInvalidPath(path)))
        }
        var request = URLRequest(url: url, timeoutInterval: timeout)
        request.httpMethod = "GET"
        do {
            // 统一走 `api.perform`：当前路由断连/超时时复用双地址故障转移并同步回报连通性（#1358）
            return try await api.perform(request)
        } catch let APIError.http(status, _, _, _) {
            throw APIError.http(status: status, message: String(localized: .offlineErrorAttachmentHttp(String(status))), code: nil)
        }
    }

    private func write(_ data: Data, to url: URL) async throws {
        try await OfflineDisk.perform {
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try data.write(to: url, options: .atomic)
        }
    }

    nonisolated static func safeName(_ raw: String) -> String {
        let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "._-"))
        let cleaned = String(raw.unicodeScalars.map { allowed.contains($0) ? Character($0) : "_" })
        return cleaned.isEmpty ? "file" : String(cleaned.prefix(80))
    }

    // MARK: 在线补齐字幕

    private static let syncTimeout: TimeInterval = 30

    /// 一次已完成单元的磁盘快照指纹：用于在拉取 manifest / 字幕期间检测单元是否被删除、换档或同档重下。
    nonisolated struct SyncStamp: Equatable, Sendable {
        struct FileIdentity: Equatable, Sendable {
            var dev: Int32
            var ino: UInt64
            var birthSec: Int
            var birthNsec: Int
            var mtimeSec: Int
            var mtimeNsec: Int

            static func read(_ url: URL, includeMtime: Bool = true) -> FileIdentity? {
                var st = stat()
                guard stat(url.path, &st) == 0 else { return nil }
                return FileIdentity(
                    dev: st.st_dev,
                    ino: st.st_ino,
                    birthSec: st.st_birthtimespec.tv_sec,
                    birthNsec: st.st_birthtimespec.tv_nsec,
                    mtimeSec: includeMtime ? st.st_mtimespec.tv_sec : 0,
                    mtimeNsec: includeMtime ? st.st_mtimespec.tv_nsec : 0
                )
            }
        }

        var profile: String
        var fileExtension: String
        var exportId: String?
        var createdAt: Date
        var completedAt: Date?
        var dirIdentity: FileIdentity
        var playbackIdentity: FileIdentity
        var subtitles: [OfflinePlaybackSpec.Subtitle]
        var fonts: [String]
    }

    private nonisolated static func diskNormalizedDate(_ date: Date) -> Date {
        (try? OfflineDisk.decoder.decode([Date].self, from: OfflineDisk.encoder.encode([date])).first) ?? date
    }

    private nonisolated static func matchesUnitInstance(_ expected: OfflineUnit, diskUnit: OfflineUnit) -> Bool {
        diskUnit.playable
            && diskUnit.profile == expected.profile
            && diskUnit.fileExtension == expected.fileExtension
            && diskUnit.exportId == expected.exportId
            && diskUnit.createdAt == diskNormalizedDate(expected.createdAt)
            && diskUnit.completedAt == expected.completedAt.map(diskNormalizedDate)
    }

    private nonisolated static func readSyncStampLocked(ownerKey: String, unit: OfflineUnit) -> (stamp: SyncStamp, spec: OfflinePlaybackSpec)? {
        let unitDir = OfflineDisk.unitDir(ownerKey, unit.mediaItemId, unit.fileId)
        let unitFile = OfflineDisk.unitFile(ownerKey, unit.mediaItemId, unit.fileId)
        let playbackFile = OfflineDisk.playbackFile(ownerKey, unit.mediaItemId, unit.fileId)
        guard let liveUnit = OfflineDisk.read(OfflineUnit.self, from: unitFile),
              matchesUnitInstance(unit, diskUnit: liveUnit),
              let spec = OfflineDisk.read(OfflinePlaybackSpec.self, from: playbackFile),
              let dirIdentity = SyncStamp.FileIdentity.read(unitDir, includeMtime: false),
              let playbackIdentity = SyncStamp.FileIdentity.read(playbackFile, includeMtime: true) else { return nil }
        let stamp = SyncStamp(
            profile: liveUnit.profile,
            fileExtension: liveUnit.fileExtension,
            exportId: liveUnit.exportId,
            createdAt: liveUnit.createdAt,
            completedAt: liveUnit.completedAt,
            dirIdentity: dirIdentity,
            playbackIdentity: playbackIdentity,
            subtitles: spec.subtitles,
            fonts: spec.fonts
        )
        return (stamp, spec)
    }

    /// 在发出 `/offline/manifest` 请求前先读取一次磁盘快照指纹，防止 manifest 慢网期间单元被删除并同档重下。
    nonisolated static func readSyncStamp(ownerKey: String, unit: OfflineUnit) async throws -> SyncStamp? {
        guard unit.playable else { return nil }
        return try await OfflineDisk.perform {
            readSyncStampLocked(ownerKey: ownerKey, unit: unit)?.stamp
        }
    }

    /// 已完成本机副本的在线字幕补齐（#1336）：
    /// 只补齐服务端外挂文字字幕（含缺失的 ASS 字体），不碰视频文件、不重抽内封轨、不改既有默认选轨。
    /// 先把全部待下字幕与字体拉进内存，任一步失败直接抛出，盘上原有 `subs/` 与 `playback.json` 保持不动；
    /// 全部拉完后再在 `OfflineDisk.queue` 上核对单元快照指纹并原子落盘，最后清理不再引用的旧外挂字幕文件。
    @discardableResult
    nonisolated static func syncSubtitles(
        ownerKey: String,
        unit: OfflineUnit,
        manifest: API.OfflineManifestView,
        api: APIClient,
        expectedStamp: SyncStamp? = nil
    ) async throws -> Bool {
        try await syncSubtitlesOutcome(
            ownerKey: ownerKey,
            unit: unit,
            manifest: manifest,
            api: api,
            expectedStamp: expectedStamp
        ).changed
    }

    nonisolated static func syncSubtitlesOutcome(
        ownerKey: String,
        unit: OfflineUnit,
        manifest: API.OfflineManifestView,
        api: APIClient,
        expectedStamp: SyncStamp? = nil
    ) async throws -> OfflineSubtitleSync.Outcome {
        guard let serverFile = manifest.item.files.first(where: { $0.id == unit.fileId }) else {
            return .skipped(.missingServerFile)
        }
        return try await syncSubtitlesOutcome(
            ownerKey: ownerKey,
            unit: unit,
            manifestFileId: manifest.fileId,
            unavailableReason: manifest.unavailableReason,
            manifestAudioTracks: manifest.audioTracks,
            manifestDefaultAudio: manifest.defaultAudio,
            manifestSubtitles: manifest.subtitles,
            fontsUrl: manifest.fontsUrl,
            serverFile: serverFile,
            expectedStamp: expectedStamp
        ) { path, timeout in
            try await Self.fetch(path, api: api, timeout: timeout)
        }
    }

    @discardableResult
    nonisolated static func syncSubtitles(
        ownerKey: String,
        unit: OfflineUnit,
        manifestFileId: Int,
        unavailableReason: String? = nil,
        manifestAudioTracks: [API.AudioTrackView] = [],
        manifestDefaultAudio: String? = nil,
        manifestSubtitles: [API.OfflineSubtitleView],
        fontsUrl: String?,
        serverFile: API.LibraryFileView? = nil,
        expectedStamp: SyncStamp? = nil,
        fetch: @Sendable (String, TimeInterval) async throws -> Data
    ) async throws -> Bool {
        try await syncSubtitlesOutcome(
            ownerKey: ownerKey,
            unit: unit,
            manifestFileId: manifestFileId,
            unavailableReason: unavailableReason,
            manifestAudioTracks: manifestAudioTracks,
            manifestDefaultAudio: manifestDefaultAudio,
            manifestSubtitles: manifestSubtitles,
            fontsUrl: fontsUrl,
            serverFile: serverFile,
            expectedStamp: expectedStamp,
            fetch: fetch
        ).changed
    }

    nonisolated static func syncSubtitlesOutcome(
        ownerKey: String,
        unit: OfflineUnit,
        manifestFileId: Int,
        unavailableReason: String? = nil,
        manifestAudioTracks: [API.AudioTrackView] = [],
        manifestDefaultAudio: String? = nil,
        manifestSubtitles: [API.OfflineSubtitleView],
        fontsUrl: String?,
        serverFile: API.LibraryFileView? = nil,
        expectedStamp: SyncStamp? = nil,
        fetch: @Sendable (String, TimeInterval) async throws -> Data
    ) async throws -> OfflineSubtitleSync.Outcome {
        guard unit.playable else { return .skipped(.notPlayable) }
        guard manifestFileId == unit.fileId else { return .skipped(.fileIdMismatch) }
        let unitDir = OfflineDisk.unitDir(ownerKey, unit.mediaItemId, unit.fileId)
        let playbackFile = OfflineDisk.playbackFile(ownerKey, unit.mediaItemId, unit.fileId)
        let subsDir = unitDir.appending(path: "subs", directoryHint: .isDirectory)
        let fontsDir = unitDir.appending(path: "fonts", directoryHint: .isDirectory)

        enum PrePlanDiskState: Sendable {
            case unitUnavailable
            case stampMismatch
            case ready(stamp: SyncStamp, spec: OfflinePlaybackSpec, subFiles: Set<String>, fontFiles: Set<String>)
        }

        let diskState: PrePlanDiskState = try await OfflineDisk.perform {
            guard let current = readSyncStampLocked(ownerKey: ownerKey, unit: unit) else { return .unitUnavailable }
            if let expectedStamp, current.stamp != expectedStamp { return .stampMismatch }
            let subFiles = Set(OfflineDisk.children(subsDir).map(\.lastPathComponent))
            let fontFiles = Set(OfflineDisk.children(fontsDir).map(\.lastPathComponent))
            return .ready(stamp: current.stamp, spec: current.spec, subFiles: subFiles, fontFiles: fontFiles)
        }
        let state: (stamp: SyncStamp, spec: OfflinePlaybackSpec, subFiles: Set<String>, fontFiles: Set<String>)
        switch diskState {
        case .unitUnavailable:
            return .skipped(.unitUnavailable)
        case .stampMismatch:
            return .skipped(.stampMismatchBeforePlan)
        case let .ready(stamp, spec, subFiles, fontFiles):
            state = (stamp, spec, subFiles, fontFiles)
        }

        // 服务端无法构建 PlaybackPlan 时仍可能返回 HTTP 200 空清单：此时直接中止，绝不清掉已有字幕
        if let degraded = OfflineSubtitleSync.degradedManifestReason(
            unavailableReason: unavailableReason,
            audioTracks: manifestAudioTracks,
            defaultAudio: manifestDefaultAudio,
            manifestSubtitles: manifestSubtitles,
            serverFile: serverFile,
            existingSpec: state.spec
        ) {
            return .skipped(.degradedManifest(degraded))
        }

        let plan = OfflineSubtitleSync.plan(
            existing: state.spec.subtitles,
            manifestSubtitles: manifestSubtitles,
            existingSubFiles: state.subFiles
        )
        let hasASS = plan.subtitles.contains { $0.kind == "ass" }
        let downloadingASS = plan.downloads.contains {
            let lower = $0.fileName.lowercased()
            return lower.hasSuffix(".ass") || lower.hasSuffix(".ssa")
        }
        let shouldCheckFonts = hasASS && fontsUrl != nil && (state.spec.fonts.isEmpty || downloadingASS)

        guard !plan.downloads.isEmpty || plan.subtitles != state.spec.subtitles || !plan.obsoleteFiles.isEmpty || shouldCheckFonts else {
            return .skipped(.upToDate)
        }

        // 先把所有新字幕与缺失字体完整拉进内存；任一步失败都不触碰磁盘
        var fetchedSubs: [(fileName: String, data: Data)] = []
        fetchedSubs.reserveCapacity(plan.downloads.count)
        for download in plan.downloads {
            let data = try await fetch(download.url, syncTimeout)
            fetchedSubs.append((download.fileName, data))
        }

        var fetchedFonts: [(fileName: String, data: Data)] = []
        var syncedFontNames: [String] = []
        if shouldCheckFonts, let fontsUrl {
            let listData = try await fetch(fontsUrl, syncTimeout)
            let list = try APIClient.decoder.decode(APIEnvelope<API.PlaybackFontsView>.self, from: listData).data
            for url in list.fonts {
                let raw = URL(string: url)?.lastPathComponent.removingPercentEncoding ?? "font"
                let name = Self.safeName(raw)
                if !syncedFontNames.contains(name) { syncedFontNames.append(name) }
                if !state.fontFiles.contains(name) {
                    let data = try await fetch(url, syncTimeout)
                    fetchedFonts.append((name, data))
                }
            }
        }

        let initialStamp = state.stamp
        let subsToWrite = fetchedSubs
        let fontsToWrite = fetchedFonts
        let addedFonts = syncedFontNames
        let finalSubtitles = plan.subtitles
        let obsoleteFiles = plan.obsoleteFiles

        return try await OfflineDisk.perform {
            guard let live = readSyncStampLocked(ownerKey: ownerKey, unit: unit),
                  live.stamp == initialStamp else { return .skipped(.stampMismatchBeforeCommit) }
            var liveSpec = live.spec

            var writtenNewFiles: [URL] = []
            do {
                if !subsToWrite.isEmpty {
                    try FileManager.default.createDirectory(at: subsDir, withIntermediateDirectories: true)
                    for item in subsToWrite {
                        let target = subsDir.appending(path: item.fileName)
                        let existed = FileManager.default.fileExists(atPath: target.path)
                        try item.data.write(to: target, options: .atomic)
                        if !existed { writtenNewFiles.append(target) }
                    }
                }
                if !fontsToWrite.isEmpty {
                    try FileManager.default.createDirectory(at: fontsDir, withIntermediateDirectories: true)
                    for item in fontsToWrite {
                        let target = fontsDir.appending(path: item.fileName)
                        let existed = FileManager.default.fileExists(atPath: target.path)
                        try item.data.write(to: target, options: .atomic)
                        if !existed { writtenNewFiles.append(target) }
                    }
                }

                liveSpec.subtitles = finalSubtitles
                if !addedFonts.isEmpty {
                    var merged = liveSpec.fonts
                    for name in addedFonts where !merged.contains(name) { merged.append(name) }
                    liveSpec.fonts = merged
                }
                try OfflineDisk.write(liveSpec, to: playbackFile)
            } catch {
                for url in writtenNewFiles { OfflineDisk.remove(url) }
                throw error
            }

            let referenced = Set(liveSpec.subtitles.map(\.fileName))
            var removedCount = 0
            for obsolete in obsoleteFiles where !referenced.contains(obsolete) {
                OfflineDisk.remove(subsDir.appending(path: obsolete))
                removedCount += 1
            }
            return .updated(downloads: subsToWrite.count, removed: removedCount, fonts: fontsToWrite.count)
        }
    }
}

/// 通知：本机副本的外挂字幕补齐已完成落盘（#1358）。
/// `userInfo` 含 `ownerKey`（String）、`mediaItemId`（Int）、`fileId`（Int）、`outcome`（String）。
nonisolated extension Notification.Name {
    static let offlineSubtitlesDidSync = Notification.Name("MovieClaw.offlineSubtitlesDidSync")
}

/// 已下载本机副本的在线字幕补齐调度（按账号+文件实例去重，同一时刻只跑一次）。
@MainActor
@Observable
final class OfflineSubtitleSync {
    static let shared = OfflineSubtitleSync()

    nonisolated enum DegradedReason: String, Sendable, Equatable {
        case unavailableReason = "unavailable_reason"
        case emptyPlan = "empty_plan"
        case missingAudioTracks = "missing_audio_tracks"
        case serverFileNotInPlace = "server_file_not_in_place"
        case serverAudioMissingInManifest = "server_audio_missing_in_manifest"
        case externalSubtitlesMissingInManifest = "external_subtitles_missing_in_manifest"
    }

    nonisolated enum SkipReason: Sendable, Equatable {
        case notPlayable
        case fileIdMismatch
        case missingServerFile
        case unitUnavailable
        case stampMismatchBeforePlan
        case degradedManifest(DegradedReason)
        case upToDate
        case stampMismatchBeforeCommit

        var diagnosticLabel: String {
            switch self {
            case .notPlayable: "not_playable"
            case .fileIdMismatch: "file_id_mismatch"
            case .missingServerFile: "missing_server_file"
            case .unitUnavailable: "unit_unavailable"
            case .stampMismatchBeforePlan: "stamp_mismatch_before_plan"
            case let .degradedManifest(reason): "degraded_manifest(\(reason.rawValue))"
            case .upToDate: "up_to_date"
            case .stampMismatchBeforeCommit: "stamp_mismatch_before_commit"
            }
        }
    }

    nonisolated enum Outcome: Sendable, Equatable {
        case updated(downloads: Int, removed: Int, fonts: Int)
        case skipped(SkipReason)
        case failed(stage: String, detail: String)

        var changed: Bool {
            if case .updated = self { return true }
            return false
        }

        var diagnosticSummary: String {
            switch self {
            case let .updated(downloads, removed, fonts):
                "updated(downloads=\(downloads),removed=\(removed),fonts=\(fonts))"
            case let .skipped(reason):
                "skipped=\(reason.diagnosticLabel)"
            case let .failed(stage, detail):
                "failed(\(stage))=\(detail)"
            }
        }
    }

    nonisolated enum WaitResult: Sendable, Equatable {
        case completed(Outcome)
        case timedOut
        case notPlayable

        var diagnosticSummary: String {
            switch self {
            case let .completed(outcome): outcome.diagnosticSummary
            case .timedOut: "timed_out"
            case .notPlayable: "skipped=not_playable"
            }
        }
    }

    nonisolated struct Plan: Sendable, Equatable {
        nonisolated struct Download: Sendable, Equatable {
            var fileName: String
            var url: String
        }

        var subtitles: [OfflinePlaybackSpec.Subtitle]
        var downloads: [Download]
        var obsoleteFiles: [String]
    }

    nonisolated static let supportedExternalFormats: Set<String> = ["srt", "subrip", "vtt", "webvtt", "ass", "ssa"]

    private static let logger = Logger(subsystem: "io.movieclaw.app", category: "offline.subtitles")

    @ObservationIgnored private var inFlight: [String: Task<Outcome, Never>] = [:]
    /// 每个 `(ownerKey|fileId)` 的落盘序号：供 `PlaybackController.startLocal` 消除读盘与发通知之间的极窄竞态窗口。
    @ObservationIgnored private var commitEpochs: [String: Int] = [:]
    /// 当前正在同步中的 `(ownerKey|fileId)` 集合：供播放器字幕菜单与本机副本行实时显示同步中态（#1387）。
    private(set) var activeFileKeys: Set<String> = []

    private init() {}

    func commitEpoch(ownerKey: String, fileId: Int) -> Int {
        commitEpochs["\(ownerKey)|\(fileId)", default: 0]
    }

    func isSyncing(ownerKey: String, fileId: Int) -> Bool {
        activeFileKeys.contains("\(ownerKey)|\(fileId)")
    }

    /// 详情页服务端文件里的外挂文字字幕 `sourceRef` 集合（跳过图形字幕 `.sup`/`.sub`/`.idx`）。
    nonisolated static func externalSubtitleRefs(in file: API.LibraryFileView) -> Set<String> {
        Set(file.subtitleStreams.compactMap { stream -> String? in
            guard stream.external, let name = stream.fileName, !name.isEmpty else { return nil }
            let ext = (stream.codec ?? (name as NSString).pathExtension).lowercased()
            guard supportedExternalFormats.contains(ext) else { return nil }
            return "external:\(name)"
        })
    }

    /// 详情页在线刷新后快速判断是否需要补齐外挂字幕（内封轨不参与比较，无变化时不发额外请求）。
    nonisolated static func needsSync(localSpec: OfflinePlaybackSpec?, serverFile: API.LibraryFileView) -> Bool {
        guard let localSpec else { return false }
        let localExternal = Set(localSpec.subtitles.map(\.sourceRef).filter { $0.hasPrefix("external:") })
        return localExternal != externalSubtitleRefs(in: serverFile)
    }

    /// 判定 `/offline/manifest` 是否为降级 HTTP 200 空清单（如文件缺失、需转码同意、被策略拒绝、原盘等），
    /// 并返回具体降级原因（`nil` 表示正常清单）。此类响应缺少完整播放计划，绝对不能拿空 `subtitles` 去清理本机已有字幕。
    nonisolated static func degradedManifestReason(
        unavailableReason: String?,
        audioTracks: [API.AudioTrackView],
        defaultAudio: String?,
        manifestSubtitles: [API.OfflineSubtitleView],
        serverFile: API.LibraryFileView?,
        existingSpec: OfflinePlaybackSpec
    ) -> DegradedReason? {
        if let reason = unavailableReason, !reason.isEmpty { return .unavailableReason }
        if audioTracks.isEmpty && defaultAudio == nil && manifestSubtitles.isEmpty { return .emptyPlan }
        if (!existingSpec.audioTracks.isEmpty || existingSpec.defaultAudio != nil)
            && audioTracks.isEmpty && defaultAudio == nil {
            return .missingAudioTracks
        }
        if let serverFile {
            if serverFile.missing || serverFile.state != "in_place" { return .serverFileNotInPlace }
            if !(serverFile.audioStreams ?? []).isEmpty && audioTracks.isEmpty && defaultAudio == nil {
                return .serverAudioMissingInManifest
            }
            if !externalSubtitleRefs(in: serverFile).isEmpty && manifestSubtitles.allSatisfy(\.embedded) {
                return .externalSubtitlesMissingInManifest
            }
        }
        return nil
    }

    nonisolated static func isDegradedManifest(
        unavailableReason: String?,
        audioTracks: [API.AudioTrackView],
        defaultAudio: String?,
        manifestSubtitles: [API.OfflineSubtitleView],
        serverFile: API.LibraryFileView?,
        existingSpec: OfflinePlaybackSpec
    ) -> Bool {
        degradedManifestReason(
            unavailableReason: unavailableReason,
            audioTracks: audioTracks,
            defaultAudio: defaultAudio,
            manifestSubtitles: manifestSubtitles,
            serverFile: serverFile,
            existingSpec: existingSpec
        ) != nil
    }

    /// 新增外挂字幕的稳定落盘文件名：与初始打包的 `0-chi.srt` 不冲突，同一 `trackRef` 幂等。
    nonisolated static func syncedSubtitleFileName(trackRef: String, language: String?, format: String) -> String {
        let digest = SHA256.hash(data: Data(trackRef.utf8))
        let hash = digest.prefix(4).map { String(format: "%02x", $0) }.joined()
        let lang = OfflinePackager.safeName(language ?? "und")
        let ext = OfflinePackager.safeName(format.lowercased())
        return "sync-\(hash)-\(lang).\(ext)"
    }

    /// 计算在线补齐计划（纯逻辑）：
    /// - 转码档原本存盘的内封轨（`sourceRef` 以 `embedded:` 开头）原样保留，不重抽、不删除；
    /// - 已有外挂字幕保留原 `ref` / `fileName` / `isDefault`（若盘上文件缺失则重新拉回）；
    /// - 新增外挂字幕一律 `isDefault = false`（不改变既有默认选轨）；
    /// - 服务端已删的外挂字幕进入 `obsoleteFiles`，等新 `playback.json` 落盘后再清理。
    nonisolated static func plan(
        existing: [OfflinePlaybackSpec.Subtitle],
        manifestSubtitles: [API.OfflineSubtitleView],
        existingSubFiles: Set<String>
    ) -> Plan {
        let preservedEmbedded = existing.filter { $0.sourceRef.hasPrefix("embedded:") }
        var existingExternalByRef: [String: OfflinePlaybackSpec.Subtitle] = [:]
        for sub in existing where !sub.sourceRef.hasPrefix("embedded:") && existingExternalByRef[sub.sourceRef] == nil {
            existingExternalByRef[sub.sourceRef] = sub
        }

        var seenRefs: Set<String> = []
        var nextExternal: [OfflinePlaybackSpec.Subtitle] = []
        var downloads: [Plan.Download] = []

        for sub in manifestSubtitles where !sub.embedded {
            guard seenRefs.insert(sub.trackRef).inserted else { continue }
            let fmt = sub.format.lowercased()
            let kind = (fmt == "ass" || fmt == "ssa") ? "ass" : "vtt"
            if let prev = existingExternalByRef[sub.trackRef] {
                nextExternal.append(.init(
                    ref: prev.ref,
                    fileName: prev.fileName,
                    kind: kind,
                    language: sub.language,
                    title: sub.title,
                    isDefault: prev.isDefault,
                    isForced: sub.isForced,
                    isAi: sub.isAi,
                    sourceRef: sub.trackRef
                ))
                if !existingSubFiles.contains(prev.fileName) {
                    downloads.append(.init(fileName: prev.fileName, url: sub.url))
                }
            } else {
                let fileName = syncedSubtitleFileName(trackRef: sub.trackRef, language: sub.language, format: fmt)
                nextExternal.append(.init(
                    ref: "external:\(fileName)",
                    fileName: fileName,
                    kind: kind,
                    language: sub.language,
                    title: sub.title,
                    isDefault: false,
                    isForced: sub.isForced,
                    isAi: sub.isAi,
                    sourceRef: sub.trackRef
                ))
                downloads.append(.init(fileName: fileName, url: sub.url))
            }
        }

        let finalSubtitles = preservedEmbedded + nextExternal
        let referenced = Set(finalSubtitles.map(\.fileName))
        var obsoleteSeen: Set<String> = []
        let obsoleteFiles = existing.compactMap { sub -> String? in
            guard !sub.sourceRef.hasPrefix("embedded:"), !referenced.contains(sub.fileName),
                  obsoleteSeen.insert(sub.fileName).inserted else { return nil }
            return sub.fileName
        }
        return Plan(subtitles: finalSubtitles, downloads: downloads, obsoleteFiles: obsoleteFiles)
    }

    /// 等待一个独立后台任务最多 `timeout` 秒：超时或调用方被取消时立即返回（不取消 `task` 本身，留后台收尾）。
    /// 注意：不能用 `withTaskGroup` 包 `await task.value`，因为 `await task.value` 不响应子任务取消，
    /// `withTaskGroup` 会一直阻塞到慢网任务结束。
    nonisolated static func awaitBounded(_ task: Task<Void, Never>, timeout: TimeInterval) async {
        _ = await awaitBoundedValue(task, timeout: timeout)
    }

    private nonisolated final class BoundedWaitState<T: Sendable>: @unchecked Sendable {
        private let lock = NSLock()
        private var continuation: CheckedContinuation<T?, Never>?
        private var finished = false
        private var timer: Task<Void, Never>?
        private var observer: Task<Void, Never>?

        func install(
            continuation: CheckedContinuation<T?, Never>,
            task: Task<T, Never>,
            timeout: TimeInterval
        ) {
            lock.lock()
            if finished {
                lock.unlock()
                continuation.resume(returning: nil)
                return
            }
            self.continuation = continuation
            timer = Task {
                try? await Task.sleep(for: .seconds(timeout))
                self.finish(with: nil)
            }
            observer = Task {
                let value = await task.value
                self.finish(with: value)
            }
            lock.unlock()
        }

        func finish(with value: T?) {
            let cont: CheckedContinuation<T?, Never>?
            let t: Task<Void, Never>?
            let o: Task<Void, Never>?
            lock.lock()
            if finished {
                cont = nil; t = nil; o = nil
            } else {
                finished = true
                cont = continuation
                continuation = nil
                t = timer
                timer = nil
                o = observer
                observer = nil
            }
            lock.unlock()
            t?.cancel()
            o?.cancel()
            cont?.resume(returning: value)
        }
    }

    nonisolated static func awaitBoundedValue<T: Sendable>(_ task: Task<T, Never>, timeout: TimeInterval) async -> T? {
        guard timeout > 0 else { return nil }
        let state = BoundedWaitState<T>()
        return await withTaskCancellationHandler {
            await withCheckedContinuation { continuation in
                state.install(continuation: continuation, task: task, timeout: timeout)
            }
        } onCancel: {
            state.finish(with: nil)
        }
    }

    /// 后台触发一次字幕补齐（同账号同文件实例已有任务在跑时直接复用，不重复请求）。
    func sync(unit: OfflineUnit, ownerKey: String, api: APIClient) {
        _ = startTask(unit: unit, ownerKey: ownerKey, api: api)
    }

    /// 触发字幕补齐并最多等待 `timeout` 秒；超时或调用方取消时立即结束等待、不取消后台同步，返回结构化结果供诊断记录。
    @discardableResult
    func syncWaiting(unit: OfflineUnit, ownerKey: String, api: APIClient, timeout: Double = 2) async -> WaitResult {
        guard let task = startTask(unit: unit, ownerKey: ownerKey, api: api) else { return .notPlayable }
        guard let outcome = await Self.awaitBoundedValue(task, timeout: timeout) else { return .timedOut }
        return .completed(outcome)
    }

    /// 触发字幕补齐并等待完整结果（同账号同文件实例已有任务在跑时直接复用，不重复请求；供字幕菜单打开/手动刷新与本机行长按同步使用，#1387）。
    @discardableResult
    func syncOutcome(unit: OfflineUnit, ownerKey: String, api: APIClient) async -> Outcome? {
        guard let task = startTask(unit: unit, ownerKey: ownerKey, api: api) else { return nil }
        return await task.value
    }

    private func startTask(unit: OfflineUnit, ownerKey: String, api: APIClient) -> Task<Outcome, Never>? {
        guard unit.playable else { return nil }
        let fileKey = "\(ownerKey)|\(unit.fileId)"
        let key = "\(fileKey)|\(unit.profile)|\(unit.createdAt.timeIntervalSince1970)|\(unit.completedAt?.timeIntervalSince1970 ?? -1)"
        if let existing = inFlight[key] { return existing }
        activeFileKeys.insert(fileKey)
        let task = Task<Outcome, Never> {
            defer {
                self.inFlight.removeValue(forKey: key)
                let prefix = "\(fileKey)|"
                if !self.inFlight.keys.contains(where: { $0.hasPrefix(prefix) }) {
                    self.activeFileKeys.remove(fileKey)
                }
            }
            var stage = "stamp"
            let outcome: Outcome
            do {
                guard let expectedStamp = try await OfflinePackager.readSyncStamp(ownerKey: ownerKey, unit: unit) else {
                    outcome = .skipped(.unitUnavailable)
                    self.recordOutcome(outcome, ownerKey: ownerKey, unit: unit)
                    return outcome
                }
                stage = "manifest"
                let manifest = try await api.offlineManifest(fileId: unit.fileId)
                stage = "sync"
                outcome = try await OfflinePackager.syncSubtitlesOutcome(
                    ownerKey: ownerKey,
                    unit: unit,
                    manifest: manifest,
                    api: api,
                    expectedStamp: expectedStamp
                )
            } catch {
                // 失败保留本机原有字幕与 playback.json，不阻断播放或浏览，但必须记录原因供排查（#1358）
                outcome = .failed(stage: stage, detail: Self.diagnosticError(error))
            }
            self.recordOutcome(outcome, ownerKey: ownerKey, unit: unit)
            return outcome
        }
        inFlight[key] = task
        return task
    }

    private func recordOutcome(_ outcome: Outcome, ownerKey: String, unit: OfflineUnit) {
        let summary = outcome.diagnosticSummary
        let fileId = unit.fileId
        let profile = unit.profile
        switch outcome {
        case .updated:
            Self.logger.info("offline_sub_sync file=\(fileId, privacy: .public) profile=\(profile, privacy: .public) \(summary, privacy: .public)")
            commitEpochs["\(ownerKey)|\(fileId)", default: 0] += 1
            NotificationCenter.default.post(
                name: .offlineSubtitlesDidSync,
                object: nil,
                userInfo: [
                    "ownerKey": ownerKey,
                    "mediaItemId": unit.mediaItemId,
                    "fileId": fileId,
                    "outcome": summary,
                ]
            )
        case .skipped:
            Self.logger.notice("offline_sub_sync file=\(fileId, privacy: .public) profile=\(profile, privacy: .public) \(summary, privacy: .public)")
        case .failed:
            Self.logger.warning("offline_sub_sync file=\(fileId, privacy: .public) profile=\(profile, privacy: .public) \(summary, privacy: .public)")
        }
        #if DEBUG
        FileHandle.standardError.write(Data("[OfflineSubSync] file=\(fileId) profile=\(profile) \(summary)\n".utf8)) // i18n-ignore: developer diagnostics
        #endif
    }

    private nonisolated static func diagnosticError(_ error: Error) -> String {
        switch error {
        case let APIError.http(status, _, code, _):
            code.map { "http(\(status),\($0))" } ?? "http(\(status))"
        case APIError.timeout:
            "timeout"
        case let APIError.network(message):
            "network(\(message))"
        case let APIError.decoding(message):
            "decoding(\(message))"
        case let urlError as URLError:
            "url(\(urlError.code.rawValue))"
        case is CancellationError:
            "cancelled"
        default:
            String(describing: type(of: error)) + ":" + error.localizedDescription
        }
    }
}
#endif
