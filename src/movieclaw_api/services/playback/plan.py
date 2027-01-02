"""播放决策的服务胶水（docs/design/web-player.md §3）。

职责严格限定为「取数 + 组装 + 翻译」：装配决策输入、调用协议无关的判定引擎、
把结果翻成响应模型。**任何档位判断都不许写在这里**——判定一旦散进服务层，
就没法用表驱动单测覆盖了（转码没法在 CI 跑真硬件，判定与执行分离是唯一支点）。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from typing import TYPE_CHECKING

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from movieclaw_api.i18n import t
from movieclaw_api.i18n.stored import render_value
from movieclaw_api.services.media_probe import probe_keyframe_interval
from movieclaw_api.services.playback.disc_source import disc_source_for_file
from movieclaw_api.services.playback.ffmpeg_args import (
    HW_BACKENDS,
    effective_hw_backend,
    hevc_encoder,
    is_mpegts,
    tonemap_ignores_dolby_vision,
    tonemap_reads_dolby_vision,
)
from movieclaw_api.services.playback.hwprobe import BACKEND_LABELS, hardware_available
from movieclaw_api.services.playback.iso_source import iso_disc_source
from movieclaw_api.services.playback.limits import MAX_TRANSCODE_HEIGHT
from movieclaw_api.services.playback.remote_worker import (
    REMOTE_BACKENDS,
    any_remote_worker_busy,
    remote_backend_can_run,
    remote_workers_have_encoder,
)
from movieclaw_api.services.playback.strm_probe import ensure_strm_spec
from movieclaw_api.services.playback.track_context import track_contexts
from movieclaw_api.settings import PlaybackPolicySetting
from movieclaw_api.settings.store import get_setting_store
from movieclaw_db.models import FileState, LibraryFile
from movieclaw_playback.capability import ClientCapability
from movieclaw_playback.decide import (
    ConsentRequired,
    PlaybackDecision,
    PlaybackPlan,
    PlaybackPolicy,
    decide_playback,
    needs_keyframe_probe,
)
from movieclaw_playback.decide import PlaybackTier as Tier
from movieclaw_playback.profile import media_profile_from_file
from movieclaw_playback.track_policy import TrackContext

if TYPE_CHECKING:  # 仅类型标注需要，运行时不导入（避免 schemas ↔ services 循环）
    from movieclaw_api.schemas.playback import PlaybackDecisionView


logger = logging.getLogger("movieclaw_api.playback.plan")


async def decide_for_file(
    session: AsyncSession,
    file_id: int,
    capability: ClientCapability,
    *,
    can_self_enable: bool,
    failed_tiers: frozenset[Tier] = frozenset(),
    preferred_audio: str | None = None,
    preferred_subtitle: str | None = None,
    burn_requested: bool = False,
    max_height: int | None = None,
    visible_library_ids: set[int] | None = None,
) -> PlaybackDecision | None:
    """对一个台账文件出播放决策；文件不存在或当前账号不可见时返回 None。

    ``visible_library_ids`` 为 None 表示不限制（管理员）——与库列表接口同一约定。
    """
    file = await session.get(LibraryFile, file_id)
    if file is None:
        return None
    if visible_library_ids is not None and file.library_id not in visible_library_ids:
        return None
    return await decide_for_files(
        [file],
        capability,
        can_self_enable=can_self_enable,
        failed_tiers=failed_tiers,
        preferred_audio=preferred_audio,
        preferred_subtitle=preferred_subtitle,
        burn_requested=burn_requested,
        max_height=max_height,
        contexts=await track_contexts(session, [file]),
    )


async def decide_for_files(
    files: list[LibraryFile],
    capability: ClientCapability,
    *,
    can_self_enable: bool,
    failed_tiers: frozenset[Tier] = frozenset(),
    preferred_audio: str | None = None,
    preferred_subtitle: str | None = None,
    burn_requested: bool = False,
    max_height: int | None = None,
    contexts: dict[int, TrackContext] | None = None,
) -> PlaybackDecision | None:
    """多候选择优（§3.5）：同一条目常有 1080p/2160p 两个版本，能直通的
    1080p 胜过要转码的 2160p。

    接口形状是「候选集合 → 最优计划」而不是逐文件判档——形状定死在这里，
    调用方以后加多版本选择不用改签名。

    ``contexts`` 是各文件的默认轨策略上下文（随取文件的 SQL 一起取出，见 ``track_context``）：
    用户没表态时放哪条音轨、开哪条字幕按它算；不给则按旧规则（容器默认旗标）。
    """
    if not files:
        return None
    policy = await load_policy()
    decisions = []
    for file in files:
        # 网盘（strm）条目扫库时不探规格，第一次播放在这里现探并落库（strm_probe）：
        # 有了真实编码，才能和本地文件一样选直出 / 换封装 / 转码
        await ensure_strm_spec(file)
        # 关键帧密度只服务于档 1/2 的视频复制。先用不需要源片 IO 的纯判定
        # 判断候选是否可能落在这两个档位；iOS 4K 硬转、软件转码和 Direct
        # Play 都直接跳过，避免为最终不会使用的安全信息等待慢存储。
        # 原盘：段数进决策输入（多剪辑没有单文件可直连）；关键帧密度来自 CLPI
        # 的 EP_map 而不是 ffprobe——目录探不了，m2ts 本体通读不起
        disc = disc_source_for_file(file) if file.is_disc() else None
        is_iso = (file.container or "") == "iso"
        if is_iso and not capability.universal:
            # 光盘镜像：能自己读镜像的播放器原字节直推（决策层的 ISO 分支），用不着读盘；其余
            # 客户端要服务端换封装 / 转码，先把镜像里的正片解析成区间（iso_source.py）
            disc = await asyncio.to_thread(iso_disc_source, file.file_path)
        disc_clips = len(disc.clips) if disc is not None else 0
        disc_playlist = disc.playlist_name if disc is not None else None
        # 原盘目录只有蓝光（disc_source_for_file 不认 DVD 目录），镜像按读出的盘内结构
        disc_format = (disc.image or "bluray") if disc is not None else None
        context = (contexts or {}).get(file.id or 0)
        profile = media_profile_from_file(
            file, disc_clips=disc_clips, disc_playlist=disc_playlist, disc_format=disc_format,
            context=context, preferred_audio=preferred_audio,
        )
        interval = None
        if disc is not None:
            interval = await asyncio.to_thread(disc.keyframe_interval_s)
            profile = media_profile_from_file(
                file,
                keyframe_interval_s=interval,
                disc_clips=disc_clips,
                disc_playlist=disc_playlist,
                disc_format=disc_format,
                context=context,
                preferred_audio=preferred_audio,
            )
        elif not is_iso and needs_keyframe_probe(
            profile,
            capability,
            policy,
            failed_tiers=failed_tiers,
            preferred_audio=preferred_audio,
            preferred_subtitle=preferred_subtitle,
            burn_requested=burn_requested,
            max_height=max_height,
        ):
            probe_started = time.perf_counter()
            interval = await asyncio.to_thread(
                probe_keyframe_interval, file.file_path, file.duration_seconds
            )
            probe_s = time.perf_counter() - probe_started
            if probe_s > 1.0:
                # 慢的几乎都是存储：三段采样约 90 秒码流的读取，网络挂载上会到
                # 几十秒。条目详情页的起播预热（warmup.py）本该把它提前做掉——
                # 这条日志出现说明预热没盖住（剧集多文件 / 分享直达播放页）。
                logger.warning(
                    "关键帧采样耗时 %.1f 秒（%s）——存储较慢，首播延迟主要来自这里",
                    probe_s, file.file_path,
                )
            profile = media_profile_from_file(
                file, keyframe_interval_s=interval, disc_clips=disc_clips,
                context=context, preferred_audio=preferred_audio,
            )
        decisions.append(
            (
                decide_playback(
                    profile,
                    capability,
                    policy,
                    can_self_enable=can_self_enable,
                    failed_tiers=failed_tiers,
                    preferred_audio=preferred_audio,
                    preferred_subtitle=preferred_subtitle,
                    burn_requested=burn_requested,
                    max_height=max_height,
                ),
                profile.height,
            )
        )
    return _best(decisions)


async def load_policy() -> PlaybackPolicy:
    """把持久化配置翻成引擎输入（网页端决策与 Jellyfin 兼容层的转码协商共用）。

    ``hardware_available`` 不来自配置而来自实测——用户改不了自己有没有显卡，
    把它做成开关只会让人误配。转码高度上限不再是配置项，按最佳定值取
    （limits.py，独立播放设置页已于 2026-08-25 撤下）。
    """
    stored = await get_setting_store().get(PlaybackPolicySetting)
    available = await asyncio.to_thread(hardware_available)
    return PlaybackPolicy(
        software_transcode_enabled=stored.software_transcode_enabled,
        hardware_available=available,
        # 本机无硬件但远程有（Mac 或 Windows GPU），提示「忙」而不是「没有」
        hardware_busy=not available and any_remote_worker_busy(),
        max_transcode_height=MAX_TRANSCODE_HEIGHT,
    )


def select_execution_backend(
    decision: PlaybackPlan,
    *,
    available: tuple[str, ...],
    local_backends: tuple[str, ...],
    remote_video_available: bool,
) -> tuple[str | None, bool]:
    """为当前播放计划选择真正能执行的后端。

    ``available`` 是给决策层用的合并能力快照，``local_backends`` 则只包含
    NAS 本机实际探测通过的后端。两者不能按列表首项直接使用：列表顺序是
    全局优先级，不代表该计划（尤其是 PGS 烧录）的滤镜链兼容性。先选能在
    NAS 执行当前计划的后端；只有本地都不兼容时，才把在线的远程 Worker
    （``REMOTE_BACKENDS``）作为候选。返回值的第二项明确标出是否需要远程会话。

    网页播放器与 Jellyfin 兼容层的转码入口共用这一个函数——两条链路起的是
    同一种会话，执行后端的选法不能有两套。
    """
    if decision.tier is not Tier.HARDWARE_TRANSCODE or decision.video.action != "transcode":
        return None, False

    # 兼容性按接单 Worker 自己申报的能力判（不是 NAS 本机的自检）
    remote_online = tuple(
        backend
        for backend in REMOTE_BACKENDS
        if remote_video_available
        and backend in available
        and remote_backend_can_run(decision, backend)
    )
    usable = [b for b in local_backends if effective_hw_backend(decision, b) is not None]
    if decision.video.dolby_vision == "apply":
        # 实验：P5 的 IPT 基础层只有吃 RPU 才出得了对的颜色，VAAPI/QSV 的硬件色调映射
        # 不认 RPU（整片偏绿/紫）。不管远程转码器在不在线，都先剔除不认 RPU 的本机后端；
        # 远程不在线时执行后端落空 → 路由降档到档 4 软转（tonemapx 认 RPU）。
        usable = [b for b in usable if tonemap_reads_dolby_vision(b)]
    if usable:
        return usable[0], False
    if remote_online:
        return remote_online[0], True
    return None, False


def backend_outputs_hevc(backend: str, *, remote: bool) -> bool:
    """这个执行者能出 HEVC：VideoToolbox（Mac 转码器在线的都带 HEVC 编码器才算）与自检真编过
    HEVC 的 NAS 显卡。NAS 软件一律 H.264（libx265 在 NAS 的 CPU 上太慢）。"""
    if backend not in HW_BACKENDS:
        return False
    if remote:
        encoder = HW_BACKENDS[backend].hevc_encoder
        return encoder is not None and remote_workers_have_encoder(encoder, backend)
    return hevc_encoder(HW_BACKENDS[backend]) is not None


def prefer_hevc_output(
    decision: PlaybackDecision,
    capability: ClientCapability,
    backend: str | None,
    *,
    remote: bool,
) -> PlaybackDecision:
    """硬件转码能出 HEVC 就出（#1008）：同画质码率约为 H.264 的三分之二，外网省流量、省上行。

    原流优先不变——只改「已经定了要硬件转码」的计划的输出编码。条件缺一不可：客户端申报了
    ``hevc_transcode``（带回退）、能解 HEVC 到输出高度；fMP4 分片（TS 只给第三方播放器，留
    H.264）；执行者能出 HEVC。在按带宽收紧码率之前调：收紧按实际编码的码率阶梯算。
    """
    if not isinstance(decision, PlaybackPlan) or backend is None:
        return decision
    video = decision.video
    if decision.tier is not Tier.HARDWARE_TRANSCODE or video.action != "transcode":
        return decision
    support = capability.video_support("hevc")
    if (
        not capability.hevc_transcode
        or support is None
        or (video.height or 0) > support.max_height
        or is_mpegts(decision)
        or not backend_outputs_hevc(backend, remote=remote)
    ):
        return decision
    return replace(decision, video=replace(video, codec="hevc"))


def dolby_vision_caveat(
    decision: PlaybackDecision, hw_used: str | None, *, use_remote: bool
) -> str | None:
    """杜比视界 P5 落到读不了 RPU 的本机后端时，给播放诊断「判定理由」补的一句话；否则 None。

    ``select_execution_backend`` 只在没有转码器可用时才把 P5 交给 VAAPI / QSV：片能放，但 IPT
    基础层被当成 YCbCr 色调映射，整片偏绿或偏紫，色彩没法在本机修。用户看到偏色时，面板里要能
    找到原因和出路，否则只会当成画质 bug 反复报。``hw_used`` 是**实际执行**的硬件后端
    （``effective_hw_backend``）：烧录等原因让链路落到软件 tonemapx 的会话是 None，色彩是对的，
    不提示。
    """
    if (
        not isinstance(decision, PlaybackPlan)
        or decision.video.dolby_vision != "apply"
        or use_remote
        or hw_used is None
        or not tonemap_ignores_dolby_vision(hw_used)
    ):
        return None
    return t("player.plan.dvP5Caveat", backend=render_value(BACKEND_LABELS.get(hw_used, hw_used)))


def _best(decisions: list[tuple[PlaybackDecision, int | None]]) -> PlaybackDecision:
    """择优：能出计划的按档位取最小，**同档位取更高分辨率**；全都出不了计划
    时，优先把「要用户同意」这种可挽救的结果交给前端，而不是直接报拒绝。

    同档位决胜为什么必须有：直通判定放开后（§12.15），1080p 与 2160p 版本
    经常**同时**落在档 0/1，此时播哪个取决于数据库返回顺序——同一部片今天
    4K 明天 1080p。既然同档位代价相同（都不重编码），当然给用户画质最好的
    那份；高度未知的候选排最后（None 当 0），至少保证结果确定。"""
    plans = [(d, height) for d, height in decisions if isinstance(d, PlaybackPlan)]
    if plans:
        return min(plans, key=lambda pair: (pair[0].tier, -(pair[1] or 0)))[0]
    consents = [d for d, _ in decisions if isinstance(d, ConsentRequired)]
    return consents[0] if consents else decisions[0][0]


def library_files_statement(
    media_item_id: int,
    season_number: int,
    episode_number: int,
    *,
    visible_library_ids: set[int] | None = None,
) -> Select:
    """一个播放单元（电影或某一集）在位的全部版本文件的查询（起播决策要连带取默认轨上下文，
    见 ``track_context.files_with_contexts``）。"""
    stmt = select(LibraryFile).where(
        LibraryFile.media_item_id == media_item_id,
        LibraryFile.season_number == season_number,
        LibraryFile.episode_number == episode_number,
        LibraryFile.state == FileState.IN_PLACE,
    )
    if visible_library_ids is not None:
        stmt = stmt.where(LibraryFile.library_id.in_(visible_library_ids))
    return stmt


async def library_files_for_unit(
    session: AsyncSession,
    media_item_id: int,
    season_number: int,
    episode_number: int,
    *,
    visible_library_ids: set[int] | None = None,
) -> list[LibraryFile]:
    """取一个播放单元（电影或某一集）在位的全部版本文件，供多候选择优。"""
    stmt = library_files_statement(
        media_item_id, season_number, episode_number, visible_library_ids=visible_library_ids
    )
    return list((await session.execute(stmt)).scalars().all())


# ---------------------------------------------------------------------------
# 领域结果 → 响应模型
# ---------------------------------------------------------------------------


def to_view(decision: PlaybackDecision) -> PlaybackDecisionView:
    """把三态决策翻成对外响应模型。

    翻译放在服务层而不是领域层：``movieclaw_playback`` 要保持协议无关，
    Jellyfin 兼容层与网页端各自翻各自的（与观看状态、字幕轨同一分层原则）。
    """
    from movieclaw_api.i18n.stored import render_value
    from movieclaw_api.schemas.playback import (  # 局部导入避免 schemas ↔ services 循环
        AudioPlanView,
        AudioTrackView,
        PlaybackDecisionView,
        SubtitlePlanView,
        VideoPlanView,
    )

    if isinstance(decision, PlaybackPlan):
        return PlaybackDecisionView(
            outcome="plan",
            tier=int(decision.tier),
            file_id=decision.file_id,
            container=decision.container,
            video=VideoPlanView(**vars(decision.video)),
            audio=AudioPlanView(**vars(decision.audio)),
            audio_tracks=[AudioTrackView(**vars(t)) for t in decision.audio_tracks],
            subtitles=[SubtitlePlanView(**vars(s)) for s in decision.subtitles],
            degraded_from=(
                int(decision.degraded_from) if decision.degraded_from is not None else None
            ),
            reason=render_value(decision.reason),
            disc=decision.disc,
            disc_playlist=decision.disc_playlist,
        )
    if isinstance(decision, ConsentRequired):
        return PlaybackDecisionView(
            outcome="consent",
            tier=int(decision.tier),
            reason=render_value(decision.reason),
            cost_hint=render_value(decision.cost_hint),
            can_self_enable=decision.can_self_enable,
            setting_namespace=decision.setting_namespace,
            setting_key=decision.setting_key,
        )
    return PlaybackDecisionView(
        outcome="rejected",
        reason=render_value(decision.reason),
        suggestion=render_value(decision.suggestion),
    )


def capability_from_request(payload) -> ClientCapability:  # noqa: ANN001
    """请求体 → 领域值对象。字段同名同义，逐项搬运即可。"""
    from movieclaw_playback.capability import AudioSupport, VideoSupport

    return ClientCapability(
        video=tuple(VideoSupport(**vars(v)) for v in payload.video),
        audio=tuple(AudioSupport(**vars(a)) for a in payload.audio),
        containers=frozenset(payload.containers),
        hdr_passthrough=payload.hdr_passthrough,
        mse=payload.mse,
        is_mobile=payload.is_mobile,
        native_hls=payload.native_hls,
        universal=payload.universal,
        disc_image=payload.disc_image,
        disc_folder=payload.disc_folder,
        bluray_clips=payload.bluray_clips,
        local_tracks=payload.local_tracks,
        dolby_vision_profiles=frozenset(payload.dolby_vision_profiles),
        dolby_vision_base_layer_profiles=frozenset(payload.dolby_vision_base_layer_profiles),
        dolby_vision_record_audit=payload.dolby_vision_record_audit,
        mp4_sample_limit=payload.mp4_sample_limit,
        hevc_transcode=payload.hevc_transcode,
        pgs_overlay=payload.pgs_overlay,
    )
