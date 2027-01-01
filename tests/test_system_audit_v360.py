import ast
import inspect
import os
import pathlib
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestSystemAuditV360(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        cls.index_html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        cls.sw_js = (ROOT / "static" / "sw.js").read_text(encoding="utf-8")

    def test_version_and_assets_aligned(self):
        self.assertRegex(self.version, r"^3\.\d+\.\d+$")
        self.assertIn(f"SW_VERSION = 'lifehub-v{self.version}'", self.sw_js)
        self.assertIn(f"/static/css/style.css?v={self.version}", self.index_html)
        for js_file in sorted((ROOT / "static" / "js").glob("*.js")):
            ref = f"/static/js/{js_file.name}?v={self.version}"
            self.assertIn(ref, self.sw_js, f"Missing in sw.js: {ref}")
            self.assertIn(ref, self.index_html, f"Missing in index.html: {ref}")

    def test_zero_sub_11px_classes_in_static(self):
        pat = re.compile(r"text-\[(?:8|9|10)px\]")
        for p in [ROOT / "static" / "index.html", *sorted((ROOT / "static" / "js").glob("*.js"))]:
            hits = pat.findall(p.read_text(encoding="utf-8"))
            self.assertEqual(hits, [], f"Sub-11px classes remain in {p.name}: {hits}")

    def test_composite_ref_no_unique_index_allows_jcb_fee(self):
        from app.database import _ensure_trans_ref_no_unique_index

        conn = sqlite3.connect(":memory:")
        try:
            conn.execute(
                """
                CREATE TABLE transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT, type TEXT, amount REAL, ref_no TEXT
                )
                """
            )
            conn.execute(
                "CREATE UNIQUE INDEX idx_trans_ref_no_unique ON transactions(ref_no) WHERE ref_no IS NOT NULL AND ref_no != ''"
            )
            _ensure_trans_ref_no_unique_index(conn)
            conn.execute(
                "INSERT INTO transactions (date, type, amount, ref_no) VALUES (?, ?, ?, ?)",
                ("2026-12-24", "expense", 50000, "FT26358683109049"),
            )
            # Same ref_no, different amount (5,500 VND JCB fee) MUST succeed
            conn.execute(
                "INSERT INTO transactions (date, type, amount, ref_no) VALUES (?, ?, ?, ?)",
                ("2026-12-24", "expense", 5500, "FT26358683109049"),
            )
            # Exact duplicate (ref_no, type, amount) MUST raise IntegrityError
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO transactions (date, type, amount, ref_no) VALUES (?, ?, ?, ?)",
                    ("2026-12-24", "expense", 5500, "FT26358683109049"),
                )
        finally:
            conn.close()

    def test_categorizer_blocks_poisoned_rules_and_type_mismatches(self):
        from app.ai.categorizer import _extract_rule_pattern, categorize_single_transaction, is_poisoned_rule_pattern

        self.assertEqual(_extract_rule_pattern("MBCT NGUYEN TUAN DAT chuyen tien"), "")
        self.assertTrue(is_poisoned_rule_pattern("mbct nguyen"))
        self.assertTrue(is_poisoned_rule_pattern("nguyen tuan"))
        self.assertTrue(is_poisoned_rule_pattern("retailjcb 523480"))
        # Contract from test_ai_groups1_3_upgrades.py
        self.assertEqual(_extract_rule_pattern("HIGHLANDS COFFEE TRAN DAI NGHIA"), "highlands coffee")

        # Income must NOT receive expense-only rule category
        cat_inc, _ = categorize_single_transaction(
            {"type": "income", "description": "ACME CORP PAYROLL", "raw_description": ""},
            {"acme corp": "Food"},
            category_rules=[("acme corp", "Beverage")],
        )
        self.assertNotIn(cat_inc, ("Food", "Beverage"))

        # Expense must NOT receive income-only rule category
        cat_exp, _ = categorize_single_transaction(
            {"type": "expense", "description": "ACME STORE", "raw_description": ""},
            {"acme store": "Salary & Income"},
            category_rules=[("acme store", "Refund / Excluded")],
        )
        self.assertNotIn(cat_exp, ("Salary & Income", "Refund / Excluded"))

    def test_bounded_state_helpers(self):
        from app.core.bounded_state import bounded_append_list, bounded_set, prune_bounded_dict

        d = {}
        bounded_set(d, "a", (10.0, "old"), max_items=3, ttl_sec=50, ts_getter=lambda v: v[0], now=100.0)
        bounded_set(d, "b", (90.0, "fresh1"), max_items=3, ttl_sec=50, ts_getter=lambda v: v[0], now=100.0)
        bounded_set(d, "c", (95.0, "fresh2"), max_items=3, ttl_sec=50, ts_getter=lambda v: v[0], now=100.0)
        self.assertNotIn("a", d)
        bounded_set(d, "d", (99.0, "fresh3"), max_items=2, ttl_sec=50, ts_getter=lambda v: v[0], now=100.0)
        self.assertEqual(list(d.keys()), ["c", "d"])
        removed = prune_bounded_dict(d, max_items=1)
        self.assertEqual(removed, 1)
        self.assertEqual(list(d.keys()), ["d"])

        hist = {}
        for i in range(5):
            bounded_append_list(hist, "chat1", i, max_keys=2, max_len=3)
        self.assertEqual(hist["chat1"], [2, 3, 4])

    def test_self_transfer_and_debt_audit_detection(self):
        import datetime
        from app.core.data_audit import (
            VN_TZ,
            detect_debt_repayment_matches,
            detect_self_transfer_candidates,
            run_daily_data_integrity_audit,
        )

        today = datetime.datetime.now(VN_TZ).date().isoformat()
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            conn.executescript(
                """
                CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE transactions (
                    id INTEGER PRIMARY KEY, date TEXT, type TEXT, amount REAL,
                    category TEXT, description TEXT, raw_description TEXT, ref_no TEXT
                );
                CREATE TABLE debts (
                    id INTEGER PRIMARY KEY, person TEXT, amount REAL,
                    direction TEXT, status TEXT, note TEXT, created_at TEXT
                );
                CREATE TABLE health_metrics (
                    date TEXT PRIMARY KEY, sleep_minutes INTEGER, bed_time TEXT, wake_time TEXT
                );
                CREATE TABLE location_points (id INTEGER PRIMARY KEY, tst INTEGER);
                CREATE TABLE category_rules (id INTEGER PRIMARY KEY, pattern TEXT, category TEXT);
                """
            )
            conn.execute(
                "INSERT INTO transactions (id, date, type, amount, category, description, raw_description, ref_no) VALUES (1, ?, 'income', 500000, 'Other', 'MBCT NGUYEN TUAN DAT chuyen tien', '', 'FT1')",
                (today,),
            )
            conn.execute(
                "INSERT INTO transactions (id, date, type, amount, category, description, raw_description, ref_no) VALUES (2, ?, 'income', 70000, 'Other', 'BACH TIEN DAT thanh toan', '', 'FT2')",
                (today,),
            )
            conn.execute(
                "INSERT INTO debts (id, person, amount, direction, status, note, created_at) VALUES (8, 'Tiến Đạt', 70000, 'owed_to_me', 'open', '', ?)",
                (today,),
            )
            conn.execute(
                "INSERT INTO health_metrics (date, sleep_minutes, bed_time, wake_time) VALUES (?, 61, '01:00', '02:01')",
                (today,),
            )
            conn.execute("INSERT INTO category_rules (id, pattern, category) VALUES (9, 'nguyen tuan', 'Food')")

            st = detect_self_transfer_candidates(conn, days=7)
            self.assertEqual([x["tx_id"] for x in st], [1])
            dm = detect_debt_repayment_matches(conn, days=7)
            self.assertEqual([(x["debt_id"], x["tx_id"]) for x in dm], [(8, 2)])

            report = run_daily_data_integrity_audit(conn)
            self.assertEqual(set(report["checks"].keys()), {
                "type_category_mismatches",
                "debt_repayment_matches",
                "self_transfer_candidates",
                "missing_jcb_fees",
                "short_sleep_fragments",
                "stale_sensors",
                "poisoned_category_rules",
                "health_anomalies",
            })
            self.assertGreaterEqual(report["total_issues"], 4)
        finally:
            conn.close()

    def test_no_direct_sync_db_calls_in_async_functions(self):
        hits = []
        for path in sorted((ROOT / "app").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
            for child in ast.walk(tree):
                if not isinstance(child, ast.AsyncFunctionDef):
                    continue
                stack = list(child.body)
                while stack:
                    n = stack.pop()
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        continue
                    if isinstance(n, ast.Call):
                        fn = n.func
                        if (isinstance(fn, ast.Name) and fn.id == "get_db_connection") or (
                            isinstance(fn, ast.Attribute) and fn.attr == "get_db_connection"
                        ):
                            hits.append(f"{path.name}:{n.lineno}:{child.name}")
                    stack.extend(ast.iter_child_nodes(n))
        self.assertEqual(hits, [], f"Direct sync DB calls in async def: {hits}")

    def test_csp_csrf_pin_bound_and_english_inspect(self):
        import app.main as main_mod
        import app.routers.english as eng_mod

        for dead in ("cdn.jsdelivr.net", "unpkg.com", "cdnjs.cloudflare.com", "cdn.tailwindcss.com", "fonts.googleapis.com", "fonts.gstatic.com"):
            self.assertNotIn(dead, main_mod._CSP_HEADER)
        self.assertLessEqual(main_mod._MAX_PIN_TRACKED_IPS, 512)
        eng_src = inspect.getsource(eng_mod)
        self.assertNotIn("asyncio.iscoroutinefunction", eng_src)
        self.assertIn("inspect.iscoroutinefunction", eng_src)

        client = TestClient(main_mod.app)
        with patch.object(main_mod, "_get_configured_pin", return_value=("1234", "env")), \
             patch.object(main_mod, "_is_cookie_valid", return_value=True):
            res = client.post(
                "/api/todos",
                json={"title": "csrf test"},
                headers={"Origin": "https://evil.example"},
                cookies={main_mod.PIN_COOKIE_NAME: "fake-valid"},
            )
            self.assertEqual(res.status_code, 403)

    def test_data_integrity_endpoint_and_bounded_export(self):
        import app.main as main_mod

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            from app.database import init_db
            with patch.dict(os.environ, {"TURSO_DATABASE_URL": "", "TURSO_AUTH_TOKEN": ""}):
                with patch("app.database.DB_PATH", db_path), \
                     patch("app.database.get_db_connection", side_effect=lambda: _open_row_conn(db_path)), \
                     patch("app.main.get_db_connection", side_effect=lambda: _open_row_conn(db_path)), \
                     patch("app.routers.system_health.get_db_connection", side_effect=lambda: _open_row_conn(db_path)):
                    init_db()
                    c = _open_row_conn(db_path)
                    for i in range(5):
                        c.execute(
                            "INSERT INTO location_points (lat, lon, tst, date, time) VALUES (21.0, 105.8, ?, '2026-12-26', '12:00:00')",
                            (1766700000 + i,),
                        )
                    c.commit()
                    c.close()

                    exported = main_mod.export_sync_data(location_days=7, max_location_rows=2)
                    self.assertEqual(len(exported["location_points"]), 2)

                    client = TestClient(main_mod.app)
                    with patch.object(main_mod, "_get_configured_pin", return_value=("", "none")):
                        res = client.get("/api/system/data-integrity")
                    self.assertEqual(res.status_code, 200)
                    body = res.json()
                    self.assertIn("checks", body)
                    self.assertIn("total_issues", body)
            conn.close()
        finally:
            try:
                os.unlink(db_path)
            except OSError:
                pass


def _open_row_conn(path: str):
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    return c


if __name__ == "__main__":
    unittest.main()
