#if os(iOS)
import Foundation
import Testing
@testable import MovieClaw

/// 车载隔空播放（AirPlay）与本机离线副本端到端用户场景回归测试：
/// 1. 本机兼容 MP4 在开启无线 AirPlay 视频投屏时，原地切换至系统 `AVPlayerEngine` 直传 `file://` 并正常起播（绕开本机 HTTP 回环，兼容车载点对点 / 隔离 Wi-Fi）；
/// 2. 车载 AirPlay 卡顿 / 连续失败触发 `nativeFallback` 时，绝不把完好的本机下载文件误标成「文件损坏」，断开 AirPlay 后点「重试」即可继续播放本机文件；
/// 3. 旧版已误写成 `"damaged": true`（无 `damageVerified`）但磁盘视频文件完好的存量离线副本，升级启动后自动自愈恢复可播，真截断文件则保持损坏标记。
@Suite(.serialized)
struct OfflineAirPlayE2ETests {
    /// 4 秒 64x64 H.264 Baseline + 静音 AAC faststart MP4（3800 字节），可同时由 `NativeEngine` 与系统 `AVPlayerEngine` 真实解码起播。
    static let syntheticMp4Data: Data = Data(base64Encoded: """
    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\
    BAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQA\
    AAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAA\
    BAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQA\
    AAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAA\
    BAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQA\
    AAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAABAAAAAQAAAAEAAAANHN0Y28AAAAAAAAACQAACQEAAAuiAAAM\
    BAAADHoAAAzYAAANTgAADawAAA4iAAAOgAAAABpzZ3BkAQAAAHJvbGwAAAACAAAAAf//AAAAHHNiZ3AAAAAAcm9s\
    bAAAAAEAAACuAAAAAQAAAGJ1ZHRhAAAAWm1ldGEAAAAAAAAAIWhkbHIAAAAAAAAAAG1kaXJhcHBsAAAAAAAAAAAA\
    AAAALWlsc3QAAAAlqXRvbwAAAB1kYXRhAAAAAQAAAABMYXZmNjIuMTIuMTAyAAAACGZyZWUAAAXfbWRhdN4CAExh\
    dmM2Mi4yOC4xMDIAAjBADgAAAm0GBf//adxF6b3m2Ui3lizYINkj7u94MjY0IC0gY29yZSAxNjUgcjMyMjIgYjM1\
    NjA1YSAtIEguMjY0L01QRUctNCBBVkMgY29kZWMgLSBDb3B5bGVmdCAyMDAzLTIwMjUgLSBodHRwOi8vd3d3LnZp\
    ZGVvbGFuLm9yZy94MjY0Lmh0bWwgLSBvcHRpb25zOiBjYWJhYz0wIHJlZj0zIGRlYmxvY2s9MTowOjAgYW5hbHlz\
    ZT0weDE6MHgxMTEgbWU9aGV4IHN1Ym1lPTcgcHN5PTEgcHN5X3JkPTEuMDA6MC4wMCBtaXhlZF9yZWY9MSBtZV9y\
    YW5nZT0xNiBjaHJvbWFfbWU9MSB0cmVsbGlzPTEgOHg4ZGN0PTAgY3FtPTAgZGVhZHpvbmU9MjEsMTEgZmFzdF9w\
    c2tpcD0xIGNocm9tYV9xcF9vZmZzZXQ9LTIgdGhyZWFkcz0yIGxvb2thaGVhZF90aHJlYWRzPTEgc2xpY2VkX3Ro\
    cmVhZHM9MCBucj0wIGRlY2ltYXRlPTEgaW50ZXJsYWNlZD0wIGJsdXJheV9jb21wYXQ9MCBjb25zdHJhaW5lZF9p\
    bnRyYT0wIGJmcmFtZXM9MCB3ZWlnaHRwPTAga2V5aW50PTIga2V5aW50X21pbj0xIHNjZW5lY3V0PTQwIGludHJh\
    X3JlZnJlc2g9MCByY19sb29rYWhlYWQ9MiByYz1jcmYgbWJ0cmVlPTEgY3JmPTIzLjAgcWNvbXA9MC42MCBxcG1p\
    bj0wIHFwbWF4PTY5IHFwc3RlcD00IGlwX3JhdGlvPTEuNDAgYXE9MToxLjAwAIAAAAAXZYiEBTyYoAA/vycnJ111\
    1111111114ABGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEY\
    IAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHAAAABkGaOAp4RgEYIAcBGCAHARggBwEYIAcBGCAHARggBwEY\
    IAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcAAAAa\
    ZYiCAW///8PRQABT38nJyddddddddddddeABGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAH\
    ARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcAAAAGQZo4CnhGARggBwEYIAcBGCAH\
    ARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEY\
    IAcBGCAHARggBwAAABpliIQFv///D0UAAU9/JycnXXXXXXXXXXXXgAEYIAcBGCAHARggBwEYIAcBGCAHARggBwEY\
    IAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwAAAAZBmjgK\
    eEYBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAH\
    ARggBwEYIAcBGCAHARggBwEYIAcBGCAHAAAAGmWIggFv///D0UAAU9/JycnXXXXXXXXXXXXgARggBwEYIAcBGCAH\
    ARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEY\
    IAcBGCAHAAAABkGaOAl4RgEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEY\
    IAcBGCAHARggBwEYIAcBGCAHARggBwEYIAcBGCAHARggBwEYIAc=
    """)!

    /// 8 秒 64x64 H.264 + AAC 的合法 MKV（用于模拟系统播放器不原生直通、必须走自研引擎换封装的离线原片）。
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

    @MainActor
    private static func restoreOnlineReachability(origin: URL) async {
        ServerReachability.shared.noteBackground()
        ServerReachability.shared.track(server: ServerAddress(origin: origin))
        ServerReachability.report(origin: origin, outcome: .success, startedAt: Date())
        for _ in 0 ..< 20 where ServerReachability.shared.isOffline {
            try? await Task.sleep(for: .milliseconds(20))
        }
    }

    /// 场景 1：用户在车上（离线环境）播放已下载的 H.264+AAC MP4 原片，开启无线 AirPlay 视频投屏后，
    /// 控制器应原地切换为系统 `AVPlayerEngine` 直接播放本机 `file://` 文件并顺利进入 `.playing`，本机副本保持完好。
    @MainActor
    @Test func carAirPlayOnDownloadedMP4SwitchesToDirectAVPlayerFilePlayback() async throws {
        let suffix = UUID().uuidString.prefix(8)
        let origin = URL(string: "http://127.0.0.1:49\(Int.random(in: 100 ... 999))")!
        let server = ServerAddress(origin: origin)
        let owner = OfflineOwner(instanceId: "airplay-mp4-\(suffix)", username: "car-user", origin: origin)
        try OfflineDisk.write(owner, to: OfflineDisk.ownerFile(owner.key))
        OfflineOwners.remember(owner.instanceId, for: origin)

        let itemId = 8101
        let fileId = 8102
        let summary = OfflineItemSummary(
            mediaItemId: itemId, libraryId: 1, libraryName: "电影", libraryKind: "movie",
            kind: "movie", title: "车载投屏测试片", year: 2026, posterUrl: nil, backdropUrl: nil,
            primaryAspect: 0.67, addedAt: Date()
        )
        try OfflineDisk.write(summary, to: OfflineDisk.summaryFile(owner.key, itemId))

        let unit = OfflineUnit(
            fileId: fileId, mediaItemId: itemId, season: 0, episode: 0, profile: "original",
            profileLabel: "原画", state: .done, expectedBytes: Int64(Self.syntheticMp4Data.count),
            receivedBytes: Int64(Self.syntheticMp4Data.count), fileExtension: "mp4",
            createdAt: Date(), completedAt: Date()
        )
        let spec = OfflinePlaybackSpec(
            durationMs: 4_000, chapters: [], segments: [],
            audioTracks: [API.AudioTrackView(ref: "embedded:0", codec: "aac", channels: 1, language: "eng", isDefault: true)],
            defaultAudio: "embedded:0", subtitles: [], fonts: [],
            resolution: "1080p", videoCodec: "h264", container: "mp4"
        )
        let unitDir = OfflineDisk.unitDir(owner.key, itemId, fileId)
        try OfflineDisk.write(unit, to: OfflineDisk.unitFile(owner.key, itemId, fileId))
        try OfflineDisk.write(spec, to: OfflineDisk.playbackFile(owner.key, itemId, fileId))
        try Self.syntheticMp4Data.write(to: unitDir.appending(path: unit.mediaFileName))

        let store = OfflineStore.shared
        store.reset()
        defer {
            store.reset()
            OfflineDisk.remove(OfflineDisk.ownerDir(owner.key))
        }
        await store.adopt(server: server, username: owner.username)
        await store.waitUntilLoaded()
        ServerReachability.shared.enterOffline()
        defer { Task { @MainActor in await Self.restoreOnlineReachability(origin: origin) } }

        let controller = PlaybackController(
            request: PlayRequest(mediaItemId: itemId, fileId: fileId),
            api: APIClient(server: server, token: "dev-token")
        )
        defer { controller.close() }
        controller.start()

        var startedOnNative = false
        for _ in 0 ..< 80 {
            if controller.playsLocalCopy, controller.engine?.kind == .native,
               [.buffering, .playing].contains(controller.phase) {
                startedOnNative = true
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(startedOnNative, "起播本机副本应先由自研引擎装载")

        // 模拟用户在控制中心 / 播放器内连上车载无线 AirPlay 视频屏幕
        controller.engine?.onEvent?(.externalPlayback(true))

        var switchedToAVPlayer = false
        for _ in 0 ..< 100 {
            if controller.playsLocalCopy, controller.engine?.kind == .avPlayer,
               controller.phase == .playing || controller.phase == .ended {
                switchedToAVPlayer = true
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(switchedToAVPlayer, "无线 AirPlay 视频激活后，兼容 MP4 本机副本应原地切到系统 AVPlayerEngine 直传 file:// 并顺利开播")
        #expect(store.units[fileId]?.damaged == false, "切换与播放全程不得改动本机副本的完好状态")
        await Self.restoreOnlineReachability(origin: origin)
    }

    /// 场景 2（用户报障现场端到端复现）：在车上离线播放已下载的 MKV 原片，车载 AirPlay 投屏卡在缓冲并连续报错耗尽重试额度（进入 `nativeFallback`），
    /// 修复后本机文件绝不被误标为「文件损坏」；断开 AirPlay 后点击「重试」仍可立即正常播放本机离线文件。
    @MainActor
    @Test func carAirPlayRepeatedFailureOnDownloadedMKVNeverCorruptsLocalFileAndRecoversOnRetry() async throws {
        let suffix = UUID().uuidString.prefix(8)
        let origin = URL(string: "http://127.0.0.1:49\(Int.random(in: 100 ... 999))")!
        let server = ServerAddress(origin: origin)
        let owner = OfflineOwner(instanceId: "airplay-mkv-\(suffix)", username: "car-user", origin: origin)
        try OfflineDisk.write(owner, to: OfflineDisk.ownerFile(owner.key))
        OfflineOwners.remember(owner.instanceId, for: origin)

        let itemId = 8201
        let fileId = 8202
        let summary = OfflineItemSummary(
            mediaItemId: itemId, libraryId: 1, libraryName: "剧集", libraryKind: "tv",
            kind: "tv", title: "车载 MKV 回归测试", year: 2026, posterUrl: nil, backdropUrl: nil,
            primaryAspect: 0.67, addedAt: Date()
        )
        try OfflineDisk.write(summary, to: OfflineDisk.summaryFile(owner.key, itemId))

        let unit = OfflineUnit(
            fileId: fileId, mediaItemId: itemId, season: 1, episode: 1, profile: "original",
            profileLabel: "原画", state: .done, expectedBytes: Int64(Self.syntheticMkvData.count),
            receivedBytes: Int64(Self.syntheticMkvData.count), fileExtension: "mkv",
            createdAt: Date(), completedAt: Date()
        )
        let spec = OfflinePlaybackSpec(
            durationMs: 8_000, chapters: [], segments: [],
            audioTracks: [API.AudioTrackView(ref: "embedded:0", codec: "aac", channels: 1, language: "eng", isDefault: true)],
            defaultAudio: "embedded:0", subtitles: [], fonts: [],
            resolution: "1080p", videoCodec: "h264", container: "mkv"
        )
        let unitDir = OfflineDisk.unitDir(owner.key, itemId, fileId)
        let unitFile = OfflineDisk.unitFile(owner.key, itemId, fileId)
        try OfflineDisk.write(unit, to: unitFile)
        try OfflineDisk.write(spec, to: OfflineDisk.playbackFile(owner.key, itemId, fileId))
        try Self.syntheticMkvData.write(to: unitDir.appending(path: unit.mediaFileName))

        let store = OfflineStore.shared
        store.reset()
        defer {
            store.reset()
            OfflineDisk.remove(OfflineDisk.ownerDir(owner.key))
        }
        await store.adopt(server: server, username: owner.username)
        await store.waitUntilLoaded()
        ServerReachability.shared.enterOffline()
        defer { Task { @MainActor in await Self.restoreOnlineReachability(origin: origin) } }

        let controller = PlaybackController(
            request: PlayRequest(mediaItemId: itemId, season: 1, episode: 1, fileId: fileId),
            api: APIClient(server: server, token: "dev-token")
        )
        defer { controller.close() }
        controller.start()

        // 1. 等待本机 MKV 起播成功探出片长（证明本机文件本身完好可解）
        var engineReady = false
        for _ in 0 ..< 100 {
            if controller.playsLocalCopy, controller.engine?.duration != nil,
               [.buffering, .playing].contains(controller.phase) {
                engineReady = true
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(engineReady, "完好的本机 MKV 应能被自研引擎正常解封装探出片长")
        let firstEngine = try #require(controller.engine)

        // 2. 模拟车载 AirPlay 连续两次卡死报错（耗尽 NativeRetryBudget 触发 nativeFallback）：
        // 修复前第二次报错进入 nativeFallback 会无条件把 unit.damaged = true 落盘，导致文件永久变砖。
        firstEngine.onEvent?(.failed(reason: "车载隔空播放缓冲超时", cause: .decode))

        var retriedEngine: (any PlayerEngine)?
        for _ in 0 ..< 100 {
            if let current = controller.engine, current !== firstEngine, current.duration != nil {
                retriedEngine = current
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        let secondEngine = try #require(retriedEngine, "第一次失败应先原位重开一次自研引擎")
        secondEngine.onEvent?(.failed(reason: "车载隔空播放再次超时", cause: .decode))

        for _ in 0 ..< 40 where controller.phase != .error {
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(controller.phase == .error, "离线且重试额度耗尽后应落到可重试的错误页")

        // 核心断言：内存与磁盘上的本机下载副本都必须保持完好（damaged == false, playable == true）！
        let inMemoryUnit = try #require(store.units[fileId])
        #expect(!inMemoryUnit.damaged, "隔空播放 / 运行期失败绝不能把完好的本机下载副本标成损坏")
        #expect(inMemoryUnit.playable, "本机下载副本必须保持可播放状态")
        let onDiskUnit = try #require(OfflineDisk.read(OfflineUnit.self, from: unitFile))
        #expect(!onDiskUnit.damaged, "磁盘 unit.json 不得被写成 damaged = true")

        // 3. 用户关掉车载 AirPlay 后点击错误页「重试」：应立即恢复播放本机离线副本并顺利出画
        controller.retry()
        var recoveredPlaying = false
        for _ in 0 ..< 100 {
            if controller.playsLocalCopy, controller.phase == .playing {
                recoveredPlaying = true
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(recoveredPlaying, "断开 AirPlay 点击重试后，完好的本机离线副本应立刻恢复正常播放")
        await Self.restoreOnlineReachability(origin: origin)
    }

    /// 场景 3（存量受损用户自动自愈）：旧版已把完好文件误写成 `"damaged": true`（无 `damageVerified`）时，
    /// 升级启动加载快照后自动清除误标的损坏状态并写回磁盘，直接恢复离线播放；真截断且经校验的损坏文件则保持损坏标记。
    @MainActor
    @Test func previouslyMisflaggedDamagedCopyAutoHealsOnStartupAndPlaysNormally() async throws {
        let suffix = UUID().uuidString.prefix(8)
        let origin = URL(string: "http://127.0.0.1:49\(Int.random(in: 100 ... 999))")!
        let server = ServerAddress(origin: origin)
        let owner = OfflineOwner(instanceId: "airplay-heal-\(suffix)", username: "car-user", origin: origin)
        try OfflineDisk.write(owner, to: OfflineDisk.ownerFile(owner.key))
        OfflineOwners.remember(owner.instanceId, for: origin)

        let itemId = 8301
        let intactFileId = 8302
        let truncatedFileId = 8303
        let summary = OfflineItemSummary(
            mediaItemId: itemId, libraryId: 1, libraryName: "剧集", libraryKind: "tv",
            kind: "tv", title: "存量误标自愈测试", year: 2026, posterUrl: nil, backdropUrl: nil,
            primaryAspect: 0.67, addedAt: Date()
        )
        try OfflineDisk.write(summary, to: OfflineDisk.summaryFile(owner.key, itemId))

        // 301 / 8302：模拟旧版 bug 留下的现场（视频文件完整在盘上，但 unit.json 被写成了 damaged = true 且无 damageVerified）
        var legacyMisflagged = OfflineUnit(
            fileId: intactFileId, mediaItemId: itemId, season: 1, episode: 1, profile: "original",
            profileLabel: "原画", state: .done, expectedBytes: Int64(Self.syntheticMp4Data.count),
            receivedBytes: Int64(Self.syntheticMp4Data.count), fileExtension: "mp4",
            createdAt: Date(), completedAt: Date(), damaged: true
        )
        legacyMisflagged.damageVerified = nil
        let intactDir = OfflineDisk.unitDir(owner.key, itemId, intactFileId)
        let intactUnitFile = OfflineDisk.unitFile(owner.key, itemId, intactFileId)
        try OfflineDisk.write(legacyMisflagged, to: intactUnitFile)
        try OfflineDisk.write(
            OfflinePlaybackSpec(
                durationMs: 4_000, chapters: [], segments: [],
                audioTracks: [API.AudioTrackView(ref: "embedded:0", codec: "aac", channels: 1, language: "eng", isDefault: true)],
                defaultAudio: "embedded:0", subtitles: [], fonts: [],
                resolution: "1080p", videoCodec: "h264", container: "mp4"
            ),
            to: OfflineDisk.playbackFile(owner.key, itemId, intactFileId)
        )
        try Self.syntheticMp4Data.write(to: intactDir.appending(path: legacyMisflagged.mediaFileName))

        // 8303：真正截断且经过校验的损坏文件，不应在启动时被误自愈
        let genuinelyTruncated = OfflineUnit(
            fileId: truncatedFileId, mediaItemId: itemId, season: 1, episode: 2, profile: "original",
            profileLabel: "原画", state: .done, expectedBytes: 10_000_000,
            receivedBytes: 512, fileExtension: "mp4",
            createdAt: Date(), completedAt: Date(), damaged: true, damageVerified: true
        )
        let truncatedDir = OfflineDisk.unitDir(owner.key, itemId, truncatedFileId)
        try OfflineDisk.write(genuinelyTruncated, to: OfflineDisk.unitFile(owner.key, itemId, truncatedFileId))
        try Data(repeating: 0, count: 512).write(to: truncatedDir.appending(path: genuinelyTruncated.mediaFileName))

        let store = OfflineStore.shared
        store.reset()
        defer {
            store.reset()
            OfflineDisk.remove(OfflineDisk.ownerDir(owner.key))
        }
        await store.adopt(server: server, username: owner.username)
        await store.waitUntilLoaded()

        let healed = try #require(store.units[intactFileId])
        #expect(!healed.damaged && healed.playable, "磁盘视频文件完好的旧版误标副本应在启动时自动自愈为可播放")
        let healedOnDisk = try #require(OfflineDisk.read(OfflineUnit.self, from: intactUnitFile))
        #expect(!healedOnDisk.damaged, "自愈结果应同步写回磁盘 unit.json")

        let stillDamaged = try #require(store.units[truncatedFileId])
        #expect(stillDamaged.damaged && !stillDamaged.playable, "经校验确认截断损坏的副本应保持损坏标记")

        // 手动清除损坏标记入口验证
        store.clearDamage(fileId: truncatedFileId)
        #expect(store.units[truncatedFileId]?.damaged == false)

        // 验证自愈后的副本无需重下即可离线起播
        ServerReachability.shared.enterOffline()
        defer { Task { @MainActor in await Self.restoreOnlineReachability(origin: origin) } }
        let controller = PlaybackController(
            request: PlayRequest(mediaItemId: itemId, season: 1, episode: 1, fileId: intactFileId),
            api: APIClient(server: server, token: "dev-token")
        )
        defer { controller.close() }
        controller.start()

        var playingHealed = false
        for _ in 0 ..< 100 {
            if controller.playsLocalCopy, controller.phase == .playing || controller.phase == .ended {
                playingHealed = true
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(playingHealed, "自愈后的存量离线副本应能直接离线正常起播，无需重新下载")
        await Self.restoreOnlineReachability(origin: origin)
    }
}
#endif
