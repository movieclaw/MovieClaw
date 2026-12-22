import Foundation
import Testing
@testable import MovieClaw

/// 任务中心的纯逻辑：媒体库任务的归类与计数口径、历史标题、播放设备名。
struct ActivityLogicTests {
    @Test @MainActor func deliveryColorsUseExecutorFactsAndDecodeLegacyResponses() {
        let legacy: API.PlaybackDeliveryView = decode(["mode": "transcode", "label": "软件转码"])
        #expect(legacy.executionKind == nil)
        #expect(ActivityPlaybackSessionRow.deliveryColor(legacy) == Theme.danger)
        let software: API.PlaybackDeliveryView = decode(["mode": "transcode", "label": "Software transcode", "execution_kind": "software"])
        #expect(ActivityPlaybackSessionRow.deliveryColor(software) == Theme.danger)
        let hardware: API.PlaybackDeliveryView = decode(["mode": "transcode", "label": "Custom raw label", "execution_kind": "hardware"])
        #expect(ActivityPlaybackSessionRow.deliveryColor(hardware) == Theme.warning)
        let remote: API.PlaybackDeliveryView = decode(["mode": "transcode", "label": "Remote transcode", "execution_kind": "remote"])
        #expect(ActivityPlaybackSessionRow.deliveryColor(remote) == .purple)
    }

    private func nn(_ value: Any?) -> Any { value ?? NSNull() }

    private func decode<T: Decodable>(_ json: [String: Any]) -> T {
        let data = try! JSONSerialization.data(withJSONObject: json)
        return try! JSONDecoder().decode(T.self, from: data)
    }

    private func job(
        id: String = "j1", type: String = "library.scan", status: String = "succeeded", dismissed: Bool = false,
        message: String = "", subject: String? = nil, resources: [[String: String]] = [], details: [String: Any] = [:],
        cancelledBy: String? = nil, updated: String = "2026-09-25T10:00:00+00:00", typeLabel: String? = nil,
        current: Int? = nil, total: Int? = nil
    ) -> API.JobView {
        decode([
            "id": id, "job_type": type, "job_type_label": nn(typeLabel), "subject": nn(subject), "definition_version": 1, "handler_revision": "x",
            "status": status, "input_data": [:], "result": NSNull(), "error": NSNull(), "usage": [:],
            "progress": ["mode": "determinate", "phase": "completed", "message": message, "details": details,
                         "current": nn(current), "total": nn(total)],
            "resources": resources.map { ["resource_type": $0["type"]!, "resource_id": $0["id"]!, "relation": "target"] },
            "origin": "system", "attempt": 1, "max_attempts": 2, "revision": 1,
            "cancel_requested_by": nn(cancelledBy), "dismissed_at": nn(dismissed ? "2026-09-25T10:00:00+00:00" : nil),
            "created_at": updated, "updated_at": updated,
        ])
    }

    @Test func jobTypeLabelPrefersLocalThenServerName() {
        // 内置类型：本地文案（服务端没给名字的老版本也一样）
        #expect(TaskCenter.jobTypeLabel(job(type: "library.scan")) == "扫描媒体库")
        // 插件任务：服务端给的名字；历史标题也用它
        let plugin = job(type: "strm-prefetch:backfill", status: "succeeded", typeLabel: "网盘规格预探")
        #expect(TaskCenter.jobTypeLabel(plugin) == "网盘规格预探")
        #expect(TaskCenter.historicalJobTitle(plugin) == "网盘规格预探完成")
        // 都没有：原始类型
        #expect(TaskCenter.jobTypeLabel(job(type: "acme:sync", typeLabel: "")) == "acme:sync")
    }

    @Test func attentionAndDismissed() {
        #expect(TaskCenter.jobNeedsAttention(job(status: "failed")))
        #expect(!TaskCenter.jobNeedsAttention(job(status: "failed", dismissed: true)))
        #expect(TaskCenter.jobIsHistorical(job(status: "failed", dismissed: true)))
        #expect(TaskCenter.isSystemCancelled(job(status: "cancelled", cancelledBy: "system:tree")))
    }

    @Test func activityCountsLibraryJobs() {
        let running = job(id: "gen", type: "library.subtitle_generation", status: "running")
        let failed = job(id: "scan", status: "failed")
        let history = job(id: "done", status: "succeeded")
        let activity = TaskCenter.buildActivity(jobs: [running, failed, history])
        #expect(activity.activeTotal == 1)
        #expect(activity.attentionTotal == 1)
        #expect(activity.historyTotal == 1)
        #expect(TaskCenter.badge(activity) == TaskCenter.Badge(alert: true, count: 1, hint: "1 项需要处理"))
    }

    /// 活动页只列媒体库自己的后台任务，服务器的其他任务（下载入库、插件等）不显示
    @Test func onlyLibraryJobsAreListed() {
        for type in ["library.scan", "library.scrape", "library.subtitle_generation"] {
            #expect(TaskCenter.isLibraryJob(job(type: type)), "\(type)")
        }
        for type in ["library.ingest", "torrent.cleanup", "acme:sync"] {
            #expect(!TaskCenter.isLibraryJob(job(type: type)), "\(type)")
        }
    }

    @Test func formats() {
        #expect(ActivityFormat.bytes(17_040_000_000) == "15.87 GB")
        #expect(ActivityFormat.bytes(0) == "0 B")
        #expect(ActivityFormat.watched(7_560_000) == "2 小时 6 分钟")
        #expect(ActivityFormat.duration(seconds: 5400) == "1.5 小时")
        #expect(ActivityFormat.playClock(ms: 630_000) == "10:30")
        #expect(ActivityFormat.dayLabel("2025-09-03T04:00:00+00:00") == "2025年9月3日")
        #expect(ActivityFormat.duration(seconds: 45) == "45 秒")
        #expect(ActivityFormat.runtime(minutes: 60) == "1 小时")
        #expect(TaskCenter.cardProgressAmount(job(details: [:], current: 3, total: 12)) == "3 / 12 个文件")
        #expect(TaskCenter.historicalJobTitle(job(type: "library.scan", status: "cancelled", subject: "电影")) == "「电影」扫描已取消")
    }

    /// 播放设备名：去「MovieClaw 」品牌前缀、设备名以客户端名打头时不重复（口径同 Web `deviceLabel`）
    @Test func deviceLabel() {
        #expect(WatchFormat.deviceLabel(client: "MovieClaw Web", deviceName: "Safari · iPhone") == "Web · Safari · iPhone")
        #expect(WatchFormat.deviceLabel(client: "Infuse", deviceName: "Apple TV") == "Infuse · Apple TV")
        #expect(WatchFormat.deviceLabel(client: "MovieClaw Apple TV", deviceName: "Apple TV · tvOS 27.0") == "Apple TV · tvOS 27.0")
        #expect(WatchFormat.deviceLabel(client: "MovieClaw Android", deviceName: "Android 16") == "Android 16")
        #expect(WatchFormat.deviceLabel(client: "MovieClaw iOS", deviceName: "iPhone · iOS 27.0") == "iPhone · iOS 27.0")
        #expect(WatchFormat.deviceLabel(client: "MovieClaw Android", deviceName: "Pixel 9 · Android 16") == "Pixel 9 · Android 16")
        #expect(WatchFormat.deviceLabel(client: "MovieClaw Android TV", deviceName: "BRAVIA 4K VH2 · Android 12")
            == "Android TV · BRAVIA 4K VH2 · Android 12")
        #expect(WatchFormat.deviceLabel(client: "MovieClaw Android", deviceName: "AndroidTV") == "Android · AndroidTV")
        #expect(WatchFormat.deviceLabel(client: "", deviceName: "") == "未知设备")
        #expect(WatchFormat.deviceLabel(client: "Infuse", deviceName: "") == "Infuse")
    }
}
