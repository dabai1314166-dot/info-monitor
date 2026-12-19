import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bfm.bilibili import BilibiliItem
from bfm.browser_bilibili import BrowserBilibiliClient
from bfm.config import AppConfig, BilibiliConfig, FeishuConfig, SourceConfig
from bfm.feishu import FeishuNotifier, FeishuResult
from bfm.state import StateStore
from bfm.monitor import check_once


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state.json"
        self.state = StateStore(self.path)
        self.source = SourceConfig("1", monitor_articles=False, monitor_opuses=False)
        self.config = AppConfig(60, self.path, BilibiliConfig([self.source]), FeishuConfig("test"))
        self.items = [BilibiliItem("video", str(n), "标题", f"https://example.org/{n}", n, "1", "甲")
                      for n in (1, 2)]
        self.client = Mock()
        self.client.fetch_videos.return_value = self.items[::-1]
        self.notifier = Mock()

    def check(self, *, dry=False, init=False, notify=False):
        check_once(self.config, self.client, self.state, self.notifier,
                   dry_run=dry, init_only=init, notify_existing=notify)

    def test_retry_unconfirmed_only_after_restart(self):
        self.notifier.send_item.side_effect = [FeishuResult(200, ""), RuntimeError("断网")]
        with self.assertRaises(RuntimeError):
            self.check(notify=True)
        self.state = StateStore(self.path)
        self.assertTrue(self.state.is_seen(self.items[0]))
        self.assertFalse(self.state.is_seen(self.items[1]))
        self.notifier = Mock()
        self.check()
        self.notifier.send_item.assert_called_once_with(self.items[1])

    def test_preview_does_not_consume_messages(self):
        self.check(dry=True, notify=True)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.state.source_exists("1"))
        self.notifier.send_item.assert_not_called()

    def test_browser_driver_is_released_even_if_context_close_fails(self):
        client = BrowserBilibiliClient(profile_dir=self.path.parent, user_agent="test")
        driver = client._playwright = Mock()
        client._page = Mock()
        client._context = Mock()
        client._context.close.side_effect = RuntimeError("already closed")
        with self.assertRaises(RuntimeError):
            client.close()
        client.close()
        driver.stop.assert_called_once()
        self.assertIsNone(client._page)

    def test_first_post_after_empty_baseline(self):
        self.client.fetch_videos.return_value = []
        self.check(init=True)
        self.state = StateStore(self.path)
        self.client.fetch_videos.return_value = self.items[:1]
        self.check()
        self.notifier.send_item.assert_called_once_with(self.items[0])

    def test_source_error_does_not_block_other_sources(self):
        self.config.bilibili.sources.insert(0, SourceConfig("2"))
        self.client.fetch_videos.side_effect = [RuntimeError("timeout"), self.items]
        with self.assertRaises(RuntimeError):
            self.check(notify=True)
        self.assertEqual(self.notifier.send_item.call_count, 2)

    @patch("content_tools.feishu.urlopen")
    def test_requires_explicit_ack(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.status = 200
        notify = FeishuNotifier("https://example.org")
        for data in (b"<html>", b"{}", b'{"code":400}'):
            response.read.return_value = data
            with self.assertRaises(RuntimeError):
                notify.send_item(self.items[0])
        response.read.return_value = b'{"StatusCode":0}'
        notify.send_item(self.items[0])
