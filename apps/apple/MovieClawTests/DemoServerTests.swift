import Foundation
import Testing
@testable import MovieClaw

/// 演示模式：从演示站的 `/auth/bootstrap` 取公开账号
struct DemoServerTests {
    @Test func readsPublishedAccount() throws {
        let json = #"{"initialized": true, "demo": {"notice": "n", "accounts": [{"username": "admin", "password": "p", "label": "超级管理员", "description": "d"}, {"username": "kids", "password": "p", "label": "小朋友", "description": "d"}]}}"#
        let account = try JSONDecoder().decode(DemoServer.Bootstrap.self, from: Data(json.utf8)).demo?.accounts.first
        #expect(account?.username == "admin")
    }

    /// 普通服务器没有 `demo`
    @Test func ordinaryServerHasNoDemo() throws {
        #expect(try JSONDecoder().decode(DemoServer.Bootstrap.self, from: Data(#"{"initialized": true}"#.utf8)).demo == nil)
    }

    @Test func pointsAtOfficialSite() {
        #expect(DemoServer.address.origin.absoluteString == "https://demo.movieclaw.io")
    }
}
