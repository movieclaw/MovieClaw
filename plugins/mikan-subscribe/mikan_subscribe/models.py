"""核心数据模型与 API 载荷定义。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


AnimeCategory = Literal["jp", "cn"]


class Subscription(BaseModel):
    """单部番剧订阅规则（存于 scope='sub:<id>' 的 config 键）。"""

    id: str
    category: AnimeCategory = "jp"
    enabled: bool = True
    completed: bool = False
    mikan_bangumi_id: str = ""
    subgroup_id: str = ""
    subgroup_name: str = ""
    rss_url: str

    title: str
    year: int | None = None
    tmdb_id: int | None = None
    bgm_id: int | None = None
    poster_url: str = ""

    season: int | None = Field(default=None, ge=0, le=99)
    start_episode: int = Field(default=1, ge=1)
    episode_offset: int = 0
    include_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    exclude_batch: bool = True

    target_dir_id: str = ""
    library_id: int | None = None
    created_at: int = 0
    updated_at: int = 0

    def show_dir_name(self) -> str:
        clean = sanitize_segment(self.title) or self.id
        if self.year:
            return f"{clean} ({self.year})"
        return clean

    def season_dir_name(self, season: int | None = None) -> str:
        s = season if season is not None else (self.season if self.season is not None else 1)
        return "Specials" if s == 0 else f"Season {s:02d}"

    def episode_stem(self, episode: int, season: int | None = None) -> str:
        base = self.show_dir_name()
        s = season if season is not None else (self.season if self.season is not None else 1)
        return f"{base} - S{s:02d}E{episode:02d}"


class SubscriptionSummary(BaseModel):
    """全局索引（subs:index）中的轻量摘要。"""

    id: str
    category: AnimeCategory = "jp"
    title: str
    year: int | None = None
    season: int | None = None
    subgroup_name: str = ""
    poster_url: str = ""
    enabled: bool = True
    completed: bool = False
    max_episode: int = 0
    delivered_count: int = 0
    updated_at: int = 0


class SubscriptionCreateRequest(BaseModel):
    """创建订阅请求体。"""

    rss_url: str = Field(..., min_length=8)
    title: str = Field(..., min_length=1, max_length=200)
    category: AnimeCategory = "jp"
    year: int | None = Field(default=None, ge=1900, le=2100)
    tmdb_id: int | None = Field(default=None, ge=1)
    bgm_id: int | None = Field(default=None, ge=1)
    mikan_bangumi_id: str = ""
    subgroup_id: str = ""
    subgroup_name: str = ""
    poster_url: str = ""
    season: int | None = Field(default=None, ge=0, le=99)
    start_episode: int = Field(default=1, ge=1)
    episode_offset: int = 0
    include_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    exclude_batch: bool = True
    target_dir_id: str = ""
    library_id: int | None = Field(default=None, ge=1)
    enabled: bool = True


class SubscriptionUpdateRequest(BaseModel):
    """更新订阅请求体（所有字段可选）。"""

    category: AnimeCategory | None = None
    enabled: bool | None = None
    completed: bool | None = None
    rss_url: str | None = Field(default=None, min_length=8)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    year: int | None = Field(default=None, ge=1900, le=2100)
    tmdb_id: int | None = Field(default=None, ge=1)
    bgm_id: int | None = Field(default=None, ge=1)
    subgroup_name: str | None = None
    poster_url: str | None = None
    season: int | None = Field(default=None, ge=0, le=99)
    start_episode: int | None = Field(default=None, ge=1)
    episode_offset: int | None = None
    include_keywords: list[str] | None = None
    exclude_keywords: list[str] | None = None
    exclude_batch: bool | None = None
    target_dir_id: str | None = None
    library_id: int | None = None


class PreviewRssRequest(BaseModel):
    """添加页实时预览解析与改名效果。"""

    rss_url: str = Field(..., min_length=8)
    category: AnimeCategory = "jp"
    title: str = Field(default="", max_length=200)
    year: int | None = None
    season: int | None = Field(default=None, ge=0, le=99)
    start_episode: int = Field(default=1, ge=1)
    episode_offset: int = 0
    include_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    exclude_batch: bool = True


class DeliverRequestedEvent(BaseModel):
    """插件事件：请求 pan-deliver 投递单集资源（字段与 pan-deliver DeliveryNote 对齐，冻结）。"""

    model_config = ConfigDict(frozen=True)

    link: str
    title: str
    media_type: Literal["auto", "movie", "tv"] = "tv"
    year: int | None = None
    tmdb_id: int | None = None
    target_directory_id: str | None = None
    poster_url: str | None = None
    directory_name: str
    season: int | None = 1
    episode: int | None = None
    revision: int | None = None
    library_id: int | None = None


class DeliveryFinishedEvent(BaseModel):
    """跨插件回执事件：接收 pan-deliver.delivery-finished 终态通知（冻结）。"""

    model_config = ConfigDict(frozen=True)

    job_id: str
    btih: str = ""
    status: Literal["succeeded", "failed", "cancelled"]
    title: str
    season: int | None = None
    episode: int | None = None
    error: str = ""


class EpisodeLandedEvent(BaseModel):
    """插件事件：单集入库完成（冻结，跨进程序列化）。"""

    model_config = ConfigDict(frozen=True)

    title: str
    season: int
    episode: int
    season_pad: str
    episode_pad: str
    subgroup: str
    file_name: str


class DeliveryFailedEvent(BaseModel):
    """插件事件：投递失败告警（冻结，跨进程序列化）。"""

    model_config = ConfigDict(frozen=True)

    title: str
    episode: int | None = None
    subgroup: str = ""
    reason: str


@dataclass(frozen=True)
class RssItem:
    """从 Mikan RSS 解析出的单条资源。"""

    title: str
    btih: str
    magnet: str
    torrent_url: str
    episode_url: str
    pub_date: str
    size_bytes: int


@dataclass(frozen=True)
class ParsedEpisode:
    """从字幕组发布标题解析出的结构化集数信息。"""

    raw_episode: int
    revision: int = 1
    is_special: bool = False
    is_batch: bool = False


HistoryStatus = Literal[
    "delivered",
    "pending",
    "skipped",
    "failed",
    "retry_pending",
    "queued",
    "season_unresolved",
    "give_up",
]


def sanitize_segment(name: str) -> str:
    """清理单段目录/文件名中不合法字符（与宿主/115/pan-deliver 口径一致）。"""
    text = str(name or "").strip()
    for ch in ("/", "\\", ":", "*", "?", '"', "<", ">", "|", "%"):
        text = text.replace(ch, " ")
    return " ".join(text.split()).strip(". ")
