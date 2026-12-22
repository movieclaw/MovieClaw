// 已发布的 MovieClaw App（v0.54 及更早）里与订阅接口有关的数据模型，原样冻结。
// 现在的 App 不再有订阅功能，但旧版 App 还在用户手机上：服务端改订阅接口时要保证它们仍能解析。
import Foundation

extension API {
    /// 投递路由预检（订阅弹窗选库时的即时提示）。
    /// 与真实投递的三级兜底 + 映射守门同源判定，把"下载完成后能不能进库"
    /// 这个问题在订阅那一刻就回答掉，而不是等投递失败/落点告警才暴露。
    struct DispatchPreviewView: Codable, Hashable, Sendable {
        /// 投递路由：监听导入目录 / 直接下载进库 / 下载器默认目录
        var mode: String
        /// movieclaw 视角的投递基底目录
        var path: String?
        /// 条目目录的完整路径预览（按生效的命名模板渲染）。前端展示「直接下载到 …」时必须用它，不要自己拼「标题 (年份)」——命名模板可全局/按库自定义，自己拼会与真实落点不一致
        var entryDir: String?
        /// 命中自定义目录规则时的整理落点：下载完成后整理到该目录（不直接入库），文件外部流转回库根后才入账
        var stagingPath: String?
        /// 解析出的目标库（前端预选用）
        var libraryId: Int?
        var libraryName: String?
        var downloaderName: String?
        /// 收藏范围路由结论：true=命中声明库 / false=默认库兜底；未走路由为 null
        var routeMatched: Bool?
        var routeReasonKey: String?
        var routeReasonParams: [String: API.JSONValue]?
        /// 路由理由（中文整句，弹窗徽标直接展示）
        var routeReason: String?
        /// 按规则组适用范围自动选出的规则组（与 route_* 同条件：走了路由才有）
        var ruleSetId: Int?
        var ruleSetName: String?
        /// true=命中某组适用范围 / false=默认规则组兜底
        var ruleSetMatched: Bool?
        var ruleSetReasonKey: String?
        var ruleSetReasonParams: [String: API.JSONValue]?
        /// 选组理由（中文整句，弹窗与模拟一单直接展示）
        var ruleSetReason: String?
        /// 按当前配置投递能否顺利入库
        var ok: Bool
        var warningKey: String?
        var warningParams: [String: API.JSONValue]?
        /// 不 ok 时的中文指引
        var warning: String?

        enum CodingKeys: String, CodingKey {
            case mode
            case path
            case entryDir = "entry_dir"
            case stagingPath = "staging_path"
            case libraryId = "library_id"
            case libraryName = "library_name"
            case downloaderName = "downloader_name"
            case routeMatched = "route_matched"
            case routeReasonKey = "route_reason_key"
            case routeReasonParams = "route_reason_params"
            case routeReason = "route_reason"
            case ruleSetId = "rule_set_id"
            case ruleSetName = "rule_set_name"
            case ruleSetMatched = "rule_set_matched"
            case ruleSetReasonKey = "rule_set_reason_key"
            case ruleSetReasonParams = "rule_set_reason_params"
            case ruleSetReason = "rule_set_reason"
            case ok
            case warningKey = "warning_key"
            case warningParams = "warning_params"
            case warning
        }
    }

    /// 待确认的集数提示：站点或豆瓣显示本季比现在追的更多集。
    struct EpisodeHintView: Codable, Hashable, Sendable {
        var seasonNumber: Int
        var tmdbCount: Int
        var floor: Int?
        /// 建议集数（站点与豆瓣证据取大）
        var suggested: Int
        /// 站点种子出现的最大集号
        var siteEpisode: Int?
        /// 给出该集号的种子标题
        var siteTitle: String?
        /// 豆瓣标注的集数
        var doubanCount: Int?

        enum CodingKeys: String, CodingKey {
            case seasonNumber = "season_number"
            case tmdbCount = "tmdb_count"
            case floor
            case suggested
            case siteEpisode = "site_episode"
            case siteTitle = "site_title"
            case doubanCount = "douban_count"
        }
    }

    /// 「调整集数」编辑器的一行：订阅范围内的一季。
    struct EpisodeSeasonView: Codable, Hashable, Sendable {
        var seasonNumber: Int
        /// TMDB 已录到的最大集号
        var tmdbCount: Int
        /// 已设的集数下限；null=以 TMDB 为准
        var floor: Int?

        enum CodingKeys: String, CodingKey {
            case seasonNumber = "season_number"
            case tmdbCount = "tmdb_count"
            case floor
        }
    }

    struct EpisodeWindowView: Codable, Hashable, Sendable {
        var seasonNumber: Int
        /// 从第几集起（含）
        var start: Int
        /// 订阅到第几集（含）；null=不设上界，新集照常纳入
        var end: Int?
        /// 本季已录集数（TMDB 最大集号与集数下限取大）
        var total: Int
        /// 这一季是否在播（剧还在播且是最近开播的季）；end 为 null 时在播读作「最新 N 集」，完结读作「从第 N 集起」。旧服务端没有
        var airing: Bool?

        enum CodingKeys: String, CodingKey {
            case seasonNumber = "season_number"
            case start
            case end
            case total
            case airing
        }
    }

    /// 弹层与列表共用的条目摘要。
    struct MediaBrief: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var kind: API.MediaKind
        var tmdbId: Int
        var doubanId: String?
        var title: String
        var originalTitle: String
        /// 国际英文名；「手动选种」与中文名、原名一起搜
        var englishTitle: String?
        var year: Int?
        /// 完整海报 URL（按配置的图床基址拼好）
        var posterUrl: String?
        /// 宽幅剧照 URL（w1280，沉浸场景可换 original 档）
        var backdropUrl: String?
        /// 片名 Logo URL（透明底 PNG）；没有时前端显示文字片名
        var logoUrl: String?
        var status: String?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case kind
            case tmdbId = "tmdb_id"
            case doubanId = "douban_id"
            case title
            case originalTitle = "original_title"
            case englishTitle = "english_title"
            case year
            case posterUrl = "poster_url"
            case backdropUrl = "backdrop_url"
            case logoUrl = "logo_url"
            case status
        }
    }

    /// 内容形态：电影 / 剧集 / 其他视频 / 图片（docs/design/library-other-kind.md 3.1、
    /// library-photo-kind.md 2.1）。
    /// ``movie`` 与 ``tv`` 的取值与 TMDB 的路径段一致，在 ``source=tmdb`` 的
    /// 识别/刮削路径里可直接拼接 URL；``video`` 是没有结构假设的单本视频
    /// （家庭录像、自录内容），``photo`` 是单张图片（照片、截图），两者都只在
    /// 本地来源下出现，永远不会进 TMDB 请求。形态描述结构，不描述题材也不
    /// 描述来源。
    typealias MediaKind = String

    /// 列表页进度：total = 工单总数，wanted 子集是缺口，imported 是已入库终态。
    struct ProgressView: Codable, Hashable, Sendable {
        var total: Int
        var wanted: Int
        var grabbed: Int
        var downloaded: Int
        var imported: Int
        var upgrading: Int

        enum CodingKeys: String, CodingKey {
            case total
            case wanted
            case grabbed
            case downloaded
            case imported
            case upgrading
        }
    }

    /// 一集最近一次成功投递所使用资源的发布→发现→提交时间链。
    struct ResourceTimingView: Codable, Hashable, Sendable {
        var siteId: String
        var torrentId: String
        var publishTime: String?
        var firstSeenAt: String?
        var submittedAt: String
        var publishToSeenSeconds: Int?
        var seenToSubmitSeconds: Int?
        var publishToSubmitSeconds: Int?
        var dryRun: Bool

        enum CodingKeys: String, CodingKey {
            case siteId = "site_id"
            case torrentId = "torrent_id"
            case publishTime = "publish_time"
            case firstSeenAt = "first_seen_at"
            case submittedAt = "submitted_at"
            case publishToSeenSeconds = "publish_to_seen_seconds"
            case seenToSubmitSeconds = "seen_to_submit_seconds"
            case publishToSubmitSeconds = "publish_to_submit_seconds"
            case dryRun = "dry_run"
        }
    }

    /// 弹层季选择器的一行：季号 + 播出进度 + 库存进度。
    struct SeasonOverview: Codable, Hashable, Sendable {
        var seasonNumber: Int
        var name: String
        var airDate: String?
        var episodeCount: Int?
        /// 已播集数（air_date<=今天）
        var airedCount: Int
        /// 媒体库已有的集数（库存 H）
        var ownedCount: Int

        enum CodingKeys: String, CodingKey {
            case seasonNumber = "season_number"
            case name
            case airDate = "air_date"
            case episodeCount = "episode_count"
            case airedCount = "aired_count"
            case ownedCount = "owned_count"
        }
    }

    /// 订阅详情：这部作品的字幕要求，「这次先下原版」之后追问看不看得懂要用。
    struct SmartSubtitleView: Codable, Hashable, Sendable {
        var language: String
        var languageLabel: String
        var line: String
        var understood: Bool

        enum CodingKeys: String, CodingKey {
            case language
            case languageLabel = "language_label"
            case line
            case understood
        }
    }

    /// 完整创建工作流结果：订阅本身以及管理员可见的下载路由预检。
    struct SubscriptionCreateView: Codable, Hashable, Sendable {
        var subscription: API.SubscriptionDetailView
        /// 管理员可见的下载与入库路由预检；成员调用时为空
        var downloadRouting: API.DispatchPreviewView?

        enum CodingKeys: String, CodingKey {
            case subscription
            case downloadRouting = "download_routing"
        }
    }

    struct SubscriptionDetailView: Codable, Hashable, Sendable {
        var id: Int
        var media: API.MediaBrief
        var status: String
        var selectedSeasons: [Int]
        var followFuture: Bool
        /// 规则组 id；智能模式为 0（兼容旧客户端整数契约），以 selection_mode 为准
        var ruleSetId: Int
        var selectionMode: String?
        var smartPolicy: [String: API.JSONValue]?
        var smartStatus: String?
        /// 入库目标库；null=该类型默认库
        var libraryId: Int?
        var progress: API.ProgressView
        /// 剧集按季收录统计；电影或无需展示时为空
        var seasonCollection: [API.SeasonOverview]
        /// 被订阅上限截断的季（订阅到第几集 / 本季共几集）；有内容时订阅不会判「已收齐」，用户可以继续订阅；没有上限或电影为 null
        var episodeWindows: [API.EpisodeWindowView]?
        var createdAt: String
        var updatedAt: String
        var wanted: [API.WantedView]
        /// 剧集订阅范围内各季的 TMDB 集数与集数下限；电影为 null
        var episodeSeasons: [API.EpisodeSeasonView]?
        /// 待确认的集数提示；有提示时订阅不会判「已收齐」；电影为 null
        var episodeHints: [API.EpisodeHintView]?
        /// 当前观看者能否调整这条订阅（改季、暂停、立即搜索、洗版、手动选种）：超管与发起人为 true；只关注不发起的成员为 false，只能取消关注
        var canManage: Bool
        /// 资源发布时间预测正在后台刷新（订阅创建/调整/恢复后的几秒内）；为 true 时 wanted[].release_forecast 可能还是旧值或空值，稍后重取即可
        var forecastPending: Bool
        /// 智能订阅的字幕要求；中文、语言未知或规则模式为 null
        var smartSubtitle: API.SmartSubtitleView?
        /// 智能订阅的画质按哪条习惯，如「按「韩国的剧」的习惯」
        var smartQualityNote: String?

        enum CodingKeys: String, CodingKey {
            case id
            case media
            case status
            case selectedSeasons = "selected_seasons"
            case followFuture = "follow_future"
            case ruleSetId = "rule_set_id"
            case selectionMode = "selection_mode"
            case smartPolicy = "smart_policy"
            case smartStatus = "smart_status"
            case libraryId = "library_id"
            case progress
            case seasonCollection = "season_collection"
            case episodeWindows = "episode_windows"
            case createdAt = "created_at"
            case updatedAt = "updated_at"
            case wanted
            case episodeSeasons = "episode_seasons"
            case episodeHints = "episode_hints"
            case canManage = "can_manage"
            case forecastPending = "forecast_pending"
            case smartSubtitle = "smart_subtitle"
            case smartQualityNote = "smart_quality_note"
        }
    }

    struct SubscriptionView: Codable, Hashable, Sendable {
        var id: Int
        var media: API.MediaBrief
        var status: String
        var selectedSeasons: [Int]
        var followFuture: Bool
        /// 规则组 id；智能模式为 0（兼容旧客户端整数契约），以 selection_mode 为准
        var ruleSetId: Int
        var selectionMode: String?
        var smartPolicy: [String: API.JSONValue]?
        var smartStatus: String?
        /// 入库目标库；null=该类型默认库
        var libraryId: Int?
        var progress: API.ProgressView
        /// 剧集按季收录统计；电影或无需展示时为空
        var seasonCollection: [API.SeasonOverview]
        /// 被订阅上限截断的季（订阅到第几集 / 本季共几集）；有内容时订阅不会判「已收齐」，用户可以继续订阅；没有上限或电影为 null
        var episodeWindows: [API.EpisodeWindowView]?
        var createdAt: String
        var updatedAt: String

        enum CodingKeys: String, CodingKey {
            case id
            case media
            case status
            case selectedSeasons = "selected_seasons"
            case followFuture = "follow_future"
            case ruleSetId = "rule_set_id"
            case selectionMode = "selection_mode"
            case smartPolicy = "smart_policy"
            case smartStatus = "smart_status"
            case libraryId = "library_id"
            case progress
            case seasonCollection = "season_collection"
            case episodeWindows = "episode_windows"
            case createdAt = "created_at"
            case updatedAt = "updated_at"
        }
    }

    /// 一轮洗版的逐集体检结果。
    struct UpgradeRunUnitView: Codable, Hashable, Sendable {
        var seasonNumber: Int
        var episodeNumber: Int
        /// 可洗已排期 / 已达目标 / 洗版在途 / 无法识别当前版本 / 缺失走补缺
        var state: String
        /// 当前版本档位标签；未入库/无法识别为 null
        var currentLabel: String?
        /// 洗版目标档位标签
        var targetLabel: String

        enum CodingKeys: String, CodingKey {
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case state
            case currentLabel = "current_label"
            case targetLabel = "target_label"
        }
    }

    /// 一轮洗版的体检报告（同步返回的一次性快照，不落库）。
    struct UpgradeRunView: Codable, Hashable, Sendable {
        var targetLabel: String
        /// 本轮实际生效的规则组；智能模式为 0（兼容旧客户端整数契约）
        var ruleSetId: Int
        /// 中文摘要句，前端直接展示
        var summary: String
        var counts: [String: Int]
        var units: [API.UpgradeRunUnitView]

        enum CodingKeys: String, CodingKey {
            case targetLabel = "target_label"
            case ruleSetId = "rule_set_id"
            case summary
            case counts
            case units
        }
    }

    /// 单元的洗版派生状态（docs/design/quality-upgrade.md §8.3/§9）。
    /// 只在"已入库且规则组配置了洗版目标"的单元上出现；标签由后端用统一的
    /// 档位阶梯生成，前端零拼接直接展示。
    struct WantedUpgradeView: Codable, Hashable, Sendable {
        /// 是否洗版中（可证明低于目标且未熔断）
        var active: Bool
        /// 当前版本档位标签（如「1080p WEB-DL」）
        var currentLabel: String
        /// 洗版目标档位标签（如「1080p Remux」）
        var targetLabel: String
        /// 已洗版搜索次数
        var searchAttempts: Int
        /// 无法确认档位：证明不了低于目标也证明不了已达标——不参与自动洗版，可手动选种替换（§13.8）
        var indeterminate: Bool

        enum CodingKeys: String, CodingKey {
            case active
            case currentLabel = "current_label"
            case targetLabel = "target_label"
            case searchAttempts = "search_attempts"
            case indeterminate
        }
    }

    struct WantedView: Codable, Hashable, Sendable {
        var id: Int
        var seasonNumber: Int
        var episodeNumber: Int
        var status: String
        var airDate: String?
        var priority: Int
        var infoHash: String?
        var nextSearchAt: String?
        var searchAttempts: Int
        var lastSearchAt: String?
        var releaseForecast: [String: API.JSONValue]?
        var resourceTiming: API.ResourceTimingView?
        var grabbedAt: String?
        var downloadedAt: String?
        var importedAt: String?
        var lastRejectReason: String?
        var grabTitle: String?
        var upgrade: API.WantedUpgradeView?
        var selectionState: [String: API.JSONValue]?
        var selectionVersion: Int?
        var provisional: Bool?

        enum CodingKeys: String, CodingKey {
            case id
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case status
            case airDate = "air_date"
            case priority
            case infoHash = "info_hash"
            case nextSearchAt = "next_search_at"
            case searchAttempts = "search_attempts"
            case lastSearchAt = "last_search_at"
            case releaseForecast = "release_forecast"
            case resourceTiming = "resource_timing"
            case grabbedAt = "grabbed_at"
            case downloadedAt = "downloaded_at"
            case importedAt = "imported_at"
            case lastRejectReason = "last_reject_reason"
            case grabTitle = "grab_title"
            case upgrade
            case selectionState = "selection_state"
            case selectionVersion = "selection_version"
            case provisional
        }
    }
}
