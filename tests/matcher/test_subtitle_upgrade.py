"""字幕实测健康度与双模式洗版判定单测（issue #1366）。"""

from __future__ import annotations

from datetime import UTC, datetime

from movieclaw_enrich.models import TorrentAttrs
from movieclaw_matcher import (
    RuleSetSpec,
    TorrentCandidate,
    UpgradeSource,
    build_snapshot,
    compare_upgrade,
    covered_by_existing,
    provably_at_cutoff,
    provably_below_cutoff,
    quality_label,
    subtitle_satisfied,
)
from movieclaw_matcher.smart import SmartPolicy, decide, is_upgrade, verified_target_met

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)

SMART_EN_SHOW = SmartPolicy(
    profile_revision=1,
    kind="tv",
    resolution="2160p",
    source="web-dl",
    watchable_languages=("zh",),
)

RULE_4K_WEBDL_ZH = RuleSetSpec(
    resolutions=["2160p", "1080p"],
    media_sources=["remux", "blu-ray", "web-dl"],
    upgrade_source=UpgradeSource.WEB_DL,
    cutoff_resolution="2160p",
    subtitle_languages_require=["zh"],
)

RULE_4K_WEBDL_ANY_SUB = RuleSetSpec(
    resolutions=["2160p", "1080p"],
    media_sources=["remux", "blu-ray", "web-dl"],
    upgrade_source=UpgradeSource.WEB_DL,
    cutoff_resolution="2160p",
)


def _cand(
    torrent_id: str,
    title: str,
    *,
    resolution: str = "2160p",
    media_source: str = "WEB-DL",
    release_group: str = "ADWeb",
    sub_langs: list[str] | None = None,
    seeders: int = 20,
) -> TorrentCandidate:
    return TorrentCandidate(
        site_id="mteam",
        torrent_id=torrent_id,
        title=title,
        subtitle="",
        size_bytes=4_000_000_000,
        seeders=seeders,
        attrs=TorrentAttrs(
            resolution=resolution,
            media_source=media_source,
            release_group=release_group,
            subtitle_languages=["zh-Hans"] if sub_langs is None else sub_langs,
        ),
    )


def test_probe_subtitle_facts_hollow_ai_sidecar_hardcoded_and_multilang() -> None:
    claimed_zh = TorrentAttrs(
        resolution="2160p",
        media_source="WEB-DL",
        release_group="HHWEB",
        subtitle_languages=["zh-Hans"],
    )

    # 1. T+0 典型空壳中字 + 真实英字：揭穿标题声称的 zh-Hans，标记 subtitle_broken=True
    hollow = build_snapshot(
        claimed_zh,
        probed=True,
        probe_resolution="2160p",
        probe_subtitle_streams=[
            {"codec": "subrip", "language": "chi", "title": "CHS", "empty": True},
            {"codec": "subrip", "language": "chi", "title": "CHT", "empty": True},
            {"codec": "subrip", "language": "eng", "title": "English"},
        ],
        probe_audio_streams=[{"codec": "eac3", "language": "eng"}],
    )
    assert hollow.subtitle_probed is True
    assert hollow.subtitle_broken is True
    assert hollow.subtitle_languages == ["en"]
    assert subtitle_satisfied(hollow, SMART_EN_SHOW) is False
    assert subtitle_satisfied(hollow, RULE_4K_WEBDL_ZH) is False
    assert subtitle_satisfied(hollow, RULE_4K_WEBDL_ANY_SUB) is False
    assert quality_label(hollow, RULE_4K_WEBDL_ZH) == "2160p WEB-DL · 缺可用字幕"

    # 2. 用户先生成了 AI 外挂字幕应急：不影响洗版继续等官方字幕
    with_ai_sub = build_snapshot(
        claimed_zh,
        probed=True,
        probe_resolution="2160p",
        probe_subtitle_streams=[
            {"codec": "subrip", "language": "chi", "title": "CHS", "empty": True},
            {"codec": "subrip", "language": "eng", "title": "English"},
        ],
        probe_external_subtitles=[
            {"filename": "Show.S06E01.ai-zh-Hans.srt", "language": "chi", "title": "ai-zh-Hans"},
            {"filename": "Show.S06E01.asr.eng.srt", "language": "eng", "title": "asr.eng"},
        ],
        probe_audio_streams=[{"codec": "eac3", "language": "eng"}],
    )
    assert subtitle_satisfied(with_ai_sub, SMART_EN_SHOW) is False
    assert subtitle_satisfied(with_ai_sub, RULE_4K_WEBDL_ZH) is False

    # 3. 用户放入非 AI 的正式外挂中字：视作已满足，不再无谓重下
    with_official_sidecar = build_snapshot(
        claimed_zh,
        probed=True,
        probe_resolution="2160p",
        probe_subtitle_streams=[
            {"codec": "subrip", "language": "chi", "title": "CHS", "empty": True},
        ],
        probe_external_subtitles=[
            {"filename": "Show.S06E01.chs.ass", "language": "chs", "title": "Simplified"},
        ],
    )
    assert with_official_sidecar.subtitle_broken is False
    assert subtitle_satisfied(with_official_sidecar, SMART_EN_SHOW) is True
    assert subtitle_satisfied(with_official_sidecar, RULE_4K_WEBDL_ZH) is True

    # 4. 流媒体 28 语种封装：中英俱全、某冷门语种（泰语）是 1 帧空壳 → 绝不误报损坏
    multilang_healthy = build_snapshot(
        claimed_zh,
        probed=True,
        probe_resolution="2160p",
        probe_subtitle_streams=[
            {"codec": "subrip", "language": "chi", "title": "Simplified"},
            {"codec": "subrip", "language": "eng", "title": "English"},
            {"codec": "subrip", "language": "tha", "title": "Thai", "empty": True},
        ],
    )
    assert multilang_healthy.subtitle_broken is False
    assert subtitle_satisfied(multilang_healthy, SMART_EN_SHOW) is True

    # 5. 字幕组硬字幕 MP4（容器无任何软字幕流 subtitle_streams=[]，种子名声明中字）：绝不误杀
    hardcoded_mp4 = build_snapshot(
        claimed_zh,
        probed=True,
        probe_resolution="2160p",
        probe_subtitle_streams=[],
        probe_audio_streams=[{"codec": "aac", "language": "jpn"}],
    )
    assert hardcoded_mp4.subtitle_broken is False
    assert hardcoded_mp4.subtitle_languages == ["zh-Hans"]
    assert subtitle_satisfied(hardcoded_mp4, SMART_EN_SHOW) is True

    # 6. 库内生肉（无软字幕或仅英字，且原文件名从未声明中字）：点洗版时能认出缺中字
    raw_overseas = build_snapshot(
        TorrentAttrs(resolution="2160p", media_source="WEB-DL"),
        probed=True,
        probe_resolution="2160p",
        probe_subtitle_streams=[],
        probe_audio_streams=[{"codec": "eac3", "language": "eng"}],
    )
    assert raw_overseas.subtitle_broken is False
    assert raw_overseas.subtitle_languages == []
    assert subtitle_satisfied(raw_overseas, SMART_EN_SHOW) is False
    assert quality_label(raw_overseas, SMART_EN_SHOW) == "2160p WEB-DL · 缺可用字幕"


def test_rule_mode_allows_same_tier_repair_and_blocks_regression() -> None:
    hollow_4k = build_snapshot(
        TorrentAttrs(resolution="2160p", media_source="WEB-DL", release_group="HHWEB"),
        probed=True,
        probe_resolution="2160p",
        probe_subtitle_streams=[
            {"codec": "subrip", "language": "chi", "empty": True},
            {"codec": "subrip", "language": "eng"},
        ],
    )
    healthy_4k = build_snapshot(
        TorrentAttrs(resolution="2160p", media_source="WEB-DL", release_group="ADWeb"),
        probed=True,
        probe_resolution="2160p",
        probe_subtitle_streams=[{"codec": "subrip", "language": "chi", "title": "简体"}],
    )
    healthy_1080p = build_snapshot(
        TorrentAttrs(resolution="1080p", media_source="WEB-DL", release_group="ADWeb"),
        probed=True,
        probe_resolution="1080p",
        probe_subtitle_streams=[{"codec": "subrip", "language": "chi", "title": "简体"}],
    )

    assert provably_at_cutoff(hollow_4k, RULE_4K_WEBDL_ZH) is False
    assert provably_below_cutoff(hollow_4k, RULE_4K_WEBDL_ZH) is True
    assert provably_at_cutoff(healthy_4k, RULE_4K_WEBDL_ZH) is True
    assert provably_below_cutoff(healthy_4k, RULE_4K_WEBDL_ZH) is False

    # 同档 2160p WEB-DL 候选被接受用于修补空壳字幕，低档 1080p 候选仍被拒
    same_tier_verdict = compare_upgrade(
        _cand("101", "Show S06E01 2160p WEB-DL-ADWeb"), hollow_4k, RULE_4K_WEBDL_ZH
    )
    assert same_tier_verdict.accepted is True
    assert same_tier_verdict.current_label == "2160p WEB-DL · 缺可用字幕"

    downgrade_verdict = compare_upgrade(
        _cand("102", "Show S06E01 1080p WEB-DL-ADWeb", resolution="1080p"),
        hollow_4k,
        RULE_4K_WEBDL_ZH,
    )
    assert downgrade_verdict.accepted is False

    # 入库去重与核验：False -> True 放行；False -> False 视作未改善；True -> False 严禁倒退
    assert covered_by_existing([hollow_4k], healthy_4k, RULE_4K_WEBDL_ZH) is False
    assert covered_by_existing([hollow_4k], hollow_4k, RULE_4K_WEBDL_ZH) is True
    assert covered_by_existing([healthy_1080p], hollow_4k, RULE_4K_WEBDL_ZH) is True


def test_smart_mode_repairs_hollow_at_target_and_prefers_repack_or_other_group() -> None:
    hollow_4k = build_snapshot(
        TorrentAttrs(resolution="2160p", media_source="WEB-DL", release_group="HHWEB"),
        probed=True,
        probe_resolution="2160p",
        probe_subtitle_streams=[{"codec": "subrip", "language": "chi", "empty": True}],
        probe_audio_streams=[{"codec": "eac3", "language": "eng"}],
    )
    hollow_4k.resolution_verified = True
    hollow_4k.source_evidence = "consistent_declaration"

    healthy_4k = build_snapshot(
        TorrentAttrs(resolution="2160p", media_source="WEB-DL", release_group="ADWeb"),
        probed=True,
        probe_resolution="2160p",
        probe_subtitle_streams=[{"codec": "subrip", "language": "chi", "title": "简体"}],
        probe_audio_streams=[{"codec": "eac3", "language": "eng"}],
    )
    healthy_4k.resolution_verified = True
    healthy_4k.source_evidence = "consistent_declaration"

    healthy_1080p = build_snapshot(
        TorrentAttrs(resolution="1080p", media_source="WEB-DL", release_group="ADWeb"),
        probed=True,
        probe_resolution="1080p",
        probe_subtitle_streams=[{"codec": "subrip", "language": "chi", "title": "简体"}],
        probe_audio_streams=[{"codec": "eac3", "language": "eng"}],
    )

    assert verified_target_met(hollow_4k, SMART_EN_SHOW) is False
    assert verified_target_met(healthy_4k, SMART_EN_SHOW) is True
    assert provably_below_cutoff(hollow_4k, SMART_EN_SHOW) is True

    # 实测核验：修好字幕才算升级；同为空壳或从有字幕倒退为空壳一律拒绝
    assert is_upgrade(healthy_4k, hollow_4k, SMART_EN_SHOW) is True
    assert is_upgrade(hollow_4k, hollow_4k, SMART_EN_SHOW) is False
    assert is_upgrade(hollow_4k, healthy_1080p, SMART_EN_SHOW) is False

    # 智能选种：即使同压制组镜像做种更多，也优先选不同组或 REPACK
    same_group_mirror = _cand(
        "201", "Show S06E01 2160p WEB-DL-HHWEB", release_group="HHWEB", seeders=99
    )
    other_group = _cand(
        "202", "Show S06E01 2160p WEB-DL-ADWeb", release_group="ADWeb", seeders=15
    )
    decision = decide(
        SMART_EN_SHOW, [same_group_mirror, other_group], now=NOW, current=hollow_4k
    )
    assert decision.action == "download"
    assert decision.candidate_key == "mteam/202"

    repack = _cand(
        "203", "Show S06E01 REPACK 2160p WEB-DL-HHWEB", release_group="HHWEB", seeders=5
    )
    decision_repack = decide(
        SMART_EN_SHOW, [same_group_mirror, other_group, repack], now=NOW, current=hollow_4k
    )
    assert decision_repack.action == "download"
    assert decision_repack.candidate_key == "mteam/203"
