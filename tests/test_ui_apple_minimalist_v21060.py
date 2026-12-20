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


class TestAppleMinimalistUIV21060(unittest.TestCase):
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

    def test_version_and_cache_bust_v21060(self):
        self.assertRegex(self.version, r"^\d+\.\d+\.\d+$")
        self.assertIn(f"SW_VERSION = 'lifehub-v{self.version}'", self.sw_js)
        self.assertIn(f"/static/css/style.css?v={self.version}", self.index_html)
        script_srcs = re.findall(r'<script\s+src="(/static/js/[^"]+)"', self.index_html)
        self.assertGreaterEqual(len(script_srcs), 15)
        for src in script_srcs:
            self.assertTrue(src.endswith(f"?v={self.version}"), f"Stale script version tag: {src}")

    def test_u01_to_u07_css_design_system_and_balanced_braces(self):
        self.assertEqual(self.style_css.count("{"), self.style_css.count("}"), "Unbalanced braces in style.css")
        for token in (
            "--r-shell: 24px",
            "--r-card: 18px",
            "--r-inset: 12px",
            "--r-control: 10px",
            "--material-chrome",
            "--soft-border-hairline",
            ".material-chrome",
            ".apple-modal-backdrop",
            ".apple-segmented",
            ".apple-seg-btn",
            ".apple-inset-group",
            ".apple-inset-row",
            ".skeleton-shimmer",
            ".xcal-today-pill",
            "-apple-system",
            "cubic-bezier(0.32, 0.72, 0, 1)",
        ):
            self.assertIn(token, self.style_css)
        self.assertIn("darkMode: ['class', '.warm-dark']", self.index_html)
        self.assertIn("-apple-system", self.index_html)

    def test_html_dom_ids_unique_and_critical_contracts_intact(self):
        ids = re.findall(r'\bid="([^"]+)"', self.index_html)
        dups = [k for k, v in Counter(ids).items() if v > 1]
        self.assertEqual(dups, [], f"Duplicate DOM IDs in static/index.html: {dups}")

        # Duplicate #aiMemoryModal and wave cutout SVGs must stay retired
        self.assertNotIn('id="aiMemoryModal"', self.index_html)
        self.assertNotIn('id="sidebarWaveSvg"', self.index_html)
        self.assertNotIn('id="headerDashboardControls"', self.index_html)

        required_ids = (
            "appSidebar",
            "liveSyncStatus",
            "syncPulseDot",
            "headerCmdTrigger",
            "aiChatToggleBtn",
            "aiChatDrawer",
            "aiChatStatusLabel",
            "aiChatMemoryBtn",
            "aiMemoryPanel",
            "aiChatUploadBtn",
            "aiChatFileInput",
            "aiChatMicBtn",
            "aiChatInput",
            "aiChatSendBtn",
            "aiChatStopBtn",
            "settingsModal",
            "settingsSegmentedBar",
            "settingsThemeToggleBtn",
            "settingsRulesList",
            "systemHealthPanel",
            "mobileBottomNav",
            "mobileMoreNavSheet",
            "mobileNav_more",
            "mobileNav_dashboard",
            "mobileNav_finance",
            "mobileNav_todos",
            "mobileNav_calendar",
            "mobileNav_subscriptions",
            "mobileNav_routes",
            "mobileNav_health",
            "mobileNav_study",
            "mobileNav_english",
            "mobileNav_journal",
            "todoQuickTitle",
            "subscriptionsGrid",
            "dashWeeklyReviewCard",
            "toastContainer",
        )
        for dom_id in required_ids:
            self.assertIn(f'id="{dom_id}"', self.index_html, f"Missing required DOM id #{dom_id}")

    def test_u08_to_u19_shell_spotlight_sync_bootstrap_and_ai_drawer(self):
        boot = self.js_texts["overview_bootstrap.js"]
        self.assertIn("applyOverviewSkeletons", boot)
        self.assertIn("skeleton-shimmer", boot)
        self.assertIn("getBootstrapMeta", boot)

        sync_js = self.js_texts["realtime_sync.js"]
        self.assertNotIn("animate-ping", sync_js)
        self.assertIn("_formatSyncTime", sync_js)

        sc_js = self.js_texts["shadcn_ui.js"]
        self.assertIn("scCommandClearBtn", sc_js)
        self.assertIn("toggleMobileMoreSheet", sc_js)
        self.assertIn("switchSettingsTab", sc_js)
        self.assertIn("armTimer", sc_js)

        drawer = self.js_texts["ai_chat_drawer.js"]
        self.assertIn("_renderInlineSafeText", drawer)
        self.assertIn("data-memory-tab", drawer)
        self.assertIn("openAiMemoryDrawer", drawer)
        self.assertIn("aiChatStatusLabel", drawer)

    def test_u20_to_u30_feature_tabs_contracts(self):
        app_js = self.js_texts["app.js"]
        self.assertIn("txInspectorModal", app_js)
        self.assertIn("financeCalDaySummary", app_js)

        cal_js = self.js_texts["calendar_budgets.js"]
        self.assertIn("xcalTopSegmentedNav", cal_js)
        self.assertIn("xcal-today-pill", cal_js)
        self.assertIn("prefers-color-scheme", cal_js)

        life_js = self.js_texts["life_hub.js"]
        self.assertIn("journalSaveStatus", life_js)
        self.assertIn("apple-segmented", life_js)
        self.assertIn("apple-inset-group", life_js)

        hust_js = self.js_texts["hust_academic.js"]
        self.assertIn("hustSubTabBar", hust_js)
        self.assertIn("toggleHustBlock", hust_js)

        health_js = self.js_texts["health_sync.js"]
        self.assertIn("healthWorkoutDetailPanel", health_js)
        self.assertIn("apple-segmented", health_js)

        loc_js = self.js_texts["location_tracker.js"]
        self.assertIn("skeleton-shimmer", loc_js)
        self.assertIn("apple-inset-group", loc_js)

        eng_js = self.js_texts["english_tracker.js"]
        self.assertIn("apple-segmented", eng_js)

        sys_js = self.js_texts["system_health.js"]
        self.assertIn("skeleton-shimmer", sys_js)
        self.assertIn("apple-inset-group", sys_js)


if __name__ == "__main__":
    unittest.main()
