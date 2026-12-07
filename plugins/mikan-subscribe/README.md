# 蜜柑追番（mikan-subscribe）0.1.4

MovieClaw 蜜柑计划（Mikan）追番插件，专注**番剧发现、RSS 增量轮询、字幕组与集号解析、日番／国漫分库路由**。

从 `0.1.3` 起默认采用**跨插件事件投递模式**（`delivery_mode = "event"`）：发现新集后发布宿主原生插件事件 `mikan-subscribe.deliver-requested`，由已安装的 `pan-deliver`（≥ 0.1.20）持久订阅并完成库内查重、115 离线下载、单集规范重命名、同名剧集目录合并追加、`Season XX/` 落点与定向扫库——**零令牌、零明文 HTTP，蜜柑侧无需配置 115 Cookie**。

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
