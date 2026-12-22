"""字幕生成领域管线：选源 → 同步质检 → 翻译 → 机检 → 落盘 → 台账刷新。

任务状态、去重、取消和恢复全部由持久化 Job 负责。本模块只保留同步预检与
可恢复的领域执行体，不维护第二套进程内状态。相同文件由 Job 资源锁单飞，
不同文件可并行执行；每个文件内部的模型调用另有自适应并发与限流退避。
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import glob
import logging
import re as _re
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from movieclaw_api.exceptions import AppException, BadRequestException, NotFoundException
from movieclaw_api.i18n import t
from movieclaw_api.i18n.stored import reference, stored_fields
from movieclaw_api.schemas.base import utc_isoformat
from movieclaw_api.services import jobs, media_extract
from movieclaw_api.services.library.subtitles import (
    discover_external_subtitles,
    match_subtitle_filename,
)
from movieclaw_api.services.subtitle_gen import (
    asr,
    extract,
    pgs,
    source,
    sync,
    translate,
    validate,
)
from movieclaw_db.engine import get_database
from movieclaw_db.models import FileState, LibraryFile, MediaItem, MediaMetadata, utcnow

logger = logging.getLogger("movieclaw_api.subtitle_gen")

#: 每千字符对白的估算 token 量（原文+译文+提示词开销的经验粗估，
#: 只用于发起前的确认展示，不参与任何限额判断）
_TOKENS_PER_KCHAR = 2600
#: 内封轨还没读出来时按片长粗估：常见影视剧每分钟约 12 条对白、每条约 40 字符。
#: 只给确认前一个量级参考，读出字幕后按实际对白翻译。
_EVENTS_PER_MINUTE = 12
_CHARS_PER_EVENT = 40


@dataclass
class SubtitleLlmUsage:
    """字幕任务的模型用量聚合器；并发回调只做无 await 的原子快照更新。"""

    request_count: int = 0
    failed_request_count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    total_duration_ms: int = 0
    max_duration_ms: int = 0
    thinking_response_count: int = 0
    by_purpose: dict[str, dict[str, int]] = field(default_factory=dict)
    finish_reasons: dict[str, int] = field(default_factory=dict)
    last_call: dict[str, object] = field(default_factory=dict)

    def record_success(
        self,
        call: translate.ChatCall,
        *,
        duration_ms: int,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        cache_read_tokens: int,
        finish_reason: str | None,
        has_thinking: bool,
    ) -> None:
        self.request_count += 1
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        self.total_tokens += total_tokens
        self.cache_read_tokens += cache_read_tokens
        self.total_duration_ms += duration_ms
        self.max_duration_ms = max(self.max_duration_ms, duration_ms)
        if has_thinking:
            self.thinking_response_count += 1
        reason = finish_reason or "unknown"
        self.finish_reasons[reason] = self.finish_reasons.get(reason, 0) + 1
        bucket = self.by_purpose.setdefault(
            call.purpose,
            {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "duration_ms": 0},
        )
        bucket["requests"] += 1
        bucket["prompt_tokens"] += prompt_tokens
        bucket["completion_tokens"] += completion_tokens
        bucket["duration_ms"] += duration_ms
        self.last_call = {
            "purpose": call.purpose,
            "block_index": call.block_index,
            "attempt": call.attempt,
            "duration_ms": duration_ms,
            "finish_reason": reason,
        }

    def record_failure(
        self, call: translate.ChatCall, *, duration_ms: int, error_code: str
    ) -> None:
        self.request_count += 1
        self.failed_request_count += 1
        self.total_duration_ms += duration_ms
        self.max_duration_ms = max(self.max_duration_ms, duration_ms)
        bucket = self.by_purpose.setdefault(
            call.purpose,
            {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "duration_ms": 0},
        )
        bucket["requests"] += 1
        bucket["duration_ms"] += duration_ms
        self.last_call = {
            "purpose": call.purpose,
            "block_index": call.block_index,
            "attempt": call.attempt,
            "duration_ms": duration_ms,
            "error_code": error_code,
        }

    def snapshot(self) -> dict[str, object]:
        """返回全新字典，避免 Job 轮询比较被后续原地更新污染。"""
        return {
            "request_count": self.request_count,
            "failed_request_count": self.failed_request_count,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "total_duration_ms": self.total_duration_ms,
            "max_duration_ms": self.max_duration_ms,
            "thinking_response_count": self.thinking_response_count,
            "by_purpose": {key: dict(value) for key, value in self.by_purpose.items()},
            "finish_reasons": dict(self.finish_reasons),
            "last_call": dict(self.last_call),
        }


@dataclass
class GenState:
    """单次领域执行的内存快照；Job 处理器定期把它持久化为公共进度。"""

    # 阶段值由前端映射成稳定的五步进度，message 则描述阶段内的即时动作。
    phase: str = "preparing"
    message: str = stored_fields("library.subtitleJob.preparing")["message"]
    message_key: str | None = None
    message_params: dict = field(default_factory=dict)
    done_blocks: int = 0
    total_blocks: int = 0
    done_events: int = 0
    total_events: int = 0
    active_blocks: tuple[int, ...] = ()
    parallelism: int = 0
    oldest_active_seconds: int = 0
    last_completed_seconds_ago: int | None = None
    validation_retries: int = 0
    rate_limit_count: int = 0
    uses_ocr: bool = False
    target_language: str = "chs"
    secondary_language: str | None = None
    source_candidate_key: str | None = None
    # 读取阶段（extracting）：排队等全局读取闸门，或已读到片中的哪个时间点
    extract_queued: bool = False
    extract_position_seconds: float | None = None
    extract_duration_seconds: int | None = None
    # 识别阶段（transcribing）：已识别到片中的哪个时间点；本机为播放转码时暂停
    uses_asr: bool = False
    transcribe_position_seconds: float | None = None
    transcribe_duration_seconds: int | None = None
    transcribe_paused: bool = False
    provider_key: str | None = None
    llm_usage: SubtitleLlmUsage = field(default_factory=SubtitleLlmUsage)

    def set_message(self, key: str, **params) -> None:
        message = stored_fields(key, **params)
        self.message = message["message"]
        self.message_key = message["message_key"]
        self.message_params = message["message_params"]


@dataclass
class GenResult:
    """字幕领域执行结论；成功后被写入 Job.result。"""

    ok: bool
    message: str
    filename: str | None = None
    report: validate.QualityReport | None = None
    sync_score: float | None = None
    sync_offset_ms: int | None = None
    source_desc: str | None = None
    finished_at: object = None
    message_key: str | None = None
    message_params: dict = field(default_factory=dict)
    source_message: dict | None = None


async def _load_row(session: AsyncSession, file_id: int) -> LibraryFile:
    row = (
        await session.execute(select(LibraryFile).where(LibraryFile.id == file_id))
    ).scalar_one_or_none()
    if row is None or row.state != FileState.IN_PLACE:
        raise NotFoundException(message_key="errors.subtitles.fileMissing", params={"id": file_id})
    return row


async def _film_context(
    session: AsyncSession, row: LibraryFile
) -> tuple[translate.FilmContext, str | None]:
    item = await session.get(MediaItem, row.media_item_id) if row.media_item_id else None
    meta = None
    if row.media_item_id:
        meta = (
            await session.execute(
                select(MediaMetadata).where(MediaMetadata.media_item_id == row.media_item_id)
            )
        ).scalar_one_or_none()
    ctx = translate.FilmContext(
        title=item.title if item else Path(row.file_path).stem,
        year=item.year if item else None,
        genres=list(meta.genres or []) if meta else [],
        overview=meta.overview if meta else None,
    )
    return ctx, (meta.original_language if meta else None)


# 输出语言是产品能力边界，也是提示词、文件名和断点身份的一部分。语言 token
# 采用项目既有短码；外挂文件末段另写 ISO 639-2/B，兼容 Jellyfin/Plex/Kodi。
# 值是展示名的消息键（library.subtitleLanguages.*），渲染时按读者语言取
OUTPUT_LANGUAGES: dict[str, str] = {
    code: f"library.subtitleLanguages.{code}"
    for code in (
        "chs", "cht", "eng", "jpn", "kor", "fre", "ger", "spa", "ita", "por", "rus", "tha",
    )
}
_FILENAME_LANGUAGE = {"chs": "chi", "cht": "chi"}
_LANGUAGE_TOKEN = _re.compile(r"^[a-z0-9-]{2,16}$")


def ensure_language_token(target_language: str) -> str:
    token = target_language.strip().lower()
    if not _LANGUAGE_TOKEN.fullmatch(token):
        raise BadRequestException(
            message_key="errors.subtitles.languageTokenInvalid",
            params={"language": f"{target_language!r}"},
        )
    return token


def ensure_output_languages(
    target_language: str, secondary_language: str | None = None
) -> tuple[str, str | None]:
    """校验用户选择的单语/双语输出；双语两行不能选择同一种语言。"""
    target = ensure_language_token(target_language)
    secondary = ensure_language_token(secondary_language) if secondary_language else None
    if target not in OUTPUT_LANGUAGES:
        raise BadRequestException(
            message_key="errors.subtitles.languageUnsupported", params={"language": target}
        )
    if secondary is not None and secondary not in OUTPUT_LANGUAGES:
        raise BadRequestException(
            message_key="errors.subtitles.languageUnsupported", params={"language": secondary}
        )
    if secondary == target:
        raise BadRequestException(message_key="errors.subtitles.bilingualLanguagesSame")
    return target, secondary


def subtitle_output_key(target_language: str, secondary_language: str | None = None) -> str:
    target, secondary = ensure_output_languages(target_language, secondary_language)
    return target if secondary is None else f"{target}-{secondary}"


def subtitle_output_label(target_language: str, secondary_language: str | None = None) -> str:
    target, secondary = ensure_output_languages(target_language, secondary_language)
    if secondary is None:
        return t(OUTPUT_LANGUAGES[target])
    return t(
        "library.subtitleJob.bilingualLabel",
        primary=t(OUTPUT_LANGUAGES[target]),
        secondary=t(OUTPUT_LANGUAGES[secondary]),
    )


def _sidecar_path(
    row: LibraryFile, target_language: str, secondary_language: str | None = None
) -> Path:
    video = Path(row.file_path)
    target, secondary = ensure_output_languages(target_language, secondary_language)
    language = _FILENAME_LANGUAGE.get(target, target)
    title = f"ai-{target}" if target != language else "ai"
    if secondary is not None:
        title = f"ai-bilingual-{target}-{secondary}"
    return video.parent / f"{video.stem}.{title}.{language}.srt"


def _legacy_sidecar_path(row: LibraryFile, target_language: str) -> Path:
    """v2.1 及更早版本的 AI 字幕命名；只用于无重复迁移。"""
    video = Path(row.file_path)
    target = ensure_language_token(target_language)
    return video.parent / f"{video.stem}.{target}.ai.srt"


def _pgs_sidecar_path(row: LibraryFile, source_language: str) -> Path:
    """PGS OCR 通过完整度检查后的可复用外挂，语言码保持播放器可识别。"""
    video = Path(row.file_path)
    normalized = source.normalize_language(source_language) or "und"
    language = _FILENAME_LANGUAGE.get(normalized, normalized)
    return video.parent / f"{video.stem}.pgs-ocr.{language}.srt"


def _asr_sidecar_path(row: LibraryFile, language: str) -> Path:
    """本地语音识别的产物外挂（与 ``pgs-ocr`` 同理）：翻译失败也留着，可以单独使用。"""
    video = Path(row.file_path)
    return video.parent / f"{video.stem}.asr.{language}.srt"


#: 台词语言 → 视为同一种语言的输出语言（docs/design/subtitle-asr.md §4.4）。粤语口语字不等于
#: 书面中文，不在表里，照样交给翻译
_SAME_OUTPUT = {"zh": "chs", "en": "eng", "ja": "jpn", "ko": "kor"}


def _needs_translation(
    candidate: source.RankedCandidate | None,
    target: str,
    secondary: str | None,
    spoken: str | None = None,
) -> bool:
    """音轨识别且台词语言就是目标语言（单语）时，识别结果就是成品，不调用模型。

    台词语言未知时先按要翻译算（预检估 token、要求配好模型），识别出来再判。
    """
    if candidate is None or candidate.candidate.kind != "audio" or secondary is not None:
        return True
    language = spoken or candidate.candidate.spoken_language
    return _SAME_OUTPUT.get(language or "") != target


def _fresh_after(path: Path, video: Path) -> bool:
    """产物存在、非空、且比视频新（视频换了就作废）。"""
    try:
        stat = path.stat()
        return stat.st_size > 0 and stat.st_mtime_ns > video.stat().st_mtime_ns
    except OSError:
        return False


#: 识别外挂的语言码 → 台词语言（台词语言未知、复用旧结果时用；chi 按普通话算）
_TOKEN_SPOKEN = {"chi": "zh", "eng": "en", "jpn": "ja", "kor": "ko"}


def _asr_wav_path(row: LibraryFile, index: int) -> Path:
    return extract.cache_dir() / f"{row.id}.a{index}.16k.wav"


def _asr_checkpoint_path(row: LibraryFile, index: int) -> Path:
    return extract.cache_dir() / f"{row.id}.a{index}.asr.jsonl"


def _file_identity(path: Path) -> list[int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return [stat.st_size, stat.st_mtime_ns]


def _asr_identity(row: LibraryFile, index: int, spoken: str | None) -> dict:
    """（阻塞）识别断点的身份：同一个视频文件、同一条音轨与声道取法、同一台词语言。"""
    streams = row.audio_streams or []
    center = asr.wants_center(streams[index]) if index < len(streams) else False
    return {
        "video": [row.file_path, *(_file_identity(Path(row.file_path)) or [])],
        "track": index,
        "center": center,
        "language": spoken,
    }


def _asr_sidecars(row: LibraryFile) -> list[Path]:
    """（阻塞）视频旁边已有的识别外挂（``<stem>.asr.<语言>.srt``），新的在前。"""
    video = Path(row.file_path)
    found: list[tuple[int, Path]] = []
    for path in video.parent.glob(glob.escape(video.stem) + ".asr.*.srt"):
        identity = _file_identity(path)
        if identity is not None:
            found.append((identity[1], path))
    return [path for _, path in sorted(found, reverse=True)]


def _reusable_asr(
    row: LibraryFile, token: str | None, stale: dict | None = None
) -> tuple[Path, list[extract.SubEvent], str] | None:
    """（阻塞）可以直接复用的识别外挂：（外挂路径, 字幕条, 语言码）。

    要比视频新、不是这次要作废的旧结果（``stale``：重新识别前已有的外挂，文件名 →
    [大小, 修改时间]）、读得出来且非空。识别成功后才原子写出外挂，半截结果留在断点中。
    ``token`` 是识别结果的语言码；台词语言未知时为 None，取最新的一份。
    """
    video = Path(row.file_path)
    paths = [_asr_sidecar_path(row, token)] if token else _asr_sidecars(row)
    for path in paths:
        if not _fresh_after(path, video):
            continue
        if stale and stale.get(path.name) == _file_identity(path):
            continue
        try:
            raw = path.read_bytes()
            events = extract.parse_events(
                extract.decode_subtitle_bytes(raw, str(path)), str(path)
            )
        except Exception:  # noqa: BLE001 -- 读不出来就当没有，重新识别
            logger.warning("识别外挂读不出来，不复用：%s", path, exc_info=True)
            continue
        if source.assess_events(events, row.duration_seconds, provenance="asr").ok:
            return path, events, path.name[len(video.stem) + len(".asr.") : -len(".srt")]
        logger.warning("识别外挂不完整，不复用：%s", path)
    return None


def _asr_stale(row: LibraryFile, index: int, spoken: str | None) -> dict:
    """（阻塞）重新识别时要作废的旧结果：此刻已有的识别外挂与识别断点。

    记身份而不是当场删除：重新识别失败时旧外挂还在；任务重启时这次自己写出的新结果
    身份不同，照常复用，不会一重启就再识别一遍。
    """
    checkpoint = asr.Checkpoint.load(
        _asr_checkpoint_path(row, index), _asr_identity(row, index, spoken)
    )
    return {
        "sidecars": {path.name: _file_identity(path) for path in _asr_sidecars(row)},
        "checkpoint": checkpoint.created_ns or None,
    }


@dataclass
class Preview:
    """发起前的确认素材（§6：展示选源结果与成本估算）。

    预检只读数据库和现成产物，永远是毫秒级：内封轨还没读取过时不在请求里读
    （大文件在 NAS 上要几分钟，iOS 与网页 20 秒就超时），而是照常选中它、按
    片长粗估成本，并用 ``reference_notice`` 讲清楚「任务第一步会先读取」。
    """

    candidates: list[source.RankedCandidate]
    chosen: source.RankedCandidate | None
    event_count: int
    estimated_tokens: int
    already_generated: bool
    warnings: list[str]
    pgs_conversion: PgsConversionPlan | None
    blocker: PreviewBlocker | None
    output_filename: str | None = None
    selected_source_key: str | None = None
    #: 非空 = 参考字幕还没读取过：event_count 为 0，estimated_tokens 按片长粗估
    reference_notice: str | None = None
    reference_notice_message: dict | None = None
    warning_messages: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class PreviewBlocker:
    """预检未通过时面向产品层的结构化解释，而不是一条不可行动的错误。"""

    code: str
    title: str
    message: str
    suggestions: list[str]
    title_key: str | None = None
    message_key: str | None = None
    message_params: dict = field(default_factory=dict)
    suggestion_messages: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class PgsConversionPlan:
    """没有文本源时，预检选中的 PGS 轨道及当前设备能力。"""

    candidate: source.RankedCandidate
    capability: pgs.Capability
    language: pgs.OcrLanguageDecision
    language_options: tuple[tuple[str, str], ...] = ()


def candidate_key(candidate: source.RankedCandidate) -> str:
    """候选字幕的稳定中性引用；内封用序号，外挂用完整文件名。"""
    return f"{candidate.candidate.kind}:{candidate.candidate.key}"


def candidate_selectable(candidate: source.RankedCandidate) -> bool:
    """文本字幕可直接选择，PGS 可选择后进入 OCR；其他排除项不可选。"""
    return candidate.exclusion_code in {None, "pgs"}


async def _source_fingerprint(row: LibraryFile, selected_source_key: str) -> dict[str, int]:
    """记录预检实际读取的源文件身份，防止长时间排队后翻译另一份内容。"""
    kind, separator, key = selected_source_key.partition(":")
    if not separator or kind not in {"embedded", "external", "audio"}:
        raise BadRequestException(message_key="errors.subtitles.referenceInvalid")
    if kind == "external":
        known = {str(item.get("filename")) for item in row.external_subtitles or []}
        if key not in known:
            raise BadRequestException(message_key="errors.subtitles.referenceRemoved")
        path = Path(row.file_path).parent / key
    else:
        path = Path(row.file_path)
    try:
        stat = await asyncio.to_thread(path.stat)
    except OSError as exc:
        raise BadRequestException(message_key="errors.subtitles.referenceUnreadable") from exc
    return {"size_bytes": stat.st_size, "file_mtime_ns": stat.st_mtime_ns}


async def _verify_source_fingerprint(
    file_id: int,
    selected_source_key: str,
    expected: dict[str, object],
) -> None:
    """执行前复验源文件；不允许重试任务静默改用已变化的片源或字幕。"""
    db = get_database()
    async with db.session() as session:
        row = await _load_row(session, file_id)
    try:
        actual = await _source_fingerprint(row, selected_source_key)
    except AppException as exc:
        raise jobs.JobFailed(
            exc.message,
            message_key=exc.message_key,
            message_params=exc.params,
            code="SUBTITLE_SOURCE_UNAVAILABLE",
            actions=[
                {"type": "handoff_agent", "label": "交给 Agent", "label_key": "activity.jobs.agent"}
            ],
        ) from exc
    if actual != expected:
        raise jobs.JobFailed(
            **stored_fields("library.subtitleJob.sourceChanged"),
            code="SUBTITLE_SOURCE_CHANGED",
            actions=[
                {"type": "handoff_agent", "label": "交给 Agent", "label_key": "activity.jobs.agent"}
            ],
        )


def _with_audio_fallback(
    row: LibraryFile,
    ranked: list[source.RankedCandidate],
    requested_key: str | None,
    original_language: str | None,
) -> list[source.RankedCandidate]:
    """文本字幕与 PGS 都选不到时追加音轨识别候选（docs/design/subtitle-asr.md §3）。

    已有目标语言字幕时不追加：那是「已经有了」，不是「没有可用字幕」。识别过的文件
    （有识别外挂）也列出音轨，但只供用户主动选它重新识别，默认不选（``on_request``）。
    请求显式指定 ``audio:<k>`` 时总是追加（CLI、Agent 与测试用）。
    """
    explicit = bool(requested_key and requested_key.startswith("audio:"))
    fallback = not (
        any(candidate_selectable(item) for item in ranked)
        or any(item.exclusion_code == "target_language" for item in ranked)
    )
    recognized = any(item.candidate.provenance == "asr" for item in ranked)
    if not (explicit or fallback or recognized):
        return ranked
    audio = source.audio_candidate(
        row, original_language=original_language, recognized=recognized and not fallback
    )
    if audio is None:
        return ranked
    audio.on_request = not fallback
    return [*ranked, audio]


def _select_reference(
    ranked: list[source.RankedCandidate], requested_key: str | None
) -> source.RankedCandidate | None:
    """绑定用户指定候选；未指定时优先英语，再回退既有质量排序。"""
    if requested_key is not None:
        selected = next((item for item in ranked if candidate_key(item) == requested_key), None)
        if selected is None:
            raise BadRequestException(message_key="errors.subtitles.referenceMissing")
        if not candidate_selectable(selected):
            raise BadRequestException(
                message_key="errors.subtitles.referenceExcluded",
                params={"reason": selected.excluded_message or selected.excluded},
            )
        return selected

    # 只供主动选择的候选（识别过的音轨）不参与默认选择
    selectable = [item for item in ranked if candidate_selectable(item) and not item.on_request]
    # 默认英语符合绝大多数用户的二次翻译习惯；有文本英语时不为了同语种
    # PGS 多走一次 OCR，只有没有英语文本时才选择英语 PGS。
    english_text = [
        item
        for item in selectable
        if item.candidate.language == "eng" and item.exclusion_code is None
    ]
    if english_text:
        return english_text[0]
    english = [item for item in selectable if item.candidate.language == "eng"]
    if english:
        return english[0]
    return selectable[0] if selectable else None


def _auto_text_candidates(ranked: list[source.RankedCandidate]) -> list[source.RankedCandidate]:
    """未指定来源时按英语优先 + 既有质量排序列出全部可选文本轨（不含 PGS 与音轨）。"""
    text = [
        item
        for item in ranked
        if item.excluded is None and not item.on_request and item.candidate.kind != "audio"
    ]
    english = [item for item in text if item.candidate.language == "eng"]
    others = [item for item in text if item.candidate.language != "eng"]
    return [*english, *others]


def _usable_audio_fallback(
    row: LibraryFile,
    ranked: list[source.RankedCandidate],
    original_language: str | None,
) -> tuple[source.RankedCandidate | None, list[source.RankedCandidate]]:
    """所有文本候选均不合格时，仅以 ``on_request`` 暴露可用音轨供用户手动选择（绝不自动切换）。"""
    existing = next((c for c in ranked if c.candidate.kind == "audio"), None)
    if existing is not None:
        return (existing if existing.excluded is None else None), ranked
    audio = source.audio_candidate(row, original_language=original_language, recognized=False)
    if audio is None or audio.excluded is not None:
        return None, ranked
    audio.on_request = True
    return audio, [*ranked, audio]


def _choose_audio_suggestion(audio: source.RankedCandidate) -> dict:
    spoken = audio.candidate.spoken_language
    return stored_fields(
        "library.subtitlePreflight.chooseAudio",
        index=int(audio.candidate.key) + 1,
        hasLanguage="yes" if spoken else "no",
        language=reference("library.asrLanguages." + spoken) if spoken else "",
        source=candidate_key(audio),
    )


async def _pgs_plan(
    row: LibraryFile,
    ranked: list[source.RankedCandidate],
    *,
    original_language: str | None = None,
    requested_candidate_key: str | None = None,
    requested_ocr_language: str | None = None,
) -> PgsConversionPlan | None:
    """按既有顺序选 PGS；用户确认后只允许复验同一轨道和识别语言。"""
    first_unavailable: PgsConversionPlan | None = None
    for ranked_candidate in ranked:
        if ranked_candidate.exclusion_code != "pgs":
            continue
        candidate_key = f"{ranked_candidate.candidate.kind}:{ranked_candidate.candidate.key}"
        if requested_candidate_key and candidate_key != requested_candidate_key:
            continue

        language = pgs.infer_ocr_language(
            row,
            ranked_candidate.candidate,
            original_language,
        )
        if requested_ocr_language is not None:
            selected = pgs.normalize_ocr_language(requested_ocr_language)
            language = pgs.language_decision(
                code=selected,
                label=pgs.OCR_LANGUAGE_LABELS.get(selected) if selected else None,
                confirmation_required=selected is None,
                reason=(
                    stored_fields(
                        "library.subtitleOcr.confirmedLanguage",
                        language=reference("library.subtitleLanguages." + selected),
                    )
                    if selected
                    else stored_fields(
                        "library.subtitleOcr.invalidLanguage", language=requested_ocr_language
                    )
                ),
            )

        options: tuple[tuple[str, str], ...] = ()
        if language.code is not None:
            capability = await asyncio.to_thread(
                pgs.conversion_capability,
                row,
                ranked_candidate.candidate,
                language.code,
            )
            if language.confirmation_required and not capability.cached:
                options, representative = await asyncio.to_thread(pgs.available_ocr_languages)
                if language.code not in {code for code, _label in options}:
                    language = pgs.language_decision(
                        code=None,
                        label=None,
                        confirmation_required=True,
                        reason=(
                            stored_fields(
                                "library.subtitleOcr.packageUnavailable",
                                reason=language.reason_message or language.reason,
                            )
                        ),
                    )
                    if representative is not None:
                        capability = representative
        else:
            options, representative = await asyncio.to_thread(pgs.available_ocr_languages)
            capability = representative or await asyncio.to_thread(pgs.detect_capability, None)

        if capability.cached and language.confirmation_required:
            language = pgs.language_decision(
                code=language.code,
                label=language.label,
                confirmation_required=False,
                reason=stored_fields("library.subtitleOcr.cachedLanguage"),
            )
        plan = PgsConversionPlan(
            candidate=ranked_candidate,
            capability=capability,
            language=language,
            language_options=options,
        )
        if capability.available:
            return plan
        if first_unavailable is None:
            first_unavailable = plan
    return first_unavailable


def _blocker(
    code: str,
    title_key: str,
    message_key: str | None,
    suggestions: list,
    *,
    detail: dict | str | None = None,
    **params,
) -> PreviewBlocker:
    message = stored_fields(message_key, **params) if message_key else detail
    if isinstance(message, str):
        message = {"message": message}
    return PreviewBlocker(
        code=code,
        title=stored_fields(title_key)["message"],
        **message,
        title_key=title_key,
        suggestions=[item["message"] if isinstance(item, dict) else item for item in suggestions],
        suggestion_messages=[
            item if isinstance(item, dict) else {"message_key": None, "message": item}
            for item in suggestions
        ],
    )


def _output_message(target: str, secondary: str | None = None) -> dict:
    primary = reference("library.subtitleLanguages." + target)
    if secondary is None:
        return primary
    return reference(
        "library.subtitlePreflight.bilingual",
        primary=primary,
        secondary=reference("library.subtitleLanguages." + secondary),
    )


def _asr_blocker(
    audio: source.RankedCandidate, add_sidecar: dict, rescan: dict
) -> PreviewBlocker:
    """音轨识别候选也用不了时的说明：语言不支持、网盘文件，或运行环境缺识别组件。"""
    if audio.exclusion_code == "asr_language":
        params = (audio.excluded_message or {}).get("message_params") or {}
        return _blocker(
            "asr_language_unsupported",
            "library.subtitlePreflight.asrLanguageTitle",
            "library.subtitlePreflight.asrLanguage",
            [add_sidecar, rescan],
            language=params.get("language", ""),
        )
    if audio.exclusion_code == "asr_remote":
        return _blocker(
            "asr_remote",
            "library.subtitlePreflight.asrRemoteTitle",
            "library.subtitlePreflight.asrRemote",
            [add_sidecar],
        )
    return _blocker(
        "asr_unavailable",
        "library.subtitlePreflight.asrUnavailableTitle",
        "library.subtitlePreflight.asrUnavailable",
        [stored_fields("library.subtitlePreflight.asrUpdateImage"), add_sidecar],
    )


def _preview_blocker(
    ranked: list[source.RankedCandidate],
    pgs_plan: PgsConversionPlan | None = None,
    target_language: str = "chs",
    secondary_language: str | None = None,
    detail: dict | str | None = None,
    *,
    fallback_audio: source.RankedCandidate | None = None,
) -> PreviewBlocker:
    output = _output_message(target_language, secondary_language)
    add_sidecar = stored_fields("library.subtitlePreflight.addSidecar")
    rescan = stored_fields("library.subtitlePreflight.rescan")
    # 只供主动选择的音轨不改变「为什么没有默认参考」的结论
    ranked = [c for c in ranked if not c.on_request]
    if not ranked:
        return _blocker(
            "no_subtitle",
            "library.subtitlePreflight.noSubtitleTitle",
            "library.subtitlePreflight.noSubtitle",
            [add_sidecar, rescan],
        )
    audio = next((c for c in ranked if c.candidate.kind == "audio"), None)
    if audio is not None and audio.exclusion_code is not None:
        return _asr_blocker(audio, add_sidecar, rescan)
    if pgs_plan is not None:
        capability = pgs_plan.capability
        language = (
            reference("library.subtitleLanguages." + pgs_plan.language.code)
            if pgs_plan.language.code
            else reference("library.subtitlePreflight.waitingLanguage")
        )
        if capability.available:
            if pgs_plan.language.confirmation_required:
                return _blocker(
                    "pgs_conversion_required",
                    "library.subtitlePreflight.confirmLanguage",
                    "library.subtitlePreflight.imageNeedsLanguage",
                    [
                        stored_fields("library.subtitlePreflight.originalNotTarget", output=output),
                        stored_fields("library.subtitlePreflight.watchToCheck"),
                    ],
                    output=output,
                )
            return _blocker(
                "pgs_conversion_required",
                "library.subtitlePreflight.recognizeFirst",
                "library.subtitlePreflight.imageRecognize",
                [
                    stored_fields("library.subtitlePreflight.keepOriginals"),
                    stored_fields("library.subtitlePreflight.checkOcr"),
                ],
                language=language,
                output=output,
            )
        return _blocker(
            "pgs_conversion_unavailable",
            "library.subtitlePreflight.imageUnavailableTitle",
            "library.subtitlePreflight.imageUnavailable",
            list(capability.suggestion_refs or capability.suggestions),
        )
    if all(c.exclusion_code in {"graphic", "pgs"} for c in ranked):
        return _blocker(
            "graphics_only",
            "library.subtitlePreflight.imageUnavailableTitle",
            "library.subtitlePreflight.graphicsOnly",
            [add_sidecar, rescan],
            count=len(ranked),
        )
    if all(c.exclusion_code == "target_language" for c in ranked):
        return _blocker(
            "target_exists",
            "library.subtitlePreflight.targetTitle",
            "library.subtitlePreflight.targetExists",
            [stored_fields("library.subtitlePreflight.addOtherLanguage")],
            output=output,
        )
    if any(c.excluded is None for c in ranked):
        suggestions = [stored_fields("library.subtitlePreflight.chooseComplete"), rescan]
        if fallback_audio is not None and fallback_audio.excluded is None:
            suggestions.insert(0, _choose_audio_suggestion(fallback_audio))
        return _blocker(
            "unusable_text",
            "library.subtitlePreflight.unusableTitle"
            if detail
            else "library.subtitlePreflight.incompleteTitle",
            None if detail else "library.subtitlePreflight.unusable",
            suggestions,
            detail=detail,
        )
    graphic_count = sum(c.exclusion_code == "graphic" for c in ranked)
    return _blocker(
        "no_usable_reference",
        "library.subtitlePreflight.noUsableTitle",
        "library.subtitlePreflight.noUsable",
        [add_sidecar, rescan],
        count=len(ranked),
        hasGraphic="yes" if graphic_count else "no",
        graphic=graphic_count,
    )


async def preview(
    session: AsyncSession,
    file_id: int,
    target_language: str,
    *,
    secondary_language: str | None = None,
    source_candidate_key: str | None = None,
    pgs_ocr_language: str | None = None,
    retranscribe: bool = False,
) -> Preview:
    """选源 + 用现成产物做成本估算（不动 LLM，也不读视频）。

    HTTP 预检与发起生成共用它：两者都必须秒回。内封轨还没读取过时照常选中、
    按片长粗估，读取留给生成任务第一步（任务里有进度、可取消、重启可续）。
    """
    target_language, secondary_language = ensure_output_languages(
        target_language, secondary_language
    )
    row = await _load_row(session, file_id)
    _, original_language = await _film_context(session, row)
    # 双语允许把其中一种语言的现有字幕当参考；例如英语原字幕生成英中双语，
    # 不能因为第一行也是英语就把这条唯一参考排除。
    source_target = target_language if secondary_language is None else "__bilingual__"
    ranked = source.rank_candidates(
        row, original_language=original_language, target_language=source_target
    )
    ranked = _with_audio_fallback(row, ranked, source_candidate_key, original_language)
    selected = _select_reference(ranked, source_candidate_key)
    audio = selected is not None and selected.candidate.kind == "audio"
    auto_text = (
        source_candidate_key is None
        and selected is not None
        and selected.excluded is None
        and not audio
    )
    selected_candidates = (
        _auto_text_candidates(ranked)
        if auto_text
        else ([selected] if selected is not None else [])
    )
    warnings: list[str] = []
    warning_messages: list[dict] = []
    translation_needed = _needs_translation(selected, target_language, secondary_language)
    output_filename = (
        _sidecar_path(row, target_language, secondary_language).name
        if translation_needed
        else _asr_sidecar_path(row, selected.candidate.language or "und").name
    )
    already_generated = bool(
        {
            output_filename,
            *(
                [_legacy_sidecar_path(row, target_language).name]
                if secondary_language is None
                else []
            ),
        }
        & {e.get("filename") for e in row.external_subtitles or []}
    )
    selected_key = candidate_key(selected) if selected is not None else None

    reference_notice: str | None = None
    notice_message = None
    source_unreadable: dict | None = None
    fingerprint: dict[str, int] | None = None
    if (
        selected is not None
        and selected_key is not None
        and (selected.candidate.kind == "embedded" or (audio and not selected.excluded))
    ):
        # 与发起接口（enqueue_generation_job → _source_fingerprint）共用同一读取契约：
        # 本地文件已腾空或不可读时，预检不能把不可读的内封/音轨标成可直接生成，
        # 否则预检成功、提交才报 400（#1341 / #1325）。
        try:
            fingerprint = await _source_fingerprint(row, selected_key)
        except BadRequestException as exc:
            if exc.message_key != "errors.subtitles.referenceUnreadable":
                raise
            source_unreadable = stored_fields(exc.message_key, **exc.params)
            warnings.append(source_unreadable["message"])
            warning_messages.append(source_unreadable)
    if source_unreadable is not None:
        chosen, events = None, []
    elif audio and not selected.excluded:
        # 预检对音轨识别什么也不做：讲清楚会怎么识别（或直接用上次的结果）、要多久
        chosen, events = selected, []
        reused = (
            None
            if retranscribe
            else await asyncio.to_thread(
                _reusable_asr, row, selected.candidate.language
            )
        )
        if reused is not None:
            events = reused[1]
            notice_message = stored_fields(
                "library.subtitlePreflight.asrReuse",
                index=int(selected.candidate.key) + 1,
                filename=reused[0].name,
                translate="yes" if translation_needed else "no",
                output=_output_message(target_language, secondary_language),
            )
        else:
            index = int(selected.candidate.key)
            resume_at = 0.0
            if not retranscribe:
                checkpoint = await asyncio.to_thread(
                    lambda: asr.Checkpoint.load(
                        _asr_checkpoint_path(row, index),
                        _asr_identity(row, index, selected.candidate.spoken_language),
                    )
                )
                resume_at = checkpoint.position
            notice_message = _asr_notice(
                row,
                selected,
                target_language,
                secondary_language,
                translation_needed,
                again=retranscribe,
                resume_at=resume_at,
            )
        reference_notice = notice_message["message"]
    else:
        try:
            chosen, events = await _pick_loadable(
                row,
                selected_candidates,
                warnings,
                wait=False,
                warning_messages=warning_messages,
                check_embedded_placeholder=True,
            )
        except extract.SourceExtractionPending as exc:
            # 还没读过不等于「做不了」：照常选中当前待读候选，blocker 留空；读取与完整度检查
            # 都在任务里做，不合格会在调用模型之前停下。
            pending_candidate = next(
                (item for item in selected_candidates if candidate_key(item) == exc.candidate_key),
                selected,
            )
            if (
                pending_candidate is not None
                and pending_candidate.candidate.kind == "embedded"
                and fingerprint is None
            ):
                try:
                    fingerprint = await _source_fingerprint(row, candidate_key(pending_candidate))
                except BadRequestException as unreadable_exc:
                    if unreadable_exc.message_key != "errors.subtitles.referenceUnreadable":
                        raise
                    source_unreadable = stored_fields(
                        unreadable_exc.message_key, **unreadable_exc.params
                    )
                    warnings.append(source_unreadable["message"])
                    warning_messages.append(source_unreadable)
            if source_unreadable is not None:
                chosen, events = None, []
            else:
                chosen, events = pending_candidate, []
                notice_message = await _reading_message(
                    row, size_bytes=fingerprint["size_bytes"] if fingerprint else None
                )
                reference_notice = notice_message["message"]

    pgs_conversion = (
        await _pgs_plan(
            row,
            selected_candidates,
            original_language=original_language,
            requested_candidate_key=(candidate_key(selected) if selected is not None else None),
            requested_ocr_language=pgs_ocr_language,
        )
        if chosen is None and source_unreadable is None
        else None
    )
    fallback_audio: source.RankedCandidate | None = None
    if (
        chosen is None
        and source_unreadable is None
        and pgs_conversion is None
        and source_candidate_key is None
        and any(c.excluded is None and not c.on_request for c in ranked)
    ):
        fallback_audio, ranked = _usable_audio_fallback(row, ranked, original_language)
    est = 0
    if events and translation_needed:
        est = _estimate_tokens(sum(len(t) for _, _, t in events), secondary_language)
    elif reference_notice is not None and row.duration_seconds and translation_needed:
        chars = row.duration_seconds / 60 * _EVENTS_PER_MINUTE * _CHARS_PER_EVENT
        est = _estimate_tokens(chars, secondary_language)
    effective_key = candidate_key(chosen) if chosen is not None else selected_key
    return Preview(
        candidates=ranked,
        chosen=chosen,
        event_count=len(events),
        estimated_tokens=est,
        already_generated=already_generated,
        warnings=warnings,
        warning_messages=warning_messages,
        reference_notice_message=notice_message,
        pgs_conversion=pgs_conversion,
        blocker=(
            _blocker(
                "unusable_text",
                "library.subtitlePreflight.unusableTitle",
                None,
                [
                    stored_fields("library.subtitlePreflight.chooseComplete"),
                    stored_fields("library.subtitlePreflight.rescan"),
                ],
                detail=source_unreadable,
            )
            if source_unreadable is not None
            else _preview_blocker(
                ranked,
                pgs_conversion,
                target_language,
                secondary_language,
                detail=warning_messages[0] if warning_messages else None,
                fallback_audio=fallback_audio,
            )
            if chosen is None
            else None
        ),
        output_filename=output_filename,
        selected_source_key=effective_key,
        reference_notice=reference_notice,
    )


def _asr_notice(
    row: LibraryFile,
    candidate: source.RankedCandidate,
    target: str,
    secondary: str | None,
    translation_needed: bool,
    *,
    again: bool = False,
    resume_at: float = 0.0,
) -> dict:
    """确认框里的识别说明：哪条音轨、什么语言、要不要翻译、预计多久、产物叫什么。

    ``again`` = 用户要求重新识别；``resume_at`` = 上次识别断点的位置（秒），从那里接着识别。
    """
    spoken = candidate.candidate.spoken_language
    token = candidate.candidate.language
    remaining = row.duration_seconds - int(resume_at) if row.duration_seconds else None
    return stored_fields(
        "library.subtitlePreflight.asrNotice",
        mode="again" if again else "fresh",
        index=int(candidate.candidate.key) + 1,
        hasLanguage="yes" if spoken else "no",
        language=reference("library.asrLanguages." + spoken) if spoken else "",
        translate="yes" if translation_needed else "no",
        output=_output_message(target, secondary),
        resumed="yes" if resume_at > 0 else "no",
        position=_clock(resume_at),
        minutes=asr.estimate_minutes(remaining),
        hasFilename="yes" if token else "no",
        filename=_asr_sidecar_path(row, token).name if token else "",
    )


def _estimate_tokens(chars: float, secondary_language: str | None) -> int:
    est = int(chars / 1000 * _TOKENS_PER_KCHAR)
    if secondary_language is not None:
        # 同一个请求同时产出两种语言，共享提示词和上下文，但输出量接近翻倍。
        est = int(est * 1.8)
    return est


def _format_size(size: int) -> str:
    """文件体积的人话写法：15.2 GB / 830 MB。"""
    if size >= 1024**3:
        return f"{size / 1024**3:.1f} GB"
    if size >= 1024**2:
        return f"{size / 1024**2:.0f} MB"
    return f"{max(1, size // 1024)} KB"


async def _reading_message(row: LibraryFile, *, size_bytes: int | None = None) -> dict:
    if size_bytes is None:
        try:
            size = (await asyncio.to_thread(Path(row.file_path).stat)).st_size
        except OSError:
            size = 0
    else:
        size = size_bytes
    return stored_fields(
        "library.subtitlePreflight.readNotice",
        hasSize="yes" if size else "no",
        size=_format_size(size) if size else "",
    )


async def _reading_notice(row: LibraryFile) -> str:
    return (await _reading_message(row))["message"]


async def _pick_loadable(
    row: LibraryFile,
    ranked: list[source.RankedCandidate],
    warnings: list[str],
    *,
    wait: bool = True,
    warning_messages: list[dict] | None = None,
    check_embedded_placeholder: bool = False,
) -> tuple[source.RankedCandidate | None, list[extract.SubEvent]]:
    """按排序逐个加载候选，返回第一个完整度合格的（§2：加载后评估）。

    ``wait=False``（预检）只用现成产物；内封轨还没读过时先按容器头只读统计标签
    检查是否确为空壳占位轨（#1359 / #1365），确为空壳则记下原因继续试下一条，
    否则原样上抛 ``SourceExtractionPending`` 给预检。
    """
    embedded_stats: dict[int, source.EmbeddedTrackStats] | None = None

    async def _header_placeholder(candidate: source.SourceCandidate) -> source.Assessment | None:
        nonlocal embedded_stats
        if not check_embedded_placeholder or candidate.kind != "embedded":
            return None
        try:
            index = int(candidate.key)
        except ValueError:
            return None
        if embedded_stats is None:
            embedded_stats = await asyncio.to_thread(extract.probe_embedded_subtitle_stats, row)
        stats = embedded_stats.get(index)
        if stats is None:
            return None
        return source.assess_embedded_placeholder(stats, row.duration_seconds)

    def _record_incomplete(cand: source.RankedCandidate, assessment: source.Assessment) -> None:
        cand.reasons.append(assessment.reason)
        cand.reason_messages.append(
            assessment.reason_message or {"message_key": None, "message": assessment.reason}
        )
        warning = stored_fields(
            "library.subtitlePreflight.incompleteCandidate",
            candidate=_cand_message(cand.candidate),
            reason=assessment.reason_message or assessment.reason,
        )
        warnings.append(warning["message"])
        if warning_messages is not None:
            warning_messages.append(warning)

    for cand in ranked:
        if cand.excluded:
            continue
        if (
            wait
            and check_embedded_placeholder
            and cand.candidate.kind == "embedded"
            and await asyncio.to_thread(extract.needs_extraction, row, cand.candidate)
        ):
            placeholder = await _header_placeholder(cand.candidate)
            if placeholder is not None:
                _record_incomplete(cand, placeholder)
                continue
        try:
            events = await extract.load_candidate_events(
                row, cand.candidate, wait=wait, schedule=False
            )
        except extract.SourceExtractionPending:
            placeholder = await _header_placeholder(cand.candidate)
            if placeholder is not None:
                _record_incomplete(cand, placeholder)
                continue
            raise
        except extract.SourceLoadError as exc:
            cand.reasons.append(str(exc))
            cand.reason_messages.append(exc.reference or {"message_key": None, "message": str(exc)})
            warnings.append(str(exc))
            if warning_messages is not None:
                warning_messages.append(exc.reference or {"message_key": None, "message": str(exc)})
            continue
        if cand.candidate.sdh:
            events = extract.strip_sdh_markers(events)
        assessment = source.assess_events(
            events, row.duration_seconds, provenance=cand.candidate.provenance
        )
        if assessment.ok:
            cand.reasons.append(assessment.reason)
            cand.reason_messages.append(
                assessment.reason_message or {"message_key": None, "message": assessment.reason}
            )
            return cand, events
        _record_incomplete(cand, assessment)
    return None, []


def _cand_message(c: source.SourceCandidate) -> dict:
    return stored_fields(
        "library.subtitleCalibration.reference",
        kind=c.kind,
        identity=str(int(c.key) + 1) if c.kind == "audio" else c.key,
        known="yes" if c.language else "no",
        language=c.language or "",
        format=c.format,
    )


def _cand_desc(c: source.SourceCandidate) -> str:
    return _cand_message(c)["message"]


async def _prepare_generation(
    session: AsyncSession,
    file_id: int,
    target_language: str,
    *,
    secondary_language: str | None = None,
    source_candidate_key: str | None = None,
    convert_pgs: bool = False,
    pgs_ocr_language: str | None = None,
    retranscribe: bool = False,
) -> tuple[Preview, GenState]:
    """发起前的秒级校验（不读视频）并生成首个进度快照，随后由 Job 原子入队。

    内封轨还没读取过也照样入队：读取是任务第一步，有进度、可取消；完整度不
    合格会在调用模型之前停下。此前这里要等 ffmpeg 通读整个文件，POST 在 iOS
    60 秒就超时，入库自动生成也得逐个文件读完才能排下一个。
    """
    target_language, secondary_language = ensure_output_languages(
        target_language, secondary_language
    )
    pv = await preview(
        session,
        file_id,
        target_language,
        secondary_language=secondary_language,
        source_candidate_key=source_candidate_key,
        pgs_ocr_language=pgs_ocr_language,
        retranscribe=retranscribe,
    )
    if pv.chosen is None:
        if (
            convert_pgs
            and source_candidate_key
            and pv.pgs_conversion is None
            and not (
                pv.blocker is not None
                and pv.blocker.message_key == "errors.subtitles.referenceUnreadable"
            )
        ):
            raise BadRequestException(message_key="errors.subtitles.pgsChanged")
        language_ready = bool(
            pv.pgs_conversion
            and (
                pv.pgs_conversion.capability.cached
                or (
                    pv.pgs_conversion.language.code
                    and not pv.pgs_conversion.language.confirmation_required
                )
            )
        )
        conversion_allowed = (
            convert_pgs
            and pv.pgs_conversion is not None
            and pv.pgs_conversion.capability.available
            and language_ready
        )
        if not conversion_allowed:
            if pv.blocker:
                raise BadRequestException(
                    pv.blocker.message,
                    message_key=pv.blocker.message_key,
                    params=pv.blocker.message_params,
                )
            raise BadRequestException(message_key="errors.subtitles.referenceUnavailable")
        initial = GenState(
            phase="ocr",
            **stored_fields("library.subtitleJob.queuedOcr"),
            uses_ocr=True,
            target_language=target_language,
            secondary_language=secondary_language,
            source_candidate_key=pv.selected_source_key,
        )
    elif pv.chosen.candidate.kind == "audio":
        # 直接复用上次的识别结果时不读音轨、不识别，排队文案别说「先读取音轨」
        reuse = (pv.reference_notice_message or {}).get(
            "message_key"
        ) == "library.subtitlePreflight.asrReuse"
        initial = GenState(
            phase="preparing" if reuse else "extracting",
            **stored_fields(
                "library.subtitleJob.preparing" if reuse else "library.subtitleJob.waitAsr"
            ),
            uses_asr=True,
            target_language=target_language,
            secondary_language=secondary_language,
            source_candidate_key=pv.selected_source_key,
        )
    else:
        initial = GenState(
            **stored_fields(
                "library.subtitleJob.waitRead"
                if pv.reference_notice
                else "library.subtitleJob.preparing"
            ),
            target_language=target_language,
            secondary_language=secondary_language,
            source_candidate_key=pv.selected_source_key,
        )

    # 入队前只组装一次 LLM 路由，不发送网络请求。这样缺少模型配置时由当前
    # POST 直接返回可读错误，不会让页面先看到“任务已开始”，随后又收到一条
    # 后台“未知错误”。排队后配置仍可能被删除，Job 处理器会转为 blocked。
    # 同语种的音轨识别不调用模型，也就不要求先配好模型。
    if _needs_translation(pv.chosen, target_language, secondary_language):
        from movieclaw_api.services.llm_config import acquire_llm_router

        await acquire_llm_router(session)
    return pv, initial


async def enqueue_generation_job(
    session: AsyncSession,
    file_id: int,
    target_language: str,
    *,
    secondary_language: str | None = None,
    source_candidate_key: str | None = None,
    convert_pgs: bool = False,
    pgs_ocr_language: str | None = None,
    retranscribe: bool = False,
    actor_kind: str | None = None,
    actor_name: str | None = None,
    actor_id: str | None = None,
    origin: str = "web",
) -> tuple[Preview, jobs.CreateJobResult]:
    """把字幕生成写成真正持久化任务；HTTP/CLI 只负责创建，不持有执行协程。

    ``retranscribe``：选中音轨时不用上次的识别结果，重新识别（默认复用识别外挂与断点）。
    """
    target_language, secondary_language = ensure_output_languages(
        target_language, secondary_language
    )
    pv, initial = await _prepare_generation(
        session,
        file_id,
        target_language,
        secondary_language=secondary_language,
        source_candidate_key=source_candidate_key,
        convert_pgs=convert_pgs,
        pgs_ocr_language=pgs_ocr_language,
        retranscribe=retranscribe,
    )
    row = await _load_row(session, file_id)
    selected_source_key = pv.selected_source_key
    if selected_source_key is None:
        raise BadRequestException(message_key="errors.subtitles.referenceUnavailable")
    audio = pv.chosen is not None and pv.chosen.candidate.kind == "audio"
    provider_ref: str | None = None
    model_ref: str | None = None
    if _needs_translation(pv.chosen, target_language, secondary_language):
        from movieclaw_api.services.llm_config import acquire_llm_router, default_model_ref

        router = await acquire_llm_router(session)
        # 字幕处理默认模型来自 AI 设定（未设置时按第一个实例兜底）
        provider, model_id = router.resolve(await default_model_ref(session, "subtitle"))
        provider_ref = provider.name
        model_ref = f"{provider_ref}/{model_id}"
    source_fingerprint = await _source_fingerprint(row, selected_source_key)
    input_data = {
        "file_id": file_id,
        "target_language": target_language,
        "secondary_language": secondary_language,
        "source_candidate_key": selected_source_key,
        "source_fingerprint": source_fingerprint,
        "convert_pgs": convert_pgs,
        "pgs_ocr_language": pgs_ocr_language,
        # 固定到任务创建时实际选中的供应商/模型；不保存 API key。用户随后
        # 改默认模型不会让一个已开始的任务中途混用另一套翻译风格。
        "provider_ref": provider_ref,
        "model_ref": model_ref,
        "prompt_revision": "subtitle.translate.v1",
    }
    if audio:
        # 识别参数随任务固化：确认时是什么语言、什么模型，重启续跑就还是它
        input_data["asr_language"] = pv.chosen.candidate.spoken_language
        input_data["asr_model"] = asr.MODEL_ID
        if retranscribe:
            input_data["asr_stale"] = await asyncio.to_thread(
                _asr_stale,
                row,
                int(pv.chosen.candidate.key),
                pv.chosen.candidate.spoken_language,
            )
    resources = [
        jobs.ResourceRef("library_file", file_id),
        jobs.ResourceRef("library", row.library_id, "container"),
    ]
    if row.media_item_id is not None:
        resources.append(jobs.ResourceRef("media_item", row.media_item_id, "container"))
    if audio:
        # 同一时间只跑一个识别：每个识别吃约 2 个核，排队比并行更快完成也不拖慢播放
        resources.append(jobs.ResourceRef("asr_engine", "local"))
    progress = _job_progress(initial)
    created = await jobs.create_job(
        session,
        job_type="subtitle.generate",
        subject=Path(row.file_path).name,
        definition_version=1,
        handler_revision="subtitle.generate.v2",
        prompt_revision="subtitle.translate.v1",
        provider_ref=model_ref,
        input_data=input_data,
        resources=resources,
        dedupe_key=(
            f"subtitle.generate:{file_id}:"
            f"{subtitle_output_key(target_language, secondary_language)}"
        ),
        conflict_policy="return_existing",
        max_attempts=4,
        actor_kind=actor_kind,
        actor_name=actor_name,
        actor_id=actor_id,
        origin=origin,
        progress=progress,
    )
    return pv, created


_PHASE_INDEX = {
    "preparing": 1,
    "extracting": 1,
    "ocr": 1,
    "transcribing": 1,
    "syncing": 1,
    "glossary": 2,
    "translating": 3,
    "validating": 4,
    "compressing": 4,
    "writing": 5,
    "refreshing": 5,
}


def _job_progress(state: GenState) -> dict[str, object]:
    """把字幕领域实时状态映射到公共进度外壳，不伪造无法计算的百分比。"""
    percent = None
    if state.total_blocks > 0 and state.phase in {
        "translating",
        "validating",
        "compressing",
        "writing",
        "refreshing",
    }:
        percent = round(min(100.0, state.done_blocks / state.total_blocks * 100), 1)
    elif (
        state.phase == "extracting"
        and state.extract_position_seconds is not None
        and state.extract_duration_seconds
    ):
        # 读到哪个时间点 / 片长。片尾常没有字幕包，位置会停在九十几，读完前
        # 不报 100%，免得「满了却还在转」。
        ratio = state.extract_position_seconds / state.extract_duration_seconds
        percent = round(min(99.0, ratio * 100), 1)
    elif (
        state.phase == "transcribing"
        and state.transcribe_position_seconds is not None
        and state.transcribe_duration_seconds
    ):
        ratio = state.transcribe_position_seconds / state.transcribe_duration_seconds
        percent = round(min(99.0, ratio * 100), 1)
    return {
        "mode": "determinate" if percent is not None else "indeterminate",
        "phase": state.phase,
        "message": state.message,
        "message_key": state.message_key,
        "message_params": state.message_params,
        "current": state.done_blocks if state.total_blocks else None,
        "total": state.total_blocks or None,
        "percent": percent,
        "phase_index": _PHASE_INDEX.get(state.phase),
        "phase_count": 5,
        "details": {
            "done_blocks": state.done_blocks,
            "total_blocks": state.total_blocks,
            "done_events": state.done_events,
            "total_events": state.total_events,
            "active_blocks": list(state.active_blocks),
            "parallelism": state.parallelism,
            "oldest_active_seconds": state.oldest_active_seconds,
            "last_completed_seconds_ago": state.last_completed_seconds_ago,
            "validation_retries": state.validation_retries,
            "rate_limit_count": state.rate_limit_count,
            "uses_ocr": state.uses_ocr,
            "target_language": state.target_language,
            "secondary_language": state.secondary_language,
            "source_candidate_key": state.source_candidate_key,
            "extract_queued": state.extract_queued,
            "extract_position_seconds": state.extract_position_seconds,
            "extract_duration_seconds": state.extract_duration_seconds,
            "uses_asr": state.uses_asr,
            "transcribe_position_seconds": state.transcribe_position_seconds,
            "transcribe_paused": state.transcribe_paused,
        },
    }


def _result_payload(result: GenResult) -> dict[str, object]:
    finished_at = result.finished_at
    return {
        "ok": result.ok,
        "message": result.message,
        "message_key": result.message_key,
        "message_params": result.message_params,
        "filename": result.filename,
        "report": asdict(result.report) if result.report is not None else None,
        "sync_score": result.sync_score,
        "sync_offset_ms": result.sync_offset_ms,
        "source_desc": result.source_desc,
        "source_desc_key": result.source_message.get("message_key")
        if result.source_message
        else None,
        "source_desc_params": result.source_message.get("message_params")
        if result.source_message
        else None,
        "finished_at": utc_isoformat(finished_at)
        if isinstance(finished_at, datetime)
        else finished_at,
    }


def _translation_abort_reason(exc: translate.TranslationAborted) -> dict | str:
    """让熔断建议与模型实际终止原因一致，其他中止原因保持原样。"""
    reason = exc.reference
    if (
        reason
        and reason.get("message_key") == "library.subtitleJob.circuitBreaker"
        and not exc.failed_block_truncated
    ):
        return reference(
            "library.subtitleJob.circuitBreakerValidation",
            **reason.get("message_params", {}),
        )
    return reason or str(exc)


#: 这些阶段只在等外部进程或读盘，收到停止请求就立即取消（见 _run_generation_job）
_STOP_AT_ONCE_PHASES = frozenset({"preparing", "extracting", "ocr", "transcribing", "syncing"})
#: 模型服务暂时不可用时，隔多久自动重试一次（从断点继续，不重复花钱）
_MODEL_RETRY_DELAY_SECONDS = 30
#: 持续限流转入任务级退避重试时的基础间隔与上限（按 attempt 渐进翻倍：60s → 120s → 240s）
_RATE_LIMIT_RETRY_BASE_SECONDS = 60
_RATE_LIMIT_RETRY_MAX_SECONDS = 300
#: 字幕生成最多同时占用 2 个全局调度槽（1 集翻译 + 1 集预读取/同步检查，其余留给常规任务）
SUBTITLE_JOB_MAX_PARALLEL = 2


def _rate_limit_retry_delay(attempt: int, retry_after: float | None = None) -> int:
    progressive = _RATE_LIMIT_RETRY_BASE_SECONDS * (2 ** max(0, attempt - 1))
    suggested = int(retry_after + 0.999) if retry_after is not None and retry_after > 0 else 0
    return min(
        _RATE_LIMIT_RETRY_MAX_SECONDS,
        max(_MODEL_RETRY_DELAY_SECONDS, progressive, suggested),
    )


def _model_setup_problem(message: str, key: str | None, params: dict | None) -> bool:
    """失败原因是不是「模型没配好/不可用」（该引导去设置页）。

    判的是中文原文（与改造前同一口径），不随读者语言变化：有消息键按键重新渲染中文，
    没有键的旧文本直接判。
    """
    text = stored_fields(key, **(params or {}))["message"] if key else message
    # i18n-ignore: decision keywords over the Chinese source text, never shown
    return "配置" in text or "模型" in text


def _brief(exc: Exception, limit: int = 200) -> str:
    """错误原文可能带整段响应体：给用户看的截到够判断原因的长度。"""
    text = str(exc).strip()
    return text if len(text) <= limit else text[:limit] + "…"


@jobs.register_job_handler("subtitle.generate", max_parallel=SUBTITLE_JOB_MAX_PARALLEL)
async def _run_generation_job(
    context: jobs.JobContext, input_data: dict[str, object]
) -> dict[str, object]:
    """Job 原生处理器：直接执行领域管线并持久化进度，不维护影子任务状态。"""
    from movieclaw_llm import (
        LlmAuthError,
        LlmConnectError,
        LlmError,
        LlmRateLimitError,
        LlmServerError,
    )

    file_id = int(input_data["file_id"])
    target_language = str(input_data.get("target_language") or "chs")
    secondary_language = input_data.get("secondary_language")
    source_candidate_key = input_data.get("source_candidate_key")
    model_ref = input_data.get("model_ref")
    convert_pgs = input_data.get("convert_pgs") is True
    pgs_ocr_language = input_data.get("pgs_ocr_language")
    asr_language = input_data.get("asr_language")
    asr_stale = input_data.get("asr_stale")
    source_fingerprint = input_data.get("source_fingerprint")
    if source_candidate_key and isinstance(source_fingerprint, dict):
        await _verify_source_fingerprint(
            file_id,
            str(source_candidate_key),
            source_fingerprint,
        )
    state = GenState(
        phase="ocr" if convert_pgs else "preparing",
        **stored_fields(
            "library.subtitleJob.resume"
            if input_data.get("resume")
            else "library.subtitleJob.preparing"
        ),
        uses_ocr=convert_pgs,
        target_language=target_language,
        secondary_language=str(secondary_language) if secondary_language else None,
        source_candidate_key=str(source_candidate_key) if source_candidate_key else None,
    )
    cancelled = asyncio.Event()
    runner = asyncio.create_task(
        _run(
            file_id,
            target_language,
            state,
            convert_pgs=convert_pgs,
            pgs_ocr_language=str(pgs_ocr_language) if pgs_ocr_language else None,
            secondary_language=str(secondary_language) if secondary_language else None,
            source_candidate_key=(str(source_candidate_key) if source_candidate_key else None),
            model_ref=str(model_ref) if model_ref else None,
            asr_language=str(asr_language) if asr_language else None,
            asr_stale=asr_stale if isinstance(asr_stale, dict) else None,
            job_id=getattr(context, "job_id", None),
            cancelled=cancelled.is_set,
        ),
        name=f"subtitle-pipeline-{file_id}",
    )
    last_snapshot: dict[str, object] | None = None
    last_usage: dict[str, object] | None = None
    try:
        while not runner.done():
            if await context.cancel_requested():
                cancelled.set()
                # 读取 / 识别 / 同步检查都在等外部进程，没有要保住的模型结果：
                # 直接取消执行协程，ffmpeg、seconv 随之整组结束，「停止」秒级
                # 生效。翻译阶段仍走协作式停止，让在途、已付费的块写进断点。
                if state.phase in _STOP_AT_ONCE_PHASES and not runner.cancelling():
                    runner.cancel()
            snapshot = _job_progress(state)
            usage = state.llm_usage.snapshot()
            if snapshot != last_snapshot or usage != last_usage:
                await context.update_progress(  # type: ignore[arg-type]
                    **snapshot,
                    usage=usage,
                )
                last_snapshot = snapshot
                last_usage = usage
            # asyncio.wait 只等不取消，也不把执行协程的异常或取消抛到这里
            await asyncio.wait({runner}, timeout=0.75)
        if runner.cancelled():
            raise jobs.JobCancelled
        result = await runner
    except translate.TranslationAborted as exc:
        if cancelled.is_set() or await context.cancel_requested():
            raise jobs.JobCancelled from exc
        # 「重试」沿用任务创建时固定的模型（见 input_data.model_ref 的注释）：
        # 模型本身就是失败原因时，重试只会原样再失败一次。把固定的模型写进
        # 错误信息，并给出改默认模型的入口——改完重新发起生成即可换模型续译。
        raise jobs.JobFailed(
            **stored_fields(
                "library.subtitleJob.aborted",
                reason=_translation_abort_reason(exc),
                model=model_ref or reference("library.subtitleJob.defaultModel"),
            ),
            code="SUBTITLE_TRANSLATION_ABORTED",
            actions=[
                {
                    "type": "open_settings",
                    "label": "调整 AI 模型",
                    "label_key": "library.subtitleJob.adjustModel",
                    "target": "llm",
                },
                {"type": "retry_job", "label": "重试", "label_key": "activity.jobs.retry"},
                {
                    "type": "handoff_agent",
                    "label": "交给 Agent",
                    "label_key": "activity.jobs.agent",
                },
            ],
        ) from exc
    except AppException as exc:
        if _model_setup_problem(exc.message, exc.message_key, exc.params):
            raise jobs.JobBlocked(
                exc.message,
                message_key=exc.message_key,
                message_params=exc.params,
                code="SUBTITLE_MODEL_UNAVAILABLE",
                actions=[
                    {
                        "type": "open_settings",
                        "label": "配置 AI 模型",
                        "label_key": "library.subtitleJob.configureModel",
                        "target": "llm",
                    },
                    {
                        "type": "retry_job",
                        "label": "配置后重试",
                        "label_key": "library.subtitleJob.retryConfigured",
                    },
                    {
                        "type": "handoff_agent",
                        "label": "交给 Agent",
                        "label_key": "activity.jobs.agent",
                    },
                ],
            ) from exc
        raise jobs.JobFailed(
            exc.message,
            message_key=exc.message_key,
            message_params=exc.params,
            code="SUBTITLE_GENERATION_FAILED",
            actions=[
                {"type": "handoff_agent", "label": "交给 Agent", "label_key": "activity.jobs.agent"}
            ],
        ) from exc
    except (translate.TranslationRateLimited, LlmRateLimitError) as exc:
        if cancelled.is_set() or await context.cancel_requested():
            raise jobs.JobCancelled from exc
        delay = _rate_limit_retry_delay(getattr(context, "attempt", 1), exc.retry_after)
        if state.provider_key:
            translate.get_provider_throttle(state.provider_key).note_cooldown(delay)
        raise jobs.JobRetry(
            **stored_fields("library.subtitleJob.rateLimitRetry"),
            delay_seconds=delay,
            code="SUBTITLE_MODEL_RATE_LIMITED",
            actions=[
                {"type": "retry_job", "label": "重试", "label_key": "activity.jobs.retry"},
                {
                    "type": "handoff_agent",
                    "label": "交给 Agent",
                    "label_key": "activity.jobs.agent",
                },
            ],
        ) from exc
    except (LlmConnectError, LlmServerError) as exc:
        # 连不上、供应商 5xx：多半过一会儿自己恢复。说清楚是模型服务的问题、已完成
        # 的块都在断点里，交给调度器稍后自动重试——此前这里落进「未知错误」，
        # 用户只看到一句「任务遇到临时异常」，重试用尽后是「发生未知错误」。
        raise jobs.JobRetry(
            **stored_fields("library.subtitleJob.modelUnavailable", reason=_brief(exc)),
            delay_seconds=_MODEL_RETRY_DELAY_SECONDS,
            code="SUBTITLE_MODEL_TEMPORARILY_UNAVAILABLE",
            actions=[
                {"type": "retry_job", "label": "重试", "label_key": "activity.jobs.retry"},
                {
                    "type": "handoff_agent",
                    "label": "交给 Agent",
                    "label_key": "activity.jobs.agent",
                },
            ],
        ) from exc
    except LlmAuthError as exc:
        # API Key 失效重试多少次都一样：停在 blocked，引导去设置里修
        raise jobs.JobBlocked(
            **stored_fields("library.subtitleJob.modelAuthFailed", reason=_brief(exc)),
            code="SUBTITLE_MODEL_AUTH_FAILED",
            actions=[
                {
                    "type": "open_settings",
                    "label": "检查 AI 模型设置",
                    "label_key": "library.subtitleJob.checkModel",
                    "target": "llm",
                },
                {
                    "type": "retry_job",
                    "label": "修改后重试",
                    "label_key": "library.subtitleJob.retryModified",
                },
                {
                    "type": "handoff_agent",
                    "label": "交给 Agent",
                    "label_key": "activity.jobs.agent",
                },
            ],
        ) from exc
    except LlmError as exc:
        # 请求被拒（参数、上下文超长、内容审查）：原样说明原因，不做无意义的自动重试
        raise jobs.JobFailed(
            **stored_fields("library.subtitleJob.modelRejected", reason=_brief(exc)),
            code="SUBTITLE_MODEL_REQUEST_FAILED",
            actions=[
                {"type": "retry_job", "label": "重试", "label_key": "activity.jobs.retry"},
                {
                    "type": "handoff_agent",
                    "label": "交给 Agent",
                    "label_key": "activity.jobs.agent",
                },
            ],
        ) from exc
    finally:
        # 进度持久化失败等异常也必须回收领域协程；否则 dispatcher 已把 Job
        # 转入重试，旧翻译却仍在后台调用模型，造成重复费用和产物写入竞态。
        if not runner.done():
            runner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await runner

    snapshot = _job_progress(state)
    usage = state.llm_usage.snapshot()
    if snapshot != last_snapshot or usage != last_usage:
        await context.update_progress(  # type: ignore[arg-type]
            **snapshot,
            usage=usage,
        )
    result.finished_at = utcnow()
    if not result.ok:
        if await context.cancel_requested():
            raise jobs.JobCancelled
        actions: list[dict[str, object]] = [
            {"type": "retry_job", "label": "重试", "label_key": "activity.jobs.retry"},
            {"type": "handoff_agent", "label": "交给 Agent", "label_key": "activity.jobs.agent"},
        ]
        if _model_setup_problem(result.message, result.message_key, result.message_params):
            raise jobs.JobBlocked(
                result.message,
                message_key=result.message_key,
                message_params=result.message_params,
                code="SUBTITLE_MODEL_UNAVAILABLE",
                actions=[
                    {
                        "type": "open_settings",
                        "label": "配置 AI 模型",
                        "label_key": "library.subtitleJob.configureModel",
                        "target": "llm",
                    },
                    {
                        "type": "retry_job",
                        "label": "配置后重试",
                        "label_key": "library.subtitleJob.retryConfigured",
                    },
                    {
                        "type": "handoff_agent",
                        "label": "交给 Agent",
                        "label_key": "activity.jobs.agent",
                    },
                ],
            )
        raise jobs.JobFailed(
            result.message,
            message_key=result.message_key,
            message_params=result.message_params,
            code="SUBTITLE_GENERATION_FAILED",
            actions=actions,
        )
    return _result_payload(result)


_T = TypeVar("_T")
_READ_PROGRESS_INTERVAL = 1.0


def _clock(seconds: float) -> str:
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


async def _reading(
    state: GenState,
    row: LibraryFile,
    work: Awaitable[_T],
    *,
    reading_key: str = "library.subtitleJob.reading",
    position_key: str = "library.subtitleJob.readPosition",
) -> _T:
    """等待整文件通读，同时把「排队中 / 已读到哪」同步进任务进度。

    大文件在 NAS 上要读几分钟：用户得看见它在动、读到了哪、为什么慢——同一
    时间只通读一个文件，排在别的文件后面时明说。取消任务时读取随之取消。
    """
    state.phase = "extracting"
    state.set_message(reading_key)
    state.extract_duration_seconds = row.duration_seconds
    follower = asyncio.create_task(
        _follow_read_progress(state, row, reading_key, position_key),
        name="subtitle-read-progress",
    )
    try:
        return await work
    finally:
        follower.cancel()
        state.extract_queued = False
        state.phase = "preparing"
        state.set_message("library.subtitleJob.checkingSource")


async def _follow_read_progress(
    state: GenState, row: LibraryFile, reading_key: str, position_key: str
) -> None:
    duration = row.duration_seconds
    while True:
        progress = await asyncio.to_thread(media_extract.read_progress, row)
        if progress is not None and progress.queued:
            state.extract_queued = True
            state.set_message("library.subtitleJob.queuedRead")
        elif progress is not None:
            state.extract_queued = False
            state.extract_position_seconds = progress.position_seconds
            if progress.position_seconds is not None and duration:
                state.set_message(
                    position_key,
                    position=_clock(progress.position_seconds),
                    duration=_clock(duration),
                )
            else:
                state.set_message(reading_key)
        await asyncio.sleep(_READ_PROGRESS_INTERVAL)


_BILINGUAL_MARKERS = (
    # i18n-ignore: bilingual markers parsed from track titles and filenames
    "bilingual", "双语", "雙語", "中英", "英中", "中日", "日中", "中韩", "韩中", "中韓", "韓中",
    # i18n-ignore: bilingual markers parsed from track titles and filenames
    "简英", "簡英", "繁英", "简繁", "簡繁", "英简", "英繁", "英簡",
)
_AMBIGUOUS_CHINESE_TAGS = frozenset({"chi", "zho", "zh", "chinese", "cmn"})
_CANTONESE_TAGS = frozenset({"yue", "cn"})
_SHORT_ISO_TAGS = frozenset(
    {"en", "ja", "jp", "ko", "fr", "de", "es", "it", "pt", "ru", "th", "zh", "cn"}
)
_PHRASE_LANGUAGE_HINTS: tuple[tuple[str, tuple[str, str | None]], ...] = (
    ("simplified chinese", ("chi", "chs")),
    ("traditional chinese", ("chi", "cht")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("简体中文", ("chi", "chs")), ("简中", ("chi", "chs")), ("简体", ("chi", "chs")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("簡體中文", ("chi", "chs")), ("簡中", ("chi", "chs")), ("簡體", ("chi", "chs")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("繁体中文", ("chi", "cht")), ("繁體中文", ("chi", "cht")), ("繁中", ("chi", "cht")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("繁体", ("chi", "cht")), ("繁體", ("chi", "cht")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("中文", ("chi", None)), ("中字", ("chi", None)),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("国语", ("chi", None)), ("國語", ("chi", None)),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("粤语", ("yue", None)), ("粵語", ("yue", None)),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("英语", ("eng", "eng")), ("英語", ("eng", "eng")), ("英文", ("eng", "eng")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("日语", ("jpn", "jpn")), ("日語", ("jpn", "jpn")), ("日本語", ("jpn", "jpn")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("韩语", ("kor", "kor")), ("韓語", ("kor", "kor")), ("한국어", ("kor", "kor")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("法语", ("fre", "fre")), ("法語", ("fre", "fre")), ("français", ("fre", "fre")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("德语", ("ger", "ger")), ("德語", ("ger", "ger")), ("deutsch", ("ger", "ger")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("西班牙语", ("spa", "spa")), ("西班牙語", ("spa", "spa")), ("español", ("spa", "spa")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("意大利语", ("ita", "ita")), ("義大利語", ("ita", "ita")), ("italiano", ("ita", "ita")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("葡萄牙语", ("por", "por")), ("葡萄牙語", ("por", "por")), ("português", ("por", "por")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("俄语", ("rus", "rus")), ("俄語", ("rus", "rus")), ("русский", ("rus", "rus")),
    # i18n-ignore: language hints parsed from track titles and filenames
    ("泰语", ("tha", "tha")), ("泰語", ("tha", "tha")),
)
_METADATA_SEP_RE = _re.compile(r"[.\s&+/_,()\[\]{}|:;]+")
_PAIRED_SEP_RE = _re.compile(r"[&+/]")


def _classify_language_token(
    token: str, *, allow_short_iso: bool
) -> tuple[str, str | None] | None:
    lowered = token.strip().lower().replace("_", "-")
    if not lowered:
        return None
    if lowered.startswith("ai-") and len(lowered) > 3:
        lowered = lowered[3:]
    if not allow_short_iso and lowered in _SHORT_ISO_TAGS:
        return None
    exact = translate.normalize_monolingual_language(lowered)
    if exact is not None:
        family = "chi" if exact in {"chs", "cht"} else exact
        return family, exact
    if lowered in _AMBIGUOUS_CHINESE_TAGS:
        return "chi", None
    if lowered in _CANTONESE_TAGS:
        return "yue", None
    return None


def _scan_hyphenated_token(
    raw_token: str, *, allow_short_iso: bool
) -> set[tuple[str, str | None]]:
    """解析带连字符片段：区分合法 BCP-47 变体、双语语言对（如 en-fr / zh-hans-eng）与普通词。"""
    direct = _classify_language_token(raw_token, allow_short_iso=allow_short_iso)
    if direct is not None:
        return {direct}
    if "-" not in raw_token or raw_token == "pgs-ocr":
        return set()
    parts = [part for part in raw_token.split("-") if part]
    if len(parts) < 2:
        return set()
    # 贪心切分：优先匹配 3/2 段合法单语标签（如 zh-hans-cn / zh-hans / en-us），再匹配单段
    segments: list[tuple[str, tuple[str, str | None] | None]] = []
    idx = 0
    while idx < len(parts):
        matched_span = 1
        matched_hit: tuple[str, str | None] | None = None
        for span in (3, 2, 1):
            if idx + span > len(parts):
                continue
            cand = "-".join(parts[idx : idx + span])
            hit = _classify_language_token(cand, allow_short_iso=True)
            if hit is not None:
                matched_span = span
                matched_hit = hit
                break
        segments.append(("-".join(parts[idx : idx + matched_span]), matched_hit))
        idx += matched_span
    # 全部段均为语种标签（如 en-fr / fr-en / en-chs / zh-hans-eng）时按多语线索返回；
    # 混有普通词（如 en-route / it-support / pt-1）时忽略 2 字母短码，仅认明确多语组合。
    if len(segments) >= 2 and all(hit is not None for _, hit in segments):
        return {hit for _, hit in segments if hit is not None}
    strict_hits = {
        hit
        for seg, _ in segments
        if (hit := _classify_language_token(seg, allow_short_iso=False)) is not None
    }
    if len({family for family, _ in strict_hits}) >= 2 or len(
        {exact for _, exact in strict_hits if exact is not None}
    ) >= 2:
        return strict_hits
    return set()


def _scan_language_hints(
    text: str | None, *, allow_short_iso: bool
) -> tuple[bool, set[tuple[str, str | None]]]:
    """解析标题/文件名扩展段里的语种线索，返回 (是否含显式双语标记, {(语族, 精确语码)})。"""
    if not text:
        return False, set()
    lowered = text.strip().casefold()
    if any(marker in lowered for marker in _BILINGUAL_MARKERS):
        return True, set()
    hints: set[tuple[str, str | None]] = set()
    for phrase, hint in _PHRASE_LANGUAGE_HINTS:
        if phrase in lowered:
            hints.add(hint)
    # 像 "zh&en" / "en/zh" 这类由显式双语连接符拼出的短码对，即便在标题中也按双语识别
    for chunk in _re.split(r"[\s.()\[\]{}|:,;]+", lowered):
        if _PAIRED_SEP_RE.search(chunk):
            parts = [p for p in _PAIRED_SEP_RE.split(chunk) if p]
            paired = [
                hit
                for part in parts
                if (hit := _classify_language_token(part, allow_short_iso=True)) is not None
            ]
            if len(paired) >= 2:
                hints.update(paired)
    for raw_token in _METADATA_SEP_RE.split(lowered):
        if not raw_token:
            continue
        hints.update(_scan_hyphenated_token(raw_token, allow_short_iso=allow_short_iso))
    return False, hints


def _resolve_hints_single_language(
    explicit_bilingual: bool, hints: set[tuple[str, str | None]]
) -> tuple[bool, str | None]:
    """把语种线索汇总为 (是否明确双语/冲突, 唯一精确语码)。"""
    if explicit_bilingual:
        return True, None
    families = {family for family, _ in hints}
    if len(families) > 1:
        return True, None
    exacts = {exact for _, exact in hints if exact is not None}
    if len(exacts) > 1:
        return True, None
    return False, next(iter(exacts), None)


def _text_source_language(
    row: LibraryFile, candidate: source.SourceCandidate
) -> str | None:
    """保守解析内封/外挂文本字幕的单语语种；歧义 chi、未知、冲突或双语返回 None。"""
    if candidate.provenance == "ai_bilingual":
        return None
    if candidate.kind == "embedded":
        raw_language: str | None = candidate.language
        title: str | None = None
        try:
            stream = (row.subtitle_streams or [])[int(candidate.key)]
            raw_language = stream.get("language")
            title = stream.get("title")
        except (IndexError, TypeError, ValueError):
            pass
        bilingual, title_hints = _scan_language_hints(title, allow_short_iso=False)
        raw_hint = _classify_language_token(str(raw_language or ""), allow_short_iso=True)
        if raw_hint is None:
            return None
        combined = {raw_hint, *title_hints}
        conflict_or_bilingual, exact = _resolve_hints_single_language(bilingual, combined)
        return None if conflict_or_bilingual else exact

    if candidate.kind == "external":
        entry = next(
            (e for e in row.external_subtitles or [] if e.get("filename") == candidate.key),
            None,
        )
        title = entry.get("title") if entry else None
        extra = match_subtitle_filename(Path(row.file_path).stem, candidate.key)
        bilingual_title, title_hints = _scan_language_hints(title, allow_short_iso=False)
        bilingual_extra, extra_hints = _scan_language_hints(extra, allow_short_iso=True)
        raw_lang = entry.get("language") if entry else candidate.language
        lang_hint = _classify_language_token(str(raw_lang or ""), allow_short_iso=True)
        combined = set(title_hints) | set(extra_hints)
        if lang_hint is not None:
            combined.add(lang_hint)
        elif not combined:
            return None
        conflict_or_bilingual, exact = _resolve_hints_single_language(
            bilingual_title or bilingual_extra, combined
        )
        if conflict_or_bilingual:
            return None
        if exact is None:
            return None
        # 外挂台账缺少语言且文件名/标题无任何明确语种时返回 None；上方 combined 非空已兜底
        return exact
    return None


def _pgs_source_language(
    row: LibraryFile,
    plan: PgsConversionPlan,
    *,
    requested_ocr_language: str | None,
) -> str | None:
    """保守解析 PGS OCR 实际使用的单语源语言。"""
    pgs_candidate = plan.candidate.candidate
    raw_language = ""
    title = ""
    try:
        stream = (row.subtitle_streams or [])[int(pgs_candidate.key)]
        raw_language = str(stream.get("language") or "").strip()
        title = str(stream.get("title") or "").strip()
    except (IndexError, TypeError, ValueError):
        raw_language = str(pgs_candidate.language or "").strip()
    bilingual, title_hints = _scan_language_hints(title, allow_short_iso=False)
    is_bilingual, _ = _resolve_hints_single_language(bilingual, title_hints)
    if is_bilingual:
        return None
    code = plan.language.code
    if code not in OUTPUT_LANGUAGES:
        return None
    if requested_ocr_language is not None:
        return code
    # 未经用户显式确认时，缓存命中可能绕过元数据/标题冲突、歧义 chi 或缺标签回退；
    # 仅在轨道自身元数据与标题无冲突且唯一确定指向 code 时启用保源。
    raw_hint = _classify_language_token(raw_language, allow_short_iso=True)
    combined = set(title_hints)
    if raw_hint is not None:
        combined.add(raw_hint)
    conflict_or_bilingual, exact = _resolve_hints_single_language(bilingual, combined)
    if conflict_or_bilingual or exact != code:
        return None
    return code


async def _run(
    file_id: int,
    target_language: str,
    state: GenState,
    *,
    convert_pgs: bool = False,
    pgs_ocr_language: str | None = None,
    secondary_language: str | None = None,
    source_candidate_key: str | None = None,
    model_ref: str | None = None,
    asr_language: str | None = None,
    asr_stale: dict | None = None,
    job_id: str | None = None,
    cancelled: Callable[[], bool],
) -> GenResult:
    target_language, secondary_language = ensure_output_languages(
        target_language, secondary_language
    )
    db = get_database()
    async with db.session() as session:
        row = await _load_row(session, file_id)
        ctx, original_language = await _film_context(session, row)

    source_target = target_language if secondary_language is None else "__bilingual__"
    ranked = source.rank_candidates(
        row, original_language=original_language, target_language=source_target
    )
    ranked = _with_audio_fallback(row, ranked, source_candidate_key, original_language)
    try:
        selected = _select_reference(ranked, source_candidate_key)
    except BadRequestException as exc:
        return GenResult(
            ok=False, message=exc.message, message_key=exc.message_key, message_params=exc.params
        )
    audio = selected is not None and selected.candidate.kind == "audio"
    spoken = asr_language or (selected.candidate.spoken_language if audio else None)
    chat: translate.ChatFn | None = None
    if _needs_translation(selected, target_language, secondary_language, spoken):
        # 要翻译就先组装模型：模型没配好要在读文件、识别之前就停下
        async with db.session() as session:
            chat = await _build_chat(
                session, model_ref=model_ref, job_id=job_id, usage=state.llm_usage
            )
    state.source_candidate_key = candidate_key(selected) if selected is not None else None
    auto_text = (
        source_candidate_key is None
        and selected is not None
        and selected.excluded is None
        and not audio
    )
    selected_candidates = (
        _auto_text_candidates(ranked)
        if auto_text
        else ([selected] if selected is not None else [])
    )
    warnings: list[str] = []
    warning_messages: list[dict] = []
    state.phase = "preparing"
    state.set_message("library.subtitleJob.selecting")
    source_desc: str | None = None
    source_message = None
    source_language: str | None = None
    if audio:
        if selected.excluded:
            return GenResult(
                ok=False,
                **stored_fields(
                    "library.subtitleJob.asrRefused",
                    reason=selected.excluded_message or selected.excluded,
                ),
            )
        transcribed = await _transcribe(state, row, selected, spoken, asr_stale)
        if isinstance(transcribed, GenResult):
            return transcribed
        chosen, events, spoken, sidecar, asr_report, source_language = transcribed
        source_message = stored_fields(
            "library.subtitleJob.asrSource", source=_cand_message(chosen.candidate)
        )
        source_desc = source_message["message"]
        if not _needs_translation(selected, target_language, secondary_language, spoken):
            message = stored_fields(
                "library.subtitleJob.completedAsr", filename=sidecar.name, count=len(events)
            )
            logger.info("字幕生成完成（本地语音识别，不调用模型）：%s", message["message"])
            return GenResult(
                ok=True,
                **message,
                filename=sidecar.name,
                report=asr_report,
                source_desc=source_desc,
                source_message=source_message,
            )
        if chat is None:
            # 台词语言识别出来才知道要翻译（预检时语言未知）
            async with db.session() as session:
                chat = await _build_chat(
                    session, model_ref=model_ref, job_id=job_id, usage=state.llm_usage
                )
        ctx = dataclasses.replace(ctx, asr_source=True)
    else:
        needs_reading = False
        for cand in selected_candidates:
            if not cand.excluded and await asyncio.to_thread(
                extract.needs_extraction, row, cand.candidate
            ):
                needs_reading = True
                break
        if needs_reading:
            chosen, events = await _reading(
                state,
                row,
                _pick_loadable(
                    row,
                    selected_candidates,
                    warnings,
                    warning_messages=warning_messages,
                    check_embedded_placeholder=auto_text,
                ),
            )
        else:
            chosen, events = await _pick_loadable(
                row,
                selected_candidates,
                warnings,
                warning_messages=warning_messages,
                check_embedded_placeholder=auto_text,
            )
        if chosen is not None:
            state.source_candidate_key = candidate_key(chosen)
            source_language = _text_source_language(row, chosen.candidate)
        if chosen is not None and chosen.candidate.provenance == "asr":
            # 拿识别外挂当参考：原文同样是语音识别结果，翻译时提示模型留意识别错误
            ctx = dataclasses.replace(ctx, asr_source=True)
    if chosen is None and convert_pgs:
        plan = await _pgs_plan(
            row,
            selected_candidates,
            original_language=original_language,
            requested_candidate_key=(candidate_key(selected) if selected is not None else None),
            requested_ocr_language=pgs_ocr_language,
        )
        if plan is None:
            return GenResult(ok=False, **stored_fields("library.subtitleJob.pgsChanged"))
        if not plan.capability.available:
            return GenResult(
                ok=False,
                **stored_fields(
                    "library.subtitleJob.ocrUnavailable",
                    reason=plan.capability.message_ref or plan.capability.message,
                ),
            )
        if not plan.capability.cached and plan.language.code is None:
            return GenResult(ok=False, **stored_fields("library.subtitleJob.languageUnconfirmed"))
        pgs_candidate = plan.candidate.candidate
        try:
            if plan.capability.cached:
                ocr_path = pgs.cached_srt_path(row, pgs_candidate, plan.language.code)
            else:
                # .sup 走与播放器共用的整文件抽取：同一趟通读、同一份缓存，
                # 读取阶段同样有进度、可取消。
                sup_path = await _reading(state, row, pgs.extract_sup(row, pgs_candidate))
                state.phase = "ocr"
                state.set_message("library.subtitleJob.recognizing")
                ocr_path = await pgs.ocr_to_srt(
                    row, pgs_candidate, plan.capability, plan.language.code, sup_path
                )
            raw = await asyncio.to_thread(ocr_path.read_bytes)
            events = extract.parse_events(
                extract.decode_subtitle_bytes(raw, str(ocr_path)), str(ocr_path)
            )
        except (OSError, extract.SourceLoadError, pgs.PgsConversionError) as exc:
            return GenResult(
                ok=False,
                **stored_fields(
                    "library.subtitleJob.ocrIncomplete",
                    reason=getattr(exc, "reference", None) or str(exc),
                ),
            )
        if cancelled():
            raise translate.TranslationAborted(stored_fields("library.subtitleJob.ocrStopped"))
        assessment = source.assess_events(events, row.duration_seconds)
        if not assessment.ok:
            return GenResult(
                ok=False,
                **stored_fields(
                    "library.subtitleJob.ocrAssessment",
                    reason=assessment.reason_message or assessment.reason,
                ),
            )
        # OCR 不是只能服务当前这次 AI 翻译的临时步骤。完整度达标后立即规范化
        # 为 UTF-8 SRT 外挂；即使后续模型失败，这份耗时得到的文本以后仍可预览、
        # 校准或作为其他语言任务的参考。
        ocr_sidecar = _pgs_sidecar_path(row, plan.language.code or "und")
        try:
            await asyncio.to_thread(translate.write_srt, events, ocr_sidecar)
        except OSError as exc:
            return GenResult(
                ok=False,
                **stored_fields("library.subtitleJob.ocrWriteFailed", path=ocr_sidecar, detail=exc),
            )
        await _refresh_subtitle_inventory(db, file_id)
        chosen = plan.candidate
        source_language = _pgs_source_language(
            row, plan, requested_ocr_language=pgs_ocr_language
        )
        chosen.reasons.append(
            # i18n-ignore: model prompt, task log detail or internal retry signal
            f"PGS 以 {plan.language.label or '已确认语言'}"
            # i18n-ignore: model prompt, task log detail or internal retry signal
            f"经 {plan.capability.engine or 'OCR'} 转为 SRT"
        )
        chosen.reasons.append(assessment.reason)
        source_message = stored_fields(
            "library.subtitleJob.ocrSource", source=_cand_message(chosen.candidate)
        )
        source_desc = source_message["message"]
    if chosen is None:
        detail = (
            {"message_list": warning_messages, "separator_key": "library.subtitleJob.separator"}
            if warnings
            else reference("library.subtitleJob.noText")
        )
        return GenResult(
            ok=False, **stored_fields("library.subtitleJob.unusableReference", reason=detail)
        )
    if source_desc is None:
        source_message = _cand_message(chosen.candidate)
        source_desc = source_message["message"]
    logger.info(
        "字幕生成选源：%s ← %s（%s）", row.file_path, source_desc, "；".join(chosen.reasons)
    )

    state.total_events = len(events)
    sync_score: float | None = None
    sync_offset_ms: int | None = None
    if chosen.candidate.kind != "audio":
        # L1 同步质检（§5.2）：错位参考在烧 LLM 钱之前拦下；无法检测按未知放行。
        # 音轨识别不检测：时间轴本来就出自这条音轨
        state.phase = "syncing"
        state.set_message("library.subtitleJob.syncing")
        sync_score = await sync.sample_sync_score(
            Path(row.file_path), events, row.duration_seconds, sync.audio_index(row.audio_streams)
        )
        if sync_score is not None and sync_score < sync.SYNC_THRESHOLD:
            calibrated = await _try_auto_calibrate_events(row, events)
            if calibrated is not None:
                events, calibration = calibrated
                sync_offset_ms = calibration.offset_ms
                logger.info(
                    "字幕生成自动校准参考字幕：%s scale=%.6f offset=%dms score=%.2f",
                    row.file_path,
                    calibration.scale,
                    calibration.offset_ms,
                    calibration.score,
                )
                corrected_score = await sync.sample_sync_score(
                    Path(row.file_path),
                    events,
                    row.duration_seconds,
                    sync.audio_index(row.audio_streams),
                )
                if corrected_score is not None:
                    sync_score = corrected_score
            if sync_score < sync.SYNC_THRESHOLD:
                return GenResult(
                    ok=False,
                    sync_score=sync_score,
                    sync_offset_ms=sync_offset_ms,
                    source_desc=source_desc,
                    source_message=source_message,
                    **stored_fields(
                        "library.subtitleJob.unsynced",
                        source=source_message,
                        score=sync_score,
                        threshold=sync.SYNC_THRESHOLD,
                    ),
                )
    assert chat is not None  # 只有同语种的音轨识别不建 chat，上面已经返回

    def _phase(phase: str, message: dict) -> None:
        state.phase = phase
        state.message = message["message"]
        state.message_key = message["message_key"]
        state.message_params = message["message_params"]
        state.active_blocks = ()
        state.oldest_active_seconds = 0

    def _progress(progress: translate.TranslationProgress) -> None:
        state.done_blocks = progress.done_blocks
        state.total_blocks = progress.total_blocks
        state.done_events = progress.done_events
        state.total_events = progress.total_events
        state.active_blocks = progress.active_blocks
        state.parallelism = progress.concurrency
        state.oldest_active_seconds = progress.oldest_active_seconds
        state.last_completed_seconds_ago = progress.last_completed_seconds_ago
        state.validation_retries = progress.validation_retries
        state.rate_limit_count = progress.rate_limit_count
        if state.phase == "translating" and progress.active_blocks:
            active_count = len(progress.active_blocks)
            if progress.done_blocks == 0:
                state.set_message("library.subtitleJob.firstBlocks", count=active_count)
            else:
                state.set_message(
                    "library.subtitleJob.activeBlocks",
                    done=progress.done_blocks,
                    total=progress.total_blocks,
                    active=active_count,
                )

    provider_key = getattr(chat, "provider_key", None)
    state.provider_key = provider_key

    def _waiting_provider() -> None:
        state.phase = "preparing"
        state.set_message("library.subtitleJob.waitingProvider")
        state.active_blocks = ()
        state.oldest_active_seconds = 0

    preserved_source_line = translate.resolve_preserved_source_line(
        target_language,
        secondary_language,
        source_language,
        events=events,
    )

    async with translate.provider_translation_slot(
        provider_key, on_wait=_waiting_provider
    ) as throttle:
        out_events, stats = await translate.translate_events(
            chat,
            events,
            ctx,
            target_language,
            file_id=file_id,
            secondary_language=secondary_language,
            source_language=source_language,
            progress=_progress,
            phase=_phase,
            cancelled=cancelled,
            throttle=throttle,
        )

        state.phase = "validating"
        state.set_message("library.subtitleJob.validating")
        state.active_blocks = ()
        final_events, report = validate.finalize_events(
            out_events,
            stats.glossary,
            target_language=target_language,
            secondary_language=secondary_language,
            preserved_source_line=preserved_source_line,
        )
        # 超读速二次压缩（§3.3"浓缩优先"的闭环）：只回炉超标子集（通常 <10%），
        # 压缩失败保留原译文——这是增益项，绝不因它废任务
        compressed = 0
        overruns = validate.overrun_indices(
            final_events,
            target_language=target_language,
            secondary_language=secondary_language,
        )
        # 双语的两行就是语种边界，压缩模型再次改写容易破坏严格两行结构；本期
        # 对双语只报告超读速，由首次翻译提示词负责浓缩。
        if overruns and secondary_language is None:
            state.phase = "compressing"
            state.set_message("library.subtitleJob.compressing", count=len(overruns))
            refined, compressed = await translate.compress_overruns(
                chat,
                final_events,
                overruns,
                ctx,
                target_language,
                secondary_language,
                glossary=stats.glossary,
                throttle=throttle,
                cancelled=cancelled,
            )
            if compressed:
                final_events, report = validate.finalize_events(
                    refined,
                    stats.glossary,
                    target_language=target_language,
                )
    report.kept_original = stats.kept_original
    report.compressed = compressed

    state.phase = "writing"
    state.set_message("library.subtitleJob.writing")
    sidecar = _sidecar_path(row, target_language, secondary_language)
    try:
        await asyncio.to_thread(translate.write_srt, final_events, sidecar)
    except OSError as exc:
        return GenResult(
            ok=False,
            **stored_fields("library.subtitleJob.writeFailed", path=sidecar, detail=exc),
        )
    if secondary_language is None:
        legacy_sidecar = _legacy_sidecar_path(row, target_language)
        if legacy_sidecar != sidecar and legacy_sidecar.exists():
            try:
                await asyncio.to_thread(legacy_sidecar.unlink)
                logger.info("旧版 AI 字幕已迁移为规范文件名：%s → %s", legacy_sidecar, sidecar)
            except OSError as exc:
                # 新文件已经原子写成，旧文件清理失败不应让整次付费生成报失败；
                # 台账会同时展示两份，日志给出管理员可定位的明确原因。
                logger.warning("旧版 AI 字幕清理失败：%s（%s）", legacy_sidecar, exc)
    translate.Checkpoint(
        file_id,
        subtitle_output_key(target_language, secondary_language),
        translate.source_fingerprint(
            events,
            target_language,
            secondary_language,
            preserved_source_line=preserved_source_line,
        ),
    ).discard()

    # 台账即时刷新（不等 watchdog）：任务结束播放器立刻可选
    state.phase = "refreshing"
    state.set_message("library.subtitleJob.refreshing")
    await _refresh_subtitle_inventory(db, file_id)

    message = stored_fields(
        "library.subtitleJob.completed",
        filename=sidecar.name,
        source=source_message,
        count=report.event_count,
        failed=stats.failed_blocks,
        compressed=report.compressed,
        overrun=report.cps_overrun,
    )
    logger.info("字幕生成完成：%s", message["message"])
    return GenResult(
        ok=True,
        **message,
        filename=sidecar.name,
        report=report,
        sync_score=sync_score,
        sync_offset_ms=sync_offset_ms,
        source_desc=source_desc,
        source_message=source_message,
    )


def _transcribe_message(state: GenState) -> None:
    duration = state.transcribe_duration_seconds
    state.set_message(
        "library.subtitleJob.transcribing",
        hasDuration="yes" if duration else "no",
        position=_clock(state.transcribe_position_seconds or 0),
        duration=_clock(duration or 0),
    )


async def _transcribe(
    state: GenState,
    row: LibraryFile,
    selected: source.RankedCandidate,
    spoken: str | None,
    stale: dict | None = None,
) -> (
    tuple[
        source.RankedCandidate,
        list[extract.SubEvent],
        str | None,
        Path,
        validate.QualityReport,
        str | None,
    ]
    | GenResult
):
    """读取音轨 → 本地识别 → 断句 → 落识别外挂（docs/design/subtitle-asr.md §4）。

    返回（选中的候选、翻译用的字幕条、台词语言、识别外挂路径、机检报告、可靠单语源语种）；
    失败返回 ``GenResult``。可靠性（§4.5）：识别外挂已经落盘、比视频新且完整就直接复用；音轨
    WAV 与识别断点都留在缓存里，重启、崩溃或断电后从断点接着识别。``stale`` 是用户
    要求重新识别前已有的旧结果，不复用。
    """
    index = int(selected.candidate.key)
    video = Path(row.file_path)
    state.uses_asr = True
    input_spoken = spoken
    known = asr.LANGUAGE_TOKENS.get(spoken or "")
    reused = await asyncio.to_thread(
        _reusable_asr, row, known, (stale or {}).get("sidecars")
    )
    if reused is not None:
        sidecar, events, token = reused
        spoken = spoken or _TOKEN_SPOKEN.get(token)
        if token in {"eng", "jpn", "kor"}:
            asr_source_language: str | None = token
        elif token == "chi" and input_spoken == "zh":
            asr_source_language = "chs"
        else:
            asr_source_language = None
        logger.info("复用已有的识别结果：%s", sidecar)
        _, report = validate.finalize_events(events, target_language=token)
        selected.candidate = dataclasses.replace(
            selected.candidate, language=token, spoken_language=spoken
        )
        return selected, events, spoken, sidecar, report, asr_source_language

    checkpoint = await asyncio.to_thread(
        lambda: asr.Checkpoint.load(
            _asr_checkpoint_path(row, index),
            _asr_identity(row, index, spoken),
            stale_created_ns=(stale or {}).get("checkpoint"),
        )
    )
    wav = _asr_wav_path(row, index)
    if not await asyncio.to_thread(_fresh_after, wav, video):
        streams = row.audio_streams or []
        center = asr.wants_center(streams[index]) if index < len(streams) else False
        failure = await _reading(
            state,
            row,
            media_extract.extract_audio_async(row, index, wav, center_channel=center),
            reading_key="library.subtitleJob.readingAudio",
            position_key="library.subtitleJob.readAudioPosition",
        )
        if failure is not None:
            return GenResult(
                ok=False, **stored_fields("library.subtitleJob.asrAudioFailed", reason=failure)
            )

    state.phase = "transcribing"
    state.transcribe_duration_seconds = row.duration_seconds
    state.transcribe_position_seconds = checkpoint.position
    if checkpoint.segments:
        logger.info(
            "从识别断点接着识别：%s（已识别到 %s，%d 段）",
            video.name,
            _clock(checkpoint.position),
            len(checkpoint.segments),
        )
    _transcribe_message(state)

    def progress(position: float) -> None:
        state.transcribe_position_seconds = position
        if not state.transcribe_paused:
            _transcribe_message(state)

    def paused(flag: bool) -> None:
        state.transcribe_paused = flag
        if flag:
            state.set_message("library.subtitleJob.transcribePaused")
        else:
            _transcribe_message(state)

    try:
        transcript = await asr.transcribe(
            wav, spoken, on_progress=progress, on_paused=paused, checkpoint=checkpoint
        )
    except asr.TranscribeError as exc:
        return GenResult(
            ok=False, **stored_fields("library.subtitleJob.asrIncomplete", reason=exc.reference)
        )
    finally:
        state.transcribe_paused = False

    spoken = spoken or transcript.language
    token = asr.LANGUAGE_TOKENS.get(spoken or "", "und")
    events = asr.build_cues(transcript.segments, token)
    assessment = source.assess_events(events, row.duration_seconds, provenance="asr")
    if not assessment.ok:
        # 识别本身没出错，再跑一遍结果也一样：不留音频缓存与断点
        with contextlib.suppress(OSError):
            wav.unlink(missing_ok=True)
        await asyncio.to_thread(checkpoint.discard)
        return GenResult(
            ok=False,
            **stored_fields(
                "library.subtitleJob.asrAssessment",
                reason=assessment.reason_message or assessment.reason,
            ),
        )
    display, report = validate.finalize_events(events, target_language=token)
    sidecar = _asr_sidecar_path(row, token)
    state.phase = "writing"
    state.set_message("library.subtitleJob.writing")
    try:
        await asyncio.to_thread(translate.write_srt, display, sidecar)
    except OSError as exc:
        return GenResult(
            ok=False,
            **stored_fields("library.subtitleJob.asrWriteFailed", path=sidecar, detail=exc),
        )
    await _refresh_subtitle_inventory(get_database(), row.id)
    # 外挂已经落盘（write_srt 先 fsync 再改名），中间品才能删
    with contextlib.suppress(OSError):
        wav.unlink(missing_ok=True)
    await asyncio.to_thread(checkpoint.discard)
    selected.candidate = dataclasses.replace(
        selected.candidate,
        language=None if token == "und" else token,
        spoken_language=spoken,
    )
    selected.reasons.append(assessment.reason)
    logger.info(
        "本地语音识别完成：%s → %s（%d 条，语音 %.0f 秒）",
        video.name,
        sidecar.name,
        len(events),
        transcript.speech_seconds,
    )
    return selected, events, spoken, sidecar, report, _SAME_OUTPUT.get(spoken or "")


async def _refresh_subtitle_inventory(db, file_id: int) -> None:  # noqa: ANN001
    """按磁盘现场刷新单文件字幕台账；PGS 中间产物与 AI 成品共用。"""
    async with db.session() as session:
        row = await _load_row(session, file_id)
        row.external_subtitles = await asyncio.to_thread(
            discover_external_subtitles, Path(row.file_path)
        )
        row.updated_at = utcnow()
        await session.commit()


async def _build_chat(
    session: AsyncSession,
    *,
    model_ref: str | None = None,
    job_id: str | None = None,
    usage: SubtitleLlmUsage | None = None,
) -> translate.ChatFn:
    """movieclaw_llm 路由 → 字幕专用结构化生成，并记录任务级用量。"""
    from movieclaw_api.services.llm_config import acquire_llm_router
    from movieclaw_llm import (
        ChatMessage,
        ChatRequest,
        LlmRateLimitError,
        LlmRoutingError,
        ModelSettings,
    )

    router = await acquire_llm_router(session)
    try:
        provider, resolved_model = router.resolve(model_ref or "")
    except LlmRoutingError as exc:
        raise BadRequestException(
            message_key="errors.subtitles.modelUnavailable", params={"error": exc}
        ) from exc
    # K2.5/K2.6 官方默认为深度思考；字幕逐条映射不需要长推理。只在官方
    # Kimi 方言上发送已确认支持的参数，不把私有字段泄漏给其他兼容端点。
    kimi_fast_json = provider.provider_type == "kimi" and resolved_model in {
        "kimi-k2.5",
        "kimi-k2.6",
    }

    async def chat(system: str, user: str, call: translate.ChatCall) -> str:
        # 不设 max_tokens：让模型有多少写多少，交给供应商按剩余上下文兜底
        # （与 agent 侧一致）。曾经按条数估算输出预算，结果是深度思考模型的
        # 思考先烧光额度、译文 JSON 半截被 finish=length 截断（issue #194）。
        # 上限并不省钱——被截断的响应照样全额计费却零可用产出，等于把「付一次
        # 拿到一个块」换成「付三次什么都没有」。真正的成本闸门是块重试上限和
        # 失败率熔断，它们按「块」计价，比按 token 猜一个数字可靠得多。
        settings = ModelSettings(
            response_format="json_object" if kimi_fast_json else None,
            extra_body=({"thinking": {"type": "disabled"}} if kimi_fast_json else None),
        )
        started = time.monotonic()
        try:
            response = await router.chat(
                ChatRequest(
                    model=model_ref or "",
                    messages=[
                        ChatMessage(role="system", content=system),
                        ChatMessage(role="user", content=user),
                    ],
                    settings=settings,
                )
            )
        except LlmRateLimitError as exc:
            duration_ms = max(1, int((time.monotonic() - started) * 1000))
            if usage is not None:
                usage.record_failure(call, duration_ms=duration_ms, error_code="rate_limit")
            logger.warning(
                "字幕模型调用限流 job=%s purpose=%s block=%s attempt=%d 耗时=%dms",
                job_id or "-",
                call.purpose,
                call.block_index or "-",
                call.attempt,
                duration_ms,
            )
            # 翻译层只认识统一限流信号，不依赖具体供应商或 OpenAI SDK；
            # 调度器据此降低并发、按 Retry-After 退避并重试当前块。
            raise translate.ChatRateLimited(exc.retry_after) from exc
        except LlmRoutingError as exc:
            duration_ms = max(1, int((time.monotonic() - started) * 1000))
            if usage is not None:
                usage.record_failure(call, duration_ms=duration_ms, error_code="routing")
            # Job 会固定创建时的供应商/模型；配置之后被停用或删除时不能静默
            # 换模型，否则同一任务重试的结果不可复现。转成业务异常后，持久化
            # 调度器会把任务置为 blocked，并给前端与 Agent 返回恢复配置的动作。
            raise BadRequestException(
                message_key="errors.subtitles.modelUnavailable", params={"error": exc}
            ) from exc
        except Exception as exc:
            duration_ms = max(1, int((time.monotonic() - started) * 1000))
            if usage is not None:
                usage.record_failure(
                    call,
                    duration_ms=duration_ms,
                    error_code=type(exc).__name__,
                )
            logger.warning(
                "字幕模型调用失败 job=%s purpose=%s block=%s attempt=%d 耗时=%dms：%s",
                job_id or "-",
                call.purpose,
                call.block_index or "-",
                call.attempt,
                duration_ms,
                exc,
            )
            raise
        duration_ms = max(1, int((time.monotonic() - started) * 1000))
        if usage is not None:
            usage.record_success(
                call,
                duration_ms=duration_ms,
                prompt_tokens=response.usage.prompt_tokens,
                completion_tokens=response.usage.completion_tokens,
                total_tokens=response.usage.total_tokens,
                cache_read_tokens=response.usage.cache_read_tokens,
                finish_reason=response.finish_reason,
                has_thinking=bool(response.thinking),
            )
        logger.info(
            "字幕模型调用完成 job=%s purpose=%s block=%s attempt=%d model=%s "
            "耗时=%dms tokens=%d/%d thinking=%s finish=%s",
            job_id or "-",
            call.purpose,
            call.block_index or "-",
            call.attempt,
            response.model or resolved_model,
            duration_ms,
            response.usage.prompt_tokens,
            response.usage.completion_tokens,
            bool(response.thinking),
            response.finish_reason,
        )
        if response.finish_reason == "length":
            # 专属信号：翻译层据此把块对半拆开重译。原样重发只会再次被截断——
            # 撞的是供应商天花板。深度思考模型是这里最常见的触发者。
            raise translate.ChatOutputTruncated(
                # i18n-ignore: model prompt, task log detail or internal retry signal
                "模型写到自身输出上限仍未写完译文"
                f"（本次思考+正文共 {response.usage.completion_tokens} tokens）"
            )
        if response.finish_reason == "tool_calls":
            # i18n-ignore: model prompt, task log detail or internal retry signal
            raise ValueError("字幕模型返回了意外的工具调用，正在重试结构化输出")
        return response.content or ""

    chat.provider_key = (  # type: ignore[attr-defined]
        f"id:{provider.provider_id}"
        if provider.provider_id is not None
        else f"name:{provider.name}"
    )
    return chat


# ---------------------------------------------------------------------------
# 一键校准已有外挂字幕（§5.4：独立工具，不依赖 LLM、零调用成本）
# ---------------------------------------------------------------------------


@dataclass
class CalibrateResult:
    ok: bool
    message: str
    scale: float | None = None
    offset_ms: int | None = None
    score: float | None = None

    message_key: str | None = None
    message_params: dict = field(default_factory=dict)


#: 校准结论可信度下限：相关峰太低说明参考与字幕根本对不上（如错片字幕）
_CALIBRATE_MIN_SCORE = 0.15
#: 变化小于该量级视为"本就同步"，不动文件
_NOOP_OFFSET_MS = 200
#: Automatic generation may repair only a strong, global calibration result.
#: Segmented/cut-version drift must stop before the LLM is charged instead of
#: applying one misleading offset to the whole file.
_AUTO_CALIBRATE_MIN_SCORE = 0.5
_AUTO_CALIBRATE_MIN_OFFSET_MS = 500
#: 全局校准后任一有效抽样窗的残余偏移超过该值 = 分段错位，不自动套用
_AUTO_CALIBRATE_MAX_RESIDUAL_MS = 1000


#: 校准参考的抽样窗：沿时间轴均布 6 窗 × 2 分钟。稀疏参考不影响互相关
#: 峰位置（匹配发生在有信号处,错位处只加常数底噪）,却把 2 小时片的
#: 音频解码从整片降到 12 分钟——校准在 HTTP 请求内即可完成,不必转后台
_CALIBRATE_WINDOWS = 6
_CALIBRATE_WINDOW_S = 120


def _calibration_windows(runtime: int) -> list[tuple[float, float]]:
    """Return the audio windows used for calibration and their durations."""
    if runtime <= 0:
        return []
    if runtime <= _CALIBRATE_WINDOWS * _CALIBRATE_WINDOW_S:
        return [(0.0, float(runtime))]
    # 均布起点,避开首尾 5%（片头 logo/片尾字幕常无对白）
    usable = runtime * 0.9
    step = usable / _CALIBRATE_WINDOWS
    return [
        (runtime * 0.05 + i * step, float(_CALIBRATE_WINDOW_S))
        for i in range(_CALIBRATE_WINDOWS)
    ]


def _calibration_coverage(
    row: LibraryFile, events: list[extract.SubEvent]
) -> list[tuple[int, int]]:
    """音频校准参考覆盖的全片区间（毫秒），与 ``_audio_reference_intervals`` 同窗。"""
    runtime = row.duration_seconds or (max(e[1] for e in events) // 1000 if events else 0)
    return [
        (int(start * 1000), int((start + duration) * 1000))
        for start, duration in _calibration_windows(runtime)
    ]


async def _audio_reference_intervals(
    row: LibraryFile, events: list[extract.SubEvent]
) -> list[tuple[int, int]] | None:
    """抽样语音区间（校准参考,映射回全片时间坐标）;无 ffmpeg/无音轨返回 None。"""
    runtime = row.duration_seconds or (max(e[1] for e in events) // 1000 if events else 0)
    windows = _calibration_windows(runtime)
    if not windows:
        return None
    intervals: list[tuple[int, int]] = []
    audio = sync.audio_index(row.audio_streams)
    for start, window in windows:
        pcm = await sync.extract_pcm(Path(row.file_path), float(start), window, audio)
        if pcm is None:
            return intervals if intervals else None  # 首窗就失败=不可用
        speech = await asyncio.to_thread(sync.speech_intervals, pcm)
        base = int(start * 1000)  # 窗起点是浮点秒；栅格化要整数毫秒
        intervals.extend((s + base, e + base) for s, e in speech)
    return intervals


async def _try_auto_calibrate_events(
    row: LibraryFile, events: list[extract.SubEvent]
) -> tuple[list[extract.SubEvent], sync.Calibration] | None:
    """Apply a high-confidence global audio calibration before translation.

    The existing one-click endpoint remains the explicit tool for user-owned
    sidecars.  Generation only applies a correction when the sampled audio has
    a strong, unambiguous global match; a low-confidence result is left for the
    sync quality gate to report rather than silently rewriting a cut-version
    subtitle with the wrong offset.
    """
    reference = await _audio_reference_intervals(row, events)
    if not reference:
        return None
    coverage = _calibration_coverage(row, events)
    calibration = sync.estimate_calibration(
        reference, [(s, e) for s, e, _ in events], coverage=coverage
    )
    if calibration is None or calibration.score < _AUTO_CALIBRATE_MIN_SCORE:
        return None
    if (
        abs(calibration.offset_ms) <= _AUTO_CALIBRATE_MIN_OFFSET_MS
        and abs(calibration.scale - 1.0) <= 1e-6
    ):
        return None
    corrected = sync.apply_calibration(events, calibration)
    residuals = sync.window_residuals(reference, [(s, e) for s, e, _ in corrected], coverage)
    if any(
        score >= _AUTO_CALIBRATE_MIN_SCORE and abs(offset) > _AUTO_CALIBRATE_MAX_RESIDUAL_MS
        for offset, score in residuals
    ):
        # 有窗口在全局校准后仍明显错位：剪辑版差异，一个全局偏移修不好
        logger.info("字幕生成跳过自动校准（分段错位）：%s 各窗残余=%s", row.file_path, residuals)
        return None
    return corrected, calibration


async def _subtitle_reference_intervals(
    row: LibraryFile, exclude_filename: str
) -> tuple[list[tuple[int, int]] | None, dict | None]:
    """字幕对字幕兜底（L2'）：本文件另一条字幕的时间结构做参考。

    参考优先内封轨（配套概率最高）,其次其他外挂;返回 (区间表, 参考描述)。
    """
    ranked = source.rank_candidates(row, original_language=None, target_language="__none__")
    for cand in ranked:
        if cand.excluded and "forced" in cand.excluded:
            continue  # forced 轨时间结构残缺,不做参考;其余排除原因不影响对齐
        if cand.candidate.kind == "external" and cand.candidate.key == exclude_filename:
            continue
        try:
            events = await extract.load_candidate_events(row, cand.candidate)
        except extract.SourceLoadError:
            continue
        if len(events) >= 50:
            return [(s, e) for s, e, _ in events], _cand_message(cand.candidate)
    return None, None


async def calibrate_external_subtitle(
    session: AsyncSession, file_id: int, filename: str
) -> CalibrateResult:
    """校准一条外挂字幕并覆盖写回（UTF-8）;台账即时刷新。

    参考优先音轨（真相源）,无音频（strm/无 ffmpeg）退字幕对字幕;两者都
    不可用如实报错。校准量小于噪声阈值时不动文件（"本就同步"）。
    """
    if "/" in filename or "\\" in filename or filename.startswith("."):
        raise BadRequestException(
            message_key="errors.subtitles.filenameInvalid", params={"name": f"{filename!r}"}
        )
    row = await _load_row(session, file_id)
    entry = next(
        (e for e in row.external_subtitles or [] if e.get("filename") == filename),
        None,
    )
    if entry is None:
        # 台账兜底：旧行（NULL，未重扫）或刚放入的文件——控制台详情页展示
        # 的是磁盘现场清单，按现场重新发现一次，别让用户先扫库再校准
        discovered = await asyncio.to_thread(discover_external_subtitles, Path(row.file_path))
        entry = next((e for e in discovered if e.get("filename") == filename), None)
        if entry is None:
            raise NotFoundException(
                message_key="errors.subtitles.externalMissing", params={"name": filename}
            )
    cand = source.SourceCandidate(
        kind="external",
        key=filename,
        language=entry.get("language"),
        forced=bool(entry.get("forced")),
        sdh=bool(entry.get("sdh")),
        format=str(entry.get("format") or "").lower(),
    )
    events = await extract.load_candidate_events(row, cand)
    if len(events) < 20:
        return CalibrateResult(ok=False, **stored_fields("library.subtitleCalibration.tooFew"))

    reference = await _audio_reference_intervals(row, events)
    ref_desc = stored_fields("library.subtitleCalibration.audioReference")
    # 音频参考只在抽样窗里有效；字幕对字幕的参考覆盖全片，不加掩码
    coverage = _calibration_coverage(row, events) if reference else None
    if not reference:
        reference, ref_desc = await _subtitle_reference_intervals(row, filename)
        if not reference:
            return CalibrateResult(
                ok=False,
                **stored_fields("library.subtitleCalibration.noReference"),
            )

    calibration = sync.estimate_calibration(
        reference, [(s, e) for s, e, _ in events], coverage=coverage
    )
    if calibration is None or calibration.score < _CALIBRATE_MIN_SCORE:
        return CalibrateResult(
            ok=False,
            **stored_fields("library.subtitleCalibration.lowConfidence", reference=ref_desc),
            score=calibration.score if calibration else None,
        )
    if calibration.scale == 1.0 and abs(calibration.offset_ms) <= _NOOP_OFFSET_MS:
        return CalibrateResult(
            ok=True,
            **stored_fields("library.subtitleCalibration.alreadySynced", reference=ref_desc),
            scale=1.0,
            offset_ms=calibration.offset_ms,
            score=calibration.score,
        )

    corrected = sync.apply_calibration(events, calibration)
    path = Path(row.file_path).parent / filename
    suffix = path.suffix.lstrip(".").lower()
    try:
        if suffix == "srt":
            await asyncio.to_thread(translate.write_srt, corrected, path)
        else:
            # 非 srt（ass/ssa/vtt）：pysubs2 原格式平移缩放后写回,样式保留
            await asyncio.to_thread(_shift_subtitle_file, path, calibration)
    except OSError as exc:
        return CalibrateResult(
            ok=False, **stored_fields("library.subtitleCalibration.writeFailed", detail=exc)
        )

    async with get_database().session() as refresh_session:
        fresh = await _load_row(refresh_session, file_id)
        fresh.external_subtitles = await asyncio.to_thread(
            discover_external_subtitles, Path(fresh.file_path)
        )
        fresh.updated_at = utcnow()
        await refresh_session.commit()

    logger.info(
        "外挂字幕校准完成：%s scale=%.6f offset=%dms score=%.2f 参考=%s",
        path,
        calibration.scale,
        calibration.offset_ms,
        calibration.score,
        ref_desc["message"],
    )
    return CalibrateResult(
        ok=True,
        **stored_fields(
            "library.subtitleCalibration.completed",
            reference=ref_desc,
            scale=calibration.scale,
            offset=calibration.offset_ms / 1000,
        ),
        scale=calibration.scale,
        offset_ms=calibration.offset_ms,
        score=calibration.score,
    )


def _shift_subtitle_file(path: Path, calibration: sync.Calibration) -> None:
    """（线程池）非 srt 字幕的原格式校准写回（保留 ass 样式）。"""
    import pysubs2

    raw = path.read_bytes()
    text = extract.decode_subtitle_bytes(raw, str(path))
    subs = pysubs2.SSAFile.from_string(text)
    for line in subs:
        line.start = max(0, int(line.start * calibration.scale) + calibration.offset_ms)
        line.end = max(line.start, int(line.end * calibration.scale) + calibration.offset_ms)
    fmt = {"ssa": "ssa", "ass": "ass", "vtt": "vtt"}.get(path.suffix.lstrip(".").lower(), "srt")
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(subs.to_string(fmt), encoding="utf-8")
    tmp.replace(path)
