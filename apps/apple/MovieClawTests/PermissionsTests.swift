import Foundation
import Testing
@testable import MovieClaw

/// 媒体库版 App 的能力判断：助手要管理员 + 新服务器；旧服务器没有这个字段，一律按不支持
@MainActor
struct PermissionsTests {
    private func permissions(role: String, libraryAssistant: Bool?) throws -> Permissions {
        var capabilities: [String: Any] = ["allow_video_download": true]
        if let libraryAssistant { capabilities["library_assistant"] = libraryAssistant }
        let json: [String: Any] = ["username": "u", "nickname": "U", "role": role, "capabilities": capabilities]
        return Permissions(session: try JSONDecoder().decode(API.SessionView.self, from: JSONSerialization.data(withJSONObject: json)))
    }

    @Test func assistantNeedsAdminAndNewServer() throws {
        #expect(try permissions(role: "admin", libraryAssistant: true).canUseAssistant)
        #expect(try !permissions(role: "member", libraryAssistant: true).canUseAssistant)
        let old = try permissions(role: "admin", libraryAssistant: nil)
        #expect(!old.canUseAssistant)
        #expect(!old.serverSupportsLibraryApp, "旧服务器换成升级提示")
        #expect(old.canManageLibraries, "媒体库照常可用")
    }
}

/// 网页独有的页面在 App 里打不开：链接一律不认，不留空壳页面
@MainActor
struct LibraryOnlyRoutesTests {
    @Test func rootOpensLibrary() {
        #expect(AppRoute(webPath: "/") == .libraryHome)
    }

    @Test(arguments: [
        "/subscriptions", "/subscriptions/9", "/search?q=x", "/search?tab=torrents&q=x", "/media/tv/1/torrents/x/y",
        "/settings/sites", "/settings/downloaders", "/settings/rules", "/settings/llm", "/settings/members", "/settings/app", "/notices",
        "/discover/movie/collections/douban/hot",
    ])
    func webOnlyPagesAreIgnored(_ path: String) {
        switch AppRoute(webPath: path) {
        case nil, .mediaDetail: break
        case let route?: Issue.record("不该打开：\(path) → \(route)")
        }
    }

    @Test func keptPagesStillOpen() {
        #expect(AppRoute(webPath: "/search?tab=library&q=x") == .search(query: "x"))
        #expect(AppRoute(webPath: "/settings/devices") == .settingsSection(.devices))
        #expect(AppRoute(webPath: "/settings/notifications") == .settingsSection(.notifications))
        #expect(AppRoute(webPath: "/activity") == .activity(view: nil))
        #expect(AppRoute(webPath: "/s/abc") == .share(slug: "abc"))
        #expect(AppRoute(webPath: "/media/tv/42") == .mediaDetail(titleRef: "tmdb:tv:42"))
    }
}
