"""字幕组标题解析、集号/修订版识别与关键词过滤（纯函数，易于全覆盖单测）。"""

from __future__ import annotations

import re
import unicodedata

from .models import ParsedEpisode

_ASCII_WORD = re.compile(r"^[A-Za-z0-9_.\-+]+$")

# 常见合集特征：01-12、01~12、[29-38]、第1-12话、全12集、Batch、Complete
_BATCH_RE = re.compile(
    r"(?:[\[\(【\s\-_]|^)(?:EP?|第)?\s*0?\d{1,3}\s*[-~～]\s*0?\d{1,3}(?:\s*[话話集]|[\]\)】\s\-_]|$)"
    r"|(?:全\s*\d{1,3}\s*[话話集]|合集|全集|打包)"
    r"|(?<![A-Za-z0-9])(?:batch|complete|bdbox|bd[\s._-]?box)(?![A-Za-z0-9])",
    re.I,
)

# 明显非正片内容（SP / OVA / OAD / PV / CM / NCOP / NCED / Menu / 预告 / 总集篇 / .5）
_SPECIAL_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:sp|ova|oad|ona|pv|cm|ncop|nced|op|ed|menu|preview|trailer|teaser|extra|special|recap)\d*(?![A-Za-z0-9])"
    r"|(?:特别篇|特別篇|总集篇|總集篇|番外|预告|預告|特典|花絮|小剧场|小劇場)",
    re.I,
)

_HALF_EP_RE = re.compile(r"(?:[\[\(【\s\-_]|EP?|第)\d{1,4}\.5(?:v\d)?(?:[\]\)】\s\-_话話集]|$)", re.I)

# 解析前需要剥离的技术/规格/年份片段，避免把 1080 / 264 / 265 / 10bit / 2026 误认成集号
_NOISE_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])(?:2160|1440|1080|720|576|480)[pi](?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?:1920x1080|1280x720|3840x2160)(?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?:x|h\.?)26[45](?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?:8|10|12)[\s._-]?bit(?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?:aac|flac|ac3|eac3|ddp|dts)(?:2\.0|5\.1|7\.1)?(?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?:mp4|mkv|avc|hevc|av1|hi10p|web-?dl|webrip|bdrip|baha|viu|at-x|cr)(?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?:19|20)\d{2}(?![A-Za-z0-9])"),
    re.compile(r"★?\s*\d{1,2}月新番\s*★?"),
    re.compile(r"\b(?:19|20)\d{2}[.\-/]\d{1,2}[.\-/]\d{1,2}\b"),
    # 季号标记（S2 / Season 2 / 第2季 / 第二季 / Part 2 / 第2部分）先剥离，避免被当成集号
    re.compile(r"(?<![A-Za-z0-9])(?:season|part|cour)\s*\d{1,2}(?![A-Za-z0-9])", re.I),
    re.compile(r"第\s*(?:\d{1,2}|[一二三四五六七八九十]+)\s*(?:季|期|部分|部)"),
    # 体积如 [322.5MB]
    re.compile(r"[\[\(【]\s*\d+(?:\.\d+)?\s*[GMK]B\s*[\]\)】]", re.I),
)

# 字幕组前缀：最开头的 [xxx] 或 【xxx】
_LEADING_GROUP_RE = re.compile(r"^\s*(?:【([^】]+)】|\[([^\]]+)\])")

# 集号匹配器（按置信度从高到低排列）
_EP_PATTERNS: tuple[re.Pattern[str], ...] = (
    # 1. 标准 S01E05 / S01E05v2
    re.compile(r"(?<![A-Za-z0-9])S\d{1,2}\s*[-._]?\s*E(\d{1,4})(?:v(\d))?(?![A-Za-z0-9])", re.I),
    # 2. 中文「第 05 话 / 第05集 / 第5話」
    re.compile(r"第\s*(\d{1,4})\s*[话話集](?:v(\d))?", re.I),
    # 3. 明确 EP05 / E05 / EP.05（在括号或空白后）
    re.compile(r"(?:[\[\(【\s\-_]|^)EP?\.?\s*(\d{1,4})(?:v(\d))?(?=[\]\)】\s\-_]|$)", re.I),
    # 4. 破折号分隔：Title - 05 [1080p] / Title - 05v2 (WEB)
    re.compile(r"\s[-－—]\s*(\d{1,4})(?:v(\d))?(?=\s*[\[\(【\s]|$|\s*(?:END|完|FIN))", re.I),
    # 5. 独立括号集号：[05] / [05v2] / 【05】 / [05 END]
    re.compile(r"[\[\(【]\s*(\d{1,4})(?:v(\d))?(?:\s*(?:END|FIN|完))?\s*[\]\)】]", re.I),
    # 6. 尾部空白独立集号：Title 05 [1080p] 或 Title 05v2
    re.compile(r"(?<=\s)(\d{2,4})(?:v(\d))?(?=\s*(?:[\[\(【]|$))", re.I),
)


def extract_subgroup(raw_title: str) -> str:
    """提取标题开头的字幕组名称。"""
    match = _LEADING_GROUP_RE.match(raw_title or "")
    if not match:
        return ""
    return (match.group(1) or match.group(2) or "").strip()


def is_batch_title(raw_title: str) -> bool:
    """判断标题是否为合集/整季打包资源。"""
    text = unicodedata.normalize("NFKC", raw_title or "")
    # 先移除年份区间以外的噪点，防止把 1920x1080 误判
    cleaned = re.sub(r"x26[45]|h\.?26[45]|1920x1080|1280x720", " ", text, flags=re.I)
    for m in _BATCH_RE.finditer(cleaned):
        segment = m.group(0)
        nums = re.findall(r"\d+", segment)
        # 若是数字区间 A-B，确保 A < B 且不是年份（如 2024-2025）
        if len(nums) == 2 and ("-" in segment or "~" in segment or "～" in segment):
            a, b = int(nums[0]), int(nums[1])
            if a >= 1900 or b >= 1900 or a >= b:
                continue
            return True
        else:
            return True
    return False


def is_special_title(raw_title: str) -> bool:
    """判断是否为 SP/OVA/总集篇/半集（.5）等非正片条目。"""
    text = unicodedata.normalize("NFKC", raw_title or "")
    if _HALF_EP_RE.search(text):
        return True
    # 剥离最开头的字幕组名，避免字幕组名里含 OP/ED/SP 字母误伤
    body = _LEADING_GROUP_RE.sub("", text, count=1)
    return bool(_SPECIAL_RE.search(body))


def keyword_matches(text: str, keyword: str) -> bool:
    """单条关键词匹配：英文/数字短词用词边界，中文用子串匹配；支持 | 多选一。"""
    kw = (keyword or "").strip()
    if not kw:
        return False
    if "|" in kw:
        return any(keyword_matches(text, part) for part in kw.split("|") if part.strip())
    norm_text = unicodedata.normalize("NFKC", text or "")
    norm_kw = unicodedata.normalize("NFKC", kw)
    if _ASCII_WORD.fullmatch(norm_kw):
        pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(norm_kw)}(?![A-Za-z0-9])", re.I)
        return bool(pattern.search(norm_text))
    return norm_kw.casefold() in norm_text.casefold()


def check_keywords(
    raw_title: str,
    *,
    include_keywords: list[str],
    exclude_keywords: list[str],
    exclude_batch: bool = True,
) -> str | None:
    """检查条目是否被过滤；通过返回 None，否则返回可读跳过原因。"""
    if exclude_batch and is_batch_title(raw_title):
        return "命中合集过滤"
    for kw in exclude_keywords:
        if kw.strip() and keyword_matches(raw_title, kw):
            return f"命中排除词：{kw.strip()}"
    for kw in include_keywords:
        if kw.strip() and not keyword_matches(raw_title, kw):
            return f"未命中包含词：{kw.strip()}"
    return None


def parse_episode(raw_title: str) -> ParsedEpisode | None:
    """从字幕组标题中解析正片集号与修订版本（v1/v2）。无法确定时宁漏勿错返回 None。"""
    if not raw_title or not raw_title.strip():
        return None
    if is_batch_title(raw_title):
        return ParsedEpisode(raw_episode=0, is_batch=True)
    if is_special_title(raw_title):
        return ParsedEpisode(raw_episode=0, is_special=True)

    text = unicodedata.normalize("NFKC", raw_title)
    # 去掉开头的字幕组名称（防止字幕组名里的数字干扰）
    body = _LEADING_GROUP_RE.sub(" ", text, count=1)
    # 去掉技术规格/年份/季号噪声
    for pattern in _NOISE_PATTERNS:
        body = pattern.sub(" ", body)

    # 先查高置信度模式（1-4）
    for pattern in _EP_PATTERNS[:4]:
        match = pattern.search(body)
        if match:
            ep = int(match.group(1))
            rev = int(match.group(2)) if match.group(2) else 1
            if 0 < ep <= 2000:
                return ParsedEpisode(raw_episode=ep, revision=rev)

    # 再查独立括号集号 [05] / [05v2]（多个括号取最后一个纯数字，避开开头的 [86] 番名数字）
    bracket_matches = list(_EP_PATTERNS[4].finditer(body))
    for match in reversed(bracket_matches):
        ep = int(match.group(1))
        rev = int(match.group(2)) if match.group(2) else 1
        if 0 < ep <= 2000:
            return ParsedEpisode(raw_episode=ep, revision=rev)

    # 最后兜底尾部独立集号
    tail_matches = list(_EP_PATTERNS[5].finditer(body))
    for match in reversed(tail_matches):
        ep = int(match.group(1))
        rev = int(match.group(2)) if match.group(2) else 1
        if 0 < ep <= 2000:
            return ParsedEpisode(raw_episode=ep, revision=rev)

    return None


def pick_best_revisions(
    candidates: list[tuple[int, int, object]],
) -> list[tuple[int, int, object]]:
    """同集多版本收敛：同一目标集号仅保留最高修订版（v2 优先于 v1）。

    输入元素为 ``(target_ep, revision, payload)``，按目标集号升序返回。
    """
    best: dict[int, tuple[int, int, object]] = {}
    for target_ep, revision, payload in candidates:
        existing = best.get(target_ep)
        if existing is None or revision > existing[1]:
            best[target_ep] = (target_ep, revision, payload)
    return [best[ep] for ep in sorted(best)]
