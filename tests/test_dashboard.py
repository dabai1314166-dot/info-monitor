import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import sys
import dashboard as hub
from content_tools.delivery import save_json
from content_tools.paths import config_path


class SharedTests(unittest.TestCase):
    def test_separate_data_directories(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, INFO_MONITOR_HOME=tmp):
            paths = [config_path(key) for key in ("douyin", "bilibili", "x")]
            self.assertEqual(len({p.parent for p in paths}), 3)
            self.assertTrue(all(p.parent.parent == Path(tmp) for p in paths))

    def test_invalid_write_keeps_previous_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            save_json(path, {"ok": True})
            with self.assertRaises(TypeError):
                save_json(path, {"bad": object()})
            self.assertEqual(json.loads(path.read_text()), {"ok": True})
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_decode_windows_and_utf8_bom(self):
        for encoding in ("gb18030", "utf-8-sig", "utf-8"):
            self.assertEqual(hub.decode_process_text("开始录制".encode(encoding)), "开始录制")


class HubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.home.cleanup)
        with patch.dict(os.environ, INFO_MONITOR_HOME=cls.home.name):
            cls.app = hub.Dashboard()
        cls.app.withdraw()
        cls.app.update()

    @classmethod
    def tearDownClass(cls):
        cls.app.destroy()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "config.yaml"
        self.config.write_text("record_root: 视频\n", encoding="utf-8")
        self.script = self.root / "fixture.py"
        self.script.write_text(
            "import sys, time\nprint('测试日志')\n"
            "if 'wait' in sys.argv or '--check' not in sys.argv and len(sys.argv) == 1: time.sleep(15)\n"
            "if 'error' in sys.argv: sys.exit(2)\n", encoding="utf-8")
        for pane, definition in zip(self.app.panes, hub.sources()):
            pane.clear_log()
            pane.definition = replace(definition, config_path=self.config, check_args=["--check"])
            pane.full_cmd = lambda args: [sys.executable, str(self.script), *args]
        self.pane = self.app.panes[0]
        self.addCleanup(self.app.stop_all_tasks_quietly)

    def wait_until(self, predicate):
        deadline = time.monotonic() + 8
        while not predicate():
            self.assertLess(time.monotonic(), deadline, "等待子进程或界面超时")
            self.app.update()
            time.sleep(0.02)

    def test_sources_are_embedded(self):
        self.assertEqual(self.app.title(), "信息监控台")
        self.assertTrue(all(p.settings.winfo_toplevel() == self.app for p in self.app.panes))
        self.assertEqual(len(self.app.tabs.tabs()), 4)

    def test_combined_log_and_unsaved_settings(self):
        p = self.app.panes[1]
        p.log("第一行\n第二行\n")
        self.assertIn("[B 站更新] 第一行\n[B 站更新] 第二行\n", self.app.combined.get("1.0", "end"))
        settings = p.settings
        original = settings.interval_var.get()
        self.addCleanup(settings.interval_var.set, original)
        settings.interval_var.set("400")
        self.assertFalse(p.run_check_once())
        self.assertIsNone(p.process)
        self.assertIn("保存", p.last_result_var.get())

    def test_all_checks_and_exit_status(self):
        self.app.check_all_once()
        self.assertIn("单次任务 3", self.app.summary_var.get())
        self.wait_until(lambda: all(not p.is_busy() for p in self.app.panes))
        for p in self.app.panes:
            self.assertIn("测试日志", p.log_text.get("1.0", "end"))
            self.assertIn("完成", p.last_result_var.get())
        self.assertTrue(self.pane.run_once(["error"], "失败用例"))
        self.wait_until(lambda: not self.pane.is_busy())
        self.assertIn("退出码 2", self.pane.last_result_var.get())

    def test_stop_restart_old_callbacks_do_not_affect_new_task(self):
        p = self.pane
        self.assertTrue(p.start_background())
        old = p.process
        self.assertFalse(p.run_check_once())
        p.stop_background()
        self.wait_until(lambda: not p.is_busy())
        self.assertIn("已停止", p.last_result_var.get())
        self.assertTrue(p.start_background())
        p._ensure_stopped(old)
        p._finish_task(old, 1)
        self.assertTrue(p.is_running())
        self.assertIsNone(p.process.poll())

    def test_shutdown_during_once(self):
        self.assertTrue(self.pane.run_once(["wait"], "预览"))
        worker = self.pane.process
        self.app.stop_all_tasks_quietly()
        self.assertIsNotNone(worker.poll())
        self.assertFalse(self.pane.is_busy())

    def test_missing_config_is_not_created_by_global_run(self):
        self.config.unlink()
        self.assertFalse(self.pane.start_background())
        self.assertFalse(self.config.exists())
        self.assertIn("待配置", self.pane.status_var.get())

    @patch("dashboard.open_path")
    def test_open_custom_recording_directory(self, open_path):
        self.pane.open_work_path()
        open_path.assert_called_once_with(self.root / "视频")

    @unittest.skipUnless(os.name == "nt", "Windows process tree")
    def test_stop_ends_nested_worker_and_streaming_output(self):
        self.script.write_text(
            "import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)'])\n"
            "print('child ready')\ntime.sleep(15)\n", encoding="utf-8")
        self.assertTrue(self.pane.start_background())
        self.wait_until(lambda: "child ready" in self.pane.log_text.get("1.0", "end"))
        self.pane.stop_background()
        # The grandchild inherited stdout. EOF only arrives when both processes exit.
        self.wait_until(lambda: not self.pane.is_busy())
