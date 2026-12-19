from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SourceConfig:
    username: str = ""
    user_id: str = ""
    name: str = ""
    include_replies: bool = False
    include_retweets: bool = False
    enabled: bool = True


@dataclass(frozen=True)
class XConfig:
    bearer_token: str
    sources: list[SourceConfig]
    page_size: int = 10
    request_timeout_seconds: int = 20


@dataclass(frozen=True)
class FeishuConfig:
    webhook_url: str
    secret: str = ""
    timeout_seconds: int = 15


@dataclass(frozen=True)
class AppConfig:
    interval_seconds: int
    state_path: Path
    x: XConfig
    feishu: FeishuConfig


def load_config(path: Path) -> AppConfig:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    base_dir = path.parent
    x_raw = raw.get("x") or {}
    feishu_raw = raw.get("feishu") or {}

    sources = [_source_config(item) for item in x_raw.get("sources", [])]
    sources = [source for source in sources if source.enabled]
    if not sources:
        raise ValueError("config.json 里至少要配置一个启用的 x.sources")

    bearer_token = str(x_raw.get("bearer_token") or os.environ.get("X_BEARER_TOKEN") or "").strip()
    if not bearer_token:
        raise ValueError("请在 config.json 的 x.bearer_token 或环境变量 X_BEARER_TOKEN 里填写 X API Bearer Token")

    webhook_url = str(feishu_raw.get("webhook_url") or os.environ.get("FEISHU_WEBHOOK_URL") or "").strip()
    if not webhook_url:
        raise ValueError("请在 config.json 的 feishu.webhook_url 或环境变量 FEISHU_WEBHOOK_URL 里填写飞书机器人 webhook")

    state_path = Path(str(raw.get("state_path") or "state.json"))
    if not state_path.is_absolute():
        state_path = base_dir / state_path

    return AppConfig(
        interval_seconds=max(30, int(raw.get("interval_seconds") or 300)),
        state_path=state_path,
        x=XConfig(
            bearer_token=bearer_token,
            sources=sources,
            page_size=min(100, max(5, int(x_raw.get("page_size") or 10))),
            request_timeout_seconds=max(5, int(x_raw.get("request_timeout_seconds") or 20)),
        ),
        feishu=FeishuConfig(
            webhook_url=webhook_url,
            secret=str(feishu_raw.get("secret") or os.environ.get("FEISHU_SECRET") or "").strip(),
            timeout_seconds=max(5, int(feishu_raw.get("timeout_seconds") or 15)),
        ),
    )


def _source_config(raw: dict[str, Any]) -> SourceConfig:
    username = str(raw.get("username") or "").strip().lstrip("@")
    user_id = str(raw.get("user_id") or "").strip()
    if not username and not user_id:
        raise ValueError("x.sources 每一项至少要填写 username 或 user_id")
    return SourceConfig(
        username=username,
        user_id=user_id,
        name=str(raw.get("name") or "").strip(),
        include_replies=bool(raw.get("include_replies", False)),
        include_retweets=bool(raw.get("include_retweets", False)),
        enabled=bool(raw.get("enabled", True)),
    )
