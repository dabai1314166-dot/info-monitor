from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any
from urllib.request import Request, urlopen

from content_tools.delivery import check_feishu_ack



@dataclass(frozen=True)
class FeishuResult:
    status_code: int
    body: str


class FeishuClient:
    def __init__(self, webhook_url: str, *, secret: str = "", timeout_seconds: int = 15) -> None:
        self.webhook_url = webhook_url
        self.secret = secret
        self.timeout_seconds = timeout_seconds

    def send(self, payload: dict[str, Any]) -> FeishuResult:
        if self.secret:
            timestamp = str(int(time.time()))
            payload["timestamp"] = timestamp
            payload["sign"] = self._sign(timestamp)
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = Request(
            self.webhook_url,
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urlopen(request, timeout=self.timeout_seconds) as response:
            result = FeishuResult(
                status_code=response.status,
                body=response.read().decode("utf-8", errors="replace"),
            )
        check_feishu_ack(result.status_code, result.body)
        return result

    def _sign(self, timestamp: str) -> str:
        string_to_sign = f"{timestamp}\n{self.secret}"
        digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        return base64.b64encode(digest).decode("utf-8")

    def _escape_md(self, value: str) -> str:
        return value.replace("<", "＜").replace(">", "＞")
