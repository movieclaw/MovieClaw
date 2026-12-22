"""小模型推理层——片名/年份/季集/双轴分类的抽取实现。

模型是 ml/ 目录训练的多任务 ONNX（共享编码器 + token BIO 头 + media/content
两个分类头，基座 chinese-lert-small，int8 量化，CPU 单条约 3ms）。本模块是它
在主项目里的唯一消费点，设计约束：

- **模型只圈 span，数值由确定性代码解析**（"第三季"→3、"E01-E06"→[1..6]），
  绝不让模型直接产出数字；
- **置信度门槛**：span 内 token 的平均置信度低于阈值即丢弃——宁缺毋滥，与
  enrich 层"绝不返回猜测值"的铁律一致；
- **优雅缺席**：模型文件不存在时打一次中文警告后禁用，相关字段保持空值，
  服务照常启动（部署者可稍后补模型文件）。

模型文件目录（默认 ``data/models/torrent-ner``，可用环境变量 MOVIECLAW_NER_DIR
覆盖）需包含：model.int8.onnx、tokenizer.json、labels.json——由
``ml/torrent_ner/export.py`` 一次性产出，发布走 GitHub Release。
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

logger = logging.getLogger("movieclaw_enrich")

# span 平均置信度低于此值即丢弃（softmax 概率）；分类头低于此值输出未知
_MIN_SPAN_PROB = 0.5
_MIN_CLS_PROB = 0.5

# 号码守卫（沿袭原季集提取器的取值边界）：越界视为误命中
_MAX_SEASON = 100
_MAX_EPISODE = 1900
_MAX_EPISODE_SPAN = 500

_CN_DIGITS = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_NUM_RE = re.compile(r"[0-9]{1,4}|[一二两三四五六七八九十]{1,3}")
_RANGE_SEP_RE = re.compile(r"[-~至到]")
_YEAR_RE = re.compile(r"(?<!\d)(18|19|20)\d{2}(?!\d)")
_CJK_RE = re.compile(r"[\u3400-\u9fff]")

# span 规范化只作用于号码类字段（片名 span 不能动外边界，只合并零间隙跨轴碎裂段）
_NUMERIC_FIELDS = {"YEAR", "SEASON", "EPISODE", "EPISODE_TOTAL"}
_TITLE_FIELDS = {"TITLE_ZH", "TITLE_EN"}
# 片名合并不得跨越的显式分隔符/括号边界
_TITLE_BOUNDARY_CHARS = frozenset("/|丨｜[]【】()（）")
# 跨轴零间隙拼接的标点胶水（如 "Re：" + "從零開始的異世界生活"、"86-" + "不存在的战区"）
_TITLE_GLUE_CHARS = frozenset(":：·・．-－")
# 同字段相邻 span 之间允许桥接的间隙："S01-S05" 被拆成两段时中间是 "-"/"-S"
_RANGE_GAP_RE = re.compile(r"[\s\-~至到]{1,2}[SsEePp]{0,2}")


def model_release_tag() -> str | None:
    """当前生效 NER 模型的 Release tag（如 ``torrent-ner-v2``）。

    读模型目录里的 ``.release-tag`` 记录（镜像构建与应用内模型更新都会写入）；
    老部署没有该文件时返回 None。模型更新必须全量重启才生效，因此进程
    生命周期内该值不变，调用方可放心当常量使用。
    """
    model_dir = Path(os.environ.get("MOVIECLAW_NER_DIR", "data/models/torrent-ner"))
    try:
        tag = (model_dir / ".release-tag").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return tag or None


def _should_merge_title_spans(
    prev_field: str, prev_text: str, next_field: str, next_text: str
) -> bool:
    """判断两个零间隙相邻的片名 span 是否为同一片名被模型切裂的碎片。

    仅合并「确凿是同一片名碎裂」的情形，避免把无空格贴写的双语别名
    （如「流浪地球The Wandering Earth」）误拼成一串：
    - 同轴零间隙紧贴（非法连续 B-）；
    - 跨轴（TITLE_ZH ↔ TITLE_EN）零间隙紧贴，且 TITLE_EN 侧夹带汉字
      （torrent-ner-v3 在繁体番剧名上把「魔都精兵的奴隸」切成 TITLE_ZH「魔都」+
      TITLE_EN「精兵的奴隸」、把「DDDD 惡魔的破壞」切成三段），或接缝处带
      冒号/中点/连字符胶水（如「Re：」+「從零開始的異世界生活」）。
    """
    if not prev_text or not next_text:
        return False
    if prev_text[-1] in _TITLE_BOUNDARY_CHARS or next_text[0] in _TITLE_BOUNDARY_CHARS:
        return False
    if prev_field == next_field:
        return True
    en_text = prev_text if prev_field == "TITLE_EN" else next_text
    if _CJK_RE.search(en_text):
        return True
    return prev_text[-1] in _TITLE_GLUE_CHARS or next_text[0] in _TITLE_GLUE_CHARS


def _normalize_spans(spans: list[tuple], texts: tuple[str, str]) -> list[tuple]:
    """span 规范化：修复模型把号码表达或单个片名切碎的形态。

    1. **区间桥接**（号码类）：同来源段、同字段、间隙形如区间分隔（"-"、"-S"、"至"）
       或间隙为空（分隔符被模型圈进了前一段，如 "S01-"+"S05"）的相邻 span
       合并——"S01-S05" 被拆成两段时，合并后 _parse_numbers 才能看到完整
       区间并展开；合并段置信度取两者较小值（保守）。
    2. **零间隙片名碎裂合并**（片名类，不向外扩界到 O token）：同来源段、间隙为空
       且满足 ``_should_merge_title_spans`` 时合回完整片名，合并后含汉字归
       TITLE_ZH、否则 TITLE_EN，置信度取两者较小值。必须在 ``refine_title_spans``
       前执行，避免末尾单字碎片（如「壞」）先被单字滤噪删掉。
    3. **数字吸附**（号码类）：边界正好切在数字串中间（界内外都是数字）时向外吸满——
       tokenizer 把 "2026" 切成 202+6、模型只标前半时，吸附后才是完整号码。
       边界在字母/量词上绝不吸（"S02E05" 的 E05 左边贴着 02，但 E 不是数字）。
    """
    merged: list[list] = []
    for span in sorted(spans, key=lambda s: (s[0], s[2])):
        seq_id, field, start, end, prob = span
        if merged:
            last = merged[-1]
            gap = texts[seq_id][last[3] : start] if last[0] == seq_id else None
            if (
                last[0] == seq_id
                and last[1] == field
                and field in _NUMERIC_FIELDS
                and gap is not None
                and (gap == "" or _RANGE_GAP_RE.fullmatch(gap))
            ):
                last[3] = end
                last[4] = min(last[4], prob)
                continue
            if (
                last[0] == seq_id
                and last[1] in _TITLE_FIELDS
                and field in _TITLE_FIELDS
                and gap == ""
                and _should_merge_title_spans(
                    last[1],
                    texts[seq_id][last[2] : last[3]],
                    field,
                    texts[seq_id][start:end],
                )
            ):
                last[3] = end
                last[1] = (
                    "TITLE_ZH" if _CJK_RE.search(texts[seq_id][last[2] : end]) else "TITLE_EN"
                )
                last[4] = min(last[4], prob)
                continue
        merged.append([seq_id, field, start, end, prob])

    for span in merged:
        seq_id, field, start, end = span[0], span[1], span[2], span[3]
        if field not in _NUMERIC_FIELDS:
            continue
        source = texts[seq_id]
        while start > 0 and source[start].isdigit() and source[start - 1].isdigit():
            start -= 1
        while end < len(source) and source[end - 1].isdigit() and source[end].isdigit():
            end += 1
        span[2], span[3] = start, end
    return [tuple(s) for s in merged]


def _to_int(text: str) -> int | None:
    """'12' / '十二' / '二十' / '五' → int；无法解析返回 None。"""
    if text.isdigit():
        return int(text)
    if "十" in text:
        tens_part, _, units_part = text.partition("十")
        if tens_part and tens_part not in _CN_DIGITS:
            return None
        if units_part and units_part not in _CN_DIGITS:
            return None
        tens = _CN_DIGITS.get(tens_part, 1) if tens_part else 1
        return tens * 10 + (_CN_DIGITS.get(units_part, 0) if units_part else 0)
    return _CN_DIGITS.get(text)


def _parse_numbers(span_text: str, *, max_value: int, cap: int) -> list[int]:
    """把一个 span 文本解析成号码列表；两个号码夹区间分隔符时展开区间。"""
    matches = list(_NUM_RE.finditer(span_text))
    values = [v for m in matches if (v := _to_int(m.group())) is not None and 0 < v <= max_value]
    if len(matches) == 2 and len(values) == 2:
        between = span_text[matches[0].end() : matches[1].start()]
        if _RANGE_SEP_RE.search(between):
            start, end = values
            if start <= end and end - start + 1 <= cap:
                return list(range(start, end + 1))
            return []
    return values


class _NerModel:
    """ONNX 会话 + tokenizer 的惰性单例（线程安全，加载失败只警告一次）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded = False
        self._session = None
        self._tokenizer = None
        self._meta: dict = {}

    def _load(self) -> None:
        model_dir = Path(os.environ.get("MOVIECLAW_NER_DIR", "data/models/torrent-ner"))
        onnx_path = model_dir / "model.int8.onnx"
        if not onnx_path.exists():
            logger.warning(
                "未找到种子名抽取模型（%s），片名/年份/季集字段将保持空值。"
                "请从项目 Release 下载模型文件放入该目录后重启。", onnx_path
            )
            return
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            self._meta = json.loads((model_dir / "labels.json").read_text(encoding="utf-8"))
            self._tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
            self._tokenizer.enable_truncation(max_length=int(self._meta.get("max_length", 256)))
            options = ort.SessionOptions()
            options.intra_op_num_threads = 1  # 短序列单线程最快，也避免与事件循环抢核
            self._session = ort.InferenceSession(
                str(onnx_path), options, providers=["CPUExecutionProvider"]
            )
            logger.info("种子名抽取模型已加载：%s", onnx_path)
        except Exception:
            self._session = None
            logger.exception("种子名抽取模型加载失败，相关字段将保持空值")

    def get(self):
        if not self._loaded:
            with self._lock:
                if not self._loaded:
                    self._load()
                    self._loaded = True
        return self._session, self._tokenizer, self._meta


_MODEL = _NerModel()


def _softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    e = np.exp(x - x.max(axis=axis, keepdims=True))
    return e / e.sum(axis=axis, keepdims=True)


def _decode_spans(labels: list[str], probs, ids, offsets, sequence_ids) -> list[tuple]:
    """token 级 BIO 解码成 (来源段, 字段, span文本区间, 平均置信度)。

    实体 = 连续的 B-/I- token 段，字符区间取首 token 起点到末 token 终点——
    不能逐字符涂色再解码：空格不属于任何 token，会把含空格实体拦腰切断。
    I- 接不上前段（非法 BIO）按新实体起点处理（确定性修复）。
    """
    runs: list[list] = []
    current: list | None = None
    for i, seq_id in enumerate(sequence_ids):
        start, end = offsets[i]
        if seq_id is None or start == end:
            current = None
            continue
        tag = labels[ids[i]]
        if tag == "O":
            current = None
            continue
        field = tag[2:]
        prob = float(probs[i, ids[i]])
        if tag.startswith("I-") and current and current[0] == seq_id and current[1] == field:
            current[3] = end
            current[4].append(prob)
        else:
            current = [seq_id, field, start, end, [prob]]
            runs.append(current)
    return [
        (seq_id, field, start, end, sum(p) / len(p))
        for seq_id, field, start, end, p in runs
    ]


# 推理结果缓存条数。同一进程内模型不变，同输入必同输出，缓存永不失真。
# 命中场景都是高频重复：种子同步每个 tick 重复观测首页的已知种子、媒体库
# 扫描对同一目录名跨文件反复推理、用户重复搜索同一批结果。单条推理在弱
# 机型上可达几十毫秒，命中后变成微秒级查表。条目是两段短文本 + 小字典，
# 4096 条约几 MB 内存。
_INFER_CACHE_SIZE = 4096


def extract_with_model(title: str, subtitle: str = "") -> dict[str, object]:
    """双段联合推理，返回 TorrentAttrs 对应字段的部分字典（模型缺席返回空字典）。

    结果经进程内 LRU 缓存（见 ``_INFER_CACHE_SIZE``）。出口对字典和其中的
    列表做拷贝：调用方会就地改写返回值（enrich 的护栏否决会 pop 能力位、
    替换语言列表），不能让这些改写污染缓存。
    """
    session, _tokenizer, _meta = _MODEL.get()
    if session is None:
        return {}  # 模型缺席时不占缓存：空结果没有复用价值
    fields = _extract_cached(title, subtitle or "")
    return {
        key: list(value) if isinstance(value, list) else value
        for key, value in fields.items()
    }


@lru_cache(maxsize=_INFER_CACHE_SIZE)
def _extract_cached(title: str, subtitle: str) -> dict[str, object]:
    session, tokenizer, meta = _MODEL.get()
    if session is None:
        return {}

    enc = tokenizer.encode(title, subtitle or " ")
    inputs = {
        "input_ids": np.array([enc.ids], dtype=np.int64),
        "attention_mask": np.array([enc.attention_mask], dtype=np.int64),
        "token_type_ids": np.array([enc.type_ids], dtype=np.int64),
    }
    span_logits, media_logits, content_logits = session.run(None, inputs)
    span_probs = _softmax(span_logits[0])
    pred_ids = span_probs.argmax(axis=-1)

    texts = (title, subtitle or "")
    spans = [
        s
        for s in _decode_spans(
            meta["labels"], span_probs, pred_ids, enc.offsets, enc.sequence_ids
        )
        if s[4] >= _MIN_SPAN_PROB and s[0] <= 1
    ]
    spans = _normalize_spans(spans, texts)

    # 片名 span 的分隔符结构精修（structure.py：金标实测 0.1% 跨界的统计背书，
    # 跨界切割/段首标签剥离/尾部句号版本词修剪——只收缩不扩展）
    from movieclaw_enrich.structure import refine_title_spans, title_candidates

    title_groups: dict[tuple, list] = {}
    other_spans: list[tuple] = []
    for span in spans:
        if span[1] in ("TITLE_ZH", "TITLE_EN"):
            title_groups.setdefault((span[0], span[1]), []).append(span)
        else:
            other_spans.append(span)
    for (seq_id, field), group in title_groups.items():
        prob = min(s[4] for s in group)  # 精修后的组置信度保守取最小值
        other_spans.extend(
            (seq_id, field, start, end, prob)
            for start, end in refine_title_spans(texts[seq_id], [(s[2], s[3]) for s in group])
        )
    spans = sorted(other_spans, key=lambda s: (s[0], s[2]))

    by_field: dict[str, list[str]] = {}
    year_candidates: list[tuple[int, float, str]] = []  # (来源段, 置信度, span 文本)
    for seq_id, field, start, end, prob in spans:
        source = texts[seq_id]
        if field == "YEAR":
            # 老规则的两条实证守卫，作为模型输出的确定性护栏保留：
            # 紧贴 CJK 的数字是片名一部分（请回答1988）；跟量词的是期号/集号。
            # after 必须非空才做量词判断——空串是任何字符串的子串，不加这个
            # 条件会把位于文本末尾的年份全部误杀（"... | 2026"）
            before = source[start - 1] if start > 0 else ""
            after = source[end] if end < len(source) else ""
            if _CJK_RE.match(before) or (after and after in "期集话話回季"):
                # 守卫否决必须可观测：怀疑误杀时开 DEBUG 日志核对
                logger.debug("YEAR 守卫否决 %r（前=%r 后=%r）", source[start:end], before, after)
                continue
        text = source[start:end].strip()
        if not text:
            continue
        if field == "YEAR":
            year_candidates.append((seq_id, prob, text))
        elif text not in by_field.setdefault(field, []):
            by_field[field].append(text)

    result: dict[str, object] = {}
    for field, key in (("TITLE_ZH", "titles_zh"), ("TITLE_EN", "titles_en")):
        titles = by_field.get(field, [])
        if len(titles) > 1:
            # 单字符"别名"几乎必是模型碎片（"金部长"碎成 '金'/'长'）：
            # 已有更长片名时丢弃；真正的单字片名（《影》）通常是唯一主名，保留
            titles = [t for t in titles if len(t) > 1] or titles
        if titles:
            result[key] = titles

    # 多个 YEAR 候选的确定性抉择：主标题优先于副标题，同段内取模型置信度
    # 最高的——片名自带年份时（"2001.A.Space.Odyssey.1968"）模型会把两个
    # 年份都圈出来，但对假年份的置信度显著更低，按置信度即可分辨
    for _seq_id, _prob, span_text in sorted(year_candidates, key=lambda c: (c[0], -c[1])):
        m = _YEAR_RE.search(span_text)
        if m:
            result["year"] = int(m.group())
            break

    seasons: list[int] = []
    for span_text in by_field.get("SEASON", []):
        seasons.extend(_parse_numbers(span_text, max_value=_MAX_SEASON, cap=_MAX_SEASON))
    if seasons:
        result["seasons"] = sorted(set(seasons))

    episodes: list[int] = []
    for span_text in by_field.get("EPISODE", []):
        episodes.extend(
            _parse_numbers(span_text, max_value=_MAX_EPISODE, cap=_MAX_EPISODE_SPAN)
        )
    if episodes:
        result["episodes"] = sorted(set(episodes))

    # 总集数：episodes_total 记数值 + complete 置真，仅此而已——**不展开**
    # 成 episodes=[1..N]。提取层只输出观测值：种子名写的是"全20集"，不是
    # "第1集到第20集"；覆盖范围如何解释是消费方的业务（matcher 把
    # "有季无集 + complete" 判为整季 pack，前端把 complete 视为含任意一集）。
    for span_text in by_field.get("EPISODE_TOTAL", []):
        totals = _parse_numbers(span_text, max_value=_MAX_EPISODE_SPAN, cap=1)
        result["complete"] = True
        if totals:
            result["episodes_total"] = totals[0]
        break

    media_probs = _softmax(media_logits[0])
    if float(media_probs.max()) >= _MIN_CLS_PROB:
        media = meta["media_types"][int(media_probs.argmax())]
        # 语义映射：series→tv 对齐既有枚举；other=非影视 → None（不标注）
        result["media_type"] = {"movie": "movie", "series": "tv"}.get(media)

    content_probs = _softmax(content_logits[0])
    if float(content_probs.max()) >= _MIN_CLS_PROB:
        content = meta["content_types"][int(content_probs.argmax())]
        if content != "other":  # other 是残差项，不算"观测到特殊题材"
            result["content_type"] = content

    # 字幕/音轨声明两轴（模型 v2+ 才有这两类标签；R9 等旧模型的 labels.json
    # 不含它们，能力位为 False，调用方回落正则通道）。语义与政策全部在
    # lang_decl 微解析器：模型只圈"哪段在谈字幕/音轨"，简繁映射、否定裁决、
    # 泛称政策都是可单测的纯代码
    if any(label == "B-SUBTITLE" for label in meta["labels"]):
        from movieclaw_enrich.lang_decl import parse_declarations

        decl = parse_declarations(
            by_field.get("SUBTITLE", []), by_field.get("AUDIO", [])
        )
        result.update(decl)
        result["subtitle_decl_supported"] = True

    # 候选别名：副标题里"像片名但模型没抽出"的分段——漏抽/字段混淆的保险层，
    # 只供 TMDB 匹配降级查询，不作片名展示（误报由匹配环节自然淘汰）
    known_titles = list(result.get("titles_zh", [])) + list(result.get("titles_en", []))
    candidates = title_candidates(subtitle or "", known_titles)
    if candidates:
        result["title_candidates"] = candidates

    return result
