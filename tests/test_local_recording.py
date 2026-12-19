"""Offline smoke test: serve a short locally generated HLS stream on loopback."""
import functools
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path

from recorder import AppConfig, Recorder, RoomConfig


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe") and find_spec("streamlink"),
                     "needs ffmpeg, ffprobe and Streamlink")
class LocalRecordingTests(unittest.TestCase):
    def test_hls_probe_record_and_playback(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:size=128x96:rate=10",
                "-t", "3", "-c:v", "libx264", "-g", "10", "-f", "hls", "-hls_time", "1", "live.m3u8",
            ], cwd=tmp, check=True, timeout=15)
            handler = functools.partial(QuietHandler, directory=tmp)
            with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    url = f"hls://http://127.0.0.1:{server.server_port}/live.m3u8"
                    room = RoomConfig("测试主播", url)
                    recorder = Recorder(AppConfig(rooms=[room], record_root=Path(tmp) / "录像"))
                    status = recorder.check_live_status(room)
                    self.assertTrue(status.live, status.detail)
                    output = recorder.output_path(room, 1)
                    timer = threading.Timer(20, recorder.stop_event.set)
                    timer.start()
                    try:
                        self.assertEqual(recorder.record_once(room, output), 0)
                    finally:
                        timer.cancel()
                    codec = subprocess.check_output([
                        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=codec_name", "-of", "csv=p=0", str(output),
                    ], timeout=10)
                    self.assertIn(b"h264", codec)
                finally:
                    server.shutdown()
                    thread.join()
