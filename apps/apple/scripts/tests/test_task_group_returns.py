"""任务组的子任务别写 `return (键, try await 取数())`：优化编译会把它编坏。

Xcode 27.3（Swift 6.4.4）开优化后，`addTask` 里 do / catch 包着的这种写法会让 `for await` 一条都
没收到就结束：iOS 26 上启动就崩（Pure virtual function called），macOS 27 上首页各行全空。元组
前面是字符串这类值时才触发，整数键、先取到局部变量再返回都没事。Debug 不开优化，单元测试全绿
也看不出来（#1462 合入后才发现），所以在源码里拦：先 `let` 再 `return`。
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ("Shared", "MovieClaw", "MovieClawTV", "MovieClawMac")
ADD_TASK = re.compile(r"\baddTask\w*\b[^{\n]*\{")
INLINE_AWAIT = re.compile(r"\breturn\s*\([^()\n]*,[^\n]*\btry\s+await\b")


def risky_returns(source: str) -> list[int]:
    """`addTask` 闭包里「元组内嵌 try await」的 return 所在行号。"""
    lines = []
    for start in ADD_TASK.finditer(source):
        depth, end = 1, start.end()
        while end < len(source) and depth:
            depth += {"{": 1, "}": -1}.get(source[end], 0)
            end += 1
        for hit in INLINE_AWAIT.finditer(source, start.end(), end):
            lines.append(source.count("\n", 0, hit.start()) + 1)
    return lines


class TaskGroupReturnTests(unittest.TestCase):
    def test_detects_the_miscompiled_form(self):
        self.assertEqual(
            risky_returns(
                "group.addTask {\n"
                "    do { return (key, try await fetch()) }\n"
                "    catch { return (key, nil) }\n"
                "}\n"
            ),
            [2],
        )
        self.assertEqual(
            risky_returns(
                "group.addTask {\n    do { let v = try await fetch(); return (key, v) }\n}\n"
                "Task { do { return (key, try await fetch()) } }\n"
            ),
            [],
        )

    def test_no_task_group_child_returns_an_inline_await(self):
        hits = [
            f"{path.relative_to(ROOT)}:{line}"
            for folder in SOURCES
            for path in sorted((ROOT / folder).rglob("*.swift"))
            for line in risky_returns(path.read_text())
        ]
        self.assertEqual(hits, [], "先用 let 取到结果再 return（原因见本文件开头）")


if __name__ == "__main__":
    unittest.main()
