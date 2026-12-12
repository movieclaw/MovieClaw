from unittest.mock import AsyncMock

import pytest

from movieclaw_api.services.subscription.file_selection import (
    UnsatisfiableSelection,
    plan_strict_file_selection,
)
from movieclaw_api.services.torrent_submit import apply_strict_file_selection
from movieclaw_downloader.models import SubmitResult, TorrentFile, TorrentStatus

FILES = [f"Cold.Hunt.S01/Cold.Hunt.S01E{i:02}.2160p.WEB-DL-UBWEB.mkv" for i in range(1, 19)]
NEEDED = {(1, 16), (1, 17), (1, 18)}


def test_only_last_three_and_no_archive_or_extra_files():
    plan = plan_strict_file_selection(
        FILES + ["Complete.zip", "poster.jpg"], NEEDED, known_seasons=[1]
    )
    assert plan.keep_indices == [15, 16, 17]
    assert len(plan.skip_indices) == 17


def test_strict_selection_maps_first_season_absolute_episode():
    from movieclaw_matcher.seasons import EpisodeRange, SeasonMapping

    mapping = SeasonMapping(
        episode_ranges=(EpisodeRange(1, 1, 2), EpisodeRange(3, 5, 6))
    )
    plan = plan_strict_file_selection(
        ["Absolute.Show.S01E05.mkv"],
        {(3, 5)},
        known_seasons=[1, 3],
        season_mapping=mapping,
    )
    assert plan.keep_indices == [0]


def test_strict_selection_rejects_duplicate_after_episode_normalization():
    from movieclaw_matcher.seasons import EpisodeRange, SeasonMapping

    mapping = SeasonMapping(
        episode_ranges=(EpisodeRange(1, 1, 61), EpisodeRange(21, 892, 1088))
    )
    with pytest.raises(UnsatisfiableSelection):
        plan_strict_file_selection(
            ["One.Piece.S21E01.mkv", "One.Piece.S21E892.mkv"],
            {(21, 892)},
            known_seasons=[1, 21],
            season_mapping=mapping,
        )


@pytest.mark.parametrize(
    "files",
    [
        ["Complete.zip"],
        FILES[:-1],
        ["S01E16-E18.mkv"],
        FILES + [FILES[-1]],
    ],
)
def test_ambiguous_or_incomplete_files_fail_closed(files):
    with pytest.raises(ValueError):
        plan_strict_file_selection(files, NEEDED, known_seasons=[1])


@pytest.mark.parametrize("failure", [None, "write", "readback", "resume", "foreign"])
async def test_strict_selection_verifies_before_resume_and_retry_is_same_task(failure):
    state = TorrentStatus(
        info_hash="a" * 40,
        name="Cold Hunt",
        progress=0,
        completed=False,
        save_path="/downloads",
        state="paused",
        tags=["owner"],
        files=[TorrentFile(index=i * 2, path=f, size_bytes=100) for i, f in enumerate(FILES)],
    )
    if failure == "foreign":
        state.tags = ["other"]
    downloader = AsyncMock()
    downloader.get_torrent.side_effect = lambda *a, **kw: state.model_copy(deep=True)

    async def select(_hash, indices):
        assert _hash == state.info_hash
        assert indices == [30, 32, 34]  # 下载器真实索引，不假定列表位置。
        if failure == "write":
            raise RuntimeError("write failed")
        if failure != "readback":
            for f in state.files:
                f.selected = f.index in indices

    downloader.set_file_selection.side_effect = select
    if failure == "resume":
        downloader.resume.side_effect = RuntimeError("resume failed")
    result = SubmitResult(info_hash=state.info_hash, already_exists=True)
    if failure:
        with pytest.raises((ValueError, RuntimeError)):
            await apply_strict_file_selection(
                downloader, result, NEEDED, known_seasons=[1], owner="owner"
            )
        if failure != "resume":
            downloader.resume.assert_not_called()
        if failure == "foreign":
            downloader.set_file_selection.assert_not_called()
    else:
        for _ in range(2):
            result = await apply_strict_file_selection(
                downloader, result, NEEDED, known_seasons=[1], owner="owner"
            )
            assert result.skipped_file_count == 15 and not result.already_exists
        assert downloader.set_file_selection.await_count == 1
        downloader.submit.assert_not_called()


async def test_scope_cancelled_before_resume_stays_paused():
    state = TorrentStatus(
        info_hash="a" * 40,
        name="Cold Hunt",
        progress=0,
        completed=False,
        save_path="/downloads",
        state="paused",
        tags=["owner"],
        files=[TorrentFile(path=f, size_bytes=100, selected=i >= 15) for i, f in enumerate(FILES)],
    )
    downloader = AsyncMock()
    downloader.get_torrent.return_value = state
    check = AsyncMock(side_effect=ValueError("subscription paused"))
    with pytest.raises(ValueError, match="subscription paused"):
        await apply_strict_file_selection(
            downloader,
            SubmitResult(info_hash=state.info_hash),
            NEEDED,
            known_seasons=[1],
            owner="owner",
            before_resume=check,
        )
    downloader.resume.assert_not_called()


@pytest.mark.parametrize(
    "name", ["S01E16-E18.mkv", "1x16-18.mkv", "S01E16.S01E18.mkv", "EP16-EP18.mkv"]
)
def test_combined_episode_file_is_never_selected(name):
    with pytest.raises(ValueError):
        plan_strict_file_selection([name], {(1, 16)}, known_seasons=[1])


def test_explicit_filename_release_separator_and_unknown_season():
    assert plan_strict_file_selection(["S01E16-UBWEB.mkv"], {(1, 16)}).keep_indices == [0]
    with pytest.raises(ValueError):
        plan_strict_file_selection(["EP16.mkv"], {(1, 16)}, known_seasons=[1, 2])


@pytest.mark.parametrize("resolution", ["1080p", "2160p"])
def test_resolution_suffix_is_not_mistaken_for_a_second_episode(resolution: str) -> None:
    plan = plan_strict_file_selection(
        [f"One.Piece.S21E01-{resolution}.mkv"],
        {(21, 1)},
        known_seasons=[1, 21],
    )
    assert plan.keep_indices == [0]


# NAS 现场（智能投递 #219）：13 集纪录片订阅被投到全 8 集的同名剧整季包
STAIRCASE = [
    "The.Staircase.S01.2160p.Max.WEB-DL.DDP.5.1.Atmos.DoVi.HDR.H.265-CHDWEB/"
    f"The.Staircase.S01E{n:02}.{title}.2160p.Max.WEB-DL.DDP.5.1.Atmos.DoVi.HDR.H.265-CHDWEB.mkv"
    for n, title in enumerate(
        [
            "911",
            "Chiroptera",
            "The.Great.Dissembler",
            "Common.Sense",
            "The.Beating.Heart",
            "Red.in.Tooth.and.Claw",
            "Seek.and.Ye.Shall",
            "Zlaticka.pro.kazdeho",
        ],
        start=1,
    )
]


def test_missing_episodes_are_a_definite_verdict_naming_the_units():
    with pytest.raises(UnsatisfiableSelection) as exc:
        plan_strict_file_selection(STAIRCASE, {(1, n) for n in range(1, 14)}, known_seasons=[1])
    assert exc.value.units == {(1, n) for n in range(9, 14)}
    assert "S01E09" in str(exc.value) and "S01E13" in str(exc.value)
    plan = plan_strict_file_selection(STAIRCASE, {(1, n) for n in range(1, 9)}, known_seasons=[1])
    assert plan.keep_indices == list(range(8))


def test_unclear_files_are_skipped_not_fatal_when_needed_units_are_all_present():
    """#996：认不出的文件只是不选，不连累整颗候选；需要的集仍须一一落在确定文件上。"""
    files = FILES + ["unknown.mkv", "Cold.Hunt.S01E01-E02.mkv", "Cold.Hunt.S01E00.mkv"]
    plan = plan_strict_file_selection(files, NEEDED, known_seasons=[1])
    assert plan.keep_indices == [15, 16, 17]
    assert {18, 19, 20} <= set(plan.skip_indices)
    with pytest.raises(UnsatisfiableSelection) as exc:
        plan_strict_file_selection(FILES[:-1] + ["unknown.mkv"], NEEDED, known_seasons=[1])
    assert exc.value.units == {(1, 18)}
    assert "1 个视频文件无法确定季集" in str(exc.value) and "unknown.mkv" in str(exc.value)


@pytest.mark.parametrize(
    "path,unit",
    [
        ("海绵宝宝 国语 12季/海绵宝宝第10季 第3集_3840x2160_H265_23.20_886.39MB.mp4", (10, 3)),
        ("海绵宝宝/海绵宝宝 - 第01季 第01集 国英双语 1080p.mkv", (1, 1)),
        ("海绵宝宝/海绵宝宝.第十季.第三集.mkv", (10, 3)),
        ("海绵宝宝/海绵宝宝 第1季第01集.mkv", (1, 1)),
        ("海绵宝宝/海绵宝宝 第一季 第一集.mkv", (1, 1)),
        ("海绵宝宝/第1季/海绵宝宝 第01集.mkv", (1, 1)),
        ("海绵宝宝/第1季/海绵宝宝 第01话.mkv", (1, 1)),
    ],
)
def test_chinese_season_episode_names_are_selectable(path, unit):
    """#996 验收表：中文「第N季 第N集」与季目录下的「第N集/话」。多季合辑不借单季台账猜季。"""
    other = "海绵宝宝/海绵宝宝 第2季 第5集.mkv"
    plan = plan_strict_file_selection([other, path], {unit}, known_seasons=[1, 2, 10])
    assert plan.keep_indices == [1]


@pytest.mark.parametrize(
    "name", ["海绵宝宝 第1季 第01-02集.mkv", "海绵宝宝 第1季 第01集-第02集.mkv", "第38集团军.mkv"]
)
def test_chinese_ranges_are_never_selected(name):
    with pytest.raises(UnsatisfiableSelection):
        plan_strict_file_selection([name], {(1, 1)}, known_seasons=[1])


def test_site_season_pilot_is_never_selected_as_a_regular_episode():
    """PR #1176 评审第 4 点：站点 S02E00（特辑）不能被翻译成 (1, 12) 选中下载。

    严格文件选择先翻译季号再判零集号：E00 若先被平移，就绕过了"集号为 0
    不选"的既有规则，特辑被当成正片 E12 下载、入库。
    """
    from movieclaw_matcher.seasons import SeasonBlock, SeasonMapping

    mapping = SeasonMapping(blocks=(SeasonBlock(site_season=2, season=1, start=13, end=25),))
    files = ["Solo.Leveling.S02/Solo.Leveling.S02E00.Special.mkv"] + [
        f"Solo.Leveling.S02/Solo.Leveling.S02E{n:02}.mkv" for n in range(1, 14)
    ]
    plan = plan_strict_file_selection(
        files, {(1, 13), (1, 14)}, known_seasons=[1], season_mapping=mapping
    )
    assert plan.keep_indices == [1, 2]
    # 订阅确实在等 E12 时，特辑也不能顶替它：E12 在这个包里不存在
    with pytest.raises(UnsatisfiableSelection):
        plan_strict_file_selection(files, {(1, 12)}, known_seasons=[1], season_mapping=mapping)


def test_subtitles_of_needed_units_follow_their_episodes():
    """#996 后续（NAS 现场「信号 S01」）：严格选择原先只认正片，整包外挂
    字幕被一并跳过，下载回来的正片没有字幕可切。命中所需单元的外挂字幕
    现在跟随正片一起保留；其他集的照旧不选。"""
    files = FILES + [
        "Cold.Hunt.S01/Cold.Hunt.S01E01.chs.srt",
        "Cold.Hunt.S01/Cold.Hunt.S01E16.chs.srt",
        "Cold.Hunt.S01/Cold.Hunt.S01E18.zh.ass",
    ]
    plan = plan_strict_file_selection(files, NEEDED, known_seasons=[1])
    assert plan.keep_indices == [15, 16, 17, 19, 20]


def test_multiple_language_subtitles_of_one_unit_are_all_kept():
    """同集多份语言字幕都保留：字幕不参与 found/重复集裁决，不会被当成重复正片。"""
    files = FILES + [
        "Cold.Hunt.S01/Cold.Hunt.S01E16.chs.srt",
        "Cold.Hunt.S01/Cold.Hunt.S01E16.eng.srt",
    ]
    plan = plan_strict_file_selection(files, NEEDED, known_seasons=[1])
    assert plan.keep_indices == [15, 16, 17, 18, 19]


def test_subtitle_cannot_stand_in_for_missing_episode():
    """字幕替代不了正片：正片缺失仍判不可满足，且字幕不计入「不确定文件」。"""
    files = FILES[:-1] + ["Cold.Hunt.S01/Cold.Hunt.S01E18.chs.srt"]
    with pytest.raises(UnsatisfiableSelection) as exc:
        plan_strict_file_selection(files, NEEDED, known_seasons=[1])
    assert exc.value.units == {(1, 18)}
    assert "无法确定季集" not in str(exc.value)


def test_unrelated_or_unparseable_subtitles_are_skipped_not_fatal():
    """认不出季集/合并集的字幕只是不选，不连累整颗候选。"""
    files = FILES + [
        "Cold.Hunt.S01/subtitle.srt",
        "Cold.Hunt.S01/Cold.Hunt.S01E01-E02.chs.srt",
    ]
    plan = plan_strict_file_selection(files, NEEDED, known_seasons=[1])
    assert plan.keep_indices == [15, 16, 17]
