from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from content_tools.delivery import save_json

class XSettings(ttk.Frame):
    def __init__(self, master, path: Path, log, saved):
        super().__init__(master)
        self.path = path
        self._log = log
        self.saved = saved
        self.bearer_var = tk.StringVar()
        self.webhook_var = tk.StringVar()
        self.secret_var = tk.StringVar()
        self.interval_var = tk.StringVar(value="300")
        self.include_replies_var = tk.BooleanVar(value=False)
        self.include_retweets_var = tk.BooleanVar(value=False)

        self._build_ui()
        self._load_config()
        self._saved_snapshot = self._snapshot()

    def _snapshot(self):
        try:
            return json.dumps(self._config_from_ui(), sort_keys=True)
        except ValueError:
            return None

    def has_changes(self):
        return self._snapshot() != self._saved_snapshot

    def _build_ui(self) -> None:
        container = ttk.Frame(self, padding=14)
        container.pack(fill=tk.BOTH, expand=True)
        container.columnconfigure(1, weight=1)
        container.rowconfigure(4, weight=1)

        ttk.Label(container, text="X Bearer Token").grid(row=0, column=0, sticky=tk.W, pady=5)
        ttk.Entry(container, textvariable=self.bearer_var, show="*", width=64).grid(row=0, column=1, sticky=tk.EW, pady=5)

        ttk.Label(container, text="飞书 Webhook").grid(row=1, column=0, sticky=tk.W, pady=5)
        ttk.Entry(container, textvariable=self.webhook_var, show="*", width=64).grid(row=1, column=1, sticky=tk.EW, pady=5)

        ttk.Label(container, text="飞书签名密钥").grid(row=2, column=0, sticky=tk.W, pady=5)
        ttk.Entry(container, textvariable=self.secret_var, show="*", width=64).grid(row=2, column=1, sticky=tk.EW, pady=5)

        options = ttk.Frame(container)
        options.grid(row=3, column=1, sticky=tk.W, pady=5)
        ttk.Label(options, text="检查间隔 秒").pack(side=tk.LEFT)
        ttk.Entry(options, textvariable=self.interval_var, width=8).pack(side=tk.LEFT, padx=(8, 18))
        ttk.Checkbutton(options, text="包含回复", variable=self.include_replies_var).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(options, text="包含转推", variable=self.include_retweets_var).pack(side=tk.LEFT)

        ttk.Label(container, text="X 博主名单").grid(row=4, column=0, sticky=tk.NW, pady=5)
        source_frame = ttk.Frame(container)
        source_frame.grid(row=4, column=1, sticky=tk.NSEW, pady=5)
        source_frame.rowconfigure(0, weight=1)
        source_frame.columnconfigure(0, weight=1)
        self.sources_text = tk.Text(source_frame, height=8, wrap=tk.NONE)
        self.sources_text.grid(row=0, column=0, sticky=tk.NSEW)
        source_scroll = ttk.Scrollbar(source_frame, orient=tk.VERTICAL, command=self.sources_text.yview)
        source_scroll.grid(row=0, column=1, sticky=tk.NS)
        self.sources_text.configure(yscrollcommand=source_scroll.set)


        ttk.Label(container, text="每行一个：@用户名 | 备注，或 id:数字用户ID").grid(row=5, column=1, sticky="w")
        ttk.Button(container, text="保存配置", command=self.save_config).grid(row=6, column=1, sticky="e")

    def _load_config(self) -> None:
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        else:
            raw = {
                "interval_seconds": 300,
                "x": {"bearer_token": "", "sources": []},
                "feishu": {"webhook_url": "", "secret": ""},
            }
        self.raw_config = raw
        x_raw = raw.get("x") or {}
        feishu_raw = raw.get("feishu") or {}
        self.bearer_var.set(str(x_raw.get("bearer_token") or ""))
        self.webhook_var.set(str(feishu_raw.get("webhook_url") or ""))
        self.secret_var.set(str(feishu_raw.get("secret") or ""))
        self.interval_var.set(str(raw.get("interval_seconds") or 300))
        sources = x_raw.get("sources") or []
        self.sources_text.delete("1.0", tk.END)
        lines = []
        for source in sources:
            if not source.get("enabled", True):
                continue
            username = str(source.get("username") or "").lstrip("@")
            if not username and source.get("user_id"):
                username = f"id:{source['user_id']}"
            name = str(source.get("name") or "")
            if username and name:
                lines.append(f"{username} | {name}")
            elif username:
                lines.append(username)
            self.include_replies_var.set(bool(source.get("include_replies", self.include_replies_var.get())))
            self.include_retweets_var.set(bool(source.get("include_retweets", self.include_retweets_var.get())))
        self.sources_text.insert("1.0", "\n".join(lines))
        self.original_flags = (self.include_replies_var.get(), self.include_retweets_var.get())

    def save_config(self) -> bool:
        try:
            raw = self._config_from_ui()
            save_json(self.path, raw)
            self.raw_config = raw
            self.original_flags = (self.include_replies_var.get(), self.include_retweets_var.get())
            self._saved_snapshot = self._snapshot()
            self._log("配置已保存。\n")
            self.saved()
            return True
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc))
            return False

    def _config_from_ui(self) -> dict:
        previous = self.raw_config.get("x") or {}
        existing = {}
        sources = []
        for source in previous.get("sources", []):
            if not source.get("enabled", True):
                sources.append(source)
                continue
            key = str(source.get("username") or "").lstrip("@") or f"id:{source.get('user_id')}"
            existing[key.lower()] = source
        flags = (self.include_replies_var.get(), self.include_retweets_var.get())
        seen = set()
        for raw_line in self.sources_text.get("1.0", tk.END).splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if "|" in line:
                username, name = [item.strip() for item in line.split("|", 1)]
            else:
                username, name = line, ""
            username = username.lstrip("@")
            if not username or username.lower() in seen:
                continue
            seen.add(username.lower())
            entry = dict(existing.get(username.lower(), {}))
            if username.startswith("id:"):
                if not username[3:].isdigit():
                    raise ValueError("id: 后请填写数字用户 ID")
                entry.update(user_id=username[3:], username="")
            else:
                entry["username"] = username
            entry.update(name=name, enabled=True)
            for i, key in enumerate(("include_replies", "include_retweets")):
                if flags[i] != self.original_flags[i] or username.lower() not in existing:
                    entry[key] = flags[i]
            sources.append(entry)
        if not seen:
            raise ValueError("请至少填写一个 X 博主用户名")
        return {
            **self.raw_config,
            "interval_seconds": int(self.interval_var.get() or "300"),
            "state_path": self.raw_config.get("state_path") or "state.json",
            "x": {
                **previous,
                "bearer_token": self.bearer_var.get().strip(),
                "sources": sources,
            },
            "feishu": {
                **(self.raw_config.get("feishu") or {}),
                "webhook_url": self.webhook_var.get().strip(),
                "secret": self.secret_var.get().strip(),
            },
        }
