"""媒体库助手（Apple 客户端的 AI 会话）：真实应用 + 假模型，走完整的 HTTP 链路。

守的是边界：工具和提示词里没有下载、订阅、bash；这个边界跟着会话走，继续、重试、分叉都不变；
命令清单是白名单，绕过写法一律拒绝。
"""

from __future__ import annotations

import asyncio

import pytest
from tests.api.test_agent_im_parity import _CALLS, _RecordingProtocol, world
from tests.api.test_channel_plugin_ntfy import make_client, wait

from movieclaw_agent.tools.mclaw import make_mclaw_tool
from movieclaw_agent.tools.media_ui import TOOL_NAME, make_media_ui_tool
from movieclaw_api.services import library_assistant
from movieclaw_api.services.library_assistant import allowed_operations, check_command
from movieclaw_api.services.spec_catalog import iter_command_operations, load_spec

__all__ = ["_RecordingProtocol", "world"]

_LIBRARY_TOOLS = ["mclaw", TOOL_NAME]


@pytest.fixture
def client(world):  # noqa: F811
    with make_client() as client:
        client.headers["Accept-Language"] = "zh-Hans"
        client.post("/api/v1/auth/bootstrap", json={"username": "admin", "password": "s3cret-pass"})
        created = client.post(
            "/api/v1/llm/providers",
            json={
                "name": "百炼",
                "provider_type": "bailian",
                "api_key": "sk-t",
                "default_model": "qwen3.7-max",
            },
        )
        assert created.status_code == 200, created.text
        yield client


def _idle(client, session_id: str) -> dict:
    def get() -> dict:
        return client.get(f"/api/v1/sessions/{session_id}").json()["data"]

    wait(lambda: not get()["session"]["running"])
    return get()


def _assert_library(call: tuple[str, list[str]]) -> None:
    prompt, tools = call
    assert tools == _LIBRARY_TOOLS
    assert prompt.endswith("</mclaw_service>")
    assert "媒体库助手" in prompt
    for absent in ("后端源码", "运行日志目录", "# 技能", "subscriptions", "torrents", "站点"):
        assert absent not in prompt


def test_library_session_keeps_its_limits_for_life(client) -> None:
    assert client.get("/api/v1/auth/me").json()["data"]["capabilities"]["library_assistant"]

    # App 开一个会话；网页另开一个
    started = client.post("/api/v1/sessions", json={"content": "今晚看什么", "scope": "library"})
    assert started.status_code == 202, started.text
    session_id = started.json()["data"]["session_id"]
    wait(lambda: len(_CALLS) == 1)
    _assert_library(_CALLS[-1])
    detail = _idle(client, session_id)
    assert detail["session"]["owner"] == "library"

    web = client.post("/api/v1/sessions", json={"content": "找沙丘"}).json()["data"]["session_id"]
    wait(lambda: len(_CALLS) == 2)
    assert "bash" in _CALLS[-1][1]
    _idle(client, web)

    # App 的列表只有自己的；网页两个都在
    def ids(query: str) -> set[str]:
        return {s["id"] for s in client.get(f"/api/v1/sessions{query}").json()["data"]}

    assert ids("?scope=library") == {session_id}
    assert ids("") == {session_id, web}

    # 继续（哪怕请求说要全部能力）、改写重问、分叉后再问：边界都不变
    client.post(
        "/api/v1/sessions",
        json={"content": "再推荐一部", "session_id": session_id, "scope": "full"},
    )
    wait(lambda: len(_CALLS) == 3)
    _assert_library(_CALLS[-1])
    detail = _idle(client, session_id)

    first = next(e for e in detail["entries"] if e["type"] == "message")
    retried = client.post(
        f"/api/v1/sessions/{session_id}/retry",
        json={"message_id": first["message_id"], "content": "/skill:x 看什么剧"},
    )
    assert retried.status_code == 202, retried.text
    wait(lambda: len(_CALLS) == 4)
    _assert_library(_CALLS[-1])
    _idle(client, session_id)

    forked = client.post(f"/api/v1/sessions/{session_id}/fork").json()["data"]["session"]
    assert forked["owner"] == "library"
    client.post("/api/v1/sessions", json={"content": "接着聊", "session_id": forked["id"]})
    wait(lambda: len(_CALLS) == 5)
    _assert_library(_CALLS[-1])
    _idle(client, forked["id"])


def test_whitelist_matches_real_commands() -> None:
    """清单里的命令都真实存在（改名、下线时提醒这里跟着改），且不沾下载、订阅和删文件。"""
    real = {op["operation_id"] for op in iter_command_operations(load_spec())}
    assert allowed_operations() <= real
    for operation in allowed_operations():
        for word in ("torrent", "redownload", "purge", "relations", "delete-file", "items.delete"):
            assert word not in operation


@pytest.mark.parametrize(
    "command",
    [
        "library list",
        "library items get 1 3",
        "library items list --library-id 1",
        "library --help",
        "library items --help",
        "search library 雨夜",
        "search titles 沙丘 --provider tmdb",
    ],
)
def test_library_commands_are_allowed(command: str) -> None:
    check_command(command.split())


@pytest.mark.parametrize(
    "command",
    [
        "subscriptions list",
        "search torrents 沙丘",
        "download 1",
        "dl tasks",
        "library items delete 1 3 --yes",
        "library missing redownload --yes",
        "library items relations 1 3",
        "status",
        "--help",
        "--output json subscriptions list",
        "library --output json missing redownload",
        "library --help --help=false missing redownload --yes",
        "library nope",
    ],
)
def test_everything_else_is_refused(command: str, tmp_path) -> None:
    tool = make_mclaw_tool(tmp_path, {}, check=library_assistant.check_command)
    with pytest.raises(ValueError, match="只能用媒体库相关的命令"):
        asyncio.run(tool.handler({"args": command}))


def test_library_cards_have_no_subscription_or_douban() -> None:
    tool = make_media_ui_tool(library=True)
    assert "订阅" not in str(tool.definition)
    run = lambda **args: asyncio.run(tool.handler(args))  # noqa: E731
    assert run(component="title", items=[{"title_ref": "tmdb:movie:1"}]) == "ok"
    with pytest.raises(ValueError, match="未知组件"):
        run(component="subscription", items=[{"subscription_id": 1}])
    with pytest.raises(ValueError, match="只支持 TMDB"):
        run(component="title", items=[{"title_ref": "douban:1"}])
    # 网页会话的那一份不受影响
    assert "subscription_id" in str(make_media_ui_tool().definition.parameters)
