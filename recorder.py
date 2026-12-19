from __future__ import annotations

import argparse
import json
import logging
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from content_tools.paths import config_path
from content_tools.processes import decode_process_text, stop_worker


class _MissingDependencyProxy:
    __missing_dependency__ = True

    def __init__(self, name: str) -> None:
        self.name = name
        self._missing_method = self._missing
        self.get = self._missing_method
        self.safe_load = self._missing_method

    def __getattr__(self, item: str) -> Any:
        raise RuntimeError(f"{self.name} is not installed. Run run.bat first.")

    def _missing(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(f"{self.name} is not installed. Run run.bat first.")


try:
    import requests
except ImportError:  # pragma: no cover - shown before config loading
    requests = _MissingDependencyProxy("requests")

try:
    import yaml
except ImportError:  # pragma: no cover - shown before config loading
    yaml = _MissingDependencyProxy("PyYAML")


LOG = logging.getLogger("douyin-live-recorder")

DOUYIN_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.douyin.com/",
}
DIRECT_STREAM_PREFIXES = ("hls://", "httpstream://")
LIVE_INFO_BY_USER_URL = "https://live.douyin.com/webcast/room/info_by_user/"
STREAM_QUALITY_ORDER = ("FULL_HD1", "HD1", "SD1", "SD2", "LD")
LIVE_URL_RE = re.compile(r"https?://(?:live\.)?douyin\.com/(?P<room_id>[^/?#]+)")
LIVE_ROOM_PATTERNS = [
    re.compile(r"https?://live\.douyin\.com/(?P<room_id>\d+)"),
    re.compile(r"https?://webcast\.amemv\.com/douyin/webcast/reflow/(?P<room_id>\d+)"),
    re.compile(r"[?&]roomId=(?P<room_id>\d+)"),
    re.compile(r"[?&]room_id=(?P<room_id>\d+)"),
    re.compile(r'"web_rid"\s*:\s*"(?P<room_id>\d+)"'),
    re.compile(r'"room_id"\s*:\s*"?(?P<room_id>\d+)"?'),
    re.compile(r'"roomId"\s*:\s*"?(?P<room_id>\d+)"?'),
    re.compile(r'"liveRoomId"\s*:\s*"?(?P<room_id>\d+)"?'),
    re.compile(r'"room_id_str"\s*:\s*"(?P<room_id>\d+)"'),
    re.compile(r'"roomIdStr"\s*:\s*"(?P<room_id>\d+)"'),
]
SEC_UID_PATTERNS = [
    re.compile(r"/(?:share/)?user/(?P<sec_uid>MS4wLjAB[^/?&#]+)"),
    re.compile(r"[?&]sec_uid=(?P<sec_uid>MS4wLjAB[^&#]+)"),
]


@dataclass(frozen=True)
class RoomConfig:
    name: str
    url: str
    enabled: bool = True
    quality: str | None = None
    max_segment_minutes: int | None = None
    extra_args: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AppConfig:
    check_interval_seconds: int = 60
    retry_delay_seconds: int = 20
    record_root: Path = Path("recordings")
    streamlink_bin: str = "streamlink"
    quality: str = "best"
    max_segment_minutes: int = 60
    streamlink_args: list[str] = field(default_factory=list)
    rooms: list[RoomConfig] = field(default_factory=list)


@dataclass(frozen=True)
class LiveCheck:
    live: bool
    label: str
    detail: str = ""
    resolved_url: str | None = None


NEEDS_LIVE_SHARE_LINK = (
    "检测到主页/疑似直播页，但抖音没有返回可录制的视频流。"
    "请进入直播间后复制直播间分享链接，不要复制主播主页分享链接。"
)


def dependency_ready(module_like: Any, method_name: str) -> bool:
    if not getattr(module_like, "__missing_dependency__", False):
        return True
    missing = getattr(module_like, "_missing_method", None)
    current = getattr(module_like, method_name, None)
    return current is not None and current is not missing


def slugify(value: str) -> str:
    value = value.strip()
    value = re.sub(r"[^\w\-.]+", "_", value, flags=re.UNICODE)
    value = value.strip("._-")
    return value or "room"


def normalize_url(url: str) -> str:
    url = str(url).strip()
    if is_direct_stream_url(url):
        return url
    match = re.search(r"https?://[^\s，。；;]+", url)
    if match:
        url = match.group(0).rstrip(".,，。)")
    if re.fullmatch(r"\d+", url):
        return f"https://live.douyin.com/{url}"
    if "douyin.com" in url and not re.match(r"https?://", url):
        url = f"https://{url}"
    return url


def is_douyin_live_url(url: str) -> bool:
    return bool(LIVE_URL_RE.search(url))


def is_direct_stream_url(url: str) -> bool:
    return url.startswith(DIRECT_STREAM_PREFIXES)


def douyin_live_url(room_id: str) -> str:
    return f"https://live.douyin.com/{room_id}"


def extract_sec_uid(text: str) -> str | None:
    for pattern in SEC_UID_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group("sec_uid")
    return None


def _first_stream_url(streams: dict[str, Any] | None) -> str | None:
    if not isinstance(streams, dict):
        return None
    for quality in STREAM_QUALITY_ORDER:
        stream_url = streams.get(quality)
        if isinstance(stream_url, str) and stream_url:
            return stream_url
    for stream_url in streams.values():
        if isinstance(stream_url, str) and stream_url:
            return stream_url
    return None


def streamlink_direct_url_from_live_info(payload: dict[str, Any]) -> str | None:
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    stream_url = data.get("stream_url")
    if not isinstance(stream_url, dict):
        return None

    hls_url = _first_stream_url(stream_url.get("hls_pull_url_map"))
    if not hls_url and isinstance(stream_url.get("hls_pull_url"), str):
        hls_url = stream_url["hls_pull_url"]
    if hls_url:
        return f"hls://{hls_url}"

    flv_url = _first_stream_url(stream_url.get("flv_pull_url"))
    if not flv_url and isinstance(stream_url.get("rtmp_pull_url"), str):
        flv_url = stream_url["rtmp_pull_url"]
    if flv_url:
        return f"httpstream://{flv_url}"
    return None


def resolve_douyin_sec_uid_live_url(sec_uid: str, timeout: int = 20) -> str | None:
    if not dependency_ready(requests, "get"):
        raise RuntimeError("requests is not installed. Run run.bat first.")

    response = requests.get(
        LIVE_INFO_BY_USER_URL,
        params={"sec_user_id": sec_uid, "aid": "6383"},
        headers=DOUYIN_HEADERS,
        timeout=timeout,
    )
    if not response.text.strip():
        return None
    try:
        payload = response.json()
    except ValueError:
        LOG.info("Failed to parse Douyin live info response for %s", sec_uid)
        return None
    direct_url = streamlink_direct_url_from_live_info(payload)
    if direct_url:
        return direct_url
    return None


def resolve_douyin_profile_url(url: str, timeout: int = 20) -> str | None:
    url = normalize_url(url)
    if is_direct_stream_url(url):
        return url
    live_url_match = LIVE_URL_RE.search(url)
    if live_url_match and re.fullmatch(r"\d+", live_url_match.group("room_id")):
        return url
    for pattern in LIVE_ROOM_PATTERNS:
        match = pattern.search(url)
        if match:
            return douyin_live_url(match.group("room_id"))
    if not dependency_ready(requests, "get"):
        raise RuntimeError("requests is not installed. Run run.bat first.")

    response = requests.get(
        url,
        headers=DOUYIN_HEADERS,
        timeout=timeout,
        allow_redirects=True,
    )
    final_url = response.url
    live_url_match = LIVE_URL_RE.search(final_url)
    if live_url_match and re.fullmatch(r"\d+", live_url_match.group("room_id")):
        return final_url

    haystack = f"{final_url}\n{response.text}"
    for pattern in LIVE_ROOM_PATTERNS:
        match = pattern.search(haystack)
        if match:
            return douyin_live_url(match.group("room_id"))

    sec_uid = extract_sec_uid(haystack)
    if sec_uid:
        direct_url = resolve_douyin_sec_uid_live_url(sec_uid, timeout=timeout)
        if direct_url:
            return direct_url

        live_url = douyin_live_url(sec_uid)
        live_response = requests.get(
            live_url,
            headers=DOUYIN_HEADERS,
            timeout=timeout,
            allow_redirects=True,
        )
        if any(
            token in live_response.text
            for token in (
                '"liveStatus":"normal"',
                '"liveStatus": "normal"',
                '\\"liveStatus\\":\\"normal\\"',
            )
        ):
            LOG.info(
                "主页链接已解析到疑似直播页，但抖音可能隐藏了可录制流。"
                "如果没有开始录制，请复制直播间内的分享链接。"
            )
            return live_url
    return None


def _string_list(value: Any, key: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{key} must be a list")
    return [str(item) for item in value]


def streamlink_error_message(stdout: str, stderr: str) -> str:
    text = (stderr or stdout or "").strip()
    if not text:
        return ""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return lines[-1] if lines else ""
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, str) and error:
        if "H264_streamData" in error or "streamData" in error:
            return NEEDS_LIVE_SHARE_LINK
        return error.splitlines()[0]
    return text.splitlines()[0] if text else ""


def load_config(path: Path) -> AppConfig:
    if not dependency_ready(yaml, "safe_load"):
        raise RuntimeError("PyYAML is not installed. Run run.bat first.")
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    rooms: list[RoomConfig] = []
    for item in raw.get("rooms", []):
        if not isinstance(item, dict):
            raise ValueError("Each room must be a mapping")
        name = str(item.get("name") or item.get("url") or "room")
        url = item.get("url")
        if not url:
            raise ValueError(f"Room {name!r} is missing url")
        rooms.append(
            RoomConfig(
                name=slugify(name),
                url=normalize_url(str(url)),
                enabled=bool(item.get("enabled", True)),
                quality=str(item["quality"]) if item.get("quality") else None,
                max_segment_minutes=(
                    int(item["max_segment_minutes"])
                    if item.get("max_segment_minutes") is not None
                    else None
                ),
                extra_args=_string_list(item.get("extra_args"), f"rooms.{name}.extra_args"),
            )
        )

    active_names = [room.name.casefold() for room in rooms if room.enabled]
    if len(active_names) != len(set(active_names)):
        raise ValueError("启用的主播名称在整理为文件名后重复，请修改名称以免覆盖录制文件。")
    record_root = Path(raw.get("record_root") or "recordings")
    if not record_root.is_absolute():
        record_root = path.parent / record_root

    return AppConfig(
        check_interval_seconds=max(1, int(raw.get("check_interval_seconds", 60))),
        retry_delay_seconds=max(1, int(raw.get("retry_delay_seconds", 20))),
        record_root=record_root,
        streamlink_bin=str(raw.get("streamlink_bin", "streamlink")),
        quality=str(raw.get("quality", "best")),
        max_segment_minutes=int(raw.get("max_segment_minutes", 60)),
        streamlink_args=_string_list(raw.get("streamlink_args"), "streamlink_args"),
        rooms=rooms,
    )


class Recorder:
    def __init__(self, config: AppConfig, dry_run: bool = False) -> None:
        self.config = config
        self.dry_run = dry_run
        self.stop_event = threading.Event()
        self.resolved_urls: dict[str, str] = {}

    def common_args(self, room: RoomConfig) -> list[str]:
        return [*self.config.streamlink_args, *room.extra_args]

    def quality_for(self, room: RoomConfig) -> str:
        return room.quality or self.config.quality

    def max_segment_seconds_for(self, room: RoomConfig) -> int:
        minutes = (
            room.max_segment_minutes
            if room.max_segment_minutes is not None
            else self.config.max_segment_minutes
        )
        return max(0, int(minutes)) * 60

    def streamlink_cmd(self, args: list[str]) -> list[str]:
        if self.use_internal_streamlink():
            return [sys.executable, "--streamlink-cli", *args]
        if self.config.streamlink_bin in {"streamlink", "__internal_streamlink__"}:
            return [sys.executable, "-m", "streamlink", *args]
        return [self.config.streamlink_bin, *args]

    def use_internal_streamlink(self) -> bool:
        return getattr(sys, "frozen", False) and self.config.streamlink_bin in {
            "streamlink",
            "__internal_streamlink__",
        }

    def check_live_status(self, room: RoomConfig) -> LiveCheck:
        source_url = room.url
        try:
            resolved_url = resolve_douyin_profile_url(source_url)
        except Exception as exc:
            detail = f"Could not resolve homepage yet: {exc}"
            LOG.info("[%s] %s", room.name, detail)
            return LiveCheck(False, "check_error", detail)

        if not resolved_url:
            detail = "No live room found on homepage; checking again later"
            LOG.info("[%s] %s", room.name, detail)
            return LiveCheck(False, "offline", detail)

        if resolved_url != source_url:
            LOG.info("[%s] 已解析直播地址", room.name)
        self.resolved_urls[room.name] = resolved_url

        cmd = self.streamlink_cmd([
            "--json",
            *self.common_args(room),
            resolved_url,
            self.quality_for(room),
        ])
        try:
            result = subprocess.run(
                cmd,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                capture_output=True,
                timeout=45,
                check=False,
            )
        except FileNotFoundError:
            raise RuntimeError(
                f"Cannot find {self.config.streamlink_bin!r}. Run run.bat or fix streamlink_bin."
            )
        except subprocess.TimeoutExpired:
            LOG.warning("[%s] Live check timed out", room.name)
            return LiveCheck(False, "check_error", "Live check timed out", resolved_url)

        if result.returncode != 0:
            stdout_text = decode_process_text(result.stdout)
            stderr_text = decode_process_text(result.stderr)
            message = streamlink_error_message(stdout_text, stderr_text)
            if message:
                LOG.info("[%s] Offline or unavailable: %s", room.name, message)
            if message == NEEDS_LIVE_SHARE_LINK:
                return LiveCheck(False, "needs_live_share_link", message, resolved_url)
            return LiveCheck(False, "offline", message, resolved_url)

        try:
            payload = json.loads(decode_process_text(result.stdout))
        except json.JSONDecodeError:
            return LiveCheck(False, "check_error", "Streamlink 返回的不是有效 JSON", resolved_url)
        if not isinstance(payload, dict):
            return LiveCheck(False, "check_error", "Streamlink 返回格式异常", resolved_url)

        streams = payload.get("streams")
        if streams:
            return LiveCheck(True, "live", "Playable stream found", resolved_url)
        if payload.get("type") in {"hls", "http"} and payload.get("url"):
            return LiveCheck(True, "live", "Playable stream found", resolved_url)
        return LiveCheck(False, "offline", "No playable stream found", resolved_url)

    def check_live(self, room: RoomConfig) -> bool:
        return self.check_live_status(room).live

    def output_path(self, room: RoomConfig, part: int) -> Path:
        now = datetime.now()
        date_dir = self.config.record_root / room.name / now.strftime("%Y-%m-%d")
        filename = f"{now.strftime('%Y%m%d_%H%M%S')}_{room.name}_part{part:03d}.ts"
        return date_dir / filename

    def record_once(self, room: RoomConfig, output_path: Path) -> int:
        record_url = self.resolved_urls.get(room.name) or resolve_douyin_profile_url(room.url)
        if not record_url:
            LOG.info("[%s] Live room disappeared before recording started", room.name)
            return 1

        cmd = self.streamlink_cmd([
            "--loglevel",
            "info",
            "--force",
            "--retry-open",
            "3",
            "--stream-segment-attempts",
            "5",
            "--stream-segment-timeout",
            "20",
            "--stream-timeout",
            "60",
            "--hls-live-edge",
            "3",
            *self.common_args(room),
            "--output",
            str(output_path),
            record_url,
            self.quality_for(room),
        ])
        if self.dry_run:
            LOG.info("[%s] 预览录制文件：%s", room.name, output_path)
            return 0

        output_path.parent.mkdir(parents=True, exist_ok=True)
        LOG.info("[%s] Recording to %s", room.name, output_path)
        process = subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        max_seconds = self.max_segment_seconds_for(room)
        started = time.monotonic()

        while process.poll() is None:
            if self.stop_event.wait(5):
                self._terminate(process)
                break
            if max_seconds and time.monotonic() - started >= max_seconds:
                LOG.info("[%s] Segment limit reached; starting a new file", room.name)
                self._terminate(process)
                break

        return process.wait()

    @staticmethod
    def _terminate(process: subprocess.Popen[Any]) -> None:
        if process.poll() is not None:
            return
        stop_worker(process)
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()

    def room_loop(self, room: RoomConfig) -> None:
        part = 1
        LOG.info("[%s] Watching %s", room.name, room.url)
        while not self.stop_event.is_set():
            try:
                live_status = self.check_live_status(room)
            except Exception:
                LOG.exception("[%s] Live check failed", room.name)
                live_status = LiveCheck(False, "check_error", "Live check failed")

            if not live_status.live:
                LOG.info(
                    "[%s] %s; checking again in %ss",
                    room.name,
                    live_status.detail or live_status.label,
                    self.config.check_interval_seconds,
                )
                self.stop_event.wait(self.config.check_interval_seconds)
                continue

            if self.stop_event.is_set():
                break
            output = self.output_path(room, part)
            try:
                exit_code = self.record_once(room, output)
                LOG.info("[%s] Recorder exited with code %s", room.name, exit_code)
            except Exception:
                LOG.exception("[%s] Recorder failed", room.name)

            part += 1
            self.stop_event.wait(self.config.retry_delay_seconds)

    def run(self) -> None:
        rooms = [room for room in self.config.rooms if room.enabled]
        if not rooms:
            raise RuntimeError("No enabled rooms in config.yaml")

        threads = [
            threading.Thread(target=self.room_loop, args=(room,), name=room.name, daemon=True)
            for room in rooms
        ]
        for thread in threads:
            thread.start()

        try:
            while any(thread.is_alive() for thread in threads):
                time.sleep(0.5)
        except KeyboardInterrupt:
            LOG.info("Stopping...")
            self.stop_event.set()
        finally:
            for thread in threads:
                thread.join(timeout=30)

    def check_once(self) -> int:
        if not any(room.enabled for room in self.config.rooms):
            LOG.error("请先启用至少一个主播。")
            return 2
        exit_code = 0
        for room in self.config.rooms:
            if not room.enabled:
                continue
            try:
                live_status = self.check_live_status(room)
            except Exception as exc:
                LOG.error("[%s] check failed: %s", room.name, exc)
                exit_code = 2
                continue
            if live_status.label in {"check_error", "needs_live_share_link"}:
                exit_code = 2
            label_map = {
                "live": "LIVE",
                "offline": "offline",
                "needs_live_share_link": "需要直播间分享链接",
                "check_error": "检查出错",
            }
            suffix = f" - {live_status.detail}" if live_status.detail else ""
            print(f"{room.name}: {label_map.get(live_status.label, live_status.label)}{suffix}")
        return exit_code


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Watch Douyin live rooms and record them automatically.")
    parser.add_argument("--config", default=str(config_path("douyin")),
                        help="Path to config.yaml")
    parser.add_argument("--check", action="store_true", help="Check rooms once and exit")
    parser.add_argument("--dry-run", action="store_true", help="Print recording commands without saving video")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    args = parse_args(argv or sys.argv[1:])
    config_path = Path(args.config).resolve()
    config = load_config(config_path)

    recorder = Recorder(config, dry_run=args.dry_run)
    if (not recorder.use_internal_streamlink()
            and config.streamlink_bin in {"streamlink", "__internal_streamlink__"}
            and find_spec("streamlink") is None):
        LOG.error("当前 Python 环境缺少 Streamlink，请运行 run.bat。")
        return 2
    signal.signal(signal.SIGTERM, lambda *_: recorder.stop_event.set())

    if args.check:
        return recorder.check_once()

    recorder.run()
    return 0
