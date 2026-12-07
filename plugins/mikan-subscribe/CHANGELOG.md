# 更新记录

## 0.1.7

- 新增 `pending` 超时兜底机制：事件投递后记录 `pending_since`；新增设置项 `pending_timeout_seconds`（默认 `900` 秒，范围 `60–86400`），每轮轮询自动检查超时未收到回执的 `pending` 集数，按 `failed` 回执回滚水位并计入 `attempts` / `max_event_retries`（达到上限标记 `give_up`），且当存在超时回滚时自动绕过 RSS ETag 304 以便当轮即时重投。
- 配合 `pan-deliver 0.1.23`（任意终态含 `queued` 阶段取消均幂等发回执，以及扫库失败退避重试与降级告警），补齐跨插件投递最后两处异常闭环。

## 0.1.6

- 修复新番未入库时自动换算死锁：解析 `discover.get-title-details` 的 `extent_label`（支持中文 `1 季` 与英文 `1 Season`）；当季数 = 1 时按宿主口径直接映射 `S01E{raw}`，季数 > 1 但无各季集数时保持 `season_unresolved` 不猜。
- 新增设置项 `strict_season_check`（默认 `true`）：TMDB / `extent_label` 明确显示只有 N 季而订阅手动指定不存在的 M 季时拒绝投递并记录 `season_unresolved` 与明确告警日志，避免库侧折叠成重复集。
- 新增跨插件回执闭环（依赖 `kernel/durable-events`，持久订阅 `pan-deliver.delivery-finished`）：publish 时仅将集数记为 `pending`，收到 `succeeded` 回执才转 `delivered` 并增加 `delivered_count`；收到 `failed` / `cancelled` 自动回滚水位让下轮重投，超过 `max_event_retries`（默认 3 次）标记 `give_up` 停止重试。

## 0.1.5

- 新增跨季绝对集号自动换算：按 TMDB 季集结构累加映射 `{season, episode}`（末季集数缺失时按 `total_episodes - 前面各季集数` 推算），新增只读权限 `library.items.list-episodes` 从宿主媒体库 TMDB 季集缓存兜底读取。
- 订阅级覆盖字段 `season` 默认值改为 `None`（走自动换算），配合 `episode_offset`（默认 `0`）提供高于自动换算的手动覆盖；`season` / `episode` 换算结果同步传给 `pan-deliver` 控制 `Season XX/` 目录与 `SxxEyy` 落盘文件名。
- 无法确定季集时不再猜测 `season=1`，直接记为 `season_unresolved` 跳过并输出告警日志。
- README 补充跨季绝对集号换算策略与两条已知限制。

## 0.1.4

- 修复 `event` 模式下发布事件后未调用 `mark_episode` 导致 `season_episodes` 始终为空、`delivered_count` 恒为 0 及同集被多字幕组重复投递的 bug。
- 新增设置项 `same_episode_policy`（默认 `first_only`，可选 `allow_alternatives`）：默认同一集已投递后跳过其他字幕组版本（同字幕组修订版 v2 仍允许升级；同 BTIH 始终幂等跳过）。
- `mikan-subscribe.deliver-requested` 事件载荷补充 `episode` 与 `revision` 字段，供 `pan-deliver 0.1.20` 做库内查重与单集规范重命名。

## 0.1.3

- 新增跨插件投递事件 `mikan-subscribe.deliver-requested`（载荷字段与 `pan-deliver 0.1.19` 的 `DeliveryNote` 完全对齐），默认 `delivery_mode = "event"`，发现新集后经宿主原生事件总线交由 `pan-deliver` 离线、合并落盘与定向扫库，零令牌且蜜柑侧无需 115 Cookie。
- 保留 `delivery_mode = "direct"` 兼容旧版内置直投路径与存量配置；`/status` 返回 `delivery_mode` 并在事件模式下不再提示缺少 115 Cookie。
- 目录名清理同步过滤 `%`，与 `pan-deliver` 合法目录名规则一致。

## 0.1.2

- 支持订阅分类 `category`（`jp` 日番 / `cn` 国漫，存量自动迁移为 `jp`）与分目录分库路由（`target_dir_cid_{jp,cn}` / `target_library_id_{jp,cn}`）。
- 清洗国漫标题中的「（普通话）」等配音后缀提升 TMDB 匹配率；新增凭据解析器（宿主通道优先，回落兼容 Cookie）。

## 0.1.1

- 默认域名切换至镜像 `mikanime.tv` 并支持主站不可达自动回退；RSS 超时延长至 60s 并增加重试。
- Bangumi 不可达时 8s 快速超时降级，直接提取 RSS 番名匹配宿主 TMDB；新增可配置 `bgm_api_base`。

## 0.1.0

- 初版发布：支持蜜柑搜索、RSS 订阅管理、集号与修订版解析、ETag 增量轮询、115 离线与定向扫库、独立前端页面。
