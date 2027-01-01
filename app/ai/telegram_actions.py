import datetime
import re
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.ai.categorizer import learn_category_rule, resolve_entity_alias


def _coerce_amount_value(val: Any) -> Any:
    """Coerces string amounts like '50k', '50,000', or '1.5tr' to float when possible."""
    if isinstance(val, (int, float)):
        return float(val)
    if not isinstance(val, str):
        return val
    s = val.strip().lower().replace(",", "").replace("_", "")
    if not s:
        return val
    m = re.match(r"^(-?\d+(?:\.\d+)?)\s*(k|nghin|ngàn|tr|trieu|triệu|m)?$", s)
    if not m:
        return val
    num = float(m.group(1))
    unit = m.group(2) or ""
    if unit in ("k", "nghin", "ngàn"):
        return num * 1000.0
    if unit in ("tr", "trieu", "triệu", "m"):
        return num * 1000000.0
    return num


class _BaseActionModel(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: str


class _MoneyTxActionModel(_BaseActionModel):
    amount: float = Field(..., gt=0)
    description: Optional[str] = None
    category: Optional[str] = None
    date: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _norm_amt(cls, data: Any) -> Any:
        if isinstance(data, dict) and "amount" in data:
            data = dict(data)
            data["amount"] = _coerce_amount_value(data["amount"])
        return data


class _UpdateTxActionModel(_BaseActionModel):
    tx_id: Optional[int] = None
    transaction_id: Optional[int] = None
    match_description: Optional[str] = None
    amount: Optional[float] = Field(default=None, gt=0)

    @model_validator(mode="before")
    @classmethod
    def _norm_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if data.get("tx_id") is None and data.get("transaction_id") is not None:
                data["tx_id"] = data["transaction_id"]
            if data.get("amount") is not None:
                data["amount"] = _coerce_amount_value(data["amount"])
        return data


class _SplitTxActionModel(_BaseActionModel):
    tx_id: Optional[int] = None
    transaction_id: Optional[int] = None
    parts: List[Dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _norm_parts(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if data.get("tx_id") is None and data.get("transaction_id") is not None:
                data["tx_id"] = data["transaction_id"]
            if not data.get("parts") and isinstance(data.get("splits"), list):
                data["parts"] = data["splits"]
        return data


class _SplitGroupActionModel(_BaseActionModel):
    total_amount: float = Field(..., gt=0)
    participants: List[Any] = Field(default_factory=list, min_length=1)
    description: Optional[str] = None
    category: Optional[str] = "Food"
    include_self: bool = True

    @model_validator(mode="before")
    @classmethod
    def _norm_group(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if data.get("total_amount") is None and data.get("amount") is not None:
                data["total_amount"] = data["amount"]
            if data.get("total_amount") is not None:
                data["total_amount"] = _coerce_amount_value(data["total_amount"])
        return data


class _AddDebtActionModel(_BaseActionModel):
    person: str = Field(..., min_length=1)
    amount: float = Field(..., gt=0)
    direction: Optional[str] = "owed_to_me"

    @model_validator(mode="before")
    @classmethod
    def _norm_debt(cls, data: Any) -> Any:
        if isinstance(data, dict) and "amount" in data:
            data = dict(data)
            data["amount"] = _coerce_amount_value(data["amount"])
        return data


class _PartialDebtActionModel(_BaseActionModel):
    paid_amount: float = Field(..., gt=0)
    debt_id: Optional[int] = None
    person: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _norm_partial(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if data.get("paid_amount") is None and data.get("amount") is not None:
                data["paid_amount"] = data["amount"]
            if data.get("paid_amount") is not None:
                data["paid_amount"] = _coerce_amount_value(data["paid_amount"])
        return data


class _SaveAliasActionModel(_BaseActionModel):
    alias: str = Field(..., min_length=1)
    canonical_name: str = Field(..., min_length=1)
    entity_type: Optional[str] = "person"


class _SetPersonaActionModel(_BaseActionModel):
    mode: str = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _norm_mode(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if not data.get("mode") and data.get("persona"):
                data["mode"] = data["persona"]
        return data


class _TodoAddActionModel(_BaseActionModel):
    title: str = Field(..., min_length=1)


_ACTION_VALIDATORS: Dict[str, Any] = {
    "add_todo": _TodoAddActionModel,
    "add_transaction": _MoneyTxActionModel,
    "add_expense": _MoneyTxActionModel,
    "add_income": _MoneyTxActionModel,
    "add_transfer": _MoneyTxActionModel,
    "update_transaction": _UpdateTxActionModel,
    "split_transaction": _SplitTxActionModel,
    "split_group_expense": _SplitGroupActionModel,
    "add_debt": _AddDebtActionModel,
    "partial_settle_debt": _PartialDebtActionModel,
    "save_alias": _SaveAliasActionModel,
    "set_persona": _SetPersonaActionModel,
}

_KNOWN_ACTION_TYPES = {
    "add_todo", "complete_todo", "update_todo", "delete_todo",
    "checkin_habit", "check_habit", "uncheck_habit",
    "add_transaction", "add_expense", "add_income", "add_transfer",
    "update_transaction", "delete_transaction", "split_transaction", "split_group_expense",
    "add_debt", "settle_debt", "partial_settle_debt", "update_debt", "delete_debt",
    "add_reminder", "log_health", "update_health_metrics",
    "log_activity", "add_voice_vocab", "generate_daily_journal",
    "add_calendar_event", "create_calendar_event", "batch_add_calendar_events",
    "update_calendar_event", "delete_calendar_event",
    "add_note", "save_memory", "update_note", "delete_note",
    "add_exam", "add_hust_exam", "update_exam", "update_hust_exam", "delete_exam", "delete_hust_exam",
    "save_alias", "set_persona",
}


def _hhmm_to_minutes(hhmm: str) -> Optional[int]:
    m = re.match(r"^(\d{1,2}):(\d{2})", (hhmm or "").strip())
    if not m:
        return None
    h, mn = int(m.group(1)), int(m.group(2))
    return h * 60 + mn if (0 <= h <= 23 and 0 <= mn <= 59) else None


def check_calendar_time_conflicts(
    conn: Any,
    date_iso: str,
    start_hhmm: str,
    end_hhmm: str = "",
    exclude_event_id: Optional[str] = None,
    exclude_id: Optional[str] = None,
) -> List[str]:
    """Checks `calendar_events` and `hust_exams` on `date_iso` for overlapping times (#28, #43)."""
    excl = exclude_event_id if exclude_event_id is not None else exclude_id
    s_min = _hhmm_to_minutes(start_hhmm)
    if s_min is None or not date_iso:
        return []
    e_min = _hhmm_to_minutes(end_hhmm)
    if e_min is None or e_min <= s_min:
        e_min = s_min + 60
    conflicts: List[str] = []
    try:
        rows = conn.execute(
            "SELECT id, title, start_time, end_time, all_day FROM calendar_events WHERE date = ?",
            (date_iso[:10],),
        ).fetchall()
        for r in rows:
            if excl and str(r["id"]) == str(excl):
                continue
            if int(r["all_day"] or 0) == 1:
                continue
            rs = _hhmm_to_minutes(str(r["start_time"] or ""))
            re_m = _hhmm_to_minutes(str(r["end_time"] or ""))
            if rs is None:
                continue
            if re_m is None or re_m <= rs:
                re_m = rs + 60
            if not (e_min <= rs or s_min >= re_m):
                conflicts.append(f"{r['title']} ({r['start_time']}–{r['end_time'] or '?'})")
    except Exception:
        pass
    try:
        ex_rows = conn.execute(
            "SELECT course_name, course_code, start_time, end_time FROM hust_exams WHERE date = ?",
            (date_iso[:10],),
        ).fetchall()
        for ex in ex_rows:
            rs = _hhmm_to_minutes(str(ex["start_time"] or ""))
            re_m = _hhmm_to_minutes(str(ex["end_time"] or ""))
            if rs is None:
                continue
            if re_m is None or re_m <= rs:
                re_m = rs + 90
            if not (e_min <= rs or s_min >= re_m):
                lbl = f"Thi {ex['course_code'] or ex['course_name']}"
                conflicts.append(f"{lbl} ({ex['start_time']}–{ex['end_time'] or '?'})")
    except Exception:
        pass
    return conflicts


def _normalize_persona_mode(raw_mode: str) -> Optional[str]:
    m = str(raw_mode or "").strip().lower()
    if m in ("warm", "am ap", "ấm áp", "friendly", "default"):
        return "warm"
    if m in ("concise", "ngan gon", "ngắn gọn", "brief", "short", "compact"):
        return "concise"
    if m in ("strict_coach", "strict", "coach", "ky luat", "kỷ luật", "tough"):
        return "strict_coach"
    return None


_ACTION_TYPE_ALIASES: Dict[str, Tuple[str, Optional[str]]] = {
    "add_expense": ("add_transaction", "expense"),
    "add_income": ("add_transaction", "income"),
    "add_transfer": ("add_transaction", "transfer"),
    "check_habit": ("checkin_habit", None),
    "update_health_metrics": ("log_health", None),
    "add_hust_exam": ("add_exam", None),
    "update_hust_exam": ("update_exam", None),
    "delete_hust_exam": ("delete_exam", None),
}


def validate_bot_actions(actions: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    """
    Validates LLM-emitted action dicts using Pydantic schemas and normalizes
    supported action aliases to their canonical executable types.
    Returns (normalized_valid_actions, error_messages).
    """
    if actions is None:
        return [], []
    if not isinstance(actions, list):
        return [], ["'actions' must be a JSON array"]
    valid: List[Dict[str, Any]] = []
    errors: List[str] = []
    for idx, raw in enumerate(actions):
        if not isinstance(raw, dict):
            errors.append(f"actions[{idx}]: must be an object")
            continue
        atype = str(raw.get("type") or "").strip().lower()
        if not atype:
            errors.append(f"actions[{idx}]: missing 'type'")
            continue
        if atype not in _KNOWN_ACTION_TYPES:
            errors.append(f"actions[{idx}]: unknown action type '{atype}'")
            continue
        payload = dict(raw)
        if atype in _ACTION_TYPE_ALIASES:
            canonical_type, forced_tx_type = _ACTION_TYPE_ALIASES[atype]
            payload["type"] = canonical_type
            if forced_tx_type and not payload.get("tx_type"):
                payload["tx_type"] = forced_tx_type
            atype = canonical_type
        else:
            payload["type"] = atype
        model_cls = _ACTION_VALIDATORS.get(atype)
        if model_cls is not None:
            try:
                parsed = model_cls.model_validate(payload)
                dumped = parsed.model_dump(exclude_none=False)
                if atype == "set_persona" and _normalize_persona_mode(dumped.get("mode", "")) is None:
                    errors.append(f"actions[{idx}] (set_persona): mode must be warm, concise, or strict_coach")
                    continue
                valid.append(dumped)
            except ValidationError as exc:
                msg = "; ".join(f"{'.'.join(str(p) for p in e.get('loc', []))}: {e.get('msg')}" for e in exc.errors())
                errors.append(f"actions[{idx}] ({atype}): {msg}")
        else:
            valid.append(payload)
    return valid, errors

TODO_CATEGORY_ALIASES: Dict[str, Tuple[str, str]] = {
    "study": ("Học tập", "Học tập (Study)"),
    "học tập": ("Học tập", "Học tập (Study)"),
    "hoc tap": ("Học tập", "Học tập (Study)"),
    "học": ("Học tập", "Học tập (Study)"),
    "work": ("Công việc", "Công việc (Work)"),
    "công việc": ("Công việc", "Công việc (Work)"),
    "cong viec": ("Công việc", "Công việc (Work)"),
    "health": ("Sức khỏe", "Sức khỏe (Health)"),
    "sức khỏe": ("Sức khỏe", "Sức khỏe (Health)"),
    "suc khoe": ("Sức khỏe", "Sức khỏe (Health)"),
    "finance": ("Tài chính", "Tài chính (Finance)"),
    "tài chính": ("Tài chính", "Tài chính (Finance)"),
    "tai chinh": ("Tài chính", "Tài chính (Finance)"),
    "personal": ("Cá nhân", "Cá nhân (Personal)"),
    "cá nhân": ("Cá nhân", "Cá nhân (Personal)"),
    "ca nhan": ("Cá nhân", "Cá nhân (Personal)"),
}


def _normalize_todo_category(raw: str) -> Tuple[str, str]:
    key = (raw or "").strip().lower()
    if key in TODO_CATEGORY_ALIASES:
        return TODO_CATEGORY_ALIASES[key]
    for alias, pair in TODO_CATEGORY_ALIASES.items():
        if alias in key:
            return pair
    return ("Cá nhân", "Cá nhân (Personal)")


_GARBAGE_ACTIVITY_PATTERNS: Tuple[str, ...] = (
    "user asked",
    "user queried",
    "user checked",
    "user requested",
    "logged gps",
    "checked route",
    "checked finance",
    "checked habit",
    "checked schedule",
    "checked calendar",
    "checked exam",
    "asked about",
    "queried ",
)


def is_garbage_activity_log(content: str) -> bool:
    """Return True if an activity log entry is empty or an English AI meta-log."""
    low = (content or "").strip().lower()
    if not low:
        return True
    return any(pat in low for pat in _GARBAGE_ACTIVITY_PATTERNS)


def _safe_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip()
    if s.lstrip("-").isdigit():
        return int(s)
    return None


def _resolve_unique_match(
    c: Any,
    sql_many: str,
    params: Tuple[Any, ...],
    pending_choices_out: Optional[List[Dict[str, Any]]],
    id_field: str,
    label_fn: Any,
    original_act: Dict[str, Any],
) -> Tuple[Optional[Any], bool]:
    """Return (row, is_ambiguous). Queues ambiguity options if multiple rows match and no explicit ID."""
    rows = c.execute(sql_many, params).fetchall()
    if not rows:
        return None, False
    if len(rows) > 1 and pending_choices_out is not None and not original_act.get("_disambiguated"):
        pending_choices_out.append({
            "kind": "ambiguity",
            "id_field": id_field,
            "action": dict(original_act),
            "options": [
                {"id": r["id"], "label": str(label_fn(r))[:48]}
                for r in rows[:5]
            ],
        })
        return None, True
    return rows[0], False


def _execute_bot_actions(
    actions: List[Dict[str, Any]],
    created_expenses_out: Optional[List[Dict[str, Any]]] = None,
    created_todos_out: Optional[List[Dict[str, Any]]] = None,
    user_text: str = "",
    undo_ops_out: Optional[List[Dict[str, Any]]] = None,
    chat_id: str = "",
    pending_choices_out: Optional[List[Dict[str, Any]]] = None,
    confirm_queue_out: Optional[List[Dict[str, Any]]] = None,
    gcal_ops_out: Optional[List[Dict[str, Any]]] = None,
    confirm_destructive: bool = False,
) -> Tuple[bool, List[str]]:
    """Execute validated assistant actions in SQLite/Turso. Returns (mutated, action_notes)."""
    if not isinstance(actions, list) or not actions:
        return False, []

    import app.ai.telegram_bot as _tb

    today_str = _tb._get_vn_today().isoformat()
    conn = _tb.get_db_connection()
    c = conn.cursor()
    mutated = False
    notes_out: List[str] = []

    def _push_undo(op: Dict[str, Any]) -> None:
        if undo_ops_out is not None:
            undo_ops_out.append(op)

    try:
        for act in actions:
            if not isinstance(act, dict):
                continue
            atype = str(act.get("type") or "").strip().lower()

            if atype == "add_todo":
                title = str(act.get("title") or "").strip()
                if not title:
                    continue
                due_date = str(act.get("due_date") or today_str).strip() or today_str
                priority = str(act.get("priority") or "normal").strip().lower()
                if priority not in ("urgent", "high", "normal", "low"):
                    priority = "normal"
                db_cat, cat_label = _normalize_todo_category(str(act.get("category") or "Personal"))
                c.execute(
                    """
                    INSERT INTO todos (title, description, due_date, priority, status, category, pomodoro_est, updated_at)
                    VALUES (?, ?, ?, ?, 'pending', ?, 1, CURRENT_TIMESTAMP)
                    """,
                    (title, str(act.get("description") or "").strip(), due_date, priority, db_cat),
                )
                new_id = c.lastrowid
                mutated = True
                notes_out.append(f"+ Task #{new_id}: {title} ({due_date}) • Phân loại: {cat_label}")
                if new_id:
                    _push_undo({"op": "delete_todo", "id": int(new_id), "label": title})
                if created_todos_out is not None and new_id:
                    created_todos_out.append({
                        "id": int(new_id),
                        "title": title,
                        "due_date": due_date,
                        "category": db_cat,
                    })

            elif atype == "update_todo":
                todo_id = act.get("todo_id")
                target_row = None
                if todo_id is not None:
                    target_row = c.execute("SELECT * FROM todos WHERE id = ?", (int(todo_id),)).fetchone()
                if not target_row and act.get("title"):
                    target_row = c.execute(
                        "SELECT * FROM todos WHERE title LIKE ? ORDER BY id DESC LIMIT 1",
                        (f"%{str(act.get('title')).strip()}%",),
                    ).fetchone()
                if not target_row:
                    notes_out.append(f"⚠️ Không tìm thấy task để cập nhật ({act.get('title') or act.get('todo_id') or ''}).")
                    continue

                tid = target_row["id"]
                old_todo_snap = {
                    "title": target_row["title"],
                    "due_date": target_row["due_date"],
                    "priority": target_row["priority"],
                    "status": target_row["status"],
                    "category": target_row["category"],
                    "completed_at": target_row["completed_at"] if "completed_at" in target_row.keys() else None,
                }
                new_title = str(act.get("new_title") or act.get("title") or target_row["title"]).strip() or target_row["title"]
                new_due = str(act.get("due_date") or target_row["due_date"]).strip() or target_row["due_date"]
                new_prio = str(act.get("priority") or target_row["priority"]).strip().lower()
                if new_prio not in ("urgent", "high", "normal", "low"):
                    new_prio = target_row["priority"]
                new_status = str(act.get("status") or target_row["status"]).strip().lower()
                if new_status not in ("pending", "in_progress", "completed"):
                    new_status = target_row["status"]
                raw_cat = str(act.get("category") or target_row["category"] or "Personal")
                db_cat, cat_label = _normalize_todo_category(raw_cat)

                c.execute(
                    """
                    UPDATE todos
                    SET title = ?, due_date = ?, priority = ?, status = ?, category = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (new_title, new_due, new_prio, new_status, db_cat, tid),
                )
                mutated = True
                notes_out.append(f"✓ Đã cập nhật Task #{tid}: {new_title} • Phân loại: {cat_label}")
                _push_undo({"op": "restore_todo", "id": int(tid), "old": old_todo_snap, "label": f"Task #{tid}"})

            elif atype == "complete_todo":
                todo_id = _safe_int(act.get("todo_id"))
                if todo_id is None and act.get("title"):
                    row_td, is_amb = _resolve_unique_match(
                        c,
                        "SELECT id, title, due_date FROM todos WHERE status != 'completed' AND title LIKE ? ORDER BY id DESC LIMIT 5",
                        (f"%{str(act.get('title')).strip()}%",),
                        pending_choices_out,
                        "todo_id",
                        lambda r: f"#{r['id']} {r['title']} ({r['due_date']})",
                        act,
                    )
                    if is_amb:
                        continue
                    if row_td:
                        todo_id = row_td["id"]
                if todo_id is None:
                    notes_out.append(f"⚠️ Không tìm thấy task để hoàn thành ({act.get('title') or act.get('todo_id') or ''}).")
                    continue
                c.execute(
                    "UPDATE todos SET status = 'completed', completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (int(todo_id),),
                )
                if c.rowcount > 0:
                    mutated = True
                    notes_out.append(f"Completed task #{todo_id}")
                    _push_undo({"op": "reopen_todo", "id": int(todo_id), "label": f"Task #{todo_id}"})
                else:
                    notes_out.append(f"⚠️ Không tìm thấy task #{todo_id} để hoàn thành.")

            elif atype == "delete_todo":
                todo_id = _safe_int(act.get("todo_id"))
                row_td = None
                if todo_id is not None:
                    row_td = c.execute("SELECT * FROM todos WHERE id = ?", (int(todo_id),)).fetchone()
                if not row_td and act.get("title"):
                    row_td, is_amb = _resolve_unique_match(
                        c,
                        "SELECT * FROM todos WHERE title LIKE ? ORDER BY id DESC LIMIT 5",
                        (f"%{str(act.get('title')).strip()}%",),
                        pending_choices_out,
                        "todo_id",
                        lambda r: f"#{r['id']} {r['title']} ({r['due_date']})",
                        act,
                    )
                    if is_amb:
                        continue
                if not row_td:
                    notes_out.append(f"⚠️ Không tìm thấy task để xóa ({act.get('title') or act.get('todo_id') or ''}).")
                    continue
                if confirm_destructive and confirm_queue_out is not None and not act.get("_confirmed"):
                    confirm_queue_out.append({
                        "action": {**act, "todo_id": int(row_td["id"]), "_confirmed": True},
                        "summary": f"Xóa task #{row_td['id']}: {row_td['title']} ({row_td['due_date']})",
                    })
                    continue
                snap_td = dict(row_td)
                c.execute("DELETE FROM todos WHERE id = ?", (int(snap_td["id"]),))
                if c.rowcount > 0:
                    mutated = True
                    notes_out.append(f"Đã xóa task #{snap_td['id']}")
                    _push_undo({"op": "restore_deleted_todo", "id": int(snap_td["id"]), "old": snap_td, "label": snap_td.get("title") or f"Task #{snap_td['id']}"})
                else:
                    notes_out.append(f"⚠️ Không tìm thấy task #{snap_td['id']} để xóa.")

            elif atype == "checkin_habit":
                habit_id = _safe_int(act.get("habit_id"))
                if habit_id is None and act.get("habit_name"):
                    hrow, is_amb = _resolve_unique_match(
                        c,
                        "SELECT id, name FROM habits WHERE name LIKE ? ORDER BY id ASC LIMIT 5",
                        (f"%{str(act.get('habit_name')).strip()}%",),
                        pending_choices_out,
                        "habit_id",
                        lambda r: f"#{r['id']} {r['name']}",
                        act,
                    )
                    if is_amb:
                        continue
                    if hrow:
                        habit_id = hrow["id"]
                if habit_id is None:
                    notes_out.append(f"⚠️ Không tìm thấy thói quen để tick ({act.get('habit_name') or act.get('habit_id') or ''}).")
                    continue
                hid = int(habit_id)
                c.execute("DELETE FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid = ?", (f"{hid}||{today_str}",))
                c.execute("INSERT OR IGNORE INTO habit_logs (habit_id, date, status) VALUES (?, ?, 1)", (hid, today_str))
                if c.rowcount > 0:
                    from app.ai.daily_journal import recompute_habit_streak
                    recompute_habit_streak(conn, hid, today_str)
                    mutated = True
                    notes_out.append(f"Checked in habit #{hid}")
                    _push_undo({"op": "uncheck_habit", "id": hid, "date": today_str, "label": f"Thói quen #{hid}"})

            elif atype == "uncheck_habit":
                hid = _safe_int(act.get("habit_id"))
                if hid is None and act.get("habit_name"):
                    hrow, is_amb = _resolve_unique_match(
                        c,
                        "SELECT id, name FROM habits WHERE name LIKE ? ORDER BY id ASC LIMIT 5",
                        (f"%{str(act.get('habit_name')).strip()}%",),
                        pending_choices_out,
                        "habit_id",
                        lambda r: f"#{r['id']} {r['name']}",
                        act,
                    )
                    if is_amb:
                        continue
                    if hrow:
                        hid = hrow["id"]
                if hid is None:
                    notes_out.append(f"⚠️ Không tìm thấy thói quen để bỏ tick ({act.get('habit_name') or act.get('habit_id') or ''}).")
                    continue
                c.execute("DELETE FROM habit_logs WHERE habit_id = ? AND date = ?", (int(hid), today_str))
                if c.rowcount > 0:
                    from app.ai.daily_journal import recompute_habit_streak
                    recompute_habit_streak(conn, int(hid), today_str)
                    mutated = True
                    notes_out.append(f"Đã bỏ tick thói quen #{int(hid)}")

            elif atype == "add_transaction":
                amt = float(act.get("amount") or 0)
                if amt <= 0:
                    continue
                cat = str(act.get("category") or "Other").strip()
                if cat not in _tb.VALID_FINANCE_CATEGORIES:
                    cat = "Other"
                tx_type = str(act.get("tx_type") or _tb.VALID_FINANCE_CATEGORIES.get(cat, "expense")).strip().lower()
                if tx_type not in ("expense", "income", "transfer"):
                    tx_type = "expense"
                date_raw = str(act.get("date") or today_str).strip() or today_str
                date_iso, month_iso, week_iso = _tb.parse_vietnamese_date(date_raw)
                desc = str(act.get("description") or cat).strip()
                note_val = str(act.get("note") or "").strip()[:300]
                created_at_vn = f"{date_iso} {datetime.datetime.now(_tb.VN_TZ).strftime('%H:%M:%S')}"
                c.execute(
                    """
                    INSERT INTO transactions (
                        date, month, week, type, amount, category, description, raw_description, note,
                        ai_confidence, is_manual_category, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1.0, 1, ?, CURRENT_TIMESTAMP)
                    """,
                    (date_iso, month_iso, week_iso, tx_type, amt, cat, desc, desc, note_val, created_at_vn),
                )
                tx_id = c.lastrowid
                mutated = True
                notes_out.append(f"+ {tx_type}: {int(amt):,} VND ({cat})")
                if tx_id:
                    _push_undo({"op": "delete_transaction", "id": int(tx_id), "label": f"{desc} ({int(amt):,}đ)"})
                if tx_type in ("expense", "income") and created_expenses_out is not None and tx_id:
                    created_expenses_out.append({
                        "id": int(tx_id),
                        "tx_type": tx_type,
                        "amount": amt,
                        "description": desc,
                        "category": cat,
                        "date": date_iso,
                    })

            elif atype in ("save_memory", "add_note"):
                title = str(act.get("title") or "").strip()
                content = str(act.get("content") or "").strip()
                if not title or not content:
                    continue
                category = str(act.get("category") or "Personal").strip() or "Personal"
                replace_mode = bool(act.get("replace"))
                c.execute("SELECT id, content FROM notes WHERE title = ?", (title,))
                existing = c.fetchone()
                if existing:
                    old_content = str(existing["content"] or "").strip()
                    if replace_mode or not old_content or content in old_content:
                        final_content = content if replace_mode or not old_content else old_content
                    elif old_content in content:
                        final_content = content
                    else:
                        # Server-side merge/append: keep all existing lines and append only genuinely new lines
                        old_lines_low = {ln.strip().lower() for ln in old_content.splitlines() if ln.strip()}
                        new_lines = [ln for ln in content.splitlines() if ln.strip() and ln.strip().lower() not in old_lines_low]
                        final_content = f"{old_content}\n" + "\n".join(new_lines) if new_lines else old_content
                    c.execute(
                        "UPDATE notes SET content = ?, category = ?, is_pinned = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (final_content, category, existing["id"]),
                    )
                else:
                    c.execute(
                        "INSERT INTO notes (title, content, category, is_pinned, color, updated_at) VALUES (?, ?, ?, 1, '#3E5247', CURRENT_TIMESTAMP)",
                        (title, content, category),
                    )
                mutated = True
                notes_out.append(f"Saved memory: {title}")

            elif atype == "log_activity":
                content = str(act.get("content") or "").strip()
                if not content or is_garbage_activity_log(content):
                    continue
                now_vn = datetime.datetime.now(_tb.VN_TZ)
                has_explicit_time = bool(re.search(r"\b\d{1,2}[:h]\d{0,2}\b|\blúc\s+\d{1,2}\b", user_text or "", re.I))
                raw_time = str(act.get("time") or "").strip()[:5]
                if has_explicit_time and re.match(r"^\d{2}:\d{2}$", raw_time):
                    log_time = raw_time
                else:
                    log_time = now_vn.strftime("%H:%M")
                c.execute(
                    "INSERT INTO daily_activity_logs (date, time, content, source) VALUES (?, ?, ?, 'telegram')",
                    (today_str, log_time, content),
                )
                mutated = True
                notes_out.append(f"📝 Đã ghi nhật ký lúc {log_time}: {content}")

            elif atype == "add_voice_vocab":
                w_term = str(act.get("wrong") or act.get("term") or "").strip()
                r_term = str(act.get("right") or "").strip()
                if w_term:
                    from app.ai.voice_stt import add_voice_vocab_entry
                    saved_entry = add_voice_vocab_entry(w_term, r_term)
                    notes_out.append(f"🎙️ Đã học quy tắc STT mới: {saved_entry}")

            elif atype == "add_exam":
                course_name = str(act.get("course_name") or "").strip()
                if not course_name:
                    continue
                course_code = str(act.get("course_code") or "").strip().upper()
                raw_type = str(act.get("exam_type") or "midterm").strip().lower()
                if any(k in raw_type for k in ("cuối", "cuoi", "final", "ck")):
                    exam_type = "final"
                    type_label = "Cuối kì"
                elif any(k in raw_type for k in ("kiểm tra", "kiem tra", "quiz", "kt", "test")):
                    exam_type = "quiz"
                    type_label = "Kiểm tra"
                else:
                    exam_type = "midterm"
                    type_label = "Giữa kì"

                date_raw = str(act.get("date") or "").strip()
                date_str = ""
                if date_raw:
                    if re.match(r"^\d{4}-\d{2}-\d{2}$", date_raw[:10]):
                        date_str = date_raw[:10]
                    else:
                        d_iso, _, _ = _tb.parse_vietnamese_date(date_raw)
                        date_str = d_iso
                start_time = str(act.get("start_time") or "").strip()[:5]
                end_time = str(act.get("end_time") or "").strip()[:5]
                location = str(act.get("location") or "").strip()
                topics = str(act.get("topics") or "").strip()
                notes_val = str(act.get("notes") or "").strip()

                existing_ex = c.execute(
                    "SELECT id FROM hust_exams WHERE LOWER(course_name) = LOWER(?) AND exam_type = ? AND date = ?",
                    (course_name, exam_type, date_str),
                ).fetchone()
                exam_id: Optional[int] = None
                is_new_exam = False
                if existing_ex:
                    exam_id = int(existing_ex["id"])
                    c.execute(
                        """
                        UPDATE hust_exams
                        SET course_code = CASE WHEN ? != '' THEN ? ELSE course_code END,
                            start_time = CASE WHEN ? != '' THEN ? ELSE start_time END,
                            end_time = CASE WHEN ? != '' THEN ? ELSE end_time END,
                            location = CASE WHEN ? != '' THEN ? ELSE location END,
                            topics = CASE WHEN ? != '' THEN ? ELSE topics END,
                            notes = CASE WHEN ? != '' THEN ? ELSE notes END,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (
                            course_code, course_code,
                            start_time, start_time,
                            end_time, end_time,
                            location, location,
                            topics, topics,
                            notes_val, notes_val,
                            exam_id,
                        ),
                    )
                else:
                    c.execute(
                        """
                        INSERT INTO hust_exams (
                            course_code, course_name, exam_type, date, start_time, end_time,
                            location, topics, notes, source
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'telegram')
                        """,
                        (course_code, course_name, exam_type, date_str, start_time, end_time, location, topics, notes_val),
                    )
                    if c.lastrowid:
                        exam_id = int(c.lastrowid)
                        is_new_exam = True

                cal_mirror_id = ""
                if len(date_str) == 10:
                    try:
                        datetime.date.fromisoformat(date_str)
                        cal_title = f"Thi {type_label}: {course_name}" + (f" ({course_code})" if course_code else "")
                        cal_desc = f"Lịch thi {type_label}" + (f". Kiến thức: {topics}" if topics else "")
                        ex_cal = c.execute(
                            "SELECT id FROM calendar_events WHERE date = ? AND title = ?",
                            (date_str, cal_title),
                        ).fetchone()
                        if not ex_cal:
                            cal_cols = {str(r[1]): str(r[2] or "").upper() for r in c.execute("PRAGMA table_info(calendar_events)").fetchall()}
                            is_int_pk = "INT" in cal_cols.get("id", "")
                            if is_int_pk:
                                if "all_day" in cal_cols:
                                    c.execute(
                                        "INSERT INTO calendar_events (title, description, date, start_time, end_time, location, all_day) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                        (cal_title, cal_desc, date_str, start_time or "08:00", end_time or start_time or "09:30", location, 0 if start_time else 1),
                                    )
                                else:
                                    c.execute(
                                        "INSERT INTO calendar_events (title, description, date, start_time, end_time, location) VALUES (?, ?, ?, ?, ?, ?)",
                                        (cal_title, cal_desc, date_str, start_time or "08:00", end_time or start_time or "09:30", location),
                                    )
                                cal_mirror_id = str(c.lastrowid or "")
                            else:
                                cal_mirror_id = f"exam:{exam_id}" if exam_id else f"exam:{date_str}:{course_name[:32]}"
                                c.execute(
                                    """
                                    INSERT INTO calendar_events (id, date, start_time, end_time, title, location, description)
                                    VALUES (?, ?, ?, ?, ?, ?, ?)
                                    ON CONFLICT(id) DO UPDATE SET
                                        date = excluded.date,
                                        start_time = excluded.start_time,
                                        end_time = excluded.end_time,
                                        title = excluded.title,
                                        location = excluded.location,
                                        description = excluded.description
                                    """,
                                    (cal_mirror_id, date_str, start_time or "08:00", end_time or start_time or "09:30", cal_title, location, cal_desc),
                                )
                    except Exception:
                        cal_mirror_id = ""

                mutated = True
                if is_new_exam and exam_id:
                    _push_undo({"op": "delete_exam", "id": exam_id, "cal_id": cal_mirror_id, "label": course_name})
                date_disp = f"{date_str[8:10]}/{date_str[5:7]}/{date_str[:4]}" if len(date_str) == 10 else "Chưa rõ ngày"
                time_disp = f" {start_time}" + (f"-{end_time}" if end_time else "") if start_time else ""
                loc_disp = f" • Phòng {location}" if location else ""
                topic_disp = f" • Kiến thức: {topics}" if topics else ""
                notes_out.append(f"📝 Đã lưu lịch thi {type_label}: {course_name} ({date_disp}{time_disp}){loc_disp}{topic_disp}")

            elif atype == "update_transaction":
                raw_tx_id = act.get("tx_id")
                tx_id = int(str(raw_tx_id).strip()) if (raw_tx_id is not None and str(raw_tx_id).strip().isdigit()) else None
                match_desc = str(act.get("match_description") or "").strip()
                amt_candidates: List[float] = []
                if act.get("amount"):
                    try:
                        amt_candidates.append(float(act["amount"]))
                    except Exception:
                        pass
                u_txt = user_text or ""
                for m_num in re.finditer(r"(?<!#)\b(\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)\s*(k|nghìn|nghin|ngàn|ngan|tr|triệu|trieu|đ|vnd)?\b", u_txt, re.IGNORECASE):
                    raw_n, unit_n = m_num.group(1), (m_num.group(2) or "").lower()
                    try:
                        if unit_n in ("k", "nghìn", "nghin", "ngàn", "ngan"):
                            amt_candidates.append(float(raw_n.replace(",", ".")) * 1000.0)
                        elif unit_n in ("tr", "triệu", "trieu"):
                            amt_candidates.append(float(raw_n.replace(",", ".")) * 1_000_000.0)
                        else:
                            clean_num = float(raw_n.replace(".", "").replace(",", ""))
                            if clean_num >= 1000:
                                amt_candidates.append(clean_num)
                            elif 10 <= clean_num < 1000 and "." not in raw_n and "," not in raw_n:
                                prefix_ctx = u_txt[max(0, m_num.start() - 12):m_num.start()].lower()
                                suffix_ctx = u_txt[m_num.end():m_num.end() + 8].lower()
                                is_date_time_id = (
                                    bool(re.search(r"(?:#|id|ngày|ngay|tháng|thang|năm|nam|lúc|luc|từ|tu|đến|den|số|so)\s*$", prefix_ctx))
                                    or prefix_ctx.endswith(("/", ":", "-"))
                                    or bool(re.match(r"^\s*(?:h\b|giờ|gio|phút|phut|/|:\d|%)", suffix_ctx))
                                )
                                if not is_date_time_id:
                                    amt_candidates.append(clean_num * 1000.0)
                    except Exception:
                        continue

                target_tx = None
                if tx_id is not None:
                    cand_by_id = c.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
                    if cand_by_id:
                        cand_desc_l = str(cand_by_id["description"] or "").lower()
                        desc_ok = (not match_desc) or (match_desc.lower() in cand_desc_l)
                        id_explicitly_cited = f"#{tx_id}" in (user_text or "") or str(tx_id) in re.findall(r"\b\d+\b", user_text or "")
                        cand_amt = float(cand_by_id["amount"] or 0)
                        req_amt = float(act.get("amount") or 0)
                        user_l = (user_text or "").lower()
                        desc_toks = [t for t in re.findall(r"[a-zA-ZÀ-ỹ0-9]{3,}", cand_desc_l)]
                        user_mentions_desc = bool(match_desc and desc_ok) or any(t in user_l for t in desc_toks)
                        is_explicit_amount_edit = act.get("amount") is not None and user_mentions_desc
                        req_mismatch = req_amt > 0 and abs(cand_amt - req_amt) > max(1000.0, req_amt * 0.5)
                        hint_mismatch = bool(amt_candidates) and all(abs(cand_amt - h) >= 1.0 for h in amt_candidates)
                        if desc_ok and (id_explicitly_cited or is_explicit_amount_edit or (not req_mismatch and not hint_mismatch)):
                            target_tx = cand_by_id
                if not target_tx and match_desc:
                    target_tx = c.execute(
                        "SELECT * FROM transactions WHERE description LIKE ? ORDER BY id DESC LIMIT 1",
                        (f"%{match_desc}%",),
                    ).fetchone()
                # If user mentioned a specific amount in user_text/action (e.g. '260' -> 260000), try matching recent tx by exact amount
                if not target_tx and amt_candidates:
                    for cand_amt in amt_candidates:
                        cand_row = c.execute(
                            "SELECT * FROM transactions WHERE ABS(amount - ?) < 1 ORDER BY id DESC LIMIT 1",
                            (cand_amt,),
                        ).fetchone()
                        if cand_row:
                            target_tx = cand_row
                            break
                # Safe fallback: only allow latest transaction if no tx_id/match_description was given AND it was created < 10 min ago
                if not target_tx and tx_id is None and not match_desc:
                    cand_tx = c.execute("SELECT * FROM transactions ORDER BY id DESC LIMIT 1").fetchone()
                    if cand_tx:
                        raw_ts = str(cand_tx["created_at"] or cand_tx["updated_at"] or "").strip()
                        try:
                            if raw_ts:
                                dt_ts = datetime.datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                                now_vn = datetime.datetime.now(_tb.VN_TZ)
                                dt_vn = dt_ts.astimezone(_tb.VN_TZ) if dt_ts.tzinfo else dt_ts.replace(tzinfo=_tb.VN_TZ)
                                age_sec = abs((now_vn - dt_vn).total_seconds())
                                if age_sec <= 600:
                                    target_tx = cand_tx
                        except Exception:
                            pass
                if not target_tx:
                    notes_out.append(f"⚠️ Không tìm thấy giao dịch phù hợp để sửa ({match_desc or tx_id or 'gần nhất > 10 phút'}).")
                    continue
                old_tx_snap = {
                    "amount": float(target_tx["amount"] or 0),
                    "category": str(target_tx["category"] or "Other"),
                    "description": str(target_tx["description"] or ""),
                    "type": str(target_tx["type"] or "expense"),
                    "note": str(target_tx["note"] or "") if "note" in target_tx.keys() else "",
                    "is_manual_category": int(target_tx["is_manual_category"] or 0) if "is_manual_category" in target_tx.keys() else 0,
                }
                new_amt = float(act.get("amount") or target_tx["amount"] or 0)
                new_cat = str(act.get("category") or target_tx["category"] or "Other").strip()
                if new_cat not in _tb.VALID_FINANCE_CATEGORIES:
                    new_cat = str(target_tx["category"] or "Other")
                new_desc = str(act.get("description") or target_tx["description"] or "").strip()
                existing_note = target_tx["note"] if "note" in target_tx.keys() else ""
                new_note = str(act.get("note")).strip()[:300] if act.get("note") is not None else str(existing_note or "")
                new_type = str(act.get("tx_type") or target_tx["type"] or "expense").strip().lower()
                if new_type not in ("expense", "income"):
                    new_type = str(target_tx["type"] or "expense")
                c.execute(
                    "UPDATE transactions SET amount = ?, category = ?, description = ?, note = ?, type = ?, is_manual_category = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (new_amt, new_cat, new_desc, new_note, new_type, target_tx["id"]),
                )
                if act.get("category") and new_cat != old_tx_snap["category"]:
                    try:
                        learn_category_rule(new_desc or old_tx_snap["description"], new_cat, conn=conn)
                    except Exception:
                        pass
                mutated = True
                note_sfx = f" [Note: {new_note}]" if new_note else ""
                notes_out.append(f"✓ Đã sửa giao dịch #{target_tx['id']}: {int(new_amt):,} VND ({new_cat}) - {new_desc}{note_sfx}")
                _push_undo({"op": "restore_transaction", "id": int(target_tx["id"]), "old": old_tx_snap, "label": f"Giao dịch #{target_tx['id']}"})

            elif atype == "delete_transaction":
                raw_tx_id = act.get("tx_id") if act.get("tx_id") is not None else act.get("transaction_id")
                tx_id = _safe_int(raw_tx_id)
                target_tx = None
                if tx_id is not None:
                    target_tx = c.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
                if not target_tx and act.get("match_description"):
                    target_tx, is_amb = _resolve_unique_match(
                        c,
                        "SELECT * FROM transactions WHERE description LIKE ? ORDER BY id DESC LIMIT 5",
                        (f"%{str(act.get('match_description')).strip()}%",),
                        pending_choices_out,
                        "tx_id",
                        lambda r: f"#{r['id']} {int(float(r['amount'] or 0)):,}đ ({r['date']})",
                        act,
                    )
                    if is_amb:
                        continue
                if not target_tx:
                    notes_out.append(f"⚠️ Không tìm thấy giao dịch để xóa ({act.get('match_description') or tx_id or ''}).")
                    continue
                if confirm_destructive and confirm_queue_out is not None and not act.get("_confirmed"):
                    confirm_queue_out.append({
                        "action": {**act, "tx_id": int(target_tx["id"]), "_confirmed": True},
                        "summary": f"Xóa giao dịch #{target_tx['id']}: {int(float(target_tx['amount'] or 0)):,} VND ({target_tx['date']}) - {target_tx['description']}",
                    })
                    continue
                snap_tx = dict(target_tx)
                c.execute("DELETE FROM transactions WHERE id = ?", (target_tx["id"],))
                if c.rowcount > 0:
                    mutated = True
                    notes_out.append(f"Đã xóa giao dịch #{target_tx['id']}: {int(float(target_tx['amount'] or 0)):,} VND")
                    _push_undo({"op": "restore_deleted_transaction", "id": int(target_tx["id"]), "old": snap_tx, "label": snap_tx.get("description") or f"Giao dịch #{target_tx['id']}"})

            elif atype == "split_transaction":
                tx_id = _safe_int(act.get("tx_id") if act.get("tx_id") is not None else act.get("transaction_id"))
                target_tx = None
                if tx_id is not None:
                    target_tx = c.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
                if not target_tx and act.get("match_description"):
                    target_tx = c.execute(
                        "SELECT * FROM transactions WHERE description LIKE ? ORDER BY id DESC LIMIT 1",
                        (f"%{str(act.get('match_description')).strip()}%",),
                    ).fetchone()
                parts = act.get("parts") or act.get("splits") or []
                valid_parts = [p for p in (parts if isinstance(parts, list) else []) if isinstance(p, dict) and float(p.get("amount") or 0) > 0]
                if not target_tx or len(valid_parts) < 2:
                    notes_out.append("⚠️ Không đủ thông tin để tách giao dịch.")
                    continue
                orig_snap = dict(target_tx)
                first = valid_parts[0]
                f_amt = float(first.get("amount") or 0)
                f_cat = str(first.get("category") or target_tx["category"] or "Other").strip()
                if f_cat not in _tb.VALID_FINANCE_CATEGORIES:
                    f_cat = str(target_tx["category"] or "Other")
                f_desc = str(first.get("description") or target_tx["description"] or "").strip()
                c.execute(
                    "UPDATE transactions SET amount = ?, category = ?, description = ?, is_manual_category = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (f_amt, f_cat, f_desc, target_tx["id"]),
                )
                created_split_tx_ids: List[int] = []
                created_split_debt_ids: List[int] = []
                summary_parts = [f"{int(f_amt):,}đ ({f_cat})"]
                for p in valid_parts[1:]:
                    if not isinstance(p, dict):
                        continue
                    p_amt = float(p.get("amount") or 0)
                    if p_amt <= 0:
                        continue
                    p_cat = str(p.get("category") or "Other").strip()
                    if p_cat not in _tb.VALID_FINANCE_CATEGORIES:
                        p_cat = "Other"
                    p_desc = str(p.get("description") or f"{target_tx['description']} (tách)").strip()
                    p_type = str(p.get("tx_type") or target_tx["type"] or "expense").lower()
                    if p_type not in ("expense", "income", "transfer"):
                        p_type = "expense"
                    created_at_src = str(orig_snap.get("created_at") or f"{orig_snap['date']} 12:00:00")
                    c.execute(
                        "INSERT INTO transactions (date, month, week, type, amount, category, description, raw_description, note, ai_confidence, is_manual_category, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1.0, 1, ?, CURRENT_TIMESTAMP)",
                        (orig_snap["date"], orig_snap["month"], orig_snap.get("week") or "", p_type, p_amt, p_cat, p_desc, p_desc, str(p.get("note") or ""), created_at_src),
                    )
                    if c.lastrowid:
                        created_split_tx_ids.append(int(c.lastrowid))
                    if p.get("debt_person"):
                        dp_name = str(p["debt_person"]).strip()
                        dp_dir = str(p.get("debt_direction") or "owed_to_me").strip().lower()
                        if dp_dir not in ("owed_to_me", "i_owe"):
                            dp_dir = "owed_to_me"
                        c.execute(
                            "INSERT INTO debts (person, amount, direction, note, due_date, status) VALUES (?, ?, ?, ?, '', 'open')",
                            (dp_name, p_amt, dp_dir, f"Tách từ GD #{target_tx['id']}"),
                        )
                        if c.lastrowid:
                            created_split_debt_ids.append(int(c.lastrowid))
                    summary_parts.append(f"{int(p_amt):,}đ ({p_cat})")
                mutated = True
                notes_out.append(f"✂️ Đã tách giao dịch #{target_tx['id']}: " + " + ".join(summary_parts))
                _push_undo({
                    "op": "restore_split_transaction",
                    "id": int(target_tx["id"]),
                    "old": orig_snap,
                    "new_tx_ids": created_split_tx_ids,
                    "new_debt_ids": created_split_debt_ids,
                    "label": f"Tách GD #{target_tx['id']}",
                })

            elif atype == "split_group_expense":
                total_amt = float(_coerce_amount_value(act.get("total_amount") or act.get("amount") or 0) or 0)
                participants_raw = act.get("participants") or []
                if total_amt <= 0 or not isinstance(participants_raw, list) or not participants_raw:
                    continue
                g_desc = str(act.get("description") or "Chia tiền nhóm").strip()[:160]
                g_cat = str(act.get("category") or "Food").strip()
                if g_cat not in _tb.VALID_FINANCE_CATEGORIES:
                    g_cat = "Food"
                g_date = str(act.get("date") or today_str).strip()
                if not re.match(r"^\d{4}-\d{2}-\d{2}$", g_date):
                    g_date = today_str
                include_self = bool(act.get("include_self", True))

                # Resolve participants into {name, amount}
                _self_pronouns = ("me", "tôi", "toi", "mình", "self", "bản thân")
                other_shares: List[Tuple[str, float]] = []
                explicit_self_amt: Optional[float] = None
                unnamed_people: List[str] = []
                for p_item in participants_raw:
                    if isinstance(p_item, dict):
                        p_name_raw = str(p_item.get("name") or p_item.get("person") or "").strip()
                        p_amt_raw = p_item.get("amount") or p_item.get("share_amount")
                        if bool(p_item.get("is_self")) or p_name_raw.lower() in _self_pronouns:
                            include_self = True
                            if p_amt_raw is not None:
                                explicit_self_amt = float(_coerce_amount_value(p_amt_raw) or 0)
                            continue
                        if not p_name_raw:
                            continue
                        canon = resolve_entity_alias(c, p_name_raw)
                        if p_amt_raw is not None and float(_coerce_amount_value(p_amt_raw) or 0) > 0:
                            other_shares.append((canon, float(_coerce_amount_value(p_amt_raw))))
                        else:
                            unnamed_people.append(canon)
                    else:
                        p_name_raw = str(p_item or "").strip()
                        if not p_name_raw:
                            continue
                        if p_name_raw.lower() in _self_pronouns:
                            include_self = True
                            continue
                        unnamed_people.append(resolve_entity_alias(c, p_name_raw))

                if unnamed_people:
                    allocated_others = sum(amt_s for _, amt_s in other_shares)
                    rem_pool = max(0.0, total_amt - allocated_others - (explicit_self_amt or 0.0))
                    denom = len(unnamed_people) + (1 if include_self and explicit_self_amt is None else 0)
                    eq_share = round(rem_pool / max(1, denom))
                    for uname in unnamed_people:
                        other_shares.append((uname, float(eq_share)))
                    if include_self and explicit_self_amt is None:
                        my_share = max(0.0, total_amt - sum(s for _, s in other_shares))
                    else:
                        my_share = explicit_self_amt if explicit_self_amt is not None else 0.0
                else:
                    if explicit_self_amt is not None:
                        my_share = explicit_self_amt
                    elif include_self:
                        my_share = max(0.0, total_amt - sum(s for _, s in other_shares))
                    else:
                        my_share = 0.0

                raw_tx_id = act.get("tx_id") if act.get("tx_id") is not None else act.get("transaction_id")
                existing_tx_id = _safe_int(raw_tx_id)
                old_tx_snap = None
                created_tx_id = None
                created_debt_ids: List[int] = []
                split_note = f"Chia {int(total_amt):,}đ với " + ", ".join(n for n, _ in other_shares)

                if existing_tx_id is not None:
                    ex_tx = c.execute("SELECT * FROM transactions WHERE id = ?", (existing_tx_id,)).fetchone()
                    if ex_tx:
                        old_tx_snap = dict(ex_tx)
                        if my_share > 0:
                            c.execute(
                                "UPDATE transactions SET amount = ?, category = ?, note = ?, is_manual_category = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                                (my_share, g_cat, split_note[:300], int(ex_tx["id"])),
                            )
                        else:
                            c.execute(
                                "UPDATE transactions SET category = 'Refund / Excluded', note = ?, is_manual_category = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                                (split_note[:300], int(ex_tx["id"])),
                            )
                        created_tx_id = int(ex_tx["id"])
                if old_tx_snap is None and my_share > 0:
                    g_month = g_date[:7]
                    g_dt = datetime.date.fromisoformat(g_date)
                    iso_y, iso_w, _ = g_dt.isocalendar()
                    g_week = f"{iso_y}-W{iso_w:02d}"
                    now_hms = datetime.datetime.now(_tb.VN_TZ).strftime("%H:%M:%S")
                    c.execute(
                        "INSERT INTO transactions (date, month, week, type, amount, category, description, raw_description, note, ai_confidence, is_manual_category, created_at, updated_at) "
                        "VALUES (?, ?, ?, 'expense', ?, ?, ?, ?, ?, 1.0, 1, ?, CURRENT_TIMESTAMP)",
                        (g_date, g_month, g_week, my_share, g_cat, g_desc, g_desc, split_note[:300], f"{g_date} {now_hms}"),
                    )
                    if c.lastrowid:
                        created_tx_id = int(c.lastrowid)
                        if created_expenses_out is not None:
                            created_expenses_out.append({"id": created_tx_id, "amount": my_share, "category": g_cat, "description": g_desc})

                for p_name, p_share in other_shares:
                    if p_share <= 0:
                        continue
                    c.execute(
                        "INSERT INTO debts (person, amount, direction, note, due_date, status) VALUES (?, ?, 'owed_to_me', ?, '', 'open')",
                        (p_name, p_share, f"Chia tiền: {g_desc} (Tổng {int(total_amt):,}đ)"),
                    )
                    if c.lastrowid:
                        created_debt_ids.append(int(c.lastrowid))

                mutated = True
                debt_txt = ", ".join(f"{n} ({int(s):,}đ)" for n, s in other_shares)
                notes_out.append(f"🍽️ Đã chia nhóm '{g_desc}' ({int(total_amt):,}đ): phần của bạn {int(my_share):,}đ ({g_cat}); khoản thu lại: {debt_txt}")
                _push_undo({
                    "op": "restore_group_split",
                    "old_tx": old_tx_snap,
                    "new_tx_id": created_tx_id if old_tx_snap is None else None,
                    "new_debt_ids": created_debt_ids,
                    "label": f"Chia nhóm {g_desc}",
                })

            elif atype == "add_debt":
                raw_person = str(act.get("person") or "").strip()
                person = resolve_entity_alias(c, raw_person)
                amt = float(act.get("amount") or 0)
                if not person or amt <= 0:
                    continue
                direction = str(act.get("direction") or "owed_to_me").strip().lower()
                if direction not in ("owed_to_me", "i_owe"):
                    direction = "owed_to_me"
                due_d = str(act.get("due_date") or "").strip()
                note_d = str(act.get("note") or "").strip()
                ex_debt = None
                try:
                    ex_debt = c.execute(
                        """
                        SELECT id FROM debts
                        WHERE status = 'open'
                          AND LOWER(TRIM(person)) = LOWER(?)
                          AND ABS(amount - ?) < 1
                          AND direction = ?
                          AND updated_at >= datetime('now', '-10 minutes')
                        ORDER BY id DESC LIMIT 1
                        """,
                        (person, amt, direction),
                    ).fetchone()
                except Exception:
                    ex_debt = None
                if ex_debt:
                    notes_out.append(f"• Khoản vay/nợ #{ex_debt['id']}: {person} {int(amt):,} VND đã được ghi nhận.")
                    continue
                c.execute(
                    "INSERT INTO debts (person, amount, direction, note, due_date, status) VALUES (?, ?, ?, ?, ?, 'open')",
                    (person, amt, direction, note_d, due_d),
                )
                did = c.lastrowid
                mutated = True
                verb = "nợ mình" if direction == "owed_to_me" else "mình nợ"
                notes_out.append(f"+ Khoản vay/nợ #{did}: {person} ({verb}) {int(amt):,} VND")
                if did:
                    _push_undo({"op": "delete_debt", "id": int(did), "label": f"Khoản nợ {person}"})

            elif atype == "add_reminder":
                rem_content = str(act.get("content") or act.get("title") or "").strip()
                if not rem_content:
                    continue
                now_vn = datetime.datetime.now(_tb.VN_TZ)
                mins_from_now = act.get("minutes_from_now")
                remind_at_raw = str(act.get("remind_at") or "").strip()
                target_dt = None
                if mins_from_now is not None:
                    try:
                        target_dt = now_vn + datetime.timedelta(minutes=max(1, int(float(mins_from_now))))
                    except Exception:
                        target_dt = None
                if target_dt is None and remind_at_raw:
                    try:
                        if "T" in remind_at_raw or "-" in remind_at_raw:
                            dt_parsed = datetime.datetime.fromisoformat(remind_at_raw.replace("Z", "+00:00"))
                            target_dt = dt_parsed.astimezone(_tb.VN_TZ) if dt_parsed.tzinfo else dt_parsed.replace(tzinfo=_tb.VN_TZ)
                        elif ":" in remind_at_raw:
                            hh, mm = [int(x) for x in remind_at_raw[:5].split(":")]
                            target_dt = now_vn.replace(hour=hh, minute=mm, second=0, microsecond=0)
                            if target_dt <= now_vn:
                                target_dt = target_dt + datetime.timedelta(days=1)
                    except Exception:
                        target_dt = None
                if target_dt is None:
                    target_dt = now_vn + datetime.timedelta(minutes=15)
                rem_tst = int(target_dt.timestamp())
                rem_str = target_dt.strftime("%H:%M %d/%m")
                rem_chat = str(act.get("chat_id") or chat_id or "").strip()
                if not rem_chat or not rem_chat.lstrip("-").isdigit():
                    try:
                        allowed = sorted(_tb._get_allowed_chat_ids())
                        rem_chat = str(allowed[0]) if allowed else ""
                    except Exception:
                        rem_chat = ""
                c.execute(
                    "INSERT INTO telegram_reminders (chat_id, content, remind_at_tst, remind_time_str, status) VALUES (?, ?, ?, ?, 'pending')",
                    (rem_chat, rem_content, rem_tst, rem_str),
                )
                rid = c.lastrowid
                mutated = True
                notes_out.append(f"⏰ Đã đặt nhắc nhở #{rid} lúc {rem_str}: {rem_content}")
                if rid:
                    _push_undo({"op": "delete_reminder", "id": int(rid), "label": rem_content})

            elif atype == "settle_debt":
                did = _safe_int(act.get("debt_id"))
                if did is None and act.get("person"):
                    resolved_person = resolve_entity_alias(c, str(act.get("person")).strip())
                    drow, is_amb = _resolve_unique_match(
                        c,
                        "SELECT id, person, amount FROM debts WHERE status = 'open' AND person LIKE ? ORDER BY id DESC LIMIT 5",
                        (f"%{resolved_person}%",),
                        pending_choices_out,
                        "debt_id",
                        lambda r: f"#{r['id']} {r['person']} ({int(float(r['amount'] or 0)):,}đ)",
                        act,
                    )
                    if is_amb:
                        continue
                    if drow:
                        did = drow["id"]
                if did is None:
                    notes_out.append(f"⚠️ Không tìm thấy khoản nợ đang mở ({act.get('person') or act.get('debt_id') or ''}).")
                    continue
                c.execute("UPDATE debts SET status = 'settled', settled_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (int(did),))
                if c.rowcount > 0:
                    mutated = True
                    notes_out.append(f"✓ Đã tất toán khoản nợ #{int(did)}")
                    _push_undo({"op": "reopen_debt", "id": int(did), "label": f"Khoản nợ #{int(did)}"})
                else:
                    notes_out.append(f"⚠️ Không tìm thấy khoản nợ #{int(did)} để tất toán.")

            elif atype == "partial_settle_debt":
                did = _safe_int(act.get("debt_id"))
                paid_amt = float(act.get("paid_amount") or act.get("amount") or 0)
                if paid_amt <= 0:
                    continue
                drow = c.execute("SELECT * FROM debts WHERE id = ?", (did,)).fetchone() if did is not None else None
                if not drow and act.get("person"):
                    resolved_person = resolve_entity_alias(c, str(act.get("person")).strip())
                    drow = c.execute("SELECT * FROM debts WHERE status = 'open' AND person LIKE ? ORDER BY id DESC LIMIT 1", (f"%{resolved_person}%",)).fetchone()
                if not drow:
                    notes_out.append(f"⚠️ Không tìm thấy khoản nợ để trả bớt ({act.get('person') or did or ''}).")
                    continue
                old_d = dict(drow)
                cur_amt = float(old_d["amount"] or 0)
                rem_amt = cur_amt - paid_amt
                if rem_amt <= 1:
                    c.execute("UPDATE debts SET status = 'settled', settled_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (int(old_d["id"]),))
                    notes_out.append(f"✓ Đã trả đủ & tất toán khoản nợ #{old_d['id']} ({old_d['person']})")
                else:
                    add_n = str(act.get("note") or f"Đã trả {int(paid_amt):,}đ").strip()
                    new_n = (f"{old_d.get('note') or ''} | {add_n}").strip(" |")
                    c.execute(
                        "UPDATE debts SET amount = ?, note = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (rem_amt, new_n, int(old_d["id"])),
                    )
                    notes_out.append(f"✓ Đã trả {int(paid_amt):,}đ cho khoản #{old_d['id']} ({old_d['person']}), còn lại {int(rem_amt):,} VND")
                mutated = True
                _push_undo({"op": "restore_debt", "id": int(old_d["id"]), "old": old_d, "label": f"Khoản nợ #{old_d['id']}"})

            elif atype == "update_debt":
                did = _safe_int(act.get("debt_id"))
                drow = c.execute("SELECT * FROM debts WHERE id = ?", (did,)).fetchone() if did is not None else None
                if not drow and act.get("person"):
                    resolved_person = resolve_entity_alias(c, str(act.get("person")).strip())
                    drow = c.execute("SELECT * FROM debts WHERE status = 'open' AND person LIKE ? ORDER BY id DESC LIMIT 1", (f"%{resolved_person}%",)).fetchone()
                if not drow:
                    notes_out.append(f"⚠️ Không tìm thấy khoản nợ để sửa ({act.get('person') or did or ''}).")
                    continue
                old_d = dict(drow)
                raw_np = str(act.get("new_person") or act.get("person") or old_d["person"]).strip()
                n_person = resolve_entity_alias(c, raw_np) if (act.get("new_person") or act.get("person")) else old_d["person"]
                n_amt = float(act.get("amount") or old_d["amount"] or 0)
                n_dir = str(act.get("direction") or old_d["direction"]).strip().lower()
                if n_dir not in ("owed_to_me", "i_owe"):
                    n_dir = old_d["direction"]
                n_due = str(act.get("due_date") if act.get("due_date") is not None else old_d.get("due_date") or "").strip()
                n_note = str(act.get("note") if act.get("note") is not None else old_d.get("note") or "").strip()
                c.execute(
                    "UPDATE debts SET person = ?, amount = ?, direction = ?, due_date = ?, note = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (n_person, n_amt, n_dir, n_due, n_note, int(old_d["id"])),
                )
                mutated = True
                notes_out.append(f"✓ Đã cập nhật khoản nợ #{old_d['id']}: {n_person} {int(n_amt):,} VND")
                _push_undo({"op": "restore_debt", "id": int(old_d["id"]), "old": old_d, "label": f"Khoản nợ #{old_d['id']}"})

            elif atype == "delete_debt":
                did = _safe_int(act.get("debt_id"))
                drow = c.execute("SELECT * FROM debts WHERE id = ?", (did,)).fetchone() if did is not None else None
                if not drow and act.get("person"):
                    drow, is_amb = _resolve_unique_match(
                        c,
                        "SELECT * FROM debts WHERE person LIKE ? ORDER BY id DESC LIMIT 5",
                        (f"%{str(act.get('person')).strip()}%",),
                        pending_choices_out,
                        "debt_id",
                        lambda r: f"#{r['id']} {r['person']} ({int(float(r['amount'] or 0)):,}đ)",
                        act,
                    )
                    if is_amb:
                        continue
                if not drow:
                    notes_out.append("⚠️ Không tìm thấy khoản nợ để xóa.")
                    continue
                if confirm_destructive and confirm_queue_out is not None and not act.get("_confirmed"):
                    confirm_queue_out.append({
                        "action": {**act, "debt_id": int(drow["id"]), "_confirmed": True},
                        "summary": f"Xóa khoản nợ #{drow['id']}: {drow['person']} {int(float(drow['amount'] or 0)):,} VND",
                    })
                    continue
                old_d = dict(drow)
                c.execute("DELETE FROM debts WHERE id = ?", (int(old_d["id"]),))
                if c.rowcount > 0:
                    mutated = True
                    notes_out.append(f"Đã xóa khoản nợ #{old_d['id']} ({old_d['person']})")
                    _push_undo({"op": "restore_deleted_debt", "id": int(old_d["id"]), "old": old_d, "label": f"Khoản nợ {old_d['person']}"})

            elif atype == "update_calendar_event":
                ev_id = str(act.get("event_id") or "").strip()
                row_ev = c.execute("SELECT * FROM calendar_events WHERE id = ?", (ev_id,)).fetchone() if ev_id else None
                if not row_ev and act.get("title"):
                    q_title = str(act.get("title")).strip()
                    q_date = str(act.get("date") or "").strip()
                    if q_date:
                        row_ev = c.execute("SELECT * FROM calendar_events WHERE date = ? AND title LIKE ? ORDER BY start_time ASC LIMIT 1", (q_date, f"%{q_title}%")).fetchone()
                    if not row_ev:
                        row_ev = c.execute("SELECT * FROM calendar_events WHERE title LIKE ? ORDER BY date DESC LIMIT 1", (f"%{q_title}%",)).fetchone()
                if not row_ev:
                    notes_out.append(f"⚠️ Không tìm thấy sự kiện lịch để sửa ({act.get('title') or ev_id}).")
                    continue
                old_ev = dict(row_ev)
                n_title = str(act.get("new_title") or act.get("title") or old_ev["title"]).strip()
                n_date = str(act.get("new_date") or act.get("date") or old_ev["date"]).strip()[:10]
                n_st = str(act.get("start_time") or old_ev.get("start_time") or "").strip()[:5]
                n_en = str(act.get("end_time") or old_ev.get("end_time") or "").strip()[:5]
                n_loc = str(act.get("location") if act.get("location") is not None else old_ev.get("location") or "").strip()
                n_desc = str(act.get("description") if act.get("description") is not None else old_ev.get("description") or "").strip()
                scope_upd = str(act.get("scope") or "single").strip().lower()
                series_val = str(old_ev.get("series_id") or "").strip()
                if scope_upd == "series" and series_val:
                    series_rows = [dict(r) for r in c.execute("SELECT * FROM calendar_events WHERE series_id = ?", (series_val,)).fetchall()]
                    c.execute(
                        "UPDATE calendar_events SET title = ?, start_time = ?, end_time = ?, location = ?, description = ?, updated_at = CURRENT_TIMESTAMP WHERE series_id = ?",
                        (n_title, n_st, n_en, n_loc, n_desc, series_val),
                    )
                    mutated = True
                    notes_out.append(f"📅 Đã cập nhật cả chuỗi ({len(series_rows)} buổi): {n_title} ({n_st}-{n_en})")
                    _push_undo({"op": "batch", "items": [{"op": "restore_calendar_event", "id": sr["id"], "old": sr, "label": sr["title"]} for sr in series_rows], "label": f"Chuỗi {old_ev['title']}"})
                    if gcal_ops_out is not None:
                        for sr in series_rows:
                            if sr.get("google_event_id"):
                                gcal_ops_out.append({"op": "update", "google_event_id": sr["google_event_id"], "title": n_title, "date": sr["date"], "start_time": n_st, "end_time": n_en, "location": n_loc, "description": n_desc})
                else:
                    c.execute(
                        "UPDATE calendar_events SET title = ?, date = ?, start_time = ?, end_time = ?, location = ?, description = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (n_title, n_date, n_st, n_en, n_loc, n_desc, old_ev["id"]),
                    )
                    mutated = True
                    notes_out.append(f"📅 Đã cập nhật sự kiện: {n_title} ({n_date} {n_st}-{n_en})")
                    _push_undo({"op": "restore_calendar_event", "id": old_ev["id"], "old": old_ev, "label": old_ev["title"]})
                    if gcal_ops_out is not None and old_ev.get("google_event_id"):
                        gcal_ops_out.append({"op": "update", "google_event_id": old_ev["google_event_id"], "title": n_title, "date": n_date, "start_time": n_st, "end_time": n_en, "location": n_loc, "description": n_desc})

            elif atype == "delete_calendar_event":
                ev_id = str(act.get("event_id") or "").strip()
                row_ev = c.execute("SELECT * FROM calendar_events WHERE id = ?", (ev_id,)).fetchone() if ev_id else None
                if not row_ev and act.get("title"):
                    q_title = str(act.get("title")).strip()
                    q_date = str(act.get("date") or "").strip()
                    if q_date:
                        row_ev = c.execute("SELECT * FROM calendar_events WHERE date = ? AND title LIKE ? LIMIT 1", (q_date, f"%{q_title}%")).fetchone()
                    if not row_ev:
                        row_ev = c.execute("SELECT * FROM calendar_events WHERE title LIKE ? ORDER BY date DESC LIMIT 1", (f"%{q_title}%",)).fetchone()
                if not row_ev:
                    notes_out.append(f"⚠️ Không tìm thấy sự kiện lịch để xóa ({act.get('title') or ev_id}).")
                    continue
                scope_del = str(act.get("scope") or "single").strip().lower()
                if confirm_destructive and confirm_queue_out is not None and not act.get("_confirmed"):
                    scope_sfx = " (cả chuỗi)" if scope_del == "series" else ""
                    confirm_queue_out.append({
                        "action": {**act, "event_id": row_ev["id"], "_confirmed": True},
                        "summary": f"Xóa sự kiện lịch{scope_sfx}: {row_ev['title']} ({row_ev['date']} {row_ev['start_time']})",
                    })
                    continue
                old_ev = dict(row_ev)
                series_val = str(old_ev.get("series_id") or "").strip()
                if scope_del == "series" and series_val:
                    series_rows = [dict(r) for r in c.execute("SELECT * FROM calendar_events WHERE series_id = ?", (series_val,)).fetchall()]
                    c.execute("DELETE FROM calendar_events WHERE series_id = ?", (series_val,))
                    if c.rowcount > 0:
                        mutated = True
                        notes_out.append(f"🗑️ Đã xóa cả chuỗi ({len(series_rows)} buổi): {old_ev['title']}")
                        _push_undo({"op": "batch", "items": [{"op": "restore_deleted_calendar_event", "id": sr["id"], "old": sr, "label": sr["title"]} for sr in series_rows], "label": f"Chuỗi {old_ev['title']}"})
                        if gcal_ops_out is not None:
                            for sr in series_rows:
                                if sr.get("google_event_id"):
                                    gcal_ops_out.append({"op": "delete", "google_event_id": sr["google_event_id"]})
                else:
                    c.execute("DELETE FROM calendar_events WHERE id = ?", (old_ev["id"],))
                    if c.rowcount > 0:
                        mutated = True
                        notes_out.append(f"🗑️ Đã xóa sự kiện: {old_ev['title']} ({old_ev['date']})")
                        _push_undo({"op": "restore_deleted_calendar_event", "id": old_ev["id"], "old": old_ev, "label": old_ev["title"]})
                        if gcal_ops_out is not None and old_ev.get("google_event_id"):
                            gcal_ops_out.append({"op": "delete", "google_event_id": old_ev["google_event_id"]})

            elif atype == "update_exam":
                ex_id = _safe_int(act.get("exam_id"))
                row_ex = c.execute("SELECT * FROM hust_exams WHERE id = ?", (ex_id,)).fetchone() if ex_id is not None else None
                if not row_ex and (act.get("course_name") or act.get("course_code")):
                    q = str(act.get("course_name") or act.get("course_code")).strip()
                    row_ex = c.execute("SELECT * FROM hust_exams WHERE course_name LIKE ? OR course_code LIKE ? ORDER BY id DESC LIMIT 1", (f"%{q}%", f"%{q}%")).fetchone()
                if not row_ex:
                    notes_out.append("⚠️ Không tìm thấy lịch thi HUST để cập nhật.")
                    continue
                old_ex = dict(row_ex)
                n_date = str(act.get("date") or old_ex.get("date") or "").strip()[:10]
                n_st = str(act.get("start_time") or old_ex.get("start_time") or "").strip()[:5]
                n_en = str(act.get("end_time") or old_ex.get("end_time") or "").strip()[:5]
                n_loc = str(act.get("location") if act.get("location") is not None else old_ex.get("location") or "").strip()
                n_top = str(act.get("topics") if act.get("topics") is not None else old_ex.get("topics") or "").strip()
                c.execute(
                    "UPDATE hust_exams SET date = ?, start_time = ?, end_time = ?, location = ?, topics = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (n_date, n_st, n_en, n_loc, n_top, int(old_ex["id"])),
                )
                mutated = True
                notes_out.append(f"🎓 Đã cập nhật lịch thi {old_ex['course_name']}: {n_date} {n_st} • Phòng {n_loc or 'chưa rõ'}")
                _push_undo({"op": "restore_exam", "id": int(old_ex["id"]), "old": old_ex, "label": old_ex["course_name"]})

            elif atype == "delete_exam":
                ex_id = _safe_int(act.get("exam_id"))
                row_ex = c.execute("SELECT * FROM hust_exams WHERE id = ?", (ex_id,)).fetchone() if ex_id is not None else None
                if not row_ex and act.get("course_name"):
                    row_ex = c.execute("SELECT * FROM hust_exams WHERE course_name LIKE ? ORDER BY id DESC LIMIT 1", (f"%{str(act.get('course_name')).strip()}%",)).fetchone()
                if not row_ex:
                    notes_out.append("⚠️ Không tìm thấy lịch thi HUST để xóa.")
                    continue
                if confirm_destructive and confirm_queue_out is not None and not act.get("_confirmed"):
                    confirm_queue_out.append({
                        "action": {**act, "exam_id": int(row_ex["id"]), "_confirmed": True},
                        "summary": f"Xóa lịch thi: {row_ex['course_name']} ({row_ex['date']})",
                    })
                    continue
                old_ex = dict(row_ex)
                c.execute("DELETE FROM hust_exams WHERE id = ?", (int(old_ex["id"]),))
                if c.rowcount > 0:
                    mutated = True
                    notes_out.append(f"🗑️ Đã xóa lịch thi: {old_ex['course_name']}")
                    _push_undo({"op": "restore_deleted_exam", "id": int(old_ex["id"]), "old": old_ex, "label": old_ex["course_name"]})

            elif atype == "update_note":
                nid = _safe_int(act.get("note_id"))
                row_n = c.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone() if nid is not None else None
                if not row_n and act.get("title"):
                    row_n = c.execute("SELECT * FROM notes WHERE title LIKE ? ORDER BY id DESC LIMIT 1", (f"%{str(act.get('title')).strip()}%",)).fetchone()
                if not row_n:
                    notes_out.append("⚠️ Không tìm thấy ghi chú để sửa.")
                    continue
                old_n = dict(row_n)
                n_title = str(act.get("new_title") or old_n["title"]).strip()
                n_content = str(act.get("content") if act.get("content") is not None else old_n.get("content") or "").strip()
                n_cat = str(act.get("category") or old_n.get("category") or "Personal").strip()
                c.execute(
                    "UPDATE notes SET title = ?, content = ?, category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (n_title, n_content, n_cat, int(old_n["id"])),
                )
                mutated = True
                notes_out.append(f"📝 Đã cập nhật ghi chú #{old_n['id']}: {n_title}")
                _push_undo({"op": "restore_note", "id": int(old_n["id"]), "old": old_n, "label": old_n["title"]})

            elif atype == "delete_note":
                nid = _safe_int(act.get("note_id"))
                row_n = c.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone() if nid is not None else None
                if not row_n and act.get("title"):
                    row_n = c.execute("SELECT * FROM notes WHERE title LIKE ? ORDER BY id DESC LIMIT 1", (f"%{str(act.get('title')).strip()}%",)).fetchone()
                if not row_n:
                    notes_out.append("⚠️ Không tìm thấy ghi chú để xóa.")
                    continue
                if confirm_destructive and confirm_queue_out is not None and not act.get("_confirmed"):
                    confirm_queue_out.append({
                        "action": {**act, "note_id": int(row_n["id"]), "_confirmed": True},
                        "summary": f"Xóa ghi chú #{row_n['id']}: {row_n['title']}",
                    })
                    continue
                old_n = dict(row_n)
                c.execute("DELETE FROM notes WHERE id = ?", (int(old_n["id"]),))
                if c.rowcount > 0:
                    mutated = True
                    notes_out.append(f"🗑️ Đã xóa ghi chú: {old_n['title']}")
                    _push_undo({"op": "restore_deleted_note", "id": int(old_n["id"]), "old": old_n, "label": old_n["title"]})

            elif atype == "log_health":
                d_raw = str(act.get("date") or today_str).strip() or today_str
                d_iso, _, _ = _tb.parse_vietnamese_date(d_raw)
                ex_h = c.execute("SELECT * FROM health_metrics WHERE date = ?", (d_iso,)).fetchone()
                cur_h = dict(ex_h) if ex_h else {}
                steps_v = int(float(act["steps"])) if act.get("steps") is not None else int(cur_h.get("steps") or 0)
                sleep_v = int(float(act["sleep_minutes"])) if act.get("sleep_minutes") is not None else int(cur_h.get("sleep_minutes") or 0)
                bed_v = str(act.get("bed_time") or cur_h.get("bed_time") or "").strip()
                wake_v = str(act.get("wake_time") or cur_h.get("wake_time") or "").strip()
                rhr_v = int(float(act["resting_hr"])) if act.get("resting_hr") is not None else int(cur_h.get("resting_hr") or 0)
                cal_v = float(act["active_calories"]) if act.get("active_calories") is not None else float(cur_h.get("active_calories") or 0)
                dist_v = float(act["distance_km"]) if act.get("distance_km") is not None else float(cur_h.get("distance_km") or 0)
                work_v = int(float(act["workout_minutes"])) if act.get("workout_minutes") is not None else int(cur_h.get("workout_minutes") or 0)
                water_v = int(float(act["water_ml"])) if act.get("water_ml") is not None else int(cur_h.get("water_ml") or 0)
                if ex_h:
                    c.execute(
                        "UPDATE health_metrics SET steps=?, sleep_minutes=?, bed_time=?, wake_time=?, resting_hr=?, active_calories=?, distance_km=?, workout_minutes=?, water_ml=?, updated_at=CURRENT_TIMESTAMP WHERE date=?",
                        (steps_v, sleep_v, bed_v, wake_v, rhr_v, cal_v, dist_v, work_v, water_v, d_iso),
                    )
                else:
                    c.execute(
                        "INSERT INTO health_metrics (date, steps, sleep_minutes, bed_time, wake_time, resting_hr, active_calories, distance_km, workout_minutes, water_ml, source) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'telegram')",
                        (d_iso, steps_v, sleep_v, bed_v, wake_v, rhr_v, cal_v, dist_v, work_v, water_v),
                    )
                mutated = True
                notes_out.append(f"❤️ Đã cập nhật chỉ số sức khỏe ({d_iso}): {steps_v:,} bước, {sleep_v}p ngủ, {dist_v} km, {water_v} ml nước")

            elif atype == "save_alias":
                al_str = str(act.get("alias") or "").strip()
                canon_str = str(act.get("canonical_name") or "").strip()
                etype = str(act.get("entity_type") or "person").strip().lower()
                if etype not in ("person", "merchant"):
                    etype = "person"
                al_notes = str(act.get("notes") or "").strip()
                if not al_str or not canon_str:
                    continue
                try:
                    c.execute(
                        """
                        INSERT INTO entity_aliases (alias, canonical_name, entity_type, notes, updated_at)
                        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                        ON CONFLICT(alias) DO UPDATE SET
                            canonical_name = excluded.canonical_name,
                            entity_type = excluded.entity_type,
                            notes = excluded.notes,
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        (al_str, canon_str, etype, al_notes),
                    )
                    mutated = True
                    notes_out.append(f"🔗 Đã ghi nhớ biệt danh: '{al_str}' → {canon_str} ({etype})")
                except Exception as exc:
                    notes_out.append(f"⚠️ Chưa lưu được biệt danh '{al_str}': {exc}")

            elif atype == "set_persona":
                norm_mode = _normalize_persona_mode(str(act.get("mode") or ""))
                if not norm_mode:
                    continue
                c.execute(
                    "INSERT INTO settings (key, value) VALUES ('ai_persona_mode', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (norm_mode,),
                )
                mutated = True
                label_map = {
                    "warm": "Ấm áp & Đồng hành (Warm)",
                    "concise": "Ngắn gọn & Thực dụng (Concise)",
                    "strict_coach": "Kỷ luật & Thẳng thắn (Strict Coach)",
                }
                notes_out.append(f"🎭 Đã đổi phong cách trợ lý sang: {label_map.get(norm_mode, norm_mode)}")

            elif atype == "add_calendar_event":
                import secrets as _sec_cal
                ev_title = str(act.get("title") or "").strip()[:160]
                if not ev_title:
                    continue
                raw_date = str(act.get("date") or "").strip()
                raw_start = str(act.get("start") or act.get("start_time") or "").strip()
                raw_end = str(act.get("end") or act.get("end_time") or "").strip()
                if not raw_date and len(raw_start) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", raw_start):
                    raw_date = raw_start[:10]
                ev_date, _, _ = _tb.parse_vietnamese_date(raw_date or today_str)
                st_hhmm = raw_start[11:16] if ("T" in raw_start and len(raw_start) >= 16) else (raw_start[:5] if ":" in raw_start else "09:00")
                en_hhmm = raw_end[11:16] if ("T" in raw_end and len(raw_end) >= 16) else (raw_end[:5] if ":" in raw_end else "")
                if not en_hhmm and _hhmm_to_minutes(st_hhmm) is not None:
                    em = min(23 * 60 + 59, _hhmm_to_minutes(st_hhmm) + 60)
                    en_hhmm = f"{em // 60:02d}:{em % 60:02d}"
                ev_loc = str(act.get("location") or "").strip()
                ev_desc = str(act.get("description") or "").strip()
                repeat_w = 1
                if act.get("repeat_weeks") is not None:
                    repeat_w = max(1, min(16, int(float(act["repeat_weeks"]))))
                elif act.get("repeat_weekly"):
                    repeat_w = 4

                base_d = datetime.date.fromisoformat(ev_date)
                created_cal_ids: List[str] = []
                conflict_msgs: List[str] = []
                series_id = f"ser:{_sec_cal.token_hex(4)}" if repeat_w > 1 else ""
                try:
                    cal_cols_set = {str(r[1]) for r in c.execute("PRAGMA table_info(calendar_events)").fetchall()}
                except Exception:
                    cal_cols_set = set()
                has_series_col = "series_id" in cal_cols_set
                for wk in range(repeat_w):
                    occ_d = (base_d + datetime.timedelta(days=7 * wk)).isoformat()
                    if wk == 0:
                        conflict_msgs = check_calendar_time_conflicts(c, occ_d, st_hhmm, en_hhmm)
                    ev_id = f"local:{occ_d}:{_sec_cal.token_hex(4)}"
                    if has_series_col:
                        c.execute(
                            "INSERT INTO calendar_events (id, google_event_id, date, start_time, end_time, all_day, title, location, description, synced_to_google, series_id, updated_at) "
                            "VALUES (?, '', ?, ?, ?, 0, ?, ?, ?, 0, ?, CURRENT_TIMESTAMP)",
                            (ev_id, occ_d, st_hhmm, en_hhmm, ev_title, ev_loc, ev_desc, series_id),
                        )
                    else:
                        c.execute(
                            "INSERT INTO calendar_events (id, google_event_id, date, start_time, end_time, all_day, title, location, description, synced_to_google, updated_at) "
                            "VALUES (?, '', ?, ?, ?, 0, ?, ?, ?, 0, CURRENT_TIMESTAMP)",
                            (ev_id, occ_d, st_hhmm, en_hhmm, ev_title, ev_loc, ev_desc),
                        )
                    created_cal_ids.append(ev_id)
                    if gcal_ops_out is not None:
                        gcal_ops_out.append({
                            "op": "create",
                            "event_id": ev_id,
                            "title": ev_title,
                            "date": occ_d,
                            "start_time": st_hhmm,
                            "end_time": en_hhmm,
                            "start": f"{occ_d}T{st_hhmm}:00+07:00",
                            "end": f"{occ_d}T{en_hhmm}:00+07:00",
                            "location": ev_loc,
                            "description": ev_desc,
                        })
                mutated = True
                rep_sfx = f" (lặp {repeat_w} tuần)" if repeat_w > 1 else ""
                conf_sfx = f" ⚠️ Trùng lịch với: {', '.join(conflict_msgs[:2])}" if conflict_msgs else ""
                notes_out.append(f"📅 Đã thêm lịch: {ev_title} ({ev_date} {st_hhmm}–{en_hhmm}){rep_sfx}{conf_sfx}")
                _push_undo({"op": "delete_calendar_events", "ids": created_cal_ids, "label": ev_title})

            elif atype == "batch_add_calendar_events":
                import secrets as _sec_bcal
                ev_list = act.get("events") or []
                created_ids: List[str] = []
                conflicts_all: List[str] = []
                for ev in ev_list[:20]:
                    if not isinstance(ev, dict) or not str(ev.get("title") or "").strip():
                        continue
                    t_s = str(ev.get("title")).strip()[:160]
                    d_s = str(ev.get("date") or today_str)[:10]
                    st_s = str(ev.get("start_time") or "19:30")[:5]
                    en_s = str(ev.get("end_time") or "21:00")[:5]
                    loc_s = str(ev.get("location") or "").strip()
                    desc_s = str(ev.get("description") or "").strip()
                    cfs = check_calendar_time_conflicts(c, d_s, st_s, en_s)
                    if cfs:
                        conflicts_all.append(f"{d_s} {st_s}: {cfs[0]}")
                    ev_id = f"study:{d_s}:{_sec_bcal.token_hex(4)}"
                    c.execute(
                        "INSERT INTO calendar_events (id, google_event_id, date, start_time, end_time, all_day, title, location, description, synced_to_google, updated_at) "
                        "VALUES (?, '', ?, ?, ?, 0, ?, ?, ?, 0, CURRENT_TIMESTAMP)",
                        (ev_id, d_s, st_s, en_s, t_s, loc_s, desc_s),
                    )
                    created_ids.append(ev_id)
                    if gcal_ops_out is not None:
                        gcal_ops_out.append({
                            "op": "create",
                            "event_id": ev_id,
                            "title": t_s,
                            "date": d_s,
                            "start_time": st_s,
                            "end_time": en_s,
                            "start": f"{d_s}T{st_s}:00+07:00",
                            "end": f"{d_s}T{en_s}:00+07:00",
                            "location": loc_s,
                            "description": desc_s,
                        })
                if created_ids:
                    mutated = True
                    c_sfx = f" (⚠️ Trùng nhẹ: {'; '.join(conflicts_all[:2])})" if conflicts_all else ""
                    notes_out.append(f"📅 Đã xếp {len(created_ids)} buổi vào Lịch.{c_sfx}")
                    _push_undo({"op": "delete_calendar_events", "ids": created_ids, "label": f"{len(created_ids)} buổi học"})

        if mutated:
            conn.commit()
    finally:
        conn.close()

    return mutated, notes_out


def _apply_single_undo_item(conn: Any, item: Dict[str, Any], reverted: List[str], _tb: Any) -> None:
    """Applies a single undo operation against an open DB connection."""
    op = str(item.get("op") or "")
    oid = item.get("id")
    lbl = str(item.get("label") or f"#{oid}")
    if op == "batch" and isinstance(item.get("items"), list):
        for sub in reversed(item["items"]):
            if isinstance(sub, dict):
                _apply_single_undo_item(conn, sub, reverted, _tb)
    elif op == "delete_calendar_events":
        for cid in (item.get("ids") or []):
            conn.execute("DELETE FROM calendar_events WHERE id = ?", (str(cid),))
        reverted.append(f"Đã xóa lịch: {lbl}")
    elif op == "restore_group_split":
        old_tx = item.get("old_tx")
        if isinstance(old_tx, dict) and old_tx.get("id") is not None:
            try:
                conn.execute(
                    "UPDATE transactions SET amount = ?, category = ?, description = ?, type = ?, note = ?, is_manual_category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (old_tx.get("amount"), old_tx.get("category"), old_tx.get("description"), old_tx.get("type"), old_tx.get("note") or "", int(old_tx.get("is_manual_category") or 0), int(old_tx["id"])),
                )
            except Exception:
                conn.execute(
                    "UPDATE transactions SET amount = ?, category = ?, description = ?, type = ?, is_manual_category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (old_tx.get("amount"), old_tx.get("category"), old_tx.get("description"), old_tx.get("type"), int(old_tx.get("is_manual_category") or 0), int(old_tx["id"])),
                )
        if item.get("new_tx_id") is not None:
            conn.execute("DELETE FROM transactions WHERE id = ?", (int(item["new_tx_id"]),))
        for nd_id in (item.get("new_debt_ids") or []):
            conn.execute("DELETE FROM debts WHERE id = ?", (int(nd_id),))
        reverted.append(f"Đã hoàn tác {lbl}")
    elif op == "delete_todo" and oid is not None:
        conn.execute("DELETE FROM todos WHERE id = ?", (int(oid),))
        reverted.append(f"Đã hủy task: {lbl}")
    elif op == "reopen_todo" and oid is not None:
        conn.execute("UPDATE todos SET status = 'pending', completed_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (int(oid),))
        reverted.append(f"Đã mở lại: {lbl}")
    elif op == "delete_transaction" and oid is not None:
        conn.execute("DELETE FROM transactions WHERE id = ?", (int(oid),))
        reverted.append(f"Đã xóa giao dịch #{oid}")
    elif op == "delete_debt" and oid is not None:
        conn.execute("DELETE FROM debts WHERE id = ?", (int(oid),))
        reverted.append(f"Đã xóa {lbl}")
    elif op == "delete_reminder" and oid is not None:
        conn.execute("DELETE FROM telegram_reminders WHERE id = ?", (int(oid),))
        reverted.append(f"Đã hủy nhắc nhở: {lbl}")
    elif op == "delete_exam" and oid is not None:
        conn.execute("DELETE FROM hust_exams WHERE id = ?", (int(oid),))
        if item.get("cal_id"):
            conn.execute("DELETE FROM calendar_events WHERE id = ?", (str(item["cal_id"]),))
        reverted.append(f"Đã hủy lịch thi: {lbl}")
    elif op == "uncheck_habit" and oid is not None:
        h_date = str(item.get("date") or _tb._get_vn_today().isoformat())
        cur = conn.execute("DELETE FROM habit_logs WHERE habit_id = ? AND date = ?", (int(oid), h_date))
        if cur.rowcount > 0:
            conn.execute("UPDATE habits SET streak = MAX(0, streak - 1), updated_at = CURRENT_TIMESTAMP WHERE id = ?", (int(oid),))
        reverted.append(f"Đã bỏ tick: {lbl}")
    elif op == "restore_todo" and oid is not None and isinstance(item.get("old"), dict):
        old = item["old"]
        conn.execute(
            "UPDATE todos SET title = ?, due_date = ?, priority = ?, status = ?, category = ?, completed_at = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (old.get("title"), old.get("due_date"), old.get("priority"), old.get("status"), old.get("category"), old.get("completed_at"), int(oid)),
        )
        reverted.append(f"Đã khôi phục: {lbl}")
    elif op == "restore_transaction" and oid is not None and isinstance(item.get("old"), dict):
        old = item["old"]
        try:
            conn.execute(
                "UPDATE transactions SET amount = ?, category = ?, description = ?, type = ?, note = ?, is_manual_category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (old.get("amount"), old.get("category"), old.get("description"), old.get("type"), old.get("note") or "", int(old.get("is_manual_category") or 0), int(oid)),
            )
        except Exception:
            conn.execute(
                "UPDATE transactions SET amount = ?, category = ?, description = ?, type = ?, is_manual_category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (old.get("amount"), old.get("category"), old.get("description"), old.get("type"), int(old.get("is_manual_category") or 0), int(oid)),
            )
        reverted.append(f"Đã khôi phục: {lbl}")
    elif op == "restore_deleted_todo" and isinstance(item.get("old"), dict):
        old = item["old"]
        conn.execute(
            "INSERT OR IGNORE INTO todos (id, title, description, due_date, priority, status, category, pomodoro_est, pomodoro_done, recurrence, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (old.get("id"), old.get("title"), old.get("description") or "", old.get("due_date"), old.get("priority") or "normal", old.get("status") or "pending", old.get("category") or "Personal", int(old.get("pomodoro_est") or 1), int(old.get("pomodoro_done") or 0), old.get("recurrence") or "none", old.get("created_at")),
        )
        reverted.append(f"Đã khôi phục task: {lbl}")
    elif op == "restore_deleted_transaction" and isinstance(item.get("old"), dict):
        old = item["old"]
        try:
            conn.execute(
                "INSERT OR IGNORE INTO transactions (id, date, month, week, type, amount, category, description, raw_description, note, ref_no, balance, ai_confidence, is_manual_category, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (old.get("id"), old.get("date"), old.get("month"), old.get("week"), old.get("type"), old.get("amount"), old.get("category"), old.get("description"), old.get("raw_description"), old.get("note") or "", old.get("ref_no"), old.get("balance"), old.get("ai_confidence") or 0.9, int(old.get("is_manual_category") or 0), old.get("created_at")),
            )
        except Exception:
            conn.execute(
                "INSERT OR IGNORE INTO transactions (id, date, month, week, type, amount, category, description, raw_description, ref_no, balance, ai_confidence, is_manual_category, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (old.get("id"), old.get("date"), old.get("month"), old.get("week"), old.get("type"), old.get("amount"), old.get("category"), old.get("description"), old.get("raw_description"), old.get("ref_no"), old.get("balance"), old.get("ai_confidence") or 0.9, int(old.get("is_manual_category") or 0), old.get("created_at")),
            )
        reverted.append(f"Đã khôi phục giao dịch: {lbl}")
    elif op == "reopen_debt" and oid is not None:
        conn.execute("UPDATE debts SET status = 'open', settled_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (int(oid),))
        reverted.append(f"Đã mở lại: {lbl}")
    elif op == "restore_debt" and oid is not None and isinstance(item.get("old"), dict):
        old = item["old"]
        conn.execute(
            "UPDATE debts SET person = ?, amount = ?, direction = ?, due_date = ?, note = ?, status = ?, settled_at = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (old.get("person"), old.get("amount"), old.get("direction") or "owed_to_me", old.get("due_date") or "", old.get("note") or "", old.get("status") or "open", old.get("settled_at"), int(oid)),
        )
        reverted.append(f"Đã khôi phục: {lbl}")
    elif op == "restore_deleted_debt" and isinstance(item.get("old"), dict):
        old = item["old"]
        conn.execute(
            "INSERT OR IGNORE INTO debts (id, person, amount, direction, note, due_date, status, settled_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (old.get("id"), old.get("person"), old.get("amount"), old.get("direction") or "owed_to_me", old.get("note") or "", old.get("due_date") or "", old.get("status") or "open", old.get("settled_at")),
        )
        reverted.append(f"Đã khôi phục: {lbl}")
    elif op == "restore_split_transaction" and oid is not None and isinstance(item.get("old"), dict):
        old = item["old"]
        try:
            conn.execute(
                "UPDATE transactions SET amount = ?, category = ?, description = ?, type = ?, note = ?, is_manual_category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (old.get("amount"), old.get("category"), old.get("description"), old.get("type"), old.get("note") or "", int(old.get("is_manual_category") or 0), int(oid)),
            )
        except Exception:
            conn.execute(
                "UPDATE transactions SET amount = ?, category = ?, description = ?, type = ?, is_manual_category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (old.get("amount"), old.get("category"), old.get("description"), old.get("type"), int(old.get("is_manual_category") or 0), int(oid)),
            )
        for ntx_id in (item.get("new_tx_ids") or []):
            conn.execute("DELETE FROM transactions WHERE id = ?", (int(ntx_id),))
        for nd_id in (item.get("new_debt_ids") or []):
            conn.execute("DELETE FROM debts WHERE id = ?", (int(nd_id),))
        reverted.append(f"Đã hoàn tác tách giao dịch #{oid}")
    elif op == "restore_calendar_event" and oid is not None and isinstance(item.get("old"), dict):
        old = item["old"]
        conn.execute(
            "UPDATE calendar_events SET title = ?, date = ?, start_time = ?, end_time = ?, location = ?, description = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (old.get("title"), old.get("date"), old.get("start_time") or "", old.get("end_time") or "", old.get("location") or "", old.get("description") or "", str(oid)),
        )
        reverted.append(f"Đã khôi phục lịch: {lbl}")
    elif op == "restore_deleted_calendar_event" and isinstance(item.get("old"), dict):
        old = item["old"]
        conn.execute(
            "INSERT OR IGNORE INTO calendar_events (id, google_event_id, date, start_time, end_time, all_day, title, location, description, synced_to_google, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (old.get("id"), old.get("google_event_id") or "", old.get("date"), old.get("start_time") or "", old.get("end_time") or "", int(old.get("all_day") or 0), old.get("title"), old.get("location") or "", old.get("description") or "", int(old.get("synced_to_google") or 0)),
        )
        reverted.append(f"Đã khôi phục lịch: {lbl}")
    elif op == "restore_exam" and oid is not None and isinstance(item.get("old"), dict):
        old = item["old"]
        conn.execute(
            "UPDATE hust_exams SET date = ?, start_time = ?, end_time = ?, location = ?, topics = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (old.get("date") or "", old.get("start_time") or "", old.get("end_time") or "", old.get("location") or "", old.get("topics") or "", int(oid)),
        )
        reverted.append(f"Đã khôi phục lịch thi: {lbl}")
    elif op == "restore_deleted_exam" and isinstance(item.get("old"), dict):
        old = item["old"]
        conn.execute(
            "INSERT OR IGNORE INTO hust_exams (id, course_code, course_name, exam_type, date, start_time, end_time, location, topics, notes, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (old.get("id"), old.get("course_code") or "", old.get("course_name"), old.get("exam_type") or "midterm", old.get("date") or "", old.get("start_time") or "", old.get("end_time") or "", old.get("location") or "", old.get("topics") or "", old.get("notes") or "", old.get("source") or "telegram"),
        )
        reverted.append(f"Đã khôi phục lịch thi: {lbl}")
    elif op == "restore_note" and oid is not None and isinstance(item.get("old"), dict):
        old = item["old"]
        conn.execute(
            "UPDATE notes SET title = ?, content = ?, category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (old.get("title"), old.get("content") or "", old.get("category") or "Personal", int(oid)),
        )
        reverted.append(f"Đã khôi phục ghi chú: {lbl}")
    elif op == "restore_deleted_note" and isinstance(item.get("old"), dict):
        old = item["old"]
        conn.execute(
            "INSERT OR IGNORE INTO notes (id, title, content, category, is_pinned, color, updated_at) VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (old.get("id"), old.get("title"), old.get("content") or "", old.get("category") or "Personal", int(old.get("is_pinned") or 0), old.get("color") or "#FFF9F6"),
        )
        reverted.append(f"Đã khôi phục ghi chú: {lbl}")


def batch_save_items(conn: Any, items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Saves selected OCR/Syllabus batch items (todo/calendar_event/exam) into DB (#41)."""
    import secrets as _sec_bs
    saved_todos = 0
    saved_events = 0
    saved_exams = 0
    notes: List[str] = []
    for it in (items or []):
        if not isinstance(it, dict):
            continue
        kind = str(it.get("kind") or it.get("type") or "todo").strip().lower()
        title = str(it.get("title") or it.get("course_name") or "").strip()[:180]
        if not title:
            continue
        d_s = str(it.get("date") or it.get("due_date") or "").strip()[:10]
        if kind in ("exam", "hust_exam"):
            conn.execute(
                "INSERT INTO hust_exams (course_code, course_name, exam_type, date, start_time, end_time, location, topics, notes, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'upload_batch')",
                (
                    str(it.get("course_code") or "").strip(),
                    title,
                    str(it.get("exam_type") or "final").strip(),
                    d_s,
                    str(it.get("start_time") or "")[:5],
                    str(it.get("end_time") or "")[:5],
                    str(it.get("location") or "").strip(),
                    str(it.get("topics") or "").strip(),
                    str(it.get("notes") or "").strip(),
                ),
            )
            saved_exams += 1
            notes.append(f"📝 Lịch thi: {title} ({d_s})")
        elif kind in ("calendar", "calendar_event", "event", "schedule"):
            ev_id = f"batch:{d_s or 'nd'}:{_sec_bs.token_hex(4)}"
            st_s = str(it.get("start_time") or "09:00")[:5]
            en_s = str(it.get("end_time") or "10:30")[:5]
            conn.execute(
                "INSERT INTO calendar_events (id, google_event_id, date, start_time, end_time, all_day, title, location, description, synced_to_google, updated_at) "
                "VALUES (?, '', ?, ?, ?, 0, ?, ?, ?, 0, CURRENT_TIMESTAMP)",
                (ev_id, d_s or datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date().isoformat(), st_s, en_s, title, str(it.get("location") or ""), str(it.get("description") or "")),
            )
            saved_events += 1
            notes.append(f"📅 Sự kiện: {title} ({d_s} {st_s})")
        else:
            conn.execute(
                "INSERT INTO todos (title, due_date, priority, status, category) VALUES (?, ?, ?, 'pending', ?)",
                (
                    title,
                    d_s,
                    str(it.get("priority") or "normal"),
                    _normalize_todo_category(str(it.get("category") or "Study"))[0],
                ),
            )
            saved_todos += 1
            notes.append(f"✅ Việc cần làm: {title}" + (f" (hạn {d_s})" if d_s else ""))
    total = saved_todos + saved_events + saved_exams
    if total > 0:
        conn.commit()
    return {
        "saved_count": total,
        "todos": saved_todos,
        "events": saved_events,
        "exams": saved_exams,
        "notes": notes,
    }


def execute_undo_ops(undo_ops: List[Dict[str, Any]]) -> str:
    """Reverse recorded bot actions in DB and return plain-text Vietnamese summary."""
    if not undo_ops:
        return "Không có thao tác nào để hoàn tác."
    import app.ai.telegram_bot as _tb

    conn = _tb.get_db_connection()
    reverted: List[str] = []
    try:
        for item in reversed(undo_ops):
            if isinstance(item, dict):
                _apply_single_undo_item(conn, item, reverted, _tb)
        conn.commit()
    finally:
        conn.close()
    if not reverted:
        return "Không có thay đổi nào được hoàn tác."
    return "↩️ Đã hoàn tác:\n• " + "\n• ".join(reverted)
