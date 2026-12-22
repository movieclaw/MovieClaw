from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Header, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from movieclaw_agent import (
    AgentRunner,
    AgentStartParams,
    AgentTool,
    compact,
    compact_skill_blocks,
    discover_skills,
)
from movieclaw_agent.skills import prepare_skill_invocations, strip_skill_blocks
from movieclaw_api.api.deps import require_login
from movieclaw_api.core.config import get_settings
from movieclaw_api.exceptions import (
    BadRequestException,
    NotFoundException,
    UpstreamServiceException,
)
from movieclaw_api.i18n import t
from movieclaw_api.i18n.stored import render_value, stored_message
from movieclaw_api.schemas.agent import (
    AttachmentUploadView,
    SessionCompactionEntryView,
    SessionContextCompactionView,
    SessionHandoffEntryView,
    SessionMessageAcceptedView,
    SessionMessageEntryView,
    SessionMessageView,
    SessionRenamePayload,
    SessionRetryPayload,
    SessionStartPayload,
    SessionSummary,
    SessionTranscriptView,
    SkillView,
)
from movieclaw_api.schemas.response import ApiResponse, ok
from movieclaw_api.services import demo as demo_service
from movieclaw_api.services import demo_agent
from movieclaw_api.services.agent_attachments import (
    MAX_IMAGE_BYTES,
    compose_user_content,
    extract_attachment_ids,
    get_agent_attachment_store,
    hydrate_images,
)
from movieclaw_api.services.agent_runs import get_agent_run_registry
from movieclaw_api.services.agent_session_recorder import AgentSessionRecorder
from movieclaw_api.services.agent_sessions import (
    SessionCompactionEntry,
    SessionHandoffEntry,
    SessionMessageEntry,
    get_agent_session_store,
    latest_user_model,
    latest_user_thinking_level,
)
from movieclaw_api.services.agent_toolkit import (
    ToolProfile,
    agent_system_prompt,
    get_agent_tools,
    library_tools,
    profile_tools,
    session_profile,
    speaker_member_id,
)
from movieclaw_api.services.auth import Principal
from movieclaw_api.services.library_assistant import LIBRARY_OWNER
from movieclaw_api.services.llm_config import acquire_llm_router
from movieclaw_db.engine import get_session
from movieclaw_db.models.agent_session import AgentSession
from movieclaw_db.repositories.agent_session_repo import (
    AgentSessionRepository,
    is_running,
)
from movieclaw_llm import (
    ChatMessage,
    ContentPart,
    LlmError,
    LlmRouter,
    ModelSettings,
    TextPart,
    ThinkingPart,
)

logger = logging.getLogger("movieclaw_api.agent")

router = APIRouter(prefix="/sessions", tags=["session"])
skills_router = APIRouter(prefix="/skills", tags=["session"])


@skills_router.get(
    "",
    response_model=ApiResponse[list[SkillView]],
    summary="列出可显式调用的 Agent 技能",
    operation_id="skills.list",
    # Web composer 的数据源；Agent 侧技能清单走系统提示词注入，CLI 不需要
    # 这个端点，隐藏避免生成无产品语义的命令
    openapi_extra={"x-cli-hidden": True},
)
async def list_skills() -> ApiResponse[list[SkillView]]:
    """composer 加号菜单的数据源：内置 + 用户两层合并后的技能清单。

    与系统提示词清单同一份发现结果（每次现扫，改技能即生效）；选中某项后
    前端在输入框插入 ``/skill:名字`` 占位符，发送时由服务端展开为技能正文
    （docs/design/agent-skills.md §9）。
    """
    skills = discover_skills(Path(get_settings().agent_skills_dir).resolve())
    return ok(
        [
            SkillView(name=s.name, description=s.description, scope=s.scope)
            for s in sorted(skills, key=lambda s: s.name)
        ]
    )


def _ensure_demo_visible(session_id: str, identity: Principal) -> None:
    """演示站：会话按登录设备隔离（services/demo_agent.py），别人的会话一律当不存在。
    审核账号只看得见自己开的会话。"""
    if not demo_service.is_demo_mode():
        return
    if demo_service.is_review_request():
        visible = session_id in demo_service.review_agent_session_ids()
    else:
        visible = demo_agent.is_visible(session_id, identity)
    if not visible:
        raise NotFoundException(message_key="errors.agent.sessionMissing")


def _scripted_demo() -> bool:
    """公开访客走预设回复的演示模型；审核账号走部署者配好的真实模型与完整工具。"""
    return demo_service.is_demo_mode() and not demo_service.is_review_request()


async def _accept_user_message(
    payload: SessionStartPayload,
    identity: Principal,
    session: AsyncSession,
    *,
    owner: str | None = None,
    tool_profile: ToolProfile = "web",
    instructions: str | None = None,
    max_steps: int | None = None,
) -> ApiResponse[SessionMessageAcceptedView]:
    """持久化一条用户消息、创建后台运行并返回消息编号。

    ``owner`` / ``tool_profile`` / ``instructions`` / ``max_steps`` 给插件驱动 Agent 用
    （services/plugin_agent.py，docs/design/plugin-agent.md）：会话归属、工具档位、
    追加在系统提示词后的说明、步数上限。网页调用全部取默认。

    ``run_id`` 只服务于进程内任务调度、心跳和事件日志，不进入公开协议。
    后续消息的上下文始终从服务端转录重建，调用方无需也不能注入历史。
    """
    # 递归硬闸（docs/design/agent-cli-integration.md §4）：Agent 工作区令牌
    # 不允许再发起新的 Agent 运行——工具层已有软闸，这里是绕过工具（curl 等）
    # 也拦得住的最后防线。放在一切校验/落盘之前。
    if identity.kind == "agent":
        raise BadRequestException(message_key="errors.agent.nestedRunForbidden")

    store = get_agent_session_store()
    repo = AgentSessionRepository(session)

    # 先组装路由器：内部会校验模型供应商是否已配置，未配置时抛 404。必须在任何
    # 会话记录落盘（转录文件 / 索引行）之前完成——否则校验失败时，前端虽然收到
    # 正确的错误提示，磁盘上却已残留一条空会话，下次刷新侧栏会冒出来。
    demo = _scripted_demo()
    if demo:
        demo_agent.ensure_can_send(identity, new_session=not payload.session_id)
    llm_router = demo_agent.router() if demo else await acquire_llm_router(session)

    if payload.session_id:
        session_id = payload.session_id
        _ensure_demo_visible(session_id, identity)
        row = await repo.get(session_id)
        if row is None:
            raise NotFoundException(message_key="errors.agent.sessionMissing")
        if is_running(row):
            raise BadRequestException(message_key="errors.agent.sessionBusy")
        tool_profile = session_profile(row.owner, tool_profile)
        # 接受路径兜底（三层 seal 的最后一层，见 docs/design/
        # agent-runtime-resilience.md §4.2）：启动自愈自身出异常时孤儿
        # tool_call 仍可能残留，这里再补一次配对，保证喂给供应商的历史
        # 永远 call/output 完整。幂等操作，正常会话命中恒为 0。
        sealed = store.seal_pending_tool_calls(session_id, reason="service_interrupted")
        if sealed:
            logger.warning(
                "会话 %s 存在 %d 个未配对的工具调用（启动自愈未覆盖到），已在接受消息前补写回执",
                session_id,
                sealed,
            )
        history = store.build_history(session_id)
        _, existing_entries = store.read(session_id)
        entry_count = len(existing_entries)
    else:
        session_owner = LIBRARY_OWNER if payload.scope == "library" else owner
        header = store.create(owner=session_owner)
        session_id = header.session_id
        await repo.create(session_id, title=None, owner=session_owner)
        tool_profile = session_profile(session_owner, tool_profile)
        if demo:
            demo_agent.claim(session_id, identity)
        elif demo_service.is_demo_mode():
            demo_service.remember_review_agent_session(session_id)
        history = []
        existing_entries = []
        entry_count = 0

    if demo and tool_profile == "library":
        llm_router = demo_agent.router(library=True)

    # 思维链档位三态：显式档位 / "default" 清回默认 / 未传沿用会话最近一条
    # user 消息的档位（新会话即默认）。生效值存进消息信封供下次沿用。
    thinking_level = (
        None
        if payload.thinking_level == "default"
        else payload.thinking_level
        if payload.thinking_level is not None
        else latest_user_thinking_level(existing_entries)
    )
    # 模型引用同款三态：显式引用 / "default" 清回默认 / 未传沿用会话最近一条
    model = _resolve_model_choice(payload.model, latest_user_model(existing_entries))

    return await _launch_user_message(
        session_id=session_id,
        content=payload.content,
        attachment_ids=payload.attachments,
        model=model,
        thinking_level=thinking_level,
        history=history,
        entry_count=entry_count,
        llm_router=llm_router,
        # 演示站只挂卡片与只读查库两个工具，不给 bash / 真命令行
        tools=demo_agent.tools(library=tool_profile == "library") if demo else None,
        system_prompt=demo_agent.SYSTEM_PROMPT if demo else None,
        owner=owner,
        tool_profile=tool_profile,
        instructions=instructions,
        max_steps=max_steps,
        # 插件驱动的会话没有真人在说话，不写昵称
        speaker=None if owner else speaker_member_id(identity),
    )


def _resolve_model_choice(requested: str, inherited: str | None) -> str | None:
    """模型选择的三态：空串沿用会话最近一条 user 消息的引用；``default`` 显式
    清回默认模型（None）；其余原样作为路由引用（裸 id 或「实例名/模型id」）。"""
    if not requested:
        return inherited
    if requested == "default":
        return None
    return requested


async def _launch_user_message(
    *,
    session_id: str,
    content: str,
    model: str | None,
    history: list[ChatMessage],
    entry_count: int,
    llm_router: LlmRouter,
    attachment_ids: list[str] | None = None,
    thinking_level: str | None = None,
    generated_skill_instruction: bool = False,
    tools: list[AgentTool] | None = None,
    system_prompt: str | None = None,
    owner: str | None = None,
    tool_profile: ToolProfile = "web",
    instructions: str | None = None,
    max_steps: int | None = None,
    speaker: int | None = None,
) -> ApiResponse[SessionMessageAcceptedView]:
    """在已校验的会话链尾追加用户消息并启动后台处理。

    带图片时的顺序（docs/design/agent-image-input.md §3）：先把附件从
    staging 绑定进会话目录（原子 rename），再落消息行——绑定失败不产生
    悬空引用，落盘失败最多留下可回收的孤儿文件。
    """
    actual_tools = (
        tools if tools is not None else await profile_tools(tool_profile, session_id, owner)
    )
    # 提示词按实际挂上的工具推导（技能清单、源码与日志只给带 read 的工具集）
    library = tool_profile == "library"
    actual_system_prompt = system_prompt or await agent_system_prompt(
        actual_tools, speaker=speaker, library=library
    )
    if instructions:
        actual_system_prompt = f"{actual_system_prompt}\n\n{instructions}"
    # 显式技能调用：把 /skill:名字 占位符展开为技能正文块（docs/design/
    # agent-skills.md §9）。展开结果入转录（内容冻结在调用时刻）；已展开
    # 文本不含裸 token，retry 复用旧文本时这里天然是 no-op。
    # 媒体库助手没有技能，原样当普通文字
    expansion = prepare_skill_invocations(
        content,
        [] if library else discover_skills(Path(get_settings().agent_skills_dir).resolve()),
    )
    content = expansion.text
    bound = get_agent_attachment_store().bind(session_id, attachment_ids) if attachment_ids else []
    user_content = compose_user_content(content, bound)
    recorder = AgentSessionRecorder(get_agent_session_store(), session_id, entry_count=entry_count)
    message_id = await recorder.record_user_message(
        user_content,
        thinking_level=thinking_level,
        model=model,
        generated_skill_instruction=generated_skill_instruction or expansion.generated_instruction,
    )

    # 请求水合：历史 + 本轮输入统一处理（视觉门控 / 读字节 / 预算，预算从
    # 最新往旧保留——列表末位正是本轮消息）。路由解析失败时跳过水合，交给
    # runner 以 agent_error 事件呈现同一个错误，不在这里提前 500。
    history_for_run, input_for_run = history, user_content
    try:
        model_info = llm_router.get_model_info(model or "")
    except LlmError:
        model_info = None
    if model_info is not None:
        hydrated = await hydrate_images(
            [*history, ChatMessage(role="user", content=user_content)],
            session_id=session_id,
            model_info=model_info,
        )
        history_for_run, input_for_run = hydrated[:-1], hydrated[-1].content

    runner = AgentRunner(
        llm_router,
        tools=actual_tools,
        on_message=recorder.on_message,
        on_compaction=recorder.on_compaction,
        **({"max_steps": max_steps} if max_steps is not None else {}),
    )
    params = AgentStartParams(
        input=input_for_run,
        history=history_for_run,
        model=model or "",
        system_prompt=actual_system_prompt,
        # 思维链档位随每次模型调用生效；压缩等内部调用另建 ModelSettings，
        # 不带档位（不放大成本）
        settings=ModelSettings(thinking_level=thinking_level),  # type: ignore[arg-type]
    )
    run_id = get_agent_run_registry().start(
        runner,
        params,
        session_id=session_id,
        on_terminal=recorder.on_terminal,
    )
    await recorder.begin(run_id)
    return ok(
        SessionMessageAcceptedView(session_id=session_id, message_id=message_id),
        message=t("agent.operations.messageSubmitted"),
    )


@router.post(
    "",
    response_model=ApiResponse[SessionMessageAcceptedView],
    status_code=202,
    summary="开始新会话，或向已有会话发送用户消息",
    operation_id="session.start",
)
async def start_session(
    payload: SessionStartPayload,
    identity: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SessionMessageAcceptedView]:
    """提交用户消息并异步启动模型处理。

    ``session_id`` 留空时创建新会话，传入时从该会话的服务端轨迹重建历史后
    继续；调用方不能自行注入历史。返回的 ``message_id`` 是新 user message
    的稳定编号。处理事件用 ``session.follow`` 订阅；已有消息正在处理时拒绝。
    持内部 ``agent:`` 令牌调用会被拒绝，防止 Agent 递归启动 Agent。
    """
    return await _accept_user_message(payload, identity, session)


@router.post(
    "/attachments",
    response_model=ApiResponse[AttachmentUploadView],
    status_code=201,
    summary="上传一张图片附件（随后在 session.start 中引用）",
    operation_id="session.attachments.upload",
    openapi_extra={"x-cli-hidden": True},
)
async def upload_session_attachment(
    file: UploadFile = File(...),
    identity: Principal = Depends(require_login),
) -> ApiResponse[AttachmentUploadView]:
    """校验并暂存一张图片，返回 attachment_id。

    附件先落中转区，提交消息时才绑定到会话；上传后 24 小时内未被任何消息
    引用会被自动清理。仅接受 JPG / PNG / WebP / GIF，单张不超过 5MB，格式
    以文件内容嗅探为准（Content-Type 与扩展名不作数）。
    """
    # 与「Agent 不能递归发起运行」同口径：不允许 Agent 用产品令牌向会话注入图片
    if identity.kind == "agent":
        raise BadRequestException(message_key="errors.agent.workspaceUploadForbidden")
    store = get_agent_attachment_store()
    # 顺手回收过期的未发送附件（staging 目录很小，扫描是廉价操作）
    await asyncio.to_thread(store.cleanup_staging)
    # 只读到限额 +1 字节就停：uvicorn 默认不限请求体，不能无脑全量读
    data = await file.read(MAX_IMAGE_BYTES + 1)
    meta = await asyncio.to_thread(
        store.save_staging, data, file.filename or t("agent.attachments.imageName")
    )
    return ok(
        AttachmentUploadView(
            attachment_id=meta.attachment_id,
            name=meta.original_name,
            width=meta.width,
            height=meta.height,
            bytes=meta.bytes,
        ),
        message=t("agent.operations.imageUploaded"),
    )


@router.get(
    "/{session_id}/attachments/{attachment_id}",
    summary="读取会话内的一张图片附件",
    response_class=FileResponse,
    operation_id="session.attachments.download",
    openapi_extra={"x-cli-hidden": True},
)
async def download_session_attachment(
    session_id: str,
    attachment_id: str,
    identity: Principal = Depends(require_login),
) -> FileResponse:
    """返回图片文件本身，供会话气泡 <img> 渲染。

    只服务已绑定到会话的附件；附件内容不可变（编号即内容），响应带
    immutable 缓存头，浏览器缓存一次后翻历史会话零请求。
    """
    _ensure_demo_visible(session_id, identity)
    store = get_agent_attachment_store()
    meta = store.read_meta(session_id, attachment_id)
    path = store.bound_file_path(session_id, attachment_id)
    return FileResponse(
        path,
        media_type=meta.mime if meta else None,
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@router.get(
    "",
    response_model=ApiResponse[list[SessionSummary]],
    summary="最近会话列表（按最后活跃时间倒序）",
    operation_id="session.list",
)
async def list_sessions(
    limit: int = Query(default=50, description="返回条数上限"),
    offset: int = Query(default=0, description="分页偏移（跳过前 N 条）"),
    scope: Literal["full", "library"] = Query(
        default="full", description="full = 全部会话；library = 只列媒体库助手的会话"
    ),
    identity: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[list[SessionSummary]]:
    """按最近活动时间倒序分页返回会话摘要。

    ``running`` 表示当前是否有消息正在处理；``entry_count`` 同时统计 message
    与 compaction。最多返回 200 条，公开协议不披露内部运行编号。
    """
    if demo_service.is_demo_mode():
        # 演示站：先给这台设备补齐预置对话，再只列它自己看得见的会话；
        # 审核账号不要预置对话（那是演示模型的样例），只列它自己开的会话
        if demo_service.is_review_request():
            visible = list(demo_service.review_agent_session_ids())
        else:
            await demo_agent.ensure_device_sessions(identity, library=scope == "library")
            visible = demo_agent.visible_ids(identity)
        rows = (
            await session.execute(
                select(AgentSession)
                .where(
                    AgentSession.id.in_(visible),
                    *([AgentSession.owner == LIBRARY_OWNER] if scope == "library" else []),
                )
                .order_by(AgentSession.updated_at.desc(), AgentSession.created_at.desc())
                .offset(max(offset, 0))
                .limit(min(limit, 200))
            )
        ).scalars()
        return ok([SessionSummary.from_model(row) for row in rows])
    rows = await AgentSessionRepository(session).list_recent(
        limit=min(limit, 200),
        offset=max(offset, 0),
        owner=LIBRARY_OWNER if scope == "library" else None,
    )
    return ok([SessionSummary.from_model(row) for row in rows])


@router.get(
    "/{session_id}",
    response_model=ApiResponse[SessionTranscriptView],
    summary="读取会话的完整轨迹",
    operation_id="session.get-transcript",
)
async def get_session_transcript(
    session_id: str,
    identity: Principal = Depends(require_login),
    view: Literal["full", "chat"] = Query(
        "full",
        description=(
            "full = 完整轨迹；chat = 只给聊天界面要的：去掉思考过程，工具输出只留开头，"
            "技能正文换成「…」（技能名还在），压缩记录不带被替换的历史"
        ),
    ),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SessionTranscriptView]:
    """一次返回按写入顺序排列的完整 message/compaction 轨迹。

    ``view=chat`` 给不展示处理过程的聊天界面用：过程（工具输出、思考）常占长会话的大半体积，
    条目与顺序、message_id、工具调用参数（生成式 UI 卡片要用）都不变。
    结果不分页、不截断，长会话响应可能很大。user message 的 ``message_id``
    可作为 ``session.retry`` 的定位参数；compaction 记录不会隐藏更早的原始消息。
    handoff 记录只带来源信息，继承上下文的快照不在此重复下发（见
    ``SessionHandoffEntryView.replacement_history``）。
    """
    _ensure_demo_visible(session_id, identity)
    row = await AgentSessionRepository(session).get(session_id)
    if row is None:
        raise NotFoundException(message_key="errors.agent.sessionMissing")
    _, entries = get_agent_session_store().read(session_id)
    return ok(
        SessionTranscriptView(
            session=SessionSummary.from_model(row),
            entries=[
                _entry_view(_chat_view(e) if view == "chat" else e, include_handoff_snapshot=False)
                for e in entries
            ],
        )
    )


#: chat 视图里工具输出保留的开头字数：失败回执的前缀（「工具执行失败：」）要留着，
#: 客户端据此不画失败调用的卡片
CHAT_VIEW_TOOL_OUTPUT_CHARS = 120


def _chat_view(
    entry: SessionMessageEntry | SessionCompactionEntry | SessionHandoffEntry,
) -> SessionMessageEntry | SessionCompactionEntry | SessionHandoffEntry:
    """聊天界面用的瘦身轨迹（``view=chat``）。"""
    if isinstance(entry, SessionCompactionEntry):
        return entry.model_copy(update={"replacement_history": []})
    if not isinstance(entry, SessionMessageEntry):
        return entry
    message = entry.message
    if message.role == "tool":
        head = message.text()[:CHAT_VIEW_TOOL_OUTPUT_CHARS]
        return entry.model_copy(update={"message": message.model_copy(update={"content": head})})

    def user_text(text: str) -> str:
        compacted = compact_skill_blocks(text)
        if entry.generated_skill_instruction:
            names, rest = strip_skill_blocks(compacted)
            if names and rest:
                return compacted[: -len(rest)] + t("agent.session.defaultInstruction")
        return compacted

    if isinstance(message.content, str):
        if message.role != "user":
            return entry
        content: str | list[ContentPart] = user_text(message.content)
    else:
        content = [
            TextPart(text=user_text(part.text))
            if isinstance(part, TextPart) and message.role == "user"
            else part
            for part in message.content
            if not isinstance(part, ThinkingPart)
        ]
    return entry.model_copy(update={"message": message.model_copy(update={"content": content})})


def _entry_view(
    entry: SessionMessageEntry | SessionCompactionEntry | SessionHandoffEntry,
    *,
    include_handoff_snapshot: bool = True,
) -> SessionMessageEntryView | SessionCompactionEntryView | SessionHandoffEntryView:
    """内部 JSONL entry → 公开的 message/compaction/handoff 判别联合。

    handoff 的 replacement_history 只在 fork 创建响应里下发一次；常规轨迹
    读取留空，避免每次打开分叉会话都重复传输整份继承上下文。
    """
    if isinstance(entry, SessionHandoffEntry):
        return SessionHandoffEntryView(
            handoff_id=entry.uuid,
            parent_id=entry.parent_uuid,
            timestamp=entry.timestamp,
            source_session_id=entry.source_session_id,
            source_leaf_id=entry.source_leaf_uuid,
            source_title=render_value(
                {**entry.source_title_ref, "message": entry.source_title or ""}
            ).strip()[:80]
            if entry.source_title_ref
            else entry.source_title,
            source_title_ref=entry.source_title_ref,
            replacement_history=(
                [SessionMessageView.from_model(message) for message in entry.replacement_history]
                if include_handoff_snapshot
                else []
            ),
        )
    if isinstance(entry, SessionCompactionEntry):
        return SessionCompactionEntryView(
            compaction_id=entry.uuid,
            parent_id=entry.parent_uuid,
            timestamp=entry.timestamp,
            summary=entry.summary,
            replacement_history=[
                SessionMessageView.from_model(message) for message in entry.replacement_history
            ],
            tokens_before=entry.tokens_before,
            tokens_after=entry.tokens_after,
        )
    return SessionMessageEntryView(
        message_id=entry.uuid,
        parent_id=entry.parent_uuid,
        timestamp=entry.timestamp,
        message=SessionMessageView.from_model(entry.message),
        generated_skill_instruction=entry.generated_skill_instruction,
        model=entry.model,
        usage=entry.usage,
        finish_reason=entry.finish_reason,
        thinking_level=entry.thinking_level,
    )


@router.post(
    "/{session_id}/fork",
    response_model=ApiResponse[SessionTranscriptView],
    status_code=201,
    summary="从已有上下文创建独立的新会话",
    operation_id="session.fork",
    openapi_extra={"x-cli-hidden": True},
)
async def fork_session(
    session_id: str,
    identity: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SessionTranscriptView]:
    """把源会话此刻的有效上下文快照到一个全新的会话编号。

    源会话保持不变；新会话不继承运行编号、心跳或事件流，源文件之后被删除也
    不影响新会话。运行中的源会话拒绝分叉，避免拿到一份仍在变化的半截快照。
    此操作不调用模型，新会话创建后等待用户提交第一条后续消息。

    运行状态检查与读取快照之间存在极小的竞态窗口（另一客户端可能恰好发起
    新一轮运行）；快照里悬空的 tool_call 会在写入新会话时修复为合法回执，
    因此即使踩中窗口，新会话拿到的仍是一份协议完整的上下文。
    """
    if identity.kind == "agent":
        raise BadRequestException(message_key="errors.agent.nestedSessionForbidden")

    store = get_agent_session_store()
    repo = AgentSessionRepository(session)
    source = await repo.get(session_id)
    if source is None:
        raise NotFoundException(message_key="errors.agent.sessionMissing")
    if is_running(source):
        raise BadRequestException(message_key="errors.agent.sourceRunning")

    from movieclaw_api.services.agent_sessions import continuation_title

    source_title = source.title or source.last_prompt
    source_ref = source.title_ref if source.title else source.last_prompt_ref
    # 媒体库助手的会话分叉出来还是媒体库助手；其余归属不继承（插件会话分叉后归管理员）
    owner = LIBRARY_OWNER if source.owner == LIBRARY_OWNER else None
    header, handoff = store.fork(
        session_id, source_title=source_title, source_title_ref=source_ref, owner=owner
    )
    # 快照里引用的图片按同 id 复制到新会话目录（目录按会话隔离，id 不冲突，
    # 引用无需改写）——handoff 的既有原则是「新会话不依赖源文件」，源会话
    # 之后被删除，新会话的图仍可水合。源附件缺失只跳过，不阻断 fork。
    referenced = {
        attachment_id
        for message in handoff.replacement_history
        for attachment_id in extract_attachment_ids(message.content)
    }
    if referenced:
        get_agent_attachment_store().copy_session_attachments(
            session_id, header.session_id, referenced
        )
    target_title, target_ref = continuation_title(source_title, source_ref)
    target = await repo.create(
        header.session_id, title=target_title, title_ref=target_ref, owner=owner
    )
    if demo_service.is_review_request():
        demo_service.remember_review_agent_session(header.session_id)
    await repo.touch_after_append(
        header.session_id,
        leaf_uuid=handoff.uuid,
        entry_count=1,
    )
    # touch_after_append 在同一 AsyncSession 内提交后，重新读取确保响应携带最终索引。
    target = await repo.get(header.session_id) or target
    return ok(
        SessionTranscriptView(
            session=SessionSummary.from_model(target),
            entries=[_entry_view(handoff)],
        ),
        message=t("agent.operations.continuationCreated"),
    )


@router.patch(
    "/{session_id}",
    response_model=ApiResponse[SessionSummary],
    summary="重命名会话",
    operation_id="session.rename",
)
async def rename_session(
    session_id: str,
    payload: SessionRenamePayload,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SessionSummary]:
    """修改会话标题，不改变任何消息、模型上下文或完整轨迹。"""
    row = await AgentSessionRepository(session).rename(session_id, payload.title)
    if row is None:
        raise NotFoundException(message_key="errors.agent.sessionMissing")
    return ok(SessionSummary.from_model(row), message=t("agent.operations.renamed"))


@router.post(
    "/{session_id}/compact-context",
    response_model=ApiResponse[SessionContextCompactionView],
    summary="手动压缩会话上下文",
    operation_id="session.compact-context",
)
async def compact_session_context(
    session_id: str,
    identity: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SessionContextCompactionView]:
    """压缩后续模型请求使用的上下文，不删除或截断完整轨迹。

    服务端保留预算内的用户原话，并生成一份历史交接摘要；结果作为 compaction
    entry 追加到完整轨迹，后续 ``start`` 从该压缩历史继续。此操作会调用模型，
    沿用会话最近一次使用的模型（没有记录时用默认模型）；运行中或空会话拒绝。
    """
    store = get_agent_session_store()
    repo = AgentSessionRepository(session)
    row = await repo.get(session_id)
    if row is None:
        raise NotFoundException(message_key="errors.agent.sessionMissing")
    if is_running(row):
        raise BadRequestException(message_key="errors.agent.compressWhileRunning")

    llm_router = await acquire_llm_router(session)
    history = store.build_history(session_id)
    if not history:
        raise BadRequestException(message_key="errors.agent.nothingToCompress")

    # 沿用会话当前的模型引用（最近一条 user 行的信封值；None = 默认模型）
    _, entries = store.read(session_id)
    model = latest_user_model(entries) or ""

    # 手动压缩不跑工具，提示词只需与网页会话同口径；空环境建工具不签发令牌
    library = row.owner == LIBRARY_OWNER
    system_prompt = await agent_system_prompt(
        library_tools({}) if library else get_agent_tools({}),
        speaker=speaker_member_id(identity),
        library=library,
    )
    messages = [ChatMessage(role="system", content=system_prompt), *history]
    # 手动压缩不经过 runner，历史里的图片引用必须在这里水合——否则视觉模型
    # 写摘要时只能看到协议层的降级占位，看不到图（设计 §6 的第二个调用点）。
    try:
        model_info = llm_router.get_model_info(model)
    except LlmError:
        model_info = None
    if model_info is not None:
        messages = await hydrate_images(messages, session_id=session_id, model_info=model_info)
    result = await compact(llm_router, model, messages, ModelSettings())
    if result is None:
        raise UpstreamServiceException(message_key="errors.agent.compressionFailed")

    entry = store.append_compaction(session_id, result)
    await repo.touch_after_append(
        session_id,
        leaf_uuid=entry.uuid,
        entry_count=len(entries) + 1,
    )
    return ok(
        SessionContextCompactionView(
            summary=result.summary,
            tokens_before=result.tokens_before,
            tokens_after=result.tokens_after,
            compaction_id=entry.uuid,
        ),
        message=t("agent.operations.compacted"),
    )


@router.post(
    "/{session_id}/retry",
    response_model=ApiResponse[SessionMessageAcceptedView],
    status_code=202,
    summary="重新提交指定用户消息（可替换问题内容）",
    operation_id="session.retry",
)
async def retry_session_message(
    session_id: str,
    payload: SessionRetryPayload,
    identity: Principal = Depends(require_login),
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[SessionMessageAcceptedView]:
    """从指定 user message 重新提问，并异步启动新的模型处理。

    ``content`` 留空时重提目标消息原文，传入时用新问题替换；目标消息及其后的
    现有 message/compaction 轨迹会被永久删除，新问题取得新的 ``message_id``。
    目标必须是 user message，运行中的会话拒绝。服务端会先校验会话、目标消息
    与模型配置，再改写事实源。CLI 与 Web 共用此一步重试入口。
    """
    if identity.kind == "agent":
        raise BadRequestException(message_key="errors.agent.nestedRunForbidden")

    _ensure_demo_visible(session_id, identity)
    store = get_agent_session_store()
    repo = AgentSessionRepository(session)
    row = await repo.get(session_id)
    if row is None:
        raise NotFoundException(message_key="errors.agent.sessionMissing")
    if is_running(row):
        raise BadRequestException(message_key="errors.agent.retryWhileRunning")

    _, entries = store.read(session_id)
    target = next((entry for entry in entries if entry.uuid == payload.message_id), None)
    if target is None:
        raise NotFoundException(message_key="errors.agent.recordMissing")
    if not isinstance(target, SessionMessageEntry) or target.message.role != "user":
        raise BadRequestException(message_key="errors.agent.retryUserOnly")
    content = payload.content or target.message.text()
    # 附件三态：不传沿用原消息的图（text() 只取文本，图必须单独提取，否则
    # 原文重试会丢图）；空数组显式去图；非空数组替换。原附件已绑定本会话，
    # bind 对它们幂等成功。
    attachment_ids = (
        extract_attachment_ids(target.message.content)
        if payload.attachments is None
        else payload.attachments
    )
    if not content and not attachment_ids:
        raise BadRequestException(message_key="errors.agent.emptyMessage")
    # 思维链档位三态：与 start 同口径，不传时沿用被重试消息的信封值
    thinking_level = (
        None
        if payload.thinking_level == "default"
        else payload.thinking_level
        if payload.thinking_level is not None
        else target.thinking_level
    )
    model = _resolve_model_choice(payload.model, target.model)

    # 供应商校验和运行所需上下文在删除轨迹前准备完成；下面才进入不可逆阶段。
    tool_profile = session_profile(row.owner)
    library = tool_profile == "library"
    if _scripted_demo():
        demo_agent.ensure_can_send(identity, new_session=False)
        llm_router: LlmRouter = demo_agent.router(library=library)
        system_prompt = demo_agent.SYSTEM_PROMPT
        tools = demo_agent.tools(library=library)
    else:
        llm_router = await acquire_llm_router(session)
        tools = await profile_tools(tool_profile, session_id, None)
        system_prompt = await agent_system_prompt(
            tools, speaker=speaker_member_id(identity), library=library
        )

    store.discard_from_user_message(session_id, payload.message_id)
    # 重试路径同款兜底：截断后若仍残留未配对的工具调用（上次异常停机遗留），
    # 先补齐回执再重建历史，避免供应商 400。幂等，正常命中恒为 0。
    store.seal_pending_tool_calls(session_id, reason="service_interrupted")
    history = store.build_history(session_id)
    _, remaining_entries = store.read(session_id)
    summary = store.summarize(session_id)
    await repo.resync_after_discard(
        session_id,
        leaf_uuid=summary.leaf_uuid,
        entry_count=summary.entry_count,
        last_prompt=summary.last_prompt,
        last_prompt_ref=summary.last_prompt_ref,
    )

    return await _launch_user_message(
        session_id=session_id,
        content=content,
        attachment_ids=attachment_ids,
        model=model,
        thinking_level=thinking_level,
        history=history,
        entry_count=len(remaining_entries),
        generated_skill_instruction=bool(target.generated_skill_instruction)
        if payload.content is None
        else False,
        llm_router=llm_router,
        tools=tools,
        system_prompt=system_prompt,
        tool_profile=tool_profile,
    )


@router.delete(
    "/{session_id}",
    response_model=ApiResponse[dict],
    summary="删除会话（转录文件与索引一并删除）",
    operation_id="session.delete",
    openapi_extra={"x-cli-dangerous": "confirm"},
)
async def delete_session(
    session_id: str,
    session: AsyncSession = Depends(get_session),
) -> ApiResponse[dict]:
    """永久删除会话的完整轨迹文件与索引记录；不可恢复。

    会话正在处理消息时拒绝，需先调用 ``session.stop`` 并等待取消终态。
    """
    repo = AgentSessionRepository(session)
    row = await repo.get(session_id)
    if row is None:
        raise NotFoundException(message_key="errors.agent.sessionMissing")
    if is_running(row):
        raise BadRequestException(message_key="errors.agent.deleteWhileRunning")
    get_agent_session_store().delete(session_id)
    get_agent_attachment_store().delete_session_attachments(session_id)
    await repo.delete(session_id)
    return ok({}, message=t("agent.operations.deleted"))


@router.get(
    "/{session_id}/events",
    summary="跟随会话当前消息的处理事件（SSE，支持断线续传）",
    operation_id="session.follow",
    openapi_extra={
        "x-cli-stream": {"terminal_events": ["agent_done", "agent_error", "agent_cancelled"]},
    },
)
async def follow_session(
    session_id: str,
    last_event_id: int | None = Header(default=None, alias="Last-Event-ID"),
    identity: Principal = Depends(require_login),
) -> StreamingResponse:
    """跟随会话当前或进程内保留的最近一次消息处理，直到运行进入终态。

    先回放游标后的事件，再实时推送新事件。SSE ``id`` 是本次处理内从 1
    开始的递增序号；首次订阅不传 ``Last-Event-ID`` 即回放全部，重连时传
    最后已处理的 id，只接收缺失事件。心跳不进入事件日志，也不推进游标。
    没有当前或尚在保留期内的最近一次处理时返回 404；持久记录应读取完整轨迹。
    """
    _ensure_demo_visible(session_id, identity)
    registry = get_agent_run_registry()
    cursor = last_event_id or 0
    # 在 StreamingResponse 建立前完成存在性和游标校验，确保 404/400 仍能以
    # 标准 JSON 错误返回，而不是已经发出 200 后才在生成器里异常断流。
    initial_events, initial_terminal = await registry.get_session_events(
        session_id,
        cursor,
        timeout_seconds=0,
    )

    async def event_source():
        nonlocal cursor
        events = initial_events
        terminal = initial_terminal
        while True:
            for stored in events:
                cursor = stored.sequence
                event = stored.event
                serialized = event.model_dump_json(
                    exclude_none=True, exclude={"run_id", "error_ref"}
                )
                if event.error:
                    payload = json.loads(serialized)
                    payload["error"] = (
                        render_value(event.error_ref)
                        if event.error_ref
                        else stored_message(event.error)
                    )
                    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                yield (f"id: {stored.sequence}\nevent: {event.type}\ndata: {serialized}\n\n")
            if terminal:
                return
            events, terminal = await registry.get_session_events(
                session_id,
                cursor,
                timeout_seconds=15,
            )
            if not events and not terminal:
                yield ": heartbeat\n\n"

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            # SSE 反缓冲三件套（原理见 routes/search.py 的流式端点）
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/{session_id}/stop",
    response_model=ApiResponse[dict],
    summary="停止会话当前消息的模型处理",
    operation_id="session.stop",
)
async def stop_session(
    session_id: str,
    identity: Principal = Depends(require_login),
) -> ApiResponse[dict]:
    """请求取消当前或进程内保留的最近一次消息处理。

    同一次处理重复停止是幂等的，SSE 会以 ``agent_cancelled`` 事件收尾；没有
    尚在保留期内的处理时返回 404。内部 Agent 可以停止其他会话，但不能停止
    承载自己的当前会话。
    """
    if identity.kind == "agent" and identity.agent_session_id == session_id:
        raise BadRequestException(message_key="errors.agent.stopOwnSession")
    _ensure_demo_visible(session_id, identity)
    await get_agent_run_registry().cancel_session(session_id)
    return ok({}, message=t("agent.operations.stopRequested"))
