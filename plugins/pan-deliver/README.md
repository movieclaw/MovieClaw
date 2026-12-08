# 网盘投递（pan-deliver）0.1.24

只面向 MovieClaw 的电影（`movie`）和电视剧（`tv`）库。接受管理员 HTTP 投递或跨插件持久事件提供的磁力／ED2K 链接与元数据，投递前可检查目标库是否已有该集，在 115 中完成单集规范重命名、同名剧集目录合并追加与 `Season XX/` 分季整形、写入侧车，再请求宿主定向扫描目标媒体库。

## 配置

| 字段 | 说明 |
| --- | --- |
| `cookie_115` | 插件独立的 115 Cookie，包含 `UID`、`CID`、`SEID`、`KID`。通过宿主插件敏感配置填写。 |
| `default_directory_id` | 默认 115 父目录 CID，字符串，默认 `"0"` 表示网盘根目录。投递单可覆盖。 |
| `library_id` | 通常留空自动匹配；多个电影或电视剧库同样匹配时可指定覆盖 ID，单条投递单可按次覆盖。 |
| `scan_after_delivery` | 成品发布后自动请求增量扫描，默认开启。 |
| `scan_delay_seconds` | 成品目录进库后再等多久发起扫描，默认 10 秒。 |
| `scan_retry_attempts` | 扫库失败（如 115 后台调用额度受限）时的退避重试次数（60s / 300s / 600s），默认 `3`；耗尽后任务标为 `succeeded_with_scan_error` 并可选发通知。 |
| `skip_if_in_library` | 投递剧集前检查目标媒体库是否已有同季同集，已有则跳过离线并返回 `already_in_library`，默认开启。 |
| `rename_to_episode_format` | 单集剧集落盘按 `{剧名} - SxxEyy.扩展名` 重命名正片及同名字幕（多版本自动追加 ` - v2` 等后缀），默认开启。 |
| `subscribe_events` | 持久订阅的跨插件事件名列表，默认 `["mikan-subscribe.deliver-requested"]`。 |
| `cleanup_stale_staging` | 定时兜底清扫 115 根下 `_pan-deliver-staging/` 中已终态且为空的 `job_*` 残留暂存目录，默认开启（`true`）。 |
| `staging_retention_minutes` | 已终态任务的空暂存目录在任务结束后保留多少分钟再自动回收（`0–10080`），默认 `60` 分钟。 |

暂存位置由插件 Cookie 对应的 115 账号推导，固定使用该账号根目录下的 `_pan-deliver-staging/`。发布目标仍由投递单或默认 CID 指定。升级时需批准新增的宿主只读权限 `library.list`，供 Job 在提交离线任务前检查宿主管理的 115 库范围。宿主纳管了 115 根目录或暂存根目录时，Job 会报错，避免提前暴露未整形的文件。请将暂存区及 `_pan-deliver-ads/` 留在库根之外。

投递先验证目标 CID 属于可投递库。 目标路径或覆盖 ID 指向 `video` 库时，在提交 115 离线任务前拒绝。留空时，电影匹配 `movie` 库，剧集匹配 `tv` 库。目标 CID 须是该库的 115 挂载目录或其子目录。多库匹配时选挂载最深的一库，若同样具体则停止并提示指定覆盖 ID。找不到相应的库或目录不匹配时，Job 在写侧车和发布之前停止。显式关闭扫描的旧配置仍有效，投递仍需通过库类型校验。

升级到 0.1.18 时，若原来填写了 `library_id=9` 指向「小姐姐」等 `video` 库，请清除该覆盖值，并把默认目标 CID 和各投递单的目标 CID 改为相应电影／电视剧库的 115 目录。AV 订阅改用独立安装的 av-subscribe。已发布的条目无需迁移。

## 手工投递

用管理员会话向 `POST /api/v1/plugins/pan-deliver/deliveries` 提交 JSON（`Content-Type: application/json`）。返回 HTTP 202，包含 `job_id`、`status`、显示标题 `title`，以及表示是否新建 Job 的 `created`。相同的投递参数在活跃期间复用同一 Job，可在任务中心查看。

```json
{
  "link": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
  "title": "山间旅程",
  "year": 2024,
  "meta": {
    "plot": "一部关于山地步道的纪录片。",
    "genres": ["纪录片"],
    "directors": ["导演姓名"]
  },
  "target_directory_id": "123456789",
  "poster_url": "https://images.example.org/poster.jpg",
  "directory_name": "山间旅程 (2024)"
}
```

- `link`、`title`、`directory_name` 必填。磁力须带 BTIH，ED2K 使用 `ed2k://|file|文件名|大小|32 位十六进制 MD4|/`。`directory_name` 是目标单级子目录名：目标不存在时整体 atomically 移入；已存在同名目录时自动进入合并追加模式（保留已有 `tvshow.nfo` / `poster.jpg`，同名文件按 SHA1 或大小幂等跳过，内容不同时报 `FILE_CONFLICT` 拒绝）；目标为同名普通文件时仍报 `DIRECTORY_CONFLICT`。
- `season` 可选（0–99），用于剧集按 `Season XX/` 子目录落点（种子已含季目录时不套娃）；`episode` 可选（≥1）与 `revision` 可选（≥1），用于入库前查重与单集按 `{剧名} - SxxEyy.扩展名` 重命名（多版本自动追加 ` - v2` 等后缀）；`media_type="movie"` 或命中电影库时拒绝指定 `season` / `episode`。
- `library_id` 可选（正整数），按次覆盖插件默认 `library_id`（适合日番／国漫分库场景）；扫库时自动构造 `{"library_id": ..., "body": {"cloud_paths": [...]}}` 定向扫描目标剧集目录，路径不可用返回 400 时降级全库扫描（`INVALID_ARGUMENTS` 不静默降级）。
- 跨插件事件通道：依赖 `kernel/durable-events` 与 `plugin-events`，持久订阅 `subscribe_events` 中的事件（默认 `mikan-subscribe.deliver-requested`），载荷与 `DeliveryNote` 字段一致，与 HTTP 入口共用同一入队与按 `info_hash` 去重逻辑；通过统一幂等回执分发器 + 后台任务状态巡检（新增只读权限 `jobs.show` / `jobs.list`），无论投递 Job 在运行中结束还是在 `queued` 阶段被取消、过期或回收，均保证按 `job_id` 幂等发布一次 `pan-deliver.delivery-finished` 回执（含 `job_id` / `btih` / `status` / `title` / `season` / `episode` / `error`）。
- 扫库失败退避重试与通知：投递落盘后若媒体库扫描失败（如撞上 115 每日后台调用额度），按 60s / 300s / 600s 退避重试 `scan_retry_attempts` 次（默认 3 次）；全部耗尽时文件已落盘，任务返回 `status="succeeded_with_scan_error"` 并输出含原因原文的 ERROR 日志，同时发布可选事件 `pan-deliver.scan-failed`（经宿主通知系统路由至管理员，无硬依赖）。
- `media_type` 默认 `auto`，也可在单条投递单指定 `movie` 或 `tv`。季目录和分集文件名都参与判断，`Extras`、`Sample` 等辅助目录跳过。自动模式发现正片同时包含电影和剧集时要求拆单。目标库的刮削类型决定侧车格式。手填覆盖库时，文件结构和库类型不一致只记日志；投递单显式指定的电影或剧集类型与库类型冲突时会报错。
- `year` 可选。自由元数据 `meta` 支持 `plot`、`original_title`、`premiered`、`runtime`（分钟）、`genres`、`tags`、`actors`、`studios`、`directors`。列表字段为字符串数组。可用正整数 `tmdb_id` 代替整个 `meta`，写入供宿主刮削的最小 NFO。两者均省略时写标题与已提供的年份。
- `poster_url` 可选，支持 HTTP(S) 图片。可直接提供 TMDB 海报 URL。插件验证图片并保留原始构图和尺寸，短边至少 120 px。下载或上传失败会阻止成品发布。新投递单请移除旧 `poster_layout` 字段。
- `target_directory_id` 省略时使用默认 CID。投递单和有效配置参数保存于 Job 的 `input_data`，阶段检查点保存在 Job 进度中。Cookie 始终从插件配置读取。

## 执行顺序

1. 在 `_pan-deliver-staging/<Job ID>/<期望目录名>/` 创建独立空目录，并向这个 CID 提交离线任务。按任务哈希轮询，支持 115 的 `tasks` 和 `data` 列表响应。ED2K 的备用匹配要求文件名和大小唯一一致。
2. 同时看到任务完成和暂存目录中的实际视频后开始整形。等待窗口为 30 分钟。整形按文件 ID 上提视频和关联侧车，保留原名及包装内的其他内容；但 `Season 01`、`S01`、`CD1`、`Disc 1` 这类季 / 碟目录，以及含多个视频的目录（整季包、正片加样片）不拍平，保留原有层级。Screens 等辅助目录和说明文件不影响单视频包装上提，辅助内容留在原处。若 115 为单文件种子创建与视频同名的目录，视频和附属文件先暂移到 Job 容器，回收空包装后按原名上提。回收失败时还原文件，保留包装并继续投递。明确命中推广词的文件移到网盘根下 `_pan-deliver-ads/<投递目录 CID>/`。
3. 整形后重新列目录，按视频实际落点写侧车，并确认侧车可见。电影按视频同名写 NFO 和可选的 `poster.jpg`，`Extras`、`Sample`、`BDMV` 等辅助目录不写正片侧车。剧集（季目录或分集命名，例如 `Season 01` 下的 `EP01.mkv`）只在剧名层写一份 `tvshow.nfo` 和 `poster.jpg`，分集视频按文件名刮削，不逐集写电影型 NFO。NFO 使用投递单标题，视频和同名侧车沿用原文件名。然后用一次 115 move 把整个目录移到最终父目录。宿主生活事件触发的扫描第一次看到该目录时，整形和侧车已经完成。目标有同名条目时停止发布，保留库中的原条目。
4. 确认目录进库后尝试清理空的 Job 暂存容器。清理失败（如撞上 115 限频）记日志，投递继续；若开启 `cleanup_stale_staging`（默认开启），插件复用既有后台巡检协程每 10 分钟兜底清扫一次 `_pan-deliver-staging/` 下已终态（`succeeded` / `cancelled` / `failed` / `give_up` 且不在活跃列表）、超过保留时长（默认 60 分钟）且删前再次确认完全为空的 `job_*` 直接子目录，每轮最多回收 5 个，遇 115 限频（含 HTTP 405 / 429）立即中止本轮并逐级退避（10 / 30 / 60 分钟）。启用扫描时，等配置的时长后请求宿主增量扫描。库忙时只重试扫描，已发布的目录沿用 Job 检查点。Job 完成表示扫描请求已获受理。

投递失败时尽力回收当前 Job 的暂存容器。落地超时保留整个容器，因为 115 可能仍在下载。可重试或取消的任务也保留暂存内容。

旧版已经进库的条目不迁移。升级前已开始、尚未写完侧车的旧版原地投递在恢复时会停止，并保留原目录供核对。
电影按视频目录写 Kodi NFO；剧集保留季 / 子目录结构，只在剧名层写一份 `tvshow.nfo`。分集独立元数据、按媒体类型定制侧车、同名目录合并、超过单页的作品目录和更精确的云目录扫描留待后续处理。

## 已知限制

1. **跨季绝对集号换算依赖上游**：`pan-deliver` 不猜 `season=1`；对于跨季连续编号的动画（如蜜柑绝对集号 38 → `S02E10`），需要上游发现插件结合 TMDB 季集数据或手动 `episode_offset` 换算出明确的 `season` 与 `episode` 后再投递。
2. **同一 BTIH 在 115 侧二次投递不会重新下载**：115 离线任务列表会按 BTIH 复用既有任务状态，洗版或重下同一磁力前，需先在 115 离线任务列表中删除旧记录。

## 和 av-subscribe 的分工

`av-subscribe` 独立负责 AV 订阅、色花堂检索与帖子解析、115 投递、侧车和扫库。`pan-deliver` 独立接收电影／电视剧的确定链接与元数据。两个插件可分别安装。

## 源码与本地测试

协议层来自本地 Git 对象 `f867038a7` 的 av-subscribe 0.13.10。保留了 `pan115.py` 的目录管理、回收站、秒传与小文件上传，移除了帖子级链接挑选并接入 ED2K 回查。`crypto115.py` 原样保留。`media_library.py` 沿用单层扁平化与旧侧车去重逻辑，移除了番号定位和退化 NFO。`cover.py` 提取实际图片选优代码，只保留通用海报验证。

在 MovieClaw 仓库根目录的测试环境执行：

```sh
test_tmp=$(mktemp -d /tmp/pan-deliver.XXXXXX)
MOVIECLAW_TEST_TMP="$test_tmp" python -m pytest \
  --basetemp="$test_tmp/pytest" plugins/pan-deliver/tests
```

端到端测试使用宿主 inline 加载器和管理员路由挂载，使用临时 SQLite 验证 Job 入队和投递单持久化，并模拟 115 HTTP、图片服务和宿主扫描。测试在发布 move 的瞬间检查库中首次可见的文件，同时覆盖暂存清理失败和 move 响应丢失后的恢复。测试网络与真实媒体库隔离。
