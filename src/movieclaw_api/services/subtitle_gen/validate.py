"""译文机检：Netflix 简中规范的可机检部分（subtitle-ai-translate.md §3.3/§3.5）。

折行/标点/数字是规则活，不劳模型；CPS 超标率与术语一致性只统计入报告
（时长是参考字幕定的，翻译只能靠压缩表达，超标率是"浓缩力"的量化）。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal

from movieclaw_api.services.subtitle_gen.extract import SubEvent

LINE_LIMIT = 16  # Netflix 简中：每行 ≤16 字
CPS_LIMIT = 9.0  # 成人简中内容 ≤9 字/秒
_EAST_ASIAN_LANGUAGES = {"chs", "cht", "chi", "jpn", "kor"}
_CHINESE_LANGUAGES = {"chs", "cht", "chi"}

# 折行断点偏好：标点/空格之后断，读起来才不别扭
_BREAK_CHARS = " ，。！？…、；：,!?"
_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


def line_limit(language: str) -> int:
    """返回单行建议容量；拉丁/西里尔文字按播放器通行的较宽行长处理。"""
    return 18 if language in _EAST_ASIAN_LANGUAGES else 42


def reading_speed_limit(language: str) -> float:
    """不同书写体系不能共用简中的 9 字/秒阈值。"""
    if language in {"chs", "cht", "chi", "jpn"}:
        return 9.0
    if language == "kor":
        return 12.0
    return 17.0


def clean_punctuation(text: str, language: str = "chs") -> str:
    """简中字幕标点铁律的机械清理（§3.3）：

    - 句尾句号/逗号删除（含半角），省略号/问叹号保留；
    - 句中全角逗号/句号 → 空格（Netflix：停顿用空格）；
    - 全角数字 → 半角；禁 !?/?? 组合收敛为单个。
    """
    text = text.translate(_FULLWIDTH_DIGITS)
    if language not in _CHINESE_LANGUAGES:
        # 英语、法语等语言的逗号和句号承载语法，不能套用简中规则删除。
        return text.strip()
    text = re.sub(r"[！!？?]{2,}", lambda m: m.group(0)[0], text)
    text = re.sub(r"[，。,]+(?=\s|$)", "", text)  # 行尾（含折行前）
    text = re.sub(r"[，。](?=.)", " ", text)
    return re.sub(r" {2,}", " ", text).strip()


def _visible_len(text: str) -> int:
    return len(text.replace(" ", "").replace("\n", ""))


def fold_line(text: str, limit: int = LINE_LIMIT) -> str:
    """超过行长的单行文本折成至多两行（断点找标点/空格，找不到取中点）。

    两行仍超长不截断（宁超不丢，§3.4 铁律），由 CPS/超长统计呈现问题。
    """
    text = text.strip()
    if len(text) <= limit or "\n" in text:
        return text
    # 在 [limit//2, limit] 里找最靠右的断点字符；没有就硬切中点附近
    cut = -1
    for i in range(min(limit, len(text) - 1), max(limit // 2 - 1, 0), -1):
        if text[i - 1] in _BREAK_CHARS:
            cut = i
            break
    if cut <= 0:
        cut = min(limit, (len(text) + 1) // 2)
    first, rest = text[:cut].rstrip(), text[cut:].lstrip()
    if not rest:
        return first
    return f"{first}\n{rest}"


@dataclass
class QualityReport:
    """机检结论（任务报告呈现，§3.5）。"""

    event_count: int = 0
    cps_overrun: int = 0  # 译文超读速的事件数（双语只看第一行译文）
    secondary_cps_overrun: int = 0  # 双语第二行超读速的事件数，不归译文质量
    overlong: int = 0  # 折行后仍超两行容量（>32 字）的事件数
    kept_original: int = 0  # 翻译失败保留原文的事件数
    compressed: int = 0  # 超读速二次压缩成功的事件数（"浓缩优先"闭环）
    glossary_usage: dict[str, int] = field(default_factory=dict)  # 译名 → 出现次数

    @property
    def cps_overrun_rate(self) -> float:
        return self.cps_overrun / self.event_count if self.event_count else 0.0


def _reading_overrun(
    text: str,
    duration_s: float,
    language: str,
    fixed_limit: float | None = None,
) -> bool:
    limit = fixed_limit or reading_speed_limit(language)
    return _visible_len(text) / duration_s > limit


def _target_text(text: str, secondary_language: str | None) -> str:
    """译文部分：双语第一行是目标语言，第二行（通常是原文语言）不归翻译考核。"""
    if secondary_language is None:
        return text
    return (text.splitlines() or [""])[0]


def overrun_indices(
    events: list[SubEvent],
    limit: float | None = None,
    *,
    target_language: str = "chs",
    secondary_language: str | None = None,
) -> list[int]:
    """超读速事件的下标表（二次压缩的输入）。"""
    out: list[int] = []
    for i, (start, end, text) in enumerate(events):
        duration_s = max((end - start) / 1000, 0.001)
        if _reading_overrun(
            _target_text(text, secondary_language),
            duration_s,
            target_language,
            fixed_limit=limit,
        ):
            out.append(i)
    return out


def finalize_events(
    events: list[SubEvent],
    glossary: dict[str, str] | None = None,
    *,
    target_language: str = "chs",
    secondary_language: str | None = None,
    preserved_source_line: Literal[0, 1] | None = None,
) -> tuple[list[SubEvent], QualityReport]:
    """标点清理 + 折行 + 统计，产出可落盘事件与机检报告。"""
    report = QualityReport(event_count=len(events))
    out: list[SubEvent] = []
    for start, end, text in events:
        if secondary_language is not None:
            # 双语的换行表达语种顺序，不能再交给单语折行器重排。
            # 保留单语源行时，源行及块失败回退的单行原文绕过终检标点改写，
            # 只清理模型译出的另一行；具体长度由提示词约束，机检只报告不截断。
            languages = (target_language, secondary_language)
            lines = text.splitlines()
            if preserved_source_line is not None and len(lines) == 1:
                cleaned = lines[0]
            else:
                cleaned_lines = [
                    line
                    if preserved_source_line is not None and idx == preserved_source_line
                    else clean_punctuation(line, language)
                    for idx, (line, language) in enumerate(zip(lines, languages, strict=False))
                ]
                cleaned = "\n".join(cleaned_lines)
        else:
            cleaned = fold_line(
                clean_punctuation(text, target_language),
                line_limit(target_language),
            )
        duration_s = max((end - start) / 1000, 0.001)
        if _reading_overrun(_target_text(cleaned, secondary_language), duration_s, target_language):
            report.cps_overrun += 1
        if secondary_language is not None:
            second_line = cleaned.splitlines()[1:2]
            if second_line and _reading_overrun(second_line[0], duration_s, secondary_language):
                report.secondary_cps_overrun += 1
        if secondary_language is None:
            overlong = _visible_len(cleaned) > line_limit(target_language) * 2
        else:
            overlong = any(
                _visible_len(line) > line_limit(language)
                for line, language in zip(
                    cleaned.splitlines(),
                    (target_language, secondary_language),
                    strict=False,
                )
            )
        if overlong:
            report.overlong += 1
        out.append((start, end, cleaned))
    for dst in (glossary or {}).values():
        if not dst:
            continue
        report.glossary_usage[dst] = sum(t.count(dst) for _, _, t in out)
    return out, report


_CJK = re.compile(r"[一-鿿]")


def looks_translated(text: str, target_language: str) -> bool:
    """漏翻检测（§3.5 机检）：目标是中文时，译文行必须含 CJK 字符。

    纯数字/纯标点/专有名词行放过（无 ASCII 字母才要求 CJK）。
    """
    if not target_language.startswith("ch") and target_language != "chi":
        return True  # 非中文目标 v1 不做语言判定
    if _CJK.search(text):
        return True
    return not re.search(r"[A-Za-z]{4,}", text)  # 长英文串且无中文 = 疑似漏翻


# ---------------------------------------------------------------------------
# 块内逐 cue 对应与段尾覆盖校验（#1361）
# ---------------------------------------------------------------------------

_LATIN_CYRILLIC_WORD_RE = re.compile(r"[a-z\u00c0-\u024f\u0400-\u04ff]{2,}")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af\u0e00-\u0e7f]")
_KANA_CHAR_RE = re.compile(r"[\u3040-\u30ff]")
_HANGUL_CHAR_RE = re.compile(r"[\uac00-\ud7af]")
_CYRILLIC_CHAR_RE = re.compile(r"[\u0400-\u04ff]")
_THAI_CHAR_RE = re.compile(r"[\u0e00-\u0e7f]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-z\u00c0-\u024f]")
_ALNUM_CHAR_RE = re.compile(r"[A-Za-z0-9\u00c0-\u024f\u0400-\u04ff]")
_SIGNIFICANT_NUM_RE = re.compile(r"(?<!\d)\d{2,}(?:[:.,]\d+)*(?!\d)")
_SFX_BRACKET_RE = re.compile(r"\[[^\]]+\]|【[^】]+】")


@dataclass(frozen=True)
class BlockAlignmentResult:
    """块内逐 cue 对应与段尾覆盖校验结论。"""

    ok: bool
    reason: str | None = None
    misaligned_indices: tuple[int, ...] = ()
    missing_tail_indices: tuple[int, ...] = ()


def _lexical_tokens(text: str) -> Counter[str]:
    lowered = text.lower().replace("’", "'")
    tokens = _LATIN_CYRILLIC_WORD_RE.findall(lowered)
    tokens.extend(_CJK_CHAR_RE.findall(lowered))
    return Counter(tokens)


def _token_dice(a: Counter[str], b: Counter[str]) -> float:
    total = sum(a.values()) + sum(b.values())
    if total == 0:
        return 0.0
    return (2.0 * sum((a & b).values())) / total


def _dominant_script(texts: list[str]) -> str | None:
    joined = "\n".join(texts)
    kana = len(_KANA_CHAR_RE.findall(joined))
    hangul = len(_HANGUL_CHAR_RE.findall(joined))
    han = len(_CJK.findall(joined))
    cyrillic = len(_CYRILLIC_CHAR_RE.findall(joined))
    thai = len(_THAI_CHAR_RE.findall(joined))
    latin = len(_LATIN_CHAR_RE.findall(joined))
    if kana >= 2 and kana >= (kana + han) * 0.1:
        return "kana"
    counts = {
        "latin": latin,
        "han": han,
        "hangul": hangul,
        "cyrillic": cyrillic,
        "thai": thai,
    }
    best_script, best_count = max(counts.items(), key=lambda item: item[1])
    return best_script if best_count >= 2 else None


def _language_script(language: str) -> str:
    if language in _CHINESE_LANGUAGES:
        return "han"
    if language == "jpn":
        return "kana"
    if language == "kor":
        return "hangul"
    if language == "rus":
        return "cyrillic"
    if language == "tha":
        return "thai"
    return "latin"


def _max_consecutive_run(indices: list[int], ordered_pool: list[int]) -> int:
    if not indices:
        return 0
    flagged = set(indices)
    best = 0
    cur = 0
    for idx in ordered_pool:
        if idx in flagged:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def _check_same_language_alignment(
    sources: list[str],
    candidate_lines: list[str],
    candidate_language: str,
) -> BlockAlignmentResult | None:
    """非保源双语模式下，若某输出行与源文同语种，校验逐 cue 对应与段尾覆盖。

    若输出行不镜像源文（例如第三语翻译或样本过短），返回 None 跳过。
    """
    n = len(sources)
    if n < 3:
        return None
    if _dominant_script(sources) != _language_script(candidate_language):
        return None

    src_tokens = [_lexical_tokens(s) for s in sources]
    out_tokens = [_lexical_tokens(t) for t in candidate_lines]
    informative = [k for k in range(n) if sum(src_tokens[k].values()) >= 2]
    if len(informative) < 3:
        return None

    mirror_hits = 0
    for k in range(n):
        if sum(out_tokens[k].values()) < 2:
            continue
        best_any = max(_token_dice(src_tokens[j], out_tokens[k]) for j in informative)
        if best_any >= 0.45:
            mirror_hits += 1
    if mirror_hits < max(3, int(len(informative) * 0.40)):
        return None

    shifted: list[int] = []
    unmatched: list[int] = []
    for k in informative:
        self_sim = _token_dice(src_tokens[k], out_tokens[k])
        best_other = max(
            (_token_dice(src_tokens[j], out_tokens[k]) for j in informative if j != k),
            default=0.0,
        )
        if self_sim < 0.35 and best_other >= 0.45 and best_other >= self_sim + 0.20:
            shifted.append(k)
        if self_sim < 0.20:
            unmatched.append(k)

    tail_size = min(5, max(2, n // 8), max(1, n // 3))
    tail_informative = [k for k in informative if k >= n - tail_size]
    missing_tail: list[int] = []
    for k in tail_informative:
        best_cover = max(_token_dice(src_tokens[k], out_tokens[m]) for m in range(max(0, k - 1), n))
        if best_cover < 0.30:
            missing_tail.append(k)

    shifted_run = _max_consecutive_run(shifted, informative)
    unmatched_run = _max_consecutive_run(unmatched, informative)
    shift_failed = (
        len(shifted) >= 2
        and (
            len(shifted) >= 3
            or shifted_run >= 2
            or len(shifted) / len(informative) >= 0.20
        )
    ) or (
        unmatched_run >= (3 if n < 15 else 4)
        and (bool(shifted) or len(unmatched) / len(informative) >= 0.35)
    )
    last_tail_shifted = (
        (n - 1) in missing_tail
        and _token_dice(src_tokens[n - 1], out_tokens[n - 1]) < 0.20
        and max(
            (_token_dice(src_tokens[j], out_tokens[n - 1]) for j in informative if j < n - 1),
            default=0.0,
        )
        >= 0.45
    )
    tail_failed = len(missing_tail) >= 2 or (
        bool(missing_tail) and (bool(shifted) or last_tail_shifted)
    )

    if shift_failed or tail_failed:
        if shift_failed and tail_failed:
            reason = (
                # i18n-ignore: model prompt body and internal retry diagnostics
                f"块内原文行与源条目错位（{len(shifted)} 条偏移，段尾漏 {len(missing_tail)} 条）"
            )
        elif shift_failed:
            # i18n-ignore: model prompt body and internal retry diagnostics
            reason = f"块内原文行与源条目错位（{len(shifted)} 条与相邻源条更匹配）"
        else:
            # i18n-ignore: model prompt body and internal retry diagnostics
            reason = f"段尾漏句（段尾 {len(missing_tail)} 条源对白未覆盖）"
        return BlockAlignmentResult(
            ok=False,
            reason=reason,
            misaligned_indices=tuple(shifted),
            missing_tail_indices=tuple(missing_tail),
        )
    return BlockAlignmentResult(ok=True)


def _contains_term(text: str, term: str) -> bool:
    if re.fullmatch(r"[A-Za-z0-9 .'\-]+", term):
        return bool(re.search(rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])", text, re.IGNORECASE))
    return term in text


def _extract_significant_numbers(text: str) -> set[str]:
    return set(_SIGNIFICANT_NUM_RE.findall(text.translate(_FULLWIDTH_DIGITS)))


def _info_len(text: str) -> float:
    return 2.5 * len(_CJK_CHAR_RE.findall(text)) + float(len(_ALNUM_CHAR_RE.findall(text)))


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 4:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]
    denom = math.sqrt(sum(v * v for v in dx) * sum(v * v for v in dy))
    if denom <= 1e-9:
        return None
    return sum(a * b for a, b in zip(dx, dy, strict=False)) / denom


def _coeff_variation(xs: list[float]) -> float:
    if not xs:
        return 0.0
    mean = sum(xs) / len(xs)
    if mean <= 1e-9:
        return 0.0
    variance = sum((x - mean) ** 2 for x in xs) / len(xs)
    return math.sqrt(variance) / mean


def _length_shift_lag(
    src_lens: list[float],
    out_lens: list[float],
    *,
    max_r0: float,
    min_best_r: float,
    min_delta: float,
) -> int | None:
    m = len(src_lens)
    if m < 8 or _coeff_variation(src_lens) < 0.30 or _coeff_variation(out_lens) < 0.25:
        return None
    r0 = _pearson(src_lens, out_lens)
    if r0 is None or r0 >= max_r0:
        return None
    best_lag: int | None = None
    best_r = -1.0
    min_overlap = max(6, m // 2)
    for lag in range(-5, 6):
        if lag == 0:
            continue
        if lag > 0:
            if m - lag < min_overlap:
                continue
            r = _pearson(src_lens[: m - lag], out_lens[lag:])
        else:
            if m + lag < min_overlap:
                continue
            r = _pearson(src_lens[-lag:], out_lens[: m + lag])
        if r is not None and r > best_r:
            best_r = r
            best_lag = lag
    if best_lag is not None and best_r >= min_best_r and (best_r - r0) >= min_delta:
        return best_lag
    return None


def _check_cross_lingual_alignment(
    sources: list[str],
    translated: list[str],
    *,
    glossary: dict[str, str] | None = None,
    cue_indices: list[int] | None = None,
) -> BlockAlignmentResult:
    """跨语种逐 cue 对应与段尾覆盖校验（覆盖保源双语、单语与第三语场景）。"""
    n = len(sources)
    if n < 4:
        return BlockAlignmentResult(ok=True)
    tail_size = min(5, max(3, n // 8), max(1, n // 3))
    tail_start = n - tail_size

    hard_aligned: set[int] = set()
    hard_shifted: dict[int, int] = {}
    hard_missing_tail: set[int] = set()

    def _record_anchor_sets(src_hits: list[int], out_hits: list[int]) -> None:
        if not src_hits:
            return
        src_set = set(src_hits)
        out_set = set(out_hits)
        for k in src_hits:
            if k in out_set:
                hard_aligned.add(k)
                hard_shifted.pop(k, None)
                hard_missing_tail.discard(k)
                continue
            other_outs = [o for o in out_hits if o not in src_set and 1 <= abs(o - k) <= 12]
            if other_outs:
                closest = min(other_outs, key=lambda o: abs(o - k))
                if k not in hard_aligned:
                    hard_shifted[k] = closest
            elif k >= tail_start and not any(o >= k for o in out_hits):
                if k not in hard_aligned:
                    hard_missing_tail.add(k)

    # 1) 术语表锚点
    for src_term, dst_term in (glossary or {}).items():
        s_term = src_term.strip()
        d_term = dst_term.strip()
        if len(s_term) < 2 or len(d_term) < 2:
            continue
        s_hits = [k for k, text in enumerate(sources) if _contains_term(text, s_term)]
        if not s_hits:
            continue
        t_hits = [k for k, text in enumerate(translated) if _contains_term(text, d_term)]
        _record_anchor_sets(s_hits, t_hits)

    # 2) 显式数字锚点（>=2 位数字，如年份/编号/门牌/时刻）
    # 若输出逐条自带自身 cue 序号（如合成测试桩「译12」而源文不含 12），跳过数字锚点避免误判。
    src_nums = [_extract_significant_numbers(s) for s in sources]
    out_nums = [_extract_significant_numbers(t) for t in translated]
    indices = cue_indices if cue_indices is not None and len(cue_indices) == n else list(range(n))
    self_index_echoes = sum(
        1
        for k in range(n)
        if str(indices[k]) in out_nums[k] and str(indices[k]) not in src_nums[k]
    )
    if self_index_echoes < 4:
        all_nums = {num for nums in src_nums for num in nums}
        for num in all_nums:
            s_hits = [k for k, nums in enumerate(src_nums) if num in nums]
            t_hits = [k for k, nums in enumerate(out_nums) if num in nums]
            _record_anchor_sets(s_hits, t_hits)

    # 3) [音效] 类方括号标记锚点
    src_sfx = [k for k, s in enumerate(sources) if _SFX_BRACKET_RE.search(s)]
    if 1 <= len(src_sfx) <= max(1, n // 3):
        out_sfx = [k for k, t in enumerate(translated) if _SFX_BRACKET_RE.search(t)]
        _record_anchor_sets(src_sfx, out_sfx)

    pos_shifts = [(s, o) for s, o in hard_shifted.items() if o > s]
    neg_shifts = [(s, o) for s, o in hard_shifted.items() if o < s]
    last_aligned = max(hard_aligned, default=-1)
    anchor_shift_failed = (
        (len(hard_shifted) >= 2 and len(hard_shifted) > len(hard_aligned))
        or (
            len(pos_shifts) >= 2
            and (bool(hard_missing_tail) or all(s > last_aligned for s, _ in pos_shifts))
        )
        or (len(neg_shifts) >= 2 and all(s > last_aligned for s, _ in neg_shifts))
        or (len(pos_shifts) >= 1 and len(hard_missing_tail) >= 1)
    )
    anchor_tail_failed = len(hard_missing_tail) >= 2 and (
        len(hard_aligned) >= 1 or len(hard_shifted) >= 1
    )

    # 4) 问句分布系统性偏移（? / ？）
    src_q = [k for k, s in enumerate(sources) if "?" in s or "？" in s]
    out_q = [k for k, t in enumerate(translated) if "?" in t or "？" in t]
    q_shift_failed = False
    q_shifted_indices: list[int] = []
    if len(src_q) >= 3 and len(src_q) <= int(n * 0.6) and out_q:
        src_q_set = set(src_q)
        out_q_set = set(out_q)
        aligned_q = sum(1 for k in src_q if k in out_q_set)
        max_lag = min(12, n // 2)
        best_lag_q = 0
        best_lag_val = 0
        for lag in range(-min(6, n // 2), max_lag + 1):
            if lag == 0:
                continue
            hits = sum(1 for k in src_q if (k + lag) in out_q_set)
            if hits > best_lag_q:
                best_lag_q = hits
                best_lag_val = lag
        # 递增偏移（如 +1 -> +2 -> +4）用单调正向匹配覆盖
        used_out: set[int] = set()
        mono_pairs: list[tuple[int, int]] = []
        for k in src_q:
            if k in out_q_set:
                continue
            cand = [
                o
                for o in out_q
                if o not in used_out and o not in src_q_set and 1 <= o - k <= 10
            ]
            if cand:
                used_out.add(cand[0])
                mono_pairs.append((k, cand[0]))
        best_shifted_q = max(best_lag_q, len(mono_pairs))
        if aligned_q <= len(src_q) * 0.35 and best_shifted_q >= max(
            3, math.ceil(len(src_q) * 0.65)
        ):
            q_shift_failed = True
            if len(mono_pairs) >= best_lag_q:
                q_shifted_indices = [k for k, _ in mono_pairs]
            else:
                q_shifted_indices = [k for k in src_q if (k + best_lag_val) in out_q_set]

    # 5) 句长轮廓滞后相关性偏移（无术语/数字锚点时的兜底）
    src_lens = [_info_len(s) for s in sources]
    out_lens = [_info_len(t) for t in translated]
    len_lag = _length_shift_lag(
        src_lens, out_lens, max_r0=0.30, min_best_r=0.65, min_delta=0.40
    )
    if len_lag is None and n >= 16:
        mid = n // 2
        len_lag = _length_shift_lag(
            src_lens[mid:], out_lens[mid:], max_r0=0.20, min_best_r=0.70, min_delta=0.45
        )

    if anchor_shift_failed or anchor_tail_failed or q_shift_failed or len_lag is not None:
        misaligned = sorted(set(hard_shifted) | set(q_shifted_indices))
        missing_tail = set(hard_missing_tail)
        if len_lag is not None and len_lag > 0:
            missing_tail.update(range(max(0, n - len_lag), n))
        parts: list[str] = []
        if anchor_shift_failed:
            # i18n-ignore: model prompt body and internal retry diagnostics
            parts.append(f"锚点偏移 {len(hard_shifted)} 处")
        if anchor_tail_failed or missing_tail:
            # i18n-ignore: model prompt body and internal retry diagnostics
            parts.append(f"段尾疑漏 {len(missing_tail)} 条")
        if q_shift_failed:
            # i18n-ignore: model prompt body and internal retry diagnostics
            parts.append("问句位置系统性偏移")
        if len_lag is not None:
            # i18n-ignore: model prompt body and internal retry diagnostics
            parts.append(f"句长轮廓滞后偏移 {len_lag:+d} 条")
        # i18n-ignore: model prompt body and internal retry diagnostics
        reason = "块内译文与源条目对应异常（" + "，".join(parts) + "）"
        return BlockAlignmentResult(
            ok=False,
            reason=reason,
            misaligned_indices=tuple(misaligned),
            missing_tail_indices=tuple(sorted(missing_tail)),
        )
    return BlockAlignmentResult(ok=True)


def check_block_alignment(
    sources: list[str],
    translations: list[str],
    *,
    target_language: str,
    secondary_language: str | None = None,
    preserved_source_line: Literal[0, 1] | None = None,
    glossary: dict[str, str] | None = None,
    cue_indices: list[int] | None = None,
) -> BlockAlignmentResult:
    """校验单块译文的逐 cue 对应与段尾覆盖（不依赖额外模型调用）。"""
    if len(sources) != len(translations) or not sources:
        return BlockAlignmentResult(ok=True)

    if secondary_language is None:
        return _check_cross_lingual_alignment(
            sources, translations, glossary=glossary, cue_indices=cue_indices
        )

    split_lines = [t.splitlines() for t in translations]
    if preserved_source_line is not None:
        translated_idx = 1 - preserved_source_line
        model_lines = [
            lines[translated_idx] if len(lines) > translated_idx else "" for lines in split_lines
        ]
        return _check_cross_lingual_alignment(
            sources, model_lines, glossary=glossary, cue_indices=cue_indices
        )

    # 非保源双语：两行均由模型生成。先检查是否有一行镜像源文（同语种精确核对），
    # 再对另一行做跨语种锚点/轮廓校验，防止仅某一行或两行一起顺延错位。
    line0 = [lines[0] if lines else "" for lines in split_lines]
    line1 = [lines[1] if len(lines) >= 2 else "" for lines in split_lines]
    mirrored_idx: int | None = None
    for idx, (cand_lines, cand_lang) in enumerate(
        ((line0, target_language), (line1, secondary_language))
    ):
        same_res = _check_same_language_alignment(sources, cand_lines, cand_lang)
        if same_res is not None:
            if not same_res.ok:
                return same_res
            mirrored_idx = idx
            break

    if mirrored_idx is not None:
        translated_lines = line1 if mirrored_idx == 0 else line0
        return _check_cross_lingual_alignment(
            sources, translated_lines, glossary=glossary, cue_indices=cue_indices
        )

    res0 = _check_cross_lingual_alignment(
        sources, line0, glossary=glossary, cue_indices=cue_indices
    )
    if not res0.ok:
        return res0
    return _check_cross_lingual_alignment(
        sources, line1, glossary=None, cue_indices=cue_indices
    )
