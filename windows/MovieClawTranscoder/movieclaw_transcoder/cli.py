"""命令行入口：``python -m movieclaw_transcoder --server http://<NAS>:3000``。

第一次运行：自检 ffmpeg → 验证 NAS 地址 → 打印配对码与批准页地址，在浏览器里核对后批准 → 令牌存本机
→ 连上 NAS 开始接单。之后直接 ``python -m movieclaw_transcoder``（参数都记在配置里）。
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import logging.handlers
import shutil
import signal
import sys
import threading
import webbrowser
from collections.abc import Sequence

from . import __version__, single_instance
from .client import TranscoderClient
from .config import (
    WORKER_ID_RE,
    Config,
    app_dir,
    config_path,
    default_worker_id,
    load_config,
    normalize_server,
)
from .i18n import set_language, t
from .pairing import (
    PairingError,
    check_server,
    request_pairing,
    revoke_credential,
    wait_for_approval,
)
from .probe import FfmpegProblem, probe

log = logging.getLogger("movieclaw_transcoder")


def _setup_logging() -> None:
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S")
    if sys.stdout is not None:  # pythonw 启动时没有标准输出
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        log.addHandler(console)
    try:
        app_dir().mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            app_dir() / "transcoder.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        log.addHandler(file_handler)
    except OSError:
        pass


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="movieclaw_transcoder",
        description=t("cli.description"),
    )
    parser.add_argument("--server", help=t("cli.arg.server"))
    parser.add_argument("--ffmpeg", help=t("cli.arg.ffmpeg"))
    parser.add_argument("--name", help=t("cli.arg.name"))
    parser.add_argument(
        "--max-jobs", type=int, choices=range(1, 5), metavar="1-4", help=t("cli.arg.max_jobs")
    )
    parser.add_argument("--reset", action="store_true", help=t("cli.arg.reset"))
    parser.add_argument("--check", action="store_true", help=t("cli.arg.check"))
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    config = load_config()
    set_language(config.language)
    args = _parser().parse_args(argv)
    _setup_logging()
    changed = False
    if args.server:
        config.server, changed = normalize_server(args.server), True
    if args.ffmpeg:
        config.ffmpeg, changed = args.ffmpeg, True
    if args.name:
        if not WORKER_ID_RE.fullmatch(args.name):
            log.error("%s", t("cli.error.invalid_name"))
            return 2
        config.worker_id, changed = args.name, True
    if args.max_jobs:
        config.max_jobs, changed = args.max_jobs, True
    if not config.worker_id:
        config.worker_id, changed = default_worker_id(), True
    if config.ffmpeg == "ffmpeg":
        config.ffmpeg = shutil.which("ffmpeg") or "ffmpeg"

    if not args.check and not single_instance.acquire():
        log.error("%s", t("common.error.already_running"))
        return 3

    try:
        log.info("自检 ffmpeg：%s", config.ffmpeg)  # i18n-ignore
        capabilities = probe(
            config.ffmpeg,
            cache_file=app_dir() / "capabilities.json",
            log=log.info,
        )
    except FfmpegProblem as problem:
        log.error("%s", problem)
        return 2
    log.info(  # i18n-ignore
        "ffmpeg %s｜编码器 %s｜硬解 %s｜滤镜 %s",  # i18n-ignore
        capabilities.ffmpeg_version,
        "、".join(capabilities.encoders),  # i18n-ignore
        "、".join(capabilities.hw_decoders) or "无",  # i18n-ignore
        "、".join(capabilities.filters) or "无",  # i18n-ignore
    )
    if args.check:
        return 0

    if not config.server:
        log.error("%s", t("cli.error.missing_server"))
        return 2
    if changed:
        config.save()

    if args.reset and config.token:
        if revoke_credential(config.server, config.token):
            log.info("%s", t("cli.reset.revoked"))
        else:
            log.warning("%s", t("cli.reset.local_only"))
        config.token = ""
        config.save()

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    if hasattr(signal, "SIGBREAK"):  # 关控制台窗口 / Ctrl+Break
        signal.signal(signal.SIGBREAK, lambda *_: stop.set())  # type: ignore[attr-defined]

    if not config.token:
        problem = check_server(config.server)
        if problem is not None:
            log.error("%s", problem)
            return 2
        if not _pair(config, stop):
            return 1

    client = TranscoderClient(
        server=config.server,
        token=config.token,
        worker_id=config.worker_id,
        ffmpeg=config.ffmpeg,
        capabilities=capabilities,
        max_jobs=config.max_jobs,
        log=log.info,
        on_status=_print_status,
    )
    thread = threading.Thread(target=client.run_forever, name="control", daemon=True)
    thread.start()
    try:
        stop.wait()
    finally:
        log.info("正在退出…")  # i18n-ignore
        client.stop()
        thread.join(timeout=10)
    return 0


def _pair(config: Config, stop: threading.Event) -> bool:
    try:
        request = request_pairing(config.server, config.worker_id, config.installation_id)
    except (PairingError, OSError) as exc:
        log.error("%s", exc)
        return False
    log.info("%s", t("cli.pair.open_browser"))
    log.info("  %s", request.verification_uri_complete)
    log.info(
        "%s",
        t("cli.pair.code_line", code=request.user_code, minutes=int(request.expires_in // 60)),
    )
    with contextlib.suppress(webbrowser.Error):
        webbrowser.open(request.verification_uri_complete)
    try:
        config.token = wait_for_approval(config.server, request, cancelled=stop.is_set)
    except PairingError as exc:
        log.error("%s", exc)
        return False
    config.save()
    log.info("%s", t("cli.pair.saved", path=config_path()))
    return True


def _print_status(kind: str, **fields: object) -> None:
    if kind == "connecting":
        log.info("%s", t("cli.status.connecting", server=fields.get("server")))
    elif kind == "online":
        log.info("%s", t("cli.status.online", max_jobs=fields.get("max_jobs")))
    elif kind == "offline":
        retry = int(fields.get("retry_seconds") or 0)  # type: ignore[call-overload]
        msg = (
            t("cli.status.offline_retry", reason=fields.get("reason"), seconds=retry)
            if retry
            else t("cli.status.offline_now", reason=fields.get("reason"))
        )
        log.warning("%s", msg)
        if fields.get("rejection") == "auth":
            log.warning("%s", t("cli.status.auth_hint"))
        elif fields.get("rejection") == "remote_disabled":
            log.warning("%s", t("cli.status.remote_disabled_hint"))
