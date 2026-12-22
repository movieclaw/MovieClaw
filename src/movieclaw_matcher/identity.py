"""身份匹配（内核第一级）：这个种子是不是这个条目？是它的哪些单元？

信号优先级（docs/design/subscription.md 3.1）：
1. 外部 ID 精确相等（imdb/douban，详情富化带回）——免费且最可靠；
2. 别名 × 标题段**覆盖率**匹配 + 年份约束。

外部 ID **不等**同样是信号，但方向相反：走完 2 仍命中时，``IdentityMatch``
上会带一条 ``id_conflict`` 说明。内核只报告不裁决——站点的 IMDb 是上传者
手填的，填错真实存在，而误否决的代价（漏配，用户只看得到活动流水里一行字）
比错配更难被发现。裁决需要时长/体积/孪生条目等内核拿不到的上下文，交给
消费侧（docs/design/identity-confidence.md §5.2）。

覆盖率而非子串包含，源自真实误配教训：《金特务：本色回归》(김부장) 的 TMDB
泛化别名 "Mr Kim" 曾以子串命中另一部剧《The Dream Life of Mr Kim》。因此别名
必须覆盖候选"标题段"（去掉年份/季集/画质等标记后的片名部分）的大多数字符——
"mrkim" 只占 "thedreamlifeofmrkim" 的 26%，拒；真正的同名资源覆盖率接近 100%。

标题段有两个来源（subscription.md 3.1 的"正向抽取 + 反向验证"双向校验）：
1. 启发式切段：从原始 title/subtitle 按边界标记截出片名部分；
2. NER 抽取片名（attrs.titles_zh / titles_en）：边界启发式看不懂的命名靠它。
   两个来源的段走同一套覆盖率与守卫验证——NER 只负责"提名"，是否算命中
   仍由保守规则复核。

覆盖率之外还有一条"季名组合等式"（真实漏配教训：中餐厅 S10E01）：国综每季
带副标题，发布组把它并进片名——"The Chinese Restaurant Southeast Asian
Flavors" / "中餐厅·南洋拾光季"。主标题别名对这类段的覆盖率必然不达标，且
NER 的正确抽取同样是季全名（这就是该季的官方名，不是抽取错误），所以覆盖率
路线对这一类命名结构性无解。解法是引入条目自己的季名清单（media_season）：
片名段恰好等于"别名+季名"即命中——这个组合不可能属于别的作品。

保守原则：**宁可漏（返回 None，等更好的候选/更多信号），绝不静默错配**。
所有守卫（年份、短别名、类型冲突、覆盖率）都朝"多拒少错"的方向倾斜。

性能口径（「派生数据缓存与必要条件预筛」一节）：调用形态总是「一批候选 × 一批
条目」逐对判定，只取决于一方的派生数据（候选的片名段、条目的归一化别名）各算
一次挂在实例上；逐对判定先过一道 C 层子串的必要条件，绝大多数"不是这部剧"的
组合停在那里。两者都只改快慢，不改判定结论。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date
from typing import TypeVar

from movieclaw_matcher.models import IdentityMatch, MediaIdentity, TorrentCandidate
from movieclaw_matcher.seasons import EpisodeRange, SeasonBlock, SeasonMapping, normalize_unit

# 短别名守卫阈值：归一化后 ≤3 个字符的别名（Her / Up / 24 / 色戒）误报风险极高，
# 必须叠加"提取到的年份与条目年份精确相等"才允许命中
_SHORT_ALIAS_LEN = 3

# 电影年份容差：站点标注偶有上映年/资源年一年之差
_MOVIE_YEAR_TOLERANCE = 1

# 别名对标题段的最小覆盖率：低于此值说明别名只是段内一小截，多半是别的作品
_MIN_COVERAGE = 0.6

# 单部电影候选不能横跨多个发行年份。PT 合集常把首部片名和起始年放在最前，
# 例如 ``The Fast And The Furious 2001-2023``；旧逻辑会把它精确命中 2001
# 年首部电影并投递整套合集。年份范围是比“合集/Trilogy”词表更稳定的结构证据，
# 也不依赖 NER 是否恰好抽出 complete。
_MOVIE_YEAR_RANGE_RE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})\s*[-–—~～]\s*((?:19|20)\d{2})(?!\d)"
)

# 标题段边界：场景命名里片名之后的第一个标记（年份/季集/画质/发布类标记），
# 命中任一边界即认为片名部分结束
_BOUNDARY_RE = re.compile(
    r"^(19\d{2}|20\d{2}"  # 年份
    r"|s\d{1,3}(e\d{1,4})?|ep?\d{1,4}"  # S01 / S01E02 / E05 / EP05
    r"|第.{1,4}[季集话期]|全.{1,4}[季集话]"  # 中文季集标记
    r"|\d{3,4}[pi]|[24]k|uhd|fhd"  # 画质
    r"|complete|bluray|blu|remux|web|webdl|webrip|hdtv|dvdrip)$",  # 发布类标记
    re.IGNORECASE,
)

# 副标题里并列别名的分隔符（NexusPHP 惯例："中文名 / 别名2 | 类型：剧情"）
_SUBTITLE_SPLIT_RE = re.compile(r"[/|｜,，;；]")


def normalize_title(text: str) -> str:
    """匹配用归一化：NFKC（全角→半角）+ casefold + 只保留字母数字与 CJK。

    分隔符（./-/_/空格/冒号/中点）全部剔除，"Dune.Part.Two" 与 "Dune: Part Two"
    归一到同一形态。注意繁简**不**转换——别名集合本身已包含 CN/HK/TW 各地区
    写法（数据覆盖，而非规则转换）。
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in folded if ch.isalnum())


def _tokenize(text: str) -> list[str]:
    """按非字母数字切词（casefold+NFKC），保序。"""
    folded = unicodedata.normalize("NFKC", text).casefold()
    tokens: list[str] = []
    current: list[str] = []
    for ch in folded:
        if ch.isalnum():
            current.append(ch)
        elif current:
            tokens.append("".join(current))
            current = []
    if current:
        tokens.append("".join(current))
    return tokens


def _title_segment(text: str) -> str:
    """提取"片名段"：从头累积 token，遇到第一个边界标记即停。

    "The.Dream.Life.of.Mr.Kim.S01.2025.1080p" → "thedreamlifeofmrkim"。
    没有任何边界时整个文本就是片名段（覆盖率约束相应变严，符合保守原则）。
    """
    parts: list[str] = []
    for token in _tokenize(text):
        if _BOUNDARY_RE.match(token):
            break
        parts.append(token)
    return "".join(parts)


# ---------------------------------------------------------------------------
# 派生数据缓存与必要条件预筛
# ---------------------------------------------------------------------------
#
# 身份匹配的调用形态是「一批候选 × 一批条目」逐对判定：被动匹配是新种 × 全部
# 订阅，发布预测是种子索引 × 在追剧，换源是新种 × 待换源尝试。旧实现每判一对，
# 都要把候选的标题、副标题、NER 片名重新分词切段，再把条目的每个别名重新归一化。
# 这些只取决于其中一方，却被乘上了另一方的数量。候选与条目都是不可变数据类，
# 派生结果算一次挂在实例的 __dict__ 上即可（functools.cached_property 同一做法，
# frozen 只拦 __setattr__，不拦直接写 __dict__）。
#
# 在此之上再加一道**必要条件**：别名路线的三种命中——覆盖率、短别名整词、季名
# 组合等式——都要求「归一化后的别名」是某个片名字段归一化文本的连续子串。
# 片名段是字段归一化文本的前缀（逐 token 拼接到第一个边界标记为止），分词得到
# 的 token 也是它的连续片段，季名组合则以别名本身开头。所以候选的检索文本里
# 一个别名都找不到时，_match_alias 必然返回 None，可以直接判不命中，结论与逐项
# 细查完全一致；绝大多数"不是这部剧"的组合就停在这一次 C 层子串查找上。
#
# 同一份检索文本也存进 site_torrent.match_text（写入时算好），发布预测据此在
# SQLite 里预筛，只把几十行可能相关的种子交给这里细查——两处必须同一口径，
# 所以检索文本与别名子串都只在本模块定义。

_T = TypeVar("_T")
_MISSING = object()
# 检索文本的字段分隔符：不是字母数字，归一化后的别名不可能跨字段命中
MATCH_TEXT_SEPARATOR = "\x1f"


def _memo(obj: object, key: str, compute: Callable[[object], _T]) -> _T:
    """把只取决于 ``obj`` 的派生数据算一次挂在实例上（obj 须为不可变数据类）。"""
    cache = obj.__dict__
    value = cache.get(key, _MISSING)
    if value is _MISSING:
        value = cache[key] = compute(obj)
    return value  # type: ignore[return-value]


def match_text(
    title: str, subtitle: str, titles_zh: Iterable[str] = (), titles_en: Iterable[str] = ()
) -> str:
    """候选的「检索文本」：主标题、副标题、NER 中外文片名各自归一化后拼接。

    覆盖 _match_alias 的全部片名来源（片名段、NER 片名段、短别名的分词），
    是「别名子串必要条件」的判定对象，也是 site_torrent.match_text 列的取值。
    非字符串的脏值直接跳过（富化数据异常时不让它把整行拖垮）。
    """
    parts = [title, subtitle, *titles_zh, *titles_en]
    return MATCH_TEXT_SEPARATOR.join(
        normalize_title(part) for part in parts if isinstance(part, str) and part
    )


def candidate_match_text(candidate: TorrentCandidate) -> str:
    """候选的检索文本（算一次后缓存在实例上）。"""
    return _memo(
        candidate,
        "_match_text",
        lambda c: match_text(c.title, c.subtitle, c.attrs.titles_zh, c.attrs.titles_en),
    )


def alias_needles(media: MediaIdentity) -> tuple[str, ...]:
    """别名路线命中的必要条件：候选检索文本里至少要出现其中一条。

    取条目全部别名的归一化形态，去重后再去掉「包含另一条更短别名」的冗余项——
    "三体第一季" 出现时 "三体" 必然也出现，只留短的那条就够判定"有没有"。
    返回空元组表示条目没有可用别名，别名路线不可能命中。
    """
    return _memo(media, "_alias_needles", _minimal_needles)


def _minimal_needles(media: MediaIdentity) -> tuple[str, ...]:
    ordered = sorted(
        {needle for needle in (normalize_title(alias) for alias in media.aliases) if needle},
        key=len,
    )
    kept: list[str] = []
    for needle in ordered:
        if not any(shorter in needle for shorter in kept):
            kept.append(needle)
    return tuple(kept)


def may_match(candidate: TorrentCandidate, media: MediaIdentity) -> bool:
    """``match_identity`` 可能命中的必要条件：外部 ID 相等，或某个别名出现在检索文本里。

    返回 False 时 ``match_identity`` 必然返回 None；返回 True 只表示"值得细查"。
    """
    if candidate.imdb_id and media.imdb_id and candidate.imdb_id == media.imdb_id:
        return True
    if candidate.douban_id and media.douban_id and candidate.douban_id == media.douban_id:
        return True
    text = candidate_match_text(candidate)
    return any(needle in text for needle in alias_needles(media))


def _candidate_segments(candidate: TorrentCandidate) -> list[str]:
    """候选的全部可比对片名段：主标题一段 + 副标题按分隔符拆出的每段。

    副标题段同样做边界截断（"问心2 全40集" → "问心2"）。
    """
    segments: list[str] = []
    title_seg = _title_segment(candidate.title)
    if title_seg:
        segments.append(title_seg)
    for raw in _SUBTITLE_SPLIT_RE.split(candidate.subtitle):
        seg = _title_segment(raw)
        if seg:
            segments.append(seg)
    return segments


def _ner_title_segments(candidate: TorrentCandidate) -> list[str]:
    """NER 抽取片名 → 可比对片名段（"正向抽取"来源）。

    只取 titles_zh / titles_en（模型判定的片名及别名）。**不取
    title_candidates**——它自我声明是"像片名但未抽出"的噪音保险层，真实
    样本里混有嘉宾人名（"王俊凯"），拿来当片名段会给同名人物条目开误配口子。

    抽取结果同样过一遍边界截断：干净片名不受影响，万一模型把相邻的年份/
    画质 token 泄漏进 span，截断能把它修回片名本体。
    """
    segments: list[str] = []
    attrs = candidate.attrs
    for raw in (*attrs.titles_zh, *attrs.titles_en):
        seg = _title_segment(raw)
        if seg:
            segments.append(seg)
    return segments


def _match_alias(candidate: TorrentCandidate, media: MediaIdentity) -> str | None:
    """在候选的片名段里找一个覆盖率达标的条目别名；找不到返回 None。

    NER 段只参与常规别名的覆盖率比对，**短别名分支刻意不碰它**：真实样本里
    NER 偶见碎片产出（"中餐厅"被抽成"餐厅"），碎片段对长别名天然免疫
    （别名比段还长就当不了子串），但会让短别名的"整段相等"变得廉价——
    一部叫《餐厅》的剧不该因为碎片就认领《中餐厅》的种子。
    """
    # 候选的片名段、条目的季名与归一化别名都只取决于一方，各算一次缓存在实例上
    # （见「派生数据缓存与必要条件预筛」）；判定逻辑与逐对现算完全相同
    segments: list[str] = _memo(
        candidate, "_alias_segments", lambda c: _candidate_segments(c) + _ner_title_segments(c)
    )
    if not segments:
        return None
    season_titles: list[str] = _memo(
        media,
        "_season_needles",
        lambda m: [t for t in (normalize_title(s) for s in m.season_titles) if t],
    )
    tokens: set[str] | None = None  # 短别名整词判定用，懒构建
    aliases: tuple[tuple[str, str], ...] = _memo(
        media, "_alias_pairs", lambda m: tuple((a, normalize_title(a)) for a in m.aliases)
    )
    for alias, needle in aliases:
        if not needle:
            continue
        # 季名组合等式：片名段**恰好等于**"别名+已知季名"（"中餐厅"+"南洋拾光季"
        # == "中餐厅南洋拾光季"）。国综每季带副标题、发布组把它并进片名，主标题
        # 别名对这类段的覆盖率必然被稀释；而组合等式零歧义——不存在另一部作品
        # 恰好叫"<本剧别名><本剧季名>"。因为是整段精确相等（非子串），对短别名
        # 同样安全，故放在长短分支之前、对全部别名生效。
        for season_title in season_titles:
            if needle + season_title in segments:
                return alias
        if len(needle) <= _SHORT_ALIAS_LEN:
            # 短别名（Her/24/她）双重守卫：年份必须精确相等 + 必须以完整
            # token 出现（子串无法表达词边界——"her" 会命中 "Hercules"）
            if candidate.attrs.year is None or candidate.attrs.year != media.year:
                continue
            if tokens is None:
                tokens = _memo(
                    candidate,
                    "_alias_tokens",
                    lambda c: set(_tokenize(c.title)) | set(_tokenize(c.subtitle)),
                )
            if needle in tokens:
                return alias
            continue
        for segment in segments:
            if needle in segment and len(needle) >= _MIN_COVERAGE * len(segment):
                return alias
    return None


def _is_multi_year_movie_pack(candidate: TorrentCandidate) -> bool:
    """候选是否明确写了跨年份电影合集（只取决于候选，结论缓存在实例上）。"""
    return _memo(candidate, "_multi_year_movie_pack", _scan_multi_year_movie_pack)


def _scan_multi_year_movie_pack(candidate: TorrentCandidate) -> bool:
    attrs = candidate.attrs
    text = " ".join(
        (
            candidate.title,
            candidate.subtitle,
            *attrs.titles_zh,
            *attrs.titles_en,
            *attrs.title_candidates,
        )
    )
    return any(start != end for start, end in _MOVIE_YEAR_RANGE_RE.findall(text))


# ---------------------------------------------------------------------------
# 彩蛋/花絮类资源：带着正片的季集号，却不是正片（issue #1062）
# ---------------------------------------------------------------------------
#
# 国综平台给每期配「超前彩蛋」「花絮」等短视频，发布组照样编进当期的季集号：
# ``Natural High S04E01 Eggs 2026 2160p TX WEB-DL``。季集、画质、片源全都和
# 正片一样，身份匹配把它当成 S04E01，入库后还因为画质达标停止洗版——正片
# 再也不会来。所以这类标记必须在身份层就否决：它不是这一集。
#
# 两条判据都刻意收得很窄，误伤真正的一集比漏挡一个彩蛋代价更大：
#
# 1. 场景命名（主标题）：季集号之后、下一个年份/画质/片源标记之前的那段
#    「集标题」**整段**等于一个附加内容标记。``S04E01.Eggs.2026`` 命中；
#    ``S01E05.The.Bonus.Round.1080p`` 这种正常集标题不命中（整段不相等）；
#    片名段里的词（《Green Eggs and Ham》）在季集号之前，天然不参与。
#    ``S01.Extras`` 这类整季花絮包同样命中。
# 2. 中文关键词（主标题+副标题）：只认「彩蛋」「花絮」「预告片」三个歧义最小
#    的词（与入库扫描的 extras 关键词同一口径）。「加更」「纯享」「特辑」不收
#    ——国综的加更版、特辑常常就是正片的一期。前面紧跟「含/附/带/+」的是在
#    描述附带内容（"第1期 含彩蛋"），不算；整季/全集包也不查中文关键词，
#    "全12期 花絮" 是在说包里附了花絮，正片照样在。
_BONUS_EPISODE_TITLES = frozenset(
    {
        "eggs",
        "extras",
        "bonus",
        "featurette",
        "featurettes",
        "trailer",
        "trailers",
        "teaser",
        "behindthescenes",
        "makingof",
        "deletedscenes",
    }
)
_EPISODE_MARKER_RE = re.compile(r"^(s\d{1,3}(e\d{1,4})?|ep?\d{1,4})$", re.IGNORECASE)
_BONUS_ZH_RE = re.compile(r"([含附带加送+＋&及和]\s*)?(?:超前|独家|幕后)?(彩蛋|花絮|预告片)")


def _scene_bonus_marker(title: str) -> str | None:
    """主标题季集号之后的「集标题」整段是附加内容标记时返回它。"""
    tokens = _tokenize(title)
    start = next((i for i, t in enumerate(tokens) if _EPISODE_MARKER_RE.match(t)), None)
    if start is None:
        return None
    rest = tokens[start + 1 :]
    while rest and _EPISODE_MARKER_RE.match(rest[0]):
        rest = rest[1:]  # S01E01.E02 这类多集标记
    phrase: list[str] = []
    for token in rest:
        if _BOUNDARY_RE.match(token):
            break
        phrase.append(token)
    joined = "".join(phrase)
    return joined if joined in _BONUS_EPISODE_TITLES else None


def _zh_bonus_markers(candidate: TorrentCandidate) -> frozenset[str]:
    attrs = candidate.attrs
    if not attrs.episodes or attrs.complete is True:
        return frozenset()
    found = set()
    for text in (candidate.title, candidate.subtitle):
        for prefix, word in _BONUS_ZH_RE.findall(text or ""):
            if not prefix:
                found.add(word)
    return frozenset(found)


def bonus_marker(candidate: TorrentCandidate, media: MediaIdentity) -> str | None:
    """候选是彩蛋/花絮类附加内容（不是正片）时返回命中的标记，否则 None。

    只对剧集生效。中文关键词若本身就是条目别名的一部分（片名里带「彩蛋」的
    作品），对这个条目不算标记。
    """
    if media.kind != "tv":
        return None
    scene = _memo(candidate, "_scene_bonus", lambda c: _scene_bonus_marker(c.title))
    if scene is not None:
        return scene
    zh: frozenset[str] = _memo(candidate, "_zh_bonus", _zh_bonus_markers)
    for word in sorted(zh):
        if not any(word in alias for alias in media.aliases):
            return word
    return None


def match_identity(
    candidate: TorrentCandidate, media: MediaIdentity
) -> IdentityMatch | None:
    """判定候选种子是否为该条目，并给出覆盖的单元。None = 不是/无法确认。"""
    attrs = candidate.attrs

    # 类型冲突：enrich 明确判定的类型与条目不符，直接排除。
    # 注意只信 media_type 字段——电影种子可能被误提取出 seasons 噪音
    # （如 "Zombi VIII" 的罗马数字），不能拿 seasons 是否为空当类型信号。
    if attrs.media_type is not None and attrs.media_type != media.kind:
        return None

    # 单片订阅不能用跨年份合集来满足。即使合集带首部电影的 IMDb/Douban ID，
    # 也不能让精确 ID 绕过该结构守卫——当前下载/入库契约只接受一个电影单元。
    if media.kind == "movie" and _is_multi_year_movie_pack(candidate):
        return None

    # 彩蛋/花絮不是正片：季集号再对得上也不是这一集，外部 ID 相等同样不能放行
    # （站点给彩蛋种挂的就是正片的豆瓣/IMDb）。见 _BONUS_EPISODE_TITLES 注释
    if bonus_marker(candidate, media) is not None:
        return None

    # -- 信号一：外部 ID 精确相等 -------------------------------------------
    if candidate.imdb_id and media.imdb_id and candidate.imdb_id == media.imdb_id:
        return _derive_units(candidate, media, confidence="exact_id", alias=None)
    if candidate.douban_id and media.douban_id and candidate.douban_id == media.douban_id:
        return _derive_units(candidate, media, confidence="exact_id", alias=None)

    # -- 信号二：别名覆盖率匹配 + 年份约束 -----------------------------------
    # 必要条件先行：一个别名都没出现在检索文本里，别名路线必然不命中，
    # 省掉逐段覆盖率细查（见「派生数据缓存与必要条件预筛」，结论不变）
    text = candidate_match_text(candidate)
    if not any(needle in text for needle in alias_needles(media)):
        return None
    matched_alias = _match_alias(candidate, media)
    if matched_alias is None:
        return None

    if not _year_compatible(media, attrs.year):
        return None

    confidence = "title_year" if attrs.year is not None else "title_only"
    match = _derive_units(candidate, media, confidence=confidence, alias=matched_alias)
    # 走到这里说明两边的 ID 没能相等（信号一没命中）。若两边**都有** ID 而它们
    # 不同，这是一条必须带出去的反证：站点已经明确说了"这是另一部片"，而旧逻辑
    # 掉到别名匹配就当没看见。内核只报告，裁决在消费侧（见字段注释）
    if match is not None and (
        conflict := _id_conflict(candidate, media)
        or _episode_count_conflict(candidate, media, match)
    ):
        return replace(match, id_conflict=conflict)
    return match


# 各分辨率的"离谱下限"码率（Mbps）——**不是**典型下限，是典型下限的约 1/3。
# 正常发布不可能踩线（1080p 的 x265 低码压制也在 1.8 Mbps 上下），踩线的基本
# 是预告片、sample、假种，以及"片长对不上"的错配。
#
# ⚠ 需真实数据校准（docs/design/identity-confidence.md §10）：这几个数字是凭
# 经验拍的，上线先走 shadow 模式只记录不生效，看过真实触发率与误报率再说。
_BITRATE_FLOOR_MBPS = {
    "2160p": 4.0,
    "1080p": 1.5,
    "1080i": 1.5,
    "720p": 0.8,
    "576p": 0.5,
    "480p": 0.4,
}


def implied_bitrate_mbps(candidate: TorrentCandidate, runtime_minutes: int) -> float | None:
    """体积 ÷ 片长 = 隐含码率（Mbps）。体积未知或片长非正返回 None。"""
    if not candidate.size_bytes or runtime_minutes <= 0:
        return None
    return candidate.size_bytes * 8 / (runtime_minutes * 60) / 1_000_000


def implausible_for_runtime(candidate: TorrentCandidate, media: MediaIdentity) -> str | None:
    """体积与片长严重对不上时给一句中文说明；对得上或证据不足返回 None。

    这是一条**零请求**的反证：体积、片长、分辨率全都已经在手上
    （docs/design/identity-confidence.md §6）。

    刻意只做单边、极粗的判定——码率的合理区间跨度太大（编码、片源、年代都
    影响它），做成双边或贴近典型值的门禁必然误伤正常发布。踩到这条线的基本
    不是"码率偏低的正规资源"，而是预告片/sample/假种这类根本不是正片的东西。
    证据不足（片长未知、体积未知、分辨率未知）一律返回 None：不判 > 判错。

    **它抓不住同名同年错配**（§0 那个 case 隐含码率约 2.7 Mbps，远在下限之上）
    ——那需要的是"两个孪生条目谁的片长更能解释这个体积"的**相对**比较，等
    §9 的孪生探测落地后才有第二个比较对象。本函数是那件事的算术基础。

    **只对电影生效**：``runtime_minutes`` 对剧集是**单集**时长，而一个整季包的
    体积覆盖 N 集，两者根本不可比（拿单集时长去除整季体积，算出来的"码率"会
    虚高 N 倍）。剧集侧另有季集号做区分，不缺这条反证。
    """
    if media.kind != "movie" or media.runtime_minutes is None:
        return None
    floor = _BITRATE_FLOOR_MBPS.get(candidate.attrs.resolution or "")
    if floor is None:
        return None  # 分辨率未知：没有可比的基准，不判
    bitrate = implied_bitrate_mbps(candidate, media.runtime_minutes)
    if bitrate is None or bitrate >= floor:
        return None
    return (
        f"体积与片长对不上：{candidate.size_bytes / 1024**3:.1f} GB ÷ "
        f"{media.runtime_minutes} 分钟 ≈ {bitrate:.1f} Mbps，"
        f"远低于 {candidate.attrs.resolution} 的合理下限"
    )


# 极端档的两个阈值——**与 ``_BITRATE_FLOOR_MBPS`` 的性质完全不同**，不需要校准。
#
# 离谱下限本身要校准，是因为贴着它的那一档里确实有正常发布（x265 低码压制能
# 压到 1.8 Mbps 上下），拉高一点就误伤。而再除 5 之后（1080p ≈ 0.3 Mbps）已经
# 不是"码率偏低"的问题了：0.3 Mbps 的 1080p 跑 110 分钟只有 247 MB，这样的
# 正片不存在。踩到这一档的只能是预告片、sample、假种。
_ABSURD_DIVISOR = 5
# 绝对地板：**所有分辨率共用的下界**，不只是"分辨率未知时的兜底"。
#
# 只当兜底会留一个反常的洞：480p 的离谱下限 0.4 再除 5 是 0.08，比分辨率未知时
# 的 0.25 还松——同一条 0.14 Mbps 的假种，标着 1080p 会被拦，标成 720p/480p 反而
# 放行，而"标低分辨率"恰恰是假种最省事的伪装。取两者的较大值，这条线才真的是
# 它宣称的"任何分辨率的正片都不可能低于它"：0.25 Mbps 跑 110 分钟只有 206 MB，
# 而真实的 480p 正片压制在 0.5 Mbps 上下（一部片 400-700 MB）。
#
# 它同时补上这条反证最脆的入口：``implausible_for_runtime`` 在分辨率未知时
# （``floor is None``）直接放弃判断，于是真实教训里那条 113 MB 的「正片」只因为
# 恰好解析出了 1080p 才留下记录，同样的东西换个命名就查无此案。
_ABSURD_FLOOR_MBPS = 0.25


def absurdly_small_for_runtime(candidate: TorrentCandidate, media: MediaIdentity) -> str | None:
    """体积离谱到不可能是正片时给一句中文说明；否则返回 None。

    与 ``implausible_for_runtime`` 的区别**只在档位**，不在判据：那条线上还站着
    正常的低码压制，所以它要先 shadow 观察再点灯（§10.2）；这条线上只有预告片、
    sample 和假种，所以它直接生效——为一个不可能存在的正片保留"宁可不判"的
    余地，换来的是 113 MB 的预告片当正片投出去（真实教训：一部 110 分钟的电影
    收到 113 MB 的「1080p WEB-DL」，隐含码率 0.14 Mbps，是 1080p 离谱下限的
    十五分之一，而当时全链路只记录不拦截）。

    门槛取「该分辨率的离谱下限 ÷ 5」与绝对地板 ``_ABSURD_FLOOR_MBPS`` 的**较大
    值**，分辨率未知时直接用绝对地板——``implausible_for_runtime`` 在分辨率未知
    时放弃判断，那是它作为"可校准阈值"的正确保守取向，但对本函数不适用：一个
    分辨率没解析出来、码率 0.14 Mbps 的电影，缺的不是基准。

    与那条线共享的边界一样不变：**只对电影**（剧集的 ``runtime_minutes`` 是单集
    时长，与整季包的体积不可比），证据不足（片长/体积未知）一律不判。
    """
    if media.kind != "movie" or media.runtime_minutes is None:
        return None
    floor = _BITRATE_FLOOR_MBPS.get(candidate.attrs.resolution or "")
    threshold = (
        max(floor / _ABSURD_DIVISOR, _ABSURD_FLOOR_MBPS)
        if floor is not None
        else _ABSURD_FLOOR_MBPS
    )
    bitrate = implied_bitrate_mbps(candidate, media.runtime_minutes)
    if bitrate is None or bitrate >= threshold:
        return None
    resolution = candidate.attrs.resolution or "未知分辨率"
    return (
        f"体积离谱到不可能是正片：{candidate.size_bytes / 1024**3:.2f} GB ÷ "
        f"{media.runtime_minutes} 分钟 ≈ {bitrate:.2f} Mbps，"
        f"低于 {resolution} 的正片体量下限（{threshold:.2f} Mbps）"
        f"——这种体量只可能是预告片、sample 或假种"
    )


def better_explained_by_twin(
    candidate: TorrentCandidate, own_runtime: int | None, twin_runtimes: dict[int, int]
) -> int | None:
    """同名同年的几个条目里，谁的片长最能解释这个体积？返回胜出孪生的 tmdb_id。

    本条目胜出（或分不出）时返回 None——**只在能证伪时说话**。

    比单机看"隐含码率是否离谱"更有力：同一个文件、同一个编码、同一个片源，
    "该用多少码率"这个未知量在孪生之间被抵消掉一部分。

    **但它远没有强到能包打一切**——真实的分辨力比设计初稿预期的低得多。以
    §0 的现场实测：4 GB 的种子，按 210 分钟算是 2.7 Mbps、按 88 分钟算是
    6.5 Mbps，两个都落在 1080p 的合理区间内，对数距离只差 0.13（噪音级），
    本函数**返回 None**。把门槛降到能判这一档，等于对几乎每一对孪生都强行
    表态，错一半。所以它只在**一边的体积对那个片长明显说不通**时才开口
    （例如 1 GB 配 210 分钟 = 0.68 Mbps，对 1080p 根本不成立）。

    分不出就交给用户确认——那是正确的归宿，不是这条反证的失败。

    判据：取隐含码率最接近该分辨率**典型区间**的那个片长。典型值用离谱下限
    的 3 倍近似（``_BITRATE_FLOOR_MBPS`` 本身就是典型值的约 1/3），比的是
    对数距离——码率是乘性量，2 Mbps 与 8 Mbps 的差距和 8 与 32 是同一量级，
    用差值比会让高分辨率一边倒。

    要求胜者比本条目**明显更好**（对数距离差 ≥ ``_TWIN_MARGIN``）才判，
    否则宁可分不出：这条反证只用来拦，不用来选，误判的代价是漏配。
    """
    import math

    if own_runtime is None or not twin_runtimes:
        return None
    floor = _BITRATE_FLOOR_MBPS.get(candidate.attrs.resolution or "")
    if floor is None:
        return None
    typical = floor * 3

    def distance(runtime: int) -> float | None:
        bitrate = implied_bitrate_mbps(candidate, runtime)
        if bitrate is None or bitrate <= 0:
            return None
        return abs(math.log(bitrate / typical))

    own = distance(own_runtime)
    if own is None:
        return None
    scored = [
        (dist, tmdb_id)
        for tmdb_id, runtime in sorted(twin_runtimes.items())
        if runtime and (dist := distance(runtime)) is not None
    ]
    if not scored:
        return None
    best_distance, best_id = min(scored)
    return best_id if own - best_distance >= _TWIN_MARGIN else None


# 孪生判别的最小说服力：两者的对数距离差要到这个量级才敢判。ln(2)≈0.69 相当于
# "一边的隐含码率离典型值差了两倍、另一边没有"。⚠ 待校准（§10）。
_TWIN_MARGIN = 0.69


def _id_conflict(candidate: TorrentCandidate, media: MediaIdentity) -> str | None:
    """两边都有外部 ID 且不相等时，给一句可直接进活动流水的中文说明。

    只在信号一未命中后调用：任一 ID 相等即已按 exact_id 返回，那种情况下
    另一个 ID 对不上是数据噪音（站点两个链接贴串行），不构成反证。
    """
    if candidate.imdb_id and media.imdb_id and candidate.imdb_id != media.imdb_id:
        return f"站点标注 IMDb {candidate.imdb_id}，本条目是 {media.imdb_id}"
    if candidate.douban_id and media.douban_id and candidate.douban_id != media.douban_id:
        return f"站点标注豆瓣 {candidate.douban_id}，本条目是 {media.douban_id}"
    return None


# 声明总集数不足发布前已播集数的这个比例才算反证：播出版与网络版、合并/拆分
# 集常差几集（36 vs 40），差到 8 vs 13 才说明是另一部剧
_DECLARED_TOTAL_MIN_RATIO = 0.8


def _episode_count_conflict(
    candidate: TorrentCandidate, media: MediaIdentity, match: IdentityMatch
) -> str | None:
    """包种子声明「全 N 集」，条目该季在发布前却已播出远多于 N 集：同名另一部剧。

    真实教训：2004 年 13 集纪录片《楼梯杀妻案》的订阅，被标题不带年份的
    「The Staircase S01 … 全8集」（2022 年 HBO 同名剧）仅凭片名匹配，8 集错片
    入库、另 5 集永远对账不上。只数**发布前已播出**的集：TMDB 少录集数
    （#640）或季还没播完都不会误判。标题年份与该季播出年份吻合时也不判——
    综艺的平台剪辑版常比 TMDB 少几期（中餐厅 2024 S08 全8集 vs 12 期），
    那是同一季；同名他剧要么不写年份，要么写的是它自己的年份。
    """
    total = match.declared_total
    if not total or not media.aired_episodes:
        return None
    if len(match.pack_seasons) == 1:
        season = next(iter(match.pack_seasons))
    elif match.is_complete_series:
        regular = {s for s, _ in media.aired_episodes if s != 0}
        if len(regular) != 1:
            return None  # 多季剧的"全 N 集"说不清是哪季的
        season = next(iter(regular))
    else:
        return None
    cutoff = candidate.publish_time.date() if candidate.publish_time else date.today()
    aired = [day for s, day in media.aired_episodes if s == season and day <= cutoff]
    if total >= len(aired) * _DECLARED_TOTAL_MIN_RATIO:
        return None
    year = candidate.attrs.year
    if year is not None and min(aired).year - 1 <= year <= max(aired).year + 1:
        return None
    return f"资源声明全 {total} 集，本条目第 {season} 季在其发布前已播出 {len(aired)} 集"


def _year_compatible(media: MediaIdentity, torrent_year: int | None) -> bool:
    """年份约束（按类型分别处理）。

    - 电影：标题匹配必须有年份佐证——种子年份缺失直接拒（电影场景命名
      几乎必带年份，缺失本身就可疑）；有则容差 ±1。
    - 剧集：种子年份通常是"当季年份"而非首播年（HotD S02 标 2024，首播 2022），
      只做下限校验：早于首播前一年的必是别的作品。年份缺失放行（剧集单集
      命名常不带年，季集约束在消费侧兜底）。
    """
    if media.year is None:
        return True  # 条目自身无年份（罕见），无从约束
    if media.kind == "movie":
        if torrent_year is None:
            return False
        return abs(torrent_year - media.year) <= _MOVIE_YEAR_TOLERANCE
    if torrent_year is None:
        return True
    return torrent_year >= media.year - 1


def _season_block(media: MediaIdentity, site_season: int) -> tuple[int, int, int] | None:
    """站点季号 → (TMDB 季号, 起始集, 结束集)；没命中映射返回 None。

    只在**站点季号不在 ``media.season_numbers`` 里**时调用（见 ``_derive_units``）：
    普通剧的站点季号本来就在季列表里，永远不会走到这里——这是"普通剧零影响"
    的结构性保证，不是靠阈值调出来的（docs/design/subscription-season-split.md §2）。
    """
    for block_site, tmdb_season, start, end in media.season_blocks:
        if block_site == site_season:
            return tmdb_season, start, end
    return None


def _derive_units(
    candidate: TorrentCandidate,
    media: MediaIdentity,
    *,
    confidence: str,
    alias: str | None,
) -> IdentityMatch | None:
    """从 enrich 属性推导覆盖单元。身份成立但单元无法落定时返回 None（不可用）。

    站点季号归一（issue #1155）：当解析出的季号**不在** ``media.season_numbers``
    里、却命中 ``media.season_blocks`` 时，把它换算成 TMDB 的显式集列表。
    ``pack_seasons`` 必须置空——保留 ``{1}`` 会让 S02 包把第 1–12 集也标成
    已覆盖（那些集早就下过了）。``season_blocks`` 来自落库映射，TMDB 真实
    存在的季号早在落库前就被剔除，这里不会把真 S02 换算掉。
    """
    attrs = candidate.attrs

    if media.kind == "movie":
        return IdentityMatch(
            episodes=frozenset({(0, 0)}),
            confidence=confidence,
            matched_alias=alias,
        )

    seasons = attrs.seasons
    episodes = attrs.episodes
    # 明确标注全集、或有季无集，都是 pack：一个种子覆盖一批单元
    # （enrich v5 起"全 N 集"不再展开集列表，走 complete + 有季无集分支）
    is_pack = attrs.complete is True or (bool(seasons) and not episodes)

    if episodes:
        if len(seasons) == 1:
            season = seasons[0]
        elif not seasons:
            # 无季号的集：仅单正季剧可安全推断为该季，多季剧太歧义、放弃
            regular = [n for n in media.season_numbers if n != 0]
            if len(regular) != 1:
                return None
            season = regular[0]
        else:
            # 多季 + 集号无法确定季集配对（尤其 S21E01-S22E02）。降级为
            # 多季整包会把每季全部缺口都当成覆盖；保持不可用，不猜。
            return None
        if media.episode_ranges:
            mapping = SeasonMapping(
                episode_ranges=tuple(
                    EpisodeRange(tmdb_season, start, end)
                    for tmdb_season, start, end in media.episode_ranges
                )
            )
            translated = [normalize_unit(mapping, season, episode) for episode in episodes]
            reasons = {item.reason for item in translated if item.reason}
            if reasons:
                return IdentityMatch(
                    confidence=confidence,
                    matched_alias=alias,
                    site_seasons=frozenset({season}),
                    unit_rejection=sorted(reasons)[0],
                )
            units = frozenset(item.unit for item in translated if item.unit is not None)
            normalized = any(item.mode != "literal" for item in translated)
            return IdentityMatch(
                episodes=units,
                is_pack=is_pack,
                confidence=confidence,
                matched_alias=alias,
                season_normalized=normalized,
                site_seasons=frozenset({season}) if normalized else frozenset(),
            )
        if (
            season not in media.season_numbers
            and (block := _season_block(media, season)) is not None
        ):
            tmdb_season, start, end = block
            mapping = SeasonMapping(
                blocks=(
                    SeasonBlock(site_season=season, season=tmdb_season, start=start, end=end),
                )
            )
            translated = [normalize_unit(mapping, season, episode) for episode in episodes]
            reasons = {item.reason for item in translated if item.reason}
            if reasons:
                return IdentityMatch(
                    confidence=confidence,
                    matched_alias=alias,
                    site_seasons=frozenset({season}),
                    unit_rejection=sorted(reasons)[0],
                )
            # E00 不换算：normalize_unit 在 episode_ranges 为空时原样保留 (season, 0)
            units = frozenset(item.unit for item in translated if item.unit is not None)
            return IdentityMatch(
                episodes=units,
                is_pack=is_pack,
                confidence=confidence,
                matched_alias=alias,
                season_normalized=True,
                site_seasons=frozenset({season}),
            )
        return IdentityMatch(
            episodes=frozenset((season, e) for e in episodes),
            is_pack=is_pack,
            confidence=confidence,
            matched_alias=alias,
        )

    if seasons:
        if len(seasons) == 1 and seasons[0] not in media.season_numbers:
            block = _season_block(media, seasons[0])
            if block is not None:
                tmdb_season, start, end = block
                total = attrs.episodes_total
                # 集号上界：声明了「全 N 集」就按偏移后的声明总数截断——包里不可能
                # 有第 N+1 集，「全 5 集」只认 E13–E17；声明比块长时照样延伸，兜住
                # TMDB 少录的占位集（#640）。没声明就到块终点
                upper = start - 1 + total if total else end
                return IdentityMatch(
                    episodes=frozenset(
                        (tmdb_season, episode) for episode in range(start, upper + 1)
                    ),
                    is_pack=True,
                    # 必须置空：保留 {1} 会把第 1–12 集也标成已覆盖
                    pack_seasons=frozenset(),
                    confidence=confidence,
                    matched_alias=alias,
                    declared_total=total,
                    season_normalized=True,
                    site_seasons=frozenset({seasons[0]}),
                    # 这些集是整季包平移出来的、不是标题写明的：覆盖时按整季包语义
                    normalized_pack=True,
                )
        return IdentityMatch(
            pack_seasons=frozenset(seasons),
            is_pack=True,
            confidence=confidence,
            matched_alias=alias,
            declared_total=attrs.episodes_total,
        )

    if attrs.complete is True:
        return IdentityMatch(
            is_complete_series=True,
            is_pack=True,
            confidence=confidence,
            matched_alias=alias,
            declared_total=attrs.episodes_total,
        )

    # 剧集但没有任何季集信息：身份可能成立，但落不到具体单元，不可用
    return None
