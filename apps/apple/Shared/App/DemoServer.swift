import Foundation

/// 演示模式：不用自己部署服务器，直接进官方演示站体验整个 App。
///
/// 演示站（`feat/demo` 分支，docs/design/demo-site.md）只有开放授权的影片与图片，公开账号只读、每天还原。
/// 账号密码由演示站的 `/auth/bootstrap` 公布，App 不内置；登录走普通的设备登录，进去之后与连自己的服务器完全一样。
nonisolated enum DemoServer {
    static let address: ServerAddress = {
        #if DEBUG
        // 开发期对着本地的演示站跑（-mcDemoServer http://127.0.0.1:3000）
        if let raw = UserDefaults.standard.string(forKey: "mcDemoServer"), let local = try? ServerAddress(parsing: raw) { return local }
        #endif
        return ServerAddress(origin: URL(string: "https://demo.movieclaw.io")!)
    }()

    struct Bootstrap: Decodable, Sendable {
        struct Demo: Decodable, Sendable { var accounts: [Account] }
        struct Account: Decodable, Sendable {
            var username: String
            var password: String
        }

        /// 只有演示站返回
        var demo: Demo?
    }

    struct Unavailable: LocalizedError {
        var errorDescription: String? { String(localized: .authDemoUnavailable) }
    }
}
