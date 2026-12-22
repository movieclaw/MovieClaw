"""LLM 翻译管线：分块 + 术语表两遍法 + 结构化校验 + 断点续传
（subtitle-ai-translate.md §3）。

时间轴完全不经过模型：请求只给带序号的原文清单，译文按同序号 JSON 返回，
时间轴由管线原样保留——从机制上杜绝时间漂移。

本模块与 LLM 接入解耦：入参是 ``chat(system, user) -> str`` 异步函数，
tasks 层用 movieclaw_llm 包装真实现，测试注入假实现。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from weakref import WeakKeyDictionary

from movieclaw_api.i18n.stored import stored_fields
from movieclaw_api.services.subtitle_gen.extract import SubEvent, cache_dir
from movieclaw_api.services.subtitle_gen.validate import (
    check_block_alignment,
    looks_translated,
    reading_speed_limit,
)

logger = logging.getLogger("movieclaw_api.subtitle_gen")


@dataclass(frozen=True)
class ChatCall:
    """一次字幕模型调用的业务语义，供接入层选择参数并写可观测信息。"""

    purpose: Literal["glossary", "translate", "compress"]
    block_index: int | None = None  # 面向用户的一基块序号
    event_count: int = 0
    bilingual: bool = False
    attempt: int = 1


ChatFn = Callable[[str, str, ChatCall], Awaitable[str]]

BLOCK_SIZE = 50  # 每块事件数（§3.1）
_CONTEXT_LINES = 3  # 滚动上下文条数
_BLOCK_RETRIES = 2  # 结构不符/漏翻的重试次数
FAILED_BLOCK_ABORT_RATE = 0.2  # 失败块超 20% 中止任务（§3.6 熔断）
# 输出被长度上限截断时把块对半拆开重译。管线不再自设 max_tokens，截断即
# 意味着撞上了供应商自己的天花板——那是确定性的，同样条数重发必然再次
# 截断，所以不浪费同尺寸重试，直接拆。条数减半 = 需要写出的译文减半，这是
# 唯一不依赖供应商能否关思考、能否调预算的兜底。
_SPLIT_MIN_EVENTS = 4  # 少于这个条数不再拆（拆无可拆）
_SPLIT_MAX_DEPTH = 2  # 最多拆两层（50→25→12），调用次数封顶 1+2+4=7 次
# 单供应商冷启动从 2 路慢启动爬坡，上限 8 路；遇到 429 后按波次减半，降到 1 路
# 仍限流时自动拉开请求发车间隔（适配 RPM 限流），并跨集记住当前供应商的稳态。
TRANSLATION_INITIAL_CONCURRENCY = 2
TRANSLATION_CONCURRENCY = 8
_RATE_LIMIT_MAX_RETRIES = 6
_RATE_LIMIT_MIN_DELAY = 1.0
_RATE_LIMIT_MAX_DELAY = 60.0
_PACING_MIN_INTERVAL = 2.0
_PACING_MAX_INTERVAL = 30.0
_CONCURRENCY_RECOVERY_SUCCESSES = 8
_PROGRESS_HEARTBEAT_SECONDS = 10.0

_LANG_NAMES = {
    # i18n-ignore: model prompt body and internal retry diagnostics
    "chs": "简体中文",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "chi": "简体中文",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "cht": "繁体中文",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "eng": "英语",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "jpn": "日语",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "kor": "韩语",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "fre": "法语",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "ger": "德语",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "spa": "西班牙语",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "ita": "意大利语",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "por": "葡萄牙语",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "rus": "俄语",
    # i18n-ignore: model prompt body and internal retry diagnostics
    "tha": "泰语",
}

_EXACT_SOURCE_LANGUAGES: dict[str, str] = {
    "chs": "chs",
    "zh-cn": "chs",
    "zh-sg": "chs",
    "zh-chs": "chs",
    "zh-hans": "chs",
    "zh-hans-cn": "chs",
    "zh-hans-sg": "chs",
    "zh-hans-hk": "chs",
    "zh-hans-mo": "chs",
    "zh-hans-tw": "chs",
    "cht": "cht",
    "zh-tw": "cht",
    "zh-hk": "cht",
    "zh-mo": "cht",
    "zh-cht": "cht",
    "zh-hant": "cht",
    "zh-hant-tw": "cht",
    "zh-hant-hk": "cht",
    "zh-hant-mo": "cht",
    "zh-hant-cn": "cht",
    "zh-hant-sg": "cht",
    "en": "eng",
    "eng": "eng",
    "english": "eng",
    "en-us": "eng",
    "en-gb": "eng",
    "en-au": "eng",
    "en-ca": "eng",
    "en-nz": "eng",
    "en-ie": "eng",
    "en-za": "eng",
    "en-in": "eng",
    "en-sg": "eng",
    "en-hk": "eng",
    "en-ph": "eng",
    "en-001": "eng",
    "en-150": "eng",
    "ja": "jpn",
    "jp": "jpn",
    "jpn": "jpn",
    "japanese": "jpn",
    "ja-jp": "jpn",
    "ko": "kor",
    "kor": "kor",
    "korean": "kor",
    "ko-kr": "kor",
    "fr": "fre",
    "fre": "fre",
    "fra": "fre",
    "french": "fre",
    "fr-fr": "fre",
    "fr-ca": "fre",
    "fr-be": "fre",
    "fr-ch": "fre",
    "fr-lu": "fre",
    "de": "ger",
    "ger": "ger",
    "deu": "ger",
    "german": "ger",
    "de-de": "ger",
    "de-at": "ger",
    "de-ch": "ger",
    "de-lu": "ger",
    "es": "spa",
    "spa": "spa",
    "spanish": "spa",
    "es-es": "spa",
    "es-419": "spa",
    "es-mx": "spa",
    "es-ar": "spa",
    "es-us": "spa",
    "es-co": "spa",
    "es-cl": "spa",
    "es-pe": "spa",
    "it": "ita",
    "ita": "ita",
    "italian": "ita",
    "it-it": "ita",
    "it-ch": "ita",
    "pt": "por",
    "por": "por",
    "portuguese": "por",
    "pt-pt": "por",
    "pt-br": "por",
    "ru": "rus",
    "rus": "rus",
    "russian": "rus",
    "ru-ru": "rus",
    "th": "tha",
    "tha": "tha",
    "thai": "tha",
    "th-th": "tha",
    # i18n-ignore: subtitle language tags parsed from track metadata
    "简中": "chs", "简体": "chs", "簡中": "chs", "簡體": "chs",
    # i18n-ignore: subtitle language tags parsed from track metadata
    "繁中": "cht", "繁体": "cht", "繁體": "cht",
}
_LATIN_LANGUAGES = frozenset({"eng", "fre", "ger", "spa", "ita", "por"})
_HAN_RE = re.compile(r"[\u4e00-\u9fff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_THAI_RE = re.compile(r"[\u0e00-\u0e7f]")
_LATIN_LETTER_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]")
_LATIN_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]{2,}")
_SOURCE_LAYOUT_WS_RE = re.compile(r"[ \t\r\n\f\v\u2028\u2029]+")
_CHECKPOINT_VERSION_LEGACY = 1
_CHECKPOINT_VERSION_PRESERVED = 2


def normalize_monolingual_language(raw: str | None) -> str | None:
    """把明确的单语语言标签或合法地区/脚本变体归一化为输出语言码。

    仅接受白名单内的合法单语标签与 BCP-47 地区/脚本变体，避免无约束前缀误吞
    ``en-fr``、``en-chs``、``zh-hans-eng`` 等双语对或 ``en-route``、``pt-1`` 等普通词；
    歧义 chi、未知与不支持语种返回 None。
    """
    if not raw:
        return None
    token = raw.strip().lower().replace("_", "-")
    return _EXACT_SOURCE_LANGUAGES.get(token)


def _sample_events_preserving_adjacency(
    events: list[SubEvent], *, limit: int = 200, windows: int = 5
) -> list[SubEvent]:
    """均匀取若干连续窗口，既控成本又避免偶数步长漏掉奇偶交错的双语分条。"""
    n = len(events)
    if n <= limit:
        return events
    win_size = max(1, limit // windows)
    out: list[SubEvent] = []
    seen_end = 0
    for w in range(windows):
        start = int(w * (n - win_size) / max(1, windows - 1))
        start = max(start, seen_end)
        end = min(n, start + win_size)
        if start < end:
            out.extend(events[start:end])
            seen_end = end
    return out


def _classify_cue_script(
    text: str, source_language: str
) -> Literal["none", "expected", "foreign", "bilingual"]:
    """按书写体系把单条字幕分为：无判定文字 / 符合源语种 / 明显异语种 / 单条跨文字双语。"""
    han = len(_HAN_RE.findall(text))
    kana = len(_KANA_RE.findall(text))
    hangul = len(_HANGUL_RE.findall(text))
    cyrillic = len(_CYRILLIC_RE.findall(text))
    thai = len(_THAI_RE.findall(text))
    latin_letters = len(_LATIN_LETTER_RE.findall(text))
    non_latin = han + kana + hangul + cyrillic + thai
    if non_latin == 0 and latin_letters < 2:
        return "none"

    latin_words = _LATIN_WORD_RE.findall(text)
    latin_word_chars = sum(len(word) for word in latin_words)
    has_latin_phrase = len(latin_words) >= 2 and latin_word_chars >= 6

    if source_language in _LATIN_LANGUAGES:
        has_other = max(han, kana, hangul, cyrillic, thai) >= 2
        if latin_letters >= 4 and has_other:
            return "bilingual"
        if has_other or (non_latin >= 1 and latin_letters == 0):
            return "foreign"
        return "expected" if latin_letters >= 2 else "none"
    if source_language in {"chs", "cht"}:
        other_non_latin = max(kana, hangul, cyrillic, thai)
        if han >= 2 and (has_latin_phrase or other_non_latin >= 2):
            return "bilingual"
        if (han == 0 and latin_letters >= 4) or (other_non_latin >= 2 and han < 2):
            return "foreign"
        return "expected" if han >= 1 else "none"
    if source_language == "jpn":
        other_non_latin = max(hangul, cyrillic, thai)
        if (kana >= 2 or han >= 2) and (has_latin_phrase or other_non_latin >= 2):
            return "bilingual"
        if (kana == 0 and han == 0 and latin_letters >= 4) or (
            other_non_latin >= 2 and kana == 0 and han < 2
        ):
            return "foreign"
        return "expected" if (kana >= 1 or han >= 1) else "none"
    if source_language == "kor":
        other_non_latin = max(han, kana, cyrillic, thai)
        if hangul >= 2 and (has_latin_phrase or other_non_latin >= 2):
            return "bilingual"
        if hangul == 0 and (latin_letters >= 4 or other_non_latin >= 2):
            return "foreign"
        return "expected" if hangul >= 1 else "none"
    if source_language == "rus":
        other_non_latin = max(han, kana, hangul, thai)
        if cyrillic >= 2 and (has_latin_phrase or other_non_latin >= 2):
            return "bilingual"
        if cyrillic == 0 and (latin_letters >= 4 or other_non_latin >= 2):
            return "foreign"
        return "expected" if cyrillic >= 2 else "none"
    if source_language == "tha":
        other_non_latin = max(han, kana, hangul, cyrillic)
        if thai >= 2 and (has_latin_phrase or other_non_latin >= 2):
            return "bilingual"
        if thai == 0 and (latin_letters >= 4 or other_non_latin >= 2):
            return "foreign"
        return "expected" if thai >= 2 else "none"
    return "none"


def events_look_bilingual(events: list[SubEvent], source_language: str) -> bool:
    """抽样检测源事件是否存在明确语种矛盾或双语形态（单条混写 / 标错语种 / 同轴分条交错）。"""
    if not events:
        return False
    sample = _sample_events_preserving_adjacency(events)
    roles = [_classify_cue_script(text, source_language) for _, _, text in sample]
    bilingual_hits = sum(role == "bilingual" for role in roles)
    foreign_hits = sum(role == "foreign" for role in roles)
    expected_hits = sum(role == "expected" for role in roles)
    textual = bilingual_hits + foreign_hits + expected_hits
    if textual == 0:
        return False
    # 1) 单条跨文字混写（如 "你好世界 Hello world."）
    if textual == 1 and bilingual_hits == 1:
        return True
    if bilingual_hits >= 2 and bilingual_hits / textual >= 0.25:
        return True
    # 2) 标签与正文明显矛盾（如 eng 配纯中文、chs 配纯英文）或整轨大量异语种分条
    if textual == 1 and foreign_hits == 1:
        return True
    if foreign_hits >= 2 and foreign_hits / textual >= 0.25:
        return True
    if textual >= 4 and expected_hits / textual < 0.35:
        return True
    # 3) 同时间轴/重叠时间轴分条交错双语（覆盖短样本如 2 条同轴中英对）
    interleaved_pairs = 0
    idx = 0
    while idx + 1 < len(sample):
        if {roles[idx], roles[idx + 1]} == {"expected", "foreign"}:
            s1, e1, _ = sample[idx]
            s2, e2, _ = sample[idx + 1]
            if abs(s1 - s2) <= 200 or min(e1, e2) > max(s1, s2):
                interleaved_pairs += 1
                idx += 2
                continue
        idx += 1
    if interleaved_pairs >= 1 and (interleaved_pairs * 2) / textual >= 0.25:
        return True
    # 4) 纯中文轨误标为 jpn（长样本全汉字零假名）
    if source_language == "jpn" and textual >= 10:
        kana_cues = sum(bool(_KANA_RE.search(text)) for _, _, text in sample)
        han_cues = sum(bool(_HAN_RE.search(text)) for _, _, text in sample)
        if kana_cues == 0 and han_cues / textual >= 0.5:
            return True
    return False


def resolve_preserved_source_line(
    target_language: str,
    secondary_language: str | None,
    source_language: str | None,
    *,
    events: list[SubEvent] | None = None,
) -> Literal[0, 1] | None:
    """确定双语输出时是否应由代码确定性保留源行及其行位（0=第一行，1=第二行）。

    仅在实际单语源可靠匹配任一输出语言时返回 0/1；第三语、未知、歧义 chi 或
    既有双语源一律返回 None（保留旧的双行模型输出行为）。
    """
    if secondary_language is None or target_language == secondary_language:
        return None
    canonical = normalize_monolingual_language(source_language)
    if canonical is None or canonical not in (target_language, secondary_language):
        return None
    if events is not None and events_look_bilingual(events, canonical):
        return None
    return 0 if canonical == target_language else 1


def _normalize_source_cue(text: str) -> str:
    """源行仅归一化排版空白（折行/制表/首尾空白），不改词序、大小写或标点。"""
    return _SOURCE_LAYOUT_WS_RE.sub(" ", text).strip()


def _context_translation(
    text: str, preserved_source_line: Literal[0, 1] | None
) -> str | None:
    """提取喂给下一块滚动上下文的译文文本；保留源行模式下只传模型译出的单行。"""
    if preserved_source_line is None:
        return text
    lines = text.splitlines()
    if len(lines) != 2:
        return None
    return lines[1 - preserved_source_line]


def _build_rolling_context(
    previous_source: list[str],
    previous_translated: list[str],
    preserved_source_line: Literal[0, 1] | None,
) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for src, dst in zip(previous_source, previous_translated, strict=False):
        translated_dst = _context_translation(dst, preserved_source_line)
        if translated_dst is None:
            return []
        pairs.append((src, translated_dst))
    return pairs


@dataclass(frozen=True)
class FilmContext:
    """风格 prompt 的影片素材（媒体库元数据现成，§3.1）。"""

    title: str
    year: int | None
    genres: list[str]
    overview: str | None
    #: 原文来自本地语音识别（docs/design/subtitle-asr.md §4.4）：提示模型可能有同音错字
    asr_source: bool = False


@dataclass
class TranslationStats:
    total_blocks: int = 0
    failed_blocks: int = 0
    kept_original: int = 0
    validation_retries: int = 0
    rate_limit_count: int = 0
    glossary: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class TranslationProgress:
    """翻译协调器对任务层发布的实时进度快照。"""

    done_blocks: int
    total_blocks: int
    done_events: int
    total_events: int
    active_blocks: tuple[int, ...]  # 面向用户的一基块序号
    concurrency: int
    oldest_active_seconds: int = 0
    last_completed_seconds_ago: int | None = None
    validation_retries: int = 0
    rate_limit_count: int = 0


class TranslationAborted(Exception):
    """失败块超熔断阈值 / 用户取消，保留中文日志及消息引用。"""

    def __init__(self, message: str | dict, *, failed_block_truncated: bool = False):
        self.reference = message if isinstance(message, dict) else None
        self.failed_block_truncated = failed_block_truncated
        super().__init__(message["message"] if self.reference else message)


class ChatRateLimited(Exception):
    """接入层归一化后的模型限流信号，避免翻译管线依赖具体 LLM SDK。"""

    def __init__(self, retry_after: float | None = None) -> None:
        self.retry_after = retry_after
        # i18n-ignore: model prompt body and internal retry diagnostics
        super().__init__("模型请求触发限流")


class TranslationRateLimited(Exception):
    """持续限流超出单轮块内退避上限：已完成块已落断点，交由调度器延迟续译。"""

    def __init__(self, retry_after: float | None = None) -> None:
        self.retry_after = retry_after
        # i18n-ignore: model prompt body and internal retry diagnostics
        super().__init__("模型服务持续限流")


class ProviderThrottle:
    """按供应商实例共享的字幕拥塞控制器：慢启动 + 按波次去重 AIMD + RPM 节奏控制。

    仅约束批量字幕管线（不阻塞交互式 Agent 对话）：
    - 慢启动：冷启动从 ``TRANSLATION_INITIAL_CONCURRENCY`` 起步，稳定完成后快速爬升至上限；
    - 去重降速：通过整数 ``_epoch`` 区分波次，同一波在途请求陆续回 429 只折半一次；
    - RPM 节奏：并发降至 1 仍遇到新一轮 429 时自动拉开发车间隔 ``min_interval``，
      连续稳定后再逐步衰减归零并恢复并发试探。
    """

    def __init__(
        self,
        *,
        initial_concurrency: int | None = None,
        max_concurrency: int | None = None,
    ) -> None:
        ceiling = max(1, TRANSLATION_CONCURRENCY if max_concurrency is None else max_concurrency)
        start = (
            TRANSLATION_INITIAL_CONCURRENCY
            if initial_concurrency is None
            else initial_concurrency
        )
        self.max_concurrency = ceiling
        self.concurrency = max(1, min(ceiling, start))
        self.ssthresh = ceiling
        self.min_interval = 0.0
        self.cooldown_until = 0.0
        self.next_dispatch_at = 0.0
        self.stable_successes = 0
        self.had_congestion = False
        self._epoch = 0

    def ready_at(self) -> float:
        return max(self.cooldown_until, self.next_dispatch_at)

    def wait_seconds(self, now: float | None = None) -> float:
        current = time.monotonic() if now is None else now
        return max(0.0, self.ready_at() - current)

    def reserve_dispatch(self, now: float | None = None) -> int:
        current = time.monotonic() if now is None else now
        if self.min_interval > 0:
            self.next_dispatch_at = max(current, self.next_dispatch_at) + self.min_interval
        return self._epoch

    def note_cooldown(self, delay: float, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        until = current + max(0.0, delay)
        self.cooldown_until = max(self.cooldown_until, until)
        self.next_dispatch_at = max(self.next_dispatch_at, self.cooldown_until)

    def on_rate_limit(
        self,
        dispatch_epoch: int,
        *,
        retry_after: float | None = None,
        attempt: int = 1,
        now: float | None = None,
    ) -> tuple[float, int, float]:
        current = time.monotonic() if now is None else now
        previous_concurrency = self.concurrency
        previous_interval = self.min_interval
        suggested = retry_after if retry_after is not None else float(2 ** min(attempt, 6))
        retry_delay = min(_RATE_LIMIT_MAX_DELAY, max(_RATE_LIMIT_MIN_DELAY, suggested))
        self.note_cooldown(retry_delay, current)
        if dispatch_epoch == self._epoch:
            self._epoch += 1
            self.had_congestion = True
            self.stable_successes = 0
            if self.concurrency > 1:
                self.ssthresh = max(1, self.concurrency // 2)
                self.concurrency = self.ssthresh
            else:
                self.ssthresh = 1
                if retry_after is not None and retry_after > 0:
                    self.min_interval = min(
                        _PACING_MAX_INTERVAL,
                        max(self.min_interval, _PACING_MIN_INTERVAL, retry_after),
                    )
                else:
                    self.min_interval = min(
                        _PACING_MAX_INTERVAL,
                        max(_PACING_MIN_INTERVAL, self.min_interval * 2.0),
                    )
        return retry_delay, previous_concurrency, previous_interval

    def on_success(
        self,
        *,
        allow_concurrency_growth: bool = True,
        now: float | None = None,
    ) -> bool:
        current = time.monotonic() if now is None else now
        if self.min_interval > 0:
            self.stable_successes += 1
            if self.stable_successes >= _CONCURRENCY_RECOVERY_SUCCESSES:
                self.stable_successes = 0
                if self.min_interval <= _PACING_MIN_INTERVAL:
                    self.min_interval = 0.0
                else:
                    self.min_interval = round(self.min_interval * 0.75, 2)
            return False
        if not allow_concurrency_growth:
            return False
        if self.concurrency < self.ssthresh:
            if current >= self.cooldown_until:
                self.concurrency = min(self.ssthresh, self.concurrency + 1)
                self.stable_successes = 0
                return True
            return False
        if self.concurrency < self.max_concurrency:
            self.stable_successes += 1
            if (
                self.stable_successes >= _CONCURRENCY_RECOVERY_SUCCESSES
                and current >= self.cooldown_until
            ):
                self.concurrency += 1
                self.stable_successes = 0
                return True
        return False


_provider_throttles: dict[str, ProviderThrottle] = {}
_provider_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = (
    WeakKeyDictionary()
)


def get_provider_throttle(provider_key: str) -> ProviderThrottle:
    throttle = _provider_throttles.get(provider_key)
    if throttle is None:
        throttle = ProviderThrottle()
        _provider_throttles[provider_key] = throttle
    return throttle


def reset_provider_throttles() -> None:
    """重置进程内供应商拥塞状态与翻译锁（仅供测试隔离使用）。"""
    _provider_throttles.clear()
    _provider_locks.clear()


def _provider_lock(provider_key: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    locks = _provider_locks.setdefault(loop, {})
    lock = locks.get(provider_key)
    if lock is None:
        lock = asyncio.Lock()
        locks[provider_key] = lock
    return lock


@contextlib.asynccontextmanager
async def provider_translation_slot(
    provider_key: str | None,
    *,
    on_wait: Callable[[], None] | None = None,
) -> AsyncIterator[ProviderThrottle]:
    """同供应商的字幕翻译单飞入口：消除多任务并发乘数，同时共享跨集拥塞状态。"""
    if not provider_key:
        yield ProviderThrottle()
        return
    throttle = get_provider_throttle(provider_key)
    lock = _provider_lock(provider_key)
    if lock.locked() and on_wait is not None:
        on_wait()
    await lock.acquire()
    try:
        yield throttle
    finally:
        lock.release()


async def _wait_for_throttle(
    throttle: ProviderThrottle,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    while True:
        if cancelled is not None and cancelled():
            raise TranslationAborted(stored_fields("library.subtitleJob.cancelledSaved"))
        delay = throttle.wait_seconds()
        if delay <= 0:
            return
        await asyncio.sleep(min(1.0, delay))


class ChatOutputTruncated(ValueError):
    """模型输出撞上长度上限（finish_reason=length），译文 JSON 不完整。

    继承 ValueError 是为了让老的校验重试路径原样兜住；单独成类是因为这个
    失败有专属解法——重试同样的块只会再次被截断，必须缩小单次输出量。
    """


class BlockAlignmentError(ValueError):
    """块内译文顺序错位或段尾漏句（条数/序号表面一致但逐 cue 对应被破坏）。

    继承 ValueError 兼容既有校验失败路径；单独成类是因为大块重排时直接对半拆块
    能显著降低跨条顺延压力，且总调用次数受 ``_SPLIT_MAX_DEPTH`` 封顶不放大计费。
    """


def _film_intro(ctx: FilmContext) -> str:
    parts = [f"《{ctx.title}》"]
    if ctx.year:
        # i18n-ignore: model prompt body and internal retry diagnostics
        parts.append(f"{ctx.year} 年")
    if ctx.genres:
        parts.append("/".join(ctx.genres[:3]))
    intro = "、".join(parts)
    if ctx.overview:
        # i18n-ignore: model prompt body and internal retry diagnostics
        intro += f"。剧情简介：{ctx.overview[:200]}"
    return intro


def _output_description(target_language: str, secondary_language: str | None = None) -> str:
    primary = _LANG_NAMES.get(target_language, target_language)
    if secondary_language is None:
        return primary
    secondary = _LANG_NAMES.get(secondary_language, secondary_language)
    # i18n-ignore: model prompt body and internal retry diagnostics
    return f"{primary}（第一行）+ {secondary}（第二行）双语"


def _formatting_rule(language: str, position: str) -> str:
    """把排版约束绑定到具体语言，避免外语误套简中标点与行长规则。"""
    name = _LANG_NAMES.get(language, language)
    if language in {"chs", "cht", "chi"}:
        # i18n-ignore: model prompt body and internal retry diagnostics
        detail = "尽量不超过 16 字；句尾不用句号或逗号，停顿用空格或省略号"
    elif language in {"jpn", "kor"}:
        # i18n-ignore: model prompt body and internal retry diagnostics
        detail = "尽量不超过 18 个字符，使用该语言自然的标点和口语断句"
    else:
        # i18n-ignore: model prompt body and internal retry diagnostics
        detail = "尽量不超过 42 个字符，保留该语言自然且必要的标点"
    # i18n-ignore: model prompt body and internal retry diagnostics
    return f"{position}{name}：{detail}；数字使用半角字符"


def system_prompt(
    ctx: FilmContext,
    glossary: dict[str, str],
    target_language: str,
    secondary_language: str | None = None,
    *,
    preserved_source_line: Literal[0, 1] | None = None,
) -> str:
    """§3.4 的七条铁律（Netflix 简中 TTSG 与 FAR 模型调研蒸馏）。"""
    translate_language = (
        (secondary_language if preserved_source_line == 0 else target_language)
        if secondary_language is not None and preserved_source_line is not None
        else target_language
    )
    prompt_secondary = None if preserved_source_line is not None else secondary_language
    lang = _output_description(translate_language, prompt_secondary)
    lines = [
        # i18n-ignore: model prompt body and internal retry diagnostics
        f"你是资深影视字幕翻译，正在为影片翻译{lang}字幕。影片：{_film_intro(ctx)}",
        "",
        # i18n-ignore: model prompt body and internal retry diagnostics
        "翻译铁律：",
        # i18n-ignore: model prompt body and internal retry diagnostics
        "1. 语气忠实：语域、正式度、阶层感、年代感对齐原文；粗口保持同等强度，"
        "不消毒不审查；角色语气差异要能听出是谁在说话",
        # i18n-ignore: model prompt body and internal retry diagnostics
        "2. 口语自然：译文必须“说得出口”，禁书面翻译腔；称谓全片一致",
        # i18n-ignore: model prompt body and internal retry diagnostics
        "3. 浓缩优先：在不丢核心语义的前提下删冗余语气词、在单条内部化长句为短句；"
        "绝不截断句意，也不要把一条拆到相邻条",
        # i18n-ignore: model prompt body and internal retry diagnostics
        "4. 排版：遵守下方对应语言的行长和标点规则；禁斜体标记",
        # i18n-ignore: model prompt body and internal retry diagnostics
        "5. 文化专有项：给观众可直接理解的对应说法，禁加括号注释或译者注",
        # i18n-ignore: model prompt body and internal retry diagnostics
        "6. 结构：逐条对应翻译，禁合并、拆分、增删条目；每条序号 i 只能翻译该条 s 的内容，"
        "严禁跨序号挪动、顺延或挤掉段尾条目；[音效] 类标记按原格式保留并翻译内容",
    ]
    if secondary_language is None:
        # i18n-ignore: model prompt body and internal retry diagnostics
        lines.append("7. 单语格式：每个 t 只输出目标语言译文，不附带原文或其他语言")
        lines.append(_formatting_rule(target_language, "8. "))
    elif preserved_source_line is not None:
        translate_name = _LANG_NAMES.get(translate_language, translate_language)
        lines.append(
            # i18n-ignore: model prompt body and internal retry diagnostics
            f"7. 单行译文格式：每个 t 只输出一行{translate_name}译文，不要换行，"
            "不附带原文或其他语言"
        )
        lines.append(_formatting_rule(translate_language, "8. "))
    else:
        primary = _LANG_NAMES.get(target_language, target_language)
        secondary = _LANG_NAMES.get(secondary_language, secondary_language)
        lines.append(
            # i18n-ignore: model prompt body and internal retry diagnostics
            f"7. 双语格式：每个 t 必须恰好两行，第一行只写{primary}，第二行只写{secondary}；"
            "两行语义一致，用换行符分隔，不加语言名、序号或括号"
        )
        # i18n-ignore: model prompt body and internal retry diagnostics
        lines.append(_formatting_rule(target_language, "8. 第一行 "))
        # i18n-ignore: model prompt body and internal retry diagnostics
        lines.append(_formatting_rule(secondary_language, "9. 第二行 "))
    if ctx.asr_source:
        lines.append(
            # i18n-ignore: model prompt body and internal retry diagnostics
            "原文说明：原文是语音识别结果，不是人工字幕，可能有同音错字和断句偏差；"
            "先结合上下文理解，明显的识别错误按语境纠正后再翻译，不要照错字直译；"
            "即使原文断在句子中间，也必须严格保留原条目边界逐条翻译，不得跨条重排断句"
        )
    if glossary:
        pairs = "；".join(f"{k}→{v}" for k, v in list(glossary.items())[:40])
        # i18n-ignore: model prompt body and internal retry diagnostics
        lines.append(f"术语表（人名地名译名必须全片一致）：{pairs}")
    lines.append(
        # i18n-ignore: model prompt body and internal retry diagnostics
        '输出格式：JSON 对象 {"items": [{"i": 序号, "t": "译文"}]}，'
        "序号与输入一一对应，不输出任何其他内容"
    )
    return "\n".join(lines)


_GLOSSARY_PROMPT = (
    # i18n-ignore: model prompt body and internal retry diagnostics
    "下面是影片对白抽样。找出其中反复出现的人名、地名、组织与专有名词，"
    "给出适合该影片的统一{lang}译名。只输出 JSON 对象，格式为 "
    '{{"items": [{{"src": "原文", "dst": "译名"}}]}}，最多 30 条，没有则输出 '
    '{{"items": []}}'
)


def _parse_json_block(raw: str):
    """剥掉 markdown 代码栅栏后解析 JSON；失败抛 ValueError。"""
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        # 兼容没有 JSON mode 的模型偶尔附加一句说明，以及历史上直接返回数组
        # 的响应。优先截取数组，数组不存在时再尝试对象。
        start = text.find("[")
        end = text.rfind("]")
        if start < 0 or end <= start:
            start = text.find("{")
            end = text.rfind("}")
        if start < 0 or end <= start:
            raise
        parsed = json.loads(text[start : end + 1])
    if isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
        return parsed["items"]
    return parsed


async def build_glossary(
    chat: ChatFn,
    events: list[SubEvent],
    ctx: FilmContext,
    target_language: str,
    secondary_language: str | None = None,
    *,
    preserved_source_line: Literal[0, 1] | None = None,
    throttle: ProviderThrottle | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, str]:
    """第一遍：抽样建术语表（非限流失败不阻断任务——空表照样翻，§3.1）。"""
    step = max(1, len(events) // 300)
    sample = "\n".join(t for _, _, t in events[::step][:300])
    if secondary_language is not None and preserved_source_line is not None:
        translate_language = secondary_language if preserved_source_line == 0 else target_language
        lang = _output_description(translate_language, None)
        model_bilingual = False
    else:
        lang = _output_description(target_language, secondary_language)
        model_bilingual = secondary_language is not None
    active_throttle = throttle or ProviderThrottle()
    # i18n-ignore: model prompt body and internal retry diagnostics
    system = f"你是影视字幕翻译助理。影片：{_film_intro(ctx)}"
    user = _GLOSSARY_PROMPT.format(lang=lang) + "\n\n" + sample
    for attempt in range(_RATE_LIMIT_MAX_RETRIES + 1):
        await _wait_for_throttle(active_throttle, cancelled=cancelled)
        dispatch_epoch = active_throttle.reserve_dispatch()
        try:
            raw = await chat(
                system,
                user,
                ChatCall(
                    purpose="glossary",
                    event_count=min(300, len(events)),
                    bilingual=model_bilingual,
                    attempt=attempt + 1,
                ),
            )
            active_throttle.on_success(allow_concurrency_growth=False)
            entries = _parse_json_block(raw)
            glossary = {
                str(e["src"]): str(e["dst"])
                for e in entries
                if isinstance(e, dict) and e.get("src") and e.get("dst")
            }
            logger.info("术语表建立完成：%d 条", len(glossary))
            return glossary
        except ChatRateLimited as exc:
            delay, prev_c, _ = active_throttle.on_rate_limit(
                dispatch_epoch,
                retry_after=exc.retry_after,
                attempt=attempt + 1,
            )
            if attempt >= _RATE_LIMIT_MAX_RETRIES:
                raise TranslationRateLimited(exc.retry_after) from exc
            logger.warning(
                "术语表抽取触发模型限流（并发 %d → %d，%.1f 秒后重试第 %d 次）",
                prev_c,
                active_throttle.concurrency,
                delay,
                attempt + 1,
            )
        except (TranslationAborted, TranslationRateLimited, asyncio.CancelledError):
            raise
        except Exception as exc:  # noqa: BLE001 -- 术语表失败不值得废整个任务
            logger.warning("术语表抽取失败（继续无术语表翻译）：%s", exc)
            return {}
    return {}


# ---------------------------------------------------------------------------
# 断点暂存（§3.6：LLM 调用是真金白银，已花的钱不能作废）
# ---------------------------------------------------------------------------


class Checkpoint:
    """逐块追加的译文暂存。指纹 = 源文本 + 目标语言（及双语保源模式），变化即作废。"""

    def __init__(
        self,
        file_id: int,
        target_language: str,
        fingerprint: str,
        *,
        version: int = _CHECKPOINT_VERSION_LEGACY,
    ) -> None:
        self.path = cache_dir() / f"{file_id}.{target_language}.checkpoint.json"
        self.fingerprint = fingerprint
        self.version = version
        self.blocks: dict[int, list[str]] = {}
        # 失败后保留原文的块必须单独记账：blocks 里存的是原文占位，不记账就
        # 会在续传时被当成正常译文跳过——既永远得不到重译，反复续传还能把整片
        # 原文洗成「成功」结果绕过 20% 熔断。记账后续传会重新翻译它们。
        self.failed_blocks: set[int] = set()
        self.legacy_without_failure_metadata = False
        self.glossary: dict[str, str] = {}

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if data.get("version", _CHECKPOINT_VERSION_LEGACY) != self.version:
            return  # 断点版本不匹配：例如旧版模型写双行的断点不能续进保源模式
        if data.get("fingerprint") != self.fingerprint:
            return  # 源字幕/目标语言/保源行位变了：旧暂存不可续
        self.blocks = {int(k): v for k, v in data.get("blocks", {}).items()}
        self.failed_blocks = {
            int(k) for k in data.get("failed_blocks", []) if int(k) in self.blocks
        }
        self.legacy_without_failure_metadata = bool(self.blocks) and "failed_blocks" not in data
        self.glossary = dict(data.get("glossary", {}))
        if self.blocks:
            logger.info("发现字幕翻译断点，续传 %d 个已完成块", len(self.blocks))

    def save(self) -> None:
        """先写临时文件再原子替换。

        断点存在的唯一理由就是崩溃/断电后不重复烧钱，而就地覆盖恰恰在崩溃
        窗口里把整份已完成译文写成半截 JSON——下次 load 解析失败直接当没有
        断点，已经付过的钱全部作废。与 write_srt、内封抽取同一套写法。
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body: dict[str, object] = {
            "fingerprint": self.fingerprint,
            "glossary": self.glossary,
            "blocks": {str(k): v for k, v in self.blocks.items()},
            "failed_blocks": sorted(self.failed_blocks),
        }
        if self.version != _CHECKPOINT_VERSION_LEGACY:
            body["version"] = self.version
        payload = json.dumps(body, ensure_ascii=False)
        tmp = self.path.with_suffix(self.path.suffix + ".part")
        tmp.write_text(payload, encoding="utf-8")
        _fsync(tmp)
        tmp.replace(self.path)

    def discard(self) -> None:
        import contextlib

        with contextlib.suppress(OSError):
            self.path.unlink(missing_ok=True)


def source_fingerprint(
    events: list[SubEvent],
    target_language: str,
    secondary_language: str | None = None,
    *,
    source_language: str | None = None,
    preserved_source_line: Literal[0, 1] | None = None,
) -> str:
    output_key = (
        target_language if secondary_language is None else f"{target_language}-{secondary_language}"
    )
    if preserved_source_line is None and source_language is not None:
        preserved_source_line = resolve_preserved_source_line(
            target_language, secondary_language, source_language, events=events
        )
    prefix = (
        f"{output_key}\x00v{_CHECKPOINT_VERSION_PRESERVED}:preserve={preserved_source_line}"
        if secondary_language is not None and preserved_source_line is not None
        else output_key
    )
    payload = prefix + "\x00" + "\x1f".join(t for _, _, t in events)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 主翻译循环
# ---------------------------------------------------------------------------


def _block_user_prompt(
    block: list[tuple[int, str]],
    context: list[tuple[str, str]],
    previous_source: list[str],
) -> str:
    lines = []
    if context:
        ctx_lines = "\n".join(f"{src} → {dst}" for src, dst in context)
        # i18n-ignore: model prompt body and internal retry diagnostics
        lines.append(f"上文衔接（前一段的原文与译文，保持连贯）：\n{ctx_lines}\n")
    elif previous_source:
        # 并发窗口内的上一块还没有译文可引用，但原文仍能提供人物、语气和
        # 对话场景；术语一致性由全片 glossary 兜底。明确要求不要输出上文，
        # 避免模型把重叠上下文误当成本块条目。
        lines.append(
            # i18n-ignore: model prompt body and internal retry diagnostics
            "上文原文（仅供理解衔接，不要翻译或输出这些行）：\n" + "\n".join(previous_source) + "\n"
        )
    payload = json.dumps([{"i": i, "s": text} for i, text in block], ensure_ascii=False)
    # i18n-ignore: model prompt body and internal retry diagnostics
    lines.append(f"翻译下列对白：\n{payload}")
    return "\n".join(lines)


async def _translate_block(
    chat: ChatFn,
    system: str,
    block: list[tuple[int, str]],
    block_index: int,
    target_language: str,
    secondary_language: str | None = None,
    *,
    preserved_source_line: Literal[0, 1] | None = None,
    glossary: dict[str, str] | None = None,
    context: list[tuple[str, str]],
    previous_source: list[str],
) -> tuple[int, list[str], bool, int, bool]:
    """翻译一个块；仅返回结果，不在并发协程里写共享断点。"""
    output_truncated = False

    async def tracked_chat(system: str, user: str, call: ChatCall) -> str:
        nonlocal output_truncated
        try:
            return await chat(system, user, call)
        except ChatOutputTruncated:
            output_truncated = True
            raise

    result, validation_retries = await _translate_span(
        tracked_chat,
        system,
        block,
        block_index,
        target_language,
        secondary_language,
        preserved_source_line=preserved_source_line,
        glossary=glossary,
        context=context,
        previous_source=previous_source,
        splits_left=_SPLIT_MAX_DEPTH,
    )
    if result is not None:
        return block_index, result, False, validation_retries, False
    # 输出结构连续失败时保留原文；失败率熔断由中央协调器统一判断。
    fallback = (
        [_normalize_source_cue(text) for _, text in block]
        if preserved_source_line is not None
        else [text for _, text in block]
    )
    return (
        block_index,
        fallback,
        True,
        validation_retries,
        output_truncated,
    )


async def _translate_span(
    chat: ChatFn,
    system: str,
    span: list[tuple[int, str]],
    block_index: int,
    target_language: str,
    secondary_language: str | None,
    *,
    preserved_source_line: Literal[0, 1] | None = None,
    glossary: dict[str, str] | None = None,
    context: list[tuple[str, str]],
    previous_source: list[str],
    splits_left: int,
) -> tuple[list[str] | None, int]:
    """翻译一整块或拆分后的子段，返回 (译文, 校验重试次数)；失败返回 None。"""
    user = _block_user_prompt(span, context, previous_source)
    validation_retries = 0
    for attempt in range(_BLOCK_RETRIES + 1):
        try:
            raw = await chat(
                system,
                user,
                ChatCall(
                    purpose="translate",
                    block_index=block_index + 1,
                    event_count=len(span),
                    bilingual=secondary_language is not None and preserved_source_line is None,
                    attempt=attempt + 1,
                ),
            )
            return (
                _validate_block(
                    raw,
                    span,
                    target_language,
                    secondary_language,
                    preserved_source_line=preserved_source_line,
                    glossary=glossary,
                ),
                validation_retries,
            )
        except ChatOutputTruncated as exc:
            validation_retries += 1
            logger.warning(
                "字幕翻译第 %d 块输出被模型自身上限截断（%d 条）：%s",
                block_index + 1,
                len(span),
                exc,
            )
            if splits_left <= 0 or len(span) < _SPLIT_MIN_EVENTS:
                return None, validation_retries
            # 撞的是供应商天花板，同样条数重发必然再截断——不烧同尺寸重试，
            # 直接对半拆，把这一次需要写出的译文量砍半。
            sub, sub_retries = await _translate_halves(
                chat,
                system,
                span,
                block_index,
                target_language,
                secondary_language,
                preserved_source_line=preserved_source_line,
                glossary=glossary,
                context=context,
                previous_source=previous_source,
                splits_left=splits_left - 1,
            )
            return sub, validation_retries + sub_retries
        except BlockAlignmentError as exc:
            validation_retries += 1
            logger.warning(
                "字幕翻译第 %d 块检测到块内错位/漏句（%d 条，第 %d 次尝试）：%s",
                block_index + 1,
                len(span),
                attempt + 1,
                exc,
            )
            if splits_left > 0 and len(span) >= _SPLIT_MIN_EVENTS:
                sub, sub_retries = await _translate_halves(
                    chat,
                    system,
                    span,
                    block_index,
                    target_language,
                    secondary_language,
                    preserved_source_line=preserved_source_line,
                    glossary=glossary,
                    context=context,
                    previous_source=previous_source,
                    splits_left=splits_left - 1,
                    # i18n-ignore: model prompt body and internal retry diagnostics
                    reason="块内译文顺序错位或段尾漏句",
                )
                return sub, validation_retries + sub_retries
            if splits_left <= 0:
                return None, validation_retries
        except (ValueError, json.JSONDecodeError) as exc:
            validation_retries += 1
            logger.warning(
                "字幕翻译第 %d 块校验失败（第 %d 次尝试）：%s",
                block_index + 1,
                attempt + 1,
                exc,
            )
    return None, validation_retries


async def _translate_halves(
    chat: ChatFn,
    system: str,
    span: list[tuple[int, str]],
    block_index: int,
    target_language: str,
    secondary_language: str | None,
    *,
    preserved_source_line: Literal[0, 1] | None = None,
    glossary: dict[str, str] | None = None,
    context: list[tuple[str, str]],
    previous_source: list[str],
    splits_left: int,
    # i18n-ignore: model prompt body and internal retry diagnostics
    reason: str = "模型一次写不完这么多译文",
) -> tuple[list[str] | None, int]:
    """把一段对半拆开分别翻译；任一半失败则整段失败（由调用方保留原文）。"""
    mid = len(span) // 2
    head_span, tail_span = span[:mid], span[mid:]
    logger.warning(
        "字幕翻译第 %d 块拆成 %d + %d 条重译（%s）",
        block_index + 1,
        len(head_span),
        len(tail_span),
        reason,
    )
    head, retries = await _translate_span(
        chat,
        system,
        head_span,
        block_index,
        target_language,
        secondary_language,
        preserved_source_line=preserved_source_line,
        glossary=glossary,
        context=context,
        previous_source=previous_source,
        splits_left=splits_left,
    )
    # 后半段用前半段的原文/译文接上下文，拆块不至于断了称谓和语气的连贯
    tail_source = [text for _, text in head_span[-_CONTEXT_LINES:]]
    tail_context = (
        _build_rolling_context(tail_source, head[-_CONTEXT_LINES:], preserved_source_line)
        if head is not None
        else []
    )
    tail, tail_retries = await _translate_span(
        chat,
        system,
        tail_span,
        block_index,
        target_language,
        secondary_language,
        preserved_source_line=preserved_source_line,
        glossary=glossary,
        context=tail_context,
        previous_source=tail_source,
        splits_left=splits_left,
    )
    retries += tail_retries
    if head is None or tail is None:
        return None, retries
    return head + tail, retries


def _validate_block(
    raw: str,
    block: list[tuple[int, str]],
    target_language: str,
    secondary_language: str | None = None,
    *,
    preserved_source_line: Literal[0, 1] | None = None,
    glossary: dict[str, str] | None = None,
) -> list[str]:
    """结构校验（§3.2/§3.5）：条数、序号、漏翻、逐 cue 对应与段尾覆盖。

    不符抛 ValueError（错位/漏句抛 BlockAlignmentError）触发重试或拆块。
    """
    parsed = _parse_json_block(raw)
    if not isinstance(parsed, list) or len(parsed) != len(block):
        # i18n-ignore: model prompt body and internal retry diagnostics
        got = len(parsed) if isinstance(parsed, list) else "非数组"
        # i18n-ignore: model prompt body and internal retry diagnostics
        raise ValueError(f"返回 {got} 条，应为 {len(block)} 条")
    by_index = {}
    for item in parsed:
        if not isinstance(item, dict) or "i" not in item or "t" not in item:
            # i18n-ignore: model prompt body and internal retry diagnostics
            raise ValueError("元素缺少 i/t 字段")
        try:
            index = int(item["i"])
        except (TypeError, ValueError) as exc:
            # 模型偶尔把序号写成 null 或数组。这属于"输出结构不对"，必须走块
            # 重试；放任 TypeError 逃出去会让一次畸形响应直接打死整个任务。
            # i18n-ignore: model prompt body and internal retry diagnostics
            raise ValueError(f"序号 {item['i']!r} 不是整数") from exc
        if index in by_index:
            # i18n-ignore: model prompt body and internal retry diagnostics
            raise ValueError(f"序号 {index} 重复")
        if item["t"] is None:
            # i18n-ignore: model prompt body and internal retry diagnostics
            raise ValueError(f"序号 {index} 的译文为空")
        by_index[index] = str(item["t"]).strip()
    out: list[str] = []
    untranslated = 0
    translate_language = (
        (secondary_language if preserved_source_line == 0 else target_language)
        if secondary_language is not None and preserved_source_line is not None
        else target_language
    )
    for i, src in block:
        if i not in by_index:
            # i18n-ignore: model prompt body and internal retry diagnostics
            raise ValueError(f"缺少序号 {i} 的译文")
        if secondary_language is None:
            text = by_index[i] or src
            if not looks_translated(text, target_language):
                untranslated += 1
        elif preserved_source_line is not None:
            lines = [line.strip() for line in by_index[i].splitlines() if line.strip()]
            if len(lines) != 1:
                # i18n-ignore: model prompt body and internal retry diagnostics
                raise ValueError(f"序号 {i} 的译文应为单行")
            translated_line = lines[0]
            if not looks_translated(translated_line, translate_language):
                untranslated += 1
            source_line = _normalize_source_cue(src)
            text = (
                f"{source_line}\n{translated_line}"
                if preserved_source_line == 0
                else f"{translated_line}\n{source_line}"
            )
        else:
            text = by_index[i] or src
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            if len(lines) != 2:
                # i18n-ignore: model prompt body and internal retry diagnostics
                raise ValueError(f"序号 {i} 的双语译文不是两行")
            if not looks_translated(lines[0], target_language) or not looks_translated(
                lines[1], secondary_language
            ):
                untranslated += 1
            text = "\n".join(lines)
        out.append(text)
    if untranslated > len(block) // 2:
        # i18n-ignore: model prompt body and internal retry diagnostics
        raise ValueError(f"{untranslated}/{len(block)} 条疑似未翻译（仍是源语言）")
    alignment = check_block_alignment(
        [src for _, src in block],
        out,
        target_language=target_language,
        secondary_language=secondary_language,
        preserved_source_line=preserved_source_line,
        glossary=glossary,
        cue_indices=[i for i, _ in block],
    )
    if not alignment.ok:
        # i18n-ignore: model prompt body and internal retry diagnostics
        raise BlockAlignmentError(alignment.reason or "块内译文与源条目错位")
    return out


async def translate_events(
    chat: ChatFn,
    events: list[SubEvent],
    ctx: FilmContext,
    target_language: str,
    *,
    file_id: int,
    secondary_language: str | None = None,
    source_language: str | None = None,
    progress: Callable[[TranslationProgress], None] | None = None,
    phase: Callable[[str, dict], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    throttle: ProviderThrottle | None = None,
) -> tuple[list[SubEvent], TranslationStats]:
    """整片翻译：术语表 → 分块翻译（带断点/重试/熔断）→ 保时间轴回填。"""
    stats = TranslationStats()
    has_truncated_failure = False
    active_throttle = throttle or ProviderThrottle()
    output_key = (
        target_language if secondary_language is None else f"{target_language}-{secondary_language}"
    )
    preserved_source_line = resolve_preserved_source_line(
        target_language,
        secondary_language,
        source_language,
        events=events,
    )
    checkpoint_version = (
        _CHECKPOINT_VERSION_PRESERVED
        if preserved_source_line is not None
        else _CHECKPOINT_VERSION_LEGACY
    )
    checkpoint = Checkpoint(
        file_id,
        output_key,
        source_fingerprint(
            events,
            target_language,
            secondary_language,
            preserved_source_line=preserved_source_line,
        ),
        version=checkpoint_version,
    )
    checkpoint.load()

    numbered = list(enumerate((t for _, _, t in events), start=0))
    blocks = [numbered[i : i + BLOCK_SIZE] for i in range(0, len(numbered), BLOCK_SIZE)]
    if checkpoint.legacy_without_failure_metadata:
        # 兼容修复前已经产生的断点：旧格式没有失败标记，但失败回退保存的是
        # 整块原文。整块逐字等于源文可可靠识别为回退结果，补标后立即升级格式。
        checkpoint.failed_blocks = {
            bi
            for bi, result in checkpoint.blocks.items()
            if 0 <= bi < len(blocks) and result == [text for _, text in blocks[bi]]
        }
        checkpoint.save()
        logger.info(
            "旧版字幕翻译断点已升级：识别到 %d 个历史失败块",
            len(checkpoint.failed_blocks),
        )

    stats.total_blocks = len(blocks)
    translated = {
        bi: result for bi, result in checkpoint.blocks.items() if 0 <= bi < stats.total_blocks
    }
    checkpoint.failed_blocks.intersection_update(translated)
    # 失败块存的是「保留原文」的占位而不是译文，续传必须重新翻译它们：
    # 只把它们记账、不重排队，会让任务一开跑就因历史失败数顶穿熔断阈值而
    # 立刻中止，而失败块永远得不到第二次机会——续传彻底死锁。改模型配置后
    # 重新发起也救不回来，因为断点按源文件指纹命中的还是同一份记录。
    # 熔断改为只统计本次运行真正失败的块，历史失败块重译成功即自动出账。
    for bi in sorted(checkpoint.failed_blocks):
        translated.pop(bi, None)
    if checkpoint.failed_blocks:
        logger.info(
            "断点中有 %d 个失败块（此前保留原文），本次续传将重新翻译",
            len(checkpoint.failed_blocks),
        )
    active_started: dict[int, float] = {}
    last_completed_at: float | None = None

    def notify(active: tuple[int, ...] = ()) -> None:
        if progress is None:
            return
        now = time.monotonic()
        active_indices = tuple(index - 1 for index in active)
        oldest_active = max(
            (now - active_started[index] for index in active_indices if index in active_started),
            default=0.0,
        )
        progress(
            TranslationProgress(
                done_blocks=len(translated),
                total_blocks=stats.total_blocks,
                done_events=sum(len(blocks[bi]) for bi in translated),
                total_events=len(events),
                active_blocks=active,
                concurrency=active_throttle.concurrency,
                oldest_active_seconds=max(0, int(oldest_active)),
                last_completed_seconds_ago=(
                    max(0, int(now - last_completed_at)) if last_completed_at is not None else None
                ),
                validation_retries=stats.validation_retries,
                rate_limit_count=stats.rate_limit_count,
            )
        )

    def _emit_running_phase() -> None:
        if phase is None:
            return
        if active_throttle.min_interval > 0:
            phase(
                "translating",
                stored_fields(
                    "library.subtitleJob.paced",
                    seconds=max(1, int(round(active_throttle.min_interval))),
                ),
            )
        else:
            phase(
                "translating",
                stored_fields("library.subtitleJob.parallel", count=active_throttle.concurrency),
            )

    notify()
    if checkpoint.glossary:
        glossary = checkpoint.glossary
    else:
        if phase is not None:
            phase("glossary", stored_fields("library.subtitleJob.glossary"))
        glossary_task = asyncio.create_task(
            build_glossary(
                chat,
                events,
                ctx,
                target_language,
                secondary_language,
                preserved_source_line=preserved_source_line,
                throttle=active_throttle,
                cancelled=cancelled,
            ),
            name="subtitle-build-glossary",
        )
        glossary_started = time.monotonic()
        try:
            while not glossary_task.done():
                done, _pending = await asyncio.wait(
                    {glossary_task}, timeout=_PROGRESS_HEARTBEAT_SECONDS
                )
                if done:
                    break
                if cancelled is not None and cancelled():
                    raise TranslationAborted(stored_fields("library.subtitleJob.cancelledSaved"))
                if phase is not None:
                    elapsed = max(1, int(time.monotonic() - glossary_started))
                    phase(
                        "glossary",
                        stored_fields("library.subtitleJob.glossaryElapsed", seconds=elapsed),
                    )
            glossary = await glossary_task
        finally:
            if not glossary_task.done():
                glossary_task.cancel()
                await asyncio.gather(glossary_task, return_exceptions=True)
        checkpoint.glossary = glossary
        checkpoint.save()
    stats.glossary = glossary
    system = system_prompt(
        ctx,
        glossary,
        target_language,
        secondary_language,
        preserved_source_line=preserved_source_line,
    )
    _emit_running_phase()

    remaining = deque(bi for bi in range(stats.total_blocks) if bi not in translated)
    running: dict[asyncio.Task[tuple[int, list[str], bool, int, bool]], tuple[int, int]] = {}
    rate_limit_attempts: dict[int, int] = {}

    def _active_block_numbers() -> tuple[int, ...]:
        return tuple(sorted(bi + 1 for bi, _ in running.values()))

    def schedule() -> None:
        while len(running) < active_throttle.concurrency and remaining:
            if active_throttle.wait_seconds() > 0:
                return
            dispatch_epoch = active_throttle.reserve_dispatch()
            bi = remaining.popleft()
            block = blocks[bi]
            previous_source = (
                [text for _, text in blocks[bi - 1][-_CONTEXT_LINES:]] if bi > 0 else []
            )
            context: list[tuple[str, str]] = []
            if bi > 0 and (bi - 1) in translated and (bi - 1) not in checkpoint.failed_blocks:
                context = _build_rolling_context(
                    previous_source,
                    translated[bi - 1][-_CONTEXT_LINES:],
                    preserved_source_line,
                )
            task = asyncio.create_task(
                _translate_block(
                    chat,
                    system,
                    block,
                    bi,
                    target_language,
                    secondary_language,
                    preserved_source_line=preserved_source_line,
                    glossary=glossary,
                    context=context,
                    previous_source=previous_source,
                ),
                name=f"subtitle-translate-block-{bi + 1}",
            )
            running[task] = (bi, dispatch_epoch)
            active_started[bi] = time.monotonic()

    schedule()
    notify(_active_block_numbers())
    try:
        while running or remaining:
            if cancelled is not None and cancelled():
                raise TranslationAborted(stored_fields("library.subtitleJob.cancelledSaved"))

            if not running:
                # 限流或节奏等待且没有在途调用时，小步等待以便及时响应用户停止。
                await _wait_for_throttle(active_throttle, cancelled=cancelled)
                schedule()
                notify(_active_block_numbers())
                continue

            ready_wait = active_throttle.wait_seconds()
            wait_timeout = _PROGRESS_HEARTBEAT_SECONDS
            if ready_wait > 0 and len(running) < active_throttle.concurrency and remaining:
                wait_timeout = min(wait_timeout, ready_wait)
            done, _pending = await asyncio.wait(
                running,
                return_when=asyncio.FIRST_COMPLETED,
                timeout=wait_timeout,
            )
            if not done:
                schedule()
                notify(_active_block_numbers())
                continue
            # 同一批完成的调用中即使有一个抛错，也要先把其他成功结果写入断点，
            # 避免上游瞬时错误让已经付费完成的块白白丢失。
            ordered_done = sorted(done, key=lambda task: running[task][0])
            finished_blocks = {task: running.pop(task) for task in ordered_done}
            for bi, _epoch in finished_blocks.values():
                active_started.pop(bi, None)
            # 同一事件循环 tick 内完成的块按原顺序落断点，文件始终由这个
            # 协调器单写，避免多个模型回调同时覆盖 checkpoint。
            results: list[tuple[int, list[str], bool, int, bool]] = []
            rate_limited: list[tuple[int, int, float | None, int]] = []
            first_error: BaseException | None = None
            for task in ordered_done:
                try:
                    results.append(task.result())
                except ChatRateLimited as exc:
                    stats.rate_limit_count += 1
                    bi, dispatch_epoch = finished_blocks[task]
                    attempt = rate_limit_attempts.get(bi, 0) + 1
                    rate_limit_attempts[bi] = attempt
                    if attempt > _RATE_LIMIT_MAX_RETRIES:
                        active_throttle.on_rate_limit(
                            dispatch_epoch,
                            retry_after=exc.retry_after,
                            attempt=attempt,
                        )
                        if first_error is None:
                            first_error = TranslationRateLimited(exc.retry_after)
                        continue
                    rate_limited.append((bi, dispatch_epoch, exc.retry_after, attempt))
                except BaseException as exc:  # noqa: BLE001 -- 写完同批成功断点再原样抛出
                    if first_error is None:
                        first_error = exc
            clean_successes = 0
            for bi, result, block_failed, validation_retries, block_truncated in results:
                rate_limit_attempts.pop(bi, None)
                stats.validation_retries += validation_retries
                translated[bi] = result
                checkpoint.blocks[bi] = result
                if block_failed:
                    checkpoint.failed_blocks.add(bi)
                    stats.failed_blocks += 1
                    if block_truncated:
                        has_truncated_failure = True
                    stats.kept_original += len(blocks[bi])
                else:
                    clean_successes += 1
                    # 历史失败块这次翻成了：从断点的失败名单里销账，
                    # 否则下次续传还会白白重译一遍已经成功的块。
                    checkpoint.failed_blocks.discard(bi)
                checkpoint.save()
                last_completed_at = time.monotonic()
                notify(_active_block_numbers())

            if rate_limited:
                # 限流块放回队首，同一波 429 只降一次并发；已在途调用不取消，
                # 以免供应商其实已经开始计费却丢掉返回结果。
                for bi, *_ in reversed(rate_limited):
                    remaining.appendleft(bi)
                previous_concurrency = active_throttle.concurrency
                max_delay = 0.0
                for _bi, dispatch_epoch, retry_after, attempt in rate_limited:
                    delay, _, _ = active_throttle.on_rate_limit(
                        dispatch_epoch,
                        retry_after=retry_after,
                        attempt=attempt,
                    )
                    max_delay = max(max_delay, delay)
                wait_seconds = max(1, int(max_delay + 0.999))
                logger.warning(
                    "字幕翻译触发模型限流：并发 %d → %d，节奏间隔 %.1fs，%d 秒后重试 %d 个块",
                    previous_concurrency,
                    active_throttle.concurrency,
                    active_throttle.min_interval,
                    wait_seconds,
                    len(rate_limited),
                )
                if phase is not None:
                    phase(
                        "translating",
                        stored_fields(
                            "library.subtitleJob.rateLimited",
                            count=active_throttle.concurrency,
                            seconds=wait_seconds,
                        ),
                    )
            else:
                grew = False
                for _ in range(clean_successes):
                    if active_throttle.on_success():
                        grew = True
                if grew and active_throttle.had_congestion:
                    logger.info(
                        "模型调用已稳定，字幕翻译并发恢复至 %d", active_throttle.concurrency
                    )
                    if phase is not None:
                        phase(
                            "translating",
                            stored_fields(
                                "library.subtitleJob.recovered", count=active_throttle.concurrency
                            ),
                        )
                elif results and active_throttle.wait_seconds() <= 0:
                    _emit_running_phase()
            notify(_active_block_numbers())
            if first_error is not None:
                raise first_error
            if (
                stats.total_blocks
                and stats.failed_blocks / stats.total_blocks > FAILED_BLOCK_ABORT_RATE
            ):
                raise TranslationAborted(
                    stored_fields(
                        "library.subtitleJob.circuitBreaker",
                        failed=stats.failed_blocks,
                        total=stats.total_blocks,
                    ),
                    failed_block_truncated=has_truncated_failure,
                )
            schedule()
            notify(_active_block_numbers())
    finally:
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)

    texts = [t for bi in range(len(blocks)) for t in translated[bi]]
    out = [(s, e, texts[i]) for i, (s, e, _) in enumerate(events)]
    return out, stats


def write_srt(events: list[SubEvent], path: Path) -> None:
    """UTF-8 srt 落盘（v1 恒 srt，§3.2）。

    先写临时文件、fsync 后再改名：断电后要么是旧文件、要么是完整的新文件。识别外挂
    之后会被直接复用，不能留下名字换上了、内容只落了一半的文件。
    """
    import pysubs2

    subs = pysubs2.SSAFile()
    for start, end, text in events:
        subs.append(pysubs2.SSAEvent(start=start, end=end, text=text.replace("\n", "\\N")))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(subs.to_string("srt"), encoding="utf-8")
    _fsync(tmp)
    tmp.replace(path)


def _fsync(path: Path) -> None:
    """改名之前先落盘：不然断电后可能留下名字已经换上、内容却是空的文件。"""
    with open(path, "rb") as fh:
        os.fsync(fh.fileno())


# ---------------------------------------------------------------------------
# CPS 超标条目的二次压缩（§3.3"浓缩优先"的闭环，终检轮补）
# ---------------------------------------------------------------------------

_COMPRESS_BATCH = 30
_COMPRESS_PROMPT = (
    # i18n-ignore: model prompt body and internal retry diagnostics
    "下列译文在字幕显示时长内读不完，请在**不丢核心语义**的前提下压缩改写：\n"
    "每条给出目标字数上限，删冗余语气词、化长句为短句；禁增删条目、禁截断句意。\n"
    '只输出 JSON 对象，格式为 {{"items": [{{"i": 序号, "t": "压缩后译文"}}]}}：\n'
    "{payload}"
)


async def compress_overruns(
    chat: ChatFn,
    events: list[SubEvent],
    indices: list[int],
    ctx: FilmContext,
    target_language: str,
    secondary_language: str | None = None,
    glossary: dict[str, str] | None = None,
    *,
    throttle: ProviderThrottle | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[list[SubEvent], int]:
    """对超读速事件做限字数压缩重写；失败保留原译文。返回 (事件, 成功数)。

    上限字数按事件时长 × 9 字/秒（Netflix 简中成人标准）计算；单条低于
    4 字不再压（短句压无可压）。
    """
    todo = []
    for i in indices:
        start, end, text = events[i]
        limit = max(4, int((end - start) / 1000 * reading_speed_limit(target_language)))
        if len(text.replace("\n", "").replace(" ", "")) > limit:
            todo.append((i, text.replace("\n", " "), limit))
    if not todo:
        return events, 0

    out = list(events)
    compressed = 0
    active_throttle = throttle or ProviderThrottle()
    # 必须带术语表：压缩是对译文的二次改写，空表会让模型把人名地名重新
    # 意译一遍，全片一致性正好毁在这批被改写的行上。
    system = system_prompt(ctx, glossary or {}, target_language, secondary_language)
    for batch_start in range(0, len(todo), _COMPRESS_BATCH):
        if cancelled is not None and cancelled():
            break
        batch = todo[batch_start : batch_start + _COMPRESS_BATCH]
        payload = json.dumps(
            [{"i": i, "t": t, "max_chars": limit} for i, t, limit in batch],
            ensure_ascii=False,
        )
        by_index: dict[int, str] | None = None
        for attempt in range(_RATE_LIMIT_MAX_RETRIES + 1):
            try:
                await _wait_for_throttle(active_throttle, cancelled=cancelled)
                dispatch_epoch = active_throttle.reserve_dispatch()
                raw = await chat(
                    system,
                    _COMPRESS_PROMPT.format(payload=payload),
                    ChatCall(
                        purpose="compress",
                        event_count=len(batch),
                        bilingual=secondary_language is not None,
                        attempt=attempt + 1,
                    ),
                )
                active_throttle.on_success(allow_concurrency_growth=False)
                parsed = _parse_json_block(raw)
                by_index = {
                    int(item["i"]): str(item["t"]).strip()
                    for item in parsed
                    if isinstance(item, dict) and "i" in item and "t" in item
                }
                break
            except ChatRateLimited as exc:
                active_throttle.on_rate_limit(
                    dispatch_epoch,
                    retry_after=exc.retry_after,
                    attempt=attempt + 1,
                )
                if attempt >= _RATE_LIMIT_MAX_RETRIES:
                    logger.warning("超读速条目压缩持续触发限流（保留原译文）")
                    break
            except TranslationAborted:
                return out, compressed
            except Exception as exc:  # noqa: BLE001 -- 压缩是增益项,失败保留原译文
                logger.warning("超读速条目压缩失败（保留原译文）：%s", exc)
                break
        if by_index is None:
            continue
        for i, original, _limit in batch:
            text = by_index.get(i, "").strip()
            # 压缩结果必须真的更短且仍是目标语言,否则不采纳
            bilingual_valid = (
                secondary_language is None
                or len([line for line in text.splitlines() if line.strip()]) == 2
            )
            if (
                text
                and len(text) < len(original)
                and bilingual_valid
                and looks_translated(text, target_language)
            ):
                start, end, _ = out[i]
                out[i] = (start, end, text)
                compressed += 1
    return out, compressed
