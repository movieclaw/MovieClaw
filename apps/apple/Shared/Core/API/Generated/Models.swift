// 由 apps/apple/scripts/gen_api.py 生成，勿手改。重新生成见脚本头部说明。
import Foundation

nonisolated extension API {
    /// 浏览器当前持有的一个账号（GET /auth/accounts 列表项）。
    struct AccountView: Codable, Hashable, Sendable {
        var username: String
        var nickname: String
        /// 头像相对 URL；未上传过为空
        var avatarUrl: String?
        /// admin=超级管理员；member=成员
        var role: String
        /// 是否为当前激活账号（列表里恰有一个为 true）
        var active: Bool

        enum CodingKeys: String, CodingKey {
            case username
            case nickname
            case avatarUrl = "avatar_url"
            case role
            case active
        }
    }

    /// 一条正在进行的整文件下载（播放器的离线缓存）。
    struct ActiveFileDownloadView: Codable, Hashable, Sendable {
        var deviceId: String
        var revocable: Bool
        var memberName: String
        var client: String
        var deviceName: String
        var media: API.MediaActivityTarget?
        var fileName: String
        var sizeBytes: Int
        var bytesSent: Int
        var rateBytesPerSecond: Double
        var connections: Int
        var positionBytes: Int
        var progressPercent: Int?
        var startedAt: String

        enum CodingKeys: String, CodingKey {
            case deviceId = "device_id"
            case revocable
            case memberName = "member_name"
            case client
            case deviceName = "device_name"
            case media
            case fileName = "file_name"
            case sizeBytes = "size_bytes"
            case bytesSent = "bytes_sent"
            case rateBytesPerSecond = "rate_bytes_per_second"
            case connections
            case positionBytes = "position_bytes"
            case progressPercent = "progress_percent"
            case startedAt = "started_at"
        }
    }

    /// 一台设备正在进行的播放会话。
    struct ActivePlaybackSessionView: Codable, Hashable, Sendable {
        var deviceId: String
        var revocable: Bool
        var memberName: String
        var client: String
        var deviceName: String
        var clientVersion: String
        var media: API.MediaActivityTarget
        var positionMs: Int?
        var durationMs: Int?
        var progressPercent: Int?
        var paused: Bool
        var playMethod: String
        var rateBytesPerSecond: Double?
        var bytesSent: Int?
        var connections: Int
        var file: API.PlaybackFileSpec?
        var delivery: API.PlaybackDeliveryView?
        var startedAt: String
        var lastReportAt: String

        enum CodingKeys: String, CodingKey {
            case deviceId = "device_id"
            case revocable
            case memberName = "member_name"
            case client
            case deviceName = "device_name"
            case clientVersion = "client_version"
            case media
            case positionMs = "position_ms"
            case durationMs = "duration_ms"
            case progressPercent = "progress_percent"
            case paused
            case playMethod = "play_method"
            case rateBytesPerSecond = "rate_bytes_per_second"
            case bytesSent = "bytes_sent"
            case connections
            case file
            case delivery
            case startedAt = "started_at"
            case lastReportAt = "last_report_at"
        }
    }

    /// 本地刮削（NFO）的一位演员。
    struct ActorView: Codable, Hashable, Sendable {
        var name: String
        var role: String?
        /// 头像地址（NFO 里的图床 URL）
        var thumbUrl: String?
        /// TMDB 影人 ID；有值时前端把这一格链到人物页
        var tmdbPersonId: Int?

        enum CodingKeys: String, CodingKey {
            case name
            case role
            case thumbUrl = "thumb_url"
            case tmdbPersonId = "tmdb_person_id"
        }
    }

    /// 「更换图片」弹层里的一张候选（docs/design/metadata.md 6.3）。
    struct ArtworkCandidateView: Codable, Hashable, Sendable {
        /// 图片路径（选定时原样回传）：TMDB 为相对路径，Fanart.tv 为图床绝对地址
        var filePath: String
        /// 缩略预览地址（图床小图，前端经代理加载）
        var previewUrl: String
        var width: Int?
        var height: Int?
        /// 图上文字的语言；null=无文字（背景首选这类）
        var language: String?
        var voteAverage: Double?
        var voteCount: Int?
        /// 图片来源
        var source: String
        /// Fanart.tv 的点赞数（仅 Fanart 图）
        var likes: Int?
        /// 在用但不在本次候选里（旧策略选的 / 上游下架 / 来源没取到）：语言与热度未知
        var unlisted: Bool

        enum CodingKeys: String, CodingKey {
            case filePath = "file_path"
            case previewUrl = "preview_url"
            case width
            case height
            case language
            case voteAverage = "vote_average"
            case voteCount = "vote_count"
            case source
            case likes
            case unlisted
        }
    }

    /// 条目的全部候选图，按与自动选图一致的规则排序。
    /// ``current_*`` 是**实际在用**的图路径（前端据此标「当前」）——不能用
    /// "列表第一张"推断：策略升级前刮的条目、手动锁定的条目、TMDB 新增更高票
    /// 的图，三种情况下第一张都不是在用的那张。
    struct ArtworkCandidatesView: Codable, Hashable, Sendable {
        var posters: [API.ArtworkCandidateView]
        var backdrops: [API.ArtworkCandidateView]
        /// 片名徽标（透明底 PNG，镜像为 clearlogo.png）
        var logos: [API.ArtworkCandidateView]
        /// 当前在用的海报路径
        var currentPoster: String?
        /// 当前在用的背景路径
        var currentBackdrop: String?
        /// 当前在用的徽标路径；null=没有（TMDB 无合适徽标）
        var currentLogo: String?
        /// 海报已手动选定，刷新不覆盖
        var posterLocked: Bool
        /// 背景已手动选定，刷新不覆盖
        var backdropLocked: Bool
        /// 徽标已手动选定，刷新不覆盖
        var logoLocked: Bool
        /// Fanart.tv 候选的状态：ok=已混入候选 / not_configured=还没填 Key / invalid=Key 已失效 / error=这次没取到 / none=不适用
        var fanart: String

        enum CodingKeys: String, CodingKey {
            case posters
            case backdrops
            case logos
            case currentPoster = "current_poster"
            case currentBackdrop = "current_backdrop"
            case currentLogo = "current_logo"
            case posterLocked = "poster_locked"
            case backdropLocked = "backdrop_locked"
            case logoLocked = "logo_locked"
            case fanart
        }
    }

    /// 选图请求：kind 指哪种图；file_path 为 null 表示恢复自动选图。
    struct ArtworkSelectPayload: Codable, Hashable, Sendable {
        /// poster=海报 / backdrop=背景图 / logo=片名徽标
        var kind: String
        /// 候选里的 file_path（TMDB 相对路径或 Fanart.tv 图床地址）；null=解锁并恢复自动选图
        var filePath: String?

        enum CodingKeys: String, CodingKey {
            case kind
            case filePath = "file_path"
        }
    }

    struct AudioPlanView: Codable, Hashable, Sendable {
        var action: String
        var trackRef: String?
        var codec: String?
        var channels: Int?
        var downmix: Bool

        enum CodingKeys: String, CodingKey {
            case action
            case trackRef = "track_ref"
            case codec
            case channels
            case downmix
        }
    }

    /// 一条音轨（ffprobe 探测；字段 None=该项探不出）。
    struct AudioStreamView: Codable, Hashable, Sendable {
        var codec: String?
        /// 编码档次（如 DTS-HD MA），比 codec 更贴近用户认知
        var profile: String?
        var channels: Int?
        /// 声道布局（如 5.1(side)）
        var channelLayout: String?
        /// 语言标签（ISO 639，如 chi/eng）
        var language: String?
        var title: String?
        var `default`: Bool

        enum CodingKeys: String, CodingKey {
            case codec
            case profile
            case channels
            case channelLayout = "channel_layout"
            case language
            case title
            case `default`
        }
    }

    struct AudioSupportIn: Codable, Hashable, Sendable {
        var codec: String
        var maxChannels: Int?

        enum CodingKeys: String, CodingKey {
            case codec
            case maxChannels = "max_channels"
        }
    }

    /// 文件里的一条可选音轨。给播放器渲染音轨菜单用——只有候选列表在手，
    /// 前端才能让用户换轨；`audio.track_ref` 说的是「这次放的是哪条」。
    struct AudioTrackView: Codable, Hashable, Sendable {
        var ref: String
        var codec: String?
        var channels: Int?
        var language: String?
        var isDefault: Bool

        enum CodingKeys: String, CodingKey {
            case ref
            case codec
            case channels
            case language
            case isDefault = "is_default"
        }
    }

    /// 首次初始化：创建超级管理员账号。
    struct BootstrapRequest: Codable, Hashable, Sendable {
        /// 管理员用户名
        var username: String
        /// 管理员密码，至少 8 位
        var password: String

        enum CodingKeys: String, CodingKey {
            case username
            case password
        }
    }

    /// 首次初始化状态及公开的原生设备登录能力，不包含账号或凭据信息。
    struct BootstrapStatus: Codable, Hashable, Sendable {
        var initialized: Bool
        /// 服务端接受的原生 App 设备类型；旧服务端可能不提供
        var nativeDeviceKinds: [String]?

        enum CodingKeys: String, CodingKey {
            case initialized
            case nativeDeviceKinds = "native_device_kinds"
        }
    }

    struct CalibratePayload: Codable, Hashable, Sendable {
        var filename: String

        enum CodingKeys: String, CodingKey {
            case filename
        }
    }

    struct CalibrateResultView: Codable, Hashable, Sendable {
        var ok: Bool
        var message: String
        var scale: Double?
        var offsetMs: Int?
        var score: Double?
        var messageKey: String?
        var params: [String: API.JSONValue]?

        enum CodingKeys: String, CodingKey {
            case ok
            case message
            case scale
            case offsetMs = "offset_ms"
            case score
            case messageKey = "message_key"
            case params
        }
    }

    struct ChangePasswordRequest: Codable, Hashable, Sendable {
        /// 当前密码（校验身份）
        var oldPassword: String
        /// 新密码，至少 8 位
        var newPassword: String
        /// 同时注销命令行、转码器与手工令牌。默认保留：它们常年无人值守，改个密码就停转码很难排查；怀疑密码泄露时应勾上
        var signOutPaired: Bool?

        enum CodingKeys: String, CodingKey {
            case oldPassword = "old_password"
            case newPassword = "new_password"
            case signOutPaired = "sign_out_paired"
        }
    }

    /// 整库生成章节的作业状态（docs/design/video-chapters.md §4.5）。
    /// 章节作业是低优先级后台 Job，点了菜单后常要排在扫描/刷新后面才跑；随库
    /// 列表一并返回（见 LibraryView.chapter_job），管理页才能显示"排队中 /
    /// 生成到第几个"，用户不必去活动页找。只投影未完成态，跑完即 null。
    struct ChapterJobView: Codable, Hashable, Sendable {
        var jobId: String
        /// Job 未完成态原词：queued / running / cancelling …
        var status: String
        /// 已处理文件数（含失败）
        var processed: Int
        var total: Int
        /// 生成失败的文件数
        var failed: Int
        /// 0-100；排队中或分母未知为 null
        var percent: Double?
        /// 已请求停止，正在收尾
        var stopping: Bool

        enum CodingKeys: String, CodingKey {
            case jobId = "job_id"
            case status
            case processed
            case total
            case failed
            case percent
            case stopping
        }
    }

    /// 一个章节（docs/design/video-chapters.md §4.6）：详情页「场景」横排的一张卡。
    struct ChapterView: Codable, Hashable, Sendable {
        /// 章节序号（0 起），与 Jellyfin 章节图路由的 index 同义
        var index: Int
        /// 章节起点（毫秒）
        var startMs: Int
        /// 章节终点（毫秒）；末章无终点时为 null
        var endMs: Int?
        /// 场景图上那一帧的真实时间（毫秒）；跳播用它，无图时为 null（退回 start_ms）
        var frameMs: Int?
        /// 章节标题；合成章节与无名章节为 null
        var title: String?
        /// 是否按时长合成（容器里没有内嵌章节）
        var synthetic: Bool
        /// 场景图地址（本地资产相对路径）；未生成为 null
        var imageUrl: String?

        enum CodingKeys: String, CodingKey {
            case index
            case startMs = "start_ms"
            case endMs = "end_ms"
            case frameMs = "frame_ms"
            case title
            case synthetic
            case imageUrl = "image_url"
        }
    }

    /// 整组认领：一次把多个待识别文件挂到同一个 TMDB 条目。
    /// 季集号默认不在这里指定——每个文件沿用扫描时已从文件名解析出的季集号，
    /// 这正是"一部剧几十集一次认领"能成立的前提。季号解析不出的一组（待识别
    /// 分类 ``unit_unresolved``）用 ``season_number`` 统一指定季号，集号照旧沿用。
    struct ClaimBatchPayload: Codable, Hashable, Sendable {
        /// 待识别文件 id 数组（来自待识别清单接口），如 [101,102]
        var fileIds: [Int]
        /// Discover 返回的 TMDB 影视条目稳定引用，如 tmdb:tv:1396
        var titleRef: String
        /// 整组统一指定的季号（剧集；0=特别篇）；缺省沿用各文件解析出的季号
        var seasonNumber: Int?

        enum CodingKeys: String, CodingKey {
            case fileIds = "file_ids"
            case titleRef = "title_ref"
            case seasonNumber = "season_number"
        }
    }

    /// 客户端解码能力快照。前端探测后随决策请求上送，并缓存在 localStorage。
    struct ClientCapabilityIn: Codable, Hashable, Sendable {
        var video: [API.VideoSupportIn]?
        var audio: [API.AudioSupportIn]?
        var containers: [String]?
        var hdrPassthrough: Bool?
        var mse: String?
        var isMobile: Bool?
        var nativeHls: Bool?
        var universal: Bool?
        var discImage: Bool?
        var discFolder: Bool?
        var blurayClips: Bool?
        var localTracks: Bool?
        var dolbyVisionProfiles: [Int]?
        var dolbyVisionBaseLayerProfiles: [Int]?
        var dolbyVisionRecordAudit: Bool?
        var mp4SampleLimit: Int?
        var hevcTranscode: Bool?
        var pgsOverlay: Bool?

        enum CodingKeys: String, CodingKey {
            case video
            case audio
            case containers
            case hdrPassthrough = "hdr_passthrough"
            case mse
            case isMobile = "is_mobile"
            case nativeHls = "native_hls"
            case universal
            case discImage = "disc_image"
            case discFolder = "disc_folder"
            case blurayClips = "bluray_clips"
            case localTracks = "local_tracks"
            case dolbyVisionProfiles = "dolby_vision_profiles"
            case dolbyVisionBaseLayerProfiles = "dolby_vision_base_layer_profiles"
            case dolbyVisionRecordAudit = "dolby_vision_record_audit"
            case mp4SampleLimit = "mp4_sample_limit"
            case hevcTranscode = "hevc_transcode"
            case pgsOverlay = "pgs_overlay"
        }
    }

    struct CloudConnectionView: Codable, Hashable, Sendable {
        var instanceId: String
        var instanceName: String
        /// 打了掩码的账号标识，如 y•••@gmail.com
        var accountDisplay: String
        var connectedAt: String?
        var lastRenewAt: String?
        var tokenExpiresAt: String?
        var scopes: [String]
        var capabilities: [String]
        var limits: [String: Int]

        enum CodingKeys: String, CodingKey {
            case instanceId = "instance_id"
            case instanceName = "instance_name"
            case accountDisplay = "account_display"
            case connectedAt = "connected_at"
            case lastRenewAt = "last_renew_at"
            case tokenExpiresAt = "token_expires_at"
            case scopes
            case capabilities
            case limits
        }
    }

    struct CloudDisconnectRequest: Codable, Hashable, Sendable {
        /// 云端连不上时只删除本地凭证
        var force: Bool?

        enum CodingKeys: String, CodingKey {
            case force
        }
    }

    struct CloudDisconnectView: Codable, Hashable, Sendable {
        /// revoked：在官网解绑或账号已删除
        var reason: String
        var message: String
        var at: String?

        enum CodingKeys: String, CodingKey {
            case reason
            case message
            case at
        }
    }

    /// 库的一个网盘根目录（docs/design/cloud-storage.md §3.2）。
    struct CloudFolderPayload: Codable, Hashable, Sendable {
        /// 网盘账号 id
        var accountId: Int
        /// 网盘目录 id（目录选择器给的）
        var remoteDirId: String
        /// 网盘上的路径，如「影视/电影」（展示用）
        var displayPath: String
        /// 主根在这个网盘目录：新内容落在这里（上传后本地腾空），此时 root_paths 的第一项是本地暂存目录。每库至多一个
        var isPrimary: Bool?

        enum CodingKeys: String, CodingKey {
            case accountId = "account_id"
            case remoteDirId = "remote_dir_id"
            case displayPath = "display_path"
            case isPrimary = "is_primary"
        }
    }

    /// 最近一次纳管 / 复查这个网盘目录的结果。
    struct CloudFolderReportView: Codable, Hashable, Sendable {
        var finishedAt: String
        /// 用时（秒）
        var seconds: Double
        /// 调用网盘接口的次数
        var calls: Int
        /// 视频文件数
        var videos: Int
        /// 已识别
        var identified: Int
        /// 待认领（没认出来的）
        var pending: Int
        /// 跳过的：disc=原盘目录、iso=光盘镜像、extra=样片与花絮（一期不纳管）
        var skipped: [String: Int]
        /// 扫描中途停止了（数字不完整）
        var cancelled: Bool

        enum CodingKeys: String, CodingKey {
            case finishedAt = "finished_at"
            case seconds
            case calls
            case videos
            case identified
            case pending
            case skipped
            case cancelled
        }
    }

    struct CloudFolderView: Codable, Hashable, Sendable {
        var id: Int
        var accountId: Int
        var accountName: String
        /// 网盘类型
        var backend: String
        /// 网盘名；插件不在时就是类型值
        var backendTitle: String
        var remoteDirId: String
        var displayPath: String
        var isPrimary: Bool
        /// 台账里在位的纳管文件数
        var fileCount: Int
        /// 上次纳管或复查的时间；没列过为 null
        var listedAt: String?
        var report: API.CloudFolderReportView?

        enum CodingKeys: String, CodingKey {
            case id
            case accountId = "account_id"
            case accountName = "account_name"
            case backend
            case backendTitle = "backend_title"
            case remoteDirId = "remote_dir_id"
            case displayPath = "display_path"
            case isPrimary = "is_primary"
            case fileCount = "file_count"
            case listedAt = "listed_at"
            case report
        }
    }

    struct CloudNoticeView: Codable, Hashable, Sendable {
        var id: String
        /// info / warning
        var level: String
        var message: String

        enum CodingKeys: String, CodingKey {
            case id
            case level
            case message
        }
    }

    struct CloudPairingRequest: Codable, Hashable, Sendable {
        /// 服务器名称
        var instanceName: String?

        enum CodingKeys: String, CodingKey {
            case instanceName = "instance_name"
        }
    }

    struct CloudPairingView: Codable, Hashable, Sendable {
        var userCode: String
        var verificationUri: String
        var verificationUriComplete: String
        /// verification_uri_complete 的二维码（SVG data URL）
        var qrcodeImage: String
        var expiresAt: String
        /// pending / denied / expired / error
        var status: String
        var message: String?
        var instanceName: String

        enum CodingKeys: String, CodingKey {
            case userCode = "user_code"
            case verificationUri = "verification_uri"
            case verificationUriComplete = "verification_uri_complete"
            case qrcodeImage = "qrcode_image"
            case expiresAt = "expires_at"
            case status
            case message
            case instanceName = "instance_name"
        }
    }

    struct CloudSettingsRequest: Codable, Hashable, Sendable {
        var reportStats: Bool

        enum CodingKeys: String, CodingKey {
            case reportStats = "report_stats"
        }
    }

    struct CloudStatusView: Codable, Hashable, Sendable {
        /// disconnected / pairing / connected
        var state: String
        /// 已连接时：ok / unreachable / expired / unsupported
        var health: String?
        var healthMessage: String?
        var cloudUrl: String
        /// 设置了 MOVIECLAW_CLOUD_URL
        var customCloudUrl: Bool
        /// 连接时默认的服务器名称
        var serverName: String
        var pairing: API.CloudPairingView?
        var connection: API.CloudConnectionView?
        var lastDisconnect: API.CloudDisconnectView?
        var reportStats: Bool
        var lastReport: [String: API.JSONValue]?
        var lastReportAt: String?
        var notices: [API.CloudNoticeView]

        enum CodingKeys: String, CodingKey {
            case state
            case health
            case healthMessage = "health_message"
            case cloudUrl = "cloud_url"
            case customCloudUrl = "custom_cloud_url"
            case serverName = "server_name"
            case pairing
            case connection
            case lastDisconnect = "last_disconnect"
            case reportStats = "report_stats"
            case lastReport = "last_report"
            case lastReportAt = "last_report_at"
            case notices
        }
    }

    /// 主根在网盘的库正在往网盘传的进度（docs/design/cloud-storage.md §5）。
    struct CloudUploadView: Codable, Hashable, Sendable {
        var jobId: String
        /// 任务状态：queued / running / retry_wait / blocked …
        var status: String
        /// 已传完的文件数
        var processed: Int
        /// 这一轮要传的文件数（含已传完的）
        var total: Int
        /// 其中秒传的个数
        var rapid: Int
        /// 没传成的个数
        var failed: Int
        /// 当前文件的进度（%）
        var percent: Double?
        /// 当前在做什么（一句话）
        var message: String

        enum CodingKeys: String, CodingKey {
            case jobId = "job_id"
            case status
            case processed
            case total
            case rapid
            case failed
            case percent
            case message
        }
    }

    /// 合集卡片的一张封面图。
    /// 合集自己没有图，封面就是成员的海报。由服务端在列合集时一并给出——否则
    /// 客户端要为每个合集再请求一次成员才画得出卡片，一屏合集就是一屏请求。
    struct CollectionCover: Codable, Hashable, Sendable {
        var url: String
        var blur: String?

        enum CodingKeys: String, CodingKey {
            case url
            case blur
        }
    }

    /// 手动合集的成员操作：加入与排序共用这一个形状。
    struct CollectionItemsPayload: Codable, Hashable, Sendable {
        /// 作品 id 列表。加入时是「要加的这些」，排序时是「新的先后顺序」
        var mediaItemIds: [Int]?

        enum CodingKeys: String, CodingKey {
            case mediaItemIds = "media_item_ids"
        }
    }

    /// 创建 / 更新合集的请求体。不传的字段一律「不改动」。
    struct CollectionPayload: Codable, Hashable, Sendable {
        /// 展示名
        var name: String?
        /// 所属库（创建时必给）
        var libraryId: Int?
        /// 收录规则；给空表 = 改成名单驱动（配合 item_ids 快照）
        var rules: [API.JSONValue]?
        /// 合集内默认排序
        var sort: String?
        var visibility: String?
        /// 隐藏 / 取消隐藏（自动合集删不掉，只能藏；藏了要能放回来）
        var hidden: Bool?
        /// 固定名单（「固定当前这 N 部」就是把此刻的命中集快照过来）；给了它就是名单驱动的合集
        var itemIds: [Int]?
        /// 创建时把 rules 此刻的命中集固化成名单（此后不再自动收录）。客户端因此不必把上千个 id 回传一遍——它要表达的本来就是「就这一批」，而不是「这一批具体是哪些」
        var snapshot: Bool?

        enum CodingKeys: String, CodingKey {
            case name
            case libraryId = "library_id"
            case rules
            case sort
            case visibility
            case hidden
            case itemIds = "item_ids"
            case snapshot
        }
    }

    /// 系列合集的「已有 N / 共 M」与缺片名单（docs/design/library-series-collections.md 6.5）。
    /// 只在合集详情页展示，**不上卡片**——一屏几十个红色角标是压迫感不是帮助。
    struct CollectionSeriesView: Codable, Hashable, Sendable {
        var seriesName: String?
        /// 库里已有几部
        var ownedCount: Int
        /// 这个系列一共几部（TMDB 档案）
        var total: Int
        /// 系列官方海报
        var imageUrl: String?
        var parts: [API.SeriesPartView]
        /// 拉到上游档案了吗；false=没配 TMDB / 网络不通 / 本地系列没有上游档案
        var available: Bool

        enum CodingKeys: String, CodingKey {
            case seriesName = "series_name"
            case ownedCount = "owned_count"
            case total
            case imageUrl = "image_url"
            case parts
            case available
        }
    }

    /// 一个合集。形态（规则驱动 / 名单驱动、可不可改）是**推导**出来的，不是存的。
    struct CollectionView: Codable, Hashable, Sendable {
        var id: Int
        var name: String
        /// 所属库；null=跨库合集
        var libraryId: Int?
        /// 收录规则，与 library.match_rules 同构
        var rules: [API.JSONValue]
        /// 合集内默认排序
        var sort: String
        /// household=全家可见 / private=只有我
        var visibility: String
        /// 内置合集标识；null=用户创建
        var builtin: String?
        /// 当前观看者能不能改规则与名单（用户创建的合集，且 manageable 为真）
        var editable: Bool
        /// 当前观看者能不能管理这个合集（改名、排序、可见性、隐藏、删除）：超管恒为真；成员只能管理自己的私有合集与自己建的全家合集
        var manageable: Bool
        /// 规则驱动（会自己长）还是名单驱动（固定）
        var ruleDriven: Bool
        /// 当前可见成员数
        var itemCount: Int
        /// 封面取哪部作品；null=取首个成员
        var coverItemId: Int?
        /// 封面素材（前若干个成员的海报）；由服务端取，客户端不必为每个合集再请求一次成员
        var covers: [API.CollectionCover]
        /// 合集从哪来：user=用户自建 / builtin=内置 / series=按作品系列自动生成
        var kind: String
        /// 已隐藏（自动合集的「删除」落成墓碑）
        var hidden: Bool
        var position: Int

        enum CodingKeys: String, CodingKey {
            case id
            case name
            case libraryId = "library_id"
            case rules
            case sort
            case visibility
            case builtin
            case editable
            case manageable
            case ruleDriven = "rule_driven"
            case itemCount = "item_count"
            case coverItemId = "cover_item_id"
            case covers
            case kind
            case hidden
            case position
        }
    }

    struct CountryOption: Codable, Hashable, Sendable {
        /// ISO 3166-1 地区码（CN / US …）
        var code: String
        /// 按请求语言显示的地区名；中文保留 TMDB native_name
        var name: String

        enum CodingKeys: String, CodingKey {
            case code
            case name
        }
    }

    /// 这次删除会删掉的网盘文件（cloud-storage.md §10）。
    struct DeleteCloudView: Codable, Hashable, Sendable {
        /// 网盘名（多个网盘时用顿号连起来）
        var backendTitle: String
        /// 要删的网盘文件数
        var files: Int
        /// 这些文件的大小
        var bytes: Int
        /// 网盘有回收站：删的是进网盘回收站，还能在网盘里还原
        var recycleBin: Bool
        /// 文件在只读的后端上：这次删除会被拒绝，要到对方那里删
        var readOnly: Bool?

        enum CodingKeys: String, CodingKey {
            case backendTitle = "backend_title"
            case files
            case bytes
            case recycleBin = "recycle_bin"
            case readOnly = "read_only"
        }
    }

    /// 「这不是独立作品」：摘掉身份锚并忽略，不动磁盘。
    /// 花絮/预告/片段被高置信错挂到别的影片时用它——用户要表达的不是"改挂
    /// 到条目 Y"，而是"它根本不该是个条目"。可在「已忽略」里恢复。
    struct DetachPayload: Codable, Hashable, Sendable {
        /// 要摘掉身份的台账行 id 数组
        var fileIds: [Int]

        enum CodingKeys: String, CodingKey {
            case fileIds = "file_ids"
        }
    }

    /// 客户端发起接入请求。
    /// 刻意**没有权限字段**：客户端只声明自己是什么形态、叫什么名字，
    /// 能做什么由批准者决定。
    struct DeviceAuthorizeRequest: Codable, Hashable, Sendable {
        /// 客户端形态：worker（转码 Worker）、cli（命令行 / Agent）、tvos（Apple TV App）、macos（Mac App）、windows（Windows App）、androidtv（Android TV App）
        var clientType: String
        /// 设备名，批准页上给人看的，如 'Yi的Mac-mini'
        var clientName: String
        /// 客户端安装标识：同一台机器重新配对时替换旧凭证，而不是越积越多
        var installationId: String?
        /// 系统与架构，如 'macOS 26.0 · arm64'
        var platform: String?
        /// 客户端版本
        var clientVersion: String?

        enum CodingKeys: String, CodingKey {
            case clientType = "client_type"
            case clientName = "client_name"
            case installationId = "installation_id"
            case platform
            case clientVersion = "client_version"
        }
    }

    /// 接入请求的回执。``user_code`` 给人看，``device_code`` 用于兑换。
    struct DeviceAuthorizeView: Codable, Hashable, Sendable {
        /// 配对码，客户端显示给用户，在网页上核对
        var userCode: String
        /// 兑换凭据，仅客户端持有，不得展示给用户
        var deviceCode: String
        /// 批准页地址（不带配对码，用户需手动输入）
        var verificationUri: String
        /// 带配对码的批准页地址：打开即显示这一条请求，客户端应优先打开它
        var verificationUriComplete: String
        /// 建议的轮询间隔（秒），不要比这更快
        var interval: Int
        /// 配对码有效期（秒），超时需重新发起
        var expiresIn: Int

        enum CodingKeys: String, CodingKey {
            case userCode = "user_code"
            case deviceCode = "device_code"
            case verificationUri = "verification_uri"
            case verificationUriComplete = "verification_uri_complete"
            case interval
            case expiresIn = "expires_in"
        }
    }

    /// 当前请求所用的登录设备（「当前设备」标记、``mclaw status`` 回显用）。
    struct DeviceBrief: Codable, Hashable, Sendable {
        var id: String
        /// web / ios / tvos / macos / android / cli / worker / manual
        var kind: String
        var name: String

        enum CodingKeys: String, CodingKey {
            case id
            case kind
            case name
        }
    }

    struct DeviceCleanupItem: Codable, Hashable, Sendable {
        /// 设备 ID（与设备列表同一套）
        var id: String
        /// 设备名
        var name: String
        /// 主人的昵称
        var ownerNickname: String

        enum CodingKeys: String, CodingKey {
            case id
            case name
            case ownerNickname = "owner_nickname"
        }
    }

    struct DeviceCleanupRequest: Codable, Hashable, Sendable {
        /// 注销多少天没用过的设备
        var inactiveDays: Int
        /// 超管：清理全部成员的设备（否则只清自己的）
        var all: Bool?
        /// 只列出会被注销的设备，不真的注销
        var dryRun: Bool?

        enum CodingKeys: String, CodingKey {
            case inactiveDays = "inactive_days"
            case all
            case dryRun = "dry_run"
        }
    }

    struct DeviceCleanupView: Codable, Hashable, Sendable {
        /// 会被（或已被）注销的设备
        var devices: [API.DeviceCleanupItem]

        enum CodingKeys: String, CodingKey {
            case devices
        }
    }

    /// 原生 App 登录时自报的设备信息。
    struct DeviceClientInfo: Codable, Hashable, Sendable {
        /// App 平台
        var kind: String
        /// App 安装标识（存在系统钥匙串）：同一台设备同一个人重新登录时替换旧凭证
        var installationId: String
        /// 设备名，如 'iPhone Air'；用户之后可改名
        var name: String?
        /// 系统与机型，如 'iOS 26.0 · iPhone18,4'
        var platform: String?
        /// App 版本
        var clientVersion: String?

        enum CodingKeys: String, CodingKey {
            case kind
            case installationId = "installation_id"
            case name
            case platform
            case clientVersion = "client_version"
        }
    }

    /// 原生 App 用账号密码登录，换一枚设备令牌。
    struct DeviceLoginRequest: Codable, Hashable, Sendable {
        var username: String
        var password: String
        var client: API.DeviceClientInfo

        enum CodingKeys: String, CodingKey {
            case username
            case password
            case client
        }
    }

    /// App 登录成功：设备令牌（明文仅此一次）+ 这台设备 + 当前身份。
    struct DeviceLoginView: Codable, Hashable, Sendable {
        /// 设备令牌明文；存进系统钥匙串，服务端只存哈希
        var token: String
        var device: API.LoginDeviceView
        var session: API.SessionView

        enum CodingKeys: String, CodingKey {
            case token
            case device
            case session
        }
    }

    /// App 设备能不能收到推送（docs/design/cloud-push.md §4）。界面只在不是 ok 时提示。
    struct DevicePushView: Codable, Hashable, Sendable {
        /// ok / unsupported_build / permission_denied / no_channel / bad_token / not_registered
        var status: String
        var statusText: String

        enum CodingKeys: String, CodingKey {
            case status
            case statusText = "status_text"
        }
    }

    /// 一条待批准的接入请求（按配对码取，批准页的数据源）。
    struct DeviceRequestView: Codable, Hashable, Sendable {
        var userCode: String
        var clientType: String
        var clientName: String
        /// 请求来源 IP，帮助用户判断这是不是自己那台机器；容器桥接网络会把源地址 NAT 掉，那种情况下为空串，界面应如实说无法确定
        var sourceIp: String
        /// 剩余有效秒数
        var expiresIn: Int
        /// 客户端自报的系统与架构
        var platform: String?
        /// 客户端自报的版本
        var clientVersion: String?
        /// 只有管理员能批准（转码器）；成员看到时应说明原因
        var requiresAdmin: Bool

        enum CodingKeys: String, CodingKey {
            case userCode = "user_code"
            case clientType = "client_type"
            case clientName = "client_name"
            case sourceIp = "source_ip"
            case expiresIn = "expires_in"
            case platform
            case clientVersion = "client_version"
            case requiresAdmin = "requires_admin"
        }
    }

    /// 客户端轮询兑换令牌。
    struct DeviceTokenRequest: Codable, Hashable, Sendable {
        var deviceCode: String

        enum CodingKeys: String, CodingKey {
            case deviceCode = "device_code"
        }
    }

    /// 兑换成功的返回体：令牌明文仅此一次。
    struct DeviceTokenView: Codable, Hashable, Sendable {
        /// 令牌明文；服务端只存哈希，之后无法再次查看
        var token: String
        var clientName: String
        var clientType: String
        /// 批准者的用户名：这枚令牌就是他的身份
        var grantedBy: String

        enum CodingKeys: String, CodingKey {
            case token
            case clientName = "client_name"
            case clientType = "client_type"
            case grantedBy = "granted_by"
        }
    }

    /// 库内人物关系表中的一位导演。
    struct DirectorView: Codable, Hashable, Sendable {
        var name: String
        /// 头像地址（TMDB 图床 URL）
        var thumbUrl: String?
        /// TMDB 影人 ID；用于人物页链接
        var tmdbPersonId: Int

        enum CodingKeys: String, CodingKey {
            case name
            case thumbUrl = "thumb_url"
            case tmdbPersonId = "tmdb_person_id"
        }
    }

    struct DiscoverRegionPayload: Codable, Hashable, Sendable {
        /// ISO 3166-1 地区码
        var region: String

        enum CodingKeys: String, CodingKey {
            case region
        }
    }

    /// 当前生效的院线地区（含名称，页脚直接展示）。
    struct DiscoverRegionView: Codable, Hashable, Sendable {
        var region: String
        /// 当前用户是否可修改（管理员）
        var canEdit: Bool

        enum CodingKeys: String, CodingKey {
            case region
            case canEdit = "can_edit"
        }
    }

    /// 发现页影人档案：TMDB 中的全部影视作品及本地库存状态。
    struct DiscoveredPersonDetailsView: Codable, Hashable, Sendable {
        var tmdbPersonId: Int
        var name: String
        var avatarUrl: String?
        /// 参演与幕后作品合并去重后的完整 TMDB 影视履历
        var titles: [API.DiscoveredTitleView]

        enum CodingKeys: String, CodingKey {
            case tmdbPersonId = "tmdb_person_id"
            case name
            case avatarUrl = "avatar_url"
            case titles
        }
    }

    /// 电影详情中的系列作品。
    struct DiscoveredTitleCollectionView: Codable, Hashable, Sendable {
        var id: String
        var name: String
        var titles: [API.DiscoveredTitleView]

        enum CodingKeys: String, CodingKey {
            case id
            case name
            case titles
        }
    }

    /// 影视条目的完整资料、预告片、图片、相关推荐与本地媒体库入口。
    struct DiscoveredTitleDetailsView: Codable, Hashable, Sendable {
        var title: API.DiscoveredTitleView
        var metadata: API.DiscoveredTitleMetadata
        /// 主横幅剧照的 original 原图；详情页沉浸背景的高清升级源，缺失时为 None
        var backdropOriginalUrl: String?
        /// 预告片与花絮（正式预告在前）；来源未提供时为空数组
        var videos: [API.MediaVideo]
        var backdrops: [API.MediaImage]
        var posters: [API.MediaImage]
        var collection: API.DiscoveredTitleCollectionView?
        var recommendations: [API.DiscoveredTitleView]
        var libraryLinks: [API.MediaLibraryLink]

        enum CodingKeys: String, CodingKey {
            case title
            case metadata
            case backdropOriginalUrl = "backdrop_original_url"
            case videos
            case backdrops
            case posters
            case collection
            case recommendations
            case libraryLinks = "library_links"
        }
    }

    /// 影视条目详情中的作品资料与演职员。
    struct DiscoveredTitleMetadata: Codable, Hashable, Sendable {
        var directors: [String]
        /// 带头像和人物 ID 的导演/主创；缺失时前端回退 directors 姓名
        var directorCredits: [API.MediaCastMember]
        var cast: [API.MediaCastMember]
        var country: String
        var language: String
        var released: String
        var network: String?
        var aliases: [String]
        var sourceUrl: String?
        /// 国际英文名；豆瓣条目没有，为 null
        var englishTitle: String?
        /// 中文片名：读者界面不是中文、片名显示为别的语言时给出，「搜索资源」带上它（中文 PT 站的主搜索词）；与片名相同或未知时为 null
        var chineseTitle: String?

        enum CodingKeys: String, CodingKey {
            case directors
            case directorCredits = "director_credits"
            case cast
            case country
            case language
            case released
            case network
            case aliases
            case sourceUrl = "source_url"
            case englishTitle = "english_title"
            case chineseTitle = "chinese_title"
        }
    }

    /// 发现/搜索结果中的影视条目摘要。
    /// 豆瓣轻量搜索不提供媒体类型、年份与原名，这些字段允许为空；进入详情后
    /// 服务端会补齐。``external_id`` 只用于展示或排障，后续调用应使用
    /// ``title_ref``，避免不同来源的数字 ID 相互碰撞。
    struct DiscoveredTitleView: Codable, Hashable, Sendable {
        /// 影视条目稳定引用；详情接口原样消费
        var titleRef: String
        var provider: API.MediaSource
        var externalId: String
        var mediaType: API.MediaKind?
        var title: String
        var originalTitle: String
        var releaseYear: Int?
        /// 来源站评分，0 表示暂无评分
        var providerRating: Double
        var genres: [String]
        /// 规模展示文本：电影片长或剧集季数；列表结果可能为空
        var extentLabel: String
        var overview: String
        var posterUrl: String
        var backdropUrl: String?
        /// 本地在位库存摘要；未匹配到本地条目时为空
        var libraryStatus: API.MediaLibraryStatus?

        enum CodingKeys: String, CodingKey {
            case titleRef = "title_ref"
            case provider
            case externalId = "external_id"
            case mediaType = "media_type"
            case title
            case originalTitle = "original_title"
            case releaseYear = "release_year"
            case providerRating = "provider_rating"
            case genres
            case extentLabel = "extent_label"
            case overview
            case posterUrl = "poster_url"
            case backdropUrl = "backdrop_url"
            case libraryStatus = "library_status"
        }
    }

    /// 一个片单及本次返回的影视条目。
    struct DiscoveryCollectionTitlesView: Codable, Hashable, Sendable {
        var collection: API.DiscoveryCollectionView
        var titles: [API.DiscoveredTitleView]
        var returnedCount: Int
        /// 服务端当前取得的条目是否因本次 limit 被截断
        var truncated: Bool
        var page: Int
        var totalPages: Int
        var totalResults: Int
        var hasMore: Bool

        enum CodingKeys: String, CodingKey {
            case collection
            case titles
            case returnedCount = "returned_count"
            case truncated
            case page
            case totalPages = "total_pages"
            case totalResults = "total_results"
            case hasMore = "has_more"
        }
    }

    /// 一个可浏览的影视片单及其能力说明。
    struct DiscoveryCollectionView: Codable, Hashable, Sendable {
        /// 片单稳定引用；浏览内容时原样传给 browse-collection
        var collectionRef: String
        /// 片单数据来源：tmdb / douban
        var provider: API.MediaSource
        /// 片单中的影视类型：movie / tv
        var mediaType: API.MediaKind
        /// 面向用户的片单名称
        var name: String
        /// 片单内容与选取口径说明
        var description: String
        /// 是否为有明确名次的排行榜
        var isRanked: Bool
        /// 发现页预览该片单时的默认条数
        var defaultLimit: Int
        /// 是否支持请求完整榜单（可用较大的 limit）
        var supportsFullListing: Bool

        enum CodingKeys: String, CodingKey {
            case collectionRef = "collection_ref"
            case provider
            case mediaType = "media_type"
            case name
            case description
            case isRanked = "is_ranked"
            case defaultLimit = "default_limit"
            case supportsFullListing = "supports_full_listing"
        }
    }

    /// 指定媒体类型可用于组合发现的动态选项。
    struct DiscoveryFilterOptionsView: Codable, Hashable, Sendable {
        var mediaType: API.MediaKind
        var genres: [API.DiscoveryGenreView]

        enum CodingKeys: String, CodingKey {
            case mediaType = "media_type"
            case genres
        }
    }

    /// 筛选器里一个本地化的 TMDB 类型。
    struct DiscoveryGenreView: Codable, Hashable, Sendable {
        var id: Int
        var name: String

        enum CodingKeys: String, CodingKey {
            case id
            case name
        }
    }

    /// 发现页的一个展示分区，数据由 collection_ref 指向领域接口。
    struct DiscoveryPageSectionView: Codable, Hashable, Sendable {
        var collectionRef: String
        var title: String
        var presentation: API.DiscoveryPresentation
        var previewLimit: Int
        var supportsFullListing: Bool

        enum CodingKeys: String, CodingKey {
            case collectionRef = "collection_ref"
            case title
            case presentation
            case previewLimit = "preview_limit"
            case supportsFullListing = "supports_full_listing"
        }
    }

    /// Web 发现页编排；只声明分区，不携带片单条目。
    struct DiscoveryPageView: Codable, Hashable, Sendable {
        var provider: API.MediaSource
        var mediaType: API.MediaKind
        var sections: [API.DiscoveryPageSectionView]

        enum CodingKeys: String, CodingKey {
            case provider
            case mediaType = "media_type"
            case sections
        }
    }

    /// 发现页支持的展示形态；只在 Web 专用协议中出现。
    typealias DiscoveryPresentation = String
    // 取值：'hero', 'ranked-row', 'poster-row'

    /// 搜索时的数据来源范围；浏览片单仍要求指定单一来源。
    typealias DiscoveryProviderSelection = String
    // 取值：'all', 'tmdb', 'douban'

    /// TMDB 组合筛选支持的稳定排序值。
    typealias DiscoverySort = String
    // 取值：'popular', 'rating', 'newest', 'most-rated'

    /// 一次组合筛选得到的一页影视条目。
    struct DiscoveryTitlePageView: Codable, Hashable, Sendable {
        var mediaType: API.MediaKind
        var titles: [API.DiscoveredTitleView]
        var page: Int
        var totalPages: Int
        var totalResults: Int
        var hasMore: Bool

        enum CodingKeys: String, CodingKey {
            case mediaType = "media_type"
            case titles
            case page
            case totalPages = "total_pages"
            case totalResults = "total_results"
            case hasMore = "has_more"
        }
    }

    /// 一个多文件单元里的一个文件。
    struct DuplicateFileView: Codable, Hashable, Sendable {
        var id: Int
        var fileName: String
        /// 绝对路径（悬停显示；成员视图不返回本接口）
        var filePath: String
        /// Original quality label for comparisons
        var qualityKey: String?
        /// Quality label in the reader language; compare quality_key
        var qualityLabel: String
        var sizeBytes: Int
        var bitRate: Int?
        var resolution: String?
        var mediaSource: String?
        var hdr: String?
        var videoCodec: String?
        /// 首条音轨「编码 声道」
        var audioLabel: String?
        /// 版本签名：质量标签|来源 label（整季留这个版本时传回）
        var versionKey: String
        /// 系统建议保留的那个（只是建议）
        var suggested: Bool
        /// 建议依据：档位最高 / 档位无法比较，按实测码率建议 / 同档，…
        var suggestReason: String?
        /// 用户「都留着」过；null=未标记
        var keptAt: String?

        enum CodingKeys: String, CodingKey {
            case id
            case fileName = "file_name"
            case filePath = "file_path"
            case qualityKey = "quality_key"
            case qualityLabel = "quality_label"
            case sizeBytes = "size_bytes"
            case bitRate = "bit_rate"
            case resolution
            case mediaSource = "media_source"
            case hdr
            case videoCodec = "video_codec"
            case audioLabel = "audio_label"
            case versionKey = "version_key"
            case suggested
            case suggestReason = "suggest_reason"
            case keptAt = "kept_at"
        }
    }

    /// 重复文件页的一次读取：扫描状态 + 分档摘要 + 本页条目。
    /// 页面落地只看前两样（``limit=0`` 时不带条目）；点进某一档才拉明细。
    struct DuplicateFilesData: Codable, Hashable, Sendable {
        var scan: API.DuplicateScanStateView
        /// 三档：放心清 / 建议清 / 要你决定
        var tiers: [API.DuplicateGroupView]
        /// 「需要你决定」按取舍类型分组，同一种取舍一次决定一批
        var reviewGroups: [API.DuplicateGroupView]
        var totalUnits: Int
        var totalFiles: Int
        var totalBytes: Int
        /// 当前筛选下有重复的条目数（分页总数）
        var totalItems: Int
        var items: [API.DuplicateItemView]

        enum CodingKeys: String, CodingKey {
            case scan
            case tiers
            case reviewGroups = "review_groups"
            case totalUnits = "total_units"
            case totalFiles = "total_files"
            case totalBytes = "total_bytes"
            case totalItems = "total_items"
            case items
        }
    }

    /// 一档、或「需要你决定」里的一组：有多少活、清掉能腾多少。
    struct DuplicateGroupView: Codable, Hashable, Sendable {
        /// safe / suggested / review；或取舍类型 resolution / hdr / …
        var key: String
        var label: String
        /// 一句话说明这一档是什么、该怎么处置
        var hint: String
        var units: Int
        /// 按建议清理会清掉几个文件
        var files: Int
        var bytes: Int

        enum CodingKeys: String, CodingKey {
            case key
            case label
            case hint
            case units
            case files
            case bytes
        }
    }

    struct DuplicateItemView: Codable, Hashable, Sendable {
        var library: API.TrashedLibraryRefView
        var mediaItem: API.TrashedItemRefView
        var seasons: [API.DuplicateSeasonView]

        enum CodingKeys: String, CodingKey {
            case library
            case mediaItem = "media_item"
            case seasons
        }
    }

    /// 一整档、或「需要你决定」里的一组，一次决定一批。
    /// 同一种取舍的几百个单元，用户其实只有一个答案（"我要 4K" / "都留着"），
    /// 所以批量的粒度是**档 / 组**而不是"全部重复文件"。
    struct DuplicateResolveAllPayload: Codable, Hashable, Sendable {
        /// safe 可以放心清理（机器确认没区别）/ suggested 建议清理（有一个档位明显更高）/ review 需要你决定
        var tier: String
        /// tier=review 时只处理这一种取舍；省略 = 整个 review 档
        var reviewKind: String?
        /// 只处理某个库；省略 = 全部库
        var libraryId: Int?
        /// true = 这一组都留着（只盖标记不动文件）；false = 按「建议保留」清理
        var keepAll: Bool?

        enum CodingKeys: String, CodingKey {
            case tier
            case reviewKind = "review_kind"
            case libraryId = "library_id"
            case keepAll = "keep_all"
        }
    }

    /// 一个单元 / 一季的决定：三选一，正好给一个。
    /// 三个字段而不是一个联合类型的 ``keep``：联合类型在 OpenAPI 生成的 CLI 里会被
    /// 压成单一标量（实测生成出 ``--keep int``），三种决定里只剩一种表达得出来。
    /// 拆开之后 JSON 与命令行都自解释：``--keep-file-id`` / ``--keep-version`` /
    /// ``--keep-all``。
    struct DuplicateResolvePayload: Codable, Hashable, Sendable {
        /// 条目 id
        var mediaItemId: Int
        /// 季号；电影为 0（哨兵）
        var seasonNumber: Int?
        /// 集号；省略 = 整季（电影传 0 或省略）
        var episodeNumber: Int?
        /// 留这个：保留该文件，单元内其余移入回收站
        var keepFileId: Int?
        /// 整季留这个版本：版本签名（列表接口的 version_key，形如「1080p Blu-ray|监听目录自动识别入库」）；没有该版本的集保留建议保留者
        var keepVersion: String?
        /// 都留着：这些版本都要，单元不再列为重复（不动文件）
        var keepAll: Bool?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case keepFileId = "keep_file_id"
            case keepVersion = "keep_version"
            case keepAll = "keep_all"
        }
    }

    /// 扫描本身的状态：扫过没有、上次什么时候、现在是不是正在跑。
    struct DuplicateScanStateView: Codable, Hashable, Sendable {
        /// null=从未扫描；queued/running/… =正在跑；succeeded=有结果
        var status: String?
        var jobId: String?
        /// 正在跑时的进度文案
        var message: String?
        var percent: Double?
        /// 上一轮扫描完成的时间
        var scannedAt: String?
        /// 洗版验证在途、暂不列出的单元数
        var upgradingUnits: Int
        /// 规则组「保留共存」、不列出的条目数
        var keepOldItems: Int

        enum CodingKeys: String, CodingKey {
            case status
            case jobId = "job_id"
            case message
            case percent
            case scannedAt = "scanned_at"
            case upgradingUnits = "upgrading_units"
            case keepOldItems = "keep_old_items"
        }
    }

    /// 一个条目的一季在某一堆里的块（一季两种都有时两堆各一块）。电影恰好一季一集。
    struct DuplicateSeasonView: Codable, Hashable, Sendable {
        var seasonNumber: Int
        var bucket: String
        /// 同构：各集版本签名一致，可整季按版本决定
        var uniform: Bool
        var versions: [API.DuplicateVersionView]
        var units: [API.DuplicateUnitView]

        enum CodingKeys: String, CodingKey {
            case seasonNumber = "season_number"
            case bucket
            case uniform
            case versions
            case units
        }
    }

    /// 一个单元（电影 = 条目；剧集 = 某季某集）。
    struct DuplicateUnitView: Codable, Hashable, Sendable {
        var seasonNumber: Int
        var episodeNumber: Int
        var bucket: String
        var files: [API.DuplicateFileView]

        enum CodingKeys: String, CodingKey {
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case bucket
            case files
        }
    }

    /// 同构季的一个版本行：这版本覆盖哪些集、多大、从哪来。
    struct DuplicateVersionView: Codable, Hashable, Sendable {
        var key: String
        /// Original quality label for comparisons
        var qualityKey: String?
        var qualityLabel: String
        var episodes: [Int]
        var bytes: Int
        var suggested: Bool

        enum CodingKeys: String, CodingKey {
            case key
            case qualityKey = "quality_key"
            case qualityLabel = "quality_label"
            case episodes
            case bytes
            case suggested
        }
    }

    /// 剧集分集区的一集：季集结构 + 本地分集刮削 + TMDB 兜底的合并结果。
    struct EpisodeView: Codable, Hashable, Sendable {
        var episodeNumber: Int
        var name: String?
        /// 分集简介
        var overview: String?
        var airDate: String?
        /// 分集剧照：本地缩略图接口相对路径或 TMDB 图床地址；无为 null
        var stillUrl: String?
        /// 该集有在位文件；false=缺集或文件缺失（前端置灰）
        var owned: Bool
        /// 该集的台账文件 id
        var fileIds: [Int]
        /// 当前观看者上次看到的位置（毫秒）
        var positionMs: Int
        /// 当前观看者已看完该集
        var played: Bool
        /// 观看进度 1~99；已看完由 played 表达，不给百分比
        var progressPercent: Int?

        enum CodingKeys: String, CodingKey {
            case episodeNumber = "episode_number"
            case name
            case overview
            case airDate = "air_date"
            case stillUrl = "still_url"
            case owned
            case fileIds = "file_ids"
            case positionMs = "position_ms"
            case played
            case progressPercent = "progress_percent"
        }
    }

    /// 筛选面板里的一个候选值（docs/design/library-filtering.md 3.3）。
    struct FacetValueView: Codable, Hashable, Sendable {
        /// 取值（类型是 TMDB genre id、地区是国家码、年代是档名）
        var value: String
        /// 展示名（类型/地区走内置映射表，未知取值原样显示）
        var label: String
        /// 在**其他维度**已选条件下勾上本值还剩几部——算本维时排除本维自身的条件，否则勾了「动画」之后其他类型全变 0，多选就废了
        var count: Int

        enum CodingKeys: String, CodingKey {
            case value
            case label
            case count
        }
    }

    /// 首页「我的收藏」的一格：单库海报墙的条目视图 + 收藏上下文。
    /// 收藏层级来自最近一次收藏的那一行：整剧两者皆 null，整季只有季号，
    /// 单集季集都有；电影恒为 null（内部 (0,0) 哨兵不外泄）。
    struct FavoriteItemView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var kind: API.MediaKind
        /// 卡片的详情落点库（同一作品跨库时取首页顺序第一个可见库）
        var libraryId: Int
        /// 身份来源：tmdb / local（local=未识别或其他库）
        var source: String
        /// TMDB 条目 ID；本地来源条目为 null
        var tmdbId: Int?
        var title: String
        var year: Int?
        var posterUrl: String?
        var backdropUrl: String?
        /// 主图宽高比（真实像素尺寸或来源惯例），卡片按它排版
        var primaryAspect: Double
        /// 内容日期：影视为上映/首播日，本地条目为拍摄/录制日（图片库按月分组与悬停日期用）
        var releaseDate: String?
        /// 评分（0~10，TMDB 或 NFO）；海报墙默认不印，悬停层与按评分排序/筛选时才显示
        var rating: Double?
        /// 主图的微缩占位图 data URI（约 300 字节）：缩略图到达前铺一层模糊色块
        var posterBlur: String?
        /// 条目的首个在位文件 id（一文件一条目的库用它取原图；多文件条目取最早入账的）
        var primaryFileId: Int?
        var fileCount: Int
        var totalSizeBytes: Int
        var seasons: [Int]
        var episodeCount: Int
        var resolutions: [String]
        /// 标记 missing 的文件数（>0 时前端提示）
        var missingCount: Int
        /// 剧集播出状态：airing=在播 / ended=完结；电影或状态未知为 NULL
        var airStatus: String?
        /// 已播出但所有媒体库里都没有的正季集数（电影恒 0）——「补齐缺集」的依据
        var missingEpisodeCount: Int
        /// 最近一次文件入账时间（首页「最近添加」排序依据）
        var addedAt: String?
        /// 当前观看者是否收藏了这部作品（海报右上角那颗心）；不认人的调用恒 False
        var isFavorite: Bool
        /// 最近一次可追溯入库批次的剧集摘要；NULL=电影或迁移前旧台账
        var recentAddition: API.LibraryRecentAdditionView?
        /// 本库在位剧集相对 TMDB 季集结构的完整度摘要；电影或无有效集号为 NULL
        var inventorySummary: API.LibraryInventorySummaryView?
        /// 在位但尚未探出介质规格的文件数——扫描补探阶段前端据此把「还在处理」的条目排到海报墙前面并点亮标记
        var probePendingCount: Int
        /// 在位文件里最好的动态范围：Dolby Vision / HDR10+ / HDR10 / HLG / HDR；SDR 或没请求 badges=hdr 时为 null
        var dynamicRange: String?
        /// 有在位文件带杜比全景声（Atmos）音轨；没请求 badges=atmos 时为 null（未知）
        var hasAtmos: Bool?
        /// 有中文字幕（内封轨或外挂文件；剧集任一集有即算）；没请求 badges=zh 时为 null（未知）
        var hasChineseSubtitle: Bool?
        /// 当前观看者最近一次看到一半的进度（1~99）；没在看、没请求 badges=progress 或不认人的调用为 null
        var progressPercent: Int?
        /// 剧集：本墙在位集里当前观看者还没看完的集数；电影、没请求 badges=unwatched 或不认人的调用为 null
        var unplayedCount: Int?
        var favoriteSeasonNumber: Int?
        var favoriteEpisodeNumber: Int?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case kind
            case libraryId = "library_id"
            case source
            case tmdbId = "tmdb_id"
            case title
            case year
            case posterUrl = "poster_url"
            case backdropUrl = "backdrop_url"
            case primaryAspect = "primary_aspect"
            case releaseDate = "release_date"
            case rating
            case posterBlur = "poster_blur"
            case primaryFileId = "primary_file_id"
            case fileCount = "file_count"
            case totalSizeBytes = "total_size_bytes"
            case seasons
            case episodeCount = "episode_count"
            case resolutions
            case missingCount = "missing_count"
            case airStatus = "air_status"
            case missingEpisodeCount = "missing_episode_count"
            case addedAt = "added_at"
            case isFavorite = "is_favorite"
            case recentAddition = "recent_addition"
            case inventorySummary = "inventory_summary"
            case probePendingCount = "probe_pending_count"
            case dynamicRange = "dynamic_range"
            case hasAtmos = "has_atmos"
            case hasChineseSubtitle = "has_chinese_subtitle"
            case progressPercent = "progress_percent"
            case unplayedCount = "unplayed_count"
            case favoriteSeasonNumber = "favorite_season_number"
            case favoriteEpisodeNumber = "favorite_episode_number"
        }
    }

    /// 「我的收藏」分区的数据载荷。``total`` 是去重后的收藏作品总数，
    /// ``items`` 受 limit 截断——前端据此决定要不要给「展开全部」。
    struct FavoritesView: Codable, Hashable, Sendable {
        var items: [API.FavoriteItemView]
        var total: Int

        enum CodingKeys: String, CodingKey {
            case items
            case total
        }
    }

    /// 文件在网盘上的副本（cloud-storage.md §3.5）：文件区据此标「本地」「本地 + 115」「115」。
    struct FileCloudView: Codable, Hashable, Sendable {
        /// 网盘名
        var backendTitle: String
        var accountName: String
        /// 网盘上的路径（展示用；成员端为 null）
        var remotePath: String?
        /// 本地也有字节
        var local: Bool
        /// imported（纳管来的）/ uploaded（我们传的）
        var origin: String
        /// uploading / verified / lost / deleting / failed
        var state: String
        /// 上次上传没成的原因
        var error: String?

        enum CodingKeys: String, CodingKey {
            case backendTitle = "backend_title"
            case accountName = "account_name"
            case remotePath = "remote_path"
            case local
            case origin
            case state
            case error
        }
    }

    /// 一次目录浏览的结果：当前位置 + 上级 + 子目录列表。
    struct FsBrowseView: Codable, Hashable, Sendable {
        /// 当前目录的绝对路径（已规范化）
        var path: String
        /// 上级目录路径；已在根目录时为 null
        var parent: String?
        /// 子目录列表（只含目录，按名称排序）
        var entries: [API.FsEntry]

        enum CodingKeys: String, CodingKey {
            case path
            case parent
            case entries
        }
    }

    /// 当前目录下的一个子目录。
    struct FsEntry: Codable, Hashable, Sendable {
        /// 目录名
        var name: String
        /// 绝对路径
        var path: String

        enum CodingKeys: String, CodingKey {
            case name
            case path
        }
    }

    /// 无法生成时的原因与下一步；前端据此渲染指导弹窗。
    struct GenPreviewBlockerView: Codable, Hashable, Sendable {
        var code: String
        var title: String
        var message: String
        var suggestions: [String]

        enum CodingKeys: String, CodingKey {
            case code
            case title
            case message
            case suggestions
        }
    }

    /// 旧版服务端的「预检还没有结论，稍后重试」信号。
    /// 新版预检不再读视频，永远当场给结论，这个字段恒为 null；保留它是为了让
    /// 新版 App 连到旧版服务端时，仍能识别旧服务端返回的 pending 并照旧轮询。
    struct GenPreviewPendingView: Codable, Hashable, Sendable {
        /// 面向用户的等待文案
        var message: String
        /// 正在抽取的候选，如 embedded:0
        var candidateKey: String
        /// 建议的下次轮询间隔
        var retryAfterMs: Int

        enum CodingKeys: String, CodingKey {
            case message
            case candidateKey = "candidate_key"
            case retryAfterMs = "retry_after_ms"
        }
    }

    /// 发起前的确认素材：选源结果 + 成本估算。
    struct GenPreviewView: Codable, Hashable, Sendable {
        var candidates: [API.SourceCandidateView]
        var chosenKey: String?
        var selectedSourceKey: String?
        var eventCount: Int
        var estimatedTokens: Int
        var alreadyGenerated: Bool
        var warnings: [String]
        var pgsConversion: API.PgsConversionView?
        var blocker: API.GenPreviewBlockerView?
        var outputFilename: String?
        var pending: API.GenPreviewPendingView?
        /// 非空 = 参考字幕还没读取过（内封轨首次使用），确认后由任务先读取；此时 event_count 为 0，estimated_tokens 按片长粗估
        var referenceNotice: String?

        enum CodingKeys: String, CodingKey {
            case candidates
            case chosenKey = "chosen_key"
            case selectedSourceKey = "selected_source_key"
            case eventCount = "event_count"
            case estimatedTokens = "estimated_tokens"
            case alreadyGenerated = "already_generated"
            case warnings
            case pgsConversion = "pgs_conversion"
            case blocker
            case outputFilename = "output_filename"
            case pending
            case referenceNotice = "reference_notice"
        }
    }

    struct GenStartPayload: Codable, Hashable, Sendable {
        /// 目标语言，如 chs / eng
        var targetLanguage: String?
        /// 双语第二行语言
        var secondaryLanguage: String?
        /// 参考字幕标识，如 embedded:1
        var sourceCandidateKey: String?
        /// 确认把图片字幕识别为文本
        var convertPgs: Bool?
        /// 图片字幕原始语言
        var pgsOcrLanguage: String?
        /// 参考选的是音轨时不用上次的识别结果，重新识别（默认直接复用）
        var retranscribe: Bool?

        enum CodingKeys: String, CodingKey {
            case targetLanguage = "target_language"
            case secondaryLanguage = "secondary_language"
            case sourceCandidateKey = "source_candidate_key"
            case convertPgs = "convert_pgs"
            case pgsOcrLanguage = "pgs_ocr_language"
            case retranscribe
        }
    }

    struct HealthResponse: Codable, Hashable, Sendable {
        var status: String
        var service: String
        var environment: String
        var specHash: String
        var version: String?
        var instanceId: String?
        var proof: String?

        enum CodingKeys: String, CodingKey {
            case status
            case service
            case environment
            case specHash = "spec_hash"
            case version
            case instanceId = "instance_id"
            case proof
        }
    }

    /// 媒体库首页的一「行」：来源 × 排序 × 名字（docs/design/library-home-perspective.md）。
    /// - 内置行（``up-next`` / ``favorites`` / ``libraries`` / ``genres:movie|tv``）只存
    /// ``hidden``，收藏行多一个 ``sort``；来源与名字由前端决定，这里不存。
    /// ``genres:*`` 是「按类型找电影 / 剧集」色块区：每个 TMDB 类型一格，点进去是
    /// 按该类型筛好的跨库墙；
    /// - 默认库行 ``lib:<library_id>`` 每库一条，能藏、能改排序和名字，不能删；
    /// - 默认类型行 ``kind:movie|tv|video`` 每类一条（跨库聚合同类型的全部可见库，
    /// §8），能力与默认库行相同；
    /// - 自加行 ``row:<slug>`` 必须且只能带 ``library_id`` / ``collection_id`` /
    /// ``media_kind`` 之一。
    /// 除 ``id`` 外全部可空：空即默认（排序用预设、名字跟随推荐、不隐藏）。
    /// 坏形状在 PUT 时就拒掉，读取端不再兜底——与 ``NavUiPrefs`` 一样，存下来的
    /// 只是提示：指向已删库 / 不可见合集的行由前端合并时静默丢弃。
    struct HomeRowPref: Codable, Hashable, Sendable {
        /// 行 id，见类注释的几种形状
        var id: String
        /// 排序档；空 = 该行的默认排序
        var sort: String?
        /// 排序方向 asc / desc；空 = 该档的自然方向。前端只在反转自然方向时才存它
        var order: String?
        /// 用户起的名字；空 = 跟随推荐
        var name: String?
        /// 只显示没看过的（仅库行与类型行）
        var unwatched: Bool?
        /// 只显示未看完的（仅库行与类型行，优先于 unwatched）
        var unfinished: Bool?
        /// 隐藏这一行，位置保留
        var hidden: Bool?
        /// 自加库行的来源库
        var libraryId: Int?
        /// 合集行的来源合集
        var collectionId: Int?
        /// 自加类型行的来源类型（跨库聚合该类型的全部可见库）
        var mediaKind: String?

        enum CodingKeys: String, CodingKey {
            case id
            case sort
            case order
            case name
            case unwatched
            case unfinished
            case hidden
            case libraryId = "library_id"
            case collectionId = "collection_id"
            case mediaKind = "media_kind"
        }
    }

    /// 媒体库首页的一「行」：来源 × 排序 × 名字（docs/design/library-home-perspective.md）。
    /// - 内置行（``up-next`` / ``favorites`` / ``libraries`` / ``genres:movie|tv``）只存
    /// ``hidden``，收藏行多一个 ``sort``；来源与名字由前端决定，这里不存。
    /// ``genres:*`` 是「按类型找电影 / 剧集」色块区：每个 TMDB 类型一格，点进去是
    /// 按该类型筛好的跨库墙；
    /// - 默认库行 ``lib:<library_id>`` 每库一条，能藏、能改排序和名字，不能删；
    /// - 默认类型行 ``kind:movie|tv|video`` 每类一条（跨库聚合同类型的全部可见库，
    /// §8），能力与默认库行相同；
    /// - 自加行 ``row:<slug>`` 必须且只能带 ``library_id`` / ``collection_id`` /
    /// ``media_kind`` 之一。
    /// 除 ``id`` 外全部可空：空即默认（排序用预设、名字跟随推荐、不隐藏）。
    /// 坏形状在 PUT 时就拒掉，读取端不再兜底——与 ``NavUiPrefs`` 一样，存下来的
    /// 只是提示：指向已删库 / 不可见合集的行由前端合并时静默丢弃。
    struct HomeRowPrefInput: Codable, Hashable, Sendable {
        /// 行 id，见类注释的几种形状
        var id: String
        /// 排序档；空 = 该行的默认排序
        var sort: String?
        /// 排序方向 asc / desc；空 = 该档的自然方向。前端只在反转自然方向时才存它
        var order: String?
        /// 用户起的名字；空 = 跟随推荐
        var name: String?
        /// 只显示没看过的（仅库行与类型行）
        var unwatched: Bool?
        /// 只显示未看完的（仅库行与类型行，优先于 unwatched）
        var unfinished: Bool?
        /// 隐藏这一行，位置保留
        var hidden: Bool?
        /// 自加库行的来源库
        var libraryId: Int?
        /// 合集行的来源合集
        var collectionId: Int?
        /// 自加类型行的来源类型（跨库聚合该类型的全部可见库）
        var mediaKind: String?

        enum CodingKeys: String, CodingKey {
            case id
            case sort
            case order
            case name
            case unwatched
            case unfinished
            case hidden
            case libraryId = "library_id"
            case collectionId = "collection_id"
            case mediaKind = "media_kind"
        }
    }

    /// 媒体库首页的行清单（每个成员一份，超管走全局域）。
    /// 空列表 = 出厂布局；合并规则（存过的按存的顺序、没存过的内置行与每库默认行追加
    /// 在后、认不出的 id 忽略）在前端 ``lib/home-rows.ts``。
    /// 上限 128 只是防脏数据的安全阀：自定义页会把合并后的整份清单存回来（三个内置行 +
    /// 每个可见库一条 + 自加的行），上限必须留得比"家里有很多库"大得多。
    struct HomeUiPrefs: Codable, Hashable, Sendable {
        /// 首页的行，按显示顺序；空 = 出厂布局
        var rows: [API.HomeRowPref]

        enum CodingKeys: String, CodingKey {
            case rows
        }
    }

    /// 媒体库首页的行清单（每个成员一份，超管走全局域）。
    /// 空列表 = 出厂布局；合并规则（存过的按存的顺序、没存过的内置行与每库默认行追加
    /// 在后、认不出的 id 忽略）在前端 ``lib/home-rows.ts``。
    /// 上限 128 只是防脏数据的安全阀：自定义页会把合并后的整份清单存回来（三个内置行 +
    /// 每个可见库一条 + 自加的行），上限必须留得比"家里有很多库"大得多。
    struct HomeUiPrefsInput: Codable, Hashable, Sendable {
        /// 首页的行，按显示顺序；空 = 出厂布局
        var rows: [API.HomeRowPrefInput]?

        enum CodingKeys: String, CodingKey {
            case rows
        }
    }

    /// 身份复核的明确决策，避免调用方猜测布尔值含义。
    typealias IdentityReviewDecision = String
    // 取值：'accept_suggestion', 'keep_current'

    /// 图片输入。三种形态（docs/design/agent-image-input.md）：
    /// - ``url``：http(s) 直链，原样发给供应商；
    /// - ``data`` + ``media_type``：base64 内联，仅存在于发请求前的内存消息里；
    /// - ``attachment_id``：服务端附件引用（会话 assets 目录下的 id）。**转录里
    /// 只存引用**，发请求前由 API 层水合成 data；传输层遇到「只有引用、没有
    /// data/url」的块会降级为占位文本，绝不把内部引用发给供应商。
    struct ImagePart: Codable, Hashable, Sendable {
        var type: String
        var url: String?
        var data: String?
        var mediaType: String?
        var attachmentId: String?
        var name: String?

        enum CodingKeys: String, CodingKey {
            case type
            case url
            case data
            case mediaType = "media_type"
            case attachmentId = "attachment_id"
            case name
        }
    }

    struct ImageStorageCountsView: Codable, Hashable, Sendable {
        /// 条目海报 + 季海报张数
        var posters: Int
        var backdrops: Int
        var logos: Int
        /// 有文件的剧集的分集剧照张数
        var stills: Int
        /// 演职员头像张数（按人去重）
        var people: Int

        enum CodingKeys: String, CodingKey {
            case posters
            case backdrops
            case logos
            case stills
            case people
        }
    }

    struct ImageStorageEstimateView: Codable, Hashable, Sendable {
        var counts: API.ImageStorageCountsView
        /// 各画质档的估算字节数：original / standard / compact
        var presets: [String: Int]
        /// 当前生效的画质档（自定义为 custom）
        var currentQuality: String
        /// 按当前生效档位的估算字节数
        var currentBytes: Int

        enum CodingKeys: String, CodingKey {
            case counts
            case presets
            case currentQuality = "current_quality"
            case currentBytes = "current_bytes"
        }
    }

    struct InvalidateTipRequest: Codable, Hashable, Sendable {
        var reason: String?

        enum CodingKeys: String, CodingKey {
            case reason
        }
    }

    /// 作品详情页那一行「合集」的一项：只要名字和落点。
    /// **刻意不带封面与成员数**。合集封面是从成员海报里借的——在《千与千寻》
    /// 的页面上摆「日本动画」的封面卡，那张图很可能就是《千与千寻》自己；
    /// 而成员数属于合集卡片，这一行回答的是"它在哪儿"，不是"那儿有多大"。
    struct ItemCollectionRef: Codable, Hashable, Sendable {
        var id: Int
        var name: String

        enum CodingKeys: String, CodingKey {
            case id
            case name
        }
    }

    /// 删除前的完整预览：媒体库自己的计划 + 各删除选项。
    struct ItemDeletePreviewView: Codable, Hashable, Sendable {
        /// 是否整部删除（删单文件但它是最后一个文件时也是）
        var wholeItem: Bool
        /// 媒体库将删除的路径与台账行（演练）
        var plan: API.ItemDeleteResultView
        /// 要删的文件里与别处是同一份数据（硬链接）的字节数：只删库文件不会释放这部分空间
        var linkedBytes: Int
        /// 也会删掉网盘上的文件；只在本地的为 null
        var cloud: API.DeleteCloudView?

        enum CodingKeys: String, CodingKey {
            case wholeItem = "whole_item"
            case plan
            case linkedBytes = "linked_bytes"
            case cloud
        }
    }

    /// 条目真实删除的结论。
    struct ItemDeleteResultView: Codable, Hashable, Sendable {
        /// 实际从磁盘删除的目录/文件（演练时为将要删除的）
        var removedPaths: [String]
        var rowsDeleted: Int
        var freedBytes: Int
        var errors: [String]
        /// 是否只是演练（什么都没删）
        var dryRun: Bool

        enum CodingKeys: String, CodingKey {
            case removedPaths = "removed_paths"
            case rowsDeleted = "rows_deleted"
            case freedBytes = "freed_bytes"
            case errors
            case dryRun = "dry_run"
        }
    }

    struct JobCancelView: Codable, Hashable, Sendable {
        var cancelled: Bool
        var job: API.JobView

        enum CodingKeys: String, CodingKey {
            case cancelled
            case job
        }
    }

    struct JobDismissAllRequest: Codable, Hashable, Sendable {
        /// 只忽略该类型；留空表示全部
        var jobType: String?

        enum CodingKeys: String, CodingKey {
            case jobType = "job_type"
        }
    }

    struct JobDismissAllView: Codable, Hashable, Sendable {
        /// 本次忽略的任务条数
        var dismissed: Int
        var jobs: [API.JobView]

        enum CodingKeys: String, CodingKey {
            case dismissed
            case jobs
        }
    }

    struct JobDismissRequest: Codable, Hashable, Sendable {
        /// 同时静音自动来源：不再自动为该对象重建同类任务。只对有自动来源的任务类型有效（当前为字幕自动生成）；手动触发不受影响
        var muteSource: Bool?

        enum CodingKeys: String, CodingKey {
            case muteSource = "mute_source"
        }
    }

    struct JobDismissView: Codable, Hashable, Sendable {
        /// 本次是否真的改变了状态；重复忽略为 false
        var dismissed: Bool
        /// 是否落了自动来源静音记录
        var muted: Bool
        var job: API.JobView

        enum CodingKeys: String, CodingKey {
            case dismissed
            case muted
            case job
        }
    }

    struct JobListView: Codable, Hashable, Sendable {
        var items: [API.JobView]

        enum CodingKeys: String, CodingKey {
            case items
        }
    }

    struct JobProgressView: Codable, Hashable, Sendable {
        /// determinate / indeterminate / waiting / paused
        var mode: String
        /// 当前领域阶段的稳定标识
        var phase: String
        /// 面向用户的即时进展
        var message: String
        var messageKey: String?
        var messageParams: [String: API.JSONValue]?
        /// 当前完成量
        var current: Int?
        /// 总量；未知时为空
        var total: Int?
        /// 真实可计算时才返回百分比
        var percent: Double?
        /// 当前阶段序号
        var phaseIndex: Int?
        /// 总阶段数
        var phaseCount: Int?
        /// 领域进度明细
        var details: [String: API.JSONValue]

        enum CodingKeys: String, CodingKey {
            case mode
            case phase
            case message
            case messageKey = "message_key"
            case messageParams = "message_params"
            case current
            case total
            case percent
            case phaseIndex = "phase_index"
            case phaseCount = "phase_count"
            case details
        }
    }

    struct JobResourceView: Codable, Hashable, Sendable {
        var resourceType: String
        var resourceId: String
        var relation: String

        enum CodingKeys: String, CodingKey {
            case resourceType = "resource_type"
            case resourceId = "resource_id"
            case relation
        }
    }

    struct JobRetryView: Codable, Hashable, Sendable {
        var created: Bool
        var job: API.JobView

        enum CodingKeys: String, CodingKey {
            case created
            case job
        }
    }

    /// 用户可见后台任务的持久化状态。
    /// 状态值是 API、CLI、前端和执行器共同依赖的稳定协议，不能拿临时协程状态
    /// 代替。``retry_wait`` 表示系统会自动重试，``blocked`` 表示必须由用户修复
    /// 配置或补充输入；二者都不是普通失败。
    /// 「用户忽略」刻意**不做成状态**：忽略只表达"我不打算处理了"，不改写
    /// "这件事失败过"这个事实。日志溯源、重试链（``retry_of_job_id``）与终态
    /// 集合都建立在 status 上，多一个终态会让每一处判定都要跟着改。忽略因此
    /// 记在 ``dismissed_at`` 这一维上，与 status 正交。
    typealias JobStatus = String
    // 取值：'queued', 'running', 'retry_wait', 'cancelling', 'waiting', 'blocked', 'succeeded', 'failed', 'cancelled'

    struct JobView: Codable, Hashable, Sendable {
        var id: String
        var jobType: String
        /// 任务类型在任务中心显示的名字（插件任务由处理器给出）；没有时显示端自己兜底
        var jobTypeLabel: String?
        var subject: String?
        var definitionVersion: Int
        var handlerRevision: String
        var promptRevision: String?
        var providerRef: String?
        var status: API.JobStatus
        /// 已确认的任务输入（永不包含密钥）
        var inputData: [String: API.JSONValue]
        var progress: API.JobProgressView
        var result: [String: API.JSONValue]?
        var error: [String: API.JSONValue]?
        var usage: [String: API.JSONValue]
        var resources: [API.JobResourceView]
        var origin: String
        var actorKind: String?
        var actorName: String?
        var parentJobId: String?
        var rootJobId: String?
        var retryOfJobId: String?
        var attempt: Int
        var maxAttempts: Int
        var revision: Int
        var cancelRequestedAt: String?
        /// 取消发起方；system: 前缀代表系统自动收口，前端据此隐藏「重新执行」
        var cancelRequestedBy: String?
        /// 用户忽略的时间；非空表示不再计入「需要处理」，但任务本身仍是失败
        var dismissedAt: String?
        /// 忽略操作者
        var dismissedBy: String?
        var createdAt: String
        var updatedAt: String
        var startedAt: String?
        var finishedAt: String?

        enum CodingKeys: String, CodingKey {
            case id
            case jobType = "job_type"
            case jobTypeLabel = "job_type_label"
            case subject
            case definitionVersion = "definition_version"
            case handlerRevision = "handler_revision"
            case promptRevision = "prompt_revision"
            case providerRef = "provider_ref"
            case status
            case inputData = "input_data"
            case progress
            case result
            case error
            case usage
            case resources
            case origin
            case actorKind = "actor_kind"
            case actorName = "actor_name"
            case parentJobId = "parent_job_id"
            case rootJobId = "root_job_id"
            case retryOfJobId = "retry_of_job_id"
            case attempt
            case maxAttempts = "max_attempts"
            case revision
            case cancelRequestedAt = "cancel_requested_at"
            case cancelRequestedBy = "cancel_requested_by"
            case dismissedAt = "dismissed_at"
            case dismissedBy = "dismissed_by"
            case createdAt = "created_at"
            case updatedAt = "updated_at"
            case startedAt = "started_at"
            case finishedAt = "finished_at"
        }
    }

    struct LanguageOption: Codable, Hashable, Sendable {
        /// ISO 639-1 语言码（zh / en / ja …）
        var code: String
        /// 该语言的本族名（TMDB name，缺失回落英文名）
        var name: String
        var englishName: String

        enum CodingKeys: String, CodingKey {
            case code
            case name
            case englishName = "english_name"
        }
    }

    /// 最近一次整理的结论——给用户"整理完成了什么"的反馈。
    struct LastOrganizeView: Codable, Hashable, Sendable {
        var finishedAt: String
        /// 改名归位的主文件数
        var renamed: Int
        /// 跟随改名的附属文件数（字幕、分集剧照等）
        var sidecarsRenamed: Int
        /// 跟随条目目录改名的镜像资产数（海报/背景/Logo/季海报/条目 NFO）
        var entryAssetsMoved: Int
        /// 本就符合规范、无需动作的文件数
        var alreadyOk: Int
        /// 计划阶段跳过的文件数（原因见预览）
        var skipped: Int
        /// 搬空后清理掉的目录数
        var removedDirs: Int
        var errors: [String]

        enum CodingKeys: String, CodingKey {
            case finishedAt = "finished_at"
            case renamed
            case sidecarsRenamed = "sidecars_renamed"
            case entryAssetsMoved = "entry_assets_moved"
            case alreadyOk = "already_ok"
            case skipped
            case removedDirs = "removed_dirs"
            case errors
        }
    }

    /// 最近一次扫描的结论——扫描常毫秒级结束，前端靠它给用户"点了有反应"的反馈。
    struct LastScanView: Codable, Hashable, Sendable {
        var finishedAt: String
        /// 本轮新入账文件数
        var scanned: Int
        var identified: Int
        var unidentified: Int
        /// 本轮标记丢失的文件数
        var markedMissing: Int
        /// 本轮自动清理出台账的丢失记录数（库开了自动清理才非 0）
        var clearedMissing: Int
        /// 本轮因已移除根路径而标记缺失的旧台账数
        var removedRootMarkedMissing: Int
        /// 本轮因已移除根路径而自动清理的旧台账数
        var removedRootCleared: Int
        /// 本轮已移除根路径台账的身份冲突数（需人工处理）
        var removedRootConflicts: Int
        /// 疑似写入中暂缓入账的文件数（稍后自动补扫）
        var deferred: Int
        /// 识别重试数：在位但待识别的文件重走识别链（不算新入账）
        var retried: Int
        /// 本轮扫描被用户手动停止（未扫完）
        var cancelled: Bool
        var errors: [String]

        enum CodingKeys: String, CodingKey {
            case finishedAt = "finished_at"
            case scanned
            case identified
            case unidentified
            case markedMissing = "marked_missing"
            case clearedMissing = "cleared_missing"
            case removedRootMarkedMissing = "removed_root_marked_missing"
            case removedRootCleared = "removed_root_cleared"
            case removedRootConflicts = "removed_root_conflicts"
            case deferred
            case retried
            case cancelled
            case errors
        }
    }

    /// 库的能力位（docs/design/library-other-kind.md 3.1）：前端按位显隐功能，
    /// 不按 kind 字面分叉——新增类型/来源时前端零改动。
    struct LibraryCapabilitiesView: Codable, Hashable, Sendable {
        /// 有外部刮削链（识别/刷新元数据/选图/待识别清单）
        var scraped: Bool
        /// 有季集结构（分集区、缺集统计）
        var episodic: Bool
        /// 有规范命名（整理功能）
        var naming: Bool
        /// 向媒体目录写 NFO/图片镜像
        var writeNfo: Bool
        /// 卡片主图默认宽高比（无真实尺寸时）
        var defaultAspect: Double
        /// Jellyfin 视图类型：movies / tvshows / homevideos / photos
        var jellyfinCollection: String
        /// 条目可播放；假 = 只可查看（图片库：点击开灯箱而非播放器）
        var playable: Bool

        enum CodingKeys: String, CodingKey {
            case scraped
            case episodic
            case naming
            case writeNfo = "write_nfo"
            case defaultAspect = "default_aspect"
            case jellyfinCollection = "jellyfin_collection"
            case playable
        }
    }

    /// 一次筛选下的全部候选值与计数。
    /// 与 /items 共用同一组筛选参数，因此两者口径天然一致：面板上显示多少部，
    /// 点下去墙上就是多少部。为 0 的候选值仍然返回（前端置灰不可点），
    /// 这是"永不空货架"的第一道闸。
    struct LibraryFacetsView: Codable, Hashable, Sendable {
        /// 当前条件下的命中总数
        var total: Int
        /// 类型，按数量倒序
        var genres: [API.FacetValueView]
        /// 地区，按数量倒序
        var countries: [API.FacetValueView]
        /// 年代，按时间倒序
        var decades: [API.FacetValueView]
        /// 观看状态：未看/在看/已看完是一个划分，另加我收藏的
        var watch: [API.FacetValueView]
        /// 评分档（找片）
        var ratings: [API.FacetValueView]
        /// 片长档（找片）
        var runtimes: [API.FacetValueView]
        /// 原始语言（找片）
        var languages: [API.FacetValueView]
        /// 分辨率（查库）
        var resolutions: [API.FacetValueView]
        /// 动态范围（查库）
        var hdr: [API.FacetValueView]
        /// 库存状态（查库）
        var stock: [API.FacetValueView]

        enum CodingKeys: String, CodingKey {
            case total
            case genres
            case countries
            case decades
            case watch
            case ratings
            case runtimes
            case languages
            case resolutions
            case hdr
            case stock
        }
    }

    /// 条目详情页的一个物理文件（一个版本 / 一集）。
    struct LibraryFileView: Codable, Hashable, Sendable {
        var id: Int
        var filePath: String
        var fileName: String
        var sizeBytes: Int
        var container: String?
        var resolution: String?
        var videoCodec: String?
        var hdr: String?
        var bitDepth: Int?
        var durationSeconds: Int?
        var bitRate: Int?
        var frameRate: Double?
        var colorSpace: String?
        var mediaSource: String?
        /// 片源为人工标注（含 user-lowest 哨兵）
        var mediaSourceManual: Bool
        var releaseGroup: String?
        /// imported（入库管线）/ scanned（存量扫描）
        var source: String
        var seasonNumber: Int
        var episodeNumber: Int
        /// 文件当前不在磁盘（missing 标记）
        var missing: Bool
        /// 生命周期：in_place 在位 / missing 缺失 / trashed 待回收
        var state: String
        /// 待回收的预计自动清理时间；null = 不自动删（2026-08-17 之前的旧数据）
        var purgeAfter: String?
        /// 用户在重复文件页点过「都留着」的时间；null=未标记
        var keptAt: String?
        /// 音轨列表；null=尚未探测（ffprobe 缺失或文件不可达）
        var audioStreams: [API.AudioStreamView]?
        /// 字幕列表：内封轨 + 外挂文件
        var subtitleStreams: [API.SubtitleStreamView]
        /// 当前成员起播时会放的音轨 / 字幕与原因；null = 原盘或尚未探测轨道（界面退回按片源标注的默认旗标展示）
        var playbackDefaults: API.TrackDefaultsView?
        /// 有效章节列表（内嵌或按时长合成）；null=所在库未开启「生成章节」或尚未探测
        var chapters: [API.ChapterView]?
        /// 网盘上的副本；null = 只在本地（没有网盘副本）
        var cloud: API.FileCloudView?
        var addedAt: String

        enum CodingKeys: String, CodingKey {
            case id
            case filePath = "file_path"
            case fileName = "file_name"
            case sizeBytes = "size_bytes"
            case container
            case resolution
            case videoCodec = "video_codec"
            case hdr
            case bitDepth = "bit_depth"
            case durationSeconds = "duration_seconds"
            case bitRate = "bit_rate"
            case frameRate = "frame_rate"
            case colorSpace = "color_space"
            case mediaSource = "media_source"
            case mediaSourceManual = "media_source_manual"
            case releaseGroup = "release_group"
            case source
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case missing
            case state
            case purgeAfter = "purge_after"
            case keptAt = "kept_at"
            case audioStreams = "audio_streams"
            case subtitleStreams = "subtitle_streams"
            case playbackDefaults = "playback_defaults"
            case chapters
            case cloud
            case addedAt = "added_at"
        }
    }

    /// 图廊按条目分的一组（一部作品的全部图），墙上是一段标题 + 一面瀑布流。
    struct LibraryGalleryGroupView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        /// 这一组的详情落点库：段标题与灯箱「前往详情」的地址按它拼。单库图廊恒等于本库；「我的收藏」的图廊跨库，每组各带自己的落点库
        var libraryId: Int
        var kind: API.MediaKind
        var title: String
        var year: Int?
        /// 当前观看者是否收藏了这部作品：瓦片右上角的心形角标与灯箱里那颗心的初始态
        var isFavorite: Bool
        var images: [API.LibraryGalleryImageView]

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case libraryId = "library_id"
            case kind
            case title
            case year
            case isFavorite = "is_favorite"
            case images
        }
    }

    /// 图廊里的一张图：条目的海报 / 剧照 / 分集剧照 / 章节场景图之一。
    /// 影视库与其他库的「图床浏览模式」把这些图铺平成一面瀑布流墙，灯箱里
    /// 除了看图还能一键进条目详情、从这一帧起播——所以每张图都带着它在
    /// 作品里的坐标（季集号 + 起播秒数），前端拼播放地址时不必再查详情。
    struct LibraryGalleryImageView: Codable, Hashable, Sendable {
        /// poster=海报 / backdrop=横幅剧照 / still=分集剧照 / chapter=章节场景图
        var kind: String
        /// 图片地址：本地资产相对路径或 TMDB 图床绝对地址（前端走缓存代理）
        var url: String
        /// 宽高比：海报按真实像素或 2:3 惯例，剧照与场景图 16:9
        var aspect: Double
        /// 角标文案：海报 / 剧照 / 第 N 集 / 章节标题
        var label: String
        /// 分集剧照与剧集章节图所属的季号
        var season: Int?
        /// 分集剧照与剧集章节图所属的集号
        var episode: Int?
        /// 章节场景图对应的起播秒数（「从此处播放」）；其它图为 null
        var tSeconds: Double?

        enum CodingKeys: String, CodingKey {
            case kind
            case url
            case aspect
            case label
            case season
            case episode
            case tSeconds = "t_seconds"
        }
    }

    /// 海报墙 A-Z 索引条的一档（按标题排序下的首字母分组）。
    struct LibraryIndexEntryView: Codable, Hashable, Sendable {
        /// 首字母档：A-Z，落不进的（数字/符号/假名等）为 #
        var initial: String
        /// 该档的条目数
        var count: Int
        /// 该档第一格在按标题排序中的位置——即 /items?sort=title&offset= 的取值
        var offset: Int

        enum CodingKeys: String, CodingKey {
            case initial
            case count
            case offset
        }
    }

    /// 剧集库海报 hover 的在位库存完整度摘要。
    struct LibraryInventorySummaryView: Codable, Hashable, Sendable {
        /// 在位正季数；仅特别篇时为 0
        var seasonCount: Int
        /// 摘要覆盖的在位去重集数
        var episodeCount: Int
        /// 只覆盖一季时的季号（0=特别篇）；多季为 NULL
        var seasonNumber: Int?
        /// 摘要所覆盖季的 TMDB 已知总集数；任一季未知时为 NULL
        var totalEpisodeCount: Int?
        /// 是否覆盖 TMDB 已知的全部正季
        var allSeasonsOwned: Bool
        /// 摘要所覆盖的每一季是否都已收齐
        var allEpisodesOwned: Bool

        enum CodingKeys: String, CodingKey {
            case seasonCount = "season_count"
            case episodeCount = "episode_count"
            case seasonNumber = "season_number"
            case totalEpisodeCount = "total_episode_count"
            case allSeasonsOwned = "all_seasons_owned"
            case allEpisodesOwned = "all_episodes_owned"
        }
    }

    /// 条目详情页的完整数据：基本信息 + 本地刮削元数据 + 逐文件真实规格。
    /// 图片优先级：条目目录里的本地美术图（poster.jpg/fanart.jpg，走
    /// /libraries/.../artwork 接口的相对路径）优先，其次 TMDB 图床绝对地址
    /// ——前端按"是否 http 开头"区分两种加载方式。
    struct LibraryItemDetailView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var kind: API.MediaKind
        /// 身份来源：tmdb / local（local=未识别或其他库）
        var source: String
        /// TMDB 条目 ID；本地来源条目为 null
        var tmdbId: Int?
        var imdbId: String?
        var doubanId: String?
        var title: String
        var originalTitle: String
        /// 国际英文名；「搜索资源」与中文名、原名一起搜
        var englishTitle: String?
        /// 中文片名：读者界面不是中文、片名显示为别的语言时给出，「搜索资源」带上它（中文 PT 站的主搜索词）；与片名相同或未知时为 null
        var chineseTitle: String?
        var year: Int?
        var posterUrl: String?
        var backdropUrl: String?
        /// 片名 Logo（透明底 PNG）；没有时前端显示文字片名
        var logoUrl: String?
        /// 主图宽高比（同海报墙）
        var primaryAspect: Double
        /// NFO 本地刮削元数据；目录里没有可用 NFO 时为 null
        var localMeta: API.LocalMetaView?
        /// 条目在磁盘上的目录（删除确认时展示）
        var entryDirs: [String]
        var files: [API.LibraryFileView]
        var fileCount: Int
        var totalSizeBytes: Int
        /// 季号列表（电影为空）
        var seasons: [Int]
        /// 该条目正在后台刮削元数据
        var scraping: Bool
        /// 刮削当前阶段；没在刮为 null
        var scrapingPhase: String?
        /// 章节场景图正在后台生成
        var chaptersPending: Bool
        /// 所属作品系列名；不属于任何系列为 null
        var seriesName: String?
        /// 所属系列合集的 id；本库没生成该合集时为 null
        var seriesCollectionId: Int?
        /// 这部片所属的合集（不含系列与「我的收藏」）
        var collections: [API.ItemCollectionRef]
        /// 剧集播出状态（同海报墙）：airing=在播 / ended=完结；电影或状态未知为 null
        var airStatus: String?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case kind
            case source
            case tmdbId = "tmdb_id"
            case imdbId = "imdb_id"
            case doubanId = "douban_id"
            case title
            case originalTitle = "original_title"
            case englishTitle = "english_title"
            case chineseTitle = "chinese_title"
            case year
            case posterUrl = "poster_url"
            case backdropUrl = "backdrop_url"
            case logoUrl = "logo_url"
            case primaryAspect = "primary_aspect"
            case localMeta = "local_meta"
            case entryDirs = "entry_dirs"
            case files
            case fileCount = "file_count"
            case totalSizeBytes = "total_size_bytes"
            case seasons
            case scraping
            case scrapingPhase = "scraping_phase"
            case chaptersPending = "chapters_pending"
            case seriesName = "series_name"
            case seriesCollectionId = "series_collection_id"
            case collections
            case airStatus = "air_status"
        }
    }

    /// 海报行「选中展开」要的展示信息（电视首页，同 Netflix 电视版的焦点卡）。
    /// 海报墙列表（``LibraryItemView``）只带画格子要的字段；焦点停在某张海报上时，
    /// 它展开成横版剧照卡、下面写类型 / 时长 / 分级与两行简介——这些字段一行二十部
    /// 整批取一次，不逐张拉详情（详情带全部文件清单，一部剧上百集）。
    struct LibraryItemShowcaseView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        /// 横版剧照：本地资产优先，回落 TMDB w1280（展开卡约 800 点宽，4K 下 1600px，列表那张 w780 发虚）
        var backdropUrl: String?
        /// 片名 Logo（透明底 PNG）；没有时前端写文字片名
        var logoUrl: String?
        /// 简介（前端最多显示两行）
        var overview: String?
        /// 类型（前端取前两个）
        var genres: [String]
        /// 片长（电影用；剧集为单集时长，前端不显示）
        var runtimeMinutes: Int?
        /// 分级（优先 CN，无则 US）
        var contentRating: String?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case backdropUrl = "backdrop_url"
            case logoUrl = "logo_url"
            case overview
            case genres
            case runtimeMinutes = "runtime_minutes"
            case contentRating = "content_rating"
        }
    }

    /// 库内一个媒体条目的库存聚合（单库海报墙的一格）。
    struct LibraryItemView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var kind: API.MediaKind
        /// 所属库；单库墙上恒为该库
        var libraryId: Int?
        /// 身份来源：tmdb / local（local=未识别或其他库）
        var source: String
        /// TMDB 条目 ID；本地来源条目为 null
        var tmdbId: Int?
        var title: String
        var year: Int?
        var posterUrl: String?
        var backdropUrl: String?
        /// 主图宽高比（真实像素尺寸或来源惯例），卡片按它排版
        var primaryAspect: Double
        /// 内容日期：影视为上映/首播日，本地条目为拍摄/录制日（图片库按月分组与悬停日期用）
        var releaseDate: String?
        /// 评分（0~10，TMDB 或 NFO）；海报墙默认不印，悬停层与按评分排序/筛选时才显示
        var rating: Double?
        /// 主图的微缩占位图 data URI（约 300 字节）：缩略图到达前铺一层模糊色块
        var posterBlur: String?
        /// 条目的首个在位文件 id（一文件一条目的库用它取原图；多文件条目取最早入账的）
        var primaryFileId: Int?
        var fileCount: Int
        var totalSizeBytes: Int
        var seasons: [Int]
        var episodeCount: Int
        var resolutions: [String]
        /// 标记 missing 的文件数（>0 时前端提示）
        var missingCount: Int
        /// 剧集播出状态：airing=在播 / ended=完结；电影或状态未知为 NULL
        var airStatus: String?
        /// 已播出但所有媒体库里都没有的正季集数（电影恒 0）——「补齐缺集」的依据
        var missingEpisodeCount: Int
        /// 最近一次文件入账时间（首页「最近添加」排序依据）
        var addedAt: String?
        /// 当前观看者是否收藏了这部作品（海报右上角那颗心）；不认人的调用恒 False
        var isFavorite: Bool
        /// 最近一次可追溯入库批次的剧集摘要；NULL=电影或迁移前旧台账
        var recentAddition: API.LibraryRecentAdditionView?
        /// 本库在位剧集相对 TMDB 季集结构的完整度摘要；电影或无有效集号为 NULL
        var inventorySummary: API.LibraryInventorySummaryView?
        /// 在位但尚未探出介质规格的文件数——扫描补探阶段前端据此把「还在处理」的条目排到海报墙前面并点亮标记
        var probePendingCount: Int
        /// 在位文件里最好的动态范围：Dolby Vision / HDR10+ / HDR10 / HLG / HDR；SDR 或没请求 badges=hdr 时为 null
        var dynamicRange: String?
        /// 有在位文件带杜比全景声（Atmos）音轨；没请求 badges=atmos 时为 null（未知）
        var hasAtmos: Bool?
        /// 有中文字幕（内封轨或外挂文件；剧集任一集有即算）；没请求 badges=zh 时为 null（未知）
        var hasChineseSubtitle: Bool?
        /// 当前观看者最近一次看到一半的进度（1~99）；没在看、没请求 badges=progress 或不认人的调用为 null
        var progressPercent: Int?
        /// 剧集：本墙在位集里当前观看者还没看完的集数；电影、没请求 badges=unwatched 或不认人的调用为 null
        var unplayedCount: Int?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case kind
            case libraryId = "library_id"
            case source
            case tmdbId = "tmdb_id"
            case title
            case year
            case posterUrl = "poster_url"
            case backdropUrl = "backdrop_url"
            case primaryAspect = "primary_aspect"
            case releaseDate = "release_date"
            case rating
            case posterBlur = "poster_blur"
            case primaryFileId = "primary_file_id"
            case fileCount = "file_count"
            case totalSizeBytes = "total_size_bytes"
            case seasons
            case episodeCount = "episode_count"
            case resolutions
            case missingCount = "missing_count"
            case airStatus = "air_status"
            case missingEpisodeCount = "missing_episode_count"
            case addedAt = "added_at"
            case isFavorite = "is_favorite"
            case recentAddition = "recent_addition"
            case inventorySummary = "inventory_summary"
            case probePendingCount = "probe_pending_count"
            case dynamicRange = "dynamic_range"
            case hasAtmos = "has_atmos"
            case hasChineseSubtitle = "has_chinese_subtitle"
            case progressPercent = "progress_percent"
            case unplayedCount = "unplayed_count"
        }
    }

    /// 首页「按类型找电影 / 剧集」的一格：一个 TMDB 类型、跨库部数，以及贴在卡片上的封面。
    /// 封面是这个类型**最近入库**、有剧照的那部片——色块同时是「这个类型新来了什么」
    /// 的提示。部数多的类型先挑，同一部片不会贴在两个类型上。
    struct LibraryKindGenreView: Codable, Hashable, Sendable {
        /// TMDB genre id；点进去带 g=value 开墙
        var value: String
        /// 类型中文名
        var label: String
        /// 跨库去重后的部数
        var count: Int
        /// 封面那部片的条目 id；没有可用剧照时为空
        var coverItemId: Int?
        /// 封面那部片的片名
        var coverTitle: String?
        /// 封面剧照（横版）；本地资产优先，回落 TMDB 图床
        var coverUrl: String?

        enum CodingKeys: String, CodingKey {
            case value
            case label
            case count
            case coverItemId = "cover_item_id"
            case coverTitle = "cover_title"
            case coverUrl = "cover_url"
        }
    }

    /// 按类型的跨库墙（「全部电影」等）的概况：由哪些库组成、共几部。
    /// 口径见 ``services.library.items.kind_library_ids``：观看者可见 ∩ 该类型 ∩
    /// 没勾「从首页排除」。同一部片在多个库里只算一部。
    struct LibraryKindSummaryView: Codable, Hashable, Sendable {
        /// 库类型：电影 / 剧集 / 其他视频
        var kind: String
        /// 参与聚合的库 id（升序）
        var libraryIds: [Int]
        /// 符合当前筛选的作品数（跨库去重）
        var itemCount: Int

        enum CodingKeys: String, CodingKey {
            case kind
            case libraryIds = "library_ids"
            case itemCount = "item_count"
        }
    }

    /// 创建/更新库的请求体。kind/source 仅创建时生效，更新时忽略（创建后不可改）。
    struct LibraryPayload: Codable, Hashable, Sendable {
        /// 库的展示名（全局唯一）
        var name: String
        /// 内容形态：movie=电影 / tv=剧集 / video=其他（无结构假设）
        var kind: API.MediaKind
        /// 身份来源：tmdb / local；不传按形态默认（movie、tv → tmdb，video → local）。与 kind 一起定位库的能力档案，创建后不可改
        var source: String?
        /// 缺图时是否从视频抓帧生成缩略图：本地来源内容的封面、剧集库里 TMDB 没有剧照的分集（网络挂载库抓帧等于全量下载，可关）；不传表示不改动，新建时默认开启
        var generateThumbnails: Bool?
        /// 是否生成并展示视频章节：场景图在后台低优先级作业里抓（每个文件按章节数 seek 若干次），详情页章节横排、图廊章节图与 Jellyfin 合成章节都随它开关；关闭时文件自带的内嵌章节仍供播放器跳章，已生成的图保留。从关改为开会立即在后台补齐库内已有视频的章节，从开改为关会停掉进行中的章节生成。不传表示不改动，新建时默认关闭
        var extractChapterImages: Bool?
        /// 是否识别剧集的片头片尾（只对剧集库起作用）：每集入库时算一次音频指纹、整季比对，播放时给「跳过片头」与提前的「下一集」。从关改为开会在后台补齐库内已有剧集，从开改为关会停掉进行中的识别、播放时不再给按钮（已算的结果保留）。不传表示不改动，新建时默认开启
        var detectMediaSegments: Bool?
        /// 是否从首页「最近添加」等汇总里排除该库；不传表示不改动，新建时默认关闭
        var excludeFromHome: Bool?
        /// 是否按作品系列自动生成合集（《哈利·波特》这种）。这是**展示**偏好：关掉之后系列信息照常落库、NFO 的 <set> 照常写，只是合集页不自动多出几十个系列；重新打开会把已有的系列补齐，不重新联网刮削。不传表示不改动，新建时默认开启
        var autoSeriesCollections: Bool?
        /// 可见范围：everyone=对全部成员自动开放（含以后新建的成员）/ selected=只对 member_ids 里显式授权的成员开放；不传表示不改动，新建时默认 everyone
        var accessMode: String?
        /// 超管本人是否可浏览本库内容（管理权不受影响）；不传表示不改动，新建时默认可浏览
        var adminVisible: Bool?
        /// 显式授权的成员 id（整体覆盖式；与成员管理页的可见库白名单是同一份数据）；不传表示不改动
        var memberIds: [Int]?
        /// 根路径列表（绝对路径），第一个为主根——新入库落在这里。外部库源（内容在远程媒体服务器上）可以为空
        var rootPaths: [String]?
        /// 外部库源的连接配置（远程地址、远程库 id 等，按来源插件声明的表单提交）；内置来源（tmdb/local）不接受
        var sourceConfig: [String: API.JSONValue]?
        /// 收藏范围条件（条件间 AND、条件内任一匹配）；genres 存 TMDB 类型 ID，origin_countries 存国家码；空=未声明
        var matchRules: [[String: API.JSONValue]]?
        /// 扫描后自动清理已确认丢失的库存记录（只删台账不动磁盘，不可恢复）；不传表示不改动，新建时默认关闭
        var autoClearMissing: Bool?
        /// 库级刮削偏好覆盖（语言/选图/命名/目录写入，即「刮削与整理」的全部字段）；不传=不改动，空对象=清空覆盖回到全跟全局。语言与选图这类产物挂全局条目的设置，按条目的**刮削归属库**生效
        var scrapeOverrides: [String: API.JSONValue]?
        /// 是否启用实时文件监控（关闭后该库不建 watchdog 监听，靠定期对账与手动扫描发现新文件——SMB/NFS 网络挂载建议关闭）；不传表示不改动，新建时默认开启
        var realtimeWatch: Bool?
        /// 主根在网盘时本地也保留一份（两边都留、当备份，上传后不腾空本地）；不传表示不改动，新建时默认关闭
        var keepLocal: Bool?
        /// 网盘根目录（整体覆盖式）：挂上即纳管——目录里已有的视频按文件名识别入库，不下载、不改动网盘上的文件；拿掉只删台账，不动网盘。不传表示不改动
        var cloudFolders: [API.CloudFolderPayload]?

        enum CodingKeys: String, CodingKey {
            case name
            case kind
            case source
            case generateThumbnails = "generate_thumbnails"
            case extractChapterImages = "extract_chapter_images"
            case detectMediaSegments = "detect_media_segments"
            case excludeFromHome = "exclude_from_home"
            case autoSeriesCollections = "auto_series_collections"
            case accessMode = "access_mode"
            case adminVisible = "admin_visible"
            case memberIds = "member_ids"
            case rootPaths = "root_paths"
            case sourceConfig = "source_config"
            case matchRules = "match_rules"
            case autoClearMissing = "auto_clear_missing"
            case scrapeOverrides = "scrape_overrides"
            case realtimeWatch = "realtime_watch"
            case keepLocal = "keep_local"
            case cloudFolders = "cloud_folders"
        }
    }

    /// 让条目进入「最近添加」的最后一批剧集的紧凑摘要。
    struct LibraryRecentAdditionView: Codable, Hashable, Sendable {
        var seasonCount: Int
        var episodeCount: Int
        /// 仅涉及一季时的季号；跨季为 NULL
        var seasonNumber: Int?
        /// 同季连续批次的起始集；否则 NULL
        var firstEpisodeNumber: Int?
        /// 同季连续批次的结束集；否则 NULL
        var lastEpisodeNumber: Int?
        /// 本批是否完整覆盖该季 TMDB 已知集数
        var completeSeason: Bool

        enum CodingKeys: String, CodingKey {
            case seasonCount = "season_count"
            case episodeCount = "episode_count"
            case seasonNumber = "season_number"
            case firstEpisodeNumber = "first_episode_number"
            case lastEpisodeNumber = "last_episode_number"
            case completeSeason = "complete_season"
        }
    }

    /// 筛空之后的出路。
    /// 不渲染空墙，而是告诉用户「放宽哪一条能救回多少部」。**只列救得回内容的
    /// 条件**——多维交叉时经常出现"去掉它还是 0 部"的剔除项，把它们摆出来是
    /// 噪音不是建议；一条都救不回时 suggestions 为空，前端只留「清空全部条件」。
    struct LibraryRelaxView: Codable, Hashable, Sendable {
        /// 当前条件下的命中数（调用方通常在它为 0 时才用本接口）
        var total: Int
        /// 按能救回的数量倒序，最多三条
        var suggestions: [API.RelaxSuggestionView]

        enum CodingKeys: String, CodingKey {
            case total
            case suggestions
        }
    }

    /// 媒体库重排的请求体：必须一次给全所有库的 id（漏/多/重复都拒绝）。
    struct LibraryReorderPayload: Codable, Hashable, Sendable {
        /// 全部媒体库 id 的目标顺序（越靠前展示越靠前）
        var orderedIds: [Int]

        enum CodingKeys: String, CodingKey {
            case orderedIds = "ordered_ids"
        }
    }

    struct LibrarySearchHit: Codable, Hashable, Sendable {
        var item: API.LibraryItemView
        var libraryIds: [Int]
        var match: API.LibrarySearchMatch

        enum CodingKeys: String, CodingKey {
            case item
            case libraryIds = "library_ids"
            case match
        }
    }

    /// 可解释的命中证据；原始名称保留，客户端无需知道拼音索引的实现。
    struct LibrarySearchMatch: Codable, Hashable, Sendable {
        var type: String
        var sourceField: String
        var matchedName: String
        var label: String
        var labelKey: String?
        var labelParams: [String: API.JSONValue]?
        var personId: Int?

        enum CodingKeys: String, CodingKey {
            case type
            case sourceField = "source_field"
            case matchedName = "matched_name"
            case label
            case labelKey = "label_key"
            case labelParams = "label_params"
            case personId = "person_id"
        }
    }

    struct LibrarySearchPerson: Codable, Hashable, Sendable {
        var id: Int
        /// TMDB 影人 ID：客户端据此打开库内影人页（与演职员入口同一页）
        var tmdbPersonId: Int?
        var name: String
        var profilePath: String?
        /// 头像地址：本地已下载给本地，否则给 TMDB 图床；没有照片为空
        var avatarUrl: String?
        var itemCount: Int
        var match: API.LibrarySearchMatch

        enum CodingKeys: String, CodingKey {
            case id
            case tmdbPersonId = "tmdb_person_id"
            case name
            case profilePath = "profile_path"
            case avatarUrl = "avatar_url"
            case itemCount = "item_count"
            case match
        }
    }

    struct LibrarySearchSuggestion: Codable, Hashable, Sendable {
        var type: String
        var text: String
        /// 为什么联想到它，与结果卡片同一份命中原因（如「演员：李一桐」）
        var label: String?
        var mediaItemId: Int?
        var personId: Int?

        enum CodingKeys: String, CodingKey {
            case type
            case text
            case label
            case mediaItemId = "media_item_id"
            case personId = "person_id"
        }
    }

    /// 索引更新不改变同一次浏览的候选顺序；库存和权限在每一页实时核验。
    struct LibrarySearchView: Codable, Hashable, Sendable {
        var query: String
        var personId: Int?
        var items: [API.LibrarySearchHit]
        var people: [API.LibrarySearchPerson]
        var suggestions: [API.LibrarySearchSuggestion]
        var nextCursor: String?
        /// 名称索引尚有待更新实体；查询已合并最新名称
        var indexPending: Bool

        enum CodingKeys: String, CodingKey {
            case query
            case personId = "person_id"
            case items
            case people
            case suggestions
            case nextCursor = "next_cursor"
            case indexPending = "index_pending"
        }
    }

    /// 库存统计快照（台账变化时重算，查询时直接读取 library 表）。
    /// **扫描进行中读到的是中间态，不是结论**：扫描按事务分批落账，文件先入账、
    /// 随后才识别，所以 ``unidentified_count`` 在扫描途中会先冲高再回落（一次
    /// 上万文件的扫描中途读到两千多、扫完是 0，两个数都是真的）。要判断"这个库
    /// 还有多少待识别"，先看同一响应里的 ``scanning``：为 true 时这几个数只能当
    /// 进度看。刻意不把统计改成"只在扫描结束后更新"——那会让扫描期间完全看不到
    /// 进展，比抖动更糟。
    struct LibraryStats: Codable, Hashable, Sendable {
        /// 在位且已识别的媒体条目数
        var itemCount: Int
        /// 在位文件总数（含待识别）
        var fileCount: Int
        /// 在位文件总大小（字节）
        var totalSizeBytes: Int
        /// 在位待识别文件数（不含已忽略）；scanning=true 时是中间态，扫完才是结论
        var unidentifiedCount: Int
        /// 标记 missing 的文件数（缺失清单入口）
        var missingCount: Int
        /// 在位且被用户忽略的文件数（不再参与识别，可在已忽略清单恢复）
        var ignoredCount: Int

        enum CodingKeys: String, CodingKey {
            case itemCount = "item_count"
            case fileCount = "file_count"
            case totalSizeBytes = "total_size_bytes"
            case unidentifiedCount = "unidentified_count"
            case missingCount = "missing_count"
            case ignoredCount = "ignored_count"
        }
    }

    struct LibraryView: Codable, Hashable, Sendable {
        var id: Int
        var name: String
        var kind: API.MediaKind
        /// 身份来源：tmdb / local / 外部库源
        var source: String
        /// 外部库源的展示名（如「飞牛影视」）；内置来源为 null
        var sourceTitle: String?
        /// 外部库源的标识图标（前端图标库的 key）；内置来源为 null
        var sourceIcon: String?
        /// 外部库源是否已带连接配置（source_config 非空）；内置来源恒 false
        var sourceConfigured: Bool?
        /// 外部库源最近一次同步时间；内置来源或从未同步为 null
        var lastSourceSyncAt: String?
        var capabilities: API.LibraryCapabilitiesView
        /// 缺图时是否抓帧生成缩略图（本地内容封面、TMDB 无剧照的分集）
        var generateThumbnails: Bool
        /// 是否生成并展示视频章节（默认关，按库打开）
        var extractChapterImages: Bool
        /// 是否识别剧集的片头片尾（默认开，只对剧集库起作用）
        var detectMediaSegments: Bool
        /// 是否从首页汇总里排除
        var excludeFromHome: Bool
        /// 是否按作品系列自动生成合集（展示偏好）
        var autoSeriesCollections: Bool
        /// 可见范围：everyone=所有成员 / selected=指定成员
        var accessMode: String
        /// 超管本人是否可浏览本库内容
        var adminVisible: Bool
        /// 显式授权的成员 id（仅管理员可见，成员端恒空）
        var memberIds: [Int]
        /// 当前请求主体能否浏览本库内容。成员端恒 true（看不到的库根本不在列表里）；超管端为 false 时表示只有管理权：首页显示带锁的管理卡片，海报墙/详情/播放不可用
        var viewerAccess: Bool
        var rootPaths: [String]
        /// 主根路径（root_paths 第一项）
        var primaryRoot: String?
        var isDefault: Bool
        /// 收藏范围条件
        var matchRules: [[String: API.JSONValue]]
        /// 扫描后自动清理已确认丢失的库存记录
        var autoClearMissing: Bool
        /// 是否启用实时文件监控
        var realtimeWatch: Bool
        /// 主根在网盘时本地也保留一份（上传后不腾空本地）
        var keepLocal: Bool?
        /// 任一根路径落在网络挂载（NFS/SMB/fuse）上。这种库实时监控收不到远端变更，新文件靠定期对账发现——界面据此把话说清楚，而不是让开关看起来有效
        var networkMount: Bool
        /// 封面是用户上传的自定义图（而非自动拼贴）。前端据此决定「恢复自动拼贴」按钮的形态，以及空库要不要照样出图
        var customCover: Bool
        /// 库级刮削偏好覆盖；空对象 = 全跟全局设置
        var scrapeOverrides: [String: API.JSONValue]
        var stats: API.LibraryStats
        /// 是否正在扫描
        var scanning: Bool
        /// 扫描实时进度
        var scanProgress: API.ScanProgressView?
        /// 最近一次扫描结论
        var lastScan: API.LastScanView?
        /// 是否正在整理文件名
        var organizing: Bool
        /// 整理实时进度（与扫描进度同构）
        var organizeProgress: API.ScanProgressView?
        /// 最近一次整理结论
        var lastOrganize: API.LastOrganizeView?
        /// 整库元数据刷新状态；没在刷为 null
        var metadataRefresh: API.MetadataRefreshView?
        /// 整库生成章节的作业状态（排队/进行中）；没在生成为 null
        var chapterJob: API.ChapterJobView?
        /// 正在上传到网盘的进度；没在传为 null
        var cloudUpload: API.CloudUploadView?
        /// 网盘根目录（管理员端恒为数组，成员端为 null）；有主根在网盘的，root_paths 第一项是本地暂存目录
        var cloudFolders: [API.CloudFolderView]?
        var createdAt: String
        var updatedAt: String

        enum CodingKeys: String, CodingKey {
            case id
            case name
            case kind
            case source
            case sourceTitle = "source_title"
            case sourceIcon = "source_icon"
            case sourceConfigured = "source_configured"
            case lastSourceSyncAt = "last_source_sync_at"
            case capabilities
            case generateThumbnails = "generate_thumbnails"
            case extractChapterImages = "extract_chapter_images"
            case detectMediaSegments = "detect_media_segments"
            case excludeFromHome = "exclude_from_home"
            case autoSeriesCollections = "auto_series_collections"
            case accessMode = "access_mode"
            case adminVisible = "admin_visible"
            case memberIds = "member_ids"
            case viewerAccess = "viewer_access"
            case rootPaths = "root_paths"
            case primaryRoot = "primary_root"
            case isDefault = "is_default"
            case matchRules = "match_rules"
            case autoClearMissing = "auto_clear_missing"
            case realtimeWatch = "realtime_watch"
            case keepLocal = "keep_local"
            case networkMount = "network_mount"
            case customCover = "custom_cover"
            case scrapeOverrides = "scrape_overrides"
            case stats
            case scanning
            case scanProgress = "scan_progress"
            case lastScan = "last_scan"
            case organizing
            case organizeProgress = "organize_progress"
            case lastOrganize = "last_organize"
            case metadataRefresh = "metadata_refresh"
            case chapterJob = "chapter_job"
            case cloudUpload = "cloud_upload"
            case cloudFolders = "cloud_folders"
            case createdAt = "created_at"
            case updatedAt = "updated_at"
        }
    }

    /// 对话框模型选择器的一个选项（口径见 services.llm_config 模块说明）。
    struct LlmModelOptionView: Codable, Hashable, Sendable {
        /// 提交给 session.start 的模型引用，一律「实例名/模型id」
        var ref: String
        /// 展示文案：模型 id；同 id 出现在多个实例的菜单里时为「模型id（实例名）」
        var label: String
        /// 模型 id
        var modelId: String
        /// 所属实例 id
        var providerId: Int
        /// 所属实例名
        var providerName: String
        /// 是否为智能体默认模型（AI 设定），清单里恰有一个
        var isDefault: Bool
        /// 该模型的思考档位菜单；空 = 隐藏档位选择器
        var thinkingLevels: [String]
        /// 是否显示在模型菜单里（默认规则 + 用户在「管理模型」里的选择）
        var shown: Bool?
        /// 服务商已停用（照常可用）
        var deprecated: Bool?
        /// 发布日期 YYYY-MM-DD
        var released: String?
        /// 模型的展示名（公共目录）
        var displayName: String?
        /// 上下文窗口（token）
        var contextWindow: Int?
        /// 单价（每百万 token）
        var cost: API.ModelCost?

        enum CodingKeys: String, CodingKey {
            case ref
            case label
            case modelId = "model_id"
            case providerId = "provider_id"
            case providerName = "provider_name"
            case isDefault = "is_default"
            case thinkingLevels = "thinking_levels"
            case shown
            case deprecated
            case released
            case displayName = "display_name"
            case contextWindow = "context_window"
            case cost
        }
    }

    /// 条目的展示元数据：本地 NFO > 库内刮削档案 > TMDB 实时兜底；
    /// 三个来源都拉不到时整体为 null（docs/design/metadata.md 第 5 节）。
    struct LocalMetaView: Codable, Hashable, Sendable {
        var plot: String?
        var rating: Double?
        var runtimeMinutes: Int?
        var genres: [String]
        var directors: [String]
        /// 从 person 关系表读取的结构化导演；空列表时前端回退 directors 姓名
        var directorCredits: [API.DirectorView]
        var actors: [API.ActorView]
        /// 来源 NFO 文件名（source=nfo 时给出）
        var nfoName: String
        /// 信息出处：nfo=本地刮削 / db=库内档案 / tmdb=实时兜底
        var source: String

        enum CodingKeys: String, CodingKey {
            case plot
            case rating
            case runtimeMinutes = "runtime_minutes"
            case genres
            case directors
            case directorCredits = "director_credits"
            case actors
            case nfoName = "nfo_name"
            case source
        }
    }

    /// 「我的设备」列表里的一台设备（登录设备或 Jellyfin 播放器）。
    struct LoginDeviceView: Codable, Hashable, Sendable {
        /// 设备 id：登录设备为 ld-<n>，Jellyfin 播放器为 jf-<n>
        var id: String
        /// web / ios / tvos / macos / android / cli / worker / manual / jellyfin
        var kind: String
        /// 给人看的类型名：浏览器、iOS App、命令行、Infuse……
        var kindLabel: String
        /// login=用密码登录的（改密即下线）；paired=配对或手工创建的（改密默认保留）
        var family: String
        var name: String
        /// full=与主人相同的权限；transcode=只能转码
        var scope: String
        var platform: String?
        var clientVersion: String?
        var createdAt: String
        var lastSeenAt: String?
        var lastSeenIp: String?
        /// 网页会话的过期时间
        var expiresAt: String?
        /// 是不是发起本次请求的这台设备
        var current: Bool
        /// 此刻是否有一条活着的转码控制连接（只有转码器有长连接；其余设备恒为 false，在不在用看 last_seen_at）
        var connected: Bool
        /// 能否改名（Jellyfin 播放器的名字由客户端上报，不能改）
        var renamable: Bool
        /// 主人：成员 id；0 = 超管
        var ownerId: Int
        var ownerUsername: String
        var ownerNickname: String
        /// 推送状态；只有 App 类设备、且在设备列表里才有
        var push: API.DevicePushView?

        enum CodingKeys: String, CodingKey {
            case id
            case kind
            case kindLabel = "kind_label"
            case family
            case name
            case scope
            case platform
            case clientVersion = "client_version"
            case createdAt = "created_at"
            case lastSeenAt = "last_seen_at"
            case lastSeenIp = "last_seen_ip"
            case expiresAt = "expires_at"
            case current
            case connected
            case renamable
            case ownerId = "owner_id"
            case ownerUsername = "owner_username"
            case ownerNickname = "owner_nickname"
            case push
        }
    }

    /// MKV 精简索引（docs/design/playback-qoe.md §9.12）：只含视频轨索引点的 Cues 元素。
    /// App 的播放引擎在解复用器读 SeekHead 登记的 Cues 位置时直接给这份，不必再下载原索引
    /// （字幕轨多的片子原索引有几百 KB 到几 MB，外网慢时要单独下好几秒）。
    /// 索引点的数值与原文件逐位一致。
    struct MatroskaCuesView: Codable, Hashable, Sendable {
        var offset: Int
        var data: String
        var originalBytes: Int

        enum CodingKeys: String, CodingKey {
            case offset
            case data
            case originalBytes = "original_bytes"
        }
    }

    /// 播放会话 / 文件下载指向的媒体条目摘要。
    struct MediaActivityTarget: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var libraryId: Int?
        var browsable: Bool
        var kind: API.MediaKind
        var title: String
        var year: Int?
        var posterUrl: String?
        var seasonNumber: Int
        var episodeNumber: Int
        var episodeTitle: String?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case libraryId = "library_id"
            case browsable
            case kind
            case title
            case year
            case posterUrl = "poster_url"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case episodeTitle = "episode_title"
        }
    }

    /// 活动页「观看」视角的实时快照：正在播放与正在下载。
    /// 历史（每场一行的播放记录）走 ``PlaybackHistoryView``，本载荷只装页面 8 秒
    /// 轮询真正要刷新的实时部分。
    struct MediaActivityView: Codable, Hashable, Sendable {
        var sessions: [API.ActivePlaybackSessionView]
        var downloads: [API.ActiveFileDownloadView]
        /// 不在你可见范围内的正在播放数
        var hiddenSessionCount: Int
        /// 不在你可见范围内的正在下载数
        var hiddenDownloadCount: Int

        enum CodingKeys: String, CodingKey {
            case sessions
            case downloads
            case hiddenSessionCount = "hidden_session_count"
            case hiddenDownloadCount = "hidden_download_count"
        }
    }

    /// 演职员表的一位人物：姓名 + 可选角色 + 头像。
    /// 发现页详情要按「演职员横滚条」呈现（与媒体库条目详情同一套版式），
    /// 导演与演员都需要结构化头像和人物 ID；演员额外携带角色名。头像在数据源
    /// 里常常缺失（小众条目、配音演员），前端按占位渲染，
    /// 不必为此过滤掉这个人——名字与角色本身就是有效信息。
    struct MediaCastMember: Codable, Hashable, Sendable {
        /// 人物姓名
        var name: String
        /// 饰演角色；数据源未提供为空
        var role: String?
        /// 头像地址；数据源未提供为空
        var avatarUrl: String?
        /// TMDB 影人 ID；有值时前端把这一格链到人物页。豆瓣来源没有此 id
        var tmdbPersonId: Int?

        enum CodingKeys: String, CodingKey {
            case name
            case role
            case avatarUrl = "avatar_url"
            case tmdbPersonId = "tmdb_person_id"
        }
    }

    /// 一张剧照/海报：横滚条用预览图，灯箱看原图。
    struct MediaImage: Codable, Hashable, Sendable {
        /// 缩略预览（剧照 w780 / 海报 w342）
        var previewUrl: String
        /// 原图（original，灯箱全屏用）
        var fullUrl: String
        var width: Int
        var height: Int

        enum CodingKeys: String, CodingKey {
            case previewUrl = "preview_url"
            case fullUrl = "full_url"
            case width
            case height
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
    // 取值：'movie', 'tv', 'video', 'photo'

    /// 发现详情跳转到一个本地媒体库条目所需的最小身份信息。
    struct MediaLibraryLink: Codable, Hashable, Sendable {
        /// 媒体库 id
        var libraryId: Int
        /// 媒体库展示名称
        var libraryName: String
        /// 本地媒体条目 id
        var mediaItemId: Int

        enum CodingKeys: String, CodingKey {
            case libraryId = "library_id"
            case libraryName = "library_name"
            case mediaItemId = "media_item_id"
        }
    }

    /// 发现卡片对应的轻量库存摘要。
    /// 这是发现页与本地库存之间唯一共享的列表级契约：只表达是否存在在位
    /// 文件及其聚合数量，不携带文件路径、介质规格或探测 JSON，避免海报墙
    /// 查询扩大为逐条目明细读取。
    struct MediaLibraryStatus: Codable, Hashable, Sendable {
        /// 本地媒体条目 id，用于详情深链
        var mediaItemId: Int
        /// 包含在位文件的媒体库数量
        var libraryCount: Int
        /// 在位文件数量
        var fileCount: Int

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case libraryCount = "library_count"
            case fileCount = "file_count"
        }
    }

    /// 媒体数据来源；ID 只在同一来源内部唯一。
    typealias MediaSource = String
    // 取值：'tmdb', 'douban'

    /// 详情页的一段预告片/花絮。
    /// TMDB 只给出 YouTube 的视频 key，**不提供可直接播放的视频流**，因此播放这一步
    /// 依赖浏览器自身能连上 YouTube——服务端配的代理帮不上忙。封面图则不同：它是
    /// 普通图片，前端统一走 /images/proxy 由服务端回源缓存，所以只要服务端能出网，
    /// 即使浏览器连不上 YouTube，预告片卡片也照样完整展示并给出外链入口。
    struct MediaVideo: Codable, Hashable, Sendable {
        /// YouTube 视频 ID（前端当作不透明键使用）
        var key: String
        /// 视频标题，TMDB 原样给出（多为英文）
        var name: String
        /// 中文类型标签：预告片 / 先导预告 / 片段 / 花絮 / 幕后
        var kind: String
        /// YouTube 封面图；4:3 带上下黑边，前端按 cover 裁切即得 16:9 画面
        var thumbnailUrl: String
        /// 内嵌播放地址（youtube-nocookie，不落跟踪 cookie）
        var embedUrl: String
        /// YouTube 站内地址，供无法内嵌时外链打开
        var watchUrl: String

        enum CodingKeys: String, CodingKey {
            case key
            case name
            case kind
            case thumbnailUrl = "thumbnail_url"
            case embedUrl = "embed_url"
            case watchUrl = "watch_url"
        }
    }

    /// 成员详情（管理页列表与详情共用）。
    struct MemberView: Codable, Hashable, Sendable {
        var id: Int
        var username: String
        var nickname: String
        var avatarUrl: String?
        var status: String
        /// 最近登录时间；None=从未登录
        var lastLoginAt: String?
        var allowVideoDownload: Bool?
        var allLibraries: Bool
        var libraryIds: [Int]
        var allSites: Bool
        var siteIds: [String]
        /// 内容年龄上限（岁）；null=不限
        var contentAgeLimit: Int?
        /// 设了上限时未分级的作品是否可见
        var allowUnrated: Bool
        var createdAt: String
        /// 登录着这个账号的设备数（网页、App、命令行、播放器）
        var deviceCount: Int

        enum CodingKeys: String, CodingKey {
            case id
            case username
            case nickname
            case avatarUrl = "avatar_url"
            case status
            case lastLoginAt = "last_login_at"
            case allowVideoDownload = "allow_video_download"
            case allLibraries = "all_libraries"
            case libraryIds = "library_ids"
            case allSites = "all_sites"
            case siteIds = "site_ids"
            case contentAgeLimit = "content_age_limit"
            case allowUnrated = "allow_unrated"
            case createdAt = "created_at"
            case deviceCount = "device_count"
        }
    }

    /// 整库刷新的实时状态——全量重刷很慢，用户要看到"到哪部了、在做什么"。
    /// 随库列表一并返回（见 LibraryView.metadata_refresh），媒体库首页的库卡片
    /// 因此不必额外请求就能显示刷新进度；单库页另有专用端点做 2 秒级的阶段
    /// 刷新（首页 10 秒一轮的节奏跟不上阶段变化）。
    struct MetadataRefreshView: Codable, Hashable, Sendable {
        var refreshing: Bool
        /// 已完成条目数（含失败）
        var processed: Int
        var total: Int
        /// 刮削失败的条目数（多为 TMDB 不可达）
        var failed: Int
        /// 已请求停止，正在收尾
        var stopping: Bool
        /// 正在处理的条目及其阶段
        var active: [API.RefreshActiveView]

        enum CodingKeys: String, CodingKey {
            case refreshing
            case processed
            case total
            case failed
            case stopping
            case active
        }
    }

    /// 刮削管线的用户偏好。所有字段的默认值即当前写死的行为。
    struct MetadataScrapeSetting: Codable, Hashable, Sendable {
        /// 元数据语言优先级（1~3 项）；首位为主语言（请求语言），空 = 跟随环境变量 TMDB_LANGUAGE + en-US 兜底
        var languagePriority: [String]
        /// 内容分级的地区优先级：按顺序取第一个有分级数据的地区
        var certCountryPriority: [String]
        /// 海报选择：default=TMDB 默认（与发现页一致）；language=按语言优先级挑选
        var posterMode: String
        /// 海报语言优先级（poster_mode=language 时生效）
        var posterLanguagePriority: [String]
        /// 背景图语言优先级；「无文字」排首位即无文字优先（现状）
        var backdropLanguagePriority: [String]
        /// 海报最低宽度门槛；0 = 不限制
        var posterMinWidth: Int
        /// 背景图最低宽度门槛；0 = 不限制
        var backdropMinWidth: Int
        /// 海报档位；空 = 跟随环境变量
        var posterSize: String
        /// 背景档位；空 = 跟随环境变量
        var backdropSize: String
        /// 分集剧照档位；空 = 跟随环境变量
        var stillSize: String
        /// 演职员头像档位；空 = 跟随环境变量
        var profileSize: String
        /// 本地图片画质：original=原图 / standard=标准 / compact=节省空间 / custom=自定义（逐项看四个档位）；空 = 没选过，逐项跟随档位与环境变量
        var imageQuality: String
        /// 片名 Logo 语言优先级：逐档找第一张有图的语言，全部落空则不显示 Logo
        var logoLanguagePriority: [String]?
        /// 自动选图是否使用 Fanart.tv（需先配置 Fanart API Key）
        var fanartEnabled: Bool?
        /// 海报的来源顺序
        var posterSourceOrder: [String]?
        /// 背景图的来源顺序（TMDB 背景常有 4K，Fanart 固定 1920 宽）
        var backdropSourceOrder: [String]?
        /// 片名 Logo 的来源顺序（Fanart 的中文 Logo 更多）
        var logoSourceOrder: [String]?
        /// 季海报的来源顺序（只对剧集生效；语言跟随海报语言优先级）
        var seasonPosterSourceOrder: [String]?
        /// 条目目录模板；空 = 默认 {title} ({year})
        var namingEntryDir: String
        /// 电影文件名模板；空 = 默认 {title} ({year})
        var namingMovieFile: String
        /// 季目录模板；空 = 默认 Season {season:02d}
        var namingSeasonDir: String
        /// 剧集文件名模板；空 = 默认 {title} ({year}) - S{season:02d}E{episode:02d}
        var namingEpisodeFile: String
        /// 镜像条目图片到媒体目录（poster/fanart/clearlogo/季海报）
        var mirrorImages: Bool
        /// 镜像 NFO 元数据到媒体目录
        var mirrorNfo: Bool
        /// 镜像分集剧照（长剧集写入量最大，可单独关）
        var mirrorEpisodeThumbs: Bool

        enum CodingKeys: String, CodingKey {
            case languagePriority = "language_priority"
            case certCountryPriority = "cert_country_priority"
            case posterMode = "poster_mode"
            case posterLanguagePriority = "poster_language_priority"
            case backdropLanguagePriority = "backdrop_language_priority"
            case posterMinWidth = "poster_min_width"
            case backdropMinWidth = "backdrop_min_width"
            case posterSize = "poster_size"
            case backdropSize = "backdrop_size"
            case stillSize = "still_size"
            case profileSize = "profile_size"
            case imageQuality = "image_quality"
            case logoLanguagePriority = "logo_language_priority"
            case fanartEnabled = "fanart_enabled"
            case posterSourceOrder = "poster_source_order"
            case backdropSourceOrder = "backdrop_source_order"
            case logoSourceOrder = "logo_source_order"
            case seasonPosterSourceOrder = "season_poster_source_order"
            case namingEntryDir = "naming_entry_dir"
            case namingMovieFile = "naming_movie_file"
            case namingSeasonDir = "naming_season_dir"
            case namingEpisodeFile = "naming_episode_file"
            case mirrorImages = "mirror_images"
            case mirrorNfo = "mirror_nfo"
            case mirrorEpisodeThumbs = "mirror_episode_thumbs"
        }
    }

    /// 清理缺失记录（只删台账行，绝不动磁盘）。media_item_id 缺省 = 清整库。
    struct MissingClearPayload: Codable, Hashable, Sendable {
        /// 所属媒体库 id
        var libraryId: Int
        /// 只清理该条目的缺失记录；不传=清理整库
        var mediaItemId: Int?

        enum CodingKeys: String, CodingKey {
            case libraryId = "library_id"
            case mediaItemId = "media_item_id"
        }
    }

    /// 缺失清单里的一个文件。
    struct MissingFileView: Codable, Hashable, Sendable {
        var id: Int
        var filePath: String
        var seasonNumber: Int
        var episodeNumber: Int
        var sizeBytes: Int

        enum CodingKeys: String, CodingKey {
            case id
            case filePath = "file_path"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case sizeBytes = "size_bytes"
        }
    }

    /// 缺失清单的一行：按媒体条目聚合（一个条目可能缺多个文件）。
    struct MissingItemView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var kind: API.MediaKind
        /// TMDB 条目 ID；本地来源条目为 null
        var tmdbId: Int?
        var title: String
        var year: Int?
        var posterUrl: String?
        var files: [API.MissingFileView]

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case kind
            case tmdbId = "tmdb_id"
            case title
            case year
            case posterUrl = "poster_url"
            case files
        }
    }

    /// 单价（每百万 token）。0 与 None 都表示未知；价格与币种取自同一来源层。
    struct ModelCost: Codable, Hashable, Sendable {
        var input: Double?
        var output: Double?
        var cacheRead: Double?
        var cacheWrite: Double?
        var currency: String

        enum CodingKeys: String, CodingKey {
            case input
            case output
            case cacheRead = "cache_read"
            case cacheWrite = "cache_write"
            case currency
        }
    }

    struct MyPushView: Codable, Hashable, Sendable {
        /// 服务器有没有任何可用通道
        var instanceReady: Bool
        var isAdmin: Bool
        var events: [API.PushEventView]
        /// 我能收到通知的设备数
        var readyDevices: Int
        /// 我能看到的媒体库（「媒体库有新片」的选项）
        var libraries: [API.PushLibraryView]
        /// 「媒体库有新片」关心的库；null = 能看到的全部（含以后新建的）
        var libraryIds: [Int]?
        /// 我收不到通知的设备；空 = 没问题
        var attention: [API.PushAttentionView]
        /// 静音了的片（长按通知「这部剧不再提醒」），最近静音的在前
        var mutedItems: [API.PushMutedItemView]?
        /// 我在运行的 IM 账号数（IM 也按这里的开关推送）
        var imAccounts: Int?

        enum CodingKeys: String, CodingKey {
            case instanceReady = "instance_ready"
            case isAdmin = "is_admin"
            case events
            case readyDevices = "ready_devices"
            case libraries
            case libraryIds = "library_ids"
            case attention
            case mutedItems = "muted_items"
            case imAccounts = "im_accounts"
        }
    }

    /// 侧边栏主导航的个人排序。
    /// 只存**顺序**（导航项 id 的列表），不存导航项本身——导航有哪些项、叫什么、
    /// 什么权限可见，全部由前端与权限决定，这里存下来的仅仅是"这个人希望它们按
    /// 什么次序排"。
    /// 因此本字段是提示而非契约，前端按"排过的按此顺序在前，没排过的按内置默认
    /// 顺序追加在后"合并（见 apps/web/lib/sidebar-nav.ts）：
    /// - 版本升级新增的导航入口，在存过排序的老用户那里也一定会出现（追加在后），
    /// 不会因为不在这个列表里而永远消失——这是这类"存死一份顺序"功能最常见的事故；
    /// - 已经不存在的 id（导航项被删）读取时直接忽略，无需迁移。
    /// 上限 64 只是防脏数据无限增长的安全阀，不是产品限制（内置项个位数，另加插件网页的项）。
    struct NavUiPrefs: Codable, Hashable, Sendable {
        /// 侧栏主导航的展示顺序（导航项 id）；空列表 = 用内置默认顺序
        var order: [String]
        /// 从侧栏移出的导航项 id（只有插件网页的项能移出，docs/design/plugin-web-pages.md §4.2）；空 = 都显示
        var hidden: [String]?

        enum CodingKeys: String, CodingKey {
            case order
            case hidden
        }
    }

    /// 侧边栏主导航的个人排序。
    /// 只存**顺序**（导航项 id 的列表），不存导航项本身——导航有哪些项、叫什么、
    /// 什么权限可见，全部由前端与权限决定，这里存下来的仅仅是"这个人希望它们按
    /// 什么次序排"。
    /// 因此本字段是提示而非契约，前端按"排过的按此顺序在前，没排过的按内置默认
    /// 顺序追加在后"合并（见 apps/web/lib/sidebar-nav.ts）：
    /// - 版本升级新增的导航入口，在存过排序的老用户那里也一定会出现（追加在后），
    /// 不会因为不在这个列表里而永远消失——这是这类"存死一份顺序"功能最常见的事故；
    /// - 已经不存在的 id（导航项被删）读取时直接忽略，无需迁移。
    /// 上限 64 只是防脏数据无限增长的安全阀，不是产品限制（内置项个位数，另加插件网页的项）。
    struct NavUiPrefsInput: Codable, Hashable, Sendable {
        /// 侧栏主导航的展示顺序（导航项 id）；空列表 = 用内置默认顺序
        var order: [String]?
        /// 从侧栏移出的导航项 id（只有插件网页的项能移出，docs/design/plugin-web-pages.md §4.2）；空 = 都显示
        var hidden: [String]?

        enum CodingKeys: String, CodingKey {
            case order
            case hidden
        }
    }

    struct OfflineExportRequest: Codable, Hashable, Sendable {
        var fileId: Int
        var profile: String
        /// 转码档只带这一条音轨；空=默认轨
        var audioTrack: String?

        enum CodingKeys: String, CodingKey {
            case fileId = "file_id"
            case profile
            case audioTrack = "audio_track"
        }
    }

    struct OfflineExportView: Codable, Hashable, Sendable {
        var exportId: String
        /// queued / running / done / failed
        var status: String
        var etag: String
        var expectedBytes: Int
        var finalBytes: Int?
        var error: String?
        /// 排队中的位置（0=下一个）
        var queuePosition: Int?
        /// 下载地址（Bearer 设备令牌鉴权）
        var contentUrl: String

        enum CodingKeys: String, CodingKey {
            case exportId = "export_id"
            case status
            case etag
            case expectedBytes = "expected_bytes"
            case finalBytes = "final_bytes"
            case error
            case queuePosition = "queue_position"
            case contentUrl = "content_url"
        }
    }

    /// 一个文件的可选档位与预计大小：不带展示数据与播放数据，完整清单等真正开始下载时再取。
    struct OfflineFileProfilesView: Codable, Hashable, Sendable {
        var fileId: Int
        var mediaItemId: Int
        var seasonNumber: Int
        var episodeNumber: Int
        /// 原文件容器（原画档存盘扩展名）
        var container: String?
        var profiles: [API.OfflineProfileView]?
        /// 整个文件下不了的原因（原盘等）
        var unavailableReason: String?
        /// 内封字幕是空的、也没有外挂字幕；只作提醒，不影响下载
        var subtitlesEmpty: Bool?

        enum CodingKeys: String, CodingKey {
            case fileId = "file_id"
            case mediaItemId = "media_item_id"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case container
            case profiles
            case unavailableReason = "unavailable_reason"
            case subtitlesEmpty = "subtitles_empty"
        }
    }

    /// 一个播放单元打包所需的一切：展示数据、播放数据、要下载的文件与可选档位。
    struct OfflineManifestView: Codable, Hashable, Sendable {
        var fileId: Int
        var mediaItemId: Int
        var libraryId: Int
        var seasonNumber: Int
        var episodeNumber: Int
        /// 原文件容器（原画档存盘扩展名）
        var container: String?
        var sizeBytes: Int
        var durationMs: Int?
        var item: API.LibraryItemDetailView
        var library: API.LibraryView
        /// 剧集：这一集所在季的分集清单
        var season: API.SeasonEpisodesView?
        var chapters: [API.PlaybackChapterMarkView]
        var segments: [API.PlaybackSegmentView]
        var audioTracks: [API.AudioTrackView]
        /// 按偏好与轨道记忆选中的音轨
        var defaultAudio: String?
        /// 默认字幕轨；None=不开字幕
        var defaultSubtitle: String?
        var subtitles: [API.OfflineSubtitleView]
        /// ASS 字幕要的内嵌字体清单地址（带签名）；没有 ASS 轨为空
        var fontsUrl: String?
        /// 这个文件能选的档位；空 = 不能下载，原因见 unavailable_reason
        var profiles: [API.OfflineProfileView]
        var unavailableReason: String?
        /// 打包时服务器上的续播点
        var resumePositionMs: Int?

        enum CodingKeys: String, CodingKey {
            case fileId = "file_id"
            case mediaItemId = "media_item_id"
            case libraryId = "library_id"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case container
            case sizeBytes = "size_bytes"
            case durationMs = "duration_ms"
            case item
            case library
            case season
            case chapters
            case segments
            case audioTracks = "audio_tracks"
            case defaultAudio = "default_audio"
            case defaultSubtitle = "default_subtitle"
            case subtitles
            case fontsUrl = "fonts_url"
            case profiles
            case unavailableReason = "unavailable_reason"
            case resumePositionMs = "resume_position_ms"
        }
    }

    /// 这个文件可选的一档下载画质。
    struct OfflineProfileView: Codable, Hashable, Sendable {
        /// original / 1080p / 720p / 480p
        var profile: String
        /// 给人看的档名（「原画 · 4K HEVC」「720p」）
        var label: String
        /// 目标高度；原画为源高度
        var height: Int?
        /// 预计大小（原画即原文件大小）
        var expectedBytes: Int

        enum CodingKeys: String, CodingKey {
            case profile
            case label
            case height
            case expectedBytes = "expected_bytes"
        }
    }

    /// 选档表单一次问一批文件的可选档位（docs/design/offline-download.md §5.2）。
    struct OfflineProfilesRequest: Codable, Hashable, Sendable {
        var fileIds: [Int]

        enum CodingKeys: String, CodingKey {
            case fileIds = "file_ids"
        }
    }

    /// 按请求顺序返回；看不到 / 不存在的文件不出现在结果里。
    struct OfflineProfilesView: Codable, Hashable, Sendable {
        var files: [API.OfflineFileProfilesView]?

        enum CodingKeys: String, CodingKey {
            case files
        }
    }

    /// 要随视频一起下载的一条文本字幕（地址带签名，打包时当场取）。
    struct OfflineSubtitleView: Codable, Hashable, Sendable {
        var trackRef: String
        /// 存盘格式：srt / ass / ssa / vtt
        var format: String
        var language: String?
        var title: String?
        var isDefault: Bool
        var isForced: Bool
        var isAi: Bool
        /// 内封轨抽出来的（原画档不用下，引擎直接读文件里的）
        var embedded: Bool
        var url: String

        enum CodingKeys: String, CodingKey {
            case trackRef = "track_ref"
            case format
            case language
            case title
            case isDefault = "is_default"
            case isForced = "is_forced"
            case isAi = "is_ai"
            case embedded
            case url
        }
    }

    /// 整理预览：完整的「将要发生什么」清单，用户确认后才执行。
    struct OrganizePreviewView: Codable, Hashable, Sendable {
        /// 台账在位文件总数（= 改名 + 已规范 + 跳过）
        var total: Int
        /// 已符合规范命名的文件数
        var alreadyOk: Int
        var renames: [API.OrganizeRenameView]
        var skips: [API.OrganizeSkipView]
        /// 条目目录改名时跟着搬的镜像资产（poster.jpg / fanart.jpg / clearlogo.png / seasonNN-poster.jpg / movie.nfo / tvshow.nfo）——不搬走旧目录就清不掉
        var entryAssets: [API.OrganizeSidecarView]

        enum CodingKeys: String, CodingKey {
            case total
            case alreadyOk = "already_ok"
            case renames
            case skips
            case entryAssets = "entry_assets"
        }
    }

    /// 预览里的一条改名计划：旧路径 → 规范路径。
    struct OrganizeRenameView: Codable, Hashable, Sendable {
        var fileId: Int
        /// 所属条目——前端按条目分组展示
        var mediaItemId: Int
        var title: String
        var year: Int?
        var sourcePath: String
        var targetPath: String
        /// 相对所在库根的旧路径（展示用）
        var sourceRel: String
        /// 相对所在库根的规范路径（展示用）
        var targetRel: String
        var sizeBytes: Int
        var sidecars: [API.OrganizeSidecarView]

        enum CodingKeys: String, CodingKey {
            case fileId = "file_id"
            case mediaItemId = "media_item_id"
            case title
            case year
            case sourcePath = "source_path"
            case targetPath = "target_path"
            case sourceRel = "source_rel"
            case targetRel = "target_rel"
            case sizeBytes = "size_bytes"
            case sidecars
        }
    }

    /// 跟随主文件改名的附属文件（字幕等）。
    struct OrganizeSidecarView: Codable, Hashable, Sendable {
        var sourcePath: String
        var targetPath: String

        enum CodingKeys: String, CodingKey {
            case sourcePath = "source_path"
            case targetPath = "target_path"
        }
    }

    /// 预览里的一条跳过说明：哪个文件、为什么不动它。
    struct OrganizeSkipView: Codable, Hashable, Sendable {
        var filePath: String
        var reason: String

        enum CodingKeys: String, CodingKey {
            case filePath = "file_path"
            case reason
        }
    }

    /// 整理启动响应。
    struct OrganizeStartView: Codable, Hashable, Sendable {
        var started: Bool
        var message: String
        /// 持久化后台作业 ID，可在活动页继续观察
        var jobId: String
        /// false 表示复用了仍在进行的同一作业
        var created: Bool

        enum CodingKeys: String, CodingKey {
            case started
            case message
            case jobId = "job_id"
            case created
        }
    }

    /// 人物页作品列表的一格：一部我库里的片 + 这个人在其中的身份。
    struct PersonCreditView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var kind: API.MediaKind
        var tmdbId: Int
        var title: String
        var year: Int?
        /// 海报（优先本地刮削资产，回落 TMDB 图床）；都没有为 NULL
        var posterUrl: String?
        /// 任一拥有该条目文件的库 id，供前端跳条目详情页；文件已全部删除、只剩档案时为 NULL，前端渲染为不可点
        var libraryId: Int?
        /// 身份：cast=演员 / director=导演（剧集为主创）
        var department: String
        /// 饰演角色（仅 cast）
        var character: String?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case kind
            case tmdbId = "tmdb_id"
            case title
            case year
            case posterUrl = "poster_url"
            case libraryId = "library_id"
            case department
            case character
        }
    }

    /// 人物页的完整数据。
    struct PersonView: Codable, Hashable, Sendable {
        var tmdbPersonId: Int
        var name: String
        var originalName: String?
        /// 头像（TMDB 图床，经前端缓存代理）；TMDB 无照片为 NULL
        var avatarUrl: String?
        /// 库内作品，主演在前、同档按剧组主次顺序与年份倒序（见 PersonRepository）
        var credits: [API.PersonCreditView]

        enum CodingKeys: String, CodingKey {
            case tmdbPersonId = "tmdb_person_id"
            case name
            case originalName = "original_name"
            case avatarUrl = "avatar_url"
            case credits
        }
    }

    /// PGS 自动转 SRT 的候选轨道与当前设备能力。
    struct PgsConversionView: Codable, Hashable, Sendable {
        var candidateKey: String
        var language: String?
        var available: Bool
        var engine: String?
        var platform: String
        var architecture: String
        var cached: Bool
        var message: String
        var suggestions: [String]
        var ocrLanguage: String?
        var ocrLanguageLabel: String?
        var languageConfirmationRequired: Bool
        var languageReason: String
        var languageOptions: [API.PgsOcrLanguageOptionView]

        enum CodingKeys: String, CodingKey {
            case candidateKey = "candidate_key"
            case language
            case available
            case engine
            case platform
            case architecture
            case cached
            case message
            case suggestions
            case ocrLanguage = "ocr_language"
            case ocrLanguageLabel = "ocr_language_label"
            case languageConfirmationRequired = "language_confirmation_required"
            case languageReason = "language_reason"
            case languageOptions = "language_options"
        }
    }

    /// 当前设备可用的一种 PGS 图片语言。
    struct PgsOcrLanguageOptionView: Codable, Hashable, Sendable {
        var code: String
        var label: String

        enum CodingKeys: String, CodingKey {
            case code
            case label
        }
    }

    /// 远程 Worker 最近一次产物上传的脱敏记录。
    struct PlaybackArtifactUploadView: Codable, Hashable, Sendable {
        var name: String
        var status: Int
        var receivedBytes: Int
        var contentLength: Int?
        var transferEncoding: String?
        var occurredAtMs: Int

        enum CodingKeys: String, CodingKey {
            case name
            case status
            case receivedBytes = "received_bytes"
            case contentLength = "content_length"
            case transferEncoding = "transfer_encoding"
            case occurredAtMs = "occurred_at_ms"
        }
    }

    /// 改自动跳过：总开关，或某部剧的片头。
    struct PlaybackAutoSkipRequest: Codable, Hashable, Sendable {
        var enabled: Bool

        enum CodingKeys: String, CodingKey {
            case enabled
        }
    }

    /// 这个人的自动跳过设定（docs/design/skip-intro.md §5），跟账号走。
    /// 客户端按它决定进了区间是直接跳还是只给按钮：广告、预告在 ``enabled`` 时直接跳；
    /// 片头还要 ``intro``（用户在这部剧里手动跳过过一次片头）；其他类型永远只给按钮。
    struct PlaybackAutoSkipView: Codable, Hashable, Sendable {
        var enabled: Bool
        var intro: Bool

        enum CodingKeys: String, CodingKey {
            case enabled
            case intro
        }
    }

    /// 进度条上的章节刻度（docs/design/player-feel.md §2.C1）。
    /// 只有起点与标题：预览图由 trickplay 雪碧图负责，章节图片再塞一份会把
    /// 起播响应撑大好几倍，而进度条上根本画不下。
    struct PlaybackChapterMarkView: Codable, Hashable, Sendable {
        var startMs: Int
        var title: String?

        enum CodingKeys: String, CodingKey {
            case startMs = "start_ms"
            case title
        }
    }

    /// 播放器客户端事件上报：把浏览器侧的现场（MediaError 详情、播放器状态）
    /// 落进服务端日志。iPhone 上的播放故障没有任何本地可看的控制台，服务端
    /// 日志是唯一能拿到客户端真相的地方。
    struct PlaybackClientLogPayload: Codable, Hashable, Sendable {
        var event: String
        var detail: [String: API.JSONValue]?

        enum CodingKeys: String, CodingKey {
            case event
            case detail
        }
    }

    /// 决策结果的三态并集。``outcome`` 决定其余字段哪些有值。
    /// - ``plan``    —— 可以播，按 ``tier`` 走；
    /// - ``consent`` —— 需要用户同意开启软件转码（§3.6）；
    /// - ``rejected``—— 放不了，``reason`` / ``suggestion`` 面向用户。
    struct PlaybackDecisionView: Codable, Hashable, Sendable {
        var outcome: String
        var tier: Int?
        var fileId: Int?
        var container: String?
        var video: API.VideoPlanView?
        var audio: API.AudioPlanView?
        var audioTracks: [API.AudioTrackView]
        var subtitles: [API.SubtitlePlanView]
        var degradedFrom: Int?
        var disc: String?
        var discPlaylist: String?
        var costHint: String?
        var canSelfEnable: Bool?
        var settingNamespace: String?
        var settingKey: String?
        var reason: String
        var suggestion: String?

        enum CodingKeys: String, CodingKey {
            case outcome
            case tier
            case fileId = "file_id"
            case container
            case video
            case audio
            case audioTracks = "audio_tracks"
            case subtitles
            case degradedFrom = "degraded_from"
            case disc
            case discPlaylist = "disc_playlist"
            case costHint = "cost_hint"
            case canSelfEnable = "can_self_enable"
            case settingNamespace = "setting_namespace"
            case settingKey = "setting_key"
            case reason
            case suggestion
        }
    }

    /// 这台设备此刻是怎么在播的：直连原文件，还是经服务器重封装 / 转码（活动页的播放方式标识）。
    struct PlaybackDeliveryView: Codable, Hashable, Sendable {
        /// direct=直连原文件；remux=重封装（音视频都不重编码）；audio=只转音频（视频直通）；transcode=视频转码
        var mode: String
        /// Video transcode executor: hardware, software or remote; null otherwise
        var executionKind: String?
        /// 简短中文标识：直连 / 重封装 / 音频转码 / 硬件转码 / 软件转码 / 远程转码
        var label: String
        /// 转码输出规格，如「1080p · H.264 · 8 Mbps」；直连 / 重封装为 null
        var target: String?
        /// 在哪转、用什么转，如「NAS · Intel 核显（QSV）」「远程 Worker「studio」· Apple 芯片（VideoToolbox）」
        var executor: String?
        /// 服务端为什么选这个播放方式（中文）
        var reason: String?

        enum CodingKeys: String, CodingKey {
            case mode
            case executionKind = "execution_kind"
            case label
            case target
            case executor
            case reason
        }
    }

    /// 播放器诊断面板使用的会话快照，不包含任何签名 URL 或令牌。
    struct PlaybackDiagnosticsView: Codable, Hashable, Sendable {
        var sessionState: String
        var sessionError: String?
        var processingMode: String
        var executionLocation: String
        var backend: String?
        var encoder: String?
        var workerId: String?
        var workerVersion: String?
        var workerPlatform: String?
        var workerArch: String?
        var ffmpegVersion: String?
        var workerOnline: Bool?
        var workerLastSeenSeconds: Double?
        var jobId: String?
        var attemptId: String?
        var jobState: String?
        var jobOutTimeMs: Int?
        var jobSpeed: String?
        var jobPhase: String?
        var jobExitCode: Int?
        var jobError: String?
        var jobStderrTail: String?
        var headSegment: Int?
        var highestProducedSegment: Int?
        var requestedSegment: Int?
        var servedSegment: Int?
        var segmentWaitMs: Int?
        var segmentStatus: Int?
        var pendingSegments: [Int]
        var failedSegments: [Int]
        var historicalFailedSegments: [Int]
        var recentUploads: [API.PlaybackArtifactUploadView]
        var cacheBytes: Int
        var totalSegments: Int?
        var leadSeconds: Double?
        var pauseReasons: [String]
        var cacheHit: Bool
        var cachedSegments: Int
        var timeline: [[String: API.JSONValue]]

        enum CodingKeys: String, CodingKey {
            case sessionState = "session_state"
            case sessionError = "session_error"
            case processingMode = "processing_mode"
            case executionLocation = "execution_location"
            case backend
            case encoder
            case workerId = "worker_id"
            case workerVersion = "worker_version"
            case workerPlatform = "worker_platform"
            case workerArch = "worker_arch"
            case ffmpegVersion = "ffmpeg_version"
            case workerOnline = "worker_online"
            case workerLastSeenSeconds = "worker_last_seen_seconds"
            case jobId = "job_id"
            case attemptId = "attempt_id"
            case jobState = "job_state"
            case jobOutTimeMs = "job_out_time_ms"
            case jobSpeed = "job_speed"
            case jobPhase = "job_phase"
            case jobExitCode = "job_exit_code"
            case jobError = "job_error"
            case jobStderrTail = "job_stderr_tail"
            case headSegment = "head_segment"
            case highestProducedSegment = "highest_produced_segment"
            case requestedSegment = "requested_segment"
            case servedSegment = "served_segment"
            case segmentWaitMs = "segment_wait_ms"
            case segmentStatus = "segment_status"
            case pendingSegments = "pending_segments"
            case failedSegments = "failed_segments"
            case historicalFailedSegments = "historical_failed_segments"
            case recentUploads = "recent_uploads"
            case cacheBytes = "cache_bytes"
            case totalSegments = "total_segments"
            case leadSeconds = "lead_seconds"
            case pauseReasons = "pause_reasons"
            case cacheHit = "cache_hit"
            case cachedSegments = "cached_segments"
            case timeline
        }
    }

    /// 原盘目录里可直推的一个文件（disc-direct-play.md §2.3）。
    struct PlaybackDiscFileView: Codable, Hashable, Sendable {
        var path: String
        var size: Int
        var url: String

        enum CodingKeys: String, CodingKey {
            case path
            case size
            case url
        }
    }

    /// 原盘目录清单：自研引擎据此在本机解析播放列表、拼接剪辑，服务端只按文件供字节。
    struct PlaybackDiscListingView: Codable, Hashable, Sendable {
        var files: [API.PlaybackDiscFileView]
        var playlist: String?

        enum CodingKeys: String, CodingKey {
            case files
            case playlist
        }
    }

    /// 正在播放文件的技术规格（来自 library_file 台账）。
    struct PlaybackFileSpec: Codable, Hashable, Sendable {
        var resolution: String?
        var videoCodec: String?
        var hdr: String?
        var container: String?
        var bitRate: Int?
        var sizeBytes: Int?

        enum CodingKeys: String, CodingKey {
            case resolution
            case videoCodec = "video_codec"
            case hdr
            case container
            case bitRate = "bit_rate"
            case sizeBytes = "size_bytes"
        }
    }

    /// ASS 字幕依赖的内嵌字体地址（已带签名 token）。
    struct PlaybackFontsView: Codable, Hashable, Sendable {
        var fonts: [String]

        enum CodingKeys: String, CodingKey {
            case fonts
        }
    }

    /// 清除观看记录的结果：删掉了多少条状态与多少条播放质量指标。
    struct PlaybackHistoryClearView: Codable, Hashable, Sendable {
        /// 删除的观看状态行数（续播点/已看/播放次数）
        var deletedStates: Int
        /// 删除的播放质量指标行数
        var deletedMetrics: Int

        enum CodingKeys: String, CodingKey {
            case deletedStates = "deleted_states"
            case deletedMetrics = "deleted_metrics"
        }
    }

    struct PlaybackHistoryView: Codable, Hashable, Sendable {
        var entries: [API.PlaybackLogEntryView]
        /// 不在你可见范围内的记录数
        var hiddenCount: Int
        var hasMore: Bool
        var nextCursor: Int?

        enum CodingKeys: String, CodingKey {
            case entries
            case hiddenCount = "hidden_count"
            case hasMore = "has_more"
            case nextCursor = "next_cursor"
        }
    }

    /// 播放页要的条目信息，只有播放器用得上的那几样。
    /// 播放路由只带 ``media_item_id``——它以 ``(kind, tmdb_id)`` 为锚、幂等复用，
    /// 比库自增 id 稳定得多，分享出去的地址不会因删库重建而失效（§6.10）。库归
    /// 属由服务端按成员可见性解析，前端只在「退出播放跳回条目页」时用到它。
    struct PlaybackItemView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var libraryId: Int
        var kind: String
        var title: String
        var year: Int?
        var posterUrl: String?
        var seasons: [Int]?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case libraryId = "library_id"
            case kind
            case title
            case year
            case posterUrl = "poster_url"
            case seasons
        }
    }

    /// 一场播放（playback_log 的一行）。
    struct PlaybackLogEntryView: Codable, Hashable, Sendable {
        var id: Int
        var memberName: String
        var media: API.MediaActivityTarget
        var client: String
        var deviceName: String
        var startedAt: String
        var endedAt: String?
        /// 实际观看时长（毫秒）
        var watchedMs: Int
        var startPositionMs: Int
        var endPositionMs: Int
        var durationMs: Int?
        var progressPercent: Int?
        /// 本场是否看完
        var completed: Bool

        enum CodingKeys: String, CodingKey {
            case id
            case memberName = "member_name"
            case media
            case client
            case deviceName = "device_name"
            case startedAt = "started_at"
            case endedAt = "ended_at"
            case watchedMs = "watched_ms"
            case startPositionMs = "start_position_ms"
            case endPositionMs = "end_position_ms"
            case durationMs = "duration_ms"
            case progressPercent = "progress_percent"
            case completed
        }
    }

    /// 一次标记：目标 + 要改成什么。
    /// 目标的表达与 Jellyfin 的 Series / Season / Episode 三级一一对应：不带季集
    /// = 整个条目（电影，或整剧级联到全部集）；只带季 = 整季；季集都带 = 单集。
    /// 电影也可以像播放接口那样带哨兵 ``(0, 0)``，落到同一个单元。
    /// ``played`` 与 ``favorite`` 至少给一个，没给的那个保持原值。
    struct PlaybackMarksRequest: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var seasonNumber: Int?
        var episodeNumber: Int?
        var played: Bool?
        var favorite: Bool?
        var deviceId: String?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case played
            case favorite
            case deviceId = "device_id"
        }
    }

    /// 目标在当前成员名下的已看 / 收藏状态。读接口与写接口同一形状，
    /// 写完直接拿它刷新按钮，不必再查一次。
    struct PlaybackMarksView: Codable, Hashable, Sendable {
        var played: Bool
        var isFavorite: Bool
        var unplayedCount: Int?

        enum CodingKeys: String, CodingKey {
            case played
            case isFavorite = "is_favorite"
            case unplayedCount = "unplayed_count"
        }
    }

    /// 一次播放结束时上报的记录。指标口径按 CTA-2066，不自创。
    /// 带 ``attempt_id`` 的是 docs/design/playback-qoe.md 口径的收尾上报：按编号合并进服务端在
    /// 会话接口建好的那一行，**所有结局都报**（看完、中途退出、出画前退出、失败、异常退出）。
    /// 不带编号的是网页播放器的旧口径整行快照，原样落库。
    /// 数值超出上下界会被夹住、列表与明细超限会被截断（记一行警告），不拒收。
    struct PlaybackMetricPayload: Codable, Hashable, Sendable {
        var libraryFileId: Int?
        var tier: Int
        var degradedFrom: Int?
        var engine: String?
        var hwBackend: String?
        var ttffMs: Int?
        var rebufferMs: Int?
        var rebufferCount: Int?
        var seekCount: Int?
        var droppedFrames: Int?
        var totalFrames: Int?
        var watchedMs: Int?
        var attemptId: String?
        var outcome: String?
        var mediaItemId: Int?
        var seasonNumber: Int?
        var episodeNumber: Int?
        var origin: String?
        var client: String?
        var labScenario: String?
        var route: String?
        var networkClass: String?
        var interface: String?
        var appVersion: String?
        var firstFrameMs: Int?
        var playingMs: Int?
        var userWaitMs: Int?
        var errorKind: String?
        var errorCategory: String?
        var errorStage: String?
        var detail: [String: API.JSONValue]?
        var logTail: String?

        enum CodingKeys: String, CodingKey {
            case libraryFileId = "library_file_id"
            case tier
            case degradedFrom = "degraded_from"
            case engine
            case hwBackend = "hw_backend"
            case ttffMs = "ttff_ms"
            case rebufferMs = "rebuffer_ms"
            case rebufferCount = "rebuffer_count"
            case seekCount = "seek_count"
            case droppedFrames = "dropped_frames"
            case totalFrames = "total_frames"
            case watchedMs = "watched_ms"
            case attemptId = "attempt_id"
            case outcome
            case mediaItemId = "media_item_id"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case origin
            case client
            case labScenario = "lab_scenario"
            case route
            case networkClass = "network_class"
            case interface
            case appVersion = "app_version"
            case firstFrameMs = "first_frame_ms"
            case playingMs = "playing_ms"
            case userWaitMs = "user_wait_ms"
            case errorKind = "error_kind"
            case errorCategory = "error_category"
            case errorStage = "error_stage"
            case detail
            case logTail = "log_tail"
        }
    }

    /// 策略保存请求。**全字段可选，None = 不动这一项**——同意弹窗只翻
    /// software_transcode_enabled 一个开关。
    struct PlaybackPolicyPayload: Codable, Hashable, Sendable {
        var softwareTranscodeEnabled: Bool?
        var playedThresholdPercent: Double?
        var playedUseOutro: Bool?
        var trickplayEnabled: Bool?
        var transcodeCacheEnabled: Bool?
        var reelClipsEnabled: Bool?
        var cloudStreamMode: String?

        enum CodingKeys: String, CodingKey {
            case softwareTranscodeEnabled = "software_transcode_enabled"
            case playedThresholdPercent = "played_threshold_percent"
            case playedUseOutro = "played_use_outro"
            case trickplayEnabled = "trickplay_enabled"
            case transcodeCacheEnabled = "transcode_cache_enabled"
            case reelClipsEnabled = "reel_clips_enabled"
            case cloudStreamMode = "cloud_stream_mode"
        }
    }

    /// 播放策略的当前取值。字段与 PlaybackPolicySetting 一一对应。
    /// 数字上限（并发、输出高度、缓存配额）不在这里——它们已改为按机器规格
    /// 自动推导（services/playback/limits.py），不再是配置项。
    struct PlaybackPolicyView: Codable, Hashable, Sendable {
        var softwareTranscodeEnabled: Bool
        var playedThresholdPercent: Double?
        var playedUseOutro: Bool?
        var trickplayEnabled: Bool
        var transcodeCacheEnabled: Bool
        var reelClipsEnabled: Bool?
        var reelClipsProgress: API.ReelClipProgressView?
        var cloudStreamMode: String?
        var hardwareAvailable: Bool
        var hwBackends: [String]

        enum CodingKeys: String, CodingKey {
            case softwareTranscodeEnabled = "software_transcode_enabled"
            case playedThresholdPercent = "played_threshold_percent"
            case playedUseOutro = "played_use_outro"
            case trickplayEnabled = "trickplay_enabled"
            case transcodeCacheEnabled = "transcode_cache_enabled"
            case reelClipsEnabled = "reel_clips_enabled"
            case reelClipsProgress = "reel_clips_progress"
            case cloudStreamMode = "cloud_stream_mode"
            case hardwareAvailable = "hardware_available"
            case hwBackends = "hw_backends"
        }
    }

    /// 一次观看状态上报。三种事件同一入口，与 Jellyfin 的 Playing /
    /// Playing/Progress / Playing/Stopped 一一对应。
    struct PlaybackProgressRequest: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var seasonNumber: Int?
        var episodeNumber: Int?
        var event: String?
        var positionMs: Int?
        var audioTrack: String?
        var subtitleTrack: String?
        var fileId: Int?
        var deviceId: String?
        var paused: Bool?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case event
            case positionMs = "position_ms"
            case audioTrack = "audio_track"
            case subtitleTrack = "subtitle_track"
            case fileId = "file_id"
            case deviceId = "device_id"
            case paused
        }
    }

    /// 可跳过的一段（docs/design/skip-intro.md）：服务端整季比对认出来的，客户端只管用。
    /// - ``intro`` 片头：在区间里显示「跳过片头」，点了跳到 ``end_ms``；
    /// - ``outro`` 片尾：到 ``start_ms`` 就提前显示「即将播放下一集」；``to_end`` 为假时
    /// 片尾后面还有内容（下集预告、彩蛋），按钮是「跳过片尾」；
    /// - ``ad`` 已确认的广告、``preview`` 已确认的预告：分别显示「跳过广告」「跳过预告」，
    /// 手动跳到段尾；
    /// - ``other`` 尚未明确分类的重复段：显示「跳过此段」，不猜测为广告或片头。
    struct PlaybackSegmentView: Codable, Hashable, Sendable {
        var type: String
        var startMs: Int
        var endMs: Int
        var toEnd: Bool

        enum CodingKeys: String, CodingKey {
            case type
            case startMs = "start_ms"
            case endMs = "end_ms"
            case toEnd = "to_end"
        }
    }

    /// 开会话请求：在决策请求上多一个起播位置。
    struct PlaybackSessionRequest: Codable, Hashable, Sendable {
        var fileId: Int?
        var mediaItemId: Int?
        var seasonNumber: Int?
        var episodeNumber: Int?
        var capability: API.ClientCapabilityIn
        var failedTiers: [Int]?
        var audioTrack: String?
        var subtitleTrack: String?
        var burnRequested: Bool?
        var maxHeight: Int?
        var deviceId: String?
        var downlinkBps: Int?
        var startMs: Int?
        var attemptId: String?
        var client: String?

        enum CodingKeys: String, CodingKey {
            case fileId = "file_id"
            case mediaItemId = "media_item_id"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case capability
            case failedTiers = "failed_tiers"
            case audioTrack = "audio_track"
            case subtitleTrack = "subtitle_track"
            case burnRequested = "burn_requested"
            case maxHeight = "max_height"
            case deviceId = "device_id"
            case downlinkBps = "downlink_bps"
            case startMs = "start_ms"
            case attemptId = "attempt_id"
            case client
        }
    }

    /// 开会话的结果。
    /// 三态里只有 ``plan`` 才会真的起会话；``consent`` / ``rejected`` 原样把
    /// 决策带回前端，由它渲染弹窗或错误说明。
    struct PlaybackSessionView: Codable, Hashable, Sendable {
        var decision: API.PlaybackDecisionView
        var sessionId: String?
        var streamUrl: String?
        var progressiveSegments: Bool
        var startMs: Int
        var timeline: String
        var subtitleUrls: [String]
        var masterUrl: String?
        var hwBackend: String?
        var watch: API.PlaybackStateView?
        var source: API.PlaybackSourceView?
        var chapters: [API.PlaybackChapterMarkView]
        var segments: [API.PlaybackSegmentView]?
        var autoSkip: API.PlaybackAutoSkipView?
        var matroskaCues: API.MatroskaCuesView?

        enum CodingKeys: String, CodingKey {
            case decision
            case sessionId = "session_id"
            case streamUrl = "stream_url"
            case progressiveSegments = "progressive_segments"
            case startMs = "start_ms"
            case timeline
            case subtitleUrls = "subtitle_urls"
            case masterUrl = "master_url"
            case hwBackend = "hw_backend"
            case watch
            case source
            case chapters
            case segments
            case autoSkip = "auto_skip"
            case matroskaCues = "matroska_cues"
        }
    }

    /// 源文件的客观规格（台账真值），诊断面板「源 → 处理」层次的左半边。
    /// Emby 式面板的关键是把「源是什么」与「我们对它做了什么」摆在一起——
    /// 只报处理结果，用户看不出「1080p H264 明明能直通为什么在转码」这类问题。
    struct PlaybackSourceView: Codable, Hashable, Sendable {
        var container: String?
        var resolution: String?
        var videoCodec: String?
        var hdr: String?
        var bitRate: Int?
        var frameRate: Double?
        var sizeBytes: Int?
        var onDrive: Bool?

        enum CodingKeys: String, CodingKey {
            case container
            case resolution
            case videoCodec = "video_codec"
            case hdr
            case bitRate = "bit_rate"
            case frameRate = "frame_rate"
            case sizeBytes = "size_bytes"
            case onDrive = "on_drive"
        }
    }

    /// 一个播放单元在当前成员名下的观看状态。续播与上报共用同一形状。
    struct PlaybackStateView: Codable, Hashable, Sendable {
        var positionMs: Int
        var played: Bool
        var playCount: Int
        var durationMs: Int?
        var audioTrack: String?
        var subtitleTrack: String?
        var endedByAdmin: Bool

        enum CodingKeys: String, CodingKey {
            case positionMs = "position_ms"
            case played
            case playCount = "play_count"
            case durationMs = "duration_ms"
            case audioTrack = "audio_track"
            case subtitleTrack = "subtitle_track"
            case endedByAdmin = "ended_by_admin"
        }
    }

    struct PlaybackStatsClientRow: Codable, Hashable, Sendable {
        var client: String
        var plays: Int
        var watchedMs: Int

        enum CodingKeys: String, CodingKey {
            case client
            case plays
            case watchedMs = "watched_ms"
        }
    }

    struct PlaybackStatsDayRow: Codable, Hashable, Sendable {
        /// 按浏览器时区的日期 YYYY-MM-DD
        var date: String
        var plays: Int
        var watchedMs: Int
        var completed: Int
        /// 当天有播放的成员数
        var members: Int

        enum CodingKeys: String, CodingKey {
            case date
            case plays
            case watchedMs = "watched_ms"
            case completed
            case members
        }
    }

    struct PlaybackStatsMemberRow: Codable, Hashable, Sendable {
        var memberId: Int
        var memberName: String
        var plays: Int
        var watchedMs: Int
        var completed: Int

        enum CodingKeys: String, CodingKey {
            case memberId = "member_id"
            case memberName = "member_name"
            case plays
            case watchedMs = "watched_ms"
            case completed
        }
    }

    /// 网页播放按档位的分解（直连 / 重封装 / 音频转码 / 硬件转码 / 软件转码）。
    struct PlaybackStatsTierRow: Codable, Hashable, Sendable {
        var tier: Int
        var label: String
        var plays: Int

        enum CodingKeys: String, CodingKey {
            case tier
            case label
            case plays
        }
    }

    struct PlaybackStatsTitleRow: Codable, Hashable, Sendable {
        var media: API.MediaActivityTarget
        var plays: Int
        var watchedMs: Int
        /// 看过这部作品的成员数
        var members: Int

        enum CodingKeys: String, CodingKey {
            case media
            case plays
            case watchedMs = "watched_ms"
            case members
        }
    }

    /// 一个周期的四个汇总数。
    struct PlaybackStatsTotals: Codable, Hashable, Sendable {
        /// 播放场次
        var plays: Int
        /// 观看总时长（毫秒）
        var watchedMs: Int
        /// 看完的场次
        var completed: Int
        /// 有播放的成员数
        var activeMembers: Int

        enum CodingKeys: String, CodingKey {
            case plays
            case watchedMs = "watched_ms"
            case completed
            case activeMembers = "active_members"
        }
    }

    /// 一次本机播放（docs/design/offline-download.md §7），时间都是手机时钟。
    struct PlaybackViewingRecordIn: Codable, Hashable, Sendable {
        /// 客户端生成的 UUID
        var viewingId: String
        var mediaItemId: Int
        var seasonNumber: Int?
        var episodeNumber: Int?
        var fileId: Int?
        var startedAt: String
        var updatedAt: String
        var startPositionMs: Int?
        var positionMs: Int
        /// 实际在播的墙钟时长
        var watchedMs: Int?
        /// 播到了片尾
        var completed: Bool?
        /// 这次播放已结束（之后不会再更新）
        var ended: Bool?
        var durationMs: Int?

        enum CodingKeys: String, CodingKey {
            case viewingId = "viewing_id"
            case mediaItemId = "media_item_id"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case fileId = "file_id"
            case startedAt = "started_at"
            case updatedAt = "updated_at"
            case startPositionMs = "start_position_ms"
            case positionMs = "position_ms"
            case watchedMs = "watched_ms"
            case completed
            case ended
            case durationMs = "duration_ms"
        }
    }

    struct PlaybackViewingResultView: Codable, Hashable, Sendable {
        var viewingId: String
        /// applied=已写入；stale=续播点比服务器旧没改（观看日志照记）；rejected=对不上条目
        var status: String

        enum CodingKeys: String, CodingKey {
            case viewingId = "viewing_id"
            case status
        }
    }

    struct PlaybackViewingsRequest: Codable, Hashable, Sendable {
        /// 发送时的手机时间，服务端据此校正时钟偏差
        var sentAt: String
        var records: [API.PlaybackViewingRecordIn]

        enum CodingKeys: String, CodingKey {
            case sentAt = "sent_at"
            case records
        }
    }

    struct PlaybackViewingsView: Codable, Hashable, Sendable {
        var results: [API.PlaybackViewingResultView]

        enum CodingKeys: String, CodingKey {
            case results
        }
    }

    /// 一段时间内的观看统计（docs/design/activity.md「观看统计」）。
    /// 当前周期与**上一周期**成对返回：没有参照系的数字只是数据，不是洞察。
    /// ``by_day`` 与 ``previous_by_day`` 按天对齐（同为 days+1 行），主图把两条线画在
    /// 同一坐标系里。``by_hour`` 是星期 × 小时的观看时长矩阵（周一为 0 行），按浏览器
    /// 时区分桶，回答「家里什么时候有人在看」。
    struct PlaybackWatchStatsView: Codable, Hashable, Sendable {
        var days: Int
        var current: API.PlaybackStatsTotals
        var previous: API.PlaybackStatsTotals
        /// 上一周期有没有日志（日志刚开始记时没有）
        var previousAvailable: Bool
        var byDay: [API.PlaybackStatsDayRow]
        var previousByDay: [API.PlaybackStatsDayRow]
        /// 7×24 观看时长（毫秒），行=星期（0=周一），列=小时
        var byHour: [[Int]]
        var byMember: [API.PlaybackStatsMemberRow]
        var byClient: [API.PlaybackStatsClientRow]
        /// 网页播放按档位；Jellyfin 客户端恒为直连，不在内
        var byTier: [API.PlaybackStatsTierRow]
        var topTitles: [API.PlaybackStatsTitleRow]
        /// 作品榜里不在你可见范围内的条数
        var hiddenTitleCount: Int
        /// 本期最受欢迎前三：看过的成员最多，并列取时长长的；与作品榜（按时长）口径不同
        var favorites: [API.PlaybackStatsTitleRow]
        /// 上一周期的前三，用来标「蝉联 / 上期第 n / 新上榜」
        var previousFavorites: [API.PlaybackStatsTitleRow]

        enum CodingKeys: String, CodingKey {
            case days
            case current
            case previous
            case previousAvailable = "previous_available"
            case byDay = "by_day"
            case previousByDay = "previous_by_day"
            case byHour = "by_hour"
            case byMember = "by_member"
            case byClient = "by_client"
            case byTier = "by_tier"
            case topTitles = "top_titles"
            case hiddenTitleCount = "hidden_title_count"
            case favorites
            case previousFavorites = "previous_favorites"
        }
    }

    /// 媒体库海报墙的角标（每个成员一份，超管走全局域）。
    /// **默认全关**：上线前库存墙的海报上只有收藏的心（评分刻意不印，理由见前端
    /// poster-wall.tsx 的 InventoryCell），老用户升级后墙面一格不变，想要哪个自己打开。
    /// 数据都随海报墙接口批量返回（LibraryItemView 的 rating / resolutions /
    /// dynamic_range / has_atmos / air_status / has_chinese_subtitle /
    /// progress_percent / unplayed_count），打开开关不会多发请求。
    struct PosterBadgePrefs: Codable, Hashable, Sendable {
        /// 左上角评分
        var rating: Bool
        /// 左上角年份
        var year: Bool
        /// 右上角最高分辨率（4K / 1080P …）
        var resolution: Bool
        /// 右上角 HDR / 杜比视界 / Atmos
        var format: Bool
        /// 剧集「完结」标记（详情页标题旁同时标注播出状态）
        var ended: Bool
        /// 剧集「更新中」标记
        var airing: Bool
        /// 左下角「中」：有中文字幕
        var chineseSubtitle: Bool
        /// 底部观看进度条（看到一半的）
        var progress: Bool
        /// 右下角剧集未看集数
        var unwatched: Bool
        /// 顶部角标只在悬停 / 聚焦时显示；底部标记不受影响
        var hoverOnly: Bool
        /// 评分低于此值不显示评分角标；0 = 都显示
        var minRating: Double

        enum CodingKeys: String, CodingKey {
            case rating
            case year
            case resolution
            case format
            case ended
            case airing
            case chineseSubtitle = "chinese_subtitle"
            case progress
            case unwatched
            case hoverOnly = "hover_only"
            case minRating = "min_rating"
        }
    }

    /// 媒体库海报墙的角标（每个成员一份，超管走全局域）。
    /// **默认全关**：上线前库存墙的海报上只有收藏的心（评分刻意不印，理由见前端
    /// poster-wall.tsx 的 InventoryCell），老用户升级后墙面一格不变，想要哪个自己打开。
    /// 数据都随海报墙接口批量返回（LibraryItemView 的 rating / resolutions /
    /// dynamic_range / has_atmos / air_status / has_chinese_subtitle /
    /// progress_percent / unplayed_count），打开开关不会多发请求。
    struct PosterBadgePrefsInput: Codable, Hashable, Sendable {
        /// 左上角评分
        var rating: Bool?
        /// 左上角年份
        var year: Bool?
        /// 右上角最高分辨率（4K / 1080P …）
        var resolution: Bool?
        /// 右上角 HDR / 杜比视界 / Atmos
        var format: Bool?
        /// 剧集「完结」标记（详情页标题旁同时标注播出状态）
        var ended: Bool?
        /// 剧集「更新中」标记
        var airing: Bool?
        /// 左下角「中」：有中文字幕
        var chineseSubtitle: Bool?
        /// 底部观看进度条（看到一半的）
        var progress: Bool?
        /// 右下角剧集未看集数
        var unwatched: Bool?
        /// 顶部角标只在悬停 / 聚焦时显示；底部标记不受影响
        var hoverOnly: Bool?
        /// 评分低于此值不显示评分角标；0 = 都显示
        var minRating: Double?

        enum CodingKeys: String, CodingKey {
            case rating
            case year
            case resolution
            case format
            case ended
            case airing
            case chineseSubtitle = "chinese_subtitle"
            case progress
            case unwatched
            case hoverOnly = "hover_only"
            case minRating = "min_rating"
        }
    }

    /// 我的一台收不到通知的设备。
    struct PushAttentionView: Codable, Hashable, Sendable {
        var deviceId: String
        var deviceName: String
        /// permission_denied / no_channel / bad_token
        var status: String
        var statusText: String

        enum CodingKeys: String, CodingKey {
            case deviceId = "device_id"
            case deviceName = "device_name"
            case status
            case statusText = "status_text"
        }
    }

    struct PushEventView: Codable, Hashable, Sendable {
        var key: String
        var title: String
        var description: String
        var group: String
        /// Stable source group identifier.
        var groupId: String?
        var enabled: Bool
        var `default`: Bool

        enum CodingKeys: String, CodingKey {
            case key
            case title
            case description
            case group
            case groupId = "group_id"
            case enabled
            case `default`
        }
    }

    /// 「媒体库有新片」可选的库：我能看到的库。
    struct PushLibraryView: Codable, Hashable, Sendable {
        var id: Int
        var name: String
        var kind: String

        enum CodingKeys: String, CodingKey {
            case id
            case name
            case kind
        }
    }

    /// 「这部剧不再提醒」静音了的一部片。
    struct PushMutedItemView: Codable, Hashable, Sendable {
        var id: Int
        var title: String
        var year: Int?
        var kind: String

        enum CodingKeys: String, CodingKey {
            case id
            case title
            case year
            case kind
        }
    }

    struct PushPreferencesRequest: Codable, Hashable, Sendable {
        var events: [String: Bool]?
        /// 「媒体库有新片」关心的库；null = 全部；不传这个字段 = 不改
        var libraryIds: [Int]?

        enum CodingKeys: String, CodingKey {
            case events
            case libraryIds = "library_ids"
        }
    }

    struct PushRegistrationRequest: Codable, Hashable, Sendable {
        var token: String?
        var topic: String?
        var environment: String?
        /// 支持的推送类型；带 library 表示媒体库 App，只收媒体库相关的通知
        var types: [String]?
        var keyId: String?
        var key: String?
        var permission: String
        /// App 当前版本（登录时记下的会过时，借登记刷新）
        var clientVersion: String?
        /// 这个安装包签名里没有推送权限、拿不到 APNs 令牌（侧载包），重装商店版才能收到
        var unsupportedBuild: Bool?
        /// 实时通知（保持连接，仅 Android）：true 开、false 关、不传不改
        var stream: Bool?

        enum CodingKeys: String, CodingKey {
            case token
            case topic
            case environment
            case types
            case keyId = "key_id"
            case key
            case permission
            case clientVersion = "client_version"
            case unsupportedBuild = "unsupported_build"
            case stream
        }
    }

    struct PushRegistrationView: Codable, Hashable, Sendable {
        var registered: Bool
        /// 按媒体库 App 登记上了。旧服务器没有这个字段：它会把订阅、下载的通知也发来，App 收到空值就撤销登记
        var libraryApp: Bool?
        var status: String
        var statusText: String
        var channelName: String?

        enum CodingKeys: String, CodingKey {
            case registered
            case libraryApp = "library_app"
            case status
            case statusText = "status_text"
            case channelName = "channel_name"
        }
    }

    struct PushTestResultView: Codable, Hashable, Sendable {
        var deviceId: String
        var deviceName: String
        var result: String
        var message: String

        enum CodingKeys: String, CodingKey {
            case deviceId = "device_id"
            case deviceName = "device_name"
            case result
            case message
        }
    }

    struct PushTestView: Codable, Hashable, Sendable {
        var sent: Int
        var results: [API.PushTestResultView]

        enum CodingKeys: String, CodingKey {
            case sent
            case results
        }
    }

    struct ReelByteRangeView: Codable, Hashable, Sendable {
        /// 起始字节
        var offset: Int
        /// 长度
        var length: Int
        /// head 文件头 / index 索引 / start 起点后约 4 秒
        var purpose: String

        enum CodingKeys: String, CodingKey {
            case offset
            case length
            case purpose
        }
    }

    /// 片段预切的进度（只在管理员与当前主体两级开关均开启、且 App 会放 clip 时给）。
    struct ReelClipProgressView: Codable, Hashable, Sendable {
        /// 当前筛选下切好了几部（刷片只出这些）
        var ready: Int
        /// 当前筛选下一共几部
        var total: Int
        /// running 还在切 / paused 因播放暂停 / done 能切的都切完了（剩下的切不了）
        var state: String

        enum CodingKeys: String, CodingKey {
            case ready
            case total
            case state
        }
    }

    struct ReelEpisodeView: Codable, Hashable, Sendable {
        /// 季号
        var season: Int
        /// 集号
        var episode: Int
        /// 集名
        var name: String?
        /// 分集简介
        var overview: String?

        enum CodingKeys: String, CodingKey {
            case season
            case episode
            case name
            case overview
        }
    }

    struct ReelEventBatch: Codable, Hashable, Sendable {
        /// 一批事件
        var events: [API.ReelEventIn]

        enum CodingKeys: String, CodingKey {
            case events
        }
    }

    struct ReelEventIn: Codable, Hashable, Sendable {
        /// 片段标识
        var reelId: String
        /// impression 曝光 / first_frame 出画面 / leave 滑走 / complete 看完 / continue 接着看 / open 看正片 / fullscreen 全屏观看 / detail 看详情 / fail 放不出
        var kind: String
        /// 当时的放法
        var mode: String?
        var mediaItemId: Int?
        var fileId: Int?
        /// 原片上的位置
        var positionMs: Int?
        /// 这一条累计看了多久
        var watchedMs: Int?
        /// 滑到这一条到出画面等了多久
        var waitMs: Int?
        /// 补充信息
        var detail: [String: API.JSONValue]?

        enum CodingKeys: String, CodingKey {
            case reelId = "reel_id"
            case kind
            case mode
            case mediaItemId = "media_item_id"
            case fileId = "file_id"
            case positionMs = "position_ms"
            case watchedMs = "watched_ms"
            case waitMs = "wait_ms"
            case detail
        }
    }

    struct ReelEventResult: Codable, Hashable, Sendable {
        /// 落库条数
        var accepted: Int

        enum CodingKeys: String, CodingKey {
            case accepted
        }
    }

    /// 刷片筛选菜单的候选值与计数（与 ``GET /reels`` 同一组筛选参数）。
    /// 维度与取值沿用媒体库筛选（docs/design/library-filtering.md）：类型是 TMDB genre id、
    /// 地区是国家码、年代 / 片长是档名、评分是下限。每一维的计数都排除本维自身的条件
    /// （否则勾了「动画」其他类型全变 0，多选就废了）；为 0 的照常返回，App 置灰不可点。
    struct ReelFacetsView: Codable, Hashable, Sendable {
        /// 当前条件下能刷到几部
        var total: Int
        /// 类型 / 地区 / 年代 / 评分 / 片长这几维筛选是否可用。False = 当前池子是「其他」（选了「其他」，或库里只有其他视频）：它没有 TMDB 档案，只剩观看状态可筛，App 收起那几个菜单
        var filterable: Bool
        /// 电影 / 剧集 / 其他；空 = 没有可切换的类型（只有「其他」库），App 不显示这一行
        var kinds: [API.FacetValueView]
        /// 类型，按数量倒序
        var genres: [API.FacetValueView]
        /// 地区，按数量倒序
        var countries: [API.FacetValueView]
        /// 年代，按时间倒序
        var decades: [API.FacetValueView]
        /// 评分下限，高的在前
        var ratings: [API.FacetValueView]
        /// 片长档，短的在前
        var runtimes: [API.FacetValueView]
        /// 观看状态：只有「没看过」（unwatched）一项
        var watch: [API.FacetValueView]

        enum CodingKeys: String, CodingKey {
            case total
            case filterable
            case kinds
            case genres
            case countries
            case decades
            case ratings
            case runtimes
            case watch
        }
    }

    struct ReelFeedView: Codable, Hashable, Sendable {
        /// 这次刷片的随机种子，翻页时原样带回
        var seed: Int
        /// 下一页的 offset
        var nextOffset: Int
        /// 后面还有没有
        var hasMore: Bool
        var items: [API.ReelItemView]
        /// 片段预切进度；None = 管理员或当前主体未开启预切（或 App 不会放 clip），刷的是原片
        var clips: API.ReelClipProgressView?

        enum CodingKeys: String, CodingKey {
            case seed
            case nextOffset = "next_offset"
            case hasMore = "has_more"
            case items
            case clips
        }
    }

    struct ReelItemView: Codable, Hashable, Sendable {
        /// 片段标识（事件上报用）
        var id: String
        var title: API.ReelTitleView
        /// 封面：起点那一帧；没有时是剧照
        var coverUrl: String?
        var segment: API.ReelSegmentView
        var play: API.ReelPlayView

        enum CodingKeys: String, CodingKey {
            case id
            case title
            case coverUrl = "cover_url"
            case segment
            case play
        }
    }

    struct ReelPersonView: Codable, Hashable, Sendable {
        /// 姓名
        var name: String
        /// TMDB 影人 ID（打开人物页用）；只有姓名时为空
        var tmdbPersonId: Int?
        /// 头像（TMDB 图床地址）
        var avatarUrl: String?

        enum CodingKeys: String, CodingKey {
            case name
            case tmdbPersonId = "tmdb_person_id"
            case avatarUrl = "avatar_url"
        }
    }

    /// 怎么放这一条。mode=seek：自研引擎打开原片、从 segment.start_ms 起播；
    /// mode=clip：放预切好的小文件（clip_url，从 0 起播，第 0 秒对应原片 segment.start_ms）。
    struct ReelPlayView: Codable, Hashable, Sendable {
        /// 放法：seek=从原片中间起播；clip=放预切好的片段文件（App 用 modes 声明会放才会收到）
        var mode: String
        /// 原片取流地址（带 /api/v1 的相对路径，含令牌）。seek 从它起播；clip 时给「接着看」转正片用
        var streamUrl: String?
        /// clip：预切片段地址（带 /api/v1 的相对路径，含令牌，支持 Range）。1080p H.264 SDR + AAC 立体声的 MP4，系统播放器直接放
        var clipUrl: String?
        /// clip：片段文件大小
        var clipSizeBytes: Int?
        /// seek：原片大小（片源字节缓存的键要用）
        var sizeBytes: Int?
        /// seek：光盘的交付方式（同正片会话 decision.disc）——image=光盘镜像，stream_url 是镜像原字节；folder=原盘目录（BDMV / VIDEO_TS），按 GET /playback/files/{file_id}/disc 的清单（含主播放列表）逐个文件取；None=普通文件
        var disc: String?
        /// seek：起播音轨的同类型序号
        var audioOrdinal: Int?
        /// seek：要显示的中文字幕；None 不开
        var subtitle: API.ReelSubtitleView?
        /// seek：上一条播放期间应预取的字节范围
        var prefetch: [API.ReelByteRangeView]

        enum CodingKeys: String, CodingKey {
            case mode
            case streamUrl = "stream_url"
            case clipUrl = "clip_url"
            case clipSizeBytes = "clip_size_bytes"
            case sizeBytes = "size_bytes"
            case disc
            case audioOrdinal = "audio_ordinal"
            case subtitle
            case prefetch
        }
    }

    /// 放原片的哪一段（原片时间轴，与怎么放无关）。
    struct ReelSegmentView: Codable, Hashable, Sendable {
        /// 原片文件（台账行 id）
        var fileId: Int
        /// 起点（落在关键帧上）
        var startMs: Int
        /// 终点（落在两句对白之间）
        var endMs: Int
        /// 原片总长（剧集是这一集）
        var durationMs: Int?
        /// 挑法：bitrate 码率最高段 / chapter 章节起点 / position 固定位置
        var method: String

        enum CodingKeys: String, CodingKey {
            case fileId = "file_id"
            case startMs = "start_ms"
            case endMs = "end_ms"
            case durationMs = "duration_ms"
            case method
        }
    }

    struct ReelSubtitleView: Codable, Hashable, Sendable {
        /// 内封字幕的同类型序号（embedded:<k> 的 k）
        var ordinal: Int
        var language: String?
        var title: String?
        var codec: String?
        /// 只含这一段（前后各留几秒）的字幕文件地址（带 /api/v1 的相对路径，含令牌），时间戳是文件时间。放转码流、全屏片段模式用：读不到内封轨时靠它出字幕，不必等 NAS 通读整个文件抽整轨。只有能原样拷贝的文字轨才有（srt / ass），否则为 None
        var url: String?
        /// url 那份字幕的格式：srt / ass
        var format: String?

        enum CodingKeys: String, CodingKey {
            case ordinal
            case language
            case title
            case codec
            case url
            case format
        }
    }

    /// 这一条属于哪部片：展示用的信息。图片地址都是不带 /api/v1 的相对路径或完整外链。
    struct ReelTitleView: Codable, Hashable, Sendable {
        /// 条目 id
        var mediaItemId: Int
        /// 这一条的文件所在的媒体库（分享要用）
        var libraryId: Int
        /// 电影 / 剧集 / 其他
        var kind: String
        /// 片名
        var name: String
        /// 年份
        var year: Int?
        /// 评分（0～10）
        var rating: Double?
        /// 片长；剧集是这一集的时长
        var runtimeMinutes: Int?
        /// 类型，最多 3 个
        var genres: [String]
        /// 宣传语
        var tagline: String?
        /// 简介（剧集是整剧的，分集简介在 episode 里）
        var overview: String?
        /// 本人收藏了没有（电影 / 整剧）
        var favorite: Bool
        /// 本人看过没有（电影看整部，剧集看这一集）
        var played: Bool
        /// 看了一半时的进度（1～99，同「继续观看」口径）；没看过、已看完为空
        var progressPercent: Int?
        /// 电影是导演、剧集是主创，最多两位
        var directors: [API.ReelPersonView]
        /// 海报
        var posterUrl: String?
        /// 横版剧照
        var backdropUrl: String?
        /// 片名 Logo（本地资产）
        var logoUrl: String?
        /// 剧集：这一段出自哪一集
        var episode: API.ReelEpisodeView?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case libraryId = "library_id"
            case kind
            case name
            case year
            case rating
            case runtimeMinutes = "runtime_minutes"
            case genres
            case tagline
            case overview
            case favorite
            case played
            case progressPercent = "progress_percent"
            case directors
            case posterUrl = "poster_url"
            case backdropUrl = "backdrop_url"
            case logoUrl = "logo_url"
            case episode
        }
    }

    /// 刷片与首页大图预告的个人偏好（每个成员一份，超管走全局域）。
    /// 仅表达「我愿不愿意使用服务端预切好的小片」：最终是否生效由管理员开关
    /// ``PlaybackPolicySetting.reel_clips_enabled`` 与本开关共同决定（docs/design/reels.md §8）。
    /// 默认关闭；成员改动它不会停止后台预切，也不会删除已切好的文件或影响他人。
    struct ReelsUiPrefs: Codable, Hashable, Sendable {
        /// 是否在刷片与首页大图预告中优先播放预切好的小片（需管理员先开启服务端片段预切）
        var useClips: Bool

        enum CodingKeys: String, CodingKey {
            case useClips = "use_clips"
        }
    }

    /// 刷片与首页大图预告的个人偏好（每个成员一份，超管走全局域）。
    /// 仅表达「我愿不愿意使用服务端预切好的小片」：最终是否生效由管理员开关
    /// ``PlaybackPolicySetting.reel_clips_enabled`` 与本开关共同决定（docs/design/reels.md §8）。
    /// 默认关闭；成员改动它不会停止后台预切，也不会删除已切好的文件或影响他人。
    struct ReelsUiPrefsInput: Codable, Hashable, Sendable {
        /// 是否在刷片与首页大图预告中优先播放预切好的小片（需管理员先开启服务端片段预切）
        var useClips: Bool?

        enum CodingKeys: String, CodingKey {
            case useClips = "use_clips"
        }
    }

    /// 整库刷新中正在处理的一部片（并发若干路，故是列表）。
    struct RefreshActiveView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var title: String
        /// 当前阶段：拉取 TMDB 档案 / 写入元数据 / 下载图片 / …
        var phase: String

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case title
            case phase
        }
    }

    /// 预览的一组：识别结论相同的文件聚成一条，用户按组拍板。
    struct ReidentifyGroupView: Codable, Hashable, Sendable {
        var key: String
        var outcome: API.ReidentifyOutcomeView
        var fileIds: [Int]
        var fileCount: Int
        var totalSizeBytes: Int
        /// 前几个文件名
        var sampleNames: [String]

        enum CodingKeys: String, CodingKey {
            case key
            case outcome
            case fileIds = "file_ids"
            case fileCount = "file_count"
            case totalSizeBytes = "total_size_bytes"
            case sampleNames = "sample_names"
        }
    }

    /// 预览里一组文件的识别结论：命中某条目，或没命中（带原因与候选）。
    struct ReidentifyOutcomeView: Codable, Hashable, Sendable {
        var mediaItemId: Int?
        var tmdbId: Int?
        var title: String?
        var year: Int?
        var posterUrl: String?
        /// 身份来源：path_tag=目录名标记 / nfo / resolved=名称收敛
        var source: String?
        /// 结论与条目现有身份一致
        var sameAsCurrent: Bool
        /// 没命中时的中文原因
        var reason: String?
        /// 没命中时的失败分类
        var code: String?
        var candidates: [API.UnidentifiedCandidateView]

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case tmdbId = "tmdb_id"
            case title
            case year
            case posterUrl = "poster_url"
            case source
            case sameAsCurrent = "same_as_current"
            case reason
            case code
            case candidates
        }
    }

    /// 「修正识别结果」第一阶段：重跑识别链给出的结论，**尚未落库**。
    /// 用户在此拍板：采纳某组结论 / 自己搜一个条目 / 把这些文件标为非独立
    /// 作品；关掉面板则台账零改动。
    struct ReidentifyPreviewView: Codable, Hashable, Sendable {
        /// 条目当前挂着的身份
        var current: API.ReviewItemView
        /// 本库是电影库（搜索与文案按类型走）
        var movie: Bool
        var groups: [API.ReidentifyGroupView]
        /// missing 文件数（无磁盘实体，不参与）
        var skippedMissing: Int
        /// 身份被目录名 tmdbid 标记或 NFO 钉死——改了还会被扫描改回去
        var pinnedIdentity: Bool
        /// 有文件因 TMDB 不通而无结论，此刻不宜拍板
        var unreachable: Bool
        /// 「自己搜」的预填词（解析出的片名）
        var searchSeed: String

        enum CodingKeys: String, CodingKey {
            case current
            case movie
            case groups
            case skippedMissing = "skipped_missing"
            case pinnedIdentity = "pinned_identity"
            case unreachable
            case searchSeed = "search_seed"
        }
    }

    /// 筛空时的一条放宽建议（docs/design/library-filtering.md 3.3）。
    struct RelaxSuggestionView: Codable, Hashable, Sendable {
        /// 维度：genres / countries / decades / watch
        var dim: String
        /// 维度展示名：类型 / 地区 / 年代 / 观看
        var dimLabel: String
        /// 要去掉的那个取值
        var value: String
        /// 该取值的展示名
        var label: String
        /// 去掉它之后能找回多少部（恒 > 0）
        var count: Int

        enum CodingKeys: String, CodingKey {
            case dim
            case dimLabel = "dim_label"
            case value
            case label
            case count
        }
    }

    struct RenameDeviceRequest: Codable, Hashable, Sendable {
        /// 新的设备名
        var name: String

        enum CodingKeys: String, CodingKey {
            case name
        }
    }

    /// 恢复已忽略的文件：清掉忽略标记，重新参与识别。
    struct RestorePayload: Codable, Hashable, Sendable {
        /// 要恢复识别的已忽略文件 id 数组
        var fileIds: [Int]

        enum CodingKeys: String, CodingKey {
            case fileIds = "file_ids"
        }
    }

    /// 身份复核清单的一组：同一条目目录下、现身份与建议都一致的文件聚成一条。
    /// 识别器升级后扫描复核发现新旧结论不一致的行进入本清单——身份未被改动，
    /// 由用户拍板：采纳建议（改挂新条目）或维持现状。两种拍板都转为人工身份，
    /// 此后对账永不再打扰。
    struct ReviewGroupView: Codable, Hashable, Sendable {
        /// 分组键：条目目录路径 + 现身份 + 建议身份
        var key: String
        /// 展示名：条目目录名（裸文件为文件名）
        var label: String
        var libraryId: Int
        var libraryName: String
        var fileCount: Int
        var totalSizeBytes: Int
        var fileIds: [Int]
        /// 现挂身份
        var current: API.ReviewItemView
        /// 新识别器给出的建议身份
        var suggestion: API.ReviewItemView

        enum CodingKeys: String, CodingKey {
            case key
            case label
            case libraryId = "library_id"
            case libraryName = "library_name"
            case fileCount = "file_count"
            case totalSizeBytes = "total_size_bytes"
            case fileIds = "file_ids"
            case current
            case suggestion
        }
    }

    /// 身份复核里的一方（现身份 / 建议身份）的条目信息。
    struct ReviewItemView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var tmdbId: Int?
        var title: String
        var year: Int?
        var posterUrl: String?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case tmdbId = "tmdb_id"
            case title
            case year
            case posterUrl = "poster_url"
        }
    }

    /// 复核拍板：采纳识别器建议，或明确维持当前身份。
    /// 两种拍板都把这些文件的身份来源转为 manual——用户已经看过并做了决定，
    /// 后续识别器升级不再对它们提复核建议。
    struct ReviewResolvePayload: Codable, Hashable, Sendable {
        /// 同一复核组内的文件 id 数组
        var fileIds: [Int]
        /// accept_suggestion=采纳建议；keep_current=维持当前身份
        var decision: API.IdentityReviewDecision

        enum CodingKeys: String, CodingKey {
            case fileIds = "file_ids"
            case decision
        }
    }

    /// 进行中扫描/整理的实时进度（前端在库封面上画进度环，两种任务共用）。
    /// ``phase`` 是必填的：一次"扫描"内部分好几段（盘点 → 逐文件入账 →
    /// 补齐图片资产），分子分母各段各算。前端**必须**按阶段选文案，否则
    /// 进度走完文件数后还要跑几分钟资产，界面就会僵在"已处理 = 总数"上
    /// 对用户撒谎（见 library_scan.ScanPhase）。
    struct ScanProgressView: Codable, Hashable, Sendable {
        /// 进行中的阶段，取值见 library_scan.ScanPhase / organizing
        var phase: String
        var processed: Int
        /// 总数；0 表示分母未知，前端画不确定态转圈
        var total: Int

        enum CodingKeys: String, CodingKey {
            case phase
            case processed
            case total
        }
    }

    /// 扫描启动响应。
    struct ScanResultView: Codable, Hashable, Sendable {
        var started: Bool
        var message: String
        /// 持久化后台作业 id，可用于等待、取消和查看时间线
        var jobId: String
        /// 本次是否新建作业；false 表示复用同库进行中的扫描
        var created: Bool

        enum CodingKeys: String, CodingKey {
            case started
            case message
            case jobId = "job_id"
            case created
        }
    }

    /// 扫描范围（可选）。
    struct ScanStartPayload: Codable, Hashable, Sendable {
        /// 只扫这些路径所在的条目目录（库根下第一级）；不传则整库扫描。适合外部工具或插件刚往库里放了内容、只想让这一处入账
        var paths: [String]?
        /// 只列这些网盘子目录（网盘上的完整路径，须在本库挂着的网盘文件夹之下，如「影视基地/媒体库/国产剧/某剧」）：只看网盘、不遍历本地、不补探存量规格，判缺失也只在这些子目录里。适合插件把文件转存/上传进网盘后只让这一处入账；不能与 paths 同给
        var cloudPaths: [String]?

        enum CodingKeys: String, CodingKey {
            case paths
            case cloudPaths = "cloud_paths"
        }
    }

    struct ScrapeConfigView: Codable, Hashable, Sendable {
        var setting: API.MetadataScrapeSetting
        var effective: API.ScrapeEffectiveView

        enum CodingKeys: String, CodingKey {
            case setting
            case effective
        }
    }

    /// "跟随环境变量"字段当前的生效值（前端展示"跟随中：xxx"用）。
    struct ScrapeEffectiveView: Codable, Hashable, Sendable {
        var languagePriority: [String]
        var certCountryPriority: [String]
        var posterSize: String
        var backdropSize: String
        var stillSize: String
        /// 演职员头像的生效档位
        var profileSize: String
        /// 界面该选中的本地图片画质：original / standard / compact / custom（没选过时按四个档位反推，等于某个预设就是它，否则 custom）
        var imageQuality: String

        enum CodingKeys: String, CodingKey {
            case languagePriority = "language_priority"
            case certCountryPriority = "cert_country_priority"
            case posterSize = "poster_size"
            case backdropSize = "backdrop_size"
            case stillSize = "still_size"
            case profileSize = "profile_size"
            case imageQuality = "image_quality"
        }
    }

    /// 全站背景蒙版（.page-scrim）的样式偏好。
    /// 蒙版是铺在背景大图之上、页面内容之下的一层深色模糊层，压住背景、
    /// 突出内容（见 apps/web/app/globals.css 的 .page-scrim）。全站只有这
    /// 一档蒙版（除「新任务」首页大图直出外，所有页面统一），两个可调项
    /// 分别驱动前端 CSS 变量 ``--scrim-blur`` / ``--scrim-dark``：
    /// - ``blur``：高斯模糊半径（px）。0 = 不模糊、背景大图清晰透出；越大背景
    /// 越朦胧。
    /// - ``dark``：压暗程度（蒙版底色的不透明度）。0 = 完全不压暗，1 = 全黑。
    /// 默认值是实际调校后确定的出厂观感：中等模糊 + 近七成压暗，背景大图化为
    /// 朦胧色块托住内容、又不至于抢走注意力；必须与前端 DEFAULT_UI_PREFS
    /// 以及 globals.css 里 .page-scrim 的变量兜底值保持一致。
    struct ScrimUiPrefs: Codable, Hashable, Sendable {
        /// 蒙版高斯模糊半径（px）：0 不模糊，越大背景越朦胧
        var blur: Double
        /// 蒙版压暗程度：0 完全不压暗，1 全黑
        var dark: Double

        enum CodingKeys: String, CodingKey {
            case blur
            case dark
        }
    }

    /// 全站背景蒙版（.page-scrim）的样式偏好。
    /// 蒙版是铺在背景大图之上、页面内容之下的一层深色模糊层，压住背景、
    /// 突出内容（见 apps/web/app/globals.css 的 .page-scrim）。全站只有这
    /// 一档蒙版（除「新任务」首页大图直出外，所有页面统一），两个可调项
    /// 分别驱动前端 CSS 变量 ``--scrim-blur`` / ``--scrim-dark``：
    /// - ``blur``：高斯模糊半径（px）。0 = 不模糊、背景大图清晰透出；越大背景
    /// 越朦胧。
    /// - ``dark``：压暗程度（蒙版底色的不透明度）。0 = 完全不压暗，1 = 全黑。
    /// 默认值是实际调校后确定的出厂观感：中等模糊 + 近七成压暗，背景大图化为
    /// 朦胧色块托住内容、又不至于抢走注意力；必须与前端 DEFAULT_UI_PREFS
    /// 以及 globals.css 里 .page-scrim 的变量兜底值保持一致。
    struct ScrimUiPrefsInput: Codable, Hashable, Sendable {
        /// 蒙版高斯模糊半径（px）：0 不模糊，越大背景越朦胧
        var blur: Double?
        /// 蒙版压暗程度：0 完全不压暗，1 全黑
        var dark: Double?

        enum CodingKeys: String, CodingKey {
            case blur
            case dark
        }
    }

    /// 一季的播出日历（issue #547）：排期本身在分集的 air_date 里，这里给对照信息。
    struct SeasonAirScheduleView: Codable, Hashable, Sendable {
        /// 站点日历的今天；客户端按它判今天/已播/待播，不用本机时钟
        var today: String
        /// 首播地国家码（ISO 3166-1）：播出日期是当地日期、与本地可能差一天时才给
        var region: String?
        /// 最近的更新星期（0=周一…6=周日），用于「周一至周四更新」
        var weekdays: [Int]
        /// 本季最后一集的播出日；有集没定日期时为 null（说不准哪天完结）
        var lastAirDate: String?

        enum CodingKeys: String, CodingKey {
            case today
            case region
            case weekdays
            case lastAirDate = "last_air_date"
        }
    }

    /// 一季的分集清单（分集横滚区数据源）。
    struct SeasonEpisodesView: Codable, Hashable, Sendable {
        var seasonNumber: Int
        var episodes: [API.EpisodeView]
        /// 本季接着看的那一集（与首页「接下来继续」同规则：最近播放的一集，看完了取往后第一个没看完且有片源的）；分集区按它锁定集段、默认选中。本季没播放过为 null
        var resumeEpisode: Int?
        /// 播出日历；本季没有今天或以后的播出日期（已完结、季间空档、无分集日期）为 null
        var airSchedule: API.SeasonAirScheduleView?

        enum CodingKeys: String, CodingKey {
            case seasonNumber = "season_number"
            case episodes
            case resumeEpisode = "resume_episode"
            case airSchedule = "air_schedule"
        }
    }

    /// 系列里的一部作品：库里有没有、在追没在追。
    struct SeriesPartView: Codable, Hashable, Sendable {
        var tmdbId: Int
        var title: String
        var releaseDate: String?
        var posterUrl: String?
        /// 库里已有的那条；null=缺这一部
        var mediaItemId: Int?

        enum CodingKeys: String, CodingKey {
            case tmdbId = "tmdb_id"
            case title
            case releaseDate = "release_date"
            case posterUrl = "poster_url"
            case mediaItemId = "media_item_id"
        }
    }

    struct ServerAddressItem: Codable, Hashable, Sendable {
        /// 协议 + 主机 + 端口，如 http://192.168.1.10:3300
        var url: String
        /// lan = 内网（在家用），wan = 外网（出门用）
        var kind: String
        /// learned = 有人用过自动记下的；configured = 外部访问地址等配置项；manual = 管理员手动加的
        var source: String
        /// 最近一次有人经它访问
        var lastSeen: String?

        enum CodingKeys: String, CodingKey {
            case url
            case kind
            case source
            case lastSeen = "last_seen"
        }
    }

    struct ServerAddressesView: Codable, Hashable, Sendable {
        /// 这台服务器的实例号（与 /health 的 instance_id 相同）
        var instanceId: String
        /// 主机公钥（base64url 的 32 字节 Ed25519 公钥）：验 /health?nonce= 的 proof
        var hostKey: String
        /// 内网在前，各自按最近使用排
        var addresses: [API.ServerAddressItem]
        /// 内网 IPv4 地址所在的 /24：客户端不发请求就能判断是否在这个网段
        var lanSubnets: [String]

        enum CodingKeys: String, CodingKey {
            case instanceId = "instance_id"
            case hostKey = "host_key"
            case addresses
            case lanSubnets = "lan_subnets"
        }
    }

    /// 当前主体的能力开关快照（前端据此裁剪入口；安全边界仍在后端 403）。
    struct SessionCapabilities: Codable, Hashable, Sendable {
        var allowVideoDownload: Bool?
        var libraryAssistant: Bool?

        enum CodingKeys: String, CodingKey {
            case allowVideoDownload = "allow_video_download"
            case libraryAssistant = "library_assistant"
        }
    }

    /// 完整轨迹中的上下文压缩记录，不属于 message。
    struct SessionCompactionEntryView: Codable, Hashable, Sendable {
        /// 轨迹类型判别值
        var type: String
        /// 这条上下文压缩记录的稳定编号
        var compactionId: String
        /// 上一条轨迹 entry 的编号
        var parentId: String?
        /// 压缩记录写入时间（ISO 8601 UTC）
        var timestamp: String
        /// 模型生成的历史交接摘要
        var summary: String
        /// 后续模型请求实际采用的压缩后历史，不包含 system 消息
        var replacementHistory: [API.SessionMessageView]
        /// 压缩前的估算 token 数
        var tokensBefore: Int?
        /// 压缩后的估算 token 数
        var tokensAfter: Int?

        enum CodingKeys: String, CodingKey {
            case type
            case compactionId = "compaction_id"
            case parentId = "parent_id"
            case timestamp
            case summary
            case replacementHistory = "replacement_history"
            case tokensBefore = "tokens_before"
            case tokensAfter = "tokens_after"
        }
    }

    /// 新会话的来源快照；replacement_history 是后续请求实际继承的上下文。
    struct SessionHandoffEntryView: Codable, Hashable, Sendable {
        /// 轨迹类型判别值
        var type: String
        /// 交接记录的稳定编号
        var handoffId: String
        /// 上一条轨迹 entry 的编号
        var parentId: String?
        /// 创建快照的时间（ISO 8601 UTC）
        var timestamp: String
        /// 源会话稳定编号
        var sourceSessionId: String
        /// 源会话快照时的链尾编号
        var sourceLeafId: String?
        /// 快照时的源会话标题
        var sourceTitle: String?
        var sourceTitleRef: [String: API.JSONValue]?
        /// 新会话后续模型请求继承的完整上下文（不含 system 消息）。仅在 session.fork 的创建响应中携带；session.get-transcript 固定返回空列表——快照已持久化在服务端，每次读取会话都重复下发整份历史太浪费
        var replacementHistory: [API.SessionMessageView]

        enum CodingKeys: String, CodingKey {
            case type
            case handoffId = "handoff_id"
            case parentId = "parent_id"
            case timestamp
            case sourceSessionId = "source_session_id"
            case sourceLeafId = "source_leaf_id"
            case sourceTitle = "source_title"
            case sourceTitleRef = "source_title_ref"
            case replacementHistory = "replacement_history"
        }
    }

    /// 用户消息已持久化并开始处理的回执。
    struct SessionMessageAcceptedView: Codable, Hashable, Sendable {
        /// 会话稳定编号，后续 session 操作都使用它
        var sessionId: String
        /// 本次新建的 user message 稳定编号，可作为 retry 的定位锚点
        var messageId: String

        enum CodingKeys: String, CodingKey {
            case sessionId = "session_id"
            case messageId = "message_id"
        }
    }

    /// 完整轨迹中的一条消息记录；message_id 是可寻址的持久化身份。
    struct SessionMessageEntryView: Codable, Hashable, Sendable {
        /// 轨迹类型判别值
        var type: String
        /// 这条持久化消息的稳定编号
        var messageId: String
        /// 上一条轨迹 entry 的编号
        var parentId: String?
        /// 消息写入时间（ISO 8601 UTC）
        var timestamp: String
        /// LLM 协议格式的完整消息
        var message: API.SessionMessageView
        var generatedSkillInstruction: Bool?
        /// assistant 行：实际使用的模型 id；user 行：本轮请求的模型引用（null = 默认模型）
        var model: String?
        /// assistant 消息的 token 用量
        var usage: API.TokenUsage?
        /// assistant 消息的模型结束原因
        var finishReason: String?
        /// user 消息生效的思维链档位；null = 模型默认
        var thinkingLevel: String?

        enum CodingKeys: String, CodingKey {
            case type
            case messageId = "message_id"
            case parentId = "parent_id"
            case timestamp
            case message
            case generatedSkillInstruction = "generated_skill_instruction"
            case model
            case usage
            case finishReason = "finish_reason"
            case thinkingLevel = "thinking_level"
        }
    }

    /// 会话中的一条协议消息。
    /// user 是用户输入；assistant 是模型输出；tool 是工具执行回执；system 通常
    /// 只在运行时组装而不写入 transcript，但保留在完整消息定义中。
    struct SessionMessageView: Codable, Hashable, Sendable {
        /// 消息角色：用户输入、模型输出、工具回执或系统消息
        var role: String
        /// 消息正文；可能是纯文本或 text/thinking/image 内容块
        var content: API.JSONValue?
        /// assistant 发起的工具调用；其他角色通常为空
        var toolCalls: [API.ToolCall]?
        /// tool 消息所回应的工具调用编号
        var toolCallId: String?
        /// tool 消息对应的工具名称
        var name: String?

        enum CodingKeys: String, CodingKey {
            case role
            case content
            case toolCalls = "tool_calls"
            case toolCallId = "tool_call_id"
            case name
        }
    }

    /// 重命名会话的请求体。
    /// 标题只存索引表（元数据不入转录文件，见 agent_sessions 模块的
    /// append-only 约定）；索引整体重建时非空标题会被保留。
    struct SessionRenamePayload: Codable, Hashable, Sendable {
        /// 新的会话标题
        var title: String

        enum CodingKeys: String, CodingKey {
            case title
        }
    }

    /// 从指定用户消息处重试，可用新内容替换原问题。
    struct SessionRetryPayload: Codable, Hashable, Sendable {
        /// 要重新提问的 user message 编号
        var messageId: String
        /// 替换后的用户消息正文；留空时原文重试
        var content: String?
        /// 重试消息携带的图片附件编号：不传（null）沿用原消息的附件，空数组显式去掉图片，非空数组替换为新附件
        var attachments: [String]?
        /// 模型引用（同 session.start）；传 default 清回默认模型，留空沿用原消息的模型
        var model: String?
        /// 思维链强度档位；传 default 清回模型默认，不传沿用原消息的档位
        var thinkingLevel: String?

        enum CodingKeys: String, CodingKey {
            case messageId = "message_id"
            case content
            case attachments
            case model
            case thinkingLevel = "thinking_level"
        }
    }

    /// 提交一条用户消息；有 session_id 时继续已有会话，否则开始新会话。
    /// 图片以 attachment_id 引用（先经 ``session.attachments.upload`` 上传）；
    /// 协议永不接受调用方直接提交内容块——ContentPart 由服务端组装，杜绝注入
    /// 任意 url 或内联 base64（docs/design/agent-image-input.md §8.1）。
    struct SessionStartPayload: Codable, Hashable, Sendable {
        /// 用户消息正文；带图片时允许为空
        var content: String?
        /// 随消息发送的图片附件编号列表（上传接口返回的 attachment_id）
        var attachments: [String]?
        /// 已有会话编号；留空时创建新会话
        var sessionId: String?
        /// 新会话能做什么：full = 全部能力；library = 媒体库助手（只有媒体库与播放相关的能力，Apple 客户端用）。只在创建会话时有效，之后不变
        var scope: String?
        /// 模型引用：「实例名/模型id」（取 llm.models 的 ref；裸模型 id 也接受）；传 default 显式用默认实例的默认模型；留空时沿用会话最近一条消息的模型（新会话即默认）
        var model: String?
        /// 思维链强度档位（off/minimal/low/medium/high/xhigh/max），传 default 显式清回模型默认；不传时沿用会话最近一条消息的档位
        var thinkingLevel: String?

        enum CodingKeys: String, CodingKey {
            case content
            case attachments
            case sessionId = "session_id"
            case scope
            case model
            case thinkingLevel = "thinking_level"
        }
    }

    /// 会话列表项（索引表投影 + 派生的运行状态）。
    struct SessionSummary: Codable, Hashable, Sendable {
        /// 会话稳定编号（session_id）
        var id: String
        /// 会话标题；未命名时为空
        var title: String?
        var titleRef: [String: API.JSONValue]?
        var lastPromptRef: [String: API.JSONValue]?
        /// 最近一条用户消息的短预览
        var lastPrompt: String?
        /// 完整轨迹的 entry 数量，包含 message 与 compaction
        var entryCount: Int
        /// 当前是否有仍在处理的用户消息
        var running: Bool
        /// 会话创建时间（ISO 8601 UTC）
        var createdAt: String
        /// 会话最近活动时间（ISO 8601 UTC）
        var updatedAt: String
        /// 会话归属：空 = 网页 / 管理员发起；library = 媒体库助手；plugin:<条目 id> = 插件发起的会话
        var owner: String?

        enum CodingKeys: String, CodingKey {
            case id
            case title
            case titleRef = "title_ref"
            case lastPromptRef = "last_prompt_ref"
            case lastPrompt = "last_prompt"
            case entryCount = "entry_count"
            case running
            case createdAt = "created_at"
            case updatedAt = "updated_at"
            case owner
        }
    }

    /// 会话详情：列表项字段 + 完整轨迹回放。
    /// message / compaction / handoff 是三种明确的 entry；各自使用自己的稳定
    /// 编号，parent_id 只描述同一会话内跨 entry 的线性轨迹链。
    struct SessionTranscriptView: Codable, Hashable, Sendable {
        /// 会话摘要与当前运行状态
        var session: API.SessionSummary
        /// 按写入顺序排列的完整 message/compaction 轨迹
        var entries: [API.JSONValue]

        enum CodingKeys: String, CodingKey {
            case session
            case entries
        }
    }

    /// 当前登录状态（GET /auth/me 与登录成功后的返回体）。
    struct SessionView: Codable, Hashable, Sendable {
        var username: String
        var nickname: String
        /// 头像相对 URL（含版本号）；未上传过头像时为空
        var avatarUrl: String?
        /// admin=超级管理员；member=成员
        var role: String
        /// 能力开关快照；管理员恒为全开
        var capabilities: API.SessionCapabilities
        /// 本次请求所用的登录设备；升级前签发的旧网页会话为空
        var device: API.DeviceBrief?

        enum CodingKeys: String, CodingKey {
            case username
            case nickname
            case avatarUrl = "avatar_url"
            case role
            case capabilities
            case device
        }
    }

    /// 创建分享。有效期只有四档，没有「永久」。
    struct ShareCreateRequest: Codable, Hashable, Sendable {
        /// 有效期（天）：1 / 3 / 7 / 30
        var expiresInDays: Int?
        /// 访问密码；空 = 不设密码
        var password: String?

        enum CodingKeys: String, CodingKey {
            case expiresInDays = "expires_in_days"
            case password
        }
    }

    /// 访客打开链接时的探针：只说「要不要密码」，不露片名海报。
    struct SharePublicView: Codable, Hashable, Sendable {
        var requiresPassword: Bool
        /// 无密码恒为 true；有密码时表示本浏览器已解锁
        var unlocked: Bool
        var expiresAt: String
        /// 被分享的条目 id；解锁之前、或分享的是合集时为 null
        var mediaItemId: Int?
        /// 被分享的合集 id；解锁之前、或分享的是条目时为 null
        var collectionId: Int?

        enum CodingKeys: String, CodingKey {
            case requiresPassword = "requires_password"
            case unlocked
            case expiresAt = "expires_at"
            case mediaItemId = "media_item_id"
            case collectionId = "collection_id"
        }
    }

    struct ShareUnlockRequest: Codable, Hashable, Sendable {
        var password: String

        enum CodingKeys: String, CodingKey {
            case password
        }
    }

    /// 一条分享（创建者视角）。
    struct ShareView: Codable, Hashable, Sendable {
        var id: Int
        var slug: String
        /// 分享链接；未配置外部访问地址时为相对路径 /s/{slug}
        var url: String
        var mediaItemId: Int?
        var collectionId: Int?
        var libraryId: Int?
        var title: String
        /// 被分享条目的形态；合集分享为 null
        var kind: API.MediaKind?
        var year: Int?
        var posterUrl: String?
        /// 合集分享此刻有几部；条目分享为 null
        var itemCount: Int?
        /// 访问密码原文；无密码为 null
        var password: String?
        var expiresAt: String
        var createdAt: String
        var viewCount: Int
        var lastAccessedAt: String?

        enum CodingKeys: String, CodingKey {
            case id
            case slug
            case url
            case mediaItemId = "media_item_id"
            case collectionId = "collection_id"
            case libraryId = "library_id"
            case title
            case kind
            case year
            case posterUrl = "poster_url"
            case itemCount = "item_count"
            case password
            case expiresAt = "expires_at"
            case createdAt = "created_at"
            case viewCount = "view_count"
            case lastAccessedAt = "last_accessed_at"
        }
    }

    /// 合集分享页上的一格：只有认得出这部片所需的最少信息。
    struct SharedCollectionItemView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var title: String
        var year: Int?
        var kind: API.MediaKind
        var posterUrl: String?

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case title
            case year
            case kind
            case posterUrl = "poster_url"
        }
    }

    /// 分享页的合集信息：名字 + 此刻的成员卡片。
    /// 成员是**每次访问现算**的（走 resolve_members）：规则驱动的合集会自己长，
    /// 分享出去之后新入库的片也会出现在里面——这正是分享一个合集而不是一串
    /// 条目的意义。反过来，被移出去的片立刻打不开，不需要任何撤销动作。
    struct SharedCollectionView: Codable, Hashable, Sendable {
        var name: String
        var itemCount: Int
        var items: [API.SharedCollectionItemView]

        enum CodingKeys: String, CodingKey {
            case name
            case itemCount = "item_count"
            case items
        }
    }

    /// 访客能看到的一个文件：只有规格与章节，没有路径、文件名、生命周期细节。
    struct SharedFileView: Codable, Hashable, Sendable {
        var id: Int
        var sizeBytes: Int
        var container: String?
        var resolution: String?
        var videoCodec: String?
        var hdr: String?
        var bitDepth: Int?
        var durationSeconds: Int?
        var mediaSource: String?
        var seasonNumber: Int
        var episodeNumber: Int
        var missing: Bool
        var state: String
        var audioStreams: [API.AudioStreamView]?
        var subtitleStreams: [API.SubtitleStreamView]
        var chapters: [API.ChapterView]?

        enum CodingKeys: String, CodingKey {
            case id
            case sizeBytes = "size_bytes"
            case container
            case resolution
            case videoCodec = "video_codec"
            case hdr
            case bitDepth = "bit_depth"
            case durationSeconds = "duration_seconds"
            case mediaSource = "media_source"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case missing
            case state
            case audioStreams = "audio_streams"
            case subtitleStreams = "subtitle_streams"
            case chapters
        }
    }

    /// 分享页的影片信息：详情视图的浏览面投影。
    struct SharedItemView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var kind: API.MediaKind
        var tmdbId: Int?
        var imdbId: String?
        var doubanId: String?
        var title: String
        var originalTitle: String
        var year: Int?
        var posterUrl: String?
        var backdropUrl: String?
        var primaryAspect: Double
        var localMeta: API.LocalMetaView?
        var files: [API.SharedFileView]
        var seasons: [Int]
        var expiresAt: String

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case kind
            case tmdbId = "tmdb_id"
            case imdbId = "imdb_id"
            case doubanId = "douban_id"
            case title
            case originalTitle = "original_title"
            case year
            case posterUrl = "poster_url"
            case backdropUrl = "backdrop_url"
            case primaryAspect = "primary_aspect"
            case localMeta = "local_meta"
            case files
            case seasons
            case expiresAt = "expires_at"
        }
    }

    /// 侧边栏（液态玻璃面板）的样式偏好。
    /// 两个值直接对应前端 WebGL 着色器的参数（见 apps/web/lib/glass.ts）：
    /// 侧栏玻璃的基底是 LiquidGlassCard 同款材质（见 apps/web/lib/glass.ts），
    /// 三个值是在其上微调的滑杆，默认值即 Card 出厂观感：
    /// - ``transparency``：玻璃透明程度。0 = Card 标准玻璃，1 = 玻璃完全
    /// 隐去；对应 shader 的 u_opacity（材质整体淡出）。
    /// - ``brightness``：玻璃明暗。-1 最暗 ~ 1 最亮，0 = 不加暗不提亮；
    /// 对应 shader 的 tint 参数。
    /// - ``depth``：玻璃厚度（边缘曲率带宽度，px）。越大越像厚玻璃、边缘折射带
    /// 越宽；对应 shader 的 u_zRadius，过小会使高度场退化，故下限取 10。
    /// 默认值是实际调校后确定的出厂观感（半透 + 略压暗 + 偏薄的边缘折射带），
    /// 而非 Card 材质的原始参数；必须与前端 DEFAULT_UI_PREFS 保持一致。
    struct SidebarUiPrefs: Codable, Hashable, Sendable {
        /// 玻璃透明程度：0 标准玻璃，1 完全隐去
        var transparency: Double
        /// 玻璃明暗：-1 最暗，1 最亮
        var brightness: Double
        /// 玻璃厚度（边缘曲率带宽度，px）
        var depth: Double

        enum CodingKeys: String, CodingKey {
            case transparency
            case brightness
            case depth
        }
    }

    /// 侧边栏（液态玻璃面板）的样式偏好。
    /// 两个值直接对应前端 WebGL 着色器的参数（见 apps/web/lib/glass.ts）：
    /// 侧栏玻璃的基底是 LiquidGlassCard 同款材质（见 apps/web/lib/glass.ts），
    /// 三个值是在其上微调的滑杆，默认值即 Card 出厂观感：
    /// - ``transparency``：玻璃透明程度。0 = Card 标准玻璃，1 = 玻璃完全
    /// 隐去；对应 shader 的 u_opacity（材质整体淡出）。
    /// - ``brightness``：玻璃明暗。-1 最暗 ~ 1 最亮，0 = 不加暗不提亮；
    /// 对应 shader 的 tint 参数。
    /// - ``depth``：玻璃厚度（边缘曲率带宽度，px）。越大越像厚玻璃、边缘折射带
    /// 越宽；对应 shader 的 u_zRadius，过小会使高度场退化，故下限取 10。
    /// 默认值是实际调校后确定的出厂观感（半透 + 略压暗 + 偏薄的边缘折射带），
    /// 而非 Card 材质的原始参数；必须与前端 DEFAULT_UI_PREFS 保持一致。
    struct SidebarUiPrefsInput: Codable, Hashable, Sendable {
        /// 玻璃透明程度：0 标准玻璃，1 完全隐去
        var transparency: Double?
        /// 玻璃明暗：-1 最暗，1 最亮
        var brightness: Double?
        /// 玻璃厚度（边缘曲率带宽度，px）
        var depth: Double?

        enum CodingKeys: String, CodingKey {
            case transparency
            case brightness
            case depth
        }
    }

    struct SourceCandidateView: Codable, Hashable, Sendable {
        var kind: String
        var key: String
        var language: String?
        var format: String?
        var provenance: String
        var excluded: String?
        var reasons: [String]
        var selectable: Bool
        var requiresOcr: Bool

        enum CodingKeys: String, CodingKey {
            case kind
            case key
            case language
            case format
            case provenance
            case excluded
            case reasons
            case selectable
            case requiresOcr = "requires_ocr"
        }
    }

    /// 字幕预览中的一条对白；时间统一使用毫秒，前端只负责格式化。
    struct SubtitleCueView: Codable, Hashable, Sendable {
        var startMs: Int
        var endMs: Int
        var text: String

        enum CodingKeys: String, CodingKey {
            case startMs = "start_ms"
            case endMs = "end_ms"
            case text
        }
    }

    /// 删除一个外挂字幕文件后的回执（路径回显，便于用户核对删的是哪一个）。
    struct SubtitleDeleteResultView: Codable, Hashable, Sendable {
        /// 已删除的字幕文件完整路径
        var path: String
        /// 释放的磁盘空间
        var freedBytes: Int

        enum CodingKeys: String, CodingKey {
            case path
            case freedBytes = "freed_bytes"
        }
    }

    struct SubtitlePlanView: Codable, Hashable, Sendable {
        var trackRef: String
        var kind: String
        var language: String?
        var isDefault: Bool
        var isAi: Bool
        var title: String?
        var isForced: Bool?

        enum CodingKeys: String, CodingKey {
            case trackRef = "track_ref"
            case kind
            case language
            case isDefault = "is_default"
            case isAi = "is_ai"
            case title
            case isForced = "is_forced"
        }
    }

    /// 详情页字幕预览：格式元数据 + 已去样式的时间轴对白。
    struct SubtitlePreviewView: Codable, Hashable, Sendable {
        /// 本次预览的中性轨引用
        var track: String
        var format: String?
        var eventCount: Int
        var cues: [API.SubtitleCueView]
        /// 等待文案；为空表示已就绪
        var pending: String?
        /// 建议的下次轮询间隔
        var retryAfterMs: Int

        enum CodingKeys: String, CodingKey {
            case track
            case format
            case eventCount = "event_count"
            case cues
            case pending
            case retryAfterMs = "retry_after_ms"
        }
    }

    /// 一条字幕：内封轨（ffprobe）或外挂文件（目录发现）。
    struct SubtitleStreamView: Codable, Hashable, Sendable {
        /// 内封轨编码（subrip/ass/pgs…）；外挂为文件扩展名
        var codec: String?
        var language: String?
        var title: String?
        var forced: Bool
        var `default`: Bool
        /// 容器头统计已证实为空壳占位字幕轨
        var empty: Bool?
        /// 是否外挂字幕文件
        var external: Bool
        /// 外挂字幕的文件名
        var fileName: String?

        enum CodingKeys: String, CodingKey {
            case codec
            case language
            case title
            case forced
            case `default`
            case empty
            case external
            case fileName = "file_name"
        }
    }

    struct TextPart: Codable, Hashable, Sendable {
        var type: String
        var text: String

        enum CodingKeys: String, CodingKey {
            case type
            case text
        }
    }

    /// 模型的思考过程（如 deepseek-r1 的 reasoning_content）。
    /// 仅出现在响应侧的历史消息里；发回供应商时协议层会将其丢弃——
    /// 各家 API 均不接受思考内容作为输入。
    struct ThinkingPart: Codable, Hashable, Sendable {
        var type: String
        var text: String

        enum CodingKeys: String, CodingKey {
            case type
            case text
        }
    }

    /// 一种行为事件的累计情况。
    struct TipEventView: Codable, Hashable, Sendable {
        var eventId: String
        var count: Int
        var firstAt: String
        var lastAt: String

        enum CodingKeys: String, CodingKey {
            case eventId = "event_id"
            case count
            case firstAt = "first_at"
            case lastAt = "last_at"
        }
    }

    /// 一条提示的展示与作废情况；没出现在列表里的提示 = 从没展示过、仍有效。
    struct TipRecordView: Codable, Hashable, Sendable {
        var tipId: String
        var displayCount: Int
        var firstDisplayedAt: String?
        var lastDisplayedAt: String?
        var invalidatedAt: String?
        var invalidatedReason: String?

        enum CodingKeys: String, CodingKey {
            case tipId = "tip_id"
            case displayCount = "display_count"
            case firstDisplayedAt = "first_displayed_at"
            case lastDisplayedAt = "last_displayed_at"
            case invalidatedAt = "invalidated_at"
            case invalidatedReason = "invalidated_reason"
        }
    }

    /// 一个人的全部提示状态，各端启动时拉一次。
    struct TipStateView: Codable, Hashable, Sendable {
        var events: [API.TipEventView]
        var tips: [API.TipRecordView]

        enum CodingKeys: String, CodingKey {
            case events
            case tips
        }
    }

    /// 执行一次影视条目搜索。
    struct TitleSearchPayload: Codable, Hashable, Sendable {
        /// 要搜索的影视片名
        var query: String
        /// 搜索来源：all 同时搜索 TMDB 和豆瓣，也可只指定 tmdb / douban
        var provider: API.DiscoveryProviderSelection?
        /// 是否把本次搜索及结果快照写入当前账号的搜索历史
        var saveHistory: Bool?

        enum CodingKeys: String, CodingKey {
            case query
            case provider
            case saveHistory = "save_history"
        }
    }

    /// 多来源搜索中单个来源的执行状态。
    struct TitleSearchProviderStatus: Codable, Hashable, Sendable {
        var provider: API.MediaSource
        var success: Bool
        var resultCount: Int
        var message: String?

        enum CodingKeys: String, CodingKey {
            case provider
            case success
            case resultCount = "result_count"
            case message
        }
    }

    /// 一次统一影视搜索的结果；单个来源失败不会丢掉其他来源的结果。
    struct TitleSearchView: Codable, Hashable, Sendable {
        var query: String
        var titles: [API.DiscoveredTitleView]
        var providers: [API.TitleSearchProviderStatus]
        /// 已记录历史时返回其 ID
        var historyId: Int?

        enum CodingKeys: String, CodingKey {
            case query
            case titles
            case providers
            case historyId = "history_id"
        }
    }

    struct TokenUsage: Codable, Hashable, Sendable {
        var promptTokens: Int
        var completionTokens: Int
        var totalTokens: Int
        var cacheReadTokens: Int

        enum CodingKeys: String, CodingKey {
            case promptTokens = "prompt_tokens"
            case completionTokens = "completion_tokens"
            case totalTokens = "total_tokens"
            case cacheReadTokens = "cache_read_tokens"
        }
    }

    /// 模型发起的一次工具调用。
    struct ToolCall: Codable, Hashable, Sendable {
        var id: String
        var name: String
        var arguments: [String: API.JSONValue]
        var rawArguments: String
        var parseError: String?

        enum CodingKeys: String, CodingKey {
            case id
            case name
            case arguments
            case rawArguments = "raw_arguments"
            case parseError = "parse_error"
        }
    }

    /// 不经用户操作时会放的音轨 / 字幕（与起播同一口径：本集记着的 > 沿用同剧上一集 >
    /// 默认轨策略，见 services/playback/track_defaults）。详情页据此标「默认」并说明原因。
    struct TrackDefaultsView: Codable, Hashable, Sendable {
        /// 将要放的音轨（中性引用 embedded:<k>）；没有音轨为 null
        var audioTrack: String?
        /// remembered 上次换的 / series 沿用上一集 / original_language 影片原声 / default_flag 片源标注的默认 / first 第一条 / none 没有音轨
        var audioReason: String
        /// 音轨原因的一句中文，界面直接展示
        var audioNote: String
        /// 将要开的字幕（embedded:<k> / external:<文件名>）；null = 不开字幕
        var subtitleTrack: String?
        /// remembered / series / library_language 媒体库语言 / forced 强制字幕 / same_language_off 原声就是库语言 / no_language_match 没有库语言字幕 / external / default_flag / forced_only / none（后四个是没有库语言可比时的旧规则）
        var subtitleReason: String
        /// 字幕原因的一句中文，界面直接展示
        var subtitleNote: String

        enum CodingKeys: String, CodingKey {
            case audioTrack = "audio_track"
            case audioReason = "audio_reason"
            case audioNote = "audio_note"
            case subtitleTrack = "subtitle_track"
            case subtitleReason = "subtitle_reason"
            case subtitleNote = "subtitle_note"
        }
    }

    /// 转移预览里的一个搬运单元。
    struct TransferMoveView: Codable, Hashable, Sendable {
        var sourcePath: String
        var targetPath: String
        /// true=整个条目目录搬走；false=只搬这一个文件
        var isDir: Bool
        var sizeBytes: Int
        /// 本单元随迁的台账行数
        var fileCount: Int

        enum CodingKeys: String, CodingKey {
            case sourcePath = "source_path"
            case targetPath = "target_path"
            case isDir = "is_dir"
            case sizeBytes = "size_bytes"
            case fileCount = "file_count"
        }
    }

    /// 条目转移的请求体：只需要目标库。
    struct TransferPayload: Codable, Hashable, Sendable {
        /// 转移目标库 id（必须与当前库同类型）
        var targetLibraryId: Int

        enum CodingKeys: String, CodingKey {
            case targetLibraryId = "target_library_id"
        }
    }

    /// 转移预览：完整的「将要发生什么」，用户确认后才执行。
    struct TransferPreviewView: Codable, Hashable, Sendable {
        var targetLibraryId: Int
        var targetLibraryName: String
        /// 目标库主根——条目目录会搬到这里
        var targetRoot: String
        var moves: [API.TransferMoveView]
        /// 不参与转移的路径与中文原因
        var skips: [API.TransferSkipView]
        var totalBytes: Int
        /// 缺失文件数（磁盘无实体，只随迁台账归属）
        var missingCount: Int
        /// 目标与源不在同一块盘——将退化为完整复制（耗时，且断开与做种目录的硬链接）
        var crossDevice: Bool
        /// 阻断性问题（如目标已有同名目录）；非空则不给执行
        var blocked: [String]

        enum CodingKeys: String, CodingKey {
            case targetLibraryId = "target_library_id"
            case targetLibraryName = "target_library_name"
            case targetRoot = "target_root"
            case moves
            case skips
            case totalBytes = "total_bytes"
            case missingCount = "missing_count"
            case crossDevice = "cross_device"
            case blocked
        }
    }

    /// 预览里的一条跳过说明：哪个路径、为什么不搬它。
    struct TransferSkipView: Codable, Hashable, Sendable {
        var filePath: String
        var reason: String

        enum CodingKeys: String, CodingKey {
            case filePath = "file_path"
            case reason
        }
    }

    /// 转移启动响应。
    struct TransferStartView: Codable, Hashable, Sendable {
        var started: Bool
        var message: String
        /// 持久化后台作业 ID，可在活动页继续观察
        var jobId: String
        /// false 表示复用了仍在进行的同一作业
        var created: Bool

        enum CodingKeys: String, CodingKey {
            case started
            case message
            case jobId = "job_id"
            case created
        }
    }

    /// 转移进度 / 最近一次结论（前端弹窗轮询这一个接口收尾）。
    struct TransferStatusView: Codable, Hashable, Sendable {
        var running: Bool
        var mediaItemId: Int?
        var title: String?
        var targetLibraryId: Int?
        var processed: Int
        var total: Int
        var finishedAt: String?
        var targetLibraryName: String?
        var movedPaths: [String]
        var filesRelocated: Int
        var bytesMoved: Int
        var removedDirs: Int
        /// 成功搬运的条目数（批量/归并）
        var movedItems: Int
        /// 按策略跳过的条目数（如同名冲突）
        var skippedItems: Int
        /// 执行时出错的条目数
        var failedItems: Int
        /// 逐条跳过的中文原因
        var skips: [String]
        var errors: [String]

        enum CodingKeys: String, CodingKey {
            case running
            case mediaItemId = "media_item_id"
            case title
            case targetLibraryId = "target_library_id"
            case processed
            case total
            case finishedAt = "finished_at"
            case targetLibraryName = "target_library_name"
            case movedPaths = "moved_paths"
            case filesRelocated = "files_relocated"
            case bytesMoved = "bytes_moved"
            case removedDirs = "removed_dirs"
            case movedItems = "moved_items"
            case skippedItems = "skipped_items"
            case failedItems = "failed_items"
            case skips
            case errors
        }
    }

    struct TrashedBatchFailureView: Codable, Hashable, Sendable {
        var id: Int
        var fileName: String
        var error: String

        enum CodingKeys: String, CodingKey {
            case id
            case fileName = "file_name"
            case error
        }
    }

    /// 批量结果：逐文件执行、单独提交，失败不回滚已成功的。
    struct TrashedBatchResultView: Codable, Hashable, Sendable {
        /// 成功处理的文件数
        var done: Int
        var failed: [API.TrashedBatchFailureView]
        /// 按筛选清理时超出单次上限、尚未处理的文件数
        var remaining: Int

        enum CodingKeys: String, CodingKey {
            case done
            case failed
            case remaining
        }
    }

    /// 回收站里的一个待回收文件（一集 / 一个旧版本）。
    /// 品质字段来自台账行的 ffprobe 探测列；``audio_label`` 由服务端从首条音轨拼
    /// 「编码 声道」（与条目详情页文件区同一读法），前端不再解析音轨数组。
    struct TrashedFileView: Codable, Hashable, Sendable {
        var id: Int
        var fileName: String
        /// 当前物理位置（已移入回收站时是回收站内路径）
        var filePath: String
        /// 移入回收站前的原路径；NULL=原地待回收（移动失败降级），file_path 即原位
        var trashOriginalPath: String?
        /// 原地待回收形态（trash_original_path 为空）
        var keptInPlace: Bool
        var sizeBytes: Int
        var resolution: String?
        var mediaSource: String?
        var hdr: String?
        var videoCodec: String?
        var bitDepth: Int?
        /// 首条音轨的「编码 声道」，如 DTS-HD MA 5.1；未探测为 null
        var audioLabel: String?
        var releaseGroup: String?
        /// 季号；电影=0
        var seasonNumber: Int
        /// 集号；电影=0
        var episodeNumber: Int
        /// 集名（media_episode 表）；电影或未刮到为 null
        var episodeTitle: String?
        var trashedAt: String?
        /// 预计自动清理时间；null=不自动清理
        var purgeAfter: String?
        /// 审计快照 reason：upgrade_replaced / upgrade_refuted / manual …
        var reason: String?
        /// 上次批量清理失败的中文原因；成功或恢复后清掉
        var lastError: String?

        enum CodingKeys: String, CodingKey {
            case id
            case fileName = "file_name"
            case filePath = "file_path"
            case trashOriginalPath = "trash_original_path"
            case keptInPlace = "kept_in_place"
            case sizeBytes = "size_bytes"
            case resolution
            case mediaSource = "media_source"
            case hdr
            case videoCodec = "video_codec"
            case bitDepth = "bit_depth"
            case audioLabel = "audio_label"
            case releaseGroup = "release_group"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case episodeTitle = "episode_title"
            case trashedAt = "trashed_at"
            case purgeAfter = "purge_after"
            case reason
            case lastError = "last_error"
        }
    }

    /// 回收站列表响应：聚合口径 + 本页条目。
    /// ``total_*`` / ``due_within_24h`` / ``kept_in_place`` 按全部筛选（搜索 + 库 +
    /// 原因）计算，与摘要行、「立即清理全部」的作用域是同一份数字；``by_library``
    /// 不受库筛选影响、``by_reason`` 不受原因筛选影响（分面计数，切换胶囊时其他
    /// 胶囊的数字不归零）。
    struct TrashedFilesData: Codable, Hashable, Sendable {
        var totalFiles: Int
        var totalItems: Int
        var totalBytes: Int
        /// 24 小时内将被自动清理的文件数
        var dueWithin24h: Int
        /// 原地待回收（移入回收站失败）的文件数
        var keptInPlace: Int
        var byLibrary: [API.TrashedLibraryCountView]
        var byReason: [API.TrashedReasonCountView]
        var items: [API.TrashedItemView]

        enum CodingKeys: String, CodingKey {
            case totalFiles = "total_files"
            case totalItems = "total_items"
            case totalBytes = "total_bytes"
            case dueWithin24h = "due_within_24h"
            case keptInPlace = "kept_in_place"
            case byLibrary = "by_library"
            case byReason = "by_reason"
            case items
        }
    }

    /// 「立即清理全部」的作用域：与列表接口同一组筛选参数，服务端重新查一遍 id。
    struct TrashedFilter: Codable, Hashable, Sendable {
        var q: String?
        var libraryId: Int?
        var reason: String?

        enum CodingKeys: String, CodingKey {
            case q
            case libraryId = "library_id"
            case reason
        }
    }

    /// 分组所属的媒体条目（片名、年份、海报）。
    struct TrashedItemRefView: Codable, Hashable, Sendable {
        var id: Int
        var title: String
        var year: Int?
        var kind: API.MediaKind
        var posterUrl: String?

        enum CodingKeys: String, CodingKey {
            case id
            case title
            case year
            case kind
            case posterUrl = "poster_url"
        }
    }

    /// 回收站列表的一行：一个条目（电影 / 剧）及其全部待回收文件。
    struct TrashedItemView: Codable, Hashable, Sendable {
        /// 分组键：条目 id；未识别文件按行各自成组（前端 React key）
        var key: String
        var library: API.TrashedLibraryRefView
        /// 未识别的待回收文件为 null，前端以文件名代标题
        var mediaItem: API.TrashedItemRefView?
        /// 涉及的季号（电影为空）
        var seasons: [Int]
        var fileCount: Int
        var totalBytes: Int
        /// 组内最早到期；全组不自动清理时为 null
        var earliestPurgeAfter: String?
        var latestPurgeAfter: String?
        /// 组内按 reason 计数
        var reasons: [String: Int]
        /// 组内 note 一致时的整句；混合时为 null，前端按 reasons 拼计数
        var note: String?
        var latestTrashedAt: String?
        var quality: API.TrashedQualityView
        var files: [API.TrashedFileView]

        enum CodingKeys: String, CodingKey {
            case key
            case library
            case mediaItem = "media_item"
            case seasons
            case fileCount = "file_count"
            case totalBytes = "total_bytes"
            case earliestPurgeAfter = "earliest_purge_after"
            case latestPurgeAfter = "latest_purge_after"
            case reasons
            case note
            case latestTrashedAt = "latest_trashed_at"
            case quality
            case files
        }
    }

    struct TrashedLibraryCountView: Codable, Hashable, Sendable {
        var libraryId: Int
        var name: String
        var count: Int

        enum CodingKeys: String, CodingKey {
            case libraryId = "library_id"
            case name
            case count
        }
    }

    struct TrashedLibraryRefView: Codable, Hashable, Sendable {
        var id: Int
        var name: String

        enum CodingKeys: String, CodingKey {
            case id
            case name
        }
    }

    /// 批量清理：``ids``（所选 / 条目行 / 单个文件）与 ``filter``（全部）二选一。
    struct TrashedPurgePayload: Codable, Hashable, Sendable {
        /// 待清理的文件 id 列表
        var ids: [Int]?
        /// 按筛选清理全部（一次最多 500 个）
        var filter: API.TrashedFilter?

        enum CodingKeys: String, CodingKey {
            case ids
            case filter
        }
    }

    /// 组内品质汇总：``tiers`` 按「分辨率 片源」计数，其余字段去重列表。
    struct TrashedQualityView: Codable, Hashable, Sendable {
        var tiers: [String: Int]
        var tierLabels: [String: String]?
        var hdr: [String]
        var videoCodecs: [String]
        var audioLabels: [String]
        var releaseGroups: [String]

        enum CodingKeys: String, CodingKey {
            case tiers
            case tierLabels = "tier_labels"
            case hdr
            case videoCodecs = "video_codecs"
            case audioLabels = "audio_labels"
            case releaseGroups = "release_groups"
        }
    }

    struct TrashedReasonCountView: Codable, Hashable, Sendable {
        var reason: String
        var count: Int

        enum CodingKeys: String, CodingKey {
            case reason
            case count
        }
    }

    struct TrashedRestorePayload: Codable, Hashable, Sendable {
        /// 待恢复的文件 id 列表
        var ids: [Int]

        enum CodingKeys: String, CodingKey {
            case ids
        }
    }

    /// 进度条缩略图索引。
    /// `ready=false` 表示还在生成（或这部片生成不了）——前端表现为「暂无预览」，
    /// 不影响播放。前端据 `interval_ms` 与格子尺寸算「第 t 秒在哪张图的哪一格」。
    struct TrickplayView: Codable, Hashable, Sendable {
        var ready: Bool
        var intervalMs: Int
        var tileWidth: Int
        var tileHeight: Int
        var columns: Int
        var rows: Int
        var count: Int
        var sheets: [String]

        enum CodingKeys: String, CodingKey {
            case ready
            case intervalMs = "interval_ms"
            case tileWidth = "tile_width"
            case tileHeight = "tile_height"
            case columns
            case rows
            case count
            case sheets
        }
    }

    /// 全站界面样式偏好，按页面分组。新页面的设定加嵌套模型字段即可。
    struct UiPreferencesSetting: Codable, Hashable, Sendable {
        var language: String?
        /// 主题 id，取值见前端 lib/themes.ts 的注册表（silver / netflix）。存纯字符串并放宽校验：未知值由前端 normalizeThemeId 兜底为默认主题，老后端读到新主题 id 也不会整体拒绝（前向兼容）。
        var theme: String
        /// 桌面端（≥768px 视口）的主题 id 覆盖；空 = 跟随 theme。校验口径与 theme 相同（纯字符串、前端兜底未知值），2026-09 起桌面 / 移动端可分别选主题，见前端 lib/ui-prefs.tsx 的 resolveThemeId。
        var themeDesktop: String?
        /// 移动端（<768px 视口）的主题 id 覆盖；空 = 跟随 theme。
        var themeMobile: String?
        /// 侧边栏玻璃面板
        var sidebar: API.SidebarUiPrefs
        /// 全站背景蒙版
        var scrim: API.ScrimUiPrefs
        /// 侧边栏主导航排序
        var nav: API.NavUiPrefs
        /// 媒体库首页的行清单
        var home: API.HomeUiPrefs
        /// 媒体库海报墙的角标（默认全关）
        var posterBadges: API.PosterBadgePrefs?
        /// 刷片与大图预告的个人使用偏好（默认不启用预切小片）
        var reels: API.ReelsUiPrefs?

        enum CodingKeys: String, CodingKey {
            case language
            case theme
            case themeDesktop = "theme_desktop"
            case themeMobile = "theme_mobile"
            case sidebar
            case scrim
            case nav
            case home
            case posterBadges = "poster_badges"
            case reels
        }
    }

    /// 全站界面样式偏好，按页面分组。新页面的设定加嵌套模型字段即可。
    struct UiPreferencesSettingInput: Codable, Hashable, Sendable {
        var language: String?
        /// 主题 id，取值见前端 lib/themes.ts 的注册表（silver / netflix）。存纯字符串并放宽校验：未知值由前端 normalizeThemeId 兜底为默认主题，老后端读到新主题 id 也不会整体拒绝（前向兼容）。
        var theme: String?
        /// 桌面端（≥768px 视口）的主题 id 覆盖；空 = 跟随 theme。校验口径与 theme 相同（纯字符串、前端兜底未知值），2026-09 起桌面 / 移动端可分别选主题，见前端 lib/ui-prefs.tsx 的 resolveThemeId。
        var themeDesktop: String?
        /// 移动端（<768px 视口）的主题 id 覆盖；空 = 跟随 theme。
        var themeMobile: String?
        /// 侧边栏玻璃面板
        var sidebar: API.SidebarUiPrefsInput?
        /// 全站背景蒙版
        var scrim: API.ScrimUiPrefsInput?
        /// 侧边栏主导航排序
        var nav: API.NavUiPrefsInput?
        /// 媒体库首页的行清单
        var home: API.HomeUiPrefsInput?
        /// 媒体库海报墙的角标（默认全关）
        var posterBadges: API.PosterBadgePrefsInput?
        /// 刷片与大图预告的个人使用偏好（默认不启用预切小片）
        var reels: API.ReelsUiPrefsInput?

        enum CodingKeys: String, CodingKey {
            case language
            case theme
            case themeDesktop = "theme_desktop"
            case themeMobile = "theme_mobile"
            case sidebar
            case scrim
            case nav
            case home
            case posterBadges = "poster_badges"
            case reels
        }
    }

    /// 收敛器判不了时留下的一个候选（用户点一下即可认领）。
    struct UnidentifiedCandidateView: Codable, Hashable, Sendable {
        var tmdbId: Int
        var title: String
        var year: Int?
        /// 该候选对应季的集数——同名双版本靠它一眼区分
        var episodeCount: Int?
        /// 本地证据对它的佐证（年份相同/本地 N 集吻合…）
        var reasons: [String]

        enum CodingKeys: String, CodingKey {
            case tmdbId = "tmdb_id"
            case title
            case year
            case episodeCount = "episode_count"
            case reasons
        }
    }

    /// 批量忽略整库的待识别文件（只打忽略标记，绝不动磁盘）。
    struct UnidentifiedClearPayload: Codable, Hashable, Sendable {
        /// 要批量忽略待识别文件的媒体库 id
        var libraryId: Int

        enum CodingKeys: String, CodingKey {
            case libraryId = "library_id"
        }
    }

    /// 待识别清单的一行。
    struct UnidentifiedFileView: Codable, Hashable, Sendable {
        var id: Int
        var libraryId: Int
        var libraryName: String
        var filePath: String
        var sizeBytes: Int
        var seasonNumber: Int
        var episodeNumber: Int
        /// 识别失败原因整句（展开/悬停查看；清单上只显示标签）
        var reason: String?
        /// 失败分类：unparsable / tmdb_unreachable / ambiguous / no_match / kind_mismatch / unit_unresolved
        var code: String?
        var candidates: [API.UnidentifiedCandidateView]

        enum CodingKeys: String, CodingKey {
            case id
            case libraryId = "library_id"
            case libraryName = "library_name"
            case filePath = "file_path"
            case sizeBytes = "size_bytes"
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case reason
            case code
            case candidates
        }
    }

    /// 待识别清单的一组：同一条目目录下的文件聚成一条。
    /// 一部剧几十集全认不出时，逐集列出来会把清单刷爆、也让人无从下手；
    /// 按条目目录聚合后一次认领整组（各文件沿用自己已解析的季集号）。
    struct UnidentifiedGroupView: Codable, Hashable, Sendable {
        /// 分组键：条目目录绝对路径；裸文件用文件自身路径
        var key: String
        /// 展示名：条目目录名（裸文件为文件名）
        var label: String
        var libraryId: Int
        var libraryName: String
        var fileCount: Int
        var totalSizeBytes: Int
        /// 组内共同的识别失败原因整句
        var reason: String?
        /// 组内共同的失败分类（决定标签与配色）
        var code: String?
        /// 组内共同的候选：点一下整组认领
        var candidates: [API.UnidentifiedCandidateView]
        var files: [API.UnidentifiedFileView]

        enum CodingKeys: String, CodingKey {
            case key
            case label
            case libraryId = "library_id"
            case libraryName = "library_name"
            case fileCount = "file_count"
            case totalSizeBytes = "total_size_bytes"
            case reason
            case code
            case candidates
            case files
        }
    }

    /// 媒体库首页「接下来继续」的一张卡片。
    /// 卡片指向的**永远是还没看完的那个单元**——电影是它自己，剧集是从最近播放
    /// 那一集起往后第一个没看完的。看完的作品不出卡，所以这里没有"已看完"态。
    struct UpNextItemView: Codable, Hashable, Sendable {
        var mediaItemId: Int
        var libraryId: Int
        var kind: API.MediaKind
        var title: String
        var year: Int?
        var posterUrl: String?
        /// 海报宽高比（同海报墙 primary_aspect）
        var posterAspect: Double
        var backdropUrl: String?
        var episodeStillUrl: String?
        /// 分集剧照的 TMDB 原图（电视等大屏用）
        var episodeStillOriginalUrl: String?
        /// 片名 Logo（透明底，本地资产优先）
        var logoUrl: String?
        /// 简介：剧集取卡片这一集的（没有则用整部剧的），电影取影片的
        var overview: String?
        /// 类型（如「剧情」「科幻」）
        var genres: [String]?
        var seasonNumber: Int
        var episodeNumber: Int
        var episodeTitle: String?
        var unwatchedAheadCount: Int
        var positionMs: Int
        var durationMs: Int?
        var progressPercent: Int?
        /// 指向的是下一集，而不是上次那一个
        var advanced: Bool
        var lastPlayedAt: String

        enum CodingKeys: String, CodingKey {
            case mediaItemId = "media_item_id"
            case libraryId = "library_id"
            case kind
            case title
            case year
            case posterUrl = "poster_url"
            case posterAspect = "poster_aspect"
            case backdropUrl = "backdrop_url"
            case episodeStillUrl = "episode_still_url"
            case episodeStillOriginalUrl = "episode_still_original_url"
            case logoUrl = "logo_url"
            case overview
            case genres
            case seasonNumber = "season_number"
            case episodeNumber = "episode_number"
            case episodeTitle = "episode_title"
            case unwatchedAheadCount = "unwatched_ahead_count"
            case positionMs = "position_ms"
            case durationMs = "duration_ms"
            case progressPercent = "progress_percent"
            case advanced
            case lastPlayedAt = "last_played_at"
        }
    }

    /// 「接下来继续」横排的数据载荷。
    struct UpNextView: Codable, Hashable, Sendable {
        var items: [API.UpNextItemView]

        enum CodingKeys: String, CodingKey {
            case items
        }
    }

    /// 修改个人信息（当前只有昵称；登录用户名不可改）。
    struct UpdateProfileRequest: Codable, Hashable, Sendable {
        /// 展示昵称
        var nickname: String

        enum CodingKeys: String, CodingKey {
            case nickname
        }
    }

    struct VideoPlanView: Codable, Hashable, Sendable {
        var action: String
        var codec: String?
        var height: Int?
        var toneMap: Bool
        var bitrateCapBps: Int?
        var burnSubtitle: String?

        enum CodingKeys: String, CodingKey {
            case action
            case codec
            case height
            case toneMap = "tone_map"
            case bitrateCapBps = "bitrate_cap_bps"
            case burnSubtitle = "burn_subtitle"
        }
    }

    /// 前端 ``MediaCapabilities.decodingInfo()`` 的一项视频探测结果。
    struct VideoSupportIn: Codable, Hashable, Sendable {
        var codec: String
        var maxHeight: Int?
        var smooth: Bool?
        var powerEfficient: Bool?

        enum CodingKeys: String, CodingKey {
            case codec
            case maxHeight = "max_height"
            case smooth
            case powerEfficient = "power_efficient"
        }
    }

}
