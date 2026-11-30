#if os(iOS)
import Foundation
import UIKit

/// 离线下载（docs/design/offline-download.md §5.4）：系统后台下载会话 + 期望状态与对账。
///
/// - **后台下载会话**：App 被挂起、锁屏都照常下（传输在系统进程里）；一次只下一个
///   （`httpMaximumConnectionsPerHost = 1`：家里上行有限，串行让第一集最早能看）。
/// - **期望状态**：要下什么记在每个单元的 `unit.json`；会话里实际有哪些任务由**对账**补齐——
///   启动、回前台、连上服务器、后台事件唤醒、任务结束、删除、改设置都对一次。崩溃、被系统杀、
///   用户强退（系统会取消全部任务、附续传数据）后都能自愈。
/// - **鉴权**：请求头带这个账号的设备令牌（不过期），不用 12 小时有效的播放签名；切了账号，
///   别的账号的下载照常继续。
/// - **准备**：视频之外的东西（清单、字幕、字体、图片、转码导出）要在线、在前台先拉好。
/// - **顺序**（§5.5）：系统按任务交上去的先后开始、不认 `priority`（模拟器实测），所以任务一律按下载顺序交；
///   换顺序就把任务取消（带续传数据）、按新顺序重交。只在前台做：后台新交的任务会被系统推迟。
@MainActor
final class OfflineDownloader {
    static let shared = OfflineDownloader()

    /// 两个后台会话：只用 Wi-Fi 的、蜂窝也可以的。网络策略按会话定（请求本身都放开）：改设置时把进行中的任务
    /// 带续传数据挪到另一个会话，接着下（续传数据里的请求带不了新的网络策略）
    static let wifiSessionIdentifier = "io.movieclaw.offline"
    static let anySessionIdentifier = "io.movieclaw.offline.cellular"
    static let sessionIdentifiers: Set<String> = [wifiSessionIdentifier, anySessionIdentifier]

    /// 系统在后台唤醒 App 交付下载事件时给的收尾回调（按会话标识存，AppDelegate 存进来，事件处理完调用）
    var backgroundCompletions: [String: () -> Void] = [:]

    private let delegate = OfflineSessionDelegate()
    private lazy var wifiSession = makeSession(Self.wifiSessionIdentifier, cellular: false)
    private lazy var anySession = makeSession(Self.anySessionIdentifier, cellular: true)
    private var sessions: [URLSession] { [wifiSession, anySession] }
    /// 新任务建在哪个会话里（按「使用蜂窝网络下载」）
    private var session: URLSession { OfflineSettings.allowCellular ? anySession : wifiSession }

    private func makeSession(_ identifier: String, cellular: Bool) -> URLSession {
        let config = URLSessionConfiguration.background(withIdentifier: identifier)
        config.allowsCellularAccess = cellular
        config.allowsExpensiveNetworkAccess = cellular
        config.allowsConstrainedNetworkAccess = cellular
        config.sessionSendsLaunchEvents = true
        config.isDiscretionary = false
        config.httpMaximumConnectionsPerHost = 1
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        // 边转边下时转码一时没产出的空档要扛得住；整个资源允许挂七天（离线前一晚点下、慢慢下完）
        config.timeoutIntervalForRequest = 120
        config.timeoutIntervalForResource = 7 * 24 * 3600
        config.httpAdditionalHeaders = ["User-Agent": APIClient.userAgent]
        let queue = OperationQueue()
        queue.maxConcurrentOperationCount = 1
        queue.name = identifier
        return URLSession(configuration: config, delegate: delegate, delegateQueue: queue)
    }

    private var store: OfflineStore { .shared }
    /// 正在准备的单元（一次一个）
    private var preparing: Int?
    private var reconcileTask: Task<Void, Never>?
    private var reconcileAgain = false
    /// 正在取消任务、存续传数据的单元（暂停、调顺序）：对账先跳过它们
    private var pausing: Set<Int> = []
    /// 调顺序时重交任务（一次一轮，后一轮等前一轮取消完）
    private var resequencing: Task<Void, Never>?
    /// 趁排第一的重连空当先开始、被叫停的单元：等排第一的（`heldFor`）重新收到数据再交，不然交了又趁空当开始
    private var heldBack: Set<Int> = []
    private var heldFor: Int?
    /// 到点重试的定时（前台时；后台靠系统的定时开始）
    private var retryTimer: Task<Void, Never>?

    static var signedOutMessage: String { String(localized: .offlineErrorSignedOut) }

    /// App 启动时调：重建同名的后台会话，系统据此把上次没交付的事件（后台完成的下载）交给我们
    func activate() {
        _ = wifiSession
        _ = anySession
    }

    /// 全部任务（两个会话）
    private func allTasks() async -> [URLSessionTask] {
        var tasks: [URLSessionTask] = []
        for session in sessions { tasks += await session.allTasks }
        return tasks
    }

    /// 开关「使用蜂窝网络下载」（设置菜单、「等待 Wi-Fi」提示里的按钮）
    func setAllowCellular(_ value: Bool) {
        guard value != store.allowCellular else { return }
        store.setAllowCellular(value)
        applyNetworkSettings()
    }

    /// 改了「使用蜂窝网络下载」：进行中的任务带续传数据取消，对账时在对的会话里接着下
    private func applyNetworkSettings() {
        guard let key = store.key else { return }
        let other = OfflineSettings.allowCellular ? wifiSession : anySession
        Task {
            for task in await other.allTasks {
                guard let tag = OfflineTaskTag(task.taskDescription), tag.owner == key,
                      let download = task as? URLSessionDownloadTask else { continue }
                let resumeFile = OfflineDisk.resumeDataFile(key, tag.item, tag.file)
                let data = await download.cancelByProducingResumeData()
                if let data { try? data.write(to: resumeFile, options: .atomic) }
            }
            reconcile(reason: "network-settings")
        }
    }


    // MARK: 发起

    enum StartError: LocalizedError {
        case unsupported
        /// ``estimated``：需要的大小里含转码档的预计值（原画是精确的文件大小）
        case noSpace(needed: Int64, available: Int64, estimated: Bool)
        case unavailable(String)

        var errorDescription: String? {
            switch self {
            case .unsupported: String(localized: .offlineErrorUnsupported(ClientPlatform.deviceName))
            case let .noSpace(needed, available, estimated):
                String(localized: .offlineErrorNoSpace(ClientPlatform.deviceName, (estimated ? "≈ " : "") + ByteCountFormatter.string(fromByteCount: needed, countStyle: .file),
                                                ByteCountFormatter.string(fromByteCount: available, countStyle: .file)))
            case let .unavailable(reason): reason
            }
        }
    }

    /// 下载一个播放单元：清单已拉好（选档 sheet 里拉的），按选中的档位开始。已经在下 / 下完的同档不重复
    func start(manifest: API.OfflineManifestView, profile: API.OfflineProfileView) throws {
        guard let owner = store.owner, store.serverSupported else { throw StartError.unsupported }
        if let reason = manifest.unavailableReason { throw StartError.unavailable(reason) }
        if let existing = store.units[manifest.fileId], existing.profile == profile.profile,
           existing.state != .failed, !existing.damaged {
            return
        }
        let needed = Int64(profile.expectedBytes) + OfflineSettings.reserveBytes
        if let available = OfflineDisk.availableBytes, available < needed {
            throw StartError.noSpace(needed: needed, available: available, estimated: profile.profile != "original")
        }
        store.ensureOwnerOnDisk()
        // 换档（比如原画改 720p）：旧的那份连同任务一起去掉，条目的展示数据与本机进度留着
        if let existing = store.units[manifest.fileId] {
            cancelTask(fileId: existing.fileId)
            store.removeUnit(fileId: existing.fileId, keepItem: true)
        }
        let summary = OfflineItemSummary(
            mediaItemId: manifest.mediaItemId,
            libraryId: manifest.libraryId,
            libraryName: manifest.library.name,
            libraryKind: manifest.library.kind,
            kind: manifest.item.kind,
            title: manifest.item.title,
            year: manifest.item.year,
            posterUrl: manifest.item.posterUrl,
            backdropUrl: manifest.item.backdropUrl,
            primaryAspect: manifest.item.primaryAspect,
            addedAt: Date()
        )
        store.upsertSummary(summary)
        let unit = OfflineUnit(
            fileId: manifest.fileId,
            mediaItemId: manifest.mediaItemId,
            season: manifest.seasonNumber,
            episode: manifest.episodeNumber,
            profile: profile.profile,
            profileLabel: profile.label,
            state: .preparing,
            expectedBytes: Int64(profile.expectedBytes),
            fileExtension: profile.profile == "original" ? Self.fileExtension(manifest.container) : "mp4",
            stillUrl: manifest.season?.episodes.first { $0.episodeNumber == manifest.episodeNumber }?.stillUrl,
            createdAt: Date()
        )
        store.upsert(unit)
        OfflineSettings.lastProfile = profile.profile
        Task { await prepare(unit, manifest: manifest, owner: owner) }
    }

    private static func fileExtension(_ container: String?) -> String {
        let raw = (container ?? "").lowercased()
        let known = ["mp4", "mkv", "m4v", "mov", "ts", "m2ts", "avi", "webm", "flv", "wmv", "mpg", "mpeg", "iso", "rmvb"]
        if known.contains(raw) { return raw }
        if raw == "matroska" { return "mkv" }
        return raw.isEmpty ? "mkv" : raw.filter(\.isLetter).prefix(5).description
    }

    // MARK: 准备（在线、前台）

    private func api(for owner: OfflineOwner) -> APIClient? {
        let server = ServerAddress(origin: owner.origin)
        guard let token = TokenVault.token(server: server, username: owner.username) else { return nil }
        return APIClient(server: server, token: token)
    }

    /// 拉齐视频之外的东西：展示数据、字幕、字体、图片；转码档再建导出。都齐了才建视频下载任务
    private func prepare(_ unit: OfflineUnit, manifest given: API.OfflineManifestView?, owner: OfflineOwner) async {
        // 一次只准备一个；同一个单元也不能并发准备（换档时新旧两个打包器会写同一个目录）
        guard preparing == nil else { return }
        preparing = unit.fileId
        defer {
            preparing = nil
            reconcile(reason: "prepared")
        }
        guard let api = api(for: owner) else {
            fail(unit.fileId, Self.signedOutMessage, retryable: true)
            return
        }
        do {
            let manifest: API.OfflineManifestView = if let given { given } else { try await api.offlineManifest(fileId: unit.fileId) }
            guard store.key == owner.key else { return }  // 准备途中换了账号：留给它自己的账号下次对账
            try await OfflinePackager(api: api, ownerKey: owner.key, manifest: manifest, unit: unit).run()
            guard store.key == owner.key, var current = store.units[unit.fileId], current.state == .preparing,
                  current.profile == unit.profile else { return }
            // 整批下载先建的单元没有剧照：拿到完整清单后补上
            if current.stillUrl == nil {
                current.stillUrl = manifest.season?.episodes.first { $0.episodeNumber == manifest.episodeNumber }?.stillUrl
            }
            if current.profile != "original" {
                let export = try await api.offlineExportsCreate(body: .init(fileId: unit.fileId, profile: current.profile, audioTrack: manifest.defaultAudio))
                guard store.key == owner.key, store.units[unit.fileId]?.state == .preparing else { return }
                current.exportId = export.exportId
                if export.expectedBytes > 0 { current.expectedBytes = Int64(export.expectedBytes) }
            }
            current.state = .queued
            current.error = nil
            store.upsert(current)
            // 视频任务由收尾的对账按下载顺序交（它可能要排在已交的任务前面）
            ServerReachability.shared.catalogChanged()
        } catch let error as APIError {
            guard store.key == owner.key else { return }
            switch error.status {
            case 400, 422: fail(unit.fileId, error.localizedDescription, retryable: false)
            case 403: fail(unit.fileId, String(localized: .offlineErrorNotAllowed), retryable: false)
            case 404: fail(unit.fileId, String(localized: .offlineErrorMissingOnServer), retryable: false)
            default: fail(unit.fileId, error.localizedDescription, retryable: true)
            }
        } catch is CancellationError {
            // 不是这个任务本身被取消（APIClient 把 URLError.cancelled 也映射成它）：按可重试失败退避，
            // 不然对账立刻又来准备一次，原地打转
            if !Task.isCancelled, store.key == owner.key { fail(unit.fileId, String(localized: .offlineErrorPrepareInterrupted), retryable: true) }
        } catch {
            guard store.key == owner.key else { return }
            fail(unit.fileId, error.localizedDescription, retryable: true)
        }
    }

    // MARK: 视频下载任务

    /// 续传数据是不是发往这个地址的（协议、主机、端口相同）。读不出地址时当作相同（照旧续传）
    nonisolated static func resumeData(_ data: Data, matches url: URL) -> Bool {
        let key = "NSURLSessionDownloadURL"
        var recorded: String?
        if let plist = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any] {
            recorded = plist[key] as? String
        }
        if recorded == nil, let archived = try? NSKeyedUnarchiver.unarchivedObject(
            ofClasses: [NSDictionary.self, NSString.self, NSNumber.self, NSData.self, NSURL.self], from: data
        ) as? [String: Any] {
            recorded = (archived[key] as? String) ?? (archived[key] as? URL)?.absoluteString
        }
        guard let recorded, let old = URL(string: recorded) else { return true }
        return ServerRoutes.key(old) == ServerRoutes.key(url)
    }

    private func contentURL(_ unit: OfflineUnit, origin: URL) -> URL? {
        if unit.profile == "original" {
            return origin.appending(path: "api/v1/offline/files/\(unit.fileId)/content")
        }
        guard let exportId = unit.exportId else { return nil }
        return origin.appending(path: "api/v1/offline/exports/\(exportId)/content")
    }

    private func createTask(_ unit: OfflineUnit, owner: OfflineOwner) {
        let server = ServerAddress(origin: owner.origin)
        // 发到这台服务器当前选中的地址（在家内网、出门外网）：每次（重新）建任务时定，续传断了重建也跟着换
        guard let token = TokenVault.token(server: server, username: owner.username),
              let url = contentURL(unit, origin: ServerRoutes.shared.origin(for: server)) else {
            fail(unit.fileId, Self.signedOutMessage, retryable: true)
            return
        }
        let resumeFile = OfflineDisk.resumeDataFile(owner.key, unit.mediaItemId, unit.fileId)
        let task: URLSessionDownloadTask
        let resume = try? Data(contentsOf: resumeFile)
        if let resume { OfflineDisk.queue.async { OfflineDisk.remove(resumeFile) } }
        // 续传数据里写死了当初的地址：出门后（内网 → 外网）拿它续传会一直打到连不上的旧地址，每次失败又存一份
        // 同样的续传数据。地址换了就丢掉它从当前地址重下——丢了已下的部分，但一定下得完
        if let resume, Self.resumeData(resume, matches: url) {
            task = session.downloadTask(withResumeData: resume)
        } else {
            var request = URLRequest(url: url)
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            task = session.downloadTask(with: request)
        }
        task.taskDescription = OfflineTaskTag(owner: owner.key, item: unit.mediaItemId, file: unit.fileId).encoded
        task.countOfBytesClientExpectsToReceive = unit.expectedBytes
        if let at = unit.nextRetryAt, at > Date() { task.earliestBeginDate = at }
        task.resume()
    }

    /// 取消某个单元的视频任务（删除、换档）。取消后系统还会回调一次「出错」，按标记忽略
    func cancelTask(fileId: Int) {
        for session in sessions {
            session.getAllTasks { tasks in
                for task in tasks where OfflineTaskTag(task.taskDescription)?.file == fileId { task.cancel() }
            }
        }
    }

    // MARK: 用户操作

    func pause(fileId: Int) {
        guard var unit = store.units[fileId], unit.state == .queued || unit.state == .downloading,
              let key = store.key else { return }
        unit.state = .paused
        store.upsert(unit)
        let resumeFile = OfflineDisk.resumeDataFile(key, unit.mediaItemId, fileId)
        // 取消、续传数据落盘都是异步的：完成之前「继续」不能建新任务（会从 0 开始、或撞上还没取消完的旧任务）
        pausing.insert(fileId)
        Task {
            for task in await allTasks() where OfflineTaskTag(task.taskDescription)?.file == fileId {
                if let download = task as? URLSessionDownloadTask, let data = await download.cancelByProducingResumeData() {
                    try? await OfflineDisk.perform { try data.write(to: resumeFile, options: .atomic) }
                }
            }
            pausing.remove(fileId)
            reconcile(reason: "paused")
        }
    }

    /// 整批下载里除第一集外的各集：只凭选档表单的批量结果先建「准备中」单元（目录里马上有、强退也不丢），
    /// 完整清单由 `prepare` 逐集去取。条目的展示数据要已由第一集的 `start` 存好
    func enqueue(_ entry: API.OfflineFileProfilesView, profile: API.OfflineProfileView) throws {
        guard store.owner != nil, store.serverSupported, store.items[entry.mediaItemId] != nil else { throw StartError.unsupported }
        if let reason = entry.unavailableReason { throw StartError.unavailable(reason) }
        if let existing = store.units[entry.fileId], existing.profile == profile.profile,
           existing.state != .failed, !existing.damaged {
            return
        }
        let needed = Int64(profile.expectedBytes) + OfflineSettings.reserveBytes
        if let available = OfflineDisk.availableBytes, available < needed {
            throw StartError.noSpace(needed: needed, available: available, estimated: profile.profile != "original")
        }
        if let existing = store.units[entry.fileId] {
            cancelTask(fileId: existing.fileId)
            store.removeUnit(fileId: existing.fileId, keepItem: true)
        }
        store.upsert(OfflineUnit(
            fileId: entry.fileId,
            mediaItemId: entry.mediaItemId,
            season: entry.seasonNumber,
            episode: entry.episodeNumber,
            profile: profile.profile,
            profileLabel: profile.label,
            state: .preparing,
            expectedBytes: Int64(profile.expectedBytes),
            fileExtension: profile.profile == "original" ? Self.fileExtension(entry.container) : "mp4",
            createdAt: Date()
        ))
        OfflineSettings.lastProfile = profile.profile
        reconcile(reason: "enqueue")
    }

    func resume(fileId: Int) {
        guard restart(fileId) else { return }
        reconcile(reason: "resume")
    }

    /// 暂停的、出错的回到队列（转码档还没建导出的回到准备）
    @discardableResult
    private func restart(_ fileId: Int) -> Bool {
        guard var unit = store.units[fileId], unit.state == .paused || unit.state == .failed else { return false }
        unit.state = unit.profile != "original" && unit.exportId == nil ? .preparing : .queued
        unit.error = nil
        unit.transcodeWait = nil
        unit.retryable = true
        unit.nextRetryAt = nil
        store.upsert(unit)
        return true
    }

    // MARK: 下载顺序（§5.5）

    /// 优先下载：这几个单元按给定顺序排到最前（整部剧 = 它还没下完的各集，按季集），暂停的、出错的顺带继续。
    /// 排第一的能马上下就立刻开始：正在下的让路，已下的部分留着、排在它们后面。在等转码、还在准备的不打断正在下的
    func prioritize(_ fileIds: [Int]) {
        for fileId in fileIds {
            guard let unit = store.units[fileId], unit.state == .paused || (unit.state == .failed && !unit.waitingForTranscode) else { continue }
            restart(fileId)
        }
        applyOrder(fileIds)
    }

    func prioritize(itemId: Int) {
        prioritize(store.units(ofItem: itemId).filter(\.isActive).map(\.fileId))
    }

    /// 排序模式拖完：进行中的单元按这个顺序下（顺序就是优先级，排在最前、能下的那个在下）
    func reorder(_ fileIds: [Int]) {
        applyOrder(fileIds)
    }

    /// 重新编号；按新顺序排第一、能马上下的（排队或下载中，等转码、准备中的这会儿轮不上）不是正在下的那个，就让正在下的让路
    private func applyOrder(_ fileIds: [Int]) {
        store.renumberQueue(fileIds)
        let head = store.units.values.filter { $0.state == .queued || $0.state == .downloading }.min(by: OfflineUnit.queuedBefore)
        let running = store.units.values.first { $0.state == .downloading }
        resequence(interrupt: head != nil && head?.fileId != running?.fileId)
    }

    /// 按下载顺序重交视频任务。`interrupt`：正在下的也取消（带续传数据），让排第一的立刻开始；否则只重交还没开始的。
    /// 后台时不做（新交的任务会被系统推迟），留给回前台的对账
    private func resequence(interrupt: Bool) {
        guard UIApplication.shared.applicationState == .active else {
            reconcile(reason: "order")
            return
        }
        let previous = resequencing
        resequencing = Task {
            await previous?.value
            guard let key = store.key else { return }
            let ids = Set(store.units.values.filter { $0.state == .queued || $0.state == .downloading }.map(\.fileId))
            pausing.formUnion(ids)
            let targets = await allTasks().filter { task in
                guard let tag = OfflineTaskTag(task.taskDescription), tag.owner == key, ids.contains(tag.file),
                      task.state == .running else { return false }
                return interrupt || !Self.started(task)
            }
            await cancelKeepingResumeData(targets, ownerKey: key)
            pausing.subtract(ids)
            // 用户刚定了新顺序：之前叫停、等着的一并按新顺序交
            heldBack = []
            heldFor = nil
            reconcile(reason: "order")
        }
    }

    /// 取消这些任务、续传数据落盘；被打断的回到排队（进度留着，收到数据再变回下载中）
    private func cancelKeepingResumeData(_ tasks: [URLSessionTask], ownerKey: String) async {
        for task in tasks {
            guard let tag = OfflineTaskTag(task.taskDescription) else { continue }
            if let download = task as? URLSessionDownloadTask, let data = await download.cancelByProducingResumeData() {
                let file = OfflineDisk.resumeDataFile(ownerKey, tag.item, tag.file)
                try? await OfflineDisk.perform { try data.write(to: file, options: .atomic) }
            } else {
                task.cancel()
            }
            if tag.owner == store.key, var unit = store.units[tag.file], unit.state == .downloading {
                unit.state = .queued
                store.upsert(unit)
            }
        }
    }

    /// 任务已经开始收数据；还在系统里排着的没开始
    private nonisolated static func started(_ task: URLSessionTask) -> Bool {
        task.countOfBytesReceived > 0 || task.response != nil
    }

    /// 删除本机副本（任意状态）：先取消任务，再删目录
    func delete(fileId: Int) {
        cancelTask(fileId: fileId)
        store.removeUnit(fileId: fileId)
    }

    func deleteItem(_ itemId: Int) {
        for unit in store.units(ofItem: itemId) { delete(fileId: unit.fileId) }
    }

    // MARK: 对账

    func reconcile(reason: String) {
        if reconcileTask != nil {
            reconcileAgain = true
            return
        }
        reconcileTask = Task {
            repeat {
                reconcileAgain = false
                await reconcileNow()
            } while reconcileAgain
            reconcileTask = nil
        }
    }

    private func reconcileNow() async {
        guard let owner = store.owner, store.loaded else { return }
        let tasks = await allTasks()
        // 拿任务列表要等一下：这期间换了账号就不对了
        guard store.key == owner.key else { return }
        var running: [Int: URLSessionTask] = [:]
        for task in tasks {
            guard let tag = OfflineTaskTag(task.taskDescription), tag.owner == owner.key else { continue }
            guard task.state != .canceling, task.state != .completed else { continue }
            if pausing.contains(tag.file) { continue }
            if store.units[tag.file] == nil || store.units[tag.file]?.state == .paused {
                // 单元已删 / 已暂停：任务不该在跑
                task.cancel()
            } else if running[tag.file] != nil {
                // 同一个单元有两个任务（两次对账交错）：留一个
                task.cancel()
            } else {
                running[tag.file] = task
            }
        }
        let online = !ServerReachability.shared.isOffline && ServerReachability.shared.status != .unreachable
        let now = Date()
        var nextWake: Date?
        // 到点的失败回到队列（转码档还没建导出的回到准备），下面再按下载顺序交任务 / 准备
        for unit in store.units.values where unit.state == .failed && unit.retryable && running[unit.fileId] == nil
            && !pausing.contains(unit.fileId) {
            if let at = unit.nextRetryAt, at > now {
                nextWake = min(nextWake ?? at, at)
                continue
            }
            var next = unit
            next.state = unit.profile != "original" && unit.exportId == nil ? .preparing : .queued
            store.upsert(next)
        }
        let ordered = store.units.values.sorted(by: OfflineUnit.queuedBefore).filter { !pausing.contains($0.fileId) }
        let headIndex = ordered.firstIndex(where: { $0.state == .queued || $0.state == .downloading })
        if headIndex.map({ ordered[$0].fileId }) != heldFor {
            heldBack = []
            heldFor = nil
        }
        // 前台时守住下载顺序：排第一、能下的（排队或下载中）是谁，就只让它在下。
        // - 它这就要交任务（准备好了、到点重试、继续）：排在它后面已交、还没开始的取消，下一轮按顺序重交；正在下的不动；
        // - 它正下着，排在它后面的却也在收数据（切网络时系统自己重连断掉的任务，空出来的那一下后面的先开始了，两个一起下）：
        //   取消后面那个（带续传数据），等它重新收到数据再交到它后面
        if UIApplication.shared.applicationState == .active, let first = headIndex {
            let head = ordered[first]
            let headTask = running[head.fileId]
            let headStarted = headTask.map(Self.started) ?? false
            let later = Set(ordered[(first + 1)...].map(\.fileId))
            let jumped = running.filter { later.contains($0.key) && headStarted && Self.started($0.value) }
            let behind = running.filter { later.contains($0.key) && headTask == nil && !Self.started($0.value) }
            if !jumped.isEmpty {
                heldBack.formUnion(jumped.keys)
                heldFor = head.fileId
            }
            let cancel = Array(jumped.values) + Array(behind.values)
            if !cancel.isEmpty {
                await cancelKeepingResumeData(cancel, ownerKey: owner.key)
                reconcileAgain = true
                return
            }
        }
        // 下面都是同步的：用的是此刻的状态，不会拿着过期的快照去建任务
        for unit in ordered {
            switch unit.state {
            case .preparing:
                if online, preparing == nil { Task { await prepare(unit, manifest: nil, owner: owner) } }
            case .queued, .downloading:
                if running[unit.fileId] == nil, !heldBack.contains(unit.fileId) {
                    createTask(unit, owner: owner)
                }
            case .failed, .paused, .done:
                break
            }
        }
        scheduleRetry(at: nextWake)
    }

    /// 前台时到点再对一次账（503 的 Retry-After、失败退避）：没有它，失败的下载要等下次回前台才重试
    private func scheduleRetry(at date: Date?) {
        retryTimer?.cancel()
        retryTimer = nil
        guard let date else { return }
        let delay = max(1, date.timeIntervalSinceNow + 0.5)
        retryTimer = Task { [weak self] in
            try? await Task.sleep(for: .seconds(delay))
            guard !Task.isCancelled else { return }
            self?.reconcile(reason: "retry-timer")
        }
    }

    // MARK: 任务结束（会话代理交回主线程）

    func finished(tag: OfflineTaskTag, size: Int64) {
        updateUnit(tag) { unit in
            unit.state = .done
            unit.receivedBytes = size
            unit.expectedBytes = size
            unit.completedAt = Date()
            unit.error = nil
            unit.attempts = 0
            unit.nextRetryAt = nil
        }
        if tag.owner == store.key {
            ServerReachability.shared.catalogChanged()
            if let exportId = store.units[tag.file]?.exportId, let owner = store.owner, let api = api(for: owner) {
                // 下完了：告诉服务端可以回收导出（尽力而为，服务端另有过期）
                Task { try? await api.offlineExportsRelease(exportId: exportId) }
            }
        }
        reconcile(reason: "finished")
    }

    func failedHTTP(tag: OfflineTaskTag, status: Int, retryAfter: TimeInterval?, message: String?,
                    exportWait: String? = nil, exportsAhead: Int? = nil) {
        switch status {
        case 503:
            // 导出还在排队：按服务端说的时间再来（后台会话的定时开始，不用 App 醒着）。界面写在等什么
            let note = Self.transcodeWaitNote(wait: exportWait, ahead: exportsAhead)
            updateUnit(tag) { unit in
                unit.state = .failed
                unit.retryable = true
                unit.error = String(localized: .offlineErrorQueued)
                unit.transcodeWait = note
                unit.nextRetryAt = Date().addingTimeInterval(retryAfter ?? 60)
            }
        case 401:
            // 可重试：重新登录后对账会接着下（退避到最长一小时，不会一直打服务器）
            failTag(tag, Self.signedOutMessage, retryable: true)
        case 403:
            failTag(tag, String(localized: .offlineErrorNotAllowed), retryable: false)
        case 404, 410:
            failTag(tag, String(localized: .offlineErrorGone), retryable: tag.owner == store.key && store.units[tag.file]?.profile != "original",
                    resetExport: true)
        case 422:
            failTag(tag, message ?? String(localized: .offlineErrorTranscodeFailed), retryable: false)
        default:
            failTag(tag, String(localized: .offlineErrorHttp(String(status))), retryable: true)
        }
        reconcile(reason: "http-failed")
    }

    func failedTransport(tag: OfflineTaskTag, error: URLError?, noSpace: Bool) {
        if noSpace {
            failTag(tag, String(localized: .offlineErrorDiskFull(ClientPlatform.deviceName)), retryable: false)
        } else {
            failTag(tag, error.map { APIClient.networkMessage($0) } ?? String(localized: .offlineErrorInterrupted), retryable: true)
        }
        reconcile(reason: "transport-failed")
    }

    func progressed(tag: OfflineTaskTag, received: Int64, expected: Int64?, at date: Date = Date()) {
        guard tag.owner == store.key else { return }
        let starting = store.units[tag.file]?.state == .queued
        store.updateReceived(fileId: tag.file, received: received, expected: expected, at: date)
        // 一个任务开始收数据：核对是不是轮到它（见对账里的「守住下载顺序」）。排第一的重新收到数据：被叫停的可以交了
        if tag.file == heldFor {
            heldBack = []
            heldFor = nil
            reconcile(reason: "head-resumed")
        } else if starting {
            reconcile(reason: "started")
        }
    }

    /// 排队转码时界面上的一句话（服务端 503 的 x-export-wait / x-export-ahead；旧服务端没有，就只说在排队）
    nonisolated static func transcodeWaitNote(wait: String?, ahead: Int?) -> String {
        if wait == "transcoder" { return String(localized: .offlineWaitingTranscoder) }
        if let ahead, ahead > 0 { return String(localized: .offlineTranscodeAhead(ahead)) }
        return wait == "queue" ? String(localized: .offlineTranscodeStartingSoon) : String(localized: .offlineWaitingTranscode)
    }

    private func failTag(_ tag: OfflineTaskTag, _ message: String, retryable: Bool, resetExport: Bool = false) {
        updateUnit(tag) { unit in
            unit.state = .failed
            unit.transcodeWait = nil
            unit.error = message
            unit.retryable = retryable
            unit.attempts += 1
            if retryable {
                let steps: [TimeInterval] = [30, 120, 600, 1800, 3600]
                unit.nextRetryAt = Date().addingTimeInterval(steps[min(unit.attempts - 1, steps.count - 1)])
            }
            // 待删的旧档（换档时）在 404 后不会被重试：转码档 404 = 导出被回收，回到准备阶段重建导出
            if retryable, resetExport, unit.profile != "original" { unit.exportId = nil }
        }
    }

    private func fail(_ fileId: Int, _ message: String, retryable: Bool) {
        guard let key = store.key, let unit = store.units[fileId] else { return }
        failTag(OfflineTaskTag(owner: key, item: unit.mediaItemId, file: fileId), message, retryable: retryable)
    }

    /// 改一个单元：当前账号的走目录（内存 + 写盘），别的账号的（切了账号，它的下载还在后台跑）直接改盘上的文件
    private func updateUnit(_ tag: OfflineTaskTag, _ change: @escaping @Sendable (inout OfflineUnit) -> Void) {
        if tag.owner == store.key, var unit = store.units[tag.file] {
            change(&unit)
            store.upsert(unit)
        } else {
            // 别的账号的，或本机目录还没读进来（启动时后台事件先到）：直接改盘上的文件
            let file = OfflineDisk.unitFile(tag.owner, tag.item, tag.file)
            OfflineDisk.queue.async {
                guard var unit = OfflineDisk.read(OfflineUnit.self, from: file) else { return }
                change(&unit)
                try? OfflineDisk.write(unit, to: file)
            }
        }
    }
}

/// 下载任务认的是哪个单元（写在 `taskDescription` 里：App 重启后靠它把系统里的任务对回单元）
nonisolated struct OfflineTaskTag: Codable, Sendable, Hashable {
    var owner: String
    var item: Int
    var file: Int

    var encoded: String { (try? String(data: JSONEncoder().encode(self), encoding: .utf8)) ?? "" }

    init(owner: String, item: Int, file: Int) {
        self.owner = owner
        self.item = item
        self.file = file
    }

    init?(_ raw: String?) {
        guard let raw, let data = raw.data(using: .utf8),
              let tag = try? JSONDecoder().decode(OfflineTaskTag.self, from: data) else { return nil }
        self = tag
    }
}

/// 后台下载会话的代理：回调在会话自己的串行队列上。下完的文件必须在回调返回前移走（系统随后就删临时文件），
/// 所以移动在这里同步做，状态再交回主线程
nonisolated final class OfflineSessionDelegate: NSObject, URLSessionDownloadDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private var lastProgress: [Int: Date] = [:]
    /// didFinishDownloading 已处理过的任务（之后的 didCompleteWithError 是 nil，或是 HTTP 错误已处理）
    private var handled: Set<Int> = []


    func urlSession(
        _ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
        totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64
    ) {
        guard let tag = OfflineTaskTag(downloadTask.taskDescription) else { return }
        let now = Date()
        let due = lock.withLock { () -> Bool in
            if let last = lastProgress[tag.file], now.timeIntervalSince(last) < 1 { return false }
            lastProgress[tag.file] = now
            return true
        }
        guard due else { return }
        let expected = totalBytesExpectedToWrite > 0 ? totalBytesExpectedToWrite : nil
        Task { @MainActor in OfflineDownloader.shared.progressed(tag: tag, received: totalBytesWritten, expected: expected, at: now) }
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        guard let tag = OfflineTaskTag(downloadTask.taskDescription) else { return }
        lock.withLock { _ = handled.insert(downloadTask.taskIdentifier) }
        let http = downloadTask.response as? HTTPURLResponse
        let status = http?.statusCode ?? 0
        guard status == 200 || status == 206 else {
            let body = (try? Data(contentsOf: location)).flatMap { String(data: $0.prefix(2000), encoding: .utf8) }
            let retryAfter = http?.value(forHTTPHeaderField: "Retry-After").flatMap(TimeInterval.init)
            let exportWait = http?.value(forHTTPHeaderField: "x-export-wait")
            let exportsAhead = http?.value(forHTTPHeaderField: "x-export-ahead").flatMap(Int.init)
            Task { @MainActor in
                OfflineDownloader.shared.failedHTTP(tag: tag, status: status, retryAfter: retryAfter, message: body,
                                                    exportWait: exportWait, exportsAhead: exportsAhead)
            }
            return
        }
        let unitFile = OfflineDisk.unitFile(tag.owner, tag.item, tag.file)
        let size = Int64((try? location.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0)
        let expected = downloadTask.countOfBytesExpectedToReceive
        // 续传（206）时「预期字节」是这一段的长度、落下的却是整个文件，比不了；只核对整段下载
        if status == 200, expected > 0, size != expected {
            // 有长度却没收全：不当成完成
            Task { @MainActor in OfflineDownloader.shared.failedTransport(tag: tag, error: nil, noSpace: false) }
            return
        }
        // 读单元、挪文件和删除走同一个磁盘队列：不然删到一半挪进来，会在删掉的目录里留下孤儿文件
        let outcome: Result<Bool, Error> = OfflineDisk.queue.sync {
            guard let unit = OfflineDisk.read(OfflineUnit.self, from: unitFile) else { return .success(false) } // 单元已删
            let target = OfflineDisk.unitDir(tag.owner, tag.item, tag.file).appending(path: unit.mediaFileName)
            return Result {
                try? FileManager.default.removeItem(at: target)
                try FileManager.default.moveItem(at: location, to: target)
                return true
            }
        }
        switch outcome {
        case .success(false):
            return
        case .failure(let error):
            let noSpace = (error as NSError).code == NSFileWriteOutOfSpaceError
            Task { @MainActor in OfflineDownloader.shared.failedTransport(tag: tag, error: nil, noSpace: noSpace) }
            return
        case .success(true):
            break
        }
        Task { @MainActor in OfflineDownloader.shared.finished(tag: tag, size: size) }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let tag = OfflineTaskTag(task.taskDescription) else { return }
        let wasHandled = lock.withLock { handled.remove(task.taskIdentifier) != nil }
        lock.withLock { _ = lastProgress.removeValue(forKey: tag.file) }
        guard let error else { return }
        let nsError = error as NSError
        let urlError = error as? URLError
        // 我们自己取消的（暂停、调顺序、删除）：续传数据由取消的一方存好了。这里再写一次，可能在新任务读走、
        // 删掉之后又写回一份旧的
        if urlError?.code == .cancelled,
           (nsError.userInfo[NSURLErrorBackgroundTaskCancelledReasonKey] as? Int) == nil {
            return
        }
        if let resume = nsError.userInfo[NSURLSessionDownloadTaskResumeData] as? Data {
            // 能续传：留着续传数据，重试时接着下
            let file = OfflineDisk.resumeDataFile(tag.owner, tag.item, tag.file)
            if FileManager.default.fileExists(atPath: file.deletingLastPathComponent().path) {
                try? resume.write(to: file, options: .atomic)
            }
        }
        guard !wasHandled else { return }
        let noSpace = urlError?.code == .cannotWriteToFile || nsError.code == NSFileWriteOutOfSpaceError
        Task { @MainActor in OfflineDownloader.shared.failedTransport(tag: tag, error: urlError, noSpace: noSpace) }
    }

    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        let identifier = session.configuration.identifier ?? ""
        Task { @MainActor in
            OfflineDownloader.shared.backgroundCompletions.removeValue(forKey: identifier)?()
        }
    }
}
#endif
