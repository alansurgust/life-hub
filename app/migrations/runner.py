from __future__ import annotations

import logging
from typing import Any, Callable, List, Sequence, Tuple

logger = logging.getLogger("life_hub.migrations")


def ensure_migrations_table(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def get_applied_migrations(conn: Any) -> List[str]:
    ensure_migrations_table(conn)
    cur = conn.cursor()
    rows = cur.execute("SELECT version FROM schema_migrations ORDER BY version ASC").fetchall()
    return [str(r[0]) for r in rows]


def _safe_add_column(cur: Any, table: str, column: str, ddl_type: str) -> None:
    try:
        cols = [str(r[1]) for r in cur.execute(f"PRAGMA table_info({table})").fetchall()]
    except Exception:
        cols = []
    if cols and column in cols:
        return
    try:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}")
    except Exception as _exc:
        logger.debug("Ignored error in app/migrations/runner.py: %s", _exc)


def _m0011_v3_0_core(conn: Any) -> None:
    """Apply Sprint v3.0 columns, composite indexes, and default accounts idempotently."""
    cur = conn.cursor()

    column_upgrades: Sequence[Tuple[str, str, str]] = (
        ("transactions", "receipt_url", "TEXT DEFAULT ''"),
        ("hust_courses", "qt_weight", "INTEGER DEFAULT 30"),
        ("hust_courses", "ck_weight", "INTEGER DEFAULT 70"),
        ("english_vocab", "sm2_interval", "INTEGER DEFAULT 1"),
        ("english_vocab", "sm2_ease", "REAL DEFAULT 2.5"),
        ("english_vocab", "sm2_reps", "INTEGER DEFAULT 0"),
        ("english_vocab", "sm2_next_review", "TEXT DEFAULT ''"),
        ("health_metrics", "water_ml", "INTEGER DEFAULT 0"),
        ("health_metrics", "weight_kg", "REAL DEFAULT 0"),
    )
    for table, col, ddl_type in column_upgrades:
        _safe_add_column(cur, table, col, ddl_type)

    composite_indexes: Sequence[str] = (
        "CREATE INDEX IF NOT EXISTS idx_tx_date_type_cat ON transactions(date, type, category)",
        "CREATE INDEX IF NOT EXISTS idx_loc_date_tst ON location_points(date, tst)",
        "CREATE INDEX IF NOT EXISTS idx_todos_status_due ON todos(status, due_date)",
        "CREATE INDEX IF NOT EXISTS idx_habit_logs_hid_date ON habit_logs(habit_id, date)",
    )
    for idx_sql in composite_indexes:
        try:
            cur.execute(idx_sql)
        except Exception as _exc:
            logger.debug("Ignored error in app/migrations/runner.py: %s", _exc)

    # Seed default accounts only when accounts table is empty
    try:
        row = cur.execute("SELECT COUNT(*) FROM accounts").fetchone()
        count = int(row[0]) if row else 0
        if count == 0:
            defaults = (
                ("MB Bank", "bank", "VND", 0.0, 1),
                ("Tiền mặt", "cash", "VND", 0.0, 0),
                ("Thẻ / Ví", "wallet", "VND", 0.0, 0),
            )
            for name, acc_type, currency, bal, is_def in defaults:
                cur.execute(
                    """
                    INSERT OR IGNORE INTO accounts (name, type, currency, balance, is_default)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (name, acc_type, currency, bal, is_def),
                )
    except Exception as _exc:
        logger.debug("Ignored error in app/migrations/runner.py: %s", _exc)


def _m0012_v3_6_ref_composite_unique(conn: Any) -> None:
    """Replace single-column ref_no unique index with composite (ref_no, type, amount) index after deduplicating."""
    from app.database import _ensure_trans_ref_no_unique_index

    _ensure_trans_ref_no_unique_index(conn)
    cur = conn.cursor()
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_trans_ref_type_amount_unique "
        "ON transactions(ref_no, type, amount) WHERE ref_no IS NOT NULL AND ref_no != ''"
    )


def _m0013_v3_9_calendar_and_tasks(conn: Any) -> None:
    """Add v3.9 calendar recurrence/rich fields and todo time-blocking columns idempotently."""
    cur = conn.cursor()
    column_upgrades: Sequence[Tuple[str, str, str]] = (
        ("calendar_events", "end_date", "TEXT DEFAULT ''"),
        ("calendar_events", "rrule", "TEXT DEFAULT ''"),
        ("calendar_events", "recurrence_until", "TEXT DEFAULT ''"),
        ("calendar_events", "exdates", "TEXT DEFAULT ''"),
        ("calendar_events", "color", "TEXT DEFAULT ''"),
        ("calendar_events", "reminders_json", "TEXT DEFAULT ''"),
        ("calendar_events", "attendees_json", "TEXT DEFAULT ''"),
        ("calendar_events", "meeting_url", "TEXT DEFAULT ''"),
        ("calendar_events", "timezone", "TEXT DEFAULT 'Asia/Ho_Chi_Minh'"),
        ("calendar_events", "deleted_at", "TEXT DEFAULT ''"),
        ("calendar_events", "series_id", "TEXT DEFAULT ''"),
        ("todos", "start_time", "TEXT DEFAULT ''"),
        ("todos", "duration_min", "INTEGER DEFAULT 0"),
        ("todos", "calendar_event_id", "TEXT DEFAULT ''"),
    )
    for table, col, ddl_type in column_upgrades:
        _safe_add_column(cur, table, col, ddl_type)

    for idx_sql in (
        "CREATE INDEX IF NOT EXISTS idx_cal_events_series ON calendar_events(series_id)",
        "CREATE INDEX IF NOT EXISTS idx_cal_events_deleted ON calendar_events(deleted_at)",
    ):
        try:
            cur.execute(idx_sql)
        except Exception as _exc:
            logger.debug("Ignored index error in _m0013: %s", _exc)


def _m0014_v3_10_health_metrics(conn: Any) -> None:
    """Add v3.10 health vitals columns (spo2, hrv, stress, vo2max, nap) and health indexes."""
    cur = conn.cursor()
    column_upgrades: Sequence[Tuple[str, str, str]] = (
        ("health_metrics", "spo2_avg", "REAL DEFAULT 0"),
        ("health_metrics", "hrv_ms", "REAL DEFAULT 0"),
        ("health_metrics", "stress_avg", "REAL DEFAULT 0"),
        ("health_metrics", "vo2max", "REAL DEFAULT 0"),
        ("health_metrics", "nap_minutes", "INTEGER DEFAULT 0"),
    )
    for table, col, ddl_type in column_upgrades:
        _safe_add_column(cur, table, col, ddl_type)

    for idx_sql in (
        "CREATE INDEX IF NOT EXISTS idx_health_metrics_updated ON health_metrics(updated_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_health_workouts_source_date ON health_workouts(source, date DESC)",
    ):
        try:
            cur.execute(idx_sql)
        except Exception as _exc:
            logger.debug("Ignored index error in _m0014: %s", _exc)


MIGRATIONS: List[Tuple[str, str, Callable[[Any], None]]] = [
    ("2026-12-20-v11", "v3.0 core schema, composite indexes, and accounts", _m0011_v3_0_core),
    ("2026-12-26-v12", "v3.6 composite unique index (ref_no, type, amount) for card fees", _m0012_v3_6_ref_composite_unique),
    ("2027-01-01-v13", "v3.9 calendar recurrence/rich fields and todo time-blocking columns", _m0013_v3_9_calendar_and_tasks),
    ("2027-01-01-v14", "v3.10 health vitals columns and health indexes", _m0014_v3_10_health_metrics),
]


def run_migrations(conn: Any) -> List[str]:
    """Execute any unapplied versioned migrations in order and return newly applied versions."""
    ensure_migrations_table(conn)
    applied = set(get_applied_migrations(conn))
    newly_applied: List[str] = []
    cur = conn.cursor()

    for version, name, fn in MIGRATIONS:
        if version in applied:
            continue
        fn(conn)
        cur.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, name) VALUES (?, ?)",
            (version, name),
        )
        newly_applied.append(version)
        logger.info("Applied migration %s: %s", version, name)

    return newly_applied
