"""AI 字幕生成 G1（docs/design/subtitle-ai-translate.md §10 验收）。

翻译管线用假 LLM 注入（translate 层与 movieclaw_llm 解耦的直接收益）。
"""

from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from movieclaw_api.exceptions import BadRequestException
from movieclaw_api.services.subtitle_gen import extract, source, sync, tasks, translate, validate
from movieclaw_db.models import LibraryFile

# ---------------------------------------------------------------------------
# 选源打分矩阵（§2）
# ---------------------------------------------------------------------------


def _file(embedded: list[dict] | None, external: list[dict] | None) -> LibraryFile:
    return LibraryFile(
        library_id=1,
        media_item_id=1,
        file_path="/media/Movie.mkv",
        duration_seconds=6000,
        subtitle_streams=embedded,
        external_subtitles=external,
        source="scanned",
    )


def test_rank_excludes_forced_target_and_graphic() -> None:
    f = _file(
        [
            {"codec": "subrip", "language": "eng", "forced": True},
            {"codec": "hdmv_pgs_subtitle", "language": "eng"},
        ],
        [{"filename": "Movie.chs.srt", "format": "srt", "language": "chi"}],
    )
    ranked = source.rank_candidates(f, original_language="en", target_language="chs")
    excluded = {c.candidate.key: c.excluded for c in ranked}
    assert "forced" in excluded["0"]
    assert "图形字幕" in excluded["1"]
    assert "目标语言" in excluded["Movie.chs.srt"]


def test_rank_original_language_beats_english() -> None:
    f = _file(
        [{"codec": "subrip", "language": "eng"}, {"codec": "ass", "language": "jpn"}],
        [],
    )
    ranked = source.rank_candidates(f, original_language="ja", target_language="chs")
    usable = [c for c in ranked if not c.excluded]
    assert usable[0].candidate.language == "jpn"  # 原语言 > 英语


def test_rank_embedded_wins_tie_over_external() -> None:
    # v2.1 评审修正：同为英语时内封（官方字幕概率高）排在外挂前
    f = _file(
        [{"codec": "subrip", "language": "eng"}],
        [{"filename": "Movie.eng.srt", "format": "srt", "language": "eng"}],
    )
    ranked = source.rank_candidates(f, original_language="en", target_language="chs")
    usable = [c for c in ranked if not c.excluded]
    assert usable[0].candidate.kind == "embedded"


def test_rank_prefers_ocr_source_over_ai_generated_sidecars() -> None:
    """同语言外挂默认选最接近原始字幕的一代，AI 成品仍保留为手选项。"""
    row = _file(
        [],
        [
            {
                "filename": "Movie.ai-bilingual-eng-chs.eng.srt",
                "title": "ai-bilingual-eng-chs",
                "format": "srt",
                "language": "eng",
            },
            {
                "filename": "Movie.ai-chs.chi.srt",
                "title": "ai-chs",
                "format": "srt",
                "language": "chi",
            },
            {
                "filename": "Movie.pgs-ocr.eng.srt",
                "title": "pgs-ocr",
                "format": "srt",
                "language": "eng",
            },
        ],
    )

    ranked = source.rank_candidates(row, original_language="fre", target_language="jpn")
    usable = [candidate for candidate in ranked if candidate.excluded is None]
    english = [candidate for candidate in usable if candidate.candidate.language == "eng"]

    assert usable[0].candidate.key == "Movie.pgs-ocr.eng.srt"
    assert usable[0].candidate.provenance == "pgs_ocr"
    assert english[-1].candidate.provenance == "ai_bilingual"


def test_default_reference_prefers_english_over_original_language() -> None:
    """确认弹窗默认英语，但没有英语时仍沿用原语言优先的质量排序。"""
    row = _file(
        [
            {"codec": "subrip", "language": "jpn"},
            {"codec": "subrip", "language": "eng"},
        ],
        [],
    )
    ranked = source.rank_candidates(row, original_language="jpn", target_language="chs")

    selected = tasks._select_reference(ranked, None)

    assert selected is not None
    assert tasks.candidate_key(selected) == "embedded:1"


def test_reference_can_explicitly_select_pgs() -> None:
    row = _file(
        [
            {"codec": "subrip", "language": "eng"},
            {"codec": "hdmv_pgs_subtitle", "language": "jpn"},
        ],
        [],
    )
    ranked = source.rank_candidates(row, original_language="jpn", target_language="chs")

    selected = tasks._select_reference(ranked, "embedded:1")

    assert selected is not None
    assert selected.exclusion_code == "pgs"
    assert tasks.candidate_selectable(selected)


def test_reference_rejects_stale_or_unsupported_candidate() -> None:
    row = _file([{"codec": "dvd_subtitle", "language": "eng"}], [])
    ranked = source.rank_candidates(row, original_language="eng", target_language="chs")

    with pytest.raises(BadRequestException, match="不能用于翻译"):
        tasks._select_reference(ranked, "embedded:0")
    with pytest.raises(BadRequestException, match="已不存在"):
        tasks._select_reference(ranked, "embedded:9")


async def test_source_fingerprint_detects_external_subtitle_replacement(tmp_path) -> None:
    video = tmp_path / "Movie.mkv"
    subtitle = tmp_path / "Movie.eng.srt"
    video.write_bytes(b"video")
    subtitle.write_text("first", encoding="utf-8")
    stat = subtitle.stat()
    row = _file(
        [],
        [
            {
                "filename": subtitle.name,
                "format": "srt",
                "language": "eng",
                "size_bytes": stat.st_size,
                "file_mtime_ns": stat.st_mtime_ns,
            }
        ],
    )
    row.file_path = str(video)

    before = await tasks._source_fingerprint(row, f"external:{subtitle.name}")
    subtitle.write_text("replacement with different contents", encoding="utf-8")
    after = await tasks._source_fingerprint(row, f"external:{subtitle.name}")

    assert before != after


async def test_preview_loads_only_the_requested_reference(tmp_path: Path, monkeypatch) -> None:
    video = tmp_path / "Movie.mkv"
    video.write_bytes(b"video")
    row = _file(
        [
            {"codec": "subrip", "language": "jpn"},
            {"codec": "subrip", "language": "eng"},
        ],
        [],
    )
    row.file_path = str(video)
    loaded: list[str] = []
    complete = [(i * 100_000, i * 100_000 + 2000, f"line {i}") for i in range(60)]

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "jpn"

    async def fake_load(_row, candidate, **_kwargs):  # noqa: ANN001
        loaded.append(candidate.key)
        return complete

    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)
    monkeypatch.setattr(extract, "load_candidate_events", fake_load)

    result = await tasks.preview(
        None,  # type: ignore[arg-type]
        7,
        "chs",
        source_candidate_key="embedded:0",
    )

    assert loaded == ["0"]
    assert result.selected_source_key == "embedded:0"
    assert result.chosen is not None and result.chosen.candidate.language == "jpn"


def test_assess_completeness() -> None:
    few = [(i * 1000, i * 1000 + 500, "x") for i in range(10)]
    assert not source.assess_events(few, 6000).ok  # 条数太少
    fragment = [(i * 1000, i * 1000 + 500, "x") for i in range(60)]
    assert not source.assess_events(fragment, 6000).ok  # 只覆盖开头 1 分钟
    full = [(i * 60_000, i * 60_000 + 2000, "x") for i in range(90)]
    assert source.assess_events(full, 6000).ok


@pytest.mark.parametrize("provenance", ["original", "pgs_ocr", "asr"])
def test_assess_sparse_dialogue_depends_on_source(provenance: str) -> None:
    sparse = [(i * 7500 + 1000, i * 7500 + 2500, "Hello.") for i in range(41)]
    concentrated = [(i * 1000, i * 1000 + 500, "Hello.") for i in range(60)]
    for events in (sparse, concentrated):
        assessment = source.assess_events(events, 320, provenance=provenance)
        assert assessment.ok == (provenance == "asr")
        assert assessment.event_count == len(events)
    empty = source.assess_events([], 320, provenance=provenance)
    assert not empty.ok
    assert empty.reason_message["message_key"] == "library.subtitleSource.empty"


def test_preview_blocker_explains_graphic_subtitles() -> None:
    """图片字幕不是“没有字幕”，预检要用普通用户能理解的方式说明下一步。"""
    file = _file(
        [
            {"codec": "hdmv_pgs_subtitle", "language": "eng"},
            {"codec": "hdmv_pgs_subtitle", "language": "spa"},
        ],
        [],
    )
    ranked = source.rank_candidates(file, original_language="fre", target_language="chs")

    blocker = tasks._preview_blocker(ranked)

    assert blocker.code == "graphics_only"
    assert "2 条" in blocker.message
    assert "图片字幕" in blocker.message
    assert "PGS" not in blocker.message and "OCR" not in blocker.message
    assert any("SRT" in suggestion for suggestion in blocker.suggestions)


def test_preview_blocker_explains_missing_subtitles() -> None:
    blocker = tasks._preview_blocker([])

    assert blocker.code == "no_subtitle"
    assert "没有可以识别的音轨" in blocker.message


# ---------------------------------------------------------------------------
# 机检（§3.3/§3.5：折行/标点/CPS）
# ---------------------------------------------------------------------------


def test_clean_punctuation_rules() -> None:
    assert validate.clean_punctuation("你好，世界。") == "你好 世界"
    # ？！/！！ 组合是 Netflix 禁用项，收敛为首个标点
    assert validate.clean_punctuation("真的吗？！！") == "真的吗？"
    assert validate.clean_punctuation("１９８４年") == "1984年"
    assert validate.clean_punctuation("等等…") == "等等…"  # 省略号保留


def test_non_chinese_output_keeps_its_own_punctuation_and_line_width() -> None:
    text = "This sentence, unlike Chinese subtitles, keeps its punctuation."

    out, report = validate.finalize_events([(0, 5000, text)], target_language="eng")

    assert "," in out[0][2] and out[0][2].endswith("punctuation.")
    assert all(len(line) <= 42 for line in out[0][2].splitlines())
    assert report.cps_overrun == 0


def test_bilingual_quality_checks_each_language_line_separately() -> None:
    events = [(0, 2000, "一句中文\nA concise English line.")]

    out, report = validate.finalize_events(
        events,
        target_language="chs",
        secondary_language="eng",
    )

    assert out[0][2] == "一句中文\nA concise English line."
    assert report.cps_overrun == 0


def test_bilingual_cps_overrun_counts_only_target_language_line() -> None:
    """#1234：第二行（原文语言）超读速不能算进译文的 cps_overrun。"""
    english = "This official English line is far too long to read in one second."
    events = [
        (0, 1000, f"短译文\n{english}"),  # 中文 3 字/秒、英文远超 17/秒
        (2000, 3000, "这句中文译文在一秒内显然读不完\nShort."),  # 中文超 9/秒
    ]

    _, report = validate.finalize_events(
        events,
        target_language="chs",
        secondary_language="eng",
    )

    assert report.cps_overrun == 1
    assert report.secondary_cps_overrun == 1
    assert validate.overrun_indices(events, target_language="chs", secondary_language="eng") == [1]


def test_fold_line_at_sixteen() -> None:
    text = "这是一句明显超过十六个字上限的很长很长的台词"
    folded = validate.fold_line(text)
    lines = folded.split("\n")
    assert len(lines) == 2
    assert len(lines[0]) <= 16


def test_fold_line_short_untouched() -> None:
    assert validate.fold_line("短句") == "短句"


def test_finalize_reports_cps_overrun() -> None:
    events = [(0, 1000, "这句话在一秒内绝对读不完所以必超读速上限")]  # 1s 内 20 字
    out, report = validate.finalize_events(events)
    assert report.cps_overrun == 1
    assert report.event_count == 1


def test_looks_translated_detects_untranslated() -> None:
    assert validate.looks_translated("你好", "chs")
    assert validate.looks_translated("OK", "chs")  # 短英文放过
    assert not validate.looks_translated("This is untranslated english", "chs")


# ---------------------------------------------------------------------------
# 翻译管线（§3：假 LLM、结构校验、断点续传、熔断）
# ---------------------------------------------------------------------------

CTX = translate.FilmContext(title="测试影片", year=2024, genres=["剧情"], overview="简介")


def _events(n: int) -> list[extract.SubEvent]:
    return [(i * 2000, i * 2000 + 1500, f"line {i}") for i in range(n)]


def _prompt_block(user: str) -> list[dict]:
    """只解析待翻译 payload，忽略并发窗口附带的上文原文。"""
    return json.loads(user.split("翻译下列对白：\n", 1)[1])


def _good_chat(monkeypatch=None):
    calls = {"n": 0}

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        calls["n"] += 1
        if "找出其中反复出现的人名" in user:
            return '[{"src": "John", "dst": "约翰"}]'
        block = _prompt_block(user)
        return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])

    return chat, calls


async def test_subtitle_chat_uses_fast_kimi_json_mode_and_records_usage(monkeypatch) -> None:
    """字幕专用调用关闭 Kimi 思考、限制输出，并把用量归集到 Job 快照。"""
    from movieclaw_api.services import llm_config
    from movieclaw_llm import ChatResponse, LlmProviderConfig, TokenUsage

    requests = []
    provider = LlmProviderConfig(
        name="Kimi 官方（月之暗面）",
        provider_type="kimi",
        api_key="sk-test",
        default_model="kimi-k2.6",
    )

    class Router:
        def resolve(self, _model_ref):  # noqa: ANN001
            return provider, "kimi-k2.6"

        async def chat(self, request):  # noqa: ANN001
            requests.append(request)
            return ChatResponse(
                content='{"items": []}',
                finish_reason="stop",
                model="kimi-k2.6",
                usage=TokenUsage(
                    prompt_tokens=120,
                    completion_tokens=80,
                    total_tokens=200,
                    cache_read_tokens=20,
                ),
            )

    async def acquire(_session):  # noqa: ANN001
        return Router()

    monkeypatch.setattr(llm_config, "acquire_llm_router", acquire)
    usage = tasks.SubtitleLlmUsage()
    chat = await tasks._build_chat(
        None,
        model_ref="Kimi 官方（月之暗面）/kimi-k2.6",
        job_id="job_test",
        usage=usage,
    )

    result = await chat(
        "system",
        "user",
        translate.ChatCall(purpose="translate", block_index=3, event_count=50),
    )

    assert result == '{"items": []}'
    assert requests[0].settings.extra_body == {"thinking": {"type": "disabled"}}
    assert requests[0].settings.response_format == "json_object"
    # 不自设输出上限：截断的响应照样全额计费却零产出，上限护不住钱包
    assert requests[0].settings.max_tokens is None
    snapshot = usage.snapshot()
    assert snapshot["request_count"] == 1
    assert snapshot["total_tokens"] == 200
    assert snapshot["last_call"]["block_index"] == 3


async def test_translate_happy_path(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)  # cache_dir 是相对路径,隔离到临时目录
    chat, calls = _good_chat()
    events = _events(120)  # 3 块
    out, stats = await translate.translate_events(chat, events, CTX, "chs", file_id=1)
    assert len(out) == 120
    assert out[0][2] == "译0" and out[119][2] == "译119"
    assert out[5][0] == events[5][0]  # 时间轴原样
    assert stats.total_blocks == 3 and stats.failed_blocks == 0
    assert stats.glossary == {"John": "约翰"}
    # 断点在翻译层保留（写盘成功后由 tasks 层清理——写盘失败时重跑可全量续传）
    ckpt = json.loads(
        next((tmp_path / "data").rglob("*.checkpoint.json")).read_text(encoding="utf-8")
    )
    assert len(ckpt["blocks"]) == 3


async def test_translate_bilingual_keeps_selected_line_order(tmp_path: Path, monkeypatch) -> None:
    """双语由同一次模型调用生成，且每条严格保持“第一语言 + 第二语言”两行。"""
    monkeypatch.chdir(tmp_path)
    systems: list[str] = []

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        systems.append(system)
        block = _prompt_block(user)
        return json.dumps(
            [{"i": event["i"], "t": f"译{event['i']}\nEnglish {event['i']}"} for event in block]
        )

    out, stats = await translate.translate_events(
        chat,
        _events(60),
        CTX,
        "chs",
        file_id=33,
        secondary_language="eng",
    )

    assert stats.failed_blocks == 0
    assert out[0][2] == "译0\nEnglish 0"
    assert "第一行只写简体中文，第二行只写英语" in systems[0]
    assert next((tmp_path / "data").rglob("*chs-eng*.checkpoint.json")).is_file()


def test_standardized_sidecar_names_are_player_compatible() -> None:
    """末段保留播放器识别的语言码，前段承载 AI 类型与双语组合。"""
    row = _file([], [])

    assert tasks._sidecar_path(row, "chs").name == "Movie.ai-chs.chi.srt"
    assert tasks._sidecar_path(row, "eng").name == "Movie.ai.eng.srt"
    assert tasks._legacy_sidecar_path(row, "chs").name == "Movie.chs.ai.srt"
    assert tasks._sidecar_path(row, "chs", "eng").name == "Movie.ai-bilingual-chs-eng.chi.srt"
    assert tasks._pgs_sidecar_path(row, "eng").name == "Movie.pgs-ocr.eng.srt"
    with pytest.raises(BadRequestException, match="不能选择同一种语言"):
        tasks.ensure_output_languages("chs", "chs")


async def test_translate_block_retry_then_keep_original(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        return "垃圾输出不是 JSON"

    events = _events(40)  # 1 块;全失败→保留原文,1/1 块失败率 100% > 熔断阈值
    with pytest.raises(translate.TranslationAborted) as captured:
        await translate.translate_events(chat, events, CTX, "chs", file_id=2)
    assert captured.value.failed_block_truncated is False


async def test_translate_checkpoint_resume(tmp_path: Path, monkeypatch) -> None:
    """断点续传：第二次运行不重译已完成块（§3.6：已花的钱不能作废）。"""
    monkeypatch.chdir(tmp_path)
    events = _events(100)  # 2 块
    aborted = {"hit": False}

    async def chat_first(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        block = _prompt_block(user)
        if block[0]["i"] >= 50:  # 第二块：模拟中断
            aborted["hit"] = True
            raise RuntimeError("网络中断")
        return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])

    with pytest.raises(RuntimeError):
        await translate.translate_events(chat_first, events, CTX, "chs", file_id=3)
    assert aborted["hit"]

    block_calls = {"n": 0}

    async def chat_second(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            raise AssertionError("术语表也该从断点恢复,不该再调")
        block_calls["n"] += 1
        block = _prompt_block(user)
        assert block[0]["i"] == 50  # 只翻第二块
        return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])

    out, stats = await translate.translate_events(chat_second, events, CTX, "chs", file_id=3)
    assert block_calls["n"] == 1
    assert len(out) == 100 and out[99][2] == "译99"


async def test_translate_checkpoint_cannot_bypass_failure_fuse(tmp_path: Path, monkeypatch) -> None:
    """失败块跨重跑累计，不能靠反复续传把整片原文洗成成功结果。"""
    monkeypatch.chdir(tmp_path)

    async def bad_chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        return "不是 JSON"

    events = _events(500)  # 10 块；每轮失败率都必须包含断点里的历史失败块
    with pytest.raises(translate.TranslationAborted):
        await translate.translate_events(bad_chat, events, CTX, "chs", file_id=30)

    # 模拟修复前已经落盘的旧格式断点：升级后也必须识别历史原文回退块。
    checkpoint_path = next((tmp_path / "data").rglob("*.checkpoint.json"))
    legacy = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    legacy.pop("failed_blocks")
    checkpoint_path.write_text(json.dumps(legacy), encoding="utf-8")
    for _ in range(4):
        with pytest.raises(translate.TranslationAborted):
            await translate.translate_events(bad_chat, events, CTX, "chs", file_id=30)

    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    # 冷启动窗口为 2 且失败块不放大并发：10 块片子在 4/10 > 20% 时即熔断，
    # 不再像旧版 8 路冷启动那样一口气烧掉 8 个块。
    assert checkpoint["failed_blocks"] == [0, 1, 2, 3]


async def test_translate_resume_retries_failed_blocks(tmp_path: Path, monkeypatch) -> None:
    """换好模型后续传必须重译失败块，而不是一开跑就被历史失败数顶穿熔断。

    issue #194：失败块存的是保留原文的占位，旧实现把它们当成已完成块跳过，
    累计失败数又直接触发熔断 —— 任务永远停在「重试 22 秒即失败」。
    """
    monkeypatch.chdir(tmp_path)
    events = _events(500)  # 10 块，熔断阈值 20% → 3 块起跳

    async def flaky_chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        block = _prompt_block(user)
        if block[0]["i"] < 250:  # 前 5 块坏掉，足以触发熔断
            return "不是 JSON"
        return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])

    with pytest.raises(translate.TranslationAborted):
        await translate.translate_events(flaky_chat, events, CTX, "chs", file_id=40)
    checkpoint_path = next((tmp_path / "data").rglob("*.checkpoint.json"))
    failed = json.loads(checkpoint_path.read_text(encoding="utf-8"))["failed_blocks"]
    assert failed, "熔断前应已把失败块记进断点"

    retried: list[int] = []

    async def fixed_chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            raise AssertionError("术语表该从断点恢复")
        block = _prompt_block(user)
        retried.append(block[0]["i"] // 50)
        return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])

    out, stats = await translate.translate_events(fixed_chat, events, CTX, "chs", file_id=40)
    assert set(failed) <= set(retried), "断点里的失败块必须被重新翻译"
    assert stats.failed_blocks == 0 and stats.kept_original == 0
    assert out[0][2] == "译0" and out[499][2] == "译499"
    # 失败名单已销账：再续传不会白白重译已经成功的块
    assert json.loads(checkpoint_path.read_text(encoding="utf-8"))["failed_blocks"] == []


async def test_translate_splits_block_when_output_truncated(tmp_path: Path, monkeypatch) -> None:
    """撞上模型自身输出上限时立刻拆块，不浪费同尺寸重试。

    管线不自设 max_tokens，截断即意味着撞的是供应商天花板 —— 那是确定性的，
    同样条数重发必然再次截断，所以不该把块重试次数烧在原尺寸上。
    """
    monkeypatch.chdir(tmp_path)
    sizes: list[int] = []

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        block = _prompt_block(user)
        sizes.append(len(block))
        if len(block) > 25:  # 整块写不完，半块才写得下
            raise translate.ChatOutputTruncated("撞上模型输出上限")
        return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])

    out, stats = await translate.translate_events(chat, _events(50), CTX, "chs", file_id=41)

    assert stats.failed_blocks == 0
    assert len(out) == 50 and out[0][2] == "译0" and out[49][2] == "译49"
    assert sizes == [50, 25, 25], "截断后应立刻拆块，而不是原尺寸再试两次"


async def test_translate_split_recurses_within_depth_cap(tmp_path: Path, monkeypatch) -> None:
    """供应商天花板很低时逐层再拆，但调用次数有硬上限。"""
    monkeypatch.chdir(tmp_path)
    sizes: list[int] = []

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        block = _prompt_block(user)
        sizes.append(len(block))
        if len(block) > 13:  # 只有拆两层后才写得下
            raise translate.ChatOutputTruncated("撞上模型输出上限")
        return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])

    out, stats = await translate.translate_events(chat, _events(50), CTX, "chs", file_id=42)

    assert stats.failed_blocks == 0 and len(out) == 50
    # 50 → 25+25 → 各自 12+13，调用次数落在 1+2+4=7 次的封顶内
    assert sizes == [50, 25, 12, 13, 25, 12, 13]
    assert len(sizes) <= 1 + 2 + 4


async def test_translate_gives_up_when_split_cap_exhausted(tmp_path: Path, monkeypatch) -> None:
    """拆到底仍写不完就认输保留原文，不无限拆下去。"""
    monkeypatch.chdir(tmp_path)
    calls = {"n": 0}

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        calls["n"] += 1
        raise translate.ChatOutputTruncated("再怎么拆都写不完")

    with pytest.raises(translate.TranslationAborted) as captured:  # 1/1 失败率触发熔断
        await translate.translate_events(chat, _events(50), CTX, "chs", file_id=43)
    assert calls["n"] <= 1 + 2 + 4, "拆分深度必须有硬上限"
    assert captured.value.failed_block_truncated is True


def test_validate_block_rejects_non_integer_index() -> None:
    """序号写成 null/数组是「结构不对」，要抛 ValueError 走块重试。

    放任 TypeError 逃出去，一次畸形响应就会打死整个任务 —— 而块重试机制
    存在的意义正是兜住模型的畸形输出。
    """
    block = [(0, "hello there my friend"), (1, "second line here ok")]
    for raw in (
        '[{"i": null, "t": "译0"}, {"i": 1, "t": "译1"}]',
        '[{"i": [0], "t": "译0"}, {"i": 1, "t": "译1"}]',
    ):
        with pytest.raises(ValueError, match="不是整数"):
            translate._validate_block(raw, block, "chs")


def test_checkpoint_save_is_atomic(tmp_path: Path, monkeypatch) -> None:
    """写盘中途崩溃不能毁掉已有断点 —— 那正是断点存在的理由。"""
    monkeypatch.chdir(tmp_path)
    checkpoint = translate.Checkpoint(7, "chs", "fp")
    checkpoint.blocks = {0: ["译0"]}
    checkpoint.save()

    real_write_text = Path.write_text

    def crash(self, *args, **kwargs):  # noqa: ANN001, ANN202
        real_write_text(self, *args, **kwargs)  # 临时文件已写出
        raise OSError("磁盘写满")

    monkeypatch.setattr(Path, "write_text", crash)
    checkpoint.blocks[1] = ["译1"]
    with pytest.raises(OSError):
        checkpoint.save()
    monkeypatch.setattr(Path, "write_text", real_write_text)  # 只撤销这一项，保留 chdir

    reloaded = translate.Checkpoint(7, "chs", "fp")
    reloaded.load()
    assert reloaded.blocks == {0: ["译0"]}, "半截写入不能污染已落盘的断点"


async def test_compress_overruns_keeps_glossary(tmp_path: Path, monkeypatch) -> None:
    """二次压缩是对译文的改写，丢了术语表会让人名地名在这批行上跑偏。"""
    monkeypatch.chdir(tmp_path)
    systems: list[str] = []

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        systems.append(system)
        return '{"items": []}'

    events = [(0, 1000, "这一句明显读不完必须压缩改写才行的超长译文")]
    await translate.compress_overruns(
        chat, events, [0], CTX, "chs", None, glossary={"John": "约翰"}
    )

    assert systems and "John→约翰" in systems[0]


async def test_translate_untranslated_block_detected(tmp_path: Path, monkeypatch) -> None:
    """漏翻检测：整块返回英文原文 → 校验不过 → 重试耗尽保留原文计失败。"""
    monkeypatch.chdir(tmp_path)

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        block = _prompt_block(user)
        return json.dumps(
            [{"i": e["i"], "t": "This line was not translated at all"} for e in block]
        )

    events = _events(40)
    with pytest.raises(translate.TranslationAborted):  # 1/1 失败率触发熔断
        await translate.translate_events(chat, events, CTX, "chs", file_id=4)


async def test_translate_uses_bounded_concurrency_and_reports_progress(
    tmp_path: Path, monkeypatch
) -> None:
    """冷启动从慢启动窗口起步并平滑爬升至上限 8 路，进度同时报告活动块和对白完成数。"""
    monkeypatch.chdir(tmp_path)
    active = 0
    peak = 0
    snapshots: list[translate.TranslationProgress] = []

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        nonlocal active, peak
        if "找出其中反复出现的人名" in user:
            return "[]"
        block = _prompt_block(user)
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])

    events = _events(800)  # 16 块，足以验证慢启动（2 起步）并爬升至满速 8 路
    out, stats = await translate.translate_events(
        chat,
        events,
        CTX,
        "chs",
        file_id=31,
        progress=snapshots.append,
    )

    first_active = next(snapshot for snapshot in snapshots if snapshot.active_blocks)
    assert len(first_active.active_blocks) == translate.TRANSLATION_INITIAL_CONCURRENCY == 2
    assert peak == translate.TRANSLATION_CONCURRENCY == 8
    assert any(len(snapshot.active_blocks) == 8 for snapshot in snapshots)
    assert snapshots[-1].done_blocks == stats.total_blocks == 16
    assert snapshots[-1].done_events == snapshots[-1].total_events == 800
    assert len(out) == 800


async def test_translate_reports_heartbeat_before_first_block_finishes(
    tmp_path: Path, monkeypatch
) -> None:
    """慢模型首批未返回时也持续发布活动快照，避免页面看起来卡死。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(translate, "_PROGRESS_HEARTBEAT_SECONDS", 0.01)
    snapshots: list[translate.TranslationProgress] = []

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        block = _prompt_block(user)
        await asyncio.sleep(0.035)
        return json.dumps([{"i": item["i"], "t": f"译{item['i']}"} for item in block])

    await translate.translate_events(
        chat,
        _events(50),
        CTX,
        "chs",
        file_id=34,
        progress=snapshots.append,
    )

    waiting = [snapshot for snapshot in snapshots if snapshot.done_blocks == 0]
    assert len(waiting) >= 3
    assert all(snapshot.active_blocks == (1,) for snapshot in waiting[1:])


async def test_translate_rate_limit_reduces_concurrency_and_retries(
    tmp_path: Path, monkeypatch
) -> None:
    """429 不应直接废任务：并发减半，退避后重试原块并保留已完成结果。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(translate, "_RATE_LIMIT_MIN_DELAY", 0.01)
    attempts: dict[int, int] = {}
    snapshots: list[translate.TranslationProgress] = []
    messages: list[str] = []

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        block = _prompt_block(user)
        bi = block[0]["i"] // translate.BLOCK_SIZE
        attempts[bi] = attempts.get(bi, 0) + 1
        if bi == 0 and attempts[bi] == 1:
            raise translate.ChatRateLimited(0.01)
        await asyncio.sleep(0.01)
        return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])

    warm_throttle = translate.ProviderThrottle(initial_concurrency=8)
    out, stats = await translate.translate_events(
        chat,
        _events(500),
        CTX,
        "chs",
        file_id=32,
        progress=snapshots.append,
        phase=lambda _phase, message: messages.append(message["message"]),
        throttle=warm_throttle,
    )

    assert len(out) == 500 and stats.failed_blocks == 0
    assert attempts[0] == 2
    assert any(snapshot.concurrency == 4 for snapshot in snapshots)
    assert any("已降至 4 路" in message for message in messages)


def test_provider_throttle_deduplicates_wave_and_adapts_rpm_pacing(monkeypatch) -> None:
    """同一波在途 429 只折半一次；并发降至 1 仍 429 时自动拉开发车间隔并可稳定恢复。"""
    monkeypatch.setattr(translate, "_RATE_LIMIT_MIN_DELAY", 0.01)
    monkeypatch.setattr(translate, "_PACING_MIN_INTERVAL", 2.0)
    monkeypatch.setattr(translate, "_CONCURRENCY_RECOVERY_SUCCESSES", 4)
    throttle = translate.ProviderThrottle(initial_concurrency=8)

    epoch1 = throttle.reserve_dispatch(now=10.0)
    # 同一波次 3 个在途请求连续回 429：只折半一次（8 → 4），不会连砍到 1
    throttle.on_rate_limit(epoch1, retry_after=1.0, attempt=1, now=10.1)
    throttle.on_rate_limit(epoch1, retry_after=1.0, attempt=1, now=10.2)
    throttle.on_rate_limit(epoch1, retry_after=1.0, attempt=1, now=10.3)
    assert throttle.concurrency == 4
    assert throttle.ssthresh == 4
    assert throttle.min_interval == 0.0

    # 新波次再撞 429：4 → 2 → 1
    epoch2 = throttle.reserve_dispatch(now=12.0)
    throttle.on_rate_limit(epoch2, retry_after=1.0, attempt=1, now=12.1)
    assert throttle.concurrency == 2
    epoch3 = throttle.reserve_dispatch(now=14.0)
    throttle.on_rate_limit(epoch3, retry_after=1.0, attempt=1, now=14.1)
    assert throttle.concurrency == 1
    assert throttle.min_interval == 0.0

    # 并发已是 1 仍遇到新一轮 429（典型 RPM 限流）：切入 pacing 间隔
    epoch4 = throttle.reserve_dispatch(now=16.0)
    throttle.on_rate_limit(epoch4, retry_after=None, attempt=1, now=16.1)
    assert throttle.concurrency == 1
    assert throttle.min_interval == 2.0

    epoch5 = throttle.reserve_dispatch(now=20.0)
    throttle.on_rate_limit(epoch5, retry_after=None, attempt=2, now=20.1)
    assert throttle.min_interval == 4.0

    # 连续稳定完成后先衰减 pacing，再归零，最后才试探提升并发
    for i in range(4):
        assert throttle.on_success(now=30.0 + i) is False
    assert throttle.min_interval == 3.0
    for i in range(8):
        assert throttle.on_success(now=40.0 + i) is False
    assert throttle.min_interval == 1.69
    for i in range(4):
        assert throttle.on_success(now=50.0 + i) is False
    assert throttle.min_interval == 0.0
    assert throttle.concurrency == 1
    # min_interval 归零后，再连续稳定 4 次恢复并发至 2
    grew = [throttle.on_success(now=60.0 + i) for i in range(4)]
    assert grew == [False, False, False, True]
    assert throttle.concurrency == 2


async def test_translate_shares_learned_throttle_across_episodes(
    tmp_path: Path, monkeypatch
) -> None:
    """跨集记忆：第 1 集探出端点只能单路稳速后，第 2 集直接沿用稳态不再冷启动冲击。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(translate, "_RATE_LIMIT_MIN_DELAY", 0.005)
    monkeypatch.setattr(translate, "_PACING_MIN_INTERVAL", 0.015)
    monkeypatch.setattr(translate, "_CONCURRENCY_RECOVERY_SUCCESSES", 20)

    in_flight = 0
    ep2_peak = 0
    ep2_rate_limits = 0
    current_episode = 1
    shared = translate.ProviderThrottle()

    async def strict_chat(system: str, user: str, _call: translate.ChatCall) -> str:
        nonlocal in_flight, ep2_peak, ep2_rate_limits
        if "找出其中反复出现的人名" in user:
            return "[]"
        in_flight += 1
        try:
            if current_episode == 2:
                ep2_peak = max(ep2_peak, in_flight)
            if in_flight > 1:
                if current_episode == 2:
                    ep2_rate_limits += 1
                raise translate.ChatRateLimited(0.005)
            await asyncio.sleep(0.005)
            block = _prompt_block(user)
            return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])
        finally:
            in_flight -= 1

    out1, stats1 = await translate.translate_events(
        strict_chat, _events(200), CTX, "chs", file_id=501, throttle=shared
    )
    assert len(out1) == 200 and stats1.failed_blocks == 0
    assert shared.concurrency == 1

    current_episode = 2
    out2, stats2 = await translate.translate_events(
        strict_chat, _events(200), CTX, "chs", file_id=502, throttle=shared
    )
    assert len(out2) == 200 and stats2.failed_blocks == 0
    assert ep2_peak == 1, "第 2 集应继承第 1 集学到的单并发上限，不再重新爆发"
    assert ep2_rate_limits == 0


async def test_translate_glossary_retries_rate_limit_instead_of_dropping(
    tmp_path: Path, monkeypatch
) -> None:
    """术语表抽取遇瞬时 429 应走节流器退避重试，而不是静默丢弃术语表。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(translate, "_RATE_LIMIT_MIN_DELAY", 0.005)
    glossary_calls = 0

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        nonlocal glossary_calls
        if "找出其中反复出现的人名" in user:
            glossary_calls += 1
            if glossary_calls <= 2:
                raise translate.ChatRateLimited(0.005)
            return json.dumps({"items": [{"src": "Neo", "dst": "尼奥"}]})
        block = _prompt_block(user)
        return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])

    throttle = translate.ProviderThrottle()
    out, stats = await translate.translate_events(
        chat, _events(50), CTX, "chs", file_id=503, throttle=throttle
    )
    assert glossary_calls == 3
    assert stats.glossary == {"Neo": "尼奥"}
    assert throttle.concurrency == 1
    assert len(out) == 50


async def test_translate_sustained_rate_limit_raises_retryable_and_saves_checkpoint(
    tmp_path: Path, monkeypatch
) -> None:
    """持续限流超出块内退避上限时抛 TranslationRateLimited（供任务级重试），且已完成块已落断点。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(translate, "_RATE_LIMIT_MIN_DELAY", 0.001)
    monkeypatch.setattr(translate, "_RATE_LIMIT_MAX_DELAY", 0.002)
    monkeypatch.setattr(translate, "_RATE_LIMIT_MAX_RETRIES", 2)

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        if "找出其中反复出现的人名" in user:
            return "[]"
        block = _prompt_block(user)
        if block[0]["i"] == 0:
            return json.dumps([{"i": e["i"], "t": f"译{e['i']}"} for e in block])
        raise translate.ChatRateLimited(0.001)

    with pytest.raises(translate.TranslationRateLimited):
        await translate.translate_events(chat, _events(100), CTX, "chs", file_id=504)

    checkpoint = json.loads(
        next((tmp_path / "data").rglob("*.checkpoint.json")).read_text(encoding="utf-8")
    )
    assert list(checkpoint["blocks"].keys()) == ["0"]


async def test_provider_translation_slot_serializes_same_provider_and_allows_others() -> None:
    """同供应商翻译阶段单飞并通知等待回调；不同供应商互不阻塞；取消可立即退出等待。"""
    translate.reset_provider_throttles()
    try:
        entered_a1 = asyncio.Event()
        release_a1 = asyncio.Event()
        waited: list[str] = []
        order: list[str] = []

        async def worker_a1() -> None:
            async with translate.provider_translation_slot("id:1"):
                order.append("a1-start")
                entered_a1.set()
                await release_a1.wait()
                order.append("a1-end")

        async def worker_a2() -> None:
            await entered_a1.wait()
            async with translate.provider_translation_slot(
                "id:1", on_wait=lambda: waited.append("a2")
            ):
                order.append("a2-start")

        async def worker_b1() -> None:
            await entered_a1.wait()
            async with translate.provider_translation_slot("id:2"):
                order.append("b1-start")

        async def worker_a3_cancel() -> None:
            await entered_a1.wait()
            async with translate.provider_translation_slot(
                "id:1", on_wait=lambda: waited.append("a3")
            ):
                order.append("a3-never")

        t_a1 = asyncio.create_task(worker_a1())
        t_a2 = asyncio.create_task(worker_a2())
        t_b1 = asyncio.create_task(worker_b1())
        t_a3 = asyncio.create_task(worker_a3_cancel())

        await asyncio.wait_for(t_b1, timeout=1.0)
        assert "b1-start" in order and "a2-start" not in order
        assert "a2" in waited and "a3" in waited

        t_a3.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t_a3

        release_a1.set()
        await asyncio.gather(t_a1, t_a2)
        assert order.index("a1-end") < order.index("a2-start")
        assert "a3-never" not in order
    finally:
        translate.reset_provider_throttles()


async def test_subtitle_job_handler_maps_sustained_rate_limit_to_progressive_retry(
    monkeypatch,
) -> None:
    """持续限流不再直接转 JobFailed，而是按 attempt 渐进退避并推进供应商冷却窗口。"""
    from movieclaw_api.services import jobs

    translate.reset_provider_throttles()
    try:
        class Context:
            def __init__(self, attempt: int) -> None:
                self.attempt = attempt

            async def update_progress(self, **_kwargs):  # noqa: ANN003
                return None

            async def cancel_requested(self) -> bool:
                return False

        async def rate_limited(_file_id, _target, state, **_kwargs):  # noqa: ANN001, ANN003
            state.provider_key = "id:99"
            raise translate.TranslationRateLimited(retry_after=10.0)

        monkeypatch.setattr(tasks, "_run", rate_limited)
        expected_delays = [(1, 60), (2, 120), (3, 240)]
        for attempt, expected in expected_delays:
            with pytest.raises(jobs.JobRetry) as caught:
                await tasks._run_generation_job(Context(attempt), {"file_id": 101})
            assert caught.value.code == "SUBTITLE_MODEL_RATE_LIMITED"
            assert caught.value.delay_seconds == expected
            assert translate.get_provider_throttle("id:99").wait_seconds() > expected - 5
    finally:
        translate.reset_provider_throttles()


# ---------------------------------------------------------------------------
# L1 同步度（§5.2：能量 VAD + 事件命中率;人造错位样本）
# ---------------------------------------------------------------------------


def _speechy_pcm(intervals_ms: list[tuple[int, int]], total_ms: int) -> np.ndarray:
    """人造音频：语音段为响亮噪声,其余近静音。"""
    rng = np.random.default_rng(seed=7)
    pcm = rng.normal(0, 0.002, int(sync.SAMPLE_RATE * total_ms / 1000)).astype(np.float32)
    for s, e in intervals_ms:
        a, b = int(s / 1000 * sync.SAMPLE_RATE), int(e / 1000 * sync.SAMPLE_RATE)
        pcm[a:b] = rng.normal(0, 0.3, b - a).astype(np.float32)
    return pcm


def test_sync_hit_rate_aligned_vs_shifted() -> None:
    # 稀疏语音（每 10 秒说 2 秒）：错位后事件才会真正落进静音带
    speech_at = [(1000 + i * 10_000, 3000 + i * 10_000) for i in range(6)]  # 60 秒窗
    pcm = _speechy_pcm(speech_at, 60_000)
    speech = sync.speech_intervals(pcm)

    aligned = sync.event_hit_rate(speech, [(s, e) for s, e in speech_at])
    assert aligned is not None and aligned > 0.9
    # 人造 +4 秒错位（落进静音带）:命中率显著下降（§10 验收:人造偏移样本低于阈值）
    shifted = sync.event_hit_rate(speech, [(s + 4000, e + 4000) for s, e in speech_at[:-1]])
    assert shifted is not None and shifted < sync.SYNC_THRESHOLD


def test_sync_returns_none_when_undetectable() -> None:
    assert sync.event_hit_rate([], []) is None


def test_sync_uses_worst_sampled_window() -> None:
    assert sync.aggregate_sync_scores([0.91, 0.58, 0.87]) == 0.58
    assert sync.aggregate_sync_scores([]) is None


def test_silero_current_onnx_signature_is_supported(monkeypatch) -> None:
    """The ASR release's x/h/c model must not fall back to energy VAD."""

    class Session:
        def get_inputs(self):
            return [SimpleNamespace(name=name) for name in ("x", "h", "c")]

        def run(self, _outputs, inputs):  # noqa: ANN001
            assert set(inputs) == {"x", "h", "c"}
            return [
                np.asarray([[0.9]], dtype=np.float32),
                inputs["h"],
                inputs["c"],
            ]

    monkeypatch.setattr(sync, "_silero_session", lambda: Session())
    mask = sync._speech_mask_silero(np.zeros(sync.SAMPLE_RATE // 2, dtype=np.float32))
    assert mask is not None and mask.all()


def test_silero_legacy_signature_prepends_context(monkeypatch) -> None:
    """input/state/sr 版本按官方包装器给每帧前置上一帧末尾 64 个采样。"""
    seen = []

    class Session:
        def get_inputs(self):
            return [SimpleNamespace(name=name) for name in ("input", "state", "sr")]

        def run(self, _outputs, inputs):  # noqa: ANN001
            seen.append(inputs["input"].copy())
            return [np.asarray([[0.9]], dtype=np.float32), inputs["state"]]

    monkeypatch.setattr(sync, "_silero_session", lambda: Session())
    pcm = np.arange(512 * 3, dtype=np.float32)
    mask = sync._speech_mask_silero(pcm)
    assert mask is not None and mask.all()
    assert [x.shape for x in seen] == [(1, 576)] * 3
    assert not seen[0][0, :64].any()  # 首帧上下文为零
    assert (seen[1][0, :64] == pcm[448:512]).all()  # 之后是上一帧的尾巴


async def test_sample_sync_score_degrades_without_ffmpeg(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(sync, "_ffmpeg", lambda: None)
    score = await sync.sample_sync_score(tmp_path / "x.mkv", _events(100), 6000)
    assert score is None  # 无法检测=未知,不误判为不同步


async def test_sample_sync_score_ignores_silent_credit_window(monkeypatch, tmp_path) -> None:
    """Opening-card events must not turn a dialogue-free window into a failure."""
    monkeypatch.setattr(sync, "_ffmpeg", lambda: "/usr/bin/ffmpeg")

    async def fake_extract(*_args, **_kwargs):  # noqa: ANN002, ANN003
        return np.zeros(sync.SAMPLE_RATE * 120, dtype=np.float32)

    monkeypatch.setattr(sync, "extract_pcm", fake_extract)
    monkeypatch.setattr(sync, "speech_intervals", lambda _pcm: [])
    events = [(i * 1000, i * 1000 + 500, "title") for i in range(100)]

    assert await sync.sample_sync_score(tmp_path / "x.mkv", events, 6000) is None


def _fake_windows(monkeypatch, speech: list[tuple[int, int]]) -> None:
    """抽样窗的音频按全片语音表伪造：每窗返回窗内语音（窗内相对时间）。"""
    monkeypatch.setattr(sync, "_ffmpeg", lambda: "/usr/bin/ffmpeg")

    async def fake_extract(_path, start, duration, _audio=0):  # noqa: ANN001
        return np.asarray([start, duration], dtype=np.float64)

    def fake_speech(pcm):  # noqa: ANN001
        start, end = int(pcm[0] * 1000), int((pcm[0] + pcm[1]) * 1000)
        return [
            (max(s, start) - start, min(e, end) - start)
            for s, e in speech
            if s < end and e > start
        ]

    monkeypatch.setattr(sync, "extract_pcm", fake_extract)
    monkeypatch.setattr(sync, "speech_intervals", fake_speech)


def _dialogue_track(runtime_ms: int, first_ms: int = 0) -> list[tuple[int, int]]:
    rng = np.random.default_rng(11)
    out, t = [], first_ms
    while t < runtime_ms - 5000:
        d = int(rng.integers(1200, 3000))
        out.append((t, t + d))
        t += d + int(rng.integers(2500, 4000))
    return out


async def test_sample_sync_score_ignores_opening_cards_beside_dialogue(
    monkeypatch, tmp_path
) -> None:
    """评审复现：2 小时片，片头窗前段是片头字卡（无人声）、后段有对白，对白全对齐。

    字卡离语音很远，不算“错位的台词”；旧逻辑（字卡算 miss + 取最差窗）会把
    这条对齐的字幕判成不同步。
    """
    runtime = 7200
    speech = _dialogue_track(runtime * 1000, first_ms=120_000)
    cards = [(t, t + 3500, "CARD") for t in range(62_000, 112_000, 6_000)]
    _fake_windows(monkeypatch, speech)
    events = sorted(cards + [(s, e, "line") for s, e in speech])

    score = await sync.sample_sync_score(tmp_path / "x.mkv", events, runtime)

    assert score == 1.0


async def test_sample_sync_score_still_flags_shifted_dialogue(monkeypatch, tmp_path) -> None:
    """离语音 5 秒内的错位台词照样计 miss：过滤只去掉字卡，不掩盖错位。"""
    runtime = 7200
    speech = [(t, t + 2000) for t in range(60_000, runtime * 1000 - 10_000, 5000)]
    _fake_windows(monkeypatch, speech)
    shifted = [(s + 2500, e + 2500, "line") for s, e in speech]  # 恰好落在对白间隙

    assert await sync.sample_sync_score(tmp_path / "x.mkv", shifted, runtime) == 0.0


def test_sync_audio_skips_undecodable_first_track() -> None:
    """NAS 醉梦 E01 台账音轨：第一轨 Audio Vivid 探测不出 codec，抽样改用第二轨 EAC3。"""
    zui_meng = [
        {"codec": None, "channels": 10, "language": "chi", "default": False},
        {"codec": "eac3", "channels": 6, "language": "chi", "default": False},
        {"codec": "eac3", "channels": 2, "language": "chi", "default": False},
        {"codec": "aac", "channels": 2, "language": "chi", "default": True},
    ]
    assert sync.audio_index(zui_meng) == 1
    assert sync.audio_index(zui_meng[1:]) == 0
    assert sync.audio_index(None) == 0
    # 换不了（别的语言、都解不了）维持第一条
    assert sync.audio_index([zui_meng[0], {**zui_meng[1], "language": "eng"}]) == 0
    assert sync.audio_index([zui_meng[0], {**zui_meng[1], "codec": None}]) == 0


async def test_extract_pcm_reads_requested_track(tmp_path: Path) -> None:
    """真 ffmpeg：第一轨静音、第二轨正弦波，按序号抽到的是第二轨。"""
    if sync._ffmpeg() is None:
        pytest.skip("需要 ffmpeg")
    media = tmp_path / "two-tracks.mkv"
    proc = await asyncio.create_subprocess_exec(
        sync._ffmpeg(), "-v", "error",
        "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000",
        "-t", "3", "-map", "0:a", "-map", "1:a", "-c:a", "pcm_s16le", str(media),
    )  # fmt: skip
    assert await proc.wait() == 0
    silent = await sync.extract_pcm(media, 0, 2)
    tone = await sync.extract_pcm(media, 0, 2, 1)
    assert silent is not None and tone is not None
    assert np.abs(silent).max() < 0.01 < np.abs(tone).max()


# ---------------------------------------------------------------------------
# 加载层与分层守护
# ---------------------------------------------------------------------------


def test_parse_events_and_sdh_strip(tmp_path: Path) -> None:
    srt = (
        "1\n00:00:01,000 --> 00:00:02,000\n[door slams] Hello\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\n[music]\n"
    )
    events = extract.parse_events(srt, "test")
    assert len(events) == 2
    cleaned = extract.strip_sdh_markers(events)
    assert cleaned == [(1000, 2000, "Hello")]  # 纯音效行整条剔除


def test_gbk_external_sidecar_decoded(tmp_path: Path) -> None:
    sub = tmp_path / "Movie.chs.srt"
    sub.write_bytes("1\n00:00:01,000 --> 00:00:02,000\n中文字幕\n".encode("gbk"))
    text = extract._decode_text(sub.read_bytes(), str(sub))
    assert "中文字幕" in text


def test_subtitle_gen_never_imports_playback_layers() -> None:
    import ast

    pkg = Path(__file__).resolve().parents[2] / "src/movieclaw_api/services/subtitle_gen"
    for py in pkg.rglob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not name.startswith(("movieclaw_jellyfin", "movieclaw_playback")), (
                    f"生产端文件 {py.name} import 了播放层 {name}"
                    "（subtitle-ai-translate.md §7 分层守护）"
                )


# ---------------------------------------------------------------------------
# L2 全局校准（§5.2：已知偏移/加速可被恢复）
# ---------------------------------------------------------------------------


def _talk_pattern(n: int = 120, period_ms: int = 9000, dur_ms: int = 2200):
    """不均匀的说话模式（带抖动,避免周期性自相关歧义）。"""
    rng = np.random.default_rng(3)
    out = []
    t = 1000
    for _ in range(n):
        out.append((t, t + dur_ms + int(rng.integers(-500, 500))))
        t += period_ms + int(rng.integers(-2500, 2500))
    return out


def test_calibration_recovers_pure_offset() -> None:
    reference = _talk_pattern()
    shifted = [(s - 3000, e - 3000) for s, e in reference]  # 字幕早了 3 秒
    cal = sync.estimate_calibration(reference, shifted)
    assert cal is not None
    assert cal.scale == 1.0
    assert abs(cal.offset_ms - 3000) <= 50  # 栅格粒度内
    assert cal.score > 0.5


def test_calibration_recovers_pal_speedup() -> None:
    reference = _talk_pattern()
    a, b = 25 / 23.976, -2000
    # 参考 t' = a*s + b → 字幕 s = (t' - b)/a
    subtitle = [(int((s - b) / a), int((e - b) / a)) for s, e in reference]
    cal = sync.estimate_calibration(reference, subtitle)
    assert cal is not None
    assert abs(cal.scale - a) < 1e-6  # 假设集里选中了 25/23.976
    assert abs(cal.offset_ms - b) <= 60


def test_calibration_short_clip_recovers_negative_offset() -> None:
    """FFT 短于固定搜索窗时，负位移不能被环形索引误映射成巨大正值。"""
    reference = []
    t = 500
    for i in range(25):
        gap = 900 + (i * 137) % 800
        duration = 200 + (i * 97) % 600
        reference.append((t, t + duration))
        t += gap
    subtitle = [(s + 3000, e + 3000) for s, e in reference]

    cal = sync.estimate_calibration(reference, subtitle)

    assert cal is not None
    assert cal.scale == 1.0
    assert abs(cal.offset_ms + 3000) <= 50


def test_calibration_apply_roundtrip() -> None:
    cal = sync.Calibration(scale=1.0, offset_ms=-1500, score=1.0)
    events = [(2000, 3000, "a"), (500, 900, "b")]
    out = sync.apply_calibration(events, cal)
    assert out[0] == (500, 1500, "a")
    assert out[1] == (0, 0, "b")  # 负值截 0,end 不早于 start


def test_calibration_none_on_empty() -> None:
    assert sync.estimate_calibration([], [(0, 1000)]) is None


def _sampled_reference(runtime: int, speech: list[tuple[int, int]]):
    """按生成任务的 6 窗抽样，把全片语音裁成校准参考 + 覆盖区间。"""
    coverage = [
        (int(start * 1000), int((start + duration) * 1000))
        for start, duration in tasks._calibration_windows(runtime)
    ]
    reference = [
        (max(s, a), min(e, b)) for s, e in speech for a, b in coverage if s < b and e > a
    ]
    return reference, coverage


@pytest.mark.parametrize("runtime", [3600, 5400, 7200])
def test_calibration_confidence_is_normalized_to_sampled_windows(runtime: int) -> None:
    """全长字幕 + 只在 6 个抽样窗里有的音频参考：完全吻合的偏移置信度接近 1。

    按带搜索余量的字幕能量归一时，这里封顶约 0.58，且随片长下降。
    """
    speech = _dialogue_track(runtime * 1000, first_ms=30_000)
    reference, coverage = _sampled_reference(runtime, speech)
    subtitle = [(s - 4000, e - 4000) for s, e in speech]  # 全片字幕整体早 4 秒

    calibration = sync.estimate_calibration(reference, subtitle, coverage=coverage)

    assert calibration is not None
    assert calibration.offset_ms == 4000
    assert calibration.score > 0.95


def test_calibration_unrelated_subtitle_stays_low_confidence() -> None:
    runtime = 5400
    reference, coverage = _sampled_reference(runtime, _dialogue_track(runtime * 1000))
    rng = np.random.default_rng(5)
    unrelated, t = [], 0
    while t < runtime * 1000:
        d = int(rng.integers(800, 4000))
        unrelated.append((t, t + d))
        t += d + int(rng.integers(300, 7000))

    calibration = sync.estimate_calibration(reference, unrelated, coverage=coverage)

    assert calibration is not None and calibration.score < 0.5


async def test_generation_applies_real_global_calibration(monkeypatch) -> None:
    """不 mock 估计：整体偏移的全长字幕被校准，事件回到语音上。"""
    row = _file([], [])  # 6000 秒
    speech = _dialogue_track(6_000_000, first_ms=30_000)
    reference, _coverage = _sampled_reference(6000, speech)

    async def fake_reference(_row, _events):  # noqa: ANN001
        return reference

    monkeypatch.setattr(tasks, "_audio_reference_intervals", fake_reference)
    events = [(s + 3000, e + 3000, "line") for s, e in speech]

    result = await tasks._try_auto_calibrate_events(row, events)

    assert result is not None
    corrected, calibration = result
    assert calibration.offset_ms == -3000 and calibration.score > 0.9
    assert [(s, e) for s, e, _ in corrected[:3]] == speech[:3]


async def test_generation_refuses_segmented_drift(monkeypatch) -> None:
    """剪辑版差异：前后两段偏移不同。全局分数可能过线，但各窗残余不一致，不套用。"""
    row = _file([], [])
    speech = _dialogue_track(6_000_000, first_ms=30_000)
    reference, coverage = _sampled_reference(6000, speech)

    async def fake_reference(_row, _events):  # noqa: ANN001
        return reference

    monkeypatch.setattr(tasks, "_audio_reference_intervals", fake_reference)
    # 前 2/3 早 4 秒，后 1/3 早 12 秒：全局峰落在多数段上
    events = [
        (s - (4000 if s < 4_000_000 else 12000), e - (4000 if s < 4_000_000 else 12000), "l")
        for s, e in speech
    ]
    global_fit = sync.estimate_calibration(
        reference, [(s, e) for s, e, _ in events], coverage=coverage
    )
    assert global_fit is not None and global_fit.score >= tasks._AUTO_CALIBRATE_MIN_SCORE

    assert await tasks._try_auto_calibrate_events(row, events) is None


async def test_audio_reference_intervals_are_integer_ms(monkeypatch) -> None:
    """长片 6 窗起点是浮点秒；参考区间必须是整数毫秒，否则栅格化 TypeError。"""
    row = _file([], [])  # 6000 秒 > 6×120 秒，走均布 6 窗

    async def fake_extract(*_args, **_kwargs):  # noqa: ANN002, ANN003
        return np.zeros(10, dtype=np.float32)

    monkeypatch.setattr(sync, "extract_pcm", fake_extract)
    monkeypatch.setattr(sync, "speech_intervals", lambda _pcm: [(1000, 2500), (4000, 6000)])

    reference = await tasks._audio_reference_intervals(row, _events(100))

    assert reference and all(isinstance(v, int) for pair in reference for v in pair)
    assert sync.estimate_calibration(reference, reference) is not None


async def test_manual_calibration_subtitle_reference_is_not_masked(monkeypatch) -> None:
    """无音频时退字幕对字幕：参考覆盖全片，不能套音频抽样窗的掩码。"""
    row = _file([], [{"filename": "Movie.eng.srt", "format": "srt", "language": "eng"}])
    seen = {}

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_events(_row, _cand, **_kwargs):  # noqa: ANN001, ANN003
        return _events(60)

    async def no_audio(_row, _events):  # noqa: ANN001
        return None

    async def subtitle_reference(_row, _name):  # noqa: ANN001
        return [(0, 1000), (5000, 6000)], {"message": "内封字幕"}

    def fake_estimate(_reference, _subtitle, coverage=None):  # noqa: ANN001
        seen["coverage"] = coverage
        return None

    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(extract, "load_candidate_events", fake_events)
    monkeypatch.setattr(tasks, "_audio_reference_intervals", no_audio)
    monkeypatch.setattr(tasks, "_subtitle_reference_intervals", subtitle_reference)
    monkeypatch.setattr(sync, "estimate_calibration", fake_estimate)

    result = await tasks.calibrate_external_subtitle(None, 1, "Movie.eng.srt")

    assert not result.ok
    assert seen == {"coverage": None}


async def test_generation_auto_calibrates_only_confident_global_offset(monkeypatch) -> None:
    row = _file([], [])
    events = [(1000, 2000, "a"), (5000, 6000, "b")]

    async def fake_reference(_row, _events):  # noqa: ANN001
        return [(4000, 5000), (8000, 9000)]

    monkeypatch.setattr(tasks, "_audio_reference_intervals", fake_reference)
    monkeypatch.setattr(
        sync,
        "estimate_calibration",
        lambda _reference, _subtitle, **_kwargs: sync.Calibration(1.0, 3000, 0.8),
    )

    result = await tasks._try_auto_calibrate_events(row, events)

    assert result is not None
    corrected, calibration = result
    assert calibration.offset_ms == 3000
    assert corrected == [(4000, 5000, "a"), (8000, 9000, "b")]


async def test_generation_does_not_apply_low_confidence_calibration(monkeypatch) -> None:
    row = _file([], [])
    events = [(1000, 2000, "a")]

    async def fake_reference(_row, _events):  # noqa: ANN001
        return [(4000, 5000)]

    monkeypatch.setattr(tasks, "_audio_reference_intervals", fake_reference)
    monkeypatch.setattr(
        sync,
        "estimate_calibration",
        lambda _reference, _subtitle, **_kwargs: sync.Calibration(1.0, 3000, 0.49),
    )

    assert await tasks._try_auto_calibrate_events(row, events) is None


# ---------------------------------------------------------------------------
# G2 自动生成护栏（额度/幂等判定）
# ---------------------------------------------------------------------------


def test_auto_quota_and_skip_logic() -> None:
    from movieclaw_api.services.subtitle_gen import auto

    auto._quota_day = None
    auto._quota_used = 0
    assert auto._quota_take(2) and auto._quota_take(2)
    assert not auto._quota_take(2)  # 第三次熔断

    row = _file(
        [{"codec": "subrip", "language": "eng"}],
        [{"filename": "Movie.chs.ai.srt", "format": "srt", "language": "chi"}],
    )
    assert auto._has_target_subtitle(row, "chi")  # 已有中文（AI 产物）→ 跳过
    assert auto._has_reference(row, "chs")
    bare = _file([{"codec": "hdmv_pgs_subtitle", "language": "eng"}], [])
    assert not auto._has_target_subtitle(bare, "chi")
    assert not auto._has_reference(bare, "chs")  # 只有图形轨 → 无参考


async def test_auto_queue_claims_library_before_task_runs(monkeypatch) -> None:
    """同一轮事件循环连续触发两次扫描收尾，也只能创建一个自动批次。"""
    from movieclaw_api.services.subtitle_gen import auto

    running_libraries: set[int] = set()
    monkeypatch.setattr(auto, "_running_libraries", running_libraries)
    release = asyncio.Event()
    calls = 0

    async def fake_batch(library_id: int) -> None:
        nonlocal calls
        calls += 1
        try:
            await release.wait()
        finally:
            running_libraries.discard(library_id)

    monkeypatch.setattr(auto, "_run_batch", fake_batch)
    auto.queue_after_scan(7)
    auto.queue_after_scan(7)
    await asyncio.sleep(0)
    assert calls == 1
    assert running_libraries == {7}

    release.set()
    await asyncio.sleep(0)
    assert running_libraries == set()


def test_manual_generation_is_not_bound_to_http_background_tasks() -> None:
    """防回归：分钟级执行体不能再次挂回 Starlette 响应生命周期。"""
    from movieclaw_api.api.routes.subtitle_gen import gen_start

    assert "background_tasks" not in inspect.signature(gen_start).parameters


# ---------------------------------------------------------------------------
# 自查改进项（终检轮）：抽取缓存 / 语言 token 校验 / 校准文件名防护
# ---------------------------------------------------------------------------


def _embedded_file(video: Path) -> LibraryFile:
    row = _file([{"codec": "subrip", "language": "eng"}], [])
    row.id = 77
    row.file_path = str(video)
    return row


_EMBEDDED_CANDIDATE = source.SourceCandidate(
    kind="embedded", key="0", language="eng", forced=False, sdh=False, format="subrip"
)


async def test_embedded_source_reuses_the_playback_cache(tmp_path: Path, monkeypatch) -> None:
    """播放器抽过的那条轨，AI 字幕生成直接拿来用——不再把大文件通读第二遍。

    这是 issue #432 的第三条：两边各有一套缓存目录，同一个 16 GB 的 MKV 被
    播放路径和预检各读了一次。现在共用 ``media_extract`` 的产物。
    """
    import os

    from movieclaw_api.services import media_extract

    video = tmp_path / "Movie.mkv"
    video.write_bytes(b"fake")
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(media_extract, "cache_dir", lambda: cache)
    # 播放器抽取产物的命名与位置（file_id.s<轨号>.<格式>）
    product = cache / "77.s0.srt"
    product.write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n\n", encoding="utf-8")
    os.utime(product, ns=(video.stat().st_mtime_ns + 10**9,) * 2)

    def never(*_args, **_kwargs):  # pragma: no cover - 命中缓存就不该起进程
        raise AssertionError("命中缓存却又起了一次 ffmpeg")

    monkeypatch.setattr(media_extract.subprocess, "Popen", never)
    monkeypatch.setattr(media_extract.asyncio, "create_subprocess_exec", never)

    events = await extract.load_candidate_events(_embedded_file(video), _EMBEDDED_CANDIDATE)
    assert [text for _s, _e, text in events] == ["你好"]


#: ffmpeg 抽 ASS 时实际写出的头（字段列表必须完整，否则 pysubs2 解不出对白）
_ASS_PRODUCT = """[Script Info]
ScriptType: v4.00+

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, \
BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, \
BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,72,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,\
100,100,0,0,1,2,0,2,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.50,0:00:03.00,Default,,0,0,0,,{\\pos(320,240)}特效字幕\\N第二行
Dialogue: 0,0:00:04.00,0:00:06.00,Default,,0,0,0,,{\\b1}加粗{\\b0}普通
"""


async def test_ass_product_feeds_the_translation_pipeline_directly(
    tmp_path: Path, monkeypatch
) -> None:
    """播放器为 ASS 轨存的是 .ass（保住样式），生成端直接读它取纯文本。

    这是共用产物的关键前提：不必为 AI 翻译再把同一条轨抽成 SRT 通读第二遍。
    pysubs2 的 plaintext 会剥掉 {\\pos}{\\b1} 这类样式标签，翻译链路压成单行、
    预览保留换行。
    """
    import os

    from movieclaw_api.services import media_extract

    video = tmp_path / "Movie.mkv"
    video.write_bytes(b"fake")
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(media_extract, "cache_dir", lambda: cache)
    product = cache / "77.s0.ass"
    product.write_text(_ASS_PRODUCT, encoding="utf-8")
    os.utime(product, ns=(video.stat().st_mtime_ns + 10**9,) * 2)

    row = _file([{"codec": "ass", "language": "eng"}], [])
    row.id = 77
    row.file_path = str(video)
    candidate = source.SourceCandidate(
        kind="embedded", key="0", language="eng", forced=False, sdh=False, format="ass"
    )

    translated = await extract.load_candidate_events(row, candidate)
    assert translated == [(500, 3000, "特效字幕 第二行"), (4000, 6000, "加粗普通")]

    preview_events = await extract.load_candidate_events(
        row, candidate, preserve_linebreaks=True
    )
    assert preview_events[0][2] == "特效字幕\n第二行"


async def test_graphic_product_is_refused_as_reference_text(
    tmp_path: Path, monkeypatch
) -> None:
    """PGS 抽出来的 .sup 是位图，绝不能当参考文本喂给翻译。"""
    import os

    from movieclaw_api.services import media_extract

    video = tmp_path / "Movie.mkv"
    video.write_bytes(b"fake")
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(media_extract, "cache_dir", lambda: cache)
    product = cache / "77.s0.sup"
    product.write_bytes(b"PG" + b"\x00" * 200)
    os.utime(product, ns=(video.stat().st_mtime_ns + 10**9,) * 2)

    row = _file([{"codec": "hdmv_pgs_subtitle", "language": "eng"}], [])
    row.id = 77
    row.file_path = str(video)
    candidate = source.SourceCandidate(
        kind="embedded", key="0", language="eng", forced=False, sdh=False,
        format="hdmv_pgs_subtitle",
    )
    with pytest.raises(extract.SourceLoadError, match="图形字幕"):
        await extract.load_candidate_events(row, candidate)


async def test_uncached_embedded_preview_defers_instead_of_blocking(
    tmp_path: Path, monkeypatch
) -> None:
    """预检不等 ffmpeg：没缓存就转后台抽取并抛 pending（issue #432）。

    同步等下去的代价是 iPhone Safari 约 60 秒掐断连接、对话框显示浏览器原话
    ``Load failed``，而服务端照跑到底——用户看到失败，机器的活一点没省。
    """
    from movieclaw_api.services import media_extract

    video = tmp_path / "Movie.mkv"
    video.write_bytes(b"fake")
    cache = tmp_path / "cache"
    monkeypatch.setattr(media_extract, "cache_dir", lambda: cache)

    scheduled: list[int] = []
    monkeypatch.setattr(
        media_extract,
        "schedule_extraction",
        lambda _file, index: (scheduled.append(index), True)[1],
    )

    with pytest.raises(extract.SourceExtractionPending) as caught:
        await extract.load_candidate_events(
            _embedded_file(video), _EMBEDDED_CANDIDATE, wait=False
        )
    assert scheduled == [0], "没有把抽取转到后台，用户轮询也等不到结果"
    assert caught.value.candidate_key == "embedded:0"

    # wait=True（发起生成、后台任务）仍然等到底：CLI 没有浏览器的 60 秒上限
    async def no_product(_file, _index):
        return None

    monkeypatch.setattr(media_extract, "extract_track_async", no_product)
    monkeypatch.setattr(extract, "ffmpeg_available", lambda: True)
    with pytest.raises(extract.SourceLoadError):
        await extract.load_candidate_events(
            _embedded_file(video), _EMBEDDED_CANDIDATE, wait=True
        )


def _refuse_reading(monkeypatch, cache: Path) -> None:
    """预检/发起路径绝不能读视频：抽取入口一碰就让用例失败。"""
    from movieclaw_api.services import media_extract

    monkeypatch.setattr(media_extract, "cache_dir", lambda: cache)

    def no_schedule(*_args, **_kwargs):  # noqa: ANN002, ANN003
        pytest.fail("预检不该起后台抽取")

    async def no_extract(*_args, **_kwargs):  # noqa: ANN002, ANN003
        pytest.fail("预检/发起不该等 ffmpeg 通读视频")

    monkeypatch.setattr(media_extract, "schedule_extraction", no_schedule)
    monkeypatch.setattr(media_extract, "extract_track_async", no_extract)


async def test_preview_of_unread_embedded_track_never_touches_the_video(
    tmp_path: Path, monkeypatch
) -> None:
    """内封轨没读过时，预检当场给结论：选中它、按片长粗估、说明任务会先读取。

    issue #432 之后预检改成回 pending 让客户端轮询，但 iOS 与网页仍会撞 20 秒
    超时，读取也不在任务体系里（看不到、停不了、重启就丢）。现在预检只读数据库
    与现成产物，读取整个交给生成任务第一步。
    """
    video = tmp_path / "Movie.mkv"
    video.write_bytes(b"x" * (3 * 1024 * 1024))
    row = _embedded_file(video)  # 片长 6000 秒
    _refuse_reading(monkeypatch, tmp_path / "cache")

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "eng"

    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)

    pv = await tasks.preview(None, 77, "chs")  # type: ignore[arg-type]

    assert pv.blocker is None, "还没读过不等于做不了"
    assert pv.chosen is not None and tasks.candidate_key(pv.chosen) == "embedded:0"
    assert pv.event_count == 0
    # 100 分钟 × 每分钟 12 条 × 每条 40 字符 = 48000 字符 → 按每千字符 2600 token
    assert pv.estimated_tokens == 124_800
    assert pv.reference_notice is not None
    assert "3 MB" in pv.reference_notice and "不调用 AI" in pv.reference_notice
    assert pv.output_filename

    bilingual = await tasks.preview(None, 77, "chs", secondary_language="eng")  # type: ignore[arg-type]
    assert bilingual.estimated_tokens == int(124_800 * 1.8)


async def test_enqueue_accepts_unread_embedded_track_without_waiting(
    tmp_path: Path, monkeypatch
) -> None:
    """点「确认生成」的 POST 同样秒回：此前这里要等 ffmpeg 读完整个文件，iOS
    60 秒就超时；入库自动生成也得逐个文件读完才能排下一个。"""
    from movieclaw_api.services import llm_config

    video = tmp_path / "Movie.mkv"
    video.write_bytes(b"fake")
    row = _embedded_file(video)
    _refuse_reading(monkeypatch, tmp_path / "cache")

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "eng"

    async def fake_router(_session):  # noqa: ANN001
        return object()

    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)
    monkeypatch.setattr(llm_config, "acquire_llm_router", fake_router)

    pv, initial = await tasks._prepare_generation(None, 77, "chs")  # type: ignore[arg-type]

    assert pv.reference_notice is not None
    assert pv.selected_source_key == "embedded:0"
    assert "读取内封字幕" in initial.message


async def test_preview_explains_why_the_reference_could_not_be_read(
    tmp_path: Path, monkeypatch
) -> None:
    """读取失败时直接告诉用户原因（如超时），而不是一句笼统的「参考字幕不完整」。"""
    from movieclaw_api.services import media_extract

    video = tmp_path / "Movie.mkv"
    video.write_bytes(b"fake")
    row = _embedded_file(video)
    monkeypatch.setattr(media_extract, "cache_dir", lambda: tmp_path / "cache")
    spec = media_extract._extraction_spec(row, 0)
    assert spec is not None
    media_extract._remember_failure(spec, 0, "读取超时：13 分钟内没读完整个视频")

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "eng"

    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)
    try:
        pv = await tasks.preview(None, 77, "chs")  # type: ignore[arg-type]
    finally:
        media_extract._FAILED_EXTRACTIONS.clear()
        media_extract._FAILURE_REASONS.clear()

    assert pv.reference_notice is None, "失败过就是结论，不是「还没读」"
    assert pv.blocker is not None and pv.blocker.code == "unusable_text"
    assert "读取超时" in pv.blocker.message
    assert "重启 MovieClaw" in pv.blocker.message


async def test_prepare_generation_surfaces_unusable_text_instead_of_pgs_changed(
    tmp_path: Path, monkeypatch
) -> None:
    """#1329：指定不可用文本轨发起生成应返回真实完整度原因，不能误报 PGS 轨道已变化。"""
    from movieclaw_api.services import media_extract

    video = tmp_path / "Show.S06E01.mkv"
    video.write_bytes(b"fake")
    row = LibraryFile(
        id=77,
        library_id=1,
        media_item_id=1,
        file_path=str(video),
        duration_seconds=3600,
        subtitle_streams=[
            {"codec": "subrip", "language": "eng"},
            {"codec": "subrip", "language": "eng"},
        ],
        audio_streams=[{"codec": "eac3", "language": "eng", "channels": 2}],
        external_subtitles=[],
        source="scanned",
    )
    cache = tmp_path / "cache"
    monkeypatch.setattr(media_extract, "cache_dir", lambda: cache)
    placeholder = "1\n00:00:07,793 --> 00:00:08,126\n\u200b\n"
    for idx in (0, 1):
        spec = media_extract._extraction_spec(row, idx)
        assert spec is not None
        spec.out_path.parent.mkdir(parents=True, exist_ok=True)
        spec.out_path.write_text(placeholder, encoding="utf-8")

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "eng"

    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)

    for key, label in (("embedded:0", "内封轨 0"), ("embedded:1", "内封轨 1")):
        with pytest.raises(BadRequestException) as captured:
            await tasks._prepare_generation(
                None,  # type: ignore[arg-type]
                77,
                "chs",
                secondary_language="eng",
                source_candidate_key=key,
            )
        assert captured.value.message_key == "library.subtitlePreflight.incompleteCandidate"
        assert label in captured.value.message
        assert "对白仅 1 条" in captured.value.message

    # 显式确认 PGS 转换但该轨已不再是 PGS 时，仍应返回 pgsChanged。
    with pytest.raises(BadRequestException) as pgs_changed:
        await tasks._prepare_generation(
            None,  # type: ignore[arg-type]
            77,
            "chs",
            secondary_language="eng",
            source_candidate_key="embedded:0",
            convert_pgs=True,
        )
    assert pgs_changed.value.message_key == "errors.subtitles.pgsChanged"


async def test_preview_blocks_unreadable_embedded_track_consistently_with_submit(
    tmp_path: Path, monkeypatch
) -> None:
    """#1341/#1325：本地腾空或不可读时，预检与提交遵循同一读取契约，不选不可读内封也不自动回退。"""
    from movieclaw_api.services import llm_config, media_extract
    from movieclaw_playback import streaming

    video = tmp_path / "Offloaded.mkv"
    video.write_bytes(b"0" * 1024)
    stat = video.stat()
    row = LibraryFile(
        id=88,
        library_id=1,
        media_item_id=1,
        file_path=str(video),
        size_bytes=stat.st_size,
        file_mtime_ns=stat.st_mtime_ns,
        duration_seconds=3600,
        subtitle_streams=[{"codec": "subrip", "language": "eng"}],
        audio_streams=[{"codec": "aac", "language": "eng", "channels": 2}],
        external_subtitles=[],
        local_bytes=True,
        source="scanned",
    )
    cache = tmp_path / "playback-subs"
    monkeypatch.setattr(media_extract, "cache_dir", lambda: cache)

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "eng"

    async def fake_router(_session):  # noqa: ANN001
        return object()

    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)
    monkeypatch.setattr(llm_config, "acquire_llm_router", fake_router)

    # 1) 仍可读对照：本地文件存在时，预检正常选中内封轨并给出读取提示，准备入队也通过
    readable_pv = await tasks.preview(None, 88, "chs")  # type: ignore[arg-type]
    assert readable_pv.blocker is None
    assert readable_pv.chosen is not None
    assert tasks.candidate_key(readable_pv.chosen) == "embedded:0"
    assert readable_pv.reference_notice is not None
    _prep_pv, initial = await tasks._prepare_generation(None, 88, "chs")  # type: ignore[arg-type]
    assert initial.source_candidate_key == "embedded:0"

    # 2) 本地腾空后（原场景，未缓存）：预检不得再返回可提交的 embedded:0，也不得自动切音轨
    video.unlink()
    row.local_bytes = False
    offloaded_pv = await tasks.preview(None, 88, "chs")  # type: ignore[arg-type]
    assert offloaded_pv.chosen is None
    assert offloaded_pv.selected_source_key == "embedded:0"
    assert offloaded_pv.reference_notice is None
    assert offloaded_pv.estimated_tokens == 0
    assert offloaded_pv.blocker is not None
    assert offloaded_pv.blocker.code == "unusable_text"
    assert offloaded_pv.blocker.message_key == "errors.subtitles.referenceUnreadable"
    assert all(c.candidate.kind != "audio" for c in offloaded_pv.candidates)
    with pytest.raises(BadRequestException) as submit_err:
        await tasks._prepare_generation(None, 88, "chs")  # type: ignore[arg-type]
    assert submit_err.value.message_key == "errors.subtitles.referenceUnreadable"

    # 3) 本地腾空后即使命中历史抽轨缓存（云端指纹可命中），提交仍会 400，预检也必须一致阻断
    spec = media_extract._extraction_spec(row, 0)
    assert spec is not None
    spec.out_path.parent.mkdir(parents=True, exist_ok=True)
    srt_lines = "\n".join(
        f"{i + 1}\n00:{(i * 40) // 60:02d}:{(i * 40) % 60:02d},000 --> "
        f"00:{(i * 40 + 2) // 60:02d}:{(i * 40 + 2) % 60:02d},000\nLine {i + 1}\n"
        for i in range(60)
    )
    spec.out_path.write_text(srt_lines, encoding="utf-8")
    streaming.bind_cloud(
        lambda path: path == str(video),
        lambda _path: None,
        lambda path: (stat.st_size, stat.st_mtime_ns) if path == str(video) else None,
    )
    try:
        assert media_extract.cached_track(row, 0) is not None
        cached_pv = await tasks.preview(None, 88, "chs")  # type: ignore[arg-type]
        assert cached_pv.chosen is None
        assert cached_pv.blocker is not None
        assert cached_pv.blocker.message_key == "errors.subtitles.referenceUnreadable"
    finally:
        streaming.bind_cloud(None, None)

    # 4) 同目录有可读外挂字幕：默认仍选内封并阻断（不自动回退）；显式选外挂则预检与提交均通过
    sidecar = tmp_path / "Offloaded.eng.srt"
    sidecar.write_text(srt_lines, encoding="utf-8")
    row.external_subtitles = [{"filename": sidecar.name, "format": "srt", "language": "eng"}]
    default_pv = await tasks.preview(None, 88, "chs")  # type: ignore[arg-type]
    assert default_pv.selected_source_key == "embedded:0"
    assert default_pv.chosen is None
    assert default_pv.blocker is not None
    assert default_pv.blocker.message_key == "errors.subtitles.referenceUnreadable"

    external_pv = await tasks.preview(
        None,  # type: ignore[arg-type]
        88,
        "chs",
        source_candidate_key=f"external:{sidecar.name}",
    )
    assert external_pv.blocker is None
    assert external_pv.chosen is not None
    assert tasks.candidate_key(external_pv.chosen) == f"external:{sidecar.name}"
    assert external_pv.event_count == 60

    # 5) 腾空后的内封 PGS 轨：预检不给转换入口，带 convert_pgs=True 提交也不误报 pgsChanged
    row.subtitle_streams = [{"codec": "hdmv_pgs_subtitle", "language": "eng"}]
    row.external_subtitles = []
    pgs_pv = await tasks.preview(None, 88, "chs")  # type: ignore[arg-type]
    assert pgs_pv.chosen is None
    assert pgs_pv.pgs_conversion is None
    assert pgs_pv.blocker is not None
    assert pgs_pv.blocker.message_key == "errors.subtitles.referenceUnreadable"
    with pytest.raises(BadRequestException) as pgs_err:
        await tasks._prepare_generation(
            None,  # type: ignore[arg-type]
            88,
            "chs",
            source_candidate_key="embedded:0",
            convert_pgs=True,
        )
    assert pgs_err.value.message_key == "errors.subtitles.referenceUnreadable"


def test_assess_embedded_placeholder_respects_forced_tagless_and_multi_signal_bounds() -> None:
    """#1359/#1365：容器头空壳判定须多信号互证，绝不误杀短强制轨或无统计标签的正常轨。"""
    # 1) #1365 真实空壳样本（ATVP WEB-DL：1 帧 / 3 字节 / 0.333s）
    atvp_shell = source.parse_embedded_track_stats(
        {
            "codec_name": "subrip",
            "disposition": {"forced": 0},
            "tags": {
                "language": "eng",
                "NUMBER_OF_FRAMES": "1",
                "NUMBER_OF_BYTES": "3",
                "DURATION": "00:00:00.333000000",
            },
        }
    )
    shell_res = source.assess_embedded_placeholder(atvp_shell, 2700)
    assert shell_res is not None and not shell_res.ok
    assert shell_res.reason_message["message_key"] == "library.subtitleSource.tooFew"

    # 带语种后缀的 mkvmerge 标签（NUMBER_OF_FRAMES-eng / NUMBER_OF_BYTES-eng / DURATION-eng）
    suffixed_shell = source.parse_embedded_track_stats(
        {
            "codec_name": "subrip",
            "disposition": {"forced": 0},
            "tags": {
                "NUMBER_OF_FRAMES-eng": "1",
                "NUMBER_OF_BYTES-eng": "3",
                "DURATION-eng": "00:00:00.333000000",
            },
        }
    )
    assert source.assess_embedded_placeholder(suffixed_shell, 2700) is not None

    # 2) MP4 mov_text 空壳（nb_frames=3 含清屏空包，且在正片中时长覆盖极短）
    mp4_shell = source.parse_embedded_track_stats(
        {
            "codec_name": "mov_text",
            "nb_frames": "3",
            "duration": "8.126000",
            "disposition": {"forced": 0},
            "tags": {"language": "eng"},
        }
    )
    mp4_res = source.assess_embedded_placeholder(mp4_shell, 2700)
    assert mp4_res is not None and not mp4_res.ok
    assert mp4_res.reason_message["message_key"] == "library.subtitleSource.lowCoverage"

    # 3) 明确 0 帧 0 字节空轨
    zero_shell = source.parse_embedded_track_stats(
        {
            "codec_name": "subrip",
            "disposition": {"forced": 0},
            "tags": {"NUMBER_OF_FRAMES": "0", "NUMBER_OF_BYTES": "0"},
        }
    )
    zero_res = source.assess_embedded_placeholder(zero_shell, 2700)
    assert zero_res is not None
    assert zero_res.reason_message["message_key"] == "library.subtitleSource.empty"

    # 4) 边界保护：短强制字幕绝不误杀
    forced_short = source.parse_embedded_track_stats(
        {
            "codec_name": "subrip",
            "disposition": {"forced": 1},
            "tags": {
                "NUMBER_OF_FRAMES": "1",
                "NUMBER_OF_BYTES": "3",
                "DURATION": "00:00:00.333000000",
            },
        }
    )
    assert source.assess_embedded_placeholder(forced_short, 2700) is None

    # 5) 边界保护：无统计标签的正常轨（含仅带 DURATION 的 ffmpeg MKV）绝不误杀
    tagless = source.parse_embedded_track_stats(
        {"codec_name": "subrip", "disposition": {"forced": 0}, "tags": {"language": "eng"}}
    )
    assert source.assess_embedded_placeholder(tagless, 2700) is None
    duration_only = source.parse_embedded_track_stats(
        {
            "codec_name": "subrip",
            "disposition": {"forced": 0},
            "tags": {"language": "eng", "DURATION": "00:00:08.126000000"},
        }
    )
    assert source.assess_embedded_placeholder(duration_only, 2700) is None

    # 6) 边界保护：不能仅凭单一“条数阈值”误杀
    #    （仅有 NUMBER_OF_FRAMES=3 无字节/时长佐证，或跨越全片的稀疏轨）
    frames_only = source.parse_embedded_track_stats(
        {"codec_name": "subrip", "disposition": {"forced": 0}, "tags": {"NUMBER_OF_FRAMES": "3"}}
    )
    assert source.assess_embedded_placeholder(frames_only, 2700) is None
    sparse_full_span = source.parse_embedded_track_stats(
        {
            "codec_name": "subrip",
            "disposition": {"forced": 0},
            "tags": {
                "NUMBER_OF_FRAMES": "4",
                "NUMBER_OF_BYTES": "180",
                "DURATION": "00:40:00.000000000",
            },
        }
    )
    assert source.assess_embedded_placeholder(sparse_full_span, 2700) is None

    # 7) 边界保护：短视频正常轨（20 秒视频 3 条对白）与正常剧集轨（650 条）绝不误杀
    short_clip = source.parse_embedded_track_stats(
        {
            "codec_name": "subrip",
            "disposition": {"forced": 0},
            "tags": {
                "NUMBER_OF_FRAMES": "3",
                "NUMBER_OF_BYTES": "90",
                "DURATION": "00:00:18.000000000",
            },
        }
    )
    assert source.assess_embedded_placeholder(short_clip, 20) is None
    normal_ep = source.parse_embedded_track_stats(
        {
            "codec_name": "subrip",
            "disposition": {"forced": 0},
            "tags": {
                "NUMBER_OF_FRAMES": "650",
                "NUMBER_OF_BYTES": "25000",
                "DURATION": "00:45:00.000000000",
            },
        }
    )
    assert source.assess_embedded_placeholder(normal_ep, 2700) is None


async def test_preview_and_prepare_skip_placeholder_embedded_tracks_to_readable_external(
    tmp_path: Path, monkeypatch
) -> None:
    """#1359：未指定来源时自动跳过空占位内封轨、选上可读外挂轨，且预检与提交一致；显式指定空轨保留真实错误。"""
    from movieclaw_api.services import llm_config, media_extract
    from movieclaw_api.services.subtitle_gen import asr

    video = tmp_path / "Slow.Horses.S06E01.mkv"
    video.write_bytes(b"fake")
    sidecar = tmp_path / "Slow.Horses.S06E01.asr.eng.srt"
    sidecar.write_text(
        "\n".join(
            f"{i + 1}\n00:{(i * 40) // 60:02d}:{(i * 40) % 60:02d},000 --> "
            f"00:{(i * 40 + 2) // 60:02d}:{(i * 40 + 2) % 60:02d},000\nDialogue line {i + 1}.\n"
            for i in range(60)
        ),
        encoding="utf-8",
    )
    row = LibraryFile(
        id=1359,
        library_id=1,
        media_item_id=1,
        file_path=str(video),
        duration_seconds=2700,
        subtitle_streams=[
            {"codec": "subrip", "language": "eng"},
            {"codec": "subrip", "language": "eng"},
        ],
        audio_streams=[{"codec": "eac3", "language": "eng", "channels": 2}],
        external_subtitles=[
            {"filename": sidecar.name, "format": "srt", "language": "eng", "title": "asr"}
        ],
        source="scanned",
    )
    cache = tmp_path / "cache"
    monkeypatch.setattr(media_extract, "cache_dir", lambda: cache)
    monkeypatch.setattr(asr, "capability", lambda: asr.Capability(True, None, tmp_path, True))
    placeholder = "1\n00:00:07,793 --> 00:00:08,126\n\u200b\n"
    for idx in (0, 1):
        spec = media_extract._extraction_spec(row, idx)
        assert spec is not None
        spec.out_path.parent.mkdir(parents=True, exist_ok=True)
        spec.out_path.write_text(placeholder, encoding="utf-8")

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "eng"

    async def fake_router(_session):  # noqa: ANN001
        return object()

    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)
    monkeypatch.setattr(llm_config, "acquire_llm_router", fake_router)

    # 1) 自动选源：跳过 embedded:0 与 embedded:1 空占位，自动选中可读外挂轨
    pv = await tasks.preview(None, 1359, "chs", secondary_language="eng")  # type: ignore[arg-type]
    assert pv.blocker is None
    assert pv.chosen is not None
    assert tasks.candidate_key(pv.chosen) == f"external:{sidecar.name}"
    assert pv.selected_source_key == f"external:{sidecar.name}"
    assert pv.event_count == 60
    by_key = {tasks.candidate_key(c): c for c in pv.candidates}
    assert any("对白仅 1 条" in r for r in by_key["embedded:0"].reasons)
    assert any("对白仅 1 条" in r for r in by_key["embedded:1"].reasons)

    # 预检与提交一致：_prepare_generation 绑定到同一个可读外挂
    prep_pv, initial = await tasks._prepare_generation(
        None, 1359, "chs", secondary_language="eng"  # type: ignore[arg-type]
    )
    assert prep_pv.selected_source_key == f"external:{sidecar.name}"
    assert initial.source_candidate_key == f"external:{sidecar.name}"

    # 2) 显式指定空轨 embedded:0：绝不静默切换外挂，预检与提交均保留真实残缺错误
    explicit_pv = await tasks.preview(
        None,  # type: ignore[arg-type]
        1359,
        "chs",
        secondary_language="eng",
        source_candidate_key="embedded:0",
    )
    assert explicit_pv.chosen is None
    assert explicit_pv.selected_source_key == "embedded:0"
    assert explicit_pv.blocker is not None
    assert explicit_pv.blocker.code == "unusable_text"
    assert explicit_pv.blocker.message_key == "library.subtitlePreflight.incompleteCandidate"
    assert "内封轨 0" in explicit_pv.blocker.message

    with pytest.raises(BadRequestException) as explicit_err:
        await tasks._prepare_generation(
            None,  # type: ignore[arg-type]
            1359,
            "chs",
            secondary_language="eng",
            source_candidate_key="embedded:0",
        )
    assert explicit_err.value.message_key == "library.subtitlePreflight.incompleteCandidate"
    assert "内封轨 0" in explicit_err.value.message


async def test_preview_without_readable_text_suggests_available_audio_without_auto_asr(
    tmp_path: Path, monkeypatch
) -> None:
    """#1359：无可读文本轨时仍不自动切音轨 ASR，但在候选与阻塞建议中明确指向可用音轨。"""
    from movieclaw_api.api.routes.subtitle_gen import _preview_view
    from movieclaw_api.i18n import use_locale
    from movieclaw_api.services import media_extract
    from movieclaw_api.services.subtitle_gen import asr

    video = tmp_path / "Slow.Horses.S06E01.mkv"
    video.write_bytes(b"fake")
    row = LibraryFile(
        id=1360,
        library_id=1,
        media_item_id=1,
        file_path=str(video),
        duration_seconds=2700,
        subtitle_streams=[
            {"codec": "subrip", "language": "eng"},
            {"codec": "subrip", "language": "eng"},
        ],
        audio_streams=[{"codec": "eac3", "language": "eng", "channels": 6}],
        external_subtitles=[],
        source="scanned",
    )
    cache = tmp_path / "cache"
    monkeypatch.setattr(media_extract, "cache_dir", lambda: cache)
    monkeypatch.setattr(asr, "capability", lambda: asr.Capability(True, None, tmp_path, True))
    placeholder = "1\n00:00:07,793 --> 00:00:08,126\n\u200b\n"
    for idx in (0, 1):
        spec = media_extract._extraction_spec(row, idx)
        assert spec is not None
        spec.out_path.parent.mkdir(parents=True, exist_ok=True)
        spec.out_path.write_text(placeholder, encoding="utf-8")

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "eng"

    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)

    pv = await tasks.preview(None, 1360, "chs")  # type: ignore[arg-type]
    # 边界约束：不自动静默回退到音轨 ASR
    assert pv.chosen is None
    assert pv.selected_source_key == "embedded:0"
    assert pv.blocker is not None and pv.blocker.code == "unusable_text"
    # 候选列表暴露可手动选择的 audio:0，两条空轨均标明原因
    by_key = {tasks.candidate_key(c): c for c in pv.candidates}
    assert "audio:0" in by_key
    assert by_key["audio:0"].on_request is True
    assert tasks.candidate_selectable(by_key["audio:0"]) is True
    assert any("对白仅 1 条" in r for r in by_key["embedded:0"].reasons)
    assert any("对白仅 1 条" in r for r in by_key["embedded:1"].reasons)
    # 阻塞建议清晰指向可用音轨（中英文均正确渲染）
    assert any("audio:0" in s and "音轨" in s for s in pv.blocker.suggestions)
    with use_locale("en"):
        en_view = _preview_view(pv)
    assert en_view.blocker is not None
    assert any("audio:0" in s and "audio track 1" in s.lower() for s in en_view.blocker.suggestions)

    # 未指定来源提交仍被阻断，绝不自动启动 ASR
    with pytest.raises(BadRequestException) as submit_err:
        await tasks._prepare_generation(None, 1360, "chs")  # type: ignore[arg-type]
    assert submit_err.value.message_key == "library.subtitlePreflight.incompleteCandidate"

    # 当本地 ASR 不可用时，不得误导性地建议切换音轨
    monkeypatch.setattr(asr, "capability", lambda: asr.Capability(False, "model", tmp_path, True))
    pv_no_asr = await tasks.preview(None, 1360, "chs")  # type: ignore[arg-type]
    assert pv_no_asr.blocker is not None and pv_no_asr.blocker.code == "unusable_text"
    assert all(c.candidate.kind != "audio" for c in pv_no_asr.candidates)
    assert all("audio:0" not in s for s in pv_no_asr.blocker.suggestions)


async def test_reading_phase_reports_queue_and_position(monkeypatch) -> None:
    """读取几分钟的大文件，任务要说清楚在排队还是读到了哪，而不是一直转圈。"""
    from movieclaw_api.services import media_extract

    row = _file([{"codec": "subrip", "language": "eng"}], [])
    row.duration_seconds = 7200
    snapshots = iter(
        [
            media_extract.ReadProgress(queued=True),
            media_extract.ReadProgress(queued=False, position_seconds=3600.0),
        ]
    )
    latest = media_extract.ReadProgress(queued=False, position_seconds=3600.0)
    monkeypatch.setattr(media_extract, "read_progress", lambda _file: next(snapshots, latest))
    monkeypatch.setattr(tasks, "_READ_PROGRESS_INTERVAL", 0.01)
    state = tasks.GenState()
    seen: list[dict[str, object]] = []

    async def slow_read() -> str:
        for _ in range(20):
            seen.append(tasks._job_progress(state))
            await asyncio.sleep(0.01)
        return "done"

    assert await tasks._reading(state, row, slow_read()) == "done"

    assert any("排队等待读取" in snap["message"] for snap in seen)
    reading = [snap for snap in seen if snap["percent"] is not None]
    assert reading, "读取阶段应给出确定进度"
    assert reading[-1]["percent"] == 50.0
    assert reading[-1]["phase"] == "extracting"
    assert "已读到 01:00:00 / 02:00:00" in reading[-1]["message"]
    assert reading[-1]["details"]["extract_duration_seconds"] == 7200
    # 读完回到准备阶段，不把读取进度条带进后面的阶段
    assert state.phase == "preparing" and tasks._job_progress(state)["percent"] is None


class _StopContext:
    """第一次查询后就报告「用户点了停止」的任务上下文。"""

    def __init__(self) -> None:
        self.checks = 0

    async def update_progress(self, **_kwargs):  # noqa: ANN003
        return None

    async def cancel_requested(self) -> bool:
        self.checks += 1
        return self.checks > 1


async def test_stop_takes_effect_at_once_while_reading(monkeypatch) -> None:
    """读取 / 识别 / 同步检查只在等外部进程：点停止要秒级生效并结束子进程。

    此前取消只设一个标志，要等 ffmpeg 或 seconv 自己跑完（识别最长一小时），
    任务一直停在「正在停止」。
    """
    from movieclaw_api.services import jobs

    interrupted = asyncio.Event()

    async def reading_forever(_file_id, _target, state, **_kwargs):  # noqa: ANN001, ANN003
        state.phase = "extracting"
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            interrupted.set()  # 真实实现里 ffmpeg 进程组在这里被结束
            raise

    monkeypatch.setattr(tasks, "_run", reading_forever)
    with pytest.raises(jobs.JobCancelled):
        await asyncio.wait_for(
            tasks._run_generation_job(_StopContext(), {"file_id": 101}), timeout=5
        )
    assert interrupted.is_set()


async def test_stop_while_translating_stays_cooperative(monkeypatch) -> None:
    """翻译阶段不强行取消：让在途、已付费的块先写进断点，再按停止收尾。"""
    from movieclaw_api.services import jobs

    hard_cancelled = False

    async def translating(_file_id, _target, state, *, cancelled, **_kwargs):  # noqa: ANN001, ANN003
        nonlocal hard_cancelled
        state.phase = "translating"
        try:
            while not cancelled():
                await asyncio.sleep(0.01)
        except asyncio.CancelledError:
            hard_cancelled = True
            raise
        raise translate.TranslationAborted("任务被用户取消（已完成块已暂存，可续传）")

    monkeypatch.setattr(tasks, "_run", translating)
    with pytest.raises(jobs.JobCancelled):
        await asyncio.wait_for(
            tasks._run_generation_job(_StopContext(), {"file_id": 101}), timeout=5
        )
    assert not hard_cancelled


@pytest.mark.parametrize(
    ("responses", "failed_block_truncated", "expected", "unexpected"),
    [
        (
            [
                ("glossary", "length"),
                ("translate", "stop"),
                ("translate", "stop"),
                ("translate", "stop"),
            ],
            False,
            "返回内容未通过校验",
            "输出预算更充裕",
        ),
        (
            [("glossary", "stop"), ("translate", "length")],
            True,
            "输出预算更充裕",
            "返回内容未通过校验",
        ),
    ],
)
async def test_subtitle_circuit_breaker_message_matches_finish_reason(
    monkeypatch,
    responses: list[tuple[str, str]],
    failed_block_truncated: bool,
    expected: str,
    unexpected: str,
) -> None:
    """只看导致熔断的翻译块，不能让 glossary 的 length 污染建议。"""
    from movieclaw_api.i18n.stored import stored_fields
    from movieclaw_api.services import jobs

    class Context:
        async def update_progress(self, **_kwargs):  # noqa: ANN003
            return None

        async def cancel_requested(self) -> bool:
            return False

    async def aborted(_file_id, _target, state, **_kwargs):  # noqa: ANN001, ANN003
        for purpose, finish_reason in responses:
            state.llm_usage.record_success(
                translate.ChatCall(purpose=purpose),
                duration_ms=1,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                cache_read_tokens=0,
                finish_reason=finish_reason,
                has_thinking=False,
            )
        state.validation_retries = 13
        raise translate.TranslationAborted(
            stored_fields("library.subtitleJob.circuitBreaker", failed=4, total=19),
            failed_block_truncated=failed_block_truncated,
        )

    monkeypatch.setattr(tasks, "_run", aborted)
    with pytest.raises(jobs.JobFailed) as captured:
        await tasks._run_generation_job(Context(), {"file_id": 101})

    assert expected in captured.value.message
    assert unexpected not in captured.value.message


async def test_subtitle_job_handler_allows_different_files_to_run_concurrently(
    monkeypatch,
) -> None:
    """文件级资源锁由 Job 负责，字幕领域层不再用全局串行锁压低吞吐。"""
    from movieclaw_api.services.subtitle_gen import tasks

    running = 0
    peak = 0

    class Context:
        async def update_progress(self, **_kwargs):  # noqa: ANN003
            return None

        async def cancel_requested(self) -> bool:
            return False

    async def fake_run(*_args, **_kwargs):  # noqa: ANN002, ANN003
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return tasks.GenResult(ok=True, message="ok")

    monkeypatch.setattr(tasks, "_run", fake_run)
    await asyncio.gather(
        tasks._run_generation_job(Context(), {"file_id": 101, "target_language": "chs"}),
        tasks._run_generation_job(Context(), {"file_id": 202, "target_language": "chs"}),
    )
    assert peak == 2


async def test_subtitle_job_handler_maps_model_configuration_error_to_blocked(
    monkeypatch,
) -> None:
    """模型配置失效是可恢复阻塞，不是普通失败或未知错误。"""
    from movieclaw_api.exceptions import NotFoundException
    from movieclaw_api.services import jobs
    from movieclaw_api.services.subtitle_gen import tasks

    class Context:
        async def update_progress(self, **_kwargs):  # noqa: ANN003
            return None

        async def cancel_requested(self) -> bool:
            return False

    async def missing_provider(*_args, **_kwargs):  # noqa: ANN002, ANN003
        raise NotFoundException("尚未配置模型供应商，请先在「设置 → AI 模型」中接入")

    monkeypatch.setattr(tasks, "_run", missing_provider)
    with pytest.raises(jobs.JobBlocked, match="尚未配置模型供应商") as captured:
        await tasks._run_generation_job(Context(), {"file_id": 101})
    assert captured.value.code == "SUBTITLE_MODEL_UNAVAILABLE"


@pytest.mark.parametrize(
    ("error_name", "outcome_name", "code"),
    [
        ("LlmServerError", "JobRetry", "SUBTITLE_MODEL_TEMPORARILY_UNAVAILABLE"),
        ("LlmConnectError", "JobRetry", "SUBTITLE_MODEL_TEMPORARILY_UNAVAILABLE"),
        ("LlmAuthError", "JobBlocked", "SUBTITLE_MODEL_AUTH_FAILED"),
        ("LlmRequestError", "JobFailed", "SUBTITLE_MODEL_REQUEST_FAILED"),
    ],
)
async def test_model_errors_become_clear_job_outcomes(
    monkeypatch, error_name: str, outcome_name: str, code: str
) -> None:
    """模型服务出错时说清是模型服务的问题：暂时故障稍后自动重试（断点续传），
    Key 失效停下等用户修，请求被拒直接说明原因——不再落成「发生未知错误」。"""
    import movieclaw_llm
    from movieclaw_api.services import jobs

    error = getattr(movieclaw_llm, error_name)("模型服务返回了一个错误（HTTP 503）")
    outcome = getattr(jobs, outcome_name)

    class Context:
        async def update_progress(self, **_kwargs):  # noqa: ANN003
            return None

        async def cancel_requested(self) -> bool:
            return False

    async def failing(*_args, **_kwargs):  # noqa: ANN002, ANN003
        raise error

    monkeypatch.setattr(tasks, "_run", failing)
    with pytest.raises(outcome) as caught:
        await tasks._run_generation_job(Context(), {"file_id": 101})
    assert type(caught.value) is outcome
    assert caught.value.code == code
    assert "HTTP 503" in caught.value.message


async def test_subtitle_job_handler_leaves_unknown_error_to_dispatcher(monkeypatch) -> None:
    """未知异常交给统一 dispatcher 记录、重试和脱敏，领域层不重复吞异常。"""
    from movieclaw_api.services.subtitle_gen import tasks

    class Context:
        async def update_progress(self, **_kwargs):  # noqa: ANN003
            return None

        async def cancel_requested(self) -> bool:
            return False

    async def unexpected_failure(*_args, **_kwargs):  # noqa: ANN002, ANN003
        raise RuntimeError("secret-upstream-payload")

    monkeypatch.setattr(tasks, "_run", unexpected_failure)
    with pytest.raises(RuntimeError, match="secret-upstream-payload"):
        await tasks._run_generation_job(Context(), {"file_id": 101})


async def test_subtitle_job_handler_cancels_pipeline_when_progress_persistence_fails(
    monkeypatch,
) -> None:
    """进度库写失败时不能遗留继续消费模型额度的孤儿翻译协程。"""
    from movieclaw_api.services.subtitle_gen import tasks

    pipeline_cancelled = asyncio.Event()

    class Context:
        async def update_progress(self, **_kwargs):  # noqa: ANN003
            raise RuntimeError("database unavailable")

        async def cancel_requested(self) -> bool:
            await asyncio.sleep(0)
            return False

    async def long_running_pipeline(*_args, **_kwargs):  # noqa: ANN002, ANN003
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            pipeline_cancelled.set()
            raise

    monkeypatch.setattr(tasks, "_run", long_running_pipeline)
    with pytest.raises(RuntimeError, match="database unavailable"):
        await tasks._run_generation_job(Context(), {"file_id": 101})
    assert pipeline_cancelled.is_set()


def test_language_token_validation() -> None:
    from movieclaw_api.exceptions import BadRequestException
    from movieclaw_api.services.subtitle_gen.tasks import ensure_language_token

    assert ensure_language_token(" CHS ") == "chs"
    for bad in ("../../etc", "a", "含中文", "x" * 20, "a/b"):
        with pytest.raises(BadRequestException):
            ensure_language_token(bad)


async def test_calibrate_rejects_path_traversal_filename() -> None:
    from movieclaw_api.exceptions import BadRequestException
    from movieclaw_api.services.subtitle_gen.tasks import calibrate_external_subtitle

    for bad in ("../x.srt", "a/b.srt", ".hidden.srt"):
        with pytest.raises(BadRequestException):
            await calibrate_external_subtitle(None, 1, bad)  # 文件名先于一切校验


async def test_compress_overruns_refine_pass() -> None:
    """超读速二次压缩（§3.3 浓缩优先闭环）：只回炉超标条,失败/变长不采纳。"""

    async def chat(system: str, user: str, _call: translate.ChatCall) -> str:
        batch = json.loads(user.rsplit("\n", 1)[1])
        out = []
        for item in batch:
            if item["i"] == 0:
                out.append({"i": 0, "t": "压缩后的短句"})
            else:
                out.append({"i": item["i"], "t": item["t"] + "反而更长了"})  # 不该被采纳
        return json.dumps(out, ensure_ascii=False)

    events = [
        (0, 1000, "这一条在一秒之内绝对读不完所以必然超标"),  # i=0 待压缩
        (2000, 3000, "这条也超标但模型给了更长的结果不能采纳啊"),  # i=1
        (4000, 10000, "正常条"),  # 不超标,不该进请求
    ]
    from movieclaw_api.services.subtitle_gen.validate import overrun_indices

    indices = overrun_indices(events)
    assert indices == [0, 1]
    out, compressed = await translate.compress_overruns(chat, events, indices, CTX, "chs")
    assert compressed == 1
    assert out[0] == (0, 1000, "压缩后的短句")
    assert out[1][2].startswith("这条也超标")  # 原译文保留
    assert out[2] == events[2]


# ---------------------------------------------------------------------------
# #1362：双语字幕单语源确定性保留（正反行序 / 标点绕过 / 乱序 / 滚动上下文 / 回退 / 断点）
# ---------------------------------------------------------------------------


async def test_bilingual_preserves_monolingual_source_line_forward_and_reverse_order(
    tmp_path: Path, monkeypatch
) -> None:
    """#1362：实际单语源匹配任一输出语言时，仅让模型翻另一行，原文行确定性拼回并绕过终检改写。"""
    monkeypatch.chdir(tmp_path)
    long_eng = (
        "  You put them one on top of the other,\n"
        "and you get a tower — isn't that right?! １９８４  "
    )
    expected_eng = (
        "You put them one on top of the other, "
        "and you get a tower — isn't that right?! １９８４"
    )
    long_chs = "真的吗？！你把它们叠在一起，就能搭成一座塔。１９８４年。"

    # 1) 正序 chs + eng（英文单语源 → 第一行译中文，第二行照录英文）
    fwd_prompts: list[str] = []
    fwd_glossary_prompts: list[str] = []

    async def chat_fwd(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            assert call.bilingual is False
            fwd_glossary_prompts.append(user)
            return '{"items": []}'
        assert call.bilingual is False
        fwd_prompts.append(system)
        block = _prompt_block(user)
        return json.dumps(
            [{"i": e["i"], "t": "叠在一起就是座塔，对吗？"} for e in block], ensure_ascii=False
        )

    out_fwd, stats_fwd = await translate.translate_events(
        chat_fwd,
        [(122_000, 124_000, long_eng)],
        CTX,
        "chs",
        file_id=13621,
        secondary_language="eng",
        source_language="eng",
    )
    assert stats_fwd.failed_blocks == 0
    assert "单行译文格式" in fwd_prompts[0] and "每个 t 必须恰好两行" not in fwd_prompts[0]
    assert "统一简体中文译名" in fwd_glossary_prompts[0]
    final_fwd, report_fwd = validate.finalize_events(
        out_fwd,
        stats_fwd.glossary,
        target_language="chs",
        secondary_language="eng",
        preserved_source_line=1,
    )
    assert final_fwd[0][:2] == (122_000, 124_000)
    assert final_fwd[0][2] == f"叠在一起就是座塔 对吗？\n{expected_eng}"
    assert report_fwd.cps_overrun == 0
    assert report_fwd.secondary_cps_overrun == 1  # 长英文源超读速归入 secondary，不归译文

    # 2) 反序 eng + chs（英文单语源 → 第一行照录英文，第二行译中文）
    rev_prompts: list[str] = []

    async def chat_rev(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            return '{"items": []}'
        rev_prompts.append(system)
        block = _prompt_block(user)
        return json.dumps(
            [{"i": e["i"], "t": "叠在一起就是座塔，对吗？"} for e in block], ensure_ascii=False
        )

    out_rev, stats_rev = await translate.translate_events(
        chat_rev,
        [(122_000, 123_000, long_eng)],
        CTX,
        "eng",
        file_id=13622,
        secondary_language="chs",
        source_language="eng",
    )
    assert stats_rev.failed_blocks == 0
    assert "单行译文格式" in rev_prompts[0] and "简体中文" in rev_prompts[0]
    final_rev, report_rev = validate.finalize_events(
        out_rev,
        stats_rev.glossary,
        target_language="eng",
        secondary_language="chs",
        preserved_source_line=0,
    )
    assert final_rev[0][2] == f"{expected_eng}\n叠在一起就是座塔 对吗？"
    # 读速统计维持既有口径（第一行归 cps_overrun，第二行归 secondary_cps_overrun），不扩展产品行为
    assert report_rev.cps_overrun == 1
    assert report_rev.secondary_cps_overrun == 1
    assert validate.overrun_indices(final_rev, target_language="eng", secondary_language="chs") == [
        0
    ]

    # 3) 中文单语源（chs + eng）→ 第一行中文源绕过终检标点与全角数字改写，第二行英文正常清理
    async def chat_chs_src(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            return '{"items": []}'
        block = _prompt_block(user)
        return json.dumps(
            [{"i": e["i"], "t": "Really? Stack them up in １９８４."} for e in block],
            ensure_ascii=False,
        )

    out_chs, _ = await translate.translate_events(
        chat_chs_src,
        [(10_000, 15_000, long_chs)],
        CTX,
        "chs",
        file_id=13623,
        secondary_language="eng",
        source_language="chs",
    )
    final_chs, _ = validate.finalize_events(
        out_chs,
        target_language="chs",
        secondary_language="eng",
        preserved_source_line=0,
    )
    assert final_chs[0][2] == f"{long_chs}\nReally? Stack them up in 1984."


async def test_bilingual_preserved_source_out_of_order_multiline_reject_context_and_split(
    tmp_path: Path, monkeypatch
) -> None:
    """乱序 JSON 响应、模型误返双行/空值重试、块间与拆块滚动上下文只传单行译文。"""
    monkeypatch.chdir(tmp_path)
    events = [
        (i * 3000, i * 3000 + 2500, f"Original English line #{i}, with punctuation!")
        for i in range(60)
    ]  # 2 块（50 + 10）
    seen_users: list[str] = []
    block0_attempts = {"n": 0}
    block1_split = {"hit": False}

    async def chat(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            return '{"items": []}'
        seen_users.append(user)
        block = _prompt_block(user)
        if block[0]["i"] == 0:
            block0_attempts["n"] += 1
            if block0_attempts["n"] == 1:
                # 首次模拟模型误输出两行（含缩短后的英文）→ 必须校验失败触发重试
                return json.dumps(
                    [{"i": e["i"], "t": f"译文{e['i']}\nShortened {e['i']}"} for e in block],
                    ensure_ascii=False,
                )
            if block0_attempts["n"] == 2:
                # 第二次返回空值 null → 同样必须拒绝重试
                return json.dumps(
                    [{"i": e["i"], "t": None if e["i"] == 0 else f"译文{e['i']}"} for e in block],
                    ensure_ascii=False,
                )
            # 第三次以乱序返回单行译文 → 必须按序号精确拼回对应原文
            return json.dumps(
                [{"i": e["i"], "t": f"译文{e['i']}"} for e in reversed(block)],
                ensure_ascii=False,
            )
        if len(block) > 5 and not block1_split["hit"]:
            # 第二块首次触发截断拆块，验证 _translate_halves 传给后半段的滚动上下文也是单行
            block1_split["hit"] = True
            raise translate.ChatOutputTruncated("模拟输出上限")
        return json.dumps(
            [{"i": e["i"], "t": f"译文{e['i']}"} for e in reversed(block)],
            ensure_ascii=False,
        )

    # 强制单并发让块 1 必然收到块 0 的滚动上下文
    throttle = translate.ProviderThrottle(initial_concurrency=1, max_concurrency=1)
    out, stats = await translate.translate_events(
        chat,
        events,
        CTX,
        "chs",
        file_id=13624,
        secondary_language="eng",
        source_language="eng",
        throttle=throttle,
    )

    assert stats.failed_blocks == 0
    assert block0_attempts["n"] == 3
    assert block1_split["hit"] is True
    for i, (s, e, text) in enumerate(out):
        assert (s, e) == (events[i][0], events[i][1])
        assert text == f"译文{i}\nOriginal English line #{i}, with punctuation!"

    # 验证块 1 与拆块后半段收到的「上文衔接」全部是单行译文，不泄漏双语第二行
    ctx_prompts = [u for u in seen_users if "上文衔接" in u]
    assert len(ctx_prompts) >= 2
    for prompt in ctx_prompts:
        section = prompt.split("上文衔接（前一段的原文与译文，保持连贯）：\n", 1)[1].split(
            "\n\n翻译下列对白：", 1
        )[0]
        ctx_lines = [line for line in section.splitlines() if line.strip()]
        assert all(" → " in line for line in ctx_lines), f"滚动上下文混入多行双语：{section!r}"


async def test_bilingual_preserved_source_failure_fallback_and_resume(
    tmp_path: Path, monkeypatch
) -> None:
    """单块失败回退为原文且绕过终检标点改写，不污染后续块上下文，续传仅重译失败块。"""
    monkeypatch.chdir(tmp_path)
    events = [
        (i * 3000, i * 3000 + 2500, f"Wait, officer #{i}, don't shoot!")
        for i in range(500)
    ]  # 10 块：块 0 失败（10% <= 20%）不触发熔断
    block1_users: list[str] = []

    async def flaky_chat(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            return '{"items": [{"src": "officer", "dst": "警官"}]}'
        block = _prompt_block(user)
        if block[0]["i"] == 0:
            return "不是 JSON"
        if block[0]["i"] == 50:
            block1_users.append(user)
        return json.dumps(
            [{"i": e["i"], "t": f"等等，警官{e['i']}。"} for e in block],
            ensure_ascii=False,
        )

    throttle = translate.ProviderThrottle(initial_concurrency=1, max_concurrency=1)
    out, stats = await translate.translate_events(
        flaky_chat,
        events,
        CTX,
        "chs",
        file_id=13625,
        secondary_language="eng",
        source_language="eng",
        throttle=throttle,
    )

    assert stats.failed_blocks == 1 and stats.kept_original == 50
    assert out[0][2] == "Wait, officer #0, don't shoot!"
    assert out[50][2] == "等等，警官50。\nWait, officer #50, don't shoot!"
    # 块 0 失败时，块 1 不能把块 0 的英文回退当成「上文衔接」译文
    assert block1_users and "上文衔接" not in block1_users[0]
    assert "上文原文" in block1_users[0]

    # 终检：失败回退的单行英文绕过中文标点改写（逗号不能被清掉），正常块中文行仍清理标点
    final, report = validate.finalize_events(
        out,
        stats.glossary,
        target_language="chs",
        secondary_language="eng",
        preserved_source_line=1,
    )
    assert final[0][2] == "Wait, officer #0, don't shoot!"
    assert final[50][2] == "等等 警官50\nWait, officer #50, don't shoot!"
    assert report.event_count == 500

    # 续传只重译失败块 0，不重译已成功的块 1..9 与术语表
    retried_blocks: list[int] = []

    async def fixed_chat(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            raise AssertionError("术语表应从断点恢复")
        block = _prompt_block(user)
        retried_blocks.append(block[0]["i"] // 50)
        return json.dumps(
            [{"i": e["i"], "t": f"等等，警官{e['i']}。"} for e in block],
            ensure_ascii=False,
        )

    out2, stats2 = await translate.translate_events(
        fixed_chat,
        events,
        CTX,
        "chs",
        file_id=13625,
        secondary_language="eng",
        source_language="eng",
    )
    assert retried_blocks == [0]
    assert stats2.failed_blocks == 0 and stats2.kept_original == 0
    assert out2[0][2] == "等等，警官0。\nWait, officer #0, don't shoot!"


async def test_bilingual_checkpoint_version_compatibility_and_resume(
    tmp_path: Path, monkeypatch
) -> None:
    """旧版（模型写双行）断点不可续进保源模式；新版断点可正常续传且旧模式仍兼容 v1 断点。"""
    monkeypatch.chdir(tmp_path)
    events = [
        (i * 2000, i * 2000 + 1800, f"Long original English cue number {i}, verbatim.")
        for i in range(100)
    ]  # 2 块

    # 1) 写入一份修前 v1 断点（含被模型改写缩短的英文行，无 version 字段）
    v1_fp = translate.source_fingerprint(events, "chs", "eng")
    v1_ckpt = translate.Checkpoint(13626, "chs-eng", v1_fp)
    v1_ckpt.glossary = {"Old": "旧术语"}
    v1_ckpt.blocks = {0: [f"旧译{i}\nShort {i}." for i in range(50)]}
    v1_ckpt.save()
    assert v1_fp != translate.source_fingerprint(
        events, "chs", "eng", source_language="eng"
    )

    # 2) 保源模式首次运行：拒绝旧 v1 断点、重新建术语表并重译块 0，在块 1 模拟中断
    called_first: list[int] = []

    async def chat_interrupt(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            return '{"items": [{"src": "cue", "dst": "台词"}]}'
        block = _prompt_block(user)
        called_first.append(block[0]["i"] // 50)
        if block[0]["i"] >= 50:
            raise RuntimeError("模拟中途断网")
        return json.dumps([{"i": e["i"], "t": f"新译{e['i']}"} for e in block], ensure_ascii=False)

    throttle = translate.ProviderThrottle(initial_concurrency=1, max_concurrency=1)
    with pytest.raises(RuntimeError, match="模拟中途断网"):
        await translate.translate_events(
            chat_interrupt,
            events,
            CTX,
            "chs",
            file_id=13626,
            secondary_language="eng",
            source_language="eng",
            throttle=throttle,
        )
    assert called_first == [0, 1]
    saved_v2 = json.loads(v1_ckpt.path.read_text(encoding="utf-8"))
    assert saved_v2["version"] == 2
    assert saved_v2["blocks"]["0"][0] == "新译0\nLong original English cue number 0, verbatim."

    # 3) 保源模式续传：复用 v2 断点的术语表与块 0，只翻块 1
    called_second: list[int] = []

    async def chat_resume(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            raise AssertionError("v2 断点应复用术语表")
        block = _prompt_block(user)
        called_second.append(block[0]["i"] // 50)
        assert "Long original English cue number 49, verbatim. → 新译49" in user
        return json.dumps([{"i": e["i"], "t": f"新译{e['i']}"} for e in block], ensure_ascii=False)

    out, stats = await translate.translate_events(
        chat_resume,
        events,
        CTX,
        "chs",
        file_id=13626,
        secondary_language="eng",
        source_language="eng",
    )
    assert called_second == [1]
    assert stats.glossary == {"cue": "台词"}
    assert out[0][2] == "新译0\nLong original English cue number 0, verbatim."
    assert out[99][2] == "新译99\nLong original English cue number 99, verbatim."

    # 4) 旧模式（第三语/未知/歧义 chi）仍完全兼容 v1 断点
    legacy_ckpt = translate.Checkpoint(13627, "chs-eng", v1_fp)
    legacy_ckpt.glossary = {"Legacy": "旧表"}
    legacy_ckpt.blocks = {0: [f"旧译{i}\nLegacy English {i}" for i in range(50)]}
    legacy_ckpt.save()
    legacy_called: list[int] = []

    async def chat_legacy(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            raise AssertionError("旧模式应兼容并复用 v1 断点")
        block = _prompt_block(user)
        legacy_called.append(block[0]["i"] // 50)
        return json.dumps(
            [{"i": e["i"], "t": f"新双译{e['i']}\nNew English {e['i']}"} for e in block],
            ensure_ascii=False,
        )

    out_legacy, _ = await translate.translate_events(
        chat_legacy,
        events,
        CTX,
        "chs",
        file_id=13627,
        secondary_language="eng",
        source_language="chi",  # 歧义 chi 走旧模式
    )
    assert legacy_called == [1]
    assert out_legacy[0][2] == "旧译0\nLegacy English 0"


@pytest.mark.parametrize(
    ("source_lang", "events"),
    [
        ("jpn", [(0, 2000, "これは日本語のセリフです。")]),  # 第三语
        (None, [(0, 2000, "Unknown language cue.")]),  # 未知语言
        ("und", [(0, 2000, "Undetermined language cue.")]),  # und
        ("chi", [(0, 2000, "可能是简中或繁中")]),  # 歧义 chi
        ("zh", [(0, 2000, "可能是简中或繁中")]),  # 歧义 zh
        ("yue", [(0, 2000, "佢今日唔返工")]),  # 粤语
        (
            "eng",
            [
                (0, 2000, "你好世界 Hello world."),
                (3000, 5000, "明天见 See you tomorrow."),
            ],
        ),  # 既有双语内容
    ],
)
async def test_bilingual_non_matching_or_bilingual_sources_keep_legacy_behavior(
    tmp_path: Path, monkeypatch, source_lang: str | None, events: list[extract.SubEvent]
) -> None:
    """第三语、未知、歧义 chi、粤语及既有双语内容保留旧的双行模型输出行为。"""
    monkeypatch.chdir(tmp_path)
    assert (
        translate.resolve_preserved_source_line("chs", "eng", source_lang, events=events) is None
    )
    systems: list[str] = []

    async def chat(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            return '{"items": []}'
        assert call.bilingual is True
        systems.append(system)
        block = _prompt_block(user)
        return json.dumps(
            [{"i": e["i"], "t": f"中文译{e['i']}\nEnglish line {e['i']}"} for e in block],
            ensure_ascii=False,
        )

    out, stats = await translate.translate_events(
        chat,
        events,
        CTX,
        "chs",
        file_id=13628,
        secondary_language="eng",
        source_language=source_lang,
    )
    assert stats.failed_blocks == 0
    assert "每个 t 必须恰好两行" in systems[0]
    assert out[0][2] == "中文译0\nEnglish line 0"


def test_text_source_language_resolution_is_conservative() -> None:
    """文本轨语种解析：明确单语命中，歧义 chi、双语标记、多语冲突与 ai_bilingual 回退 None。"""
    row = _file(
        [
            {"codec": "subrip", "language": "eng", "title": "English Pt. 1"},
            {"codec": "subrip", "language": "chi"},
            {"codec": "subrip", "language": "chi", "title": "简体中文"},
            {"codec": "subrip", "language": "chi", "title": "简体&繁体"},
            {"codec": "subrip", "language": "eng", "title": "English + Chinese"},
            {"codec": "subrip", "language": "eng", "title": "Japanese"},
            {"codec": "subrip", "language": "und"},
        ],
        [
            {"filename": "Movie.eng.srt", "format": "srt", "language": "eng"},
            {"filename": "Movie.chs.srt", "format": "srt", "language": "chi"},
            {"filename": "Movie.chi.srt", "format": "srt", "language": "chi"},
            {"filename": "Movie.asr.eng.srt", "format": "srt", "language": "eng", "title": "asr"},
            {"filename": "Movie.asr.chi.srt", "format": "srt", "language": "chi", "title": "asr"},
            {
                "filename": "Movie.ai-bilingual-chs-eng.chi.srt",
                "format": "srt",
                "language": "chi",
                "title": "ai-bilingual-chs-eng",
            },
            {"filename": "Movie.chs.eng.srt", "format": "srt", "language": "eng", "title": "chs"},
            {"filename": "Movie.双语.eng.srt", "format": "srt", "language": "eng", "title": "双语"},
            {"filename": "Movie.srt", "format": "srt", "language": None},
        ],
    )
    ranked = source.rank_candidates(row, original_language="eng", target_language="__bilingual__")
    by_key = {f"{c.candidate.kind}:{c.candidate.key}": c.candidate for c in ranked}

    assert tasks._text_source_language(row, by_key["embedded:0"]) == "eng"
    assert tasks._text_source_language(row, by_key["embedded:1"]) is None  # 歧义 chi
    assert tasks._text_source_language(row, by_key["embedded:2"]) == "chs"
    assert tasks._text_source_language(row, by_key["embedded:3"]) is None  # 简繁双语
    assert tasks._text_source_language(row, by_key["embedded:4"]) is None  # 中英双语
    assert tasks._text_source_language(row, by_key["embedded:5"]) is None  # 元数据与标题冲突
    assert tasks._text_source_language(row, by_key["embedded:6"]) is None  # und

    assert tasks._text_source_language(row, by_key["external:Movie.eng.srt"]) == "eng"
    assert tasks._text_source_language(row, by_key["external:Movie.chs.srt"]) == "chs"
    assert tasks._text_source_language(row, by_key["external:Movie.chi.srt"]) is None
    assert tasks._text_source_language(row, by_key["external:Movie.asr.eng.srt"]) == "eng"
    assert tasks._text_source_language(row, by_key["external:Movie.asr.chi.srt"]) is None
    assert (
        tasks._text_source_language(row, by_key["external:Movie.ai-bilingual-chs-eng.chi.srt"])
        is None
    )
    assert tasks._text_source_language(row, by_key["external:Movie.chs.eng.srt"]) is None
    assert tasks._text_source_language(row, by_key["external:Movie.双语.eng.srt"]) is None
    assert tasks._text_source_language(row, by_key["external:Movie.srt"]) is None


async def test_e2e_text_track_bilingual_generates_srt_preserving_source_and_cleans_checkpoint(
    tmp_path: Path, monkeypatch
) -> None:
    """端到端文本轨：实际落盘 SRT（正反行序 + 非匹配回退）并验证断点在写盘后被清理。"""
    import contextlib

    video = tmp_path / "Slow.Horses.S06E01.mkv"
    video.write_bytes(b"video")
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(extract, "cache_dir", lambda: cache)
    monkeypatch.setattr(translate, "cache_dir", lambda: cache)

    src_cues = [
        (
            122_000,
            126_500,
            "You put them one on top of the other,\nand you get a tower — isn't that right?",
        ),
        (
            192_000,
            197_200,
            "Would you like a cup of tea, or should I come back in a moment?",
        ),
        *[
            (200_000 + i * 60_000, 203_000 + i * 60_000, f"Dialogue cue #{i}, verbatim!")
            for i in range(58)
        ],
    ]
    eng_srt = tmp_path / "Slow.Horses.S06E01.eng.srt"
    translate.write_srt(src_cues, eng_srt)
    jpn_srt = tmp_path / "Slow.Horses.S06E01.jpn.srt"
    translate.write_srt(
        [(s, e, f"日本語の台詞{i}。") for i, (s, e, _) in enumerate(src_cues)], jpn_srt
    )

    row = LibraryFile(
        id=91,
        library_id=1,
        media_item_id=1,
        file_path=str(video),
        duration_seconds=3800,
        subtitle_streams=[],
        external_subtitles=[
            {"filename": eng_srt.name, "format": "srt", "language": "eng"},
            {"filename": jpn_srt.name, "format": "srt", "language": "jpn"},
        ],
        source="scanned",
    )

    class FakeDb:
        @contextlib.asynccontextmanager
        async def session(self):
            yield None

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "eng"

    async def fake_sync(*_args, **_kwargs):  # noqa: ANN002, ANN003
        return None

    async def fake_refresh(_db, _file_id):  # noqa: ANN001
        return None

    recorded_systems: list[str] = []

    async def fake_build_chat(_session, **_kwargs):  # noqa: ANN001, ANN003
        async def chat(system: str, user: str, call: translate.ChatCall) -> str:
            if call.purpose == "glossary":
                return '{"items": []}'
            recorded_systems.append(system)
            block = _prompt_block(user)
            if "每个 t 必须恰好两行" in system:
                return json.dumps(
                    [{"i": e["i"], "t": f"中文{e['i']}。\nEnglish {e['i']}."} for e in block],
                    ensure_ascii=False,
                )
            return json.dumps(
                [{"i": e["i"], "t": f"中文译文{e['i']}，请看。"} for e in block],
                ensure_ascii=False,
            )

        return chat

    monkeypatch.setattr(tasks, "get_database", lambda: FakeDb())
    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)
    monkeypatch.setattr(tasks, "_build_chat", fake_build_chat)
    monkeypatch.setattr(tasks, "_refresh_subtitle_inventory", fake_refresh)
    monkeypatch.setattr(sync, "sample_sync_score", fake_sync)

    # 1) 英文外挂文本轨 + 正序 chs+eng
    res_fwd = await tasks._run(
        91,
        "chs",
        tasks.GenState(),
        secondary_language="eng",
        source_candidate_key=f"external:{eng_srt.name}",
        cancelled=lambda: False,
    )
    assert res_fwd.ok, res_fwd.message
    assert res_fwd.filename == "Slow.Horses.S06E01.ai-bilingual-chs-eng.chi.srt"
    assert not list(cache.glob("*.checkpoint.json")), "写盘成功后必须清理断点文件"
    parsed_fwd = extract.parse_events(
        (tmp_path / res_fwd.filename).read_text(encoding="utf-8"),
        res_fwd.filename,
        preserve_linebreaks=True,
    )
    assert len(parsed_fwd) == len(src_cues)
    assert parsed_fwd[0] == (
        122_000,
        126_500,
        "中文译文0 请看\n"
        "You put them one on top of the other, and you get a tower — isn't that right?",
    )
    assert parsed_fwd[1] == (
        192_000,
        197_200,
        "中文译文1 请看\n"
        "Would you like a cup of tea, or should I come back in a moment?",
    )

    # 2) 英文外挂文本轨 + 反序 eng+chs
    res_rev = await tasks._run(
        91,
        "eng",
        tasks.GenState(),
        secondary_language="chs",
        source_candidate_key=f"external:{eng_srt.name}",
        cancelled=lambda: False,
    )
    assert res_rev.ok, res_rev.message
    assert res_rev.filename == "Slow.Horses.S06E01.ai-bilingual-eng-chs.eng.srt"
    assert not list(cache.glob("*.checkpoint.json"))
    parsed_rev = extract.parse_events(
        (tmp_path / res_rev.filename).read_text(encoding="utf-8"),
        res_rev.filename,
        preserve_linebreaks=True,
    )
    assert parsed_rev[0] == (
        122_000,
        126_500,
        "You put them one on top of the other, and you get a tower — isn't that right?\n"
        "中文译文0 请看",
    )

    # 3) 日语外挂文本轨（第三语）+ chs+eng → 回退旧双行模型模式
    recorded_systems.clear()
    res_third = await tasks._run(
        91,
        "chs",
        tasks.GenState(),
        secondary_language="eng",
        source_candidate_key=f"external:{jpn_srt.name}",
        cancelled=lambda: False,
    )
    assert res_third.ok, res_third.message
    assert "每个 t 必须恰好两行" in recorded_systems[0]
    parsed_third = extract.parse_events(
        (tmp_path / res_third.filename).read_text(encoding="utf-8"),
        res_third.filename,
        preserve_linebreaks=True,
    )
    assert parsed_third[0][2] == "中文0\nEnglish 0."


def test_monolingual_language_normalization_distinguishes_bcp47_pairs_and_words() -> None:
    """独审回归①：严格区分合法地区/脚本变体、双语语言对与普通带连字符词。"""
    for valid, expected in (
        ("en-US", "eng"),
        ("en-GB", "eng"),
        ("zh-Hans", "chs"),
        ("zh-Hans-CN", "chs"),
        ("zh-Hant-TW", "cht"),
        ("pt-BR", "por"),
        ("es-419", "spa"),
        ("fr-CA", "fre"),
        ("ja-JP", "jpn"),
        ("ko-KR", "kor"),
    ):
        assert translate.normalize_monolingual_language(valid) == expected

    for rejected in (
        "en-fr",
        "en-chs",
        "fr-en",
        "zh-hans-eng",
        "en-route",
        "it-support",
        "pt-1",
        "chi",
        "zh",
        "und",
    ):
        assert translate.normalize_monolingual_language(rejected) is None

    row = _file(
        [
            {"codec": "subrip", "language": "eng", "title": "English Pt-1"},
            {"codec": "subrip", "language": "eng", "title": "En-route Dialogue"},
            {"codec": "subrip", "language": "eng", "title": "en-chs"},
            {"codec": "subrip", "language": "eng", "title": "zh-hans-eng"},
            {"codec": "subrip", "language": "fre", "title": "fr-en"},
        ],
        [
            {"filename": "Movie.en-US.srt", "format": "srt", "language": "eng"},
            {"filename": "Movie.zh-Hans-CN.srt", "format": "srt", "language": "chi"},
            {"filename": "Movie.en-fr.srt", "format": "srt", "language": "eng"},
            {"filename": "Movie.en-chs.srt", "format": "srt", "language": "eng"},
            {"filename": "Movie.fr-en.srt", "format": "srt", "language": "fre"},
            {"filename": "Movie.zh-hans-eng.srt", "format": "srt", "language": "eng"},
            {"filename": "Movie.en-route.srt", "format": "srt", "language": None},
            {"filename": "Movie.it-support.srt", "format": "srt", "language": None},
        ],
    )
    ranked = source.rank_candidates(row, original_language="eng", target_language="__bilingual__")
    by_key = {f"{c.candidate.kind}:{c.candidate.key}": c.candidate for c in ranked}

    assert tasks._text_source_language(row, by_key["embedded:0"]) == "eng"
    assert tasks._text_source_language(row, by_key["embedded:1"]) == "eng"
    assert tasks._text_source_language(row, by_key["embedded:2"]) is None
    assert tasks._text_source_language(row, by_key["embedded:3"]) is None
    assert tasks._text_source_language(row, by_key["embedded:4"]) is None

    assert tasks._text_source_language(row, by_key["external:Movie.en-US.srt"]) == "eng"
    assert tasks._text_source_language(row, by_key["external:Movie.zh-Hans-CN.srt"]) == "chs"
    assert tasks._text_source_language(row, by_key["external:Movie.en-fr.srt"]) is None
    assert tasks._text_source_language(row, by_key["external:Movie.en-chs.srt"]) is None
    assert tasks._text_source_language(row, by_key["external:Movie.fr-en.srt"]) is None
    assert tasks._text_source_language(row, by_key["external:Movie.zh-hans-eng.srt"]) is None
    assert tasks._text_source_language(row, by_key["external:Movie.en-route.srt"]) is None
    assert tasks._text_source_language(row, by_key["external:Movie.it-support.srt"]) is None


def test_content_contradiction_and_interleaved_bilingual_fallback_without_false_positives() -> None:
    """独审回归②：识别标错语种与同时间轴分条交错双语并保守回退，同时不误伤正常单语字幕。"""
    pure_chs = [
        (i * 3000, i * 3000 + 2000, f"今天天气真好，我们去公园散步第{i}次。") for i in range(60)
    ]
    pure_eng = [
        (i * 3000, i * 3000 + 2000, f"The weather is great today, let us walk #{i}.")
        for i in range(60)
    ]
    # 400 条（200 对）偶数步长采样边界：验证交错双语绝不被步长 2 漏检
    interleaved_400 = [
        item
        for i in range(200)
        for item in (
            (i * 4000, i * 4000 + 2500, f"今天天气真好第{i}句。"),
            (i * 4000, i * 4000 + 2500, f"The weather is great line #{i}."),
        )
    ]
    interleaved_pair = [
        (1000, 3000, "你好，世界。"),
        (1000, 3000, "Hello, world."),
    ]
    # 正常字幕偶发外来词/引用不应误判
    normal_eng_with_quote = [
        *pure_eng[:58],
        (200_000, 202_000, "你好世界"),
        (204_000, 206_000, "That's what she said."),
    ]
    normal_chs_with_loanwords = [
        *pure_chs[:57],
        (200_000, 202_000, "OK"),
        (204_000, 206_000, "我在 FBI 工作，认识 John。"),
        (208_000, 210_000, "Thank you very much."),
    ]

    assert translate.resolve_preserved_source_line("chs", "eng", "eng", events=pure_chs) is None
    assert translate.resolve_preserved_source_line("chs", "eng", "chs", events=pure_eng) is None
    assert (
        translate.resolve_preserved_source_line("chs", "eng", "eng", events=interleaved_400) is None
    )
    assert (
        translate.resolve_preserved_source_line("chs", "eng", "chs", events=interleaved_400) is None
    )
    assert (
        translate.resolve_preserved_source_line("chs", "eng", "eng", events=interleaved_pair)
        is None
    )
    assert (
        translate.resolve_preserved_source_line("chs", "eng", "eng", events=normal_eng_with_quote)
        == 1
    )
    assert (
        translate.resolve_preserved_source_line(
            "chs", "eng", "chs", events=normal_chs_with_loanwords
        )
        == 0
    )


async def test_e2e_bilingual_fallback_srt_for_paired_filenames_and_content_contradictions(
    tmp_path: Path, monkeypatch
) -> None:
    """独审端到端核验：语言对文件名、标错语种及同时间轴分条交错双语均走旧模式并产出合法双语 SRT。"""
    import contextlib

    video = tmp_path / "Show.S01E01.mkv"
    video.write_bytes(b"video")
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(extract, "cache_dir", lambda: cache)
    monkeypatch.setattr(translate, "cache_dir", lambda: cache)

    # 1) 双语文件名 en-chs（外挂台账标了 eng，但文件名明确是 en-chs）
    en_chs_srt = tmp_path / "Show.S01E01.en-chs.srt"
    translate.write_srt(
        [(i * 60_000, i * 60_000 + 2500, f"English line #{i}.") for i in range(60)],
        en_chs_srt,
    )
    # 2) eng 标签配纯中文内容（标签与正文明确矛盾）
    eng_pure_chs_srt = tmp_path / "Show.S01E01.eng.srt"
    translate.write_srt(
        [(i * 60_000, i * 60_000 + 2500, f"这是纯中文对白第{i}句。") for i in range(60)],
        eng_pure_chs_srt,
    )
    # 3) chs 标签配纯英文内容（标签与正文明确矛盾）
    chs_pure_eng_srt = tmp_path / "Show.S01E01.chs.srt"
    translate.write_srt(
        [
            (i * 60_000, i * 60_000 + 2500, f"Pure English line #{i}, mislabeled chs.")
            for i in range(60)
        ],
        chs_pure_eng_srt,
    )
    # 4) 同时间轴分条交错中英双语（即使标为 eng）
    interleaved_srt = tmp_path / "Show.S01E01.interleaved.eng.srt"
    interleaved_cues = [
        item
        for i in range(30)
        for item in (
            (i * 120_000, i * 120_000 + 3000, f"交错中文对白第{i}句。"),
            (i * 120_000, i * 120_000 + 3000, f"Interleaved English line #{i}."),
        )
    ]
    translate.write_srt(interleaved_cues, interleaved_srt)

    row = LibraryFile(
        id=92,
        library_id=1,
        media_item_id=1,
        file_path=str(video),
        duration_seconds=3800,
        subtitle_streams=[],
        external_subtitles=[
            {"filename": en_chs_srt.name, "format": "srt", "language": "eng"},
            {"filename": eng_pure_chs_srt.name, "format": "srt", "language": "eng"},
            {"filename": chs_pure_eng_srt.name, "format": "srt", "language": "chi"},
            {"filename": interleaved_srt.name, "format": "srt", "language": "eng"},
        ],
        source="scanned",
    )

    class FakeDb:
        @contextlib.asynccontextmanager
        async def session(self):
            yield None

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "eng"

    async def fake_sync(*_args, **_kwargs):  # noqa: ANN002, ANN003
        return None

    async def fake_refresh(_db, _file_id):  # noqa: ANN001
        return None

    seen_systems: list[str] = []

    async def fake_build_chat(_session, **_kwargs):  # noqa: ANN001, ANN003
        async def chat(system: str, user: str, call: translate.ChatCall) -> str:
            if call.purpose == "glossary":
                return '{"items": []}'
            seen_systems.append(system)
            block = _prompt_block(user)
            assert "每个 t 必须恰好两行" in system, (
                f"应保守回退旧双行模式，实际提示词：{system[:120]}"
            )
            return json.dumps(
                [
                    {"i": e["i"], "t": f"旧模式中文{e['i']}\nLegacy English {e['i']}."}
                    for e in block
                ],
                ensure_ascii=False,
            )

        return chat

    monkeypatch.setattr(tasks, "get_database", lambda: FakeDb())
    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)
    monkeypatch.setattr(tasks, "_build_chat", fake_build_chat)
    monkeypatch.setattr(tasks, "_refresh_subtitle_inventory", fake_refresh)
    monkeypatch.setattr(sync, "sample_sync_score", fake_sync)

    for source_name in (
        en_chs_srt.name,
        eng_pure_chs_srt.name,
        chs_pure_eng_srt.name,
        interleaved_srt.name,
    ):
        seen_systems.clear()
        res = await tasks._run(
            92,
            "chs",
            tasks.GenState(),
            secondary_language="eng",
            source_candidate_key=f"external:{source_name}",
            cancelled=lambda: False,
        )
        assert res.ok, f"{source_name}: {res.message}"
        assert seen_systems and all("每个 t 必须恰好两行" in s for s in seen_systems)
        out_srt = tmp_path / res.filename
        parsed = extract.parse_events(
            out_srt.read_text(encoding="utf-8"), res.filename, preserve_linebreaks=True
        )
        assert len(parsed) == 60
        assert parsed[0][2] == "旧模式中文0\nLegacy English 0."
        assert not list(cache.glob("*.checkpoint.json"))


# ---------------------------------------------------------------------------
# #1361：块内译文顺序偏移/重排与段尾漏句校验、拆块重试与端到端回归
# ---------------------------------------------------------------------------


def _issue_1361_sample_cues() -> list[tuple[int, str, str]]:
    """构造贴近 #1361（《流人》S06E01）的 20 条英中对照台词。"""
    return [
        (
            0,
            "Maybe the shock killed him and he toppled into his roasting pan.",
            "也许休克要了他的命，一头栽进了烤盘里",
        ),
        (
            1,
            "Apparently he was earning a living teaching martial arts.",
            "看来他靠教武术谋生",
        ),
        (2, "He got the break, but", "他手臂断了，不过"),
        (
            3,
            "one broken arm wouldn't stop you opening a door.",
            "一条断臂拦不住你开门",
        ),
        (4, "So why didn't he?", "那他为什么不开门？"),
        (5, "Do we know them? Struan Loy.", "我们认识吗？斯特鲁安",),
        (6, "A divided opinion is true.", "大家看法不一"),
        (7, "Check ledger 42 before noon.", "中午前核对42号账本"),
        (8, "Wait.", "等等"),
        (9, "Catherine, this will have to be quick.", "凯瑟琳，我们得快点"),
        (10, "Is anyone watching the back alley?", "后巷有人盯着吗？"),
        (11, "No.", "没有"),
        (12, "[phone rings] Pick it up.", "[电话铃响] 快接电话"),
        (
            13,
            "He left Slough House at 1984 Baker Road without telling anyone.",
            "他没通知任何人就离开了贝克路1984号的斯劳屋",
        ),
        (14, "Where did he go?", "他去哪儿了？"),
        (15, "Down to the canal.", "去运河边了"),
        (
            16,
            "I would like to hear it from the Park and not another rumor.",
            "我想听总部亲口说，不是又一桩谣言",
        ),
        (17, "New development at pier 18.", "18号码头有新进展"),
        (18, "The boat leaves before the funeral.", "葬礼前船就会开走"),
        (19, "Meet River by the canal bridge tonight.", "今晚在运河桥边见里弗"),
    ]


def test_validate_block_rejects_bilingual_in_block_shift_and_tail_drop() -> None:
    """#1361（非保源双语）：块内译文顺延错位与段尾漏句，即使条数序号完整也必须拒收。"""
    cues = _issue_1361_sample_cues()
    block = [(i, src) for i, src, _ in cues]

    # 对照组：逐条准确对齐必须通过
    aligned_raw = json.dumps(
        [{"i": i, "t": f"{zh}\n{src}"} for i, src, zh in cues],
        ensure_ascii=False,
    )
    aligned = translate._validate_block(aligned_raw, block, "chs", "eng")
    assert len(aligned) == len(block)
    assert aligned[-1] == f"{cues[-1][2]}\n{cues[-1][1]}"

    # 1) 块内整体顺延（拆第 0 条为两条，后续顺延 1 格，段尾第 19 条被挤掉，总条数仍 20）
    shifted_items = [
        {"i": 0, "t": "也许休克要了他的命\nMaybe the shock killed him"},
        {"i": 1, "t": "一头栽进了烤盘里\nAnd he toppled into his roasting pan"},
        *[
            {"i": k, "t": f"{cues[k - 1][2]}\n{cues[k - 1][1]}"}
            for k in range(2, len(cues))
        ],
    ]
    with pytest.raises(ValueError, match="错位|对应|漏"):
        translate._validate_block(
            json.dumps(shifted_items, ensure_ascii=False), block, "chs", "eng"
        )

    # 2) 段尾漏句（前 16 条完全对齐，第 16 条起拆分顺延，段尾第 18/19 条被挤掉）
    tail_dropped_items = [
        *[{"i": i, "t": f"{zh}\n{src}"} for i, src, zh in cues[:16]],
        {"i": 16, "t": "我想听总部亲口说\nI would like to hear it from the Park"},
        {"i": 17, "t": "不是又一桩谣言\nAnd not another rumor"},
        {"i": 18, "t": "18号码头有新进展\nNew development at pier 18"},
        {"i": 19, "t": "新线索还在核查\nChecking the new lead now"},
    ]
    with pytest.raises(ValueError, match="段尾|漏|错位|对应"):
        translate._validate_block(
            json.dumps(tail_dropped_items, ensure_ascii=False), block, "chs", "eng"
        )


def test_validate_block_rejects_preserved_source_and_monolingual_shift_and_tail_drop() -> None:
    """#1361（保源双语与单语）：模型只输出单行译文时，块内顺延与段尾漏句同样必须被检出。"""
    cues = _issue_1361_sample_cues()
    block = [(i, src) for i, src, _ in cues]
    glossary = {
        "Struan Loy": "斯特鲁安",
        "Catherine": "凯瑟琳",
        "Slough House": "斯劳屋",
        "River": "里弗",
    }

    # 对照组：保源模式下逐条准确对齐必须通过
    aligned_single_raw = json.dumps(
        [{"i": i, "t": zh} for i, _, zh in cues], ensure_ascii=False
    )
    ok_bilingual = translate._validate_block(
        aligned_single_raw,
        block,
        "chs",
        "eng",
        preserved_source_line=1,
        glossary=glossary,
    )
    assert ok_bilingual[-1] == f"{cues[-1][2]}\n{cues[-1][1]}"

    # 1) 保源双语：前几条拆开顺延 2 格，段尾 18/19 译文被挤掉（英文源行虽由代码保源）
    shifted_zh_items = [
        {"i": 0, "t": "也许休克要了他的命"},
        {"i": 1, "t": "一头栽进了烤盘里"},
        {"i": 2, "t": "看来他靠教武术谋生"},
        {"i": 3, "t": "他手臂断了不过"},
        {"i": 4, "t": "一条断臂"},
        {"i": 5, "t": "拦不住你开门"},
        *[{"i": k, "t": cues[k - 2][2]} for k in range(6, len(cues))],
    ]
    with pytest.raises(translate.BlockAlignmentError, match="错位|对应|漏"):
        translate._validate_block(
            json.dumps(shifted_zh_items, ensure_ascii=False),
            block,
            "chs",
            "eng",
            preserved_source_line=1,
            glossary=glossary,
        )

    # 2) 无术语表、无数字，仅凭长短句结构与问句分布偏移（单语/保源通用）
    no_anchor_cues = [
        (
            0,
            "Maybe the shock killed him and he toppled right into the roasting pan.",
            "也许休克要了他的命，一头栽进了烤盘里",
        ),
        (1, "No.", "不"),
        (2, "Wait.", "等等"),
        (
            3,
            "Apparently he was earning a living teaching martial arts to rich kids.",
            "看来他靠教富家子弟武术谋生",
        ),
        (4, "Why?", "为什么？"),
        (
            5,
            "He never told anyone about the accident or the broken arm.",
            "他从来没跟任何人提过那次意外和断臂",
        ),
        (6, "Stop.", "住手"),
        (7, "Are you sure about that?", "你确定吗？"),
        (
            8,
            "Look at the door handle from the hallway outside the kitchen.",
            "看看厨房外面走廊上的门把手",
        ),
        (9, "Yes.", "是的"),
        (10, "Did he lock it himself?", "是他自己锁上的吗？"),
        (
            11,
            "Nobody walked down the narrow stairs after midnight.",
            "午夜之后没人走过那条窄楼梯",
        ),
        (12, "Fine.", "好吧"),
        (13, "Should we call the office now?", "我们现在要给办公室打电话吗？"),
        (
            14,
            "They left the old wooden boat tied under the dark bridge.",
            "他们把那艘旧木船系在黑漆漆的桥下",
        ),
        (15, "Go.", "走"),
    ]
    no_anchor_block = [(i, src) for i, src, _ in no_anchor_cues]
    no_anchor_aligned = json.dumps(
        [{"i": i, "t": zh} for i, _, zh in no_anchor_cues], ensure_ascii=False
    )
    assert len(translate._validate_block(no_anchor_aligned, no_anchor_block, "chs")) == 16

    no_anchor_shifted = [
        {"i": 0, "t": "也许休克要了他的命"},
        {"i": 1, "t": "一头栽进了烤盘里"},
        *[{"i": k, "t": no_anchor_cues[k - 2][2]} for k in range(2, len(no_anchor_cues))],
    ]
    with pytest.raises(translate.BlockAlignmentError, match="错位|对应|漏"):
        translate._validate_block(
            json.dumps(no_anchor_shifted, ensure_ascii=False),
            no_anchor_block,
            "chs",
        )


def test_check_block_alignment_distinguishes_shift_tail_drop_and_valid_asr_fixes() -> None:
    """#1361：分别验证逐 cue 对应与段尾覆盖，且合法 ASR 纠错/意译不误报。"""
    cues = _issue_1361_sample_cues()
    sources = [src for _, src, _ in cues]
    glossary = {
        "Struan Loy": "斯特鲁安",
        "Catherine": "凯瑟琳",
        "Slough House": "斯劳屋",
        "River": "里弗",
    }

    # 1) 正向对照：允许合理 ASR 纠错与微调措辞，不误报
    valid_bilingual = [f"{zh}\n{src}" for _, src, zh in cues]
    valid_bilingual[16] = (
        "我想听总部亲口说，不是小道消息\n"
        "I would like to hear it from the Park and not another rumor."
    )
    res_ok = validate.check_block_alignment(
        sources, valid_bilingual, target_language="chs", secondary_language="eng", glossary=glossary
    )
    assert res_ok.ok

    # 2) 段尾漏句独立检出：前 18 条完整对齐，仅段尾 2 条被挤掉
    tail_only_dropped = [
        *[f"{zh}\n{src}" for _, src, zh in cues[:18]],
        "这事还在跟进\nStill following up on that case.",
        "回头再联系\nLet us talk again later today.",
    ]
    res_tail = validate.check_block_alignment(
        sources,
        tail_only_dropped,
        target_language="chs",
        secondary_language="eng",
        glossary=glossary,
    )
    assert not res_tail.ok
    assert set(res_tail.missing_tail_indices) == {18, 19}

    # 3) 保源双语模式下仅段尾 2 个锚点丢失（前段锚点正常保留）→ 检出段尾漏句
    preserved_tail_drop = [
        *[f"{zh}\n{src}" for _, src, zh in cues[:17]],
        f"事情有新变化\n{cues[17][1]}",  # 丢掉 18
        f"他们明天出发\n{cues[18][1]}",
        f"晚上再联系吧\n{cues[19][1]}",  # 丢掉 River/里弗
    ]
    res_preserved_tail = validate.check_block_alignment(
        sources,
        preserved_tail_drop,
        target_language="chs",
        secondary_language="eng",
        preserved_source_line=1,
        glossary=glossary,
    )
    assert not res_preserved_tail.ok
    assert 19 in res_preserved_tail.missing_tail_indices

    # 4) 提示词明确禁止跨序号拆分/顺延与 ASR 跨条重排
    asr_ctx = translate.FilmContext(
        title="流人", year=2026, genres=["剧情"], overview=None, asr_source=True
    )
    prompt = translate.system_prompt(asr_ctx, glossary, "chs", "eng", preserved_source_line=1)
    assert "不要把一条拆到相邻条" in prompt
    assert "严禁跨序号挪动、顺延或挤掉段尾条目" in prompt
    assert "不得跨条重排断句" in prompt


async def test_translate_persistent_misalignment_respects_split_cap_and_aborts(
    tmp_path: Path, monkeypatch
) -> None:
    """#1361：持续错位不得静默放行，且拆块调用次数受 1+2+4 封顶约束并触发熔断。"""
    monkeypatch.chdir(tmp_path)
    base = _issue_1361_sample_cues()
    events = [
        (idx * 3000, idx * 3000 + 2500, base[idx % len(base)][1])
        for idx in range(50)
    ]
    zh_by_idx = {idx: base[idx % len(base)][2] for idx in range(50)}
    calls = {"n": 0}

    async def always_shifted_chat(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            return '{"items": []}'
        calls["n"] += 1
        block = _prompt_block(user)
        # 无论块多小，始终顺延 1 格并挤掉段尾，模拟持续错位模型
        shifted = [
            {"i": block[0]["i"], "t": f"也许休克要了他的命\n{block[0]['s'].split()[0]} shock"},
            *[
                {
                    "i": block[pos]["i"],
                    "t": f"{zh_by_idx[block[pos - 1]['i']]}\n{block[pos - 1]['s']}",
                }
                for pos in range(1, len(block))
            ],
        ]
        return json.dumps({"items": shifted}, ensure_ascii=False)

    with pytest.raises(translate.TranslationAborted) as captured:
        await translate.translate_events(
            always_shifted_chat,
            events,
            CTX,
            "chs",
            file_id=13612,
            secondary_language="eng",
            source_language=None,  # 非保源双语，测试双行持续错位
        )
    assert calls["n"] <= 1 + 2 + 4
    assert captured.value.failed_block_truncated is False


async def test_translate_non_preserved_bilingual_recovers_from_shift_by_splitting(
    tmp_path: Path, monkeypatch
) -> None:
    """#1361（非保源双语）：未知语种源发生大块顺延与段尾漏句时自动拆块恢复对齐。"""
    monkeypatch.chdir(tmp_path)
    base = _issue_1361_sample_cues()
    events = [
        (idx * 3000, idx * 3000 + 2500, base[idx % len(base)][1])
        for idx in range(50)
    ]
    zh_by_idx = {idx: base[idx % len(base)][2] for idx in range(50)}
    sizes: list[int] = []

    async def chat(system: str, user: str, call: translate.ChatCall) -> str:
        if call.purpose == "glossary":
            return '{"items": []}'
        block = _prompt_block(user)
        sizes.append(len(block))
        if len(block) > 25:
            shifted = [
                {"i": block[0]["i"], "t": "也许休克要了他的命\nMaybe the shock killed him"},
                {"i": block[1]["i"], "t": "一头栽进了烤盘里\nAnd he toppled into his roasting pan"},
                *[
                    {
                        "i": block[pos]["i"],
                        "t": f"{zh_by_idx[block[pos - 1]['i']]}\n{block[pos - 1]['s']}",
                    }
                    for pos in range(2, len(block))
                ],
            ]
            return json.dumps({"items": shifted}, ensure_ascii=False)
        return json.dumps(
            {
                "items": [
                    {"i": e["i"], "t": f"{zh_by_idx[e['i']]}\n{e['s']}"}
                    for e in block
                ]
            },
            ensure_ascii=False,
        )

    out, stats = await translate.translate_events(
        chat,
        events,
        CTX,
        "chs",
        file_id=13613,
        secondary_language="eng",
        source_language=None,
    )
    assert stats.failed_blocks == 0
    assert stats.validation_retries == 1
    assert sizes == [50, 25, 25]
    assert out[-1] == (events[-1][0], events[-1][1], f"{zh_by_idx[49]}\n{events[-1][2]}")


async def test_e2e_translate_splits_and_recovers_from_misaligned_block(
    tmp_path: Path, monkeypatch
) -> None:
    """#1361 端到端：50 条大块发生块内顺延与段尾漏句时自动校验拒收、拆块重译并落盘对齐 SRT。"""
    import contextlib

    video = tmp_path / "Slow.Horses.S06E01.mkv"
    video.write_bytes(b"video")
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(extract, "cache_dir", lambda: cache)
    monkeypatch.setattr(translate, "cache_dir", lambda: cache)

    base = _issue_1361_sample_cues()
    # 拼出 60 条（块 0 = 50 条，块 1 = 10 条），模拟真实整集分块与完整度门禁
    full_pairs: list[tuple[int, int, str, str]] = []
    for idx in range(60):
        _, src_tpl, zh_tpl = base[idx % len(base)]
        tag = idx + 100
        src = f"{src_tpl} [{tag}]" if idx % 5 == 0 else src_tpl
        zh = f"{zh_tpl} [{tag}]" if idx % 5 == 0 else zh_tpl
        full_pairs.append((idx * 60_000, idx * 60_000 + 3000, src, zh))

    asr_srt = tmp_path / "Slow.Horses.S06E01.asr.eng.srt"
    translate.write_srt([(s, e, src) for s, e, src, _ in full_pairs], asr_srt)

    row = LibraryFile(
        id=13611,
        library_id=1,
        media_item_id=1,
        file_path=str(video),
        duration_seconds=3800,
        subtitle_streams=[],
        external_subtitles=[
            {"filename": asr_srt.name, "format": "srt", "language": "eng", "title": "asr"},
        ],
        source="scanned",
    )

    class FakeDb:
        @contextlib.asynccontextmanager
        async def session(self):
            yield None

    async def fake_load_row(_session, _file_id):  # noqa: ANN001
        return row

    async def fake_context(_session, _row):  # noqa: ANN001
        return CTX, "eng"

    async def fake_sync(*_args, **_kwargs):  # noqa: ANN002, ANN003
        return None

    async def fake_refresh(_db, _file_id):  # noqa: ANN001
        return None

    requested_sizes: list[int] = []
    zh_by_idx = {idx: zh for idx, (_, _, _, zh) in enumerate(full_pairs)}

    async def fake_build_chat(_session, **_kwargs):  # noqa: ANN001, ANN003
        async def chat(system: str, user: str, call: translate.ChatCall) -> str:
            if call.purpose == "glossary":
                return json.dumps(
                    {
                        "items": [
                            {"src": "Struan Loy", "dst": "斯特鲁安"},
                            {"src": "Catherine", "dst": "凯瑟琳"},
                            {"src": "Slough House", "dst": "斯劳屋"},
                            {"src": "River", "dst": "里弗"},
                        ]
                    },
                    ensure_ascii=False,
                )
            block = _prompt_block(user)
            requested_sizes.append(len(block))
            # 模拟 #1361：50 条大块时模型把第 0 条拆成两条导致整块后移、段尾漏句；
            # 拆成 <=25 条子块后能够逐条对齐翻译
            if len(block) > 25:
                shifted = [
                    {"i": block[0]["i"], "t": "也许休克要了他的命"},
                    {"i": block[1]["i"], "t": "一头栽进了烤盘里"},
                    *[
                        {"i": block[pos]["i"], "t": zh_by_idx[block[pos - 1]["i"]]}
                        for pos in range(2, len(block))
                    ],
                ]
                return json.dumps({"items": shifted}, ensure_ascii=False)
            return json.dumps(
                {"items": [{"i": e["i"], "t": zh_by_idx[e["i"]]} for e in block]},
                ensure_ascii=False,
            )

        return chat

    monkeypatch.setattr(tasks, "get_database", lambda: FakeDb())
    monkeypatch.setattr(tasks, "_load_row", fake_load_row)
    monkeypatch.setattr(tasks, "_film_context", fake_context)
    monkeypatch.setattr(tasks, "_build_chat", fake_build_chat)
    monkeypatch.setattr(tasks, "_refresh_subtitle_inventory", fake_refresh)
    monkeypatch.setattr(sync, "sample_sync_score", fake_sync)

    res = await tasks._run(
        13611,
        "chs",
        tasks.GenState(),
        secondary_language="eng",
        source_candidate_key=f"external:{asr_srt.name}",
        cancelled=lambda: False,
    )
    assert res.ok, res.message
    # 块 0（50 条）错位后必须自动拆成 25 + 25 重译，而不是放行错位译文
    assert 50 in requested_sizes and requested_sizes.count(25) == 2

    out_srt = tmp_path / res.filename
    parsed = extract.parse_events(
        out_srt.read_text(encoding="utf-8"), res.filename, preserve_linebreaks=True
    )
    assert len(parsed) == len(full_pairs)
    # 逐条核对时间轴、中文译文与英文原文，尤其是第 0/1 条与段尾第 48/49/59 条
    for idx in (0, 1, 5, 19, 48, 49, 59):
        s, e, src, zh = full_pairs[idx]
        expected_zh = validate.clean_punctuation(zh, "chs")
        assert parsed[idx] == (s, e, f"{expected_zh}\n{src}")

