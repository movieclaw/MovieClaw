"""容器头空壳占位字幕轨探测与消费侧过滤测试（issue #1365 / #1366）。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from movieclaw_api.services.media_probe import (
    PROBE_SCHEMA_VERSION,
    _parse_probe,
    is_empty_subtitle_stream,
    probe_media,
)
from movieclaw_api.services.playback.track_memory import translate_subtitle
from movieclaw_api.services.reels.tracks import choose_subtitle
from movieclaw_api.services.subtitle_gen import auto as subtitle_auto
from movieclaw_api.services.subtitle_gen import source as subtitle_source
from movieclaw_api.services.subtitle_gen import tasks as subtitle_tasks
from movieclaw_db.models import LibraryFile
from movieclaw_playback.profile import _subtitle_tracks
from movieclaw_playback.subtitles import pick_default_subtitle, subtitle_track_exists
from movieclaw_playback.track_policy import TrackContext, default_subtitle


@pytest.mark.parametrize(
    ("codec", "forced", "title", "frames", "byte_count", "duration_seconds", "expected"),
    [
        # 三态保守：没有统计标签时不猜测
        ("subrip", False, "Chinese", None, None, 2400, False),
        # 0 帧或 0 字节对任何轨道均为空
        ("subrip", False, "Chinese", 0, None, 120, True),
        ("hdmv_pgs_subtitle", False, "Chinese", None, 0, 120, True),
        # 流媒体 T+0 典型空壳占位轨（1 帧 / 3 字节 / 42 分钟正片）
        ("subrip", False, "Simplified", 1, 3, 2520, True),
        ("ass", False, "Traditional", 5, None, 600, True),
        ("mov_text", False, None, None, 32, 1800, True),
        # 正常对白字幕轨
        ("subrip", False, "Simplified", 6, 240, 2520, False),
        ("subrip", False, "Simplified", 480, 18400, 2520, False),
        # Forced / 强制字幕豁免（少量条数是合理的外语牌匾翻译）
        ("subrip", True, "Chinese", 2, 24, 2520, False),
        ("subrip", False, "Chinese (Forced)", 1, 12, 2520, False),
        ("subrip", False, "简中强制", 1, 12, 2520, False),
        # 短片（<10 分钟）豁免非零低条数判据
        ("subrip", False, "Chinese", 2, 18, 300, False),
        ("subrip", False, "Chinese", 1, 10, None, False),
        # 图形字幕非零帧数不按文本阈值误判
        ("hdmv_pgs_subtitle", False, "Chinese", 2, 512, 2520, False),
    ],
)
def test_is_empty_subtitle_stream(
    codec: str,
    forced: bool,
    title: str | None,
    frames: int | None,
    byte_count: int | None,
    duration_seconds: int | None,
    expected: bool,
) -> None:
    assert (
        is_empty_subtitle_stream(
            codec,
            forced=forced,
            title=title,
            frames=frames,
            byte_count=byte_count,
            duration_seconds=duration_seconds,
        )
        is expected
    )


def test_parse_probe_preserves_stream_ordinals_and_marks_empty() -> None:
    assert PROBE_SCHEMA_VERSION >= 2
    payload = {
        "format": {"duration": "2640.0", "format_name": "matroska,webm"},
        "streams": [
            {"codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 2160},
            {"codec_type": "audio", "codec_name": "eac3", "tags": {"language": "eng"}},
            {
                "codec_type": "subtitle",
                "codec_name": "subrip",
                "disposition": {"default": 1, "forced": 0},
                "tags": {
                    "language": "chi",
                    "title": "Chinese (Simplified)",
                    "NUMBER_OF_FRAMES-eng": "1",
                    "NUMBER_OF_BYTES-eng": "3",
                },
            },
            {
                "codec_type": "subtitle",
                "codec_name": "subrip",
                "disposition": {"default": 0, "forced": 0},
                "tags": {
                    "language": "eng",
                    "title": "English",
                    "NUMBER_OF_FRAMES": "620",
                    "NUMBER_OF_BYTES": "24800",
                },
            },
        ],
    }
    spec = _parse_probe(payload)
    assert len(spec.subtitle_streams) == 2
    assert spec.subtitle_streams[0]["empty"] is True
    assert spec.subtitle_streams[0]["frames"] == 1
    assert "empty" not in spec.subtitle_streams[1]
    assert spec.subtitle_streams[1]["frames"] == 620


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="requires ffmpeg and ffprobe",
)
def test_probe_media_detects_real_container_hollow_subtitles(tmp_path: Path) -> None:
    hollow_srt = tmp_path / "hollow.srt"
    hollow_srt.write_text("1\n00:00:00,000 --> 00:00:00,333\n.\n", encoding="utf-8")

    real_lines = [
        (
            f"{idx}\n"
            f"00:{idx // 60:02d}:{idx % 60:02d},000 --> 00:{idx // 60:02d}:{idx % 60:02d},800\n"
            f"对白第 {idx} 句\n"
        )
        for idx in range(1, 15)
    ]
    real_srt = tmp_path / "real.srt"
    real_srt.write_text("\n".join(real_lines), encoding="utf-8")

    mp4_path = tmp_path / "episode.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=16x16:r=1:d=610",
            "-i",
            str(hollow_srt),
            "-i",
            str(real_srt),
            "-map",
            "0:v",
            "-map",
            "1:s",
            "-map",
            "2:s",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "51",
            "-c:s",
            "mov_text",
            "-metadata:s:s:0",
            "language=chi",
            "-metadata:s:s:1",
            "language=eng",
            str(mp4_path),
        ],
        check=True,
    )
    mp4_spec = probe_media(mp4_path)
    assert mp4_spec is not None
    assert len(mp4_spec.subtitle_streams) == 2
    assert mp4_spec.subtitle_streams[0]["empty"] is True
    assert mp4_spec.subtitle_streams[1].get("empty") is not True

    mkv_path = tmp_path / "episode.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(mp4_path),
            "-i",
            str(hollow_srt),
            "-i",
            str(real_srt),
            "-map",
            "0:v",
            "-map",
            "1:s",
            "-map",
            "2:s",
            "-c:v",
            "copy",
            "-c:s",
            "srt",
            "-metadata:s:s:0",
            "language=chi",
            "-metadata:s:s:0",
            "NUMBER_OF_FRAMES=1",
            "-metadata:s:s:0",
            "NUMBER_OF_BYTES=3",
            "-metadata:s:s:1",
            "language=eng",
            "-metadata:s:s:1",
            "NUMBER_OF_FRAMES=14",
            "-metadata:s:s:1",
            "NUMBER_OF_BYTES=420",
            str(mkv_path),
        ],
        check=True,
    )
    mkv_spec = probe_media(mkv_path)
    assert mkv_spec is not None
    assert len(mkv_spec.subtitle_streams) == 2
    assert mkv_spec.subtitle_streams[0]["empty"] is True
    assert mkv_spec.subtitle_streams[1].get("empty") is not True


def test_playback_and_subtitle_consumers_ignore_empty_streams_preserving_ordinals() -> None:
    # 第 0 轨是空壳简中（甚至标了 default=True），第 1 轨是空壳繁中，第 2 轨是真实英文
    hollow_only_zh = LibraryFile(
        id=10,
        library_id=1,
        media_item_id=1,
        file_path="/media/Show.S06E01.mkv",
        size_bytes=1024,
        duration_seconds=2500,
        audio_streams=[{"codec": "eac3", "language": "eng", "default": True}],
        subtitle_streams=[
            {"codec": "subrip", "language": "chi", "title": "CHS", "default": True, "empty": True},
            {"codec": "subrip", "language": "chi", "title": "CHT", "default": False, "empty": True},
        ],
        external_subtitles=[],
    )

    ctx = TrackContext.build("zh-CN", "en")
    choice = default_subtitle(hollow_only_zh, ctx, "embedded:0")
    assert choice.ref is None
    assert pick_default_subtitle(hollow_only_zh) is None
    assert subtitle_track_exists(hollow_only_zh, "embedded:0") is False
    assert _subtitle_tracks(hollow_only_zh, choice) == ()
    assert choose_subtitle(hollow_only_zh.subtitle_streams) is None

    # AI 自动生成与选源：空壳中文轨不阻断生成，且两轨全空时允许回落到音轨 ASR
    assert subtitle_auto._has_target_subtitle(hollow_only_zh, "chs") is False
    ranked = subtitle_source.rank_candidates(
        hollow_only_zh, original_language="en", target_language="chs"
    )
    assert [r.exclusion_code for r in ranked] == ["empty", "empty"]
    with_audio = subtitle_tasks._with_audio_fallback(hollow_only_zh, ranked, None, "en")
    assert any(r.candidate.kind == "audio" for r in with_audio)

    # 当第 0 轨为空壳中文、第 1 轨为真实中文时，保留真实序号 embedded:1（对应 ffmpeg 0:s:1）
    second_track_real = LibraryFile(
        id=11,
        library_id=1,
        media_item_id=1,
        file_path="/media/Show.S06E02.mkv",
        size_bytes=1024,
        duration_seconds=2500,
        audio_streams=[{"codec": "eac3", "language": "eng", "default": True}],
        subtitle_streams=[
            {"codec": "subrip", "language": "chi", "title": "CHS", "default": True, "empty": True},
            {"codec": "subrip", "language": "chi", "title": "CHS Full", "default": False},
        ],
        external_subtitles=[],
    )
    choice2 = default_subtitle(second_track_real, ctx, "embedded:0")
    assert choice2.ref == "embedded:1"
    tracks2 = _subtitle_tracks(second_track_real, choice2)
    assert len(tracks2) == 1
    assert tracks2[0].ref == "embedded:1"
    assert choose_subtitle(second_track_real.subtitle_streams) == 1

    # 跨集记忆继承同样跳过空壳第 0 轨，落到真实第 1 轨
    prev_ep = LibraryFile(
        id=9,
        library_id=1,
        media_item_id=1,
        file_path="/media/Show.S06E00.mkv",
        size_bytes=1024,
        audio_streams=[{"codec": "eac3", "language": "eng", "default": True}],
        subtitle_streams=[
            {"codec": "subrip", "language": "eng", "title": "English"},
            {"codec": "subrip", "language": "chi", "title": "CHS"},
        ],
    )
    # 设库语言为 en，使用户在上一集主动切到中文（embedded:1）成为非默认记忆
    en_ctx = TrackContext.build("en-US", "en")
    assert (
        translate_subtitle("embedded:1", prev_ep, second_track_real, en_ctx, "embedded:0")
        == "embedded:1"
    )
