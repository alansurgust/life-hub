"""Regression tests for the 100-Point Full-Stack System Audit Remediation (v3.7.0)."""
from __future__ import annotations

import os
import pathlib
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)
os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""
os.environ["SKIP_INITIAL_SEED"] = "1"

import app.database as db_mod
import app.main as main_mod
import app.maintenance as maint_mod
from app.migrations.runner import MIGRATIONS
from app.routers import budgets as budgets_mod
from app.routers import finance_accounts as fin_acc_mod
from app.routers import mifitness_import as mifit_mod
from app.ai import scholarship_179 as sch_mod
from app.ai import telegram_actions as tg_actions_mod


class TestAudit100V370(unittest.TestCase):
    def test_version_and_asset_cache_bust_alignment(self):
        version = (pathlib.Path(_ROOT_DIR) / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version, r"^3\.\d+\.\d+$")
        index_html = (pathlib.Path(_ROOT_DIR) / "static" / "index.html").read_text(encoding="utf-8")
        sw_js = (pathlib.Path(_ROOT_DIR) / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn(f"SW_VERSION = 'lifehub-v{version}'", sw_js)
        self.assertIn(f"/static/css/style.css?v={version}", index_html)

    def test_01_current_schema_version_matches_latest_migration_v12(self):
        self.assertEqual(db_mod.CURRENT_SCHEMA_VERSION, MIGRATIONS[-1][0])
        self.assertEqual(db_mod.CURRENT_SCHEMA_VERSION, "2026-12-26-v12")

    def test_02_import_sync_data_preserves_composite_ref_no_card_fee(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            db_path = os.path.join(tmp_dir, "audit_sync.db")
            orig_db = db_mod.DB_PATH
            try:
                db_mod.DB_PATH = db_path
                db_mod.init_db()
            finally:
                db_mod.DB_PATH = orig_db

            def _conn_fn():
                c = sqlite3.connect(db_path, check_same_thread=False)
                c.row_factory = sqlite3.Row
                return c

            payload = {
                "transactions": [
                    {
                        "date": "2026-12-26",
                        "month": "2026-12",
                        "week": "2026-W52",
                        "type": "expense",
                        "amount": 250000,
                        "category": "Shopping",
                        "description": "JCB Purchase",
                        "ref_no": "FT2636099999",
                        "updated_at": "2026-12-26T10:00:00+07:00",
                    },
                    {
                        "date": "2026-12-26",
                        "month": "2026-12",
                        "week": "2026-W52",
                        "type": "expense",
                        "amount": 5500,
                        "category": "Bills & Utilities",
                        "description": "JCB International Fee",
                        "ref_no": "FT2636099999",
                        "updated_at": "2026-12-26T10:00:01+07:00",
                    },
                ]
            }
            with patch.object(main_mod, "get_db_connection", side_effect=_conn_fn):
                main_mod.import_sync_data(payload)

            conn = _conn_fn()
            try:
                rows = conn.execute(
                    "SELECT amount FROM transactions WHERE ref_no = 'FT2636099999' ORDER BY amount ASC"
                ).fetchall()
                self.assertEqual([int(r["amount"]) for r in rows], [5500, 250000])
            finally:
                conn.close()

    def test_05_parse_iso_dt_handles_legacy_sepay_last_sync_and_iso(self):
        dt_legacy = maint_mod._parse_iso_dt("14:35 - 26/12/2026")
        self.assertIsNotNone(dt_legacy)
        # Legacy VN (UTC+7) timestamp normalized to UTC -> 07:35 UTC
        self.assertEqual((dt_legacy.year, dt_legacy.month, dt_legacy.day, dt_legacy.hour, dt_legacy.minute), (2026, 12, 26, 7, 35))

        dt_iso = maint_mod._parse_iso_dt("2026-12-26T14:35:00+07:00")
        self.assertIsNotNone(dt_iso)
        self.assertEqual(dt_legacy, dt_iso)

    def test_21_budgets_router_has_asyncio_imported(self):
        self.assertTrue(hasattr(budgets_mod, "asyncio"))

    def test_22_mifitness_import_ssrf_and_xxe_guards(self):
        self.assertFalse(mifit_mod._is_safe_public_url("http://127.0.0.1/track.gpx"))
        self.assertFalse(mifit_mod._is_safe_public_url("http://169.254.169.254/latest/meta-data"))
        self.assertFalse(mifit_mod._is_safe_public_url("file:///etc/passwd"))
        self.assertIsNotNone(mifit_mod._UNSAFE_XML_DECL_RE.search(b"<?xml version='1.0'?><!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]><gpx/>"))

    def test_35_detect_receipt_mime_enforces_magic_bytes(self):
        png_magic = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        pdf_magic = b"%PDF-1.7\n..."
        forged_html = b"<html><script>alert(1)</script></html>"

        self.assertEqual(fin_acc_mod._detect_receipt_mime(png_magic, "r.png", "image/png"), "image/png")
        self.assertEqual(fin_acc_mod._detect_receipt_mime(pdf_magic, "r.pdf", "application/pdf"), "application/pdf")
        self.assertIsNone(fin_acc_mod._detect_receipt_mime(forged_html, "evil.png", "image/png"))

    def test_41_scholarship_179_imports_tuple_cleanly(self):
        self.assertTrue(hasattr(sch_mod, "Tuple"))

    def test_43_validate_bot_actions_normalizes_all_8_aliases(self):
        sample_actions = [
            {"type": "add_expense", "amount": 45000, "description": "Pho"},
            {"type": "add_income", "amount": 500000, "description": "Bonus"},
            {"type": "add_transfer", "amount": 100000, "description": "Internal transfer"},
            {"type": "check_habit", "name": "Doc sach"},
            {"type": "update_health_metrics", "steps": 8000, "sleep_hours": 7.5},
            {"type": "add_hust_exam", "course_code": "IT3020", "exam_date": "2026-12-30"},
            {"type": "update_hust_exam", "course_code": "IT3020", "exam_date": "2026-12-31"},
            {"type": "delete_hust_exam", "course_code": "IT3020"},
        ]
        valid, errs = tg_actions_mod.validate_bot_actions(sample_actions)
        self.assertEqual(errs, [], f"Unexpected validation errors: {errs}")
        self.assertEqual(len(valid), 8)
        self.assertEqual(
            [a["type"] for a in valid],
            [
                "add_transaction",
                "add_transaction",
                "add_transaction",
                "checkin_habit",
                "log_health",
                "add_exam",
                "update_exam",
                "delete_exam",
            ],
        )
        self.assertEqual([valid[0].get("tx_type"), valid[1].get("tx_type"), valid[2].get("tx_type")], ["expense", "income", "transfer"])

    def test_61_62_64_frontend_js_security_and_bugfix_contracts(self):
        rt_js = (pathlib.Path(_ROOT_DIR) / "static" / "js" / "realtime_sync.js").read_text(encoding="utf-8")
        app_js = (pathlib.Path(_ROOT_DIR) / "static" / "js" / "app.js").read_text(encoding="utf-8")
        cal_js = (pathlib.Path(_ROOT_DIR) / "static" / "js" / "calendar_budgets.js").read_text(encoding="utf-8")
        hust_js = (pathlib.Path(_ROOT_DIR) / "static" / "js" / "hust_academic.js").read_text(encoding="utf-8")

        # #61: no undeclared badge/icon inside autoCloudSync
        m_sync = re.search(r"async function autoCloudSync\b[\s\S]*?\n\}", rt_js)
        self.assertIsNotNone(m_sync)
        self.assertNotIn("badge.", m_sync.group(0))
        self.assertNotIn("icon.", m_sync.group(0))

        # #62: checkPinAuth fails closed when lh_pin_enabled === '1'
        self.assertIn("lh_pin_enabled", app_js)
        self.assertIn("pinLockOverlay", app_js)

        # #64: _calEsc and escHust escape single quotes & backslashes and use dataset attributes
        self.assertIn("&#39;", cal_js)
        self.assertIn("data-xcal-ev-id", cal_js)
        self.assertIn("&#39;", hust_js)
        self.assertIn("data-hust-block", hust_js)

    def test_81_82_83_ops_and_security_script_contracts(self):
        push_py = (pathlib.Path(_ROOT_DIR) / "push_github.py").read_text(encoding="utf-8")
        self.assertNotIn("os.path.join(ROOT_DIR, \".git_mirror\")", push_py)
        self.assertIn("SKIP_INITIAL_SEED", push_py)
        self.assertIn("--dry-run", push_py)

        for gs_name in ("gdrive_apps_script.gs", "gworkspace_apps_script.gs"):
            gs_txt = (pathlib.Path(_ROOT_DIR) / gs_name).read_text(encoding="utf-8")
            self.assertIn("PropertiesService.getScriptProperties()", gs_txt, gs_name)
            self.assertIn("Unauthorized", gs_txt, gs_name)

        e2e_py = (pathlib.Path(_ROOT_DIR) / "tests" / "e2e_playwright_smoke.py").read_text(encoding="utf-8")
        self.assertNotIn("#headerCmdTrigger", e2e_py)
        self.assertIn("Control+k", e2e_py)
        self.assertIn("--strict", e2e_py)


if __name__ == "__main__":
    unittest.main()
