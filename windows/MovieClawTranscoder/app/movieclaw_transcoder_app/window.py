"""主窗口：没配对时是三步引导（连接 → 批准 → 完成），配对后是状态页。

界面只做两件事：每 300 毫秒读一次 :meth:`AppModel.snapshot` 刷新文字；把用户动作
（连接并配对、取消、重试……）转成对 model 的方法调用。关窗不是退出——缩回托盘。
"""

from __future__ import annotations

import contextlib
import threading
import time
import tkinter as tk
from collections.abc import Callable
from tkinter import filedialog, messagebox, ttk

from movieclaw_transcoder.i18n import language_options, t

from . import discovery
from .model import AppModel, Snapshot

POLL_MS = 300

_ERROR_FG = "#c0392b"
_OK_FG = "#2e7d32"
_MUTED_FG = "#666666"


class AppWindow:
    """一个窗口三种视图。``on_tick`` 每次刷新后调用（托盘 tooltip 跟着更新）。"""

    def __init__(
        self,
        model: AppModel,
        *,
        icon_path: str | None = None,
        on_tick: Callable[[Snapshot], None] = lambda _snapshot: None,
        version: str = "",
    ) -> None:
        self._model = model
        self._on_tick = on_tick
        self._root = tk.Tk()
        self._root.title(t("app.name"))
        self._root.resizable(False, False)
        self._root.minsize(452, 0)  # 折行宽度按 420 排版；高度随内容
        self._root.protocol("WM_DELETE_WINDOW", self.hide)
        if icon_path:
            with contextlib.suppress(tk.TclError):
                self._root.iconbitmap(icon_path)
        self._built_state: tuple[str, str, str] = ("", "", "")
        self._last_phase = ""
        self._server_var = tk.StringVar()
        self._autostart_var = tk.BooleanVar()
        self._lang_codes: list[str] = []
        self._discovered: list[discovery.DiscoveredServer] = []
        self._discovery_started = False
        self._discovery_done = False
        self._version = version

        container = ttk.Frame(self._root, padding=16)
        container.pack(fill="both", expand=True)
        self._container = container

    # -- 显示与轮询 -------------------------------------------------------------

    def run(self) -> None:
        """进入主循环（阻塞到进程退出）。"""
        self.show()
        self._poll()
        self._root.mainloop()

    def show(self) -> None:
        self._root.deiconify()
        self._root.lift()
        self._root.focus_force()

    def hide(self) -> None:
        self._root.withdraw()

    def request_quit(self) -> None:
        """托盘「退出」在托盘线程上：汇到主线程再结束主循环。"""
        self._root.after(0, self._root.quit)

    def _poll(self) -> None:
        try:
            snapshot = self._model.snapshot()
            self._on_tick(snapshot)
            self._render(snapshot)
        except Exception:  # 界面刷新失败不退出，下一轮再试
            pass
        self._root.after(POLL_MS, self._poll)

    # -- 渲染 -------------------------------------------------------------------

    def _render(self, snapshot: Snapshot) -> None:
        state_key = (snapshot.phase, snapshot.locale, snapshot.language)
        if state_key != self._built_state:
            if snapshot.phase != self._last_phase and snapshot.phase == "onboarding":
                self._discovery_started = False
                self._discovery_done = False
            self._last_phase = snapshot.phase
            self._built_state = state_key
            self._root.title(t("app.name", locale=snapshot.locale))
            self._build(snapshot)
        builder = {
            "onboarding": self._update_onboarding,
            "approving": self._update_approving,
            "ready": self._update_ready,
        }.get(snapshot.phase)
        if builder is not None:
            builder(snapshot)

    def _clear(self) -> None:
        for child in self._container.winfo_children():
            child.destroy()

    def _title(self, text: str, subtitle: str = "") -> None:
        ttk.Label(self._container, text=text, font=("", 13, "bold")).pack(anchor="w")
        if subtitle:
            ttk.Label(self._container, text=subtitle, foreground=_MUTED_FG, wraplength=420).pack(
                anchor="w", pady=(2, 10)
            )
        else:
            ttk.Label(self._container, text="").pack(pady=(0, 10))

    # 引导：连接 ------------------------------------------------------------

    def _build(self, snapshot: Snapshot) -> None:
        self._clear()
        if snapshot.phase == "onboarding":
            self._build_onboarding(snapshot)
        elif snapshot.phase == "approving":
            self._build_approving(snapshot)
        else:
            self._build_ready(snapshot)
        self._build_footer(snapshot)

    def _build_footer(self, snapshot: Snapshot) -> None:
        locale = snapshot.locale
        footer = ttk.Frame(self._container)
        footer.pack(fill="x", pady=(12, 0))
        ttk.Label(footer, text=t("app.window.language", locale=locale), foreground=_MUTED_FG).pack(
            side="left"
        )
        options = language_options(locale=locale)
        self._lang_codes = [code for code, _ in options]
        combo = ttk.Combobox(
            footer,
            state="readonly",
            width=15,
            values=[label for _, label in options],
        )
        selected_index = (
            self._lang_codes.index(snapshot.language)
            if snapshot.language in self._lang_codes
            else 0
        )
        combo.current(selected_index)
        combo.bind("<<ComboboxSelected>>", self._language_selected)
        combo.pack(side="left", padx=(6, 0))
        self._lang_combo = combo
        if self._version:
            ttk.Label(
                footer,
                text=t("app.window.version_footer", locale=locale, version=self._version),
                foreground=_MUTED_FG,
            ).pack(side="right")

    def _language_selected(self, _event: object = None) -> None:
        index = self._lang_combo.current()
        if 0 <= index < len(self._lang_codes):
            self._model.set_language(self._lang_codes[index])
            snapshot = self._model.snapshot()
            self._on_tick(snapshot)
            self._render(snapshot)

    def _build_onboarding(self, snapshot: Snapshot) -> None:
        locale = snapshot.locale
        self._title(
            t("app.onboarding.title", locale=locale),
            t("app.onboarding.subtitle", locale=locale),
        )
        if self._server_var.get() == "":
            self._server_var.set(snapshot.server)
        self._found_frame = ttk.LabelFrame(
            self._container, text=t("app.onboarding.found_frame", locale=locale), padding=8
        )
        self._found_label = ttk.Label(
            self._found_frame,
            text=t("app.onboarding.searching", locale=locale),
            foreground=_MUTED_FG,
        )
        self._found_label.pack(anchor="w")
        self._found_frame.pack(fill="x", pady=(0, 10))
        ttk.Label(self._container, text=t("app.onboarding.server_label", locale=locale)).pack(
            anchor="w"
        )
        entry = ttk.Entry(self._container, textvariable=self._server_var, width=42)
        entry.pack(anchor="w", pady=(2, 4))
        entry.focus_set()
        self._error_label = ttk.Label(
            self._container, text="", foreground=_ERROR_FG, wraplength=420
        )
        self._error_label.pack(anchor="w", fill="x")
        ttk.Button(
            self._container,
            text=t("app.onboarding.pair_button", locale=locale),
            command=self._pair_clicked,
        ).pack(anchor="w", pady=(8, 0))
        if self._discovery_done:
            self._apply_discovery(self._discovered)
        elif not self._discovery_started:
            self._discovery_started = True
            self._start_discovery()

    def _start_discovery(self) -> None:
        def run() -> None:
            found = discovery.find()
            self._root.after(0, lambda: self._on_discovery_finished(found))

        threading.Thread(target=run, name="discover", daemon=True).start()

    def _on_discovery_finished(self, found: list[discovery.DiscoveredServer]) -> None:
        self._discovered = found
        self._discovery_done = True
        self._apply_discovery(found)

    def _apply_discovery(self, found: list[discovery.DiscoveredServer]) -> None:
        if not hasattr(self, "_found_frame") or not self._found_frame.winfo_exists():
            return
        locale = self._model.snapshot().locale
        for child in self._found_frame.winfo_children():
            child.destroy()
        if not found:
            self._found_label = ttk.Label(
                self._found_frame,
                text=t("app.onboarding.not_found", locale=locale),
                foreground=_MUTED_FG,
                wraplength=400,
            )
            self._found_label.pack(anchor="w")
            return
        for server in found:
            text = (
                t(
                    "app.onboarding.discovered_named",
                    locale=locale,
                    name=server.name,
                    address=server.address,
                )
                if server.name
                else server.address
            )
            ttk.Radiobutton(
                self._found_frame,
                text=text,
                value=server.address,
                variable=self._server_var,
            ).pack(anchor="w")
        # 与 macOS 转码器同一条默认：只找到一台且地址框空着，就替用户预选
        if len(found) == 1 and self._server_var.get() == "":
            self._server_var.set(found[0].address)

    def _update_onboarding(self, snapshot: Snapshot) -> None:
        self._error_label.config(text=snapshot.pairing_error)

    def _pair_clicked(self) -> None:
        self._error_label.config(text="")
        self._model.pair(self._server_var.get())

    # 引导：批准 ------------------------------------------------------------

    def _build_approving(self, snapshot: Snapshot) -> None:
        locale = snapshot.locale
        ttk.Label(
            self._container, text=t("app.approving.title", locale=locale), font=("", 13, "bold")
        ).pack(anchor="w")
        ttk.Label(self._container, text="").pack(pady=(0, 10))
        self._code_label = tk.Label(
            self._container,
            text=snapshot.pairing_code,
            font=("Consolas", 26, "bold"),
            fg="#1a1a1a",
        )
        self._code_label.pack(pady=(2, 8))
        ttk.Label(
            self._container,
            text=t("app.approving.instructions", locale=locale),
            wraplength=420,
        ).pack(anchor="w")
        self._countdown_label = ttk.Label(self._container, text="", foreground=_MUTED_FG)
        self._countdown_label.pack(anchor="w", pady=(8, 0))
        ttk.Button(
            self._container,
            text=t("common.cancel", locale=locale),
            command=self._model.cancel_pairing,
        ).pack(anchor="w", pady=(10, 0))

    def _update_approving(self, snapshot: Snapshot) -> None:
        locale = snapshot.locale
        if snapshot.pairing_code:
            self._code_label.config(text=snapshot.pairing_code)
        remaining = int(snapshot.pairing_deadline - time.time())
        if remaining <= 0:
            self._countdown_label.config(text=t("app.approving.waiting_short", locale=locale))
            return
        self._countdown_label.config(
            text=t(
                "app.approving.countdown",
                locale=locale,
                minutes=remaining // 60,
                seconds=remaining % 60,
            )
        )

    # 状态页 ----------------------------------------------------------------

    def _build_ready(self, snapshot: Snapshot) -> None:
        locale = snapshot.locale
        self._connection_label = ttk.Label(self._container, text="", font=("", 11))
        self._connection_label.pack(anchor="w")
        self._connection_detail = ttk.Label(self._container, text="", foreground=_MUTED_FG)
        self._connection_detail.pack(anchor="w")
        self._job_label = ttk.Label(self._container, text="", foreground=_OK_FG)
        self._job_label.pack(anchor="w", pady=(2, 8))
        self._ffmpeg_label = ttk.Label(self._container, text="", wraplength=420)
        self._ffmpeg_label.pack(anchor="w", fill="x")
        self._ffmpeg_progress = ttk.Progressbar(self._container, length=380, maximum=1.0)
        self._ffmpeg_buttons = ttk.Frame(self._container)
        ttk.Button(
            self._ffmpeg_buttons,
            text=t("common.retry", locale=locale),
            command=self._model.retry_ffmpeg,
        ).pack(side="left", padx=(0, 8))
        ttk.Button(
            self._ffmpeg_buttons,
            text=t("app.ready.choose_ffmpeg", locale=locale),
            command=self._choose_ffmpeg,
        ).pack(side="left")
        self._ffmpeg_actions = ttk.Frame(self._container)
        ttk.Button(
            self._ffmpeg_actions,
            text=t("app.ready.change_ffmpeg", locale=locale),
            command=self._choose_ffmpeg,
        ).pack(side="left", padx=(0, 8))
        ttk.Button(
            self._ffmpeg_actions,
            text=t("app.ready.reset_button", locale=locale),
            command=self._reset_clicked,
        ).pack(side="left")
        self._ffmpeg_actions.pack(anchor="w", pady=(8, 0))
        self._autostart_var.set(snapshot.autostart)
        ttk.Checkbutton(
            self._container,
            text=t("app.common.autostart", locale=locale),
            variable=self._autostart_var,
            command=lambda: self._model.set_autostart(self._autostart_var.get()),
        ).pack(anchor="w", pady=(10, 0))
        self._log_button = ttk.Button(
            self._container,
            text=t("app.common.open_logs", locale=locale),
            command=self._model.open_logs,
        )
        self._log_button.pack(anchor="w", pady=(8, 0))

    def _update_ready(self, snapshot: Snapshot) -> None:
        # 托盘菜单也能开关自启：勾选框跟实际状态走
        if snapshot.autostart != self._autostart_var.get():
            self._autostart_var.set(snapshot.autostart)
        self._render_connection(snapshot)
        self._render_jobs(snapshot)
        self._render_ffmpeg(snapshot)

    def _render_connection(self, snapshot: Snapshot) -> None:
        locale = snapshot.locale
        if snapshot.connection == "online":
            self._connection_label.config(
                text=t("app.ready.connected", locale=locale, server=snapshot.server),
                foreground=_OK_FG,
            )
            self._connection_detail.config(
                text=t("app.ready.max_jobs", locale=locale, max_jobs=snapshot.max_jobs),
                foreground=_MUTED_FG,
            )
        elif snapshot.connection == "connecting":
            self._connection_label.config(
                text=t("app.ready.connecting", locale=locale), foreground=_MUTED_FG
            )
            self._connection_detail.config(text="")
        else:
            reason = snapshot.connection_reason or t(
                "app.tray.tooltip.disconnected_default", locale=locale
            )
            self._connection_label.config(
                text=t("app.ready.disconnected", locale=locale, reason=reason),
                foreground=_ERROR_FG,
            )
            self._connection_detail.config(
                text=snapshot.connection_hint, foreground=_MUTED_FG
            )

    def _render_jobs(self, snapshot: Snapshot) -> None:
        locale = snapshot.locale
        if snapshot.connection != "online":
            self._job_label.config(text="")
            return
        if snapshot.active_jobs > 0:
            text = (
                t(
                    "app.ready.transcoding_named",
                    locale=locale,
                    count=snapshot.active_jobs,
                    name=snapshot.job_name,
                )
                if snapshot.job_name
                else t("app.ready.transcoding", locale=locale, count=snapshot.active_jobs)
            )
            self._job_label.config(text=text)
        else:
            self._job_label.config(text=t("app.ready.idle", locale=locale))

    def _render_ffmpeg(self, snapshot: Snapshot) -> None:
        locale = snapshot.locale
        state = snapshot.ffmpeg_state
        self._ffmpeg_progress.pack_forget()
        self._ffmpeg_buttons.pack_forget()
        if state == "ready":
            gpu = f" · {snapshot.gpu}" if snapshot.gpu else ""
            self._ffmpeg_label.config(
                text=f"ffmpeg {snapshot.ffmpeg_version}{gpu}", foreground=_MUTED_FG
            )
        elif state == "downloading":
            self._ffmpeg_label.config(
                text=t(
                    "app.ready.downloading_ffmpeg",
                    locale=locale,
                    version=snapshot.ffmpeg_version,
                ),
                foreground=_MUTED_FG,
            )
            self._ffmpeg_progress.pack(anchor="w", pady=(4, 0))
            self._ffmpeg_progress.config(value=snapshot.ffmpeg_progress)
        elif state == "error":
            self._ffmpeg_label.config(text=snapshot.ffmpeg_error, foreground=_ERROR_FG)
            self._ffmpeg_buttons.pack(anchor="w", pady=(4, 0))
        elif state == "missing":
            self._ffmpeg_label.config(
                text=t("app.ready.preparing_ffmpeg", locale=locale), foreground=_MUTED_FG
            )
        else:
            self._ffmpeg_label.config(
                text=t("app.ready.checking_ffmpeg", locale=locale), foreground=_MUTED_FG
            )

    def _choose_ffmpeg(self) -> None:
        locale = self._model.snapshot().locale
        path = filedialog.askopenfilename(
            title=t("app.dialog.choose_ffmpeg_title", locale=locale),
            filetypes=[("ffmpeg", "ffmpeg.exe"), (t("app.dialog.all_files", locale=locale), "*.*")],
        )
        if path:
            self._model.choose_ffmpeg(path)

    def _reset_clicked(self) -> None:
        locale = self._model.snapshot().locale
        if messagebox.askyesno(
            t("app.dialog.reset_title", locale=locale),
            t("app.dialog.reset_confirm", locale=locale),
        ):
            self._model.reset_pairing()
