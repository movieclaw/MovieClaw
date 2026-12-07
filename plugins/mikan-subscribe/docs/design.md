# Mikan 追番订阅插件（`mikan-subscribe`）设计方案

> 状态：待评审（仅设计规划，尚未编写实现代码）  
> 目标宿主：MovieClaw（MC）插件体系（`sdk = "^1.0"`）  
> 调研与接口实测时间：2026-12-07

---

## 1. 宿主机制与已有插件调研结论

在动手设计前，先基于 MovieClaw 源码及现有插件（`pan-deliver` 0.1.18、`av-subscribe` 0.13.10）核实了所有硬约束与可复用能力：

### 1.1 MovieClaw 插件机制与约束

| 维度 | 源码核实结论 | 对本插件的设计约束 |
|---|---|---|
| **打包与热插拔** | 目录包含 `movieclaw-plugin.toml` + Python 入口 + 可选 `web/`，由 `mclaw plugin pack` 打包为 `.mcplugin`（zip，压缩 ≤ 50 MB / 解包 ≤ 200 MB / ≤ 5000 文件，拒绝软链接）；装/升/回滚/卸均无需重启（`src/movieclaw_api/plugins/packages.py`） | 按标准 `.mcplugin` 插件包形态设计，纯 Python 实现，优先复用宿主自带库（`httpx`、`pydantic`、`fastapi`、`parsel` 等） |
| **运行模式与站点适配器约束** | 宿主进程外代理（`src/movieclaw_api/services/plugin_runtime.py:752-847`）支持 `job-handlers`、`scheduled-tasks`、`im-channels`、`drive-backends`、`downloader-adapters`、`ingest-steps`、`site-data-packs`，**不支持 `site-classes`**（无法跨进程传输 `BaseSite` 子类），因此注册站点适配器必须 `runtime = "inline"` | **本插件不注册为 PT 站点适配器**，而是做成自包含的追番订阅引擎，所有依赖契约均在默认沙箱 `runtime = "process"` 下可用，无需申请 `--allow-inline` 高危授权 |
| **任务并发小差异** | `plugin_runtime.py:772` 在 `process` 模式下暂未将 `RegisteredJobHandler.max_parallel` 透传给宿主调度器 | 插件内对 115 写操作与投递流程使用进程内 `asyncio.Semaphore(1)` 串行保护，防止多集并发触发 115 风控或目录竞态 |
| **跨插件调用限制** | `src/movieclaw_api/services/host_ops.py:62-95` 加载的是构建期基线 OpenAPI 目录，**插件 A 挂载的路由不会进入 `HOST_OPS`**，插件 B 无法通过宿主操作调用插件 A（见插件开发文档 `composition.md` §4） | 不能把 `pan-deliver` 当作运行时 RPC 下游直接调用（详见第 4.1 节分析） |
| **插件数据存储上限** | `src/movieclaw_api/services/plugin_data.py:27` 硬性限制单值 `MAX_VALUE_BYTES = 64 * 1024`（按 `json.dumps(value, ensure_ascii=False)` UTF-8 字节计算），支持 `scope`（`global` 或 `<entity>:<id>`）与 `secret=True` | 严禁把所有订阅或处理历史塞进单个 key；需按 `scope` 拆分 + 借鉴 `av-subscribe/avsub/history.py` 做 40 KB 预算分片 |
| **媒体库与刮削口径** | 剧集标准命名（`src/movieclaw_api/services/library/naming.py`）：`{title} ({year})/Season {season:02d}/{title} ({year}) - S{season:02d}E{episode:02d}.{ext}`；条目根目录放 `tvshow.nfo`（含 `<tmdbid>` 与 `<uniqueid type="tmdb" default="true">`）和 `poster.jpg`（`nfo.py`、`nfo_absorb.py`） | 追番落库严格对齐该层级，确保宿主扫描零歧义刮削 |
| **宿主定向云盘扫描** | `library.scan.start`（`src/movieclaw_api/api/routes/libraries.py:1807`）原生支持请求体 `cloud_paths: ["<挂载路径>/<番剧目录>"]`，仅扫描该网盘子树 | 每集落地后只扫对应番剧目录，避免频繁全库遍历 115 消耗接口配额 |
| **宿主内置 TMDB 查询** | 宿主已开放 `search.titles` 与 `discover.get-title-details`（`src/movieclaw_api/api/routes/discover.py:230,266`） | 插件可直接经 `HOST_OPS` 复用宿主 TMDB 检索与剧集详情，**用户无需额外配置 TMDB API Key** |

### 1.2 现有插件骨架参考

- **`pan-deliver`（0.1.18）**：验证了完整的 115 协议层（`pan115.py`、`crypto115.py`）、库外暂存区隔离（`_pan-deliver-staging/<job_id>/`）、单文件种子包装上提、推广文件归档隔离、海报合法性校验（`cover.py`）、`tvshow.nfo` 写入、以及通过 `library.list` 校验目标 CID 是否落在合法的 `tv` 库范围内再触发 `library.scan.start`。
  - **局限**：`pan-deliver` 面向「整部电影/整季包一次性新建目录」，目标同名目录已存在时直接报错 `DIRECTORY_CONFLICT`，且不改视频文件名，也不支持向已有剧集/季目录追加新集。
- **`av-subscribe`（0.13.10）**：验证了旁路订阅引擎的完整骨架——`SCHEDULED_TASKS` 定时轮询、`asyncio.Lock` 防重入、`PLUGIN_EVENTS` + `[[notifications]]` 通知推送、`HistoryStore` 40 KB 分片存储（写变化分片 → 原子更新 `meta` → 清理多余分片）、以及配套的 `web/` 单页管理界面与 `/api/v1/plugins/<id>/...` 路由模式。

### 1.3 与 MovieClaw 宿主自带订阅的职责边界与防冲突机制（源码核实）

经逐一检查 `src/movieclaw_api/services/subscription/`、`src/movieclaw_tracker/sites/configs/` 与 `src/movieclaw_api/services/library/nfo.py`，核实结果如下：

1. **宿主自带订阅目前覆盖的能力**：
   - 宿主内置订阅以 **TMDB 媒体条目**为中心，按选定季生成 `WantedItem` 缺集工单，由 `wanted_search.py` 通过内置的 26 个 **PT 站点**（M-Team、HDSky、CHDBits 等）搜种并投递给本地下载器（qBittorrent / Transmission），下载后经监听导入/整理入库并写盘。
   - **源码中完全没有 Mikan（蜜柑计划）支持**，也不支持按动漫字幕组（`subgroupid`）订阅公开 BT RSS、分割季负偏移（`episode_offset`）、或直接 115 离线追更。
   - **关键互补机制**（`wanted_fulfillment.py:1-18`）：宿主订阅工单的关闭完全由**媒体库真实库存**推导（`close_fulfilled_wanted`）。只要本插件把新集规范落入**同一部番的已有目录**并触发定向扫描，宿主扫描识别入账后会自动把宿主订阅中对应集数的开放工单标记为 `IMPORTED`，宿主不会再重复去 PT 站下载同一集。
2. **职责边界（「宿主能做的绝不重做」）**：
   - **归宿主负责**：媒体条目建档、TMDB 全量刮削与元数据维护、用户手改 NFO / 封面保护（`nfo_fingerprint`）、PT 站点追更、播放进度与全库管理。
   - **归 `mikan-subscribe` 负责**：只补宿主没有的动漫追番缺口——Mikan 搜番/字幕组 RSS 订阅、番剧标题集号解析与分割季偏移归一化、v1/v2 修正版优选、115 离线暂存整形与标准 `SxxEyy` 落位。
3. **代码级防冲突五道闸**：
   - **不重复建档**：投递前调宿主 `library.items.list` + `library.items.get`，按 `tmdb_id`（优先）或规范番名+年份匹配库内已有条目；若已存在，直接解析该条目在 115 上既有的番剧目录与季目录路径并复用，**绝不另建平行目录**。
   - **不与宿主抢写 NFO / 海报**：若宿主库内已存在该番条目，元数据与侧车全权交回宿主，本插件**完全不写、不覆盖** `tvshow.nfo` 与 `poster.jpg`；仅当该番为库内尚不存在的全新条目、且目录里还没有任何 `tvshow.nfo`/`movie.nfo`/`poster.*`/`folder.*` 时，才补写一份最小身份 NFO 与海报。
   - **三道防线杜绝同集重复投递**：① 插件自身 `eps:s<NN>` 水位与 `seen_btih`；② 提交 115 离线前查询宿主 `library.items.get` 在位文件列表，库里已有该集（且非本插件 `v2` 升级）直接跳过；③ 提交 115 离线前检查目标 115 季目录，已存在同集 `SxxEyy` 视频同样直接跳过，零离线浪费。
   - **绝不触发全库扫描、不叠加在途扫描**：只调用 `library.scan.start` 的 `cloud_paths` 定向扫描单番目录（彻底移除全库扫描回退）；触发前先查目标库 `scanning` / `organizing` 状态，若宿主正在扫描则短暂等待，仍忙或遇 409 则本轮跳过，绝不与宿主扫描叠在一起。
   - **零侵入宿主订阅表**：只申请只读库查询（`library.items.list`、`library.items.get`），不读写宿主 `subscriptions.*` 数据。

---

## 2. Mikan（蜜柑计划）接口实测结果

以下结论均于 **2026-12-07** 通过实际 HTTP 请求验证，非凭印象推断：

### 2.1 可用端点与形态

| 能力 | 实测端点 | 返回格式 | 鉴权方式 | 实测结论 |
|---|---|---|---|---|
| 最新更新列表 | `GET /RSS/Classic` | RSS 2.0 XML | 无 | 200 正常返回最新条目 |
| 关键词搜种子 | `GET /RSS/Search?searchstr=<kw>` | RSS 2.0 XML | 无 | 200 正常返回匹配种子（含单集与合集） |
| 单番 / 单字幕组 RSS | `GET /RSS/Bangumi?bangumiId=<id>&subgroupid=<gid>` | RSS 2.0 XML | 无 | 200 正常返回；不带 `subgroupid` 返回全字幕组，带 `subgroupid` 精确过滤该字幕组（实测 `4101` 返回 44 条） |
| 个人聚合追番 RSS | `GET /RSS/MyBangumi?token=<token>` | RSS 2.0 XML | URL `token` | **大坑**：缺失或无效 token 同样返回 **HTTP 200 + 空 `<channel>`（0 条目）**，不会返回 401/403 |
| 番剧搜索页 | `GET /Home/Search?searchstr=<kw>` | HTML | 无 | 200 正常返回番剧卡片（含 `/Home/Bangumi/<id>` 与番名，如搜「葬送」返回 `3141` 第一季、`3821` 第二季） |
| 番剧详情页 | `GET /Home/Bangumi/<id>` | HTML | 无 | 200 正常返回：番剧标题、**Bangumi.tv 链接（`https://bgm.tv/subject/<sid>`）**、海报图片、所有字幕组名称与 `subgroupid` 及对应 RSS 链接 |
| 单集详情页 | `GET /Home/Episode/<40位hex>` | HTML | 无 | 包含完整磁力链接、`bangumiId`、`subgroupid`；**正常轮询不需要抓取此页** |
| 季度表 / 展开集数 | `GET /Home/BangumiCoverFlowByDayOfWeek`、`GET /Home/ExpandEpisodeTable` | HTML 片段 | 无 | 均返回 HTML，**Mikan 无官方 JSON API** |

### 2.2 RSS `<item>` 字段实测与关键发现

实测真实条目（`bangumiId=4101`）：

```xml
<item>
  <guid isPermaLink="false">[Skymoon-Raws] 夜樱家大作战 / Yozakurasan Chi no Daisakusen - 48 [ViuTV][WEB-DL][CHT][1080p][AVC AAC]</guid>
  <link>https://mikanani.me/Home/Episode/6d636cd870b6ebab4716ce71b386ec082bfef044</link>
  <title>[Skymoon-Raws] 夜樱家大作战 / Yozakurasan Chi no Daisakusen - 48 [ViuTV][WEB-DL][CHT][1080p][AVC AAC]</title>
  <description>[Skymoon-Raws] 夜樱家大作战 / Yozakurasan Chi no Daisakusen - 48 [ViuTV][WEB-DL][CHT][1080p][AVC AAC][322.5MB]</description>
  <torrent xmlns="https://mikanani.me/0.1/">
    <link>https://mikanani.me/Home/Episode/6d636cd870b6ebab4716ce71b386ec082bfef044</link>
    <contentLength>338165760</contentLength>
    <pubDate>2026-12-07T07:24:00</pubDate>
  </torrent>
  <enclosure type="application/x-bittorrent" length="338165760"
             url="https://mikanani.me/Download/20261207/6d636cd870b6ebab4716ce71b386ec082bfef044.torrent" />
</item>
```

三条关键实测结论：
1. **免抓详情页直出磁力**：`<link>` 与 `<enclosure url>` 中的 40 位十六进制字符串（如 `6d636cd870b6ebab4716ce71b386ec082bfef044`）经与 `/Home/Episode/<hash>` 页面比对，**就是准确的 BitTorrent v1 InfoHash（BTIH）**。仅靠 RSS 即可直接合成 `magnet:?xt=urn:btih:<hash>`，无需每集额外请求 HTML，极大降低被风控概率。
2. **`pubDate` 不在标准位置**：`<pubDate>` 位于自定义命名空间 `<torrent xmlns="https://mikanani.me/0.1/"><pubDate>` 下，为北京时间 ISO-8601 字符串且无时区后缀；必须用 `xml.etree.ElementTree` 显式读取该命名空间节点，不能假设标准 RSS `<item><pubDate>` 存在。
3. **域名与反爬现状**：主域名 `mikanani.me` 与备用域名 `mikanime.tv` 均托管于 Cloudflare（`Server: cloudflare`, `cf-cache-status: DYNAMIC`），当前常规 HTTP GET 均可直接返回 200 无 JS 质询，但后续随时可能收紧，必须内置主备域名切换、串行限速与代理支持。

---

## 3. 开源项目参考与踩坑总结

调研了动漫自动化追番领域的代表性开源实现与 Mikan 封装库：

| 项目 | 来源链接 | 核心订阅模型 | 值得借鉴的设计 | 踩过的典型坑 |
|---|---|---|---|---|
| **AutoBangumi** | [EstrellaXD/Auto_Bangumi](https://github.com/EstrellaXD/Auto_Bangumi)<br>文档：[autobangumi.org](https://www.autobangumi.org/) | 以 Mikan `MyBangumi?token=` 聚合 RSS 为主入口，自动解析并拆分出 `Bangumi` 实体（`official_title`、`year`、`season`、`group_name`、`episode_offset`、`season_offset`、`filter`、`rss_link`、`needs_review`） | 1. 用 `needs_review` 标记异常番剧而非硬猜；<br>2. 默认用 `720,\d+-\d+` 过滤低清与合集；<br>3. 支持正/负 `episode_offset` 修正分割季 | 1. **聚合 RSS 强依赖标题解析**：分割季/半年番经常出现 RSS 写 `S02E01` 或绝对集号 `48`（如本次实测的《夜樱家的大作战》），但 TMDB 记为另一季或不同起始集，全自动猜测极易刮错；<br>2. **合集（Batch）种子**混入单集 RSS 会导致重命名失败 |
| **ANI-RSS** | [wushuo894/ani-rss](https://github.com/wushuo894/ani-rss)<br>文档：[docs.wushuo.top](https://docs.wushuo.top/) | 以**单番剧 + 主字幕组 RSS + 备用 RSS**（`Ani.java`：`url`、`standbyRssList`、`subgroup`、`season`、`offset`、`match`、`exclude`、`jpTitle`）为核心模型 | 1. 单番按 `bangumiId + subgroupid` 订阅最稳定，天然免去从杂乱聚合流中反推归属番剧；<br>2. 结合 Bangumi.tv 标题/起始集数辅助对齐 `offset`；<br>3. 支持主/备字幕组切换与正则排除 | 1. 单一字幕组偶发弃坑或晚更，缺乏备源会断更；<br>2. 同一字幕组同时发简/繁/双语或多画质版本时，若无默认收敛关键词会重复下载同集 |
| **mikan_flutter** | [iota9star/mikan_flutter](https://github.com/iota9star/mikan_flutter) | 第三方 Mikan 客户端，直接解析 Mikan HTML 页面与 RSS | 证实了 Mikan 长期无官方 JSON API，网页结构（`/Home/Search`、`/Home/Bangumi/<id>`）多年保持稳定，解析点集中在少数 DOM 属性 | HTML 改版风险高于 RSS，因此**日常轮询必须只依赖 RSS**，HTML 解析只用于「用户手动添加订阅时的一次性搜索与元数据预填」 |
| **rss (patch-mikan)** | [RinChanNOWWW/rss](https://github.com/RinChanNOWWW/rss) | 带 Mikan 补丁的 RSS 解析库 | 明确指出标准 RSS 解析器会丢弃 Mikan 的 `<torrent xmlns="https://mikanani.me/0.1/">` 扩展节点 | 若忽略 `<torrent>` 节点，会丢失发布时间与文件大小，无法按体积做异常过滤或时间排序 |
| **Bangumi.tv API & anime-lists** | [api.bgm.tv](https://bangumi.github.io/api/)<br>[Fribb/anime-lists](https://github.com/Fribb/anime-lists) | Bangumi.tv 公开 v0 API（实测 `GET /v0/subjects/664389` 免鉴权 200 返回日文名、中文名、首播日、总集数、封面） | Mikan 番剧页直接带有 `bgm.tv/subject/<id>`，可借此拿准确日文原名/首播日再去查宿主 TMDB，大幅提高中/日译名差异番剧的 TMDB 命中率 | 不能直接拿 Bangumi.tv 的单季条目当作 TMDB 的季号（Bangumi 每部分割季是独立 subject，而 TMDB 常合在同一剧集下） |

---

## 4. 插件总体设计方案

### 4.1 插件定位、边界与和 `pan-deliver` 的关系

- **插件 ID 与形态**：`mikan-subscribe`（标题：`蜜柑追番`），`runtime = "process"`，带独立侧边栏插件网页（`web/`），作为 MovieClaw 的**旁路追番订阅引擎**。
- **职责边界**：完整覆盖 **「Mikan 订阅管理 → RSS 定时轮询与过滤 → 集数解析与去重 → 115 离线投递与按季/集重命名整形 → 写入/补齐 `tvshow.nfo` 与海报 → 定向触发宿主媒体库扫描」**。
- **为什么不直接运行时调用 `pan-deliver`，而是代码层复用其 115 协议层并独立完成「追番增量落库」？**
  1. **宿主机制限制**：`HOST_OPS` 不包含其他插件的路由，`mikan-subscribe` 无法直接调用 `plugins.pan-deliver.deliveries.create`。
  2. **核心语义冲突**：`pan-deliver` 面向「电影/整季包一次性新建独立目录」，目录已存在即拒绝（`DIRECTORY_CONFLICT`），且保留原始文件名。而追番的核心是**每周往同一个 `{番名} ({年份})/Season {NN}/` 目录持续追加单集**，并且**必须将字幕组杂乱文件名整形为标准 `SxxEyy`**（连带外挂字幕同步改名），才能让宿主扫描器与下游播放器稳定刮削。
  3. **合理复用策略**：
     - 直接复用 `pan-deliver` 中经过生产验证的底层模块：`crypto115.py`、`pan115.py`（补齐 `rename_files` 方法，调用 `https://webapi.115.com/files/batch_rename`）、`cover.py`（海报尺寸/格式校验）、以及「库外暂存区整形 → 广告文件隔离 → 成品原子移入」的安全落库范式。
     - 未来若宿主开放插件间服务调用且 `pan-deliver` 支持「同名剧集目录追加 + 单集重命名」，可再将投递器抽象为可插拔后端，当前无需互相阻塞。

### 4.2 订阅数据模型与 64 KB 分片存储方案

#### 核心实体设计

以**「单部番剧的一条追番规则」**（`Subscription`）为核心实体（MVP 支持「站内搜番选字幕组」与「直接贴单番 RSS」两种创建入口；Phase 2 叠加 `MyBangumi` 聚合同步）：

```json
{
  "id": "sub_4101_370",
  "enabled": true,
  "completed": false,
  "mikan_bangumi_id": "4101",
  "subgroup_id": "370",
  "subgroup_name": "LoliHouse",
  "rss_url": "https://mikanani.me/RSS/Bangumi?bangumiId=4101&subgroupid=370",

  "title": "夜樱家的大作战",
  "year": 2024,
  "tmdb_id": 227004,
  "bgm_id": 664389,
  "poster_url": "https://image.tmdb.org/t/p/original/...",

  "season": 2,
  "start_episode": 1,
  "episode_offset": -27,
  "include_keywords": ["简日", "1080p"],
  "exclude_keywords": ["720p", "CHT", "繁日"],
  "exclude_batch": true,

  "target_dir_id": "",
  "library_id": null,
  "created_at": 1796600000,
  "updated_at": 1796600000
}
```

字段说明：
- `season`（默认 `1`）：对应落库目录 `Season {season:02d}` 与文件名 `S{season:02d}`，以 **TMDB 季号**为准。
- `episode_offset`（默认 `0`，允许正负数）：`目标集号 = RSS 原始集号 + episode_offset`。例如《夜樱家的大作战》RSS 标题给绝对集号 `48`，TMDB 第二季第 21 集，则 `episode_offset = -27`。
- `start_episode`（默认 `1`）：起始追更集号（按目标集号计），低于此集数的历史条目直接跳过，避免中途追番把前 20 集全拖一遍（若用户想补全前面集数，设 `start_episode = 1` 即可）。
- `include_keywords` / `exclude_keywords`：单番级包含/排除关键词（与全局默认排除叠加；英文短词如 `CHT`/`720p`/`HEVC` 按词边界匹配，中文按子串匹配）。
- `exclude_batch`（默认 `true`）：自动跳过合集种子（匹配 `\d{1,3}\s*[-~～]\s*\d{1,3}`、`合集`、`全集`、`Batch`、`Complete`）。
- `target_dir_id` / `library_id`：单番可留空，默认继承插件全局设置。

#### 64 KB 限制下的分片与作用域存储设计

充分利用 `PLUGIN_DATA` 的 `scope` 机制与 `HistoryStore` 字节预算分片，确保**任何单个键值永久控制在 40 KB 以内**（距宿主 64 KB 硬上限留出 24 KB 安全余量）：

| `scope` | `key` | 内容与估算体积 | 增长边界控制 |
|---|---|---|---|
| `global` | `subs:index` | 订阅 ID 列表与轻量摘要（`id`, `title`, `season`, `subgroup_name`, `enabled`, `max_episode`）；100 部番 ≈ 8 KB | 仅存摘要，不存规则细节和剧集明细 |
| `global` | `state:last_run` | 最近一轮轮询统计（时间、新增集数、失败数、最近错误摘要）；< 2 KB | 覆盖写 |
| `sub:<sub_id>` | `config` | 单部番剧的完整 `Subscription` 规则；≈ 1 KB | 固定大小 |
| `sub:<sub_id>` | `eps:s<NN>` | 该番第 `NN` 季的已投递集数水位表：`{ "01": {btih, raw_ep, file_name, status, job_id, at, revision}, ... }`；单季 24~50 集 ≈ 6~12 KB | **按季分 key**；即便百集长番也不会撞 64 KB |
| `sub:<sub_id>` | `seen_btih` | 最近处理/跳过/失败的 BTIH 环形队列（含状态与重试次数）；上限保留 200 条 ≈ 14 KB | FIFO 截断，超 200 条淘汰最旧跳过记录（已成功集数以 `eps:s<NN>` 为准） |
| `global` | `history:meta` + `history:<i>` | 全局入库与失败流水日志，直接沿用 `av-subscribe/avsub/history.py` 的 40 KB 字节预算分片器（UTF-8 / ASCII 转义取大值、只写变更片、`meta` 最后写原子生效、进程内 `asyncio.Lock` 串行） | 按条数上限（如保留最近 1000 条）自动滚动裁剪，避免无界膨胀 |

### 4.3 拉取策略、增量判定与去重防错

#### 轮询与抓取策略
1. **调度周期**：通过 `SCHEDULED_TASKS` 注册任务 `mikan-subscribe.poll`，默认 **每 30 分钟** 执行一次（用户可在 MC「设置 → 定时任务」自由调整周期或暂停）。定时任务与网页「立即检查」按钮共用一把 `asyncio.Lock`，防止重入并发。
2. **温和请求与反风控**：单轮内按订阅**串行**请求 Mikan RSS，每条 RSS 间隔 1~2 秒随机抖动；按 RSS URL 缓存 `ETag` / `Last-Modified` 发送条件请求（304 直接跳过解析），且只请求 `enabled=True, completed=False` 的订阅。
3. **健康降级**：连续 3 轮全站 RSS 请求失败时，记录告警状态并推送通知；单条订阅失败不影响其余订阅继续轮询。

#### 标题解析与三级增量过滤
每条 RSS `<item>` 按顺序过以下漏斗（纯函数实现，便于单测全覆盖）：
1. **BTIH 去重**：从 `<link>` / `<enclosure url>` 提取 40 位 hex `btih`。若已在 `seen_btih` 中标为 `delivered` / `in_progress` / `permanent_failed`，直接跳过。
2. **合集与关键词过滤**：
   - `exclude_batch=True` 时命中合集特征直接跳过；
   - 命中全局或单番 `exclude_keywords` 跳过；
   - 配置了 `include_keywords` 时，必须全部命中（或支持 `|` 分隔的多选一，如 `简日|CHS`）才放行。
3. **集数解析与水位判定**：
   - 使用规则解析器提取 `raw_ep`（浮点/整数，如 `01`、`12`、`48`、`03v2` → `ep=3, rev=2`；支持 ` - 01 `、`[01]`、`【01】`、`S01E01`、`EP01`、`第01话/集` 等常见字幕组风格）。
   - **宁漏勿错**：无法唯一确定集数、或是 `.5` 总集篇 / `SP` / `OVA` / `PV` / `NCOP` 时，默认跳过并在流水里标 `skipped_unparsed`（供用户在网页查看并调整规则，绝不盲投污染媒体库）。
   - 计算 `target_ep = raw_ep + episode_offset`：
     - 若 `target_ep < start_episode` 或 `target_ep <= 0`：跳过；
     - 查 `eps:s<NN>`：若该 `target_ep` 已有 `status == "delivered"`，MVP 阶段直接跳过防止同集重复投递（Phase 2 再支持 `rev > old_rev` 的 `v2` 自动替换与洗版）。

#### 失败重试与告警
- **持久化 Job**：通过过滤的每一集创建一个后台任务 `mikan-subscribe:deliver`，`dedupe_key = f"{sub_id}:s{season:02d}e{target_ep:02d}:{btih}"`，在 MC「任务中心」全程可见可取消，重启后可按检查点续跑。
- **失败分类处理**：
  - **可恢复瞬态错误**（115 限流、网络超时、宿主扫描返回 409 库忙）：抛 `JobRetry` 退避重试（30s → 60s → 120s，上限 5 次）。
  - **离线超时 / 离线失败**（等待 30 分钟仍未落地或 115 返回任务失败）：将 `btih` 记为 `retry_pending`（跨轮最多再尝试 2 次，间隔 ≥ 2 小时，避免冷门死种无限循环）；达到上限后标为 `failed` 并触发 `mikan-subscribe.delivery-failed` 管理员通知。
  - **115 登录态失效（`AUTH_EXPIRED`）**：立即中止本轮剩余投递并触发管理员告警，避免持续用失效 Cookie 撞风控。

### 4.4 落地组织、命名整形、元数据与扫描衔接

#### 目标目录与文件命名（与宿主 `naming.py` 100% 对齐）

```text
<115 番剧库挂载目录>/
  └── 葬送的芙莉莲 (2023)/                 # {title} ({year})（若无年份则 {title}）
        ├── tvshow.nfo                      # 仅首次建目录或缺失时写入，含 <tmdbid>
        ├── poster.jpg                      # 仅首次建目录或缺失时写入
        └── Season 01/                      # Season {season:02d}
              ├── 葬送的芙莉莲 (2023) - S01E01.mkv
              ├── 葬送的芙莉莲 (2023) - S01E01.zh-Hans.ass   # 若种子含外挂字幕，同步改名
              └── 葬送的芙莉莲 (2023) - S01E02.mkv
```

#### 元数据源分工（TMDB 主导 + Bangumi.tv 辅助）

| 元数据项 | 首选来源 | 兜底来源 | 说明 |
|---|---|---|---|
| **规范番名、首播年份、`tmdb_id`** | **TMDB**（通过宿主 `search.titles` + `discover.get-title-details`） | Bangumi.tv 标题 + 年份（不写 `<tmdbid>`） | 宿主所有剧集刮削、分集简介与播放进度均绑定 TMDB，以 TMDB 为唯一入库权威，且免配 API Key |
| **日文原名 / 分割季辅助识别** | **Bangumi.tv**（`https://api.bgm.tv/v0/subjects/{bgm_id}`，ID 直接取自 Mikan 番剧页链接） | Mikan 页面标题 | 很多新番中译名差异大，先从 Bangumi 拿日文原名与开播日期再去搜宿主 TMDB，匹配准确率远高于直接搜 Mikan 标题 |
| **海报 `poster.jpg`** | TMDB 主海报（宿主详情返回） | Bangumi.tv 封面 → Mikan 封面 | 经 `cover.py` 校验有效图片（短边 ≥ 120px）后上传 |

> 不引入 AniList：TMDB + Bangumi.tv 已完整覆盖中日文动漫元数据，引入第三个外部源只会增加维护面而无实质增益。

#### 单集原子落库流程（复用 `pan-deliver` 的暂存隔离思想）

1. **前置校验**：调宿主 `library.list` 校验 `target_dir_id` 落在合法 `tv` 媒体库挂载路径下，且 115 根目录与 `_mikan-subscribe-staging/` 未被宿主纳管（防止提前暴露未整形文件）。
2. **库外离线**：在 `_mikan-subscribe-staging/<job_id>/` 提交 `magnet:?xt=urn:btih:<hash>`，轮询 115 离线状态直至任务完成且暂存目录出现完整视频文件（体积 > 0，等待上限 30 分钟）。
3. **暂存区整形与重命名**：
   - 上提单层包装目录，将命中推广词的视频移至 `_mikan-subscribe-ads/`；
   - 识别主视频文件（单集种子取最大非推广视频文件；若发现包含多集正片视频则中止并报错提示，防止误把合集塞成单集）；
   - 识别同目录/字幕子目录内匹配的外挂字幕（`.ass`/`.srt`/`.ssa`），按原语言后缀（如 `.sc`/`.chs` → `.zh-Hans`，`.tc`/`.cht` → `.zh-Hant`）保留标记；
   - 在暂存区内调用 115 `files/batch_rename` 将视频及配套字幕改名为 `{title} ({year}) - S{season:02d}E{episode:02d}{lang_suffix}{ext}`。
4. **目标目录准备与原子移入**：
   - 在 115 目标父目录下 `ensure_dir` 创建或复用 `{title} ({year})`；
   - **仅当缺失时**写入 `tvshow.nfo`（含 `<title>`、`<year>`、`<tmdbid>`、`<uniqueid type="tmdb" default="true">`）与 `poster.jpg`（绝不覆盖用户手动修过或宿主已完善的侧车）；
   - `ensure_dir` 创建或复用 `Season {season:02d}`；
   - 检查 `Season {season:02d}` 内是否已有同名目标集文件（存在且非洗版模式则停止防覆盖）；
   - 一次 `move_files` 将已改好名的视频与字幕移入 `Season {season:02d}`，确认落位后清理空的暂存容器。
5. **定向触发宿主扫描**：
   - 更新 `eps:s<NN>` 水位与 `history`；
   - 延迟 10 秒后调用 `library.scan.start`，优先传入 `body: {"cloud_paths": ["<库挂载显示路径>/<番名 (年份)>"]}` 仅扫描该番目录；若返回 `409`（库忙）则 `JobRetry` 退避重试，避免影响正在进行的扫描。

### 4.5 设置项清单与权限清单

#### 插件设置项（严格克制，共 7 项，面向普通用户，无调试项）

| 字段 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `enabled` | `bool` | `true` | 启用蜜柑追番 |
| `cookie_115` | `SecretStr` | `""` | 115 网盘 Cookie（含 `UID`/`CID`/`SEID`/`KID`） |
| `target_directory_id` | `str` | `""` | 番剧存放的 115 目录 CID（须属于某个剧集库） |
| `library_id` | `int \| None` | `null` | 目标剧集库 ID（留空自动按目录匹配，仅多库冲突时需填） |
| `mikan_domain` | `Literal["mikanime.tv", "mikanani.me"]` | `"mikanime.tv"` | 蜜柑计划域名（默认镜像开箱可用；主站不可达时自动回退镜像） |
| `bgm_api_base` | `str` | `"https://api.bgm.tv"` | Bangumi API 地址（可填自建反代；留空跳过 Bangumi，超时 8s 快速降级走宿主 TMDB） |
| `default_exclude` | `str`（多行） | `720p\nCHT\nBIG5\n繁日\n繁体\n合集` | 全局默认排除关键词，每行一个 |
| `proxy` | `str` | `""` | 访问蜜柑/Bangumi 用的代理地址（留空走宿主默认网络出口） |

> **克制原则说明**：
> - 轮询频率不在插件设置里重复造轮子，直接复用 MovieClaw 原生的「设置 → 定时任务」调整；
> - 暂存目录名、扫描延迟（10 秒）、离线超时（30 分钟）、重试次数、分片大小均为内部合理默认值，不向用户暴露专业参数；
> - 正式插件**不内置一次性诊断页或调试接口**，日常可观测性通过「订阅列表状态 + 入库流水 + 宿主任务中心 + 失败通知」完成。

#### 插件清单与最小权限

```toml
[plugin]
id = "mikan-subscribe"
title = "蜜柑追番"
version = "0.1.0"
entry = "mikan_subscribe"
runtime = "process"
sdk = "^1.0"
description = "订阅蜜柑计划（Mikan）番剧 RSS，自动离线至 115 网盘、按季集规范命名并触发媒体库入库。"

[requires]
"host-ops" = "^1.0"
"plugin-data" = "^1.0"
"plugin-routes" = "^1.0"
"plugin-events" = "^1.0"
"scheduled-tasks" = "^1.0"
"plugin-jobs" = "^1.0"
"job-handlers" = "^1.3"

[permissions]
operations = [
  "library.list",
  "library.items.list",
  "library.items.get",
  "library.scan.start",
  "search.titles",
  "discover.get-title-details",
]
network = true

[[events]]
name = "mikan-subscribe.episode-landed"
title = "番剧新集已入库"

[[events]]
name = "mikan-subscribe.delivery-failed"
title = "番剧投递失败"

[[notifications]]
event = "mikan-subscribe.episode-landed"
title = "《{title}》第 {episode} 集已入库"
body = "S{season_pad}E{episode_pad}（{subgroup}）已落库并触发扫描"
audience = "admins"
level = "passive"
default = true
open = "plugin"

[[notifications]]
event = "mikan-subscribe.delivery-failed"
title = "《{title}》投递失败"
body = "{reason}"
audience = "admins"
level = "active"
default = true
open = "plugin"
```

---

## 5. 分阶段实施计划

### Phase 1：最小可跑通闭环（MVP）
目标：从「添加一部在播新番」到「每周自动落地 115 并被 MovieClaw 正确刮削播放」全链路打通。
- **插件骨架与存储**：`runtime = "process"` 清单、7 项克制配置、`sub:<id>` 作用域存储 + 40 KB 历史分片存储。
- **Mikan 解析器**：RSS XML 解析（含 `<torrent>` 命名空间与 BTIH 磁力合成）、搜索页/番剧页 HTML 解析（拿 `bgm.tv` ID、字幕组与 RSS）、常见字幕组标题集数解析器（附完整正反例单元测试集）。
- **元数据衔接**：Bangumi.tv 公开 API 补全原名 + 宿主 `search.titles` / `discover.get-title-details` 自动关联 TMDB。
- **115 增量投递与整形**：复用 `pan-deliver` 115 客户端并补齐 `batch_rename`，实现库外暂存、单集重命名（含外挂字幕）、目录复用、`tvshow.nfo`/海报按需补写、`cloud_paths` 定向扫描。
- **精简插件网页**：3 个核心视图——「追番列表」（增删改启停、手动检查一轮）、「添加番剧」（搜番选字幕组 / 贴 RSS，实时预览「原名 → 最终文件名」和季/集偏移）、「入库记录」（筛选成功/跳过/失败）。
- **验证标准**：单元测试覆盖字幕组标题集数解析与 64 KB 分片压测；端到端测试模拟 Mikan RSS + 115 API + 宿主扫描，完整验证「首集建目录写 NFO → 次集追加同目录 → 跨季负偏移 → 重复条目防重 → 离线超时告警」。

### Phase 2：追番体验增强与高频痛点治理
- **`MyBangumi?token=` 聚合同步**：支持用户在蜜柑网页点「追番」后由插件自动发现新番并放入「待确认」列表（显式检测 0 条目防无效 token 静默），确认季号/偏移后转正，兼顾便捷与不刮错。
- **`v2` 修正版替换与备用字幕组**：同集出现 `v2`/`v3` 时自动替换 115 旧文件（旧文件进回收站）；支持为一部番配置备用字幕组，主组超时未更时自动切备源。
- **分割季偏移自动提示**：对比 Bangumi.tv 与 TMDB 的季集结构，发现疑似分割季/绝对集号时在网页高亮提示推荐的 `season` 与 `episode_offset`。

### Phase 3：下载兜底与长尾场景（按需推进）
- **本地下载器回退**：当冷门番在 115 离线超时或失败时，可选自动回退调用宿主 `dl.submit`（需新增 `dl.submit` 权限）走 qBittorrent / Transmission 下载。
- **完结合集与特别篇支持**：支持对完结番剧手动发起整季合集投递并逐集识别重命名；提供 `Season 00`（SP/OVA）独立开关。

---

## 6. 风险与不确定项清单

| 风险项 | 具体表现 | 概率/影响 | 应对措施 |
|---|---|---|---|
| **Mikan 站点不稳定 / Cloudflare 收紧** | 域名无法直连、CF 临时开启 5 秒盾、HTML 页面改版 | 中 / 高 | 1. 内置 `mikanani.me` / `mikanime.tv` 切换与代理项；<br>2. 日常轮询**只请求 RSS** 并用 `ETag` + 串行抖动降频；<br>3. HTML 解析只用于添加时的辅助搜番，即使页面改版仍可直接粘贴 RSS URL 绕过 |
| **字幕组命名混乱** | 集号位置不固定（`[01]`、`- 01`、`第1话`、`[01v2]`）、数字干扰（`1080p`、`2026`、`10bit`、片名自带数字如《86》《100女友》） | 高 / 高 | 1. 解析前先剥离分辨率/编码/年份/字幕组括号，片名锚定后再提取集数；<br>2. 覆盖主流字幕组真实样例做回归测试集；<br>3. 无法确定集数一律**宁漏勿错**记日志跳过；添加页提供实时解析预览 |
| **分割季与绝对集号错位** | 同一番在 Mikan 按季度拆条目、字幕组延续绝对集号（如实测《夜樱家的大作战》`- 48`），而 TMDB 归入 `S02` 或合并为 `S01` | 高 / 中 | 模型原生内置 `season` + 正负 `episode_offset`；添加时结合 Bangumi.tv 与 TMDB 详情做校验并展示首集映射预览，Phase 2 自动提示疑似错位 |
| **115 离线对动漫资源的成功率** | 热门组（ANi / LoliHouse / 喵萌）秒传率高，但刚发布几分钟内或冷门字幕组可能无离线缓存而超时 | 中 / 高 | 1. 单集离线等待窗口 30 分钟；<br>2. 超时/失败跨轮最多重试 2 次（间隔 ≥ 2 小时），防止无限重试并及时发管理员告警；<br>3. Phase 3 预留 `dl.submit` 本地下载器兜底 |
| **115 Cookie 失效与接口风控** | 115 Web API 限流或 Cookie 过期导致整轮报错、目录状态不一致 | 中 / 高 | 1. 进程内 `Semaphore(1)` 串行化 115 写操作；<br>2. 识别到 `AUTH_EXPIRED` 立即熔断本轮并告警；<br>3. 所有离线/整形在库外暂存区完成，最后一步才移入库目录，永不留下半成品 |
| **`MyBangumi` 无效 Token 静默返回 200** | 实测无效 token 返回 200 空 XML，容易被误认为「暂无更新」 | 中 / 低 | Phase 2 接入时：首次校验空结果给明确警告提示；运行期若从「有条目」突变为「0 条目」触发异常提醒 |
| **64 KB 单值上限触发写失败** | 追番长期积累导致 `plugin-data` 单键超限抛 `ValueError` | 低 / 高 | 从 Day 1 即按 `sub:<id>` + `eps:s<NN>` 分作用域存储，流水日志沿用 40 KB 字节预算分片器并带条数滚动上限 |

---

## 7. 待用户拍板的 3 个关键确认点

开工实现前，请确认以下三项取舍：

1. **MVP 订阅入口**：先做「站内搜番选字幕组 + 贴单番 RSS」（最稳、零误刮），Phase 2 再加 `MyBangumi?token=` 聚合同步，是否符合预期？还是希望 MVP 就直接支持 `MyBangumi` token？
2. **默认投递路径**：MVP 先只做 **115 离线投递**（对齐当前媒体库在 115 的主力用法），Phase 3 再按需补本地下载器（qBittorrent / Transmission）兜底，是否合适？
3. **默认排除策略**：全局默认排除 `720p`、繁体单语与合集（优先简体/双语 1080p 单集），是否符合日常追番习惯？
