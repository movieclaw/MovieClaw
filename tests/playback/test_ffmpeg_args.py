"""ffmpeg 命令装配单测（docs/design/web-player.md §2.1 / §7）。

装配是纯函数，所以 §7 那些陷阱可以在这里逐条钉死，不必每次起进程：
hvc1 标签、绝不烧录、降混系数、分片对齐、hwaccel 后端矩阵、tone-map 回退。

真实 ffmpeg 的行为验证在 ``tests/playback/test_transcode_integration.py``
（标 integration），两者分工：这里管「参数对不对」，那里管「跑出来对不对」。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from movieclaw_api.services.playback.ffmpeg_args import (
    COPY_HLS_TIME,
    MAX_GOP_FRAMES,
    NVENC_TONEMAP,
    SEGMENT_SECONDS,
    VAAPI_LOW_POWER,
    VAAPI_TONEMAP,
    VIDEOTOOLBOX_TONEMAP,
    WorkerVideoCaps,
    build_hls_command,
    effective_hw_backend,
    register_encoder_options,
    register_hevc_encoder,
    register_native_tonemap,
)
from movieclaw_playback.decide import (
    AudioPlan,
    PlaybackPlan,
    PlaybackTier,
    SubtitlePlan,
    VideoPlan,
)

SESSION_DIR = Path("/data/transcodes/abc")


def plan(
    tier: PlaybackTier,
    *,
    video: VideoPlan | None = None,
    audio: AudioPlan | None = None,
    subtitles: tuple[SubtitlePlan, ...] = (),
) -> PlaybackPlan:
    return PlaybackPlan(
        tier=tier,
        file_id=1,
        container="hls-fmp4",
        video=video or VideoPlan(action="copy", codec="h264"),
        audio=audio or AudioPlan(action="copy", track_ref="embedded:0"),
        subtitles=subtitles,
        reason="测试",
    )


def build(p: PlaybackPlan, **kwargs):
    return build_hls_command(p, source_path="/m/a.mkv", session_dir=SESSION_DIR, **kwargs)


def argv_of(p: PlaybackPlan, **kwargs) -> list[str]:
    return build(p, **kwargs).argv


def pair(argv: list[str], flag: str) -> str | None:
    """取某个标志的值；标志不存在返回 None。"""
    return argv[argv.index(flag) + 1] if flag in argv else None


@pytest.fixture
def probed_nvenc_tonemap():
    """模拟硬件自检真跑通了 tonemap_cuda（CI 里没有 NVIDIA，只能注入结论）。"""
    register_native_tonemap("nvenc", NVENC_TONEMAP)
    yield
    register_native_tonemap("nvenc", None)


@pytest.fixture(autouse=True)
def probed_vaapi_tonemap():
    """原生链用例模拟已通过 HDR VPP 自检的 VAAPI。"""
    register_native_tonemap("vaapi", VAAPI_TONEMAP)
    yield
    register_native_tonemap("vaapi", None)


def test_vaapi_without_hdr_probe_is_not_an_effective_hdr_backend():
    register_native_tonemap("vaapi", None)
    hdr = plan(
        PlaybackTier.HARDWARE_TRANSCODE,
        video=VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True),
    )
    assert effective_hw_backend(hdr, "vaapi") is None
    assert "tonemap_vaapi" not in " ".join(argv_of(hdr, hw_backend="vaapi"))
    sdr = plan(
        PlaybackTier.HARDWARE_TRANSCODE,
        video=VideoPlan(action="transcode", codec="h264", height=1080),
    )
    assert effective_hw_backend(sdr, "vaapi") == "vaapi"


# ---------------------------------------------------------------------------
# §7-①  fMP4 编码标签：Safari 原生 HLS 依赖稳定的 sample entry
# ---------------------------------------------------------------------------


def test_hevc_copy_gets_hvc1_tag():
    argv = argv_of(plan(PlaybackTier.REMUX, video=VideoPlan(action="copy", codec="hevc")))
    assert pair(argv, "-tag:v") == "hvc1"


def test_h264_copy_gets_no_video_tag():
    argv = argv_of(plan(PlaybackTier.REMUX, video=VideoPlan(action="copy", codec="h264")))
    assert "-tag:v" not in argv


def test_audio_transcode_tier_keeps_hvc1_on_video_copy():
    """档 2 的视频仍是 copy，标签同样不能丢。"""
    argv = argv_of(
        plan(
            PlaybackTier.AUDIO_TRANSCODE,
            video=VideoPlan(action="copy", codec="hevc"),
            audio=AudioPlan(action="transcode", track_ref="embedded:0", codec="aac", channels=2),
        )
    )
    assert pair(argv, "-tag:v") == "hvc1"
    assert pair(argv, "-c:v") == "copy"


# ---------------------------------------------------------------------------
# 硬边界 1：绝不烧录字幕
# ---------------------------------------------------------------------------


def test_subtitles_are_never_muxed_or_burned():
    """字幕一律旁挂。烧录会把任何档位瞬间拖进全转码。"""
    argv = argv_of(
        plan(
            PlaybackTier.REMUX,
            subtitles=(SubtitlePlan(track_ref="embedded:0", kind="ass"),),
        )
    )
    assert "-sn" in argv
    assert not any(a.startswith("subtitles") or "burn" in a for a in argv)
    assert not any(a == "-c:s" for a in argv)
    # 也不能把字幕轨 map 进来
    assert not any(a.startswith("0:s") for a in argv)


def test_source_metadata_is_dropped():
    """-map_metadata -1：源片元数据里可能挂着大块附件，没必要进分片。"""
    assert pair(argv_of(plan(PlaybackTier.REMUX)), "-map_metadata") == "-1"


# ---------------------------------------------------------------------------
# 时间轴：-ss 必须在 -i 之前，且不用 copyts（会话时间轴恒从 0 起）
# ---------------------------------------------------------------------------


def test_seek_flag_precedes_input():
    """直通档 -ss 带 +0.5s 关键帧吸附补偿（start_ms 已被上游校正到关键帧，
    恰等时 ffmpeg 会回退到前一个关键帧）；转码档 accurate_seek 精确，不加。"""
    argv = argv_of(plan(PlaybackTier.REMUX), start_ms=90_000)
    assert argv.index("-ss") < argv.index("-i")
    assert pair(argv, "-ss") == "90.500"
    transcode_argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080),
        ),
        start_ms=90_000,
    )
    assert pair(transcode_argv, "-ss") == "90.000"


def test_vod_copy_cuts_every_keyframe_and_restart_pad_comes_from_plan():
    """直通档 VOD：-hls_time 给到极小，hls muxer 在每个关键帧切段（与预生成列表逐包吻合）；
    重启的 -ss 往后多给的量由会话层按分片规划传入，不越过下一个关键帧。转码档照旧 4 秒。"""
    argv = argv_of(plan(PlaybackTier.REMUX), start_ms=90_000, start_number=5, seek_pad_s=0.025)
    assert pair(argv, "-hls_time") == str(COPY_HLS_TIME)
    assert pair(argv, "-ss") == "90.025"
    assert pair(argv, "-start_number") == "5"
    transcode_argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080),
        ),
        start_number=5,
    )
    assert pair(transcode_argv, "-hls_time") == str(SEGMENT_SECONDS)


def test_no_seek_flag_when_starting_from_zero():
    assert "-ss" not in argv_of(plan(PlaybackTier.REMUX))


def test_copyts_is_not_used():
    """实测取舍：不用 copyts，会话时间轴恒从 0 起，前端只有一处换算
    （文件时间 = start_ms + currentTime）。"""
    argv = argv_of(plan(PlaybackTier.REMUX), start_ms=10_000)
    assert "-copyts" not in argv and "-start_at_zero" not in argv


# ---------------------------------------------------------------------------
# 音轨选择与降混
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ref,expected", [("embedded:0", "0:a:0"), ("embedded:2", "0:a:2")])
def test_audio_track_maps_by_array_index(ref, expected):
    """中性引用的下标就是「第 k 路音频流」，可以直接给 ffmpeg——
    绝不能用绝对流序号，那个会被字幕/附件流搅乱。"""
    argv = argv_of(plan(PlaybackTier.REMUX, audio=AudioPlan(action="copy", track_ref=ref)))
    assert expected in argv


def test_downmix_carries_center_channel_weights():
    """不带中置加权，对白会明显偏小——用户投诉第一名。"""
    argv = argv_of(
        plan(
            PlaybackTier.AUDIO_TRANSCODE,
            audio=AudioPlan(
                action="transcode", track_ref="embedded:0", codec="aac",
                channels=2, downmix=True,
            ),
        )
    )
    af = pair(argv, "-af")
    assert af and af.startswith("pan=stereo|")
    assert "FC" in af  # 中置声道必须参与
    assert "volume=" not in af  # 不用会削顶失真的 volume hack


def test_multichannel_transcode_without_downmix_has_no_pan():
    argv = argv_of(
        plan(
            PlaybackTier.AUDIO_TRANSCODE,
            audio=AudioPlan(
                action="transcode", track_ref="embedded:0", codec="eac3",
                channels=6, downmix=False,
            ),
        )
    )
    # 不降混就不该有 pan 系数；但时间戳对齐的 aresample 任何音频转码都要带
    af = pair(argv, "-af")
    assert af is not None and "pan=" not in af and "aresample=async=1" in af
    assert pair(argv, "-ac") == "6"
    assert pair(argv, "-c:a") == "eac3"


def test_audio_transcode_always_aligns_timestamps():
    """aresample=async=1 是唇音同步的保险：视频 copy + 音频转码时，音频起点
    偏移不吸收掉就是起播瞬间的音画不同步。降混时两个滤镜串同一条链。"""
    downmixed = argv_of(
        plan(
            PlaybackTier.AUDIO_TRANSCODE,
            audio=AudioPlan(
                action="transcode", track_ref="embedded:0", codec="aac",
                channels=2, downmix=True,
            ),
        )
    )
    af = pair(downmixed, "-af")
    assert af is not None and "pan=" in af and af.index("pan=") < af.index("aresample=")


@pytest.mark.parametrize(("codec", "delay"), [("aac", 1024), ("eac3", 256)])
def test_vod_audio_transcode_compensates_encoder_delay(codec, delay):
    """VOD 模式（-copyts）下编码器预填充让第一个音频包的时间戳为负，fMP4 的 tfdt 跟着成负数，
    ExoPlayer 按规范读无符号数直接拒播。音频整体后移一个预填充，视频时间戳不动。"""
    transcode = plan(
        PlaybackTier.AUDIO_TRANSCODE,
        audio=AudioPlan(action="transcode", track_ref="embedded:0", codec=codec, channels=6),
    )
    af = pair(argv_of(transcode, start_number=0), "-af")
    assert af == f"aresample=async=1,asetpts=PTS+{delay}/SR/TB"
    # 会话相对模式本来就把音频拉回 0（first_pts=0），不再叠加
    assert "asetpts" not in pair(argv_of(transcode), "-af")


def test_plan_without_audio_track_maps_no_audio():
    argv = argv_of(plan(PlaybackTier.REMUX, audio=AudioPlan(action="copy", track_ref=None)))
    assert not any(a.startswith("0:a") for a in argv)
    assert "-c:a" not in argv


# ---------------------------------------------------------------------------
# 分片：fMP4/CMAF，playlist 先行
# ---------------------------------------------------------------------------


def test_segments_are_fmp4_not_mpegts():
    """输出统一 CMAF：同一份分片将来可同时喂 HLS 和 DASH。"""
    argv = argv_of(plan(PlaybackTier.REMUX))
    assert pair(argv, "-hls_segment_type") == "fmp4"
    assert pair(argv, "-hls_time") == str(SEGMENT_SECONDS)


def test_mpegts_segments_when_plan_container_is_hls_ts():
    """申报 MPEG-TS 的第三方播放器（Infuse 8 只认 ts）：分片 .ts、没有 init 段、
    不带 fMP4 专用的 movflags；其余 HLS 参数（分片时长、event 列表）不变。"""
    from dataclasses import replace

    argv = argv_of(replace(plan(PlaybackTier.SOFTWARE_TRANSCODE), container="hls-ts"))
    assert pair(argv, "-hls_segment_type") == "mpegts"
    assert "-hls_fmp4_init_filename" not in argv
    assert pair(argv, "-hls_segment_filename").endswith("seg%05d.ts")
    assert "-hls_segment_options" not in argv
    assert pair(argv, "-hls_time") == str(SEGMENT_SECONDS)
    assert pair(argv, "-hls_playlist_type") == "event"


def test_playlist_is_event_type_so_it_can_be_served_before_segments_exist():
    argv = argv_of(plan(PlaybackTier.REMUX))
    assert pair(argv, "-hls_playlist_type") == "event"
    assert pair(argv, "-hls_list_size") == "0"


def test_outputs_land_in_session_dir():
    cmd = build(plan(PlaybackTier.REMUX))
    assert cmd.playlist_path == SESSION_DIR / "index.m3u8"
    assert cmd.init_path == SESSION_DIR / "init.mp4"
    assert cmd.argv[-1] == str(cmd.playlist_path)


def test_transcode_forces_keyframes_for_exact_segments():
    """转码档自己控制 GOP，可以精确对齐 4 秒；直通档做不到（§7-②）。"""
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080),
        )
    )
    assert pair(argv, "-force_key_frames") == f"expr:gte(t,n_forced*{SEGMENT_SECONDS})"


@pytest.mark.parametrize("backend", [None, "videotoolbox"])
def test_transcode_bounds_gop_for_stable_fmp4_segments(backend):
    """高位点 copyts seek 时也不能让编码器自行切出极短的分片。"""
    tier = PlaybackTier.SOFTWARE_TRANSCODE if backend is None else PlaybackTier.HARDWARE_TRANSCODE
    argv = argv_of(
        plan(tier, video=VideoPlan(action="transcode", codec="h264", height=1080)),
        hw_backend=backend,
        start_number=10,
    )
    assert pair(argv, "-g") == str(MAX_GOP_FRAMES)


def test_copy_tier_does_not_force_keyframes():
    assert "-force_key_frames" not in argv_of(plan(PlaybackTier.REMUX))


# ---------------------------------------------------------------------------
# 硬件加速后端矩阵
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "backend,encoder,hwaccel",
    [
        ("vaapi", "h264_vaapi", "vaapi"),
        ("qsv", "h264_qsv", "qsv"),
        ("nvenc", "h264_nvenc", "cuda"),
        ("videotoolbox", "h264_videotoolbox", "videotoolbox"),
    ],
)
def test_hardware_backends_use_their_own_encoder(backend, encoder, hwaccel):
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(
                action="transcode", codec="h264", height=1080, source_bit_depth=8
            ),
        ),
        hw_backend=backend,
    )
    assert pair(argv, "-c:v") == encoder
    assert pair(argv, "-hwaccel") == hwaccel
    assert "-crf" not in argv  # 硬件编码器不认 CRF


def test_videotoolbox_keeps_hardware_decode_with_explicit_software_scaling_bridge():
    """软件 scale 前显式下载 VideoToolbox 帧，避免隐式格式桥接失败。"""
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(
                action="transcode", codec="h264", height=1080, source_bit_depth=8
            ),
        ),
        hw_backend="videotoolbox",
    )

    assert pair(argv, "-c:v") == "h264_videotoolbox"
    assert pair(argv, "-hwaccel") == "videotoolbox"
    assert pair(argv, "-hwaccel_output_format") == "videotoolbox_vld"
    assert pair(argv, "-vf") == "hwdownload,format=nv12,scale=-2:1080,format=yuv420p"


def test_videotoolbox_uses_p010le_bridge_for_10bit_source():
    """10-bit HEVC 的 VideoToolbox 硬件帧不能以 NV12 下载。"""
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(
                action="transcode", codec="h264", height=1080, source_bit_depth=10
            ),
        ),
        hw_backend="videotoolbox",
    )

    assert pair(argv, "-hwaccel") == "videotoolbox"
    assert pair(argv, "-hwaccel_output_format") == "videotoolbox_vld"
    assert pair(argv, "-vf") == "hwdownload,format=p010le,scale=-2:1080,format=yuv420p"


def test_videotoolbox_unknown_bit_depth_keeps_hardware_decode():
    """未知位深不能猜 hwdownload 的格式——但也不必把解码一起丢回 CPU。

    不发 ``-hwaccel_output_format`` 时 ffmpeg 自己把解码帧下载回系统内存，
    软件 scale 照样接得上，解码仍在 VideoToolbox 上。
    """
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080),
        ),
        hw_backend="videotoolbox",
    )

    assert pair(argv, "-hwaccel") == "videotoolbox"
    assert "-hwaccel_output_format" not in argv  # 要软件帧，不能要硬件帧
    assert pair(argv, "-vf") == "scale=-2:1080"
    assert pair(argv, "-c:v") == "h264_videotoolbox"


def test_software_fallback_uses_libx264_with_crf():
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=720),
        )
    )
    assert pair(argv, "-c:v") == "libx264"
    assert pair(argv, "-crf") == "21"
    assert "-hwaccel" not in argv
    assert pair(argv, "-vf") == "scale=-2:720"


def test_hwaccel_only_applies_when_transcoding_video():
    """直通档不该出现任何 hwaccel 参数——没有解码，谈不上加速。"""
    argv = argv_of(plan(PlaybackTier.REMUX), hw_backend="vaapi")
    assert "-hwaccel" not in argv


# ---------------------------------------------------------------------------
# tone-map：有原生滤镜就用，没有就退回软件链（§7-④b）
# ---------------------------------------------------------------------------


def test_vaapi_uses_native_tonemap_filter():
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True),
        ),
        hw_backend="vaapi",
    )
    vf = pair(argv, "-vf")
    assert vf and vf.startswith("tonemap_vaapi")
    assert "scale_vaapi" in vf


def test_vaapi_seek_restart_keeps_the_gpu_chain_away_from_software_autoscale():
    """VAAPI 的 HDR 链在 seek 补片重启后以 218 退出（2026-11-12 会话
    01M775BPA146ACS88WZ7948535）：ffmpeg 重建滤镜图时自动插入的软件 auto_scale
    接不了 vaapi 硬件帧——「Impossible to convert between the formats supported
    by the filter 'Parsed_setparams_2' and the filter 'auto_scale_0'」。输出由
    链路自己钉死，这层自动缩放必须关掉。"""
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True),
        ),
        hw_backend="vaapi",
    )
    assert pair(argv, "-vf") == (
        "tonemap_vaapi=format=nv12:t=bt709:m=bt709:p=bt709,"
        "scale_vaapi=format=nv12:w=-2:h=1080:out_range=tv,"
        "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
    )
    assert "-noautoscale" in argv
    assert argv.index("-noautoscale") > argv.index("-i")


@pytest.mark.parametrize("backend", ["vaapi", "qsv", "nvenc"])
def test_full_gpu_chains_disable_software_autoscale(backend):
    """SDR 缩放链同样是硬件帧输出，与上面的 HDR 链一样关掉自动缩放。"""
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080),
        ),
        hw_backend=backend,
    )
    assert "-noautoscale" in argv


def test_software_frame_chains_keep_ffmpeg_autoscale():
    """软件帧之间的 auto_scale 是正常且必要的协商，不能一并关掉。"""
    # NVENC 自检没确认 tonemap_cuda：HDR 退回软件 tonemapx，软件帧喂 NVENC
    nvenc_software = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True),
        ),
        hw_backend="nvenc",
    )
    assert "tonemapx" in pair(nvenc_software, "-vf")
    assert "-noautoscale" not in nvenc_software
    # VideoToolbox 没有金属滤镜的 Worker：硬件帧下载回内存走软件缩放
    vt_mixed = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(
                action="transcode",
                codec="h264",
                height=1080,
                source_codec="hevc",
                source_bit_depth=10,
            ),
        ),
        hw_backend="videotoolbox",
        worker_caps=WorkerVideoCaps(hw_decoders=frozenset({"h264", "hevc"})),
    )
    assert "hwdownload" in pair(vt_mixed, "-vf")
    assert "-noautoscale" not in vt_mixed
    # 烧录把 VAAPI 拉回软件编码
    burn = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(
                action="transcode", codec="h264", height=1080, burn_subtitle="embedded:0"
            ),
        ),
        hw_backend="vaapi",
    )
    assert pair(burn, "-c:v") == "libx264"
    assert "-noautoscale" not in burn


def test_vaapi_low_power_is_used_only_after_the_probe_confirms_it():
    """issue #763：SR-IOV 虚拟核显上普通编码挂 GPU、低功耗正常。低功耗由自检确认后回写，
    没确认时命令与原来逐字一致（老核显不支持低功耗，不能硬加）。"""
    hdr = plan(
        PlaybackTier.HARDWARE_TRANSCODE,
        video=VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True),
    )
    plain = argv_of(hdr, hw_backend="vaapi")
    assert "-low_power" not in plain
    register_encoder_options("vaapi", VAAPI_LOW_POWER)
    try:
        argv = argv_of(hdr, hw_backend="vaapi")
    finally:
        register_encoder_options("vaapi", ())
    at = argv.index("h264_vaapi")
    assert argv[at - 1] == "-c:v"
    assert tuple(argv[at + 1 : at + 3]) == VAAPI_LOW_POWER  # 紧跟编码器，作用于它
    # 除了这一对参数，其余与普通编码完全相同：色调映射、缩放、码率控制都不变
    assert argv[: at + 1] + argv[at + 3 :] == plain
    # 只作用于 VAAPI：其它后端的命令不受影响
    register_encoder_options("vaapi", VAAPI_LOW_POWER)
    try:
        assert "-low_power" not in argv_of(hdr, hw_backend="qsv")
    finally:
        register_encoder_options("vaapi", ())


def test_nvenc_without_probed_tonemap_uses_software_tonemap_but_keeps_nvdec():
    """自检没确认 tonemap_cuda 时走软件 tone-map——但解码必须留在 NVDEC。

    ``tonemap_cuda`` 是 jellyfin-ffmpeg 的补丁，上游没有，所以默认不假定它
    存在。可即便滤镜链落在软件侧，也没有理由把 4K HEVC 10-bit 的解码一起
    压回 CPU：那是整条链里最贵的一步，NAS 上就是幻灯片。
    """
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True),
        ),
        hw_backend="nvenc",
    )
    vf = pair(argv, "-vf")
    assert vf and "tonemapx=tonemap=bt2390" in vf  # BT.2390 EETF，不是简单 clip
    assert pair(argv, "-hwaccel") == "cuda"  # 解码仍在显卡上
    assert "-hwaccel_output_format" not in argv  # 但要软件帧，软件滤镜才接得上
    assert pair(argv, "-c:v") == "h264_nvenc"  # 编码仍然用硬件


def test_nvenc_with_probed_tonemap_stays_on_gpu(probed_nvenc_tonemap):
    """自检真跑通 tonemap_cuda 后，HDR 转码整条链留在显卡上。"""
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True),
        ),
        hw_backend="nvenc",
    )
    vf = pair(argv, "-vf")
    assert vf and vf.startswith("tonemap_cuda=")
    assert "tonemapx" not in vf
    assert vf.count("bt709") >= 3  # 三件套一项都不能少（issue #331）
    assert pair(argv, "-hwaccel") == "cuda"
    assert pair(argv, "-hwaccel_output_format") == "cuda"  # 全程硬件帧
    assert "scale_cuda=format=yuv420p:w=-2:h=1080" in vf


@pytest.mark.parametrize(
    "backend, expected",
    [
        ("vaapi", "scale_vaapi=format=nv12:w=-2:h=1080"),
        ("qsv", "scale_qsv=format=nv12:w=-2:h=1080"),
        ("nvenc", "scale_cuda=format=yuv420p:w=-2:h=1080"),
    ],
)
def test_hardware_scale_pins_eight_bit_output(backend, expected):
    """10-bit 的 SDR 源必须在硬件 scale 上钉死 8-bit，否则整片编不出来。

    动漫的 HEVC 10-bit SDR 压制极常见：它不是 HDR，不进 tone-map 分支，
    硬件帧的 sw_format 会一路保持 p010 送进 H.264 编码器——而 NVENC /
    VAAPI / QSV 的 H.264 都只吃 8-bit，滤镜协商又不会在硬件帧之间插格式
    转换，结果是硬件档直接失败、用户被弹窗问「要不要开软件转码」。
    软件档的 ``-pix_fmt yuv420p``（2026-08-25 真机事故）是同一个坑。
    """
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(
                action="transcode", codec="h264", height=1080, source_bit_depth=10
            ),
        ),
        hw_backend=backend,
    )
    assert expected in (pair(argv, "-vf") or "")


@pytest.mark.parametrize("backend", ["vaapi", "qsv", "nvenc"])
@pytest.mark.parametrize(
    "video",
    [
        VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True),
        # 无标签的 HD 源：决策层按高度认定 BT.709，帧上却是 unknown
        VideoPlan(action="transcode", codec="h264", height=720, source_color="BT.709"),
    ],
    ids=["hdr10", "untagged-hd"],
)
def test_hardware_frame_chain_labels_bt709_before_the_encoder_asks_for_it(
    backend, video, probed_nvenc_tonemap
):
    """issue #958：输出要 BT.709 时，硬件帧链路的末端必须先给帧打上 BT.709 标签。

    ``-colorspace bt709`` 参与滤镜格式协商（ffmpeg 7.1 起），而 ``tonemap_vaapi`` / ``vpp_qsv``
    / ``scale_*`` 把源的色彩空间原样往下传：HDR10 的 bt2020nc、无标签片的 unknown 对不上，
    ffmpeg 在硬件帧后面插一个软件 scale，报「Impossible to convert ... 'Parsed_scale_vaapi_1'
    and 'auto_scale_0'」起步即退出——HDR 片因此整部放不了。"""
    argv = argv_of(plan(PlaybackTier.HARDWARE_TRANSCODE, video=video), hw_backend=backend)
    assert pair(argv, "-hwaccel_output_format")  # 全程硬件帧
    vf = pair(argv, "-vf") or ""
    # VAAPI 的硬件 scale 还把数据转成 limited，帧标签跟着如实写 range=tv（见下一条）
    tail = ":range=tv" if backend == "vaapi" else ""
    assert vf.endswith(
        f",setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709{tail}"
    )
    assert pair(argv, "-colorspace") == "bt709"


@pytest.mark.parametrize(
    "video",
    [
        VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True),
        VideoPlan(action="transcode", codec="h264", height=720, source_color="BT.709"),
    ],
    ids=["hdr10", "sdr"],
)
def test_vaapi_converts_full_range_sources_to_limited_before_declaring_limited(video):
    """全范围源（color_range=pc：杜比视界 P5 全是）经 VPP 仍是全范围数据，输出侧又声明
    ``-color_range tv``：帧标签与声明不符，ffmpeg 7.1 在硬件帧后面插接不上的软件 scale，起步即崩
    （NAS 真机：《空枪》P5 + VAAPI，报「Impossible to convert ... 'Parsed_setparams_N' and
    'auto_scale_0'」）。要让数据真的是 limited：硬件 scale 带 out_range=tv（GPU 上转换，黑 0→16、
    白 255→235），帧标签再如实写 range=tv——只写标签不转换，全范围的黑白就被当成 limited 剪掉。"""
    argv = argv_of(plan(PlaybackTier.HARDWARE_TRANSCODE, video=video), hw_backend="vaapi")
    vf = pair(argv, "-vf") or ""
    # 硬件 scale 紧挨着帧标签：转换在前、声明在后
    assert ":out_range=tv,setparams=colorspace=bt709:" in vf
    assert vf.endswith(":color_trc=bt709:range=tv")
    assert pair(argv, "-color_range") == "tv"


@pytest.mark.parametrize("backend", ["qsv", "nvenc"])
def test_full_range_conversion_is_only_written_for_the_backend_that_was_verified(
    backend, probed_nvenc_tonemap
):
    """out_range 只在 VAAPI 真机上验证过；QSV / NVENC 的缩放滤镜认不认、行为如何都没验过，
    不能顺手带过去。"""
    video = VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True)
    argv = argv_of(plan(PlaybackTier.HARDWARE_TRANSCODE, video=video), hw_backend=backend)
    vf = pair(argv, "-vf")
    assert vf and "out_range" not in vf and ":range=" not in vf


def test_hardware_frame_chain_leaves_uncertain_colors_unlabelled():
    """产物不确定是 BT.709 时不写输出标签，也就不打帧标签：标没把握的值比留空更糟。"""
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=480, source_color="BT.601"),
        ),
        hw_backend="vaapi",
    )
    # 整串相等：没有 setparams，也没有 out_range（没声明输出范围，也就不转换）
    assert pair(argv, "-vf") == "scale_vaapi=format=nv12:w=-2:h=480"
    assert "-colorspace" not in argv and "-color_range" not in argv


@pytest.mark.parametrize("backend", ["vaapi", "qsv", "nvenc", "videotoolbox"])
def test_color_convert_never_feeds_software_filter_hardware_frames(backend):
    """``colorspace`` 是软件滤镜，绝不能排在硬件帧前面。

    BT.2020 的 SDR 源不进 tone-map 分支，却照样要插 ``colorspace``。把它排在
    ``scale_cuda`` / ``scale_vaapi`` 之前，就是让软件滤镜去吃硬件帧——ffmpeg
    不会自动插 hwdownload，整条命令起不来。要么整条链落到软件侧（解码仍在
    硬件上），要么这个后端根本不该被选中。
    """
    p = plan(
        PlaybackTier.HARDWARE_TRANSCODE,
        video=VideoPlan(
            action="transcode", codec="h264", height=1080, source_color="BT.2020"
        ),
    )
    if effective_hw_backend(p, backend) is None:
        return  # 吃不了软件帧的后端（VAAPI/QSV）诚实退出，交给统一降档
    argv = argv_of(p, hw_backend=backend)
    vf = pair(argv, "-vf") or ""
    assert vf.startswith("colorspace=")
    assert "-hwaccel_output_format" not in argv  # 拿的是软件帧
    assert "scale_cuda" not in vf and "scale_vaapi" not in vf and "scale_qsv" not in vf


@pytest.mark.parametrize("backend", ["vaapi", "qsv"])
def test_color_convert_drops_backends_that_cannot_take_software_frames(backend):
    """VAAPI/QSV 的编码器吃不了软件帧，滤镜链落软件侧时必须整体退出。

    与烧录同一条规则。报一个实际用不上的后端名，只会让路由层把一条装不
    起来的命令交给 ffmpeg，用户看到的是分片 404 而不是明确的降档。
    """
    p = plan(
        PlaybackTier.HARDWARE_TRANSCODE,
        video=VideoPlan(
            action="transcode", codec="h264", height=1080, source_color="BT.2020"
        ),
    )
    assert effective_hw_backend(p, backend) is None


def test_tone_map_uses_bt2390_not_clip():
    """简单 clip 会把高光全压成死白（雪景、天空、爆炸场面直接糊掉）。"""
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080, tone_map=True),
        )
    )
    assert "bt2390" in pair(argv, "-vf")


def test_hardware_tonemap_pins_all_three_color_properties():
    """VAAPI/QSV 的 tone-map 必须把矩阵与原色一起落到 BT.709。

    只设 t=bt709 会把画面映射到 709、标签却仍写着 BT.2020，播放器照标签做
    色域扩展——实测渲染差平均 13.4/255、最高 90，观感是整体偏红发品
    （issue #331）。这条打的正是 Intel/AMD 核显那批 Docker 部署。
    """
    for backend, filter_name in (("vaapi", "tonemap_vaapi"), ("qsv", "vpp_qsv")):
        argv = argv_of(
            plan(
                PlaybackTier.HARDWARE_TRANSCODE,
                video=VideoPlan(
                    action="transcode", codec="h264", height=1080, tone_map=True
                ),
            ),
            hw_backend=backend,
        )
        vf = pair(argv, "-vf")
        assert vf and filter_name in vf, backend
        # 三项齐全，一项都不能少
        assert vf.count("bt709") >= 3, f"{backend}: {vf}"


@pytest.mark.parametrize(
    "name, video_kw, expect_filter",
    [
        (
            "BT.2020 的 SDR 源要显式转换——scale 不做色彩空间转换",
            {"source_color": "BT.2020"},
            "colorspace=ispace=bt2020ncl:iprimaries=bt2020:itrc=bt2020-10"
            ":all=bt709:format=yuv420p",
        ),
        ("源本来就是 BT.709，不做无谓的转换", {"source_color": "BT.709"}, None),
        ("源色彩未知，不猜", {"source_color": None}, None),
        (
            "BT.601 的 525/625 探测层已合并，补不回来就不动",
            {"source_color": "BT.601"},
            None,
        ),
    ],
)
def test_sdr_color_space_conversion(name, video_kw, expect_filter):
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080, **video_kw),
        )
    )
    vf = pair(argv, "-vf") or ""
    if expect_filter is None:
        assert "colorspace=" not in vf, name
    else:
        assert expect_filter in vf, name


def test_hdr_source_is_not_converted_twice():
    """HDR 源几乎都是 BT.2020：tone-map 已经把画面落到 709，不能再叠一次转换。

    叠两次会把画面按 BT.2020 再解一遍，等于凭空引入一次反向偏色。
    """
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(
                action="transcode", codec="h264", height=1080,
                tone_map=True, source_color="BT.2020",
            ),
        )
    )
    vf = pair(argv, "-vf")
    assert "tonemapx" in vf
    assert "colorspace=" not in vf
    assert pair(argv, "-colorspace") == "bt709"  # 标签照打


def test_color_convert_is_declared_with_explicit_input():
    """输入三件套必须显式写死。

    只写输出时，``colorspace`` 滤镜遇到原色缺失的源会直接报
    「Unsupported input primaries 2 (unknown)」让 ffmpeg 退出——那不是偏色，
    是整部片放不了。而探测层的标签恰恰会在原色写成 unknown 时靠矩阵兜底
    （media_probe._color_space_label），这个组合真会撞上。
    """
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(
                action="transcode", codec="h264", height=1080, source_color="BT.2020"
            ),
        )
    )
    vf = pair(argv, "-vf")
    assert "ispace=" in vf and "iprimaries=" in vf and "itrc=" in vf


@pytest.mark.parametrize(
    "name, video_kw, tagged",
    [
        ("tone-map 过，产物确定是 709", {"tone_map": True}, True),
        ("做了色彩空间转换，产物确定是 709", {"source_color": "BT.2020"}, True),
        ("源本来就是 709", {"source_color": "BT.709"}, True),
        ("源色彩未知，不写标签", {"source_color": None}, False),
        ("BT.601 没做转换，不能标成 709", {"source_color": "BT.601"}, False),
    ],
)
def test_output_color_tags_only_when_certain(name, video_kw, tagged):
    """确知落在 BT.709 就无条件写标签，没把握就留空。

    写标签零成本，却能兜住后端滤镜漏设（VAAPI/QSV 就漏过），也能消掉
    「无标签片缩放跨过 720 线、播放器改猜 BT.601」的偏色。反过来，标一个
    没把握的值比留空更容易把播放器带偏。
    """
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080, **video_kw),
        )
    )
    for flag in ("-colorspace", "-color_primaries", "-color_trc"):
        assert (pair(argv, flag) == "bt709") is tagged, f"{name}: {flag}"
    assert (pair(argv, "-color_range") == "tv") is tagged, name


def test_copy_path_gets_no_color_tags():
    """直通/重封装不解码画面，写色彩标签既没依据也可能覆盖源的正确标签。"""
    argv = argv_of(plan(PlaybackTier.REMUX))
    assert "-colorspace" not in argv
    assert "-color_primaries" not in argv


def test_direct_play_tier_is_rejected():
    """档 0 是原文件直出，走到命令装配就是调用方的 bug。"""
    with pytest.raises(ValueError):
        build(plan(PlaybackTier.DIRECT_PLAY))


# ---------------------------------------------------------------------------
# 读入限速：占盘增速的闸门（一晚 200 GB 的教训）
# ---------------------------------------------------------------------------


def test_readrate_throttle_precedes_input():
    """限速是输入选项，必须出现在 -i 之前，否则 ffmpeg 会当作输出选项报错。"""
    argv = argv_of(plan(PlaybackTier.REMUX))
    assert argv.index("-readrate") < argv.index("-i")
    assert argv.index("-readrate_initial_burst") < argv.index("-i")


def test_vod_mode_relies_on_lead_throttle_instead_of_readrate(tmp_path):
    """VOD 模式（start_number 非 None）不带 readrate：供片速度由会话层按
    「转码头领先播放头多少秒」闭环暂停/恢复（session.py LEAD_HIGH_S），ffmpeg
    全速跑——开环限速让前向缓冲要播满两分钟才攒得够（§A）。"""
    argv = build_hls_command(
        plan(PlaybackTier.REMUX), source_path="/m/a.mkv", session_dir=tmp_path,
        start_number=0,
    ).argv
    assert "-readrate" not in argv
    assert "-readrate_initial_burst" not in argv


def test_readrate_applies_to_every_tier():
    """会话相对制下 remux 与转码档都要限，但闸门不同：直通不吃 CPU 放到 4 倍
    让缓冲快攒，真转码维持 1.5 倍护 CPU。全不限的教训是一晚 200 GB。"""
    copy_argv = argv_of(plan(PlaybackTier.REMUX))
    assert pair(copy_argv, "-readrate") == "4"
    assert pair(copy_argv, "-readrate_initial_burst") == "60"
    transcode_argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080),
        )
    )
    assert pair(transcode_argv, "-readrate") == "1.5"
    assert pair(transcode_argv, "-readrate_initial_burst") == "60"


# ---------------------------------------------------------------------------
# 分片衔接的时间基修正：fMP4 拼接闪屏的三个闸门（参照 Jellyfin）
# ---------------------------------------------------------------------------


def test_fmp4_segment_options_fix_boundary_pts():
    """+frag_discont 让 TFDT 带真实 DTS，+skip_sidx 防 open-GOP 边界 PTS 被改写。"""
    for tier in (PlaybackTier.REMUX, PlaybackTier.SOFTWARE_TRANSCODE):
        argv = argv_of(plan(tier))
        assert pair(argv, "-hls_segment_options") == "movflags=+frag_discont+skip_sidx"


def test_copy_video_gets_genpts_input_flag():
    """直通档输入侧补 PTS；转码档解码器自己重建时间戳，不需要。"""
    copy_argv = argv_of(plan(PlaybackTier.REMUX))
    assert pair(copy_argv, "-fflags") == "+genpts"
    assert copy_argv.index("-fflags") < copy_argv.index("-i")
    transcode_argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080),
        )
    )
    assert "-fflags" not in transcode_argv


# ---------------------------------------------------------------------------
# 码率阶梯：maxrate 必须随目标高度走
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("height", "maxrate", "bufsize"),
    [(2160, "16M", "32M"), (1080, "6M", "12M"), (720, "3M", "6M"), (480, "1.5M", "3M")],
)
def test_bitrate_ladder_follows_target_height(height, maxrate, bufsize):
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=height),
        )
    )
    assert pair(argv, "-maxrate") == maxrate
    assert pair(argv, "-bufsize") == bufsize


def test_software_transcode_keeps_crf_with_maxrate_cap():
    """CRF 恒定质量优先，阶梯只是上限兜底——两者必须同时在场。"""
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080),
        )
    )
    assert pair(argv, "-crf") == "21"
    assert pair(argv, "-maxrate") == "6M"


def test_software_transcode_pins_8bit_output():
    """软编 H.264 必须钉死 yuv420p（2026-08-25 真机事故）：10-bit 源不钉的话
    libx264 顺着输入位深编出 High 10 profile——iPhone/多数硬解都不认，表现
    为真实解码错误，且降到哪一档软转都一样炸。Jellyfin 同款做法。"""
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=None),
        )
    )
    assert pair(argv, "-pix_fmt") == "yuv420p"


def test_videotoolbox_transcode_lets_encoder_choose_level_for_4k():
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=2160),
        ),
        hw_backend="videotoolbox",
    )

    assert pair(argv, "-profile:v") == "high"
    assert "-level:v" not in argv
    assert pair(argv, "-pix_fmt") == "yuv420p"


@pytest.mark.parametrize("backend", ["nvenc", "qsv", "vaapi", "videotoolbox"])
def test_hardware_h264_transcode_lets_encoder_choose_level(backend):
    """issue #964：输出只钉高度，宽银幕 1080p（2000×1080）与 1080p60 都超出 4.1 的
    宏块上限，钉死 4.1 时 NVENC 以「Invalid Level」拒绝初始化，一段都不产出。"""
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080),
        ),
        hw_backend=backend,
    )

    assert pair(argv, "-profile:v") == "high"
    assert "-level:v" not in argv


@pytest.mark.parametrize(
    ("backend", "forced_idr"),
    [("nvenc", "1"), ("qsv", None), ("vaapi", None), ("videotoolbox", None), (None, None)],
)
def test_only_nvenc_turns_forced_key_frames_into_idr(backend, forced_idr):
    """NVENC 默认把 -force_key_frames 强制的帧当普通 I 帧：封装器看不到关键帧，4 秒栅格上
    没有分片边界，分片被拖成一整个 -g 那么长（Windows 转码器样片矩阵实测 10 秒一段）。"""
    tier = PlaybackTier.SOFTWARE_TRANSCODE if backend is None else PlaybackTier.HARDWARE_TRANSCODE
    argv = argv_of(
        plan(tier, video=VideoPlan(action="transcode", codec="h264", height=1080)),
        hw_backend=backend,
    )

    assert pair(argv, "-forced-idr") == forced_idr
    assert pair(argv, "-force_key_frames") is not None


def test_software_h264_transcode_keeps_level_4_1():
    argv = argv_of(
        plan(
            PlaybackTier.SOFTWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=1080),
        )
    )

    assert pair(argv, "-level:v") == "4.1"


@pytest.mark.parametrize("backend", [None, "videotoolbox"])
def test_h264_transcode_uses_avc1_sample_entry(backend):
    tier = PlaybackTier.SOFTWARE_TRANSCODE if backend is None else PlaybackTier.HARDWARE_TRANSCODE
    argv = argv_of(
        plan(tier, video=VideoPlan(action="transcode", codec="h264", height=1080)),
        hw_backend=backend,
    )
    assert pair(argv, "-tag:v") == "avc1"


def test_aac_transcode_pins_aac_lc_profile():
    argv = argv_of(
        plan(
            PlaybackTier.AUDIO_TRANSCODE,
            audio=AudioPlan(action="transcode", track_ref="embedded:0", codec="aac", channels=2),
        )
    )
    assert pair(argv, "-profile:a") == "aac_low"


# ---------------------------------------------------------------------------
# VOD 模式（服务端预生成播放列表，§12）
# ---------------------------------------------------------------------------


def test_vod_mode_adds_copyts_and_start_number():
    """VOD 分片时间戳必须是文件绝对时间（copyts 三件套），编号接上全片规划。"""
    argv = argv_of(plan(PlaybackTier.REMUX), start_number=37)
    assert pair(argv, "-start_number") == "37"
    assert "-copyts" in argv
    assert pair(argv, "-avoid_negative_ts") == "disabled"
    assert "-start_at_zero" in argv
    # 内部进度列表用 live.m3u8，客户端的 index.m3u8 由服务端生成
    assert argv[-1].endswith("live.m3u8")


def test_event_mode_keeps_relative_timeline():
    """旧会话模式不带 copyts：前端按会话相对时间轴换算。"""
    argv = argv_of(plan(PlaybackTier.REMUX))
    assert "-copyts" not in argv
    assert "-start_number" not in argv
    assert argv[-1].endswith("index.m3u8")


# ---------------------------------------------------------------------------
# PGS 烧录：filter_complex 图与硬件编码取舍
# ---------------------------------------------------------------------------


def _burn_plan(**video_kw) -> PlaybackPlan:
    defaults = dict(action="transcode", codec="h264", height=1080, burn_subtitle="embedded:2")
    defaults.update(video_kw)
    return plan(PlaybackTier.SOFTWARE_TRANSCODE, video=VideoPlan(**defaults))


def test_burn_uses_filter_complex_with_overlay_before_scale():
    """overlay 必须在 scale 之前：PGS 位图坐标按源分辨率定位，先缩放再叠，
    字幕的位置和大小全错。"""
    argv = argv_of(_burn_plan())
    graph = argv[argv.index("-filter_complex") + 1]
    # eof_action=pass:repeatlast=0：字幕流读完后主画面原样通过（ffmpeg 8.1 上默认的重复最后一帧
    # 会带出一帧溢出时间戳的画面，mp4 muxer 拒收，整条命令失败）
    assert graph == (
        "[0:v:0][0:s:2]overlay=eof_action=pass:repeatlast=0[burned];"
        "[burned]scale=-2:1080[pre];[pre]format=yuv420p[vout]"
    )
    assert argv[argv.index("-map") + 1] == "[vout]"
    assert "0:v:0" not in [argv[i + 1] for i, a in enumerate(argv) if a == "-map"]
    assert "-vf" not in argv  # 与 filter_complex 互斥


def test_burn_converts_color_space_before_overlay():
    """非 HDR 的非 709 源，烧录链同样要先把画面拉到 BT.709 再叠字幕。

    PGS 是按 BT.709 SDR 设计的图形；先叠再整体转换会把字幕颜色一起改掉。
    烧录走独立的 filter_complex 分支，色彩链必须与 -vf 那条保持一致，
    否则「选了 PGS 字幕」会成为绕过色彩修复的第二条路径。
    """
    argv = argv_of(_burn_plan(source_color="BT.2020", height=None))
    graph = argv[argv.index("-filter_complex") + 1]
    assert graph.startswith("[0:v:0]colorspace=")
    assert graph.index("colorspace=") < graph.index("overlay")


def test_burn_with_tonemap_runs_tonemap_before_overlay():
    """先把 HDR 画面拉回 SDR 再叠字幕：PGS 是 SDR 图形，叠上 HDR 帧再整体
    映射会把字幕颜色一起压暗。"""
    argv = argv_of(_burn_plan(tone_map=True, height=None))
    graph = argv[argv.index("-filter_complex") + 1]
    assert graph.startswith("[0:v:0]tonemapx")
    assert graph.index("tonemapx") < graph.index("overlay")
    # 末端钉 8-bit：10-bit 源经 overlay 的位深靠协商、随 ffmpeg 版本漂，
    # 协商出 10-bit 就是 iPhone 不认的 High 10（2026-08-25 真机事故）
    assert graph.endswith("overlay=eof_action=pass:repeatlast=0[pre];[pre]format=yuv420p[vout]")


def test_burn_forces_software_pipeline_for_vaapi():
    """overlay 是软件滤镜，VAAPI 编码器吃不了软件帧 → 整条退软件编码。"""
    argv = argv_of(_burn_plan(), hw_backend="vaapi")
    assert "-hwaccel" not in argv
    assert "libx264" in argv
    assert "h264_vaapi" not in argv


def test_burn_keeps_nvenc_encoder_on_software_frames():
    """NVENC 编码器接系统内存帧没问题：硬件解码 → overlay → 硬件编码。"""
    argv = argv_of(_burn_plan(), hw_backend="nvenc")
    assert pair(argv, "-hwaccel") == "cuda"  # 解码留在显卡上
    assert "-hwaccel_output_format" not in argv  # overlay 要软件帧
    assert "h264_nvenc" in argv


def test_no_burn_keeps_plain_vf_path():
    """无烧录的普通转码不受影响：-map 0:v:0 + -vf，一切照旧。"""
    argv = argv_of(
        plan(
            PlaybackTier.HARDWARE_TRANSCODE,
            video=VideoPlan(action="transcode", codec="h264", height=720),
        ),
        hw_backend="vaapi",
    )
    assert "-filter_complex" not in argv
    assert "0:v:0" in [argv[i + 1] for i, a in enumerate(argv) if a == "-map"]
    assert "scale_vaapi=format=nv12:w=-2:h=720" in " ".join(argv)


# ---------------------------------------------------------------------------
# 真 ffmpeg 烧录端到端（integration）
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_burn_session_produces_burned_segments(tmp_path):
    """整条真链路：合成 PGS → mux 进 MKV → 烧录转码 → 分片里像素级验证
    字幕在显示窗口内是白色、窗口外与结束后是画面原色。"""
    import shutil
    import subprocess

    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("需要系统 ffmpeg")
    from pgs_sup import make_sup

    sup = tmp_path / "s.sup"
    sup.write_bytes(make_sup())
    movie = tmp_path / "m.mkv"
    subprocess.run(
        [
            "ffmpeg", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=10:duration=6",
            "-f", "sup", "-i", str(sup),
            "-map", "0:v", "-map", "1:s",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:s", "copy",
            "-y", str(movie),
        ],
        check=True, capture_output=True, timeout=120,
    )
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    burn = plan(
        PlaybackTier.SOFTWARE_TRANSCODE,
        video=VideoPlan(action="transcode", codec="h264", height=360, burn_subtitle="embedded:0"),
        audio=AudioPlan(action="copy", track_ref=None),
    )
    cmd = build_hls_command(burn, source_path=str(movie), session_dir=session_dir)
    proc = subprocess.run(cmd.argv, capture_output=True, timeout=180)
    assert proc.returncode == 0, proc.stderr.decode(errors="replace")[-800:]

    def pixel(ss: float, x: int, y: int) -> tuple[int, int, int]:
        out = tmp_path / f"f{ss}.png"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(session_dir / "index.m3u8"),
             "-ss", str(ss), "-frames:v", "1", "-y", str(out)],
            check=True, capture_output=True, timeout=60,
        )
        from PIL import Image

        return Image.open(out).convert("RGB").getpixel((x, y))

    inside = pixel(2, 320, 305)   # 字幕矩形中心（1s–4s 显示窗口内）
    outside = pixel(2, 320, 100)  # 同帧、矩形外
    after = pixel(5, 320, 305)    # 字幕结束后同一点
    assert all(c > 220 for c in inside), f"字幕没烧进画面：{inside}"
    assert not all(c > 220 for c in outside), f"矩形外不该是白色：{outside}"
    assert not all(c > 220 for c in after), f"字幕结束后应消失：{after}"


def test_concat_input_format_puts_demuxer_flags_before_input():
    """原盘多剪辑：``-f concat -safe 0`` 紧贴在 ``-i 清单`` 之前，-ss 仍在其前。"""
    argv = build_hls_command(
        plan(PlaybackTier.REMUX),
        source_path="/data/transcodes/abc/source.concat",
        session_dir=SESSION_DIR,
        start_ms=30_000,
        start_number=3,
        input_format="concat",
    ).argv
    i = argv.index("-i")
    assert argv[i - 4 : i + 2] == [
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        "/data/transcodes/abc/source.concat",
    ]
    assert argv.index("-ss") < i
    # 普通输入不带 concat 标志
    plain = argv_of(plan(PlaybackTier.REMUX))
    assert "concat" not in plain


# ---------------------------------------------------------------------------
# 远程 Mac：按 Worker 申报的能力分流（WorkerVideoCaps）
# ---------------------------------------------------------------------------

#: 一台 Apple 芯片 Mac 的典型申报：硬解 H.264 / HEVC，Metal 缩放与色调映射齐全
MAC_CAPS = WorkerVideoCaps(
    hw_decoders=frozenset({"h264", "hevc"}),
    filters=frozenset({"scale_vt", "tonemap_videotoolbox"}),
)


def vt_transcode(codec: str | None, *, bit_depth: int = 8, hdr: bool = False, color=None):
    return plan(
        PlaybackTier.HARDWARE_TRANSCODE,
        video=VideoPlan(
            action="transcode",
            codec="h264",
            height=1080,
            source_bit_depth=bit_depth,
            source_codec=codec,
            tone_map=hdr,
            source_color=color,
        ),
    )


def test_mac_keeps_4k_hdr_disc_entirely_on_the_gpu():
    """4K HDR HEVC：硬解 → scale_vt → tonemap_videotoolbox → 编码，帧不下载回内存。"""
    argv = argv_of(
        vt_transcode("hevc", bit_depth=10, hdr=True),
        hw_backend="videotoolbox",
        worker_caps=MAC_CAPS,
    )
    assert pair(argv, "-hwaccel") == "videotoolbox"
    assert pair(argv, "-hwaccel_output_format") == "videotoolbox_vld"
    # 缩放时转 10-bit：tonemap_videotoolbox 只收 10-bit（8-bit HLG 实测报错）。
    # 宽度必须是表达式：scale_vt 到 ffmpeg 8.0 才认 -2，7.1 的机器上整条命令失败
    # 映射前先把矩阵标成 BT.2020 NCL：Metal 版遇到别的矩阵直接断言崩溃（见下面的 gbr 用例）
    assert pair(argv, "-vf") == (
        "scale_vt=w=trunc(iw*1080/ih/2)*2:h=1080:format=p010le,"
        f"setparams=colorspace=bt2020nc,{VIDEOTOOLBOX_TONEMAP}"
    )
    # 硬件帧已是 8-bit NV12：再要 yuv420p 会插一个接不上硬件帧的软件转换
    assert "-pix_fmt" not in argv
    assert pair(argv, "-c:v") == "h264_videotoolbox"


def test_mac_converts_10bit_sdr_to_8bit_on_the_gpu():
    argv = argv_of(
        vt_transcode("hevc", bit_depth=10), hw_backend="videotoolbox", worker_caps=MAC_CAPS
    )
    assert pair(argv, "-hwaccel_output_format") == "videotoolbox_vld"
    assert pair(argv, "-vf") == "scale_vt=w=trunc(iw*1080/ih/2)*2:h=1080:format=nv12"
    assert "-pix_fmt" not in argv


@pytest.mark.parametrize("hdr", [False, True])
def test_mac_gpu_chain_disables_software_autoscale_on_filter_reinitialization(hdr):
    """输入帧参数变化时重建滤镜图，不能让自动软件缩放接到 VideoToolbox 硬件帧。"""
    argv = argv_of(
        vt_transcode("hevc", bit_depth=10, hdr=hdr),
        hw_backend="videotoolbox",
        worker_caps=MAC_CAPS,
    )
    assert "-noautoscale" in argv
    assert argv.index("-noautoscale") > argv.index("-i")
    assert "-noautoscale" not in argv_of(
        vt_transcode("vc1"), hw_backend="videotoolbox", worker_caps=MAC_CAPS
    )
    assert "-noautoscale" not in argv_of(plan(PlaybackTier.REMUX))


def test_mac_gpu_chain_labels_frames_bt709_before_the_encoder_asks_for_it():
    """ffmpeg 8 的 -colorspace 参与格式协商：无标签的硬件帧会被插一个接不上的软件
    scale 去转换，整条链失败（实测）。输出 BT.709 时先用 setparams 给帧打上标签。"""
    argv = argv_of(
        vt_transcode("hevc", bit_depth=10, color="BT.709"),
        hw_backend="videotoolbox",
        worker_caps=MAC_CAPS,
    )
    assert pair(argv, "-vf") == (
        "scale_vt=w=trunc(iw*1080/ih/2)*2:h=1080:format=nv12,"
        "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709"
    )
    assert pair(argv, "-colorspace") == "bt709"


def test_videotoolbox_never_writes_a53_captions():
    """MPEG-2 源常带 A53 隐藏字幕，h264_videotoolbox 写进 SEI 时整条失败（实测）。"""
    for caps in (MAC_CAPS, None):
        argv = argv_of(
            vt_transcode("mpeg2video"), hw_backend="videotoolbox", worker_caps=caps
        )
        assert pair(argv, "-a53cc") == "0"


@pytest.mark.parametrize("codec", ["vc1", "wmv3", "rv40", "vp6f", None])
def test_mac_software_decodes_what_videotoolbox_cannot(codec):
    """解不了的编码不能要硬件帧：软解出来的帧喂 hwdownload 会以 -22 失败（实测 VC-1）。"""
    argv = argv_of(vt_transcode(codec), hw_backend="videotoolbox", worker_caps=MAC_CAPS)
    assert "-hwaccel" not in argv
    assert "-hwaccel_output_format" not in argv
    assert pair(argv, "-vf") == "scale=-2:1080"
    assert pair(argv, "-pix_fmt") == "yuv420p"
    assert pair(argv, "-c:v") == "h264_videotoolbox"  # 编码仍在 VideoToolbox 上


def test_mac_software_decode_of_hdr_uses_cpu_tonemap():
    """比如 M1 解不了的 AV1 HDR：软解 + CPU 色调映射，编码仍用硬件。"""
    argv = argv_of(
        vt_transcode("av1", bit_depth=10, hdr=True), hw_backend="videotoolbox", worker_caps=MAC_CAPS
    )
    assert "-hwaccel" not in argv
    assert pair(argv, "-vf").startswith("tonemapx=")


def test_old_worker_without_metal_filters_keeps_the_download_bridge():
    """没申报滤镜的旧版 Worker：能硬解的照旧硬解 + 下载回内存走软件滤镜。"""
    caps = WorkerVideoCaps(hw_decoders=frozenset({"h264", "hevc"}))
    argv = argv_of(vt_transcode("h264"), hw_backend="videotoolbox", worker_caps=caps)
    assert pair(argv, "-hwaccel_output_format") == "videotoolbox_vld"
    assert pair(argv, "-vf") == "hwdownload,format=nv12,scale=-2:1080,format=yuv420p"


def test_bt2020_sdr_stays_on_the_software_color_path():
    """BT.2020 的 SDR 要 colorspace 转换，只有软件做得了，不能走 GPU 链路。"""
    argv = argv_of(
        vt_transcode("hevc", bit_depth=10, color="BT.2020"),
        hw_backend="videotoolbox",
        worker_caps=MAC_CAPS,
    )
    assert "scale_vt" not in (pair(argv, "-vf") or "")
    assert (pair(argv, "-vf") or "").startswith("colorspace=")


# ---------------------------------------------------------------------------
# 远程 Windows（NVENC）：显卡硬解不了的片源整段软解，只有编码留在 NVENC 上
# ---------------------------------------------------------------------------

#: 一台 RTX 20 系 Windows 机器的典型申报：NVDEC 没有 AV1，CUDA 滤镜与软件 tone-map 齐全
WIN_CAPS = WorkerVideoCaps(
    hw_decoders=frozenset({"h264", "hevc", "vp9", "mpeg2video"}),
    filters=frozenset({"scale_cuda", "tonemap_cuda", "tonemapx"}),
)


def test_windows_keeps_what_nvdec_decodes_entirely_on_the_gpu():
    argv = argv_of(
        vt_transcode("hevc", bit_depth=10), hw_backend="nvenc", worker_caps=WIN_CAPS
    )
    assert pair(argv, "-hwaccel") == "cuda"
    assert pair(argv, "-hwaccel_output_format") == "cuda"
    assert pair(argv, "-vf") == "scale_cuda=format=yuv420p:w=-2:h=1080"
    assert "-pix_fmt" not in argv  # 硬件链上 8-bit 由 scale_cuda 的 format 保证


@pytest.mark.parametrize("codec", ["av1", "vc1", "mpeg4", None])
def test_windows_software_decodes_what_nvdec_cannot(codec):
    """硬解起不来时软件帧撞上 scale_cuda 整条命令失败（RTX 20 没有 AV1 硬解，矩阵实测 -22），
    AV1 的硬解初始化失败还是致命错误、不会自己退回软解：这类片源不发 -hwaccel。"""
    argv = argv_of(vt_transcode(codec), hw_backend="nvenc", worker_caps=WIN_CAPS)
    assert "-hwaccel" not in argv
    assert "-hwaccel_output_format" not in argv
    assert pair(argv, "-vf") == "scale=-2:1080"
    assert pair(argv, "-pix_fmt") == "yuv420p"
    assert pair(argv, "-c:v") == "h264_nvenc"  # 编码仍在 NVENC 上


def test_windows_software_decodes_10bit_h264_although_nvdec_decodes_8bit_h264():
    """Worker 申报的 h264 说的是 8-bit 的那条路；Hi10P 各代显卡都硬解不了。位深未知按 8-bit 算。"""
    hi10p = argv_of(
        vt_transcode("h264", bit_depth=10), hw_backend="nvenc", worker_caps=WIN_CAPS
    )
    assert "-hwaccel" not in hi10p
    assert pair(hi10p, "-vf") == "scale=-2:1080"
    for depth in (8, None):
        gpu = argv_of(
            vt_transcode("h264", bit_depth=depth), hw_backend="nvenc", worker_caps=WIN_CAPS
        )
        assert pair(gpu, "-hwaccel_output_format") == "cuda"


def test_windows_software_decode_of_hdr_uses_cpu_tonemap_although_the_worker_has_tonemap_cuda():
    """tonemap_cuda 只收显存里的帧：软解出来的 10-bit AV1 HDR 走 CPU 色调映射，编码仍用显卡。"""
    argv = argv_of(
        vt_transcode("av1", bit_depth=10, hdr=True), hw_backend="nvenc", worker_caps=WIN_CAPS
    )
    assert "-hwaccel" not in argv
    assert (pair(argv, "-vf") or "").startswith("tonemapx=")
    assert pair(argv, "-pix_fmt") == "yuv420p"


def test_nas_local_nvenc_ignores_the_worker_decoder_rules():
    """没有 Worker 申报就是 NAS 本机的显卡，命令照旧。"""
    argv = argv_of(vt_transcode("av1"), hw_backend="nvenc")
    assert pair(argv, "-hwaccel") == "cuda"
    assert pair(argv, "-hwaccel_output_format") == "cuda"


def test_remote_disc_reads_the_concat_list_over_http():
    """原盘远程任务：-f concat -safe 0 读 NAS 下发的清单，清单地址也走断线续读。"""
    argv = argv_of(
        vt_transcode("hevc", bit_depth=10, hdr=True),
        hw_backend="videotoolbox",
        worker_caps=MAC_CAPS,
        input_format="concat",
        output_base_url="http://nas:3000/api/v1/transcode-worker/sessions/s1/artifacts",
    )
    i = argv.index("-i")
    assert argv[i - 4 : i] == ["-f", "concat", "-safe", "0"]
    assert "-reconnect" in argv[:i]


# ---------------------------------------------------------------------------
# 离线导出的 HEVC 输出（offline-download.md §5.1）：VideoToolbox 与自检过 HEVC 的 NAS 显卡
# ---------------------------------------------------------------------------


def _hevc_plan(height: int = 1080) -> PlaybackPlan:
    return plan(
        PlaybackTier.HARDWARE_TRANSCODE,
        video=VideoPlan(
            action="transcode", codec="hevc", source_codec="h264", source_bit_depth=8,
            height=height,
        ),
        audio=AudioPlan(action="transcode", codec="aac", channels=2, track_ref="embedded:0"),
    )


@pytest.mark.parametrize(
    ("height", "maxrate", "bufsize"), [(1080, "4M", "8M"), (720, "2M", "4M"), (480, "1M", "2M")]
)
def test_hevc_export_on_videotoolbox(height, maxrate, bufsize):
    argv = argv_of(_hevc_plan(height), hw_backend="videotoolbox", start_number=0)
    assert pair(argv, "-c:v") == "hevc_videotoolbox"
    assert pair(argv, "-profile:v") == "main"
    assert pair(argv, "-tag:v") == "hvc1"  # Apple 只认 hvc1
    assert pair(argv, "-maxrate") == maxrate and pair(argv, "-bufsize") == bufsize
    # hevc_videotoolbox 没有这个选项；High@4.1 是 H.264 的概念
    assert "-a53cc" not in argv and "-level:v" not in argv


def test_hevc_export_on_the_mac_gpu_chain_keeps_hardware_frames():
    caps = WorkerVideoCaps(hw_decoders=frozenset({"h264"}), filters=frozenset({"scale_vt"}))
    argv = argv_of(
        _hevc_plan(), hw_backend="videotoolbox", worker_caps=caps, start_number=0
    )
    assert pair(argv, "-c:v") == "hevc_videotoolbox"
    assert "-pix_fmt" not in argv  # GPU 链路的帧已是 NV12 硬件帧，再要 yuv420p 会接不上


@pytest.mark.parametrize("backend", [None, "vaapi"])
def test_hevc_plan_without_a_hevc_encoder_stays_h264(backend):
    """没有 HEVC 编码器的后端（NAS 软件、自检没过 HEVC 的显卡）：照旧出 H.264，不会报错。"""
    argv = argv_of(_hevc_plan(), hw_backend=backend, start_number=0)
    assert pair(argv, "-c:v") in {"libx264", "h264_vaapi"}
    assert pair(argv, "-tag:v") == "avc1"
    assert pair(argv, "-maxrate") == "6M"  # 码率也按 H.264 给


_FORCED_IDR = {"qsv": ("-forced_idr", "1"), "nvenc": ("-forced-idr", "1")}


@pytest.mark.parametrize("backend", ["vaapi", "qsv", "nvenc", "videotoolbox"])
@pytest.mark.parametrize("codec", ["h264", "hevc"])
def test_forced_keyframes_are_idr_on_every_hardware_encoder(backend, codec):
    """HLS 只在带关键帧标记的包上切分片。QSV / NVENC 的 -force_key_frames 默认只插普通 I 帧
    （FFmpeg 7.1：qsvenc 只在帧带 KEY 标记或 forced_idr 时出 IDR，nvenc 没开 forced-idr 时是
    FORCEINTRA；两家都只给 IDR 包打关键帧标记），4 秒栅格对不上；要显式打开。VAAPI 与
    VideoToolbox 强制关键帧本来就是 IDR，不加。"""
    p = _hevc_plan() if codec == "hevc" else plan(
        PlaybackTier.HARDWARE_TRANSCODE,
        video=VideoPlan(action="transcode", codec="h264", height=1080, source_bit_depth=8),
    )
    if codec == "hevc" and backend != "videotoolbox":
        register_hevc_encoder(backend, ())
    try:
        argv = argv_of(p, hw_backend=backend, start_number=0)
    finally:
        register_hevc_encoder(backend, None)
    encoder = pair(argv, "-c:v")
    assert encoder is not None and encoder.startswith(codec) and encoder.endswith(backend)
    at = argv.index(encoder)
    expected = _FORCED_IDR.get(backend)
    if expected is None:
        assert "-forced_idr" not in argv and "-forced-idr" not in argv
    else:
        assert tuple(argv[at + 1 : at + 3]) == expected  # 紧跟编码器，作用于它
    assert "-force_key_frames" in argv


@pytest.mark.parametrize(
    ("backend", "encoder", "options"),
    [
        ("vaapi", "hevc_vaapi", ("-low_power", "1")),
        ("qsv", "hevc_qsv", ()),
        ("nvenc", "hevc_nvenc", ()),
    ],
)
def test_hevc_export_on_nas_gpus_after_self_test(backend, encoder, options):
    """issue #1008：自检真编过 HEVC 的 NAS 显卡出 HEVC。帧留在显存里（硬件 scale 已钉 8-bit），
    不能再要 -pix_fmt；自检探出的参数紧跟编码器。"""
    register_hevc_encoder(backend, options)
    try:
        argv = argv_of(_hevc_plan(), hw_backend=backend, start_number=0)
    finally:
        register_hevc_encoder(backend, None)
    at = argv.index(encoder)
    assert argv[at - 1] == "-c:v"
    # 自检探出的参数与强制 IDR 紧跟编码器
    tail = (*options, *_FORCED_IDR.get(backend, ()))
    assert tuple(argv[at + 1 : at + 1 + len(tail)]) == tail
    assert pair(argv, "-profile:v") == "main" and pair(argv, "-tag:v") == "hvc1"
    assert pair(argv, "-maxrate") == "4M" and pair(argv, "-bufsize") == "8M"
    assert "-pix_fmt" not in argv and "-a53cc" not in argv


# ---------------------------------------------------------------------------
# 杜比视界元数据的处理（VideoPlan.dolby_vision）
# ---------------------------------------------------------------------------


def _hdr_transcode(dolby_vision: str | None, **video_kw) -> PlaybackPlan:
    return plan(
        PlaybackTier.HARDWARE_TRANSCODE,
        video=VideoPlan(
            action="transcode",
            codec="h264",
            height=1080,
            source_bit_depth=10,
            source_codec="hevc",
            tone_map=True,
            dolby_vision=dolby_vision,
            **video_kw,
        ),
    )


def test_mislabeled_dolby_vision_tonemaps_without_the_rpu():
    """记录不可信、只认基础层：每条认 RPU 的映射链都要关掉 apply_dovi，否则整片发绿"""
    software = pair(argv_of(_hdr_transcode("ignore")), "-vf")
    assert software and software.startswith("tonemapx=") and ":apply_dovi=0" in software
    gpu = pair(
        argv_of(_hdr_transcode("ignore"), hw_backend="videotoolbox", worker_caps=MAC_CAPS), "-vf"
    )
    assert gpu and f"{VIDEOTOOLBOX_TONEMAP}:apply_dovi=0" in gpu
    burn = argv_of(_hdr_transcode("ignore", burn_subtitle="embedded:2"))
    assert ":apply_dovi=0" in burn[burn.index("-filter_complex") + 1]
    # VAAPI 的映射本来就不认 RPU，也没有这个开关
    vaapi = pair(argv_of(_hdr_transcode("ignore"), hw_backend="vaapi"), "-vf")
    assert vaapi and vaapi.startswith("tonemap_vaapi") and "apply_dovi" not in vaapi


def test_mislabeled_dolby_vision_on_nvidia_tonemaps_without_the_rpu(probed_nvenc_tonemap):
    vf = pair(argv_of(_hdr_transcode("ignore"), hw_backend="nvenc"), "-vf")
    assert vf and f"{NVENC_TONEMAP}:apply_dovi=0" in vf


def test_profile_5_software_transcode_keeps_the_rpu():
    """实验：P5 落到软件档时用 tonemapx（默认 apply_dovi=1 吃 RPU），不能误关 apply_dovi。"""
    soft = _hdr_transcode("apply")
    from dataclasses import replace

    soft = replace(soft, tier=PlaybackTier.SOFTWARE_TRANSCODE)
    argv = argv_of(soft)
    vf = pair(argv, "-vf")
    assert vf and vf.startswith("tonemapx=") and "apply_dovi=0" not in vf
    assert "scale=-2:1080" in vf


def test_profile_5_keeps_the_rpu_on_the_metal_gpu_chain():
    """吃 RPU 的那条不看矩阵，不加 setparams"""
    gpu = pair(
        argv_of(_hdr_transcode("apply"), hw_backend="videotoolbox", worker_caps=MAC_CAPS), "-vf"
    )
    assert gpu and gpu.endswith(VIDEOTOOLBOX_TONEMAP)
    assert "setparams" not in gpu


def test_metal_tonemap_never_sees_a_non_ycbcr_matrix():
    """《航拍中国》TS 的 HDR10 把矩阵写成 gbr：tonemap_videotoolbox 断言崩溃（ffmpeg 退出码 6）。
    映射前一律标成 BT.2020 NCL——HDR10 / HLG 按规范就是它，写对了的片是空操作"""
    for dolby_vision in (None, "ignore"):
        vf = pair(
            argv_of(_hdr_transcode(dolby_vision), hw_backend="videotoolbox", worker_caps=MAC_CAPS),
            "-vf",
        )
        assert vf and "setparams=colorspace=bt2020nc,tonemap_videotoolbox=" in vf


def test_remux_for_a_dolby_vision_decoder_keeps_the_record():
    """hvc1 下 ffmpeg 不写 dvcC，换封装后记录就丢了；dvh1 + strict unofficial 才保得住"""
    keep = argv_of(
        plan(
            PlaybackTier.AUDIO_TRANSCODE,
            video=VideoPlan(action="copy", codec="hevc", dolby_vision="keep"),
        )
    )
    assert pair(keep, "-tag:v") == "dvh1"
    assert pair(keep, "-strict") == "unofficial"
    plain = argv_of(plan(PlaybackTier.REMUX, video=VideoPlan(action="copy", codec="hevc")))
    assert pair(plain, "-tag:v") == "hvc1"
    assert "-strict" not in plain


def test_remux_of_profile_7_strips_the_enhancement_layer_and_rpu():
    """P7 只给基础层：增强层（NAL 63）与 RPU（NAL 62）都剥掉，封装打 hvc1、不写杜比视界记录"""
    strip = argv_of(
        plan(
            PlaybackTier.REMUX,
            video=VideoPlan(action="copy", codec="hevc", dolby_vision="strip"),
        )
    )
    assert pair(strip, "-bsf:v") == "filter_units=remove_types=62|63"
    assert pair(strip, "-tag:v") == "hvc1"
    assert "-strict" not in strip
    plain = argv_of(plan(PlaybackTier.REMUX, video=VideoPlan(action="copy", codec="hevc")))
    assert "-bsf:v" not in plain


def test_profile_7_decision_reaches_the_command_as_a_stripping_remux():
    """从决策到命令一条链：真机快照（HDR10 屏、无杜比视界解码器）+ 无显卡，P7 原盘 remux 出来
    就是剥层的换封装，而不是被拒绝或转码"""
    from movieclaw_playback.capability import AudioSupport, ClientCapability, VideoSupport
    from movieclaw_playback.decide import (
        AudioTrack,
        MediaProfile,
        PlaybackPolicy,
        decide_playback,
    )

    projector = ClientCapability(
        video=(VideoSupport("h264"), VideoSupport("hevc", max_height=2176)),
        audio=(AudioSupport("aac"), AudioSupport("ac3"), AudioSupport("eac3")),
        containers=frozenset({"mp4", "mkv", "webm", "ts", "hls-fmp4"}),
        hdr_passthrough=True,
        mse="none",
        native_hls=True,
        local_tracks=True,
        dolby_vision_base_layer_profiles=frozenset({4, 8}),
    )
    source = MediaProfile(
        file_id=1,
        container="mkv",
        video_codec="hevc",
        resolution="2160p",
        hdr="Dolby Vision",
        dv_profile=7,
        dv_bl_compatible=True,
        bit_depth=10,
        audio_tracks=(AudioTrack(ref="embedded:1", codec="ac3", channels=6, is_default=True),),
        keyframe_interval_s=1.0,
    )
    decision = decide_playback(source, projector, PlaybackPolicy(hardware_available=False))
    assert isinstance(decision, PlaybackPlan) and decision.tier is PlaybackTier.REMUX
    argv = argv_of(decision)
    assert pair(argv, "-c:v") == "copy"
    assert pair(argv, "-bsf:v") == "filter_units=remove_types=62|63"
    assert pair(argv, "-tag:v") == "hvc1"
