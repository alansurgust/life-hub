from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT_DIR)
os.chdir(_ROOT_DIR)


class TestUnifiedCalendarV330(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = Path(_ROOT_DIR, "VERSION").read_text(encoding="utf-8").strip()
        cls.index_html = Path(_ROOT_DIR, "static", "index.html").read_text(encoding="utf-8")
        cls.sw_js = Path(_ROOT_DIR, "static", "sw.js").read_text(encoding="utf-8")
        cls.style_css = Path(_ROOT_DIR, "static", "css", "style.css").read_text(encoding="utf-8")
        cls.cal_js = Path(_ROOT_DIR, "static", "js", "calendar_budgets.js").read_text(encoding="utf-8")
        cls.life_js = Path(_ROOT_DIR, "static", "js", "life_hub.js").read_text(encoding="utf-8")
        cls.shadcn_js = Path(_ROOT_DIR, "static", "js", "shadcn_ui.js").read_text(encoding="utf-8")

    def test_version_and_cache_bust_v330(self):
        self.assertRegex(self.version, r"^3\.\d+\.\d+$")
        self.assertIn(f"SW_VERSION = 'lifehub-v{self.version}'", self.sw_js)
        self.assertIn(f"/static/css/style.css?v={self.version}", self.index_html)
        scripts = re.findall(r'<script\s+src="(/static/js/[^"]+)"', self.index_html)
        self.assertGreaterEqual(len(scripts), 16)
        for src in scripts:
            self.assertTrue(src.endswith(f"?v={self.version}"), f"Expected ?v={self.version} on {src}")

    def test_index_html_unified_calendar_and_split_shell(self):
        required_ids = (
            "unifiedCalModeBar",
            "xcalFixedSidebar",
            "xcalFixedMiniGrid",
            "xcalFixedSourceFilters",
            "xcalMainPane",
            "unifiedCalendarYearGrid",
            "plannerTodosView",
            "plannerHabitsView",
        )
        for dom_id in required_ids:
            self.assertIn(f'id="{dom_id}"', self.index_html, f"Missing #{dom_id} in static/index.html")

        for forbidden in ("calCountsSummary", "three_day", "4-Day"):
            self.assertNotIn(forbidden, self.index_html, f"Unexpected {forbidden} in static/index.html")

    def test_css_sliding_pills_and_split_calendar_styles(self):
        for selector in (".apple-seg-indicator", ".unified-cal-mode-bar", "#xcalFixedSidebar"):
            self.assertIn(selector, self.style_css, f"Missing {selector} in static/css/style.css")
        self.assertEqual(
            self.style_css.count("{"),
            self.style_css.count("}"),
            "Unbalanced curly braces in static/css/style.css",
        )

    def test_js_unified_calendar_views_and_sliding_indicator(self):
        self.assertIn("renderXCalYearView", self.cal_js)
        for view_tok in ("id: 'three_day'", "id: '4day'", "label: '4-Day'", "label: '3 Day'"):
            self.assertNotIn(view_tok, self.cal_js, f"Unexpected view option {view_tok} in calendar_budgets.js")

        self.assertIn("switchUnifiedCalSection", self.life_js)
        self.assertIn("syncAllSlidingSegmentedIndicators", self.shadcn_js)


if __name__ == "__main__":
    unittest.main()
