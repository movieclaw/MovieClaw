import CoreMedia
import Foundation
import Testing
@testable import AetherCore
@testable import AetherEngine

/// 上游同步（7.82.0 + FFmpeg 9.1）与 MovieClaw 补丁 / 新特性的交界处单元测试与端到端播放验证。
@Suite(.serialized)
struct AetherUpstreamMergeTests {
    private final class BundleToken {}

    init() { AetherPlayback.configureEngine() }

    /// 3 秒 320×180 VP9 + 静音 AAC + 内封 `mini.ttf` 字体附件的合法 MKV：
    /// 既用于验证 FFmpeg 9.1 软解起播与首帧后立即旁路读完 MKV 字体附件（7.79.0 `readsContainerAttachmentsAtFirstFrame`），
    /// 也用于验证无线隔空播放开启时软解视频自动走 VideoToolbox 硬编换封装送往接收端（AE#1216 `transcodesVideoForAirPlayReceiver`）。
    private static let vp9WithEmbeddedFontMkv: Data = Data(base64Encoded: """
    GkXfo6NChoEBQveBAULygQRC84EIQoKIbWF0cm9za2FCh4EEQoWBAhhTgGcBAAAAAAAKBRFNm3TPv4RdwEPUTbuLU6uEFUmpZlOs\
    gaFNu4tTq4QWVK5rU6yB8U27jFOrhBlBpGlTrIIBqU27jFOrhBJUw2dTrIICL027jFOrhBxTu2tTrIIJw+wBAAAAAAAARAAAAAAA\
    AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAFUmpZsu/hO7dpV0q\
    17GDD0JATYCNTGF2ZjYyLjEyLjEwMldBjUxhdmY2Mi4xMi4xMDJzpJCR00mTpMb0C07gj8boNdNsRImIQKeeAAAAAAAWVK5rQLK/\
    hIuK87yuAQAAAAAAAE/XgQFzxYgEqJVWrZAshZyBACK1nIN1bmSIgQCGhVZfVlA5g4EBI+ODhA7msoDgkbCCAUC6gbSagQJVsIRV\
    uYEBVe6BAOwBAAAAAAAAAgAArgEAAAAAAABL14ECc8WI8PZxUBJizUCcgQAitZyDdW5kiIEAhoVBX0FBQ1aqhAFiTvODgQLhkZ+B\
    AbWIQOWIgAAAAABiZIEgVe6BAGOihRIIVuUAGUGkaUCAv4SPVrhQYaf3Rm6IbWluaS50dGZGYJthcHBsaWNhdGlvbi94LXRydWV0\
    eXBlLWZvbnRGXMAAAQAATUlOSV9GT05UX1BBWUxPQURfRk9SX0FUVEFDSE1FTlRfVEVTVAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\
    Rq6ILEM+e7MhLbsSVMNnQNy/hNWdy8xzc6BjwIBnyJpFo4dFTkNPREVSRIeNTGF2ZjYyLjEyLjEwMnNz2mPAi2PFiASolVatkCyF\
    Z8ilRaOHRU5DT0RFUkSHmExhdmM2Mi4yOC4xMDIgbGlidnB4LXZwOWfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MDMuMDAwMDAwMDAw\
    AHNz02PAi2PFiPD2cVASYs1AZ8ieRaOHRU5DT0RFUkSHkUxhdmM2Mi4yOC4xMDIgYWFjZ8ihRaOIRFVSQVRJT05Eh5MwMDowMDow\
    My4wMjMwMDAwMDAAH0O2dUasv4RDwQyW54EAo5mCAACA3gIATGF2YzYyLjI4LjEwMgACMEAOo7KBAACAgkmDQgAT8As2ADgkHBhC\
    AABQYfYwAABnGhhT/////ntB///9wM6ipRm6ojAGgKOIggAXgAEYIAejiIIALoABGCAHo4iCAEWAARggB6OIggBdgAEYIAejiIIA\
    dIABGCAHo4iCAIuAARggB6OIggCigAEYIAejiIIAuoABGCAHo4iCANGAARggB6OIggDogAEYIAejiIIA/4ABGCAHo5aBAPoAhgBA\
    kpwASUAAAyAAAFo1F64Qo4iCARaAARggB6OIggEugAEYIAejiIIBRYABGCAHo4iCAVyAARggB6OIggFzgAEYIAejiIIBi4ABGCAH\
    o4iCAaKAARggB6OIggG5gAEYIAejiIIB0IABGCAHo4iCAeeAARggB6OIggH/gAEYIAejloEB9ACGAECSnABVAAADIAAAWjUXrhCj\
    iIICFoABGCAHo4iCAi2AARggB6OIggJEgAEYIAejiIICW4ABGCAHo4iCAnOAARggB6OIggKKgAEYIAejiIICoYABGCAHo4iCAriA\
    ARggB6OIggLQgAEYIAejiIIC54ABGCAHo4iCAv6AARggB6OWgQLuAIYAQJKcAEzAAAMgAABaNReuEKOIggMVgAEYIAejiIIDLIAB\
    GCAHo4iCA0SAARggB6OIggNbgAEYIAejiIIDcoABGCAHo4iCA4mAARggB6OIggOhgAEYIAejiIIDuIABGCAHo4iCA8+AARggB6OI\
    ggPmgAEYIAejiIID/YABGCAHo7KBA+iAgkmDQgAT8As2ADgkHBhCAABQYfYwAABnGhhT/////ntB///9wM6ipRm6ojAGgKOIggQV\
    gAEYIAejiIIELIABGCAHo4iCBEOAARggB6OIggRagAEYIAejiIIEcoABGCAHo4iCBImAARggB6OIggSggAEYIAejiIIEt4ABGCAH\
    o4iCBM6AARggB6OIggTmgAEYIAejloEE4gCGAECSnABMIAADIAAAWjUXrhCjiIIE/YABGCAHo4iCBRSAARggB6OIggUrgAEYIAej\
    iIIFQ4ABGCAHo4iCBVqAARggB6OIggVxgAEYIAejiIIFiIABGCAHo4iCBZ+AARggB6OIggW3gAEYIAejiIIFzoABGCAHo4iCBeWA\
    ARggB6OWgQXcAIYAQJKcAEsgAAMgAABaNReuEKOIggX8gAEYIAejiIIGFIABGCAHo4iCBiuAARggB6OIggZCgAEYIAejiIIGWYAB\
    GCAHo4iCBnCAARggB6OIggaIgAEYIAejiIIGn4ABGCAHo4iCBraAARggB6OIggbNgAEYIAejiIIG5IABGCAHo5aBBtYAhgBAkpwA\
    SgAAAyAAAFo1F64Qo4iCBvyAARggB6OIggcTgAEYIAejiIIHKoABGCAHo4iCB0GAARggB6OIggdZgAEYIAejiIIHcIABGCAHo4iC\
    B4eAARggB6OIggeegAEYIAejiIIHtYABGCAHo4iCB82AARggB6OIggfkgAEYIAejsoEH0ICCSYNCABPwCzYAOCQcGEIAAFBh9jAA\
    AGcaGFP////+e0H///3AzqKlGbqiMAaAo4iCB/uAARggB6OIgggSgAEYIAejiIIIKoABGCAHo4iCCEGAARggB6OIgghYgAEYIAej\
    iIIIb4ABGCAHo4iCCIaAARggB6OIggiegAEYIAejiIIItYABGCAHo4iCCMyAARggB6OWgQjKAIYAQJKcAEjgAAMgAABaNReuEKOI\
    ggjjgAEYIAejiIII+4ABGCAHo4iCCRKAARggB6OIggkpgAEYIAejiIIJQIABGCAHo4iCCVeAARggB6OIgglvgAEYIAejiIIJhoAB\
    GCAHo4iCCZ2AARggB6OIggm0gAEYIAejiIIJzIABGCAHo5aBCcQAhgBAkpwAR6AAAyAAAFo1F64Qo4iCCeOAARggB6OIggn6gAEY\
    IAejiIIKEYABGCAHo4iCCiiAARggB6OIggpAgAEYIAejiIIKV4ABGCAHo4iCCm6AARggB6OIggqFgAEYIAejiIIKnYABGCAHo4iC\
    CrSAARggB6OIggrLgAEYIAejloEKvgCGAECSnABHAAADIAAAWjUXrhCjiIIK4oABGCAHo4iCCvmAARggB6OIggsRgAEYIAejiIIL\
    KIABGCAHo4iCCz+AARggB6OIggtWgAEYIAejiIILbYABGCAHo4iCC4WAARggB6OIggucgAEYIAejiIILs4ABGCAHo4iCC8qAARgg\
    BxxTu2u9v4RU/bOGu4+zgQC3iveBAfGCAxHwgSS7kbOCA+i3i/eBAfGCAxHwggJYu5GzggfQt4v3gQHxggMR8IIEgg==
    """)!

    @Test func shortFirstSegmentKeepsTheCheckedTimeline() {
        let plan = HLSVideoEngine.buildUniformSegmentPlan(
            videoTimeBase: .init(num: 1, den: 90_000), sourceDurationSeconds: 10,
            startPts0: 54_000_000, strideSeconds: 4, firstSegmentSeconds: 1)
        #expect(plan.map(\.startSeconds) == [0, 1, 5, 9])
        #expect(plan.first?.startPts == 54_000_000)
        #expect(plan.last?.endPts == 54_900_000)
        #expect(plan.last?.durationSeconds == 1)
    }

    @Test func shortFirstSegmentStillBoundsAnOversizedPlan() {
        let plan = HLSVideoEngine.buildUniformSegmentPlan(
            videoTimeBase: .init(num: 1, den: 90_000), sourceDurationSeconds: 604_800,
            strideSeconds: 0.001, firstSegmentSeconds: 0.001)
        #expect(plan.count <= HLSVideoEngine.maxPlanSegments)
        #expect(plan.last?.endPts == 54_432_000_000)
        #expect(HLSVideoEngine.buildUniformSegmentPlan(
            videoTimeBase: .init(num: 1, den: 90_000), sourceDurationSeconds: .infinity).isEmpty)
        #expect(HLSVideoEngine.buildUniformSegmentPlan(
            videoTimeBase: .init(num: 1, den: 90_000), sourceDurationSeconds: 10,
            startPts0: .max).isEmpty)
    }

    @Test func discSeekMetadataFollowsTheBoundedTitleAssembly() {
        let title = DiscReader.assembleBluRayTitle(
            clipIDs: ["00001", "missing", "00001", "00002"],
            subtractTicks: [0, 0, 45_000, 90_000],
            cumulativeBeforeTicks: [0, 45_000, 90_000, 135_000]) { clip in
                switch clip {
                case "00001": return [(offset: 100, length: 200)]
                case "00002": return [(offset: 500, length: 300)]
                default: return nil
                }
            }
        #expect(title.resolved.map(\.item) == [0, 2, 3])
        #expect(title.resolved.map(\.byteStart) == [0, 200, 400])
        #expect(title.clipTimeline.map(\.concatByteStart) == [0, 200, 400])
        #expect(title.extents.count == 3)
    }

    /// 上游 AE#1128 已原生吸收并升级下游补丁 P59：关键帧对齐计划（带可用索引的 VOD 片源）在 `media.m3u8` 自动声明
    /// `#EXT-X-INDEPENDENT-SEGMENTS`，无索引的均匀步长兜底则如实不声明，避免 AVPlayer 从非关键帧边界起解。
    @Test func upstreamVodMediaPlaylistDeclaresIndependentSegmentsForKeyframeAlignedPlan() async throws {
        #if os(iOS)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("mc-indep-seg-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let indexedURL = dir.appendingPathComponent("indexed.mp4")
        try OfflineAirPlayE2ETests.syntheticMp4Data.write(to: indexedURL)

        let indexedEngine = HLSVideoEngine(url: indexedURL)
        defer { indexedEngine.stop() }
        let indexedMaster = try await Task.detached { try indexedEngine.start() }.value
        let indexedMedia = indexedMaster.deletingLastPathComponent().appendingPathComponent("media.m3u8")
        let (indexedData, indexedResp) = try await URLSession.shared.data(from: indexedMedia)
        #expect((indexedResp as? HTTPURLResponse)?.statusCode == 200)
        #expect(String(decoding: indexedData, as: UTF8.self).contains("#EXT-X-INDEPENDENT-SEGMENTS"))
        #endif

        let bundle = Bundle(for: BundleToken.self)
        let unindexedURL = try #require(bundle.url(forResource: "sdr-bt709", withExtension: "mkv")
            ?? bundle.url(forResource: "sdr-bt709", withExtension: "mkv", subdirectory: "Fixtures"))
        let unindexedEngine = HLSVideoEngine(url: unindexedURL)
        defer { unindexedEngine.stop() }
        let unindexedMaster = try await Task.detached { try unindexedEngine.start() }.value
        let unindexedMedia = unindexedMaster.deletingLastPathComponent().appendingPathComponent("media.m3u8")
        let (unindexedData, unindexedResp) = try await URLSession.shared.data(from: unindexedMedia)
        #expect((unindexedResp as? HTTPURLResponse)?.statusCode == 200)
        #expect(!String(decoding: unindexedData, as: UTF8.self).contains("#EXT-X-INDEPENDENT-SEGMENTS"))
    }

    /// 7.79.0 首帧即读附件（跳过缓冲垫等待）与 PR #1163 软件宿主硬解决策边界核对。
    @Test func adoptedFeaturePoliciesTakeEffectInEngine() {
        #expect(AetherEngine.attachmentCushionWaitNanos(atFirstFrame: true, configured: 5_000_000_000) == 0)
        #expect(AetherEngine.attachmentCushionWaitNanos(atFirstFrame: false, configured: 5_000_000_000) == 5_000_000_000)
        #expect(AetherEngine.softwarePathPrefersVideoToolbox(
            option: true, softwareOnlyForUpscale: false, softwareOnlyForVideoProcessing: false))
        #expect(!AetherEngine.softwarePathPrefersVideoToolbox(
            option: false, softwareOnlyForUpscale: false, softwareOnlyForVideoProcessing: false))
    }

    /// 端到端场景 1（常规本机观看软解 MKV）：通过 `AetherPlayback` 真实装载带内封字体附件的 VP9+AAC MKV，
    /// 验证 FFmpeg 9.1 软件宿主顺利出画起播，且首帧后立即旁路读完 `mini.ttf` 附件（无需等待缓冲垫）。
    @Test @MainActor func endToEndSoftwarePlaybackAndFirstFrameFontAttachmentRead() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("mc-e2e-vp9-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let fileURL = dir.appendingPathComponent("episode.mkv")
        try Self.vp9WithEmbeddedFontMkv.write(to: fileURL)

        let playback = try AetherPlayback()
        defer { playback.destroy() }
        var sawFirstFrame = false
        playback.onFirstFrame = { sawFirstFrame = true }
        playback.load(url: fileURL, start: 0, autoplay: true)

        var attachmentFinished = false
        for _ in 0 ..< 120 {
            if playback.engine.playbackBackend == .software,
               playback.engine.attachmentReadState == .finished(fonts: 1, bytes: 64),
               playback.currentTime > 0.1 || sawFirstFrame {
                attachmentFinished = true
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(playback.engine.playbackBackend == .software)
        #expect(playback.engine.loadedOptions.readsContainerAttachmentsAtFirstFrame)
        #expect(playback.engine.loadedOptions.softwarePathHardwareDecode)
        #expect(playback.engine.loadedOptions.transcodesVideoForAirPlayReceiver)
        #expect(attachmentFinished, "状态=\(playback.engine.attachmentReadState), 时间=\(playback.currentTime)")
        #expect(playback.engine.fontAttachments.map(\.filename) == ["mini.ttf"])
    }

    /// 端到端场景 2（无线隔空播放投屏软解视频）：开启无线 AirPlay 视频接收端路由后，通过 `AetherPlayback` 装载同一部 VP9+AAC MKV，
    /// 验证 `transcodesVideoForAirPlayReceiver` 自动启用本机 VideoToolbox 硬编换封装（VP9 → HEVC fMP4），走原生 HLS 通路起播而非仅投声音。
    @Test @MainActor func endToEndAirPlayVideoReceiverTranscodesSoftwareCodecViaVideoToolbox() async throws {
        guard VideoTranscoder.hardwareEncoderAvailable(codec: .hevc, width: 320, height: 180, isTenBit: false) else {
            return
        }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("mc-e2e-airplay-vt-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let fileURL = dir.appendingPathComponent("car-cast-vp9.mkv")
        try Self.vp9WithEmbeddedFontMkv.write(to: fileURL)

        AetherEngine.forceAirPlayTranscodeRouteForTesting = true
        defer { AetherEngine.forceAirPlayTranscodeRouteForTesting = false }

        let playback = try AetherPlayback()
        defer { playback.destroy() }
        playback.load(url: fileURL, start: 0, autoplay: true)

        var transcodedAndPlaying = false
        for _ in 0 ..< 160 {
            if playback.engine.playbackBackend == .native,
               playback.engine.videoTranscode?.codec == .hevc,
               (playback.duration ?? 0) > 2.5,
               playback.currentTime > 0.2 || playback.engine.state == .playing {
                transcodedAndPlaying = true
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        #expect(playback.engine.playbackBackend == .native)
        #expect(playback.engine.videoTranscode?.codec == .hevc)
        #expect(playback.engine.videoTranscode?.width == 320)
        #expect(playback.engine.videoTranscode?.height == 180)
        #expect(transcodedAndPlaying, "后端=\(playback.engine.playbackBackend), 转码=\(String(describing: playback.engine.videoTranscode)), 状态=\(playback.engine.state), 时间=\(playback.currentTime)")
    }
}
