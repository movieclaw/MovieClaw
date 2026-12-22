import Foundation
import XCTest
@testable import MovieClaw

nonisolated final class LocalizationTests: XCTestCase {
    func testBundleLanguageNormalization() {
        XCTAssertEqual(AppLanguage.normalize("zh-Hant"), "zh-Hans")
        XCTAssertEqual(AppLanguage.normalize("zh-TW"), "zh-Hans")
        XCTAssertEqual(AppLanguage.normalize("en-GB"), "en")
        XCTAssertEqual(AppLanguage.normalize("de"), "de")
        XCTAssertEqual(AppLanguage.normalize("de-AT"), "de")
        XCTAssertEqual(AppLanguage.normalize("DE_de"), "de")
        XCTAssertEqual(AppLanguage.normalize("es"), "es")
        XCTAssertEqual(AppLanguage.normalize("es-419"), "es")
        XCTAssertEqual(AppLanguage.normalize("ES_es"), "es")
        XCTAssertEqual(AppLanguage.normalize("ja"), "en")
    }

    func testGermanAndSpanishFormatting() {
        let de = Locale(identifier: "de_DE")
        let es = Locale(identifier: "es_ES")
        XCTAssertEqual(AppFormatting.number(12345, locale: de), "12.345")
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        XCTAssertTrue(AppFormatting.relative(now.addingTimeInterval(-180), now: now, locale: de).contains("3"))
        XCTAssertTrue(AppFormatting.relative(now.addingTimeInterval(-180), now: now, locale: es).contains("3"))
    }

    func testEnglishFormatting() {
        let locale = Locale(identifier: "en_US")
        XCTAssertEqual(AppFormatting.number(12345, locale: locale), "12,345")
        XCTAssertTrue(AppFormatting.duration(seconds: 4980, locale: locale).contains("hr"))
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        XCTAssertEqual(AppFormatting.relative(now.addingTimeInterval(-180), now: now, locale: locale), "3 minutes ago")
    }

    func testGermanFormatting() {
        let locale = Locale(identifier: AppLanguage.normalize("de-AT"))
        XCTAssertEqual(AppFormatting.number(12345, locale: locale), "12.345")
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        XCTAssertEqual(AppFormatting.relative(now.addingTimeInterval(-180), now: now, locale: locale), "vor 3 Minuten")
        XCTAssertTrue(AppFormatting.dateTime(now, locale: locale).contains("2026"))
        XCTAssertTrue(AppFormatting.dateTime(now, locale: locale).contains(".09."))
    }

    @MainActor func testEnglishTaskCenterLabelsAndSummaries() throws {
        func job(_ type: String, status: String = "succeeded", message: String = "", params: [String: Any]? = nil,
                 details: [String: Any] = [:], current: Int? = nil, total: Int? = nil) throws -> API.JobView {
            var progress: [String: Any] = ["mode": "determinate", "phase": "completed", "message": message, "details": details]
            progress["message_params"] = params
            progress["current"] = current
            progress["total"] = total
            let json: [String: Any] = [
                "id": "j1", "job_type": type, "job_type_label": NSNull(), "subject": NSNull(), "definition_version": 1,
                "handler_revision": "x", "status": status, "input_data": [:], "result": NSNull(), "error": NSNull(), "usage": [:],
                "progress": progress, "resources": [], "origin": "system", "attempt": 1, "max_attempts": 2, "revision": 1,
                "cancel_requested_by": NSNull(), "dismissed_at": NSNull(),
                "created_at": "2026-09-25T10:00:00+00:00", "updated_at": "2026-09-25T10:00:00+00:00",
            ]
            return try JSONDecoder().decode(API.JobView.self, from: JSONSerialization.data(withJSONObject: json))
        }
        XCTAssertEqual(TaskCenter.jobTypeLabel(try job("library.scan")), "Scan media library")
        XCTAssertEqual(TaskCenter.historicalJobTitle(try job("acme:sync", status: "cancelled")), "acme:sync · cancelled")
        XCTAssertEqual(TaskCenter.cardProgressAmount(try job("library.scan", current: 1, total: 1)), "1 / 1 file")
        XCTAssertEqual(TaskCenter.feedProgressAmount(try job("library.scan", current: 3, total: 12)), "Processed 3 / 12 files")
        XCTAssertEqual(TaskCenter.jobDetailItems(try job("library.scan", details: ["identified": 3, "errors": [1]])).map(\.label),
                       ["3 identified", "1 issue"])
        XCTAssertEqual(TaskCenter.badge(TaskCenter.Activity()).hint, "No tasks running")
        XCTAssertEqual(ActivityFormat.duration(seconds: 5400), "1.5 hours")
        XCTAssertEqual(ActivityFormat.duration(seconds: 1), "1 second")
        XCTAssertEqual(ActivityFormat.watched(7_560_000), "2 hr 6 min")
        XCTAssertEqual(ActivityFormat.relative(nil), "Never")
    }

    func testEnglishPluralVariations() {
        XCTAssertEqual(String(localized: .commonInputMaxLength(1)), "Up to 1 character. Shorten the text to continue.")
        XCTAssertEqual(String(localized: .commonInputMaxLength(2)), "Up to 2 characters. Shorten the text to continue.")
    }

    @MainActor func testEnglishPlaybackLabelsAndParameters() {
        XCTAssertEqual(PlayerDisplayMode.fit.label, "Fit")
        XCTAssertEqual(QualityOption.all.first?.label, "Original")
        XCTAssertEqual(LanguageLabel.of("jpn"), "Japanese")
        XCTAssertEqual(PlaybackSpeed.label(1), "Normal")
        XCTAssertEqual(SkipSegments.label(.init(type: "intro", startMs: 0, endMs: 1000, toEnd: false)), "Skip intro")
        XCTAssertEqual(String(localized: .playerTracksChannels(1)), "1 channel")
        XCTAssertEqual(String(localized: .playerTracksChannels(3)), "3 channels")
        XCTAssertEqual(String(localized: .playerDiagnosticsProduced("seg00001", "seg00000", 1)), "Produced through seg00001 · Head seg00000 · 1 segment total")
        XCTAssertEqual(String(localized: .playerDiagnosticsBuffer(1.26)), "Buffered 1.3s")
        XCTAssertEqual(String(localized: .playerSubtitlesSignedOffset("+", 0.5)), "+0.5s")
    }

    func testEnglishNetworkAndValidationErrors() {
        XCTAssertEqual(ServerAddress.ParseError.empty.errorDescription, "Enter a server address")
        let refused = APIClient.networkMessage(URLError(.cannotConnectToHost))
        XCTAssertTrue(refused.contains("refused the connection"))
        XCTAssertTrue(refused.contains("error -1004"))
        let body = APIErrorBody(message: nil, code: nil, details: nil)
        XCTAssertEqual(body.userMessage(status: 503), "Request failed (HTTP 503)")
        let legacy = APIErrorBody(message: "Legacy server message", code: "LEGACY", details: nil)
        XCTAssertEqual(legacy.userMessage(status: 400), "Legacy server message")
    }

    func testCalibrationReferencesDecodeFromOldAndNewServers() throws {
        let legacy = try JSONDecoder().decode(API.CalibrateResultView.self, from: Data(#"{"ok":true,"message":"Legacy calibration"}"#.utf8))
        XCTAssertEqual(legacy.message, "Legacy calibration")
        XCTAssertNil(legacy.messageKey)
        XCTAssertNil(legacy.params)
        let keyed = try JSONDecoder().decode(API.CalibrateResultView.self, from: Data(#"{"ok":true,"message":"Calibrated","message_key":"library.subtitleCalibration.completed","params":{"reference":"Fixture","scale":1,"offset":1}}"#.utf8))
        XCTAssertEqual(keyed.messageKey, "library.subtitleCalibration.completed")
        XCTAssertEqual(keyed.params?["offset"], .int(1))
    }

    func testLibrarySearchMatchKeepsStructuredReason() throws {
        let match = try JSONDecoder().decode(API.LibrarySearchMatch.self, from: Data(#"{"type":"alias","source_field":"aliases","matched_name":"原始别名","label":"Name matched","label_key":"search.match.aliasReason","label_params":{"reason":"原始别名"}}"#.utf8))
        XCTAssertEqual(match.matchedName, "原始别名")
        XCTAssertEqual(match.labelParams?["reason"], .string("原始别名"))
    }

    private func duplicateFile(id: Int = 1, qualityKey: String? = nil,
                               label: String = "Same display label") throws -> API.DuplicateFileView {
        var data: [String: Any] = [
            "id": id, "file_name": "Fixture.mkv", "file_path": "/fixture/Fixture.mkv",
            "quality_label": label, "size_bytes": 1024,
            "audio_label": "AAC 2.0", "origin": ["kind": "author", "label": label],
            "version_key": "raw-version-\(id)", "suggested": id == 1,
        ]
        if let qualityKey { data["quality_key"] = qualityKey }
        return try JSONDecoder().decode(API.DuplicateFileView.self,
                                        from: JSONSerialization.data(withJSONObject: data))
    }

    @MainActor func testDuplicateLegacyDecodeAndOriginalKeys() throws {
        let old = try duplicateFile()
        XCTAssertNil(old.qualityKey)
        let file = try duplicateFile(qualityKey: "2160p WEB-DL")
        XCTAssertEqual(file.qualityKey, "2160p WEB-DL")
        XCTAssertEqual(file.versionKey, "raw-version-1")
    }

    @MainActor func testDuplicateEqualLabelsKeepDifferentQuality() throws {
        let a = try duplicateFile(qualityKey: "2160p WEB-DL")
        let b = try duplicateFile(id: 2, qualityKey: "1080p WEB-DL")
        XCTAssertNil(ManageDupText.sharedFacts([a, b]).quality)
    }

    @MainActor func testDuplicateUnknownSpecificationUsesOriginalDifferences() throws {
        let unknown = try duplicateFile(qualityKey: "未知规格", label: "Unknown specifications")
        let reference = try duplicateFile(id: 2, qualityKey: "1080p WEB-DL")
        let segments = ManageDupText.specSegments(unknown, reference: reference)
        XCTAssertEqual(segments[0].text, "Unknown specifications")
        XCTAssertTrue(segments[0].diff)
        XCTAssertFalse(segments[1].diff)
    }

    @MainActor func testEnglishSettingsSummaries() {
        let setting = API.MetadataScrapeSetting(
            languagePriority: [], certCountryPriority: [], posterMode: "default",
            posterLanguagePriority: [], backdropLanguagePriority: [],
            posterMinWidth: 0, backdropMinWidth: 1920, posterSize: "", backdropSize: "",
            stillSize: "", profileSize: "", imageQuality: "",
            logoLanguagePriority: [], fanartEnabled: false,
            posterSourceOrder: [], backdropSourceOrder: [], logoSourceOrder: [], seasonPosterSourceOrder: [],
            namingEntryDir: "", namingMovieFile: "", namingSeasonDir: "", namingEpisodeFile: "",
            mirrorImages: false, mirrorNfo: false, mirrorEpisodeThumbs: false
        )
        XCTAssertEqual(SettingsBScrapeSummary.quality(setting), "Quality: original · No poster width limit · Backdrop ≥1920")
    }

    @MainActor func testEnglishAgentAndLibraryCopy() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        let now = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 10, day: 12, hour: 9)))
        let earlier = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 10, day: 11, hour: 23, minute: 59)))
        let label = AgentTimeline.groupTime(earlier, now: now, calendar: calendar)
        XCTAssertTrue(label.contains("Oct") && !label.contains("月"), label)
        XCTAssertEqual(String(localized: .libraryRatingAtLeast(9)), "Rated 9+")
        XCTAssertEqual(String(localized: .libraryPositionOfTotal(3, 120)), "3 of 120")
    }

    @MainActor func testEnglishWelcomeQuotes() throws {
        XCTAssertEqual(WelcomeScene.all.count, 68)
        let casablanca = try XCTUnwrap(WelcomeScene.all.first { $0.film == "卡萨布兰卡" })
        XCTAssertEqual(casablanca.headline, "We'll always have Paris.")
        XCTAssertNil(casablanca.subline)
        XCTAssertEqual(casablanca.source, "Casablanca, 1942")
        let bullets = try XCTUnwrap(WelcomeScene.all.first { $0.film == "让子弹飞" })
        XCTAssertEqual(bullets.headline, "Let the bullets fly a while.")
        XCTAssertEqual(bullets.subline, "让子弹飞一会儿。")
    }

    @MainActor func testEnglishShellAndShareCopy() {
        XCTAssertEqual(ShareLinkKit.copyText(title: "Dune", url: "https://x/s/1", password: "abcd"),
                       "“Dune” Link: https://x/s/1 Password: abcd")
        XCTAssertEqual(MoreConversationPeriod.earlier.label, "Earlier")
        XCTAssertEqual(APIError.http(status: 503, message: "x", code: nil, messageKey: "errors.playback.transcodeLimit").messageKey,
                       "errors.playback.transcodeLimit")
        XCTAssertTrue(ReelPlayer.isTranscodeLimit(.http(status: 503, message: "All transcoding slots are in use", code: nil,
                                                        messageKey: "errors.playback.transcodeLimit")))
        XCTAssertTrue(ReelPlayer.isTranscodeLimit(.http(status: 503, message: "当前转码会话已满（2/2）", code: nil)))
    }

    @MainActor func testEnglishSearchAndOfflineCopy() {
        XCTAssertEqual(OfflineDownloader.transcodeWaitNote(wait: "queue", ahead: 2), "Waiting to transcode; 2 ahead")
        XCTAssertEqual(OfflineDownloader.transcodeWaitNote(wait: "transcoder", ahead: 0), "Waiting for a free transcoder")
        XCTAssertEqual(String(localized: .playerSubtitlesRefresh), "Refresh subtitles")
        XCTAssertEqual(String(localized: .playerSubtitlesRefreshedCount(1)), "Updated 1 subtitle")
        XCTAssertEqual(String(localized: .playerSubtitlesRefreshedCount(2)), "Updated 2 subtitles")
        XCTAssertEqual(String(localized: .playerSubtitlesUpToDate), "Subtitles are up to date")
        XCTAssertEqual(String(localized: .offlineSyncSubtitles), "Sync subtitles")
    }

}
