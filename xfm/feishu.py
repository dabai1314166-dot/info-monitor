from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from content_tools.feishu import FeishuClient, FeishuResult

from .x_api import Tweet


MAX_IMAGE_LINKS = 4


class FeishuNotifier(FeishuClient):
    def send_tweet(self, tweet: Tweet) -> FeishuResult:
        return self.send(self._payload(tweet))

    def _payload(self, tweet: Tweet) -> dict[str, Any]:
        content = (
            f"**{self._escape_md(tweet.author_name)} 发了新推文**\n"
            f"账号：@{self._escape_md(tweet.author_username)}\n"
            f"时间：{self._format_time(tweet.created_at)}\n\n"
            f"{self._escape_md(self._short_text(tweet.text))}"
        )
        if tweet.media_count:
            content += f"\n\n包含 {tweet.media_count} 个媒体附件"
        if tweet.image_urls:
            image_links = [
                f"[图片 {index}]({self._escape_url(image_url)})"
                for index, image_url in enumerate(tweet.image_urls[:MAX_IMAGE_LINKS], start=1)
            ]
            extra_count = len(tweet.image_urls) - len(image_links)
            suffix = f"（另有 {extra_count} 张）" if extra_count > 0 else ""
            content += f"\n\n图片：{'  '.join(image_links)}{suffix}"
        content += (
            "\n\n"
            f"互动：回复 {tweet.reply_count} · 转发 {tweet.repost_count} · 引用 {tweet.quote_count} · 喜欢 {tweet.like_count}"
        )

        payload: dict[str, Any] = {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "template": "blue",
                    "title": {"tag": "plain_text", "content": "X 博主更新"},
                },
                "elements": [
                    {"tag": "div", "text": {"tag": "lark_md", "content": content}},
                    {
                        "tag": "action",
                        "actions": [
                            {
                                "tag": "button",
                                "text": {"tag": "plain_text", "content": "打开推文"},
                                "url": tweet.url,
                                "type": "primary",
                            }
                        ],
                    },
                ],
            },
        }
        return payload

    def _format_time(self, value: str) -> str:
        if not value:
            return "未知"
        try:
            tz = ZoneInfo("Asia/Shanghai")
        except Exception:
            tz = timezone(timedelta(hours=8))
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
        return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M")

    def _short_text(self, text: str) -> str:
        text = text.strip()
        if len(text) <= 800:
            return text
        return text[:797] + "..."


    def _escape_url(self, value: str) -> str:
        return value.replace(")", "%29").replace(" ", "%20")
