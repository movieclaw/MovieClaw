"""入口：安装版经 ``MovieClawTranscoder.pyw`` 拉起，开发时 ``python -m movieclaw_transcoder_app``。

进程结构：主线程跑 tkinter 主循环，托盘消息循环和转码内核各在一条 daemon 线程上。
任何界面动作都先汇到主线程再改状态。
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import logging.handlers
import os
import signal
import sys
import threading
import traceback
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from movieclaw_transcoder import single_instance
from movieclaw_transcoder.config import app_dir, load_config, normalize_server
from movieclaw_transcoder.i18n import language_options, set_language, t

from . import __version__, autostart
from .model import AppModel, Snapshot
from .tray import MenuItem, TrayIcon

if TYPE_CHECKING:
    from .window import AppWindow


def _setup_logging() -> None:
    """与命令行版写同一个 ``transcoder.log``：单实例互斥保证两进程不会同时写。"""
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S")
    try:
        app_dir().mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            app_dir() / "transcoder.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(fmt)
        root.addHandler(handler)
    except OSError:
        pass
    if sys.stdout is not None:  # pythonw 没有标准输出；开发时能看到控制台
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        root.addHandler(console)


def _icon_path() -> str:
    return str(Path(__file__).with_name("icon.ico"))


def _autostart_command() -> str:
    """登录后拉起自己的命令行。安装版以脚本方式启动（pythonw + .pyw），开发时退回 -m。"""
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0.endswith((".pyw", ".py")):
        return autostart.command(sys.executable, os.path.abspath(argv0))
    return f'"{sys.executable}" -m movieclaw_transcoder_app'


def _tooltip(snapshot: Snapshot) -> str:
    locale = snapshot.locale
    if snapshot.phase == "onboarding":
        return t("app.tray.tooltip.onboarding", locale=locale)[:127]
    if snapshot.phase == "approving":
        return t("app.tray.tooltip.approving", locale=locale, code=snapshot.pairing_code)[:127]
    if snapshot.connection == "online":
        if snapshot.active_jobs > 0:
            return t("app.tray.tooltip.transcoding", locale=locale, count=snapshot.active_jobs)[
                :127
            ]
        return t("app.tray.tooltip.online", locale=locale)[:127]
    if snapshot.connection == "connecting":
        return t("app.tray.tooltip.connecting", locale=locale)[:127]
    reason = snapshot.connection_reason or t("app.tray.tooltip.disconnected_default", locale=locale)
    return t("app.tray.tooltip.offline", locale=locale, reason=reason)[:127]


def _menu_items(snapshot: Snapshot) -> list[MenuItem]:
    locale = snapshot.locale
    pairing = snapshot.phase in ("onboarding", "approving")
    lang_items = [
        MenuItem(label, f"lang:{code}", checked=snapshot.language == code)
        for code, label in language_options(locale=locale)
    ]
    return [
        MenuItem(t("app.tray.menu.open", locale=locale), "open"),
        MenuItem(
            t("app.tray.menu.reconnect", locale=locale),
            "reconnect",
            enabled=snapshot.phase == "ready",
        ),
        MenuItem(t("app.tray.menu.reset", locale=locale), "reset", enabled=not pairing),
        MenuItem(t("app.common.autostart", locale=locale), "autostart", checked=snapshot.autostart),
        MenuItem(t("app.common.open_logs", locale=locale), "logs"),
        MenuItem("", ""),
        *lang_items,
        MenuItem("", ""),
        MenuItem(t("app.tray.menu.quit", locale=locale), "quit"),
    ]


def _parser() -> argparse.ArgumentParser:
    """命令行参数只为排障与自动化保留：正常使用时双击应用什么都不用给。"""
    parser = argparse.ArgumentParser(
        prog="movieclaw_transcoder_app",
        description=t("app.cli.description"),
    )
    parser.add_argument("--server", help=t("app.cli.arg.server"))
    parser.add_argument("--ffmpeg", help=t("app.cli.arg.ffmpeg"))
    parser.add_argument("--headless", action="store_true", help=t("app.cli.arg.headless"))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    config = load_config()
    set_language(config.language)
    args = _parser().parse_args(argv)
    _setup_logging()
    log = logging.getLogger("movieclaw_transcoder_app")

    if not single_instance.acquire():
        # 已经有一个在跑：把它叫到前台，自己不弹错误框（与 Mac 上重复打开 App 一致）
        if single_instance.wake_existing():
            log.info("已有实例在运行，已请它显示主窗口")  # i18n-ignore
            return 0
        message = t("common.error.already_running")
        log.error("%s", message)
        _alert(message)
        return 3

    changed = False
    if args.server:
        config.server, changed = normalize_server(args.server), True
    if args.ffmpeg:
        config.ffmpeg, changed = args.ffmpeg, True
    if changed:
        config.save()

    headless = args.headless or os.environ.get("MOVIECLAW_APP_HEADLESS") == "1"
    model = AppModel(
        log=log.info, autostart_command=_autostart_command(), headless=headless
    )
    if headless:
        return _run_headless(model, log)

    from .window import AppWindow

    window = AppWindow(
        model,
        icon_path=_icon_path(),
        on_tick=lambda snapshot: tray.set_tooltip(_tooltip(snapshot)),
        version=__version__,
    )
    tray = TrayIcon(
        _icon_path(),
        t("app.tray.tooltip.starting"),
        on_open=window.show,
        on_menu=_handle_menu(model, window),
        menu_items=lambda: _menu_items(model.snapshot()),
        on_close=window.request_quit,
        log=log.info,
    )

    model.start()
    tray.start()
    try:
        window.run()  # 阻塞到用户从托盘选「退出」
    finally:
        log.info("正在退出…")  # i18n-ignore
        model.shutdown()
        tray.stop()
    return 0


def _run_headless(model: AppModel, log: logging.Logger) -> int:
    """没有窗口与托盘：起 model 后等到 Ctrl+C / 进程被终止。"""
    model.start()
    stop = threading.Event()
    for signal_name in ("SIGINT", "SIGBREAK", "SIGTERM"):
        number = getattr(signal, signal_name, None)
        if number is not None:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(number, lambda *_: stop.set())
    log.info(  # i18n-ignore
        "无界面模式：配对码与服务状态只写日志（%s）", app_dir() / "transcoder.log"  # i18n-ignore
    )
    try:
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        log.info("正在退出…")  # i18n-ignore
        model.shutdown()
    return 0


def _handle_menu(model: AppModel, window: AppWindow | None = None):
    def handle(action: str) -> None:
        if action == "open" and window is not None:
            window.show()
        elif action == "reconnect":
            model.reconnect()
        elif action == "reset":
            model.reset_pairing()
            if window is not None:
                window.show()
        elif action == "autostart":
            model.toggle_autostart()
        elif action == "logs":
            model.open_logs()
        elif action.startswith("lang:"):
            model.set_language(action.removeprefix("lang:"))
        elif action == "quit" and window is not None:
            window.request_quit()

    return handle


def _alert(message: str) -> None:
    """没有界面可依托时的最后出口：一个系统消息框。"""
    with contextlib.suppress(Exception):
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, t("app.name"), 0x10)


def _run() -> int:
    try:
        return main()
    except Exception:
        # pythonw 下没有控制台，崩了不能无声无息：写 crash.log 并弹框说一声
        detail = traceback.format_exc()
        crash_path = app_dir() / "crash.log"
        with contextlib.suppress(OSError):
            crash_path.write_text(detail, encoding="utf-8")
        _alert(t("app.error.crash", path=crash_path, detail=detail[-600:]))
        return 1


if __name__ == "__main__":
    sys.exit(_run())
