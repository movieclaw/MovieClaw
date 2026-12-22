"""mclaw 工具：模型操作 movieclaw 产品本身的唯一入口。

设计（docs/design/agent-cli-integration.md）：
- 独立工具而非 bash 捎带——模型在「选工具」层直接看见产品操作入口，
  description 只讲工具怎么调，一级服务目录由 API 层从 spec 渲染进系统提示词的
  <mclaw_service> 段（防漂移）；
- 参数面最小：args 单字符串 + 可选 timeout。mclaw 自身就是完整的参数体系
  （--help 齐全、错误带 hint），工具层不重复建模；
- shlex 解析后以 argv 直接执行，不经 shell——无管道/变量展开，注入面为零；
  令牌只注入本工具子进程，bash 环境里拿不到（泄漏面收窄）；
- handler 硬闸：会话开始/继续/重试/跟随（递归）、login/logout 与 --server 直接拒绝；
- 退出码语义标注：结果尾部按退出码契约附一行中文解读，模型从工具结果
  本身就能学会正确的下一步（运行时教学，不占 description）。
"""

from __future__ import annotations

import asyncio
import os
import shlex
import shutil
from collections.abc import Callable
from pathlib import Path

from movieclaw_agent.toolkit import AgentTool
from movieclaw_agent.tools.bash import _kill_process_group, _spawn_reapable, _truncate_tail
from movieclaw_llm import ToolDefinition

_DEFAULT_TIMEOUT = 300.0

#: mclaw 二进制的位置。容器里由 entrypoint 解析后用 MOVIECLAW_CLI_BIN 显式给出
#: （应用内更新装了新版就指向 overlay 里的那份，否则指向镜像基线）；
#: /usr/local/bin/mclaw 是同一份解析结果的软链，兜底用。
#: 开发机上用 MOVIECLAW_CLI_BIN 指向 `go build` 的产物即可。
_CLI_BIN_ENV = "MOVIECLAW_CLI_BIN"
_DEFAULT_CLI_BIN = "/usr/local/bin/mclaw"


def _cli_binary() -> str:
    """定位 mclaw 可执行文件。

    找不到时给出可读结论：这是部署产物不完整（镜像没带 CLI），不是模型
    用错了参数——错误文案要让自部署用户知道该重新部署而不是改配置。
    """
    path = os.environ.get(_CLI_BIN_ENV) or _DEFAULT_CLI_BIN
    if not Path(path).is_file():
        found = shutil.which("mclaw")
        if found:
            return found
        raise ValueError(
            f"找不到 mclaw 可执行文件（{path}）。这通常是镜像或安装包不完整，"
            f"请更新到新版镜像后重新部署；开发环境可用 {_CLI_BIN_ENV} 指定路径。"
        )
    return path


# 退出码 → 给模型的下一步指引（与 cli/internal/clierr 的退出码契约一致）
_EXIT_CODE_NOTES = {
    1: "业务错误——原因与建议见 stderr",
    2: "用法错误——先执行对应命令的 --help 纠正参数再试",
    3: "授权失效——不要重试，直接向用户报告",
    4: "无法连接服务器——网络问题，可稍后重试",
    5: "该操作需要确认——核对无误后在参数末尾加 --yes 重跑",
    6: "等待超时，任务仍在后台执行——用对应查询命令轮询进度",
    7: "结果有歧义——stdout 是候选清单，选定后按 stderr 提示重跑",
}

# 硬闸：这些子命令在工具里没有任何合法用途
_BLOCKED = {
    "login": "授权已自动配置，不需要也不允许执行 login/logout（会破坏凭证状态）。",
    "logout": "授权已自动配置，不需要也不允许执行 login/logout（会破坏凭证状态）。",
}

DESCRIPTION = """\
movieclaw 的官方命令行工具。查询或变更 movieclaw 产品状态都用本工具（bash 环境没有授权，\
不要在 bash 里调 mclaw）。授权已自动配置，永远不需要 login。可用服务见系统提示词里的 \
<mclaw_service>。

- 输出即数据：stdout 是 JSON（默认），stderr 是过程提示与错误原因。
- 参数拿不准就先 --help（域级与命令级都有，含示例），不要凭记忆猜参数或取值。
- 列表默认有条数上限、长字段有截断；下结论前确认数据没有被截断（--limit 可调）。
- 带 ⚠ 的命令需要加 --yes 才会执行。
- 扫描/整理/元数据刷新默认阻塞等待完成；预计超过 4 分钟的任务用 --no-wait 启动后\
轮询进度，或调大本工具的 timeout 参数。"""


def make_mclaw_tool(
    workdir: Path,
    extra_env: dict[str, str],
    *,
    check: Callable[[list[str]], None] | None = None,
) -> AgentTool:
    """构建 mclaw 工具。

    extra_env：MOVIECLAW_SERVER / MOVIECLAW_TOKEN——只进本工具的子进程。
    check：执行前再看一眼参数，不许的命令抛 ``ValueError``（媒体库助手的命令白名单）。
    """

    async def handler(args: dict) -> str:
        raw: str = args["args"]
        timeout = float(args.get("timeout") or _DEFAULT_TIMEOUT)
        try:
            argv = shlex.split(raw)
        except ValueError as exc:
            raise ValueError(f"参数串无法解析（引号不配对？）：{exc}") from None
        if not argv:
            raise ValueError('args 不能为空；例如 args="subscriptions list" 或 args="--help"')
        blocked_action = next((arg for arg in argv if arg in _BLOCKED), None)
        if note := _BLOCKED.get(blocked_action or ""):
            raise ValueError(note)
        if any(arg == "--server" or arg.startswith("--server=") for arg in argv):
            raise ValueError("不允许覆盖服务器地址；mclaw 已绑定当前 movieclaw 实例")
        session_action = next(
            (argv[index + 1] for index, arg in enumerate(argv[:-1]) if arg == "session"),
            None,
        )
        if session_action in {"start", "retry", "follow"}:
            raise ValueError(
                f"不能在工具里调用 session {session_action}（禁止递归或嵌套跟随）；"
                "请直接在当前会话完成任务"
            )
        if check is not None:
            check(argv)
        full_transcript = session_action == "get-transcript"

        proc = await _spawn_reapable(
            asyncio.create_subprocess_exec(
                _cli_binary(),
                *argv,
                cwd=workdir,
                env={**os.environ, **extra_env},
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                # 独立进程组：超时/取消时按组击杀，CLI 派生的子进程不会留成孤儿
                start_new_session=True,
            )
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout)
        except TimeoutError:
            _kill_process_group(proc)
            await proc.communicate()
            raise ValueError(
                f"命令执行超时（{timeout:.0f} 秒），已终止；"
                "长任务可用 --no-wait 启动后轮询，或调大 timeout 参数"
            ) from None
        except asyncio.CancelledError:
            # 用户停止运行 / 服务停机：不能让 CLI 子进程留成孤儿继续跑
            _kill_process_group(proc)
            raise

        sections: list[str] = []
        stdout = stdout_b.decode(errors="replace")
        stderr = stderr_b.decode(errors="replace")
        if stdout.strip():
            sections.append(stdout if full_transcript else _truncate_tail(stdout, label="stdout"))
        if stderr.strip():
            sections.append("[stderr]\n" + _truncate_tail(stderr, label="stderr"))
        code = proc.returncode or 0
        if code != 0:
            note = _EXIT_CODE_NOTES.get(code, "")
            sections.append(f"[退出码 {code}{'：' + note if note else ''}]")
        return "\n".join(sections) or "（命令无输出，退出码 0）"

    return AgentTool(
        definition=ToolDefinition(
            name="mclaw",
            description=DESCRIPTION,
            parameters={
                "type": "object",
                "properties": {
                    "args": {
                        "type": "string",
                        "description": "mclaw 后面的完整参数串（不含 mclaw 本身），"
                        "如 'discover list-collections --media-type movie --provider tmdb'、"
                        "'subscriptions list' 或 "
                        "'search torrents \"沙丘2\" --resolution 2160p'",
                    },
                    "timeout": {
                        "type": "number",
                        "description": f"超时秒数（可选，默认 {_DEFAULT_TIMEOUT:.0f}；"
                        "等待长任务时适当调大）",
                    },
                },
                "required": ["args"],
            },
        ),
        handler=handler,
    )
