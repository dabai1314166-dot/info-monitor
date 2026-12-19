from __future__ import annotations

import json
import time
from pathlib import Path

from content_tools.delivery import save_json

from .bilibili import BilibiliItem


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = self._load()

    def source_exists(self, mid: str) -> bool:
        return mid in (self.data.get("seen") or {})

    def is_seen(self, item: BilibiliItem) -> bool:
        source = self.data.get("seen", {}).get(item.author_mid, {})
        return item.item_id in source.get(item.kind, {})

    def initialize(self, mid: str, items: list[BilibiliItem]) -> None:
        self.data.setdefault("seen", {}).setdefault(mid, {})
        for item in items:
            self.mark_seen(item)
        self.save()

    def mark_seen(self, item: BilibiliItem) -> None:
        self._bucket(item.author_mid, item.kind)[item.item_id] = {
            "title": item.title,
            "url": item.url,
            "published_at": item.published_at,
            "seen_at": int(time.time()),
        }

    def save(self) -> None:
        save_json(self.path, self.data)

    def _bucket(self, mid: str, kind: str) -> dict:
        seen = self.data.setdefault("seen", {})
        source = seen.setdefault(mid, {})
        return source.setdefault(kind, {})

    def _load(self) -> dict:
        if not self.path.exists():
            return {"version": 1, "created_at": int(time.time()), "seen": {}}
        return json.loads(self.path.read_text(encoding="utf-8-sig"))
