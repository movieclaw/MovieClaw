import Darwin
import Foundation
import ServiceManagement

/// 开机自启动 + App 崩溃后自动拉起：`~/Library/LaunchAgents/com.movieclaw.transcoder.plist`。
///
/// ## 为什么不用 SMAppService.agent
///
/// 那是 Apple 推荐的新写法，但它把登录项和注册那一刻 App 的 cdhash 钉死（launchd 里的
/// LWCR）。我们的 App 是 ad-hoc 签名，每次构建 cdhash 都变：更新之后 launchd 以 EX_CONFIG
/// 拒绝拉起新版本（还每 10 秒重试一次），开机不再自启；重新注册也得等系统在后台处理完新
/// 版本（实测要半分钟以上）才管用。传统的 LaunchAgent 配置没有这层约束，换了版本照样拉起
/// （都是 macOS 27 实测）。等 App 有了 Developer ID 签名（约束按开发者而不是 cdhash），
/// 可以换回 SMAppService。
///
/// ## 行为
///
/// - RunAtLoad：登录后自动启动；KeepAlive.SuccessfulExit=false：意外退出（崩溃、被强杀）后
///   launchd 重新拉起，用户点「退出」（退出码 0）不拉起；ThrottleInterval 防崩溃循环刷屏。
///   转码内核的崩溃不靠它——那是 ``CoreSupervisor`` 在 App 里就兜住的。
/// - 配置里写的是 App 可执行文件的绝对路径：App 挪了位置，下次打开时改写（``applyOnLaunch()``）。
/// - 「系统设置 → 通用 → 登录项」里能看到它（AssociatedBundleIdentifiers 让它挂在 App 名下）；
///   用户在那边关掉后，这里读到的是「需要允许」。
/// - 只有 launchd 拉起的进程才受 KeepAlive 保护。手动打开（更新后重新打开之类）时会请
///   launchd 另起一个、自己退出交班（见 AppMain），不然一台常年不关机的 Mac 更新一次之后
///   就一直没有这层保护。
///
/// 默认打开：转码器是给 NAS 干活的常驻服务，开机不起来就等于这台 Mac 不在线。用户的选择
/// 记在 UserDefaults 里（没选过算「要」），每次启动对一遍。
@MainActor
enum LoginItem {
    /// launchd 里的名字，也是配置文件名。和旧版 README 教用户手动装的那份同名：打开开关时
    /// 直接替换接管，不会出现两份。launchd 给自己拉起的进程设的 XPC_SERVICE_NAME 就是它；
    /// 手动打开的进程是 `application.com.movieclaw.transcoder.…`。
    static let label = "com.movieclaw.transcoder"
    /// 用户要不要开机自启动。只有在我们自己的设置里关掉才会是 false。
    private static let wantedKey = "movieclaw.launchAtLogin"

    enum State: Equatable {
        case enabled
        case disabled
        /// 配置装好了，但用户在「系统设置 → 登录项」里把它关了，要去那边允许。
        case requiresApproval
    }

    @MainActor
    struct Environment {
        var plistURL: URL
        var domain: String
        var bundleURL: URL
        var bundleIdentifier: String
        var currentProgram: String?
        var isLaunchdInstance: Bool
        var wanted: @MainActor () -> Bool
        var setWanted: @MainActor (Bool) -> Void
        var isReadOnlyVolume: @MainActor (URL) -> Bool
        var fileExists: @MainActor (String) -> Bool
        var legacyPlistRequiresApproval: @MainActor (URL) -> Bool
        var launchctl: @MainActor ([String]) -> Int32

        static var live: Environment {
            let plistURL = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/LaunchAgents/\(LoginItem.label).plist")
            return Environment(
                plistURL: plistURL,
                domain: "gui/\(getuid())",
                bundleURL: Bundle.main.bundleURL,
                bundleIdentifier: Bundle.main.bundleIdentifier ?? "com.movieclaw.transcoder",
                currentProgram: Bundle.main.executablePath,
                isLaunchdInstance: ProcessInfo.processInfo.environment["XPC_SERVICE_NAME"] == LoginItem.label,
                wanted: { UserDefaults.standard.object(forKey: LoginItem.wantedKey) as? Bool ?? true },
                setWanted: { UserDefaults.standard.set($0, forKey: LoginItem.wantedKey) },
                isReadOnlyVolume: { url in
                    (try? url.resourceValues(forKeys: [.volumeIsReadOnlyKey]).volumeIsReadOnly) == true
                },
                fileExists: { FileManager.default.fileExists(atPath: $0) },
                legacyPlistRequiresApproval: { url in
                    if #available(macOS 13.0, *) {
                        return SMAppService.statusForLegacyPlist(at: url) == .requiresApproval
                    }
                    return false
                },
                launchctl: { LoginItem.runLaunchctl($0) }
            )
        }
    }

    /// 这个进程是 launchd 按登录项拉起的（意外退出后会被重新拉起）。
    static var isLaunchdInstance: Bool {
        ProcessInfo.processInfo.environment["XPC_SERVICE_NAME"] == label
    }

    /// 路径是否位于 macOS App Translocation 临时挂载目录下。
    static func isAppTranslocationPath(_ path: String) -> Bool {
        let components = URL(fileURLWithPath: path).standardizedFileURL.pathComponents
        return components.contains("AppTranslocation")
    }

    /// 当前 App 是否运行在不可持久化的位置（App Translocation 临时路径或只读卷如未卸载的 DMG）。
    /// 此类路径在重启或卷卸载后会失效，写入 LaunchAgent 甚至交班给 launchd 会在代码段被换出后
    /// 引发内核态缺页空转（#1418）。
    static func isTransientLocation(in env: Environment) -> Bool {
        if isAppTranslocationPath(env.bundleURL.path) {
            return true
        }
        if let program = env.currentProgram, isAppTranslocationPath(program) {
            return true
        }
        return env.isReadOnlyVolume(env.bundleURL)
    }

    static var state: State {
        state(in: .live)
    }

    static func state(in env: Environment) -> State {
        // 临时/只读位置的实例绝不算已启用登录项，避免设置页误显开启及 handOverToLoginItem() 误交班
        guard !isTransientLocation(in: env),
              let current = env.currentProgram,
              let installed = installedProgram(at: env.plistURL),
              installed == current,
              !isAppTranslocationPath(installed)
        else { return .disabled }
        if env.legacyPlistRequiresApproval(env.plistURL) {
            return .requiresApproval
        }
        return .enabled
    }

    static func setEnabled(_ enabled: Bool) throws {
        try setEnabled(enabled, in: .live)
    }

    static func setEnabled(_ enabled: Bool, in env: Environment) throws {
        if enabled {
            // 先完成位置校验与安装再落盘偏好：临时/只读位置抛错时不污染 wantedKey
            try install(in: env)
            env.setWanted(true)
            AppLogger.shared.info("已打开开机自启动") // i18n-ignore
        } else {
            env.setWanted(false)
            uninstall(in: env)
            AppLogger.shared.info("已关闭开机自启动") // i18n-ignore
        }
    }

    /// 清理指向 App Translocation 或已不存在可执行文件的失效 LaunchAgent，保留指向正常 App 的配置。
    @discardableResult
    static func cleanupStalePlistIfNeeded(in env: Environment) -> Bool {
        guard let installed = installedProgram(at: env.plistURL) else { return false }
        guard isAppTranslocationPath(installed) || !env.fileExists(installed) else { return false }
        uninstall(in: env)
        AppLogger.shared.warning("已清理失效的开机自启动配置：\(installed)") // i18n-ignore
        return true
    }

    /// 每次启动时对一遍：先清理失效配置；若当前处于临时/只读位置则跳过注册且保留用户原偏好；
    /// 否则用户要开机自启动，而配置没装、装的是别处的 App（挪了位置、旧版手动装的），或者没装载进
    /// launchd，就装好。用户在系统设置里关掉的（「需要允许」）不动。
    static func applyOnLaunch() {
        applyOnLaunch(in: .live)
    }

    static func applyOnLaunch(in env: Environment) {
        cleanupStalePlistIfNeeded(in: env)
        if isTransientLocation(in: env) {
            AppLogger.shared.warning("当前正从临时或只读位置运行，跳过注册开机自启动；请先将 App 移入「应用程序」") // i18n-ignore
            return
        }
        guard env.wanted(),
              state(in: env) != .requiresApproval,
              installedProgram(at: env.plistURL) != env.currentProgram || !isLoaded(in: env)
        else { return }
        do {
            try setEnabled(true, in: env)
        } catch {
            // 写不了配置（权限、磁盘满）不影响正常使用
            AppLogger.shared.warning("打开开机自启动失败：\(error.localizedDescription)") // i18n-ignore
        }
    }

    /// 请 launchd 按登录项立刻拉起一个实例（手动打开时交班用）。已经在跑就什么也不发生，
    /// 所以不看结果：调用方只认「另一个实例出现了没有」。
    static func kickstart() {
        runLaunchctl(["kickstart", "gui/\(getuid())/\(label)"])
    }

    static func openSystemSettings() {
        if #available(macOS 13.0, *) {
            SMAppService.openSystemSettingsLoginItems()
        }
    }

    // MARK: - 配置文件与 launchd

    /// 已装配置里写的可执行文件路径；没装为 nil。
    private static func installedProgram(at plistURL: URL) -> String? {
        guard let data = try? Data(contentsOf: plistURL),
              let plist = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              let arguments = plist["ProgramArguments"] as? [String]
        else { return nil }
        return arguments.first
    }

    private static func isLoaded(in env: Environment) -> Bool {
        env.launchctl(["print", "\(env.domain)/\(label)"]) == 0
    }

    private static func install(in env: Environment) throws {
        guard let program = env.currentProgram else {
            throw ConfigurationError.message(I18n.tr(.loginItemMissingExecutable))
        }
        guard !isTransientLocation(in: env) else {
            throw ConfigurationError.message(I18n.tr(.loginItemTransientLocation))
        }
        let plist: [String: Any] = [
            "Label": label,
            "ProgramArguments": [program],
            "AssociatedBundleIdentifiers": [env.bundleIdentifier],
            "RunAtLoad": true,
            "KeepAlive": ["SuccessfulExit": false],
            "ThrottleInterval": 10,
            "ProcessType": "Interactive",
            "LimitLoadToSessionType": "Aqua",
        ]
        let data = try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
        try FileManager.default.createDirectory(
            at: env.plistURL.deletingLastPathComponent(), withIntermediateDirectories: true
        )
        try data.write(to: env.plistURL, options: .atomic)
        // launchd 管着的就是自己：配置已装载，重新装载会先把自己结束掉，写好文件就够了
        guard !env.isLaunchdInstance else { return }
        // 换下已装载的旧配置（旧位置、旧版手动装的）再按新配置装载。手动打开的实例不会和
        // launchd 管着的实例同时在跑（防多开），所以这里结束不了任何在干活的进程。装载时按
        // RunAtLoad 就会拉起一个实例，手动打开的这个随后交班给它（见 AppMain）
        _ = env.launchctl(["bootout", "\(env.domain)/\(label)"])
        _ = env.launchctl(["bootstrap", env.domain, env.plistURL.path])
    }

    private static func uninstall(in env: Environment) {
        try? FileManager.default.removeItem(at: env.plistURL)
        // launchd 管着的就是自己时不卸载（卸载会把自己结束掉）：配置删了，下次登录就不会再
        // 拉起，这一轮点「退出」本来也不会被拉起
        if !env.isLaunchdInstance {
            _ = env.launchctl(["bootout", "\(env.domain)/\(label)"])
        }
    }

    @discardableResult
    private static func runLaunchctl(_ arguments: [String]) -> Int32 {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        task.arguments = arguments
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
        } catch {
            AppLogger.shared.warning("无法执行 launchctl \(arguments.first ?? "")：\(error.localizedDescription)") // i18n-ignore
            return -1
        }
        task.waitUntilExit()
        return task.terminationStatus
    }
}
