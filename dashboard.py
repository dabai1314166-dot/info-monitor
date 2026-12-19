from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Callable

from bfm.settings import BiliSettings
from douyin_settings import DouyinSettings
from xfm.settings import XSettings
from content_tools.paths import config_path, data_dir
from content_tools.processes import decode_process_text, stop_worker, worker_env


def open_path(path: Path) -> None:
    os.startfile(path)


def now_text() -> str:
    return time.strftime("%H:%M:%S")


@dataclass(frozen=True)
class Source:
    key: str
    title: str
    config_path: Path
    editor: type[ttk.Frame]
    check_args: list[str]


def sources() -> list[Source]:
    return [
        Source("douyin", "抖音直播", config_path("douyin"), DouyinSettings, ["--check"]),
        Source("bilibili", "B 站更新", config_path("bilibili"), BiliSettings, ["--once"]),
        Source("x", "X 推文", config_path("x"), XSettings, ["--once"]),
    ]


def append_text(widget, text):
    widget.configure(state=tk.NORMAL)
    widget.insert(tk.END, text)
    if int(widget.index("end-1c").split(".")[0]) > 4000:
        widget.delete("1.0", "800.0")
    widget.see(tk.END)
    widget.configure(state=tk.DISABLED)


class SourcePane(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        definition: Source,
        *,
        on_state_change: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, padding=12)
        self.definition = definition
        self.on_state_change = on_state_change
        self.process: subprocess.Popen[bytes] | None = None
        self.stopping = False
        self.task_label = ""
        self.log_queue: queue.Queue[object] = queue.Queue()
        self.busy_mode: str = "idle"
        self.status_var = tk.StringVar(value="未运行")
        self.last_result_var = tk.StringVar(value="尚未执行")

        self._build_ui()
        self.after(120, self._drain_logs)

    def _build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        top = ttk.Frame(self)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, textvariable=self.status_var, foreground="#05615b",
                  font=("Microsoft YaHei UI", 11, "bold")).pack(side="left")
        ttk.Label(top, textvariable=self.last_result_var).pack(side="right")
        buttons = ttk.Frame(self)
        buttons.grid(row=1, column=0, sticky="ew", pady=10)

        self.start_button = ttk.Button(buttons, text="开始监控", command=self.start_background)
        self.start_button.pack(side=tk.LEFT)
        self.stop_button = ttk.Button(buttons, text="停止", command=self.stop_background, state=tk.DISABLED)
        self.stop_button.pack(side=tk.LEFT, padx=(8, 0))

        self.check_button: ttk.Button | None = None
        if self.definition.check_args is not None:
            self.check_button = ttk.Button(buttons, text="检查一次", command=self.run_check_once)
            self.check_button.pack(side=tk.LEFT, padx=(8, 0))

        self.action_buttons: list[ttk.Button] = []
        actions = [] if self.definition.key == "douyin" else [
            ("预览不推送", ["--once", "--dry-run", "--notify-existing"]),
            ("初始化已读", ["--init"]),
        ]
        for label, args in actions:
            button = ttk.Button(
                buttons,
                text=label,
                command=lambda current=args, name=label: self.run_once(current, name),
            )
            button.pack(side=tk.LEFT, padx=(8, 0))
            self.action_buttons.append(button)

        self.open_work_button = ttk.Button(buttons, text="打开目录", command=self.open_work_path)
        self.open_work_button.pack(side=tk.LEFT, padx=(8, 0))
        self.clear_log_button = ttk.Button(buttons, text="清空日志", command=self.clear_log)
        self.clear_log_button.pack(side=tk.LEFT, padx=(8, 0))

        self.views = ttk.Notebook(self)
        self.views.grid(row=2, column=0, sticky="nsew")
        form = ttk.Frame(self.views)
        self.views.add(form, text="  来源与设置  ")
        output = ttk.Frame(self.views, padding=8)
        self.views.add(output, text="  运行日志  ")
        self.log_text = ScrolledText(output, wrap=tk.WORD, state=tk.DISABLED, height=12)
        self.log_text.pack(fill="both", expand=True)
        canvas = tk.Canvas(form, highlightthickness=0, width=1, height=1)
        scroll = ttk.Scrollbar(form, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self.settings = None
        try:
            self.settings = self.definition.editor(canvas, self.definition.config_path, self.log, self.saved)
            window = canvas.create_window(0, 0, window=self.settings, anchor="nw")

            def resize(event):
                height = max(event.height, self.settings.winfo_reqheight())
                canvas.itemconfigure(window, width=event.width, height=height)
                canvas.configure(scrollregion=(0, 0, event.width, height))

            canvas.bind("<Configure>", resize)
        except Exception as exc:
            self.status_var.set("配置读取失败")
            ttk.Label(canvas, text="请从「打开数据目录」修复配置并重启，原文件已保留。").pack(pady=30)
            self.log(f"配置读取失败：{exc}\n")
        if not self.definition.config_path.is_file():
            self.status_var.set("待配置")

    def saved(self):
        self._set_status("未运行")
        self._set_last_result("配置已保存")

    def full_cmd(self, args: list[str]) -> list[str]:
        entry = [] if getattr(sys, "frozen", False) else [str(Path(__file__).with_name("main.py"))]
        return [sys.executable, *entry, "--worker", self.definition.key,
                "--config", str(self.definition.config_path), *args]

    def log(self, text: str) -> None:
        append_text(self.log_text, text)
        self.winfo_toplevel().on_log(self.definition.title, text)

    def clear_log(self) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)
        self.log(f"[{now_text()}] 日志已清空\n")

    def open_work_path(self) -> None:
        try:
            path = self.definition.config_path.parent
            if self.definition.key == "douyin" and self.definition.config_path.is_file():
                import yaml

                raw = yaml.safe_load(self.definition.config_path.read_text(encoding="utf-8")) or {}
                path = self.definition.config_path.parent / (raw.get("record_root") or "recordings")
            path.mkdir(parents=True, exist_ok=True)
            open_path(path)
        except Exception as exc:
            self._record_error("打开目录失败", exc)

    def is_running(self) -> bool:
        return self.busy_mode == "background"

    def is_busy(self) -> bool:
        return self.busy_mode != "idle"

    def run_check_once(self) -> bool:
        if self.definition.check_args is None:
            return False
        return self.run_once(self.definition.check_args, "检查一次")

    def start_background(self) -> bool:
        return self._launch([], "持续任务", "background")

    def run_once(self, args: list[str], label: str) -> bool:
        return self._launch(args, label, "once")

    def _launch(self, args: list[str], label: str, mode: str) -> bool:
        if self.is_busy() or self.settings is None or getattr(self.settings, "running", False):
            return False
        if not self.definition.config_path.is_file():
            message = "待配置，请在「来源与设置」保存配置"
            self._set_status(message)
            self._set_last_result(f"已跳过：{message}")
            self.log(f"[{now_text()}] {message}\n")
            return False

        if hasattr(self.settings, "has_changes") and self.settings.has_changes():
            self._set_last_result("请先保存配置")
            self.log(f"[{now_text()}] 已跳过：来源或设置有修改，请先保存配置。\n")
            self.views.select(0)
            return False
        if "--init" in args and not messagebox.askyesno("初始化已读", "将当前获取的内容标记为已读，不推送。继续吗？"):
            return False
        command = self.full_cmd(args)
        try:
            process = subprocess.Popen(
                command, env=worker_env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            self._set_last_result(f"启动失败：{exc}")
            self.log(f"[{now_text()}] 启动失败：{exc}\n")
            return False
        self.views.select(1)
        self.process = process
        self.stopping = False
        self.task_label = label
        self._set_busy_mode(mode)
        self._set_status("持续运行中" if mode == "background" else f"{label}中")
        self._set_last_result(f"已启动{label}")
        self.log(f"[{now_text()}] 已启动{label}\n")
        threading.Thread(target=self._read_process_output, args=(process,), daemon=True).start()
        return True

    def _read_process_output(self, process: subprocess.Popen[bytes]) -> None:
        assert process.stdout is not None
        try:
            with process.stdout:
                for line in process.stdout:
                    self.log_queue.put(decode_process_text(line))
        except OSError as exc:
            self.log_queue.put(f"读取日志失败：{exc}\n")
        finally:
            self.log_queue.put(("__PROCESS_DONE__", process, process.wait()))

    def stop_background(self) -> None:
        process = self.process
        if process is None or self.stopping or process.poll() is not None:
            return
        self.stopping = True
        self.stop_button.configure(state=tk.DISABLED)
        self._set_status("正在停止")
        self.log(f"[{now_text()}] 正在停止...\n")
        threading.Thread(target=stop_worker, args=(process,), daemon=True).start()
        self.after(4000, self._ensure_stopped, process)

    def _ensure_stopped(self, process: subprocess.Popen[bytes]) -> None:
        if process is self.process and process.poll() is None:
            process.kill()

    def shutdown_task(self, timeout_seconds: float = 3.0) -> None:
        process = self.process
        if process is None:
            return
        if not self.stopping:
            self.stopping = True
            stop_worker(process)
        try:
            process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            self._ensure_stopped(process)
            process.wait(timeout=timeout_seconds)
        self._finish_task(process, process.returncode)

    def _finish_task(self, process: subprocess.Popen[bytes], code: int) -> None:
        if process is not self.process:
            return
        if self.stopping:
            result = f"{self.task_label}已停止"
        elif code != 0:
            result = f"{self.task_label}失败（退出码 {code}）"
        else:
            result = f"{self.task_label}完成"
        self.process = None
        self.stopping = False
        self._set_busy_mode("idle")
        self._set_status("未运行")
        self._set_last_result(result)
        self.log(f"\n[{now_text()}] {result}\n")

    def _set_busy_mode(self, mode: str) -> None:
        self.busy_mode = mode
        normal_state = tk.DISABLED if mode != "idle" else tk.NORMAL
        self.start_button.configure(state=normal_state)
        self.stop_button.configure(state=tk.NORMAL if mode != "idle" else tk.DISABLED)
        if self.check_button is not None:
            self.check_button.configure(state=normal_state)
        for button in self.action_buttons:
            button.configure(state=normal_state)
        self.views.tab(0, state=normal_state)
        self._notify_state_change()

    def _set_status(self, text: str) -> None:
        self.status_var.set(text)
        self._notify_state_change()

    def _set_last_result(self, text: str) -> None:
        self.last_result_var.set(f"{now_text()}  {text}")

    def _record_error(self, title: str, exc: Exception) -> None:
        self._set_last_result(f"{title}：{exc}")
        self.log(f"[{now_text()}] {title}：{exc}\n")
        messagebox.showerror(title, str(exc))

    def _notify_state_change(self) -> None:
        if self.on_state_change is not None:
            self.on_state_change()

    def _drain_logs(self) -> None:
        lines = []
        for _ in range(250):
            try:
                item = self.log_queue.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, tuple) and item[0] == "__PROCESS_DONE__":
                if lines:
                    self.log("".join(lines))
                    lines.clear()
                self._finish_task(item[1], item[2])
            else:
                lines.append(str(item))
        if lines:
            self.log("".join(lines))
        self.after(120, self._drain_logs)


class Dashboard(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("信息监控台")
        self.geometry(f"{min(1200, self.winfo_screenwidth()-40)}x{min(850, self.winfo_screenheight()-90)}")
        self.minsize(980, 650)
        data_dir().mkdir(parents=True, exist_ok=True)
        style = ttk.Style(self)
        style.configure("TNotebook.Tab", padding=(12, 5))
        style.configure("TButton", padding=(5, 3))

        self.summary_var = tk.StringVar(value="")
        self.panes: list[SourcePane] = []

        self._build_ui()
        self._refresh_summary()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_ui(self) -> None:
        container = ttk.Frame(self, padding=12)
        container.pack(fill=tk.BOTH, expand=True)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(2, weight=1)

        header = ttk.Frame(container)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)

        ttk.Label(header, text="信息监控台", font=("Microsoft YaHei UI", 18, "bold")).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            header,
            text="先保存设置再启动。抖音检查只查询开播；B 站和 X 检查会推送新内容。仅查看结果请点「预览不推送」。",
            foreground="#4b5563",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        toolbar = ttk.LabelFrame(container, text="全局操作", padding=10)
        toolbar.grid(row=1, column=0, sticky="ew", pady=(12, 0))

        ttk.Button(toolbar, text="全部启动", command=self.start_all_background).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="全部停止", command=self.stop_all_background).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(toolbar, text="全部检查一次", command=self.check_all_once).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(toolbar, text="打开数据目录", command=lambda: open_path(data_dir())).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Label(toolbar, textvariable=self.summary_var).pack(side=tk.RIGHT)

        notebook = ttk.Notebook(container)
        notebook.grid(row=2, column=0, sticky="nsew", pady=(12, 0))

        self.tabs = notebook
        self.overview = ttk.Frame(notebook, padding=12)
        self.combined = ScrolledText(self.overview, state=tk.DISABLED, wrap=tk.WORD)
        self.combined.pack(expand=True, fill="both")
        for source in sources():
            pane = SourcePane(notebook, source, on_state_change=self._refresh_summary)
            self.panes.append(pane)
            notebook.add(pane, text=source.title)
        notebook.add(self.overview, text="全部日志")

    def on_log(self, title, text):
        lines = (f"[{title}] {line}\n" for line in text.splitlines() if line)
        append_text(self.combined, "".join(lines))

    def start_all_background(self) -> None:
        started = 0
        for pane in self.panes:
            if pane.start_background():
                started += 1
        if started:
            self.tabs.select(self.overview)
        if started == 0:
            messagebox.showinfo("没有可启动的任务", "请检查各页配置、运行状态和最近结果。")
        self._refresh_summary()

    def stop_all_background(self) -> None:
        stopped = 0
        for pane in self.panes:
            if pane.is_busy():
                pane.stop_background()
                stopped += 1
        if stopped == 0:
            messagebox.showinfo("没有运行中的任务", "当前没有运行中的任务。")
        self._refresh_summary()

    def stop_all_tasks_quietly(self) -> None:
        for pane in self.panes:
            if pane.is_busy():
                pane.shutdown_task()

    def check_all_once(self) -> None:
        triggered = 0
        for pane in self.panes:
            if pane.definition.check_args is not None and not pane.is_busy():
                if pane.run_check_once():
                    triggered += 1
        if triggered:
            self.tabs.select(self.overview)
        if triggered == 0:
            messagebox.showinfo("没有可检查的任务", "请检查各页配置、运行状态和最近结果。")
        self._refresh_summary()

    def on_close(self) -> None:
        running = sum(1 for pane in self.panes if pane.is_running())
        busy_once = sum(1 for pane in self.panes if pane.busy_mode == "once")
        if running or busy_once:
            message = "当前还有任务正在运行，关闭信息监控台会停止这些任务。确定关闭吗？"
            if not messagebox.askyesno("正在运行", message):
                return
            self.stop_all_tasks_quietly()
        self.destroy()

    def _refresh_summary(self) -> None:
        for pane in self.panes:
            marker = "  ●" if pane.is_busy() else ""
            self.tabs.tab(pane, text=pane.definition.title + marker)
        total = len(self.panes)
        running = sum(1 for pane in self.panes if pane.is_running())
        busy_once = sum(1 for pane in self.panes if pane.busy_mode == "once")
        idle = sum(1 for pane in self.panes if not pane.is_busy())
        self.summary_var.set(f"来源 {total} | 持续运行 {running} | 单次任务 {busy_once} | 空闲 {idle}")
