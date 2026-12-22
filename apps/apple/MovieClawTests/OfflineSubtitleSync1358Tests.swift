import CryptoKit
import Darwin
import Foundation
import Testing
@testable import MovieClaw

/// Issue #1358 逐现象合成回归测试：
/// - 现象 1：起播/后台补齐在双地址路由切换或当前路由断连时，字幕拉取必须走 `APIClient` 故障转移，
///   且所有跳过/失败路径都必须留下结构化可观测原因（不得静默吞错）。
/// - 现象 2：起播补齐超过 2 秒超时后在后台落盘，必须刷新当前播放会话的字幕菜单（保留内封轨与既有默认选轨契约），
///   选中后补齐的本机 `.srt` 字幕可直接由叠加层读取渲染，选中后补齐的本机 `.ass` 字幕则原地重开引擎原生渲染。
@Suite(.serialized)
struct OfflineSubtitleSync1358Tests {
    /// 8 秒 64x64 黑屏 H.264 + 静音 AAC + 1 条内封默认简中占位字幕（零宽字符 cue）的合法 MKV（2.4 KB），
    /// 用于在本地原文件直出模式下驱动真实 `PlaybackController` + `NativeEngine`。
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

    private static func makeManifest(
        itemId: Int = 200,
        fileId: Int = 202,
        aiSubtitleName: String = "Show - S06E02.ai-bilingual-chs-eng.chi.srt",
        format: String = "srt",
        unavailableReason: String? = nil,
        includeExternalInManifest: Bool = true,
        includeServerFile: Bool = true
    ) throws -> API.OfflineManifestView {
        let library = try JSONDecoder().decode(API.LibraryView.self, from: JSONSerialization.data(withJSONObject: makeLibraryJSON()))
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
            subtitleStreams: [
                API.SubtitleStreamView(codec: "subrip", language: "chi", title: "简体中文", forced: false, default: true, external: false, fileName: nil),
                API.SubtitleStreamView(codec: format, language: "chi", title: "简体中文 + 英语", forced: false, default: false, external: true, fileName: aiSubtitleName),
            ],
            playbackDefaults: nil,
            chapters: nil,
            cloud: nil,
            addedAt: "2026-11-25T10:00:00Z"
        )
        let item = API.LibraryItemDetailView(
            mediaItemId: itemId, kind: "tv", source: "tmdb", tmdbId: 99999, imdbId: nil, doubanId: nil,
            title: "测试剧集", originalTitle: "Test Show", englishTitle: nil, chineseTitle: nil,
            year: 2026, posterUrl: nil, backdropUrl: nil, logoUrl: nil,
            primaryAspect: 0.67, localMeta: nil, entryDirs: [], files: includeServerFile ? [serverFile] : [],
            fileCount: includeServerFile ? 1 : 0, totalSizeBytes: syntheticMkvData.count,
            seasons: [6], scraping: false, scrapingPhase: nil, chaptersPending: false,
            seriesName: nil, seriesCollectionId: nil, collections: []
        )
        let encodedTrack = ("external:" + aiSubtitleName).addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? "external:ai.\(format)"
        var manifestSubs: [API.OfflineSubtitleView] = [
            API.OfflineSubtitleView(
                trackRef: "embedded:0", format: "srt", language: "chi", title: "简体中文",
                isDefault: false, isForced: false, isAi: false, embedded: true,
                url: "/api/v1/playback/files/\(fileId)/subtitles?track=embedded%3A0&format=srt&token=ok"
            ),
        ]
        if includeExternalInManifest {
            manifestSubs.append(
                API.OfflineSubtitleView(
                    trackRef: "external:\(aiSubtitleName)", format: format, language: "chi", title: "简体中文 + 英语",
                    isDefault: true, isForced: false, isAi: true, embedded: false,
                    url: "/api/v1/playback/files/\(fileId)/subtitles?track=\(encodedTrack)&format=\(format)&token=ok"
                )
            )
        }
        return API.OfflineManifestView(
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
            defaultSubtitle: includeExternalInManifest ? "external:\(aiSubtitleName)" : "embedded:0",
            subtitles: manifestSubs,
            fontsUrl: nil,
            profiles: [],
            unavailableReason: unavailableReason,
            resumePositionMs: nil
        )
    }

    /// 现象 1：清单已返回 200，但当前选中的路由断连（如双地址切换/旧连接拒绝）时，
    /// `OfflinePackager.fetch` 此前绕过 `APIClient.perform` 不做故障转移，导致零 `/subtitles` 请求到达可用端并被静默吞错。
    @Test func phenomenon1SubtitleFetchFailsOverWhenActiveRouteRefusesConnection() async throws {
        let srtBody = "1\n00:00:00,500 --> 00:00:06,000\nE02合成双语AI字幕\n"
        let stub = try await SubtitleSyncHTTPStub.start(manifestJSON: Data(), manifestDelay: .zero, subtitleBody: srtBody)
        defer { stub.stop() }

        let deadLAN = ServerRoutes.Endpoint(origin: URL(string: "http://127.0.0.1:9")!, kind: "lan")
        let liveWAN = ServerRoutes.Endpoint(origin: URL(string: "http://127.0.0.1:\(stub.port)")!, kind: "wan")
        let server = ServerAddress(origin: deadLAN.origin)
        ServerRoutes.shared.install(
            ServerRoutes.Book(
                instanceId: stub.instanceId,
                hostKey: stub.hostKey,
                endpoints: [deadLAN, liveWAN],
                lanSubnets: []
            ),
            for: server
        )
        ServerRoutes.shared.setCurrent(.init(origin: deadLAN.origin, route: .lan), for: server)
        defer { ServerRoutes.shared.setCurrent(nil, for: server) }

        let ownerKey = "test-1358-p1-\(UUID().uuidString.prefix(8))"
        defer { OfflineDisk.remove(OfflineDisk.ownerDir(ownerKey)) }

        let unit = OfflineUnit(
            fileId: 202, mediaItemId: 200, season: 6, episode: 2, profile: "original",
            profileLabel: "原画", state: .done, expectedBytes: Int64(Self.syntheticMkvData.count),
            receivedBytes: Int64(Self.syntheticMkvData.count), fileExtension: "mkv",
            createdAt: Date(), completedAt: Date()
        )
        let emptySpec = OfflinePlaybackSpec(
            durationMs: 8_000, chapters: [], segments: [],
            audioTracks: [API.AudioTrackView(ref: "embedded:0", codec: "aac", channels: 1, language: "eng", isDefault: true)],
            defaultAudio: "embedded:0", subtitles: [], fonts: [],
            resolution: "1080p", videoCodec: "h264", container: "mkv"
        )
        try OfflineDisk.write(unit, to: OfflineDisk.unitFile(ownerKey, unit.mediaItemId, unit.fileId))
        try OfflineDisk.write(emptySpec, to: OfflineDisk.playbackFile(ownerKey, unit.mediaItemId, unit.fileId))

        let config = URLSessionConfiguration.ephemeral
        let session = URLSession(configuration: config)
        defer { session.invalidateAndCancel() }
        let api = APIClient(server: server, token: "dev-token", session: session)
        let manifest = try Self.makeManifest(itemId: 200, fileId: 202)

        let outcome = try await OfflinePackager.syncSubtitlesOutcome(
            ownerKey: ownerKey,
            unit: unit,
            manifest: manifest,
            api: api
        )

        #expect(outcome == .updated(downloads: 1, removed: 0, fonts: 0), "当前路由拒绝连接时，字幕拉取应自动故障转移到可用端并落盘")
        #expect(stub.subtitleRequestCount == 1, "应向可用端发出 1 次 /subtitles 请求")
        let spec = try #require(OfflineDisk.read(OfflinePlaybackSpec.self, from: OfflineDisk.playbackFile(ownerKey, 200, 202)))
        #expect(spec.subtitles.count == 1)
        #expect(spec.subtitles[0].isAi == true)
        #expect(spec.subtitles[0].isDefault == false)
    }

    /// 现象 1 诊断覆盖：所有跳过与失败路径都返回结构化 `Outcome` 与 `diagnosticSummary`，便于日志与播放记录定位根因。
    @MainActor
    @Test func phenomenon1StructuredSkipAndFailureDiagnostics() async throws {
        let ownerKey = "test-1358-diag-\(UUID().uuidString.prefix(8))"
        defer { OfflineDisk.remove(OfflineDisk.ownerDir(ownerKey)) }

        let unit = OfflineUnit(
            fileId: 202, mediaItemId: 200, season: 6, episode: 2, profile: "original",
            profileLabel: "原画", state: .done, expectedBytes: Int64(Self.syntheticMkvData.count),
            receivedBytes: Int64(Self.syntheticMkvData.count), fileExtension: "mkv",
            createdAt: Date(), completedAt: Date()
        )
        let emptySpec = OfflinePlaybackSpec(
            durationMs: 8_000, chapters: [], segments: [],
            audioTracks: [API.AudioTrackView(ref: "embedded:0", codec: "aac", channels: 1, language: "eng", isDefault: true)],
            defaultAudio: "embedded:0", subtitles: [], fonts: [],
            resolution: "1080p", videoCodec: "h264", container: "mkv"
        )
        try OfflineDisk.write(unit, to: OfflineDisk.unitFile(ownerKey, 200, 202))
        try OfflineDisk.write(emptySpec, to: OfflineDisk.playbackFile(ownerKey, 200, 202))

        let dummyAPI = APIClient(server: ServerAddress(origin: URL(string: "http://127.0.0.1:9")!), token: "dev-token")

        let missingServerFile = try Self.makeManifest(includeServerFile: false)
        let r1 = try await OfflinePackager.syncSubtitlesOutcome(ownerKey: ownerKey, unit: unit, manifest: missingServerFile, api: dummyAPI)
        #expect(r1 == .skipped(.missingServerFile))
        #expect(r1.diagnosticSummary == "skipped=missing_server_file")

        let degradedExternalMissing = try Self.makeManifest(includeExternalInManifest: false)
        let r2 = try await OfflinePackager.syncSubtitlesOutcome(ownerKey: ownerKey, unit: unit, manifest: degradedExternalMissing, api: dummyAPI)
        #expect(r2 == .skipped(.degradedManifest(.externalSubtitlesMissingInManifest)))
        #expect(r2.diagnosticSummary == "skipped=degraded_manifest(external_subtitles_missing_in_manifest)")

        let degradedUnavailable = try Self.makeManifest(unavailableReason: "source_missing")
        let r3 = try await OfflinePackager.syncSubtitlesOutcome(ownerKey: ownerKey, unit: unit, manifest: degradedUnavailable, api: dummyAPI)
        #expect(r3 == .skipped(.degradedManifest(.unavailableReason)))
        #expect(r3.diagnosticSummary == "skipped=degraded_manifest(unavailable_reason)")

        // syncWaiting 在 /subtitles 返回 HTTP 500 时必须返回结构化 failed(sync)=http(500) 而非静默吞错
        let normalManifest = try Self.makeManifest()
        let manifestEnvelope: [String: Any] = [
            "success": true,
            "data": try JSONSerialization.jsonObject(with: APIClient.encoder.encode(normalManifest)),
        ]
        let stub = try await SubtitleSyncHTTPStub.start(
            manifestJSON: try JSONSerialization.data(withJSONObject: manifestEnvelope),
            manifestDelay: .zero,
            subtitleBody: "",
            subtitleStatus: "500 Internal Server Error"
        )
        defer { stub.stop() }
        let liveAPI = APIClient(server: ServerAddress(origin: URL(string: "http://127.0.0.1:\(stub.port)")!), token: "dev-token")
        let waitResult = await OfflineSubtitleSync.shared.syncWaiting(unit: unit, ownerKey: ownerKey, api: liveAPI, timeout: 5)
        #expect(waitResult == .completed(.failed(stage: "sync", detail: "http(500)")))
        #expect(waitResult.diagnosticSummary == "failed(sync)=http(500)")
    }

    /// 现象 2：本机副本起播时，`/offline/manifest` 耗时超过 2 秒导致 `startLocal` 超时先行按旧 `playback.json` 起播；
    /// 后台补齐落盘后，同一播放会话的字幕菜单必须刷新出后补齐的 AI 外挂字幕（保留内封轨与默认选轨契约），
    /// 且选中该外挂 `.srt` 时 `overlaySubtitleURL` 必须返回可直接通过 `WebVTT.load` 解析渲染的本机 `file://` 地址。
    @MainActor
    @Test func phenomenon2LateSubtitleSyncAfter2sRefreshesActivePlaybackMenuAndLocalOverlay() async throws {
        let srtBody = "\u{FEFF}1\n00:00:00,500 --> 00:00:06,000\nE02晚到AI双语字幕\n"
        let manifest = try Self.makeManifest(itemId: 200, fileId: 202)
        let manifestEnvelope: [String: Any] = [
            "success": true,
            "data": try JSONSerialization.jsonObject(with: APIClient.encoder.encode(manifest)),
        ]
        let manifestJSON = try JSONSerialization.data(withJSONObject: manifestEnvelope)
        let stub = try await SubtitleSyncHTTPStub.start(
            manifestJSON: manifestJSON,
            manifestDelay: .milliseconds(2300),
            subtitleBody: srtBody
        )
        defer { stub.stop() }

        let origin = URL(string: "http://127.0.0.1:\(stub.port)")!
        let server = ServerAddress(origin: origin)
        let owner = OfflineOwner(instanceId: stub.instanceId, username: "tester-1358", origin: origin)
        try OfflineDisk.write(owner, to: OfflineDisk.ownerFile(owner.key))

        let summary = OfflineItemSummary(
            mediaItemId: 200, libraryId: 20, libraryName: "剧集", libraryKind: "tv",
            kind: "tv", title: "测试剧集", year: 2026, posterUrl: nil, backdropUrl: nil,
            primaryAspect: 0.67, addedAt: Date()
        )
        try OfflineDisk.write(summary, to: OfflineDisk.summaryFile(owner.key, 200))
        let unit = OfflineUnit(
            fileId: 202, mediaItemId: 200, season: 6, episode: 2, profile: "original",
            profileLabel: "原画", state: .done, expectedBytes: Int64(Self.syntheticMkvData.count),
            receivedBytes: Int64(Self.syntheticMkvData.count), fileExtension: "mkv",
            createdAt: Date(), completedAt: Date()
        )
        let unitDir = OfflineDisk.unitDir(owner.key, 200, 202)
        try OfflineDisk.write(unit, to: OfflineDisk.unitFile(owner.key, 200, 202))
        let emptySpec = OfflinePlaybackSpec(
            durationMs: 8_000, chapters: [], segments: [],
            audioTracks: [API.AudioTrackView(ref: "embedded:0", codec: "aac", channels: 1, language: "eng", isDefault: true)],
            defaultAudio: "embedded:0", subtitles: [], fonts: [],
            resolution: "1080p", videoCodec: "h264", container: "mkv"
        )
        try OfflineDisk.write(emptySpec, to: OfflineDisk.playbackFile(owner.key, 200, 202))
        try Self.syntheticMkvData.write(to: unitDir.appending(path: unit.mediaFileName))

        let store = OfflineStore.shared
        store.reset()
        defer {
            store.reset()
            OfflineDisk.remove(OfflineDisk.ownerDir(owner.key))
        }
        await store.adopt(server: server, username: owner.username)
        await store.waitUntilLoaded()

        let api = APIClient(server: server, token: "dev-token")
        let controller = PlaybackController(
            request: PlayRequest(mediaItemId: 200, season: 6, episode: 2, fileId: 202),
            api: api
        )
        defer { controller.close() }

        controller.start()

        // 1. 等待超过 2 秒超时后 `startLocal` 先按旧 `playback.json` 起播
        var startedLocal = false
        for _ in 0 ..< 80 {
            if controller.playsLocalCopy {
                startedLocal = true
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(startedLocal, "应在 2 秒超时后进入本机起播")
        #expect(controller.subtitles.options.allSatisfy { !$0.isAI }, "起播瞬间后台补齐尚未落盘，菜单里还没有 AI 外挂字幕")

        // 2. 等待后台补齐落盘并刷新当前播放会话的字幕菜单
        var refreshedAI: SubtitleOption?
        for _ in 0 ..< 100 {
            if let found = controller.subtitles.options.first(where: { $0.isAI && $0.ref.hasPrefix("external:") }) {
                refreshedAI = found
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        let aiOption = try #require(refreshedAI, "后台补齐落盘后，当前播放会话的字幕菜单应实时刷新出后补齐的 AI 外挂字幕")
        #expect(aiOption.isDefault == false, "补齐的 AI 外挂字幕仍遵循既有默认轨契约（isDefault = false）")
        #expect(controller.selectedSubtitle != aiOption.ref, "刷新菜单不得擅自改写当前默认选轨策略（现象 3 契约）")

        // 3. 在同一播放会话里选中后补齐的本机 `.srt` 外挂字幕，叠加层地址必须是干净的本机 `file://` URL 且可直接解析 cue
        controller.selectSubtitle(aiOption.ref)
        let overlayURL = try #require(controller.overlaySubtitleURL, "未在起播前登记进引擎的后补齐 `.srt` 必须由叠加层接管")
        #expect(overlayURL.isFileURL, "本机副本后补齐外挂字幕叠加层地址必须是 file://（实际：\(overlayURL.absoluteString)）")
        #expect(!overlayURL.absoluteString.contains("&format=vtt"), "不得对本机 file:// 路径拼接 &format=vtt")
        #expect(FileManager.default.fileExists(atPath: overlayURL.path), "overlaySubtitleURL 必须指向磁盘上真实落盘的字幕文件")

        let cues = try #require(await WebVTT.load(from: overlayURL, session: .shared), "SubtitleOverlay 必须能直接读取本机 file:// 字幕文件")
        #expect(cues.count == 1)
        #expect(cues[0].text == "E02晚到AI双语字幕")
    }

    /// 现象 2 纯逻辑覆盖：`replaceExternalSubtitles` 保留内封轨顺序并替换外挂轨，支持原文件与转码副本。
    @Test func phenomenon2ReplaceExternalSubtitlesPreservesEmbeddedTracks() {
        var tracks = SubtitleTracks.plan(
            [
                API.SubtitlePlanView(trackRef: "external:old.srt", kind: "vtt", language: "chi", isDefault: false, isAi: false, title: "旧外挂", isForced: false),
            ],
            urls: ["file:///tmp/subs/old.srt"]
        )
        _ = tracks.adoptEngineSubtitles([
            .init(language: "chi", codec: "subrip", channels: 0, isDefault: true, title: "简体中文", isForced: false),
        ])
        #expect(tracks.options.map(\.ref) == ["embedded:0", "external:old.srt"])

        let changed = tracks.replaceExternalSubtitles(
            [
                API.SubtitlePlanView(trackRef: "embedded:0", kind: "vtt", language: "chi", isDefault: false, isAi: false, title: "应保留原内封项", isForced: false),
                API.SubtitlePlanView(trackRef: "external:sync-ai.srt", kind: "vtt", language: "chi", isDefault: false, isAi: true, title: "简体中文 + 英语", isForced: false),
            ],
            urls: ["file:///tmp/subs/0-chi.srt", "file:///tmp/subs/sync-ai.srt"]
        )
        #expect(changed == true)
        #expect(tracks.options.map(\.ref) == ["embedded:0", "external:sync-ai.srt"])
        #expect(tracks.options[0].path == "", "引擎采纳的原内封轨不应被覆盖")
        #expect(tracks.options[1].path == "file:///tmp/subs/sync-ai.srt")
        #expect(tracks.options[1].isAI == true)

        // 幂等：重复刷新无变化返回 false
        let again = tracks.replaceExternalSubtitles(
            [
                API.SubtitlePlanView(trackRef: "external:sync-ai.srt", kind: "vtt", language: "chi", isDefault: false, isAi: true, title: "简体中文 + 英语", isForced: false),
            ],
            urls: ["file:///tmp/subs/sync-ai.srt"]
        )
        #expect(again == false)
    }

    /// 现象 2 补充：`WebVTT.load` 直接加载本机 `file://` `.srt`（含 UTF-8 BOM）与 `.vtt` 文件。
    @Test func phenomenon2WebVTTLoadReadsLocalFilesWithBOM() async throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: "mc-1358-vtt-\(UUID().uuidString)", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }

        let srtURL = dir.appending(path: "sync-ai.srt")
        try Data("\u{FEFF}1\r\n00:00:01,000 --> 00:00:03,500\r\n第一行\r\n第二行\r\n".utf8).write(to: srtURL)
        let srtCues = try #require(await WebVTT.load(from: srtURL, session: .shared))
        #expect(srtCues.count == 1)
        #expect(srtCues[0].start == 1.0)
        #expect(srtCues[0].end == 3.5)
        #expect(srtCues[0].text == "第一行\n第二行")

        let missingURL = dir.appending(path: "missing.srt")
        let missingCues = await WebVTT.load(from: missingURL, session: .shared)
        #expect(missingCues == nil)
    }
}

/// 最小本机回环 HTTP 桩：支持 `/api/v1/health`（含签名）、可延迟的 `/api/v1/offline/manifest` 与 `/subtitles`。
private nonisolated final class SubtitleSyncHTTPStub: @unchecked Sendable {
    let instanceId = "e2e-1358-\(UUID().uuidString.prefix(8))"
    let key = Curve25519.Signing.PrivateKey()
    var hostKey: String { key.publicKey.rawRepresentation.base64URLEncoded() }
    let port: Int

    private let socket: Int32
    private let manifestJSON: Data
    private let manifestDelay: Duration
    private let subtitleBody: Data
    private let subtitleStatus: String
    private let queue = DispatchQueue(label: "subtitle-sync-1358-stub")
    private let lock = NSLock()
    private var _manifestRequests = 0
    private var _subtitleRequests = 0

    var manifestRequestCount: Int { lock.withLock { _manifestRequests } }
    var subtitleRequestCount: Int { lock.withLock { _subtitleRequests } }

    private init(
        socket: Int32,
        port: Int,
        manifestJSON: Data,
        manifestDelay: Duration,
        subtitleBody: Data,
        subtitleStatus: String
    ) {
        self.socket = socket
        self.port = port
        self.manifestJSON = manifestJSON
        self.manifestDelay = manifestDelay
        self.subtitleBody = subtitleBody
        self.subtitleStatus = subtitleStatus
    }

    static func start(
        manifestJSON: Data,
        manifestDelay: Duration,
        subtitleBody: String,
        subtitleStatus: String = "200 OK"
    ) async throws -> SubtitleSyncHTTPStub {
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
        let stub = SubtitleSyncHTTPStub(
            socket: fd,
            port: Int(UInt16(bigEndian: addr.sin_port)),
            manifestJSON: manifestJSON,
            manifestDelay: manifestDelay,
            subtitleBody: Data(subtitleBody.utf8),
            subtitleStatus: subtitleStatus
        )
        stub.queue.async { stub.serve() }
        return stub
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
            let nonce = URLComponents(string: target)?.queryItems?.first(where: { $0.name == "nonce" })?.value
            let proofField: String
            if let nonce, let sig = try? key.signature(for: Data("movieclaw-health\n\(instanceId)\n\(nonce)".utf8)) {
                proofField = ",\"proof\":\"\(sig.base64URLEncoded())\""
            } else {
                proofField = ""
            }
            let body = Data("{\"status\":\"ok\",\"service\":\"MovieClaw\",\"environment\":\"production\",\"spec_hash\":\"x\",\"version\":\"0.52.2\",\"instance_id\":\"\(instanceId)\"\(proofField)}".utf8)
            writeResponse(client, status: "200 OK", contentType: "application/json", extraHeaders: "X-MovieClaw-Spec-Hash: x\r\n", body: body)
            return
        }

        if target.hasPrefix("/api/v1/offline/manifest") {
            lock.withLock { _manifestRequests += 1 }
            let delaySeconds = Double(manifestDelay.components.seconds) + Double(manifestDelay.components.attoseconds) / 1e18
            if delaySeconds > 0 {
                Thread.sleep(forTimeInterval: delaySeconds)
            }
            writeResponse(client, status: "200 OK", contentType: "application/json", body: manifestJSON)
            return
        }

        if target.contains("/subtitles?") {
            lock.withLock { _subtitleRequests += 1 }
            writeResponse(client, status: subtitleStatus, contentType: "text/plain; charset=utf-8", body: subtitleBody)
            return
        }

        writeResponse(client, status: "404 Not Found", contentType: "application/json", body: Data("{\"success\":false}".utf8))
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
