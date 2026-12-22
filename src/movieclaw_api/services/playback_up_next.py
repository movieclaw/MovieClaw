"""媒体库首页「接下来继续」的业务查询。

这一块回答的是**"现在点哪个能接着放"**，不是"我最近看了什么"。后者是后视镜：
看完的片摆在首页最贵的位置上，除了陈述事实什么也做不了；而看完一集之后，
用户真正要干的事是看下一集——旧版卡片写着「S01E03 已看完」，他得点进剧、
找到季、滚到 E04，三步。

整套规则只有一条：

    展示单元 = 从锚点起、按季集正序，第一个**没看完**且**文件在位**的单元；
    一个都没有就不出这张卡。

锚点是这部作品最近播放过的那个单元。这一条规则自然覆盖了全部情形，不需要
分电影/剧集写分支：

- 电影没看完 → 锚点就是 (0,0) 本身，继续看；
- 电影看完了 → 后面没有单元了，卡片消失；
- 剧集当前集没看完 → 锚点本身，继续看（**不跳下一集**）；
- 剧集当前集看完了 → 往后第一个没看完的，通常就是下一集；
- 整部剧看完 → 消失；之后新入库一集，它自己回来——这正是「接下来」该有的语义。
- 看完后又重看到一半（``played`` 仍为真、带续播点）→ 同「没看完」，停在这一单元接着看。

**"看完"只认 ``played``**，不认"碰过"。旧版判"看过"用的是
``played OR last_played_at 非空``，那条口径放在这里会出错：先看了 E04 一半、
又回头补完 E03，锚点变成 E03，而 E04 因为"碰过"被跳掉，卡片指向 E05——
用户看了一半的那集反而回不去了。把没播完的单元算作"能接着看"，正是这块的本职。

Jellyfin 只负责把播放事实写进 ``playback_state``；首页直接读领域表，不反向
调用协议接口。查询收紧到当前账号可见、文件仍在位的库，权限变更或文件丢失后
不继续泄露条目。

**按设备收窄**（``device_id``）：iOS 标签栏上的「接着看」条说的是「这台手机
刚才在看什么」，不该把 Infuse、电视上的播放顶上来。``playback_state`` 是按人
合并的事实，标不出设备，所以这时锚点改从 ``playback_log``（每场一行、带设备
标识）取：只认这台设备播过的作品、按它在这台设备上最近一次播放排序。展示
单元与进度仍读 ``playback_state``——别的设备把这一集看完了，这里照样接下一集，
进度是人的事实，不是设备的。媒体库首页那一行不传，照旧跨设备。

**从这一行拿掉**（``continue_dismissed``）：清理插件 / 用户说「这部别再摆在这儿」。
判定是**作品级**的：这部作品任一行带着它，整部作品就不出卡——不当成已看、不往后
跳下一集，按设备收窄时也一样（隐藏是人的意愿，不是设备的）。标记只能写在作品
当前的跨设备锚点上（:func:`continue_anchor`，写入时在事务里校验，否则冲突），
比隐藏时间新的真实播放事实会清掉整部作品的标记（``movieclaw_playback.state.
note_playback``），卡片自然回来；早于隐藏的旧事实晚到不会。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from movieclaw_api.i18n.content import (
    display_genres,
    display_overview,
    display_title,
    in_reader_language,
)
from movieclaw_api.schemas.playback import UpNextItemView
from movieclaw_api.services import demo as demo_service
from movieclaw_api.services import playback_progress
from movieclaw_api.services.library.thumbs import primary_aspect
from movieclaw_api.services.media_scrape import asset_version
from movieclaw_api.services.tmdb_images import tmdb_image_url
from movieclaw_db.models import (
    Library,
    LibraryFile,
    MediaEpisode,
    MediaItem,
    MediaMetadata,
    PlaybackLog,
    PlaybackState,
)
from movieclaw_db.rowvalues import tuple_in
from movieclaw_media.models import MediaKind

#: 锚点最多往回扫几部作品。全都看完的用户理论上要扫遍整张表才找得到那一部
#: 没看完的；给它一个地平线，代价是"比这 200 部都更久以前看的那一部半截片"
#: 不再出现在首页——它本来也已经不是"接下来"了。
_ANCHOR_SCAN = 200

#: 按批取库存与观看状态时每批至少几个锚点（每批取 limit 的两倍，留出整部看完、
#: 文件不在位这些出不了卡的锚点的余量；limit 很小时也不至于一批只取一两部）
_ANCHOR_BATCH_MIN = 20

#: 季集单元的排序键。``(季, 集)`` 字典序，与库存行、角标口径同一套
Unit = tuple[int, int]


@dataclass(frozen=True)
class _Anchor:
    """一部作品最近播放的那个单元——决定"从哪往后找"和"排在第几张"。"""

    media_item_id: int
    unit: Unit
    last_played_at: datetime


async def _anchors(
    session: AsyncSession, member_id: int, device_id: str | None = None
) -> list[_Anchor]:
    """每部作品最近播放的单元，最近的在前。

    在库内按作品取最新一行，避免连看一整季时同一部剧铺满整行。哨兵单元
    （整剧 ``(-1,-1)`` 的收藏行）不是播放事实，排除在外。给了 ``device_id``
    就只看这台设备的播放日志（见模块说明「按设备收窄」）。
    """
    if device_id is not None:
        return await _device_anchors(session, member_id, device_id)
    ranked = _ranked_states(member_id)
    rows = (
        await session.execute(
            select(
                ranked.c.media_item_id,
                ranked.c.season_number,
                ranked.c.episode_number,
                ranked.c.last_played_at,
            )
            .where(ranked.c.item_rank == 1)
            .order_by(ranked.c.last_played_at.desc(), ranked.c.media_item_id.asc())
            .limit(_ANCHOR_SCAN)
        )
    ).all()
    return [
        _Anchor(int(item_id), (int(season), int(episode)), played_at)
        for item_id, season, episode, played_at in rows
        if played_at is not None
    ]


def _ranked_states(member_id: int, media_item_id: int | None = None):
    """锚点的唯一口径：按作品给状态行排名，``item_rank == 1`` 即锚点。

    ``last_played_at`` 倒序、id 倒序；从没播过的行与哨兵单元（整剧 / 整季收藏行）
    不是播放事实，排除在外。首页出卡与「接下来继续」隐藏的写入校验共用它，免得两处漂移。
    """
    statement = select(
        PlaybackState.media_item_id.label("media_item_id"),  # type: ignore[attr-defined]
        PlaybackState.season_number.label("season_number"),
        PlaybackState.episode_number.label("episode_number"),
        PlaybackState.last_played_at.label("last_played_at"),
        func.row_number()
        .over(
            partition_by=PlaybackState.media_item_id,
            order_by=(PlaybackState.last_played_at.desc(), PlaybackState.id.desc()),
        )
        .label("item_rank"),
    ).where(
        PlaybackState.member_id == member_id,
        PlaybackState.last_played_at.is_not(None),  # type: ignore[union-attr]
        PlaybackState.season_number >= 0,
        PlaybackState.episode_number >= 0,
    )
    if media_item_id is not None:
        statement = statement.where(PlaybackState.media_item_id == media_item_id)
    return statement.subquery()


async def continue_anchor(session: AsyncSession, member_id: int, media_item_id: int) -> Unit | None:
    """这部作品当前的跨设备锚点单元 (季, 集)；从没播过为 None。

    「接下来继续」隐藏是作品级意图，只能落在这一行上：别的设备在预览之后播了下一集，
    锚点就变了，按旧那一集写的隐藏应当冲突而不是"成功但卡片还在"（playback_sync）。
    """
    ranked = _ranked_states(member_id, media_item_id)
    row = (
        await session.execute(
            select(ranked.c.season_number, ranked.c.episode_number).where(ranked.c.item_rank == 1)
        )
    ).first()
    return (int(row[0]), int(row[1])) if row else None


async def _device_anchors(session: AsyncSession, member_id: int, device_id: str) -> list[_Anchor]:
    """同 :func:`_anchors`，但锚点取自这台设备的播放日志。

    一场播放一行，时间用 ``last_seen_at``（最近一次进度上报）：看了两小时的那场
    比刚点开又退出的那场更"最近"，与状态表 ``last_played_at`` 随进度刷新同一口径。
    """
    ranked = (
        select(
            PlaybackLog.media_item_id.label("media_item_id"),
            PlaybackLog.season_number.label("season_number"),
            PlaybackLog.episode_number.label("episode_number"),
            PlaybackLog.last_seen_at.label("last_played_at"),
            func.row_number()
            .over(
                partition_by=PlaybackLog.media_item_id,
                order_by=(PlaybackLog.last_seen_at.desc(), PlaybackLog.id.desc()),
            )
            .label("item_rank"),
        )
        .where(
            PlaybackLog.member_id == demo_service.account_member_id(member_id),
            PlaybackLog.device_id == device_id,
            PlaybackLog.season_number >= 0,
            PlaybackLog.episode_number >= 0,
        )
        .subquery()
    )
    rows = (
        await session.execute(
            select(
                ranked.c.media_item_id,
                ranked.c.season_number,
                ranked.c.episode_number,
                ranked.c.last_played_at,
            )
            .where(ranked.c.item_rank == 1)
            .order_by(ranked.c.last_played_at.desc(), ranked.c.media_item_id.asc())
            .limit(_ANCHOR_SCAN)
        )
    ).all()
    return [
        _Anchor(int(item_id), (int(season), int(episode)), played_at)
        for item_id, season, episode, played_at in rows
    ]


async def _in_place_units(
    session: AsyncSession, item_ids: list[int], visible_library_ids: set[int] | None
) -> dict[int, dict[Unit, int]]:
    """作品 → {季集单元: 落点库}。只要在位文件，且库对当前身份可见。

    同一集的多个版本（1080p / 2160p）会有多行；落点库按媒体库首页的展示顺序
    取第一个，保证卡片有稳定、可访问的详情落点。按 ``media_item_id IN (...)``
    取数打的是 ``ix_library_file_browse_unit`` 的前缀，只扫这几部作品的库存行，
    不会为整张台账建临时索引。
    """
    if not item_ids:
        return {}
    statement = (
        select(
            LibraryFile.media_item_id,
            LibraryFile.season_number,
            LibraryFile.episode_number,
            Library.id,
        )
        .join(Library, Library.id == LibraryFile.library_id)
        .where(
            LibraryFile.media_item_id.in_(item_ids),  # type: ignore[attr-defined]
            # 在位口径：失联与待回收的都不算"能接着看"。走 in_place() 而不是
            # 裸比较——它是全站共享的唯一判别，将来加状态时消费方零改动
            LibraryFile.in_place(),
            LibraryFile.season_number >= 0,
            LibraryFile.episode_number >= 0,
        )
        .order_by(Library.sort_order.asc(), Library.id.asc())
    )
    if visible_library_ids is not None:
        statement = statement.where(Library.id.in_(visible_library_ids))  # type: ignore[attr-defined]

    units: dict[int, dict[Unit, int]] = {}
    for item_id, season, episode, library_id in (await session.execute(statement)).all():
        by_unit = units.setdefault(int(item_id), {})
        by_unit.setdefault((int(season), int(episode)), int(library_id))
    return units


async def _states(
    session: AsyncSession, member_id: int, item_ids: list[int]
) -> dict[tuple[int, Unit], tuple[bool, int]]:
    """(作品, 单元) → (看完了吗, 续播点毫秒)。"""
    if not item_ids:
        return {}
    rows = (
        await session.execute(
            select(
                PlaybackState.media_item_id,
                PlaybackState.season_number,
                PlaybackState.episode_number,
                PlaybackState.played,
                PlaybackState.position_ms,
            ).where(
                PlaybackState.member_id == member_id,
                PlaybackState.media_item_id.in_(item_ids),  # type: ignore[attr-defined]
            )
        )
    ).all()
    return {
        (int(item_id), (int(season), int(episode))): (bool(played), int(position or 0))
        for item_id, season, episode, played, position in rows
    }


async def _dismissed(session: AsyncSession, member_id: int, item_ids: list[int]) -> set[int]:
    """这批作品里被从「接下来继续」拿掉的：任一行带着 ``continue_dismissed``。

    作品级判定，跨设备与按设备收窄同一口径。标记只会写在当时的锚点上，比隐藏新的
    播放事实会清掉整部作品的标记，所以"还带着标记"就是"隐藏之后没有新的播放"——
    迟到的旧事实把较早那一集顶成锚点时，隐藏照样成立。
    """
    if not item_ids:
        return set()
    rows = await session.execute(
        select(PlaybackState.media_item_id)
        .where(
            PlaybackState.member_id == member_id,
            PlaybackState.media_item_id.in_(item_ids),  # type: ignore[attr-defined]
            PlaybackState.continue_dismissed.is_(True),  # type: ignore[attr-defined]
        )
        .distinct()
    )
    return {int(item_id) for (item_id,) in rows.all()}


def _unfinished(state: tuple[bool, int] | None) -> bool:
    """没看完，或看完后重看到一半（有续播点，已看标记保留）——都还能接着看。"""
    return state is None or not state[0] or state[1] > 0


async def up_next_items(
    session: AsyncSession,
    *,
    member_id: int,
    visible_library_ids: set[int] | None,
    limit: int,
    device_id: str | None = None,
) -> list[UpNextItemView]:
    """一个账号"接下来该接着看"的卡片，最近动过的在前。

    ``device_id`` 给了就只从这台设备播过的作品里找（见模块说明「按设备收窄」）。
    """
    if visible_library_ids == set():
        return []

    anchors = await _anchors(session, member_id, device_id)
    if not anchors:
        return []

    # —— 一条规则：锚点起第一个没看完、且文件在位的单元 ——
    # 锚点按最近播放排好了序，卡片凑够 limit 张就停：库存与观看状态按批取，
    # 不为用不到的锚点把整部剧的文件行和观看行都读出来（一次全取是几千行，
    # 冷启动并发时逐行取数正是拖慢其它请求的大头）
    picks: list[tuple[_Anchor, Unit, int, int]] = []  # (锚点, 展示单元, 落点库, 后面还剩几个)
    states: dict[tuple[int, Unit], tuple[bool, int]] = {}
    batch_size = max(limit * 2, _ANCHOR_BATCH_MIN)
    for start in range(0, len(anchors), batch_size):
        batch = anchors[start : start + batch_size]
        item_ids = [a.media_item_id for a in batch]
        units_by_item = await _in_place_units(session, item_ids, visible_library_ids)
        states.update(await _states(session, member_id, item_ids))
        dismissed = await _dismissed(session, member_id, item_ids)
        for anchor in batch:
            available = units_by_item.get(anchor.media_item_id)
            # 拿掉的是整部作品：不往后找下一集
            if not available or anchor.media_item_id in dismissed:
                continue
            pending = sorted(
                unit
                for unit in available
                if unit >= anchor.unit and _unfinished(states.get((anchor.media_item_id, unit)))
            )
            if not pending:
                continue
            display = pending[0]
            picks.append((anchor, display, available[display], len(pending) - 1))
            if len(picks) >= limit:
                break
        if len(picks) >= limit:
            break
    if not picks:
        return []

    return await _hydrate(session, picks, states)


async def _hydrate(
    session: AsyncSession,
    picks: list[tuple[_Anchor, Unit, int, int]],
    states: dict[tuple[int, Unit], tuple[bool, int]],
) -> list[UpNextItemView]:
    """展示单元 → 卡片：条目档案、分集档案、真实时长。

    分集元数据必须按**展示单元**取而不是锚点：卡片指向下一集时，标题、剧照与
    时长都该是下一集的。第一版这里沿用了锚点，界面上表现为"E04 的卡片写着
    E03 的集名"。
    """
    item_ids = [anchor.media_item_id for anchor, _, _, _ in picks]
    rows = (
        await session.execute(
            select(
                MediaItem,
                MediaMetadata.poster_file,
                MediaMetadata.poster_width,
                MediaMetadata.poster_height,
                MediaMetadata.backdrop_file,
                MediaMetadata.runtime_minutes,
                MediaMetadata.logo_file,
                MediaMetadata.overview,
                MediaMetadata.genres,
                MediaMetadata.overview_translations,
                MediaMetadata.genre_ids,
                MediaMetadata.scrape_language,
            )
            .outerjoin(MediaMetadata, MediaMetadata.media_item_id == MediaItem.id)
            .where(MediaItem.id.in_(item_ids))  # type: ignore[attr-defined]
        )
    ).all()
    archive = {row[0].id: row for row in rows}

    # 分集档案与真实时长各批一次：展示单元散落在不同作品的不同季集上，
    # 逐张卡片查一次就是 N 次往返；按 (作品, 季, 集) 精确取，不把整部剧的
    # 分集与文件都读出来再在内存里筛
    wanted = [(anchor.media_item_id, unit[0], unit[1]) for anchor, unit, _, _ in picks]
    episodes = {
        (int(i), (int(s), int(e))): (name, runtime, still_file, still_path, overview)
        for i, s, e, name, runtime, still_file, still_path, overview in (
            await session.execute(
                select(
                    MediaEpisode.media_item_id,
                    MediaEpisode.season_number,
                    MediaEpisode.episode_number,
                    MediaEpisode.name,
                    MediaEpisode.runtime_minutes,
                    MediaEpisode.still_file,
                    MediaEpisode.still_path,
                    MediaEpisode.overview,
                ).where(
                    tuple_in(
                        (
                            MediaEpisode.media_item_id,
                            MediaEpisode.season_number,
                            MediaEpisode.episode_number,
                        ),
                        wanted,
                    )
                )
            )
        ).all()
    }
    durations = {
        (int(i), (int(s), int(e))): int(d or 0)
        for i, s, e, d in (
            await session.execute(
                select(
                    LibraryFile.media_item_id,
                    LibraryFile.season_number,
                    LibraryFile.episode_number,
                    func.max(LibraryFile.duration_seconds),
                )
                .where(
                    tuple_in(
                        (
                            LibraryFile.media_item_id,
                            LibraryFile.season_number,
                            LibraryFile.episode_number,
                        ),
                        wanted,
                    ),
                    LibraryFile.in_place(),
                )
                .group_by(
                    LibraryFile.media_item_id,
                    LibraryFile.season_number,
                    LibraryFile.episode_number,
                )
            )
        ).all()
    }

    result: list[UpNextItemView] = []
    for anchor, unit, library_id, ahead in picks:
        row = archive.get(anchor.media_item_id)
        if row is None:
            continue
        (
            item,
            poster_file,
            poster_width,
            poster_height,
            backdrop_file,
            item_runtime,
            logo_file,
            item_overview,
            genres,
            overview_translations,
            genre_ids,
            scrape_language,
        ) = row
        item_overview = display_overview(overview_translations, item_overview)
        if item.id is None:
            continue
        if poster_file:
            poster_url = f"/images/assets/{poster_file}?v={asset_version(poster_file)}"
        else:
            poster_url = tmdb_image_url(item.poster_path, "poster")
        if backdrop_file:
            backdrop_url = f"/images/assets/{backdrop_file}?v={asset_version(backdrop_file)}"
        else:
            backdrop_url = tmdb_image_url(item.backdrop_path, "backdrop")

        # 同条目详情页：本地 Logo 资产优先，没下载到就退回 TMDB（logo_path 为空串 =
        # TMDB 确认没有合适的 Logo）
        if logo_file:
            logo_url = f"/images/assets/{logo_file}?v={asset_version(logo_file)}"
        else:
            logo_url = tmdb_image_url(item.logo_path, "logo")
        # Logo 是库语言的文字图：片名以读者语言显示时不给，退回文字片名
        if in_reader_language(item):
            logo_url = None

        is_tv = item.kind == MediaKind.TV.value
        episode_name, episode_runtime, still_file, still_path, episode_overview = episodes.get(
            (item.id, unit), (None, None, None, None, None)
        )
        episode_still_url = None
        episode_still_original_url = None
        if is_tv:
            if still_file:
                episode_still_url = f"/images/assets/{still_file}?v={asset_version(still_file)}"
            elif still_path:
                episode_still_url = tmdb_image_url(still_path, "still")
            # 旧电视客户端用它做大图：剧照母版默认已是原图，本地有就给本地（断网可用），
            # 否则才是图床原图。新客户端只用 episode_still_url + w（docs/design/image-sizing.md §7）
            if still_file:
                episode_still_original_url = episode_still_url
            elif still_path:
                episode_still_original_url = tmdb_image_url(still_path, "still")
        duration_ms = playback_progress.runtime_ms(
            durations.get((item.id, unit)),
            episode_runtime if is_tv else None,
            item_runtime,
        )
        position_ms = states.get((item.id, unit), (False, 0))[1]
        result.append(
            UpNextItemView(
                media_item_id=item.id,
                library_id=library_id,
                kind=MediaKind(item.kind),
                title=display_title(item),
                year=item.year,
                poster_url=poster_url,
                poster_aspect=primary_aspect(item, poster_width, poster_height),
                backdrop_url=backdrop_url,
                episode_still_url=episode_still_url,
                episode_still_original_url=episode_still_original_url,
                logo_url=logo_url,
                # 剧集讲卡片这一集（下一集卡讲下一集）；这一集还没有简介时退回整部剧的
                overview=(episode_overview if is_tv else None) or item_overview or None,
                genres=display_genres(item.kind, genres or [], genre_ids or [], scrape_language),
                season_number=unit[0],
                episode_number=unit[1],
                episode_title=episode_name or None,
                # 卡片上这一集**之后**还剩几个没看完的，不是相对锚点算
                unwatched_ahead_count=ahead if is_tv else 0,
                position_ms=position_ms,
                duration_ms=duration_ms,
                progress_percent=playback_progress.progress_percent(position_ms, duration_ms),
                advanced=unit != anchor.unit,
                last_played_at=anchor.last_played_at,
            )
        )
    return result


__all__ = ["continue_anchor", "up_next_items"]
