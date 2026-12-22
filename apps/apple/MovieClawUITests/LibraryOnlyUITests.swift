import XCTest

/// 整个 App 走一遍：登录 → 媒体库 → 播放 → 搜索 → 发现 → 活动 → 助手 → 设置与通知。
/// 每一屏都核对：保留的功能能用；订阅、找片源、服务器管理的字样一处都没有。
///
/// 只对着隔离的测试服务器跑（会真的播放、发 AI 消息）：
/// - MC_TEST_LIBRARY_ONLY=1，MC_TEST_SERVER / MC_TEST_USERNAME / MC_TEST_PASSWORD；库 1 里要有「星河」系列电影，库 2 有剧集；
///   《星河二号》（条目 3）的文件来源写成订阅投递，《星河一号》有一个「洗版替换」下来的回收站文件，《雨夜车站》有两个版本；
/// - MC_TEST_OLD_SERVER：还不支持媒体库版 App 的旧服务器（同一套账号），没给就跳过升级提示的用例；
/// - MC_TEST_DEMO_SERVER：演示站地址；MC_TEST_DEMO_STUB：本地演示站替身（演示模式用例，需要本机没有登录中的账号）；
/// - MC_SHOT_DIR：截图同时落盘到这个目录。
final class LibraryOnlyUITests: XCTestCase {
    private var env: [String: String] { ProcessInfo.processInfo.environment }

    private static let forbidden = ["订阅", "洗版", "种子", "做种", "刷流", "下载器", "站点", "搜索资源", "找资源", "补缺集", "待处理事项", "换种", "投递", "下载任务", "规则组", "qBittorrent"]

    override func setUpWithError() throws {
        try XCTSkipUnless(env["MC_TEST_LIBRARY_ONLY"] == "1", "只在隔离的测试服务器上跑")
        continueAfterFailure = true
    }

    @MainActor
    private func launch(route: String? = nil, server: String? = nil) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["--ui-testing", "-AppleLanguages", "(zh-Hans)", "-mcServer", server ?? env["MC_TEST_SERVER"] ?? "",
                               "-mcUser", env["MC_TEST_USERNAME"] ?? "admin", "-mcPass", env["MC_TEST_PASSWORD"] ?? ""]
        if let route { app.launchArguments += ["-mcRoute", route] }
        app.launch()
        return app
    }

    /// 截图并核对这一屏没有不该出现的字样
    @MainActor
    private func check(_ app: XCUIApplication, _ name: String) {
        let shot = XCUIScreen.main.screenshot()
        let attachment = XCTAttachment(screenshot: shot)
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
        if let dir = env["MC_SHOT_DIR"], !dir.isEmpty {
            try? shot.pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
        }
        let predicate = NSCompoundPredicate(orPredicateWithSubpredicates: Self.forbidden.map { NSPredicate(format: "label CONTAINS %@", $0) })
        let hits = app.descendants(matching: .any).matching(predicate)
        XCTAssertEqual(hits.count, 0, "「\(name)」出现了不该有的字样：\(hits.firstMatch.exists ? hits.firstMatch.label : "")")
    }

    @MainActor
    private func element(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    // MARK: 用例

    /// 冷启动落在媒体库；标签只有媒体库、发现、活动、我的
    @MainActor
    func testTabsAndHome() {
        let app = launch()
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'library-card-'")).firstMatch.waitForExistence(timeout: 30), "冷启动应落在媒体库")
        // iPad 的标签在侧边栏里，由 check 核对字样
        if UIDevice.current.userInterfaceIdiom == .phone {
            XCTAssertEqual(app.tabBars.firstMatch.buttons.count, 4, "标签应是媒体库、发现、活动、我的")
        }
        check(app, "01-媒体库首页")
    }

    /// 影片详情：菜单里只有媒体库自己的操作；能播起来
    @MainActor
    func testItemDetailAndPlayback() {
        let app = launch(route: "/library/1/item/3")
        XCTAssertTrue(app.staticTexts["item-title"].waitForExistence(timeout: 20))
        check(app, "02-影片详情")
        app.buttons["item-actions"].tap()
        XCTAssertTrue(app.buttons["item-manage"].waitForExistence(timeout: 5))
        check(app, "03-影片菜单")
        app.buttons["item-manage"].tap()
        XCTAssertTrue(app.buttons["修正识别"].waitForExistence(timeout: 5))
        check(app, "04-管理菜单")
        app.terminate()

        let player = launch(route: "/library/1/item/3")
        let play = player.buttons["item-play"]
        XCTAssertTrue(play.waitForExistence(timeout: 20))
        play.tap()
        XCTAssertTrue(element(player, "player-screen").waitForExistence(timeout: 20), "点播放应进入播放器")
        sleep(12)
        XCTAssertFalse(element(player, "player-error").exists, "播放不该出错")
        XCTAssertFalse(element(player, "player-busy").exists, "应该已经播起来")
        check(player, "05-播放中")
    }

    /// 经订阅下载来的影片：文件信息、删除确认、回收站、重复文件里都不提它是怎么下载来的
    @MainActor
    func testDownloadedFilesShowNoDownloadHistory() {
        let app = launch(route: "/library/1/item/3")
        XCTAssertTrue(app.staticTexts["item-title"].waitForExistence(timeout: 20))
        let row = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'file-row-'")).firstMatch
        for _ in 0 ..< 8 where !(row.exists && row.isHittable && row.frame.maxY < app.frame.height * 0.7) { app.swipeUp(velocity: .slow) }
        row.tap()
        XCTAssertTrue(app.staticTexts["保存目录"].waitForExistence(timeout: 5), "应展开文件信息")
        app.swipeUp(velocity: .slow)
        check(app, "40-文件信息")
        app.terminate()

        let deletion = launch(route: "/library/1/item/3")
        XCTAssertTrue(deletion.buttons["item-actions"].waitForExistence(timeout: 20))
        deletion.buttons["item-actions"].tap()
        deletion.buttons["从媒体库删除"].tap()
        XCTAssertTrue(deletion.navigationBars.firstMatch.waitForExistence(timeout: 5))
        sleep(2)
        check(deletion, "41-删除确认")
        deletion.terminate()

        let manage = launch(route: "/library/manage")
        XCTAssertTrue(manage.buttons["manage-tab-recycle"].waitForExistence(timeout: 20))
        manage.buttons["manage-tab-recycle"].tap()
        XCTAssertTrue(manage.staticTexts.matching(NSPredicate(format: "label CONTAINS '版本替换'")).firstMatch.waitForExistence(timeout: 10), "回收站写「版本替换」")
        check(manage, "42-回收站")
        manage.buttons["manage-tab-duplicates"].tap()
        XCTAssertTrue(element(manage, "dup-summary").waitForExistence(timeout: 10))
        sleep(1)
        check(manage, "43-重复文件")
    }

    /// 剧集：分集与播出日历只看播出时间和有没有
    @MainActor
    func testEpisodesAndAirCalendar() {
        let app = launch(route: "/library/2/item/2")
        XCTAssertTrue(element(app, "season-episodes").waitForExistence(timeout: 20))
        check(app, "06-剧集详情")
        let card = app.buttons["air-schedule-summary"]
        for _ in 0 ..< 5 where !(card.exists && card.isHittable) { app.swipeUp(velocity: .slow) }
        XCTAssertTrue(card.exists, "在播剧应有播出日历")
        card.tap()
        XCTAssertTrue(element(app, "air-schedule-sheet").waitForExistence(timeout: 5))
        check(app, "07-播出日历")
    }

    /// 系列合集：缺的那部点开是影片资料
    @MainActor
    func testSeriesCollectionMissingFilm() {
        let app = launch(route: "/library/1/c/3")
        XCTAssertTrue(app.staticTexts["星河二号"].firstMatch.waitForExistence(timeout: 20) || app.buttons.matching(NSPredicate(format: "label CONTAINS '星河二号'")).firstMatch.exists)
        check(app, "08-系列合集")
        let missing = app.buttons.matching(NSPredicate(format: "label CONTAINS '星河三号'")).firstMatch
        XCTAssertTrue(missing.waitForExistence(timeout: 5), "缺的那部应以灰卡列出")
        missing.tap()
        XCTAssertTrue(app.scrollViews["media-detail"].waitForExistence(timeout: 20), "点缺的那部应打开影片资料")
        check(app, "09-影片资料")
    }

    /// 搜索只搜媒体库
    @MainActor
    func testSearchLibraryOnly() {
        let app = launch()
        let search = app.navigationBars.buttons["open-search"]
        XCTAssertTrue(search.waitForExistence(timeout: 20))
        search.tap()
        let field = app.searchFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 10))
        XCTAssertEqual(app.segmentedControls.count, 0, "搜索没有分类切换")
        check(app, "10-搜索")
        field.typeText("星河\n")
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "label CONTAINS '星河一号'")).firstMatch.waitForExistence(timeout: 20), "应搜到库里的影片")
        check(app, "11-搜索结果")
    }

    /// 发现：榜单 → 影片资料
    @MainActor
    func testDiscover() {
        let app = launch(route: "/discover")
        let card = app.buttons["poster-card"].firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 30))
        check(app, "12-发现")
        card.tap()
        XCTAssertTrue(app.scrollViews["media-detail"].waitForExistence(timeout: 20))
        check(app, "13-发现-影片资料")
    }

    @MainActor
    func testActivityAndManage() {
        let app = launch(route: "/activity")
        XCTAssertTrue(element(app, "activity-summary").waitForExistence(timeout: 20))
        sleep(2)
        check(app, "14-活动")
        app.terminate()
        let manage = launch(route: "/library/manage")
        XCTAssertTrue(element(manage, "manage-summary").waitForExistence(timeout: 20))
        check(manage, "15-管理媒体库")
    }

    /// 「我的」与设置：设置只有语言、设备、通知、关于
    @MainActor
    func testMoreAndSettings() {
        let app = launch(route: "/my")
        XCTAssertTrue(app.buttons["more-profile-card"].waitForExistence(timeout: 20))
        check(app, "16-我的")
        for (route, wait, name) in [
            ("/settings", "settings-devices", "17-设置"), ("/settings/devices", "devices-approve-entry", "18-设备"),
            ("/settings/notifications", "notifications-permission", "19-通知"), ("/settings/profile", "profile-avatar", "20-个人信息"),
        ] {
            app.terminate()
            let page = launch(route: route)
            XCTAssertTrue(element(page, wait).waitForExistence(timeout: 20), "\(route) 没打开")
            sleep(2)
            check(page, name)
        }
    }

    /// 助手：真的发一条，等回答和影片卡片出来
    @MainActor
    func testAssistantAnswersWithLibraryCards() {
        let app = launch(route: "/new")
        let input = element(app, "agent-composer-input")
        XCTAssertTrue(input.waitForExistence(timeout: 20))
        check(app, "21-助手-新会话")
        input.tap()
        input.typeText("库里有哪些星河系列的电影")
        app.buttons["发送"].firstMatch.tap()
        // 首次发送先问是否同意把内容发给模型
        let agree = app.buttons["agent-consent-agree"]
        if agree.waitForExistence(timeout: 5) {
            check(app, "22-助手-同意")
            agree.tap()
        }
        XCTAssertTrue(app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS '都可以直接播放'")).firstMatch.waitForExistence(timeout: 60), "应收到回答")
        XCTAssertTrue(element(app, "agent-media-cards").waitForExistence(timeout: 10), "应显示影片卡片")
        sleep(1)
        check(app, "23-助手-回答")
    }

    /// 旧服务器：媒体库照常能用；助手和通知换成升级提示
    @MainActor
    func testOldServerAsksForUpgrade() throws {
        let old = env["MC_TEST_OLD_SERVER"] ?? ""
        try XCTSkipIf(old.isEmpty, "没有提供旧服务器")
        let home = launch(server: old)
        XCTAssertTrue(home.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'library-card-'")).firstMatch.waitForExistence(timeout: 30), "旧服务器上媒体库要能打开")
        check(home, "30-旧服务器-媒体库")
        home.terminate()
        let detail = launch(route: "/library/1/item/3", server: old)
        XCTAssertTrue(detail.staticTexts["item-title"].waitForExistence(timeout: 20), "旧服务器上详情要能打开")
        XCTAssertTrue(detail.buttons["item-play"].exists)
        check(detail, "31-旧服务器-详情")
        detail.terminate()
        let more = launch(route: "/my", server: old)
        XCTAssertTrue(more.buttons["more-profile-card"].waitForExistence(timeout: 20))
        XCTAssertFalse(element(more, "agent-composer-input").exists, "旧服务器上没有助手输入框")
        XCTAssertTrue(more.staticTexts.matching(NSPredicate(format: "label CONTAINS '升级'")).firstMatch.waitForExistence(timeout: 5), "应提示升级服务器")
        check(more, "32-旧服务器-我的")
        more.terminate()
        let push = launch(route: "/settings/notifications", server: old)
        XCTAssertTrue(element(push, "notifications-server-upgrade").waitForExistence(timeout: 20))
        check(push, "33-旧服务器-通知")
    }

    // MARK: 演示模式

    @MainActor
    private func launchSignedOut(demo: String, tab: String? = nil) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["--ui-testing", "-AppleLanguages", "(zh-Hans)", "-mcDemoServer", demo]
        if let tab { app.launchArguments += ["-mcTab", tab] }
        app.launch()
        return app
    }

    /// 没有服务器的人：欢迎页点「体验演示」直接进媒体库，能看能播，再从「我的」退出，回到没连过服务器的欢迎页。
    /// 连的是真实演示站（MC_TEST_DEMO_SERVER），只读
    @MainActor
    func testDemoMode() throws {
        let demo = try XCTUnwrap(env["MC_TEST_DEMO_SERVER"].flatMap { $0.isEmpty ? nil : $0 }, "没给演示站地址")
        let app = launchSignedOut(demo: demo)
        let enter = app.buttons["welcome-demo"]
        XCTAssertTrue(enter.waitForExistence(timeout: 20), "欢迎页应有「体验演示」")
        sleep(5)
        check(app, "50-欢迎页")
        enter.tap()
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'library-card-'")).firstMatch.waitForExistence(timeout: 40), "应直接进媒体库")
        XCTAssertFalse(XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch.waitForExistence(timeout: 4), "体验演示不该问通知权限")
        sleep(6)
        check(app, "51-演示-首页")

        // 点进片库、打开一部片播放
        let library = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'library-card-'")).firstMatch
        for _ in 0 ..< 5 where !library.isHittable { app.swipeUp(velocity: .slow) }
        library.tap()
        // 首页的收藏里也有同名卡片，等片库页推出来再找；看过之后底部还有「播放《寻龙记》」续播条，所以按开头认
        XCTAssertTrue(library.waitForNonExistence(timeout: 15), "应打开片库")
        let film = app.buttons.matching(NSPredicate(format: "label BEGINSWITH '寻龙记'")).firstMatch
        XCTAssertTrue(film.waitForExistence(timeout: 30), "片库里应有《寻龙记》")
        film.tap()
        let play = app.buttons["item-play"]
        XCTAssertTrue(play.waitForExistence(timeout: 40), "应能打开影片详情")
        sleep(4)
        check(app, "52-演示-影片详情")
        // 演示站上收藏也能用；别的访客看不到（服务端按设备分开）
        let heart = element(app, "item-favorite")
        if heart.exists {
            let before = heart.label
            heart.tap()
            let changed = expectation(for: NSPredicate(format: "label != %@", before), evaluatedWith: heart)
            wait(for: [changed], timeout: 10)
        }
        play.tap()
        XCTAssertTrue(element(app, "player-screen").waitForExistence(timeout: 30))
        sleep(15)
        XCTAssertFalse(element(app, "player-error").exists, "播放不该出错")
        XCTAssertFalse(element(app, "player-busy").exists, "应该已经播起来")
        check(app, "53-演示-播放中")
        app.terminate()

        // 冷启动仍在演示里
        for (tab, name) in [("discover", "57-演示-发现"), ("activity", "58-演示-活动")] {
            let page = launchSignedOut(demo: demo, tab: tab)
            sleep(8)
            XCTAssertFalse(page.buttons["welcome-demo"].exists, "重新打开应仍在演示里")
            check(page, name)
            page.terminate()
        }

        let mine = launchSignedOut(demo: demo, tab: "more")
        let exit = mine.buttons["demo-exit"]
        XCTAssertTrue(exit.waitForExistence(timeout: 30), "「我的」应能退出演示")
        sleep(3)
        check(mine, "54-演示-我的")
        mine.buttons["more-tab-settings"].tap()
        XCTAssertTrue(mine.buttons["settings-devices"].waitForExistence(timeout: 5))
        XCTAssertEqual(mine.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS '服务器'")).count, 0, "演示里不该提服务器")
        check(mine, "59-演示-我的-设置")
        exit.tap()
        XCTAssertTrue(mine.buttons["welcome-start"].waitForExistence(timeout: 20))
        XCTAssertEqual(mine.buttons["welcome-start"].label, "连接服务器", "退出演示后不该把演示站当成自己的服务器")
        mine.buttons["welcome-start"].tap()
        let address = mine.textFields.firstMatch
        XCTAssertTrue(address.waitForExistence(timeout: 5))
        XCTAssertFalse((address.value as? String ?? "").contains("demo"), "不该预填演示站地址")
        check(mine, "55-退出后-连接服务器")
    }

    /// 演示里的助手：「我的」已经备好几段对话，点开能看、能接着问；回答只讲媒体库
    @MainActor
    func testDemoAssistant() throws {
        let demo = try XCTUnwrap(env["MC_TEST_DEMO_SERVER"].flatMap { $0.isEmpty ? nil : $0 }, "没给演示站地址")
        let first = launchSignedOut(demo: demo)
        XCTAssertTrue(first.buttons["welcome-demo"].waitForExistence(timeout: 20))
        sleep(4)
        first.buttons["welcome-demo"].tap()
        XCTAssertTrue(first.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'library-card-'")).firstMatch.waitForExistence(timeout: 40))
        first.terminate()

        let app = launchSignedOut(demo: demo, tab: "more")
        let preset = app.buttons.matching(NSPredicate(format: "label CONTAINS '今晚想和孩子'")).firstMatch
        XCTAssertTrue(preset.waitForExistence(timeout: 30), "应有备好的对话")
        sleep(2)
        check(app, "60-演示-助手-对话列表")
        for _ in 0 ..< 5 where !preset.isHittable { app.swipeUp(velocity: .slow) }
        preset.tap()
        XCTAssertTrue(element(app, "agent-media-cards").waitForExistence(timeout: 20), "备好的对话里应有影片卡片")
        sleep(3)
        check(app, "61-演示-助手-备好的对话")

        let input = element(app, "agent-composer-input")
        XCTAssertTrue(input.waitForExistence(timeout: 10))
        input.tap()
        input.typeText("你好，你能做什么")
        app.buttons["发送"].firstMatch.tap()
        let agree = app.buttons["agent-consent-agree"]
        if agree.waitForExistence(timeout: 5) { agree.tap() }
        XCTAssertTrue(app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS '媒体库助手'")).firstMatch.waitForExistence(timeout: 40), "应收到回答")
        sleep(8)
        check(app, "62-演示-助手-接着问")
        app.terminate()

        let mine = launchSignedOut(demo: demo, tab: "more")
        XCTAssertTrue(mine.buttons["demo-exit"].waitForExistence(timeout: 20))
        mine.buttons["demo-exit"].tap()
        XCTAssertTrue(mine.buttons["welcome-start"].waitForExistence(timeout: 20))
    }

    /// 演示站每天还原后登录失效：回到欢迎页，不要求输密码，再点一次又能进。
    /// MC_TEST_DEMO_STUB 是本地的演示站替身，`/__revoke` 让已发出的登录全部失效
    @MainActor
    func testDemoSessionExpires() async throws {
        let stub = try XCTUnwrap(env["MC_TEST_DEMO_STUB"].flatMap { $0.isEmpty ? nil : $0 }, "没给演示站替身地址")
        let app = launchSignedOut(demo: stub)
        XCTAssertTrue(app.buttons["welcome-demo"].waitForExistence(timeout: 20))
        sleep(4)
        app.buttons["welcome-demo"].tap()
        let card = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'library-card-'")).firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 30))
        _ = try await URLSession.shared.data(from: XCTUnwrap(URL(string: "\(stub)/__revoke")))
        card.tap()
        XCTAssertTrue(app.buttons["welcome-start"].waitForExistence(timeout: 30), "登录失效应回欢迎页")
        XCTAssertEqual(app.buttons["welcome-start"].label, "连接服务器")
        XCTAssertFalse(app.secureTextFields.firstMatch.exists, "不该要求输入演示站的密码")
        sleep(4)
        app.buttons["welcome-demo"].tap()
        XCTAssertTrue(card.waitForExistence(timeout: 30), "再点一次应能重新进入")
        app.terminate()
        // 收尾：退出演示，不影响别的用例
        let mine = launchSignedOut(demo: stub, tab: "more")
        XCTAssertTrue(mine.buttons["demo-exit"].waitForExistence(timeout: 20))
        mine.buttons["demo-exit"].tap()
        XCTAssertTrue(mine.buttons["welcome-start"].waitForExistence(timeout: 20))
    }

    /// 演示站打不开、或地址上不是演示站：留在欢迎页说明原因，不影响连自己的服务器
    @MainActor
    func testDemoUnavailable() {
        for server in ["http://127.0.0.1:9", env["MC_TEST_SERVER"] ?? ""] {
            let app = launchSignedOut(demo: server)
            let enter = app.buttons["welcome-demo"]
            XCTAssertTrue(enter.waitForExistence(timeout: 20))
            sleep(4)
            enter.tap()
            XCTAssertTrue(app.staticTexts["welcome-demo-error"].waitForExistence(timeout: 25))
            check(app, "56-演示打不开")
            XCTAssertTrue(app.buttons["welcome-start"].isEnabled)
            app.terminate()
        }
    }
}
