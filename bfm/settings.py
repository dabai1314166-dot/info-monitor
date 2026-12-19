from __future__ import annotations

import json
import queue
import re
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from content_tools.delivery import save_json
from bfm.config import parse_config
from bfm.monitor import close_client, create_bilibili_client


def extract_opus_id(value: str) -> str:
    match = re.search(r"(?:opus/)?(\d{8,})", value)
    return match.group(1) if match else ""


def extract_mid(value: str) -> str:
    value = value.strip()
    match = re.search(r"space\.bilibili\.com/(\d+)", value)
    if match:
        return match.group(1)
    if re.fullmatch(r"\d+", value):
        return value
    return ""


class BulkAddDialog(tk.Toplevel):
    def __init__(self, app: "BiliSettings") -> None:
        super().__init__(app)
        self.app = app
        self.title("批量添加博主")
        self.geometry("520x360")
        self.transient(app.winfo_toplevel())
        self.grab_set()

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="每行一个 MID、空间链接或 opus 链接").pack(anchor=tk.W)
        self.text = tk.Text(frame, height=12, wrap=tk.WORD)
        self.text.pack(fill=tk.BOTH, expand=True, pady=(8, 10))

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="开始添加", command=self._submit).pack(side=tk.LEFT)
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side=tk.LEFT, padx=(8, 0))

    def _submit(self) -> None:
        lines = [line.strip() for line in self.text.get("1.0", tk.END).splitlines() if line.strip()]
        if lines:
            self.app._bulk_add_sources(lines)
        self.destroy()


class BiliSettings(ttk.Frame):
    def __init__(self, master, path: Path, log, saved):
        super().__init__(master, padding=10)
        self.path = path
        self._log = log
        self.saved = saved
        self.sources = []
        self.log_queue = queue.Queue()
        self.worker = None
        self.running = False
        self.columnconfigure((0, 1), weight=1)
        self.rowconfigure(0, weight=1)
        left = ttk.LabelFrame(self, text="读取与通知", padding=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        right = ttk.LabelFrame(self, text="UP 主 · 点击列表中的开关可切换类型", padding=10)
        right.grid(row=0, column=1, sticky="nsew")
        self._build_basic_tab(left)
        self._build_source_tab(right)
        self.save_button = ttk.Button(right, text="保存配置", command=self.save_config)
        self.save_button.pack(fill="x", pady=(12, 0))
        self._load_config_to_ui()
        self._saved_snapshot = self._snapshot()
        self.after(120, self._poll_log_queue)

    def _snapshot(self):
        try:
            return json.dumps(self._build_config_dict(lookup=True), sort_keys=True)
        except ValueError:
            return None

    def has_changes(self):
        return self._snapshot() != self._saved_snapshot

    def _build_basic_tab(self, parent: ttk.Frame) -> None:
        self.webhook_var = tk.StringVar()
        self.secret_var = tk.StringVar()
        self.interval_var = tk.StringVar(value="300")
        self.state_path_var = tk.StringVar(value="state.json")
        self.fetch_mode_var = tk.StringVar(value="http")
        self.page_size_var = tk.StringVar(value="10")
        self.timeout_var = tk.StringVar(value="15")
        self.cookie_var = tk.StringVar()
        self.browser_profile_var = tk.StringVar(value="browser-profile")
        self.browser_channel_var = tk.StringVar(value="chrome")
        self.browser_wait_var = tk.StringVar(value="0")
        self.browser_headless_var = tk.BooleanVar(value=False)

        self._field(parent, "飞书 Webhook", self.webhook_var, row=0, show="*")
        self._field(parent, "飞书签名密钥", self.secret_var, row=1, show="*")
        self._field(parent, "检查间隔秒", self.interval_var, row=2)
        self._field(parent, "状态文件", self.state_path_var, row=3)

        ttk.Label(parent, text="读取方式").grid(row=4, column=0, sticky=tk.W, pady=3)
        mode = ttk.Combobox(parent, textvariable=self.fetch_mode_var, values=("http", "browser"), state="readonly")
        mode.grid(row=4, column=1, sticky=tk.EW, pady=3)

        self._field(parent, "每次读取条数", self.page_size_var, row=5)
        self._field(parent, "请求超时秒", self.timeout_var, row=6)
        self._field(parent, "B站 Cookie", self.cookie_var, row=7, show="*")
        self._field(parent, "浏览器资料夹", self.browser_profile_var, row=8)
        self._field(parent, "浏览器通道", self.browser_channel_var, row=9)
        self._field(parent, "浏览器等待秒", self.browser_wait_var, row=10)

        ttk.Checkbutton(parent, text="无窗口运行浏览器", variable=self.browser_headless_var).grid(
            row=11, column=1, sticky=tk.W, pady=8
        )
        parent.columnconfigure(1, weight=1)

    def _build_source_tab(self, parent: ttk.Frame) -> None:
        self.mid_var = tk.StringVar()
        self.name_var = tk.StringVar()
        self.opus_url_var = tk.StringVar()
        self.video_var = tk.BooleanVar(value=True)
        self.article_var = tk.BooleanVar(value=True)
        self.opus_var = tk.BooleanVar(value=True)

        columns = ("mid", "name", "video", "article", "opus")
        self.source_tree = ttk.Treeview(parent, columns=columns, show="headings", height=9)
        self.source_tree.heading("mid", text="MID")
        self.source_tree.heading("name", text="备注")
        self.source_tree.heading("video", text="视频")
        self.source_tree.heading("article", text="专栏")
        self.source_tree.heading("opus", text="图文")
        self.source_tree.column("mid", width=110, anchor=tk.W)
        self.source_tree.column("name", width=110, anchor=tk.W)
        self.source_tree.column("video", width=54, anchor=tk.CENTER)
        self.source_tree.column("article", width=54, anchor=tk.CENTER)
        self.source_tree.column("opus", width=54, anchor=tk.CENTER)
        self.source_tree.pack(fill=tk.BOTH, expand=True)
        self.source_tree.bind("<<TreeviewSelect>>", self._on_source_selected)
        self.source_tree.bind("<Button-1>", self._on_source_cell_clicked)

        form = ttk.Frame(parent)
        form.pack(fill=tk.X, pady=(12, 0))
        self._field(form, "MID", self.mid_var, row=0)
        self._field(form, "备注", self.name_var, row=1)
        self._field(form, "Opus链接", self.opus_url_var, row=2)
        ttk.Checkbutton(form, text="视频", variable=self.video_var).grid(row=3, column=1, sticky=tk.W, pady=4)
        ttk.Checkbutton(form, text="专栏", variable=self.article_var).grid(row=3, column=1, pady=4)
        ttk.Checkbutton(form, text="图文", variable=self.opus_var).grid(row=3, column=1, sticky=tk.E, pady=4)
        form.columnconfigure(1, weight=1)

        buttons = ttk.Frame(parent)
        buttons.pack(fill=tk.X, pady=(10, 0))
        self.resolve_button = ttk.Button(buttons, text="读取链接", command=self._resolve_opus_from_ui)
        self.bulk_button = ttk.Button(buttons, text="批量添加", command=self._open_bulk_dialog)
        ttk.Button(buttons, text="添加/更新", command=self._upsert_source).pack(side=tk.LEFT)
        self.resolve_button.pack(side=tk.LEFT, padx=(8, 0))
        self.bulk_button.pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(buttons, text="删除", command=self._remove_source).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(buttons, text="清空输入", command=self._clear_source_form).pack(side=tk.LEFT, padx=(8, 0))

    def _field(self, parent: ttk.Frame, label: str, var: tk.StringVar, *, row: int, show: str | None = None) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=3, padx=(0, 10))
        entry = ttk.Entry(parent, textvariable=var, show=show)
        entry.grid(row=row, column=1, sticky=tk.EW, pady=3)

    def _load_config_to_ui(self) -> None:
        raw = self._read_config_dict()
        bilibili = raw.get("bilibili") or {}
        feishu = raw.get("feishu") or {}
        self.webhook_var.set(str(feishu.get("webhook_url") or ""))
        self.secret_var.set(str(feishu.get("secret") or ""))
        self.interval_var.set(str(raw.get("interval_seconds") or 300))
        self.state_path_var.set(str(raw.get("state_path") or "state.json"))
        self.fetch_mode_var.set(str(bilibili.get("fetch_mode") or "http"))
        self.page_size_var.set(str(bilibili.get("page_size") or 10))
        self.timeout_var.set(str(bilibili.get("request_timeout_seconds") or 15))
        self.cookie_var.set(str(bilibili.get("cookie") or ""))
        self.browser_profile_var.set(str(bilibili.get("browser_profile") or "browser-profile"))
        self.browser_channel_var.set(str(bilibili.get("browser_channel") or "chrome"))
        self.browser_wait_var.set(str(bilibili.get("browser_start_wait_seconds") or 0))
        self.browser_headless_var.set(bool(bilibili.get("browser_headless", False)))
        self.sources = list(bilibili.get("sources") or [])
        self._refresh_sources()

    def _read_config_dict(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8-sig")) if self.path.exists() else {}

    def _build_config_dict(self, *, lookup=False) -> dict:
        if not self.sources and not lookup:
            raise ValueError("至少添加一个 UP 主")
        webhook = self.webhook_var.get().strip()
        if not webhook and not lookup:
            raise ValueError("请填写飞书 Webhook")
        interval = int(self.interval_var.get())
        page_size = int(self.page_size_var.get())
        timeout = int(self.timeout_var.get())
        browser_wait = int(self.browser_wait_var.get())
        if interval < 60:
            raise ValueError("检查间隔建议不少于 60 秒")
        previous = self._read_config_dict()
        return {
            **previous,
            "interval_seconds": interval,
            "state_path": self.state_path_var.get().strip() or "state.json",
            "bilibili": {
                **(previous.get("bilibili") or {}),
                "fetch_mode": self.fetch_mode_var.get(),
                "page_size": page_size,
                "request_timeout_seconds": timeout,
                "cookie": self.cookie_var.get(),
                "browser_profile": self.browser_profile_var.get().strip() or "browser-profile",
                "browser_channel": self.browser_channel_var.get().strip() or "chrome",
                "browser_headless": self.browser_headless_var.get(),
                "browser_start_wait_seconds": browser_wait,
                "sources": self.sources,
            },
            "feishu": {
                "webhook_url": webhook,
                "secret": self.secret_var.get(),
            },
        }

    def save_config(self) -> bool:
        try:
            raw = self._build_config_dict()
            save_json(self.path, raw)
            self._saved_snapshot = self._snapshot()
            self._log("配置已保存。\n")
            self.saved()
            return True
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc))
            return False

    def _refresh_sources(self) -> None:
        self.source_tree.delete(*self.source_tree.get_children())
        for index, source in enumerate(self.sources):
            self.source_tree.insert(
                "",
                tk.END,
                iid=str(index),
                values=(
                    source.get("mid", ""),
                    source.get("name", ""),
                    "开" if source.get("monitor_videos", True) else "关",
                    "开" if source.get("monitor_articles", True) else "关",
                    "开" if source.get("monitor_opuses", True) else "关",
                ),
            )

    def _on_source_selected(self, _event: tk.Event) -> None:
        selected = self.source_tree.selection()
        if not selected:
            return
        source = self.sources[int(selected[0])]
        self.mid_var.set(str(source.get("mid") or ""))
        self.name_var.set(str(source.get("name") or ""))
        self.video_var.set(bool(source.get("monitor_videos", True)))
        self.article_var.set(bool(source.get("monitor_articles", True)))
        self.opus_var.set(bool(source.get("monitor_opuses", True)))

    def _on_source_cell_clicked(self, event: tk.Event) -> None:
        row_id = self.source_tree.identify_row(event.y)
        column_id = self.source_tree.identify_column(event.x)
        toggle_map = {
            "#3": "monitor_videos",
            "#4": "monitor_articles",
            "#5": "monitor_opuses",
        }
        key = toggle_map.get(column_id)
        if not row_id or not key:
            return
        index = int(row_id)
        self.sources[index][key] = not bool(self.sources[index].get(key, True))
        self._refresh_sources()
        self.source_tree.selection_set(row_id)
        self._on_source_selected(event)

    def _upsert_source(self) -> None:
        mid = extract_mid(self.mid_var.get())
        if not mid:
            messagebox.showerror("UP主", "请填写 MID")
            return
        source = {
            "mid": mid,
            "name": self.name_var.get().strip(),
            "monitor_videos": self.video_var.get(),
            "monitor_articles": self.article_var.get(),
            "monitor_opuses": self.opus_var.get(),
        }
        selected = self.source_tree.selection()
        if selected:
            self.sources[int(selected[0])] = source
        else:
            match = next((index for index, item in enumerate(self.sources) if str(item.get("mid")) == mid), None)
            if match is None:
                self.sources.append(source)
            else:
                self.sources[match] = source
        self._refresh_sources()
        self._clear_source_form()

    def _remove_source(self) -> None:
        selected = self.source_tree.selection()
        if not selected:
            return
        del self.sources[int(selected[0])]
        self._refresh_sources()
        self._clear_source_form()

    def _clear_source_form(self) -> None:
        self.source_tree.selection_remove(self.source_tree.selection())
        self.mid_var.set("")
        self.name_var.set("")
        self.opus_url_var.set("")
        self.video_var.set(True)
        self.article_var.set(True)
        self.opus_var.set(True)

    def _resolve_opus_from_ui(self):
        url = self.opus_url_var.get().strip()
        if not extract_opus_id(url):
            messagebox.showerror("读取链接", "请填写有效的 opus 链接或 ID")
            return
        self._bulk_add_sources([url], opus_only=True)

    def _open_bulk_dialog(self):
        if not self.running:
            BulkAddDialog(self)

    def _bulk_add_sources(self, lines, *, opus_only=False):
        if self.running:
            return
        try:
            raw = self._build_config_dict(lookup=True)
            config = parse_config(raw, self.path.parent, lookup=True)
        except ValueError as exc:
            messagebox.showerror("读取设置失败", str(exc))
            return
        self._set_running(True)
        self.worker = threading.Thread(target=self._lookup, args=(config, lines, opus_only), daemon=True)
        self.worker.start()

    def _lookup(self, config, lines, opus_only):
        client = None
        try:
            for line in lines:
                try:
                    mid = "" if opus_only else extract_mid(line)
                    if mid:
                        author = {"mid": mid}
                    elif opus_id := extract_opus_id(line):
                        if client is None:
                            client = create_bilibili_client(config)
                        author = client.resolve_opus_author(opus_id)
                    else:
                        raise ValueError("未识别 MID 或图文链接")
                    self.log_queue.put(("__SOURCE__", author))
                except Exception as exc:
                    self.log_queue.put(f"读取失败：{exc}\n")
        finally:
            try:
                if client is not None:
                    close_client(client)
            finally:
                self.log_queue.put("__WORKER_DONE__")

    def _poll_log_queue(self) -> None:
        try:
            while True:
                text = self.log_queue.get_nowait()
                if isinstance(text, tuple) and text[0] == "__SOURCE__":
                    self._apply_source(text[1])
                elif text == "__WORKER_DONE__":
                    self._set_running(False)
                else:
                    self._log(str(text))
        except queue.Empty:
            pass
        self.after(120, self._poll_log_queue)

    def _apply_source(self, source_data: dict[str, str]) -> None:
        mid = source_data["mid"]
        name = source_data.get("name") or ""
        self.mid_var.set(mid)
        self.name_var.set(name)
        source = {
            "mid": mid,
            "name": name,
            "monitor_videos": True,
            "monitor_articles": True,
            "monitor_opuses": True,
        }
        match = next((index for index, item in enumerate(self.sources) if str(item.get("mid")) == mid), None)
        if match is None:
            self.sources.append(source)
        elif name and not self.sources[match].get("name"):
            self.sources[match]["name"] = name
        self._refresh_sources()
        self._log(f"已读取 MID {mid}，请保存配置。\n")

    def _set_running(self, running: bool):
        self.running = running
        state = tk.DISABLED if running else tk.NORMAL
        for button in (self.save_button, self.bulk_button, self.resolve_button):
            button.configure(state=state)
