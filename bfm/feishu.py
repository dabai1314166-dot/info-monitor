from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from content_tools.feishu import FeishuClient, FeishuResult

from .bilibili import BilibiliItem


class FeishuNotifier(FeishuClient):
    def send_item(self, item: BilibiliItem) -> FeishuResult:
        return self.send(self._payload(item))

    def _payload(self, item: BilibiliItem) -> dict[str, Any]:
        title = f"B站{self._kind_name(item.kind)}更新：{item.author_name}"
        published = self._format_time(item.published_at)
        desc = item.description.strip()
        if len(desc) > 140:
            desc = desc[:137] + "..."

        content = (
            f"**{self._escape_md(item.title)}**\n"
            f"UP主：{self._escape_md(item.author_name)}\n"
            f"发布时间：{published}"
        )
        if desc:
            content += f"\n\n{self._escape_md(desc)}"

        payload: dict[str, Any] = {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "template": "blue" if item.kind == "video" else "green",
                    "title": {"tag": "plain_text", "content": title},
                },
                "elements": [
                    {"tag": "div", "text": {"tag": "lark_md", "content": content}},
                    {
                        "tag": "action",
                        "actions": [
                            {
                                "tag": "button",
                                "text": {"tag": "plain_text", "content": "打开更新"},
                                "url": item.url,
                                "type": "primary",
                            }
                        ],
                    },
                ],
            },
        }
        return payload

    def _format_time(self, timestamp: int) -> str:
        if not timestamp:
            return "未知"
        try:
            tz = ZoneInfo("Asia/Shanghai")
        except Exception:
            tz = timezone(timedelta(hours=8))
        return datetime.fromtimestamp(timestamp, tz=tz).strftime("%Y-%m-%d %H:%M")

    def _kind_name(self, kind: str) -> str:
        if kind == "video":
            return "视频"
        if kind == "opus":
            return "图文"
        return "专栏"
