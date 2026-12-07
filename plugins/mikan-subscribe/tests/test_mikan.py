"""Mikan RSS / 搜番 HTML / 番剧页 HTML 解析与 TMDB 关联单元测试。"""

from __future__ import annotations

import pytest

from mikan_subscribe.mikan import (
    infer_season_from_title,
    parse_bangumi_html,
    parse_rss_ids,
    parse_rss_xml,
    parse_search_html,
    resolve_tmdb_metadata,
    strip_season_suffix,
)

SAMPLE_RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0">
  <channel>
    <title>Mikan Project - 葬送的芙莉莲</title>
    <item>
      <guid isPermaLink="false">[LoliHouse] 葬送的芙莉莲 - 01 [1080p][简日]</guid>
      <link>https://mikanani.me/Home/Episode/6d636cd870b6ebab4716ce71b386ec082bfef044</link>
      <title>[LoliHouse] 葬送的芙莉莲 - 01 [1080p][简日]</title>
      <torrent xmlns="https://mikanani.me/0.1/">
        <link>https://mikanani.me/Home/Episode/6d636cd870b6ebab4716ce71b386ec082bfef044</link>
        <contentLength>338165760</contentLength>
        <pubDate>2026-12-07T07:24:00</pubDate>
      </torrent>
      <enclosure type="application/x-bittorrent" length="338165760"
                 url="https://mikanani.me/Download/20261207/6d636cd870b6ebab4716ce71b386ec082bfef044.torrent" />
    </item>
  </channel>
</rss>"""

SAMPLE_SEARCH_HTML = """
<ul>
  <li>
    <a href="/Home/Bangumi/3141">
      <span data-src="/images/Bangumi/202310/frieren.jpg"></span>
      <div class="an-text" title="&#x846C;&#x9001;&#x7684;&#x8299;&#x8389;&#x83B2;">葬送的芙莉莲</div>
    </a>
  </li>
  <li>
    <a href="/Home/Bangumi/3821">
      <span data-src="/images/Bangumi/202601/frieren2.jpg"></span>
      <div class="an-text" title="葬送的芙莉莲 第二季">葬送的芙莉莲 第二季</div>
    </a>
  </li>
</ul>
"""

SAMPLE_BANGUMI_HTML = """
<div class="leftbar-container">
  <div class="bangumi-poster" style="background-image: url('/images/Bangumi/202610/59bf1ed6.jpg?width=400');"></div>
  <p class="bangumi-title">夜樱家的大作战 第二季 第2部分 <a href="/RSS/Bangumi?bangumiId=4101"></a></p>
  <a href="https://bgm.tv/subject/664389">Bangumi番组计划链接</a>
</div>
<div class="subgroup-text" id="370"><a href="/Home/PublishGroup/100">LoliHouse</a></div>
<div class="subgroup-text" id="583"><a href="/Home/PublishGroup/200">ANi</a></div>
"""


def test_parse_rss_xml_extracts_btih_magnet_and_ns_pubdate() -> None:
    items = parse_rss_xml(SAMPLE_RSS)
    assert len(items) == 1
    it = items[0]
    assert it.btih == "6d636cd870b6ebab4716ce71b386ec082bfef044"
    assert it.magnet == "magnet:?xt=urn:btih:6d636cd870b6ebab4716ce71b386ec082bfef044"
    assert it.pub_date == "2026-12-07T07:24:00"
    assert it.size_bytes == 338165760


def test_parse_rss_ids() -> None:
    assert parse_rss_ids("https://mikanani.me/RSS/Bangumi?bangumiId=4101&subgroupid=370") == ("4101", "370")
    assert parse_rss_ids("https://mikanime.tv/RSS/Bangumi?bangumiId=3141") == ("3141", "")


def test_parse_search_and_bangumi_html() -> None:
    cards = parse_search_html(SAMPLE_SEARCH_HTML, "mikanani.me")
    assert len(cards) == 2
    assert cards[0]["mikan_bangumi_id"] == "3141"
    assert cards[0]["title"] == "葬送的芙莉莲"
    assert cards[0]["poster_url"] == "https://mikanani.me/images/Bangumi/202310/frieren.jpg"

    detail = parse_bangumi_html(SAMPLE_BANGUMI_HTML, "4101", "mikanani.me")
    assert detail["title"] == "夜樱家的大作战 第二季 第2部分"
    assert detail["bgm_id"] == 664389
    assert detail["poster_url"] == "https://mikanani.me/images/Bangumi/202610/59bf1ed6.jpg"
    assert [sg["subgroup_id"] for sg in detail["subgroups"]] == ["370", "583"]


def test_season_inference_and_strip() -> None:
    assert infer_season_from_title("葬送的芙莉莲 第二季") == 2
    assert infer_season_from_title("某番剧 第3期") == 3
    assert infer_season_from_title("Show Season 4") == 4
    assert infer_season_from_title("葬送的芙莉莲") == 1
    assert strip_season_suffix("夜樱家的大作战 第二季 第2部分") == "夜樱家的大作战"


@pytest.mark.asyncio
async def test_resolve_tmdb_via_host_ops() -> None:
    class FakeOps:
        async def call(self, op_id: str, params: dict):
            if op_id == "search.titles":
                return {
                    "titles": [
                        {
                            "title_ref": "tmdb:tv:227004",
                            "provider": "tmdb",
                            "external_id": "227004",
                            "media_type": "tv",
                            "title": "夜樱家的大作战",
                            "original_title": "夜桜さんちの大作戦",
                            "release_year": 2024,
                            "poster_url": "https://image.tmdb.org/t/p/w500/thumb.jpg",
                        }
                    ]
                }
            if op_id == "discover.get-title-details":
                return {
                    "title": {"title": "夜樱家的大作战", "release_year": 2024},
                    "metadata": {"chinese_title": "夜樱家的大作战"},
                    "posters": [{"full_url": "https://image.tmdb.org/t/p/original/full.jpg"}],
                }
            raise AssertionError(op_id)

    res = await resolve_tmdb_metadata(
        FakeOps(),
        mikan_title="夜樱家的大作战 第二季 第2部分",
        bgm_info={"name_cn": "夜樱家的大作战 第二季 第2部分", "name": "夜桜さんちの大作戦 第2期", "year": 2026},
    )
    assert res["matched"] is True
    assert res["tmdb_id"] == 227004
    assert res["title"] == "夜樱家的大作战"
    assert res["year"] == 2024
    assert res["season"] == 2
    assert res["poster_url"] == "https://image.tmdb.org/t/p/original/full.jpg"
