import XCTest

/// 推送账号页的交互验收。只允许 8130 内存夹具，真实服务器不会被写入。
final class SettingsRedesignUITests: XCTestCase {
    private var probe: SettingsTestAPI!
    @MainActor private lazy var app = XCUIApplication()

    override func setUpWithError() throws {
        let env = ProcessInfo.processInfo.environment
        guard env["MC_TEST_SETTINGS_FIXTURE"] == "1", env["MC_TEST_SERVER"] == "http://127.0.0.1:8130",
              let password = env["MC_TEST_PASSWORD"] else { throw XCTSkip("需要本地设置夹具") }
        continueAfterFailure = false
        probe = try SettingsTestAPI(server: "http://127.0.0.1:8130", username: "admin", password: password)
        try reset()
    }

    private func reset(_ mode: String = "connected") throws {
        try probe.request("POST", "/e2e/settings/reset", body: ["mode": mode])
    }

    @MainActor private func launch(_ route: String, largeText: Bool = false) {
        app.launchArguments = ["--ui-testing", "-mcServer", "http://127.0.0.1:8130", "-mcUser", "admin",
                               "-mcPass", ProcessInfo.processInfo.environment["MC_TEST_PASSWORD"]!, "-mcRoute", route]
        if largeText { app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"] }
        app.launch()
    }

    @MainActor private func tap(_ element: XCUIElement) {
        _ = element.waitForExistence(timeout: 10)
        for _ in 0..<7 {
            let tab = app.tabBars.firstMatch
            if element.exists, element.isHittable, !tab.exists || !tab.isHittable || !element.frame.intersects(tab.frame) { break }
            app.swipeUp(velocity: .slow)
        }
        XCTAssertTrue(element.exists && element.isHittable, "应能点按：\(element)")
        element.tap()
    }

    @MainActor private func toggle(_ id: String) {
        let row = app.switches[id]
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        tap(row.switches.firstMatch.exists ? row.switches.firstMatch : row)
    }

    @MainActor private func snapshot(_ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }

    private func wait(_ condition: () throws -> Bool) rethrows {
        for _ in 0..<40 {
            if try condition() { return }
            Thread.sleep(forTimeInterval: 0.2)
        }
        XCTAssertTrue(try condition())
    }

    private var writes: [[String: Any]] { (try? probe.getObject("/e2e/settings/state"))?["writes"] as? [[String: Any]] ?? [] }

    @MainActor func testCloudConnectionDetailsAndDisconnectCancel() throws {
        launch("/settings/cloud")
        tap(app.buttons["cloud-connected"])
        XCTAssertTrue(app.staticTexts["已授予权限"].waitForExistence(timeout: 5))
        snapshot("Cloud-连接详情")
        tap(app.buttons["sheet-close"])
        toggle("cloud-report-stats")
        try wait { try probe.getObject("/cloud")["report_stats"] as? Bool == false }
        tap(app.buttons["cloud-actions"])
        tap(app.buttons["cloud-disconnect"])
        XCTAssertTrue(app.alerts.firstMatch.waitForExistence(timeout: 5))
        tap(app.alerts.buttons["取消"])
        XCTAssertEqual(try probe.getObject("/cloud")["state"] as? String, "connected")
        XCTAssertFalse(writes.contains { $0["path"] as? String == "/cloud/disconnect" })
        snapshot("Cloud-连接状态")
    }

    @MainActor func testCloudConnectFailureKeepsDraft() throws {
        try reset("cloud-failure")
        launch("/settings/cloud")
        tap(app.buttons["cloud-connect"])
        let field = app.textFields["cloud-instance-name"]
        tap(field)
        field.typeText("客厅服务器")
        tap(app.buttons["cloud-connect-continue"])
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS '验收：暂时无法连接云端'")).firstMatch.waitForExistence(timeout: 10))
        XCTAssertEqual(field.value as? String, "客厅服务器")
        snapshot("Cloud-失败保留草稿")
        tap(app.buttons["sheet-close"])
        tap(app.alerts.buttons["放弃"])
        XCTAssertTrue(app.buttons["cloud-connect"].waitForExistence(timeout: 5))
    }

}
