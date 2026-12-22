import SwiftUI

/// 任务中心的纯逻辑（无 UI、无请求，可单测）：归类与**唯一计数口径**、文案与状态推导，逐条移植自 Web
/// `lib/job-attention.ts`、`lib/task-activity.ts`、`components/job-center.tsx`。
///
/// 为什么集中成一个命名空间：外壳角标、活动页一级切换器、任务视角的状态选项卡必须读
/// 同一份判定，各算各的就会出现「角标 3、进行中 2」的自相矛盾（Web 的真实教训）。
/// 所有类型嵌套在 `TaskCenter` 下，避免与并行开发的其它模块撞名。
enum TaskCenter {}

// MARK: - JSON 小工具（Job 的 details / input_data / error 都是任意 JSON）

extension TaskCenter {
    /// 只认真正的字符串（Web `typeof x === "string" && x`），不把数字转成串
    static func string(_ dict: [String: API.JSONValue]?, _ key: String) -> String? {
        if case let .string(value)? = dict?[key], !value.isEmpty { return value }
        return nil
    }

    static func number(_ dict: [String: API.JSONValue]?, _ key: String) -> Double? {
        switch dict?[key] {
        case let .int(value)?: Double(value)
        case let .double(value)?: value.isFinite ? value : nil
        default: nil
        }
    }

    static func strings(_ dict: [String: API.JSONValue]?, _ key: String) -> [String] {
        guard case let .array(items)? = dict?[key] else { return [] }
        var seen = Set<String>()
        return items.compactMap { item in
            guard case let .string(value) = item, !value.isEmpty, seen.insert(value).inserted else { return nil }
            return value
        }
    }

    /// 数组长度或数字（Web `detailCount`）
    static func count(_ dict: [String: API.JSONValue]?, _ key: String) -> Int {
        switch dict?[key] {
        case let .array(items)?: items.count
        case let .int(value)?: value
        case let .double(value)?: Int(value)
        default: 0
        }
    }
}

// MARK: - 状态判定（job-attention）

extension TaskCenter {
    /// App 只展示媒体库自己的后台任务：扫描、元数据、字幕、章节、片头片尾、整理、转移、重复检查、短片等。
    /// 按前缀认，媒体库以后新增的任务类型不用跟着改
    static func isLibraryJob(_ job: API.JobView) -> Bool {
        job.jobType != "library.ingest" && ["library.", "media.", "subtitle.", "reels."].contains { job.jobType.hasPrefix($0) }
    }

    /// 需要用户判断的 Job 状态；与「需要处理」同口径
    static let attentionJobStatuses: Set<String> = ["blocked", "failed"]
    /// 「现在」时间线里的进行中状态
    static let activeFeedJobStatuses: Set<String> = ["queued", "running", "retry_wait", "cancelling", "waiting"]
    static let historyJobStatuses: Set<String> = ["succeeded", "cancelled"]
    /// 仍占着资源的活跃状态（含 blocked），拉取「活跃任务」时的口径
    static let activeJobStatuses: Set<String> = activeFeedJobStatuses.union(["blocked"])

    /// 失败任务是否已被用户忽略
    static func isDismissed(_ job: API.JobView) -> Bool { job.dismissedAt != nil }

    /// 这条 Job 是不是**现在**要用户动手：失败但已忽略的不算（issue #221 的出口）
    static func jobNeedsAttention(_ job: API.JobView) -> Bool {
        attentionJobStatuses.contains(job.status) && !isDismissed(job)
    }

    /// 已经了结的 Job：正常终态，加上被忽略的失败任务
    static func jobIsHistorical(_ job: API.JobView) -> Bool {
        historyJobStatuses.contains(job.status) || (job.status == "failed" && isDismissed(job))
    }

    /// 系统自动收口的取消（`system:` 前缀）：重跑没有意义，不给「重新执行」
    static func isSystemCancelled(_ job: API.JobView) -> Bool {
        job.status == "cancelled" && (job.cancelRequestedBy?.hasPrefix("system:") ?? false)
    }
}

// MARK: - 归类与计数（task-activity）

extension TaskCenter {
    /// 任务活动的归类结果。外壳角标、活动页切换器、任务视角的选项卡都读它。
    struct Activity {
        var attentionJobs: [API.JobView] = []
        var activeJobs: [API.JobView] = []
        var historicalJobs: [API.JobView] = []

        var attentionTotal: Int { attentionJobs.count }
        var activeTotal: Int { activeJobs.count }
        var historyTotal: Int { historicalJobs.count }
    }

    /// 汇总任务活动（Web `useTaskActivity`）。jobs 需已按更新时间倒序。
    static func buildActivity(jobs: [API.JobView]) -> Activity {
        var result = Activity()
        for job in jobs {
            if jobNeedsAttention(job) { result.attentionJobs.append(job) }
            if activeFeedJobStatuses.contains(job.status) { result.activeJobs.append(job) }
            if jobIsHistorical(job) { result.historicalJobs.append(job) }
        }
        return result
    }

    /// 角标展示模型：有需要处理时警示（红），否则进行中（蓝）；count 为 0 表示不出角标
    struct Badge: Equatable {
        var alert: Bool
        var count: Int
        var hint: String
    }

    static func badge(_ activity: Activity) -> Badge {
        if activity.attentionTotal > 0 {
            return Badge(alert: true, count: activity.attentionTotal, hint: String(localized: .navBadgesAttention(activity.attentionTotal)))
        }
        let active = activity.activeTotal
        return Badge(alert: false, count: active, hint: active > 0 ? String(localized: .navBadgesActive(active)) : String(localized: .navBadgesNoActive))
    }

    static func nonEmpty(_ value: String?) -> String? {
        guard let value, !value.isEmpty else { return nil }
        return value
    }
}

// MARK: - 文案表（job-center.tsx / task-center-view.tsx）

extension TaskCenter {
    static let jobTypeLabels: [String: String] = [
        "subtitle.generate": String(localized: .activityJobTypesSubtitleGenerate),
        "library.scan": String(localized: .activityJobTypesLibraryScan),
        "library.metadata.refresh": String(localized: .activityJobTypesLibraryMetadata),
        "media.metadata.refresh": String(localized: .activityJobTypesMediaMetadata),
        "library.chapter_images": String(localized: .activityJobTypesChapters),
        "library.skip_segments": String(localized: .activityJobTypesSkipSegments),
        "media.skip_segments": String(localized: .activityJobTypesSkipSegments),
        "reels.clips": String(localized: .activityJobTypesReelClips),
        "library.organize": String(localized: .activityJobTypesOrganize),
        "library.transfer": String(localized: .activityJobTypesTransfer),
    ]

    static let jobStatusLabels: [String: String] = [
        "queued": String(localized: .activityJobStatusQueued), "running": String(localized: .activityJobStatusRunning), "retry_wait": String(localized: .activityJobStatusRetryWait), "cancelling": String(localized: .activityJobStatusCancelling),
        "waiting": String(localized: .activityJobStatusWaiting), "blocked": String(localized: .activityJobStatusBlocked), "succeeded": String(localized: .activityJobStatusSucceeded), "failed": String(localized: .activityJobStatusFailed), "cancelled": String(localized: .activityJobStatusCancelled),
    ]

    static let jobPhaseLabels: [String: String] = [
        "queued": String(localized: .activityJobPhaseQueued), "preparing": String(localized: .activityJobPhasePreparing), "ocr": String(localized: .activityJobPhaseOcr), "syncing": String(localized: .activityJobPhaseSyncing),
        "glossary": String(localized: .activityJobPhaseGlossary), "translating": String(localized: .activityJobPhaseTranslating), "validating": String(localized: .activityJobPhaseValidating), "compressing": String(localized: .activityJobPhaseCompressing),
        "writing": String(localized: .activityJobPhaseWriting), "refreshing": String(localized: .activityJobPhaseRefreshing), "walking": String(localized: .activityJobPhaseWalking), "ingesting": String(localized: .activityJobPhaseIngesting),
        "probing": String(localized: .activityJobPhaseProbing), "assets": String(localized: .activityJobPhaseAssets), "analyzing": String(localized: .activityJobPhaseAnalyzing), "organizing": String(localized: .activityJobPhaseOrganizing), "transferring": String(localized: .activityJobPhaseTransferring),
        "identifying": String(localized: .activityJobPhaseIdentifying), "waiting_library": String(localized: .activityJobPhaseWaitingLibrary), "waiting_stable": String(localized: .activityJobPhaseWaitingStable),
        "finalizing": String(localized: .activityJobPhaseFinalizing), "retry_wait": String(localized: .activityJobPhaseRetryWait), "blocked": String(localized: .activityJobPhaseBlocked), "completed": String(localized: .activityJobPhaseCompleted), "cancelled": String(localized: .activityJobPhaseCancelled),
    ]

    static let languageLabels: [String: String] = [
        "chs": String(localized: .activityJobLanguagesChs), "cht": String(localized: .activityJobLanguagesCht), "eng": String(localized: .activityJobLanguagesEng), "jpn": String(localized: .activityJobLanguagesJpn), "kor": String(localized: .activityJobLanguagesKor), "fre": String(localized: .activityJobLanguagesFre),
        "ger": String(localized: .activityJobLanguagesGer), "spa": String(localized: .activityJobLanguagesSpa), "ita": String(localized: .activityJobLanguagesIta), "por": String(localized: .activityJobLanguagesPor), "rus": String(localized: .activityJobLanguagesRus), "tha": String(localized: .activityJobLanguagesTha),
    ]

    static let activeJobActions: [String: String] = [
        "subtitle.generate": String(localized: .activityRunningJobsSubtitles), "library.scan": String(localized: .activityRunningJobsScan), "library.metadata.refresh": String(localized: .activityRunningJobsLibraryMetadata),
        "media.metadata.refresh": String(localized: .activityRunningJobsMediaMetadata), "library.chapter_images": String(localized: .activityRunningJobsChapters), "library.organize": String(localized: .activityRunningJobsOrganize),
        "library.skip_segments": String(localized: .activityRunningJobsSkipSegments), "media.skip_segments": String(localized: .activityRunningJobsSkipSegments),
        "reels.clips": String(localized: .activityRunningJobsClips),
        "library.transfer": String(localized: .activityRunningJobsTransfer),
    ]

    static let completedJobActions: [String: String] = [
        "subtitle.generate": String(localized: .activityFinishedJobsSubtitles), "library.scan": String(localized: .activityFinishedJobsScan), "library.metadata.refresh": String(localized: .activityFinishedJobsMetadata),
        "media.metadata.refresh": String(localized: .activityFinishedJobsMetadata), "library.chapter_images": String(localized: .activityFinishedJobsChapters), "library.organize": String(localized: .activityFinishedJobsOrganize),
        "library.skip_segments": String(localized: .activityFinishedJobsSkipSegments), "media.skip_segments": String(localized: .activityFinishedJobsSkipSegments),
        "reels.clips": String(localized: .activityFinishedJobsClips),
        "library.transfer": String(localized: .activityFinishedJobsTransfer),
    ]

    /// 有自动来源的任务类型：忽略时可以连来源一起静音
    static let autoRecreatedJobTypes: [String: String] = [
        "subtitle.generate": String(localized: .activityJobsMuteSubtitle),
    ]

    /// 一个状态的展示三件套：文字、颜色（进度条与状态点共用）、是否呼吸
    struct StateMeta {
        var label: String
        var color: Color
        var pulse: Bool = false
    }

    /// Job 状态点颜色（job-center STATUS_STYLE）
    static func jobStatusMeta(_ status: String) -> StateMeta {
        let label = jobStatusLabels[status] ?? status
        switch status {
        case "running": return StateMeta(label: label, color: Theme.info, pulse: true)
        case "retry_wait", "cancelling": return StateMeta(label: label, color: Theme.warning)
        case "blocked", "failed": return StateMeta(label: label, color: Theme.danger)
        case "succeeded": return StateMeta(label: label, color: Theme.success)
        case "cancelled": return StateMeta(label: label, color: Color.white.opacity(0.3))
        default: return StateMeta(label: label, color: Color.white.opacity(0.4))
        }
    }
}

// MARK: - Job 文案推导

extension TaskCenter {
    static func jobString(_ job: API.JobView, _ key: String) -> String? {
        string(job.progress.details, key) ?? string(job.inputData, key)
    }

    /// 任务类型的显示名：内置类型用本地文案，插件任务用服务端给的名字（`job_type_label`），都没有显示原始类型。
    /// 与 Web `jobTypeLabel`（components/job-center.tsx）同一顺序
    static func jobTypeLabel(_ job: API.JobView) -> String {
        jobTypeLabels[job.jobType] ?? nonEmpty(job.jobTypeLabel) ?? job.jobType
    }

    /// Job 的错误信息（error.message）
    static func errorMessage(_ job: API.JobView) -> String? { string(job.error, "message") }

    /// 错误里服务端给的「重试」动作文案；没有给 = 这个失败重试没有意义
    static func retryActionLabel(_ job: API.JobView) -> String? {
        guard case let .array(items)? = job.error?["actions"] else { return nil }
        return items.first { $0["type"]?.stringValue == "retry_job" }?["label"]?.stringValue
    }

    /// Feed 主标题优先使用执行结果确认过的作品名（结构化参数；旧记录从《》里取）
    static func jobFeedIdentity(_ job: API.JobView) -> String? {
        let structured = job.progress.messageParams?["title"]?.stringValue
        let quoted = job.progress.message.firstMatch(of: /《([^》]+)》/).map { String($0.1) }
        guard let title = nonEmpty(structured) ?? nonEmpty(quoted) ?? jobString(job, "media_title") ?? jobString(job, "title") ?? nonEmpty(job.subject) else {
            return nil
        }
        // i18n-ignore: legacy built-in subjects; custom subjects and plugin names stay raw.
        if job.jobType == "library.search-index.refresh", title == "更新媒体库搜索索引" { return String(localized: .activityTasksRefreshSearchIndex) }
        // i18n-ignore: legacy built-in subject.
        if job.jobType == "library.duplicate-scan", title == "重复文件" { return String(localized: .libraryManageDuplicates) }
        if title.wholeMatch(of: /^[《「].+[》」]$/) != nil { return title }
        if job.jobType == "library.scan" { return String(localized: .activityTasksLibraryTitle(title)) }
        if job.jobType == "subtitle.generate" || job.jobType.contains("metadata.refresh") {
            return String(localized: .activityTasksMediaTitle(title))
        }
        return title
    }

    /// 「现在」时间线的处理量（带「已处理」前缀）
    static func feedProgressAmount(_ job: API.JobView) -> String? {
        guard let current = job.progress.current, let total = job.progress.total else { return nil }
        return switch job.jobType {
        case "subtitle.generate": String(localized: .activityTasksProcessedChunks(current, total))
        case "library.scan": String(localized: .activityTasksProcessedFiles(current, total))
        case "media.metadata.refresh": String(localized: .activityTasksProcessedImages(current, total))
        case "library.metadata.refresh": String(localized: .activityTasksProcessedItems(current, total))
        default: String(localized: .activityTasksProcessedOther(current, total))
        }
    }

    /// Job 卡片进度条下的处理量
    static func cardProgressAmount(_ job: API.JobView) -> String? {
        guard let current = job.progress.current, let total = job.progress.total else { return nil }
        return switch job.jobType {
        case "subtitle.generate": String(localized: .activityJobsProgressChunks(current, total))
        case "library.scan", "library.organize": String(localized: .activityJobsProgressFiles(current, total))
        case "library.transfer": String(localized: .activityJobsProgressPaths(current, total))
        case "media.metadata.refresh": String(localized: .activityJobsProgressImages(current, total))
        case "library.metadata.refresh": String(localized: .activityJobsProgressItems(current, total))
        default: String(localized: .activityJobsProgressOther(current, total))
        }
    }

    /// 「现在」时间线的发起方：「CLI 发起 · yee」
    static func feedOriginLabel(_ job: API.JobView) -> String {
        let origin = switch job.origin {
        case "cli": String(localized: .activityTasksOriginCli)
        case "agent": String(localized: .activityTasksOriginAgent)
        case "scheduler", "system": String(localized: .activityJobsOriginSystem)
        default: String(localized: .activityTasksOriginWeb)
        }
        return job.actorName.map { "\(origin) · \($0)" } ?? origin
    }

    /// Job 卡片页脚的发起方：「CLI · yee」
    static func cardOriginLabel(_ job: API.JobView) -> String {
        let origin = switch job.origin {
        case "cli": "CLI"
        case "agent": String(localized: .activityJobsOriginAgent)
        case "scheduler", "system": String(localized: .activityJobsOriginSystem)
        default: String(localized: .activityJobsOriginWeb)
        }
        return job.actorName.map { "\(origin) · \($0)" } ?? origin
    }

    static func activeJobStatus(_ job: API.JobView) -> String {
        if job.status == "running" { return activeJobActions[job.jobType] ?? String(localized: .activityTasksWorking) }
        return jobStatusLabels[job.status] ?? job.status
    }

    /// 历史标题：「《某剧》元数据刷新完成」「「电影」扫描已取消」；忽略的失败如实写「未完成」
    static func historicalJobTitle(_ job: API.JobView) -> String {
        let identity = jobFeedIdentity(job)
        if let identity, let action = completedJobActions[job.jobType] {
            return switch job.status {
            case "cancelled": String(localized: .activityTasksHistoryActionCancelled(identity, action))
            case "failed": String(localized: .activityTasksHistoryActionFailed(identity, action))
            default: String(localized: .activityTasksHistoryActionCompleted(identity, action))
            }
        }
        let name = identity ?? jobTypeLabel(job)
        return switch job.status {
        case "cancelled": String(localized: .activityTasksHistoryCancelled(name))
        case "failed": String(localized: .activityTasksHistoryFailed(name))
        default: String(localized: .activityTasksHistoryCompleted(name))
        }
    }

    static func historicalJobSummary(_ job: API.JobView) -> String {
        if job.jobType == "library.scan" {
            var parts: [String] = []
            if let identified = number(job.progress.details, "identified") { parts.append(String(localized: .activityJobsIdentified(Int(identified)))) }
            if let unidentified = number(job.progress.details, "unidentified") { parts.append(String(localized: .activityJobsUnidentified(Int(unidentified)))) }
            if !parts.isEmpty { return parts.joined(separator: " · ") }
        }
        if job.status == "failed", isDismissed(job) {
            return errorMessage(job) ?? nonEmpty(job.progress.message) ?? String(localized: .activityTasksFailedDismissed)
        }
        return nonEmpty(job.progress.message) ?? (job.status == "cancelled" ? String(localized: .activityTasksCancelled) : String(localized: .activityTasksCompleted))
    }

    /// 字幕任务的目标语言（「简体中文 + 英语（双语）」）
    static func subtitleLanguageLabel(_ job: API.JobView) -> String? {
        guard job.jobType == "subtitle.generate", let target = jobString(job, "target_language") else { return nil }
        let primary = languageLabels[target] ?? target
        guard let secondary = jobString(job, "secondary_language") else { return primary }
        return String(localized: .activityJobsBilingual(primary, languageLabels[secondary] ?? secondary))
    }

    /// 卡片上的领域明细小标签（最多 4 个，alert 为琥珀色）
    struct DetailItem: Hashable {
        var label: String
        var alert = false
    }

    /// 成功但有没办成的部分（刷新时几张图没下到）：时间线上画黄勾而不是绿勾，同 Web
    static func succeededWithProblems(_ job: API.JobView) -> Bool {
        job.status == "succeeded" && jobDetailItems(job).contains(where: \.alert)
    }

    static func jobDetailItems(_ job: API.JobView) -> [DetailItem] {
        let details = job.progress.details
        var items: [DetailItem] = []
        func int(_ key: String) -> Int? { number(details, key).map { Int($0) } }
        switch job.jobType {
        case "subtitle.generate":
            if let language = subtitleLanguageLabel(job) { items.append(DetailItem(label: language)) }
            if let done = int("done_events"), let total = int("total_events"), total != 0 {
                items.append(DetailItem(label: String(localized: .activityJobsSubtitleEvents(done, total))))
            }
            if details["uses_ocr"]?.boolValue == true { items.append(DetailItem(label: "PGS OCR")) }
            if let parallelism = int("parallelism"), parallelism > 1 { items.append(DetailItem(label: String(localized: .activityJobsParallelism(parallelism)))) }
            if let limits = int("rate_limit_count"), limits != 0 { items.append(DetailItem(label: String(localized: .activityJobsRateLimitRetries(limits)), alert: true)) }
        case "library.scan":
            if let v = int("identified"), v != 0 { items.append(DetailItem(label: String(localized: .activityJobsIdentified(v)))) }
            if let v = int("probed"), v != 0 { items.append(DetailItem(label: String(localized: .activityJobsProbed(v)))) }
            if let v = int("unidentified"), v != 0 { items.append(DetailItem(label: String(localized: .activityJobsUnidentified(v)), alert: true)) }
            if let v = int("marked_missing"), v != 0 { items.append(DetailItem(label: String(localized: .activityJobsMissing(v)), alert: true)) }
            let errors = count(details, "errors")
            if errors != 0 { items.append(DetailItem(label: String(localized: .activityJobsIssues(errors)), alert: true)) }
        case "library.organize":
            let errors = count(details, "errors")
            if errors != 0 { items.append(DetailItem(label: String(localized: .activityJobsIssues(errors)), alert: true)) }
        case "library.transfer":
            if let moved = number(details, "bytes_moved"), moved != 0 {
                items.append(DetailItem(label: String(localized: .activityJobsMovedBytes(ActivityFormat.bytes(moved)))))
            } else if let total = number(details, "total_bytes"), total != 0 {
                items.append(DetailItem(label: String(localized: .activityJobsTotalBytes(ActivityFormat.bytes(total)))))
            }
            if details["cross_device"]?.boolValue == true { items.append(DetailItem(label: String(localized: .activityJobsCrossDevice))) }
        case "library.metadata.refresh", "media.metadata.refresh":
            // 同 Web：正在刷新哪部、到哪一步已写在摘要文案里，这里只补失败（琥珀色）与图片记账
            if let failed = int("failed"), failed != 0 {
                items.append(DetailItem(label: String(localized: .activityJobsUnfinishedItems(failed)), alert: true))
            }
            let images: [String: API.JSONValue]? = if case let .object(value)? = details["images"] { value } else { nil }
            func image(_ key: String) -> Int { number(images, key).map { Int($0) } ?? 0 }
            if image("failed") != 0 { items.append(DetailItem(label: String(localized: .activityJobsFailedImages(image("failed"))), alert: true)) }
            if image("downloaded") != 0 {
                let size = ActivityFormat.bytes(number(images, "bytes") ?? 0)
                items.append(DetailItem(label: String(localized: .activityJobsDownloadedImages(image("downloaded"), size))))
            }
            if image("reused") != 0 { items.append(DetailItem(label: String(localized: .activityJobsReusedImages(image("reused"))))) }
            if image("adopted") != 0 { items.append(DetailItem(label: String(localized: .activityJobsAdoptedImages(image("adopted"))))) }
            if image("derived") != 0 { items.append(DetailItem(label: String(localized: .activityJobsDerivedImages(image("derived"))))) }
            if image("grabbed") != 0 { items.append(DetailItem(label: String(localized: .activityJobsGrabbedImages(image("grabbed"))))) }
        default:
            break
        }
        return Array(items.prefix(4))
    }

    /// 字幕任务的模型消耗
    struct UsageSummary {
        var requests: Int
        var failedRequests: Int
        var promptTokens: Int
        var completionTokens: Int
        var totalTokens: Int
        var cacheReadTokens: Int
        var totalDurationMs: Double
        var maxDurationMs: Double
    }

    static func subtitleUsageSummary(_ job: API.JobView) -> UsageSummary? {
        guard job.jobType == "subtitle.generate" else { return nil }
        func int(_ key: String) -> Int { Int(number(job.usage, key) ?? 0) }
        let summary = UsageSummary(
            requests: int("request_count"), failedRequests: int("failed_request_count"),
            promptTokens: int("prompt_tokens"), completionTokens: int("completion_tokens"),
            totalTokens: int("total_tokens"), cacheReadTokens: int("cache_read_tokens"),
            totalDurationMs: number(job.usage, "total_duration_ms") ?? 0,
            maxDurationMs: number(job.usage, "max_duration_ms") ?? 0
        )
        return summary.requests > 0 || summary.totalTokens > 0 || summary.totalDurationMs > 0 ? summary : nil
    }

    static func formatModelDuration(_ milliseconds: Double) -> String {
        if milliseconds <= 0 { return "—" }
        if milliseconds < 1000 { return String(localized: .activityJobsMilliseconds(Int(milliseconds.rounded()))) }
        return ActivityFormat.duration(seconds: max(1, (milliseconds / 1000).rounded()))
    }
}

// MARK: - 格式化（与 Web lib/format.ts、lib/time.ts 同口径）

/// 活动模块的格式化工具。字节格式与 Web `formatBytes` 逐字一致（「15.87 GB」「0 B」），
/// 不复用 `Formatters.bytes`（系统格式器的小数位与 Web 不同，同屏对照会对不上）。
enum ActivityFormat {
    static func bytes(_ value: Double?) -> String {
        guard let value, value.isFinite, value >= 0 else { return "—" }
        let units = ["B", "KB", "MB", "GB", "TB", "PB"]
        var number = value
        var index = 0
        while number >= 1024, index < units.count - 1 {
            number /= 1024
            index += 1
        }
        let rounded = (number * 100).rounded() / 100
        let digits = rounded >= 100 || index == 0 ? 0 : 2
        return String(format: "%.\(digits)f %@", rounded, units[index])
    }

    static func rate(_ bytesPerSecond: Double) -> String { "\(bytes(bytesPerSecond))/s" }

    /// 秒 → 「45 秒」「15 分钟」「1.5 小时」（Web `formatDuration`）
    static func duration(seconds: Double) -> String {
        guard seconds.isFinite, seconds > 0 else { return "—" }
        if seconds < 60 { return String(localized: .unitsDurationSeconds(Int(seconds))) }
        if seconds < 3600 { return String(localized: .unitsDurationMinutes(Int((seconds / 60).rounded()))) }
        let hours = seconds / 3600
        return hours == hours.rounded() ? String(localized: .unitsDurationHours(Int(hours))) : String(localized: .unitsDurationDecimalHours(hours))
    }

    /// 分钟 → 「2 小时 6 分钟」（Web `formatRuntimeMinutes`）
    static func runtime(minutes: Double) -> String {
        guard minutes.isFinite, minutes > 0 else { return "—" }
        let rounded = Int(minutes.rounded())
        if rounded < 60 { return String(localized: .unitsDurationMinutes(rounded)) }
        let remainder = rounded % 60
        return remainder > 0 ? String(localized: .unitsDurationHoursMinutesLong(rounded / 60, remainder)) : String(localized: .unitsDurationHours(rounded / 60))
    }

    /// 毫秒观看时长 → 「2 小时 6 分钟」；不足一分钟按一分钟，零显示「—」
    static func watched(_ ms: Int) -> String {
        guard ms > 0 else { return "—" }
        return runtime(minutes: max(1, (Double(ms) / 60_000).rounded()))
    }

    /// 毫秒 → 播放器习惯的 h:mm:ss / m:ss
    static func playClock(ms: Int) -> String {
        let total = max(0, ms / 1000)
        let h = total / 3600, m = (total % 3600) / 60, s = total % 60
        return h > 0 ? String(format: "%d:%02d:%02d", h, m, s) : String(format: "%d:%02d", m, s)
    }

    static func integer(_ value: Int) -> String { AppFormatting.number(value) }

    private static var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.locale = Locale(identifier: "zh_CN")
        return calendar
    }

    /// 「18:05」（本地时区）
    static func clock(_ raw: String?) -> String {
        guard let date = Formatters.date(raw) else { return "—" }
        let c = calendar.dateComponents([.hour, .minute], from: date)
        return String(format: "%02d:%02d", c.hour ?? 0, c.minute ?? 0)
    }

    /// 本地日期分组键「2026-09-25」
    static func dayKey(_ raw: String?) -> String {
        guard let date = Formatters.date(raw) else { return raw ?? "" }
        let c = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0)
    }

    /// 历史分组标题：今天早些时候 / 昨天 / 9月3日 / 2025年9月3日
    static func dayLabel(_ raw: String?) -> String {
        guard let date = Formatters.date(raw) else { return raw ?? "" }
        let calendar = calendar
        if calendar.isDateInToday(date) { return String(localized: .commonEarlierToday) }
        if calendar.isDateInYesterday(date) { return String(localized: .commonYesterday) }
        let thisYear = calendar.component(.year, from: date) == calendar.component(.year, from: .now)
        guard AppLanguage.identifier == "zh-Hans" else {
            let style = Date.FormatStyle(locale: AppLanguage.locale).month(.abbreviated).day()
            return date.formatted(thisYear ? style : style.year())
        }
        let c = calendar.dateComponents([.year, .month, .day], from: date)
        // i18n-ignore: Chinese keeps its legacy date wording; the system style renders 9/3.
        return thisYear ? "\(c.month ?? 0)月\(c.day ?? 0)日" : "\(c.year ?? 0)年\(c.month ?? 0)月\(c.day ?? 0)日"
    }

    /// 相对时间「几秒前」「3 分钟前」（Web formatRelativeTime，算法统一在 Formatters.fromNow）
    static func relative(_ raw: String?) -> String {
        guard let date = Formatters.date(raw) else { return raw == nil ? String(localized: .commonNever) : "" }
        return Formatters.fromNow(date)
    }

    /// 绝对时间「2026/09/25 18:05」
    static func dateTime(_ raw: String?) -> String {
        guard let date = Formatters.date(raw) else { return "—" }
        let c = calendar.dateComponents([.year, .month, .day, .hour, .minute], from: date)
        return String(format: "%04d/%02d/%02d %02d:%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0, c.hour ?? 0, c.minute ?? 0)
    }
}
