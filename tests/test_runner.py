import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from xfm.config import AppConfig, XConfig, SourceConfig, FeishuConfig
from xfm.runner import Monitor
from xfm.x_api import XUser, Tweet, XApiClient


class RunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state.json"
        self.config = AppConfig(60, self.path, XConfig("test", [SourceConfig("alice")]),
                                FeishuConfig("https://example.org"))
        self.monitor = Monitor(self.config)
        self.api = self.monitor.x_api = Mock()
        self.api.get_user_by_username.return_value = XUser("1", "alice", "A")
        self.tweet = Tweet("10", "1", "alice", "A", "text", "", "url", False, False)
        self.api.get_user_tweets.return_value = [self.tweet]
        self.send = self.monitor.feishu.send_tweet = Mock()

    def test_preview_read_only(self):
        self.monitor.check_once(dry_run=True, notify_existing=True)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.monitor.state.source_exists("1"))
        self.send.assert_not_called()
        self.monitor.check_once(notify_existing=True)
        self.send.assert_called_once_with(self.tweet)

    def test_incremental_pages_sorted_without_duplicates(self):
        client = XApiClient("test")
        client._get = Mock(side_effect=[
            {"data": [{"id": "13"}, {"id": "12"}], "meta": {"next_token": "more"}},
            {"data": [{"id": "12"}, {"id": "11"}]},
        ])
        tweets = client.get_user_tweets(XUser("1", "alice", "A"), since_id="10")
        self.assertEqual([t.tweet_id for t in tweets], ["11", "12", "13"])
        self.assertEqual(client._get.call_args.args[1]["pagination_token"], "more")

    def test_partial_failure_does_not_skip_failed_id(self):
        self.monitor.init_baseline()
        self.api.get_user_tweets.return_value = [
            Tweet(str(i), "1", "alice", "A", "post", "", "url", False, False) for i in (11, 12, 13)]
        self.send.side_effect = [None, RuntimeError("network")]
        with self.assertRaises(RuntimeError):
            self.monitor.check_once()
        self.assertEqual(Monitor(self.config).state.newest_id("1"), "11")
        self.assertEqual(self.send.call_count, 2)

    def test_empty_baseline_is_persistent(self):
        self.api.get_user_tweets.return_value = []
        self.monitor.init_baseline()
        restarted = Monitor(self.config)
        restarted.x_api = self.api
        restarted.feishu.send_tweet = self.send
        self.api.get_user_tweets.return_value = [self.tweet]
        restarted.check_once()
        self.send.assert_called_once_with(self.tweet)

    def test_explicit_init_is_silent_on_known_account(self):
        self.monitor.state.mark_seen(self.tweet)
        self.api.get_user_tweets.return_value = [
            Tweet("11", "1", "alice", "A", "new", "", "url", False, False)]
        self.monitor.init_baseline()
        self.send.assert_not_called()
        self.assertEqual(self.monitor.state.newest_id("1"), "11")

    def test_failed_source_does_not_block_others(self):
        self.config.x.sources.insert(0, SourceConfig("broken"))
        self.api.get_user_by_username.side_effect = [RuntimeError("timeout"), XUser("1", "alice", "A")]
        with self.assertRaises(RuntimeError):
            self.monitor.check_once(notify_existing=True)
        self.send.assert_called_once_with(self.tweet)

    @patch("content_tools.feishu.urlopen")
    def test_invalid_ack_is_not_saved(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = b"{}"
        self.monitor.feishu = Monitor(self.config).feishu
        with self.assertRaises(RuntimeError):
            self.monitor.check_once(notify_existing=True)
        self.assertEqual(self.monitor.state.newest_id("1"), "")
        response.read.return_value = b'{"code":0}'
        self.monitor.check_once(notify_existing=True)
        self.assertEqual(self.monitor.state.newest_id("1"), "10")
