import json
import tempfile
import unittest
from pathlib import Path

import tkinter as tk
from xfm.settings import XSettings


class ConfigTests(unittest.TestCase):
    def test_ui_does_not_reset_advanced_options(self):
        raw = {
            "state_path": "custom.json",
            "x": {"page_size": 30, "sources": [
                {"username": "a", "include_replies": True},
                {"user_id": "10", "include_replies": False},
                {"username": "disabled", "enabled": False},
            ]},
            "feishu": {"timeout_seconds": 40},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            root = tk.Tk()
            self.addCleanup(root.destroy)
            root.withdraw()
            window = XSettings(root, path, lambda text: None, lambda: None)
            self.assertTrue(window.save_config())
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["state_path"], "custom.json")
            self.assertEqual(saved["x"]["page_size"], 30)
            self.assertEqual(saved["feishu"]["timeout_seconds"], 40)
            sources = saved["x"]["sources"]
            self.assertIn(raw["x"]["sources"][2], sources)
            self.assertTrue(next(s for s in sources if s.get("username") == "a")["include_replies"])
            self.assertFalse(next(s for s in sources if s.get("user_id") == "10")["include_replies"])
