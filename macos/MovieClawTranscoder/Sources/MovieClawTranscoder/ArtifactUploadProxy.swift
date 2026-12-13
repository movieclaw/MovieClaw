import Foundation
import Network

enum ChunkedBodyParseResult: Equatable {
    case incomplete
    case complete(Data)
    case invalid(String)
    case tooLarge
}

/// 增量解析 HTTP chunked body。
///
/// ``Data`` 在调用 ``removeFirst`` 后可能保留非零的 ``startIndex``；因此所有
/// 按搜索结果消费的内容都必须使用真实索引范围删除，不能把 ``upperBound`` 当
/// 成从零开始的字节数量。这个状态机也让 TCP 任意拆包都能用纯单测覆盖。
struct ChunkedBodyParser {
    private static let crlf = Data([13, 10])
    private static let headerTerminator = Data([13, 10, 13, 10])
    private static let maxChunkLineBytes = 64 * 1024

    private let maxBodyBytes: Int
    private var buffer = Data()
    private var body = Data()
    private var chunkRemaining: Int?
    private var awaitingTrailers = false
    private var finished = false

    init(maxBodyBytes: Int) {
        self.maxBodyBytes = max(0, maxBodyBytes)
    }

    mutating func append(_ data: Data) -> ChunkedBodyParseResult {
        if finished {
            return .complete(body)
        }
        if !data.isEmpty {
            buffer.append(data)
        }
        return consume()
    }

    private mutating func consume() -> ChunkedBodyParseResult {
        while !finished {
            if awaitingTrailers {
                // 零长度块后没有 trailer 时只剩一个 CRLF；有 trailer 时等待
                // trailer 末尾的空行。两种情况都可能被 TCP 拆成多个包。
                if buffer.count >= 2,
                   Data(buffer.prefix(2)) == Self.crlf
                {
                    buffer.removeFirst(2)
                    finished = true
                    return .complete(body)
                }
                if let trailerEnd = buffer.range(of: Self.headerTerminator) {
                    removePrefix(upTo: trailerEnd.upperBound)
                    finished = true
                    return .complete(body)
                }
                if buffer.count > Self.maxChunkLineBytes {
                    return .invalid(I18n.tr(.chunkedTrailerTooLong))
                }
                return .incomplete
            }

            if let remaining = chunkRemaining {
                guard buffer.count >= remaining + 2 else {
                    return .incomplete
                }
                let chunk = Data(buffer.prefix(remaining))
                buffer.removeFirst(remaining)
                guard Data(buffer.prefix(2)) == Self.crlf else {
                    return .invalid(I18n.tr(.chunkedMissingTerminator))
                }
                buffer.removeFirst(2)
                guard chunk.count <= maxBodyBytes - body.count else {
                    return .tooLarge
                }
                body.append(chunk)
                chunkRemaining = nil
                continue
            }

            guard let lineRange = buffer.range(of: Self.crlf) else {
                if buffer.count > Self.maxChunkLineBytes {
                    return .invalid(I18n.tr(.chunkedSizeLineTooLong))
                }
                return .incomplete
            }
            let lineData = Data(buffer[buffer.startIndex..<lineRange.lowerBound])
            removePrefix(upTo: lineRange.upperBound)
            let sizeText = String(decoding: lineData, as: UTF8.self)
                .split(separator: ";", maxSplits: 1, omittingEmptySubsequences: true)
                .first
                .map(String.init) ?? ""
            guard let size = Int(sizeText, radix: 16), size >= 0 else {
                return .invalid(I18n.tr(.chunkedInvalidSize))
            }
            if size == 0 {
                awaitingTrailers = true
                continue
            }
            guard size <= maxBodyBytes - body.count else {
                return .tooLarge
            }
            chunkRemaining = size
        }
        return .complete(body)
    }

    private mutating func removePrefix(upTo end: Data.Index) {
        buffer.removeSubrange(buffer.startIndex..<end)
    }

    /// 取走已经解出来的请求体并清空（边收边处理的长请求用，见 ``ProgressiveUpload``）。
    /// 这样请求体再长也不会在内存里攒起来，``maxBodyBytes`` 只约束两次取走之间的那一截。
    mutating func takeBody() -> Data {
        defer { body.removeAll(keepingCapacity: true) }
        return body
    }
}

/// 为一个 ffmpeg 任务提供仅监听回环地址的 HLS 产物代理。
///
/// ffmpeg 的 HTTP HLS muxer 在 PUT 请求中使用 chunked body，底层连接中断后
/// 无法由 Worker 重新发送已经生成的那一个产物。代理先把单个产物保存在
/// 内存中，再使用 URLSession 以固定 Content-Length 上传 NAS，并对网络错误与
/// 临时 HTTP 状态做有限次数重试。媒体数据从未写入 Worker 磁盘。
final class ArtifactUploadProxy: @unchecked Sendable {
    struct UploadResult: Sendable {
        let statusCode: Int
        let message: String?
        let attempts: Int

        var succeeded: Bool {
            (200..<300).contains(statusCode)
        }
    }

    // 同 ConfigurationError：日志走 localizedDescription，只实现
    // CustomStringConvertible 的话中文提示到不了眼前。
    private enum ProxyError: Error, LocalizedError, CustomStringConvertible {
        case stopped
        case listenerFailed(String)

        var description: String {
            switch self {
            case .stopped:
                return I18n.tr(.uploadProxyStopped)
            case let .listenerFailed(message):
                return I18n.uploadProxyStartFailed(message)
            }
        }

        var errorDescription: String? { description }
    }

    /// 产物丢失事件。ffmpeg 不看上传的响应码，产物没传上去它也照常往下转，
    /// 这两种情况只能由代理主动往上报，交给任务层处理。
    enum ArtifactEvent: Sendable {
        /// 重试用尽仍没传上去：NAS 等不到这一片，需要从这里补片重启。
        case abandoned(name: String, status: Int, reason: String)
        /// 文件名不在白名单：这个任务注定交不出这种产物，应当立即失败。
        case rejected(name: String)
        /// 收齐了 ffmpeg 交来的一个产物（分段计时用，见 ``JobTimeline``）。
        case received(name: String, bytes: Int)
        /// 一个产物的上传有了结论（分段计时用）。收尾补传的诊断列表不报。
        case uploaded(name: String, status: Int, attempts: Int)
    }

    private static let maxHeaderBytes = 64 * 1024
    /// 与服务端的默认值和校验上限保持一致；正常 HLS 分片远小于此值。
    static let maxArtifactBytes = 512 * 1024 * 1024
    /// 退避 0.5 / 1 / 2 / 4 秒，合计约 7.5 秒：一次 Wi-Fi 重连（常见 2~5 秒）
    /// 能熬过去。原先 3 次、间隔 0.25 / 0.5 秒，不到 1 秒就放弃，一次网络抖动
    /// 就丢片——而 ffmpeg 不会回头补写，播放器会卡死在那一片。重试不阻塞
    /// ffmpeg：它交完请求体就走，不等响应。
    private static let maxUploadAttempts = 5
    /// 收尾时等最后几个上传完成的上限，要盖住一轮完整的重试退避。
    private static let uploadDrainTimeoutNanoseconds: UInt64 = 20_000_000_000
    private static let retryableStatusCodes: Set<Int> = [408, 425, 429, 499, 500, 502, 503, 504]
    private static let headerTerminator = Data([13, 10, 13, 10])
    /// ffmpeg 会 PUT 过来的产物文件名白名单，必须与 NAS 端
    /// `routes/transcode_worker.py` 的 `_ARTIFACT_NAME` 放行同一批名字。
    ///
    /// issue #444 的教训：NAS 为 Infuse 改出 MPEG-TS 分片（`segNNNNN.ts`）时，这里
    /// 仍只认 `.m4s`，TS 分片在本机就被 404 拒收。ffmpeg 的 HTTP 输出根本不看上传
    /// 的响应码（实测退出码 0、stderr 一行没有），照常把整部片转完；NAS 等满 30 秒
    /// 超时，播放器报错——两边日志都看不出原因。现在 NAS 侧的测试会从本文件读出
    /// 这条正则，逐个核对 NAS 能产出的每一种产物名，改一边忘了另一边会直接挂 CI。
    private static let artifactNamePattern = try! NSRegularExpression(
        pattern: #"^(?:init\.mp4|stream\.mp4|(?:live|index)\.m3u8|seg[0-9]{5}\.(?:m4s|ts))$"#
    )

    /// 边产出边送时 ffmpeg 推来的整条分片化 MP4（见 ``ProgressiveUpload``）；它自己从不传给 NAS。
    static let progressiveStreamName = "stream.mp4"

    /// 本 Worker 能回传的 HLS 分片类型（ffmpeg `-hls_segment_type` 的取值），在
    /// 握手能力里声明。NAS 只把 TS 分片任务派给声明了 `mpegts` 的 Worker——没有
    /// 声明的旧版 Worker 会像上面说的那样把 TS 分片悄悄丢掉。
    static let supportedSegmentTypes = ["fmp4", "mpegts"]

    /// 产物文件名是否在白名单内。
    static func isAllowedArtifactName(_ filename: String) -> Bool {
        let range = NSRange(filename.startIndex..<filename.endIndex, in: filename)
        return artifactNamePattern.firstMatch(in: filename, options: [], range: range) != nil
    }

    /// VOD 会话里 ffmpeg 每写完一个分片都会重写一次它，但服务端对远程会话
    /// **不解析**这份列表（分片是否就绪以产物文件本身为准，见 NAS 侧
    /// `_sync_completed`）。每次重写都实传等于把上传请求数翻倍，却只是在送一份
    /// 对端不看的数据，所以这里只留最后一份、在任务收尾时补传一次备诊断。
    ///
    /// `index.m3u8` 不在此列：非 VOD 会话的这份列表要直接发给浏览器，服务端
    /// 起播时还会阻塞等它出现，必须实时上传。
    private static let deferredPlaylistName = "live.m3u8"

    /// 该产物是否攒到任务收尾再传。
    ///
    /// 判据只认 `live.m3u8` 这一个名字，**不能放宽成「所有 .m3u8」**：
    /// `index.m3u8` 是非 VOD 会话直接发给浏览器的列表，服务端起播时还会阻塞
    /// 等它出现，延迟上传会让这类会话直接起播失败。
    static func isDeferredArtifact(_ filename: String) -> Bool {
        filename == deferredPlaylistName
    }

    let jobID: String
    private let remoteBaseURL: URL
    private let queue: DispatchQueue
    private let listener: NWListener
    private let lock = NSLock()
    private var startContinuation: CheckedContinuation<URL, Error>?
    private var started = false
    private var stopped = false
    private var failureMessage: String?
    /// 白名单拒收只处理第一次：任务随即被叫停，后续同类拒收不必再报。
    private var rejectionReported = false
    private let onEvent: (@Sendable (ArtifactEvent) -> Void)?
    private var connections: [ObjectIdentifier: UploadConnection] = [:]
    /// 最后一次收到的 live.m3u8（内容与 query），收尾时补传。
    private var deferredPlaylist: (data: Data, query: String?)?
    /// 整个任务共用一条 URLSession：HLS 分片按秒级节奏产出，每个产物新建
    /// 会话会让每次上传都重做一遍 TCP + TLS 握手，握手的 RTT 恰好全落在
    /// 起播和 seek 这些最怕延迟的时刻。共用后连接可以 keep-alive 复用。
    private let uploadSession: URLSession

    /// 边产出边送时一段多长、这一轮从第几段起转（NAS 在 job.start 里给，与预生成播放列表
    /// 同一个栅格）。
    let segmentSeconds: Double
    let startSegment: Int?

    init(
        jobID: String,
        remoteBaseURL: URL,
        segmentSeconds: Double = 4,
        startSegment: Int? = nil,
        onEvent: (@Sendable (ArtifactEvent) -> Void)? = nil
    ) throws {
        self.jobID = jobID
        self.remoteBaseURL = remoteBaseURL
        self.segmentSeconds = segmentSeconds
        self.startSegment = startSegment
        self.onEvent = onEvent
        self.queue = DispatchQueue(label: "com.movieclaw.transcoder.artifacts.\(jobID)")

        // 会放在会抛错的那步之后：URLSession 在 invalidate 前会自持引用，
        // 若 listener 创建失败，先建好的会话没人来释放。
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = NWEndpoint.hostPort(
            host: "127.0.0.1",
            port: NWEndpoint.Port(rawValue: 0)!
        )
        self.listener = try NWListener(using: parameters)

        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 90
        configuration.httpShouldSetCookies = false
        configuration.httpCookieStorage = nil
        // 分片上传之间要复用连接，这个上限决定了并发上传能占多少条
        configuration.httpMaximumConnectionsPerHost = 4
        self.uploadSession = URLSession(configuration: configuration)
    }

    /// 启动回环 HTTP 服务，并返回给 ffmpeg 使用的根地址。
    func start() async throws -> URL {
        try await withCheckedThrowingContinuation { continuation in
            lock.lock()
            if stopped {
                lock.unlock()
                continuation.resume(throwing: ProxyError.stopped)
                return
            }
            if started || startContinuation != nil {
                lock.unlock()
                continuation.resume(throwing: ProxyError.listenerFailed(I18n.tr(.proxyDuplicateStart)))
                return
            }
            startContinuation = continuation
            lock.unlock()

            listener.stateUpdateHandler = { [weak self] state in
                self?.handleListenerState(state)
            }
            listener.newConnectionHandler = { [weak self] connection in
                self?.accept(connection)
            }
            listener.start(queue: queue)
        }
    }

    /// 把服务端生成的远程产物 URL 改写成回环代理 URL；源文件 URL 保持不变。
    func rewrite(arguments: [String], localBaseURL: URL) -> [String] {
        let remotePrefix = remoteBaseURL.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/"
        let localPrefix = localBaseURL.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/"

        return arguments.map { argument in
            if argument.hasPrefix(remotePrefix) {
                return localPrefix + String(argument.dropFirst(remotePrefix.count))
            }
            // 服务端为 init.mp4 传的是相对文件名；显式改成回环地址，避免
            // 不同 ffmpeg 版本对相对 URL 的基准解析不一致。
            if argument == "init.mp4" || argument.hasPrefix("init.mp4?") {
                return localPrefix + argument
            }
            return argument
        }
    }

    /// 从服务端下发的 ffmpeg 参数中提取 `/artifacts` 的根地址。
    static func remoteArtifactBaseURL(from arguments: [String]) -> URL? {
        for argument in arguments {
            guard argument.contains("/artifacts/"),
                  let components = URLComponents(string: argument),
                  let path = components.percentEncodedPath.range(of: "/artifacts/"),
                  let scheme = components.scheme,
                  let host = components.host
            else {
                continue
            }
            var base = components
            let pathPrefix = String(components.percentEncodedPath[..<path.lowerBound])
            base.percentEncodedPath = pathPrefix + "/artifacts"
            base.percentEncodedQuery = nil
            base.fragment = nil
            guard !scheme.isEmpty, !host.isEmpty else { continue }
            return base.url
        }
        return nil
    }

    /// 停止代理并取消仍在接收或上传的请求。
    func stop() {
        lock.lock()
        guard !stopped else {
            lock.unlock()
            return
        }
        stopped = true
        let continuation = startContinuation
        startContinuation = nil
        let activeConnections = Array(connections.values)
        connections.removeAll()
        lock.unlock()

        listener.cancel()
        for connection in activeConnections {
            connection.stop()
        }
        // 共享会话随代理一起结束。注意不能假设「此时 drain 已经跑过」：seek 走
        // job.stop 时，本方法和旧任务的收尾路径是并发的——所以先在锁内置了
        // stopped，再在这里 invalidate，之后任何上传都会被 sendUpload 挡掉。
        uploadSession.invalidateAndCancel()
        continuation?.resume(throwing: ProxyError.stopped)
        AppLogger.shared.info("任务上传代理已停止：job=\(jobID)") // i18n-ignore
    }

    /// 等待 ffmpeg 已经关闭的 PUT 请求完成，避免进程先退出、Worker 先 stop
    /// 代理，导致最后的 init/playlist 还在上传就被取消。
    func drainPendingUploads() async {
        let deadline = DispatchTime.now().uptimeNanoseconds + Self.uploadDrainTimeoutNanoseconds
        while !Task.isCancelled {
            if !hasPendingUploads() {
                await flushDeferredPlaylist()
                return
            }

            let now = DispatchTime.now().uptimeNanoseconds
            if now >= deadline {
                let message = I18n.uploadDrainTimeout(jobID: jobID)
                rememberFailure(message)
                AppLogger.shared.warning(message)
                return
            }
            let remaining = min(deadline - now, 20_000_000)
            do {
                try await Task.sleep(nanoseconds: remaining)
            } catch {
                return
            }
        }
    }

    /// 把攒下的最后一份 live.m3u8 补传给 NAS，供播放诊断查看。
    ///
    /// 它对播放不是必需品，所以失败只记日志、不写 failureMessage——否则一份
    /// 纯诊断产物没传上去，会把一个本来成功的任务判成失败。
    private func flushDeferredPlaylist() async {
        lock.lock()
        let pending = deferredPlaylist
        deferredPlaylist = nil
        // 代理已停机就别补了：这份 playlist 只用于播放诊断，而 seek 场景下
        // 它必然撞上刚被 invalidate 的会话（真正的兜底在 sendUpload）。
        let alreadyStopped = stopped
        lock.unlock()

        guard let pending, !alreadyStopped else { return }
        // 直接走网络实传，不能再经过 upload()——那里会把它重新攒起来。
        let result = await performUpload(
            data: pending.data,
            filename: Self.deferredPlaylistName,
            query: pending.query
        )
        if !result.succeeded {
            AppLogger.shared.warning(
                "进度列表补传失败（不影响播放）：job=\(jobID) status=\(result.statusCode)" // i18n-ignore
            )
        }
    }

    /// 取一次性失败快照；失败不能被后续成功上传清掉，因为那份失败产物已经
    /// 可能让播放器读不到对应分片。
    var failureDescription: String? {
        lock.lock()
        defer { lock.unlock() }
        return failureMessage
    }

    private func rememberFailure(_ message: String) {
        lock.lock()
        if failureMessage == nil {
            failureMessage = message
        }
        lock.unlock()
    }

    /// 白名单外的产物（issue #444 那一类）：ffmpeg 不看响应码，拒收后它照样把整部片
    /// 转完，任务却注定交不出这种产物。记失败、写日志并通知任务立即失败，让终态
    /// 带着原因回到 NAS——此前这里只回 404，两边日志一个字都没有。
    fileprivate func rejectArtifact(_ filename: String) {
        let message = I18n.uploadRejectedNotWhitelisted(filename: filename)
        lock.lock()
        let first = !rejectionReported
        rejectionReported = true
        if failureMessage == nil {
            failureMessage = message
        }
        lock.unlock()
        guard first else { return }
        AppLogger.shared.error("\(message) job=\(jobID)")
        onEvent?(.rejected(name: filename))
    }

    private func hasPendingUploads() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return !connections.isEmpty
    }

    private func handleListenerState(_ state: NWListener.State) {
        switch state {
        case .ready:
            guard let port = listener.port else {
                failStart(I18n.tr(.proxyNoPortAssigned))
                return
            }
            lock.lock()
            started = true
            let continuation = startContinuation
            startContinuation = nil
            lock.unlock()
            guard let continuation else { return }
            let url = URL(string: "http://127.0.0.1:\(port)")!
            continuation.resume(returning: url)
            AppLogger.shared.info("任务启用内存上传代理：job=\(jobID) endpoint=127.0.0.1:\(port)") // i18n-ignore
        case let .failed(error):
            failStart(String(describing: error))
        case .cancelled:
            failStart(ProxyError.stopped.description)
        default:
            break
        }
    }

    private func failStart(_ message: String) {
        lock.lock()
        let continuation = startContinuation
        startContinuation = nil
        lock.unlock()
        continuation?.resume(throwing: ProxyError.listenerFailed(message))
    }

    private func accept(_ connection: NWConnection) {
        lock.lock()
        guard !stopped else {
            lock.unlock()
            connection.cancel()
            return
        }
        let id = ObjectIdentifier(connection)
        let handler = UploadConnection(id: id, connection: connection, proxy: self, queue: queue)
        connections[id] = handler
        lock.unlock()
        handler.start()
    }

    private func connectionDidFinish(_ id: ObjectIdentifier) {
        lock.lock()
        connections.removeValue(forKey: id)
        lock.unlock()
    }

    private func remoteURL(filename: String, query: String?) -> URL? {
        guard var components = URLComponents(
            url: remoteBaseURL,
            resolvingAgainstBaseURL: false
        ) else {
            return nil
        }
        let encodedFilename = filename.addingPercentEncoding(
            withAllowedCharacters: .urlPathAllowed
        ) ?? filename
        let basePath = components.percentEncodedPath
        components.percentEncodedPath = (basePath.hasSuffix("/") ? basePath : basePath + "/") + encodedFilename
        components.percentEncodedQuery = query
        components.fragment = nil
        return components.url
    }

    /// 代理收到产物后的入口：决定实传还是攒着，真正的网络请求在 performUpload。
    private func upload(
        data: Data,
        filename: String,
        query: String?
    ) async -> UploadResult {
        // VOD 进度列表只留最后一份，收尾时补传一次（理由见 deferredPlaylistName）。
        // 对 ffmpeg 直接回 201，它不会因此改变写入行为。
        if Self.isDeferredArtifact(filename) {
            lock.lock()
            deferredPlaylist = (data: data, query: query)
            lock.unlock()
            return UploadResult(statusCode: 201, message: nil, attempts: 1)
        }
        onEvent?(.received(name: filename, bytes: data.count))
        let result = await performUpload(data: data, filename: filename, query: query)
        onEvent?(.uploaded(name: filename, status: result.statusCode, attempts: result.attempts))
        return result
    }

    private func performUpload(
        data: Data,
        filename: String,
        query: String?,
        reportFailure: Bool = true
    ) async -> UploadResult {
        guard let remoteURL = remoteURL(filename: filename, query: query) else {
            let message = I18n.tr(.uploadInvalidArtifactURL)
            rememberFailure(I18n.uploadInvalidURLFailure(filename: filename, reason: message))
            return UploadResult(statusCode: 400, message: message, attempts: 1)
        }

        let session = uploadSession

        var lastStatus = 502
        var lastMessage = I18n.tr(.uploadCannotConnectNAS)
        for attempt in 1...Self.maxUploadAttempts {
            do {
                var request = URLRequest(url: remoteURL)
                request.httpMethod = "PUT"
                request.cachePolicy = .reloadIgnoringLocalCacheData
                request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
                request.setValue(String(data.count), forHTTPHeaderField: "Content-Length")
                request.setValue("no-store", forHTTPHeaderField: "Cache-Control")
                request.httpBody = data

                let response = try await sendUpload(request, on: session)
                guard let httpResponse = response as? HTTPURLResponse else {
                    lastStatus = 502
                    lastMessage = I18n.tr(.uploadInvalidHTTPResponse)
                    if attempt < Self.maxUploadAttempts {
                        await retryDelay(after: attempt, filename: filename, reason: lastMessage)
                        continue
                    }
                    break
                }
                lastStatus = httpResponse.statusCode
                if (200..<300).contains(httpResponse.statusCode) {
                    if attempt > 1 {
                        AppLogger.shared.info(
                            "产物上传重试成功：job=\(jobID) name=\(filename) bytes=\(data.count) attempts=\(attempt)" // i18n-ignore
                        )
                    }
                    return UploadResult(statusCode: httpResponse.statusCode, message: nil, attempts: attempt)
                }

                lastMessage = I18n.uploadNASReturnedHTTP(httpResponse.statusCode)
                guard Self.retryableStatusCodes.contains(httpResponse.statusCode),
                      attempt < Self.maxUploadAttempts
                else {
                    break
                }
                await retryDelay(after: attempt, filename: filename, reason: lastMessage)
            } catch {
                if Task.isCancelled {
                    return UploadResult(statusCode: 499, message: I18n.tr(.uploadCancelled), attempts: attempt)
                }
                // 代理已停机（seek 触发的 job.stop）：会话没了，重试再多次也
                // 没有出口，更不该把这轮已被主动放弃的产物记成上传失败。
                if case ProxyError.stopped = error {
                    return UploadResult(statusCode: 499, message: I18n.tr(.uploadProxyStopped), attempts: attempt)
                }
                lastStatus = 502
                lastMessage = LogSanitizer.redact(error.localizedDescription)
                if attempt < Self.maxUploadAttempts {
                    await retryDelay(after: attempt, filename: filename, reason: lastMessage)
                }
            }
        }

        let failure = I18n.uploadExhaustedFailure(
            filename: filename,
            bytes: data.count,
            attempts: Self.maxUploadAttempts,
            status: lastStatus,
            reason: lastMessage
        )
        AppLogger.shared.error("\(failure) job=\(jobID)")
        // live.m3u8 只是收尾补传的诊断产物（见 flushDeferredPlaylist 的约定）：它传
        // 不上去既不算任务失败，也不必让 NAS 补片。此前这里一律记失败，一次收尾时的
        // 网络抖动就能把转完整片的任务报成 job.failed。
        if !Self.isDeferredArtifact(filename), reportFailure {
            rememberFailure(failure)
            onEvent?(.abandoned(name: filename, status: lastStatus, reason: lastMessage))
        }
        return UploadResult(statusCode: lastStatus, message: lastMessage, attempts: Self.maxUploadAttempts)
    }

    // MARK: - 边产出边送（ProgressiveUpload 用）

    /// 整段 / init 的上传：与 ffmpeg 直接 PUT 来的产物走同一条路（重试、失败上报、计时事件）。
    fileprivate func uploadArtifact(_ data: Data, name: String, query: String?) async -> UploadResult {
        await upload(data: data, filename: name, query: query)
    }

    /// 一个分片的第 `part` 块（`final` 为真时是收尾块，可以为空）。失败不上报：调用方会改为
    /// 整段重传，那一次失败才算数。
    fileprivate func uploadPart(
        _ data: Data,
        name: String,
        query: String?,
        part: Int,
        final: Bool
    ) async -> UploadResult {
        var items = [String]()
        if let query, !query.isEmpty { items.append(query) }
        items.append("part=\(part)")
        if final { items.append("final=1") }
        return await performUpload(
            data: data,
            filename: name,
            query: items.joined(separator: "&"),
            reportFailure: false
        )
    }

    fileprivate func notify(_ event: ArtifactEvent) {
        onEvent?(event)
    }

    /// 发一次上传请求；代理已停机就抛 ``ProxyError.stopped``，绝不碰会话。
    ///
    /// 这次的教训（2026-08-30）：URLSession 一旦 ``invalidateAndCancel()``，
    /// 再往上建任务会从 ``-[__NSURLSessionLocal taskForClassInfo:]`` 抛一个
    /// **Objective-C** 异常。Swift 的 try/catch 拦不住它，进程当场 abort——
    /// 用户看到的是「一 seek，菜单栏 App 直接消失，日志里什么都没有」。
    ///
    /// seek 必然制造这个竞态：服务端下发 job.stop，``stop()`` 在这边把会话
    /// invalidate；与此同时旧任务的收尾路径还在 ``drainPendingUploads()`` 里
    /// 往同一条会话上补传 live.m3u8。
    ///
    /// 所以建任务这一步必须和 ``stop()`` 抢同一把锁：``stop()`` 是先在锁内把
    /// ``stopped`` 置位、出锁之后才 invalidate，于是锁内看到 ``stopped == false``
    /// 时建出来的任务一定早于 invalidate，最坏只是随后被取消——而看到已置位
    /// 就直接放弃，永远不会有「往废会话上建任务」这一幕。
    private func sendUpload(
        _ request: URLRequest,
        on session: URLSession
    ) async throws -> URLResponse? {
        // 任务句柄要跨出闭包给取消回调用，闭包本身在锁内同步执行，不存在并发写。
        final class TaskBox: @unchecked Sendable {
            var task: URLSessionDataTask?
        }
        let box = TaskBox()
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                lock.lock()
                guard !stopped else {
                    lock.unlock()
                    continuation.resume(throwing: ProxyError.stopped)
                    return
                }
                let task = session.dataTask(with: request) { _, response, error in
                    if let error {
                        continuation.resume(throwing: error)
                    } else {
                        continuation.resume(returning: response)
                    }
                }
                box.task = task
                task.resume()
                lock.unlock()
            }
        } onCancel: {
            box.task?.cancel()
        }
    }

    private func retryDelay(after attempt: Int, filename: String, reason: String) async {
        // 指数退避：第 1~4 次失败后分别等 0.5 / 1 / 2 / 4 秒（理由见 maxUploadAttempts）
        let delay = UInt64(250_000_000) << UInt64(min(attempt, 5))
        AppLogger.shared.warning(
            "产物上传将重试：job=\(jobID) name=\(filename) next_attempt=\(attempt + 1)/\(Self.maxUploadAttempts) delay_ms=\(delay / 1_000_000) reason=\(reason)" // i18n-ignore
        )
        do {
            try await Task.sleep(nanoseconds: delay)
        } catch {
            // stop() 取消任务时，尽快返回给调用方即可。
        }
    }

    private final class UploadConnection: @unchecked Sendable {
        private enum BodyMode {
            case chunked
            case contentLength(Int)
            case untilConnectionClose
        }

        private let id: ObjectIdentifier
        private let connection: NWConnection
        private weak var proxy: ArtifactUploadProxy?
        /// Network 回调、停止和上传完成回调必须汇聚到同一个串行队列。
        /// 该对象被 URLSession 的异步 Task 持有，不能只依赖 NWConnection
        /// 的回调队列来保护 responseSent 等状态。
        private let queue: DispatchQueue
        private var headerBuffer = Data()
        private var body = Data()
        private var mode: BodyMode?
        private var chunkedParser: ChunkedBodyParser?
        private var headersParsed = false
        private var bodyComplete = false
        private var uploadStarted = false
        private var responseSent = false
        private var stopped = false
        private var filename: String?
        private var query: String?
        private var uploadTask: Task<Void, Never>?
        /// 边产出边送：这条连接是 ffmpeg 推来的整条分片化 MP4，边收边切段回传
        private var progressive: ProgressiveUpload?

        init(
            id: ObjectIdentifier,
            connection: NWConnection,
            proxy: ArtifactUploadProxy,
            queue: DispatchQueue
        ) {
            self.id = id
            self.connection = connection
            self.proxy = proxy
            self.queue = queue
        }

        func start() {
            connection.stateUpdateHandler = { [weak self] state in
                guard let self else { return }
                if case let .failed(error) = state, !self.stopped, !self.bodyComplete {
                    self.abort(I18n.uploadLoopbackFailed("\(error)"))
                }
            }
            connection.start(queue: queue)
            receive()
        }

        func stop() {
            queue.async { [weak self] in
                self?.stopOnQueue()
            }
        }

        private func stopOnQueue() {
            guard !stopped else { return }
            stopped = true
            progressive?.cancel()
            uploadTask?.cancel()
            uploadTask = nil
            connection.cancel()
            proxy?.connectionDidFinish(id)
        }

        private func receive() {
            connection.receive(minimumIncompleteLength: 1, maximumLength: 64 * 1024) {
                [weak self] data, _, isComplete, error in
                guard let self else { return }
                guard !self.stopped else { return }
                if let data, !data.isEmpty, !self.bodyComplete {
                    self.consume(data)
                }

                if self.responseSent {
                    return
                }
                if self.bodyComplete {
                    self.beginUpload()
                    return
                }
                if case .untilConnectionClose? = self.mode, isComplete {
                    self.bodyComplete = true
                    self.beginUpload()
                    return
                }
                if let error {
                    self.abort(I18n.uploadReceiveFailed("\(error)"))
                    return
                }
                if isComplete {
                    self.abort(I18n.tr(.uploadClientClosedEarly))
                    return
                }
                self.receive()
            }
        }

        private func consume(_ data: Data) {
            if !headersParsed {
                headerBuffer.append(data)
                guard headerBuffer.count <= ArtifactUploadProxy.maxHeaderBytes else {
                    respond(status: 431, reason: "Request Header Fields Too Large")
                    return
                }
                guard let range = headerBuffer.range(of: ArtifactUploadProxy.headerTerminator) else {
                    return
                }
                let headerData = Data(headerBuffer[..<range.lowerBound])
                let remainder = Data(headerBuffer[range.upperBound...])
                headerBuffer.removeAll(keepingCapacity: false)
                guard parseHeaders(headerData) else { return }
                headersParsed = true
                if !remainder.isEmpty {
                    consumeBody(remainder)
                }
                return
            }
            consumeBody(data)
        }

        private func parseHeaders(_ data: Data) -> Bool {
            guard let text = String(data: data, encoding: .utf8) else {
                respond(status: 400, reason: "Bad Request")
                return false
            }
            let lines = text.components(separatedBy: "\r\n")
            guard let requestLine = lines.first else {
                respond(status: 400, reason: "Bad Request")
                return false
            }
            let requestParts = requestLine.split(separator: " ", maxSplits: 2)
            guard requestParts.count == 3, requestParts[0].uppercased() == "PUT" else {
                respond(status: 405, reason: "Method Not Allowed")
                return false
            }

            let target = String(requestParts[1])
            let targetString = target.hasPrefix("/") ? "http://127.0.0.1\(target)" : target
            guard let targetComponents = URLComponents(string: targetString),
                  let path = targetComponents.percentEncodedPath.removingPercentEncoding,
                  let rawFilename = path.split(separator: "/").last
            else {
                respond(status: 400, reason: "Bad Request")
                return false
            }
            let filename = String(rawFilename)
            guard ArtifactUploadProxy.isAllowedArtifactName(filename) else {
                proxy?.rejectArtifact(filename)
                respond(status: 404, reason: "Not Found")
                return false
            }
            guard let proxy,
                  proxy.remoteURL(filename: filename, query: targetComponents.percentEncodedQuery) != nil
            else {
                respond(status: 400, reason: "Bad Request")
                return false
            }

            var parsedHeaders: [String: String] = [:]
            for line in lines.dropFirst() {
                guard let separator = line.firstIndex(of: ":") else { continue }
                let key = line[..<separator].trimmingCharacters(in: .whitespaces).lowercased()
                let value = line[line.index(after: separator)...]
                    .trimmingCharacters(in: .whitespaces)
                parsedHeaders[key] = value
            }
            if parsedHeaders["expect"]?.lowercased() == "100-continue" {
                sendRaw("HTTP/1.1 100 Continue\r\n\r\n")
            }

            self.filename = filename
            query = targetComponents.percentEncodedQuery
            if filename == ArtifactUploadProxy.progressiveStreamName {
                // ffmpeg 的 HTTP 输出恒用分块传输；不是的话没法边收边切
                guard parsedHeaders["transfer-encoding"]?.lowercased().contains("chunked") == true else {
                    respond(status: 400, reason: "Bad Request")
                    return false
                }
                progressive = ProgressiveUpload(proxy: proxy, query: query)
            }
            if parsedHeaders["transfer-encoding"]?.lowercased().contains("chunked") == true {
                mode = .chunked
                chunkedParser = ChunkedBodyParser(
                    maxBodyBytes: ArtifactUploadProxy.maxArtifactBytes
                )
            } else if let lengthText = parsedHeaders["content-length"],
                      let length = Int(lengthText),
                      length >= 0,
                      length <= ArtifactUploadProxy.maxArtifactBytes
            {
                mode = .contentLength(length)
                if length == 0 { bodyComplete = true }
            } else if parsedHeaders["content-length"] != nil {
                respond(status: 413, reason: "Payload Too Large")
                return false
            } else {
                // 兼容没有 Content-Length 也没有 chunked 的 HTTP 客户端，
                // 以连接关闭作为 body 结束信号；ffmpeg 正常路径不会走这里。
                mode = .untilConnectionClose
            }
            return true
        }

        private func consumeBody(_ data: Data) {
            guard let mode else { return }
            switch mode {
            case let .contentLength(length):
                guard appendBody(data), body.count <= length else {
                    respond(status: 413, reason: "Payload Too Large")
                    return
                }
                if body.count == length { bodyComplete = true }
            case .untilConnectionClose:
                guard appendBody(data) else {
                    respond(status: 413, reason: "Payload Too Large")
                    return
                }
            case .chunked:
                guard var parser = chunkedParser else {
                    abort(I18n.tr(.chunkedParserNotInitialized))
                    return
                }
                let result = parser.append(data)
                if let progressive {
                    // 边收边切：解出来的字节立刻交出去，不在这里攒
                    let decoded = parser.takeBody()
                    chunkedParser = parser
                    if let failure = progressive.feed(decoded) {
                        abort(failure)
                        return
                    }
                    if case .complete = result { bodyComplete = true }
                    if case let .invalid(message) = result { abort(message) }
                    if case .tooLarge = result { respond(status: 413, reason: "Payload Too Large") }
                    return
                }
                chunkedParser = parser
                switch result {
                case .incomplete:
                    break
                case let .complete(parsedBody):
                    body = parsedBody
                    bodyComplete = true
                case let .invalid(message):
                    abort(message)
                case .tooLarge:
                    respond(status: 413, reason: "Payload Too Large")
                }
            }
        }

        private func appendBody(_ data: Data) -> Bool {
            guard data.count <= ArtifactUploadProxy.maxArtifactBytes - body.count else {
                return false
            }
            body.append(data)
            return true
        }

        private func beginUpload() {
            guard !stopped, !uploadStarted, !responseSent,
                  let filename,
                  let proxy
            else { return }
            uploadStarted = true
            if let progressive {
                // ffmpeg 正常收尾（转到片尾）：最后一段收齐了，补上收尾块再回 ffmpeg
                uploadTask = Task { [weak self] in
                    await progressive.finish()
                    self?.queue.async { [weak self] in
                        self?.finishUpload(UploadResult(statusCode: 201, message: nil, attempts: 1))
                    }
                }
                return
            }
            let data = body
            let query = query
            uploadTask = Task { [weak self, weak proxy] in
                guard let self, let proxy else { return }
                let result = await proxy.upload(data: data, filename: filename, query: query)
                self.queue.async { [weak self] in
                    self?.finishUpload(result)
                }
            }
        }

        private func finishUpload(_ result: UploadResult) {
            guard !stopped, !responseSent else { return }
            if result.succeeded {
                respond(status: result.statusCode, reason: "Created")
            } else {
                respond(status: result.statusCode, reason: result.message ?? "Bad Gateway")
            }
        }

        private func abort(_ message: String) {
            // 连接断了（多半是 seek 重启时 ffmpeg 被杀）：没转完的那一段不补收尾块，
            // NAS 那边的半截随下一轮重写作废
            progressive?.cancel()
            guard !stopped, !responseSent else { return }
            let name = filename ?? "unknown"
            AppLogger.shared.warning(
                "本地上传代理收到不完整产物：job=\(proxy?.jobID ?? "unknown") name=\(name) received_bytes=\(body.count) reason=\(message)" // i18n-ignore
            )
            respond(status: 499, reason: "Client Closed Request")
        }

        private func respond(status: Int, reason: String) {
            guard !stopped, !responseSent else { return }
            responseSent = true
            let safeReason = reason.replacingOccurrences(of: "\r", with: " ")
                .replacingOccurrences(of: "\n", with: " ")
            if status >= 400 {
                proxy?.rememberFailure(
                    I18n.uploadProxyRejected(filename: filename ?? "unknown", status: status, reason: safeReason)
                )
            }
            sendRaw(
                "HTTP/1.1 \(status) \(safeReason)\r\n" +
                "Content-Length: 0\r\nConnection: close\r\n\r\n"
            ) { [weak self] in
                self?.close()
            }
        }

        private func sendRaw(_ response: String, completion: (() -> Void)? = nil) {
            connection.send(
                content: Data(response.utf8),
                completion: .contentProcessed { _ in completion?() }
            )
        }

        private func close() {
            guard !stopped else { return }
            stopped = true
            uploadTask = nil
            connection.cancel()
            proxy?.connectionDidFinish(id)
        }
    }
}

/// 边产出边送的回传（docs/design/transcode-latency.md §5）：把 ffmpeg 推来的整条分片化 MP4
/// 切段（``FragmentSegmenter``），init 整个传，每个片段作为所属分片的一块按序传给 NAS；
/// 下一段的第一个片段到了（或 ffmpeg 正常收尾），这一段补一个收尾块，NAS 原子改名成正式分片。
///
/// 某一块传不上去（重试用尽、NAS 回 409 说中间缺了一块）：这一段不再分块，等它转完把内存里
/// 攒着的整段一次传上去——与整段落盘的老路完全一样，NAS 那边的半截随之作废。所以内存里同时
/// 只攒一段（几 MB）。所有上传在一条任务里串行，块的先后不会乱。
final class ProgressiveUpload: @unchecked Sendable {
    private enum Event {
        case output(FragmentSegmenter.Output)
        case end
    }

    private let lock = NSLock()
    private var segmenter: FragmentSegmenter
    private let continuation: AsyncStream<Event>.Continuation
    private var worker: Task<Void, Never>?

    init(proxy: ArtifactUploadProxy, query: String?) {
        segmenter = FragmentSegmenter(
            segmentSeconds: proxy.segmentSeconds, startSegment: proxy.startSegment
        )
        let (events, continuation) = AsyncStream<Event>.makeStream()
        self.continuation = continuation
        worker = Task { [weak proxy] in
            guard let proxy else { return }
            await Self.run(events, proxy: proxy, query: query)
        }
    }

    /// 喂进 ffmpeg 推来的字节；格式坏到切不了段时返回原因。
    func feed(_ data: Data) -> String? {
        guard !data.isEmpty else { return nil }
        let (outputs, failure): ([FragmentSegmenter.Output], String?) = lock.withLock {
            let outputs = segmenter.append(data)
            return (outputs, segmenter.failure)
        }
        for output in outputs {
            continuation.yield(.output(output))
        }
        return failure
    }

    /// ffmpeg 正常收尾：最后一段补收尾块，等全部传完。
    func finish() async {
        continuation.yield(.end)
        continuation.finish()
        await worker?.value
    }

    /// 连接断了或任务被叫停：不再上传，也不补收尾块。
    func cancel() {
        continuation.finish()
        worker?.cancel()
    }

    private struct Segment {
        let index: Int
        let name: String
        var nextPart = 0
        var buffer = Data()
        /// 分块传不上去了，转完整段重传
        var fallback = false
    }

    private static func run(
        _ events: AsyncStream<Event>,
        proxy: ArtifactUploadProxy,
        query: String?
    ) async {
        var current: Segment?
        for await event in events {
            if Task.isCancelled { return }
            switch event {
            case let .output(.initSegment(data)):
                _ = await proxy.uploadArtifact(data, name: "init.mp4", query: query)
            case let .output(.fragment(index, data, startsSegment)):
                if startsSegment || current?.index != index {
                    if let finished = current {
                        await complete(finished, proxy: proxy, query: query)
                    }
                    let name = String(format: "seg%05d.m4s", index)
                    current = Segment(index: index, name: name)
                    proxy.notify(.received(name: name, bytes: data.count))
                }
                guard var segment = current else { continue }
                segment.buffer.append(data)
                if !segment.fallback {
                    let result = await proxy.uploadPart(
                        data, name: segment.name, query: query, part: segment.nextPart, final: false
                    )
                    if result.succeeded {
                        if segment.nextPart == 0 {
                            proxy.notify(.uploaded(
                                name: segment.name, status: result.statusCode, attempts: result.attempts
                            ))
                        }
                        segment.nextPart += 1
                    } else if !Task.isCancelled {
                        segment.fallback = true
                        AppLogger.shared.warning(
                            "分片分块回传失败，转完后整段重传：job=\(proxy.jobID) name=\(segment.name) " + // i18n-ignore
                            "part=\(segment.nextPart) status=\(result.statusCode)"
                        )
                    }
                }
                current = segment
            case .end:
                if let finished = current {
                    await complete(finished, proxy: proxy, query: query)
                    current = nil
                }
            }
        }
    }

    /// 一段转完了：补收尾块；分块那条路走不通就整段重传。
    private static func complete(_ segment: Segment, proxy: ArtifactUploadProxy, query: String?) async {
        if Task.isCancelled { return }
        if !segment.fallback {
            let result = await proxy.uploadPart(
                Data(), name: segment.name, query: query, part: segment.nextPart, final: true
            )
            if result.succeeded { return }
            if Task.isCancelled { return }
        }
        _ = await proxy.uploadArtifact(segment.buffer, name: segment.name, query: query)
    }
}
