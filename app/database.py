from __future__ import annotations

import base64
import collections
import json
import logging
import os
import sqlite3
import threading
import time
import zlib
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("life_hub.database")


CURRENT_SCHEMA_VERSION = "2027-01-01-v14"


def compress_json_blob(obj: Any) -> str:
    """Serialize JSON and compress with zlib + base64 (`zlib:` prefix) for compact storage."""
    if obj is None:
        return ""
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    compressed = zlib.compress(raw, level=6)
    encoded = base64.b64encode(compressed).decode("ascii")
    return f"zlib:{encoded}"


MAX_DECOMPRESS_BYTES = 16 * 1024 * 1024


def decompress_json_blob(raw: Optional[str]) -> Any:
    """Decompress a `zlib:` base64 JSON blob with bounded output size, falling back cleanly to plain JSON."""
    if raw is None:
        return None
    text = raw.strip() if isinstance(raw, str) else str(raw)
    if not text:
        return None
    if text.startswith("zlib:"):
        payload = base64.b64decode(text[5:].encode("ascii"))
        decomp = zlib.decompressobj()
        out = decomp.decompress(payload, MAX_DECOMPRESS_BYTES)
        if decomp.unconsumed_tail:
            raise ValueError(f"Compressed JSON blob exceeds {MAX_DECOMPRESS_BYTES} byte safety limit")
        out += decomp.flush()
        if len(out) > MAX_DECOMPRESS_BYTES:
            raise ValueError(f"Compressed JSON blob exceeds {MAX_DECOMPRESS_BYTES} byte safety limit")
        return json.loads(out.decode("utf-8"))
    return json.loads(text)

_TTL_CACHE_MAXSIZE = 256
_TTL_CACHE: "collections.OrderedDict[str, Tuple[float, Any]]" = collections.OrderedDict()
_TTL_LOCK = threading.Lock()


def cache_get(key: str) -> Any:
    now = time.monotonic()
    with _TTL_LOCK:
        entry = _TTL_CACHE.get(key)
        if not entry:
            return None
        exp, val = entry
        if now > exp:
            _TTL_CACHE.pop(key, None)
            return None
        _TTL_CACHE.move_to_end(key)
        return val


def cache_set(key: str, val: Any, ttl_sec: float = 10.0) -> None:
    exp = time.monotonic() + ttl_sec
    with _TTL_LOCK:
        if key in _TTL_CACHE:
            _TTL_CACHE.move_to_end(key)
        _TTL_CACHE[key] = (exp, val)
        while len(_TTL_CACHE) > _TTL_CACHE_MAXSIZE:
            _TTL_CACHE.popitem(last=False)


def cache_invalidate(prefix: str = "") -> None:
    with _TTL_LOCK:
        if not prefix:
            _TTL_CACHE.clear()
        else:
            for k in [k for k in _TTL_CACHE if k.startswith(prefix)]:
                _TTL_CACHE.pop(k, None)


def _load_env_fallback():
    env_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    if os.path.exists(env_file):
        try:
            with open(env_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip('"').strip("'")
                        if k and k not in os.environ:
                            os.environ[k] = v
        except Exception as _exc:
            logger.debug("Ignored error in app/database.py: %s", _exc)


_load_env_fallback()


def is_turso_enabled() -> bool:
    return bool(
        os.environ.get("TURSO_DATABASE_URL", "").strip()
        and os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    )


def get_db_status() -> Dict[str, str]:
    if is_turso_enabled():
        raw_url = os.environ.get("TURSO_DATABASE_URL", "").strip()
        host = raw_url.replace("libsql://", "").replace("https://", "").split("/")[0]
        return {"backend": "turso", "turso_host": host}
    return {"backend": "sqlite", "turso_host": ""}

DB_PATH = os.environ.get("DB_PATH")
if not DB_PATH:
    DATA_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    DB_PATH = os.path.join(DATA_DIR, "expense_data.db")
else:
    # Ensure parent dir exists for custom DB_PATH (e.g. /data/expense_data.db in Docker/Cloud Run)
    try:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

FINANCE_CATEGORY_VN_TO_EN = {
    "Ăn uống": "Food",
    "Food & Dining": "Food",
    "Mua sắm": "Shopping",
    "Di chuyển": "Transport",
    "Hóa đơn & Tiện ích": "Bills & Utilities",
    "Nhà ở & Sinh hoạt": "Other",
    "Housing": "Other",
    "Sức khỏe & Y tế": "Health",
    "Health & Medical": "Health",
    "Giáo dục & Học tập": "Other",
    "Education": "Other",
    "Giải trí & Du lịch": "Entertainment",
    "Gia đình & Cá nhân": "Other",
    "Family & Personal": "Other",
    "Đầu tư & Tiết kiệm": "Invest & Savings",
    "Chưa phân loại": "Other",
    "Uncategorized": "Other",
    "Khác": "Other",
    "Lương & Thu nhập": "Salary & Income",
    "Thưởng & Hoa hồng": "Salary & Income",
    "Bonus & Commission": "Salary & Income",
    "Thu nhập khác": "Other",
    "Other Income": "Other",
    "Chuyển khoản nội bộ": "Other",
    "Internal Transfer": "Other",
}

DEFAULT_CATEGORIES = [
    # Expense categories (9) — Reference Video Distinct Muted-Pastel / Rich Hues
    {"name": "Entertainment", "type": "expense", "color": "#6D5BA3", "icon": "film"},
    {"name": "Shopping", "type": "expense", "color": "#C25E3A", "icon": "shopping-bag"},
    {"name": "Food", "type": "expense", "color": "#B07D35", "icon": "utensils"},
    {"name": "Beverage", "type": "expense", "color": "#9B536D", "icon": "coffee"},
    {"name": "Transport", "type": "expense", "color": "#2E7A80", "icon": "car"},
    {"name": "Invest & Savings", "type": "expense", "color": "#5C7346", "icon": "trending-up"},
    {"name": "Bills & Utilities", "type": "expense", "color": "#3B6B9B", "icon": "zap"},
    {"name": "Health", "type": "expense", "color": "#526F5D", "icon": "heart-pulse"},
    {"name": "Robotics", "type": "expense", "color": "#1E4E68", "icon": "cpu"},
    # Income categories (3)
    {"name": "Salary & Income", "type": "income", "color": "#2D6A4F", "icon": "wallet"},
    {"name": "Other", "type": "income", "color": "#6E726E", "icon": "circle-ellipsis"},
    {"name": "Refund / Excluded", "type": "income", "color": "#9CA39E", "icon": "rotate-ccw"},
]


def migrate_categories_to_english(conn):
    """Remap legacy/removed finance categories and enforce the exact 12 active categories."""
    cursor = conn.cursor()
    legacy_names = list(FINANCE_CATEGORY_VN_TO_EN.keys())
    legacy_placeholders = ",".join("?" for _ in legacy_names)

    cursor.execute(f"SELECT DISTINCT category FROM transactions WHERE category IN ({legacy_placeholders})", legacy_names)
    tx_legacy = {r[0] for r in cursor.fetchall()}
    cursor.execute(f"SELECT DISTINCT category FROM user_rules WHERE category IN ({legacy_placeholders})", legacy_names)
    rule_legacy = {r[0] for r in cursor.fetchall()}

    batch_stmts = []
    for old_name in tx_legacy:
        batch_stmts.append(("UPDATE transactions SET category = ? WHERE category = ?", (FINANCE_CATEGORY_VN_TO_EN[old_name], old_name)))
    for old_name in rule_legacy:
        batch_stmts.append(("UPDATE user_rules SET category = ? WHERE category = ?", (FINANCE_CATEGORY_VN_TO_EN[old_name], old_name)))

    allowed_names = [cat["name"] for cat in DEFAULT_CATEGORIES]
    placeholders = ",".join("?" for _ in allowed_names)
    batch_stmts.append((f"DELETE FROM categories WHERE name NOT IN ({placeholders})", tuple(allowed_names)))

    for cat in DEFAULT_CATEGORIES:
        batch_stmts.append((
            """
            INSERT INTO categories (name, type, color, icon)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                type = excluded.type,
                color = excluded.color,
                icon = excluded.icon
            """,
            (cat["name"], cat["type"], cat["color"], cat["icon"]),
        ))
    batch_stmts.append(("UPDATE transactions SET type = 'income' WHERE category = 'Refund / Excluded' AND type = 'transfer'", ()))

    if hasattr(conn, "execute_batch"):
        conn.execute_batch(batch_stmts)
    else:
        for sql, params in batch_stmts:
            cursor.execute(sql, params)


def ensure_opening_balance(conn):
    """Idempotently ensure the +210 VND opening balance adjustment exists (unless explicitly deleted)."""
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM transactions WHERE ref_no = 'OPENING_BALANCE_20261204'")
    if cursor.fetchone():
        return
    cursor.execute(
        "SELECT 1 FROM deleted_records WHERE table_name = 'transactions' "
        "AND (record_uid LIKE '%OPENING_BALANCE_20261204%' "
        "OR record_uid = '2026-12-04||210.0||income||Opening Balance Adjustment')"
    )
    if cursor.fetchone():
        return
    cursor.execute("""
        INSERT INTO transactions (
            date, month, week, type, amount, category, description, raw_description,
            ref_no, balance, ai_confidence, is_manual_category, created_at, updated_at
        ) VALUES (
            '2026-12-04', '2026-12', '2026-W49', 'income', 210.0, 'Other',
            'Opening Balance Adjustment', 'Opening Balance Adjustment (+210 VND)',
            'OPENING_BALANCE_20261204', 210.0, 1.0, 1, '2026-12-04 00:00:00', '2026-12-04 00:00:00'
        )
    """)


INITIAL_SUBSCRIPTIONS = [
    ("Spotify Premium Student", 33000.0, "monthly", "2026-12-03", "2027-01-03", "Entertainment", "active", "Student plan"),
    ("iCloud+ 200 GB", 89000.0, "monthly", "2026-11-26", "2026-12-26", "Bills & Utilities", "active", "Apple iCloud+"),
    ("Google AI Pro (Acc 1 - 3rd)", 135556.0, "monthly", "2026-12-03", "2027-01-03", "Bills & Utilities", "active", "Renews on the 3rd monthly"),
    ("Google AI Pro (Acc 2 - 24th)", 135556.0, "monthly", "2026-11-24", "2026-12-24", "Bills & Utilities", "active", "Renews on the 24th monthly"),
    ("ElevenLabs Starter", 175000.0, "monthly", "2026-11-09", "2026-12-09", "Bills & Utilities", "active", "$6.60/month incl. tax"),
    ("Domain surgust.io.vn (iNET)", 71600.0, "yearly", "2026-12-04", "2027-12-04", "Bills & Utilities", "active", "Order #2338829"),
    ("Viettel 3MXH100 (90 days)", 300000.0, "quarterly", "2026-10-11", "2027-01-09", "Bills & Utilities", "active", "90GB (1GB/day) + Free TikTok/YT/Meta • HUY -> 191"),
]

DEFAULT_BUDGETS = {
    "Entertainment": 500000.0,
    "Shopping": 500000.0,
    "Food": 3000000.0,
    "Beverage": 1000000.0,
    "Transport": 500000.0,
    "Invest & Savings": 500000.0,
    "Bills & Utilities": 700000.0,
    "Health": 5000000.0,
    "Robotics": 500000.0,
}


def ensure_default_budgets(conn):
    """Idempotently seed default monthly budgets without overwriting user-edited limits."""
    stmts = [
        (
            "INSERT OR IGNORE INTO category_budgets (category, monthly_limit, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
            (cat, limit),
        )
        for cat, limit in DEFAULT_BUDGETS.items()
    ]
    if hasattr(conn, "execute_batch"):
        conn.execute_batch(stmts)
    else:
        cursor = conn.cursor()
        for sql, params in stmts:
            cursor.execute(sql, params)


def ensure_initial_subscriptions(conn):
    """Idempotently ensure the user's confirmed subscriptions exist (respecting edits and deletions)."""
    cursor = conn.cursor()
    if hasattr(conn, "execute_batch_results"):
        res_pair = conn.execute_batch_results([
            ("SELECT name FROM subscriptions", ()),
            ("SELECT record_uid FROM deleted_records WHERE table_name = 'subscriptions'", ()),
        ])
        existing_names = {str(r[0]) for r in res_pair[0] if r and r[0]}
        deleted_uids = [str(r[0]) for r in res_pair[1] if r and r[0]]
    else:
        cursor.execute("SELECT name FROM subscriptions")
        existing_names = {str(r[0]) for r in cursor.fetchall() if r and r[0]}
        cursor.execute("SELECT record_uid FROM deleted_records WHERE table_name = 'subscriptions'")
        deleted_uids = [str(r[0]) for r in cursor.fetchall() if r and r[0]]

    insert_stmts = []
    for name, amount, cycle, start_d, end_d, cat, status, notes in INITIAL_SUBSCRIPTIONS:
        if name in existing_names:
            continue
        prefix = f"{name}||"
        if any(uid.startswith(prefix) for uid in deleted_uids):
            continue
        insert_stmts.append((
            """
            INSERT INTO subscriptions (name, amount, billing_cycle, start_date, end_date, category, status, notes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (name, amount, cycle, start_d, end_d, cat, status, notes),
        ))

    if not insert_stmts:
        return
    if hasattr(conn, "execute_batch"):
        conn.execute_batch(insert_stmts)
    else:
        for sql, params in insert_stmts:
            cursor.execute(sql, params)

def get_db_connection():
    if is_turso_enabled():
        from app.turso_client import TursoConnection
        return TursoConnection(
            os.environ.get("TURSO_DATABASE_URL", "").strip(),
            os.environ.get("TURSO_AUTH_TOKEN", "").strip(),
        )
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -8000")
    return conn

def _migrate_transfer_type(conn):
    """Safely upgrade existing transactions and categories tables to support type='transfer'."""
    cursor = conn.cursor()
    needs_tx = False
    needs_cat = False

    cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='transactions'")
    row_tx = cursor.fetchone()
    if row_tx and row_tx[0] and "'transfer'" not in row_tx[0]:
        needs_tx = True

    cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='categories'")
    row_cat = cursor.fetchone()
    if row_cat and row_cat[0] and "'transfer'" not in row_cat[0]:
        needs_cat = True

    if not needs_tx and not needs_cat:
        return

    stmts: List[Tuple[str, Tuple[Any, ...]]] = []
    if needs_tx:
        # Ensure optional columns exist before explicit column copy so note/receipt_url are never lost
        existing_tx_cols = set()
        try:
            existing_tx_cols = {str(r[1]) for r in cursor.execute("PRAGMA table_info(transactions)").fetchall()}
        except Exception:
            pass
        for col_name, col_ddl in (
            ("updated_at", "DATETIME"),
            ("note", "TEXT DEFAULT ''"),
            ("receipt_url", "TEXT DEFAULT ''"),
        ):
            if col_name not in existing_tx_cols:
                try:
                    cursor.execute(f"ALTER TABLE transactions ADD COLUMN {col_name} {col_ddl}")
                except Exception as _exc:
                    logger.debug("Ignored error in app/database.py: %s", _exc)
        stmts.extend([
            ("""
            CREATE TABLE transactions_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                statement_id INTEGER REFERENCES statements(id) ON DELETE CASCADE,
                date TEXT NOT NULL,
                month TEXT NOT NULL,
                week TEXT NOT NULL,
                type TEXT NOT NULL CHECK (type IN ('expense', 'income', 'transfer')),
                amount REAL NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL,
                raw_description TEXT,
                note TEXT DEFAULT '',
                receipt_url TEXT DEFAULT '',
                ref_no TEXT,
                balance REAL,
                ai_confidence REAL DEFAULT 0.8,
                is_manual_category INTEGER DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """, ()),
            ("""
            INSERT INTO transactions_new (
                id, statement_id, date, month, week, type, amount, category,
                description, raw_description, note, receipt_url, ref_no, balance, ai_confidence,
                is_manual_category, created_at, updated_at
            )
            SELECT
                id, statement_id, date, month, week, type, amount, category,
                description, raw_description, COALESCE(note, ''), COALESCE(receipt_url, ''),
                ref_no, balance, ai_confidence,
                is_manual_category, created_at, COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
            FROM transactions
            """, ()),
            ("DROP TABLE transactions", ()),
            ("ALTER TABLE transactions_new RENAME TO transactions", ()),
            ("CREATE INDEX IF NOT EXISTS idx_trans_month ON transactions(month)", ()),
            ("CREATE INDEX IF NOT EXISTS idx_trans_date ON transactions(date)", ()),
            ("CREATE INDEX IF NOT EXISTS idx_trans_category ON transactions(category)", ()),
            ("CREATE INDEX IF NOT EXISTS idx_trans_type ON transactions(type)", ()),
            ("CREATE INDEX IF NOT EXISTS idx_trans_manual_conf ON transactions(is_manual_category, ai_confidence)", ()),
            ("CREATE INDEX IF NOT EXISTS idx_trans_month_type ON transactions(month, type)", ()),
            ("CREATE INDEX IF NOT EXISTS idx_trans_month_date_id ON transactions(month, date DESC, created_at DESC, id DESC)", ()),
            ("CREATE INDEX IF NOT EXISTS idx_trans_date_id ON transactions(date DESC, created_at DESC, id DESC)", ()),
        ])

    if needs_cat:
        stmts.extend([
            ("""
            CREATE TABLE categories_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                type TEXT NOT NULL CHECK (type IN ('expense', 'income', 'transfer')),
                color TEXT DEFAULT '#3E5247',
                icon TEXT DEFAULT 'tag'
            )
            """, ()),
            ("""
            INSERT INTO categories_new (id, name, type, color, icon)
            SELECT id, name, type, color, icon FROM categories
            """, ()),
            ("DROP TABLE categories", ()),
            ("ALTER TABLE categories_new RENAME TO categories", ()),
        ])

    cursor.execute("PRAGMA foreign_keys = OFF")
    try:
        if hasattr(conn, "execute_transaction"):
            conn.execute_transaction(stmts)
        else:
            for sql, params in stmts:
                cursor.execute(sql, params)
            conn.commit()
    finally:
        cursor.execute("PRAGMA foreign_keys = ON")


def _ensure_trans_ref_no_unique_index(conn):
    """Create composite partial unique index on transactions(ref_no, type, amount) so card fees sharing ref_no insert cleanly."""
    cursor = conn.cursor()
    try:
        cursor.execute("DROP INDEX IF EXISTS idx_trans_ref_no_unique")
    except Exception as _exc:
        logger.debug("DROP INDEX idx_trans_ref_no_unique failed: %s", _exc)

    idx_sql = (
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_trans_ref_type_amount_unique "
        "ON transactions(ref_no, type, amount) WHERE ref_no IS NOT NULL AND ref_no != ''"
    )
    try:
        cursor.execute(idx_sql)
        return
    except Exception as _exc:
        logger.debug("Initial composite ref_no unique index creation failed: %s", _exc)

    # Safely resolve any exact duplicate (ref_no, date, amount, type) rows, keeping lowest id
    try:
        cursor.execute("""
            DELETE FROM transactions
            WHERE ref_no IS NOT NULL AND ref_no != ''
              AND id NOT IN (
                  SELECT MIN(id) FROM transactions
                  WHERE ref_no IS NOT NULL AND ref_no != ''
                  GROUP BY ref_no, date, amount, type
              )
        """)
    except Exception as _exc:
        logger.warning("Deduplicating exact duplicate ref_no rows failed: %s", _exc)

    # If any remaining rows still collide on (ref_no, type, amount), suffix later rows so no row is lost
    try:
        cursor.execute("""
            SELECT id, ref_no, type, amount FROM transactions
            WHERE ref_no IS NOT NULL AND ref_no != ''
              AND (ref_no, type, amount) IN (
                  SELECT ref_no, type, amount FROM transactions
                  WHERE ref_no IS NOT NULL AND ref_no != ''
                  GROUP BY ref_no, type, amount HAVING COUNT(*) > 1
              )
            ORDER BY ref_no ASC, id ASC
        """)
        rows = cursor.fetchall()
        seen_keys = set()
        for r in rows:
            rid = r[0]
            key = (r[1], r[2], r[3])
            if key in seen_keys:
                cursor.execute(
                    "UPDATE transactions SET ref_no = ? WHERE id = ?",
                    (f"{r[1]}_dup_{rid}", rid),
                )
            else:
                seen_keys.add(key)
        cursor.execute(idx_sql)
    except Exception as _exc:
        logger.warning("Final composite ref_no unique index creation failed: %s", _exc)


def _ensure_fts5_tables(conn) -> None:
    """Best-effort FTS5 virtual tables & sync triggers for notes and journal_entries."""
    cursor = conn.cursor()
    try:
        existing_fts = {
            str(r[0])
            for r in cursor.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('notes_fts', 'journal_fts')"
            ).fetchall()
        }
    except Exception:
        existing_fts = set()

    fts_stmts: List[Tuple[str, Tuple[Any, ...]]] = [
        ("CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(title, content, category, content='notes', content_rowid='id')", ()),
        (
            """
            CREATE TRIGGER IF NOT EXISTS notes_fts_ai AFTER INSERT ON notes BEGIN
                INSERT INTO notes_fts(rowid, title, content, category) VALUES (new.id, new.title, new.content, new.category);
            END
            """,
            (),
        ),
        (
            """
            CREATE TRIGGER IF NOT EXISTS notes_fts_ad AFTER DELETE ON notes BEGIN
                INSERT INTO notes_fts(notes_fts, rowid, title, content, category) VALUES ('delete', old.id, old.title, old.content, old.category);
            END
            """,
            (),
        ),
        (
            """
            CREATE TRIGGER IF NOT EXISTS notes_fts_au AFTER UPDATE ON notes BEGIN
                INSERT INTO notes_fts(notes_fts, rowid, title, content, category) VALUES ('delete', old.id, old.title, old.content, old.category);
                INSERT INTO notes_fts(rowid, title, content, category) VALUES (new.id, new.title, new.content, new.category);
            END
            """,
            (),
        ),
        ("CREATE VIRTUAL TABLE IF NOT EXISTS journal_fts USING fts5(date, title, content, gratitude, improvement, content='journal_entries', content_rowid='id')", ()),
        (
            """
            CREATE TRIGGER IF NOT EXISTS journal_fts_ai AFTER INSERT ON journal_entries BEGIN
                INSERT INTO journal_fts(rowid, date, title, content, gratitude, improvement) VALUES (new.id, new.date, new.title, new.content, new.gratitude, new.improvement);
            END
            """,
            (),
        ),
        (
            """
            CREATE TRIGGER IF NOT EXISTS journal_fts_ad AFTER DELETE ON journal_entries BEGIN
                INSERT INTO journal_fts(journal_fts, rowid, date, title, content, gratitude, improvement) VALUES ('delete', old.id, old.date, old.title, old.content, old.gratitude, old.improvement);
            END
            """,
            (),
        ),
        (
            """
            CREATE TRIGGER IF NOT EXISTS journal_fts_au AFTER UPDATE ON journal_entries BEGIN
                INSERT INTO journal_fts(journal_fts, rowid, date, title, content, gratitude, improvement) VALUES ('delete', old.id, old.date, old.title, old.content, old.gratitude, old.improvement);
                INSERT INTO journal_fts(rowid, date, title, content, gratitude, improvement) VALUES (new.id, new.date, new.title, new.content, new.gratitude, new.improvement);
            END
            """,
            (),
        ),
    ]
    if "notes_fts" not in existing_fts:
        fts_stmts.append(("INSERT INTO notes_fts(notes_fts) VALUES('rebuild')", ()))
    if "journal_fts" not in existing_fts:
        fts_stmts.append(("INSERT INTO journal_fts(journal_fts) VALUES('rebuild')", ()))

    try:
        if hasattr(conn, "execute_batch"):
            conn.execute_batch(fts_stmts)
        else:
            for sql, params in fts_stmts:
                cursor.execute(sql, params)
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)


def init_db():
    conn = get_db_connection()
    try:
        _init_db_inner(conn)
    finally:
        conn.close()


def _init_db_inner(conn):
    cursor = conn.cursor()

    try:
        row = cursor.execute(
            "SELECT value FROM settings WHERE key = 'schema_version'"
        ).fetchone()
        if row and str(row[0] or "").strip() == CURRENT_SCHEMA_VERSION:
            return
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    if isinstance(conn, sqlite3.Connection):
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except Exception as _exc:
            logger.debug("Ignored error in app/database.py: %s", _exc)

    schema_stmts = [
        ("""
        CREATE TABLE IF NOT EXISTS statements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT NOT NULL,
            bank_name TEXT DEFAULT 'Ngân hàng',
            statement_month TEXT NOT NULL,
            uploaded_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            total_in REAL DEFAULT 0,
            total_out REAL DEFAULT 0,
            transaction_count INTEGER DEFAULT 0
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            statement_id INTEGER REFERENCES statements(id) ON DELETE CASCADE,
            date TEXT NOT NULL,
            month TEXT NOT NULL,
            week TEXT NOT NULL,
            type TEXT NOT NULL CHECK (type IN ('expense', 'income', 'transfer')),
            amount REAL NOT NULL,
            category TEXT NOT NULL,
            description TEXT NOT NULL,
            raw_description TEXT,
            note TEXT DEFAULT '',
            receipt_url TEXT DEFAULT '',
            ref_no TEXT,
            balance REAL,
            ai_confidence REAL DEFAULT 0.8,
            is_manual_category INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            type TEXT NOT NULL CHECK (type IN ('expense', 'income', 'transfer')),
            color TEXT DEFAULT '#3E5247',
            icon TEXT DEFAULT 'tag'
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS user_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pattern TEXT UNIQUE NOT NULL,
            category TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_trans_month ON transactions(month)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_trans_date ON transactions(date)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_trans_category ON transactions(category)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_trans_type ON transactions(type)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_trans_manual_conf ON transactions(is_manual_category, ai_confidence)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_trans_month_type ON transactions(month, type)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_trans_month_date_id ON transactions(month, date DESC, created_at DESC, id DESC)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_trans_date_id ON transactions(date DESC, created_at DESC, id DESC)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS todos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            due_date TEXT NOT NULL,
            priority TEXT DEFAULT 'normal' CHECK (priority IN ('urgent', 'high', 'normal', 'low')),
            status TEXT DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'completed')),
            category TEXT DEFAULT 'Công việc',
            pomodoro_est INTEGER DEFAULT 1,
            pomodoro_done INTEGER DEFAULT 0,
            start_time TEXT DEFAULT '',
            duration_min INTEGER DEFAULT 0,
            calendar_event_id TEXT DEFAULT '',
            completed_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_todos_status_due ON todos(status, due_date)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_todos_priority ON todos(priority)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS habits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            icon TEXT DEFAULT 'sparkles',
            color TEXT DEFAULT '#6F7C6B',
            target_days INTEGER DEFAULT 7,
            streak INTEGER DEFAULT 0,
            best_streak INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS habit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            habit_id INTEGER REFERENCES habits(id) ON DELETE CASCADE,
            date TEXT NOT NULL,
            status INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(habit_id, date)
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_habit_logs_date ON habit_logs(date)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS journal_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT UNIQUE NOT NULL,
            title TEXT DEFAULT '',
            content TEXT DEFAULT '',
            mood TEXT DEFAULT 'good' CHECK (mood IN ('great', 'good', 'neutral', 'tired', 'stressed')),
            gratitude TEXT DEFAULT '',
            improvement TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_journal_date ON journal_entries(date)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            category TEXT DEFAULT 'Ý tưởng',
            is_pinned INTEGER DEFAULT 0,
            color TEXT DEFAULT '#FFF9F6',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_notes_pinned ON notes(is_pinned, updated_at)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS english_sessions (
            id TEXT PRIMARY KEY,
            date TEXT NOT NULL,
            topic TEXT NOT NULL,
            duration TEXT DEFAULT '',
            pronunciation REAL DEFAULT 0,
            vocabulary REAL DEFAULT 0,
            grammar REAL DEFAULT 0,
            fluency REAL DEFAULT 0,
            feedback TEXT DEFAULT '',
            highlights TEXT DEFAULT '',
            improvements TEXT DEFAULT '',
            audio_url TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_eng_sessions_date ON english_sessions(date)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS english_vocab (
            id TEXT PRIMARY KEY,
            word TEXT NOT NULL,
            phonetic TEXT DEFAULT '',
            meaning TEXT DEFAULT '',
            example TEXT DEFAULT '',
            context TEXT DEFAULT '',
            session_id TEXT,
            date_added TEXT NOT NULL,
            status TEXT DEFAULT 'new' CHECK (status IN ('new', 'practicing', 'mastered')),
            sm2_interval INTEGER DEFAULT 1,
            sm2_ease REAL DEFAULT 2.5,
            sm2_reps INTEGER DEFAULT 0,
            sm2_next_review TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_eng_vocab_status ON english_vocab(status)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            amount REAL NOT NULL,
            billing_cycle TEXT NOT NULL DEFAULT 'monthly',
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            category TEXT DEFAULT 'Bills & Utilities',
            status TEXT DEFAULT 'active',
            notes TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS subscription_renewals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subscription_id INTEGER NOT NULL,
            renewed_date TEXT NOT NULL,
            amount REAL NOT NULL,
            tx_id INTEGER,
            note TEXT DEFAULT '',
            source TEXT DEFAULT 'manual',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_sub_renewals_sub ON subscription_renewals(subscription_id, renewed_date DESC)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS category_budgets (
            category TEXT PRIMARY KEY,
            monthly_limit REAL NOT NULL,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS calendar_events (
            id TEXT PRIMARY KEY,
            google_event_id TEXT DEFAULT '',
            date TEXT NOT NULL,
            start_time TEXT DEFAULT '',
            end_time TEXT DEFAULT '',
            all_day INTEGER DEFAULT 0,
            title TEXT NOT NULL,
            location TEXT DEFAULT '',
            description TEXT DEFAULT '',
            end_date TEXT DEFAULT '',
            rrule TEXT DEFAULT '',
            recurrence_until TEXT DEFAULT '',
            exdates TEXT DEFAULT '',
            color TEXT DEFAULT '',
            reminders_json TEXT DEFAULT '',
            attendees_json TEXT DEFAULT '',
            meeting_url TEXT DEFAULT '',
            timezone TEXT DEFAULT 'Asia/Ho_Chi_Minh',
            deleted_at TEXT DEFAULT '',
            series_id TEXT DEFAULT '',
            synced_to_google INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_cal_events_date ON calendar_events(date)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_cal_events_synced ON calendar_events(synced_to_google)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_cal_events_google_id ON calendar_events(google_event_id)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS debts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person TEXT NOT NULL,
            amount REAL NOT NULL,
            direction TEXT NOT NULL DEFAULT 'owed_to_me' CHECK (direction IN ('owed_to_me', 'i_owe')),
            note TEXT DEFAULT '',
            due_date TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'settled')),
            settled_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS deleted_records (
            table_name TEXT NOT NULL,
            record_uid TEXT NOT NULL,
            deleted_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (table_name, record_uid)
        )
        """, ()),
        ("DROP INDEX IF EXISTS idx_del_rec", ()),
        ("""
        CREATE TABLE IF NOT EXISTS hust_profile (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            program_name TEXT DEFAULT 'Kỹ thuật Cơ điện tử 2025 (K70 - Cử nhân)',
            cohort TEXT DEFAULT 'K70',
            current_semester TEXT DEFAULT '20261',
            selected_module TEXT DEFAULT 'MOD1',
            target_cpa REAL DEFAULT 3.20,
            total_required_credits INTEGER DEFAULT 132,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS hust_courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            credits INTEGER DEFAULT 0,
            module_group TEXT NOT NULL,
            module_tags TEXT DEFAULT '',
            recommended_term INTEGER DEFAULT 1,
            is_elective INTEGER DEFAULT 0,
            status TEXT DEFAULT 'planned',
            semester TEXT DEFAULT '',
            qt_score REAL,
            exam_score REAL,
            qt_weight INTEGER DEFAULT 30,
            ck_weight INTEGER DEFAULT 70,
            letter_grade TEXT DEFAULT '',
            grade_point REAL,
            class_code TEXT DEFAULT '',
            schedule_info TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS hust_exams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_code TEXT DEFAULT '',
            course_name TEXT NOT NULL,
            exam_type TEXT DEFAULT 'midterm',
            date TEXT DEFAULT '',
            start_time TEXT DEFAULT '',
            end_time TEXT DEFAULT '',
            location TEXT DEFAULT '',
            topics TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            source TEXT DEFAULT 'telegram',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_hust_exams_date ON hust_exams(date)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS location_points (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tst INTEGER NOT NULL,
            date TEXT NOT NULL,
            time TEXT NOT NULL,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            acc INTEGER DEFAULT 0,
            alt INTEGER DEFAULT 0,
            vel INTEGER DEFAULT 0,
            batt INTEGER DEFAULT -1,
            tid TEXT DEFAULT '',
            device TEXT DEFAULT '',
            trigger TEXT DEFAULT '',
            place_name TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(tst, lat, lon)
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_location_date_tst ON location_points(date, tst)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_location_tst_desc ON location_points(tst DESC)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_location_lat_lon ON location_points(lat, lon)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS saved_places (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            radius_m INTEGER DEFAULT 150,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS daily_activity_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            time TEXT NOT NULL,
            content TEXT NOT NULL,
            source TEXT DEFAULT 'telegram',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_activity_logs_date ON daily_activity_logs(date, time)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS telegram_chat_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id TEXT DEFAULT '',
            user_text TEXT NOT NULL,
            bot_reply TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_tg_hist_chat ON telegram_chat_history(chat_id, id)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS health_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL UNIQUE,
            steps INTEGER DEFAULT 0,
            sleep_minutes INTEGER DEFAULT 0,
            bed_time TEXT DEFAULT '',
            wake_time TEXT DEFAULT '',
            resting_hr INTEGER DEFAULT 0,
            avg_hr INTEGER DEFAULT 0,
            active_calories REAL DEFAULT 0,
            distance_km REAL DEFAULT 0,
            workout_minutes INTEGER DEFAULT 0,
            water_ml INTEGER DEFAULT 0,
            weight_kg REAL DEFAULT 0,
            spo2_avg REAL DEFAULT 0,
            hrv_ms REAL DEFAULT 0,
            stress_avg REAL DEFAULT 0,
            vo2max REAL DEFAULT 0,
            nap_minutes INTEGER DEFAULT 0,
            hr_series TEXT DEFAULT '',
            steps_series TEXT DEFAULT '',
            calories_series TEXT DEFAULT '',
            sleep_stages TEXT DEFAULT '',
            ai_review TEXT DEFAULT '',
            source TEXT DEFAULT 'apple_health',
            raw_json TEXT DEFAULT '',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("DROP INDEX IF EXISTS idx_health_metrics_date", ()),
        ("CREATE INDEX IF NOT EXISTS idx_health_metrics_updated ON health_metrics(updated_at DESC)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS commute_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            direction TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'on_bus',
            board_time TEXT DEFAULT '',
            board_tst INTEGER DEFAULT 0,
            board_lat REAL DEFAULT 0,
            board_lon REAL DEFAULT 0,
            board_place TEXT DEFAULT '',
            alight_time TEXT DEFAULT '',
            alight_tst INTEGER DEFAULT 0,
            alight_lat REAL DEFAULT 0,
            alight_lon REAL DEFAULT 0,
            alight_place TEXT DEFAULT '',
            arrive_time TEXT DEFAULT '',
            arrive_tst INTEGER DEFAULT 0,
            arrive_lat REAL DEFAULT 0,
            arrive_lon REAL DEFAULT 0,
            arrive_place TEXT DEFAULT '',
            bus_duration_min REAL DEFAULT 0,
            bus_distance_km REAL DEFAULT 0,
            bus_avg_speed_kmh REAL DEFAULT 0,
            jam_minutes REAL DEFAULT 0,
            traffic_level TEXT DEFAULT 'unknown',
            traffic_delay_min REAL DEFAULT 0,
            traffic_summary TEXT DEFAULT '',
            walk_duration_min REAL DEFAULT 0,
            walk_distance_m REAL DEFAULT 0,
            walk_avg_speed_kmh REAL DEFAULT 0,
            total_duration_min REAL DEFAULT 0,
            day_of_week INTEGER DEFAULT 0,
            hour_slot TEXT DEFAULT '',
            sample_count INTEGER DEFAULT 0,
            notes TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_commute_sessions_status ON commute_sessions(status, id)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_commute_sessions_dir ON commute_sessions(direction, status)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS commute_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            phase TEXT NOT NULL DEFAULT 'on_bus',
            tst INTEGER NOT NULL,
            time TEXT DEFAULT '',
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            vel_kmh REAL DEFAULT 0,
            acc INTEGER DEFAULT 0,
            dist_to_dest_m REAL DEFAULT 0,
            traffic_level TEXT DEFAULT 'clear',
            traffic_delay_min REAL DEFAULT 0,
            map_eta_min REAL DEFAULT 0,
            road_name TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_commute_samples_session ON commute_samples(session_id, tst)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_commute_samples_traffic_tst ON commute_samples(traffic_level, tst)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS commute_stops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            direction TEXT NOT NULL,
            stop_type TEXT NOT NULL,
            name TEXT DEFAULT '',
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            sample_count INTEGER DEFAULT 1,
            avg_walk_m REAL DEFAULT 0,
            avg_walk_min REAL DEFAULT 0,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(direction, stop_type)
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS pending_actions (
            token TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            chat_id TEXT DEFAULT '',
            payload_json TEXT NOT NULL,
            expires_at REAL NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_pending_actions_expires ON pending_actions(expires_at)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS telegram_reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id TEXT NOT NULL,
            content TEXT NOT NULL,
            remind_at_tst INTEGER NOT NULL,
            remind_time_str TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_tg_reminders_status ON telegram_reminders(status, remind_at_tst)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS health_workouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            strava_id TEXT UNIQUE NOT NULL,
            date TEXT NOT NULL,
            start_time TEXT DEFAULT '',
            sport_type TEXT DEFAULT 'Workout',
            name TEXT DEFAULT '',
            duration_sec INTEGER DEFAULT 0,
            distance_m REAL DEFAULT 0,
            calories REAL DEFAULT 0,
            avg_hr REAL DEFAULT 0,
            max_hr REAL DEFAULT 0,
            source TEXT DEFAULT 'strava',
            raw_json TEXT DEFAULT '{}',
            streams_json TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_health_workouts_date ON health_workouts(date DESC, start_time DESC)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_health_workouts_source_date ON health_workouts(source, date DESC)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS reverse_geocode_cache (
            lat_key TEXT NOT NULL,
            lon_key TEXT NOT NULL,
            place_name TEXT NOT NULL,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (lat_key, lon_key)
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS user_profile_facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fact_key TEXT UNIQUE NOT NULL,
            category TEXT DEFAULT 'general',
            fact_value TEXT NOT NULL,
            confidence REAL DEFAULT 0.9,
            source TEXT DEFAULT 'distill',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_user_profile_facts_cat ON user_profile_facts(category, updated_at DESC)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS entity_aliases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alias TEXT UNIQUE NOT NULL,
            canonical_name TEXT NOT NULL,
            entity_type TEXT DEFAULT 'person',
            notes TEXT DEFAULT '',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS category_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pattern TEXT UNIQUE NOT NULL,
            category TEXT NOT NULL,
            hit_count INTEGER DEFAULT 1,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS dismissed_refund_pairs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            income_id INTEGER NOT NULL,
            expense_id INTEGER NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(income_id, expense_id)
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS ai_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            period_type TEXT NOT NULL,
            period_key TEXT NOT NULL,
            summary_text TEXT NOT NULL,
            metrics_json TEXT DEFAULT '{}',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(period_type, period_key)
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_ai_reviews_period ON ai_reviews(period_type, period_key)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS ai_usage_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            feature TEXT NOT NULL,
            model TEXT DEFAULT '',
            input_tokens INTEGER DEFAULT 0,
            output_tokens INTEGER DEFAULT 0,
            cost_usd REAL DEFAULT 0.0,
            latency_ms INTEGER DEFAULT 0,
            success INTEGER DEFAULT 1,
            error_text TEXT DEFAULT '',
            fallback_used INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_ai_usage_created ON ai_usage_logs(created_at DESC)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            type TEXT DEFAULT 'bank',
            currency TEXT DEFAULT 'VND',
            balance REAL DEFAULT 0.0,
            is_default INTEGER DEFAULT 0,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS savings_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            target_amount REAL NOT NULL DEFAULT 0,
            current_amount REAL NOT NULL DEFAULT 0,
            deadline TEXT DEFAULT '',
            account_id INTEGER DEFAULT NULL,
            status TEXT DEFAULT 'active',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS ledger_audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ledger_balance REAL DEFAULT 0,
            bank_balance REAL DEFAULT 0,
            diff_amount REAL DEFAULT 0,
            status TEXT DEFAULT 'ok',
            note TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            endpoint TEXT UNIQUE NOT NULL,
            p256dh TEXT DEFAULT '',
            auth TEXT DEFAULT '',
            user_agent TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS todo_subtasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            todo_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            done INTEGER DEFAULT 0,
            sort_order INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_todo_subtasks_todo ON todo_subtasks(todo_id, sort_order)", ()),
        ("""
        CREATE TABLE IF NOT EXISTS focus_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            todo_id INTEGER DEFAULT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 25,
            mode TEXT DEFAULT 'focus',
            status TEXT DEFAULT 'completed',
            started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            ended_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("""
        CREATE TABLE IF NOT EXISTS fx_rates (
            currency TEXT PRIMARY KEY,
            rate_to_vnd REAL NOT NULL,
            source TEXT DEFAULT 'fallback',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """, ()),
        ("CREATE INDEX IF NOT EXISTS idx_tx_date_type_cat ON transactions(date, type, category)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_loc_date_tst ON location_points(date, tst)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_todos_status_due ON todos(status, due_date)", ()),
        ("CREATE INDEX IF NOT EXISTS idx_habit_logs_hid_date ON habit_logs(habit_id, date)", ()),
    ]

    if hasattr(conn, "execute_batch"):
        conn.execute_batch(schema_stmts)
    else:
        for sql, params in schema_stmts:
            cursor.execute(sql, params)

    # Migrate existing tables to allow 'transfer' type BEFORE inserting default categories
    _migrate_transfer_type(conn)
    _ensure_trans_ref_no_unique_index(conn)

    # Insert default settings if missing
    default_settings = {
        "ai_provider": "gemini", # gemini, openai, ollama, or none
        "gemini_api_key": "",
        "gemini_model": "gemini-2.5-flash",
        "openai_api_key": "",
        "openai_model": "gpt-4o-mini",
        "ollama_endpoint": "http://localhost:11434",
        "sepay_api_token": "",
        "sepay_account_number": "",
        "sepay_last_sync": "",
        "sepay_webhook_api_key": "",
        "sepay_start_date": "2026-12-04",
        "tomtom_api_key": "",
        "app_pin": "",
        "ai_persona_mode": "warm",
        "ai_unified_session": "0",
        "ai_daily_token_budget": "0"
    }
    setting_stmts = [
        ("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
        for k, v in default_settings.items()
    ]
    if hasattr(conn, "execute_batch"):
        conn.execute_batch(setting_stmts)
    else:
        for sql, params in setting_stmts:
            cursor.execute(sql, params)

    # Safe schema migration for updated_at and audio_url
    for tbl in ["todos", "habits", "transactions"]:
        try:
            cursor.execute(f"ALTER TABLE {tbl} ADD COLUMN updated_at DATETIME")
        except Exception as _exc:
            logger.debug("Ignored error in app/database.py: %s", _exc)

    table_cols_map: Dict[str, List[str]] = {}
    _check_tables = (
        "english_sessions", "todos", "english_vocab",
        "hust_profile", "health_metrics", "health_workouts",
    )
    try:
        rows = cursor.execute(
            "SELECT m.name, p.name FROM sqlite_master m "
            "JOIN pragma_table_info(m.name) p "
            "WHERE m.type = 'table' AND m.name IN ("
            "'english_sessions','todos','english_vocab','hust_profile','health_metrics','health_workouts'"
            ")"
        ).fetchall()
        for r in rows:
            table_cols_map.setdefault(str(r[0]), []).append(str(r[1]))
    except Exception:
        for t_name in _check_tables:
            try:
                table_cols_map[t_name] = [
                    str(r[1]) for r in cursor.execute(f"PRAGMA table_info({t_name})").fetchall()
                ]
            except Exception:
                table_cols_map[t_name] = []

    def _get_cols(t_name: str) -> List[str]:
        if t_name in table_cols_map:
            return table_cols_map[t_name]
        try:
            return [str(r[1]) for r in cursor.execute(f"PRAGMA table_info({t_name})").fetchall()]
        except Exception:
            return []

    try:
        cols = _get_cols("english_sessions")
        if cols and "audio_url" not in cols:
            cursor.execute("ALTER TABLE english_sessions ADD COLUMN audio_url TEXT DEFAULT ''")
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    try:
        t_cols = _get_cols("todos")
        if t_cols and "recurrence" not in t_cols:
            cursor.execute("ALTER TABLE todos ADD COLUMN recurrence TEXT DEFAULT 'none'")
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    try:
        v_cols = _get_cols("english_vocab")
        if v_cols and "next_review_date" not in v_cols:
            cursor.execute("ALTER TABLE english_vocab ADD COLUMN next_review_date TEXT DEFAULT ''")
        if v_cols and "review_interval" not in v_cols:
            cursor.execute("ALTER TABLE english_vocab ADD COLUMN review_interval INTEGER DEFAULT 1")
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    try:
        hp_cols = _get_cols("hust_profile")
        if hp_cols:
            for col_name in ("student_name", "student_id", "class_name", "school_name", "student_email", "admission_year", "high_school", "hometown"):
                if col_name not in hp_cols:
                    cursor.execute(f"ALTER TABLE hust_profile ADD COLUMN {col_name} TEXT DEFAULT ''")
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    try:
        hm_cols = _get_cols("health_metrics")
        if hm_cols:
            for col_name in ("hr_series", "steps_series", "calories_series", "sleep_stages", "ai_review"):
                if col_name not in hm_cols:
                    cursor.execute(f"ALTER TABLE health_metrics ADD COLUMN {col_name} TEXT DEFAULT ''")
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    try:
        hw_cols = _get_cols("health_workouts")
        if hw_cols and "streams_json" not in hw_cols:
            cursor.execute("ALTER TABLE health_workouts ADD COLUMN streams_json TEXT DEFAULT ''")
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    try:
        tx_cols = _get_cols("transactions")
        if tx_cols and "note" not in tx_cols:
            cursor.execute("ALTER TABLE transactions ADD COLUMN note TEXT DEFAULT ''")
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    try:
        update_stmts = [
            ("UPDATE todos SET updated_at = COALESCE(completed_at, created_at, CURRENT_TIMESTAMP) WHERE updated_at IS NULL", ()),
            ("UPDATE habits SET updated_at = COALESCE(created_at, CURRENT_TIMESTAMP) WHERE updated_at IS NULL", ()),
            ("UPDATE transactions SET updated_at = COALESCE(created_at, CURRENT_TIMESTAMP) WHERE updated_at IS NULL", ()),
            ("UPDATE notes SET updated_at = COALESCE(created_at, CURRENT_TIMESTAMP) WHERE updated_at IS NULL", ()),
            ("UPDATE journal_entries SET updated_at = COALESCE(created_at, CURRENT_TIMESTAMP) WHERE updated_at IS NULL", ()),
        ]
        if hasattr(conn, "execute_batch"):
            conn.execute_batch(update_stmts)
        else:
            for sql, params in update_stmts:
                cursor.execute(sql, params)
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    # Seed initial sample data if tables are empty
    _seed_initial_life_hub_data(cursor)

    migrate_categories_to_english(conn)
    ensure_opening_balance(conn)
    ensure_initial_subscriptions(conn)
    ensure_default_budgets(conn)
    _ensure_fts5_tables(conn)

    from app.migrations.runner import run_migrations
    run_migrations(conn)

    try:
        cursor.execute(
            "INSERT INTO settings (key, value) VALUES ('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (CURRENT_SCHEMA_VERSION,),
        )
    except Exception as _exc:
        logger.debug("Ignored error in app/database.py: %s", _exc)

    conn.commit()


def _seed_initial_life_hub_data(cursor):
    if os.environ.get("SKIP_INITIAL_SEED") == "1":
        return
    import json

    # 1. If initial_seed.json exists and database is fresh, populate full authentic seed
    seed_file = os.path.join(os.path.dirname(__file__), "data", "initial_seed.json")
    if os.path.exists(seed_file):
        cursor.execute("SELECT COUNT(*) FROM transactions")
        tx_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM habits")
        hb_count = cursor.fetchone()[0]
        if tx_count == 0 and hb_count == 0:
            try:
                with open(seed_file, "r", encoding="utf-8") as f:
                    seed_data = json.load(f)

                # Transactions
                for t in seed_data.get("transactions", []):
                    cursor.execute("""
                        INSERT INTO transactions (date, month, week, type, amount, category, description, raw_description, ref_no, balance, is_manual_category, ai_confidence)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        t.get("date"), t.get("month"), t.get("week"), t.get("type"), t.get("amount"),
                        t.get("category"), t.get("description"), t.get("raw_description"), t.get("ref_no"),
                        t.get("balance"), t.get("is_manual_category", 1), t.get("ai_confidence", 1.0)
                    ))

                # Habits
                habit_id_map = {}
                for h in seed_data.get("habits", []):
                    cursor.execute("INSERT INTO habits (name, icon, color, streak, best_streak) VALUES (?, ?, ?, ?, ?)",
                                   (h.get("name"), h.get("icon", "flame"), h.get("color", "#6F7C6B"), h.get("streak", 0), h.get("best_streak", 0)))
                    habit_id_map[h.get("id")] = cursor.lastrowid

                # Habit logs
                for hl in seed_data.get("habit_logs", []):
                    new_h_id = habit_id_map.get(hl.get("habit_id"))
                    if new_h_id:
                        cursor.execute("INSERT OR IGNORE INTO habit_logs (habit_id, date, status) VALUES (?, ?, ?)",
                                       (new_h_id, hl.get("date"), hl.get("status", 1)))

                # Todos
                for item in seed_data.get("todos", []):
                    cursor.execute("""
                        INSERT INTO todos (title, description, due_date, priority, status, category, pomodoro_est, pomodoro_done, completed_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        item.get("title"), item.get("description", ""), item.get("due_date"),
                        item.get("priority", "normal"), item.get("status", "pending"),
                        item.get("category", "Công việc"), item.get("pomodoro_est", 1),
                        item.get("pomodoro_done", 0), item.get("completed_at")
                    ))

                # Journal
                for j in seed_data.get("journal_entries", []):
                    cursor.execute("""
                        INSERT INTO journal_entries (date, title, mood, gratitude, improvement, content)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (j.get("date"), j.get("title"), j.get("mood"), j.get("gratitude"), j.get("improvement"), j.get("content")))

                # Notes
                for n in seed_data.get("notes", []):
                    cursor.execute("INSERT INTO notes (title, content, category, is_pinned, color) VALUES (?, ?, ?, ?, ?)",
                                   (n.get("title"), n.get("content"), n.get("category"), n.get("is_pinned", 0), n.get("color", "#6F7C6B")))
                return
            except Exception as e:
                import logging
                logging.getLogger(__name__).error(f"Lỗi nạp initial_seed.json: {e}", exc_info=True)

    # No fake habit seeding - authentic habits only

if __name__ == "__main__":
    init_db()
    print("Database initialized successfully at", DB_PATH)
