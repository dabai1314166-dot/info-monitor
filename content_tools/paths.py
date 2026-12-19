import os
from pathlib import Path


def data_dir() -> Path:
    base = Path(os.getenv("LOCALAPPDATA") or Path.home())
    return Path(os.getenv("INFO_MONITOR_HOME") or base / "InfoMonitor").expanduser().resolve()


def config_path(key: str) -> Path:
    return data_dir() / key / ("config.yaml" if key == "douyin" else "config.json")
