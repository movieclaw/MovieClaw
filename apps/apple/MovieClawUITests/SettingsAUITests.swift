import XCTest

/// 设置端到端验收：设置首页、个人信息、扫码批准、设备。
///
/// 依赖一台真实运行的 MovieClaw，账号经环境变量传入（scripts/test.sh 已转发）：
/// MC_TEST_SERVER / MC_TEST_USERNAME / MC_TEST_PASSWORD；未提供密码时整组跳过——仓库开源，不写任何真实密码。
///
/// 安全约束（测试服务器是用户正在用的正式实例）：
/// - 绝不点：修改密码、清空观看记录的确认、别人的设备令牌与接入请求；
/// - 可逆写操作动手前经接口记下原值，`tearDown` 一律经接口按原值写回（界面改回之外的第二道保险）；
/// - 自建数据只用 `ios-test-` 前缀，`tearDown` 兜底清理同前缀的残留；
/// - 每次点击前断言目标存在、可点且不被底部标签栏遮挡（`tapSafely`），否则用例失败——绝不按坐标盲点。
final class SettingsAUITests: XCTestCase {
    private var env: [String: String] { ProcessInfo.processInfo.environment }
    private var server: String { env["MC_TEST_SERVER"] ?? "http://localhost:3000" }
    private var username: String { env["MC_TEST_USERNAME"] ?? "admin" }
    private var password: String? { env["MC_TEST_PASSWORD"].flatMap { $0.isEmpty ? nil : $0 } }

    private var probe: SettingsTestAPI?
    /// 用例开始时记下的原值（tearDown 写回）
    private var restorers: [(String, () throws -> Void)] = []

    override func tearDownWithError() throws {
        for (name, restore) in restorers.reversed() {
            do { try restore() } catch { XCTFail("恢复「\(name)」失败：\(error)") }
        }
        restorers = []
        // 兜底清理自建数据（只动 ios-test- 前缀）
        if let probe {
            for device in (try? probe.getArray("/auth/devices")) ?? [] {
                if let name = device["name"] as? String, name.hasPrefix("ios-test-"), let id = device["id"] as? String {
                    _ = try? probe.request("DELETE", "/auth/devices/\(id)")
                }
            }
        }
    }

    // MARK: 工具

    @MainActor
    private func launch(route: String, extra: [String] = []) throws -> XCUIApplication {
        guard let password else { throw XCTSkip("未提供 MC_TEST_PASSWORD，跳过联调用例") }
        continueAfterFailure = false
        if probe == nil { probe = try SettingsTestAPI(server: server, username: username, password: password) }
        let app = XCUIApplication()
        app.launchArguments = ["--ui-testing", "-mcServer", server, "-mcUser", username, "-mcPass", password, "-mcRoute", route] + extra
        app.launch()
        return app
    }

    @MainActor
    private func snapshot(_ name: String) {
        let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }

    /// 把元素滚进可视区（避开底部标签栏）后返回。列表是懒加载的：还没出现的行先往下翻着找
    @MainActor
    private func reveal(_ app: XCUIApplication, _ element: XCUIElement, timeout: TimeInterval = 20, maxSwipes: Int = 10) -> XCUIElement {
        if !element.waitForExistence(timeout: timeout) {
            // 先往回翻到顶（元素可能在当前视口上方），再往下找
            var tries = 0
            while !element.exists, tries < 4 {
                app.swipeDown(velocity: .fast)
                tries += 1
            }
            tries = 0
            while !element.exists, tries < maxSwipes {
                app.swipeUp(velocity: .slow)
                tries += 1
            }
        }
        XCTAssertTrue(element.exists, "应出现：\(element)")
        var swipes = 0
        while swipes < maxSwipes, element.exists, !isUnobscured(app, element) {
            let keyboard = app.keyboards.firstMatch
            let tabTop = app.tabBars.firstMatch.exists ? app.tabBars.firstMatch.frame.minY : app.frame.maxY
            if keyboard.exists, element.frame.intersects(keyboard.frame) {
                // 键盘挡住了：往下拖一下列表收起键盘（列表设置了滚动即收键盘）
                app.swipeDown(velocity: .slow)
            } else if element.frame.maxY > tabTop - 8 || element.frame.minY > app.frame.maxY {
                app.swipeUp(velocity: .slow)
            } else {
                app.swipeDown(velocity: .slow)
            }
            swipes += 1
        }
        return element
    }

    /// 元素可点，且不与底部标签栏、键盘重叠
    @MainActor
    private func isUnobscured(_ app: XCUIApplication, _ element: XCUIElement) -> Bool {
        guard element.exists, element.isHittable else { return false }
        let tabBar = app.tabBars.firstMatch
        if tabBar.exists, tabBar.isHittable, element.frame.intersects(tabBar.frame) { return false }
        let keyboard = app.keyboards.firstMatch
        if keyboard.exists, element.frame.intersects(keyboard.frame) { return false }
        return true
    }

    /// 安全点击：必须存在、可点、不被遮挡，否则用例失败（绝不按坐标盲点）
    @MainActor
    private func tapSafely(_ app: XCUIApplication, _ element: XCUIElement, _ what: String) {
        let target = reveal(app, element)
        guard isUnobscured(app, target) else {
            XCTFail("「\(what)」不可点或被遮挡，停止操作")
            return
        }
        target.tap()
    }

    @MainActor
    private func cancelAlert(_ app: XCUIApplication) {
        let alert = app.alerts.firstMatch
        XCTAssertTrue(alert.waitForExistence(timeout: 10), "应弹出确认框")
        alert.buttons["取消"].tap()
        XCTAssertTrue(alert.waitForNonExistence(timeout: 5))
    }

    @MainActor
    func testSettingsIndexUsesSingleLineRows() throws {
        let app = try launch(route: "/my")
        XCTAssertTrue(app.buttons["open-scanner"].waitForExistence(timeout: 15))
        XCTAssertFalse(app.buttons["open-search"].exists, "我的页只保留扫码")
        snapshot("我的-Logo与扫码")
        tapSafely(app, app.buttons["more-tab-settings"], "设置")
        for kept in ["settings-devices", "settings-notifications", "app-language-settings"] {
            XCTAssertTrue(app.buttons[kept].waitForExistence(timeout: 10), "设置里应有 \(kept)")
        }
        let sections = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'settings-'"))
        XCTAssertEqual(sections.count, 3, "设置只有设备、通知与关于")
        snapshot("设置-入口")
    }

    // MARK: 个人信息

    @MainActor
    func testProfileNicknameRoundTripAndGuards() throws {
        let app = try launch(route: "/settings/profile")
        guard let probe else { return }
        let original = try probe.getObject("/auth/me")["nickname"] as? String ?? username
        restorers.append(("昵称", { _ = try probe.request("PUT", "/auth/profile", body: ["nickname": original]) }))

        // 改昵称 → 校验 → 改回
        let temp = "ios-test-\(Int(Date().timeIntervalSince1970) % 100000)"
        tapSafely(app, app.buttons["profile-nickname-edit"], "编辑昵称")
        let field = app.textFields["profile-nickname-field"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.clearAndType(temp)
        tapSafely(app, app.buttons["profile-nickname-save"], "保存昵称")
        XCTAssertTrue(waitUntil(15) { (try? probe.getObject("/auth/me"))?["nickname"] as? String == temp }, "接口昵称应更新为 \(temp)")
        XCTAssertTrue(app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", temp)).firstMatch.waitForExistence(timeout: 10), "界面应显示新昵称")
        snapshot("个人信息-改昵称")

        tapSafely(app, app.buttons["profile-nickname-edit"], "编辑昵称")
        field.tap()
        field.clearAndType(original)
        tapSafely(app, app.buttons["profile-nickname-save"], "保存昵称")
        XCTAssertTrue(waitUntil(15) { (try? probe.getObject("/auth/me"))?["nickname"] as? String == original }, "接口昵称应改回 \(original)")

        // 修改密码：未填全时按钮禁用（不提交）
        tapSafely(app, app.buttons["profile-password-edit"], "修改密码")
        let change = app.buttons["profile-change-password"]
        XCTAssertFalse(change.isEnabled, "未填全三项时修改密码应禁用")
        tapSafely(app, app.buttons["sheet-close"], "关闭密码编辑")

        // 清空全部观看记录：只到确认框，点取消
        tapSafely(app, app.buttons["profile-actions"], "个人信息操作")
        tapSafely(app, app.buttons["profile-clear-history"], "清空观看记录")
        XCTAssertTrue(app.alerts.firstMatch.waitForExistence(timeout: 10) && app.alerts.firstMatch.label.contains("清空全部观看记录"))
        cancelAlert(app)
        snapshot("个人信息-清空记录已取消")
    }

    // MARK: 设备

    /// 「我的」页右上角扫码 → 独立批准页 → 批准 → 设备拿到的令牌就是批准者本人的。
    /// 模拟器没有相机：用 -mcScanResult 注入「扫到的二维码」（电视上那张码的内容），其余全是真实路径。
    @MainActor
    func testScanQRCodeApprovesAppleTV() throws {
        guard let password else { throw XCTSkip("未提供 MC_TEST_PASSWORD，跳过联调用例") }
        let pairing = try SettingsTestAPI(server: server, username: username, password: password)
        guard let grant = try pairing.request("POST", "/auth/device/authorize", body: [
            "client_type": "tvos", "client_name": "ios-test 客厅 Apple TV", "platform": "tvOS 26.0",
        ]) as? [String: Any],
            let userCode = grant["user_code"] as? String, let deviceCode = grant["device_code"] as? String,
            let qr = grant["verification_uri_complete"] as? String
        else { return XCTFail("发起配对失败") }

        let app = try launch(route: "/my", extra: ["-mcScanResult", qr])
        XCTAssertTrue(app.buttons["open-scanner"].waitForExistence(timeout: 20), "「我的」页右上角应有扫码按钮")
        XCTAssertFalse(app.buttons["open-search"].exists, "我的页只保留扫码")
        snapshot("我的-扫码入口")
        tapSafely(app, app.buttons["open-scanner"], "「我的」页的扫码按钮")
        let approve = app.buttons["device-approve-\(userCode)"]
        XCTAssertTrue(approve.waitForExistence(timeout: 20), "扫到后应进入批准页并显示这条请求")
        XCTAssertTrue(app.staticTexts["ios-test 客厅 Apple TV"].exists)
        snapshot("批准页-审批卡")
        approve.tap()
        XCTAssertTrue(app.otherElements["device-approval-result"].waitForExistence(timeout: 15), "批准后应显示结果页")
        snapshot("批准页-已批准")

        guard let token = try pairing.request("POST", "/auth/device/token", body: ["device_code": deviceCode]) as? [String: Any],
              let value = token["token"] as? String
        else { return XCTFail("批准后设备应拿到令牌") }
        // 用这枚令牌问「我是谁」：就是批准者本人；问完注销，不留测试设备
        try revoke(token: value, expectUser: username)
        app.buttons["device-approval-done"].tap()
    }

    /// 用设备令牌确认身份后注销它
    private func revoke(token: String, expectUser: String) throws {
        func call(_ method: String, _ path: String) throws -> [String: Any] {
            var request = URLRequest(url: URL(string: server)!.appending(path: "api/v1\(path)"))
            request.httpMethod = method
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            let semaphore = DispatchSemaphore(value: 0)
            var body: Data?
            URLSession.shared.dataTask(with: request) { data, _, _ in body = data; semaphore.signal() }.resume()
            semaphore.wait()
            return (body.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]) ?? [:]
        }
        let me = try call("GET", "/auth/me")
        XCTAssertEqual((me["data"] as? [String: Any])?["username"] as? String, expectUser, "令牌应属于批准者")
        _ = try call("DELETE", "/auth/devices/current")
    }

    /// 分类页 → 长列表搜索 → 详情 → 返回；从概览切换分类，右上角保留清理入口。
    @MainActor
    func testDeviceCategoriesSearchAndNavigation() throws {
        let app = try launch(route: "/settings/devices")
        guard let probe else { return }
        guard server.contains("127.0.0.1"), try probe.getArray("/auth/devices").contains(where: { ($0["name"] as? String) == "device-fixture-offline-cli" }) else {
            throw XCTSkip("需要独立的设备验收数据")
        }
        tapSafely(app, app.buttons["devices-all-browser"], "浏览器分类")
        XCTAssertTrue(app.buttons["devices-cleanup-entry"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.buttons["devices-list-category"].exists)
        XCTAssertFalse(app.buttons["devices-list-done"].exists, "层级浏览不应使用完成来返回")
        let search = app.searchFields.firstMatch
        tapSafely(app, search, "设备搜索")
        search.typeText("browser-079")
        let target = app.buttons["device-row-device-fixture-browser-079"]
        tapSafely(app, target, "搜索远端列表记录")
        XCTAssertTrue(app.navigationBars["设备详情"].waitForExistence(timeout: 5))
        snapshot("设备-搜索后的详情")
        app.navigationBars.buttons.firstMatch.tap()
        XCTAssertTrue(target.waitForExistence(timeout: 5), "返回后保留搜索结果")
        snapshot("设备-搜索结果")
        if app.buttons["取消"].exists { app.buttons["取消"].tap() }
        else if app.buttons["关闭"].exists { app.buttons["关闭"].tap() }
        app.navigationBars.buttons.firstMatch.tap()
        tapSafely(app, app.buttons["devices-all-player"], "播放器分类")
        XCTAssertTrue(app.staticTexts["暂无播放器设备"].waitForExistence(timeout: 5), app.debugDescription)
        snapshot("设备-空分类")
        XCTAssertTrue(app.buttons["devices-cleanup-entry"].exists)
        app.navigationBars.buttons.firstMatch.tap()
        tapSafely(app, app.buttons["devices-all-paired"], "命令行分类")
        XCTAssertTrue(app.buttons["device-row-device-fixture-offline-cli"].waitForExistence(timeout: 5))
        let searchAgain = app.searchFields.firstMatch
        tapSafely(app, searchAgain, "搜索不存在的设备")
        searchAgain.typeText("does-not-exist")
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "does-not-exist")).firstMatch.waitForExistence(timeout: 5), app.debugDescription)
        snapshot("设备-搜索无结果")
    }

    @MainActor
    func testDeviceSettingsAccessibilityTextAndApprovalInput() throws {
        let app = try launch(route: "/settings/devices", extra: ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"])
        guard let probe else { return }
        guard server.contains("127.0.0.1"), try probe.getArray("/auth/devices").contains(where: { ($0["name"] as? String) == "device-fixture-offline-cli" }) else {
            throw XCTSkip("需要独立的设备验收数据")
        }
        tapSafely(app, app.buttons["devices-all-paired"], "大字体下进入分类")
        tapSafely(app, app.buttons["devices-cleanup-entry"], "大字体下打开清理")
        XCTAssertTrue(app.buttons["devices-cleanup-days"].waitForExistence(timeout: 5), "大字体下时间选择应使用菜单")
        tapSafely(app, app.buttons["devices-cleanup-days"], "大字体下选择清理时间")
        tapSafely(app, app.buttons["90 天"], "选择 90 天")
        snapshot("设备-大字体清理")
        tapSafely(app, app.buttons["sheet-cancel"], "关闭大字体清理")
        tapSafely(app, app.buttons["device-row-device-fixture-offline-cli"], "大字体下进入详情")
        snapshot("设备-大字体详情")
        app.navigationBars.buttons.firstMatch.tap()
        app.navigationBars.buttons.firstMatch.tap()
        tapSafely(app, app.buttons["devices-approve-entry"], "大字体下批准设备")
        let code = app.textFields["pairing-code"]
        tapSafely(app, code, "输入配对码")
        code.typeText("BAD\n")
        XCTAssertTrue(app.staticTexts["device-approval-error"].waitForExistence(timeout: 5))
        snapshot("设备-大字体配对校验")
        tapSafely(app, app.buttons["device-approval-close"], "关闭批准流程")
        XCTAssertTrue(app.navigationBars["设备"].waitForExistence(timeout: 5))
    }

    private func waitUntil(_ timeout: TimeInterval, _ condition: () -> Bool) -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if condition() { return true }
            Thread.sleep(forTimeInterval: 0.8)
        }
        return condition()
    }
}

// MARK: - 接口探针（测试进程自己的会话，只用于记原值、核对与写回）

final class SettingsTestAPI {
    private let base: URL
    private let session: URLSession
    /// 登录拿到的会话 Cookie（自己带，不与 App / 其它用例共享 Cookie 存储）
    private var cookies: [HTTPCookie] = []

    init(server: String, username: String, password: String) throws {
        base = URL(string: server)!.appending(path: "api/v1")
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.httpCookieStorage = nil
        session = URLSession(configuration: config)
        _ = try request("POST", "/auth/login", body: ["username": username, "password": password, "remember": false])
    }

    @discardableResult
    func request(_ method: String, _ path: String, body: [String: Any]? = nil) throws -> Any? {
        var request = URLRequest(url: base.appending(path: String(path.dropFirst())))
        request.httpMethod = method
        if !cookies.isEmpty {
            request.setValue(cookies.map { "\($0.name)=\($0.value)" }.joined(separator: "; "), forHTTPHeaderField: "Cookie")
        }
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let semaphore = DispatchSemaphore(value: 0)
        var result: (Data?, URLResponse?, Error?)
        session.dataTask(with: request) { data, response, error in
            result = (data, response, error)
            semaphore.signal()
        }.resume()
        semaphore.wait()
        if let error = result.2 { throw error }
        let http = result.1 as? HTTPURLResponse
        let status = http?.statusCode ?? 0
        if let http, let url = http.url, let fields = http.allHeaderFields as? [String: String] {
            let fresh = HTTPCookie.cookies(withResponseHeaderFields: fields, for: url)
            for cookie in fresh {
                cookies.removeAll { $0.name == cookie.name }
                cookies.append(cookie)
            }
        }
        let json = result.0.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
        guard (200 ..< 300).contains(status) else {
            throw NSError(domain: "SettingsTestAPI", code: status, userInfo: [NSLocalizedDescriptionKey: "\(method) \(path) → \(status) \(json?["message"] ?? "")"])
        }
        return json?["data"]
    }

    func getObject(_ path: String) throws -> [String: Any] {
        try request("GET", path) as? [String: Any] ?? [:]
    }

    func getArray(_ path: String) throws -> [[String: Any]] {
        try request("GET", path) as? [[String: Any]] ?? []
    }
}

private extension XCUIElement {
    func clearAndType(_ text: String) {
        // 光标放到末尾再删（输入框右对齐，点中心会把光标落在文字前面）
        coordinate(withNormalizedOffset: CGVector(dx: 0.97, dy: 0.5)).tap()
        if let current = value as? String, !current.isEmpty, current != placeholderValue {
            typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count + 2))
        }
        typeText(text)
    }

    func waitForSelected(timeout: TimeInterval) -> Bool {
        let predicate = NSPredicate(format: "isSelected == true")
        return XCTWaiter().wait(for: [XCTNSPredicateExpectation(predicate: predicate, object: self)], timeout: timeout) == .completed
    }
}
