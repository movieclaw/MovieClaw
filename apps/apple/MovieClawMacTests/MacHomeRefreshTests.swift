import AppKit
import Foundation
import SwiftUI
import Testing
@testable import MovieClaw

/// 首页刷新不做多余的事（#1465）：文字表是二进制、菜单弹出时才取文字、鼠标进出卡片不重算首页
struct MacHomeRefreshTests {
    private final class Counter { var value = 0; var ids: [Int] = [] }

    private func host(_ view: some View) -> NSWindow {
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 600, height: 400), styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: view)
        window.contentView?.layoutSubtreeIfNeeded()
        window.orderBack(nil)
        return window
    }

    @Test(arguments: ["zh-Hans", "zh-Hant", "en", "de", "es"])
    func stringTablesAreBinary(language: String) throws {
        let url = try #require(Bundle.main.url(forResource: "Localizable", withExtension: "strings", subdirectory: nil, localization: language))
        #expect(try Data(contentsOf: url).starts(with: Data("bplist".utf8)))
    }

    @Test func cardsDoNotBuildTheirMenuUntilItOpens() async throws {
        let built = Counter()
        let menu = { built.value += 1; return [MacCardAction(title: "播放", symbol: "play.fill") {}] }
        let window = host(HStack {
            MacPosterCard(title: "海报", subtitle: nil, imageURL: nil, menu: menu) {}
            MacLandscapeCard(title: "剧照", subtitle: nil, imageURL: nil, menu: menu) {}
        })
        defer { window.close() }
        try await Task.sleep(for: .milliseconds(200))
        #expect(built.value == 0)
    }

    private struct Home: View {
        let hover: MacStageHover
        let bodies: Counter
        var page = MacScrollActivity()
        var body: some View {
            bodies.value += 1
            return Color.clear.background { MacStageHoverDwell(hover: hover, page: page) { bodies.ids.append($0) } }
        }
    }

    @Test func hoverSettlesOnTheLastCardWithoutRefreshingHome() async throws {
        let hover = MacStageHover(), bodies = Counter()
        let window = host(Home(hover: hover, bodies: bodies))
        defer { window.close() }
        try await Task.sleep(for: .milliseconds(100))
        let before = bodies.value
        #expect(before > 0)
        // 一路划过三张，停在最后一张
        for id in 1 ... 3 {
            hover.id = id
            try await Task.sleep(for: .milliseconds(50))
        }
        try await Task.sleep(for: .milliseconds(600))
        #expect(bodies.ids == [3])
        #expect(bodies.value == before)
    }

    @Test func hoverWaitsWhileScrolling() async throws {
        let hover = MacStageHover(), bodies = Counter()
        hover.shelfScrolling = true
        let window = host(Home(hover: hover, bodies: bodies))
        defer { window.close() }
        hover.id = 7
        try await Task.sleep(for: .milliseconds(600))
        #expect(bodies.ids.isEmpty)
        // 滚动停下、指针还在卡上：重新计时后照常换
        hover.shelfScrolling = false
        try await Task.sleep(for: .milliseconds(600))
        #expect(bodies.ids == [7])

        let paused = Counter(), page = MacScrollActivity()
        page.active = true
        let other = host(Home(hover: hover, bodies: paused, page: page))
        defer { other.close() }
        try await Task.sleep(for: .milliseconds(600))
        #expect(paused.ids.isEmpty)
    }
}
