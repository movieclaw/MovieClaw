"""Windows 转码器单元测试：把包目录放进 sys.path。程序是纯标准库，不需要显卡、也不需要 ffmpeg。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "windows" / "MovieClawTranscoder"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from movieclaw_transcoder import i18n  # noqa: E402


@pytest.fixture(autouse=True)
def _default_test_locale(monkeypatch: pytest.MonkeyPatch) -> None:
    """历史单测断言中文文案：统一将测试默认环境钉在 zh-Hans（专门的 i18n 单测可自行改写）。"""
    monkeypatch.setenv("MOVIECLAW_TRANSCODER_LANG", "zh-Hans")
    i18n.set_language("auto")
