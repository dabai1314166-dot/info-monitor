from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from bfm.bilibili import BilibiliApiError, BilibiliClient, BilibiliItem
from bfm.browser_bilibili import BrowserBilibiliClient
from bfm.config import DEFAULT_CONFIG, AppConfig, SourceConfig, load_config
from bfm.feishu import FeishuNotifier
from bfm.state import StateStore


def main() -> int:
    parser = argparse.ArgumentParser(description="监控 B 站视频/专栏更新并推送到飞书")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="配置文件路径")
    parser.add_argument("--once", action="store_true", help="只检查一次后退出")
    parser.add_argument("--init", action="store_true", help="只初始化已读状态，不推送历史内容")
    parser.add_argument("--notify-existing", action="store_true", help="首次运行也推送当前列表里的历史内容")
    parser.add_argument("--dry-run", action="store_true", help="只打印将要推送的内容，不请求飞书")
    args = parser.parse_args()

    config_path = Path(args.config).resolve()
    config = load_config(config_path)
    client = create_bilibili_client(config)
    state = StateStore(config.state_path)
    notifier = FeishuNotifier(
        config.feishu.webhook_url,
        secret=config.feishu.secret,
        timeout_seconds=config.bilibili.request_timeout_seconds,
    )

    if args.once or args.init:
        try:
            check_once(config, client, state, notifier, notify_existing=args.notify_existing, dry_run=args.dry_run, init_only=args.init)
        except Exception as exc:
            print(f"检查失败：{exc}", file=sys.stderr)
            return 1
        finally:
            close_client(client)
        return 0

    print(f"开始监控，每 {config.interval_seconds} 秒检查一次。")
    try:
        while True:
            try:
                check_once(config, client, state, notifier, notify_existing=args.notify_existing, dry_run=args.dry_run, init_only=False)
            except KeyboardInterrupt:
                print("已停止。")
                return 0
            except Exception as exc:
                print(f"本轮检查失败：{exc}", file=sys.stderr)
            time.sleep(config.interval_seconds)
    finally:
        close_client(client)


def create_bilibili_client(config: AppConfig):
    if config.bilibili.fetch_mode == "browser":
        if not config.bilibili.browser_profile:
            raise ValueError("浏览器模式需要配置 bilibili.browser_profile")
        return BrowserBilibiliClient(
            profile_dir=config.bilibili.browser_profile,
            channel=config.bilibili.browser_channel,
            headless=config.bilibili.browser_headless,
            timeout_seconds=config.bilibili.request_timeout_seconds,
            user_agent=config.bilibili.user_agent,
            start_wait_seconds=config.bilibili.browser_start_wait_seconds,
        )
    if config.bilibili.fetch_mode != "http":
        raise ValueError("bilibili.fetch_mode 只能是 http 或 browser")
    return BilibiliClient(
        user_agent=config.bilibili.user_agent,
        timeout_seconds=config.bilibili.request_timeout_seconds,
        cookie=config.bilibili.cookie,
    )


def close_client(client) -> None:
    close = getattr(client, "close", None)
    if close:
        close()


def check_once(
    config: AppConfig,
    client: BilibiliClient,
    state: StateStore,
    notifier: FeishuNotifier,
    *,
    notify_existing: bool,
    dry_run: bool,
    init_only: bool,
) -> None:
    all_new_items: list[BilibiliItem] = []
    failures: list[str] = []

    for source in config.bilibili.sources:
        if not (source.monitor_videos or source.monitor_articles or source.monitor_opuses):
            continue
        try:
            items = fetch_source_items(client, source, page_size=config.bilibili.page_size)
        except Exception as exc:
            failures.append(f"{source_label(source)}：{exc}")
            continue
        if init_only or (not state.source_exists(source.mid) and not notify_existing):
            if not dry_run:
                state.initialize(source.mid, items)
            print(f"{source_label(source)}：{'预览' if dry_run else '记录'} {len(items)} 条，不推送历史内容。")
            continue

        new_items = [item for item in items if not state.is_seen(item)]
        all_new_items.extend(new_items)
        print(f"{source_label(source)}：检查到 {len(items)} 条，其中新内容 {len(new_items)} 条。")

    for item in sorted(all_new_items, key=lambda value: value.published_at):
        if state.is_seen(item):
            continue
        if dry_run:
            print(json.dumps(item.__dict__, ensure_ascii=False, indent=2))
            continue
        try:
            result = notifier.send_item(item)
        except Exception as exc:
            failures.append(f"{item.author_mid}/{item.item_id} 推送失败：{exc}")
            continue
        state.mark_seen(item)
        state.save()
        print(f"已推送：{item.title}（飞书 HTTP {result.status_code}）")

    if failures:
        raise RuntimeError("；".join(failures))
    if init_only and not dry_run:
        print(f"初始化完成，状态文件：{config.state_path}")
    elif not all_new_items:
        print("本轮没有新内容。")


def fetch_source_items(client: BilibiliClient, source: SourceConfig, *, page_size: int) -> list[BilibiliItem]:
    items: list[BilibiliItem] = []
    errors: list[str] = []
    if source.monitor_videos:
        try:
            items.extend(client.fetch_videos(source.mid, page_size=page_size, author_name=source.name))
        except BilibiliApiError as exc:
            errors.append(f"视频接口失败：{exc}")
    if source.monitor_articles:
        try:
            items.extend(client.fetch_articles(source.mid, page_size=page_size, author_name=source.name))
        except BilibiliApiError as exc:
            errors.append(f"专栏接口失败：{exc}")
    if source.monitor_opuses:
        try:
            items.extend(client.fetch_opuses(source.mid, page_size=page_size, author_name=source.name))
        except BilibiliApiError as exc:
            errors.append(f"图文接口失败：{exc}")

    items = dedupe_items(items)

    if errors and not items:
        raise RuntimeError(f"{source_label(source)} 取数失败；" + "；".join(errors))
    if errors:
        print(f"{source_label(source)} 部分取数失败：" + "；".join(errors), file=sys.stderr)
    return items


def dedupe_items(items: list[BilibiliItem]) -> list[BilibiliItem]:
    deduped: list[BilibiliItem] = []
    seen: set[str] = set()
    for item in items:
        key = item.url or item.item_id
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def source_label(source: SourceConfig) -> str:
    return source.name or f"mid={source.mid}"
