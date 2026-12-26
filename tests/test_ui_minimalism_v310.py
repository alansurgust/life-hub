from __future__ import annotations

import os
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT_DIR)
os.chdir(_ROOT_DIR)


class TestUiMinimalismV310(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = Path(_ROOT_DIR, "VERSION").read_text(encoding="utf-8").strip()
        cls.index_html = Path(_ROOT_DIR, "static", "index.html").read_text(encoding="utf-8")
        cls.style_css = Path(_ROOT_DIR, "static", "css", "style.css").read_text(encoding="utf-8")
        cls.sw_js = Path(_ROOT_DIR, "static", "sw.js").read_text(encoding="utf-8")
        cls.js_texts = {
            p.name: p.read_text(encoding="utf-8")
            for p in Path(_ROOT_DIR, "static", "js").glob("*.js")
        }

    def test_version_and_cache_bust_v310(self):
        self.assertRegex(self.version, r"^3\.\d+\.\d+$")
        self.assertIn(f"SW_VERSION = 'lifehub-v{self.version}'", self.sw_js)
        self.assertIn(f"/static/css/style.css?v={self.version}", self.index_html)
        script_srcs = re.findall(r'<script\s+src="(/static/js/[^"]+)"', self.index_html)
        self.assertGreaterEqual(len(script_srcs), 16)
        for src in script_srcs:
            self.assertTrue(src.endswith(f"?v={self.version}"), f"Expected ?v={self.version} on {src}")

    def test_css_v310_cleanup_tokens_print_and_motion(self):
        self.assertEqual(self.style_css.count("{"), self.style_css.count("}"), "Unbalanced braces in style.css")
        for dead in (".bui-cal-tray", ".card-vintage"):
            self.assertNotIn(dead, self.style_css)
        for required in (
            "--text-micro: 11px",
            "--control-h: 32px",
            "@media print",
            "prefers-reduced-motion",
            "transform: none",
        ):
            self.assertIn(required, self.style_css)

    def test_index_html_v310_minimalism_contracts(self):
        ids = re.findall(r'\bid="([^"]+)"', self.index_html)
        dups = [k for k, v in Counter(ids).items() if v > 1]
        self.assertEqual(dups, [], f"Duplicate DOM IDs in static/index.html: {dups}")

        self.assertNotIn("fonts.googleapis.com", self.index_html)
        self.assertIsNone(re.search(r"text-\[(?:8|9|10)px\]", self.index_html))
        self.assertNotIn("uiverse-cbx", self.index_html)

        for contract in (
            'id="offlineQueueBadge"',
            'id="transTypeSegBar"',
            'id="calEvAllDay"',
            'id="hustWeightPresetBar"',
            'data-action="sw-reload"',
        ):
            self.assertIn(contract, self.index_html)
        self.assertIn("applySwUpdate", self.js_texts["shadcn_ui.js"])

    def test_js_v310_minimalism_contracts(self):
        drawer_js = self.js_texts["ai_chat_drawer.js"]
        self.assertIn("aiTokenBudgetEditBtn", drawer_js)

        hust_js = self.js_texts["hust_academic.js"]
        self.assertIn('colspan="10"', hust_js)
        self.assertNotIn('colspan="9"', hust_js)

        loc_js = self.js_texts["location_tracker.js"]
        self.assertNotIn("normalizeRoutesHeadings", loc_js)

        life_js = self.js_texts["life_hub.js"]
        self.assertNotIn("_focusTimerState", life_js)

        offline_js = self.js_texts["offline_sync.js"]
        self.assertIn("applySwUpdate", offline_js)


if __name__ == "__main__":
    unittest.main()
