"""Mikan RSS / 搜番 / 番剧详情解析，以及 Bangumi.tv（可降级）+ 宿主 TMDB 元数据关联。"""

from __future__ import annotations

import asyncio
import html
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, quote, urljoin, urlparse, urlunparse

import httpx

from .models import RssItem

logger = logging.getLogger(__name__)

MIKAN_NS = "{https://mikanani.me/0.1/}"
MIKAN_PRIMARY_HOST = "mikanani.me"
MIKAN_MIRROR_HOST = "mikanime.tv"

RSS_TIMEOUT_SECONDS = 60.0
RSS_CONNECT_TIMEOUT_SECONDS = 10.0
RSS_RETRY_DELAY_SECONDS = 1.5
BGM_TIMEOUT_SECONDS = 8.0
BGM_CONNECT_TIMEOUT_SECONDS = 5.0

BTIH_RE = re.compile(r"([0-9a-fA-F]{40})")
BGM_SUBJECT_RE = re.compile(r"https?://(?:bgm\.tv|bangumi\.tv)/subject/(\d+)")
POSTER_RE = re.compile(r"(/images/Bangumi/[^\"'()\s?]+)")
SEASON_CN_MAP = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

USER_AGENT = "MovieClaw-MikanSubscribe/0.1 (+https://github.com/movieclaw)"

# 从 RSS 条目标题抽番名用的正则：剥离字幕组、新番标签、集号及后续规格
_RSS_LEADING_GROUP = re.compile(r"^\s*(?:【[^】]+】|\[[^\]]+\])\s*")
_RSS_NEW_SEASON_TAG = re.compile(r"★[^★]{1,20}★")
_RSS_TRAILING_SPEC = re.compile(
    r"(?:\s[-－—]\s*\d{1,4}(?:v\d)?\b|\s*[\[\(【]\s*\d{1,4}(?:v\d)?(?:\s*[-~～]\s*\d{1,4})?\s*[\]\)】]"
    r"|\s+S\d{1,2}E\d{1,4}\b|\s+第\s*\d{1,4}\s*[话話集]).*$",
    re.I,
)


def base_url(domain: str) -> str:
    clean = (domain or MIKAN_MIRROR_HOST).strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
    return f"https://{clean}"


def fallback_mikan_url(url: str) -> str | None:
    """当 URL 指向主站 ``mikanani.me`` 时，返回对应的 ``mikanime.tv`` 镜像 URL；否则返回 None。"""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if host != MIKAN_PRIMARY_HOST:
        return None
    netloc = parsed.netloc.replace(parsed.hostname or MIKAN_PRIMARY_HOST, MIKAN_MIRROR_HOST, 1)
    return urlunparse(parsed._replace(netloc=netloc))


def extract_btih(text: str) -> str:
    match = BTIH_RE.search(text or "")
    return match.group(1).lower() if match else ""


def btih_to_magnet(btih: str) -> str:
    return f"magnet:?xt=urn:btih:{btih.lower()}"


def parse_rss_xml(xml_text: str) -> list[RssItem]:
    """解析 Mikan RSS 2.0 XML，兼容 ``<torrent xmlns='https://mikanani.me/0.1/'>`` 命名空间。"""
    if not xml_text or not xml_text.strip():
        return []
    root = ET.fromstring(xml_text)
    items: list[RssItem] = []
    for node in root.findall("./channel/item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        enclosure = node.find("enclosure")
        torrent_url = ""
        size_bytes = 0
        if enclosure is not None:
            torrent_url = (enclosure.attrib.get("url") or "").strip()
            raw_len = enclosure.attrib.get("length") or "0"
            if raw_len.isdigit():
                size_bytes = int(raw_len)
        torrent_node = node.find(f"{MIKAN_NS}torrent")
        if torrent_node is None:
            for child in node:
                if child.tag.endswith("}torrent") or child.tag == "torrent":
                    torrent_node = child
                    break
        pub_date = (node.findtext("pubDate") or "").strip()
        if torrent_node is not None:
            for child in torrent_node:
                tag = child.tag.rsplit("}", 1)[-1]
                text = (child.text or "").strip()
                if tag == "pubDate" and text:
                    pub_date = text
                elif tag == "contentLength" and text.isdigit() and size_bytes == 0:
                    size_bytes = int(text)
                elif tag == "link" and text and not link:
                    link = text

        btih = extract_btih(link) or extract_btih(torrent_url)
        if not title or not btih:
            continue
        items.append(
            RssItem(
                title=title,
                btih=btih,
                magnet=btih_to_magnet(btih),
                torrent_url=torrent_url,
                episode_url=link,
                pub_date=pub_date,
                size_bytes=size_bytes,
            )
        )
    return items


def parse_rss_ids(rss_url: str) -> tuple[str, str]:
    """从 Mikan 单番 RSS 地址提取 (bangumiId, subgroupid)。"""
    parsed = urlparse(rss_url or "")
    qs = parse_qs(parsed.query)
    bangumi_id = (qs.get("bangumiId") or qs.get("bangumiid") or [""])[0].strip()
    subgroup_id = (qs.get("subgroupid") or qs.get("subgroupId") or [""])[0].strip()
    return bangumi_id, subgroup_id


def infer_season_from_title(title: str) -> int:
    """从番剧标题粗略推断季号，默认 1。"""
    text = title or ""
    m = re.search(r"第\s*(\d{1,2})\s*[季期]", text)
    if m:
        return max(1, int(m.group(1)))
    m = re.search(r"第\s*([一二三四五六七八九十])\s*[季期]", text)
    if m and m.group(1) in SEASON_CN_MAP:
        return SEASON_CN_MAP[m.group(1)]
    m = re.search(r"(?:Season|S)\s*(\d{1,2})\b", text, re.I)
    if m:
        return max(1, int(m.group(1)))
    return 1


def strip_season_suffix(title: str) -> str:
    """剥离标题尾部的「第二季 / 第2期 / 第2部分 / Season 2」用于查 TMDB 主剧名。"""
    cleaned = re.sub(
        r"\s*(?:第\s*(?:\d{1,2}|[一二三四五六七八九十]+)\s*(?:季|期|部分|部)|Season\s*\d{1,2}|Part\s*\d{1,2}|Cour\s*\d{1,2}|2nd\s*Season|3rd\s*Season|\d+th\s*Season)\s*",
        " ",
        title or "",
        flags=re.I,
    )
    return " ".join(cleaned.split()).strip()


_CN_DUB_BRACKET_RE = re.compile(
    r"\s*[\(\[（【]\s*(?:国语版|国语|中配版|中配|中文配音|普通话版|普通话|国漫|国配版|国配)\s*[\)\]）】]",
)
_CN_DUB_TAIL_RE = re.compile(
    r"(?:[\s\-·•/]+|^)(?:国语版|国语|中配版|中配|中文配音|普通话版|普通话|国配版|国配)\s*$",
)


def clean_cn_dub_suffix(title: str) -> str:
    """清理国漫标题中常见的「国语 / 国语版 / 中配 / 中配版 / 普通话」等后缀，避免 TMDB 搜索失配。"""
    text = (title or "").strip()
    if not text:
        return ""
    prev = None
    while prev != text:
        prev = text
        text = _CN_DUB_BRACKET_RE.sub("", text).strip()
        text = _CN_DUB_TAIL_RE.sub("", text).strip()
    return " ".join(text.split()).strip(" -·•/")


def extract_titles_from_rss(items: list[RssItem], *, max_samples: int = 5) -> list[str]:
    """从蜜柑 RSS 条目标题中提取中日/英文候选番名，供 Bangumi 不可达时查宿主 TMDB 兜底。"""
    candidates: list[str] = []
    seen: set[str] = set()
    for item in items[:max_samples]:
        text = _RSS_LEADING_GROUP.sub("", item.title or "", count=1)
        text = _RSS_NEW_SEASON_TAG.sub(" ", text)
        # 优先剥离集号及其后的规格块
        trimmed = _RSS_TRAILING_SPEC.sub("", text).strip()
        # 常见写法：[番名 / Romaji Name] 或直接裸文本
        if trimmed.startswith(("[", "【")) and trimmed.endswith(("]", "】")):
            trimmed = trimmed[1:-1].strip()
        elif trimmed.startswith(("[", "【")):
            bracket = re.match(r"[\[\【]([^\]\】]+)[\]\】]", trimmed)
            if bracket:
                trimmed = bracket.group(1).strip()
        else:
            trimmed = re.split(r"[\[\(【\{]", trimmed, maxsplit=1)[0].strip()

        for part in re.split(r"\s*/\s*|\s*\|\s*", trimmed):
            clean = strip_season_suffix(part).strip(" -_~")
            key = clean.casefold()
            if len(clean) >= 2 and not clean.isdigit() and key not in seen:
                seen.add(key)
                candidates.append(clean)
    return candidates[:6]


def parse_search_html(html_text: str, domain: str) -> list[dict]:
    """解析 Mikan ``/Home/Search?searchstr=...`` 页面中的番剧卡片列表。"""
    root_url = base_url(domain)
    results: list[dict] = []
    seen: set[str] = set()
    card_re = re.compile(r"<li[^>]*>(.*?)</li>", re.S | re.I)
    for card_match in card_re.finditer(html_text or ""):
        block = card_match.group(1)
        id_match = re.search(r'href="/Home/Bangumi/(\d+)"', block)
        if not id_match:
            continue
        bid = id_match.group(1)
        if bid in seen:
            continue
        title_match = re.search(r'class="an-text"[^>]*title="([^"]+)"', block)
        if not title_match:
            title_match = re.search(r'class="an-text"[^>]*>([^<]+)<', block)
        if not title_match:
            continue
        title = html.unescape(title_match.group(1)).strip()
        poster_match = re.search(r'data-src="([^"]+)"', block) or POSTER_RE.search(block)
        poster = urljoin(root_url, poster_match.group(1)) if poster_match else ""
        seen.add(bid)
        results.append(
            {
                "mikan_bangumi_id": bid,
                "title": title,
                "poster_url": poster,
                "rss_url": f"{root_url}/RSS/Bangumi?bangumiId={bid}",
            }
        )
    return results


def parse_bangumi_html(html_text: str, bangumi_id: str, domain: str) -> dict:
    """解析 Mikan ``/Home/Bangumi/<id>`` 详情页：标题、bgm_id、海报、字幕组列表。"""
    root_url = base_url(domain)
    title_match = re.search(r'<p class="bangumi-title">(.*?)</p>', html_text or "", re.S | re.I)
    raw_title = ""
    if title_match:
        raw_title = re.sub(r"<[^>]+>", "", title_match.group(1))
        raw_title = html.unescape(raw_title).strip()

    bgm_match = BGM_SUBJECT_RE.search(html_text or "")
    bgm_id = int(bgm_match.group(1)) if bgm_match else None

    poster_match = POSTER_RE.search(html_text or "")
    poster_url = urljoin(root_url, poster_match.group(1)) if poster_match else ""

    subgroups: list[dict] = []
    seen_sg: set[str] = set()
    sg_re = re.compile(
        r'class="subgroup-text"[^>]*id="(\d+)"[^>]*>(.*?)</div>',
        re.S | re.I,
    )
    for m in sg_re.finditer(html_text or ""):
        sg_id = m.group(1)
        if sg_id in seen_sg:
            continue
        name_match = re.search(r"<a[^>]*>([^<]+)</a>", m.group(2))
        if not name_match:
            continue
        sg_name = html.unescape(name_match.group(1)).strip()
        if not sg_name:
            continue
        seen_sg.add(sg_id)
        subgroups.append(
            {
                "subgroup_id": sg_id,
                "name": sg_name,
                "rss_url": f"{root_url}/RSS/Bangumi?bangumiId={bangumi_id}&subgroupid={sg_id}",
            }
        )

    return {
        "mikan_bangumi_id": str(bangumi_id),
        "title": raw_title,
        "bgm_id": bgm_id,
        "poster_url": poster_url,
        "all_rss_url": f"{root_url}/RSS/Bangumi?bangumiId={bangumi_id}",
        "subgroups": subgroups,
    }


def _rss_timeout() -> httpx.Timeout:
    return httpx.Timeout(RSS_TIMEOUT_SECONDS, connect=RSS_CONNECT_TIMEOUT_SECONDS)


async def _get_with_mirror_fallback(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str],
    timeout: httpx.Timeout,
    retry_same_once: bool = False,
) -> tuple[httpx.Response, str]:
    """发起 GET 请求：

    - 若 URL 为主站 ``mikanani.me`` 且首次发生网络/超时/5xx 失败，自动回退到镜像 ``mikanime.tv`` 重试 1 次；
    - 若本身已是镜像且 ``retry_same_once=True``，发生传输中断/超时/5xx 时同 URL 重试 1 次（不做无限重试）。
    """
    mirror = fallback_mikan_url(url)
    attempt_urls = [url, mirror] if mirror else ([url, url] if retry_same_once else [url])
    last_exc: Exception | None = None

    for idx, target_url in enumerate(attempt_urls):
        try:
            resp = await client.get(target_url, headers=headers, follow_redirects=True, timeout=timeout)
            if resp.status_code in (502, 503, 504) and idx + 1 < len(attempt_urls):
                logger.warning("请求 %s 返回 HTTP %d，将重试/切换镜像", target_url, resp.status_code)
                if RSS_RETRY_DELAY_SECONDS > 0:
                    await asyncio.sleep(RSS_RETRY_DELAY_SECONDS)
                continue
            return resp, target_url
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if idx + 1 < len(attempt_urls):
                next_url = attempt_urls[idx + 1]
                if next_url != target_url:
                    logger.warning("蜜柑主站 %s 不可达（%s），自动回退镜像 %s", target_url, type(exc).__name__, next_url)
                else:
                    logger.warning("拉取 %s 中断/超时（%s），准备重试 1 次", target_url, type(exc).__name__)
                    if RSS_RETRY_DELAY_SECONDS > 0:
                        await asyncio.sleep(RSS_RETRY_DELAY_SECONDS)
                continue
            raise

    assert last_exc is not None
    raise last_exc


async def fetch_rss(
    client: httpx.AsyncClient,
    rss_url: str,
    *,
    etag: str = "",
    last_modified: str = "",
) -> tuple[list[RssItem] | None, str, str, bool]:
    """拉取 RSS（60 秒读超时、10 秒连接超时、传输中断/超时重试 1 次、主站不可达自动回退镜像）。

    返回 ``(items_or_none_if_304, new_etag, new_last_modified, not_modified)``。
    """
    headers = {"User-Agent": USER_AGENT}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    response, _ = await _get_with_mirror_fallback(
        client,
        rss_url,
        headers=headers,
        timeout=_rss_timeout(),
        retry_same_once=True,
    )
    if response.status_code == 304:
        return None, etag, last_modified, True
    response.raise_for_status()
    new_etag = response.headers.get("etag") or etag
    new_lm = response.headers.get("last-modified") or last_modified
    return parse_rss_xml(response.text), new_etag, new_lm, False


async def search_mikan(client: httpx.AsyncClient, query: str, domain: str) -> list[dict]:
    url = f"{base_url(domain)}/Home/Search?searchstr={quote(query.strip())}"
    resp, final_url = await _get_with_mirror_fallback(
        client,
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=_rss_timeout(),
        retry_same_once=False,
    )
    resp.raise_for_status()
    effective_domain = urlparse(final_url).hostname or domain
    return parse_search_html(resp.text, effective_domain)


async def fetch_mikan_bangumi(client: httpx.AsyncClient, bangumi_id: str, domain: str) -> dict:
    url = f"{base_url(domain)}/Home/Bangumi/{bangumi_id}"
    resp, final_url = await _get_with_mirror_fallback(
        client,
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=_rss_timeout(),
        retry_same_once=False,
    )
    resp.raise_for_status()
    effective_domain = urlparse(final_url).hostname or domain
    return parse_bangumi_html(resp.text, bangumi_id, effective_domain)


async def fetch_bangumi_subject(
    client: httpx.AsyncClient,
    bgm_id: int,
    *,
    api_base: str = "https://api.bgm.tv",
    timeout: float = BGM_TIMEOUT_SECONDS,
) -> dict | None:
    """查询 Bangumi.tv 公开 v0 API（短超时快速失败；``api_base`` 留空则直接跳过）。"""
    clean_base = (api_base or "").strip().rstrip("/")
    if not clean_base:
        return None
    if not clean_base.startswith(("http://", "https://")):
        clean_base = f"https://{clean_base}"
    url = f"{clean_base}/v0/subjects/{bgm_id}"
    bgm_timeout = httpx.Timeout(timeout, connect=min(timeout, BGM_CONNECT_TIMEOUT_SECONDS))
    try:
        resp = await client.get(
            url,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
            timeout=bgm_timeout,
        )
        if resp.status_code >= 400:
            logger.info("Bangumi API 返回 HTTP %d（subject=%d），降级走宿主 TMDB", resp.status_code, bgm_id)
            return None
        data = resp.json()
        if not isinstance(data, dict):
            return None
        date_str = str(data.get("date") or "")
        year = int(date_str[:4]) if len(date_str) >= 4 and date_str[:4].isdigit() else None
        images = data.get("images") if isinstance(data.get("images"), dict) else {}
        return {
            "bgm_id": bgm_id,
            "name": str(data.get("name") or "").strip(),
            "name_cn": str(data.get("name_cn") or "").strip(),
            "year": year,
            "date": date_str,
            "total_episodes": int(data.get("total_episodes") or data.get("eps") or 0),
            "poster_url": str(images.get("large") or images.get("common") or "").strip(),
        }
    except Exception as exc:  # noqa: BLE001 -- BGM 不可达/超时必须快速降级，不阻断订阅流程
        logger.warning("Bangumi API 不可达（%s），降级走宿主 TMDB 匹配", type(exc).__name__)
        return None


async def resolve_tmdb_metadata(
    ops: Any,
    *,
    mikan_title: str,
    bgm_info: dict | None = None,
    rss_titles: list[str] | None = None,
    category: str = "jp",
) -> dict:
    """结合 Bangumi.tv（可选）、蜜柑标题与 RSS 抽出的中日文名，调宿主 TMDB 接口锁定剧集。

    当 ``category == "cn"`` 时，查询前先剥离「国语 / 中配」等国漫配音后缀提高 TMDB 命中率。
    即使 Bangumi 不可达或 TMDB 查无结果，也返回结构化兜底结果并置 ``needs_confirm=True``，
    绝不将「元数据查不到」当成「番剧不存在」报错卡死订阅。
    """
    is_cn = (category or "jp").strip().lower() == "cn"

    def _prep(raw: str) -> str:
        s = strip_season_suffix(raw)
        return clean_cn_dub_suffix(s) if is_cn else s

    queries: list[str] = []
    if bgm_info:
        if bgm_info.get("name_cn"):
            queries.append(_prep(bgm_info["name_cn"]))
        if bgm_info.get("name"):
            queries.append(_prep(bgm_info["name"]))
    if mikan_title:
        queries.append(_prep(mikan_title))
    for rt in rss_titles or []:
        if rt:
            queries.append(_prep(rt))
    queries = [q for q in dict.fromkeys(q.strip() for q in queries) if q]

    inferred_season = infer_season_from_title(
        (bgm_info or {}).get("name_cn") or mikan_title or (rss_titles[0] if rss_titles else "")
    )
    fallback_title = (
        _prep((bgm_info or {}).get("name_cn") or mikan_title or "")
        or (queries[0] if queries else mikan_title)
    )
    fallback_year = (bgm_info or {}).get("year")
    fallback_poster = (bgm_info or {}).get("poster_url") or ""
    bgm_fallback = bgm_info is None

    best_match: dict | None = None
    for query in queries:
        try:
            res = await ops.call(
                "search.titles",
                {"query": query, "provider": "tmdb", "save_history": False},
            )
        except Exception:  # noqa: BLE001
            continue
        titles = (res or {}).get("titles") if isinstance(res, dict) else None
        if not isinstance(titles, list):
            continue
        tv_items = [
            item for item in titles
            if isinstance(item, dict) and item.get("provider") == "tmdb" and item.get("media_type") == "tv"
        ]
        if not tv_items:
            continue
        for item in tv_items:
            cand_titles = {
                strip_season_suffix(str(item.get("title") or "")).casefold(),
                strip_season_suffix(str(item.get("original_title") or "")).casefold(),
            }
            if query.casefold() in cand_titles:
                best_match = item
                break
        if best_match is None and fallback_year:
            best_match = next(
                (item for item in tv_items if item.get("release_year") == fallback_year),
                None,
            )
        if best_match is None:
            best_match = tv_items[0]
        if best_match is not None:
            break

    if best_match is None:
        return {
            "matched": False,
            "needs_confirm": True,
            "bgm_fallback": bgm_fallback,
            "title": fallback_title,
            "year": fallback_year,
            "tmdb_id": None,
            "poster_url": fallback_poster,
            "season": inferred_season,
        }

    title_ref = str(best_match.get("title_ref") or "")
    ext_id = str(best_match.get("external_id") or "")
    tmdb_id = int(ext_id) if ext_id.isdigit() else None
    title = str(best_match.get("title") or fallback_title).strip()
    year = best_match.get("release_year") or fallback_year
    poster_url = str(best_match.get("poster_url") or fallback_poster).strip()

    if title_ref:
        try:
            details = await ops.call("discover.get-title-details", {"title_ref": title_ref})
            if isinstance(details, dict):
                detail_title = details.get("title") or {}
                meta = details.get("metadata") or {}
                if meta.get("chinese_title"):
                    title = str(meta["chinese_title"]).strip()
                elif detail_title.get("title"):
                    title = str(detail_title["title"]).strip()
                if detail_title.get("release_year"):
                    year = detail_title["release_year"]
                posters = details.get("posters") or []
                if isinstance(posters, list) and posters and posters[0].get("full_url"):
                    poster_url = str(posters[0]["full_url"]).strip()
                elif detail_title.get("poster_url"):
                    poster_url = str(detail_title["poster_url"]).strip()
        except Exception:  # noqa: BLE001
            pass

    return {
        "matched": True,
        "needs_confirm": False,
        "bgm_fallback": bgm_fallback,
        "title": title,
        "year": year,
        "tmdb_id": tmdb_id,
        "poster_url": poster_url,
        "season": inferred_season,
    }


_EXTENT_ORDINAL_ZH_RE = re.compile(r"第\s*\d+\s*季")
_EXTENT_ZH_RE = re.compile(r"(?<!\d)(\d{1,3})\s*季")
_EXTENT_EN_RE = re.compile(r"\b(\d{1,3})\s*seasons?\b", re.I)


def parse_extent_season_count(label: str | None) -> int | None:
    """从宿主 ``discover.get-title-details`` 的 ``extent_label`` 解析总季数（如 ``1 季`` / ``2 Seasons``）。"""
    text = str(label or "").strip()
    if not text or _EXTENT_ORDINAL_ZH_RE.search(text):
        return None
    for pat in (_EXTENT_ZH_RE, _EXTENT_EN_RE):
        m = pat.search(text)
        if m:
            val = int(m.group(1))
            return val if val >= 1 else None
    return None


@dataclass(frozen=True)
class TmdbSeasonMap:
    """TMDB 剧集的正季集数结构（仅含 season_number >= 1）。"""

    seasons: dict[int, int]
    total_episodes: int | None = None
    season_count: int | None = None
    source: str = ""

    @property
    def known_season_count(self) -> int | None:
        regular_nums = [s for s in self.seasons if s >= 1]
        if regular_nums and self.season_count is not None:
            return max(max(regular_nums), self.season_count)
        if regular_nums:
            return max(regular_nums)
        return self.season_count


def parse_tmdb_seasons_from_details(details: Any) -> TmdbSeasonMap | None:
    """从 discover.get-title-details 或 TMDB 详情字典中提取各正季集数、总集数与 extent_label 季数。"""
    if not isinstance(details, dict):
        return None
    title_box = details.get("title") if isinstance(details.get("title"), dict) else {}
    meta_box = details.get("metadata") if isinstance(details.get("metadata"), dict) else {}
    containers = [details, meta_box, title_box]
    raw_seasons = None
    total_eps: int | None = None
    extent_count: int | None = None
    for box in containers:
        if raw_seasons is None and isinstance(box.get("seasons"), list):
            raw_seasons = box["seasons"]
        if total_eps is None:
            raw_total = box.get("number_of_episodes") or box.get("total_episodes")
            if isinstance(raw_total, int) and raw_total > 0:
                total_eps = raw_total
        if extent_count is None and box.get("extent_label"):
            extent_count = parse_extent_season_count(str(box.get("extent_label")))
    seasons: dict[int, int] = {}
    if isinstance(raw_seasons, list):
        for entry in raw_seasons:
            if not isinstance(entry, dict):
                continue
            sn = entry.get("season_number")
            if not isinstance(sn, int) or sn < 1:
                continue
            ec = entry.get("episode_count")
            seasons[sn] = int(ec) if isinstance(ec, int) and ec >= 0 else 0
    if seasons:
        return TmdbSeasonMap(
            seasons=seasons,
            total_episodes=total_eps,
            season_count=extent_count if extent_count is not None else max(seasons),
            source="discover",
        )
    if extent_count is not None:
        return TmdbSeasonMap(
            seasons={},
            total_episodes=total_eps,
            season_count=extent_count,
            source="discover_extent",
        )
    return None


async def fetch_tmdb_season_map(
    ops: Any,
    tmdb_id: int,
    *,
    preferred_library_ids: list[int] | None = None,
) -> TmdbSeasonMap | None:
    """通过宿主只读接口获取 TMDB 剧集的分季集数结构（discover 优先，库元数据补全，新番用 extent_label 兜底）。"""
    if ops is None or not tmdb_id:
        return None

    # 1) 先查 discover.get-title-details（含结构化 seasons 或 extent_label 季数）
    discover_map: TmdbSeasonMap | None = None
    try:
        details = await ops.call("discover.get-title-details", {"title_ref": f"tmdb:tv:{tmdb_id}"})
        discover_map = parse_tmdb_seasons_from_details(details)
        if discover_map is not None and discover_map.seasons:
            return discover_map
    except Exception:  # noqa: BLE001
        logger.debug("discover.get-title-details 未返回季集结构（tmdb_id=%s）", tmdb_id, exc_info=True)

    # 2) 从宿主 TV 媒体库已缓存的 TMDB 季集结构读取（library.items.get + library.items.list-episodes）
    try:
        libs = await ops.call("library.list", {"scope": "all"})
    except Exception:  # noqa: BLE001
        return discover_map
    if not isinstance(libs, list):
        return discover_map

    preferred = list(dict.fromkeys(lid for lid in (preferred_library_ids or ()) if lid))
    tv_lib_ids = [
        int(lib["id"]) for lib in libs
        if isinstance(lib, dict) and lib.get("kind") == "tv" and lib.get("id")
    ]
    ordered_ids = [lid for lid in preferred if lid in tv_lib_ids] + [
        lid for lid in tv_lib_ids if lid not in preferred
    ]
    for lib_id in ordered_ids:
        try:
            items = await ops.call("library.items.list", {"library_id": lib_id})
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(items, list):
            continue
        matched = next(
            (it for it in items if isinstance(it, dict) and it.get("tmdb_id") == tmdb_id and it.get("media_item_id")),
            None,
        )
        if matched is None:
            continue
        media_item_id = int(matched["media_item_id"])
        try:
            detail = await ops.call(
                "library.items.get",
                {"library_id": lib_id, "media_item_id": media_item_id},
            )
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(detail, dict):
            continue
        raw_season_nums = detail.get("seasons") or []
        season_nums = sorted({int(s) for s in raw_season_nums if isinstance(s, int) and s >= 1})
        if not season_nums:
            continue
        counts: dict[int, int] = {}
        for sn in season_nums:
            try:
                ep_view = await ops.call(
                    "library.items.list-episodes",
                    {"library_id": lib_id, "media_item_id": media_item_id, "season_number": sn},
                )
            except Exception:  # noqa: BLE001
                counts[sn] = 0
                continue
            eps = ep_view.get("episodes") if isinstance(ep_view, dict) else None
            if isinstance(eps, list) and eps:
                nums = [
                    int(e["episode_number"]) for e in eps
                    if isinstance(e, dict) and isinstance(e.get("episode_number"), int) and e["episode_number"] > 0
                ]
                counts[sn] = max(nums) if nums else len(eps)
            else:
                counts[sn] = 0
        total_raw = detail.get("number_of_episodes") or detail.get("episode_count")
        total_eps = int(total_raw) if isinstance(total_raw, int) and total_raw > 0 else (
            discover_map.total_episodes if discover_map else None
        )
        if counts:
            merged_count = max(
                max(counts),
                discover_map.season_count if discover_map and discover_map.season_count else 0,
            )
            return TmdbSeasonMap(
                seasons=counts,
                total_episodes=total_eps,
                season_count=merged_count,
                source="library",
            )
    return discover_map
