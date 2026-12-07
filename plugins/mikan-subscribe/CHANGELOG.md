# 更新记录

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
