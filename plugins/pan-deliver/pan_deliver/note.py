"""投递单与插件配置。"""

import re
from typing import Literal, Annotated, Self
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, field_validator, model_validator

from .pan115 import magnet_info_hash

DirectoryID = Annotated[str, Field(pattern=r"^[0-9]+$", max_length=32)]
_DIRECTORY_FORBIDDEN = re.compile(r'[\\/:*?"<>|%\x00-\x1f]')
_ED2K = re.compile(r'ed2k://\|file\|([^|]+)\|([1-9][0-9]*)\|([a-f0-9]{32})\|/', re.I)


def offline_identity(link: str) -> tuple[str, str, int | None]:
    """磁力按 BTIH，ED2K 使用 MD4 并保留文件名供任务列表回查。"""
    if link.lower().startswith("magnet:?"):
        values = parse_qs(urlsplit(link).query).get("xt", [])
        for value in values:
            if re.fullmatch(r"urn:btih:(?:[a-f0-9]{40}|[a-z2-7]{32})", value, re.I):
                return magnet_info_hash("xt=" + value), "", None
    match = _ED2K.fullmatch(link)
    if match:
        return match[3].upper(), unquote(match[1]), int(match[2])
    raise ValueError("需要带 BTIH 的磁力链接或标准 ED2K 文件链接")


class Settings(BaseModel):
    cookie_115: SecretStr = Field(default=SecretStr(""), title="115 Cookie")
    default_directory_id: DirectoryID = Field(default="0", title="115 默认目标目录 ID")
    library_id: int | None = Field(
        default=None, gt=0, title="媒体库 ID（留空仅自动匹配 movie/tv）",
        description="通常留空。多个电影或电视剧库同样匹配时可指定；video 类型库始终拒绝。",
    )
    scan_after_delivery: bool = Field(default=True, title="投递后自动扫描媒体库")
    scan_delay_seconds: int = Field(default=10, ge=0, le=600, title="扫描前等待秒数")
    scan_retry_attempts: int = Field(
        default=3,
        ge=0,
        le=10,
        title="扫库失败最大重试次数",
        description="落盘后触发媒体库扫描失败（如 115 后台调用额度受限）时的退避重试次数（60s / 300s / 600s）；耗尽后任务完成并标记 succeeded_with_scan_error。",
    )
    skip_if_in_library: bool = Field(
        default=True,
        title="库中已有该集时跳过投递",
        description="投递剧集前查询目标媒体库是否已有同季同集；已存在则直接跳过并记录 already_in_library，不再离线下载。",
    )
    rename_to_episode_format: bool = Field(
        default=True,
        title="剧集单集规范重命名",
        description="落盘带季/集号的单集剧集时，按「剧名 - SxxEyy.扩展名」重命名正片与同名外挂字幕；多版本自动追加 - v2 等后缀防撞名。",
    )
    subscribe_events: list[str] = Field(
        default_factory=lambda: ["mikan-subscribe.deliver-requested"],
        title="订阅的跨插件投递事件",
        description="持久订阅这些插件事件并自动创建投递任务；载荷须符合投递单格式。",
    )
    cleanup_stale_staging: bool = Field(
        default=True,
        title="自动清理残留暂存目录",
        description="定时清扫 115 根目录下 _pan-deliver-staging/ 中对应任务已终态且为空的 job_* 暂存目录，遇限频自动退避。",
    )
    staging_retention_minutes: int = Field(
        default=60,
        ge=0,
        le=10080,
        title="残留暂存保留时长（分钟）",
        description="已终态任务的空暂存目录在任务结束后保留多少分钟再自动清扫（0 表示终态后立即可清扫，默认 60 分钟）。",
    )

    @field_validator("subscribe_events")
    @classmethod
    def valid_subscribe_events(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            name = item.strip()
            if not name:
                continue
            if "." not in name or name.startswith(".") or name.endswith("."):
                raise ValueError(f"事件名格式无效（须为 <插件id>.<事件名>）：{item}")
            if name not in cleaned:
                cleaned.append(name)
        return cleaned


class Metadata(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    plot: str | None = None
    original_title: str | None = None
    premiered: str | None = None
    runtime: int | None = Field(default=None, gt=0)
    genres: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    actors: list[str] = Field(default_factory=list)
    studios: list[str] = Field(default_factory=list)
    directors: list[str] = Field(default_factory=list)


class DeliveryNote(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    link: str = Field(min_length=1, max_length=8192)
    title: str = Field(min_length=1, max_length=500)
    media_type: Literal["auto", "movie", "tv"] = "auto"
    year: int | None = Field(default=None, ge=1, le=9999)
    tmdb_id: int | None = Field(default=None, gt=0)
    meta: Metadata | None = None
    target_directory_id: DirectoryID | None = None
    poster_url: HttpUrl | None = None
    directory_name: str = Field(min_length=1, max_length=180)
    season: int | None = Field(default=None, ge=0, le=99)
    episode: int | None = Field(default=None, ge=1)
    revision: int | None = Field(default=None, ge=1)
    library_id: int | None = Field(default=None, gt=0)

    @field_validator("link")
    @classmethod
    def valid_link(cls, value: str) -> str:
        offline_identity(value)
        if any(char in value for char in "\r\n\x00"):
            raise ValueError("链接含控制字符")
        return value

    @field_validator("directory_name")
    @classmethod
    def valid_directory_name(cls, value: str) -> str:
        if _DIRECTORY_FORBIDDEN.search(value) or value.startswith(".") or value.endswith("."):
            raise ValueError("期望目录名必须是普通的单级目录名")
        return value

    @field_validator("poster_url")
    @classmethod
    def valid_poster_url(cls, value: HttpUrl | None) -> HttpUrl | None:
        if value and (value.username is not None or value.password is not None):
            raise ValueError("海报 URL 不能内嵌凭据")
        return value

    @model_validator(mode="after")
    def metadata_mode(self) -> Self:
        if self.tmdb_id is not None and self.meta is not None:
            raise ValueError("tmdb_id 和自由元数据 meta 只能使用其中一种")
        if self.season is not None and self.media_type == "movie":
            raise ValueError("电影类型不支持指定季号 season")
        if self.episode is not None and self.media_type == "movie":
            raise ValueError("电影类型不支持指定集号 episode")
        return self


class DeliveryEventPayload(DeliveryNote):
    """跨插件事件载荷：与 DeliveryNote 字段一致，按内核要求冻结不可变。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)


class DeliveryFinishedEvent(BaseModel):
    """投递 Job 进入终态时发出的回执事件（冻结，跨进程序列化）。"""

    model_config = ConfigDict(frozen=True)

    job_id: str
    btih: str = ""
    status: Literal["succeeded", "failed", "cancelled"]
    title: str
    season: int | None = None
    episode: int | None = None
    error: str = ""


class ScanFailedEvent(BaseModel):
    """投递已落盘但扫库重试全部失败时发出的通知事件（冻结，经宿主通知引擎路由，无硬依赖）。"""

    model_config = ConfigDict(frozen=True)

    job_id: str
    title: str
    library_id: int
    attempts: int
    error: str = ""
