from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from content_tools.paths import config_path


DEFAULT_CONFIG = config_path("bilibili")


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0 Safari/537.36"
)


@dataclass(frozen=True)
class SourceConfig:
    mid: str
    name: str = ""
    monitor_videos: bool = True
    monitor_articles: bool = True
    monitor_opuses: bool = True


@dataclass(frozen=True)
class FeishuConfig:
    webhook_url: str
    secret: str = ""


@dataclass(frozen=True)
class BilibiliConfig:
    sources: list[SourceConfig]
    fetch_mode: str = "http"
    page_size: int = 10
    request_timeout_seconds: int = 15
    cookie: str = ""
    user_agent: str = DEFAULT_USER_AGENT
    browser_profile: Path | None = None
    browser_channel: str = "chrome"
    browser_headless: bool = False
    browser_start_wait_seconds: int = 0


@dataclass(frozen=True)
class AppConfig:
    interval_seconds: int
    state_path: Path
    bilibili: BilibiliConfig
    feishu: FeishuConfig


def load_config(path: Path) -> AppConfig:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    return parse_config(raw, path.parent)


def parse_config(raw: dict, base_dir: Path, *, lookup: bool = False) -> AppConfig:
    bilibili = raw.get("bilibili") or {}
    feishu = raw.get("feishu") or {}
    sources = [_source_config(item) for item in bilibili.get("sources", [])]
    if not sources and not lookup:
        raise ValueError("config.json 里至少要配置一个 bilibili.sources")
    webhook_url = str(feishu.get("webhook_url") or "").strip()
    if not webhook_url and not lookup:
        raise ValueError("config.json 里必须配置 feishu.webhook_url")

    state_path = Path(raw.get("state_path") or "state.json")
    if not state_path.is_absolute():
        state_path = base_dir / state_path

    return AppConfig(
        interval_seconds=max(1, int(raw.get("interval_seconds") or 300)),
        state_path=state_path,
        bilibili=BilibiliConfig(
            sources=sources,
            fetch_mode=str(bilibili.get("fetch_mode") or "http"),
            page_size=int(bilibili.get("page_size") or 10),
            request_timeout_seconds=int(bilibili.get("request_timeout_seconds") or 15),
            cookie=str(bilibili.get("cookie") or ""),
            user_agent=str(bilibili.get("user_agent") or DEFAULT_USER_AGENT),
            browser_profile=_optional_path(base_dir, bilibili.get("browser_profile") or "browser-profile"),
            browser_channel=str(bilibili.get("browser_channel") or "chrome"),
            browser_headless=bool(bilibili.get("browser_headless", False)),
            browser_start_wait_seconds=int(bilibili.get("browser_start_wait_seconds") or 0),
        ),
        feishu=FeishuConfig(
            webhook_url=webhook_url,
            secret=str(feishu.get("secret") or ""),
        ),
    )


def _optional_path(base_dir: Path, value: Any) -> Path | None:
    if value in {None, ""}:
        return None
    path = Path(str(value))
    if not path.is_absolute():
        path = base_dir / path
    return path


def _source_config(raw: dict[str, Any]) -> SourceConfig:
    mid = str(raw.get("mid") or "").strip()
    if not mid:
        raise ValueError("bilibili.sources 每一项都需要 mid")
    return SourceConfig(
        mid=mid,
        name=str(raw.get("name") or ""),
        monitor_videos=bool(raw.get("monitor_videos", True)),
        monitor_articles=bool(raw.get("monitor_articles", True)),
        monitor_opuses=bool(raw.get("monitor_opuses", True)),
    )
