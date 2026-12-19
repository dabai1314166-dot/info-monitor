from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

import yaml


DEFAULT_CONFIG: dict[str, Any] = {
    "check_interval_seconds": 60,
    "retry_delay_seconds": 20,
    "record_root": "recordings",
    "streamlink_bin": "streamlink",
    "quality": "best",
    "max_segment_minutes": 60,
    "streamlink_args": [],
    "rooms": [],
}


class DouyinSettings(ttk.Frame):
    def __init__(self, master, path: Path, log, saved):
        super().__init__(master)
        self.path = path
        self.append_log = log
        self.saved = saved
        self.config_data = self.load_config()

        self.room_name_var = tk.StringVar()
        self.room_url_var = tk.StringVar()
        self.room_enabled_var = tk.BooleanVar(value=True)
        self.quality_var = tk.StringVar(value=self.config_data.get("quality", "best"))
        self.segment_var = tk.StringVar(value=str(self.config_data.get("max_segment_minutes", 60)))
        self.interval_var = tk.StringVar(value=str(self.config_data.get("check_interval_seconds", 60)))

        self.record_root_var = tk.StringVar(value=str(self.config_data.get("record_root", "recordings")))
        self._build_ui()
        self.refresh_room_table()

    def load_config(self) -> dict[str, Any]:
        raw = yaml.safe_load(self.path.read_text(encoding="utf-8-sig")) if self.path.exists() else {}
        if not isinstance(raw, dict) or not isinstance(raw.get("rooms", []), list):
            raise ValueError("直播配置格式错误")
        return {**DEFAULT_CONFIG, "rooms": [], **raw}

    def save_config(self, *, show_error: bool = True) -> bool:
        self.config_data["quality"] = self.quality_var.get().strip() or "best"
        self.config_data["check_interval_seconds"] = self._int_from(self.interval_var.get(), 60)
        self.config_data["max_segment_minutes"] = self._int_from(self.segment_var.get(), 60)
        self.config_data["record_root"] = self.record_root_var.get().strip() or "recordings"
        if getattr(sys, "frozen", False):
            self.config_data["streamlink_bin"] = "__internal_streamlink__"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
            with tmp_path.open("w", encoding="utf-8") as fh:
                yaml.safe_dump(self.config_data, fh, allow_unicode=True, sort_keys=False)
            tmp_path.replace(self.path)
        except Exception as exc:
            if show_error:
                messagebox.showerror("保存失败", str(exc))
            self.append_log(f"配置保存失败：{exc}\n")
            return False
        self.append_log("配置已保存。\n")
        self.saved()
        return True

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        main = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        main.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 14))

        left = ttk.Frame(main, padding=10)
        right = ttk.Frame(main, padding=10)
        main.add(left, weight=3)
        main.add(right, weight=2)

        self._build_room_list(left)
        self._build_controls(right)

    def _build_room_list(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(1, weight=1)

        ttk.Label(parent, text="主播列表", font=("Microsoft YaHei UI", 11, "bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )

        columns = ("enabled", "name", "url", "quality", "segment")
        self.room_table = ttk.Treeview(parent, columns=columns, show="headings", selectmode="browse")
        self.room_table.heading("enabled", text="启用")
        self.room_table.heading("name", text="主播名")
        self.room_table.heading("url", text="主播主页")
        self.room_table.heading("quality", text="清晰度")
        self.room_table.heading("segment", text="分段")
        self.room_table.column("enabled", width=54, anchor="center", stretch=False)
        self.room_table.column("name", width=130, stretch=False)
        self.room_table.column("url", width=310)
        self.room_table.column("quality", width=70, stretch=False)
        self.room_table.column("segment", width=64, anchor="center", stretch=False)
        self.room_table.grid(row=1, column=0, sticky="nsew")
        self.room_table.bind("<<TreeviewSelect>>", self.on_room_selected)

        scrollbar = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=self.room_table.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.room_table.configure(yscrollcommand=scrollbar.set)

        form = ttk.LabelFrame(parent, text="添加或编辑主播", padding=10)
        form.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="主播名").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.room_name_var).grid(row=0, column=1, sticky="ew", pady=3)

        ttk.Label(form, text="链接").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.room_url_var).grid(row=1, column=1, sticky="ew", pady=3)
        ttk.Label(form, text="推荐粘贴直播间分享链接；主页分享链接可能无法拿到可录制流").grid(
            row=2, column=1, sticky="w", pady=(0, 4)
        )

        ttk.Checkbutton(form, text="启用监控", variable=self.room_enabled_var).grid(
            row=3, column=1, sticky="w", pady=(4, 8)
        )

        buttons = ttk.Frame(form)
        buttons.grid(row=4, column=0, columnspan=2, sticky="ew")
        ttk.Button(buttons, text="添加主播", command=self.add_room).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(buttons, text="更新选中", command=self.update_room).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(buttons, text="删除选中", command=self.delete_room).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(buttons, text="清空输入", command=self.clear_room_form).pack(side=tk.LEFT)

    def _build_controls(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(3, weight=1)
        settings = ttk.LabelFrame(parent, text="录制默认值 · 添加或更新主播时应用", padding=10)
        settings.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        settings.columnconfigure(1, weight=1)

        ttk.Label(settings, text="检查间隔(秒)").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(settings, textvariable=self.interval_var, width=10).grid(row=0, column=1, sticky="ew", pady=4)

        ttk.Label(settings, text="清晰度").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Combobox(
            settings,
            textvariable=self.quality_var,
            values=("best", "worst", "1080p", "720p"),
        ).grid(row=1, column=1, sticky="ew", pady=4)

        ttk.Label(settings, text="分段分钟").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(settings, textvariable=self.segment_var, width=10).grid(row=2, column=1, sticky="ew", pady=4)

        ttk.Label(settings, text="录制目录").grid(row=3, column=0, sticky="w", pady=4)
        path_row = ttk.Frame(settings)
        path_row.grid(row=3, column=1, sticky="ew", pady=4)
        path_row.columnconfigure(0, weight=1)
        ttk.Entry(path_row, textvariable=self.record_root_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(path_row, text="选择", width=6, command=self.choose_record_root).grid(
            row=0, column=1, padx=(6, 0)
        )

        ttk.Button(settings, text="保存设置", command=self.save_config).grid(
            row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0)
        )

    def refresh_room_table(self) -> None:
        self.room_table.delete(*self.room_table.get_children())
        for idx, room in enumerate(self.config_data.get("rooms", [])):
            self.room_table.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(
                    "是" if room.get("enabled", True) else "否",
                    room.get("name", ""),
                    room.get("url", ""),
                    room.get("quality") or self.config_data.get("quality", "best"),
                    room.get("max_segment_minutes") or self.config_data.get("max_segment_minutes", 60),
                ),
            )

    def add_room(self) -> None:
        room = self.room_from_form()
        if room is None:
            return
        previous_rooms = list(self.config_data.get("rooms", []))
        self.config_data.setdefault("rooms", []).append(room)
        if not self.save_config():
            self.config_data["rooms"] = previous_rooms
            return
        self.refresh_room_table()
        self.clear_room_form()

    def update_room(self) -> None:
        index = self.selected_room_index()
        if index is None:
            messagebox.showinfo("请选择主播", "先在左侧列表里选择一个主播。")
            return
        room = self.room_from_form()
        if room is None:
            return
        previous_room = dict(self.config_data["rooms"][index])
        self.config_data["rooms"][index] = {**previous_room, **room, "extra_args": previous_room.get("extra_args", [])}
        if not self.save_config():
            self.config_data["rooms"][index] = previous_room
            return
        self.refresh_room_table()

    def delete_room(self) -> None:
        index = self.selected_room_index()
        if index is None:
            messagebox.showinfo("请选择主播", "先在左侧列表里选择一个主播。")
            return
        room_name = self.config_data["rooms"][index].get("name", "这个主播")
        if not messagebox.askyesno("删除主播", f"确定删除 {room_name} 吗？"):
            return
        removed_room = self.config_data["rooms"][index]
        del self.config_data["rooms"][index]
        if not self.save_config():
            self.config_data["rooms"].insert(index, removed_room)
            return
        self.refresh_room_table()
        self.clear_room_form()

    def room_from_form(self) -> dict[str, Any] | None:
        name = self.room_name_var.get().strip()
        url = self.room_url_var.get().strip()
        if not name:
            messagebox.showerror("缺少主播名", "请填写主播名。")
            return None
        if not url:
            messagebox.showerror("缺少主播主页", "请填写抖音主播主页、分享链接、直播间地址或房间号。")
            return None
        return {
            "name": name,
            "url": url,
            "enabled": bool(self.room_enabled_var.get()),
            "quality": self.quality_var.get().strip() or "best",
            "max_segment_minutes": self._int_from(self.segment_var.get(), 60),
            "extra_args": [],
        }

    def on_room_selected(self, _event: tk.Event) -> None:
        index = self.selected_room_index()
        if index is None:
            return
        room = self.config_data["rooms"][index]
        self.room_name_var.set(str(room.get("name", "")))
        self.room_url_var.set(str(room.get("url", "")))
        self.room_enabled_var.set(bool(room.get("enabled", True)))

    def selected_room_index(self) -> int | None:
        selection = self.room_table.selection()
        if not selection:
            return None
        return int(selection[0])

    def clear_room_form(self) -> None:
        self.room_name_var.set("")
        self.room_url_var.set("")
        self.room_enabled_var.set(True)
        self.room_table.selection_remove(self.room_table.selection())

    def choose_record_root(self) -> None:
        initial_dir = self.record_root_path()
        initial_dir.mkdir(parents=True, exist_ok=True)
        selected = filedialog.askdirectory(
            title="选择录制保存目录",
            initialdir=str(initial_dir),
            mustexist=False,
        )
        if selected:
            self.record_root_var.set(selected)
            self.save_config()

    def record_root_path(self) -> Path:
        value = self.record_root_var.get().strip() or "recordings"
        path = Path(value)
        if not path.is_absolute():
            path = self.path.parent / path
        return path

    @staticmethod
    def _int_from(value: str, default: int) -> int:
        try:
            return max(0, int(value.strip()))
        except ValueError:
            return default
