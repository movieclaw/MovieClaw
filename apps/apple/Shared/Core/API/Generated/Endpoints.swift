// 由 apps/apple/scripts/gen_api.py 生成，勿手改。重新生成见脚本头部说明。
import Foundation

nonisolated extension APIClient {
    /// 首次初始化：创建超级管理员（全生命周期仅一次）
    /// `POST /auth/bootstrap`
    func authBootstrapCreate(body: API.BootstrapRequest) async throws -> API.SessionView {
        return try await send("POST", "/auth/bootstrap", body: body)
    }

    /// 设备发起接入请求，取得配对码（匿名）
    /// `POST /auth/device/authorize`
    func authDeviceAuthorize(body: API.DeviceAuthorizeRequest) async throws -> API.DeviceAuthorizeView {
        return try await send("POST", "/auth/device/authorize", body: body)
    }

    /// 原生 App 用账号密码登录，换取设备令牌（明文仅返回这一次）
    /// `POST /auth/device/login`
    func authDeviceLogin(body: API.DeviceLoginRequest) async throws -> API.DeviceLoginView {
        return try await send("POST", "/auth/device/login", body: body)
    }

    /// 设备轮询兑换令牌（匿名）
    /// `POST /auth/device/token`
    func authDeviceToken(body: API.DeviceTokenRequest) async throws -> API.DeviceTokenView? {
        return try await send("POST", "/auth/device/token", body: body)
    }

    /// 我的设备：登录着我的账号的浏览器、App、命令行、转码器与播放器
    /// `GET /auth/devices`
    func authDevicesList(all: Bool? = nil) async throws -> [API.LoginDeviceView] {
        var query: [URLQueryItem] = []
        if let all { query.append(URLQueryItem(name: "all", value: "\(all)")) }
        return try await send("GET", "/auth/devices", query: query)
    }

    /// 清理长期没用的设备：一次注销多少天没用过的设备
    /// `POST /auth/devices/cleanup`
    func authDevicesCleanup(body: API.DeviceCleanupRequest) async throws -> API.DeviceCleanupView {
        return try await send("POST", "/auth/devices/cleanup", body: body)
    }

    /// 按配对码查看一条待批准的接入请求
    /// `GET /auth/devices/requests/{user_code}`
    func authDevicesRequest(userCode: String) async throws -> API.DeviceRequestView {
        return try await send("GET", "/auth/devices/requests/\(userCode)")
    }

    /// 批准一台设备接入（此刻才签发令牌，令牌归属批准者）
    /// `POST /auth/devices/requests/{user_code}/approve`
    func authDevicesApprove(userCode: String) async throws -> Void {
        let _: API.JSONValue? = try await send("POST", "/auth/devices/requests/\(userCode)/approve")
    }

    /// 拒绝一台设备接入
    /// `POST /auth/devices/requests/{user_code}/deny`
    func authDevicesDeny(userCode: String) async throws -> Void {
        let _: API.JSONValue? = try await send("POST", "/auth/devices/requests/\(userCode)/deny")
    }

    /// 注销一台设备（凭证立即失效，正在播放与转码的一并停止）
    /// `DELETE /auth/devices/{device_id}`
    func authDevicesRevoke(deviceId: String) async throws -> Void {
        let _: API.JSONValue? = try await send("DELETE", "/auth/devices/\(deviceId)")
    }

    /// 给设备改名
    /// `PATCH /auth/devices/{device_id}`
    func authDevicesRename(deviceId: String, body: API.RenameDeviceRequest) async throws -> API.LoginDeviceView {
        return try await send("PATCH", "/auth/devices/\(deviceId)", body: body)
    }

    /// 查询当前登录状态
    /// `GET /auth/me`
    func authMe() async throws -> API.SessionView {
        return try await send("GET", "/auth/me")
    }

    /// 修改密码（本人其余会话强制下线）
    /// `PUT /auth/password`
    func authPasswordUpdate(body: API.ChangePasswordRequest) async throws -> API.SessionView {
        return try await send("PUT", "/auth/password", body: body)
    }

    /// 修改个人信息（昵称）
    /// `PUT /auth/profile`
    func authProfileUpdate(body: API.UpdateProfileRequest) async throws -> API.SessionView {
        return try await send("PUT", "/auth/profile", body: body)
    }

    /// MovieClaw Cloud 的连接状态
    /// `GET /cloud`
    func cloudStatus() async throws -> API.CloudStatusView {
        return try await send("GET", "/cloud")
    }

    /// 断开 MovieClaw Cloud（云端连不上时可强制只删本地凭证）
    /// `POST /cloud/disconnect`
    func cloudDisconnect(body: API.CloudDisconnectRequest) async throws -> API.CloudStatusView {
        return try await send("POST", "/cloud/disconnect", body: body)
    }

    /// 关掉一条 MovieClaw Cloud 的服务通知
    /// `POST /cloud/notices/{notice_id}/dismiss`
    func cloudNoticesDismiss(noticeId: String) async throws -> API.CloudStatusView {
        return try await send("POST", "/cloud/notices/\(noticeId)/dismiss")
    }

    /// 取消配对
    /// `DELETE /cloud/pairing`
    func cloudPairingCancel() async throws -> API.CloudStatusView {
        return try await send("DELETE", "/cloud/pairing")
    }

    /// 开始连接：申请配对码，到 movieclaw.io 批准
    /// `POST /cloud/pairing`
    func cloudPairingStart(body: API.CloudPairingRequest) async throws -> API.CloudStatusView {
        return try await send("POST", "/cloud/pairing", body: body)
    }

    /// 立即和 MovieClaw Cloud 同步一次
    /// `POST /cloud/renew`
    func cloudRenew() async throws -> API.CloudStatusView {
        return try await send("POST", "/cloud/renew")
    }

    /// 上报统计信息的开关
    /// `PUT /cloud/settings`
    func cloudSettingsSet(body: API.CloudSettingsRequest) async throws -> API.CloudStatusView {
        return try await send("PUT", "/cloud/settings", body: body)
    }

    /// 合集列表（按元数据可见性过滤，成员为空的不列）
    /// `GET /collections`
    func collectionList(libraryId: Int? = nil, includeEmpty: Bool? = nil, includeHidden: Bool? = nil) async throws -> [API.CollectionView] {
        var query: [URLQueryItem] = []
        if let libraryId { query.append(URLQueryItem(name: "library_id", value: "\(libraryId)")) }
        if let includeEmpty { query.append(URLQueryItem(name: "include_empty", value: "\(includeEmpty)")) }
        if let includeHidden { query.append(URLQueryItem(name: "include_hidden", value: "\(includeHidden)")) }
        return try await send("GET", "/collections", query: query)
    }

    /// 创建合集（筛完存为合集）
    /// `POST /collections`
    func collectionCreate(body: API.CollectionPayload) async throws -> API.CollectionView {
        return try await send("POST", "/collections", body: body)
    }

    /// 删除合集（不动作品本身）
    /// `DELETE /collections/{collection_id}`
    func collectionDelete(collectionId: Int) async throws -> Void {
        let _: API.JSONValue? = try await send("DELETE", "/collections/\(collectionId)")
    }

    /// 合集详情
    /// `GET /collections/{collection_id}`
    func collectionGet(collectionId: Int) async throws -> API.CollectionView {
        return try await send("GET", "/collections/\(collectionId)")
    }

    /// 改合集（改名 / 改规则 / 改可见性）
    /// `PUT /collections/{collection_id}`
    func collectionUpdate(collectionId: Int, body: API.CollectionPayload) async throws -> API.CollectionView {
        return try await send("PUT", "/collections/\(collectionId)", body: body)
    }

    /// 合集成员的图廊：海报 / 剧照 / 章节场景图按作品分组铺平（合集页图床浏览模式数据源）
    /// `GET /collections/{collection_id}/gallery`
    func collectionGallery(collectionId: Int, limit: Int? = nil, offset: Int? = nil, sort: String? = nil, order: String? = nil) async throws -> [API.LibraryGalleryGroupView] {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        if let sort { query.append(URLQueryItem(name: "sort", value: "\(sort)")) }
        if let order { query.append(URLQueryItem(name: "order", value: "\(order)")) }
        return try await send("GET", "/collections/\(collectionId)/gallery", query: query)
    }

    /// 合集成员（与单库海报墙同一份聚合）
    /// `GET /collections/{collection_id}/items`
    func collectionItemsList(collectionId: Int, limit: Int? = nil, offset: Int? = nil, sort: String? = nil, order: String? = nil, badges: String? = nil) async throws -> [API.LibraryItemView] {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        if let sort { query.append(URLQueryItem(name: "sort", value: "\(sort)")) }
        if let order { query.append(URLQueryItem(name: "order", value: "\(order)")) }
        if let badges { query.append(URLQueryItem(name: "badges", value: "\(badges)")) }
        return try await send("GET", "/collections/\(collectionId)/items", query: query)
    }

    /// 把作品加进手动合集（已在里面的忽略，不报错）
    /// `POST /collections/{collection_id}/items`
    func collectionItemsAdd(collectionId: Int, body: API.CollectionItemsPayload) async throws -> API.CollectionView {
        return try await send("POST", "/collections/\(collectionId)/items", body: body)
    }

    /// 把一部作品移出手动合集（不动作品本身）
    /// `DELETE /collections/{collection_id}/items/{media_item_id}`
    func collectionItemsRemove(collectionId: Int, mediaItemId: Int) async throws -> API.CollectionView {
        return try await send("DELETE", "/collections/\(collectionId)/items/\(mediaItemId)")
    }

    /// 手动合集的排序（拖拽结果整体覆盖）
    /// `PUT /collections/{collection_id}/order`
    func collectionItemsReorder(collectionId: Int, body: API.CollectionItemsPayload) async throws -> API.CollectionView {
        return try await send("PUT", "/collections/\(collectionId)/order", body: body)
    }

    /// 系列合集的「已有 N / 共 M」与缺片名单
    /// `GET /collections/{collection_id}/series`
    func collectionSeriesGet(collectionId: Int) async throws -> API.CollectionSeriesView {
        return try await send("GET", "/collections/\(collectionId)/series")
    }

    /// 取消这个合集的分享，链接立刻失效
    /// `DELETE /collections/{collection_id}/share`
    func collectionShareRevoke(collectionId: Int) async throws -> [String: API.JSONValue] {
        return try await send("DELETE", "/collections/\(collectionId)/share")
    }

    /// 看这个合集当前的分享链接、密码和有效期
    /// `GET /collections/{collection_id}/share`
    func collectionShareGet(collectionId: Int) async throws -> API.ShareView? {
        return try await send("GET", "/collections/\(collectionId)/share")
    }

    /// 浏览指定片单中的电影或剧集
    /// `GET /discover/collections/{collection_ref}/titles`
    func discoverBrowseCollection(collectionRef: String, limit: Int? = nil, page: Int? = nil) async throws -> API.DiscoveryCollectionTitlesView {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let page { query.append(URLQueryItem(name: "page", value: "\(page)")) }
        return try await send("GET", "/discover/collections/\(collectionRef)/titles", query: query)
    }

    /// 获取组合发现可用的类型选项
    /// `GET /discover/filters`
    func discoverFilterOptions(mediaType: API.MediaKind) async throws -> API.DiscoveryFilterOptionsView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "media_type", value: "\(mediaType)"))
        return try await send("GET", "/discover/filters", query: query)
    }

    /// 获取 TMDB 影人的完整影视履历及本地状态
    /// `GET /discover/people/{tmdb_person_id}`
    func discoverGetPersonDetails(tmdbPersonId: Int) async throws -> API.DiscoveredPersonDetailsView {
        return try await send("GET", "/discover/people/\(tmdbPersonId)")
    }

    /// 读取「正在热映/即将上映」的院线地区
    /// `GET /discover/region`
    func discoverRegionShow() async throws -> API.DiscoverRegionView {
        return try await send("GET", "/discover/region")
    }

    /// 切换院线地区（选择即保存，立即生效）
    /// `PUT /discover/region`
    func discoverRegionSet(body: API.DiscoverRegionPayload) async throws -> API.DiscoverRegionView {
        return try await send("PUT", "/discover/region", body: body)
    }

    /// 按类型、地区、年份、评分、片长和排序组合发现影视
    /// `GET /discover/titles`
    func discoverFilterTitles(mediaType: API.MediaKind, genreIds: [Int]? = nil, originCountry: String? = nil, year: Int? = nil, ratingGte: Double? = nil, runtimeLte: Int? = nil, sort: API.DiscoverySort? = nil, page: Int? = nil) async throws -> API.DiscoveryTitlePageView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "media_type", value: "\(mediaType)"))
        for value in genreIds ?? [] { query.append(URLQueryItem(name: "genre_ids", value: "\(value)")) }
        if let originCountry { query.append(URLQueryItem(name: "origin_country", value: "\(originCountry)")) }
        if let year { query.append(URLQueryItem(name: "year", value: "\(year)")) }
        if let ratingGte { query.append(URLQueryItem(name: "rating_gte", value: "\(ratingGte)")) }
        if let runtimeLte { query.append(URLQueryItem(name: "runtime_lte", value: "\(runtimeLte)")) }
        if let sort { query.append(URLQueryItem(name: "sort", value: "\(sort)")) }
        if let page { query.append(URLQueryItem(name: "page", value: "\(page)")) }
        return try await send("GET", "/discover/titles", query: query)
    }

    /// 获取影视条目的完整资料、演职员、图片和相关推荐
    /// `GET /discover/titles/{title_ref}`
    func discoverGetTitleDetails(titleRef: String) async throws -> API.DiscoveredTitleDetailsView {
        return try await send("GET", "/discover/titles/\(titleRef)")
    }

    /// 列出服务器上某个目录下有哪些子目录
    /// `GET /fs/browse`
    func fsBrowse(path: String? = nil) async throws -> API.FsBrowseView {
        var query: [URLQueryItem] = []
        if let path { query.append(URLQueryItem(name: "path", value: "\(path)")) }
        return try await send("GET", "/fs/browse", query: query)
    }

    /// 查询后台任务（可按状态、类型或资源聚合）
    /// `GET /jobs`
    func jobsList(status: String? = nil, jobType: String? = nil, resourceType: String? = nil, resourceId: String? = nil, activeOnly: Bool? = nil, limit: Int? = nil) async throws -> API.JobListView {
        var query: [URLQueryItem] = []
        if let status { query.append(URLQueryItem(name: "status", value: "\(status)")) }
        if let jobType { query.append(URLQueryItem(name: "job_type", value: "\(jobType)")) }
        if let resourceType { query.append(URLQueryItem(name: "resource_type", value: "\(resourceType)")) }
        if let resourceId { query.append(URLQueryItem(name: "resource_id", value: "\(resourceId)")) }
        if let activeOnly { query.append(URLQueryItem(name: "active_only", value: "\(activeOnly)")) }
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        return try await send("GET", "/jobs", query: query)
    }

    /// 忽略当前所有失败任务
    /// `POST /jobs/dismiss-all`
    func jobsDismissAll(body: API.JobDismissAllRequest? = nil) async throws -> API.JobDismissAllView {
        return try await send("POST", "/jobs/dismiss-all", body: body)
    }

    /// 取消后台任务（在安全边界生效）
    /// `POST /jobs/{job_id}/cancel`
    func jobsCancel(jobId: String) async throws -> API.JobCancelView {
        return try await send("POST", "/jobs/\(jobId)/cancel")
    }

    /// 忽略失败的后台任务（不再计入需要处理）
    /// `POST /jobs/{job_id}/dismiss`
    func jobsDismiss(jobId: String, body: API.JobDismissRequest? = nil) async throws -> API.JobDismissView {
        return try await send("POST", "/jobs/\(jobId)/dismiss", body: body)
    }

    /// 重试失败、已取消或需要处理的后台任务
    /// `POST /jobs/{job_id}/retry`
    func jobsRetry(jobId: String) async throws -> API.JobRetryView {
        return try await send("POST", "/jobs/\(jobId)/retry")
    }

    /// 撤销忽略，任务回到需要处理
    /// `POST /jobs/{job_id}/undismiss`
    func jobsUndismiss(jobId: String) async throws -> API.JobDismissView {
        return try await send("POST", "/jobs/\(jobId)/undismiss")
    }

    /// 列出媒体库（含库存统计，可按类型过滤；默认只列当前身份可浏览的库）
    /// `GET /libraries`
    func libraryList(kind: String? = nil, scope: String? = nil) async throws -> [API.LibraryView] {
        var query: [URLQueryItem] = []
        if let kind { query.append(URLQueryItem(name: "kind", value: "\(kind)")) }
        if let scope { query.append(URLQueryItem(name: "scope", value: "\(scope)")) }
        return try await send("GET", "/libraries", query: query)
    }

    /// 创建媒体库（该类型首个库自动成为默认，并自动开始首次扫描）
    /// `POST /libraries`
    func libraryCreate(body: API.LibraryPayload) async throws -> API.LibraryView {
        return try await send("POST", "/libraries", body: body)
    }

    /// 重排媒体库展示顺序（决定首页卡片与「最近添加」分区的排列）
    /// `PUT /libraries/display-order`
    func libraryReorder(body: API.LibraryReorderPayload) async throws -> [String: API.JSONValue] {
        return try await send("PUT", "/libraries/display-order", body: body)
    }

    /// 重复文件：扫描状态 + 三档摘要 + 本页条目
    /// `GET /libraries/duplicate-files`
    func libraryDuplicatesList(tier: String? = nil, reviewKind: String? = nil, q: String? = nil, libraryId: Int? = nil, mediaItemId: Int? = nil, limit: Int? = nil, offset: Int? = nil) async throws -> API.DuplicateFilesData {
        var query: [URLQueryItem] = []
        if let tier { query.append(URLQueryItem(name: "tier", value: "\(tier)")) }
        if let reviewKind { query.append(URLQueryItem(name: "review_kind", value: "\(reviewKind)")) }
        if let q { query.append(URLQueryItem(name: "q", value: "\(q)")) }
        if let libraryId { query.append(URLQueryItem(name: "library_id", value: "\(libraryId)")) }
        if let mediaItemId { query.append(URLQueryItem(name: "media_item_id", value: "\(mediaItemId)")) }
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        return try await send("GET", "/libraries/duplicate-files", query: query)
    }

    /// 一个单元 / 一季的决定：留这个 / 整季留这个版本 / 都留着
    /// `POST /libraries/duplicate-files/resolve`
    func libraryDuplicatesResolve(body: API.DuplicateResolvePayload) async throws -> API.TrashedBatchResultView {
        return try await send("POST", "/libraries/duplicate-files/resolve", body: body)
    }

    /// 一整档 / 一组一起决定：都按建议清理，或都留着
    /// `POST /libraries/duplicate-files/resolve-all`
    func libraryDuplicatesResolveAll(body: API.DuplicateResolveAllPayload) async throws -> API.TrashedBatchResultView {
        return try await send("POST", "/libraries/duplicate-files/resolve-all", body: body)
    }

    /// 开始扫描重复文件（可恢复后台作业，结论落库供页面读取）
    /// `POST /libraries/duplicate-files/scan`
    func libraryDuplicatesScan() async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/duplicate-files/scan")
    }

    /// 删除该文件的一个外挂字幕（含 AI 生成的字幕；内封轨在容器内，不可删）
    /// `DELETE /libraries/files/{file_id}/subtitles`
    func librarySubtitlesDelete(fileId: Int, filename: String) async throws -> API.SubtitleDeleteResultView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "filename", value: "\(filename)"))
        return try await send("DELETE", "/libraries/files/\(fileId)/subtitles", query: query)
    }

    /// 发起 AI 字幕生成（后台执行；同文件单飞）
    /// `POST /libraries/files/{file_id}/subtitles/generations`
    func librarySubtitlesGenerate(fileId: Int, body: API.GenStartPayload) async throws -> API.JobView {
        return try await send("POST", "/libraries/files/\(fileId)/subtitles/generations", body: body)
    }

    /// 一键校准外挂字幕时间轴（音轨互相关；strm 退字幕对字幕）
    /// `POST /libraries/files/{file_id}/subtitles/timing-calibration`
    func librarySubtitlesCalibrateTiming(fileId: Int, body: API.CalibratePayload) async throws -> API.CalibrateResultView {
        return try await send("POST", "/libraries/files/\(fileId)/subtitles/timing-calibration", body: body)
    }

    /// 把多个文件一次关联到同一个 Discover 影视条目
    /// `POST /libraries/identification/file-title-assignments`
    func libraryIdentificationAssignFilesToTitle(body: API.ClaimBatchPayload) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/identification/file-title-assignments", body: body)
    }

    /// 标为「非独立作品」：摘掉身份锚并忽略（花絮/预告类，不动磁盘）
    /// `POST /libraries/identification/files/mark-as-extras`
    func libraryIdentificationMarkFilesAsExtras(body: API.DetachPayload) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/identification/files/mark-as-extras", body: body)
    }

    /// 忽略一个待识别文件：以后扫描不再过问（不动磁盘）
    /// `POST /libraries/identification/files/{file_id}/ignore`
    func libraryIdentificationIgnoreFile(fileId: Int) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/identification/files/\(fileId)/ignore")
    }

    /// 恢复已忽略的文件：重新参与识别
    /// `POST /libraries/identification/ignored-file-restorations`
    func libraryIdentificationRestoreFiles(body: API.RestorePayload) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/identification/ignored-file-restorations", body: body)
    }

    /// 已忽略清单（用户说过「别再问」的文件，可恢复）
    /// `GET /libraries/identification/ignored-files`
    func libraryIdentificationListIgnoredFiles(libraryId: Int? = nil) async throws -> [API.UnidentifiedGroupView] {
        var query: [URLQueryItem] = []
        if let libraryId { query.append(URLQueryItem(name: "library_id", value: "\(libraryId)")) }
        return try await send("GET", "/libraries/identification/ignored-files", query: query)
    }

    /// 身份复核清单（识别器升级后的新旧结论分歧，可按库过滤）
    /// `GET /libraries/identification/review-cases`
    func libraryIdentificationListReviewCases(libraryId: Int? = nil) async throws -> [API.ReviewGroupView] {
        var query: [URLQueryItem] = []
        if let libraryId { query.append(URLQueryItem(name: "library_id", value: "\(libraryId)")) }
        return try await send("GET", "/libraries/identification/review-cases", query: query)
    }

    /// 决定身份复核结果：采纳建议或维持当前身份
    /// `POST /libraries/identification/review-decisions`
    func libraryIdentificationResolveReview(body: API.ReviewResolvePayload) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/identification/review-decisions", body: body)
    }

    /// 忽略一个媒体库内的全部待识别文件（可恢复，不动磁盘）
    /// `POST /libraries/identification/unidentified-file-ignores`
    func libraryIdentificationIgnoreAllUnidentifiedFiles(body: API.UnidentifiedClearPayload) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/identification/unidentified-file-ignores", body: body)
    }

    /// 待识别清单（按条目目录分组，不含已忽略，可按库过滤）
    /// `GET /libraries/identification/unidentified-files`
    func libraryIdentificationListUnidentifiedFiles(libraryId: Int? = nil) async throws -> [API.UnidentifiedGroupView] {
        var query: [URLQueryItem] = []
        if let libraryId { query.append(URLQueryItem(name: "library_id", value: "\(libraryId)")) }
        return try await send("GET", "/libraries/identification/unidentified-files", query: query)
    }

    /// 按类型的跨库墙概况（由哪些库组成、共几部）
    /// `GET /libraries/kinds/{kind}`
    func uiLibraryKindSummary(kind: String, g: String? = nil, c: String? = nil, d: String? = nil, w: String? = nil, ratingGte: Double? = nil, rt: String? = nil, lang: String? = nil, res: String? = nil, hdr: Bool? = nil, stock: String? = nil, seriesKeys: String? = nil, actor: String? = nil) async throws -> API.LibraryKindSummaryView {
        var query: [URLQueryItem] = []
        if let g { query.append(URLQueryItem(name: "g", value: "\(g)")) }
        if let c { query.append(URLQueryItem(name: "c", value: "\(c)")) }
        if let d { query.append(URLQueryItem(name: "d", value: "\(d)")) }
        if let w { query.append(URLQueryItem(name: "w", value: "\(w)")) }
        if let ratingGte { query.append(URLQueryItem(name: "rating_gte", value: "\(ratingGte)")) }
        if let rt { query.append(URLQueryItem(name: "rt", value: "\(rt)")) }
        if let lang { query.append(URLQueryItem(name: "lang", value: "\(lang)")) }
        if let res { query.append(URLQueryItem(name: "res", value: "\(res)")) }
        if let hdr { query.append(URLQueryItem(name: "hdr", value: "\(hdr)")) }
        if let stock { query.append(URLQueryItem(name: "stock", value: "\(stock)")) }
        if let seriesKeys { query.append(URLQueryItem(name: "series_keys", value: "\(seriesKeys)")) }
        if let actor { query.append(URLQueryItem(name: "actor", value: "\(actor)")) }
        return try await send("GET", "/libraries/kinds/\(kind)", query: query)
    }

    /// 按类型跨库的 TMDB 类型分布（首页「按类型找电影 / 剧集」色块）
    /// `GET /libraries/kinds/{kind}/genres`
    func uiLibraryKindGenres(kind: String) async throws -> [API.LibraryKindGenreView] {
        return try await send("GET", "/libraries/kinds/\(kind)/genres")
    }

    /// 按类型的跨库海报墙（同一部片跨库只出现一次）
    /// `GET /libraries/kinds/{kind}/items`
    func uiLibraryKindItems(kind: String, sort: String? = nil, order: String? = nil, limit: Int? = nil, offset: Int? = nil, g: String? = nil, c: String? = nil, d: String? = nil, w: String? = nil, ratingGte: Double? = nil, rt: String? = nil, lang: String? = nil, res: String? = nil, hdr: Bool? = nil, stock: String? = nil, seriesKeys: String? = nil, actor: String? = nil, badges: String? = nil) async throws -> [API.LibraryItemView] {
        var query: [URLQueryItem] = []
        if let sort { query.append(URLQueryItem(name: "sort", value: "\(sort)")) }
        if let order { query.append(URLQueryItem(name: "order", value: "\(order)")) }
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        if let g { query.append(URLQueryItem(name: "g", value: "\(g)")) }
        if let c { query.append(URLQueryItem(name: "c", value: "\(c)")) }
        if let d { query.append(URLQueryItem(name: "d", value: "\(d)")) }
        if let w { query.append(URLQueryItem(name: "w", value: "\(w)")) }
        if let ratingGte { query.append(URLQueryItem(name: "rating_gte", value: "\(ratingGte)")) }
        if let rt { query.append(URLQueryItem(name: "rt", value: "\(rt)")) }
        if let lang { query.append(URLQueryItem(name: "lang", value: "\(lang)")) }
        if let res { query.append(URLQueryItem(name: "res", value: "\(res)")) }
        if let hdr { query.append(URLQueryItem(name: "hdr", value: "\(hdr)")) }
        if let stock { query.append(URLQueryItem(name: "stock", value: "\(stock)")) }
        if let seriesKeys { query.append(URLQueryItem(name: "series_keys", value: "\(seriesKeys)")) }
        if let actor { query.append(URLQueryItem(name: "actor", value: "\(actor)")) }
        if let badges { query.append(URLQueryItem(name: "badges", value: "\(badges)")) }
        return try await send("GET", "/libraries/kinds/\(kind)/items", query: query)
    }

    /// 清理缺失记录（只删台账，绝不动磁盘）；不带 media_item_id 清整库
    /// `POST /libraries/missing-record-clearances`
    func libraryMissingClearRecords(body: API.MissingClearPayload) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/missing-record-clearances", body: body)
    }

    /// 海报行选中展开用的展示信息（批量：剧照 / Logo / 类型 / 片长 / 分级 / 简介）
    /// `GET /libraries/showcase`
    func uiLibraryShowcase(ids: [Int]) async throws -> [API.LibraryItemShowcaseView] {
        var query: [URLQueryItem] = []
        for value in ids { query.append(URLQueryItem(name: "ids", value: "\(value)")) }
        return try await send("GET", "/libraries/showcase", query: query)
    }

    /// 回收站：全部待回收文件，按条目分组分页（含摘要与分面计数）
    /// `GET /libraries/trashed-files`
    func libraryRecycleList(q: String? = nil, libraryId: Int? = nil, reason: String? = nil, limit: Int? = nil, offset: Int? = nil) async throws -> API.TrashedFilesData {
        var query: [URLQueryItem] = []
        if let q { query.append(URLQueryItem(name: "q", value: "\(q)")) }
        if let libraryId { query.append(URLQueryItem(name: "library_id", value: "\(libraryId)")) }
        if let reason { query.append(URLQueryItem(name: "reason", value: "\(reason)")) }
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        return try await send("GET", "/libraries/trashed-files", query: query)
    }

    /// 批量立即清理待回收文件（按 id 或按筛选；真删磁盘）
    /// `POST /libraries/trashed-files/purge`
    func libraryRecyclePurge(body: API.TrashedPurgePayload) async throws -> API.TrashedBatchResultView {
        return try await send("POST", "/libraries/trashed-files/purge", body: body)
    }

    /// 批量恢复待回收文件为在位版本
    /// `POST /libraries/trashed-files/restore`
    func libraryRecycleRestore(body: API.TrashedRestorePayload) async throws -> API.TrashedBatchResultView {
        return try await send("POST", "/libraries/trashed-files/restore", body: body)
    }

    /// 删除媒体库（不动磁盘文件；其订阅回落到该类型默认库；扫描/整理中锁定）
    /// `DELETE /libraries/{library_id}`
    func libraryDelete(libraryId: Int) async throws -> [String: API.JSONValue] {
        return try await send("DELETE", "/libraries/\(libraryId)")
    }

    /// 获取单个媒体库详情
    /// `GET /libraries/{library_id}`
    func libraryGet(libraryId: Int) async throws -> API.LibraryView {
        return try await send("GET", "/libraries/\(libraryId)")
    }

    /// 更新媒体库（类型创建后不可改；变更根路径时要求库空闲）
    /// `PUT /libraries/{library_id}`
    func libraryUpdate(libraryId: Int, body: API.LibraryPayload) async throws -> API.LibraryView {
        return try await send("PUT", "/libraries/\(libraryId)", body: body)
    }

    /// 生成整库的章节（可恢复后台作业；force=true 已有的也重新生成）
    /// `POST /libraries/{library_id}/chapter-images`
    func libraryChapterImagesGenerate(libraryId: Int, force: Bool? = nil) async throws -> [String: API.JSONValue] {
        var query: [URLQueryItem] = []
        if let force { query.append(URLQueryItem(name: "force", value: "\(force)")) }
        return try await send("POST", "/libraries/\(libraryId)/chapter-images", query: query)
    }

    /// 删除媒体库自定义封面（回落到自动拼贴）
    /// `DELETE /libraries/{library_id}/cover`
    func libraryCoverClear(libraryId: Int) async throws -> [String: API.JSONValue] {
        return try await send("DELETE", "/libraries/\(libraryId)/cover")
    }

    /// 设为该类型的默认库
    /// `POST /libraries/{library_id}/default-selection`
    func librarySetDefault(libraryId: Int) async throws -> API.LibraryView {
        return try await send("POST", "/libraries/\(libraryId)/default-selection")
    }

    /// 筛选面板的候选值与计数（每一维排除自身条件后算）
    /// `GET /libraries/{library_id}/facets`
    func libraryItemsFacets(libraryId: Int, tier: String? = nil, g: String? = nil, c: String? = nil, d: String? = nil, w: String? = nil, ratingGte: Double? = nil, rt: String? = nil, lang: String? = nil, res: String? = nil, hdr: Bool? = nil, stock: String? = nil, seriesKeys: String? = nil, actor: String? = nil) async throws -> API.LibraryFacetsView {
        var query: [URLQueryItem] = []
        if let tier { query.append(URLQueryItem(name: "tier", value: "\(tier)")) }
        if let g { query.append(URLQueryItem(name: "g", value: "\(g)")) }
        if let c { query.append(URLQueryItem(name: "c", value: "\(c)")) }
        if let d { query.append(URLQueryItem(name: "d", value: "\(d)")) }
        if let w { query.append(URLQueryItem(name: "w", value: "\(w)")) }
        if let ratingGte { query.append(URLQueryItem(name: "rating_gte", value: "\(ratingGte)")) }
        if let rt { query.append(URLQueryItem(name: "rt", value: "\(rt)")) }
        if let lang { query.append(URLQueryItem(name: "lang", value: "\(lang)")) }
        if let res { query.append(URLQueryItem(name: "res", value: "\(res)")) }
        if let hdr { query.append(URLQueryItem(name: "hdr", value: "\(hdr)")) }
        if let stock { query.append(URLQueryItem(name: "stock", value: "\(stock)")) }
        if let seriesKeys { query.append(URLQueryItem(name: "series_keys", value: "\(seriesKeys)")) }
        if let actor { query.append(URLQueryItem(name: "actor", value: "\(actor)")) }
        return try await send("GET", "/libraries/\(libraryId)/facets", query: query)
    }

    /// 预览整理计划：每个文件改成什么名、哪些跳过及原因（只读，不动磁盘）
    /// `POST /libraries/{library_id}/file-organization-preview`
    func workflowLibraryOrganizeFilesPreview(libraryId: Int) async throws -> API.OrganizePreviewView {
        return try await send("POST", "/libraries/\(libraryId)/file-organization-preview")
    }

    /// 开始整理：按规范命名批量改名归位（可恢复后台作业）
    /// `POST /libraries/{library_id}/file-organizations`
    func workflowLibraryOrganizeFilesStart(libraryId: Int) async throws -> API.OrganizeStartView {
        return try await send("POST", "/libraries/\(libraryId)/file-organizations")
    }

    /// 库内条目的图廊：海报 / 剧照 / 章节场景图按条目分组铺平（图床浏览模式数据源）
    /// `GET /libraries/{library_id}/gallery`
    func uiLibraryGallery(libraryId: Int, limit: Int? = nil, offset: Int? = nil, sort: String? = nil, order: String? = nil, g: String? = nil, c: String? = nil, d: String? = nil, w: String? = nil, ratingGte: Double? = nil, rt: String? = nil, lang: String? = nil, res: String? = nil, hdr: Bool? = nil, stock: String? = nil, seriesKeys: String? = nil, actor: String? = nil) async throws -> [API.LibraryGalleryGroupView] {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        if let sort { query.append(URLQueryItem(name: "sort", value: "\(sort)")) }
        if let order { query.append(URLQueryItem(name: "order", value: "\(order)")) }
        if let g { query.append(URLQueryItem(name: "g", value: "\(g)")) }
        if let c { query.append(URLQueryItem(name: "c", value: "\(c)")) }
        if let d { query.append(URLQueryItem(name: "d", value: "\(d)")) }
        if let w { query.append(URLQueryItem(name: "w", value: "\(w)")) }
        if let ratingGte { query.append(URLQueryItem(name: "rating_gte", value: "\(ratingGte)")) }
        if let rt { query.append(URLQueryItem(name: "rt", value: "\(rt)")) }
        if let lang { query.append(URLQueryItem(name: "lang", value: "\(lang)")) }
        if let res { query.append(URLQueryItem(name: "res", value: "\(res)")) }
        if let hdr { query.append(URLQueryItem(name: "hdr", value: "\(hdr)")) }
        if let stock { query.append(URLQueryItem(name: "stock", value: "\(stock)")) }
        if let seriesKeys { query.append(URLQueryItem(name: "series_keys", value: "\(seriesKeys)")) }
        if let actor { query.append(URLQueryItem(name: "actor", value: "\(actor)")) }
        return try await send("GET", "/libraries/\(libraryId)/gallery", query: query)
    }

    /// 海报墙的跳转索引（按标题：A-Z 首字母档；按内容时间：月份档）
    /// `GET /libraries/{library_id}/item-index`
    func uiLibraryItemsIndex(libraryId: Int, sort: String? = nil, order: String? = nil, granularity: String? = nil, g: String? = nil, c: String? = nil, d: String? = nil, w: String? = nil, ratingGte: Double? = nil, rt: String? = nil, lang: String? = nil, res: String? = nil, hdr: Bool? = nil, stock: String? = nil, seriesKeys: String? = nil, actor: String? = nil) async throws -> [API.LibraryIndexEntryView] {
        var query: [URLQueryItem] = []
        if let sort { query.append(URLQueryItem(name: "sort", value: "\(sort)")) }
        if let order { query.append(URLQueryItem(name: "order", value: "\(order)")) }
        if let granularity { query.append(URLQueryItem(name: "granularity", value: "\(granularity)")) }
        if let g { query.append(URLQueryItem(name: "g", value: "\(g)")) }
        if let c { query.append(URLQueryItem(name: "c", value: "\(c)")) }
        if let d { query.append(URLQueryItem(name: "d", value: "\(d)")) }
        if let w { query.append(URLQueryItem(name: "w", value: "\(w)")) }
        if let ratingGte { query.append(URLQueryItem(name: "rating_gte", value: "\(ratingGte)")) }
        if let rt { query.append(URLQueryItem(name: "rt", value: "\(rt)")) }
        if let lang { query.append(URLQueryItem(name: "lang", value: "\(lang)")) }
        if let res { query.append(URLQueryItem(name: "res", value: "\(res)")) }
        if let hdr { query.append(URLQueryItem(name: "hdr", value: "\(hdr)")) }
        if let stock { query.append(URLQueryItem(name: "stock", value: "\(stock)")) }
        if let seriesKeys { query.append(URLQueryItem(name: "series_keys", value: "\(seriesKeys)")) }
        if let actor { query.append(URLQueryItem(name: "actor", value: "\(actor)")) }
        return try await send("GET", "/libraries/\(libraryId)/item-index", query: query)
    }

    /// 条目转移的实时进度与最近一次结论
    /// `GET /libraries/{library_id}/item-transfer-status`
    func libraryItemsGetTransferStatus(libraryId: Int) async throws -> API.TransferStatusView {
        return try await send("GET", "/libraries/\(libraryId)/item-transfer-status")
    }

    /// 库内媒体条目的库存聚合（单库海报墙数据源）
    /// `GET /libraries/{library_id}/items`
    func libraryItemsList(libraryId: Int, sort: String? = nil, order: String? = nil, limit: Int? = nil, offset: Int? = nil, identity: String? = nil, g: String? = nil, c: String? = nil, d: String? = nil, w: String? = nil, ratingGte: Double? = nil, rt: String? = nil, lang: String? = nil, res: String? = nil, hdr: Bool? = nil, stock: String? = nil, seriesKeys: String? = nil, actor: String? = nil, badges: String? = nil) async throws -> [API.LibraryItemView] {
        var query: [URLQueryItem] = []
        if let sort { query.append(URLQueryItem(name: "sort", value: "\(sort)")) }
        if let order { query.append(URLQueryItem(name: "order", value: "\(order)")) }
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        if let identity { query.append(URLQueryItem(name: "identity", value: "\(identity)")) }
        if let g { query.append(URLQueryItem(name: "g", value: "\(g)")) }
        if let c { query.append(URLQueryItem(name: "c", value: "\(c)")) }
        if let d { query.append(URLQueryItem(name: "d", value: "\(d)")) }
        if let w { query.append(URLQueryItem(name: "w", value: "\(w)")) }
        if let ratingGte { query.append(URLQueryItem(name: "rating_gte", value: "\(ratingGte)")) }
        if let rt { query.append(URLQueryItem(name: "rt", value: "\(rt)")) }
        if let lang { query.append(URLQueryItem(name: "lang", value: "\(lang)")) }
        if let res { query.append(URLQueryItem(name: "res", value: "\(res)")) }
        if let hdr { query.append(URLQueryItem(name: "hdr", value: "\(hdr)")) }
        if let stock { query.append(URLQueryItem(name: "stock", value: "\(stock)")) }
        if let seriesKeys { query.append(URLQueryItem(name: "series_keys", value: "\(seriesKeys)")) }
        if let actor { query.append(URLQueryItem(name: "actor", value: "\(actor)")) }
        if let badges { query.append(URLQueryItem(name: "badges", value: "\(badges)")) }
        return try await send("GET", "/libraries/\(libraryId)/items", query: query)
    }

    /// 从磁盘彻底删除条目（整个刮削目录：视频+NFO+海报+字幕一起清除）
    /// `DELETE /libraries/{library_id}/items/{media_item_id}`
    func libraryItemsDelete(libraryId: Int, mediaItemId: Int, dryRun: Bool? = nil, options: String? = nil) async throws -> API.ItemDeleteResultView {
        var query: [URLQueryItem] = []
        if let dryRun { query.append(URLQueryItem(name: "dry_run", value: "\(dryRun)")) }
        if let options { query.append(URLQueryItem(name: "options", value: "\(options)")) }
        return try await send("DELETE", "/libraries/\(libraryId)/items/\(mediaItemId)", query: query)
    }

    /// 条目详情：基本信息 + NFO 本地刮削元数据 + 逐文件真实介质规格
    /// `GET /libraries/{library_id}/items/{media_item_id}`
    func libraryItemsGet(libraryId: Int, mediaItemId: Int) async throws -> API.LibraryItemDetailView {
        return try await send("GET", "/libraries/\(libraryId)/items/\(mediaItemId)")
    }

    /// 条目的候选海报/背景图/徽标列表（选图前先看这里）
    /// `GET /libraries/{library_id}/items/{media_item_id}/artwork/candidates`
    func libraryArtworkListCandidates(libraryId: Int, mediaItemId: Int) async throws -> API.ArtworkCandidatesView {
        return try await send("GET", "/libraries/\(libraryId)/items/\(mediaItemId)/artwork/candidates")
    }

    /// 选定海报/背景/徽标（当场落盘并覆盖媒体目录；此后刷新不再覆盖）
    /// `POST /libraries/{library_id}/items/{media_item_id}/artwork/select`
    func libraryArtworkSelect(libraryId: Int, mediaItemId: Int, body: API.ArtworkSelectPayload) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/\(libraryId)/items/\(mediaItemId)/artwork/select", body: body)
    }

    /// 重新生成单个条目的章节（全部重抓，可恢复后台作业）
    /// `POST /libraries/{library_id}/items/{media_item_id}/chapter-images`
    func libraryItemsRegenerateChapterImages(libraryId: Int, mediaItemId: Int) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/\(libraryId)/items/\(mediaItemId)/chapter-images")
    }

    /// 删除前预览：媒体库将删除什么，以及删除弹窗里的附加选项（各自勾上会发生什么）
    /// `GET /libraries/{library_id}/items/{media_item_id}/delete-preview`
    func libraryItemsDeletePreview(libraryId: Int, mediaItemId: Int, fileId: Int? = nil) async throws -> API.ItemDeletePreviewView {
        var query: [URLQueryItem] = []
        if let fileId { query.append(URLQueryItem(name: "file_id", value: "\(fileId)")) }
        return try await send("GET", "/libraries/\(libraryId)/items/\(mediaItemId)/delete-preview", query: query)
    }

    /// 剧集条目一季的分集清单（集名/简介/剧照 + 拥有状态，分集横滚区数据源）
    /// `GET /libraries/{library_id}/items/{media_item_id}/episodes`
    func libraryItemsListEpisodes(libraryId: Int, mediaItemId: Int, seasonNumber: Int) async throws -> API.SeasonEpisodesView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "season_number", value: "\(seasonNumber)"))
        return try await send("GET", "/libraries/\(libraryId)/items/\(mediaItemId)/episodes", query: query)
    }

    /// 从磁盘删除条目的单个文件（含同名 NFO/字幕/图片附属文件）
    /// `DELETE /libraries/{library_id}/items/{media_item_id}/files/{file_id}`
    func libraryItemsDeleteFile(libraryId: Int, mediaItemId: Int, fileId: Int, dryRun: Bool? = nil, options: String? = nil) async throws -> API.ItemDeleteResultView {
        var query: [URLQueryItem] = []
        if let dryRun { query.append(URLQueryItem(name: "dry_run", value: "\(dryRun)")) }
        if let options { query.append(URLQueryItem(name: "options", value: "\(options)")) }
        return try await send("DELETE", "/libraries/\(libraryId)/items/\(mediaItemId)/files/\(fileId)", query: query)
    }

    /// 立即清理一个待回收的文件（真删磁盘）
    /// `POST /libraries/{library_id}/items/{media_item_id}/files/{file_id}/purge`
    func libraryItemsPurgeFile(libraryId: Int, mediaItemId: Int, fileId: Int) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/\(libraryId)/items/\(mediaItemId)/files/\(fileId)/purge")
    }

    /// 把待回收的文件恢复为在位版本
    /// `POST /libraries/{library_id}/items/{media_item_id}/files/{file_id}/restore`
    func libraryItemsRestoreFile(libraryId: Int, mediaItemId: Int, fileId: Int) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/\(libraryId)/items/\(mediaItemId)/files/\(fileId)/restore")
    }

    /// 刷新单个条目的元数据（强制重刮 TMDB，可恢复后台作业）
    /// `POST /libraries/{library_id}/items/{media_item_id}/metadata/refresh`
    func libraryItemsRefreshMetadata(libraryId: Int, mediaItemId: Int) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/\(libraryId)/items/\(mediaItemId)/metadata/refresh")
    }

    /// 修正识别结果（预览）：重走识别链只出结论，不改台账
    /// `POST /libraries/{library_id}/items/{media_item_id}/reidentification-preview`
    func libraryItemsPreviewReidentification(libraryId: Int, mediaItemId: Int) async throws -> API.ReidentifyPreviewView {
        return try await send("POST", "/libraries/\(libraryId)/items/\(mediaItemId)/reidentification-preview")
    }

    /// 取消这部影片的分享，链接立刻失效
    /// `DELETE /libraries/{library_id}/items/{media_item_id}/share`
    func libraryItemsShareRevoke(libraryId: Int, mediaItemId: Int) async throws -> [String: API.JSONValue] {
        return try await send("DELETE", "/libraries/\(libraryId)/items/\(mediaItemId)/share")
    }

    /// 看这部影片当前的分享链接、密码和有效期
    /// `GET /libraries/{library_id}/items/{media_item_id}/share`
    func libraryItemsShareGet(libraryId: Int, mediaItemId: Int) async throws -> API.ShareView? {
        return try await send("GET", "/libraries/\(libraryId)/items/\(mediaItemId)/share")
    }

    /// 条目详情页的相似推荐（只在观看者可见的同类型库里挑）
    /// `GET /libraries/{library_id}/items/{media_item_id}/similar`
    func uiLibraryItemsSimilar(libraryId: Int, mediaItemId: Int, limit: Int? = nil, excludeSeries: Bool? = nil, badges: String? = nil) async throws -> [API.LibraryItemView] {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let excludeSeries { query.append(URLQueryItem(name: "exclude_series", value: "\(excludeSeries)")) }
        if let badges { query.append(URLQueryItem(name: "badges", value: "\(badges)")) }
        return try await send("GET", "/libraries/\(libraryId)/items/\(mediaItemId)/similar", query: query)
    }

    /// 预览条目转移：哪些目录/文件搬到目标库的什么位置（只读，不动磁盘）
    /// `GET /libraries/{library_id}/items/{media_item_id}/transfer-preview`
    func libraryItemsPreviewTransfer(libraryId: Int, mediaItemId: Int, targetLibraryId: Int) async throws -> API.TransferPreviewView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "target_library_id", value: "\(targetLibraryId)"))
        return try await send("GET", "/libraries/\(libraryId)/items/\(mediaItemId)/transfer-preview", query: query)
    }

    /// 转移条目到另一个媒体库：整个条目目录搬到目标库主根，台账随迁
    /// `POST /libraries/{library_id}/items/{media_item_id}/transfers`
    func libraryItemsTransfer(libraryId: Int, mediaItemId: Int, body: API.TransferPayload) async throws -> API.TransferStartView {
        return try await send("POST", "/libraries/\(libraryId)/items/\(mediaItemId)/transfers", body: body)
    }

    /// 整库刷新元数据：全部已识别条目重新刮削（可恢复后台作业）
    /// `POST /libraries/{library_id}/metadata/refresh`
    func libraryMetadataRefreshLibrary(libraryId: Int) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/\(libraryId)/metadata/refresh")
    }

    /// 整库元数据刷新的实时状态（进度 + 正在处理哪几部、各在什么阶段）
    /// `GET /libraries/{library_id}/metadata/refresh/progress`
    func libraryMetadataGetRefreshStatus(libraryId: Int) async throws -> API.MetadataRefreshView {
        return try await send("GET", "/libraries/\(libraryId)/metadata/refresh/progress")
    }

    /// 停止进行中的整库元数据刷新（已刷完的保留）
    /// `POST /libraries/{library_id}/metadata/refresh/stop`
    func libraryMetadataStopRefresh(libraryId: Int) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/\(libraryId)/metadata/refresh/stop")
    }

    /// 缺失清单：文件已不在磁盘的库存，按条目聚合
    /// `GET /libraries/{library_id}/missing`
    func libraryMissingList(libraryId: Int) async throws -> [API.MissingItemView] {
        return try await send("GET", "/libraries/\(libraryId)/missing")
    }

    /// 筛空时的放宽建议（只列救得回内容的条件）
    /// `GET /libraries/{library_id}/relax`
    func libraryItemsRelax(libraryId: Int, g: String? = nil, c: String? = nil, d: String? = nil, w: String? = nil, ratingGte: Double? = nil, rt: String? = nil, lang: String? = nil, res: String? = nil, hdr: Bool? = nil, stock: String? = nil, seriesKeys: String? = nil, actor: String? = nil) async throws -> API.LibraryRelaxView {
        var query: [URLQueryItem] = []
        if let g { query.append(URLQueryItem(name: "g", value: "\(g)")) }
        if let c { query.append(URLQueryItem(name: "c", value: "\(c)")) }
        if let d { query.append(URLQueryItem(name: "d", value: "\(d)")) }
        if let w { query.append(URLQueryItem(name: "w", value: "\(w)")) }
        if let ratingGte { query.append(URLQueryItem(name: "rating_gte", value: "\(ratingGte)")) }
        if let rt { query.append(URLQueryItem(name: "rt", value: "\(rt)")) }
        if let lang { query.append(URLQueryItem(name: "lang", value: "\(lang)")) }
        if let res { query.append(URLQueryItem(name: "res", value: "\(res)")) }
        if let hdr { query.append(URLQueryItem(name: "hdr", value: "\(hdr)")) }
        if let stock { query.append(URLQueryItem(name: "stock", value: "\(stock)")) }
        if let seriesKeys { query.append(URLQueryItem(name: "series_keys", value: "\(seriesKeys)")) }
        if let actor { query.append(URLQueryItem(name: "actor", value: "\(actor)")) }
        return try await send("GET", "/libraries/\(libraryId)/relax", query: query)
    }

    /// 扫描该库的根路径，把存量文件识别入账（后台执行）
    /// `POST /libraries/{library_id}/scan`
    func libraryScanStart(libraryId: Int, body: API.ScanStartPayload? = nil) async throws -> API.ScanResultView {
        return try await send("POST", "/libraries/\(libraryId)/scan", body: body)
    }

    /// 停止进行中的扫描（已入账的保留，剩余文件下次扫描继续）
    /// `POST /libraries/{library_id}/scan/stop`
    func libraryScanStop(libraryId: Int) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/libraries/\(libraryId)/scan/stop")
    }

    /// 列出对话框可选的全部模型（跨实例）
    /// `GET /llm/models`
    func llmModels(all: Bool? = nil) async throws -> [API.LlmModelOptionView] {
        var query: [URLQueryItem] = []
        if let all { query.append(URLQueryItem(name: "all", value: "\(all)")) }
        return try await send("GET", "/llm/models", query: query)
    }

    /// 成员列表（含能力开关与白名单摘要）
    /// `GET /members`
    func membersList() async throws -> [API.MemberView] {
        return try await send("GET", "/members")
    }

    /// 建或复用一个转码导出（1080p / 720p / 480p）
    /// `POST /offline/exports`
    func offlineExportsCreate(body: API.OfflineExportRequest) async throws -> API.OfflineExportView {
        return try await send("POST", "/offline/exports", body: body)
    }

    /// 下载完了：通知服务端可以回收导出
    /// `DELETE /offline/exports/{export_id}`
    func offlineExportsRelease(exportId: String) async throws -> Void {
        let _: API.JSONValue? = try await send("DELETE", "/offline/exports/\(exportId)")
    }

    /// 离线下载清单：一个播放单元打包所需的一切
    /// `GET /offline/manifest`
    func offlineManifest(fileId: Int) async throws -> API.OfflineManifestView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "file_id", value: "\(fileId)"))
        return try await send("GET", "/offline/manifest", query: query)
    }

    /// 一批文件的可选下载档位与预计大小（选档表单批量估大小）
    /// `POST /offline/profiles`
    func offlineProfiles(body: API.OfflineProfilesRequest) async throws -> API.OfflineProfilesView {
        return try await send("POST", "/offline/profiles", body: body)
    }

    /// 人物页：库内这个影人的档案与作品
    /// `GET /people/{tmdb_person_id}`
    func peopleShow(tmdbPersonId: Int) async throws -> API.PersonView {
        return try await send("GET", "/people/\(tmdbPersonId)")
    }

    /// 看此刻家里谁在看什么、用哪台设备、速度多快
    /// `GET /playback/activity`
    func playbackActivity(scope: String? = nil) async throws -> API.MediaActivityView {
        var query: [URLQueryItem] = []
        if let scope { query.append(URLQueryItem(name: "scope", value: "\(scope)")) }
        return try await send("GET", "/playback/activity", query: query)
    }

    /// 这部剧的片头自动跳 / 不再自动跳
    /// `PUT /playback/auto-skip/intro/{media_item_id}`
    func playbackAutoSkipIntroSet(mediaItemId: Int, body: API.PlaybackAutoSkipRequest) async throws -> Void {
        let _: API.JSONValue? = try await send("PUT", "/playback/auto-skip/intro/\(mediaItemId)", body: body)
    }

    /// 播放器客户端日志
    /// `POST /playback/client-log`
    func playbackClientLog(body: API.PlaybackClientLogPayload) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/playback/client-log", body: body)
    }

    /// 我的收藏
    /// `GET /playback/favorites`
    func playbackFavorites(limit: Int? = nil, offset: Int? = nil, unwatchedFirst: Bool? = nil, sort: String? = nil, order: String? = nil, badges: String? = nil) async throws -> API.FavoritesView {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        if let unwatchedFirst { query.append(URLQueryItem(name: "unwatched_first", value: "\(unwatchedFirst)")) }
        if let sort { query.append(URLQueryItem(name: "sort", value: "\(sort)")) }
        if let order { query.append(URLQueryItem(name: "order", value: "\(order)")) }
        if let badges { query.append(URLQueryItem(name: "badges", value: "\(badges)")) }
        return try await send("GET", "/playback/favorites", query: query)
    }

    /// 我的收藏 · 图廊：收藏作品的海报 / 剧照 / 章节场景图按作品分组铺平
    /// `GET /playback/favorites/gallery`
    func playbackFavoritesGallery(limit: Int? = nil, offset: Int? = nil, sort: String? = nil, order: String? = nil) async throws -> [API.LibraryGalleryGroupView] {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        if let sort { query.append(URLQueryItem(name: "sort", value: "\(sort)")) }
        if let order { query.append(URLQueryItem(name: "order", value: "\(order)")) }
        return try await send("GET", "/playback/favorites/gallery", query: query)
    }

    /// 原盘目录清单（目录直推）
    /// `GET /playback/files/{file_id}/disc`
    func playbackFileDiscList(fileId: Int, token: String) async throws -> API.PlaybackDiscListingView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "token", value: "\(token)"))
        return try await send("GET", "/playback/files/\(fileId)/disc", query: query)
    }

    /// 进度条缩略图索引
    /// `GET /playback/files/{file_id}/trickplay`
    func playbackFileTrickplay(fileId: Int, token: String) async throws -> API.TrickplayView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "token", value: "\(token)"))
        return try await send("GET", "/playback/files/\(fileId)/trickplay", query: query)
    }

    /// 翻看每一场播放的流水：谁、什么时候、看了什么、看了多久
    /// `GET /playback/history`
    func playbackHistory(limit: Int? = nil, before: Int? = nil, days: Int? = nil, memberId: Int? = nil, scope: String? = nil) async throws -> API.PlaybackHistoryView {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let before { query.append(URLQueryItem(name: "before", value: "\(before)")) }
        if let days { query.append(URLQueryItem(name: "days", value: "\(days)")) }
        if let memberId { query.append(URLQueryItem(name: "member_id", value: "\(memberId)")) }
        if let scope { query.append(URLQueryItem(name: "scope", value: "\(scope)")) }
        return try await send("GET", "/playback/history", query: query)
    }

    /// 播放页条目信息（标题/海报/库归属）
    /// `GET /playback/items/{media_item_id}`
    func playbackItemInfo(mediaItemId: Int) async throws -> API.PlaybackItemView {
        return try await send("GET", "/playback/items/\(mediaItemId)")
    }

    /// 播放页一季的分集清单（切集/上一集下一集数据源）
    /// `GET /playback/items/{media_item_id}/episodes`
    func playbackItemEpisodes(mediaItemId: Int, seasonNumber: Int) async throws -> API.SeasonEpisodesView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "season_number", value: "\(seasonNumber)"))
        return try await send("GET", "/playback/items/\(mediaItemId)/episodes", query: query)
    }

    /// 已看 / 收藏状态
    /// `GET /playback/marks`
    func playbackMarksGet(mediaItemId: Int, seasonNumber: Int? = nil, episodeNumber: Int? = nil) async throws -> API.PlaybackMarksView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "media_item_id", value: "\(mediaItemId)"))
        if let seasonNumber { query.append(URLQueryItem(name: "season_number", value: "\(seasonNumber)")) }
        if let episodeNumber { query.append(URLQueryItem(name: "episode_number", value: "\(episodeNumber)")) }
        return try await send("GET", "/playback/marks", query: query)
    }

    /// 标记已看 / 收藏
    /// `POST /playback/marks`
    func playbackMarksSet(body: API.PlaybackMarksRequest) async throws -> API.PlaybackMarksView {
        return try await send("POST", "/playback/marks", body: body)
    }

    /// 上报播放质量
    /// `POST /playback/metrics`
    func playbackMetricReport(body: API.PlaybackMetricPayload) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/playback/metrics", body: body)
    }

    /// 保存播放策略
    /// `PUT /playback/policy`
    func playbackPolicySet(body: API.PlaybackPolicyPayload) async throws -> API.PlaybackPolicyView {
        return try await send("PUT", "/playback/policy", body: body)
    }

    /// 上报观看进度
    /// `POST /playback/progress`
    func playbackProgress(body: API.PlaybackProgressRequest) async throws -> API.PlaybackStateView {
        return try await send("POST", "/playback/progress", body: body)
    }

    /// 续播点与记忆轨
    /// `GET /playback/resume`
    func playbackResume(mediaItemId: Int, seasonNumber: Int? = nil, episodeNumber: Int? = nil) async throws -> API.PlaybackStateView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "media_item_id", value: "\(mediaItemId)"))
        if let seasonNumber { query.append(URLQueryItem(name: "season_number", value: "\(seasonNumber)")) }
        if let episodeNumber { query.append(URLQueryItem(name: "episode_number", value: "\(episodeNumber)")) }
        return try await send("GET", "/playback/resume", query: query)
    }

    /// 结束播放
    /// `DELETE /playback/sessions/{session_id}`
    func playbackSessionStop(sessionId: String) async throws -> [String: API.JSONValue] {
        return try await send("DELETE", "/playback/sessions/\(sessionId)")
    }

    /// 播放会话诊断
    /// `GET /playback/sessions/{session_id}/diagnostics`
    func playbackSessionDiagnostics(sessionId: String, token: String) async throws -> API.PlaybackDiagnosticsView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "token", value: "\(token)"))
        return try await send("GET", "/playback/sessions/\(sessionId)/diagnostics", query: query)
    }

    /// 播放心跳
    /// `POST /playback/sessions/{session_id}/ping`
    func playbackSessionPing(sessionId: String) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/playback/sessions/\(sessionId)/ping")
    }

    /// 一段时间的观看总览：看了多久、多少场、看完率、活跃了几个人
    /// `GET /playback/stats/watch`
    func playbackStatsWatch(days: Int? = nil, tzOffset: Int? = nil, memberId: Int? = nil, scope: String? = nil) async throws -> API.PlaybackWatchStatsView {
        var query: [URLQueryItem] = []
        if let days { query.append(URLQueryItem(name: "days", value: "\(days)")) }
        if let tzOffset { query.append(URLQueryItem(name: "tz_offset", value: "\(tzOffset)")) }
        if let memberId { query.append(URLQueryItem(name: "member_id", value: "\(memberId)")) }
        if let scope { query.append(URLQueryItem(name: "scope", value: "\(scope)")) }
        return try await send("GET", "/playback/stats/watch", query: query)
    }

    /// 接下来继续
    /// `GET /playback/up-next`
    func playbackUpNext(limit: Int? = nil, thisDevice: Bool? = nil) async throws -> API.UpNextView {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let thisDevice { query.append(URLQueryItem(name: "this_device", value: "\(thisDevice)")) }
        return try await send("GET", "/playback/up-next", query: query)
    }

    /// 本机播放的观看记录（含离线补传），按编号幂等合并
    /// `POST /playback/viewings`
    func playbackViewings(body: API.PlaybackViewingsRequest) async throws -> API.PlaybackViewingsView {
        return try await send("POST", "/playback/viewings", body: body)
    }

    /// 我的通知开关与能收通知的设备
    /// `GET /push/me`
    func pushMeShow(libraryApp: Bool? = nil) async throws -> API.MyPushView {
        var query: [URLQueryItem] = []
        if let libraryApp { query.append(URLQueryItem(name: "library_app", value: "\(libraryApp)")) }
        return try await send("GET", "/push/me", query: query)
    }

    /// 恢复一部片的推送
    /// `DELETE /push/me/muted-items/{item_id}`
    func pushMeMutedRemove(itemId: Int, libraryApp: Bool? = nil) async throws -> API.MyPushView {
        var query: [URLQueryItem] = []
        if let libraryApp { query.append(URLQueryItem(name: "library_app", value: "\(libraryApp)")) }
        return try await send("DELETE", "/push/me/muted-items/\(itemId)", query: query)
    }

    /// 这部片不再提醒（长按通知的快捷操作；只关推送，订阅照常下载）
    /// `PUT /push/me/muted-items/{item_id}`
    func pushMeMutedAdd(itemId: Int, libraryApp: Bool? = nil) async throws -> API.MyPushView {
        var query: [URLQueryItem] = []
        if let libraryApp { query.append(URLQueryItem(name: "library_app", value: "\(libraryApp)")) }
        return try await send("PUT", "/push/me/muted-items/\(itemId)", query: query)
    }

    /// 改我的通知开关
    /// `PUT /push/me/preferences`
    func pushMePreferencesSet(libraryApp: Bool? = nil, body: API.PushPreferencesRequest) async throws -> API.MyPushView {
        var query: [URLQueryItem] = []
        if let libraryApp { query.append(URLQueryItem(name: "library_app", value: "\(libraryApp)")) }
        return try await send("PUT", "/push/me/preferences", query: query, body: body)
    }

    /// 清掉这台设备的推送登记
    /// `DELETE /push/me/registration`
    func pushMeRegistrationDelete() async throws -> Void {
        let _: API.JSONValue? = try await send("DELETE", "/push/me/registration")
    }

    /// App 登记推送（只接受 App 类设备自己的凭证）
    /// `PUT /push/me/registration`
    func pushMeRegistrationSet(body: API.PushRegistrationRequest) async throws -> API.PushRegistrationView {
        return try await send("PUT", "/push/me/registration", body: body)
    }

    /// 给我的设备发一条测试通知
    /// `POST /push/me/test`
    func pushMeTest() async throws -> API.PushTestView {
        return try await send("POST", "/push/me/test")
    }

    /// 刷片：取一页片段
    /// `GET /reels`
    func reelsFeed(seed: Int? = nil, offset: Int? = nil, limit: Int? = nil, modes: String? = nil, kind: String? = nil, g: String? = nil, c: String? = nil, d: String? = nil, w: String? = nil, ratingGte: Double? = nil, rt: String? = nil, lang: String? = nil, res: String? = nil, hdr: Bool? = nil, stock: String? = nil, seriesKeys: String? = nil, actor: String? = nil) async throws -> API.ReelFeedView {
        var query: [URLQueryItem] = []
        if let seed { query.append(URLQueryItem(name: "seed", value: "\(seed)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let modes { query.append(URLQueryItem(name: "modes", value: "\(modes)")) }
        if let kind { query.append(URLQueryItem(name: "kind", value: "\(kind)")) }
        if let g { query.append(URLQueryItem(name: "g", value: "\(g)")) }
        if let c { query.append(URLQueryItem(name: "c", value: "\(c)")) }
        if let d { query.append(URLQueryItem(name: "d", value: "\(d)")) }
        if let w { query.append(URLQueryItem(name: "w", value: "\(w)")) }
        if let ratingGte { query.append(URLQueryItem(name: "rating_gte", value: "\(ratingGte)")) }
        if let rt { query.append(URLQueryItem(name: "rt", value: "\(rt)")) }
        if let lang { query.append(URLQueryItem(name: "lang", value: "\(lang)")) }
        if let res { query.append(URLQueryItem(name: "res", value: "\(res)")) }
        if let hdr { query.append(URLQueryItem(name: "hdr", value: "\(hdr)")) }
        if let stock { query.append(URLQueryItem(name: "stock", value: "\(stock)")) }
        if let seriesKeys { query.append(URLQueryItem(name: "series_keys", value: "\(seriesKeys)")) }
        if let actor { query.append(URLQueryItem(name: "actor", value: "\(actor)")) }
        return try await send("GET", "/reels", query: query)
    }

    /// 刷片：上报事件
    /// `POST /reels/events`
    func reelsEvents(body: API.ReelEventBatch) async throws -> API.ReelEventResult {
        return try await send("POST", "/reels/events", body: body)
    }

    /// 刷片：筛选菜单的候选值与计数（每一维排除自身条件后算）
    /// `GET /reels/facets`
    func reelsFacets(kind: String? = nil, g: String? = nil, c: String? = nil, d: String? = nil, w: String? = nil, ratingGte: Double? = nil, rt: String? = nil, lang: String? = nil, res: String? = nil, hdr: Bool? = nil, stock: String? = nil, seriesKeys: String? = nil, actor: String? = nil) async throws -> API.ReelFacetsView {
        var query: [URLQueryItem] = []
        if let kind { query.append(URLQueryItem(name: "kind", value: "\(kind)")) }
        if let g { query.append(URLQueryItem(name: "g", value: "\(g)")) }
        if let c { query.append(URLQueryItem(name: "c", value: "\(c)")) }
        if let d { query.append(URLQueryItem(name: "d", value: "\(d)")) }
        if let w { query.append(URLQueryItem(name: "w", value: "\(w)")) }
        if let ratingGte { query.append(URLQueryItem(name: "rating_gte", value: "\(ratingGte)")) }
        if let rt { query.append(URLQueryItem(name: "rt", value: "\(rt)")) }
        if let lang { query.append(URLQueryItem(name: "lang", value: "\(lang)")) }
        if let res { query.append(URLQueryItem(name: "res", value: "\(res)")) }
        if let hdr { query.append(URLQueryItem(name: "hdr", value: "\(hdr)")) }
        if let stock { query.append(URLQueryItem(name: "stock", value: "\(stock)")) }
        if let seriesKeys { query.append(URLQueryItem(name: "series_keys", value: "\(seriesKeys)")) }
        if let actor { query.append(URLQueryItem(name: "actor", value: "\(actor)")) }
        return try await send("GET", "/reels/facets", query: query)
    }

    /// 大图预告：一部片停留后原地播放的那一段
    /// `GET /reels/preview/{media_item_id}`
    func reelsPreview(mediaItemId: Int, source: String? = nil, season: Int? = nil, episode: Int? = nil, modes: String? = nil) async throws -> API.ReelItemView? {
        var query: [URLQueryItem] = []
        if let source { query.append(URLQueryItem(name: "source", value: "\(source)")) }
        if let season { query.append(URLQueryItem(name: "season", value: "\(season)")) }
        if let episode { query.append(URLQueryItem(name: "episode", value: "\(episode)")) }
        if let modes { query.append(URLQueryItem(name: "modes", value: "\(modes)")) }
        return try await send("GET", "/reels/preview/\(mediaItemId)", query: query)
    }

    /// 读取刮削与整理配置
    /// `GET /scrape/config`
    func scrapeShow() async throws -> API.ScrapeConfigView {
        return try await send("GET", "/scrape/config")
    }

    /// 完整地区表（供「更多地区」搜索面板）
    /// `GET /scrape/country-options`
    func scrapeCountries() async throws -> [API.CountryOption] {
        return try await send("GET", "/scrape/country-options")
    }

    /// 完整语种表（供「更多语言」搜索面板）
    /// `GET /scrape/language-options`
    func scrapeLanguages() async throws -> [API.LanguageOption] {
        return try await send("GET", "/scrape/language-options")
    }

    /// 本地图片画质的磁盘估算（按当前媒体库的图片张数）
    /// `GET /scrape/storage-estimate`
    func scrapeStorageEstimate() async throws -> API.ImageStorageEstimateView {
        return try await send("GET", "/scrape/storage-estimate")
    }

    /// 媒体库名称、别名、拼音及人物搜索（相关度排序，稳定分页）
    /// `GET /search/library`
    func searchLibrary(q: String? = nil, personId: Int? = nil, limit: Int? = nil, cursor: String? = nil) async throws -> API.LibrarySearchView {
        var query: [URLQueryItem] = []
        if let q { query.append(URLQueryItem(name: "q", value: "\(q)")) }
        if let personId { query.append(URLQueryItem(name: "person_id", value: "\(personId)")) }
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let cursor { query.append(URLQueryItem(name: "cursor", value: "\(cursor)")) }
        return try await send("GET", "/search/library", query: query)
    }

    /// 按片名搜索 TMDB、豆瓣或全部影视来源
    /// `POST /search/titles`
    func searchTitles(body: API.TitleSearchPayload) async throws -> API.TitleSearchView {
        return try await send("POST", "/search/titles", body: body)
    }

    /// 这台服务器的访问地址（内网 / 外网）
    /// `GET /server/addresses`
    func appAddressesList() async throws -> API.ServerAddressesView {
        return try await send("GET", "/server/addresses")
    }

    /// 最近会话列表（按最后活跃时间倒序）
    /// `GET /sessions`
    func sessionList(limit: Int? = nil, offset: Int? = nil, scope: String? = nil) async throws -> [API.SessionSummary] {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: "\(limit)")) }
        if let offset { query.append(URLQueryItem(name: "offset", value: "\(offset)")) }
        if let scope { query.append(URLQueryItem(name: "scope", value: "\(scope)")) }
        return try await send("GET", "/sessions", query: query)
    }

    /// 开始新会话，或向已有会话发送用户消息
    /// `POST /sessions`
    func sessionStart(body: API.SessionStartPayload) async throws -> API.SessionMessageAcceptedView {
        return try await send("POST", "/sessions", body: body)
    }

    /// 删除会话（转录文件与索引一并删除）
    /// `DELETE /sessions/{session_id}`
    func sessionDelete(sessionId: String) async throws -> [String: API.JSONValue] {
        return try await send("DELETE", "/sessions/\(sessionId)")
    }

    /// 重命名会话
    /// `PATCH /sessions/{session_id}`
    func sessionRename(sessionId: String, body: API.SessionRenamePayload) async throws -> API.SessionSummary {
        return try await send("PATCH", "/sessions/\(sessionId)", body: body)
    }

    /// 从已有上下文创建独立的新会话
    /// `POST /sessions/{session_id}/fork`
    func sessionFork(sessionId: String) async throws -> API.SessionTranscriptView {
        return try await send("POST", "/sessions/\(sessionId)/fork")
    }

    /// 重新提交指定用户消息（可替换问题内容）
    /// `POST /sessions/{session_id}/retry`
    func sessionRetry(sessionId: String, body: API.SessionRetryPayload) async throws -> API.SessionMessageAcceptedView {
        return try await send("POST", "/sessions/\(sessionId)/retry", body: body)
    }

    /// 停止会话当前消息的模型处理
    /// `POST /sessions/{session_id}/stop`
    func sessionStop(sessionId: String) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/sessions/\(sessionId)/stop")
    }

    /// 分享页播放器的条目信息
    /// `GET /share/{slug}/playback/items/{media_item_id}`
    func sharePlaybackItem(mediaItemId: Int, slug: String) async throws -> API.PlaybackItemView {
        return try await send("GET", "/share/\(slug)/playback/items/\(mediaItemId)")
    }

    /// 分享页播放器的分集清单
    /// `GET /share/{slug}/playback/items/{media_item_id}/episodes`
    func sharePlaybackItemEpisodes(mediaItemId: Int, slug: String, seasonNumber: Int) async throws -> API.SeasonEpisodesView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "season_number", value: "\(seasonNumber)"))
        return try await send("GET", "/share/\(slug)/playback/items/\(mediaItemId)/episodes", query: query)
    }

    /// 分享页播放心跳（只刷新活动页的实时会话，不落任何观看状态）
    /// `POST /share/{slug}/playback/progress`
    func sharePlaybackProgress(slug: String, body: API.PlaybackProgressRequest) async throws -> API.PlaybackStateView {
        return try await send("POST", "/share/\(slug)/playback/progress", body: body)
    }

    /// 分享页开始播放
    /// `POST /share/{slug}/playback/sessions`
    func sharePlaybackSessionStart(slug: String, body: API.PlaybackSessionRequest) async throws -> API.PlaybackSessionView {
        return try await send("POST", "/share/\(slug)/playback/sessions", body: body)
    }

    /// 分享页结束播放
    /// `DELETE /share/{slug}/playback/sessions/{session_id}`
    func sharePlaybackSessionStop(sessionId: String, slug: String) async throws -> [String: API.JSONValue] {
        return try await send("DELETE", "/share/\(slug)/playback/sessions/\(sessionId)")
    }

    /// 分享页播放会话诊断
    /// `GET /share/{slug}/playback/sessions/{session_id}/diagnostics`
    func sharePlaybackSessionDiagnostics(sessionId: String, slug: String, token: String) async throws -> API.PlaybackDiagnosticsView {
        var query: [URLQueryItem] = []
        query.append(URLQueryItem(name: "token", value: "\(token)"))
        return try await send("GET", "/share/\(slug)/playback/sessions/\(sessionId)/diagnostics", query: query)
    }

    /// 分享页播放心跳
    /// `POST /share/{slug}/playback/sessions/{session_id}/ping`
    func sharePlaybackSessionPing(sessionId: String, slug: String) async throws -> [String: API.JSONValue] {
        return try await send("POST", "/share/\(slug)/playback/sessions/\(sessionId)/ping")
    }

    /// 列出当前所有还有效的分享链接
    /// `GET /shares`
    func sharesList() async throws -> [API.ShareView] {
        return try await send("GET", "/shares")
    }

    /// 按 id 取消一条分享，链接立刻失效
    /// `DELETE /shares/{share_id}`
    func sharesRevoke(shareId: Int) async throws -> [String: API.JSONValue] {
        return try await send("DELETE", "/shares/\(shareId)")
    }

    /// 我的提示状态（事件计数 + 各提示的展示/作废记录）
    /// `GET /tips/state`
    func tipsStateShow() async throws -> API.TipStateView {
        return try await send("GET", "/tips/state")
    }

    /// 记一次提示展示（展示次数 +1）
    /// `POST /tips/{tip_id}/displays`
    func tipsDisplaysRecord(tipId: String) async throws -> API.TipRecordView {
        return try await send("POST", "/tips/\(tipId)/displays")
    }

    /// 作废一条提示（以后不再出现；已作废的保留第一次的原因）
    /// `POST /tips/{tip_id}/invalidate`
    func tipsInvalidate(tipId: String, body: API.InvalidateTipRequest? = nil) async throws -> API.TipRecordView {
        return try await send("POST", "/tips/\(tipId)/invalidate", body: body)
    }

    /// 发现页展示编排（分区引用与呈现方式）
    /// `GET /ui/discovery/{media_type}`
    func uiDiscoveryGet(mediaType: API.MediaKind, provider: API.MediaSource? = nil) async throws -> API.DiscoveryPageView {
        var query: [URLQueryItem] = []
        if let provider { query.append(URLQueryItem(name: "provider", value: "\(provider)")) }
        return try await send("GET", "/ui/discovery/\(mediaType)", query: query)
    }

    /// 读取界面偏好（按页面分组的样式设定）
    /// `GET /ui/preferences`
    func uiPrefsShow() async throws -> API.UiPreferencesSetting {
        return try await send("GET", "/ui/preferences")
    }

    /// 保存界面偏好（整体覆盖）
    /// `PUT /ui/preferences`
    func uiPrefsUpdate(body: API.UiPreferencesSettingInput) async throws -> API.UiPreferencesSetting {
        return try await send("PUT", "/ui/preferences", body: body)
    }

}
