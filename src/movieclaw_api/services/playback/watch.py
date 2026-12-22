"""播放上报的**唯一**落点：观看状态 + webhook 事件 + 活动页实时注册表。

网页播放器（``/playback/progress``）与 Jellyfin 协议（``/Sessions/Playing*``）
两条入口都汇到这里，差别只在身份来源：这里的观看者来自 Web 登录会话，
Jellyfin 那边来自设备凭据；两边各自把协议形态翻译成 ``ClientInfo`` 与播放
单元后，其余三件事全部由本模块一次做完：

1. ``playback_state`` 落库（续播点、已看、播放次数、轨记忆），走
   ``movieclaw_playback.state`` 的同一套阈值三分支——「在浏览器里看了一半、
   换 Infuse 接着看」因此天然成立；
2. webhook 事件（started / stopped / completed / progress），否则配了推送的
   用户会发现「用 App 看有通知、用网页看没有」；
3. ``movieclaw_playback.activity`` 的实时注册表——活动页「正在播放」的数据源。
   曾经只有 Jellyfin 路由接了它，网页端播放在活动页上完全不可见（2026-09
   的用户反馈），收口到这里之后两条入口不可能再分叉。

实时注册表以 ``client.device_id`` 为锚。Jellyfin 设备天然带 DeviceId；网页端
由前端生成一个稳定的浏览器标识随上报带来（``web_client_info``），语义与
Jellyfin 客户端的 DeviceId 对齐。
"""

from __future__ import annotations

import re
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from movieclaw_api.i18n import t
from movieclaw_api.services import demo as demo_service
from movieclaw_api.services.playback import events as playback_events
from movieclaw_api.services.playback.completion import completion_options, completion_runtime_ms
from movieclaw_api.services.playback.track_context import unit_files_with_contexts
from movieclaw_db.models import LibraryFile, MediaItem, PlaybackLog, PlaybackState
from movieclaw_db.models.base import utcnow
from movieclaw_playback import activity
from movieclaw_playback import state as playback_state
from movieclaw_playback.events import ClientInfo
from movieclaw_playback.state import Unit
from movieclaw_playback.streaming import stop_device_streams
from movieclaw_sdk.events import (
    PLAYBACK_COMPLETED,
    PLAYBACK_PROGRESS,
    PLAYBACK_STARTED,
    PLAYBACK_STOPPED,
)

#: 网页播放器在 webhook 与活动页里的客户端名。与 Jellyfin 客户端上报的 name
#: 同一位置，下游据此区分「这次播放来自哪儿」。
WEB_CLIENT_NAME = "MovieClaw Web"

#: 原生 App 与网页共用同一套登录会话与上报接口，只能靠 User-Agent 区分：App 的每个请求都带
#: ``MovieClaw-<平台>/<版本> (<机型>; <系统> <系统版本>; build <构建号>)``。
#: 平台 → (客户端名, 认不出机型时的设备名)。
_APP_CLIENTS: dict[str, tuple[str, str]] = {
    "iOS": ("MovieClaw iOS", "iPhone"),
    "tvOS": ("MovieClaw Apple TV", "Apple TV"),
    # Mac 的机型位报的是 uname 的 arm64 / x86_64，认不出具体型号，设备名统一叫「Mac」
    "macOS": ("MovieClaw Mac", "Mac"),
    "Android": ("MovieClaw Android", "Android"),
    "AndroidTV": ("MovieClaw Android TV", "Android TV"),
    "HarmonyOS": ("MovieClaw HarmonyOS", "HarmonyOS"),
}
_APP_USER_AGENT = re.compile(
    r"MovieClaw-(?P<platform>iOS|tvOS|macOS|AndroidTV|Android|HarmonyOS)/(?P<version>[0-9A-Za-z._+-]+)"
)
_APP_SYSTEM = re.compile(r"\b(?P<os>iOS|iPadOS|tvOS|macOS|Android) (?P<version>[0-9.]+)")
#: 鸿蒙的 osFullName 是 ``OpenHarmony-7.0.0.111``（连字符分隔），与上面空格分隔的
#: 系统名分开匹配；OpenHarmony 对外展示统一写作 HarmonyOS。
_HARMONY_SYSTEM = re.compile(r"\b(?P<os>OpenHarmony|HarmonyOS)[- ](?P<version>[0-9.]+)")
_HARMONY_OS_LABEL = "HarmonyOS"
#: UA 括号里的第一段机型位（Android 报的是 ``Build.MODEL``，如「Pixel 9」）
_APP_MODEL = re.compile(r"MovieClaw-[^/]+/\S+ \((?P<model>[^;)]+);")

#: 网页端设备标识的命名空间前缀：与 Jellyfin 设备 id 同在一张注册表里，
#: 加前缀避免两类标识意外撞车。
_WEB_DEVICE_PREFIX = "web-"

#: ``playback.progress`` 事件的节流：每单元最多 30 秒一条。播放器每 10 秒一次
#: 心跳，不节流会把 webhook 刷屏。键是 (item, season, episode)，量级 = 在播单元数。
_PROGRESS_EMIT_INTERVAL = 30.0
_progress_last_emit: dict[Unit, float] = {}


def _progress_throttled(unit: Unit) -> bool:
    """True = 本次进度不发事件；未被节流时顺带记下本次时间。"""
    now = time.monotonic()
    last = _progress_last_emit.get(unit)
    if last is not None and now - last < _PROGRESS_EMIT_INTERVAL:
        return True
    _progress_last_emit[unit] = now
    return False


# ---------------------------------------------------------------------------
# 网页端的客户端身份
# ---------------------------------------------------------------------------

_BROWSERS: tuple[tuple[str, str], ...] = (
    ("Edg/", "Edge"),
    ("OPR/", "Opera"),
    ("Firefox/", "Firefox"),
    ("Chrome/", "Chrome"),
    ("Safari/", "Safari"),
)
_PLATFORMS: tuple[tuple[str, str], ...] = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("Macintosh", "macOS"),
    ("CrOS", "ChromeOS"),
    ("Linux", "Linux"),
)
_DEVICE_ID_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def describe_user_agent(user_agent: str | None) -> str:
    """User-Agent → 给人看的设备名（「Safari · iPhone」）。

    只认最常见的几个浏览器与平台，认不出就退回「浏览器」。这是展示字段，
    不参与任何判定，不值得引一个 UA 解析库。
    """
    ua = user_agent or ""
    browser = next((name for needle, name in _BROWSERS if needle in ua), None) or t(
        "player.watch.browser"
    )
    platform = next((name for needle, name in _PLATFORMS if needle in ua), "")
    return f"{browser} · {platform}" if platform else browser


def web_device_id(
    raw: str | None, *, member_id: int, login_device_id: int | None = None
) -> str:
    """网页端 / App 的播放设备标识。

    - 用登录设备的凭证（新的网页会话、App）：挂在那台登录设备名下，``ld-<id>``
      （``login_devices.playback_device_id``）。活动页的「注销此设备」据此找到
      凭证，注销即连带停掉它正在播的流（docs/design/login-devices.md）；
    - 否则（升级前签发的旧网页会话、分享访客）：``web-<成员 id>-<浏览器 id>``，
      没带浏览器 id 就按成员兜底。浏览器 id 是客户端自报的，命名空间里带上成员
      id，成员就不可能用别人的浏览器 id 顶掉别人在活动页上的会话卡片。兜底键让
      老版本前端（或 sendBeacon 丢字段）的播放仍出现在活动页——代价是同一成员的
      两台浏览器会合并成一个会话，好过完全不可见。
    """
    if login_device_id is not None:
        return f"ld-{login_device_id}"
    cleaned = _DEVICE_ID_SAFE.sub("", raw or "")[:64]
    return f"{_WEB_DEVICE_PREFIX}{member_id}-{cleaned or 'browser'}"


def web_client_info(*, device_id: str, user_agent: str | None) -> ClientInfo:
    """网页播放器 / 原生 App 的客户端信息；``device_id`` 须已经过 :func:`web_device_id`。

    原生 App（iOS / Apple TV / Mac / Android / HarmonyOS）按 User-Agent 认出来，记成
    「MovieClaw iOS · iPhone · iOS 26.0」这样的客户端名与设备名并带上 App 版本，
    活动页与 webhook 不再把它当成「MovieClaw Web · 浏览器」。
    """
    ua = user_agent or ""
    app = _APP_USER_AGENT.search(ua)
    if app is not None:
        client_name, fallback_device = _APP_CLIENTS[app["platform"]]
        device = fallback_device
        if app["platform"] == "iOS":
            device = next((name for needle, name in _PLATFORMS if needle in ua), fallback_device)
        elif app["platform"].startswith("Android") or app["platform"] == "HarmonyOS":
            # Android / 鸿蒙的机型才是有用的设备名；占位的系统名与客户端名重复
            model = _APP_MODEL.search(ua)
            if model is not None and model["model"].strip():
                device = model["model"].strip()
        system = _APP_SYSTEM.search(ua) or _HARMONY_SYSTEM.search(ua)
        if system is not None:
            os_name = _HARMONY_OS_LABEL if system["os"] == "OpenHarmony" else system["os"]
            # 设备名与系统名相同（Android、鸿蒙占位名）时只写一次：「Android 16」而不是
            # 「Android · Android 16」
            os_label = f"{os_name} {system['version']}"
            device = os_label if device == os_name else f"{device} · {os_label}"
        return ClientInfo(
            name=client_name,
            device_name=device,
            device_id=device_id,
            version=app["version"],
        )
    return ClientInfo(
        name=WEB_CLIENT_NAME,
        device_name=describe_user_agent(user_agent),
        device_id=device_id,
    )


# ---------------------------------------------------------------------------
# 播放日志（playback_log）：每场播放一行
# ---------------------------------------------------------------------------

#: 进度增量按墙钟封顶：两次上报之间最多只可能看了「间隔这么久」，多出来的是 seek
#: 跳过的区间。余量吸收网络抖动（上报晚到一点不该吃掉下一段的观看时长）。
#: 曾经是「单次增量超过两分钟视为 seek」的固定上限：两分钟以内的来回拖动全被当成
#: 观看累加（NAS 实测一行 59 秒的播放记了 15 分钟），心跳疏的客户端正常播放超过
#: 两分钟的一段又被整段丢弃。
_WATCH_CLOCK_SLACK_MS = 2_000

#: 同一设备同一单元的重复「开始」（seek、暂停后恢复、换源重协商都会再发
#: Playing）在这个窗口内视为同一场，不另开一行；与实时注册表的保鲜期同值。
_LOG_REUSE_SECONDS = activity.SESSION_TTL_SECONDS


async def _open_log(
    session: AsyncSession, unit: Unit, *, member_id: int, device_id: str
) -> PlaybackLog | None:
    """该设备在该单元上尚未收口的最近一行。"""
    return (
        await session.execute(
            select(PlaybackLog)
            .where(
                PlaybackLog.member_id == member_id,
                PlaybackLog.device_id == device_id,
                PlaybackLog.media_item_id == unit[0],
                PlaybackLog.season_number == unit[1],
                PlaybackLog.episode_number == unit[2],
                PlaybackLog.ended_at.is_(None),  # type: ignore[union-attr]
                # 本机播放的观看记录（离线补传）是另一条通道，按编号合并；实时上报不往它上面接
                PlaybackLog.viewing_id.is_(None),  # type: ignore[union-attr]
            )
            .order_by(PlaybackLog.id.desc())  # type: ignore[union-attr]
            .limit(1)
        )
    ).scalar_one_or_none()


async def _close_stale_logs(session: AsyncSession, *, member_id: int, device_id: str, now) -> None:
    """同一设备换片时把此前没收到停止的行收口：结束时间取最后一次心跳。"""
    rows = (
        await session.execute(
            select(PlaybackLog).where(
                PlaybackLog.member_id == member_id,
                PlaybackLog.device_id == device_id,
                PlaybackLog.ended_at.is_(None),  # type: ignore[union-attr]
            )
        )
    ).scalars()
    for row in rows:
        row.ended_at = row.last_seen_at
        row.updated_at = now


async def _start_log(
    session: AsyncSession,
    unit: Unit,
    *,
    member_id: int,
    client: ClientInfo,
    position_ms: int,
    now,
) -> PlaybackLog:
    """开一行新日志；片名与形态快照进来，条目删了统计仍成立。"""
    item = await session.get(MediaItem, unit[0])
    row = PlaybackLog(
        member_id=member_id,
        media_item_id=unit[0],
        kind=item.kind if item else "movie",
        title=item.title if item else "",
        season_number=unit[1],
        episode_number=unit[2],
        device_id=client.device_id,
        client=client.name,
        device_name=client.device_name,
        started_at=now,
        last_seen_at=now,
        start_position_ms=position_ms,
        end_position_ms=position_ms,
    )
    session.add(row)
    return row


async def _log_start(
    session: AsyncSession, unit: Unit, *, member_id: int, client: ClientInfo, position_ms: int
) -> None:
    member_id = demo_service.account_member_id(member_id)
    now = utcnow()
    current = await _open_log(session, unit, member_id=member_id, device_id=client.device_id)
    if current is not None and (now - current.last_seen_at).total_seconds() < _LOG_REUSE_SECONDS:
        # 同一场里的重复开始：只续保鲜，不另开一行
        current.last_seen_at = now
        current.updated_at = now
        return
    await _close_stale_logs(session, member_id=member_id, device_id=client.device_id, now=now)
    await _start_log(
        session, unit, member_id=member_id, client=client, position_ms=position_ms, now=now
    )


async def _log_progress(
    session: AsyncSession,
    unit: Unit,
    *,
    member_id: int,
    client: ClientInfo,
    position_ms: int | None,
    stopped: bool,
    completed: bool,
) -> PlaybackLog:
    member_id = demo_service.account_member_id(member_id)
    now = utcnow()
    row = await _open_log(session, unit, member_id=member_id, device_id=client.device_id)
    if row is None:
        # 丢了开始包（Jellyfin 只发 Progress、或服务刚重启）：就地开行
        row = await _start_log(
            session,
            unit,
            member_id=member_id,
            client=client,
            position_ms=position_ms or 0,
            now=now,
        )
    if position_ms is not None:
        delta = position_ms - row.end_position_ms
        if delta > 0:
            elapsed_ms = int((now - row.last_seen_at).total_seconds() * 1000)
            row.watched_ms += min(delta, max(elapsed_ms, 0) + _WATCH_CLOCK_SLACK_MS)
        row.end_position_ms = position_ms
    row.last_seen_at = now
    row.updated_at = now
    row.completed = row.completed or completed
    if stopped:
        row.ended_at = now
    return row


# ---------------------------------------------------------------------------
# 上报入口（两条协议共用）
# ---------------------------------------------------------------------------


def end_session(device_id: str) -> None:
    """停止播放：先停掉该设备仍在读盘的取流，再结束实时会话。

    停止上报不代表播放器已经关闭此前发出的 Range 连接（VidHub 尤其），不先
    取消会让机械盘继续为已退出的播放器预读；播放失败的停止同样要走这里，
    否则活动页会按保鲜期继续显示一台已不存在的设备在播放。
    """
    stop_device_streams(device_id)
    activity.report_stop(device_id)


def report_heartbeat(
    unit: Unit,
    *,
    member_id: int,
    client: ClientInfo,
    position_ms: int | None,
    paused: bool | None,
) -> None:
    """只刷新实时会话、不落库的心跳（暂停事件等不带位置的上报）。

    ``position_ms`` / ``paused`` 为 None 表示本次没带该字段，实时会话保持原值。
    """
    activity.report_progress(
        client.device_id,
        member_id=member_id,
        client=client,
        unit=unit,
        position_ms=position_ms,
        paused=paused,
    )


async def restore_session_from_stream(
    session: AsyncSession, unit: Unit, *, member_id: int, client: ClientInfo
) -> None:
    """取流到达但设备没有实时会话：仅按近期未结束的播放日志恢复会话。

    典型场景是服务重启：Infuse 正常播放阶段不发心跳，重启后只有源源不断的
    Range 取流，活动页却看不到它。同成员、设备、单元尚未收口且仍在会话
    保鲜期内的 ``playback_log`` 才能证明近期上报过播放。没有这份证据就等
    下一次播放上报：GET 也可能只是详情页预缓存，续播点不能证明正在播放。
    调用方只在 :func:`activity.has_session` 为假时进来，Range 连接很密，
    不能每条都查库。
    """
    row = await _open_log(session, unit, member_id=member_id, device_id=client.device_id)
    if (
        row is None
        or (utcnow() - row.last_seen_at).total_seconds() >= activity.SESSION_TTL_SECONDS
    ):
        return
    activity.restore_session(
        client.device_id,
        member_id=member_id,
        client=client,
        unit=unit,
        position_ms=row.end_position_ms,
        started_at=row.started_at,
    )


def _played_files(files: list[LibraryFile], file_id: int | None) -> list[LibraryFile]:
    """正在放的那个版本；上报没说是哪个（或已不在位）就给这个单元的全部在位文件。"""
    if file_id is None:
        return files
    return [f for f in files if f.id == file_id] or files


async def record_start(
    session: AsyncSession,
    unit: Unit,
    *,
    member_id: int,
    client: ClientInfo,
    audio_track: str | None = None,
    subtitle_track: str | None = None,
    file_id: int | None = None,
) -> PlaybackState:
    """开始播放：建实时会话、play_count +1、刷新最近播放时间，并发 ``playback.started``。

    计数点放在开始而不是结束——关页面不会发任何信号，放结束会漏计（这也是
    Jellyfin 的取舍，见 movieclaw_playback.progress 模块文档）。
    ``file_id`` 是正在放的版本（知道就给），用来判断上报的轨是不是它的默认挑选。
    """
    activity.report_start(client.device_id, member_id=member_id, client=client, unit=unit)
    row = await playback_state.record_playback_start(session, unit, member_id=member_id)
    if playback_state.track_report_changes(
        row, audio_track=audio_track, subtitle_track=subtitle_track
    ):
        # 轨和已记的不同才要判断是不是默认挑选；开始上报本身不取文件，只在这时取一次
        # （默认轨策略的上下文随文件同一条 SQL 取出）
        files, contexts = await unit_files_with_contexts(session, unit)
        playback_state.apply_track_selection(
            row,
            audio_track=audio_track,
            subtitle_track=subtitle_track,
            files=_played_files(files, file_id),
            contexts=contexts,
        )
    # 起点记续播位置：有续播点就接着播（含看完后重看到一半的），没有就从头
    await _log_start(session, unit, member_id=member_id, client=client, position_ms=row.position_ms)
    # 「开始播放」随这次提交成立（domain-events.md §8）：Webhook、插件（如网盘预探下一集）都订它
    await playback_events.publish_playback(
        session, PLAYBACK_STARTED, unit, row, member_id=member_id, client=client, file_id=file_id
    )
    await session.commit()
    return row


async def record_progress(
    session: AsyncSession,
    unit: Unit,
    *,
    member_id: int,
    client: ClientInfo,
    position_ms: int | None,
    stopped: bool,
    paused: bool | None = None,
    audio_track: str | None = None,
    subtitle_track: str | None = None,
    file_id: int | None = None,
) -> PlaybackState:
    """进度上报（心跳与停止同入口，按阈值三分支落库）。

    ``position_ms=None`` 表示客户端没报位置（视同播到结尾，标已看），与报 0
    （拖回开头）语义不同——这条区分由 ``resolve_progress`` 承担，本层原样透传。
    Jellyfin 侧不带位置的心跳不该走到这里，用 :func:`report_heartbeat`。
    ``file_id`` 同 :func:`record_start`。
    """
    if stopped:
        end_session(client.device_id)
    else:
        activity.report_progress(
            client.device_id,
            member_id=member_id,
            client=client,
            unit=unit,
            position_ms=position_ms,
            paused=paused,
        )
    # 片长与轨选择判断共用同一次取文件（心跳很频繁，不为判断轨多查一次库）：
    # 判断要的默认轨策略上下文（库语言、原始语言）也随文件同一条 SQL 取出
    files, contexts = await unit_files_with_contexts(session, unit)
    # 片长按正在放的那个版本算：多版本（影院版 120 分钟 / 加长版 180 分钟）
    # 混用别的版本的片长当分母，加长版看到 110 分钟会被误判为看过 90%、
    # 标已看并清掉续播点
    played_files = _played_files(files, file_id)
    runtime_ms = await completion_runtime_ms(session, unit, files, file_id=file_id)
    completion_percent, completion_position_ms = await completion_options(
        session, played_files, runtime_ms, file_id=file_id
    )
    row, newly_played = await playback_state.record_playback_progress(
        session,
        unit,
        member_id=member_id,
        position_ms=position_ms,
        runtime_ms=runtime_ms,
        completion_percent=completion_percent,
        completion_position_ms=completion_position_ms,
        preserve_unknown_runtime=file_id is not None and runtime_ms is None,
    )
    playback_state.apply_track_selection(
        row,
        audio_track=audio_track,
        subtitle_track=subtitle_track,
        files=played_files,
        contexts=contexts,
    )
    watch_log = await _log_progress(
        session,
        unit,
        member_id=member_id,
        client=client,
        position_ms=position_ms,
        stopped=stopped,
        completed=newly_played,
    )
    # 停止发 stopped；本次刚翻转为已看追加 completed（心跳也可能触发翻转——
    # 播过 90% 直接关页面就是这条路径）；普通心跳按单元节流发 progress。都随这次提交成立
    emit_progress = not stopped and not newly_played and not _progress_throttled(unit)
    for event, hit in (
        (PLAYBACK_STOPPED, stopped),
        (PLAYBACK_COMPLETED, newly_played),
        (PLAYBACK_PROGRESS, emit_progress),
    ):
        if hit:
            await playback_events.publish_playback(
                session,
                event,
                unit,
                row,
                member_id=member_id,
                client=client,
                duration_ms=runtime_ms,
                file_id=file_id,
                completed=newly_played,
                watch_log=watch_log,
            )
    await session.commit()
    return row
