import datetime
import re
from typing import Any, Dict, List, Optional, Tuple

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


def _execute_bot_actions(
    actions: List[Dict[str, Any]],
    created_expenses_out: Optional[List[Dict[str, Any]]] = None,
    created_todos_out: Optional[List[Dict[str, Any]]] = None,
    user_text: str = "",
    undo_ops_out: Optional[List[Dict[str, Any]]] = None,
    chat_id: str = "",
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
                todo_id = act.get("todo_id")
                if todo_id is None and act.get("title"):
                    row_td = c.execute(
                        "SELECT id FROM todos WHERE status != 'completed' AND title LIKE ? ORDER BY id DESC LIMIT 1",
                        (f"%{str(act.get('title')).strip()}%",),
                    ).fetchone()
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
                todo_id = act.get("todo_id")
                row_td = None
                if todo_id is not None:
                    row_td = c.execute("SELECT * FROM todos WHERE id = ?", (int(todo_id),)).fetchone()
                if not row_td and act.get("title"):
                    row_td = c.execute(
                        "SELECT * FROM todos WHERE title LIKE ? ORDER BY id DESC LIMIT 1",
                        (f"%{str(act.get('title')).strip()}%",),
                    ).fetchone()
                if not row_td:
                    notes_out.append(f"⚠️ Không tìm thấy task để xóa ({act.get('title') or act.get('todo_id') or ''}).")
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
                habit_id = act.get("habit_id")
                if habit_id is None and act.get("habit_name"):
                    hrow = c.execute(
                        "SELECT id FROM habits WHERE name LIKE ? ORDER BY id ASC LIMIT 1",
                        (f"%{str(act.get('habit_name')).strip()}%",),
                    ).fetchone()
                    if hrow:
                        habit_id = hrow["id"]
                if habit_id is None:
                    notes_out.append(f"⚠️ Không tìm thấy thói quen để tick ({act.get('habit_name') or act.get('habit_id') or ''}).")
                    continue
                hid = int(habit_id)
                c.execute("DELETE FROM deleted_records WHERE table_name = 'habit_logs' AND record_uid LIKE ?", (f"%||{today_str}",))
                c.execute("INSERT OR IGNORE INTO habit_logs (habit_id, date, status) VALUES (?, ?, 1)", (hid, today_str))
                if c.rowcount > 0:
                    c.execute("UPDATE habits SET streak = streak + 1, best_streak = MAX(best_streak, streak + 1), updated_at = CURRENT_TIMESTAMP WHERE id = ?", (hid,))
                    mutated = True
                    notes_out.append(f"Checked in habit #{hid}")
                    _push_undo({"op": "uncheck_habit", "id": hid, "date": today_str, "label": f"Thói quen #{hid}"})

            elif atype == "uncheck_habit":
                hid = act.get("habit_id")
                if hid is None and act.get("habit_name"):
                    hrow = c.execute(
                        "SELECT id FROM habits WHERE name LIKE ? ORDER BY id ASC LIMIT 1",
                        (f"%{str(act.get('habit_name')).strip()}%",),
                    ).fetchone()
                    if hrow:
                        hid = hrow["id"]
                if hid is None:
                    notes_out.append(f"⚠️ Không tìm thấy thói quen để bỏ tick ({act.get('habit_name') or act.get('habit_id') or ''}).")
                    continue
                c.execute("DELETE FROM habit_logs WHERE habit_id = ? AND date = ?", (int(hid), today_str))
                if c.rowcount > 0:
                    c.execute("UPDATE habits SET streak = MAX(0, streak - 1), updated_at = CURRENT_TIMESTAMP WHERE id = ?", (int(hid),))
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
                if tx_type not in ("expense", "income"):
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

            elif atype == "save_memory":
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
                if existing_ex:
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
                            existing_ex["id"],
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

                if len(date_str) == 10:
                    try:
                        datetime.date.fromisoformat(date_str)
                        cal_title = f"Thi {type_label}: {course_name}" + (f" ({course_code})" if course_code else "")
                        ex_cal = c.execute(
                            "SELECT id FROM calendar_events WHERE date = ? AND title = ?",
                            (date_str, cal_title),
                        ).fetchone()
                        if not ex_cal:
                            cal_desc = f"Lịch thi {type_label}" + (f". Kiến thức: {topics}" if topics else "")
                            c.execute(
                                """
                                INSERT INTO calendar_events (title, description, date, start_time, end_time, location, category, color, is_all_day, reminder_minutes)
                                VALUES (?, ?, ?, ?, ?, ?, 'Study', '#B34E06', ?, 30)
                                """,
                                (cal_title, cal_desc, date_str, start_time or "08:00", end_time or start_time or "09:30", location, 0 if start_time else 1),
                            )
                    except Exception:
                        pass

                mutated = True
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
                for num_tok in re.findall(r"\b(\d{1,3}(?:[.,]\d{3})+|\d+)\b", user_text or ""):
                    try:
                        clean_num = float(num_tok.replace(".", "").replace(",", ""))
                    except Exception:
                        continue
                    if 1 <= clean_num <= 999:
                        amt_candidates.append(clean_num * 1000.0)
                    elif clean_num >= 1000:
                        amt_candidates.append(clean_num)

                target_tx = None
                if tx_id is not None:
                    cand_by_id = c.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
                    if cand_by_id:
                        desc_ok = (not match_desc) or (match_desc.lower() in str(cand_by_id["description"] or "").lower())
                        id_explicitly_cited = f"#{tx_id}" in (user_text or "") or str(tx_id) in re.findall(r"\b\d+\b", user_text or "")
                        cand_amt = float(cand_by_id["amount"] or 0)
                        req_amt = float(act.get("amount") or 0)
                        req_mismatch = req_amt > 0 and abs(cand_amt - req_amt) > max(1000.0, req_amt * 0.5)
                        hint_mismatch = bool(amt_candidates) and all(abs(cand_amt - h) >= 1.0 for h in amt_candidates)
                        if desc_ok and (id_explicitly_cited or (not req_mismatch and not hint_mismatch)):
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
                mutated = True
                note_sfx = f" [Note: {new_note}]" if new_note else ""
                notes_out.append(f"✓ Đã sửa giao dịch #{target_tx['id']}: {int(new_amt):,} VND ({new_cat}) - {new_desc}{note_sfx}")
                _push_undo({"op": "restore_transaction", "id": int(target_tx["id"]), "old": old_tx_snap, "label": f"Giao dịch #{target_tx['id']}"})

            elif atype == "delete_transaction":
                raw_tx_id = act.get("tx_id")
                tx_id = int(str(raw_tx_id).strip()) if (raw_tx_id is not None and str(raw_tx_id).strip().isdigit()) else None
                target_tx = None
                if tx_id is not None:
                    target_tx = c.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
                if not target_tx and act.get("match_description"):
                    target_tx = c.execute(
                        "SELECT * FROM transactions WHERE description LIKE ? ORDER BY id DESC LIMIT 1",
                        (f"%{str(act.get('match_description')).strip()}%",),
                    ).fetchone()
                if not target_tx:
                    notes_out.append(f"⚠️ Không tìm thấy giao dịch để xóa ({act.get('match_description') or tx_id or ''}).")
                    continue
                snap_tx = dict(target_tx)
                c.execute("DELETE FROM transactions WHERE id = ?", (target_tx["id"],))
                if c.rowcount > 0:
                    mutated = True
                    notes_out.append(f"Đã xóa giao dịch #{target_tx['id']}: {int(float(target_tx['amount'] or 0)):,} VND")
                    _push_undo({"op": "restore_deleted_transaction", "id": int(target_tx["id"]), "old": snap_tx, "label": snap_tx.get("description") or f"Giao dịch #{target_tx['id']}"})

            elif atype == "add_debt":
                person = str(act.get("person") or "").strip()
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
                if not rem_chat:
                    try:
                        allowed = _tb._get_allowed_chat_ids()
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
                did = act.get("debt_id")
                if did is None and act.get("person"):
                    drow = c.execute(
                        "SELECT id FROM debts WHERE status = 'open' AND person LIKE ? ORDER BY id DESC LIMIT 1",
                        (f"%{str(act.get('person')).strip()}%",),
                    ).fetchone()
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

        if mutated:
            conn.commit()
    finally:
        conn.close()

    return mutated, notes_out


def execute_undo_ops(undo_ops: List[Dict[str, Any]]) -> str:
    """Reverse recorded bot actions in DB and return plain-text Vietnamese summary."""
    if not undo_ops:
        return "Không có thao tác nào để hoàn tác."
    import app.ai.telegram_bot as _tb

    conn = _tb.get_db_connection()
    reverted: List[str] = []
    try:
        for item in reversed(undo_ops):
            op = str(item.get("op") or "")
            oid = item.get("id")
            lbl = str(item.get("label") or f"#{oid}")
            if op == "delete_todo" and oid is not None:
                conn.execute("DELETE FROM todos WHERE id = ?", (int(oid),))
                reverted.append(f"Đã hủy task: {lbl}")
            elif op == "reopen_todo" and oid is not None:
                conn.execute("UPDATE todos SET status = 'pending', completed_at = NULL WHERE id = ?", (int(oid),))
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
            elif op == "uncheck_habit" and oid is not None:
                h_date = str(item.get("date") or _tb._get_vn_today().isoformat())
                cur = conn.execute("DELETE FROM habit_logs WHERE habit_id = ? AND date = ?", (int(oid), h_date))
                if cur.rowcount > 0:
                    conn.execute("UPDATE habits SET streak = MAX(0, streak - 1), updated_at = CURRENT_TIMESTAMP WHERE id = ?", (int(oid),))
                reverted.append(f"Đã bỏ tick: {lbl}")
            elif op == "restore_todo" and oid is not None and isinstance(item.get("old"), dict):
                old = item["old"]
                conn.execute(
                    "UPDATE todos SET title = ?, due_date = ?, priority = ?, status = ?, category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (old.get("title"), old.get("due_date"), old.get("priority"), old.get("status"), old.get("category"), int(oid)),
                )
                reverted.append(f"Đã khôi phục: {lbl}")
            elif op == "restore_transaction" and oid is not None and isinstance(item.get("old"), dict):
                old = item["old"]
                conn.execute(
                    "UPDATE transactions SET amount = ?, category = ?, description = ?, type = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (old.get("amount"), old.get("category"), old.get("description"), old.get("type"), int(oid)),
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
                conn.execute(
                    "INSERT OR IGNORE INTO transactions (id, date, month, week, type, amount, category, description, raw_description, ref_no, balance, ai_confidence, is_manual_category, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                    (old.get("id"), old.get("date"), old.get("month"), old.get("week"), old.get("type"), old.get("amount"), old.get("category"), old.get("description"), old.get("raw_description"), old.get("ref_no"), old.get("balance"), old.get("ai_confidence") or 0.9, int(old.get("is_manual_category") or 0), old.get("created_at")),
                )
                reverted.append(f"Đã khôi phục giao dịch: {lbl}")
            elif op == "reopen_debt" and oid is not None:
                conn.execute("UPDATE debts SET status = 'open', settled_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (int(oid),))
                reverted.append(f"Đã mở lại: {lbl}")
        conn.commit()
    finally:
        conn.close()
    if not reverted:
        return "Không có thay đổi nào được hoàn tác."
    return "↩️ Đã hoàn tác:\n• " + "\n• ".join(reverted)
