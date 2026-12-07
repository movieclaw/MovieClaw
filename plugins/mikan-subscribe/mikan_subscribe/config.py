"""蜜柑追番插件设置（克制精简）。"""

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

    cookie_115: SecretStr = Field(
        default=SecretStr(""),
        title="115 网盘 Cookie",
        description="粘贴包含 UID、CID、SEID、KID 的整段 115 Cookie",
    )

    target_directory_id: str = Field(
        default="",
        title="番剧 115 目录 CID",
        description="网盘地址栏 cid= 后的纯数字，必须位于某个剧集媒体库挂载路径下",
    )

    library_id: int | None = Field(
        default=None,
        ge=1,
        title="目标剧集库 ID",
        description="留空自动按 115 目录匹配；仅当多个剧集库同时包含该目录时填写",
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
