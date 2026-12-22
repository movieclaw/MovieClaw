import Foundation

/// Standard 4 supported interface locales for MovieClaw Transcoder.
enum AppLocale: String, CaseIterable, Sendable, Codable, Equatable {
    case zhHans = "zh-Hans"
    case en = "en"
    case de = "de"
    case es = "es"

    /// Native autonym displayed in the language picker (never translated, no flags).
    var autonym: String {
        switch self {
        case .zhHans: return "简体中文" // i18n-ignore
        case .en: return "English" // i18n-ignore
        case .de: return "Deutsch" // i18n-ignore
        case .es: return "Español" // i18n-ignore
        }
    }
}

/// Persisted user language preference.
enum AppLanguagePreference: String, CaseIterable, Sendable, Codable, Equatable {
    case auto = "auto"
    case zhHans = "zh-Hans"
    case en = "en"
    case de = "de"
    case es = "es"
}

/// Compile-time exhaustive 4-language string entry.
struct LocalizedEntry: Sendable, Equatable {
    let zhHans: String
    let en: String
    let de: String
    let es: String

    func text(for locale: AppLocale) -> String {
        switch locale {
        case .zhHans: return zhHans
        case .en: return en
        case .de: return de
        case .es: return es
        }
    }
}

/// All static localization keys across UI and system layers.
enum L10nKey: String, CaseIterable, Sendable {
    // Common
    case appName
    case commonCancel
    case commonRetry
    case commonDownload
    case commonContinue
    case commonBack
    case commonDone
    case commonCopied
    case commonOK

    // Menu bar & status presentation
    case menuBarAccessibilityBusy
    case menuBarAccessibilityAttention
    case menuConnect
    case menuDisconnect
    case menuReconnectNow
    case menuOpenLog
    case menuCopyDiagnostics

    case stateUnconnected
    case stateUnpaired
    case stateStarting
    case stateConnecting
    case stateReconnecting
    case stateIdle
    case stateTranscoding
    case stateDraining
    case stateStopped
    case stateError

    // Status panel model & view
    case healthStarting
    case healthViewerPaused
    case healthAhead
    case healthSmooth
    case healthTight
    case healthLagging

    case actionConnect
    case actionRetry
    case actionReconnect
    case actionOpenSettings
    case actionPairAgain
    case actionCopyDiagnostics
    case actionOpenLog

    case noticeNotConnectedTitle
    case noticeNotConnectedDetail
    case noticeUnpairedTitle
    case noticeUnpairedDetail
    case subtitlePaired
    case subtitleUnpaired
    case noticeConnectingNAS
    case noticeReconnectingTitle
    case noticeErrorTitle
    case noticeDisconnectedTitle
    case noticeDisconnectedDetail

    case problemAuthRejectedTitle
    case problemAuthRejectedDetail
    case problemRemoteDisabledTitle
    case problemRemoteDisabledDetail
    case problemCooldownTitle
    case problemCoreRecoveringTitle
    case problemCoreRecoveringSuffix
    case problemCoreCrashLoopTitle
    case problemCoreCrashLoopSuffix
    case problemFFmpegUnusableTitle

    case explanationStarting
    case explanationViewerPaused
    case explanationAhead
    case explanationTight
    case explanationLagging

    case historyFailed
    case historyFinished
    case historyUnderOneMinute

    case encoderCopy
    case relativeJustNow
    case relativeYesterday

    case panelRecoveryTooltip
    case panelSettingsTooltip
    case panelMoreTooltip
    case panelQuitTooltip
    case summaryCountCaption
    case summaryMediaCaption
    case summaryNoFailuresValue
    case summaryNoFailuresCaption
    case summaryFailuresCaption
    case emptyStateTitle
    case emptyStateDetail
    case historyHeading
    case gaugeTranscodeCPU
    case gaugeTranscodeMemory

    // Settings window & panes
    case onboardingWindowTitle
    case alertBusyRestartTitle
    case alertApplyNow
    case alertDisconnectReconfigureTitle
    case alertDisconnectReconfigureDetail
    case alertDisconnectButton
    case alertCannotContinue

    case tabConnection
    case connectionOpenWeb
    case connectionServerSection
    case connectionThisMacSection
    case connectionName
    case connectionLanguage
    case settingsLanguageFollowSystem
    case connectionAutoConnect
    case connectionLaunchAtLogin
    case connectionMachineNote
    case connectionOpenLoginItems
    case connectionResetButton
    case connectionPairedNotConnected
    case connectionLoginItemApprovalHint
    case connectionJustConnected
    case connectionLaunchAtLoginErrorTitle

    case tabTranscode
    case transcodeSourceManaged
    case transcodeSourceCustom
    case transcodeSourceRow
    case transcodeChooseButton
    case transcodePathRow
    case transcodePathNotSelected
    case transcodeHardwareSection
    case transcodeHardwareNote
    case transcodeConcurrencySection
    case transcodeMaxJobsRow
    case transcodeConcurrencyNote
    case transcodeDetecting
    case transcodeCodecSupported
    case transcodeCodecUnsupported
    case transcodeChoosePanelMessage
    case transcodeInvalidFFmpegTitle

    case tabAbout
    case aboutTagline
    case aboutVersionRow
    case aboutSystemRow
    case aboutManageDevicesButton
    case aboutFootnote

    // Onboarding
    case onboardingStepConnect
    case onboardingStepApprove
    case onboardingStepDone
    case onboardingRescan
    case onboardingLANHeading
    case onboardingAddressAccessibility
    case onboardingManualSection
    case onboardingAddressRow
    case onboardingMacNameAccessibility
    case onboardingNameNote
    case onboardingVerifyCodeCaption
    case onboardingPairingFootnote
    case onboardingDoneDetail
    case onboardingFindSubtitle
    case onboardingConnectAndPairButton
    case onboardingConnectingButton
    case onboardingApproveTitle
    case onboardingApproveSubtitle
    case onboardingDoneHeading
    case onboardingDoneSubtitle
    case onboardingDiscovering
    case onboardingNotFound
    case onboardingEmptyAddressError
    case onboardingTimeoutError
    case onboardingCodeExpired
    case onboardingInsecureHTTPTitle
    case onboardingInsecureHTTPDetail
    case onboardingContinueHTTPButton

    // FFmpeg status bar
    case ffmpegUpdateCancelledDetail
    case ffmpegManagedDetail
    case ffmpegCheckUpdatesButton
    case ffmpegDownloadCancelledTitle
    case ffmpegNotDownloadedTitle
    case ffmpegNotDownloadedDetail
    case ffmpegCheckingTitle
    case ffmpegInstallingDetail
    case ffmpegReadyDetail
    case ffmpegFailedTitle
    case ffmpegWaitingJobsTitle
    case ffmpegWaitingJobsDetail

    // AppMain & CLI & Models
    case headlessStoppedFFmpegUnusable
    case alertMissingFFmpegTitle
    case alertMissingFFmpegDetail
    case alertTranscodingBeforeUpdateTitle
    case alertTranscodingBeforeUpdateDetail
    case alertWaitAndUpdateButton
    case drainTimeoutError
    case alertKeychainTitle
    case alertKeychainDetail
    case alertNotNowConnect
    case statusCheckingFFmpeg
    case ffmpegVersionChecking
    case connectBeforeMaxJobsError

    case configUnpairedError
    case configMissingNASURL
    case cliUsage
    case configInvalidWorkerID
    case configEmptyFFmpegPath
    case configInvalidNASURL
    case configNASURLForbiddenComponents

    case modelStateUnconfigured
    case modelStateStarting
    case modelStateConnecting
    case modelStateReady
    case modelStateBusy
    case modelStatePaused
    case modelStateDraining
    case modelStateReconnecting
    case modelStateStopped
    case modelStateError

    case ffmpegMenuDownload
    case ffmpegMenuUpdate
    case ffmpegMenuProcessing
    case ffmpegMenuRetryUpdate
    case ffmpegMenuRetryDownload

    // Keychain & LoginItem & Pairing
    case keychainLabel
    case keychainKind
    case keychainComment
    case keychainInvalidTokenFormat
    case keychainHint
    case loginItemMissingExecutable
    case loginItemTransientLocation

    case pairingHealthNotJSON
    case pairingDefaultServiceName
    case pairingMissingGrantFields
    case pairingNonHTTPResponse
    case pairingMissingToken
    case pairingFinishedFallback
    case pairingInvalidEnvelope

    // CapabilityProbe & JobExecution & CoreSupervisor & WorkerClient
    case probeMissingVideoToolbox
    case jobCancelledBeforeStart

    case coreUnexpectedExit
    case coreInvalidConfigProblem
    case coreFFmpegUnusableProblem

    case workerStarting
    case workerConnectingNAS
    case workerStopped
    case workerControlNoResponse
    case workerPausingNewJobs
    case workerResumingNewJobs
    case workerInvalidScheme
    case workerNetworkUnavailable
    case workerCannotConnectNAS
    case workerConnectTimeout
    case workerControlInterrupted
    case workerHandshake403
    case workerHandshake404
    case workerAuthRejectedStatus
    case workerRemoteDisabledStatus
    case workerProtocolMismatchStatus
    case workerConnectedNAS
    case workerConcurrencySynced
    case workerConcurrencyNotSaved
    case workerJobStopped
    case workerJobPaused
    case workerJobResumed
    case workerPlaybackUpdated
    case workerJobMissingArgs
    case workerDrainingReject
    case workerMaxJobsFull
    case workerJobAccepted
    case workerSleepReason
    case workerJobTranscoding
    case workerFFmpegFailed
    case workerJobFinished
    case workerJobFailed
    case workerResumedJobs
    case workerSocketNotConnected
    case workerCannotEncodeControl

    // FFmpeg installer & release client
    case ffmpegArchiveInvalidSize
    case ffmpegArchiveSizeMismatch
    case ffmpegArchiveSHA256Mismatch
    case ffmpegUnsafeVersion
    case ffmpegPathEscapedStaging
    case ffmpegInstalledNotExecutable
    case ffmpegCannotReadArchiveSize
    case ffmpegArchiveEmpty
    case ffmpegArchiveUnsafePath
    case ffmpegMissingTar
    case ffmpegCannotInspectInstalledFile
    case ffmpegArchiveContainsSymlink
    case ffmpegCannotReadInstallDir
    case ffmpegInstalledMissingVideoToolbox

    case ffmpegReleaseInvalidFormat
    case ffmpegReleaseUnavailable
    case ffmpegReleaseMissingArm64Asset
    case ffmpegReleaseUnsafeAssetSize
    case ffmpegReleaseMissingDigest
    case ffmpegReleaseInvalidDownloadURL
    case ffmpegReleaseUntrustedRedirect

    // Proxies
    case chunkedTrailerTooLong
    case chunkedMissingTerminator
    case chunkedSizeLineTooLong
    case chunkedInvalidSize
    case chunkedParserNotInitialized

    case uploadProxyStopped
    case proxyDuplicateStart
    case proxyNoPortAssigned
    case uploadInvalidArtifactURL
    case uploadCannotConnectNAS
    case uploadInvalidHTTPResponse
    case uploadCancelled
    case uploadClientClosedEarly

    case sourceProxyStopped
}

/// Embedded 4-locale runtime localization manager.
///
/// Works identically inside `.app`, `--headless`, `--core`, and `swift test` on macOS 12+
/// without relying on `Bundle.main` lookup.
enum I18n {
    static let defaultsKey = "movieclaw.language"

    @TaskLocal static var taskLocale: AppLocale?

    private static let lock = NSLock()
    private nonisolated(unsafe) static var _overrideLocale: AppLocale?
    private nonisolated(unsafe) static var _preference: AppLanguagePreference = {
        let raw = UserDefaults.standard.string(forKey: defaultsKey) ?? ""
        return AppLanguagePreference(rawValue: raw) ?? .auto
    }()

    /// Explicit test override affecting all threads until cleared.
    static var overrideLocale: AppLocale? {
        get {
            lock.lock()
            defer { lock.unlock() }
            return _overrideLocale
        }
        set {
            lock.lock()
            _overrideLocale = newValue
            lock.unlock()
        }
    }

    /// Current language preference (`auto | zh-Hans | en | de | es`).
    static var preference: AppLanguagePreference {
        get {
            lock.lock()
            defer { lock.unlock() }
            return _preference
        }
        set {
            lock.lock()
            _preference = newValue
            lock.unlock()
        }
    }

    /// Synchronize in-memory preference from the given `UserDefaults`.
    static func configure(from defaults: UserDefaults = .standard) {
        let raw = defaults.string(forKey: defaultsKey) ?? ""
        preference = AppLanguagePreference(rawValue: raw) ?? .auto
    }

    /// Resolve a preference and OS preferred language list into one of the 4 supported locales.
    static func resolve(
        preference: AppLanguagePreference,
        preferredLanguages: [String] = Locale.preferredLanguages
    ) -> AppLocale {
        switch preference {
        case .zhHans: return .zhHans
        case .en: return .en
        case .de: return .de
        case .es: return .es
        case .auto:
            for raw in preferredLanguages {
                let normalized = raw.replacingOccurrences(of: "_", with: "-").lowercased()
                let primary = normalized.split(separator: "-").first.map(String.init) ?? normalized
                switch primary {
                case "zh": return .zhHans
                case "en": return .en
                case "de": return .de
                case "es": return .es
                default: continue
                }
            }
            return .en
        }
    }

    /// Effective runtime locale.
    static var locale: AppLocale {
        if let taskLocale {
            return taskLocale
        }
        if let overrideLocale {
            return overrideLocale
        }
        return resolve(preference: preference)
    }

    /// Value for `Accept-Language` HTTP header sent to NAS endpoints.
    static var acceptLanguage: String {
        locale.rawValue
    }

    static func withLocale<T>(_ locale: AppLocale, operation: () throws -> T) rethrows -> T {
        try $taskLocale.withValue(locale, operation: operation)
    }

    static func withLocale<T>(_ locale: AppLocale, operation: () async throws -> T) async rethrows -> T {
        try await $taskLocale.withValue(locale) {
            try await operation()
        }
    }

    static func entry(for key: L10nKey) -> LocalizedEntry {
        if let ui = uiEntry(for: key) {
            return ui
        }
        return systemEntry(for: key)
    }

    static func tr(_ key: L10nKey, locale: AppLocale = I18n.locale) -> String {
        entry(for: key).text(for: locale)
    }

    static func format(_ entry: LocalizedEntry, locale: AppLocale = I18n.locale) -> String {
        entry.text(for: locale)
    }
}
