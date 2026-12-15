import os
import sys
import unittest
from fastapi.testclient import TestClient

os.environ.setdefault("SKIP_INITIAL_SEED", "1")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.main import app, _is_cookie_valid, _make_pin_token
from app.database import get_db_connection, init_db
from app.ai.llm_client import _parse_json_lenient
from app.ai.telegram_bot import _has_commute_intent, _has_health_intent, _has_finance_intent
from app.routers.backup import encrypt_payload, decrypt_payload


class TestP1P2Regressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.client = TestClient(app)

    def test_transactions_covering_indexes_exist(self):
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='transactions'"
            ).fetchall()
            idx_names = {r[0] for r in rows}
            self.assertIn("idx_trans_month_date_id", idx_names)
            self.assertIn("idx_trans_date_id", idx_names)
        finally:
            conn.close()

    def test_validation_rejects_bad_month_and_todo_enum(self):
        r_excel = self.client.get("/api/export/excel?month=not-a-month")
        self.assertEqual(r_excel.status_code, 400)

        r_fc = self.client.get("/api/budgets/forecast?month=2026-99")
        self.assertEqual(r_fc.status_code, 400)

        r_todo = self.client.put("/api/todos/999999", json={"priority": "bogus"})
        self.assertEqual(r_todo.status_code, 400)

    def test_parse_json_lenient_strict_false_and_trailing_text(self):
        raw = 'Here is the result:\n{"reply": "Line 1\nLine 2", "actions": []}\nThanks!'
        parsed = _parse_json_lenient(raw)
        self.assertEqual(parsed["reply"], "Line 1\nLine 2")
        self.assertEqual(parsed["actions"], [])

    def test_intent_word_boundaries_no_false_positives(self):
        self.assertFalse(_has_commute_intent("xuat file excel"))
        self.assertFalse(_has_health_intent("three items"))
        self.assertTrue(_has_finance_intent("hom nay chi tieu bao nhieu"))

    def test_cookie_v2_only_rejects_v1(self):
        import hashlib, hmac
        pin = "123456"
        v1 = hmac.new(pin.encode("utf-8"), b"lifehub-pin-v1", hashlib.sha256).hexdigest()
        self.assertFalse(_is_cookie_valid(v1, pin))
        v2 = _make_pin_token(pin)
        self.assertTrue(_is_cookie_valid(v2, pin))

    def test_backup_aes_gcm_roundtrip(self):
        secret = "test-strong-secret-key"
        data = b'{"hello": "world"}'
        blob = encrypt_payload(data, secret)
        self.assertTrue(blob.startswith(b"LHENC2") or blob.startswith(b"LHENC1"))
        self.assertEqual(decrypt_payload(blob, secret), data)


if __name__ == "__main__":
    unittest.main()
