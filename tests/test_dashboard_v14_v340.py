from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestDashboardV14V340(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = Path(_ROOT_DIR, "VERSION").read_text(encoding="utf-8").strip()
        cls.index_html = Path(_ROOT_DIR, "static", "index.html").read_text(encoding="utf-8")
        cls.style_css = Path(_ROOT_DIR, "static", "css", "style.css").read_text(encoding="utf-8")
        cls.sw_js = Path(_ROOT_DIR, "static", "sw.js").read_text(encoding="utf-8")
        cls.life_js = Path(_ROOT_DIR, "static", "js", "life_hub.js").read_text(encoding="utf-8")
        cls.cal_js = Path(_ROOT_DIR, "static", "js", "calendar_budgets.js").read_text(encoding="utf-8")

    def test_version_and_cache_bust_v340(self):
        self.assertRegex(self.version, r"^3\.\d+\.\d+$")
        self.assertIn(f"SW_VERSION = 'lifehub-v{self.version}'", self.sw_js)
        self.assertIn(f"/static/css/style.css?v={self.version}", self.index_html)
        scripts = re.findall(r'<script\s+src="(/static/js/[^"]+)"', self.index_html)
        self.assertGreaterEqual(len(scripts), 16)
        for src in scripts:
            self.assertTrue(src.endswith(f"?v={self.version}"), f"Expected ?v={self.version} on {src}")

    def test_v14_overview_bento_and_preserved_wave(self):
        for elem_id in (
            "sidebarWaveSvg",
            "headerThemeToggleBtn",
            "dashPulseBalance",
            "ovSpendLimitText",
            "ovSpendLimitBar",
            "ovMiniCashflowChart",
            "dashPulseHabits",
            "dashPulseTodos",
            "dashPulseMood",
            "dashPulseSpeaking",
        ):
            self.assertIn(f'id="{elem_id}"', self.index_html, f"Missing #{elem_id}")
        self.assertIn("v14-kpi-accent", self.index_html)
        self.assertIn("v14-stagger", self.index_html)

    def test_v14_css_and_js_hooks(self):
        self.assertEqual(self.style_css.count("{"), self.style_css.count("}"), "Unbalanced braces in style.css")
        for token in (".v14-card", ".v14-kpi-accent", "@keyframes v14FadeUp", "@keyframes v14BarGrow"):
            self.assertIn(token, self.style_css)
        self.assertIn("ovMiniCashflowChart", self.life_js)
        self.assertIn("ovSpendLimitBar", self.life_js)
        self.assertIn("headerThemeToggleBtn", self.cal_js)
        self.assertIn("startViewTransition", self.cal_js)


if __name__ == "__main__":
    unittest.main()
