import CryptoKit
import Darwin
import Foundation
import Testing
@testable import MovieClaw

/// Issue #1387 回归与集成测试：
/// - 打开字幕菜单自动静默检查本机副本外挂字幕（含短冷却防抖）；
/// - 手动刷新跳过冷却，分别反馈「已更新」「已是最新」「失败」并在失败时保留原字幕；
/// - 起播 >2 秒同步仍在跑时打开菜单直接复用同一单飞任务（零重复请求）并暴露同步中态；
/// - 离线/失败后收到服务器连通性恢复通知时自动补齐本机副本字幕；
/// - 详情页本机行长按「同步字幕」依赖的 `OfflineSubtitleSync.syncOutcome` 准确返回更新/最新/失败。
@Suite(.serialized)
struct OfflineSubtitleRefresh1387Tests {
    /// 8 秒 64x64 黑屏 H.264 + 静音 AAC + 1 条内封默认简中字幕的合法 MKV（与 #1358 测试同夹具）。
    private static let syntheticMkvData: Data = Data(base64Encoded: """
    GkXfo6NChoEBQveBAULygQRC84EIQoKIbWF0cm9za2FCh4EEQoWBAhhTgGcBAAAAAAAJJxFNm3TAv4TR\
    LmHPTbuLU6uEFUmpZlOsgaFNu4tTq4QWVK5rU6yB8U27jFOrhBJUw2dTrIICHk27jFOrhBxTu2tTrIII\
    +uwBAAAAAAAAUwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\
    AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAFUmpZsu/hIuRp8cq17GDD0JATYCNTGF2ZjYy\
    LjEyLjEwMldBjUxhdmY2Mi4xMi4xMDJzpJC2MqeywasQxC/xfmAKNs3nRImIQL/AAAAAAAAWVK5rQSe/\
    hCDE81WuAQAAAAAAAIDXgQFzxYjzfV7d5rlrtZyBACK1nIN1bmSIgQCGj1ZfTVBFRzQvSVNPL0FWQ4OB\
    ASPjg4Q7msoA4JCwgUC6gUCagQJVsIRVuYEBVe6BAOwBAAAAAAAAAgAAY6KlAULACv/hABZnQsAK2hCb\
    ARAAAAMAEAAAAwAg8SJqAQAEaM4PyK4BAAAAAAAAS9eBAnPFiOtjR1RkCo9RnIEAIrWcg3VuZIiBAIaF\
    QV9BQUNWqoQHoSAAg4EC4ZGfgQG1iEC/QAAAAAAAYmSBIFXugQBjooUViFblAK4BAAAAAAAAO9eBA3PF\
    iLE6ruF9POn7nIEAU26M566A5L2T5Lit5paHIrWcg2NoaYaLU19URVhUL1VURjiDgRFV7oEAElTDZ0Ev\
    v4TetxLSc3OgY8CAZ8iaRaOHRU5DT0RFUkSHjUxhdmY2Mi4xMi4xMDJzc9djwItjxYjzfV7d5rlrtWfI\
    okWjh0VOQ09ERVJEh5VMYXZjNjIuMjguMTAyIGxpYngyNjRnyKFFo4hEVVJBVElPTkSHkzAwOjAwOjA4\
    LjAwMDAwMDAwMABzc9NjwItjxYjrY0dUZAqPUWfInkWjh0VOQ09ERVJEh5FMYXZjNjIuMjguMTAyIGFh\
    Y2fIoUWjiERVUkFUSU9ORIeTMDA6MDA6MDguMTI4MDAwMDAwAHNz02PAi2PFiLE6ruF9POn7Z8ieRaOH\
    RU5DT0RFUkSHkUxhdmM2Mi4yOC4xMDIgc3J0Z8ihRaOIRFVSQVRJT05Eh5MwMDowMDowMS4wMDAwMDAw\
    MDAAH0O2dURnv4R/1qD654EAo5mCAACA3gIATGF2YzYyLjI4LjEwMgACMEAOo0J1gQAAgAAAAlMGBf//\
    T9xF6b3m2Ui3lizYINkj7u94MjY0IC0gY29yZSAxNjUgcjMyMjIgYjM1NjA1YSAtIEguMjY0L01QRUct\
    NCBBVkMgY29kZWMgLSBDb3B5bGVmdCAyMDAzLTIwMjUgLSBodHRwOi8vd3d3LnZpZGVvbGFuLm9yZy94\
    MjY0Lmh0bWwgLSBvcHRpb25zOiBjYWJhYz0wIHJlZj0xIGRlYmxvY2s9MDotMzotMyBhbmFseXNlPTA6\
    MCBtZT1kaWEgc3VibWU9MCBwc3k9MSBwc3lfcmQ9Mi4wMDowLjcwIG1peGVkX3JlZj0wIG1lX3Jhbmdl\
    PTE2IGNocm9tYV9tZT0xIHRyZWxsaXM9MCA4eDhkY3Q9MCBjcW09MCBkZWFkem9uZT0yMSwxMSBmYXN0\
    X3Bza2lwPTEgY2hyb21hX3FwX29mZnNldD0wIHRocmVhZHM9MiBsb29rYWhlYWRfdGhyZWFkcz0xIHNs\
    aWNlZF90aHJlYWRzPTAgbnI9MCBkZWNpbWF0ZT0xIGludGVybGFjZWQ9MCBibHVyYXlfY29tcGF0PTAg\
    Y29uc3RyYWluZWRfaW50cmE9MCBiZnJhbWVzPTAgd2VpZ2h0cD0wIGtleWludD04IGtleWludF9taW49\
    MSBzY2VuZWN1dD0wIGludHJhX3JlZnJlc2g9MCByYz1jcmYgbWJ0cmVlPTAgY3JmPTIzLjAgcWNvbXA9\
    MC42MCBxcG1pbj0wIHFwbWF4PTY5IHFwc3RlcD00IGlwX3JhdGlvPTEuNDAgYXE9MACAAAAAFmWIhDom\
    KAAJAsnJyddddddddddddeCjiIIAgIABGCAHoI2hh4MAAADigIubggPoo4iCAQCAARggB6OIggGAgAEY\
    IAejiIICAIABGCAHo4iCAoCAARggB6OIggMAgAEYIAejiIIDgIABGCAHo4iCBACAARggB6OOgQPoAAAA\
    AAZBmiAXoIyjiIIEgIABGCAHo4iCBQCAARggB6OIggWAgAEYIAejiIIGAIABGCAHo4iCBoCAARggB6OI\
    ggcAgAEYIAejiIIHgIABGCAHo4iCCACAARggB6OOgQfQAAAAAAZBmkAXoIyjiIIIgIABGCAHo4iCCQCA\
    ARggB6OIggmAgAEYIAejiIIKAIABGCAHo4iCCoCAARggB6OIggsAgAEYIAejiIILgIABGCAHo4iCDACA\
    ARggB6OOgQu4AAAAAAZBmmAXoIyjiIIMgIABGCAHo4iCDQCAARggB6OIgg2AgAEYIAejiIIOAIABGCAH\
    o4iCDoCAARggB6OIgg8AgAEYIAejiIIPgIABGCAHo4iCEACAARggB6OOgQ+gAAAAAAZBmoAXoIyjiIIQ\
    gIABGCAHo4iCEQCAARggB6OIghGAgAEYIAejiIISAIABGCAHo4iCEoCAARggB6OIghMAgAEYIAcfQ7Z1\
    QTS/hPS6nj/nghOAo4iCAACAARggB6OIggCAgAEYIAejjoEACAAAAAAGQZqgF6CMo4iCAQCAARggB6OI\
    ggGAgAEYIAejiIICAIABGCAHo4iCAoCAARggB6OIggMAgAEYIAejiIIDgIABGCAHo4iCBACAARggB6OO\
    gQPwAAAAAAZBmsAXoIyjiIIEgIABGCAHo4iCBQCAARggB6OIggWAgAEYIAejiIIGAIABGCAHo4iCBoCA\
    ARggB6OIggcAgAEYIAejiIIHgIABGCAHo4iCCACAARggB6OOgQfYAAAAAAZBmuAXoIyjiIIIgIABGCAH\
    o4iCCQCAARggB6OIggmAgAEYIAejiIIKAIABGCAHo4iCCoCAARggB6OIggsAgAEYIAejiIILgIABGCAH\
    o4iCDACAARggBxxTu2uov4SSW+bUu6CzgQC3iveBAfGCA1PwgSS3j/eBA/GCA1PwggKmsoID6A==
    """)!

    private struct ExternalSubSpec: Sendable {
        var fileName: String
        var title: String
        var language: String
        var isAI: Bool
        var body: String
    }

    private static func makeLibraryJSON(id: Int = 20) -> [String: Any] {
        [
            "id": id, "name": "剧集", "kind": "tv", "source": "local",
            "capabilities": [
                "scraped": true, "episodic": true, "naming": true, "subscribable": true, "write_nfo": false,
                "default_aspect": 0.667, "jellyfin_collection": "tvshows", "playable": true,
            ],
            "generate_thumbnails": false, "extract_chapter_images": false, "detect_media_segments": false,
            "exclude_from_home": false, "auto_series_collections": false, "access_mode": "all", "admin_visible": true,
            "member_ids": [Int](), "viewer_access": true, "root_paths": [String](), "primary_root": NSNull(), "is_default": false,
            "match_rules": [[String: Any]](), "auto_clear_missing": false, "realtime_watch": false, "network_mount": false,
            "custom_cover": false, "scrape_overrides": [String: Any](),
            "stats": ["item_count": 1, "file_count": 1, "total_size_bytes": 2395, "unidentified_count": 0, "missing_count": 0, "ignored_count": 0],
            "scanning": false, "scan_progress": NSNull(), "last_scan": NSNull(), "organizing": false, "organize_progress": NSNull(),
            "last_organize": NSNull(), "metadata_refresh": NSNull(), "chapter_job": NSNull(),
            "created_at": "2026-10-01T00:00:00", "updated_at": "2026-10-01T00:00:00",
        ]
    }

    private static func makeManifestJSON(itemId: Int = 300, fileId: Int = 302, externals: [ExternalSubSpec]) throws -> Data {
        let library = try JSONDecoder().decode(API.LibraryView.self, from: JSONSerialization.data(withJSONObject: makeLibraryJSON()))
        var subStreams: [API.SubtitleStreamView] = [
            API.SubtitleStreamView(codec: "subrip", language: "chi", title: "简体中文", forced: false, default: true, external: false, fileName: nil),
        ]
        var manifestSubs: [API.OfflineSubtitleView] = [
            API.OfflineSubtitleView(
                trackRef: "embedded:0", format: "srt", language: "chi", title: "简体中文",
                isDefault: true, isForced: false, isAi: false, embedded: true,
                url: "/api/v1/playback/files/\(fileId)/subtitles?track=embedded%3A0&format=srt&token=ok"
            ),
        ]
        for sub in externals {
            subStreams.append(
                API.SubtitleStreamView(codec: "srt", language: sub.language, title: sub.title, forced: false, default: false, external: true, fileName: sub.fileName)
            )
            let encoded = ("external:" + sub.fileName).addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? "external:sub.srt"
            manifestSubs.append(
                API.OfflineSubtitleView(
                    trackRef: "external:\(sub.fileName)", format: "srt", language: sub.language, title: sub.title,
                    isDefault: false, isForced: false, isAi: sub.isAI, embedded: false,
                    url: "/api/v1/playback/files/\(fileId)/subtitles?track=\(encoded)&format=srt&token=ok"
                )
            )
        }
        let serverFile = API.LibraryFileView(
            id: fileId,
            filePath: "/media/Show/S06E02.mkv",
            fileName: "Show - S06E02.mkv",
            sizeBytes: syntheticMkvData.count,
            container: "mkv",
            resolution: "1080p",
            videoCodec: "h264",
            hdr: nil,
            bitDepth: 8,
            durationSeconds: 8,
            bitRate: 2400,
            frameRate: 1,
            colorSpace: "bt709",
            mediaSource: "WEB-DL",
            mediaSourceManual: false,
            releaseGroup: nil,
            source: "scanned",
            seasonNumber: 6,
            episodeNumber: 2,
            missing: false,
            state: "in_place",
            purgeAfter: nil,
            trashNote: nil,
            origin: API.FileOriginView(kind: "scan", label: "存量扫描发现", detail: nil),
            keptAt: nil,
            audioStreams: [
                API.AudioStreamView(codec: "aac", profile: nil, channels: 1, channelLayout: "mono", language: "eng", title: nil, default: true),
            ],
            subtitleStreams: subStreams,
            playbackDefaults: nil,
            chapters: nil,
            cloud: nil,
            addedAt: "2026-11-25T10:00:00Z"
        )
        let item = API.LibraryItemDetailView(
            mediaItemId: itemId, kind: "tv", source: "tmdb", tmdbId: 99999, imdbId: nil, doubanId: nil,
            title: "测试剧集", originalTitle: "Test Show", englishTitle: nil, chineseTitle: nil,
            year: 2026, posterUrl: nil, backdropUrl: nil, logoUrl: nil,
            primaryAspect: 0.67, localMeta: nil, entryDirs: [], files: [serverFile],
            fileCount: 1, totalSizeBytes: syntheticMkvData.count,
            seasons: [6], scraping: false, scrapingPhase: nil, chaptersPending: false,
            seriesName: nil, seriesCollectionId: nil, collections: []
        )
        let manifest = API.OfflineManifestView(
            fileId: fileId,
            mediaItemId: itemId,
            libraryId: 20,
            seasonNumber: 6,
            episodeNumber: 2,
            container: "mkv",
            sizeBytes: syntheticMkvData.count,
            durationMs: 8_000,
            item: item,
            library: library,
            season: API.SeasonEpisodesView(
                seasonNumber: 6,
                episodes: [
                    API.EpisodeView(
                        episodeNumber: 2, name: "第 2 集", overview: nil, airDate: nil,
                        stillUrl: nil, owned: true, fileIds: [fileId], positionMs: 0, played: false, progressPercent: nil
                    ),
                ],
                resumeEpisode: nil
            ),
            chapters: [],
            segments: [],
            audioTracks: [API.AudioTrackView(ref: "embedded:0", codec: "aac", channels: 1, language: "eng", isDefault: true)],
            defaultAudio: "embedded:0",
            defaultSubtitle: "embedded:0",
            subtitles: manifestSubs,
            fontsUrl: nil,
            profiles: [],
            unavailableReason: nil,
            resumePositionMs: nil
        )
        let envelope: [String: Any] = [
            "success": true,
            "data": try JSONSerialization.jsonObject(with: APIClient.encoder.encode(manifest)),
        ]
        return try JSONSerialization.data(withJSONObject: envelope)
    }

    @MainActor
    private static func seedLocalCopy(
        stub: DynamicSubtitleStub,
        itemId: Int = 300,
        fileId: Int = 302
    ) async throws -> (owner: OfflineOwner, unit: OfflineUnit, server: ServerAddress, api: APIClient) {
        let origin = URL(string: "http://127.0.0.1:\(stub.port)")!
        let server = ServerAddress(origin: origin)
        let owner = OfflineOwner(instanceId: stub.instanceId, username: "tester-1387", origin: origin)
        try OfflineDisk.write(owner, to: OfflineDisk.ownerFile(owner.key))

        let summary = OfflineItemSummary(
            mediaItemId: itemId, libraryId: 20, libraryName: "剧集", libraryKind: "tv",
            kind: "tv", title: "测试剧集", year: 2026, posterUrl: nil, backdropUrl: nil,
            primaryAspect: 0.67, addedAt: Date()
        )
        try OfflineDisk.write(summary, to: OfflineDisk.summaryFile(owner.key, itemId))
        let unit = OfflineUnit(
            fileId: fileId, mediaItemId: itemId, season: 6, episode: 2, profile: "original",
            profileLabel: "原画", state: .done, expectedBytes: Int64(syntheticMkvData.count),
            receivedBytes: Int64(syntheticMkvData.count), fileExtension: "mkv",
            createdAt: Date(), completedAt: Date()
        )
        let unitDir = OfflineDisk.unitDir(owner.key, itemId, fileId)
        try OfflineDisk.write(unit, to: OfflineDisk.unitFile(owner.key, itemId, fileId))
        let emptySpec = OfflinePlaybackSpec(
            durationMs: 8_000, chapters: [], segments: [],
            audioTracks: [API.AudioTrackView(ref: "embedded:0", codec: "aac", channels: 1, language: "eng", isDefault: true)],
            defaultAudio: "embedded:0", subtitles: [], fonts: [],
            resolution: "1080p", videoCodec: "h264", container: "mkv"
        )
        try OfflineDisk.write(emptySpec, to: OfflineDisk.playbackFile(owner.key, itemId, fileId))
        try syntheticMkvData.write(to: unitDir.appending(path: unit.mediaFileName))

        let store = OfflineStore.shared
        store.reset()
        await store.adopt(server: server, username: owner.username)
        await store.waitUntilLoaded()

        let api = APIClient(server: server, token: "dev-token")
        return (owner, unit, server, api)
    }

    @MainActor
    private static func waitUntil(timeoutMs: Int = 5_000, _ condition: () -> Bool) async -> Bool {
        let steps = max(1, timeoutMs / 50)
        for _ in 0 ..< steps {
            if condition() { return true }
            try? await Task.sleep(for: .milliseconds(50))
        }
        return condition()
    }

    /// 场景 1 & 2：播放中途服务端新增 AI 字幕 → 冷却期内打开菜单不重刷、冷却后打开自动静默补齐；
    /// 手动刷新跳过冷却并分别反馈 updated / upToDate / failed（失败保留已有字幕）→ 恢复后重试成功。
    @MainActor
    @Test func subtitleMenuAutoCheckCooldownAndManualRefreshLifecycle() async throws {
        let stub = try await DynamicSubtitleStub.start(manifestJSON: try Self.makeManifestJSON(externals: []))
        defer { stub.stop() }

        let seeded = try await Self.seedLocalCopy(stub: stub)
        defer {
            OfflineStore.shared.reset()
            OfflineDisk.remove(OfflineDisk.ownerDir(seeded.owner.key))
        }

        let controller = PlaybackController(
            request: PlayRequest(mediaItemId: 300, season: 6, episode: 2, fileId: 302),
            api: seeded.api
        )
        controller.localSubtitleAutoRefreshCooldown = .milliseconds(400)
        defer { controller.close() }

        controller.start()
        let started = await Self.waitUntil { controller.playsLocalCopy }
        #expect(started, "应成功起播本机副本")
        #expect(controller.canRefreshLocalSubtitles, "联网播本机副本时字幕菜单应可刷新")
        let requestsAfterStart = stub.manifestRequestCount
        #expect(requestsAfterStart == 1)

        // 1. 冷却期内打开菜单：不重复发起请求，也不显示多余反馈
        controller.subtitleMenuOpened()
        try await Task.sleep(for: .milliseconds(100))
        #expect(stub.manifestRequestCount == requestsAfterStart, "冷却期内打开字幕菜单不应重复请求")
        #expect(controller.subtitleRefreshFeedback == nil)

        // 2. 播放中途服务端新增 1 条 AI 双语字幕，过冷却窗口后打开菜单 → 自动静默拉取并原地出现
        let aiSub = ExternalSubSpec(
            fileName: "Show - S06E02.ai-bilingual-chs-eng.chi.srt",
            title: "简体中文 + 英语",
            language: "chi",
            isAI: true,
            body: "1\n00:00:00,500 --> 00:00:06,000\n播放中途生成AI字幕\n"
        )
        stub.update(manifestJSON: try Self.makeManifestJSON(externals: [aiSub]), subtitles: [aiSub.fileName: aiSub.body])
        try await Task.sleep(for: .milliseconds(450))

        controller.subtitleMenuOpened()
        let gotAI = await Self.waitUntil {
            controller.subtitles.options.contains(where: { $0.isAI && $0.ref.hasPrefix("external:") })
                && !controller.isRefreshingLocalSubtitles
        }
        #expect(gotAI, "过冷却后打开字幕菜单应自动补齐并原地展示新增 AI 字幕")
        #expect(controller.subtitleRefreshFeedback == .updated(downloads: 1))

        // 选中刚自动补齐的字幕，确认叠加层直接可读本机文件
        let aiOption = try #require(controller.subtitles.options.first(where: { $0.isAI }))
        controller.selectSubtitle(aiOption.ref)
        let overlayURL = try #require(controller.overlaySubtitleURL)
        let cues = try #require(await WebVTT.load(from: overlayURL, session: .shared))
        #expect(cues.first?.text == "播放中途生成AI字幕")

        // 3. 冷却期内手动点击刷新，无新增 → 应跳过冷却发起请求并明确提示「已是最新」
        let beforeManualUpToDate = stub.manifestRequestCount
        controller.refreshLocalSubtitlesManually()
        let gotUpToDate = await Self.waitUntil {
            stub.manifestRequestCount > beforeManualUpToDate && controller.subtitleRefreshFeedback == .upToDate
        }
        #expect(gotUpToDate, "手动刷新无变化时应提示已是最新")

        // 4. 服务端新增第 2 条字幕但字幕下载返回 500 → 手动刷新提示失败且保留原有第 1 条 AI 字幕
        let jpnSub = ExternalSubSpec(
            fileName: "Show - S06E02.jpn.srt",
            title: "日语",
            language: "jpn",
            isAI: false,
            body: "1\n00:00:01,000 --> 00:00:05,000\n日本語字幕\n"
        )
        stub.update(
            manifestJSON: try Self.makeManifestJSON(externals: [aiSub, jpnSub]),
            subtitles: [aiSub.fileName: aiSub.body, jpnSub.fileName: jpnSub.body],
            subtitleStatus: "500 Internal Server Error"
        )
        controller.refreshLocalSubtitlesManually()
        let gotFailed = await Self.waitUntil {
            controller.subtitleRefreshFeedback == .failed && !controller.isRefreshingLocalSubtitles
        }
        #expect(gotFailed, "字幕拉取失败时应明确展示失败反馈")
        #expect(controller.subtitles.options.filter { $0.ref.hasPrefix("external:") }.count == 1, "失败后应保留已同步的 1 条外挂字幕")

        // 5. 服务端恢复 200 → 再次手动刷新成功补齐第 2 条字幕
        stub.update(
            manifestJSON: try Self.makeManifestJSON(externals: [aiSub, jpnSub]),
            subtitles: [aiSub.fileName: aiSub.body, jpnSub.fileName: jpnSub.body],
            subtitleStatus: "200 OK"
        )
        controller.refreshLocalSubtitlesManually()
        let gotSecond = await Self.waitUntil {
            controller.subtitles.options.filter { $0.ref.hasPrefix("external:") }.count == 2
                && controller.subtitleRefreshFeedback == .updated(downloads: 1)
        }
        #expect(gotSecond, "恢复后手动重试应补齐第 2 条外挂字幕并提示已更新 1 条")
    }

    /// 场景 3：起播补齐耗时 >2 秒仍在后台运行时打开字幕菜单 → 直接复用同一单飞任务（零重复请求）并实时暴露同步中状态。
    @MainActor
    @Test func subtitleMenuAttachesToInFlightSlowStartupSyncWithoutDuplicateRequest() async throws {
        let aiSub = ExternalSubSpec(
            fileName: "Show - S06E02.ai-slow.chi.srt",
            title: "简体中文 + 英语",
            language: "chi",
            isAI: true,
            body: "1\n00:00:00,500 --> 00:00:05,000\n慢网起播单飞复用字幕\n"
        )
        let stub = try await DynamicSubtitleStub.start(
            manifestJSON: try Self.makeManifestJSON(externals: [aiSub]),
            subtitles: [aiSub.fileName: aiSub.body],
            manifestDelay: .milliseconds(2_600)
        )
        defer { stub.stop() }

        let seeded = try await Self.seedLocalCopy(stub: stub)
        defer {
            OfflineStore.shared.reset()
            OfflineDisk.remove(OfflineDisk.ownerDir(seeded.owner.key))
        }

        let controller = PlaybackController(
            request: PlayRequest(mediaItemId: 300, season: 6, episode: 2, fileId: 302),
            api: seeded.api
        )
        defer { controller.close() }

        controller.start()
        let started = await Self.waitUntil(timeoutMs: 4_000) { controller.playsLocalCopy }
        #expect(started, "2 秒超时后应先行进入本机播放")
        #expect(controller.isRefreshingLocalSubtitles, "起播同步仍在后台收尾时，菜单应实时识别同步中态")

        // 立刻打开字幕菜单：应挂接既有任务，不发出第 2 次 manifest 请求
        controller.subtitleMenuOpened()
        let finished = await Self.waitUntil(timeoutMs: 4_000) {
            controller.subtitles.options.contains(where: { $0.isAI }) && !controller.isRefreshingLocalSubtitles
        }
        #expect(finished, "后台起播任务完成后菜单应原地展示新字幕并结束加载态")
        #expect(stub.manifestRequestCount == 1, "挂接进行中的起播同步不得重复发 manifest 请求（实际：\(stub.manifestRequestCount)）")
        #expect(controller.subtitleRefreshFeedback == .updated(downloads: 1))
    }

    /// 场景 4：起播补齐失败（需重试标记置位）后，收到服务器连通性恢复通知时自动补齐并刷新字幕列表。
    @MainActor
    @Test func reachabilityRecoveryAutoBackfillsLocalSubtitlesAfterStartupFailure() async throws {
        let aiSub = ExternalSubSpec(
            fileName: "Show - S06E02.ai-recovered.chi.srt",
            title: "简体中文 + 英语",
            language: "chi",
            isAI: true,
            body: "1\n00:00:00,500 --> 00:00:05,000\n联网恢复自动补齐字幕\n"
        )
        let stub = try await DynamicSubtitleStub.start(
            manifestJSON: try Self.makeManifestJSON(externals: [aiSub]),
            subtitles: [aiSub.fileName: aiSub.body],
            manifestStatus: "503 Service Unavailable"
        )
        defer { stub.stop() }

        let seeded = try await Self.seedLocalCopy(stub: stub)
        defer {
            OfflineStore.shared.reset()
            OfflineDisk.remove(OfflineDisk.ownerDir(seeded.owner.key))
        }

        let controller = PlaybackController(
            request: PlayRequest(mediaItemId: 300, season: 6, episode: 2, fileId: 302),
            api: seeded.api
        )
        defer { controller.close() }

        controller.start()
        let started = await Self.waitUntil { controller.playsLocalCopy }
        #expect(started)
        #expect(controller.subtitles.options.allSatisfy { !$0.isAI }, "起播时服务端 503，菜单中尚无 AI 字幕")

        // 服务端恢复可用并触发连通性恢复通知 → 播放中自动补齐，无需打开菜单或重播
        stub.update(
            manifestJSON: try Self.makeManifestJSON(externals: [aiSub]),
            subtitles: [aiSub.fileName: aiSub.body],
            manifestStatus: "200 OK"
        )
        NotificationCenter.default.post(name: .serverReachabilityRecovered, object: nil)

        let recovered = await Self.waitUntil {
            controller.subtitles.options.contains(where: { $0.isAI && $0.ref.hasPrefix("external:") })
        }
        #expect(recovered, "收到连通性恢复通知后应自动补齐此前失败的本机字幕")
    }

    /// 场景 5：详情页本机行长按「同步字幕」使用的 `OfflineSubtitleSync.syncOutcome` 直接返回准确结果（新增 / 已是最新 / 失败）。
    @MainActor
    @Test func syncOutcomeReportsUpdatedUpToDateAndFailureForLocalFileRowAction() async throws {
        let aiSub = ExternalSubSpec(
            fileName: "Show - S06E02.ai-row.chi.srt",
            title: "简体中文 + 英语",
            language: "chi",
            isAI: true,
            body: "1\n00:00:00,500 --> 00:00:05,000\n本机行手动同步字幕\n"
        )
        let stub = try await DynamicSubtitleStub.start(
            manifestJSON: try Self.makeManifestJSON(externals: [aiSub]),
            subtitles: [aiSub.fileName: aiSub.body]
        )
        defer { stub.stop() }

        let seeded = try await Self.seedLocalCopy(stub: stub)
        defer {
            OfflineStore.shared.reset()
            OfflineDisk.remove(OfflineDisk.ownerDir(seeded.owner.key))
        }

        let first = await OfflineSubtitleSync.shared.syncOutcome(unit: seeded.unit, ownerKey: seeded.owner.key, api: seeded.api)
        #expect(first == .updated(downloads: 1, removed: 0, fonts: 0))
        #expect(!OfflineSubtitleSync.shared.isSyncing(ownerKey: seeded.owner.key, fileId: seeded.unit.fileId))

        let second = await OfflineSubtitleSync.shared.syncOutcome(unit: seeded.unit, ownerKey: seeded.owner.key, api: seeded.api)
        #expect(second == .skipped(.upToDate))

        stub.update(manifestJSON: Data(), manifestStatus: "500 Internal Server Error")
        let failed = await OfflineSubtitleSync.shared.syncOutcome(unit: seeded.unit, ownerKey: seeded.owner.key, api: seeded.api)
        if case .failed(stage: "manifest", detail: "http(500)") = failed {
            // expected
        } else {
            Issue.record("预期 failed(manifest)=http(500)，实际：\(String(describing: failed))")
        }
    }
}

/// 可动态切换响应与故障的回环 HTTP 桩（专用于 #1387 播放中途字幕变化测试）。
private nonisolated final class DynamicSubtitleStub: @unchecked Sendable {
    let instanceId = "e2e-1387-\(UUID().uuidString.prefix(8))"
    let key = Curve25519.Signing.PrivateKey()
    let port: Int

    private let socket: Int32
    private let queue = DispatchQueue(label: "subtitle-refresh-1387-stub")
    private let lock = NSLock()
    private var _manifestJSON: Data
    private var _manifestDelay: Duration
    private var _manifestStatus: String
    private var _subtitles: [String: Data]
    private var _subtitleStatus: String
    private var _manifestRequests = 0
    private var _subtitleRequests = 0

    var manifestRequestCount: Int { lock.withLock { _manifestRequests } }
    var subtitleRequestCount: Int { lock.withLock { _subtitleRequests } }

    private init(
        socket: Int32,
        port: Int,
        manifestJSON: Data,
        subtitles: [String: Data],
        manifestDelay: Duration,
        manifestStatus: String,
        subtitleStatus: String
    ) {
        self.socket = socket
        self.port = port
        _manifestJSON = manifestJSON
        _subtitles = subtitles
        _manifestDelay = manifestDelay
        _manifestStatus = manifestStatus
        _subtitleStatus = subtitleStatus
    }

    static func start(
        manifestJSON: Data,
        subtitles: [String: String] = [:],
        manifestDelay: Duration = .zero,
        manifestStatus: String = "200 OK",
        subtitleStatus: String = "200 OK"
    ) async throws -> DynamicSubtitleStub {
        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        addr.sin_port = 0
        let bound = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
        }
        guard bound == 0, listen(fd, 16) == 0 else { throw URLError(.cannotConnectToHost) }
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &len) }
        }
        let stub = DynamicSubtitleStub(
            socket: fd,
            port: Int(UInt16(bigEndian: addr.sin_port)),
            manifestJSON: manifestJSON,
            subtitles: subtitles.mapValues { Data($0.utf8) },
            manifestDelay: manifestDelay,
            manifestStatus: manifestStatus,
            subtitleStatus: subtitleStatus
        )
        stub.queue.async { stub.serve() }
        return stub
    }

    func update(
        manifestJSON: Data,
        subtitles: [String: String]? = nil,
        manifestDelay: Duration = .zero,
        manifestStatus: String = "200 OK",
        subtitleStatus: String = "200 OK"
    ) {
        lock.withLock {
            _manifestJSON = manifestJSON
            if let subtitles { _subtitles = subtitles.mapValues { Data($0.utf8) } }
            _manifestDelay = manifestDelay
            _manifestStatus = manifestStatus
            _subtitleStatus = subtitleStatus
        }
    }

    func stop() {
        Darwin.shutdown(socket, SHUT_RDWR)
        close(socket)
    }

    private func serve() {
        while true {
            let client = accept(socket, nil, nil)
            guard client >= 0 else { return }
            DispatchQueue.global().async { self.answer(client) }
        }
    }

    private func answer(_ client: Int32) {
        defer { close(client) }
        var buffer = [UInt8](repeating: 0, count: 8192)
        let count = read(client, &buffer, buffer.count)
        guard count > 0,
              let head = String(bytes: buffer[0 ..< count], encoding: .utf8),
              let firstLine = head.split(separator: "\r\n").first,
              let target = firstLine.split(separator: " ").dropFirst().first.map(String.init)
        else { return }

        if target.hasPrefix("/api/v1/health") {
            let body = Data("{\"status\":\"ok\",\"service\":\"MovieClaw\",\"environment\":\"production\",\"spec_hash\":\"x\",\"version\":\"0.53.0\",\"instance_id\":\"\(instanceId)\"}".utf8)
            writeResponse(client, status: "200 OK", contentType: "application/json", extraHeaders: "X-MovieClaw-Spec-Hash: x\r\n", body: body)
            return
        }

        if target.hasPrefix("/api/v1/offline/manifest") {
            let (delay, status, payload) = lock.withLock {
                _manifestRequests += 1
                return (_manifestDelay, _manifestStatus, _manifestJSON)
            }
            let delaySeconds = Double(delay.components.seconds) + Double(delay.components.attoseconds) / 1e18
            if delaySeconds > 0 { Thread.sleep(forTimeInterval: delaySeconds) }
            writeResponse(client, status: status, contentType: "application/json", extraHeaders: "X-MovieClaw-Spec-Hash: x\r\n", body: payload)
            return
        }

        if target.contains("/subtitles?") {
            let track = URLComponents(string: "http://localhost" + target)?
                .queryItems?.first(where: { $0.name == "track" })?.value ?? ""
            let fileName = track.hasPrefix("external:") ? String(track.dropFirst("external:".count)) : track
            let (status, body) = lock.withLock {
                _subtitleRequests += 1
                return (_subtitleStatus, _subtitles[fileName] ?? Data("1\n00:00:00,500 --> 00:00:02,000\nfallback\n".utf8))
            }
            writeResponse(client, status: status, contentType: "text/plain; charset=utf-8", extraHeaders: "X-MovieClaw-Spec-Hash: x\r\n", body: body)
            return
        }

        writeResponse(client, status: "404 Not Found", contentType: "application/json", extraHeaders: "X-MovieClaw-Spec-Hash: x\r\n", body: Data("{\"success\":false}".utf8))
    }

    private func writeResponse(_ client: Int32, status: String, contentType: String, extraHeaders: String = "", body: Data) {
        let header = "HTTP/1.1 \(status)\r\nContent-Type: \(contentType)\r\n\(extraHeaders)Content-Length: \(body.count)\r\nConnection: close\r\n\r\n"
        var payload = Data(header.utf8)
        payload.append(body)
        payload.withUnsafeBytes { raw in
            guard let base = raw.baseAddress else { return }
            var offset = 0
            while offset < payload.count {
                let written = write(client, base.advanced(by: offset), payload.count - offset)
                if written <= 0 { break }
                offset += written
            }
        }
    }
}
