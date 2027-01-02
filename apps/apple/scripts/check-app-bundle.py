#!/usr/bin/env python3
"""检查编好的 App 包里有没有「一打包就慢」的东西（docs/design/performance.md §3.3）。

文字表（.strings / .stringsdict）必须是二进制：系统 26 上每取一条文字都会重读整张表，
XML 比二进制慢几十倍，首页一刷新就卡（#1465）。这和代码无关，只有看产物才知道。

用法：check-app-bundle.py <App 包或放着 App 包的目录>
"""

import sys
from pathlib import Path


def text_tables(root: Path) -> list[Path]:
    """不是二进制的文字表。"""
    return [
        path
        for path in sorted(root.rglob("*.strings*"))
        if path.suffix in {".strings", ".stringsdict"}
        and path.is_file()
        and path.read_bytes()[:6] != b"bplist"
    ]


def main() -> int:
    root = Path(sys.argv[1])
    if not any(root.rglob("*.strings")):
        print(f"错误：{root} 里一张文字表都没有，路径不对？", file=sys.stderr)
        return 1
    bad = text_tables(root)
    for path in bad:
        print(f"错误：文字表不是二进制：{path.relative_to(root)}", file=sys.stderr)
    if bad:
        print(
            "检查 project.yml 的 STRINGS_FILE_OUTPUT_ENCODING 是否还是 binary（#1465）",
            file=sys.stderr,
        )
        return 1
    print("✅ 文字表都是二进制")
    return 0


if __name__ == "__main__":
    sys.exit(main())
