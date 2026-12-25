from __future__ import annotations

import collections
from html.parser import HTMLParser
import os
import re
import sys
import unittest
from pathlib import Path

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT_DIR)
os.chdir(_ROOT_DIR)

_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img",
    "input", "link", "meta", "param", "source", "track", "wbr",
}


class _StrictHtmlChecker(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.stack: list[tuple[str, int]] = []
        self.errors: list[str] = []
        self.ids: list[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        for k, v in attrs:
            if k == "id" and v is not None:
                self.ids.append(v)
        if t not in _VOID_TAGS:
            self.stack.append((t, self.getpos()[0]))

    def handle_startendtag(self, tag, attrs):
        for k, v in attrs:
            if k == "id" and v is not None:
                self.ids.append(v)

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in _VOID_TAGS:
            return
        if not self.stack:
            self.errors.append(f"Unexpected </{t}> at line {self.getpos()[0]}")
            return
        top, line = self.stack[-1]
        if top != t:
            self.errors.append(
                f"Mismatched </{t}> at line {self.getpos()[0]}, expected </{top}> (opened line {line})"
            )
            for idx in range(len(self.stack) - 1, -1, -1):
                if self.stack[idx][0] == t:
                    self.stack = self.stack[:idx]
                    return
        else:
            self.stack.pop()


class TestVideoPolishV350(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = Path(_ROOT_DIR, "VERSION").read_text(encoding="utf-8").strip()
        cls.index_html = Path(_ROOT_DIR, "static", "index.html").read_text(encoding="utf-8")
        cls.sw_js = Path(_ROOT_DIR, "static", "sw.js").read_text(encoding="utf-8")
        cls.style_css = Path(_ROOT_DIR, "static", "css", "style.css").read_text(encoding="utf-8")
        cls.app_js = Path(_ROOT_DIR, "static", "js", "app.js").read_text(encoding="utf-8")
        cls.loc_js = Path(_ROOT_DIR, "static", "js", "location_tracker.js").read_text(encoding="utf-8")
        cls.health_js = Path(_ROOT_DIR, "static", "js", "health_sync.js").read_text(encoding="utf-8")
        cls.shadcn_js = Path(_ROOT_DIR, "static", "js", "shadcn_ui.js").read_text(encoding="utf-8")
        cls.life_js = Path(_ROOT_DIR, "static", "js", "life_hub.js").read_text(encoding="utf-8")

    def test_version_and_cache_bust_v350(self):
        self.assertRegex(self.version, r"^3\.\d+\.\d+$")
        self.assertIn(f"SW_VERSION = 'lifehub-v{self.version}'", self.sw_js)
        self.assertIn(f"/static/css/style.css?v={self.version}", self.index_html)
        scripts = re.findall(r'<script\s+src="(/static/js/[^"]+)"', self.index_html)
        self.assertGreaterEqual(len(scripts), 16)
        for src in scripts:
            self.assertTrue(src.endswith(f"?v={self.version}"), f"Expected ?v={self.version} on {src}")

    def test_js_video_polish_contracts(self):
        self.assertNotIn("router.project-osrm.org/match", self.loc_js)
        self.assertIn("(No data yet)", self.health_js)
        self.assertIn("_stabilizeCategoryMeterRoll", self.app_js)
        self.assertIn("_syncCashflowContainerHeight", self.app_js)
        self.assertIn("window.replayTabStagger", self.shadcn_js)
        self.assertIn("replayTabStagger", self.life_js)
        self.assertIn("max-h-[210px]", self.life_js)
        self.assertIn("max-h-[210px]", self.index_html)

    def test_html_balance_unique_ids_and_preserved_anchors(self):
        checker = _StrictHtmlChecker()
        checker.feed(self.index_html)
        checker.close()
        self.assertEqual(checker.errors, [], f"HTML tag errors: {checker.errors}")
        self.assertEqual(checker.stack, [], f"Unclosed HTML tags: {checker.stack}")
        dups = [dom_id for dom_id, count in collections.Counter(checker.ids).items() if count > 1]
        self.assertEqual(dups, [], f"Duplicate DOM IDs: {dups}")
        self.assertIn('id="sidebarWaveSvg"', self.index_html)
        self.assertIn('id="habitContribCardMount"', self.index_html)

    def test_css_balanced_braces_and_polish_rules(self):
        self.assertEqual(
            self.style_css.count("{"),
            self.style_css.count("}"),
            "Unbalanced curly braces in static/css/style.css",
        )
        self.assertIn("#weeklyChartContainer", self.style_css)
        self.assertIn(".v14-stagger", self.style_css)


if __name__ == "__main__":
    unittest.main()
