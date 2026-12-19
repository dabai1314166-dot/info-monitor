from __future__ import annotations

import time

from .config import AppConfig, SourceConfig
from .feishu import FeishuNotifier
from .state import StateStore
from .x_api import Tweet, XApiClient, XUser


class Monitor:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.x_api = XApiClient(config.x.bearer_token, timeout_seconds=config.x.request_timeout_seconds)
        self.feishu = FeishuNotifier(
            config.feishu.webhook_url,
            secret=config.feishu.secret,
            timeout_seconds=config.feishu.timeout_seconds,
        )
        self.state = StateStore(config.state_path)

    def init_baseline(self, *, dry_run: bool = False, notify_existing: bool = False) -> None:
        self.check_once(dry_run=dry_run, notify_existing=notify_existing, init_only=not notify_existing)

    def check_once(self, *, dry_run: bool = False, notify_existing: bool = False,
                   init_missing: bool = True, init_only: bool = False) -> None:
        failures = []
        for source in self.config.x.sources:
            try:
                self._check_source(source, dry_run=dry_run, init_only=init_only,
                                   notify_existing=notify_existing or not init_missing)
            except Exception as exc:
                failures.append(f"{source.username or source.user_id}：{exc}")
        if failures:
            raise RuntimeError("；".join(failures))

    def _check_source(self, source: SourceConfig, *, dry_run: bool, init_only: bool,
                      notify_existing: bool) -> None:
        user = self._resolve_user(source)
        known = self.state.source_exists(user.user_id)
        tweets = self.x_api.get_user_tweets(
            user,
            max_results=self.config.x.page_size,
            since_id=self.state.newest_id(user.user_id),
            include_replies=source.include_replies,
            include_retweets=source.include_retweets,
        )
        if init_only or (not known and not notify_existing):
            if not dry_run:
                self.state.remember_user(user)
                for tweet in tweets:
                    self.state.mark_seen(tweet)
                self.state.save()
            print(f"@{user.username}: {'预览' if dry_run else '初始化'} {len(tweets)} 条现有推文，不推送")
            return

        if not tweets:
            if not known and not dry_run:
                self.state.remember_user(user)
                self.state.save()
            print(f"@{user.username}: 没有新推文")
            return

        # The cursor is per user: stop that user on failure, never skip past a failed ID.
        for tweet in tweets:
            if self.state.is_seen(tweet):
                continue
            self._notify(tweet, dry_run=dry_run)
            if dry_run:
                continue
            self.state.remember_user(user)
            self.state.mark_seen(tweet)
            self.state.save()

    def run_forever(self, *, dry_run: bool = False) -> None:
        print(f"开始监控，间隔 {self.config.interval_seconds} 秒。按 Ctrl+C 停止。")
        while True:
            started_at = time.time()
            try:
                self.check_once(dry_run=dry_run)
            except Exception as exc:
                print(f"本轮检查失败：{exc}")
            elapsed = time.time() - started_at
            time.sleep(max(1, self.config.interval_seconds - elapsed))

    def _resolve_user(self, source: SourceConfig) -> XUser:
        if source.username:
            user = self.x_api.get_user_by_username(source.username)
        else:
            user = self.x_api.get_user_by_id(source.user_id)
        if source.name:
            return XUser(user_id=user.user_id, username=user.username, name=source.name)
        return user

    def _notify(self, tweet: Tweet, *, dry_run: bool) -> None:
        if dry_run:
            print(f"[dry-run] @{tweet.author_username}: {tweet.text[:80]} {tweet.url}")
            return
        self.feishu.send_tweet(tweet)
        print(f"已推送 @{tweet.author_username}: {tweet.url}")
