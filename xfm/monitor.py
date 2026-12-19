from __future__ import annotations

import argparse
from pathlib import Path

from xfm.config import load_config
from xfm.runner import Monitor


def main() -> None:
    parser = argparse.ArgumentParser(description="监控 X 博主推文，并推送到飞书群机器人")
    parser.add_argument("--config", default="config.json", help="配置文件路径，默认 config.json")
    parser.add_argument("--init", action="store_true", help="初始化基线：记录现有推文，默认不推送历史内容")
    parser.add_argument("--once", action="store_true", help="只检查一次")
    parser.add_argument("--dry-run", action="store_true", help="只打印将要推送的内容，不真正发送到飞书")
    parser.add_argument("--notify-existing", action="store_true", help="初始化或首次检查时也推送已有推文")
    args = parser.parse_args()

    config = load_config(Path(args.config))
    monitor = Monitor(config)

    if args.init:
        monitor.init_baseline(dry_run=args.dry_run, notify_existing=args.notify_existing)
        return
    if args.once:
        monitor.check_once(dry_run=args.dry_run, notify_existing=args.notify_existing)
        return
    monitor.run_forever(dry_run=args.dry_run)
