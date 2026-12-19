from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_BASE = "https://api.x.com/2"


@dataclass(frozen=True)
class XUser:
    user_id: str
    username: str
    name: str


@dataclass(frozen=True)
class Tweet:
    tweet_id: str
    author_id: str
    author_username: str
    author_name: str
    text: str
    created_at: str
    url: str
    is_reply: bool
    is_retweet: bool
    like_count: int = 0
    reply_count: int = 0
    repost_count: int = 0
    quote_count: int = 0
    media_count: int = 0
    image_urls: tuple[str, ...] = ()

    @property
    def created_timestamp(self) -> int:
        if not self.created_at:
            return 0
        try:
            return int(datetime.fromisoformat(self.created_at.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return 0


class XApiClient:
    def __init__(self, bearer_token: str, *, timeout_seconds: int = 20) -> None:
        self.bearer_token = bearer_token
        self.timeout_seconds = timeout_seconds

    def get_user_by_username(self, username: str) -> XUser:
        payload = self._get(
            f"{API_BASE}/users/by/username/{username}",
            {
                "user.fields": "id,name,username",
            },
        )
        data = payload.get("data") or {}
        if not data.get("id"):
            raise RuntimeError(f"没有找到 X 用户 @{username}")
        return XUser(user_id=str(data["id"]), username=str(data.get("username") or username), name=str(data.get("name") or username))

    def get_user_by_id(self, user_id: str) -> XUser:
        payload = self._get(
            f"{API_BASE}/users/{user_id}",
            {
                "user.fields": "id,name,username",
            },
        )
        data = payload.get("data") or {}
        if not data.get("id"):
            raise RuntimeError(f"没有找到 X 用户 ID {user_id}")
        return XUser(user_id=str(data["id"]), username=str(data.get("username") or user_id), name=str(data.get("name") or user_id))

    def get_user_tweets(
        self,
        user: XUser,
        *,
        max_results: int = 10,
        since_id: str = "",
        include_replies: bool = False,
        include_retweets: bool = False,
    ) -> list[Tweet]:
        params: dict[str, str | int] = {
            "max_results": max(5, min(100, max_results)),
            "tweet.fields": "id,text,created_at,author_id,conversation_id,in_reply_to_user_id,referenced_tweets,public_metrics,attachments",
            "expansions": "attachments.media_keys",
            "media.fields": "media_key,type,url,preview_image_url",
        }
        excludes: list[str] = []
        if not include_replies:
            excludes.append("replies")
        if not include_retweets:
            excludes.append("retweets")
        if excludes:
            params["exclude"] = ",".join(excludes)
        if since_id:
            params["since_id"] = since_id

        # A first baseline covers only the requested recent page. Once a cursor
        # exists, collect all newer pages before committing the newest ID.
        tweets: dict[str, Tweet] = {}
        tokens: set[str] = set()
        while True:
            payload = self._get(f"{API_BASE}/users/{user.user_id}/tweets", dict(params))
            if payload.get("errors") and not payload.get("data"):
                raise RuntimeError("X API 返回错误，未更新已读位置")
            for tweet in self._parse_page(user, payload):
                tweets[tweet.tweet_id] = tweet
            token = (payload.get("meta") or {}).get("next_token")
            if not since_id or not token:
                break
            if token in tokens:
                raise RuntimeError("X API 返回了重复分页标记，未更新已读位置")
            tokens.add(token)
            params["pagination_token"] = token
        return sorted(tweets.values(), key=lambda item: int(item.tweet_id))

    def _parse_page(self, user: XUser, payload: dict[str, Any]) -> list[Tweet]:
        media_count_by_tweet = self._media_count_by_tweet(payload)
        image_urls_by_tweet = self._image_urls_by_tweet(payload)
        tweets = []
        for raw in payload.get("data") or []:
            metrics = raw.get("public_metrics") or {}
            refs = raw.get("referenced_tweets") or []
            tweets.append(
                Tweet(
                    tweet_id=str(raw["id"]),
                    author_id=str(raw.get("author_id") or user.user_id),
                    author_username=user.username,
                    author_name=user.name,
                    text=str(raw.get("text") or ""),
                    created_at=str(raw.get("created_at") or ""),
                    url=f"https://x.com/{user.username}/status/{raw['id']}",
                    is_reply=bool(raw.get("in_reply_to_user_id")),
                    is_retweet=any(item.get("type") == "retweeted" for item in refs),
                    like_count=int(metrics.get("like_count") or 0),
                    reply_count=int(metrics.get("reply_count") or 0),
                    repost_count=int(metrics.get("retweet_count") or 0),
                    quote_count=int(metrics.get("quote_count") or 0),
                    media_count=media_count_by_tweet.get(str(raw["id"]), 0),
                    image_urls=tuple(image_urls_by_tweet.get(str(raw["id"]), [])),
                )
            )
        return tweets

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        full_url = f"{url}?{urlencode(params)}" if params else url
        request = Request(
            full_url,
            headers={
                "Authorization": f"Bearer {self.bearer_token}",
                "User-Agent": "x-feishu-monitor/1.0",
            },
            method="GET",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            body = error.read().decode("utf-8", errors="replace")
            reset = error.headers.get("x-rate-limit-reset")
            if error.code == 429 and reset:
                wait_seconds = max(0, int(reset) - int(time.time()))
                raise RuntimeError(f"X API 频率限制，约 {wait_seconds} 秒后恢复：{body}") from error
            raise RuntimeError(f"X API HTTP {error.code}: {body}") from error

    def _media_count_by_tweet(self, payload: dict[str, Any]) -> dict[str, int]:
        result: dict[str, int] = {}
        for raw in payload.get("data") or []:
            media_keys = ((raw.get("attachments") or {}).get("media_keys") or [])
            result[str(raw["id"])] = len(media_keys)
        return result

    def _image_urls_by_tweet(self, payload: dict[str, Any]) -> dict[str, list[str]]:
        media_by_key: dict[str, dict[str, Any]] = {}
        for media in (payload.get("includes") or {}).get("media") or []:
            media_key = str(media.get("media_key") or "")
            if media_key:
                media_by_key[media_key] = media

        result: dict[str, list[str]] = {}
        for raw in payload.get("data") or []:
            urls: list[str] = []
            for media_key in (raw.get("attachments") or {}).get("media_keys") or []:
                media = media_by_key.get(str(media_key)) or {}
                if media.get("type") != "photo":
                    continue
                image_url = str(media.get("url") or media.get("preview_image_url") or "")
                if image_url:
                    urls.append(image_url)
            result[str(raw["id"])] = urls
        return result
