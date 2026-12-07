"""Mikan RSS / 搜番 HTML / 番剧页 HTML 解析、BGM 降级、RSS 重试与主站自动回退测试。"""

from __future__ import annotations

import httpx
import pytest

import mikan_subscribe.mikan as mikan_mod
from mikan_subscribe.config import Settings
from mikan_subscribe.mikan import (
    BGM_CONNECT_TIMEOUT_SECONDS,
    BGM_TIMEOUT_SECONDS,
    clean_cn_dub_suffix,
    extract_titles_from_rss,
    fallback_mikan_url,
    fetch_bangumi_subject,
    fetch_rss,
    infer_season_from_title,
    parse_bangumi_html,
    parse_rss_ids,
    parse_rss_xml,
    parse_search_html,
    resolve_tmdb_metadata,
    search_mikan,
    strip_season_suffix,
)

SAMPLE_RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0">
  <channel>
    <title>Mikan Project - 葬送的芙莉莲</title>
    <item>
      <guid isPermaLink="false">[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - 01 [1080p][简日]</guid>
      <link>https://mikanani.me/Home/Episode/6d636cd870b6ebab4716ce71b386ec082bfef044</link>
      <title>[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - 01 [1080p][简日]</title>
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


def test_default_settings_use_mikanime_mirror_and_configurable_bgm() -> None:
    cfg = Settings()
    assert cfg.mikan_domain == "mikanime.tv"
    assert cfg.bgm_api_base == "https://api.bgm.tv"
    # 主站枚举依然保留
    assert Settings(mikan_domain="mikanani.me").mikan_domain == "mikanani.me"


def test_parse_rss_xml_extracts_btih_magnet_and_ns_pubdate() -> None:
    items = parse_rss_xml(SAMPLE_RSS)
    assert len(items) == 1
    it = items[0]
    assert it.btih == "6d636cd870b6ebab4716ce71b386ec082bfef044"
    assert it.magnet == "magnet:?xt=urn:btih:6d636cd870b6ebab4716ce71b386ec082bfef044"
    assert it.pub_date == "2026-12-07T07:24:00"
    assert it.size_bytes == 338165760


def test_parse_rss_ids_and_mirror_fallback_url() -> None:
    assert parse_rss_ids("https://mikanani.me/RSS/Bangumi?bangumiId=4101&subgroupid=370") == ("4101", "370")
    assert parse_rss_ids("https://mikanime.tv/RSS/Bangumi?bangumiId=3141") == ("3141", "")
    assert (
        fallback_mikan_url("https://mikanani.me/RSS/Bangumi?bangumiId=4126&subgroupid=534")
        == "https://mikanime.tv/RSS/Bangumi?bangumiId=4126&subgroupid=534"
    )
    assert fallback_mikan_url("https://mikanime.tv/RSS/Classic") is None


def test_parse_search_and_bangumi_html() -> None:
    cards = parse_search_html(SAMPLE_SEARCH_HTML, "mikanime.tv")
    assert len(cards) == 2
    assert cards[0]["mikan_bangumi_id"] == "3141"
    assert cards[0]["title"] == "葬送的芙莉莲"
    assert cards[0]["poster_url"] == "https://mikanime.tv/images/Bangumi/202310/frieren.jpg"

    detail = parse_bangumi_html(SAMPLE_BANGUMI_HTML, "4101", "mikanime.tv")
    assert detail["title"] == "夜樱家的大作战 第二季 第2部分"
    assert detail["bgm_id"] == 664389
    assert detail["poster_url"] == "https://mikanime.tv/images/Bangumi/202610/59bf1ed6.jpg"
    assert [sg["subgroup_id"] for sg in detail["subgroups"]] == ["370", "583"]


def test_season_inference_and_rss_title_extraction() -> None:
    assert infer_season_from_title("葬送的芙莉莲 第二季") == 2
    assert infer_season_from_title("某番剧 第3期") == 3
    assert infer_season_from_title("Show Season 4") == 4
    assert infer_season_from_title("葬送的芙莉莲") == 1
    assert strip_season_suffix("夜樱家的大作战 第二季 第2部分") == "夜樱家的大作战"

    items = parse_rss_xml(SAMPLE_RSS)
    extracted = extract_titles_from_rss(items)
    assert "葬送的芙莉莲" in extracted
    assert "Sousou no Frieren" in extracted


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
    assert res["needs_confirm"] is False
    assert res["bgm_fallback"] is False
    assert res["tmdb_id"] == 227004
    assert res["title"] == "夜樱家的大作战"
    assert res["year"] == 2024
    assert res["season"] == 2
    assert res["poster_url"] == "https://image.tmdb.org/t/p/original/full.jpg"


@pytest.mark.asyncio
async def test_bgm_timeout_empty_base_and_custom_base() -> None:
    calls: list[tuple[str, dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((str(req.url), dict(req.extensions.get("timeout") or {})))
        if "api.bgm.tv" in str(req.url):
            raise httpx.ConnectTimeout("DNS poisoned")
        return httpx.Response(
            200,
            json={"name": "葬送のフリーレン", "name_cn": "葬送的芙莉莲", "date": "2023-09-29", "total_episodes": 28},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
        # 1. api_base 留空直接跳过，不发任何请求
        assert await fetch_bangumi_subject(client, 400602, api_base="") is None
        assert calls == []

        # 2. api.bgm.tv 超时时快速降级返回 None，且使用 8s/5s 短超时
        assert await fetch_bangumi_subject(client, 400602, api_base="https://api.bgm.tv") is None
        assert len(calls) == 1
        assert calls[0][1].get("read") == BGM_TIMEOUT_SECONDS
        assert calls[0][1].get("connect") == BGM_CONNECT_TIMEOUT_SECONDS

        # 3. 自定义反代地址可正常返回
        res = await fetch_bangumi_subject(client, 400602, api_base="https://bgm-mirror.example.com/")
        assert res is not None and res["name_cn"] == "葬送的芙莉莲" and res["year"] == 2023


@pytest.mark.asyncio
async def test_bgm_unreachable_falls_back_to_rss_titles_and_marks_needs_confirm() -> None:
    seen_queries: list[str] = []

    class OpsMatchRomaji:
        async def call(self, op_id: str, params: dict):
            if op_id == "search.titles":
                q = params["query"]
                seen_queries.append(q)
                if q == "Sousou no Frieren":
                    return {
                        "titles": [
                            {
                                "title_ref": "tmdb:tv:209867",
                                "provider": "tmdb",
                                "external_id": "209867",
                                "media_type": "tv",
                                "title": "葬送的芙莉莲",
                                "original_title": "葬送のフリーレン",
                                "release_year": 2023,
                                "poster_url": "https://image.tmdb.org/t/p/w500/p.jpg",
                            }
                        ]
                    }
                return {"titles": []}
            if op_id == "discover.get-title-details":
                return {"title": {"title": "葬送的芙莉莲", "release_year": 2023}, "metadata": {}, "posters": []}
            raise AssertionError(op_id)

    rss_titles = extract_titles_from_rss(parse_rss_xml(SAMPLE_RSS))
    matched = await resolve_tmdb_metadata(OpsMatchRomaji(), mikan_title="", bgm_info=None, rss_titles=rss_titles)
    assert matched["matched"] is True
    assert matched["needs_confirm"] is False
    assert matched["bgm_fallback"] is True
    assert matched["tmdb_id"] == 209867
    assert "Sousou no Frieren" in seen_queries

    # 宿主 TMDB 也查无结果时：不抛错，标 needs_confirm=True 交由用户确认
    class OpsEmpty:
        async def call(self, op_id: str, params: dict):
            return {"titles": []}

    unmatched = await resolve_tmdb_metadata(OpsEmpty(), mikan_title="冷门新番", bgm_info=None, rss_titles=["Cold Anime"])
    assert unmatched["matched"] is False
    assert unmatched["needs_confirm"] is True
    assert unmatched["bgm_fallback"] is True
    assert unmatched["tmdb_id"] is None
    assert unmatched["title"] == "冷门新番"


@pytest.mark.asyncio
async def test_fetch_rss_retries_once_on_transfer_drop_and_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mikan_mod, "RSS_RETRY_DELAY_SECONDS", 0)

    # 场景 1：镜像第 1 次传输中断，第 2 次成功
    attempts = 0

    def flaky_handler(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("stream paused")
        return httpx.Response(200, text=SAMPLE_RSS, headers={"ETag": '"ok"'})

    async with httpx.AsyncClient(transport=httpx.MockTransport(flaky_handler), trust_env=False) as client:
        items, etag, _, not_mod = await fetch_rss(client, "https://mikanime.tv/RSS/Bangumi?bangumiId=3141")
        assert not_mod is False and etag == '"ok"'
        assert items is not None and len(items) == 1
        assert attempts == 2

    # 场景 2：持续中断时最多试 2 次（重试 1 次即停，绝不无限重试）
    fail_attempts = 0

    def always_fail(req: httpx.Request) -> httpx.Response:
        nonlocal fail_attempts
        fail_attempts += 1
        raise httpx.RemoteProtocolError("incomplete chunked read")

    async with httpx.AsyncClient(transport=httpx.MockTransport(always_fail), trust_env=False) as client:
        with pytest.raises(httpx.RemoteProtocolError):
            await fetch_rss(client, "https://mikanime.tv/RSS/Bangumi?bangumiId=3141")
        assert fail_attempts == 2


@pytest.mark.asyncio
async def test_primary_mikan_domain_auto_falls_back_to_mirror(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mikan_mod, "RSS_RETRY_DELAY_SECONDS", 0)
    requested_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        requested_urls.append(url)
        if "mikanani.me" in url:
            raise httpx.ConnectTimeout("DNS poisoned mikanani.me")
        if "/RSS/" in url:
            return httpx.Response(200, text=SAMPLE_RSS)
        return httpx.Response(200, text=SAMPLE_SEARCH_HTML)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
        items, _, _, _ = await fetch_rss(client, "https://mikanani.me/RSS/Bangumi?bangumiId=4126&subgroupid=534")
        assert items is not None and len(items) == 1
        assert requested_urls == [
            "https://mikanani.me/RSS/Bangumi?bangumiId=4126&subgroupid=534",
            "https://mikanime.tv/RSS/Bangumi?bangumiId=4126&subgroupid=534",
        ]

        requested_urls.clear()
        cards = await search_mikan(client, "葬送", "mikanani.me")
        assert len(cards) == 2
        assert cards[0]["rss_url"].startswith("https://mikanime.tv/")
        assert requested_urls[0].startswith("https://mikanani.me/")
        assert requested_urls[1].startswith("https://mikanime.tv/")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("凡人修仙传 国语版", "凡人修仙传"),
        ("凡人修仙传（国语）", "凡人修仙传"),
        ("灵笼 [中配]", "灵笼"),
        ("吞噬星空 中配版", "吞噬星空"),
        ("牧神记【国语版】", "牧神记"),
        ("斗破苍穹 - 普通话", "斗破苍穹"),
        ("时光代理人", "时光代理人"),
    ],
)
def test_clean_cn_dub_suffix(raw: str, expected: str) -> None:
    assert clean_cn_dub_suffix(raw) == expected


@pytest.mark.asyncio
async def test_resolve_tmdb_cleans_cn_dub_suffix_for_cn_category() -> None:
    queries: list[str] = []

    class FakeOps:
        async def call(self, op_id: str, params: dict):
            if op_id == "search.titles":
                queries.append(params["query"])
                if params["query"] == "凡人修仙传":
                    return {
                        "titles": [
                            {
                                "title_ref": "tmdb:tv:107089",
                                "provider": "tmdb",
                                "external_id": "107089",
                                "media_type": "tv",
                                "title": "凡人修仙传",
                                "original_title": "凡人修仙传",
                                "release_year": 2020,
                                "poster_url": "https://image.tmdb.org/t/p/w500/fr.jpg",
                            }
                        ]
                    }
                return {"titles": []}
            if op_id == "discover.get-title-details":
                return {"title": {"title": "凡人修仙传", "release_year": 2020}, "metadata": {}, "posters": []}
            raise AssertionError(op_id)

    res = await resolve_tmdb_metadata(
        FakeOps(),
        mikan_title="凡人修仙传 第三季（国语版）",
        bgm_info=None,
        category="cn",
    )
    assert res["matched"] is True
    assert res["tmdb_id"] == 107089
    assert res["season"] == 3
    assert queries == ["凡人修仙传"]
