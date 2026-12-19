import Foundation
import XCTest

@testable import MovieClawTranscoder

@MainActor
final class LoginItemTests: XCTestCase {
    private var tempDir: URL!

    override func setUpWithError() throws {
        try super.setUpWithError()
        tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("movieclaw-login-item-tests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws {
        if let tempDir {
            try? FileManager.default.removeItem(at: tempDir)
        }
        try super.tearDownWithError()
    }

    @MainActor
    private final class Harness {
        var wanted: Bool
        var loaded: Bool
        var requiresApproval: Bool
        var readOnlyVolume: Bool
        var existingPaths: Set<String>
        var commands: [[String]] = []
        let plistURL: URL

        init(
            tempDir: URL,
            wanted: Bool = true,
            loaded: Bool = false,
            requiresApproval: Bool = false,
            readOnlyVolume: Bool = false,
            existingPaths: Set<String> = []
        ) {
            self.wanted = wanted
            self.loaded = loaded
            self.requiresApproval = requiresApproval
            self.readOnlyVolume = readOnlyVolume
            self.existingPaths = existingPaths
            self.plistURL = tempDir.appendingPathComponent("Library/LaunchAgents/\(LoginItem.label).plist")
        }

        func makeEnvironment(
            bundlePath: String,
            executablePath: String? = nil,
            isLaunchdInstance: Bool = false
        ) -> LoginItem.Environment {
            let program = executablePath ?? "\(bundlePath)/Contents/MacOS/movieclaw-transcoder"
            return LoginItem.Environment(
                plistURL: plistURL,
                domain: "gui/501",
                bundleURL: URL(fileURLWithPath: bundlePath),
                bundleIdentifier: "com.movieclaw.transcoder",
                currentProgram: program,
                isLaunchdInstance: isLaunchdInstance,
                wanted: { self.wanted },
                setWanted: { self.wanted = $0 },
                isReadOnlyVolume: { _ in self.readOnlyVolume },
                fileExists: { self.existingPaths.contains($0) },
                legacyPlistRequiresApproval: { _ in self.requiresApproval },
                launchctl: { args in
                    self.commands.append(args)
                    if args.first == "print" {
                        return self.loaded ? 0 : 113
                    }
                    if args.first == "bootstrap" {
                        self.loaded = true
                    } else if args.first == "bootout" {
                        self.loaded = false
                    }
                    return 0
                }
            )
        }

        func writePlist(program: String) throws {
            let plist: [String: Any] = [
                "Label": LoginItem.label,
                "ProgramArguments": [program],
            ]
            let data = try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
            try FileManager.default.createDirectory(
                at: plistURL.deletingLastPathComponent(),
                withIntermediateDirectories: true
            )
            try data.write(to: plistURL, options: .atomic)
        }

        func readInstalledProgram() -> String? {
            guard let data = try? Data(contentsOf: plistURL),
                  let plist = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
                  let args = plist["ProgramArguments"] as? [String]
            else { return nil }
            return args.first
        }
    }

    // MARK: - 位置检测

    func testDetectsAppTranslocationAndReadOnlyLocations() {
        let translocated = "/private/var/folders/xx/abc/T/AppTranslocation/11111111-2222-3333-4444-555555555555/d/MovieClaw 转码器.app"
        let applications = "/Applications/MovieClaw 转码器.app"

        XCTAssertTrue(LoginItem.isAppTranslocationPath(translocated))
        XCTAssertTrue(LoginItem.isAppTranslocationPath("\(translocated)/Contents/MacOS/movieclaw-transcoder"))
        XCTAssertFalse(LoginItem.isAppTranslocationPath(applications))

        let harness = Harness(tempDir: tempDir, readOnlyVolume: false)
        XCTAssertTrue(LoginItem.isTransientLocation(in: harness.makeEnvironment(bundlePath: translocated)))
        XCTAssertFalse(LoginItem.isTransientLocation(in: harness.makeEnvironment(bundlePath: applications)))

        harness.readOnlyVolume = true
        XCTAssertTrue(LoginItem.isTransientLocation(in: harness.makeEnvironment(bundlePath: "/Volumes/MovieClaw/MovieClaw 转码器.app")))
    }

    // MARK: - 自动注册与手动开启统一防护

    func testApplyOnLaunchSkipsTranslocatedAppWithoutClearingWantedPreference() {
        let translocated = "/private/var/folders/xx/abc/T/AppTranslocation/UUID/d/MovieClaw 转码器.app"
        let harness = Harness(tempDir: tempDir, wanted: true, loaded: false)
        let env = harness.makeEnvironment(bundlePath: translocated)

        LoginItem.applyOnLaunch(in: env)

        XCTAssertFalse(FileManager.default.fileExists(atPath: harness.plistURL.path))
        XCTAssertTrue(harness.commands.isEmpty)
        XCTAssertTrue(harness.wanted, "临时位置跳过注册不应抹掉用户原本的开机自启动偏好")
        XCTAssertEqual(LoginItem.state(in: env), .disabled, "临时位置不得报告 enabled，从而阻止 handOverToLoginItem 交班")
    }

    func testManualSetEnabledRejectsTranslocatedAndReadOnlyWithoutMutatingWanted() {
        let translocated = "/private/var/folders/xx/abc/T/AppTranslocation/UUID/d/MovieClaw 转码器.app"
        let harness = Harness(tempDir: tempDir, wanted: false, loaded: false)
        let translocatedEnv = harness.makeEnvironment(bundlePath: translocated)

        XCTAssertThrowsError(try LoginItem.setEnabled(true, in: translocatedEnv))
        XCTAssertFalse(FileManager.default.fileExists(atPath: harness.plistURL.path))
        XCTAssertTrue(harness.commands.isEmpty)
        XCTAssertFalse(harness.wanted, "手动开启在临时位置失败时不得将 wantedKey 写为 true")
        XCTAssertEqual(LoginItem.state(in: translocatedEnv), .disabled)

        harness.readOnlyVolume = true
        let dmgEnv = harness.makeEnvironment(bundlePath: "/Volumes/MovieClaw/MovieClaw 转码器.app")
        XCTAssertThrowsError(try LoginItem.setEnabled(true, in: dmgEnv))
        XCTAssertFalse(FileManager.default.fileExists(atPath: harness.plistURL.path))
        XCTAssertFalse(harness.wanted)
    }

    // MARK: - 失效配置清理与合法配置保护

    func testApplyOnLaunchCleansStaleTranslocatedPlistEvenWhenStillTranslocatedOrWantedOff() throws {
        let staleProgram = "/private/var/folders/xx/abc/T/AppTranslocation/OLD-UUID/d/MovieClaw 转码器.app/Contents/MacOS/movieclaw-transcoder"
        let currentTranslocated = "/private/var/folders/xx/abc/T/AppTranslocation/NEW-UUID/d/MovieClaw 转码器.app"
        let harness = Harness(tempDir: tempDir, wanted: true, loaded: true)
        try harness.writePlist(program: staleProgram)
        let env = harness.makeEnvironment(bundlePath: currentTranslocated)

        LoginItem.applyOnLaunch(in: env)

        XCTAssertFalse(FileManager.default.fileExists(atPath: harness.plistURL.path))
        XCTAssertEqual(harness.commands, [["bootout", "gui/501/\(LoginItem.label)"]])
        XCTAssertTrue(harness.wanted)

        // 即使在 /Applications 打开且用户已关闭自启，仍应清理历史上残留的坏 plist
        let appPath = "/Applications/MovieClaw 转码器.app"
        let offHarness = Harness(tempDir: tempDir, wanted: false, loaded: true)
        try offHarness.writePlist(program: staleProgram)
        let offEnv = offHarness.makeEnvironment(bundlePath: appPath)

        LoginItem.applyOnLaunch(in: offEnv)

        XCTAssertFalse(FileManager.default.fileExists(atPath: offHarness.plistURL.path))
        XCTAssertEqual(offHarness.commands, [["bootout", "gui/501/\(LoginItem.label)"]])
    }

    func testTranslocatedLaunchPreservesValidInstalledApplicationsPlist() throws {
        let installedApp = "/Applications/MovieClaw 转码器.app"
        let installedProgram = "\(installedApp)/Contents/MacOS/movieclaw-transcoder"
        let translocated = "/private/var/folders/xx/abc/T/AppTranslocation/UUID/d/MovieClaw 转码器.app"
        let harness = Harness(
            tempDir: tempDir,
            wanted: true,
            loaded: true,
            existingPaths: [installedProgram]
        )
        try harness.writePlist(program: installedProgram)
        let env = harness.makeEnvironment(bundlePath: translocated)

        LoginItem.applyOnLaunch(in: env)

        XCTAssertEqual(harness.readInstalledProgram(), installedProgram, "临时运行副本不得破坏 /Applications 中已装好的有效登录项")
        XCTAssertTrue(harness.commands.isEmpty)
        XCTAssertEqual(LoginItem.state(in: env), .disabled)
    }

    func testStaleMissingProgramPlistIsCleanedBeforeReinstallOrSkip() throws {
        let missingProgram = "/Users/test/Downloads/Old/MovieClaw 转码器.app/Contents/MacOS/movieclaw-transcoder"
        let translocated = "/private/var/folders/xx/abc/T/AppTranslocation/UUID/d/MovieClaw 转码器.app"
        let harness = Harness(tempDir: tempDir, wanted: true, loaded: true, existingPaths: [])
        try harness.writePlist(program: missingProgram)
        let env = harness.makeEnvironment(bundlePath: translocated)

        LoginItem.applyOnLaunch(in: env)

        XCTAssertFalse(FileManager.default.fileExists(atPath: harness.plistURL.path))
        XCTAssertEqual(harness.commands, [["bootout", "gui/501/\(LoginItem.label)"]])
    }

    func testLaunchdInstanceCleansStaleTranslocatedPlistWithoutBootoutSelf() throws {
        let staleProgram = "/private/var/folders/xx/abc/T/AppTranslocation/OLD-UUID/d/MovieClaw 转码器.app/Contents/MacOS/movieclaw-transcoder"
        let bundle = "/private/var/folders/xx/abc/T/AppTranslocation/OLD-UUID/d/MovieClaw 转码器.app"
        let harness = Harness(tempDir: tempDir, wanted: true, loaded: true)
        try harness.writePlist(program: staleProgram)
        let env = harness.makeEnvironment(bundlePath: bundle, isLaunchdInstance: true)

        LoginItem.applyOnLaunch(in: env)

        XCTAssertFalse(FileManager.default.fileExists(atPath: harness.plistURL.path))
        XCTAssertTrue(harness.commands.isEmpty, "正在由 launchd 托管的实例清理坏 plist 时不得 bootout 自己")
    }

    // MARK: - 正常更新与进程交班流程

    func testNormalInstallAndMoveToApplicationsReplacesStalePlistAndEnablesHandover() throws {
        let staleProgram = "/private/var/folders/xx/abc/T/AppTranslocation/OLD-UUID/d/MovieClaw 转码器.app/Contents/MacOS/movieclaw-transcoder"
        let appPath = "/Applications/MovieClaw 转码器.app"
        let appProgram = "\(appPath)/Contents/MacOS/movieclaw-transcoder"
        let harness = Harness(
            tempDir: tempDir,
            wanted: true,
            loaded: true,
            existingPaths: [appProgram]
        )
        try harness.writePlist(program: staleProgram)
        let env = harness.makeEnvironment(bundlePath: appPath)

        LoginItem.applyOnLaunch(in: env)

        XCTAssertEqual(harness.readInstalledProgram(), appProgram)
        XCTAssertEqual(LoginItem.state(in: env), .enabled, "正式移入 /Applications 后应恢复 enabled 以便 handOverToLoginItem 交班")
        XCTAssertTrue(harness.commands.contains(["bootstrap", "gui/501", harness.plistURL.path]))
    }

    func testInPlaceUpdateInApplicationsKeepsExistingLoadedPlistReadyForHandover() throws {
        let appPath = "/Applications/MovieClaw 转码器.app"
        let appProgram = "\(appPath)/Contents/MacOS/movieclaw-transcoder"
        let harness = Harness(
            tempDir: tempDir,
            wanted: true,
            loaded: true,
            existingPaths: [appProgram]
        )
        try harness.writePlist(program: appProgram)
        let env = harness.makeEnvironment(bundlePath: appPath)

        LoginItem.applyOnLaunch(in: env)

        XCTAssertEqual(harness.readInstalledProgram(), appProgram)
        XCTAssertEqual(harness.commands, [["print", "gui/501/\(LoginItem.label)"]])
        XCTAssertEqual(LoginItem.state(in: env), .enabled)
    }

    func testRequiresApprovalIsRespectedAndNotOverwrittenOnLaunch() throws {
        let appPath = "/Applications/MovieClaw 转码器.app"
        let appProgram = "\(appPath)/Contents/MacOS/movieclaw-transcoder"
        let harness = Harness(
            tempDir: tempDir,
            wanted: true,
            loaded: false,
            requiresApproval: true,
            existingPaths: [appProgram]
        )
        try harness.writePlist(program: appProgram)
        let env = harness.makeEnvironment(bundlePath: appPath)

        LoginItem.applyOnLaunch(in: env)

        XCTAssertEqual(LoginItem.state(in: env), .requiresApproval)
        XCTAssertTrue(harness.commands.isEmpty)
    }
}
