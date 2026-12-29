"""播放决策引擎单测（docs/design/web-player.md §9.2）。

决策引擎是纯函数，因此这里**不碰数据库、不起 ffmpeg**，全部表驱动——
转码没法在 CI 跑真硬件，把决策与执行切开后，判定逻辑这一层能被几十种组合
完整覆盖，跑在 ``pytest -m "not integration"`` 里。

决策错了，用户看到的是「莫名其妙全在转码」或「莫名其妙播不了」，这类回归
靠人工完全兜不住——所以这份清单是整个播放器质量保障的地基。
"""

from __future__ import annotations

import pytest

from movieclaw_api.i18n.stored import render_value
from movieclaw_playback.capability import (
    AudioSupport,
    ClientCapability,
    VideoSupport,
    universal_capability,
)
from movieclaw_playback.decide import (
    AudioTrack,
    ConsentRequired,
    MediaProfile,
    PlaybackPlan,
    PlaybackPolicy,
    PlaybackRejected,
    PlaybackTier,
    SubtitleTrack,
    decide_playback,
    needs_keyframe_probe,
)

# ---------------------------------------------------------------------------
# 浏览器能力档案：固定几份真实浏览器的探测结果，作为判定表的一列
# ---------------------------------------------------------------------------

CHROME_NO_HEVC = ClientCapability(
    video=(VideoSupport("h264"), VideoSupport("vp9"), VideoSupport("av1")),
    audio=(AudioSupport("aac"), AudioSupport("opus"), AudioSupport("flac")),
    containers=frozenset({"mp4", "hls-fmp4"}),
)
CHROME_HEVC = ClientCapability(
    video=(VideoSupport("h264"), VideoSupport("hevc"), VideoSupport("av1")),
    audio=(AudioSupport("aac"), AudioSupport("flac")),
    containers=frozenset({"mp4", "hls-fmp4"}),
)
SAFARI_MAC = ClientCapability(
    video=(VideoSupport("h264"), VideoSupport("hevc")),
    audio=(AudioSupport("aac"), AudioSupport("ac3"), AudioSupport("eac3")),
    containers=frozenset({"mp4", "hls-fmp4"}),
    hdr_passthrough=True,
)
PHONE_SOFT_HEVC = ClientCapability(
    video=(VideoSupport("h264"), VideoSupport("hevc", power_efficient=False)),
    audio=(AudioSupport("aac", max_channels=2),),
    containers=frozenset({"mp4", "hls-fmp4"}),
    mse="managed",
    is_mobile=True,
)
# 无 MSE 的老 iOS：前端会把它交给系统原生播放器（AVPlayer），因此吃 AVPlayer
# 专属的保守限制。mse="none" 是这条分支的**必要条件**，不能省——见下面的
# IOS_MANAGED_MSE。
IOS_NATIVE_HLS = ClientCapability(
    video=(VideoSupport("h264"), VideoSupport("hevc")),
    audio=(AudioSupport("aac"), AudioSupport("ac3"), AudioSupport("eac3")),
    containers=frozenset({"hls-fmp4"}),
    mse="none",
    is_mobile=True,
    native_hls=True,
)
# iOS 17+ 的真实形态：具备原生 HLS 能力，但同时暴露 ManagedMediaSource，
# 前端 resolvePlaybackMode 会交给 hls.js。AVPlayer 不参与解码，所以**不该**
# 吃 AVPlayer 的限制。
IOS_MANAGED_MSE = ClientCapability(
    video=(VideoSupport("h264"), VideoSupport("hevc")),
    audio=(AudioSupport("aac"), AudioSupport("ac3"), AudioSupport("eac3")),
    containers=frozenset({"mp4", "hls-fmp4"}),
    mse="managed",
    is_mobile=True,
    native_hls=True,
)

WITH_GPU = PlaybackPolicy(hardware_available=True)
NO_GPU = PlaybackPolicy(hardware_available=False)
NO_GPU_SOFT_ON = PlaybackPolicy(hardware_available=False, software_transcode_enabled=True)

AAC_51 = AudioTrack(ref="embedded:1", codec="aac", channels=6, is_default=True)
AAC_STEREO = AudioTrack(ref="embedded:1", codec="aac", channels=2, is_default=True)
TRUEHD_71 = AudioTrack(ref="embedded:1", codec="truehd", channels=8, is_default=True)
DTS_51 = AudioTrack(ref="embedded:1", codec="dts", channels=6, is_default=True)
AC3_51 = AudioTrack(ref="embedded:1", codec="ac3", channels=6, is_default=True)


def media(**kwargs) -> MediaProfile:
    """构造一个默认「可直通」的片子，用关键字覆盖要测的那一项。"""
    base = {
        "file_id": 1,
        "container": "mkv",
        "video_codec": "h264",
        "resolution": "1080p",
        "audio_tracks": (AAC_51,),
        "keyframe_interval_s": 4.0,
    }
    base.update(kwargs)
    return MediaProfile(**base)


# ---------------------------------------------------------------------------
# 主判定表：容器 × 编码 × 音轨 × 硬件 → 档位
# ---------------------------------------------------------------------------

CASES = [
    # (用例名, media, capability, policy, 期望档位)
    (
        "MP4+H264+AAC 原文件直出",
        media(container="mp4"),
        CHROME_NO_HEVC,
        WITH_GPU,
        PlaybackTier.DIRECT_PLAY,
    ),
    ("MKV 容器需重封装", media(), CHROME_NO_HEVC, WITH_GPU, PlaybackTier.REMUX),
    ("MKV+HEVC Safari 直通", media(video_codec="hevc"), SAFARI_MAC, WITH_GPU, PlaybackTier.REMUX),
    (
        "MKV+HEVC Chrome 无 HEVC 需转码",
        media(video_codec="hevc"),
        CHROME_NO_HEVC,
        WITH_GPU,
        PlaybackTier.HARDWARE_TRANSCODE,
    ),
    (
        "HEVC+TrueHD 视频直通音频单转",
        media(video_codec="hevc", audio_tracks=(TRUEHD_71,)),
        SAFARI_MAC,
        WITH_GPU,
        PlaybackTier.AUDIO_TRANSCODE,
    ),
    (
        "HEVC+DTS 视频直通音频单转",
        media(video_codec="hevc", audio_tracks=(DTS_51,)),
        CHROME_HEVC,
        WITH_GPU,
        PlaybackTier.AUDIO_TRANSCODE,
    ),
    (
        "AC3 在 Safari 可直通",
        media(video_codec="hevc", audio_tracks=(AC3_51,)),
        SAFARI_MAC,
        WITH_GPU,
        PlaybackTier.REMUX,
    ),
    (
        "AC3 在 Chrome 要转",
        media(video_codec="hevc", audio_tracks=(AC3_51,)),
        CHROME_HEVC,
        WITH_GPU,
        PlaybackTier.AUDIO_TRANSCODE,
    ),
    (
        "VC-1 有显卡走硬件转码",
        media(video_codec="vc1"),
        CHROME_NO_HEVC,
        WITH_GPU,
        PlaybackTier.HARDWARE_TRANSCODE,
    ),
    (
        "VC-1 无显卡但已开软转",
        media(video_codec="vc1"),
        CHROME_NO_HEVC,
        NO_GPU_SOFT_ON,
        PlaybackTier.SOFTWARE_TRANSCODE,
    ),
    (
        "MP4 直出不受关键帧稀疏影响",
        media(container="mp4", keyframe_interval_s=30.0),
        CHROME_NO_HEVC,
        WITH_GPU,
        PlaybackTier.DIRECT_PLAY,
    ),
]


@pytest.mark.parametrize(
    "name,profile,capability,policy,expected",
    CASES,
    ids=[c[0] for c in CASES],
)
def test_tier_matrix(name, profile, capability, policy, expected):
    decision = decide_playback(profile, capability, policy)
    assert isinstance(decision, PlaybackPlan), f"{name}: 期望出计划，实际 {decision}"
    assert decision.tier is expected, f"{name}: 期望档 {expected}，实际档 {decision.tier}"
    assert render_value(decision.reason), f"{name}: reason 是一等公民字段，不能为空"


# ---------------------------------------------------------------------------
# 恒等快照：Jellyfin 兼容层的行为必须保持不变
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "profile",
    [
        media(video_codec="hevc", audio_tracks=(TRUEHD_71,), hdr="Dolby Vision"),
        media(video_codec="vc1", container="m2ts", keyframe_interval_s=None),
        media(resolution="2160p", hdr="HDR10"),
    ],
)
def test_universal_capability_always_direct_play(profile):
    """全解码播放器（Infuse/VidHub）恒为档 0——即使是 DV + TrueHD + 长 GOP。

    这一条守住 jellyfin-compat.md §0 硬边界 2：直连侧永不转码。
    """
    decision = decide_playback(profile, universal_capability(), NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert decision.video.action == "copy"
    assert decision.audio.action == "copy"


# ---------------------------------------------------------------------------
# strm 网盘条目（docs/design/strm-playback.md）：探测到规格就与本地文件同一套判定
# ---------------------------------------------------------------------------


def test_unprobed_strm_plays_direct_optimistically():
    """没探测到规格（直链失效、ffprobe 缺失）无从判断：乐观直连。"""
    decision = decide_playback(
        MediaProfile(file_id=7, is_strm=True), CHROME_NO_HEVC, WITH_GPU
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY


def test_unprobed_strm_rejected_after_direct_failure():
    """没有规格的 strm 直连也失败：服务端同样读不了它，明确告知去查直链。"""
    decision = decide_playback(
        MediaProfile(file_id=7, is_strm=True),
        CHROME_NO_HEVC,
        WITH_GPU,
        failed_tiers=frozenset({PlaybackTier.DIRECT_PLAY}),
    )
    assert isinstance(decision, PlaybackRejected)
    assert "网盘" in render_value(decision.reason)
    assert "直链" in render_value(decision.suggestion)


@pytest.mark.parametrize(
    ("profile", "capability", "tier"),
    [
        (media(is_strm=True, container="mp4"), CHROME_NO_HEVC, PlaybackTier.DIRECT_PLAY),
        (media(is_strm=True), CHROME_NO_HEVC, PlaybackTier.REMUX),
        (
            media(is_strm=True, container="mp4", audio_tracks=(DTS_51,)),
            CHROME_NO_HEVC,
            PlaybackTier.AUDIO_TRANSCODE,
        ),
        (media(is_strm=True, video_codec="hevc"), CHROME_NO_HEVC, PlaybackTier.HARDWARE_TRANSCODE),
    ],
)
def test_probed_strm_follows_local_file_rules(profile, capability, tier):
    """探测到规格的 strm 与本地文件同档：容器不认就换封装、音轨不认就转音频、解不了就转码。"""
    decision = decide_playback(profile, capability, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is tier


def test_probed_strm_steps_down_after_direct_failure():
    """浏览器连不上网盘（直出失败）：降档由服务端读直链，而不是拒绝。"""
    decision = decide_playback(
        media(is_strm=True, container="mp4"),
        CHROME_NO_HEVC,
        WITH_GPU,
        failed_tiers=frozenset({PlaybackTier.DIRECT_PLAY}),
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is not PlaybackTier.DIRECT_PLAY


# ---------------------------------------------------------------------------
# 软件转码的同意链路（§3.6）
# ---------------------------------------------------------------------------


def test_software_transcode_requires_consent_when_disabled():
    decision = decide_playback(media(video_codec="vc1"), CHROME_NO_HEVC, NO_GPU)
    assert isinstance(decision, ConsentRequired)
    assert decision.tier is PlaybackTier.SOFTWARE_TRANSCODE
    assert decision.setting_namespace == "playback.policy"
    assert decision.setting_key == "software_transcode_enabled"
    assert render_value(decision.reason) and render_value(decision.cost_hint)


@pytest.mark.parametrize("can_self_enable", [True, False])
def test_consent_carries_permission_flag(can_self_enable):
    """普通成员看到的应是说明文字而非按钮——不要给一个点了会 403 的按钮。"""
    decision = decide_playback(
        media(video_codec="vc1"),
        CHROME_NO_HEVC,
        NO_GPU,
        can_self_enable=can_self_enable,
    )
    assert isinstance(decision, ConsentRequired)
    assert decision.can_self_enable is can_self_enable


def test_hardware_transcode_needs_no_consent():
    """硬件转码开销低，不打扰用户。"""
    decision = decide_playback(media(video_codec="vc1"), CHROME_NO_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE


# ---------------------------------------------------------------------------
# HDR / Dolby Vision（§7-④：判错就是绿紫画面）
# ---------------------------------------------------------------------------


def test_dolby_vision_always_transcodes_with_tone_map():
    """DV 一律转码 + tone-map：P5 用 IPTPQc2，直通会输出绿紫画面。"""
    decision = decide_playback(media(hdr="Dolby Vision"), SAFARI_MAC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.video.tone_map is True


def test_dolby_vision_without_gpu_is_rejected_not_software_transcoded():
    """软件 tone-map 转 4K 是幻灯片——明确拒绝并说明，不硬撑。"""
    decision = decide_playback(media(hdr="Dolby Vision"), SAFARI_MAC, NO_GPU)
    assert isinstance(decision, PlaybackRejected)
    assert "Dolby Vision" in render_value(decision.reason)
    assert render_value(decision.suggestion)


def test_hdr10_passthrough_when_display_supports_it():
    decision = decide_playback(media(video_codec="hevc", hdr="HDR10"), SAFARI_MAC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.REMUX
    assert decision.video.tone_map is False


def test_hdr10_tone_maps_when_display_cannot():
    decision = decide_playback(media(video_codec="hevc", hdr="HDR10"), CHROME_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.video.tone_map is True


# ---------------------------------------------------------------------------
# 转码档的色彩不变量（issue #331）
#
# tone_map 曾经挂在 _judge_video 的判定链末尾，而那串判定是**提前 return**
# 的：编码不支持 / 超设备解码上限 / 原生 HLS 上限 / 用户画质上限，任意一条
# 先命中，HDR 判定就根本不执行，tone_map 保持 False——PQ 曲线被当 SDR 直接
# 编进 8-bit H.264，实测对比度只剩三成、红绿反转。
#
# 这四条路径每一条都要单独钉死：它们的共同点恰恰是「与 HDR 无关」，最容易
# 在后续迭代里再被加一条同类分支绕过去。
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, media_kwargs, capability, max_height",
    [
        (
            "浏览器不支持该编码（Chrome 遇 HEVC，最常见）",
            {"video_codec": "hevc", "hdr": "HDR10"},
            CHROME_NO_HEVC,
            None,
        ),
        (
            "超出设备探测到的解码上限",
            {"video_codec": "hevc", "hdr": "HDR10", "resolution": "2160p"},
            ClientCapability(
                video=(VideoSupport("hevc", max_height=1080),),
                audio=(AudioSupport("aac"),),
                containers=frozenset({"mp4", "hls-fmp4"}),
                hdr_passthrough=True,
            ),
            None,
        ),
        (
            "原生 HLS 的 1080p 上限",
            {"video_codec": "hevc", "hdr": "HDR10", "resolution": "2160p"},
            IOS_NATIVE_HLS,
            None,
        ),
        (
            "用户选的画质上限",
            {"video_codec": "hevc", "hdr": "HDR10"},
            SAFARI_MAC,
            720,
        ),
    ],
)
def test_hdr_always_tone_maps_whatever_forced_the_transcode(
    name, media_kwargs, capability, max_height
):
    """只要落到转码档，HDR 源就必须 tone-map——与「为什么转码」无关。

    转码输出恒为 H.264 8-bit BT.709，HDR 根本装不进去；漏掉 tone-map 不是
    「少做一步优化」，是把 PQ 数据当 SDR 电平送显，画面必然失真。
    """
    decision = decide_playback(
        media(**media_kwargs), capability, WITH_GPU, max_height=max_height
    )
    assert isinstance(decision, PlaybackPlan), name
    assert decision.video.action == "transcode", name
    assert decision.video.tone_map is True, name


def test_hdr_tone_maps_even_when_display_supports_hdr():
    """HDR 屏也一样：一旦转码，输出就是 SDR，不存在「转码后还是 HDR」。

    这条曾经是自相矛盾的——判定说「HDR10 直通」，档位却因关键帧索引未就绪
    落到转码，产出一个没做 tone-map 的 8-bit 流。
    """
    decision = decide_playback(
        media(video_codec="hevc", hdr="HDR10", keyframe_interval_s=None),
        SAFARI_MAC,
        WITH_GPU,
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.video.action == "transcode"
    assert decision.video.tone_map is True


def test_sdr_never_tone_maps():
    """反向守护：SDR 源不能被误加 tone-map（会把画面整体压暗）。"""
    decision = decide_playback(media(video_codec="hevc"), CHROME_NO_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.video.tone_map is False


def test_copy_path_carries_no_color_work():
    """直通/重封装档不碰画面，色彩字段必须是空的。"""
    decision = decide_playback(media(hdr="HDR10"), SAFARI_MAC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.video.action == "copy"
    assert decision.video.tone_map is False
    assert decision.video.source_color is None


@pytest.mark.parametrize(
    "name, color_space, resolution, expected",
    [
        ("台账探测到 BT.2020 就照实传下去", "BT.2020", "1080p", "BT.2020"),
        ("台账探测到 BT.709 同理", "BT.709", "1080p", "BT.709"),
        ("无标签的 HD 源按播放器的猜法认定 709", None, "1080p", "BT.709"),
        ("无标签的 HD 源缩到 480p 也仍是 709（防解读翻转）", None, "720p", "BT.709"),
        ("无标签的 SD 源无从判断，不猜", None, "480p", None),
    ],
)
def test_source_color_resolution(name, color_space, resolution, expected):
    """源色彩空间的解析口径。

    无标签片播放器是**按高度猜**的（<720 判 BT.601、≥720 判 BT.709）。转码会
    改高度，1080p 降到 480p 会让猜法翻转、画面偏色（实测平均差 10.4/255）；
    把源侧已经成立的解读固化下来，缩放就不再改变解读。源本身是 SD 时两种
    可能都有，返回 None 让装配层不写标签——猜错比不猜更糟。
    """
    decision = decide_playback(
        media(video_codec="hevc", resolution=resolution, color_space=color_space),
        CHROME_NO_HEVC,
        WITH_GPU,
    )
    assert isinstance(decision, PlaybackPlan), name
    assert decision.video.action == "transcode", name
    assert decision.video.source_color == expected, name


# ---------------------------------------------------------------------------
# 关键帧密度（§7-②：remux 的分片只能切在 IDR 上）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "interval,expected",
    [
        (2.0, PlaybackTier.REMUX),
        (14.9, PlaybackTier.REMUX),
        (20.0, PlaybackTier.HARDWARE_TRANSCODE),   # GOP 太长，直通反而更慢
        (None, PlaybackTier.HARDWARE_TRANSCODE),   # 索引未就绪，保守不赌
    ],
)
def test_keyframe_interval_gates_remux(interval, expected):
    decision = decide_playback(
        media(keyframe_interval_s=interval), CHROME_NO_HEVC, WITH_GPU
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is expected


def test_keyframe_probe_is_only_needed_for_video_copy_tiers():
    """关键帧采样只为 Remux/音频单转服务，转码与原文件直出无需采样。"""
    assert needs_keyframe_probe(media(), CHROME_NO_HEVC, WITH_GPU)
    assert not needs_keyframe_probe(
        media(video_codec="hevc"), CHROME_NO_HEVC, WITH_GPU
    )
    assert not needs_keyframe_probe(
        media(video_codec="hevc", resolution="2160p"), IOS_NATIVE_HLS, WITH_GPU
    )
    assert not needs_keyframe_probe(
        media(container="mp4"), CHROME_NO_HEVC, WITH_GPU
    )
    assert not needs_keyframe_probe(
        media(),
        CHROME_NO_HEVC,
        WITH_GPU,
        failed_tiers=frozenset(
            {PlaybackTier.REMUX, PlaybackTier.AUDIO_TRANSCODE}
        ),
    )


# ---------------------------------------------------------------------------
# MediaCapabilities 三态：canPlayType 给不出的那两条
# ---------------------------------------------------------------------------


def test_smooth_false_still_direct_plays():
    """smooth=false 只是参考，不再抢先转码（§12.15 Jellyfin 对照）。

    实测 Safari 对 HEVC 整族报 smooth=false，同一台设备直通同一文件 0 掉帧。
    预测掉帧就转码等于用一定发生的转码代价对冲一个未必发生的掉帧；真掉帧
    由运行期 framedrop watchdog 带着 failed_tiers 回来降档。
    """
    cap = ClientCapability(
        video=(VideoSupport("hevc", smooth=False),),
        audio=(AudioSupport("aac"),),
        containers=frozenset({"hls-fmp4"}),
    )
    decision = decide_playback(media(video_codec="hevc"), cap, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.REMUX


def test_power_efficient_false_no_longer_forces_transcode():
    """powerEfficient=false 同为参考：手机软解费电但能放，视频直通优先。

    这台手机 AAC 只到立体声，5.1 音轨要降混（档 2），但**视频保持 copy**——
    改造前这里是整路视频转码（档 3）。
    """
    decision = decide_playback(media(video_codec="hevc"), PHONE_SOFT_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.AUDIO_TRANSCODE
    assert decision.video.action == "copy"


def test_dropped_frames_feedback_degrades_via_failed_tiers():
    """掉帧兜底的服务端半边：watchdog 逐级报废档位，最终落到真转码。

    档 0/1 失败后引擎先给档 2（视频仍 copy——浏览器归因不可靠，逐级降是
    既定取舍）；档 2 再被掉帧报废，才落到档 3 的视频转码。
    """
    cap = ClientCapability(
        video=(VideoSupport("hevc", smooth=False),),
        audio=(AudioSupport("aac"),),
        containers=frozenset({"hls-fmp4"}),
    )
    step1 = decide_playback(
        media(video_codec="hevc"),
        cap,
        WITH_GPU,
        failed_tiers=frozenset({PlaybackTier.DIRECT_PLAY, PlaybackTier.REMUX}),
    )
    assert isinstance(step1, PlaybackPlan)
    assert step1.tier is PlaybackTier.AUDIO_TRANSCODE
    assert step1.video.action == "copy"

    step2 = decide_playback(
        media(video_codec="hevc"),
        cap,
        WITH_GPU,
        failed_tiers=frozenset(
            {PlaybackTier.DIRECT_PLAY, PlaybackTier.REMUX, PlaybackTier.AUDIO_TRANSCODE}
        ),
    )
    assert isinstance(step2, PlaybackPlan)
    assert step2.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert step2.video.action != "copy"


def test_resolution_above_device_ceiling_transcodes():
    cap = ClientCapability(
        video=(VideoSupport("h264", max_height=1080),),
        audio=(AudioSupport("aac"),),
        containers=frozenset({"hls-fmp4"}),
    )
    decision = decide_playback(media(resolution="2160p"), cap, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.video.height == 1080


def test_mobile_native_hls_4k_uses_server_transcode_height():
    """iOS 原生 HLS 不把 decodingInfo 的 4K supported 当成长期可播放保证。"""
    cap = ClientCapability(
        video=(VideoSupport("h264"), VideoSupport("hevc")),
        audio=(AudioSupport("aac"),),
        containers=frozenset({"hls-fmp4"}),
        mse="none",
        is_mobile=True,
        native_hls=True,
    )

    decision = decide_playback(
        media(video_codec="hevc", resolution="2160p", bit_depth=10), cap, WITH_GPU
    )

    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.video.action == "transcode"
    assert decision.video.codec == "h264"
    assert decision.video.height == 1080
    assert decision.video.source_bit_depth == 10
    assert "原生 HLS" in render_value(decision.reason)


def test_managed_mse_iphone_keeps_4k_passthrough():
    """iOS 17+ 走 hls.js，不该吃 AVPlayer 的 1080p 上限。

    前端 resolvePlaybackMode 只在 mse="none" 时才选 native-hls 引擎；决策层
    若只判 native_hls+is_mobile，现代 iPhone 的 4K HEVC 会被无谓降到 1080p，
    而它本来能直通。真播不动由 failed_tiers 回路兜底。
    """
    decision = decide_playback(
        media(video_codec="hevc", resolution="2160p"), IOS_MANAGED_MSE, WITH_GPU
    )

    assert isinstance(decision, PlaybackPlan)
    # 容器仍是 mkv 所以要重封装，但视频码流必须原样带过去、不降分辨率
    assert decision.tier is PlaybackTier.REMUX
    assert decision.video.action == "copy"


# ---------------------------------------------------------------------------
# 音轨：换轨优于转码；降混必须显式
# ---------------------------------------------------------------------------


def test_switches_track_instead_of_transcoding():
    """首选轨放不了，但另一条能直通时应换轨——换轨是免费的，转码不是。"""
    profile = media(
        video_codec="hevc",
        audio_tracks=(DTS_51, AudioTrack(ref="embedded:2", codec="aac", channels=6)),
    )
    decision = decide_playback(profile, CHROME_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.REMUX
    assert decision.audio.track_ref == "embedded:2"


def test_automatic_switch_stays_within_the_same_language():
    """首选轨放不了、能直通的只有另一种语言：宁可转码音频也不换语言——换轨只在同语言里找。

    为省一路（很便宜的）音频转码把国语换成英语，是拿听感换 CPU；换过去的轨以前还会被
    当成记忆带到别的设备上。同语言的兼容轨照换（换轨是免费的）。
    """
    zh_dts = AudioTrack(ref="embedded:1", codec="dts", channels=6, language="chi", is_default=True)
    en_aac = AudioTrack(ref="embedded:2", codec="aac", channels=2, language="eng")
    decision = decide_playback(
        media(video_codec="hevc", audio_tracks=(zh_dts, en_aac)), CHROME_HEVC, WITH_GPU
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.audio.track_ref == "embedded:1"
    assert decision.tier is PlaybackTier.AUDIO_TRANSCODE

    zh_aac = AudioTrack(ref="embedded:3", codec="aac", channels=2, language="chi")
    decision = decide_playback(
        media(video_codec="hevc", audio_tracks=(zh_dts, en_aac, zh_aac)), CHROME_HEVC, WITH_GPU
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.audio.track_ref == "embedded:3"


def test_downmix_marked_when_channels_exceed_device():
    """5.1 → 立体声必须标 downmix：不带中置加权系数，对白会明显偏小。"""
    decision = decide_playback(media(audio_tracks=(AAC_51,)), PHONE_SOFT_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.AUDIO_TRANSCODE
    assert decision.audio.downmix is True
    assert decision.audio.channels == 2


def test_mobile_native_hls_pins_audio_to_aac_lc_stereo():
    """Safari 原生 HLS 即使声称支持 E-AC-3，也统一输出 AAC-LC 双声道。"""
    decision = decide_playback(
        media(video_codec="h264", audio_tracks=(TRUEHD_71,)),
        IOS_NATIVE_HLS,
        WITH_GPU,
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.AUDIO_TRANSCODE
    assert decision.audio.codec == "aac"
    assert decision.audio.channels == 2
    assert decision.audio.downmix is True
    assert "AAC-LC" in render_value(decision.reason)


def test_native_hls_keeps_aac_stereo_source():
    """源轨已经是 AAC 双声道时，AVPlayer 那条兜底不该再转一遍。

    它已经是目标格式，重编只是白起一路 ffmpeg，还会把档 0 抬到档 2。
    """
    decision = decide_playback(
        media(container="mp4", video_codec="h264", audio_tracks=(AAC_STEREO,)),
        IOS_NATIVE_HLS,
        WITH_GPU,
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY


def test_managed_mse_iphone_keeps_aac_stereo_direct_play():
    """iOS 17+ 的 AAC 立体声片子必须保持直出，不能被 AVPlayer 兜底波及。

    回归守卫：曾经只判 native_hls+is_mobile，导致 iPhone 上本可直出的片子
    每次播放都起一路 ffmpeg；关键帧索引未就绪时更会一路抬到软转同意弹窗。
    """
    profile = media(container="mp4", video_codec="h264", audio_tracks=(AAC_STEREO,))
    decision = decide_playback(profile, IOS_MANAGED_MSE, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY

    # 关键帧索引未就绪 + 无 GPU：档 0 不受关键帧门槛影响，仍应直出而不是
    # 弹「要不要开启软件转码」。
    no_keyframes = media(
        container="mp4",
        video_codec="h264",
        audio_tracks=(AAC_STEREO,),
        keyframe_interval_s=None,
    )
    decision = decide_playback(no_keyframes, IOS_MANAGED_MSE, NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY


def test_prefers_eac3_to_keep_multichannel():
    """能保多声道就别降混——Safari 支持 EAC3。"""
    decision = decide_playback(
        media(video_codec="hevc", audio_tracks=(TRUEHD_71,)), SAFARI_MAC, WITH_GPU
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.audio.codec == "eac3"
    assert decision.audio.downmix is False


def test_no_audio_track_still_plays():
    decision = decide_playback(media(audio_tracks=()), CHROME_NO_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.REMUX


# ---------------------------------------------------------------------------
# 字幕：硬边界 1「默认绝不烧录」
# ---------------------------------------------------------------------------


def test_subtitle_planning_never_burns_in():
    profile = media(
        subtitle_tracks=(
            SubtitleTrack(ref="embedded:3", codec="ass", language="chi", is_default=True),
            SubtitleTrack(ref="embedded:4", codec="subrip", language="eng"),
            SubtitleTrack(ref="embedded:5", codec="hdmv_pgs_subtitle", language="chi"),
            SubtitleTrack(ref="embedded:6", codec="dvd_subtitle", language="eng"),
        )
    )
    decision = decide_playback(profile, CHROME_NO_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    kinds = {s.track_ref: s.kind for s in decision.subtitles}
    assert kinds == {"embedded:3": "ass", "embedded:4": "vtt", "embedded:5": "pgs"}
    # VobSub 不支持就是不提供——宁可少一条轨，也不烧录（烧录=全转码）
    assert "embedded:6" not in kinds
    # 字幕不影响档位
    assert decision.tier is PlaybackTier.REMUX


def test_subtitle_plan_carries_ai_flag():
    """AI 生成的标记要一路带到播放器——菜单靠它打标（§6.2）。"""
    profile = media(
        subtitle_tracks=(
            SubtitleTrack(ref="external:a.srt", codec="srt", is_external=True, is_ai=True),
            SubtitleTrack(ref="external:b.srt", codec="srt", is_external=True),
        )
    )
    decision = decide_playback(profile, CHROME_NO_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert {s.track_ref: s.is_ai for s in decision.subtitles} == {
        "external:a.srt": True,
        "external:b.srt": False,
    }


# ---------------------------------------------------------------------------
# 降档回路（§6.3）：兜住「看起来兼容、实际 copy 出来是坏流」的源片
# ---------------------------------------------------------------------------


def test_failed_tier_degrades_to_next():
    decision = decide_playback(
        media(), CHROME_NO_HEVC, WITH_GPU, failed_tiers=frozenset({PlaybackTier.REMUX})
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier > PlaybackTier.REMUX
    assert decision.degraded_from is PlaybackTier.REMUX


def test_degrade_still_tries_audio_transcode_after_remux_fails():
    """档 1 失败后先试档 2，不直接跳到转码。

    档 2 同样 ``-c:v copy``，失败原因若在视频码流则会同样失败；但若在音轨，
    档 2 正好修好。多试一档只浪费几秒（一次性），跳过它却可能让本可直通的
    视频永久多转一路（每次播放都付）——这个不对称决定了保留 1→2。
    """
    decision = decide_playback(
        media(), CHROME_NO_HEVC, WITH_GPU, failed_tiers=frozenset({PlaybackTier.REMUX})
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.AUDIO_TRANSCODE


def test_degrade_skips_hardware_tier_without_gpu():
    """没有可用显卡时，降档要越过档 3 直接落档 4。"""
    decision = decide_playback(
        media(),
        CHROME_NO_HEVC,
        NO_GPU_SOFT_ON,
        failed_tiers=frozenset({PlaybackTier.REMUX, PlaybackTier.AUDIO_TRANSCODE}),
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.SOFTWARE_TRANSCODE


#: 真机片源：4K HEVC 8-bit SDR 的 MKV，单条 AAC；关键帧索引还没采样
_UHD_HEVC_MKV = media(
    video_codec="hevc",
    resolution="2160p",
    audio_tracks=(AAC_STEREO,),
    keyframe_interval_s=None,
)


def test_copy_tiers_failing_twice_lands_on_hardware_transcode_with_gpu():
    """浏览器申报能解 HEVC、实际 hls.js 报 bufferAddCodecError，档 1、2 连败。

    网页状态机连败两次后带上来的是直通档 {0, 1, 2}——有显卡就该落档 3，
    不能弹软件转码同意框。
    """
    failed = frozenset(
        {PlaybackTier.DIRECT_PLAY, PlaybackTier.REMUX, PlaybackTier.AUDIO_TRANSCODE}
    )
    assert not needs_keyframe_probe(_UHD_HEVC_MKV, CHROME_HEVC, WITH_GPU, failed_tiers=failed)
    decision = decide_playback(_UHD_HEVC_MKV, CHROME_HEVC, WITH_GPU, failed_tiers=failed)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.video.action == "transcode"


def test_copy_tiers_failing_twice_without_gpu_still_asks_for_software_consent():
    failed = frozenset(
        {PlaybackTier.DIRECT_PLAY, PlaybackTier.REMUX, PlaybackTier.AUDIO_TRANSCODE}
    )
    decision = decide_playback(_UHD_HEVC_MKV, CHROME_HEVC, NO_GPU, failed_tiers=failed)
    assert isinstance(decision, ConsentRequired)
    assert decision.tier is PlaybackTier.SOFTWARE_TRANSCODE


def test_hardware_tier_reported_failed_falls_to_software_consent():
    """硬件档真失败过（带着档 3 回来）才落档 4——这正是旧网页把没试过的档 3
    也标失败时用户看到的同意框（理由里带「关键帧索引尚未就绪」+「已自动降档」）。"""
    failed = frozenset(
        {
            PlaybackTier.DIRECT_PLAY,
            PlaybackTier.REMUX,
            PlaybackTier.AUDIO_TRANSCODE,
            PlaybackTier.HARDWARE_TRANSCODE,
        }
    )
    decision = decide_playback(_UHD_HEVC_MKV, CHROME_HEVC, WITH_GPU, failed_tiers=failed)
    assert isinstance(decision, ConsentRequired)
    assert decision.tier is PlaybackTier.SOFTWARE_TRANSCODE
    assert "关键帧索引尚未就绪" in render_value(decision.reason)
    assert "已自动降档" in render_value(decision.reason)


def test_all_tiers_failed_is_rejected_with_suggestion():
    decision = decide_playback(
        media(),
        CHROME_NO_HEVC,
        NO_GPU_SOFT_ON,
        failed_tiers=frozenset(
            {
                PlaybackTier.REMUX,
                PlaybackTier.AUDIO_TRANSCODE,
                PlaybackTier.SOFTWARE_TRANSCODE,
            }
        ),
    )
    assert isinstance(decision, PlaybackRejected)
    assert render_value(decision.suggestion)


# ---------------------------------------------------------------------------
# 用户点选音轨（web-player.md §6.9）
# ---------------------------------------------------------------------------

JPN_AAC = AudioTrack(ref="embedded:1", codec="aac", channels=2, language="jpn", is_default=True)
CHI_AAC = AudioTrack(ref="embedded:2", codec="aac", channels=2, language="chi")
CHI_DTS = AudioTrack(ref="embedded:2", codec="dts", channels=6, language="chi")


def test_preferred_audio_is_honoured():
    """用户点了第二条轨就放第二条，不管默认轨是哪条。"""
    decision = decide_playback(
        media(container="mp4", audio_tracks=(JPN_AAC, CHI_AAC)),
        CHROME_HEVC,
        WITH_GPU,
        preferred_audio="embedded:2",
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.audio.track_ref == "embedded:2"


def test_non_default_audio_forces_remux_out_of_direct_play():
    """直出档整份文件交给 <video>，浏览器只放默认轨——选了别的轨就必须重封装。

    这一条不只是新功能的边界：不加这个判定，「自动换轨」也会悄悄落进档 0，
    结果是决策说放第二条、用户听到的还是第一条。
    """
    profile = media(container="mp4", audio_tracks=(JPN_AAC, CHI_AAC))
    # 不点选：默认轨能直通 → mp4 容器走直出
    assert decide_playback(profile, CHROME_HEVC, WITH_GPU).tier is PlaybackTier.DIRECT_PLAY
    # 点选第二条 → 必须降到 remux 才能把它 map 出来
    picked = decide_playback(profile, CHROME_HEVC, WITH_GPU, preferred_audio="embedded:2")
    assert picked.tier is PlaybackTier.REMUX
    assert picked.audio.track_ref == "embedded:2"
    assert "默认音轨" in render_value(picked.reason)


def test_picking_default_audio_keeps_direct_play():
    """点选的就是默认轨时不该白白掉档。"""
    decision = decide_playback(
        media(container="mp4", audio_tracks=(JPN_AAC, CHI_AAC)),
        CHROME_HEVC,
        WITH_GPU,
        preferred_audio="embedded:1",
    )
    assert decision.tier is PlaybackTier.DIRECT_PLAY


def test_policy_pick_plays_without_being_asked_and_needs_remux():
    """默认轨策略挑中的轨（``preferred``，如英文片的英语原声）不经用户点选就放它；
    它不是容器默认轨（国语配音标了默认），直出放不了它，要重封装——和用户点选同一个判定。"""
    dub = AudioTrack(ref="embedded:1", codec="aac", channels=2, language="chi", is_default=True)
    original = AudioTrack(
        ref="embedded:2", codec="aac", channels=2, language="eng", preferred=True
    )
    decision = decide_playback(
        media(container="mp4", audio_tracks=(dub, original)), CHROME_HEVC, WITH_GPU
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.audio.track_ref == "embedded:2"
    assert decision.tier is PlaybackTier.REMUX


def test_policy_pick_on_the_container_default_keeps_direct_play():
    """策略挑的就是容器默认轨（绝大多数片子）：照旧直出，不为策略多起一次重封装。"""
    original = AudioTrack(
        ref="embedded:1", codec="aac", channels=2, language="eng", is_default=True, preferred=True
    )
    dub = AudioTrack(ref="embedded:2", codec="aac", channels=2, language="chi")
    decision = decide_playback(
        media(container="mp4", audio_tracks=(original, dub)), CHROME_HEVC, WITH_GPU
    )
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert decision.audio.track_ref == "embedded:1"


def test_unrecognized_audio_codec_is_never_the_automatic_pick():
    """探测认不出编码的轨谁也解不了：自动挑选跳过它。

    《交锋》的菁彩声 av3a 排第一、没标 default，按「否则取第一条」就会选中它。
    """
    vivid = AudioTrack(ref="embedded:0", codec=None, channels=10, language="chi")
    aac = AudioTrack(ref="embedded:1", codec="aac", channels=2, language="chi")
    profile = media(container="mp4", audio_tracks=(vivid, aac))
    decision = decide_playback(profile, CHROME_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.audio.track_ref == "embedded:1"


def test_preferred_audio_transcodes_instead_of_switching_away():
    """用户点的轨放不了就转它，**绝不能**替他换回另一条能直通的。

    自动换轨是「用户没表态时帮他找一条能放的」；他表了态还替他改，等于点了没用。
    """
    decision = decide_playback(
        media(audio_tracks=(JPN_AAC, CHI_DTS)),
        CHROME_HEVC,
        WITH_GPU,
        preferred_audio="embedded:2",
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.audio.track_ref == "embedded:2"
    assert decision.audio.action == "transcode"
    assert decision.tier is PlaybackTier.AUDIO_TRANSCODE


def test_unknown_preferred_audio_falls_back_to_automatic():
    """点选的轨不在这个文件里（换了版本文件）：退回自动选轨，不能报错也不能静音。"""
    decision = decide_playback(
        media(container="mp4", audio_tracks=(JPN_AAC,)),
        CHROME_HEVC,
        WITH_GPU,
        preferred_audio="embedded:9",
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.audio.track_ref == "embedded:1"
    assert decision.tier is PlaybackTier.DIRECT_PLAY


def test_plan_carries_candidate_audio_tracks():
    """候选列表由决策层给：前端要靠它渲染音轨菜单，不该再回头查文件详情。"""
    decision = decide_playback(
        media(audio_tracks=(JPN_AAC, CHI_AAC)), CHROME_HEVC, WITH_GPU
    )
    assert isinstance(decision, PlaybackPlan)
    assert [t.ref for t in decision.audio_tracks] == ["embedded:1", "embedded:2"]
    assert [t.language for t in decision.audio_tracks] == ["jpn", "chi"]


# ---------------------------------------------------------------------------
# 用户画质上限（§10「手动选清晰度」：弱网救急）
# ---------------------------------------------------------------------------


def test_quality_cap_forces_transcode_when_source_exceeds():
    """源 2160p、用户限 720p：即使编码可直通也必须转码降下去。"""
    plan = decide_playback(
        media(resolution="2160p"), CHROME_NO_HEVC, WITH_GPU, max_height=720
    )
    assert isinstance(plan, PlaybackPlan)
    assert plan.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert plan.video.action == "transcode"
    assert plan.video.height == 720


def test_quality_cap_keeps_direct_when_source_within_limit():
    """上限是上限不是目标：1080p 源限 1080p，照常直通（无损优于转码）。"""
    plan = decide_playback(
        media(resolution="1080p"), CHROME_NO_HEVC, WITH_GPU, max_height=1080
    )
    assert isinstance(plan, PlaybackPlan)
    assert plan.tier is PlaybackTier.REMUX
    assert plan.video.action == "copy"


def test_quality_cap_combines_with_admin_limit():
    """用户上限与管理员 max_transcode_height 取更小的那个。"""
    policy = PlaybackPolicy(hardware_available=True, max_transcode_height=720)
    plan = decide_playback(
        media(resolution="2160p"), CHROME_NO_HEVC, policy, max_height=1080
    )
    assert isinstance(plan, PlaybackPlan)
    assert plan.video.height == 720


def test_quality_cap_applies_to_probed_strm_only():
    """探测到规格的 strm 照常按画质上限转码；没有规格的无从转码，仍旧直连。"""
    capped = decide_playback(
        media(is_strm=True, resolution="2160p"), CHROME_NO_HEVC, WITH_GPU, max_height=480
    )
    assert isinstance(capped, PlaybackPlan)
    assert capped.video.action == "transcode"
    assert capped.video.height == 480

    unprobed = decide_playback(
        MediaProfile(file_id=7, is_strm=True), CHROME_NO_HEVC, WITH_GPU, max_height=480
    )
    assert isinstance(unprobed, PlaybackPlan)
    assert unprobed.tier is PlaybackTier.DIRECT_PLAY


def test_copy_audio_plan_carries_codec_and_channels():
    """直通计划也要带源轨 codec/声道——诊断面板靠它回答「直通的是什么」。

    不带的表现就是面板上那格「直通 · 未知」；与视频侧当年 hvc1 打标的坑同构
    （copy 计划不带 codec，下游要用时已经没有了）。
    """
    decision = decide_playback(
        media(container="mp4", audio_tracks=(AC3_51,)), SAFARI_MAC, WITH_GPU
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.audio.action == "copy"
    assert decision.audio.codec == "ac3"
    assert decision.audio.channels == 6

    universal_decision = decide_playback(
        media(audio_tracks=(AC3_51,)), universal_capability(), WITH_GPU
    )
    assert isinstance(universal_decision, PlaybackPlan)
    assert universal_decision.audio.codec == "ac3"

    strm_decision = decide_playback(
        MediaProfile(file_id=7, is_strm=True, audio_tracks=(AC3_51,)), CHROME_HEVC, WITH_GPU
    )
    assert isinstance(strm_decision, PlaybackPlan)
    assert strm_decision.audio.codec == "ac3"


# ---------------------------------------------------------------------------
# PGS 烧录：硬边界 1 的唯一例外，必须由用户显式选中触发（Emby 语义）
# ---------------------------------------------------------------------------

PGS_MEDIA_KW = dict(
    subtitle_tracks=(
        SubtitleTrack(ref="embedded:0", codec="subrip", language="eng"),
        SubtitleTrack(ref="embedded:1", codec="hdmv_pgs_subtitle", language="chi"),
    )
)


def test_selecting_pgs_burns_and_forces_transcode():
    """选中 PGS → 视频转码 + burn_subtitle；有显卡落档 3。"""
    decision = decide_playback(
        media(**PGS_MEDIA_KW), CHROME_NO_HEVC, WITH_GPU, preferred_subtitle="embedded:1"
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.video.action == "transcode"
    assert decision.video.burn_subtitle == "embedded:1"
    assert "压制" in render_value(decision.reason)
    # 被烧的轨仍在旁挂清单里：前端菜单要靠它渲染选中态
    assert any(s.track_ref == "embedded:1" for s in decision.subtitles)


def test_selecting_pgs_without_gpu_requires_consent():
    """无显卡时烧录落到软件转码——沿用既有的同意链路，不静默烧 CPU。"""
    decision = decide_playback(
        media(**PGS_MEDIA_KW), CHROME_NO_HEVC, NO_GPU, preferred_subtitle="embedded:1"
    )
    assert isinstance(decision, ConsentRequired)


@pytest.mark.parametrize("selected", [None, "off", "embedded:0"])
def test_text_or_no_subtitle_never_changes_video_policy(selected):
    """文本轨 / 关字幕 / 不选：视频策略完全不变（默认硬边界照旧）。"""
    decision = decide_playback(
        media(**PGS_MEDIA_KW), CHROME_NO_HEVC, WITH_GPU, preferred_subtitle=selected
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.REMUX
    assert decision.video.action == "copy"
    assert decision.video.burn_subtitle is None


def test_stale_pgs_ref_is_ignored():
    """引用不在本文件里（换了版本轨序变了）→ 宁可不烧也不能烧错轨。"""
    decision = decide_playback(
        media(**PGS_MEDIA_KW), CHROME_NO_HEVC, WITH_GPU, preferred_subtitle="embedded:9"
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.video.burn_subtitle is None
    assert decision.tier is PlaybackTier.REMUX


def test_probed_strm_burns_selected_pgs():
    """探测到规格的 strm 与本地文件一样：选中 PGS 就转码烧录。"""
    decision = decide_playback(
        media(is_strm=True, container="mp4", **PGS_MEDIA_KW),
        CHROME_NO_HEVC,
        WITH_GPU,
        preferred_subtitle="embedded:1",
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.video.action == "transcode"
    assert decision.video.burn_subtitle is not None


# 网页自己画 PGS（#1174）：选中不烧，用户显式要求才烧
OVERLAY_CHROME = ClientCapability(
    video=CHROME_NO_HEVC.video,
    audio=CHROME_NO_HEVC.audio,
    containers=CHROME_NO_HEVC.containers,
    pgs_overlay=True,
)


def test_overlay_client_selecting_pgs_keeps_video_copy():
    """观看记忆里的轨走同一个入参，所以下次打开也不会因为上次选过 PGS 整片转码。"""
    decision = decide_playback(
        media(**PGS_MEDIA_KW), OVERLAY_CHROME, WITH_GPU, preferred_subtitle="embedded:1"
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.REMUX
    assert decision.video.action == "copy"
    assert decision.video.burn_subtitle is None


def test_overlay_client_burns_only_on_explicit_request():
    decision = decide_playback(
        media(**PGS_MEDIA_KW),
        OVERLAY_CHROME,
        WITH_GPU,
        preferred_subtitle="embedded:1",
        burn_requested=True,
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.video.burn_subtitle == "embedded:1"


def test_explicit_burn_without_gpu_still_asks_for_software_consent():
    decision = decide_playback(
        media(**PGS_MEDIA_KW),
        OVERLAY_CHROME,
        NO_GPU,
        preferred_subtitle="embedded:1",
        burn_requested=True,
    )
    assert isinstance(decision, ConsentRequired)


@pytest.mark.parametrize("selected", [None, "off", "embedded:0", "embedded:9"])
def test_burn_request_only_applies_to_a_pgs_track_of_this_file(selected):
    """文本轨 / 关字幕 / 引用不在本文件：带着显式要求也不烧，宁可不烧也不能烧错轨。"""
    decision = decide_playback(
        media(**PGS_MEDIA_KW),
        OVERLAY_CHROME,
        WITH_GPU,
        preferred_subtitle=selected,
        burn_requested=True,
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.video.action == "copy"
    assert decision.video.burn_subtitle is None


def test_disc_pgs_follows_the_same_rule_for_overlay_clients():
    """原盘的字幕也抽得出来（disc-playback.md §8）：选中由播放器画，要压制还得显式要求。"""
    disc = media(container="bluray", disc_clips=2, **PGS_MEDIA_KW)
    drawn = decide_playback(disc, OVERLAY_CHROME, WITH_GPU, preferred_subtitle="embedded:1")
    assert isinstance(drawn, PlaybackPlan)
    assert drawn.video.action == "copy"
    assert drawn.video.burn_subtitle is None
    burned = decide_playback(
        disc, OVERLAY_CHROME, WITH_GPU, preferred_subtitle="embedded:1", burn_requested=True
    )
    assert isinstance(burned, PlaybackPlan)
    assert burned.video.burn_subtitle == "embedded:1"


def test_keyframe_probe_follows_the_burn_decision():
    """网页选中 PGS 仍是直通，关键帧密度要照常采样；显式压制才不需要。"""
    profile = media(**PGS_MEDIA_KW)
    assert needs_keyframe_probe(profile, OVERLAY_CHROME, WITH_GPU, preferred_subtitle="embedded:1")
    assert not needs_keyframe_probe(
        profile, OVERLAY_CHROME, WITH_GPU, preferred_subtitle="embedded:1", burn_requested=True
    )
    assert not needs_keyframe_probe(
        profile, CHROME_NO_HEVC, WITH_GPU, preferred_subtitle="embedded:1"
    )


def test_unrelated_failure_history_is_not_marked_as_degraded():
    """带着「档 1 失败」的历史来开烧录会话：目标本来就是档 3，与那次失败
    无关，不能标 degraded_from——否则诊断面板给毫无关系的会话挂红字。"""
    decision = decide_playback(
        media(**PGS_MEDIA_KW),
        CHROME_NO_HEVC,
        WITH_GPU,
        preferred_subtitle="embedded:1",
        failed_tiers=frozenset({PlaybackTier.REMUX}),
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.degraded_from is None
    assert "已自动降档" not in render_value(decision.reason)


def test_real_degrade_still_marks_the_origin_tier():
    """真被 failed_tiers 顶下来的会话要标起点档位（§6.3 的既有语义不变）。"""
    decision = decide_playback(
        media(),  # 默认可 REMUX
        CHROME_NO_HEVC,
        WITH_GPU,
        failed_tiers=frozenset({PlaybackTier.REMUX, PlaybackTier.AUDIO_TRANSCODE}),
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.degraded_from is PlaybackTier.REMUX
    assert "已自动降档" in render_value(decision.reason)


def test_universal_capability_keeps_subtitles_and_the_chosen_audio_track():
    """App 的自研引擎直出原文件：字幕菜单与叠加层靠计划里的字幕清单，本机切音轨靠计划里的
    音轨引用——全解码分支也得带上它们，且认用户点选 / 记住的那条音轨。"""
    subs = (
        SubtitleTrack(ref="embedded:2", codec="subrip", language="chi", is_default=True),
        SubtitleTrack(ref="embedded:3", codec="hdmv_pgs_subtitle", language="eng"),
    )
    profile = media(audio_tracks=(TRUEHD_71, CHI_DTS), subtitle_tracks=subs)
    full = universal_capability()
    decision = decide_playback(profile, full, NO_GPU, preferred_audio="embedded:2")
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert [(s.track_ref, s.kind) for s in decision.subtitles] == [
        ("embedded:2", "vtt"), ("embedded:3", "pgs"),
    ]
    assert decision.audio.track_ref == "embedded:2" and decision.audio.codec == "dts"
    # 没点选（或点了不存在的轨）：用默认轨
    decision = decide_playback(profile, full, NO_GPU, preferred_audio="embedded:9")
    assert decision.audio.track_ref == "embedded:1"


def test_universal_capability_remuxes_multi_clip_disc_but_direct_plays_single_clip():
    """原盘（disc-playback.md §3.4）：多剪辑主片没有单文件可直连，全解码播放器也只能
    走 concat copy 到 HLS——仍然不重编码；单剪辑原盘照旧档 0。"""
    multi = media(container="bluray", video_codec="hevc", disc_clips=3)
    decision = decide_playback(multi, universal_capability(), NO_GPU, preferred_audio="embedded:1")
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.REMUX
    assert decision.container == "hls-fmp4"
    assert decision.video.action == "copy" and decision.audio.action == "copy"
    assert decision.audio.track_ref == "embedded:1"
    assert "3 段" in render_value(decision.reason)

    single = media(container="bluray", video_codec="hevc", disc_clips=1)
    decision = decide_playback(single, universal_capability(), NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY


def test_multi_clip_disc_is_direct_played_as_folder_for_disc_capable_player():
    """能读原盘目录的播放器（App 的自研引擎）：多剪辑原盘给档 0 目录直推并带主播放列表名，
    NAS 不起 ffmpeg；没申报的全解码播放器照旧 concat remux（disc-direct-play.md §2.2）。"""
    from dataclasses import replace

    multi = media(container="bluray", video_codec="hevc", disc_clips=3, disc_playlist="00800.mpls")
    native = replace(universal_capability(), disc_folder=True)
    decision = decide_playback(multi, native, NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert decision.disc == "folder" and decision.disc_playlist == "00800.mpls"
    assert "3 段" in render_value(decision.reason)

    decision = decide_playback(multi, universal_capability(), NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.REMUX and decision.disc is None


def test_dvd_folder_is_pushed_as_a_folder_to_disc_capable_players():
    """DVD 目录（VIDEO_TS）没有单个文件可直连：能读目录的播放器按目录直推（自己读 IFO、拼 VOB）；
    原来落到「原文件直连」，取的是个文件夹，一律 404。别的播放器不受影响。"""
    from dataclasses import replace

    dvd = media(container="dvd", video_codec="mpeg2video", resolution="480p", dvd_folder=True)
    native = replace(universal_capability(), disc_folder=True)
    decision = decide_playback(dvd, native, NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert decision.disc == "folder" and decision.disc_playlist is None
    assert "DVD" in render_value(decision.reason)

    decision = decide_playback(dvd, universal_capability(), NO_GPU)
    assert isinstance(decision, PlaybackPlan) and decision.disc is None


def test_single_clip_disc_is_folder_for_disc_capable_player_and_plain_file_otherwise():
    """单剪辑原盘：能读目录的播放器同样按目录直推（EP map 一次定位、播放列表里的语言），
    其余全解码播放器照旧直出那一个 m2ts。"""
    from dataclasses import replace

    single = media(container="bluray", video_codec="hevc", disc_clips=1, disc_playlist="00001.mpls")
    native = replace(universal_capability(), disc_folder=True)
    decision = decide_playback(single, native, NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert decision.disc == "folder" and decision.disc_playlist == "00001.mpls"
    assert "段剪辑" not in render_value(decision.reason)

    decision = decide_playback(single, universal_capability(), NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY and decision.disc is None


def test_iso_is_raw_bytes_for_full_decode_players_and_explained_to_browsers():
    """光盘镜像：服务端读不了盘内结构。自己拉原文件的全解码播放器一律给原字节直推（Infuse、
    带 libbluray 的播放器未必放不了），申报了能读镜像的额外标 disc="image"；指望服务端换封装的
    浏览器明确告知放不了，而不是开一个注定 404 的会话。"""
    from dataclasses import replace

    iso = media(container="iso", video_codec=None)
    native = replace(universal_capability(), disc_image=True)
    decision = decide_playback(iso, native, NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY and decision.disc == "image"

    decision = decide_playback(iso, universal_capability(), NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY and decision.disc is None

    decision = decide_playback(iso, SAFARI_MAC, WITH_GPU)
    assert isinstance(decision, PlaybackRejected)
    assert "ISO" in render_value(decision.reason) and "Infuse" in render_value(decision.suggestion)


def test_readable_iso_is_remuxed_or_transcoded_for_players_that_need_the_server():
    """服务端读出了镜像里的正片（iso_source.py 给出 disc_clips）：不再拒绝，与原盘目录一样按
    常规判定走——编码能直通就换封装，不能就转码；全解码播放器照旧原字节直推。"""
    readable = media(container="iso", disc_clips=1)
    decision = decide_playback(readable, SAFARI_MAC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is not PlaybackTier.DIRECT_PLAY  # ISO 不能整份交给浏览器

    decision = decide_playback(readable, universal_capability(), NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.DIRECT_PLAY


def test_fmp4_copy_audio_track_avoids_truehd_and_prefers_same_language():
    """原盘 HLS remux：TrueHD 装不进 fMP4（ffmpeg 视为 experimental），回退到同语言
    的 AC-3 核心；用户点选的可封装轨优先；全都不可封装时原样返回。"""
    from movieclaw_playback.decide import fmp4_copy_audio_track

    truehd = AudioTrack(
        ref="embedded:0", codec="truehd", channels=8, language="eng", is_default=True
    )
    ac3_chi = AudioTrack(ref="embedded:1", codec="ac3", channels=6, language="chi")
    ac3_eng = AudioTrack(ref="embedded:2", codec="ac3", channels=6, language="eng")
    tracks = (truehd, ac3_chi, ac3_eng)
    assert fmp4_copy_audio_track(tracks, None) is ac3_eng  # 默认轨 TrueHD → 同语言 AC-3
    assert fmp4_copy_audio_track(tracks, "embedded:1") is ac3_chi  # 点选可封装轨照用
    assert fmp4_copy_audio_track(tracks, "embedded:0") is ac3_eng  # 点选 TrueHD → 同语言回退
    assert fmp4_copy_audio_track((truehd,), None) is truehd  # 无可封装轨：原样返回
    assert fmp4_copy_audio_track((), None) is None

    multi = media(container="bluray", audio_tracks=tracks, disc_clips=2)
    decision = decide_playback(multi, universal_capability(), NO_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.audio.track_ref == "embedded:2" and decision.audio.codec == "ac3"



# ---------------------------------------------------------------------------
# 全解码播放器主动要求转码（Jellyfin 码率协商，docs/design/jellyfin-transcode.md §3）
# ---------------------------------------------------------------------------


def test_capped_transcode_uses_hardware_and_keeps_lossy_audio():
    """有显卡：档 3，视频转 H.264、高度取源与 1080p 上限的较小值；AAC 音轨原样保留。"""
    from movieclaw_playback.decide import plan_capped_transcode

    decision = plan_capped_transcode(media(resolution="2160p", video_codec="hevc"), WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.container == "hls-fmp4"
    assert decision.video.action == "transcode" and decision.video.codec == "h264"
    assert decision.video.height == 1080
    assert decision.video.tone_map is False
    assert decision.audio.action == "copy" and decision.audio.codec == "aac"
    assert decision.audio_tracks == (AAC_51,)


def test_capped_transcode_reencodes_heavy_audio_and_maps_hdr():
    """TrueHD 7.1 装不下码率上限：转 E-AC-3 并降到 5.1（由 -ac 折叠，不走立体声降混——
    挂了降混就是立体声装进 5.1，中置环绕全哑）；HDR 源必带 tone-map。点选的音轨优先于默认轨。"""
    from movieclaw_playback.decide import plan_capped_transcode

    flac_stereo = AudioTrack(ref="embedded:2", codec="flac", channels=2)
    profile = media(hdr="HDR10", audio_tracks=(TRUEHD_71, flac_stereo))
    decision = plan_capped_transcode(profile, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.video.tone_map is True
    assert decision.audio.action == "transcode"
    assert decision.audio.codec == "eac3" and decision.audio.channels == 6
    assert decision.audio.downmix is False
    assert "E-AC3" not in render_value(decision.reason) and "EAC3" in render_value(decision.reason)

    chosen = plan_capped_transcode(profile, WITH_GPU, preferred_audio="embedded:2")
    assert isinstance(chosen, PlaybackPlan)
    assert chosen.audio.codec == "aac" and chosen.audio.channels == 2
    assert chosen.audio.track_ref == "embedded:2"


def test_capped_transcode_honors_player_audio_profile_and_ts_container():
    """Infuse 8 的 HLS 视频转码档申报：Container=ts、AudioCodec=aac、MaxAudioChannels=2。
    申报之内才 copy：AAC 立体声照旧 copy；AAC 5.1 超声道、AC-3 5.1 编码不在名单、
    TrueHD 7.1 两者都不满足——一律转 AAC 立体声并降混；分片容器标成 hls-ts。"""
    from movieclaw_playback.decide import plan_capped_transcode

    infuse = dict(segment_container="ts", audio_codecs=frozenset({"aac"}), max_audio_channels=2)
    aac_stereo = AudioTrack(ref="embedded:0", codec="aac", channels=2)
    ac3_51 = AudioTrack(ref="embedded:0", codec="ac3", channels=6)

    kept = plan_capped_transcode(media(audio_tracks=(aac_stereo,)), WITH_GPU, **infuse)
    assert isinstance(kept, PlaybackPlan)
    assert kept.container == "hls-ts"
    assert kept.audio.action == "copy" and kept.audio.codec == "aac"

    for track in (AAC_51, ac3_51, TRUEHD_71):
        decision = plan_capped_transcode(media(audio_tracks=(track,)), WITH_GPU, **infuse)
        assert isinstance(decision, PlaybackPlan), track
        assert decision.audio.action == "transcode", track
        assert decision.audio.codec == "aac" and decision.audio.channels == 2, track
        assert decision.audio.downmix is True, track

    # 没申报（网页端 / 旧客户端）：行为与以前完全一致——多声道转 E-AC-3、容器 fMP4
    default = plan_capped_transcode(media(audio_tracks=(TRUEHD_71,)), WITH_GPU)
    assert isinstance(default, PlaybackPlan)
    assert default.container == "hls-fmp4" and default.audio.codec == "eac3"


def test_capped_transcode_max_height_and_software_fallback():
    """无显卡但软转已开：档 4；max_height 是上限，只会把高度压得更低。"""
    from movieclaw_playback.decide import plan_capped_transcode

    decision = plan_capped_transcode(media(), NO_GPU_SOFT_ON, max_height=480)
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.SOFTWARE_TRANSCODE
    assert decision.video.height == 480

    taller = plan_capped_transcode(media(resolution="720p"), NO_GPU_SOFT_ON, max_height=1080)
    assert isinstance(taller, PlaybackPlan)
    assert taller.video.height == 720


@pytest.mark.parametrize(
    ("profile", "policy", "keyword"),
    [
        (media(), NO_GPU, "软件转码未开启"),
        (media(hdr="HDR10"), NO_GPU_SOFT_ON, "色调映射"),
        (MediaProfile(file_id=7, is_strm=True), WITH_GPU, "strm"),
        (media(container="bluray", disc_clips=1), WITH_GPU, "原盘"),
    ],
)
def test_capped_transcode_rejections(profile, policy, keyword):
    """拒绝的四种情形都要给出中文理由：协议层据此回落直连并写日志。
    strm 只有探测不到规格时才拒绝（探测到的与本地文件一样能转）。"""
    from movieclaw_playback.decide import plan_capped_transcode

    decision = plan_capped_transcode(profile, policy)
    assert isinstance(decision, PlaybackRejected)
    assert keyword in render_value(decision.reason)


# ---------------------------------------------------------------------------
# 硬件档在执行时落空（远程 Worker 接不了）后的降档
# ---------------------------------------------------------------------------

SOFT_ON_WITH_GPU = PlaybackPolicy(hardware_available=True, software_transcode_enabled=True)


def test_hdr_is_not_handed_to_the_cpu_after_the_hardware_tier_failed():
    """决策时远程 Mac 算作硬件，执行时它却接不了：降下来的 HDR 不能让 NAS 用 CPU
    做色调映射（真机：4K HDR 原盘首帧 12.6 秒、33 秒卡 3 次）。"""
    decision = decide_playback(
        media(video_codec="hevc", resolution="2160p", hdr="HDR10"),
        CHROME_NO_HEVC,
        SOFT_ON_WITH_GPU,
        failed_tiers=frozenset({PlaybackTier.HARDWARE_TRANSCODE}),
    )
    assert isinstance(decision, PlaybackRejected)
    assert "色调映射" in render_value(decision.reason)


def test_profile_5_is_handed_to_software_after_the_hardware_tier_failed():
    """实验：P5 因本机后端不认 RPU 降档（failed_tiers 含硬件档）时允许走软件 tonemapx
    （apply_dovi 认 RPU），区别于 HDR10 仍拒绝 CPU tone-map。"""
    decision = decide_playback(
        dv(5, False),
        CHROME_NO_HEVC,
        SOFT_ON_WITH_GPU,
        failed_tiers=frozenset({PlaybackTier.HARDWARE_TRANSCODE}),
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.SOFTWARE_TRANSCODE
    assert decision.video.dolby_vision == "apply"
    assert decision.video.tone_map is True


def test_sdr_still_falls_back_to_software_after_the_hardware_tier_failed():
    decision = decide_playback(
        media(video_codec="hevc"),
        CHROME_NO_HEVC,
        SOFT_ON_WITH_GPU,
        failed_tiers=frozenset({PlaybackTier.HARDWARE_TRANSCODE}),
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.SOFTWARE_TRANSCODE


def test_transcode_plan_carries_the_source_codec():
    """远程 Mac 按片源编码决定硬解还是软解（VC-1 硬要硬件帧会失败）。"""
    decision = decide_playback(media(video_codec="vc1"), CHROME_NO_HEVC, WITH_GPU)
    assert isinstance(decision, PlaybackPlan)
    assert decision.video.action == "transcode"
    assert decision.video.source_codec == "vc1"


# ---------------------------------------------------------------------------
# 原生播放器申报的容器与本机切轨（Android TV 的 ExoPlayer，docs/design/androidtv-app.md §4.2）
# ---------------------------------------------------------------------------

EXOPLAYER = ClientCapability(
    video=(VideoSupport("h264"), VideoSupport("hevc"), VideoSupport("vp9")),
    audio=(AudioSupport("aac"), AudioSupport("ac3"), AudioSupport("opus")),
    containers=frozenset({"mp4", "mkv", "webm", "ts", "hls-fmp4"}),
    mse="none",
    native_hls=True,
    local_tracks=True,
)


@pytest.mark.parametrize("container", ["mkv", "webm", "ts"])
def test_declared_containers_play_the_original_file(container):
    """原生播放器申报能直接解封装的容器：给档 0 原文件，不在服务端重封装。"""
    decision = decide_playback(media(container=container), EXOPLAYER, WITH_GPU)
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert decision.container == "mp4"


def test_browsers_still_remux_mkv():
    """浏览器只申报 mp4 / hls-fmp4：mkv 照旧重封装，现有客户端行为不变。"""
    assert decide_playback(media(), CHROME_HEVC, WITH_GPU).tier is PlaybackTier.REMUX


def test_declared_container_still_checks_codecs():
    """容器能直连不等于什么都放得了：编码照样由服务端核对。"""
    decision = decide_playback(media(video_codec="vc1"), EXOPLAYER, WITH_GPU)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE


def test_local_tracks_keep_direct_play_for_a_non_default_track():
    """本机能切轨的播放器选了非默认轨也直连，计划里带上那条让它自己选中。"""
    profile = media(audio_tracks=(JPN_AAC, CHI_AAC))
    picked = decide_playback(profile, EXOPLAYER, WITH_GPU, preferred_audio="embedded:2")
    assert picked.tier is PlaybackTier.DIRECT_PLAY
    assert picked.audio.track_ref == "embedded:2"
    without = ClientCapability(**{**vars(EXOPLAYER), "local_tracks": False})
    remuxed = decide_playback(profile, without, WITH_GPU, preferred_audio="embedded:2")
    assert remuxed.tier is PlaybackTier.REMUX


def test_declared_container_skips_keyframe_probe():
    """直连原文件用不上关键帧密度：预热不为它读盘采样。"""
    assert not needs_keyframe_probe(media(keyframe_interval_s=None), EXOPLAYER, WITH_GPU)


#: Android 的真实申报：TrueHD 也在里面（ExoPlayer 能解或直通功放），声道上限一律报 8
ANDROID_TRUEHD = ClientCapability(
    **{
        **vars(EXOPLAYER),
        "audio": tuple(AudioSupport(c, 8) for c in ("aac", "ac3", "eac3", "dts", "truehd")),
    }
)
DV_TRUEHD = media(
    video_codec="hevc", hdr="Dolby Vision", dv_profile=8, dv_bl_compatible=True,
    color_space="BT.2020", bit_depth=10,
    audio_tracks=(AudioTrack(ref="embedded:0", codec="truehd", channels=8, language="eng",
                             is_default=True),),
)


def test_declared_truehd_direct_plays_the_original_file():
    """申报了 TrueHD 的播放器直连原文件时照旧原样放 TrueHD（#884 的修复不碰档 0）。"""
    sdr = media(video_codec="hevc", audio_tracks=DV_TRUEHD.audio_tracks)
    decision = decide_playback(sdr, ANDROID_TRUEHD, WITH_GPU)
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert decision.audio.action == "copy" and decision.audio.codec == "truehd"


def test_declared_truehd_is_not_copied_into_hls_segments():
    """#884：杜比视界片在不支持的电视上要转码，申报了 TrueHD 也不能原样复制——档 1 起输出是
    fMP4，TrueHD 封不进（ffmpeg 写头报「Experimental feature」退出码 88）。转 E-AC-3，
    7.1 降到 5.1（ffmpeg 的 eac3 编码器最多 6 声道），交给 -ac 折叠、不走立体声降混。"""
    decision = decide_playback(DV_TRUEHD, ANDROID_TRUEHD, WITH_GPU)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.audio.action == "transcode"
    assert (decision.audio.codec, decision.audio.channels) == ("eac3", 6)
    assert decision.audio.downmix is False
    assert "封装不进 HLS 分片" in render_value(decision.reason)

    # 换封装档同理：视频照旧 copy，音频转码
    remux = decide_playback(media(container="m2ts", audio_tracks=DV_TRUEHD.audio_tracks),
                            ANDROID_TRUEHD, WITH_GPU)
    assert remux.tier is PlaybackTier.AUDIO_TRANSCODE
    assert remux.audio.action == "transcode" and remux.audio.codec == "eac3"
    assert needs_keyframe_probe(
        media(container="m2ts", audio_tracks=DV_TRUEHD.audio_tracks, keyframe_interval_s=None),
        ANDROID_TRUEHD, WITH_GPU,
    )


def test_truehd_switches_to_its_ac3_core_before_transcoding():
    """同语言有能封进 fMP4 的轨（蓝光 TrueHD 拆出的 AC-3 核心）：换轨直通优于转码；
    用户自己点选了 TrueHD 就转它，不替他换轨。"""
    core = AudioTrack(ref="embedded:1", codec="ac3", channels=6, language="eng")
    profile = media(**{**vars(DV_TRUEHD), "audio_tracks": (*DV_TRUEHD.audio_tracks, core)})
    decision = decide_playback(profile, ANDROID_TRUEHD, WITH_GPU)
    assert decision.audio.action == "copy" and decision.audio.track_ref == "embedded:1"

    picked = decide_playback(profile, ANDROID_TRUEHD, WITH_GPU, preferred_audio="embedded:0")
    assert picked.audio.action == "transcode" and picked.audio.track_ref == "embedded:0"


def test_eac3_never_asks_for_more_than_six_channels():
    """播放器申报能解 8 声道 E-AC-3，编码器却只到 5.1：7.1 源只转到 6 声道。"""
    decision = decide_playback(
        media(video_codec="hevc", audio_tracks=(TRUEHD_71,)), SAFARI_MAC, WITH_GPU
    )
    assert (decision.audio.codec, decision.audio.channels) == ("eac3", 6)


BLURAY_EXO = ClientCapability(
    **{
        **vars(EXOPLAYER),
        "audio": (AudioSupport("aac"), AudioSupport("ac3"), AudioSupport("truehd")),
        "bluray_clips": True,
    }
)
BLURAY_TRUEHD = AudioTrack(ref="embedded:0", codec="truehd", channels=6, is_default=True)


@pytest.mark.parametrize("container", ["bluray", "iso"])
def test_bluray_clip_player_direct_plays_the_main_title(container):
    """能按剪辑清单播放的播放器（Android 统一引擎）：蓝光原盘目录与蓝光镜像都给档 0、交付方式
    clips，带上服务端选的主播放列表——NAS 不起 ffmpeg（disc-clip-play.md）。"""
    disc = media(
        container=container, disc_clips=3, disc_playlist="00800.mpls", disc_format="bluray",
        audio_tracks=(BLURAY_TRUEHD,),
    )
    decision = decide_playback(disc, BLURAY_EXO, WITH_GPU)
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert decision.disc == "clips" and decision.disc_playlist == "00800.mpls"


def test_bluray_clips_still_check_codecs_and_leave_dvd_and_old_players_alone():
    """剪辑清单只替换「怎么供字节」：解不了的编码照旧换封装 / 转码；DVD 镜像不走它；
    没申报的播放器维持服务端换封装。"""
    bluray = media(
        container="bluray", disc_clips=2, disc_format="bluray", audio_tracks=(BLURAY_TRUEHD,)
    )
    vc1 = decide_playback(media(**{**vars(bluray), "video_codec": "vc1"}), BLURAY_EXO, WITH_GPU)
    assert vc1.tier is PlaybackTier.HARDWARE_TRANSCODE and vc1.disc is None
    dvd = media(container="iso", video_codec="mpeg2video", disc_clips=1, disc_format="dvd")
    assert decide_playback(dvd, BLURAY_EXO, WITH_GPU).disc is None
    old = ClientCapability(**{**vars(BLURAY_EXO), "bluray_clips": False})
    remuxed = decide_playback(bluray, old, WITH_GPU)
    assert remuxed.tier is not PlaybackTier.DIRECT_PLAY and remuxed.disc is None


BLURAY_LPCM = AudioTrack(ref="embedded:0", codec="pcm_bluray", channels=6, is_default=True)


def test_bluray_clips_skip_vc1_even_when_the_player_decodes_it():
    """有 VC-1 硬解的盒子：剪辑解复用器读不了 VC-1，直推只有声音——仍交给服务端。"""
    vc1_video = (*BLURAY_EXO.video, VideoSupport("vc1"))
    vc1_box = ClientCapability(**{**vars(BLURAY_EXO), "video": vc1_video})
    disc = media(
        container="bluray", video_codec="vc1", disc_clips=2, disc_format="bluray",
        audio_tracks=(BLURAY_TRUEHD,),
    )
    decision = decide_playback(disc, vc1_box, WITH_GPU)
    assert decision.disc is None


def test_bluray_lpcm_plays_only_through_clips():
    """LPCM 只有剪辑解复用器读得了：剪辑直推时直通；其余档（不认剪辑的播放器、烧录 PGS）
    一律转音频——原样复制进 fMP4 封不进去。"""
    disc = media(
        container="bluray", disc_clips=2, disc_format="bluray", audio_tracks=(BLURAY_LPCM,),
        subtitle_tracks=(
            SubtitleTrack(ref="embedded:1", codec="hdmv_pgs_subtitle", language="chi"),
        ),
    )
    clips = decide_playback(disc, BLURAY_EXO, WITH_GPU)
    assert clips.tier is PlaybackTier.DIRECT_PLAY and clips.disc == "clips"
    assert clips.audio.action == "copy" and clips.audio.codec == "pcm_bluray"

    old = ClientCapability(**{**vars(BLURAY_EXO), "bluray_clips": False})
    remuxed = decide_playback(disc, old, WITH_GPU)
    assert remuxed.disc is None and remuxed.audio.action == "transcode"

    burned = decide_playback(disc, BLURAY_EXO, WITH_GPU, preferred_subtitle="embedded:1")
    assert burned.disc is None and burned.audio.action == "transcode"


def test_hdr_without_free_hardware_says_busy_when_the_remote_transcoder_is_full():
    """远程转码器在线但名额占满：不说「未检测到硬件」（会把人支去查一台好好的转码器），
    说正忙、稍候或停掉别的转码。"""
    from dataclasses import replace

    hdr = media(hdr="HDR10", bit_depth=10, video_codec="hevc")
    sdr_screen = replace(SAFARI_MAC, hdr_passthrough=False)
    busy = PlaybackPolicy(hardware_available=False, hardware_busy=True)
    decision = decide_playback(hdr, sdr_screen, busy)
    assert isinstance(decision, PlaybackRejected)
    assert "正忙" in render_value(decision.reason) and "未检测到" not in render_value(
        decision.reason
    )

    decision = decide_playback(hdr, sdr_screen, NO_GPU)
    assert isinstance(decision, PlaybackRejected)
    assert "未检测到可用的硬件加速设备" in render_value(decision.reason)


# ---------------------------------------------------------------------------
# 杜比视界按 profile（台账有 dv_profile 之后；电视申报能解的 profile、能退回基础层的 profile）
# ---------------------------------------------------------------------------

from dataclasses import replace as _replace  # noqa: E402

DV_TV = _replace(
    EXOPLAYER,
    hdr_passthrough=True,
    dolby_vision_profiles=frozenset({5, 8}),
    dolby_vision_base_layer_profiles=frozenset({8}),
)
HDR10_TV = _replace(
    EXOPLAYER, hdr_passthrough=True, dolby_vision_base_layer_profiles=frozenset({8})
)
SDR_TV = _replace(EXOPLAYER, dolby_vision_base_layer_profiles=frozenset({8}))


def dv(profile, compatible):
    return media(
        video_codec="hevc",
        resolution="2160p",
        hdr="Dolby Vision",
        dv_profile=profile,
        dv_bl_compatible=compatible,
    )


def test_dolby_vision_tv_plays_the_profiles_it_decodes_untouched():
    for profile, compatible in ((5, False), (8, True)):
        decision = decide_playback(dv(profile, compatible), DV_TV, WITH_GPU)
        assert decision.tier is PlaybackTier.DIRECT_PLAY, render_value(decision.reason)
        assert "直接解码" in render_value(decision.reason)


def test_hdr10_tv_plays_the_base_layer_of_compatible_profiles():
    decision = decide_playback(dv(8, True), HDR10_TV, WITH_GPU)
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert "基础层" in render_value(decision.reason)


def test_profile_5_still_needs_tone_mapping_without_a_dolby_vision_decoder():
    """P5 的基础层是 IPTPQc2：当 HDR10 放就是绿紫画面"""
    decision = decide_playback(dv(5, False), HDR10_TV, WITH_GPU)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.video.tone_map is True


def test_base_layer_needs_an_hdr_display():
    decision = decide_playback(dv(8, True), SDR_TV, WITH_GPU)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.video.tone_map is True


#: 真机快照（Android 9 投影仪，ExoPlayer）：屏幕报 HDR10 / HLG，HEVC 硬解到 2176p，
#: 没有杜比视界解码器——ExoPlayer 只对 P4 / P8 退回 HEVC 解码器，申报里没有 P7
PROJECTOR = _replace(
    EXOPLAYER,
    video=(VideoSupport("h264"), VideoSupport("hevc", max_height=2176)),
    hdr_passthrough=True,
    dolby_vision_base_layer_profiles=frozenset({4, 8}),
)


@pytest.mark.parametrize("policy", [NO_GPU, WITH_GPU])
def test_profile_7_remuxes_to_the_hdr10_base_layer(policy):
    """P7 的基础层就是 HDR10：没有显卡也不该拒绝（真机曾被「需要显卡做色调映射」拒播）。
    原文件 ExoPlayer 放不了，只给剥掉增强层与 RPU 的换封装，不给直出"""
    decision = decide_playback(dv(7, True), PROJECTOR, policy)
    assert isinstance(decision, PlaybackPlan), decision
    assert decision.tier is PlaybackTier.REMUX, render_value(decision.reason)
    assert decision.video.action == "copy"
    assert decision.video.dolby_vision == "strip"
    assert "HDR10 基础层" in render_value(decision.reason)
    assert needs_keyframe_probe(dv(7, True), PROJECTOR, policy)


def test_profile_7_base_layer_survives_an_audio_transcode():
    """音轨要转码时视频照样 copy，同样只给基础层"""
    source = media(**{**vars(dv(7, True)), "audio_tracks": (DTS_51,)})
    decision = decide_playback(source, PROJECTOR, NO_GPU)
    assert decision.tier is PlaybackTier.AUDIO_TRANSCODE, render_value(decision.reason)
    assert decision.video.dolby_vision == "strip"


def test_profile_7_base_layer_needs_an_hdr_display_and_a_compatible_base_layer():
    """屏幕不能直出 HDR、或基础层不兼容：照旧色调映射，没有显卡就拒绝"""
    sdr = _replace(PROJECTOR, hdr_passthrough=False)
    rejected = decide_playback(dv(7, True), sdr, NO_GPU)
    assert isinstance(rejected, PlaybackRejected)
    assert "Dolby Vision" in render_value(rejected.reason)
    transcoded = decide_playback(dv(7, True), sdr, WITH_GPU)
    assert transcoded.tier is PlaybackTier.HARDWARE_TRANSCODE and transcoded.video.tone_map
    for compatible in (False, None):
        assert isinstance(decide_playback(dv(7, compatible), PROJECTOR, NO_GPU), PlaybackRejected)


def test_profile_7_follows_what_the_client_declares():
    """播放器自己申报能退回 P7 基础层的，照原来直出原文件，不剥层"""
    declared = _replace(PROJECTOR, dolby_vision_base_layer_profiles=frozenset({4, 7, 8}))
    decision = decide_playback(dv(7, True), declared, NO_GPU)
    assert decision.tier is PlaybackTier.DIRECT_PLAY
    assert decision.video.dolby_vision is None


def test_profile_5_is_not_stripped_to_its_base_layer():
    """P5 的基础层是 IPTPQc2，剥掉 RPU 当 HDR10 放就是绿紫画面：仍要色调映射"""
    assert isinstance(decide_playback(dv(5, False), PROJECTOR, NO_GPU), PlaybackRejected)
    assert decide_playback(dv(5, False), PROJECTOR, WITH_GPU).video.dolby_vision == "apply"


def test_profile_7_bluray_clips_go_through_the_server_remux():
    """原盘按剪辑直推时播放器读的是原码流：P7 也走服务端换封装，LPCM 不补直通能力"""
    player = _replace(PROJECTOR, bluray_clips=True)
    disc = media(
        **{
            **vars(dv(7, True)),
            "container": "bluray",
            "disc_clips": 1,
            "disc_format": "bluray",
            "audio_tracks": (BLURAY_LPCM,),
        },
    )
    decision = decide_playback(disc, player, NO_GPU)
    assert decision.disc is None and decision.video.dolby_vision == "strip"
    assert decision.audio.action == "transcode"


def test_unknown_profile_and_old_clients_keep_transcoding():
    """台账没探到 profile、或客户端没申报杜比视界：与原来一样转码，判错就是绿紫画面"""
    transcode = PlaybackTier.HARDWARE_TRANSCODE
    assert decide_playback(dv(None, None), DV_TV, WITH_GPU).tier is transcode
    old_client = _replace(EXOPLAYER, hdr_passthrough=True)
    assert decide_playback(dv(8, True), old_client, WITH_GPU).tier is transcode


# ---------------------------------------------------------------------------
# 杜比视界记录与画面不符（P5 RPU 注进 HDR10 基础层，media_probe._dv_record_contradicted）：
# 探测认定为 HDR10，原文件里的记录还在——照记录解就是整片偏色
# ---------------------------------------------------------------------------

#: 老版本 App 的自研引擎申报（PlayerCapability.native，没有核对记录的能力）
APP_ENGINE = ClientCapability(
    video=(VideoSupport("h264"), VideoSupport("hevc")),
    audio=(AudioSupport("aac"), AudioSupport("ac3"), AudioSupport("eac3")),
    containers=frozenset({"mp4", "hls-fmp4", "mkv", "ts"}),
    hdr_passthrough=True,
    universal=True,
    disc_image=True,
    disc_folder=True,
)
APP_ENGINE_AUDITING = _replace(APP_ENGINE, dolby_vision_record_audit=True)


def mislabeled_dv(**kwargs):
    base = {
        "video_codec": "hevc",
        "resolution": "2160p",
        "hdr": "HDR10",
        "dv_profile": 5,
        "dv_bl_compatible": False,
        "color_space": "BT.2020",
        "audio_tracks": (AudioTrack(ref="embedded:0", codec="eac3", channels=6, is_default=True),),
    }
    base.update(kwargs)
    return media(**base)


def test_mislabeled_dolby_vision_is_recognised_only_with_a_record_and_another_label():
    assert mislabeled_dv().dolby_vision_ignored
    assert not dv(5, False).dolby_vision_ignored
    # 早期探测的行 hdr 为空：杜比视界状态未知，不算
    assert not mislabeled_dv(hdr=None).dolby_vision_ignored
    assert not media(hdr="HDR10").dolby_vision_ignored


def test_engine_that_audits_the_record_still_plays_the_original_file():
    decision = decide_playback(mislabeled_dv(), APP_ENGINE_AUDITING, WITH_GPU)
    assert decision.tier is PlaybackTier.DIRECT_PLAY


def test_old_app_engine_gets_a_remux_that_carries_only_the_base_layer():
    """老版本 App 照记录按 P5 还原：不给原文件，换封装的流不带记录（hvc1）"""
    decision = decide_playback(mislabeled_dv(), APP_ENGINE, WITH_GPU)
    assert decision.tier is PlaybackTier.REMUX, render_value(decision.reason)
    assert decision.video.action == "copy"
    assert decision.video.dolby_vision is None
    assert "杜比视界记录与画面不符" in render_value(decision.reason)
    assert needs_keyframe_probe(mislabeled_dv(), APP_ENGINE, WITH_GPU)


def test_exoplayer_with_a_dolby_vision_decoder_does_not_read_the_original_record():
    """ExoPlayer 认 MKV 的杜比视界记录，设备有 P5 解码器就照记录解 → 只给换封装"""
    decision = decide_playback(mislabeled_dv(audio_tracks=(AAC_51,)), DV_TV, WITH_GPU)
    assert decision.tier is PlaybackTier.REMUX, render_value(decision.reason)
    assert decision.video.dolby_vision is None


def test_mislabeled_dolby_vision_transcodes_without_the_rpu():
    decision = decide_playback(mislabeled_dv(), SDR_TV, WITH_GPU)
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.video.tone_map is True
    assert decision.video.dolby_vision == "ignore"


def test_profile_5_transcode_must_apply_the_rpu():
    decision = decide_playback(dv(5, False), HDR10_TV, WITH_GPU)
    assert decision.video.dolby_vision == "apply"
    # profile 未知按 P5 保守算；P8 的基础层就是 HDR10，交给滤镜默认
    assert decide_playback(dv(None, None), DV_TV, WITH_GPU).video.dolby_vision == "apply"
    assert decide_playback(dv(8, True), SDR_TV, WITH_GPU).video.dolby_vision is None


def test_remux_for_a_dolby_vision_decoder_keeps_the_record():
    """音轨要转码时视频照样 copy，但换封装要保住杜比视界记录，否则 P5 被当 HDR10 解"""
    profile = _replace(dv(5, False), audio_tracks=(DTS_51,))
    decision = decide_playback(profile, DV_TV, WITH_GPU)
    assert decision.tier is PlaybackTier.AUDIO_TRANSCODE, render_value(decision.reason)
    assert decision.video.dolby_vision == "keep"
    # 原文件直出带着记录，不用标
    assert decide_playback(dv(5, False), DV_TV, WITH_GPU).video.dolby_vision is None
    # 设备解不了杜比视界、只放基础层的不保留记录
    p8 = _replace(dv(8, True), audio_tracks=(DTS_51,))
    assert decide_playback(p8, HDR10_TV, WITH_GPU).video.dolby_vision is None


# ---------------------------------------------------------------------------
# 降档后的音轨（#906）：失败过的档位原样输出过它，降下来就不能再照抄
# ---------------------------------------------------------------------------

#: 小米 MiTV4X 的片：H.264 1080p MKV + 英语 AC3 5.1；电视申报能解 AC3，实际一放就停滞
_MITV_AC3 = media(
    audio_tracks=(
        AudioTrack(ref="embedded:0", codec="ac3", channels=6, language="eng", is_default=True),
    )
)


def test_audio_tier_after_failures_really_transcodes_the_audio():
    """档 0、1 都失败后落到档 2「音频单转」：音轨必须真的转，固定为 AAC-LC 双声道。
    以前档位号推到 2，音频计划却沿用「AC3 可直通」照样 copy，档 2 只是档 1 换了个编号。"""
    decision = decide_playback(
        _MITV_AC3, ANDROID_TRUEHD, WITH_GPU,
        failed_tiers=frozenset({PlaybackTier.DIRECT_PLAY, PlaybackTier.REMUX}),
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.AUDIO_TRANSCODE
    assert decision.video.action == "copy"
    assert decision.audio.action == "transcode"
    audio = decision.audio
    assert (audio.codec, audio.channels, audio.downmix) == ("aac", 2, True)
    assert decision.audio.track_ref == "embedded:0"
    assert decision.degraded_from is PlaybackTier.DIRECT_PLAY
    assert "AAC-LC 双声道" in render_value(decision.reason) and "已自动降档" in render_value(
        decision.reason
    )
    assert "可直通；" not in render_value(decision.reason).split("；", 1)[1]


def test_transcode_tiers_after_failures_keep_the_safe_audio():
    """连档 2 也失败、视频改转码时，音轨同样不回到原样 copy（报告里档 4 仍是 AC3 6 声道）。"""
    decision = decide_playback(
        _MITV_AC3, ANDROID_TRUEHD, NO_GPU_SOFT_ON,
        failed_tiers=frozenset(
            {PlaybackTier.DIRECT_PLAY, PlaybackTier.REMUX, PlaybackTier.AUDIO_TRANSCODE}
        ),
    )
    assert isinstance(decision, PlaybackPlan)
    assert decision.tier is PlaybackTier.SOFTWARE_TRANSCODE
    assert decision.audio.action == "transcode"
    assert (decision.audio.codec, decision.audio.channels) == ("aac", 2)


def test_audio_already_transcoded_before_the_failure_also_falls_back_to_aac():
    """TrueHD 在档 2 转成 E-AC-3 5.1 仍然失败：降下来也换 AAC 双声道，别再交给同一个解码器。"""
    profile = media(audio_tracks=(TRUEHD_71,))
    no_truehd = ClientCapability(
        **{
            **vars(ANDROID_TRUEHD),
            "audio": tuple(AudioSupport(c, 8) for c in ("aac", "ac3", "eac3")),
        }
    )
    first = decide_playback(profile, no_truehd, WITH_GPU)
    assert first.tier is PlaybackTier.AUDIO_TRANSCODE and first.audio.codec == "eac3"
    decision = decide_playback(
        profile, no_truehd, WITH_GPU, failed_tiers=frozenset({PlaybackTier.AUDIO_TRANSCODE})
    )
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    audio = decision.audio
    assert (audio.action, audio.codec, audio.channels) == ("transcode", "aac", 2)


def test_stereo_aac_is_not_reencoded_after_failures():
    """源轨本来就是 AAC 双声道：已是最稳的格式，降档也照样 copy，不白编一路。"""
    decision = decide_playback(
        media(audio_tracks=(AAC_STEREO,)), ANDROID_TRUEHD, WITH_GPU,
        failed_tiers=frozenset({PlaybackTier.DIRECT_PLAY, PlaybackTier.REMUX}),
    )
    assert decision.tier is PlaybackTier.AUDIO_TRANSCODE
    assert decision.audio.action == "copy"


def test_failure_history_without_a_degrade_keeps_the_audio():
    """没被失败顶下来的会话（带着档 1 失败的历史开烧录会话）不动音轨，同降档标记的口径。"""
    decision = decide_playback(
        media(**PGS_MEDIA_KW, audio_tracks=(AC3_51,)), ANDROID_TRUEHD, WITH_GPU,
        preferred_subtitle="embedded:1",
        failed_tiers=frozenset({PlaybackTier.REMUX}),
    )
    assert decision.tier is PlaybackTier.HARDWARE_TRANSCODE
    assert decision.degraded_from is None
    assert (decision.audio.action, decision.audio.codec) == ("copy", "ac3")


# ---------------------------------------------------------------------------
# MP4 样本表上限（#962）：ExoPlayer 解析 moov 时把每条轨的每个样本都建进 Java 堆
# ---------------------------------------------------------------------------

#: Android 引擎在 512 MB 堆上申报的上限（堆的四分之一 / 每样本 32 字节）
EXO_512MB_SAMPLE_LIMIT = 4_194_304
DV_TV_TRUEHD = _replace(
    DV_TV, audio=ANDROID_TRUEHD.audio, mp4_sample_limit=EXO_512MB_SAMPLE_LIMIT
)
#: #962 的片源：144 分钟 4K60 杜比视界 P5 MP4，TrueHD 7.1 + DTS + 两条 E-AC-3 + 两条 AAC
NEZHA_MP4 = media(
    container="mp4", video_codec="hevc", resolution="2160p",
    hdr="Dolby Vision", dv_profile=5, dv_bl_compatible=False,
    duration_ms=144 * 60_000, frame_rate=60.0,
    audio_tracks=(
        AudioTrack(ref="embedded:1", codec="truehd", channels=8, is_default=True),
        AudioTrack(ref="embedded:2", codec="dts", channels=6),
        AudioTrack(ref="embedded:3", codec="eac3", channels=6),
        AudioTrack(ref="embedded:4", codec="eac3", channels=6),
        AudioTrack(ref="embedded:5", codec="aac", channels=6),
        AudioTrack(ref="embedded:6", codec="aac", channels=2),
    ),
)


def test_mp4_whose_sample_table_overflows_the_player_heap_is_remuxed():
    """TrueHD 每秒 1200 个样本：两个多小时的 MP4 光样本表就三百多 MB，Exo 直出原文件起播十来秒
    内存溢出闪退（#962）。换封装成 HLS 分片（没有整片样本表），视频照旧 copy、杜比视界不丢。"""
    decision = decide_playback(NEZHA_MP4, DV_TV_TRUEHD, WITH_GPU)
    assert decision.tier is PlaybackTier.REMUX, render_value(decision.reason)
    assert decision.video.action == "copy"
    assert "样本表" in render_value(decision.reason)
    assert needs_keyframe_probe(NEZHA_MP4, DV_TV_TRUEHD, WITH_GPU)


def test_sample_limit_only_applies_to_players_that_declare_it():
    """不申报上限的客户端（老 App、Apple 的自研引擎）照旧直出原文件。"""
    no_limit = _replace(DV_TV_TRUEHD, mp4_sample_limit=None)
    assert decide_playback(NEZHA_MP4, no_limit, WITH_GPU).tier is PlaybackTier.DIRECT_PLAY


@pytest.mark.parametrize(
    "profile",
    [
        # 同一部片的 MKV：Matroska 解析器只读索引，不建整片样本表
        _replace(NEZHA_MP4, container="mkv"),
        # 普通 MP4 电影：三小时 24 帧、DTS 加三条 AAC，约 270 万个样本
        media(
            container="mp4",
            duration_ms=180 * 60_000,
            frame_rate=23.976,
            audio_tracks=(DTS_51, AAC_51, AAC_51, AAC_STEREO),
        ),
        # 一集 45 分钟、24 帧、TrueHD 加一条 AAC 的 MP4，约 344 万个样本
        _replace(
            NEZHA_MP4,
            duration_ms=45 * 60_000,
            frame_rate=23.976,
            audio_tracks=NEZHA_MP4.audio_tracks[::5],
        ),
        # 时长不明：无从估算，不拦
        _replace(NEZHA_MP4, duration_ms=None),
    ],
)
def test_sample_limit_leaves_files_within_it_alone(profile):
    assert decide_playback(profile, DV_TV_TRUEHD, WITH_GPU).tier is PlaybackTier.DIRECT_PLAY
