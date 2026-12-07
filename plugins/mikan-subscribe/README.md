# 蜜柑追番（mikan-subscribe）0.1.7

MovieClaw 蜜柑计划（Mikan）追番插件，专注**番剧发现、RSS 增量轮询、字幕组与集号解析、跨季绝对集号换算、日番／国漫分库路由**。

从 `0.1.3` 起默认采用**跨插件事件投递模式**（`delivery_mode = "event"`）：发现新集后发布宿主原生插件事件 `mikan-subscribe.deliver-requested`，由已安装的 `pan-deliver`（≥ 0.1.23）持久订阅并完成库内查重、115 离线下载、单集规范重命名、同名剧集目录合并追加、`Season XX/` 落点与定向扫库；投递结束后 `pan-deliver` 回发 `pan-deliver.delivery-finished` 持久回执（含 `queued` 阶段被取消/回收的终态），`mikan-subscribe` 收到 `succeeded` 才确认水位，收到 `failed` / `cancelled` 或超过 `pending_timeout_seconds`（默认 900 秒）未收到回执时自动回滚重投（超上限标 `give_up`）。

> 升级顺序：因 `mikan-subscribe 0.1.7` 持久订阅 `pan-deliver.delivery-finished`，请先升级安装 `pan-deliver 0.1.23`，再升级安装 `mikan-subscribe 0.1.7`。

## 跨季绝对集号换算策略

1. **严格季号校验（`strict_season_check`，默认开启）**：若 TMDB / 宿主 `extent_label` 明确显示该剧只有 `N` 季，而订阅手动指定 `season=M`（`M > N`），拒绝投递并记录 `season_unresolved`（日志提示 `TMDB 显示只有 N 季，season=M 不可用，请用绝对集号或等元数据补齐`），防止落入不存在的季目录被库侧折回成重复集；关闭该项则尊重手动指定。
2. **订阅级覆盖优先**：单条订阅提供 `season`（固定季号，默认 `None` 走自动换算）与 `episode_offset`（集号偏移，默认 `0`）。当 `episode_offset != 0` 且通过季号校验时直接按 `(season, raw + episode_offset)` 换算。
3. **TMDB 自动换算与新番首轮破死锁**：
   - 有 `tmdb_id` 时优先解析宿主 `discover.get-title-details`（含 `extent_label`，支持中文 `1 季` / 英文 `1 Season`）与库内季集缓存；
   - **当宿主明确显示总季数 = 1**（即使新番尚未入库）直接映射为 `S01E{raw}`（宿主自身口径，不算猜）；
   - **总季数 > 1 且有各季集数**时按正季累加换算（末季集数为 0 时用 `total_episodes - 前面各季集数` 推算）；
   - **总季数 > 1 但拿不到各季集数**，或无 `tmdb_id` / `extent_label` 无法解析且无手动覆盖时，记为 `season_unresolved` 跳过并写告警日志（不猜 `season=1`）。

## 已知限制

1. **跨季绝对集号需要 TMDB 季集数据或手动 `episode_offset`**：若 TMDB 尚未拆分第二季（如 TMDB 209867 实测将 38 集全部记在 S1），想落盘为 `Season 02 / S02E10` 时需在订阅中手动配置 `season=2` 与 `episode_offset=-28`；若留空 `season` 则按 TMDB 结构落为 `S01E38`。
2. **同一 BTIH 在 115 侧二次投递不会重新下载**：115 离线任务列表会按 BTIH 复用既有任务状态；洗版或重下同一磁力时，需先在 115 侧删除旧离线任务记录。

## 配置说明

| 字段 | 说明 |
| --- | --- |
| `enabled` | 是否启用定时轮询（默认开启） |
| `delivery_mode` | `event`（默认，发事件交由 `pan-deliver` 投递）/ `direct`（兼容保留旧版直投） |
| `same_episode_policy` | `first_only`（默认，同集已投递后不再重复投递其他字幕组版本，同字幕组 v2 仍可升级）/ `allow_alternatives`（允许不同字幕组同集继续投递，同 BTIH 仍幂等跳过） |
| `strict_season_check` | 默认 `true`：TMDB / `extent_label` 显示只有 N 季时拒绝手动指定不存在的 M 季并记 `season_unresolved`；关闭则尊重手填 |
| `max_event_retries` | 默认 `3`（1–20）：事件投递收到 `failed`/`cancelled` 回执或 `pending` 超时时最多回滚重投次数，超限标记 `give_up` |
| `pending_timeout_seconds` | 默认 `900`（60–86400）：事件投递后停留在 `pending` 超过该秒数仍未收到回执时，按失败回执回滚并计入 `attempts` / 重试上限 |
| `target_dir_cid_jp` / `target_library_id_jp` | 日番目标 115 目录 CID（事件模式需填纯数字 CID）与媒体库 ID |
| `target_dir_cid_cn` / `target_library_id_cn` | 国漫目标 115 目录 CID 与媒体库 ID |
| `target_directory_id` / `library_id` | 分类未单独配置时的兼容默认值 |
| `mikan_domain` | 蜜柑域名，默认镜像 `mikanime.tv`（主站 `mikanani.me` 不可达时自动回退） |
| `bgm_api_base` | Bangumi API 地址（留空跳过 Bangumi，直接用 RSS 标题匹配宿主 TMDB） |
| `default_exclude` | 全局排除词（默认过滤 `720p` / `CHT` / `BIG5` / `繁日` / `繁体` / `合集`） |
| `proxy` | 可选 HTTP/SOCKS 代理地址 |

## 跨插件事件契约

- **发出 `mikan-subscribe.deliver-requested`**（`[[events]]` 声明），载荷字段与 `pan-deliver` 的 `DeliveryNote` 一一对应：
  - `link`、`title`、`directory_name`（必填）
  - `media_type`（固定 `"tv"`）、`year`、`tmdb_id`、`target_directory_id`、`poster_url`、`season`、`episode`、`revision`、`library_id`
- **持久订阅 `pan-deliver.delivery-finished`**（依赖 `kernel/durable-events`），接收终态回执：
  - `job_id`、`btih`、`status`（`succeeded` / `failed` / `cancelled`）、`title`、`season`、`episode`、`error`

## 本地测试

```sh
uv run --extra dev pytest plugins/mikan-subscribe/tests -v
```
