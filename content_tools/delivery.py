from __future__ import annotations

import json
import tempfile
from pathlib import Path


def save_json(path: Path, data: dict) -> None:
    """A stopped worker must not leave a half-written state or config file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    out = tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False)
    temp = Path(out.name)
    try:
        with out:
            json.dump(data, out, ensure_ascii=False, indent=2)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def check_feishu_ack(status: int, body: str) -> None:
    if not 200 <= status < 300:
        raise RuntimeError(f"飞书 webhook HTTP {status}")
    try:
        reply = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError("飞书未返回有效 JSON，未确认送达") from exc
    if not isinstance(reply, dict) or not ("code" in reply or "StatusCode" in reply):
        raise RuntimeError("飞书回执缺少状态码，未确认送达")
    for key in ("code", "StatusCode"):
        if key in reply and str(reply[key]) != "0":
            message = reply.get("msg") or reply.get("StatusMessage") or reply[key]
            raise RuntimeError(f"飞书推送失败：{message}")
