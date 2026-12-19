from __future__ import annotations

import json
import time
from pathlib import Path

from content_tools.delivery import save_json

from .x_api import Tweet, XUser


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = self._load()

    def source_exists(self, user_id: str) -> bool:
        source = self.data.get("sources", {}).get(user_id, {})
        return bool(source.get("initialized") or source.get("newest_id"))

    def newest_id(self, user_id: str) -> str:
        source = (self.data.get("sources") or {}).get(user_id) or {}
        return str(source.get("newest_id") or "")

    def is_seen(self, tweet: Tweet) -> bool:
        source = self.data.get("sources", {}).get(tweet.author_id, {})
        return tweet.tweet_id in (source.get("seen") or {})

    def mark_seen(self, tweet: Tweet) -> None:
        source = self._source(tweet.author_id)
        source.setdefault("seen", {})[tweet.tweet_id] = {
            "text": tweet.text[:160],
            "url": tweet.url,
            "created_at": tweet.created_at,
            "seen_at": int(time.time()),
        }
        newest_id = str(source.get("newest_id") or "")
        if not newest_id or int(tweet.tweet_id) > int(newest_id):
            source["newest_id"] = tweet.tweet_id
        self._trim_seen(source)

    def remember_user(self, user: XUser) -> None:
        source = self._source(user.user_id)
        source["initialized"] = True
        source["username"] = user.username
        source["name"] = user.name
        source["updated_at"] = int(time.time())

    def save(self) -> None:
        save_json(self.path, self.data)

    def _source(self, user_id: str) -> dict:
        sources = self.data.setdefault("sources", {})
        return sources.setdefault(user_id, {"seen": {}})

    def _load(self) -> dict:
        if not self.path.exists():
            return {"version": 1, "created_at": int(time.time()), "sources": {}}
        return json.loads(self.path.read_text(encoding="utf-8-sig"))

    def _trim_seen(self, source: dict) -> None:
        seen = source.get("seen") or {}
        if len(seen) <= 500:
            return
        keep_ids = sorted(seen.keys(), key=int)[-500:]
        source["seen"] = {tweet_id: seen[tweet_id] for tweet_id in keep_ids}
