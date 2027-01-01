from __future__ import annotations

import os
import re
import sys
import unittest
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT_DIR)
os.chdir(_ROOT_DIR)


class _StrictTagChecker(HTMLParser):
    VOID_TAGS = {"meta", "link", "input", "br", "hr", "img", "path", "rect", "circle", "defs", "clippath"}

    def __init__(self):
        super().__init__()
        self.stack: list[tuple[str, int]] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        t = tag.lower()
        if t in self.VOID_TAGS:
            return
        self.stack.append((t, self.getpos()[0]))

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t in self.VOID_TAGS:
            return
        if not self.stack:
            self.errors.append(f"Extra </{t}> at L{self.getpos()[0]}")
            return
        if self.stack[-1][0] == t:
            self.stack.pop()
        else:
            top_tag, top_line = self.stack[-1]
            self.errors.append(f"Mismatch: expected </{top_tag}> (opened L{top_line}), got </{t}> at L{self.getpos()[0]}")
            for k in range(len(self.stack) - 1, -1, -1):
                if self.stack[k][0] == t:
                    self.stack = self.stack[:k]
                    break


class TestBugfixV311(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = Path(_ROOT_DIR, "VERSION").read_text(encoding="utf-8").strip()
        cls.index_html = Path(_ROOT_DIR, "static", "index.html").read_text(encoding="utf-8")
        cls.style_css = Path(_ROOT_DIR, "static", "css", "style.css").read_text(encoding="utf-8")
        cls.sw_js = Path(_ROOT_DIR, "static", "sw.js").read_text(encoding="utf-8")
        cls.app_js = Path(_ROOT_DIR, "static", "js", "app.js").read_text(encoding="utf-8")
        cls.health_py = Path(_ROOT_DIR, "app", "routers", "health.py").read_text(encoding="utf-8")
        cls.main_py = Path(_ROOT_DIR, "app", "main.py").read_text(encoding="utf-8")
        cls.calendar_py = Path(_ROOT_DIR, "app", "routers", "calendar.py").read_text(encoding="utf-8")
        cls.sys_health_py = Path(_ROOT_DIR, "app", "routers", "system_health.py").read_text(encoding="utf-8")

    def test_version_v311_cache_bust_and_sw(self):
        self.assertRegex(self.version, r"^3\.\d+\.\d+$")
        self.assertIn(f"SW_VERSION = 'lifehub-v{self.version}'", self.sw_js)
        self.assertIn(f"/static/css/style.css?v={self.version}", self.index_html)
        scripts = re.findall(r'<script\s+src="(/static/js/[^"]+)"', self.index_html)
        self.assertGreaterEqual(len(scripts), 16)
        for src in scripts:
            self.assertTrue(src.endswith(f"?v={self.version}"), f"Expected ?v={self.version} on {src}")

    def test_html_balanced_tags_and_modal_zindex(self):
        parser = _StrictTagChecker()
        parser.feed(self.index_html)
        self.assertEqual(parser.errors, [], f"HTML tag errors: {parser.errors}")
        self.assertEqual(parser.stack, [], f"Unclosed HTML tags: {parser.stack}")

        for modal_id in (
            "settingsModal",
            "addTransactionModal",
            "todoModal",
            "habitModal",
            "englishSessionModal",
            "englishVocabModal",
            "subscriptionModal",
            "subRenewModal",
            "calendarEventModal",
            "hustCourseModal",
        ):
            m = re.search(rf'id="{modal_id}"[^>]*class="([^"]+)"', self.index_html)
            self.assertIsNotNone(m, f"Missing modal #{modal_id}")
            self.assertIn("z-[1100]", m.group(1), f"Modal #{modal_id} should use z-[1100]")

        cat_picker = re.search(r'id="globalCategoryPicker"[^>]*class="([^"]+)"', self.index_html)
        self.assertIsNotNone(cat_picker)
        self.assertIn("z-[1150]", cat_picker.group(1))

    def test_css_and_app_js_cluster1_and_2_contracts(self):
        self.assertEqual(self.style_css.count("{"), self.style_css.count("}"), "Unbalanced braces in style.css")
        for selector in (".bui-cal-ring-flash", "details.apple-inset-row", ".apple-card"):
            self.assertIn(selector, self.style_css)
        locked_block = re.search(r"body\.calendar-locked-view\s+#mainScrollArea\s*\{([^}]*)\}", self.style_css)
        self.assertIsNotNone(locked_block)
        self.assertIn("flex: 1 1 0%", locked_block.group(1))

        self.assertNotIn("loadFinanceData(", self.app_js)
        refund_fn = re.search(r"async function toggleRefundTransaction[\s\S]{0,600}", self.app_js)
        self.assertIsNotNone(refund_fn)
        self.assertIn("method: 'PUT'", refund_fn.group(0))
        self.assertIn("refreshDashboard()", refund_fn.group(0))
        self.assertIn("txInspectorDescInput", self.app_js)
        self.assertIn("/description", self.app_js)

    def test_backend_router_contracts_v311(self):
        # 1) health.py deduplicated (by HTTP method + path) & post_manual_health returns dict + invalidates cache
        routes = re.findall(r'@router\.(get|post|put|patch|delete)\(\s*"([^"]+)"', self.health_py)
        dup_routes = [f"{m.upper()} {p}" for (m, p), cnt in Counter(routes).items() if cnt > 1]
        self.assertEqual(dup_routes, [], f"Duplicate routes in app/routers/health.py: {dup_routes}")

        manual_fn = re.search(r"def post_manual_health[\s\S]*?(?=\n(?:def |async def |@router\.))", self.health_py)
        self.assertIsNotNone(manual_fn)
        self.assertIn("invalidate_health_summary_cache()", manual_fn.group(0))
        self.assertRegex(manual_fn.group(0), r"\breturn\s+\{")

        # 2) main.py exempt_paths, receipt_url in GET /api/transactions, note in create_transaction
        exempt_m = re.search(r"exempt_paths\s*=\s*\{([^}]+)\}", self.main_py)
        self.assertIsNotNone(exempt_m)
        self.assertIn("/api/webhook/health-connect", exempt_m.group(1))

        get_tx_fn = re.search(r"def get_transactions[\s\S]*?(?=\n@app\.)", self.main_py)
        self.assertIsNotNone(get_tx_fn)
        self.assertIn("receipt_url", get_tx_fn.group(0))

        create_tx_fn = re.search(r"def create_transaction[\s\S]*?(?=\n@app\.)", self.main_py)
        self.assertIsNotNone(create_tx_fn)
        self.assertIn("item.note", create_tx_fn.group(0))

        # 3) calendar.py all_day in CalendarEventCreate & SQL
        cal_model = re.search(r"class CalendarEventCreate\(BaseModel\):[\s\S]{0,400}", self.calendar_py)
        self.assertIsNotNone(cal_model)
        self.assertIn("all_day", cal_model.group(0))
        self.assertIn("all_day", self.calendar_py.split("def create_calendar_event", 1)[1][:1500])

        # 4) system_health.py fallback_rate 0..1 ratio (no * 100.0)
        fb_line = re.search(r'ai_usage\["fallback_rate"\]\s*=.*', self.sys_health_py)
        self.assertIsNotNone(fb_line)
        self.assertNotIn("100", fb_line.group(0))


if __name__ == "__main__":
    unittest.main()
