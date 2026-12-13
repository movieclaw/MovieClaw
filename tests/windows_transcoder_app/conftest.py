"""转码器应用外壳（app/）的单元测试：纯标准库逻辑层，不需要显卡、GUI，CI 在 Linux 上跑。

托盘与窗口（tray.py / window.py）是薄界面，不在这里测——它们消费的每一个状态与动作
都在 model 的测试里覆盖。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

WORKER_DIR = Path(__file__).resolve().parents[2] / "windows" / "MovieClawTranscoder"
for path in (str(WORKER_DIR), str(WORKER_DIR / "app"), str(Path(__file__).resolve().parent)):
    if path not in sys.path:
        sys.path.insert(0, path)

from movieclaw_transcoder import i18n  # noqa: E402


@pytest.fixture(autouse=True)
def _default_test_locale(monkeypatch: pytest.MonkeyPatch) -> None:
    """历史单测断言中文文案：统一将测试默认环境钉在 zh-Hans（专门的 i18n 单测可自行改写）。"""
    monkeypatch.setenv("MOVIECLAW_TRANSCODER_LANG", "zh-Hans")
    i18n.set_language("auto")
