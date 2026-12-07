"""Mikan RSS / 搜番 / 番剧详情解析，以及 Bangumi.tv + 宿主 TMDB 元数据关联。"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, quote, urljoin, urlparse

import httpx

from .models import RssItem

MIKAN_NS = "{https://mikanani.me/0.1/}"
BTIH_RE = re.compile(r"([0-9a-fA-F]{40})")
BGM_SUBJECT_RE = re.compile(r"https?://(?:bgm\.tv|bangumi\.tv)/subject/(\d+)")
POSTER_RE = re.compile(r"(/images/Bangumi/[^\"'()\s?]+)")
SEASON_CN_MAP = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

USER_AGENT = "MovieClaw-MikanSubscribe/0.1 (+https://github.com/movieclaw)"


def base_url(domain: str) -> str:
    clean = (domain or "mikanani.me").strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
    return f"https://{clean}"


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
            # 兼容不同域名命名空间变体（如 mikanime.tv）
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


def parse_search_html(html_text: str, domain: str) -> list[dict]:
    """解析 Mikan ``/Home/Search?searchstr=...`` 页面中的番剧卡片列表。"""
    root_url = base_url(domain)
    results: list[dict] = []
    seen: set[str] = set()
    # 每个番剧卡片包含 /Home/Bangumi/<id>、封面 data-src 和 an-text title
    card_re = re.compile(
        r"<li[^>]*>(.*?)</li>",
        re.S | re.I,
    )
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


async def fetch_rss(
    client: httpx.AsyncClient,
    rss_url: str,
    *,
    etag: str = "",
    last_modified: str = "",
) -> tuple[list[RssItem] | None, str, str, bool]:
    """拉取 RSS（支持 ETag / Last-Modified 条件请求）。

    返回 ``(items_or_none_if_304, new_etag, new_last_modified, not_modified)``。
    """
    headers = {"User-Agent": USER_AGENT}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    response = await client.get(rss_url, headers=headers, follow_redirects=True)
    if response.status_code == 304:
        return None, etag, last_modified, True
    response.raise_for_status()
    new_etag = response.headers.get("etag") or etag
    new_lm = response.headers.get("last-modified") or last_modified
    return parse_rss_xml(response.text), new_etag, new_lm, False


async def search_mikan(client: httpx.AsyncClient, query: str, domain: str) -> list[dict]:
    url = f"{base_url(domain)}/Home/Search?searchstr={quote(query.strip())}"
    resp = await client.get(url, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    resp.raise_for_status()
    return parse_search_html(resp.text, domain)


async def fetch_mikan_bangumi(client: httpx.AsyncClient, bangumi_id: str, domain: str) -> dict:
    url = f"{base_url(domain)}/Home/Bangumi/{bangumi_id}"
    resp = await client.get(url, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    resp.raise_for_status()
    return parse_bangumi_html(resp.text, bangumi_id, domain)


async def fetch_bangumi_subject(client: httpx.AsyncClient, bgm_id: int) -> dict | None:
    """查询 Bangumi.tv 公开 v0 API，获取日文原名、中文名、首播日期与封面。"""
    url = f"https://api.bgm.tv/v0/subjects/{bgm_id}"
    try:
        resp = await client.get(url, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
        if resp.status_code >= 400:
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
    except Exception:  # noqa: BLE001 -- 元数据辅助源失败不阻断订阅添加
        return None


async def resolve_tmdb_metadata(
    ops: Any,
    *,
    mikan_title: str,
    bgm_info: dict | None = None,
) -> dict:
    """结合 Bangumi.tv 信息调用宿主 ``search.titles`` 与 ``discover.get-title-details`` 锁定 TMDB 剧集。"""
    queries: list[str] = []
    if bgm_info:
        if bgm_info.get("name_cn"):
            queries.append(strip_season_suffix(bgm_info["name_cn"]))
        if bgm_info.get("name"):
            queries.append(strip_season_suffix(bgm_info["name"]))
    if mikan_title:
        queries.append(strip_season_suffix(mikan_title))
    queries = [q for q in dict.fromkeys(q.strip() for q in queries) if q]

    inferred_season = infer_season_from_title(
        (bgm_info or {}).get("name_cn") or mikan_title or ""
    )
    fallback_title = strip_season_suffix((bgm_info or {}).get("name_cn") or mikan_title or "") or mikan_title
    fallback_year = (bgm_info or {}).get("year")
    fallback_poster = (bgm_info or {}).get("poster_url") or ""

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
        # 优先按标题精确匹配或首播年份一致挑选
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

    # 若有 title_ref，调详情拿高清原图海报与更准确中文名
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
        "title": title,
        "year": year,
        "tmdb_id": tmdb_id,
        "poster_url": poster_url,
        "season": inferred_season,
    }
