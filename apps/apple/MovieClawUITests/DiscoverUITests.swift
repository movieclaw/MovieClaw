import XCTest

/// 发现与搜索模块的端到端验收：发现页切换类型、组合筛选、详情页、影人页，搜索只搜媒体库。
///
/// 依赖一台真实运行的 MovieClaw，账号通过环境变量传入（xcodebuild 需加 TEST_RUNNER_ 前缀，
/// scripts/test.sh 已转发）：MC_TEST_SERVER / MC_TEST_USERNAME / MC_TEST_PASSWORD。
/// 未提供密码时整组跳过——仓库开源，不在代码里写任何真实密码。
///
/// 安全约束：不改院线地区。
final class DiscoverUITests: XCTestCase {
    private var env: [String: String] { ProcessInfo.processInfo.environment }
    private var server: String { env["MC_TEST_SERVER"] ?? "http://localhost:3000" }
    private var username: String { env["MC_TEST_USERNAME"] ?? "admin" }

    @MainActor
    private func launch(route: String? = nil) throws -> XCUIApplication {
        guard let password = env["MC_TEST_PASSWORD"], !password.isEmpty else {
            throw XCTSkip("未提供 MC_TEST_PASSWORD，跳过联调用例")
        }
        continueAfterFailure = false
        let app = XCUIApplication()
        // 冷启动默认落在媒体库（首页）：发现页的用例显式落到「发现」
        app.launchArguments = ["-mcServer", server, "-mcUser", username, "-mcPass", password, "-mcTab", "discover"]
        if let route { app.launchArguments += ["-mcRoute", route] }
        app.launch()
        return app
    }

    @MainActor
    private func snapshot(_ name: String) {
        let screenshot = XCUIScreen.main.screenshot()
        if let directory = env["MC_SHOT_DIR"] {
            try? screenshot.pngRepresentation.write(to: URL(fileURLWithPath: directory).appendingPathComponent("\(name).png"))
        }
        let attachment = XCTAttachment(screenshot: screenshot)
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }

    // MARK: 发现页

    @MainActor
    func testDiscoverSwitchTypeAndOpenDetail() throws {
        let app = try launch()
        XCTAssertTrue(app.otherElements["discover-hero"].waitForExistence(timeout: 30), "TMDB 电影视角应有 Hero 轮播")
        let firstCard = app.buttons["poster-card"].firstMatch
        XCTAssertTrue(firstCard.waitForExistence(timeout: 30), "应渲染海报行")
        snapshot("发现-电影-TMDB")

        // 电影 → 剧集：点左上角标题弹出菜单切换
        pickFromTitleMenu(app, "剧集")
        XCTAssertTrue(app.staticTexts["今日精选 · 剧集"].waitForExistence(timeout: 30) || app.buttons["poster-card"].waitForExistence(timeout: 30))
        snapshot("发现-剧集-TMDB")

        // 点海报直接进详情：只有影片资料，没有订阅和找片源的按钮
        let card = app.buttons["poster-card"].firstMatch
        XCTAssertTrue(card.isHittable)
        card.tap()
        XCTAssertTrue(app.scrollViews["media-detail"].waitForExistence(timeout: 30), "点海报应进入影片详情")
        for gone in ["订阅", "订阅追踪", "搜索资源", "下载"] {
            XCTAssertFalse(app.buttons[gone].exists, "影片详情不该有「\(gone)」")
        }
        snapshot("详情-剧集")
    }

    /// 左上角标题菜单（类型）：点标题弹出，再点选项
    @MainActor
    private func pickFromTitleMenu(_ app: XCUIApplication, _ option: String) {
        let title = app.buttons["discover-title-menu"]
        XCTAssertTrue(title.waitForExistence(timeout: 10) && title.isHittable, "标题菜单不可点")
        title.tap()
        let item = app.buttons[option].firstMatch
        XCTAssertTrue(item.waitForExistence(timeout: 5), "标题菜单里没有「\(option)」")
        item.tap()
    }

    /// #1090：标题菜单收起后标题曾先停在偏右约 9pt 处半秒多、再滑回左边。根因是系统把菜单做成了工具栏按钮
    /// （给标签加约 9pt 内边距，收起时按这套内边距把标签放回去）；改成普通视图后文字应贴着标题元素左边。
    /// 收起那一下的瞬时偏移这里量不到（XCUITest 每次点按后都等动画结束才返回），只能锁住根因：
    /// 文字与元素左边的距离，打开前与菜单开关后都贴边。偏移只在画面上、无障碍 frame 不变，所以按截图量
    @MainActor
    func testTitleMenuIsNotSystemToolbarButton() throws {
        let app = try launch()
        let title = app.buttons["discover-title-menu"]
        XCTAssertTrue(title.waitForExistence(timeout: 30) && title.isHittable, "标题菜单不可点")
        let rest = try XCTUnwrap(textLeftEdge(title), "量不到标题文字")
        XCTAssertLessThan(rest, 4, "标题文字距元素左边 \(rest)pt：又被做成了带内边距的系统工具栏按钮")

        title.tap()
        XCTAssertTrue(app.buttons["剧集"].firstMatch.waitForExistence(timeout: 5), "标题菜单没有弹出")
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.75)).tap()
        XCTAssertTrue(app.buttons["剧集"].firstMatch.waitForNonExistence(timeout: 5), "标题菜单没有收起")
        let after = try XCTUnwrap(textLeftEdge(title), "量不到标题文字")
        XCTAssertEqual(after, rest, accuracy: 2, "菜单收起后标题没回到原位")
        snapshot("标题-菜单收起后")
    }

    /// 元素截图里白色文字（标题字色）最左一列距元素左边的距离（pt）；整块没有白字返回 nil
    @MainActor
    private func textLeftEdge(_ element: XCUIElement) -> CGFloat? {
        guard let image = element.screenshot().image.cgImage else { return nil }
        let width = image.width, height = image.height
        var pixels = [UInt8](repeating: 0, count: width * height * 4)
        guard let context = CGContext(data: &pixels, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                                      space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        for x in 0..<width {
            var bright = 0
            for y in 0..<height {
                let i = (y * width + x) * 4
                if min(pixels[i], pixels[i + 1], pixels[i + 2]) >= 240 { bright += 1 }
            }
            if bright >= 3 { return CGFloat(x) * element.frame.width / CGFloat(width) }
        }
        return nil
    }

    /// 切电影/剧集要清空筛选（两套类型 ID），回到该类型的发现首页（同 Web switchMediaType）
    @MainActor
    func testSwitchTypeClearsFilters() throws {
        let app = try launch()
        let filter = app.buttons["discover-filter"]
        XCTAssertTrue(filter.waitForExistence(timeout: 30))
        pickGenre(app, filter, "动作")
        XCTAssertTrue(app.staticTexts["筛选结果"].waitForExistence(timeout: 20))
        pickFromTitleMenu(app, "剧集")
        XCTAssertTrue(app.otherElements["discover-hero"].waitForExistence(timeout: 30), "切到剧集应回到发现首页")
        XCTAssertFalse(app.staticTexts["筛选结果"].exists, "筛选应已清空")
        XCTAssertTrue(app.buttons["筛选：全部"].exists, "筛选键应回到「全部」")
        snapshot("切类型后")
    }

    /// 组合筛选没有弹窗：右上角菜单里点「类型」二级菜单选一项即生效，结果页头部的条件胶囊可就地加条件
    @MainActor
    func testDiscoverCombinedFilter() throws {
        let app = try launch()
        let filter = app.buttons["discover-filter"]
        XCTAssertTrue(filter.waitForExistence(timeout: 30))
        XCTAssertEqual(filter.label, "筛选：全部")
        pickGenre(app, filter, "剧情")
        XCTAssertTrue(app.staticTexts["筛选结果"].waitForExistence(timeout: 20), "应进入筛选结果网格")
        XCTAssertTrue(app.buttons["poster-card"].waitForExistence(timeout: 30), "筛选结果应有海报")
        XCTAssertTrue(app.buttons["筛选：剧情"].exists, "筛选键应写出选中的类型")
        // 结果页胶囊：就地加一个评分条件
        let rating = app.buttons.matching(NSPredicate(format: "label == %@", "最低评分")).firstMatch
        XCTAssertTrue(rating.waitForExistence(timeout: 10), "结果页头部应有「最低评分」胶囊")
        rating.tap()
        let seven = app.buttons["7 分以上"].firstMatch
        XCTAssertTrue(seven.waitForExistence(timeout: 5))
        seven.tap()
        XCTAssertTrue(app.buttons["最低评分：7 分以上"].waitForExistence(timeout: 10), "胶囊应写出当前值")
        snapshot("筛选结果")
        // 结果页复用同一类型菜单：增加、取消一个类型都必须真正更新筛选。
        app.buttons["类型：剧情"].tap()
        let comedy = app.buttons["喜剧"].firstMatch
        XCTAssertTrue(comedy.waitForExistence(timeout: 5))
        comedy.tap()
        let combined = app.buttons["类型：剧情、喜剧"]
        XCTAssertTrue(combined.waitForExistence(timeout: 10))
        combined.tap()
        app.buttons["剧情"].firstMatch.tap()
        XCTAssertTrue(app.buttons["类型：喜剧"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["筛选：喜剧"].exists)
        snapshot("类型多选与取消")
        app.buttons["filtered-clear"].tap()
        XCTAssertTrue(app.otherElements["discover-hero"].waitForExistence(timeout: 30), "清空条件回到发现页")
    }

    /// 底栏「发现」总是回到无筛选首页，保留电影/剧集视角；筛选结果不是导航栈中的二级页。
    @MainActor
    func testDiscoverTabReturnsHome() throws {
        let app = try launch(route: "/discover/tv?genres=18&rating=7")
        XCTAssertTrue(app.staticTexts["筛选结果"].waitForExistence(timeout: 30))
        let discoverTab = app.tabBars.buttons["发现"].firstMatch
        XCTAssertTrue(discoverTab.waitForExistence(timeout: 10))
        discoverTab.tap()
        XCTAssertTrue(app.staticTexts["筛选结果"].waitForNonExistence(timeout: 10), "再次点发现应清空筛选")
        XCTAssertTrue(app.buttons["筛选：全部"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["discover-title-menu"].label.contains("剧集"))
        snapshot("发现-底栏返回首页")

        // 离开后点回发现，同样回首页，而不是恢复先前的筛选结果。
        pickGenre(app, app.buttons["discover-filter"], "剧情")
        XCTAssertTrue(app.staticTexts["筛选结果"].waitForExistence(timeout: 15))
        app.tabBars.buttons["媒体库"].firstMatch.tap()
        discoverTab.tap()
        XCTAssertTrue(app.staticTexts["筛选结果"].waitForNonExistence(timeout: 10))
        XCTAssertTrue(app.buttons["筛选：全部"].waitForExistence(timeout: 10))

        // 从筛选结果进入影片详情，再点底栏，需要同时退栈和清空根页面筛选。
        pickGenre(app, app.buttons["discover-filter"], "剧情")
        let card = app.buttons["poster-card"].firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 30))
        card.tap()
        XCTAssertTrue(app.scrollViews["media-detail"].waitForExistence(timeout: 30))
        discoverTab.tap()
        XCTAssertTrue(app.scrollViews["media-detail"].waitForNonExistence(timeout: 10))
        XCTAssertFalse(app.staticTexts["筛选结果"].exists)
        XCTAssertTrue(app.buttons["筛选：全部"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["discover-title-menu"].label.contains("剧集"))

    }

    /// 右上角筛选菜单 →「类型」二级菜单 → 选一项（等类型清单加载）
    @MainActor
    private func pickGenre(_ app: XCUIApplication, _ filter: XCUIElement, _ name: String) {
        filter.tap()
        let genres = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "类型")).firstMatch
        XCTAssertTrue(genres.waitForExistence(timeout: 10), "筛选菜单里没有「类型」")
        genres.tap()
        snapshot("类型菜单")
        let genre = app.buttons[name].firstMatch
        XCTAssertTrue(genre.waitForExistence(timeout: 20), "类型菜单里没有「\(name)」\n\(app.debugDescription)")
        genre.tap()
    }

    // MARK: 详情与影人

    @MainActor
    func testMediaDetailSectionsAndPerson() throws {
        let app = try launch(route: "/media/movie/550")
        XCTAssertTrue(app.scrollViews["media-detail"].waitForExistence(timeout: 30))
        XCTAssertTrue(app.staticTexts["搏击俱乐部"].exists)
        snapshot("详情-头部")
        let toggle = app.buttons["detail-overview-toggle"]
        if toggle.exists {
            toggle.tap()
            XCTAssertTrue(app.buttons["收起"].waitForExistence(timeout: 5) || toggle.label.contains("收起"))
        }
        let cast = app.otherElements["detail-cast"]
        let scroll = app.scrollViews["media-detail"]
        for _ in 0 ..< 4 where !cast.exists { scroll.swipeUp() }
        XCTAssertTrue(cast.waitForExistence(timeout: 5), "应有演职员行")
        snapshot("详情-演职员")
        // 剧照与海报：打开灯箱再关闭（App 没有背景图设定，灯箱不带「设为背景」）
        let photos = app.otherElements["detail-photos"]
        for _ in 0 ..< 4 where !photos.exists { scroll.swipeUp() }
        if photos.exists {
            photos.buttons.element(boundBy: photos.buttons.count > 2 ? 2 : 0).tap()
            XCTAssertTrue(app.buttons["lightbox-close"].waitForExistence(timeout: 10), "应打开剧照灯箱")
            XCTAssertFalse(app.buttons["设为背景"].exists, "App 不提供「设为背景」")
            XCTAssertTrue(app.scrollViews["lightbox-thumbnails"].exists || app.otherElements["lightbox-thumbnails"].exists, "灯箱底部应有缩略图条")
            snapshot("剧照灯箱")
            app.buttons["lightbox-close"].tap()
        }
        // 演职员 → TMDB 影人页
        for _ in 0 ..< 6 where !cast.isHittable { scroll.swipeDown() }
        cast.buttons.firstMatch.tap()
        XCTAssertTrue(app.staticTexts["TMDB 影人"].waitForExistence(timeout: 30), "应进入 TMDB 影人页")
        XCTAssertTrue(app.buttons["poster-card"].waitForExistence(timeout: 10))
        snapshot("TMDB影人")
    }

    // MARK: 搜索

    /// 搜索只搜媒体库：没有分类切换，结果点开就是库内详情
    @MainActor
    func testSearchFindsLibraryItems() throws {
        let app = try launch()
        let searchButton = app.navigationBars.buttons["open-search"]
        XCTAssertTrue(searchButton.waitForExistence(timeout: 20), "标签根页右上角应有搜索")
        searchButton.tap()
        let field = app.searchFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 10))
        XCTAssertEqual(app.segmentedControls.count, 0, "搜索没有分类切换")
        snapshot("搜索首页")
        field.typeText("\(env["MC_TEST_LIBRARY_KEYWORD"] ?? "的")\n")
        let items = app.otherElements["library-items"].firstMatch
        XCTAssertTrue(items.waitForExistence(timeout: 20) || app.otherElements["library-empty"].exists, "应出媒体库结果或空态")
        snapshot("搜索结果")
    }
}
