# 蜜柑追番（mikan-subscribe）0.1.5

MovieClaw 蜜柑计划（Mikan）追番插件，专注**番剧发现、RSS 增量轮询、字幕组与集号解析、跨季绝对集号换算、日番／国漫分库路由**。

从 `0.1.3` 起默认采用**跨插件事件投递模式**（`delivery_mode = "event"`）：发现新集后发布宿主原生插件事件 `mikan-subscribe.deliver-requested`，由已安装的 `pan-deliver`（≥ 0.1.21）持久订阅并完成库内查重、115 离线下载、单集规范重命名、同名剧集目录合并追加、`Season XX/` 落点与定向扫库——**零令牌、零明文 HTTP，蜜柑侧无需配置 115 Cookie**。

## 跨季绝对集号换算策略

1. **订阅级覆盖优先**：单条订阅提供两个克制的可选覆盖字段：`season`（固定季号，默认 `None` 走自动换算）与 `episode_offset`（集号偏移，默认 `0`）。当 `episode_offset != 0` 时直接按 `(season, raw + episode_offset)` 换算。
2. **TMDB 自动换算**：当 `episode_offset == 0` 且有 `tmdb_id` 时，按各正季（`season >= 1`）集数累加把绝对集号映射为 `{season, episode}`（例如 `S1=28, S2=10` 时绝对集号 38 → `S02E10`）；若末季集数为空（`0`），自动按 `total_episodes - 前面各季集数` 推算。换算结果同步用于 `pan-deliver` 的 `Season XX/` 落点目录和 `{剧名} - SxxEyy` 落盘文件名。
3. **不猜 `season=1`**：既无可用 TMDB 季集数据、也无手动覆盖（或 TMDB 缺失目标季且绝对集号落在前季范围内，如 TMDB 209867 仅录有 S1=38 却指定 S2 且未设 offset）时，该集记为 `season_unresolved` 跳过并写告警日志，不盲目投递。

## 已知限制

1. **跨季绝对集号需要 TMDB 季集数据或手动 `episode_offset`**：若 TMDB 尚未拆分第二季（如 TMDB 209867 实测将 38 集全部记在 S1），想落盘为 `Season 02 / S02E10` 时需在订阅中手动配置 `season=2` 与 `episode_offset=-28`；若留空 `season` 则按 TMDB 结构落为 `S01E38`。
2. **同一 BTIH 在 115 侧二次投递不会重新下载**：115 离线任务列表会按 BTIH 复用既有任务状态；洗版或重下同一磁力时，需先在 115 侧删除旧离线任务记录。

## 配置说明

| 字段 | 说明 |
| --- | --- |
| `enabled` | 是否启用定时轮询（默认开启） |
| `delivery_mode` | `event`（默认，发事件交由 `pan-deliver` 投递）/ `direct`（兼容保留旧版直投） |
| `same_episode_policy` | `first_only`（默认，同集已投递后不再重复投递其他字幕组版本，同字幕组 v2 仍可升级）/ `allow_alternatives`（允许不同字幕组同集继续投递，同 BTIH 仍幂等跳过） |
| `target_dir_cid_jp` / `target_library_id_jp` | 日番目标 115 目录 CID（事件模式需填纯数字 CID）与媒体库 ID |
| `target_dir_cid_cn` / `target_library_id_cn` | 国漫目标 115 目录 CID 与媒体库 ID |
| `target_directory_id` / `library_id` | 分类未单独配置时的兼容默认值 |
| `mikan_domain` | 蜜柑域名，默认镜像 `mikanime.tv`（主站 `mikanani.me` 不可达时自动回退） |
| `bgm_api_base` | Bangumi API 地址（留空跳过 Bangumi，直接用 RSS 标题匹配宿主 TMDB） |
| `default_exclude` | 全局排除词（默认过滤 `720p` / `CHT` / `BIG5` / `繁日` / `繁体` / `合集`） |
| `proxy` | 可选 HTTP/SOCKS 代理地址 |

## 跨插件事件契约

事件名：`mikan-subscribe.deliver-requested`（在 `movieclaw-plugin.toml` `[[events]]` 声明），载荷字段与 `pan-deliver` 的 `DeliveryNote` 一一对应：

- `link`、`title`、`directory_name`（必填）
- `media_type`（固定 `"tv"`）、`year`、`tmdb_id`、`target_directory_id`、`poster_url`、`season`（默认 `1`）、`episode`、`revision`、`library_id`

## 本地测试

```sh
uv run --extra dev pytest plugins/mikan-subscribe/tests -v
```
