"""媒体库助手：Apple 客户端里的 AI 会话（只围绕媒体库与播放）。

App 只做媒体库和播放器，它发起的会话也只能做这些事，边界由服务端把住：

- 会话的 ``owner`` 记成 :data:`LIBRARY_OWNER`，继续、重试、分叉、压缩都从它推导工具，
  不看请求从哪来——在网页上接着聊同一个会话，工具也不会变多；
- 工具只有 mclaw（限定在下面的命令清单里）和卡片展示，没有 bash、文件、技能与网页搜索；
- 命令清单是**白名单**：以后新增的命令默认不开放。会删文件的命令不在里面，删除走 App 自己的
  确认界面。
"""

from __future__ import annotations

from functools import lru_cache

from movieclaw_api.services.spec_catalog import iter_command_operations, load_spec

#: ``agent_session.owner`` 的取值
LIBRARY_OWNER = "library"

#: 域 → (给模型看的一行说明, 开放的命令)
_COMMANDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "library": (
        # i18n-ignore: agent tool description stays Chinese (i18n design 8.4)
        "本地电影/剧集媒体库（库与库存统计、条目与分集、文件规格、筛选；扫描、刷新元数据；"
        "待识别、缺失、重复文件、回收站的清单；AI 字幕生成与时间轴校准）",
        (
            "library.list",
            "library.get",
            "library.scan.start",
            "library.scan.stop",
            "library.metadata.refresh-library",
            "library.metadata.stop-refresh",
            "library.metadata.get-refresh-status",
            "library.items.list",
            "library.items.get",
            "library.items.list-episodes",
            "library.items.facets",
            "library.items.relax",
            "library.items.refresh-metadata",
            "library.identification.list-unidentified-files",
            "library.identification.list-ignored-files",
            "library.identification.list-review-cases",
            "library.missing.list",
            "library.duplicates.list",
            "library.recycle.list",
            "library.subtitles.preview-generation",
            "library.subtitles.generate",
            "library.subtitles.calibrate-timing",
        ),
    ),
    "collection": (
        # i18n-ignore: agent tool description stays Chinese (i18n design 8.4)
        "媒体库合集（查看、创建、改名、增减作品、排序、删除合集；系列合集里已有哪几部）",
        (
            "collection.list",
            "collection.get",
            "collection.create",
            "collection.update",
            "collection.delete",
            "collection.items.list",
            "collection.items.add",
            "collection.items.remove",
            "collection.items.reorder",
            "collection.series.get",
        ),
    ),
    "search": (
        # i18n-ignore: agent tool description stays Chinese (i18n design 8.4)
        "library 按片名、别名、拼音、影人查库里有什么；titles 按片名查影视资料（--provider tmdb）",
        ("search.library", "search.titles"),
    ),
    "discover": (
        # i18n-ignore: agent tool description stays Chinese (i18n design 8.4)
        "影视榜单与资料（热映、热门、高分等片单，按类型/地区/年份筛选，查看资料与演职员；"
        "--provider tmdb）",
        (
            "discover.list-collections",
            "discover.browse-collection",
            "discover.filter-options",
            "discover.filter-titles",
            "discover.get-title-details",
        ),
    ),
    # i18n-ignore: agent tool description stays Chinese (i18n design 8.4)
    "people": ("影人档案与他在库里的作品", ("people.show",)),
    "playback": (
        # i18n-ignore: agent tool description stays Chinese (i18n design 8.4)
        "观看活动（此刻谁在看什么、观看记录、一段时间的观看总览）",
        ("playback.activity", "playback.history", "playback.stats.watch"),
    ),
    "jobs": (
        # i18n-ignore: agent tool description stays Chinese (i18n design 8.4)
        "按编号查看或等待刚发起的后台任务（扫描、刷新、字幕）",
        ("jobs.show", "jobs.wait"),
    ),
}

# i18n-ignore: agent tool description stays Chinese (i18n design 8.4)
_GUIDE = """\
# 你的职责
你是用户的媒体库助手，只围绕「库里有什么、看什么、怎么整理库」帮忙：找片、推荐、查观看记录、\
建合集、扫描、刷新元数据、补字幕。
- 你没有查找片源、下载、订阅追更、修改服务器设置的能力，也不要建议用户去做；被问到时直接说\
这里只管媒体库。
- 推荐时先看库里有的；库里没有的只介绍影片本身，并说明它不在库里。
- 删除影片或文件由用户在影片详情页自己操作，你不能代劳。

<mclaw_service>
mclaw 工具能操作的服务（一级目录）。参数细节用 --help 现查，如 args="library items list --help"。
命令写在最前面、参数写在后面；这里没列的服务不可用。
"""

# i18n-ignore: tool errors are model-facing (i18n design 8.4)
_REFUSED = "这个会话只能用媒体库相关的命令，{command} 不可用；可用的服务见 <mclaw_service>"


def allowed_operations() -> frozenset[str]:
    return frozenset(op for _, ops in _COMMANDS.values() for op in ops)


def service_block() -> str:
    """系统提示词末尾的职责与服务目录。"""
    lines = [_GUIDE]
    lines += [f"- {domain}：{line}" for domain, (line, _) in _COMMANDS.items()]
    lines.append("</mclaw_service>")
    return "\n".join(lines)


@lru_cache(maxsize=1)
def _all_command_paths() -> frozenset[tuple[str, ...]]:
    return frozenset(
        tuple(op["operation_id"].split(".")) for op in iter_command_operations(load_spec())
    )


def check_command(argv: list[str]) -> None:
    """mclaw 的参数在不在白名单里；不在就抛 ``ValueError``（文案给模型看）。

    命令路径取第一个 ``-`` 开头的参数之前的部分：把参数夹在命令中间的写法一律不认，
    免得绕过检查。只看帮助（末尾唯一的 ``--help``）可以停在命令组上。
    """
    words: list[str] = []
    for arg in argv:
        if arg.startswith("-"):
            break
        words.append(arg)
    path = max(
        (p for p in _all_command_paths() if tuple(words[: len(p)]) == p), key=len, default=None
    )
    if path is not None:
        if ".".join(path) in allowed_operations():
            return
    elif words and words[0] in _COMMANDS and argv[len(words) :] in (["--help"], ["-h"]):
        return
    raise ValueError(_REFUSED.format(command=" ".join(words) or argv[0]))
