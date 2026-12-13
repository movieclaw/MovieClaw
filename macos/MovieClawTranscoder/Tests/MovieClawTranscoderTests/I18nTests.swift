import AppKit
import Foundation
import Network
import XCTest

@testable import MovieClawTranscoder

final class I18nTests: XCTestCase {
    private static let cjkPattern = try! NSRegularExpression(
        pattern: #"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]"#
    )

    private var savedPreference: AppLanguagePreference = .auto

    override func setUp() {
        super.setUp()
        savedPreference = I18n.preference
        I18n.overrideLocale = nil
    }

    override func tearDown() {
        I18n.overrideLocale = nil
        I18n.preference = savedPreference
        super.tearDown()
    }

    private func containsCJK(_ text: String) -> Bool {
        let range = NSRange(text.startIndex..<text.endIndex, in: text)
        return Self.cjkPattern.firstMatch(in: text, options: [], range: range) != nil
    }

    private func assertNoCJK(_ text: String, context: String, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertFalse(
            containsCJK(text),
            "Unexpected CJK character in [\(context)]: \(text)",
            file: file,
            line: line
        )
    }

    // MARK: - Locale Resolution & Fallback

    func testLocaleResolutionAndFallbacks() {
        // Explicit preferences always win
        for locale in AppLocale.allCases {
            let pref = AppLanguagePreference(rawValue: locale.rawValue)!
            XCTAssertEqual(I18n.resolve(preference: pref, preferredLanguages: ["ja-JP"]), locale)
        }

        // Auto resolves Chinese variants (including zh-Hant -> zh-Hans)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["zh-Hans-CN", "en-US"]), .zhHans)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["zh-Hant-TW", "en-US"]), .zhHans)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["zh-Hant-HK"]), .zhHans)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["zh_CN"]), .zhHans)

        // Auto resolves German, Spanish, English variants
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["de-DE", "en-US"]), .de)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["de-AT"]), .de)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["es-ES"]), .es)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["es-419", "en-US"]), .es)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["en-GB"]), .en)

        // Unsupported OS languages fall back to en (fr -> en, ja -> en, empty -> en)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["fr-FR"]), .en)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["ja-JP"]), .en)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: ["ja-JP", "ko-KR"]), .en)
        XCTAssertEqual(I18n.resolve(preference: .auto, preferredLanguages: []), .en)
    }

    func testAutonymsAreCanonical() {
        XCTAssertEqual(AppLocale.zhHans.autonym, "简体中文")
        XCTAssertEqual(AppLocale.en.autonym, "English")
        XCTAssertEqual(AppLocale.de.autonym, "Deutsch")
        XCTAssertEqual(AppLocale.es.autonym, "Español")
    }

    func testConfigurationStorePersistsLanguagePreference() throws {
        let suite = "I18nTests-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = ConfigurationStore(defaults: defaults)
        XCTAssertEqual(try store.snapshot().language, .auto)

        for pref in [AppLanguagePreference.de, .es, .en, .zhHans, .auto] {
            store.setLanguage(pref)
            XCTAssertEqual(I18n.preference, pref)
            XCTAssertEqual(try store.snapshot().language, pref)
            XCTAssertEqual(ConfigurationStore(defaults: defaults).language(), pref)
        }
    }

    // MARK: - Complete 4-Locale Catalog Audit (Static + Parameterized)

    func testEveryCatalogKeyIsNonEmptyAndZeroCJKLeakInEnDeEs() {
        for key in L10nKey.allCases {
            for locale in AppLocale.allCases {
                let value = I18n.tr(key, locale: locale)
                XCTAssertFalse(value.isEmpty, "Empty translation for \(key.rawValue) in \(locale.rawValue)")
                if locale != .zhHans {
                    assertNoCJK(value, context: "\(locale.rawValue):\(key.rawValue)")
                }
            }
        }
    }

    func testEveryParameterizedFormatterProducesZeroCJKLeakInEnDeEs() {
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        for locale in [AppLocale.en, .de, .es] {
            let samples: [(String, String)] = [
                ("menuBarTooltip", I18n.menuBarTooltip(stateTitle: "Idle", locale: locale)),
                ("statusAccessibility", I18n.statusAccessibility("Idle", locale: locale)),
                ("speedMultiplierInt", I18n.speedMultiplier(3.0, locale: locale)),
                ("speedMultiplierDec", I18n.speedMultiplier(2.4, locale: locale)),
                ("subtitlePairedWithHost", I18n.subtitlePairedWithHost("10.0.0.2:3000", locale: locale)),
                ("noticeConnectingHost", I18n.noticeConnectingHost("10.0.0.2:3000", locale: locale)),
                ("problemCooldownDetail", I18n.problemCooldownDetail(failures: 3, untilTime: "14:20", lastError: "exit 1", locale: locale)),
                ("recoveryNote1", I18n.recoveryNote(count: 1, time: "14:20", reason: "signal 11", locale: locale)),
                ("recoveryNote2", I18n.recoveryNote(count: 2, time: "14:20", reason: "signal 11", locale: locale)),
                ("jobWatched", I18n.jobWatched("12:34", locale: locale)),
                ("jobPreparedTo", I18n.jobPreparedTo("15:00", locale: locale)),
                ("jobLiveSpeedTooltip", I18n.jobLiveSpeedTooltip(3.4, locale: locale)),
                ("jobPreparedInMediaTooltip", I18n.jobPreparedInMediaTooltip("15:00", locale: locale)),
                ("jobFallbackTitle", I18n.jobFallbackTitle("01M38T32"[...], locale: locale)),
                ("explanationViewerPausedPrepared", I18n.explanationViewerPausedPrepared("27:00", locale: locale)),
                ("explanationAheadWithLead", I18n.explanationAheadWithLead("2 min", locale: locale)),
                ("explanationSmoothWithLead", I18n.explanationSmoothWithLead(times: "3×", lead: "2 min", locale: locale)),
                ("explanationSmooth", I18n.explanationSmooth(times: "3×", locale: locale)),
                ("cpuGaugeDetail", I18n.cpuGaugeDetail("34%", locale: locale)),
                ("cpuGaugeTooltip", I18n.cpuGaugeTooltip(cores: 8, appPercent: "<1%", locale: locale)),
                ("memoryGaugeDetail", I18n.memoryGaugeDetail(usedGB: "12.2", totalGB: "16", locale: locale)),
                ("memoryGaugeTooltip", I18n.memoryGaugeTooltip(appMemory: "28 MB", locale: locale)),
                ("historyTranscodedDuration", I18n.historyTranscodedDuration("30 min", locale: locale)),
                ("footnoteHardwareCodecs", I18n.footnoteHardwareCodecs("H.264 / HEVC", locale: locale)),
                ("encoderHardware", I18n.encoderHardware("H.264", locale: locale)),
                ("encoderSoftware", I18n.encoderSoftware("libx264", locale: locale)),
                ("durationMinutes", I18n.durationText(milliseconds: 38 * 60_000, locale: locale)),
                ("durationHours", I18n.durationText(milliseconds: 150 * 60_000, locale: locale)),
                ("spanSeconds", I18n.spanText(milliseconds: 45_000, locale: locale)),
                ("spanMinutes", I18n.spanText(milliseconds: 180_000, locale: locale)),
                ("spanMinSec", I18n.spanText(milliseconds: 110_000, locale: locale)),
                ("relativeJustNow", I18n.relativeDateText(now.addingTimeInterval(-10), now: now, locale: locale)),
                ("relativeMinutes", I18n.relativeDateText(now.addingTimeInterval(-300), now: now, locale: locale)),
                ("relativeHours", I18n.relativeDateText(now.addingTimeInterval(-7200), now: now, locale: locale)),
                ("relativeOlder", I18n.relativeDateText(now.addingTimeInterval(-5 * 86_400), now: now, locale: locale)),
                ("summaryCount", I18n.summaryCountValue(3, locale: locale)),
                ("alertBusyRestart1", I18n.alertBusyRestartDetail(busy: 1, locale: locale)),
                ("alertBusyRestart2", I18n.alertBusyRestartDetail(busy: 2, locale: locale)),
                ("connectedSince0", I18n.connectedSinceText(minutes: 0, locale: locale)),
                ("connectedSince15", I18n.connectedSinceText(minutes: 15, locale: locale)),
                ("connectedSince120", I18n.connectedSinceText(minutes: 120, locale: locale)),
                ("connectedSince125", I18n.connectedSinceText(minutes: 125, locale: locale)),
                ("transcodeJobs1", I18n.transcodeJobsCount(1, locale: locale)),
                ("transcodeJobs2", I18n.transcodeJobsCount(2, locale: locale)),
                ("onboardingOpenApproval", I18n.onboardingOpenApprovalPage(host: "10.0.0.2:3000", locale: locale)),
                ("onboardingConnected", I18n.onboardingConnectedTo(workerID: "mac", host: "10.0.0.2:3000", locale: locale)),
                ("onboardingCannotConnect", I18n.onboardingCannotConnectError(host: "10.0.0.2", reason: "offline", locale: locale)),
                ("onboardingWaiting", I18n.onboardingWaitingApproval(minutes: 4, seconds: 5, locale: locale)),
                ("ffmpegDownloading", I18n.ffmpegDownloadingTitle("8.1.2", locale: locale)),
                ("ffmpegInstalling", I18n.ffmpegInstallingTitle("8.1.2", locale: locale)),
                ("ffmpegReady", I18n.ffmpegReadyTitle("8.1.2", locale: locale)),
                ("ffmpegLatest", I18n.ffmpegLatestTitle("8.1.2", locale: locale)),
                ("systemVersionString", I18n.systemVersionString(locale: locale)),
                ("headlessFailed", I18n.headlessStartFailed(ConfigurationError.message("bad url"), locale: locale)),
                ("ffmpegUnavailable", I18n.ffmpegUnavailableAtPath("/tmp/ffmpeg", locale: locale)),
                ("cliUnknown", I18n.cliUnknownArgument("--foo", locale: locale)),
                ("cliMissing", I18n.cliMissingArgumentValue("nas-url", locale: locale)),
                ("keychainFailed", I18n.keychainOperationFailed(detail: "denied", status: -25293, hint: I18n.tr(.keychainHint, locale: locale), locale: locale)),
                ("pairingBadResponse", I18n.pairingBadResponse("invalid json", locale: locale)),
                ("pairingServerHTTP", I18n.pairingServerHTTP(502, locale: locale)),
                ("probeNotFound", I18n.probeExecutableNotFound("/tmp/ffmpeg", locale: locale)),
                ("probeFailed", I18n.probeExecutionFailed("err"[...], locale: locale)),
                ("jobCannotLaunch", I18n.jobCannotLaunchFFmpeg("ENOENT", locale: locale)),
                ("jobExitCode", I18n.jobFFmpegExitCode(1, locale: locale)),
                ("watchdogNoProgress", I18n.watchdogNoProgress(seconds: 65, locale: locale)),
                ("watchdogNoInitial", I18n.watchdogNoInitialProgress(seconds: 95, locale: locale)),
                ("coreCannotLaunch", I18n.coreCannotLaunchReason("ENOENT", locale: locale)),
                ("coreHang", I18n.coreHangReason(seconds: 35, locale: locale)),
                ("coreSignal", I18n.coreSignalReason(signal: 11, locale: locale)),
                ("coreExitCode", I18n.coreExitCodeReason(code: 2, locale: locale)),
                ("coreRecovering", I18n.coreRecoveringStatus(reason: "signal 11", delay: 2, attempt: 2, locale: locale)),
                ("coreCrashLoop", I18n.coreCrashLoopStatus(minutes: 10, limit: 5, reason: "signal 11", locale: locale)),
                ("coreHighMemory", I18n.coreHighMemoryReason(megabytes: 1200, locale: locale)),
                ("workerReconnecting", I18n.workerReconnectingIn(seconds: 4, locale: locale)),
                ("workerHandshakeTimeout", I18n.workerHandshakeTimeout(seconds: 20, locale: locale)),
                ("workerPOSIX", I18n.workerControlDisconnectedPOSIX(code: 54, locale: locale)),
                ("workerHandshake5xx", I18n.workerHandshake5xx(503, locale: locale)),
                ("workerHandshakeRejected", I18n.workerHandshakeRejected(401, locale: locale)),
                ("workerProxyStartFailed", I18n.workerUploadProxyStartFailed("port busy", locale: locale)),
                ("workerBreakerStatus", I18n.workerBreakerStatus(failures: 3, locale: locale)),
                ("workerBreakerFFmpeg", I18n.workerBreakerFFmpegUnusable(path: "/tmp/ffmpeg", locale: locale)),
                ("ffmpegExtract", I18n.ffmpegExtractFailed("tar err"[...], locale: locale)),
                ("ffmpegReleaseHTTP", I18n.ffmpegReleaseHTTPFailed(500, locale: locale)),
                ("ffmpegSaveFailed", I18n.ffmpegSaveDownloadFailed("disk full", locale: locale)),
                ("uploadProxyStart", I18n.uploadProxyStartFailed("bind", locale: locale)),
                ("uploadDrainTimeout", I18n.uploadDrainTimeout(jobID: "j1", locale: locale)),
                ("uploadRejected", I18n.uploadRejectedNotWhitelisted(filename: "seg00001.vtt", locale: locale)),
                ("uploadInvalidURL", I18n.uploadInvalidURLFailure(filename: "init.mp4", reason: "bad", locale: locale)),
                ("uploadHTTP", I18n.uploadNASReturnedHTTP(500, locale: locale)),
                ("uploadExhausted", I18n.uploadExhaustedFailure(filename: "init.mp4", bytes: 100, attempts: 5, status: 502, reason: "err", locale: locale)),
                ("uploadLoopback", I18n.uploadLoopbackFailed("reset", locale: locale)),
                ("uploadReceive", I18n.uploadReceiveFailed("eof", locale: locale)),
                ("uploadProxyRejected", I18n.uploadProxyRejected(filename: "a", status: 400, reason: "Bad", locale: locale)),
                ("sourceProxyListen", I18n.sourceProxyListenFailed("bind", locale: locale)),
                ("fmp4InvalidBox", I18n.fmp4InvalidBoxSize(kind: "moof", size: 3, locale: locale)),
            ]
            for (label, text) in samples {
                XCTAssertFalse(text.isEmpty, "\(locale.rawValue):\(label)")
                assertNoCJK(text, context: "\(locale.rawValue):\(label)")
            }
        }
    }

    // MARK: - Explicit Accept-Language Header

    func testDevicePairingAndWorkerClientSendEffectiveAcceptLanguageHeader() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubURLProtocol.self]
        let session = URLSession(configuration: config)
        let nasURL = URL(string: "http://10.1.1.5:3000")!
        let workerConfig = WorkerConfiguration(
            nasURL: nasURL,
            workerToken: "mclaw_token",
            workerID: "macmini",
            ffmpegPath: "/usr/bin/true",
            maxJobs: 1
        )

        for locale in AppLocale.allCases {
            try await I18n.withLocale(locale) {
                let pairing = DevicePairing(nasURL: nasURL, session: session)

                StubURLProtocol.status = 200
                StubURLProtocol.body = Data(#"{"status":"ok","service":"movieclaw"}"#.utf8)
                _ = try await pairing.verifyConnection()
                XCTAssertEqual(
                    StubURLProtocol.lastRequest?.value(forHTTPHeaderField: "Accept-Language"),
                    locale.rawValue
                )

                StubURLProtocol.body = Data(
                    #"{"data":{"user_code":"ABCD-1234","device_code":"dc","verification_uri":"http://10.1.1.5:3000/settings/devices"}}"#
                        .utf8
                )
                _ = try await pairing.authorize(clientName: "macmini", installationID: "inst-1")
                XCTAssertEqual(
                    StubURLProtocol.lastRequest?.value(forHTTPHeaderField: "Accept-Language"),
                    locale.rawValue
                )

                StubURLProtocol.status = 202
                StubURLProtocol.body = Data(#"{"data":null}"#.utf8)
                _ = try await pairing.poll(deviceCode: "dc")
                XCTAssertEqual(
                    StubURLProtocol.lastRequest?.value(forHTTPHeaderField: "Accept-Language"),
                    locale.rawValue
                )

                StubURLProtocol.status = 200
                StubURLProtocol.body = Data(#"{"success":true,"data":null}"#.utf8)
                try await pairing.revokeCurrentDevice(token: "mclaw_token")
                XCTAssertEqual(
                    StubURLProtocol.lastRequest?.value(forHTTPHeaderField: "Accept-Language"),
                    locale.rawValue
                )

                let wsRequest = try WorkerClient.makeWebSocketRequest(for: workerConfig)
                XCTAssertEqual(wsRequest.value(forHTTPHeaderField: "Accept-Language"), locale.rawValue)
                XCTAssertEqual(wsRequest.value(forHTTPHeaderField: "Authorization"), "Bearer mclaw_token")
            }
        }

        // Japanese OS fallback (`ja-JP -> en`) must send `Accept-Language: en`, not `ja`
        let resolvedFallback = I18n.resolve(preference: .auto, preferredLanguages: ["ja-JP"])
        XCTAssertEqual(resolvedFallback, .en)
        try I18n.withLocale(resolvedFallback) {
            let wsRequest = try WorkerClient.makeWebSocketRequest(for: workerConfig)
            XCTAssertEqual(wsRequest.value(forHTTPHeaderField: "Accept-Language"), "en")
        }
    }

    // MARK: - WebSocket 1008 Protocol Leak Fix (Model + End-to-End Loopback WS)

    func testNASRejectionClassifiesChineseAndLocalizedReasons() {
        // Server Chinese 1008 reasons
        XCTAssertEqual(NASRejection(reason: "凭证无效或已被吊销，请在网页「设置 → 设备」重新配对"), .authRejected)
        XCTAssertEqual(NASRejection(reason: "服务端尚未启用远程转码，请在网页「应用 → 远程转码」打开开关并确认地址"), .remoteDisabled)

        // Localized equivalents
        XCTAssertEqual(NASRejection(reason: "Credential is invalid or has been revoked"), .authRejected)
        XCTAssertEqual(NASRejection(reason: "Zugangsdaten sind ungültig oder wurden widerrufen"), .authRejected)
        XCTAssertEqual(NASRejection(reason: "La credencial no es válida o fue revocada"), .authRejected)

        XCTAssertEqual(NASRejection(reason: "Remote transcoding is not enabled on the server"), .remoteDisabled)
        XCTAssertEqual(NASRejection(reason: "Ferntranskodierung ist auf dem Server noch nicht aktiviert"), .remoteDisabled)
        XCTAssertEqual(NASRejection(reason: "La transcodificación remota aún no está habilitada en el servidor"), .remoteDisabled)
    }

    @MainActor
    func testWebSocket1008ChineseCloseReasonNeverLeaksIntoNonChinesePanel() {
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        let rawChineseAuthClose = "凭证无效或已被吊销，请在网页「设置 → 设备」重新配对"
        let rawChineseDisabledClose = "服务端尚未启用远程转码，请在网页「应用 → 远程转码」打开开关并确认地址"

        for locale in [AppLocale.en, .de, .es] {
            I18n.withLocale(locale) {
                let authStatus = WorkerStatus.offline(
                    .reconnecting,
                    message: rawChineseAuthClose,
                    workerID: "Mac-mini",
                    maxJobs: 2,
                    ffmpegVersion: "ffmpeg version 8.1.2-Jellyfin",
                    error: rawChineseAuthClose,
                    problem: .authRejected
                )
                let authModel = PanelModel.make(
                    status: authStatus,
                    configured: true,
                    nasAddress: "http://192.168.1.10:3000",
                    today: [],
                    recent: [],
                    now: now
                )
                guard case let .notice(authNotice) = authModel.body else {
                    return XCTFail("Expected authRejected notice")
                }
                assertNoCJK(authModel.presentation.title, context: "\(locale.rawValue):presentation")
                assertNoCJK(authModel.subtitle, context: "\(locale.rawValue):subtitle")
                assertNoCJK(authModel.footnote ?? "", context: "\(locale.rawValue):footnote")
                assertNoCJK(authNotice.title, context: "\(locale.rawValue):authNotice.title")
                assertNoCJK(authNotice.detail ?? "", context: "\(locale.rawValue):authNotice.detail")
                for action in authNotice.actions {
                    assertNoCJK(action.title, context: "\(locale.rawValue):action")
                }

                // Render into real AppKit PanelView and verify every visible text control
                let panelView = PanelView()
                panelView.apply(authModel)
                for text in collectVisibleTexts(in: panelView) {
                    assertNoCJK(text, context: "\(locale.rawValue):PanelView(authRejected)")
                }

                let disabledStatus = WorkerStatus.offline(
                    .reconnecting,
                    message: rawChineseDisabledClose,
                    workerID: "Mac-mini",
                    maxJobs: 2,
                    error: rawChineseDisabledClose,
                    problem: .remoteDisabled
                )
                let disabledModel = PanelModel.make(
                    status: disabledStatus,
                    configured: true,
                    nasAddress: "http://192.168.1.10:3000",
                    today: [],
                    recent: [],
                    now: now
                )
                guard case let .notice(disabledNotice) = disabledModel.body else {
                    return XCTFail("Expected remoteDisabled notice")
                }
                assertNoCJK(disabledNotice.title, context: "\(locale.rawValue):disabledNotice.title")
                assertNoCJK(disabledNotice.detail ?? "", context: "\(locale.rawValue):disabledNotice.detail")
            }
        }
    }

    func testEndToEndLoopbackWebSocket1008RejectionAndAcceptLanguage() async throws {
        // Real loopback WebSocket server mimicking transcode_worker.py pre-hello 1008 close frame
        let server = try await FakeWorkerWebSocketServer(
            closeReason: "凭证无效或已被吊销，请在网页「设置 → 设备」重新配对"
        )
        defer { server.stop() }

        for locale in [AppLocale.en, .de, .es] {
            server.resetRecordedHeaders()
            I18n.overrideLocale = locale
            let config = WorkerConfiguration(
                nasURL: server.baseURL,
                workerToken: "revoked_token",
                workerID: "Studio-Mac",
                ffmpegPath: "/usr/bin/true",
                maxJobs: 1
            )
            let client = WorkerClient(
                configuration: config,
                capabilities: WorkerCapabilities(
                    ffmpegVersion: "8.1.2-Jellyfin",
                    encoders: ["h264_videotoolbox"],
                    backends: ["videotoolbox"]
                )
            )
            let runTask = Task { await client.runForever() }
            var matchedStatus: WorkerStatus?
            for await status in client.statuses {
                if status.problem == .authRejected {
                    matchedStatus = status
                    await client.stop()
                    break
                }
            }
            _ = await runTask.value

            let status = try XCTUnwrap(matchedStatus, "Expected WorkerClient to report .authRejected for \(locale.rawValue)")
            XCTAssertEqual(server.lastAcceptLanguage?.lowercased(), locale.rawValue.lowercased())
            assertNoCJK(status.message, context: "\(locale.rawValue):WorkerClient.status.message")
            assertNoCJK(status.lastError ?? "", context: "\(locale.rawValue):WorkerClient.status.lastError")

            let panel = await MainActor.run {
                PanelModel.make(
                    status: status,
                    configured: true,
                    nasAddress: server.baseURL.absoluteString,
                    today: [],
                    recent: []
                )
            }
            guard case let .notice(notice) = panel.body else {
                return XCTFail("Expected notice body")
            }
            assertNoCJK(notice.title, context: "\(locale.rawValue):e2e.notice.title")
            assertNoCJK(notice.detail ?? "", context: "\(locale.rawValue):e2e.notice.detail")
        }
    }

    // MARK: - End-to-End UI Views & Live Language Picker Switching

    @MainActor
    func testPanelModelAndSettingsLiveLanguageSwitchingAcrossAllFourLocales() {
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        var snapshot = WorkerSettingsSnapshot(
            nasURL: "http://192.168.1.10:3000",
            workerID: "Home-Mac-mini",
            ffmpegPath: "/opt/homebrew/bin/jellyfin-ffmpeg",
            ffmpegSource: .managed,
            managedFFmpegPath: "/Users/test/ffmpeg",
            managedFFmpegVersion: "8.1.2",
            maxJobs: 2,
            autoConnect: true,
            tokenConfigured: true,
            startupDownloadPromptDismissed: true,
            installationID: "inst-123",
            language: .zhHans
        )

        I18n.overrideLocale = .zhHans
        let controller = SettingsWindowController(snapshot: snapshot)
        var pickedPreferences: [AppLanguagePreference] = []
        controller.onChangeLanguage = { pref in
            pickedPreferences.append(pref)
            snapshot.language = pref
            I18n.overrideLocale = I18n.resolve(preference: pref, preferredLanguages: ["en-US"])
            controller.update(snapshot: snapshot)
            controller.reloadForLanguageChange()
        }

        // Verify language picker exists in Connection tab and lists Follow system + 4 canonical autonyms
        guard let tabs = controller.window?.contentViewController as? SettingsTabsController else {
            return XCTFail("Expected SettingsTabsController when tokenConfigured == true")
        }
        XCTAssertEqual(tabs.tabViewItems.count, 3)
        _ = tabs.view
        let initialConnectionView = tabs.tabViewItems[0].viewController!.view
        guard let popup = findPopUpButton(in: initialConnectionView) else {
            return XCTFail("Expected language NSPopUpButton in ConnectionPaneController")
        }
        let itemTitles = popup.itemArray.filter { !$0.isSeparatorItem }.map(\.title)
        XCTAssertEqual(itemTitles, ["跟随系统", "简体中文", "English", "Deutsch", "Español"])

        // Switch through English, German, Spanish and verify all 3 settings tabs + PanelView + OnboardingView
        for pref in [AppLanguagePreference.en, .de, .es] {
            let targetLocale = AppLocale(rawValue: pref.rawValue)!
            controller.changeLanguage(pref)

            guard let refreshedTabs = controller.window?.contentViewController as? SettingsTabsController else {
                return XCTFail("Expected refreshed SettingsTabsController")
            }
            for (index, item) in refreshedTabs.tabViewItems.enumerated() {
                refreshedTabs.selectedTabViewItemIndex = index
                assertNoCJK(item.label, context: "\(targetLocale.rawValue):tab[\(index)].label")
                if let paneView = item.viewController?.view {
                    for text in collectVisibleTexts(in: paneView) where text != "简体中文" {
                        assertNoCJK(text, context: "\(targetLocale.rawValue):SettingsTab[\(index)]")
                    }
                }
            }

            // Busy + Idle + Resource gauges in PanelView
            var runningJob = RunningJob(
                id: "01M38T32D11MH695BA0PFKDWZK",
                name: "Dune.Part.Two.2024.mkv",
                progress: JobProgress(outTimeMS: 120_000, speed: "3.2x", phase: "continue"),
                startedAt: now.addingTimeInterval(-40),
                videoEncoder: "hevc_videotoolbox",
                paused: false
            )
            runningJob.playback = JobPlayback(positionMS: 90_000, viewerPaused: false, durationMS: 9_000_000, preparedMS: 120_000)
            let busyStatus = WorkerStatus(
                state: .busy,
                message: I18n.tr(.workerJobTranscoding),
                workerID: "Home-Mac-mini",
                maxJobs: 2,
                jobs: [runningJob],
                ffmpegVersion: "ffmpeg version 8.1.2-Jellyfin",
                encoders: ["h264_videotoolbox", "hevc_videotoolbox"],
                lastError: nil,
                updatedAt: now
            )
            let busyPanel = PanelModel.make(
                status: busyStatus,
                configured: true,
                nasAddress: "http://192.168.1.10:3000",
                today: [],
                recent: [],
                speeds: [runningJob.id: 3.2],
                resources: .init(
                    samples: [.init(transcoderCPU: 0.2, systemCPU: 0.35, transcoderMemory: 300 * 1_048_576, systemMemory: 10_000_000_000)],
                    physicalMemory: 17_179_869_184,
                    cores: 8
                ),
                recoveries: [CoreRecovery(at: now.addingTimeInterval(-120), reason: I18n.coreSignalReason(signal: 11))],
                now: now
            )
            let panelView = PanelView()
            panelView.apply(busyPanel)
            for text in collectVisibleTexts(in: panelView) {
                assertNoCJK(text, context: "\(targetLocale.rawValue):PanelView(busy)")
            }

            // Onboarding view in unpaired mode
            let unpairedSnapshot = WorkerSettingsSnapshot(
                nasURL: "",
                workerID: "Home-Mac-mini",
                ffmpegPath: snapshot.ffmpegPath,
                ffmpegSource: .managed,
                managedFFmpegPath: snapshot.managedFFmpegPath,
                managedFFmpegVersion: snapshot.managedFFmpegVersion,
                maxJobs: 2,
                autoConnect: true,
                tokenConfigured: false,
                startupDownloadPromptDismissed: true,
                installationID: "inst-123",
                language: pref
            )
            let onboardingController = SettingsWindowController(snapshot: unpairedSnapshot)
            if let contentView = onboardingController.window?.contentViewController?.view {
                for text in collectVisibleTexts(in: contentView) {
                    assertNoCJK(text, context: "\(targetLocale.rawValue):OnboardingView")
                }
            }
        }

        XCTAssertEqual(pickedPreferences, [.en, .de, .es])
    }

    // MARK: - Info.plist & InfoPlist.strings Verification

    func testInfoPlistAndAllInfoPlistStringsAreValidAndConsistent() throws {
        let packageRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let resources = packageRoot.appendingPathComponent("Resources", isDirectory: true)

        let infoData = try Data(contentsOf: resources.appendingPathComponent("Info.plist"))
        let info = try XCTUnwrap(
            try PropertyListSerialization.propertyList(from: infoData, format: nil) as? [String: Any]
        )
        XCTAssertEqual(info["CFBundleDevelopmentRegion"] as? String, "en")
        XCTAssertEqual(
            info["CFBundleLocalizations"] as? [String],
            ["zh-Hans", "zh-Hant", "en", "de", "es"]
        )

        let requiredKeys = ["CFBundleDisplayName", "CFBundleName", "NSLocalNetworkUsageDescription"]
        var parsed: [String: [String: String]] = [:]
        for lproj in ["zh-Hans", "zh-Hant", "en", "de", "es"] {
            let url = resources
                .appendingPathComponent("\(lproj).lproj", isDirectory: true)
                .appendingPathComponent("InfoPlist.strings")
            let data = try Data(contentsOf: url)
            let strings = try XCTUnwrap(
                try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: String],
                "Failed to parse \(lproj).lproj/InfoPlist.strings"
            )
            for key in requiredKeys {
                let val = strings[key] ?? ""
                XCTAssertFalse(val.isEmpty, "Missing \(key) in \(lproj).lproj/InfoPlist.strings")
                if !lproj.hasPrefix("zh") {
                    assertNoCJK(val, context: "\(lproj).lproj:\(key)")
                }
            }
            parsed[lproj] = strings
        }
        // Rule D5: zh-Hant mirrors zh-Hans
        XCTAssertEqual(parsed["zh-Hant"], parsed["zh-Hans"])
    }

    // MARK: - View Inspection Helpers

    @MainActor
    private func findPopUpButton(in root: NSView) -> NSPopUpButton? {
        if let popup = root as? NSPopUpButton {
            return popup
        }
        for subview in root.subviews {
            if let found = findPopUpButton(in: subview) {
                return found
            }
        }
        return nil
    }

    @MainActor
    private func collectVisibleTexts(in root: NSView) -> [String] {
        guard !root.isHidden else { return [] }
        var result: [String] = []
        if let field = root as? NSTextField {
            if !field.stringValue.isEmpty { result.append(field.stringValue) }
            if let placeholder = field.placeholderString, !placeholder.isEmpty { result.append(placeholder) }
        } else if let popup = root as? NSPopUpButton {
            for item in popup.itemArray where !item.isSeparatorItem && !item.title.isEmpty {
                result.append(item.title)
            }
        } else if let button = root as? NSButton {
            if !button.title.isEmpty { result.append(button.title) }
        } else if let segmented = root as? NSSegmentedControl {
            for idx in 0..<segmented.segmentCount {
                if let label = segmented.label(forSegment: idx), !label.isEmpty {
                    result.append(label)
                }
            }
        }
        if let tip = root.toolTip, !tip.isEmpty {
            result.append(tip)
        }
        for subview in root.subviews {
            result.append(contentsOf: collectVisibleTexts(in: subview))
        }
        return result
    }
}

/// Minimal loopback WebSocket server using Network.framework to verify real 1008 close frames and headers.
private final class FakeWorkerWebSocketServer: @unchecked Sendable {
    private final class HeaderBox: @unchecked Sendable {
        let lock = NSLock()
        var acceptLanguage: String?
    }

    private(set) var baseURL: URL!
    private let listener: NWListener
    private let queue = DispatchQueue(label: "FakeWorkerWebSocketServer")
    private let headers = HeaderBox()

    var lastAcceptLanguage: String? {
        headers.lock.lock()
        defer { headers.lock.unlock() }
        return headers.acceptLanguage
    }

    func resetRecordedHeaders() {
        headers.lock.lock()
        headers.acceptLanguage = nil
        headers.lock.unlock()
    }

    init(closeReason: String) async throws {
        let headerBox = headers
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = NWEndpoint.hostPort(host: "127.0.0.1", port: .any)
        let wsOptions = NWProtocolWebSocket.Options()
        wsOptions.autoReplyPing = true
        wsOptions.setClientRequestHandler(queue) { _, requestHeaders in
            for (name, value) in requestHeaders where name.lowercased() == "accept-language" {
                headerBox.lock.lock()
                headerBox.acceptLanguage = value
                headerBox.lock.unlock()
            }
            return NWProtocolWebSocket.Response(status: .accept, subprotocol: nil)
        }
        parameters.defaultProtocolStack.applicationProtocols.insert(wsOptions, at: 0)
        let listener = try NWListener(using: parameters)
        self.listener = listener

        listener.newConnectionHandler = { [queue] connection in
            connection.start(queue: queue)
            // Read client hello, then immediately send WebSocket 1008 policyViolation close frame with Chinese reason
            connection.receiveMessage { _, _, _, _ in
                let metadata = NWProtocolWebSocket.Metadata(opcode: .close)
                metadata.closeCode = .protocolCode(.policyViolation)
                var closePayload = Data([0x03, 0xF0]) // 1008 big-endian
                closePayload.append(Data(closeReason.utf8))
                // NWProtocolWebSocket sends closeCode + reason when using metadata:
                let context = NWConnection.ContentContext(identifier: "close", metadata: [metadata])
                connection.send(content: Data(closeReason.utf8), contentContext: context, isComplete: true, completion: .contentProcessed { _ in
                    connection.cancel()
                })
                _ = closePayload
            }
        }

        let port: UInt16 = try await withCheckedThrowingContinuation { continuation in
            listener.stateUpdateHandler = { [listener] state in
                switch state {
                case .ready:
                    listener.stateUpdateHandler = nil
                    continuation.resume(returning: listener.port!.rawValue)
                case let .failed(error):
                    listener.stateUpdateHandler = nil
                    continuation.resume(throwing: error)
                default:
                    break
                }
            }
            listener.start(queue: queue)
        }
        baseURL = URL(string: "http://127.0.0.1:\(port)")!
    }

    func stop() {
        listener.cancel()
    }
}
