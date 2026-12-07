"""蜜柑追番插件设置（支持日番/国漫分目录分库，并向下兼容原单值配置）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, SecretStr

DEFAULT_EXCLUDE_TEXT = "720p\nCHT\nBIG5\n繁日\n繁体\n合集"
DEFAULT_BGM_API_BASE = "https://api.bgm.tv"


def split_lines(value: str) -> list[str]:
    """多行文本拆分为去重非空列表。"""
    return list(dict.fromkeys(line.strip() for line in (value or "").splitlines() if line.strip()))


class Settings(BaseModel):
    """插件配置表单。"""

    enabled: bool = Field(
        default=True,
        title="启用蜜柑追番",
        description="关闭后定时任务保留但跳过轮询与投递",
    )

    delivery_mode: Literal["event", "direct"] = Field(
        default="event",
        title="投递方式",
        description=(
            "event（推荐）：发现新集后发 mikan-subscribe.deliver-requested 事件交由 pan-deliver 插件离线落盘与扫库，蜜柑无需配置 115 Cookie；"
            "direct：沿用旧版内置 115 直投。"
        ),
    )

    same_episode_policy: Literal["first_only", "allow_alternatives"] = Field(
        default="first_only",
        title="同集多字幕组策略",
        description=(
            "first_only（默认）：同一集已由某字幕组投递后，不再重复投递其他字幕组版本（同字幕组修订版 v2 仍可升级）；"
            "allow_alternatives：允许同一集的其他字幕组/不同种子继续投递（同 BTIH 仍幂等跳过）。"
        ),
    )

    strict_season_check: bool = Field(
        default=True,
        title="严格校验目标季号存在性",
        description=(
            "开启（默认）：当 TMDB / 宿主元数据明确显示剧集只有 N 季、而订阅手动指定 season=M（M > N）时拒绝投递并记为 season_unresolved，避免库侧折叠重复；"
            "关闭：按用户手动指定的 season 与 episode_offset 照常投递。"
        ),
    )

    max_event_retries: int = Field(
        default=3,
        ge=1,
        le=20,
        title="事件投递最大重试次数",
        description="事件模式下 pan-deliver 回执失败或取消时，最多允许回滚重投的次数；达到上限后标记 give_up 停止重试。",
    )

    pending_timeout_seconds: int = Field(
        default=900,
        ge=60,
        le=86400,
        title="待回执超时秒数",
        description="事件模式下某集停留在 pending 超过该秒数仍未收到 pan-deliver 回执时，按失败回执处理（回滚重投并计入重试上限）。",
    )

    cookie_115: SecretStr = Field(
        default=SecretStr(""),
        title="115 Cookie（兼容保留）",
        description=(
            "兼容保留：插件平时直接复用宿主里已登录的 115 会话，这里留空即可。"
            "只有宿主暂时未开放网盘凭据接口、且你确定要临时导入时才填写；会像以前一样被采纳。"
        ),
    )

    target_dir_cid_jp: str = Field(
        default="",
        title="日番 115 目录 CID / 路径",
        description="日番落库位置：可填 115 目录 CID 或多级路径（如 影视/番剧/日番，缺失自动建）；留空回退默认目录",
    )

    target_library_id_jp: int | None = Field(
        default=None,
        ge=1,
        title="日番目标媒体库 ID",
        description="日番对应的剧集媒体库 ID；留空按目录自动匹配或回退默认库 ID",
    )

    target_dir_cid_cn: str = Field(
        default="",
        title="国漫 115 目录 CID / 路径",
        description="国漫落库位置：可填 115 目录 CID 或多级路径（如 影视/番剧/国漫，缺失自动建）；留空回退默认目录",
    )

    target_library_id_cn: int | None = Field(
        default=None,
        ge=1,
        title="国漫目标媒体库 ID",
        description="国漫对应的剧集媒体库 ID；留空按目录自动匹配或回退默认库 ID",
    )

    target_directory_id: str = Field(
        default="",
        title="默认番剧 115 目录 CID（兼容兜底）",
        description="分类目录未单独配置时使用；可填纯数字 CID 或多级路径",
    )

    library_id: int | None = Field(
        default=None,
        ge=1,
        title="默认目标剧集库 ID（兼容兜底）",
        description="分类媒体库 ID 未单独配置时使用；留空自动按 115 目录匹配",
    )

    mikan_domain: Literal["mikanime.tv", "mikanani.me"] = Field(
        default="mikanime.tv",
        title="蜜柑计划域名",
        description="默认使用镜像 mikanime.tv；选择主站 mikanani.me 不可达时也会自动回退到镜像",
    )

    bgm_api_base: str = Field(
        default=DEFAULT_BGM_API_BASE,
        title="Bangumi API 地址",
        description="用于辅助反查日文原名，可填写自建反代地址；留空则跳过 Bangumi，直接用宿主 TMDB 匹配",
    )

    default_exclude: str = Field(
        default=DEFAULT_EXCLUDE_TEXT,
        title="全局排除关键词",
        description="每行一个关键词；英文短词按词边界匹配，中文按子串匹配",
        json_schema_extra={"multiline": True},
    )

    proxy: str = Field(
        default="",
        title="代理地址",
        description="拉取蜜柑与 Bangumi 元数据用（如 http://127.0.0.1:7890）；留空走宿主默认网络出口",
    )

    def exclude_keywords(self) -> list[str]:
        return split_lines(self.default_exclude)

    def resolve_target_dir(self, category: str) -> str:
        """按分类（jp/cn）解析目标 115 目录 CID 或多级路径，未配时回退默认 target_directory_id。"""
        cat = (category or "jp").strip().lower()
        if cat == "cn":
            return (self.target_dir_cid_cn or self.target_directory_id or "").strip()
        return (self.target_dir_cid_jp or self.target_directory_id or "").strip()

    def resolve_library_id(self, category: str) -> int | None:
        """按分类（jp/cn）解析目标媒体库 ID，未配时回退默认 library_id。"""
        cat = (category or "jp").strip().lower()
        if cat == "cn":
            return self.target_library_id_cn if self.target_library_id_cn is not None else self.library_id
        return self.target_library_id_jp if self.target_library_id_jp is not None else self.library_id

    def has_any_target_dir(self) -> bool:
        return bool(
            (self.target_dir_cid_jp or self.target_dir_cid_cn or self.target_directory_id or "").strip()
        )
