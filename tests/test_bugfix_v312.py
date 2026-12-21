from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT_DIR)
os.chdir(_ROOT_DIR)


class TestBugfixV312(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = Path(_ROOT_DIR, "VERSION").read_text(encoding="utf-8").strip()
        cls.index_html = Path(_ROOT_DIR, "static", "index.html").read_text(encoding="utf-8")
        cls.sw_js = Path(_ROOT_DIR, "static", "sw.js").read_text(encoding="utf-8")
        cls.health_js = Path(_ROOT_DIR, "static", "js", "health_sync.js").read_text(encoding="utf-8")
        cls.loc_js = Path(_ROOT_DIR, "static", "js", "location_tracker.js").read_text(encoding="utf-8")
        cls.life_js = Path(_ROOT_DIR, "static", "js", "life_hub.js").read_text(encoding="utf-8")
        cls.eng_js = Path(_ROOT_DIR, "static", "js", "english_tracker.js").read_text(encoding="utf-8")
        cls.sys_js = Path(_ROOT_DIR, "static", "js", "system_health.js").read_text(encoding="utf-8")
        cls.sync_js = Path(_ROOT_DIR, "static", "js", "realtime_sync.js").read_text(encoding="utf-8")
        cls.subs_py = Path(_ROOT_DIR, "app", "routers", "subscriptions.py").read_text(encoding="utf-8")
        cls.tg_actions_py = Path(_ROOT_DIR, "app", "ai", "telegram_actions.py").read_text(encoding="utf-8")

    def test_version_and_cache_bust_v312(self):
        self.assertRegex(self.version, r"^3\.\d+\.\d+$")
        self.assertIn(f"SW_VERSION = 'lifehub-v{self.version}'", self.sw_js)
        self.assertIn(f"/static/css/style.css?v={self.version}", self.index_html)
        scripts = re.findall(r'<script\s+src="(/static/js/[^"]+)"', self.index_html)
        self.assertGreaterEqual(len(scripts), 16)
        for src in scripts:
            self.assertTrue(src.endswith(f"?v={self.version}"), f"Expected ?v={self.version} on {src}")

    def test_sw_and_shell_cluster3_contracts(self):
        install_m = re.search(
            r"self\.addEventListener\(\s*['\"]install['\"][\s\S]*?\}\);",
            self.sw_js,
        )
        self.assertIsNotNone(install_m)
        self.assertNotIn("skipWaiting()", install_m.group(0))

        drawer_tag = re.search(r'<aside[^>]*id="aiChatDrawer"[^>]*>', self.index_html)
        self.assertIsNotNone(drawer_tag)
        self.assertIn('aria-hidden="true"', drawer_tag.group(0))
        self.assertIn("inert", drawer_tag.group(0))

        self.assertIn("navigator.onLine === false", self.sync_js)

    def test_feature_js_cluster3_contracts(self):
        self.assertNotIn("dashHealthCalories", self.health_js)
        self.assertIn("dashHealthKcal", self.health_js)
        self.assertIn("_mountPendingWorkoutStreams", self.health_js)

        for tok in ("leaflet-js", "osrmCooldownUntil", "routeRenderToken"):
            self.assertIn(tok, self.loc_js)

        self.assertIn("_localDateIso", self.life_js)
        self.assertNotIn("quickAddDetectedSub('", self.life_js)

        self.assertIn("closeSm2ReviewCard", self.eng_js)
        self.assertIn("include_remote=true", self.sys_js)

    def test_backend_cluster3_contracts(self):
        self.assertRegex(self.subs_py, r"from\s+typing\s+import\s+[^\n]*\bTuple\b")
        self.assertNotIn('"is_all_day"', self.tg_actions_py)


if __name__ == "__main__":
    unittest.main()
