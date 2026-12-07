from unittest.mock import AsyncMock
from xml.etree.ElementTree import fromstring

import pytest

from pan_deliver.media_library import (
    build_nfo,
    flatten_offline_folder,
    is_episode,
    is_structural_dir,
)
from pan_deliver.note import DeliveryNote
from pan_deliver.pan115 import Pan115Client, Pan115Entry, Pan115Error


@pytest.mark.parametrize("title", [
    "庆余年 (2019)",
    "庆余年 第二季 2024",
    "S01E03 剧名",
    "The Bear 2022",
    "Frozen-2019",
    "第1集 试看",
])
def test_display_title_is_preserved(title):
    note = DeliveryNote(
        link="magnet:?xt=urn:btih:" + "a" * 40, title=title, directory_name="庆余年 (2019)",
    )
    assert note.directory_name == "庆余年 (2019)"
    assert fromstring(build_nfo(note)).findtext("title") == title


async def test_flatten_moves_only_video_and_related_sidecars(caplog):
    wrapper_name = "电影下载目录"
    pan = AsyncMock(spec=Pan115Client)
    wrapper = Pan115Entry(wrapper_name, True, "31")
    selected = [
        Pan115Entry("电影.mkv", False, "32"),
        Pan115Entry("电影.nfo", False, "33"),
        Pan115Entry("poster.jpg", False, "34"),
        Pan115Entry("电影.zh.srt", False, "35"),
    ]
    remaining = [Pan115Entry("readme.txt", False, "36"), Pan115Entry("extras", True, "37")]
    pan.list_dir.side_effect = [[wrapper, *selected], remaining]
    with caplog.at_level("INFO"):
        await flatten_offline_folder(
            pan, "20", {"20": [wrapper], "31": selected + remaining, "37": []},
        )
    pan.move_files.assert_awaited_once_with(["32", "33", "34", "35"], "20")
    pan.recycle_files.assert_not_awaited()
    assert "仍有内容" in caplog.text


@pytest.mark.parametrize("folder_name", [
    "Season 01", "Season 2", "S01", "CD1", "CD01", "Disc 1", "Disk 2", "Part 1",
    "第1季", "第一季", "Extras", "Sample", "BDMV", "花絮", "字幕",
])
async def test_flatten_keeps_structural_folders(folder_name):
    pan = AsyncMock(spec=Pan115Client)
    tree = {
        "20": [Pan115Entry(folder_name, True, "31")],
        "31": [Pan115Entry("剧名.S01E01.mkv", False, "32")],
    }
    await flatten_offline_folder(pan, "20", tree)
    pan.move_files.assert_not_awaited()
    assert is_structural_dir(folder_name)


async def test_flatten_keeps_season_pack_with_multiple_episodes():
    pan = AsyncMock(spec=Pan115Client)
    tree = {
        "20": [Pan115Entry("Show.S01.1080p", True, "31")],
        "31": [
            Pan115Entry("Show.S01E01.mkv", False, "32"),
            Pan115Entry("Show.S01E02.mkv", False, "33"),
            Pan115Entry("Show.S01E01.zh.srt", False, "34"),
            Pan115Entry("poster.jpg", False, "35"),
        ],
    }
    await flatten_offline_folder(pan, "20", tree)
    pan.move_files.assert_not_awaited()


async def test_flatten_still_lifts_single_movie_from_chinese_wrapper():
    pan = AsyncMock(spec=Pan115Client)
    wrapper = Pan115Entry("剧名 (2024) 1080p BluRay", True, "31")
    movie = Pan115Entry("剧名.2024.1080p.mkv", False, "32")
    nfo = Pan115Entry("剧名.2024.1080p.nfo", False, "33")
    pan.list_dir.side_effect = [[movie, nfo], []]
    tree = {"20": [wrapper], "31": [movie, nfo]}
    await flatten_offline_folder(pan, "20", tree)
    pan.move_files.assert_awaited_once_with(["32", "33"], "20")
    pan.recycle_files.assert_awaited_once_with(["31"])


async def test_flatten_keeps_movie_wrapper_with_sample():
    pan = AsyncMock(spec=Pan115Client)
    tree = {
        "20": [Pan115Entry("Movie.2024.1080p", True, "31")],
        "31": [
            Pan115Entry("Movie.2024.1080p.mkv", False, "32"),
            Pan115Entry("sample.mkv", False, "33"),
        ],
    }
    await flatten_offline_folder(pan, "20", tree)
    pan.move_files.assert_not_awaited()


async def test_episode_detection():
    assert is_episode("Show.S01E01.mkv")
    assert is_episode("剧名.S01.E03.1080p.mkv")
    assert is_episode("剧名 第03集.mkv")
    assert is_episode("Show.S01E01E02.mkv")
    assert is_episode("Show.1x03.mkv")
    assert not is_episode("Show.2024.1920x1080.mkv")
    assert not is_episode("Show.2024.1080p.mkv")
    assert not is_episode("电影.mkv")


def test_tvshow_nfo_root():
    note = DeliveryNote(
        link="magnet:?xt=urn:btih:" + "a" * 40, title="庆余年 (2019)", year=2019,
        directory_name="庆余年 (2019)",
    )
    root = fromstring(build_nfo(note, series=True))
    assert root.tag == "tvshow"
    assert root.findtext("title") == "庆余年 (2019)"
    assert root.findtext("year") == "2019"
    assert fromstring(build_nfo(note)).tag == "movie"


@pytest.mark.parametrize("extension", ["mkv", "mp4"])
async def test_same_name_single_file_torrent_keeps_its_wrapper(extension):
    pan = AsyncMock(spec=Pan115Client)
    name = f"还魂.S01E01.{extension}"
    wrapper = Pan115Entry(name, True, "31")
    tree = {
        "20": [wrapper],
        "31": [Pan115Entry(name, False, "32"), Pan115Entry("readme.txt", False, "33")],
    }
    await flatten_offline_folder(pan, "20", tree)
    pan.move_files.assert_not_awaited()
    pan.recycle_files.assert_not_awaited()


@pytest.mark.parametrize("conflict", ["outer", "inner", "folder", "cycle", "file_id"])
async def test_flatten_rejects_real_collisions(conflict):
    pan = AsyncMock(spec=Pan115Client)
    wrapper = Pan115Entry("Drama.mkv", True, "31")
    tree = {"20": [wrapper], "31": [Pan115Entry("Drama.mkv", False, "32")]}
    if conflict == "outer":
        tree["20"].append(Pan115Entry("DRAMA.MKV", False, "33"))
    elif conflict == "inner":
        tree["31"].append(Pan115Entry("DRAMA.MKV", False, "33"))
    elif conflict == "folder":
        tree["31"].append(Pan115Entry("Drama.mkv", True, "33"))
    else:
        tree["31"].append(Pan115Entry("nested", conflict == "cycle", "20"))
    with pytest.raises(Pan115Error):
        await flatten_offline_folder(pan, "20", tree)
    pan.move_files.assert_not_awaited()
    pan.recycle_files.assert_not_awaited()


async def test_flatten_keeps_unknown_deep_structure():
    pan = AsyncMock(spec=Pan115Client)
    tree = {
        "20": [Pan115Entry("包装", True, "31")],
        "31": [Pan115Entry("正片.mkv", False, "32"), Pan115Entry("独立内容", True, "33")],
        "33": [Pan115Entry("另一部.mkv", False, "34")],
    }
    await flatten_offline_folder(pan, "20", tree)
    pan.move_files.assert_not_awaited()
