import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from recorder import (
    AppConfig,
    Recorder,
    RoomConfig,
    _MissingDependencyProxy,
    dependency_ready,
    douyin_live_url,
    extract_sec_uid,
    is_douyin_live_url,
    load_config,
    normalize_url,
    resolve_douyin_sec_uid_live_url,
    slugify,
    streamlink_direct_url_from_live_info,
    streamlink_error_message,
)


class RecorderTests(unittest.TestCase):
    def test_default_streamlink_uses_current_environment(self):
        self.assertEqual(Recorder(AppConfig()).streamlink_cmd(["--version"]),
                         [sys.executable, "-m", "streamlink", "--version"])
        self.assertEqual(Recorder(AppConfig(streamlink_bin="custom.exe")).streamlink_cmd([]),
                         ["custom.exe"])

    def test_exe_config_and_duplicate_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.yaml"
            config.write_text("streamlink_bin: __internal_streamlink__\nrooms: []", encoding="utf-8")
            cmd = Recorder(load_config(config)).streamlink_cmd([])
            self.assertEqual(cmd, [sys.executable, "-m", "streamlink"])
            config.write_text("rooms:\n  - {name: 'a/b', url: '1'}\n  - {name: 'A_B', url: '2'}",
                              encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(config)

    @patch("recorder.resolve_douyin_profile_url", side_effect=TimeoutError("timeout"))
    def test_check_error_has_nonzero_exit(self, _resolve):
        self.assertNotEqual(Recorder(AppConfig(rooms=[RoomConfig("room", "1")])).check_once(), 0)

    @patch("recorder.resolve_douyin_profile_url", return_value="https://live.douyin.com/123")
    @patch("recorder.subprocess.run")
    def test_broken_probe_json_does_not_start_recording(self, run, _resolve):
        run.return_value.returncode = 0
        run.return_value.stdout = b"<html>"
        status = Recorder(AppConfig()).check_live_status(RoomConfig("room", "1"))
        self.assertFalse(status.live)
        self.assertEqual(status.label, "check_error")

    def test_slugify_keeps_chinese_and_safe_ascii(self):
        self.assertEqual(slugify("主播 A/B:C"), "主播_A_B_C")

    def test_normalize_numeric_room_id(self):
        self.assertEqual(normalize_url("12345"), "https://live.douyin.com/12345")

    def test_normalize_extracts_share_url(self):
        text = "复制这段内容 https://v.douyin.com/abc123/ 打开抖音"
        self.assertEqual(normalize_url(text), "https://v.douyin.com/abc123/")

    def test_normalize_adds_scheme_for_douyin_url(self):
        self.assertEqual(
            normalize_url("www.douyin.com/user/MS4wLjABAAAA"),
            "https://www.douyin.com/user/MS4wLjABAAAA",
        )

    def test_output_path_is_grouped_by_room(self):
        with tempfile.TemporaryDirectory() as tmp:
            room = RoomConfig(name="room_a", url="https://live.douyin.com/1")
            config = AppConfig(record_root=Path(tmp), rooms=[room])
            path = Recorder(config).output_path(room, 3)
            self.assertIn("room_a", path.parts)
            self.assertTrue(path.name.endswith("_room_a_part003.ts"))

    def test_streamlink_json_error_message_uses_error_field(self):
        message = streamlink_error_message('{"error":"first line\\nsecond line"}', "")
        self.assertEqual(message, "first line")

    def test_missing_dependency_proxy_is_not_ready_until_patched(self):
        proxy = _MissingDependencyProxy("requests")
        self.assertFalse(dependency_ready(proxy, "get"))

        proxy.get = lambda *args, **kwargs: None
        self.assertTrue(dependency_ready(proxy, "get"))

    def test_detects_douyin_live_url(self):
        self.assertTrue(is_douyin_live_url("https://live.douyin.com/12345"))
        self.assertFalse(is_douyin_live_url("https://www.douyin.com/user/MS4wLjABAAAA"))

    def test_builds_douyin_live_url(self):
        self.assertEqual(douyin_live_url("12345"), "https://live.douyin.com/12345")

    def test_extract_sec_uid_from_share_user_url(self):
        text = "https://www.iesdouyin.com/share/user/MS4wLjABAAAAabc?sec_uid=MS4wLjABAAAAabc"
        self.assertEqual(extract_sec_uid(text), "MS4wLjABAAAAabc")

    def test_live_info_prefers_hls_stream_url(self):
        payload = {
            "data": {
                "stream_url": {
                    "hls_pull_url_map": {
                        "SD1": "http://example.com/sd.m3u8",
                        "FULL_HD1": "http://example.com/full.m3u8",
                    },
                    "flv_pull_url": {"FULL_HD1": "http://example.com/full.flv"},
                }
            }
        }
        self.assertEqual(
            streamlink_direct_url_from_live_info(payload),
            "hls://http://example.com/full.m3u8",
        )

    @patch("recorder.requests.get")
    def test_resolves_sec_uid_with_info_by_user_stream(self, mock_get):
        mock_get.return_value.text = '{"data":{"stream_url":{"hls_pull_url":"http://example.com/live.m3u8"}}}'
        mock_get.return_value.json.return_value = {
            "data": {"stream_url": {"hls_pull_url": "http://example.com/live.m3u8"}}
        }
        self.assertEqual(
            resolve_douyin_sec_uid_live_url("MS4wLjABAAAAabc"),
            "hls://http://example.com/live.m3u8",
        )
        mock_get.assert_called_once()

    def test_streamlink_streamdata_error_is_actionable(self):
        message = streamlink_error_message('{"error":"Key H264_streamData not found in {}"}', "")
        self.assertIn("直播间分享链接", message)

    @patch("recorder.resolve_douyin_profile_url", return_value="https://live.douyin.com/abc")
    @patch("recorder.subprocess.run")
    def test_check_live_status_marks_profile_streamdata_error(self, mock_run, _mock_resolve):
        mock_run.return_value.returncode = 1
        mock_run.return_value.stdout = '{"error":"Key H264_streamData not found in {}"}'
        mock_run.return_value.stderr = ""
        room = RoomConfig(name="room_a", url="https://v.douyin.com/abc/")
        config = AppConfig(streamlink_bin="streamlink", rooms=[room])
        status = Recorder(config).check_live_status(room)
        self.assertFalse(status.live)
        self.assertEqual(status.label, "needs_live_share_link")

    @patch("recorder.resolve_douyin_profile_url", return_value="hls://http://example.com/live.m3u8")
    @patch("recorder.subprocess.run")
    def test_check_live_status_accepts_direct_hls_payload(self, mock_run, _mock_resolve):
        mock_run.return_value.returncode = 0
        mock_run.return_value.stdout = '{"type":"hls","url":"http://example.com/live.m3u8"}'
        mock_run.return_value.stderr = ""
        room = RoomConfig(name="room_a", url="https://v.douyin.com/abc/")
        config = AppConfig(streamlink_bin="streamlink", rooms=[room])
        status = Recorder(config).check_live_status(room)
        self.assertTrue(status.live)
        self.assertEqual(status.label, "live")


if __name__ == "__main__":
    unittest.main()
