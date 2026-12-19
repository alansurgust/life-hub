# THÔNG TIN PHIÊN BẢN 2.104.0 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.104.0`  
**Cấp độ thay đổi:** `MINOR` — Nâng cấp AI Assistant 25 hạng mục (Groups 1–3: ReAct 4 bước, SSE Streaming, Trí nhớ dài hạn, Persona & SePay Intelligence)  
**Thời gian tạo:** 2026-12-19 14:15:00  
**Tiêu đề:** Nâng cấp Trợ lý AI thế hệ mới: SSE Streaming, 13 Tools + FTS5, User Profile Facts, Entity Aliases, Persona & SePay Burn-rate/Group Split

---

## 🛠️ Chi tiết các nhóm nâng cấp (v2.104.0)

### 1. Group 1 (#1–#9) — Reasoning Loop, SSE Streaming & Tools
- **ReAct Tool Loop 4 bước & Streaming SSE (`app/ai/llm_client.py`, `app/ai/telegram_bot.py`, `app/main.py`, `static/js/ai_chat_drawer.js`):** Nâng cấp `_handle_ai_message` lên tối đa 4 bước gọi tool có khử trùng lặp; bổ sung `call_openrouter_stream_async`, `handle_ai_message_stream`, `POST /api/ai/chat/stream` và render SSE live + nút dừng (`#aiChatStopBtn`) trên Web AI Chat Drawer.
- **Mở rộng Tool & Tìm kiếm FTS5 (`app/database.py`, `app/ai/ai_tools.py`):** Thêm bảng ảo `notes_fts`/`journal_fts` kèm tìm kiếm bỏ dấu tiếng Việt; thêm 8 tool đọc mới (`query_budgets_vs_actual`, `query_subscriptions`, `query_hust_courses`, `query_journal`, `query_commute_history`, `query_english_progress`, `query_cashflow_runway`, `query_finance_comparison`); mở rộng bộ định tuyến tất định (ngân sách, nợ mở, giấc ngủ/bước chân, GPA/CPA) và tự sửa lỗi action bằng Pydantic (`validate_bot_actions`).
- **Unified Session (`app/main.py`, `app/ai/telegram_bot.py`):** Đồng bộ ngữ cảnh Telegram ↔ Web qua `ai_unified_session` và `GET/PUT /api/ai/persona`.

### 2. Group 2 (#10–#16) — Memory, Feedback Learning & Persona
- **Hồ sơ trí nhớ & Biệt danh (`app/database.py`, `app/ai/categorizer.py`, `app/main.py`, `static/js/ai_chat_drawer.js`):** Thêm bảng `user_profile_facts`, `entity_aliases`, `category_rules`, `ai_reviews`; tự động chưng cất sự kiện hồ sơ (`consolidate_chat_memories_llm`), tự học rule phân loại (`learn_category_rule`), phân giải biệt danh (`save_alias`) và bổ sung drawer quản lý `#aiMemoryPanel` (`GET/POST/PUT/DELETE /api/ai/memories`, `POST/DELETE /api/ai/aliases`).
- **Persona thích ứng & Tổng kết định kỳ (`app/ai/telegram_briefings.py`):** Hỗ trợ 3 chế độ `warm` | `concise` | `strict_coach` (`/persona`) và tổng kết AI hàng tuần/cuối tháng lưu vào `ai_reviews` (`/review`).

### 3. Group 3 (#17–#25) — SePay Intelligence, Refunds, Cashflow & Group Debts
- **Đối soát thông minh & Hoàn tiền trễ (`app/ai/ai_tools.py`, `app/main.py`, `app/routers/*.py`):** Mở rộng ghép cặp hoàn tiền lên 30 ngày với biên phí 3%/15k, lọc `dismissed_refund_pairs`, bổ sung `adjustbal`/`dismissrefund`, cảnh báo tốc độ chi (`check_post_sepay_insights`), gợi ý gia hạn subscription (`renewsub:`), chia tiền nhóm có Undo gộp (`split_group_expense`), và thêm `GET /api/finance/runway` + `GET /api/finance/compare`.

---

# THÔNG TIN PHIÊN BẢN 2.103.1 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.103.1`  
**Cấp độ thay đổi:** `PATCH` — Kiểm toán hệ thống toàn diện & Vá lỗi Core / Routers / AI Assistant / Frontend  
**Thời gian tạo:** 2026-12-19 13:48:00  
**Tiêu đề:** Vá lỗi bảo mật, đồng bộ, hiệu năng và giao diện sau đợt kiểm toán toàn hệ thống

---

## 🛠️ Chi tiết các hạng mục sửa lỗi & tối ưu

### 1. Core, Bảo mật & Đồng bộ (`app/main.py`, `app/database.py`, `app/cloud_persistence.py`, `app/core/sync_helpers.py`)
- **Fail-closed PIN & Bảo vệ Sync:** Phân biệt lỗi DB tạm thời (`PinCheckUnavailableError` → `503`) với chưa bật PIN; bổ sung xác thực `X-Sync-Secret` cho `/api/sync/*` và `/ws/sync`; sửa `is_cloud_instance()` và giới hạn tin cậy `X-Forwarded-For` cho proxy nội bộ.
- **Event loop & Đồng bộ Turso/Gist:** Đẩy parser sao kê, PDF `fitz.open`, `export_sync_data()` vào `asyncio.to_thread`; khóa ghi SePay bằng `asyncio.Lock`; lưu `transactions.note` và tombstone `calendar_events` khi `import_sync_data`, bỏ qua `commute_samples` không có `parent_key`; dùng `exec_chunked_batch` và `schema_version` fast-path cho cả SQLite.

### 2. Routers (`app/routers/*.py`)
- **HUST Academic, Location, Calendar & Health:** Sửa `create_hust_exam` mirror sang `calendar_events` đúng schema; loại bỏ bão Nominatim khi gọi `/api/location/stats`; tách query scalar 365 ngày vs series 30 ngày trong `get_health_summary`; kiểm tra `sid.isdigit()` cho Strava streams; giới hạn kích thước ZIP/GPX SSRF; đóng kết nối DB chuẩn `try...finally` trong `subscriptions.py`; thêm khóa cache thread-safe, `math.isfinite` cho `debts`/`budgets`, `_ALLOWED_NOTE_FIELDS` + 404 trong `planner.py`, và chống Excel formula injection (`_safe_excel_cell`).

### 3. AI Assistant (`app/ai/*.py`)
- Sửa `query_health_tool` sang `health_workouts`, `daily_journal.py` sang `end_date`, `categorizer.py` map `hoàn tiền/cashback` → `Refund / Excluded`, loại `transfer` khỏi `ledger_net` khi kiểm tra lệch số dư, sửa exact habit tombstone `f"{hid}||{today}"` và bảo toàn Undo/Confirm sau `disambig`.
- Tối ưu `telegram_bot.py` (`sys_prompt` gọn hơn với rule theo ngữ cảnh), pool `httpx.AsyncClient` theo event loop, thêm `threading.Lock` + TTL cho state cache và chuyển DB sync trong handler async sang `asyncio.to_thread`.

### 4. Frontend & Kiểm thử (`static/*`, `tests/test_system_audit_fixes.py`)
- Sửa `uploadAiChatFile` (`_showTypingIndicator()`), sửa regex linkify URL trong `ai_chat_drawer.js`, chặn `onclick` apostrophe/XSS bằng `data-*` ở `english_tracker.js`, `location_tracker.js`, `app.js`, và validate `^https?://` cho link ngoài.
- Sửa DOM ID sai (`#subscriptionsGrid`, `#todoQuickTitle`, `#settingsThemeToggleBtn`), dừng idle `rAF` ở AI eye tracker, tối ưu reconnect WS khi tab ẩn, dọn file mồ côi `journal_timeline.js`, đồng bộ cache-bust `?v=2.103.1` và bổ sung bộ test `tests/test_system_audit_fixes.py`.

---

# THÔNG TIN PHIÊN BẢN 2.103.0 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.103.0`  
**Cấp độ thay đổi:** `MINOR` — Đại tu toàn diện Trợ lý AI (20 hạng mục nâng cấp: Tool Calling 2 bước, Tính toán Python xác định, Actions CRUD + Undo + Xác nhận an toàn, SePay Audit & Hoàn tiền thẻ, Web AI Chat Parity & Bộ test E2E)  
**Thời gian tạo:** 2026-12-19 13:28:00  
**Tiêu đề:** Nâng cấp Trợ lý AI toàn diện (20 điểm cải thiện từ LLM Core, Actions, SePay/OCR, Web AI Chat Drawer đến E2E Replay Eval)

---

## 🛠️ Chi tiết 20 Hạng mục Nâng cấp

### 1. Lõi LLM, Truy vấn Lịch sử & Tính toán Xác định
- **Tool Calling 2 bước (`app/ai/ai_tools.py`, `app/ai/telegram_bot.py`):** LLM có thể gọi tới 5 tool truy vấn DB read-only (`query_transactions`, `query_calendar`, `query_notes_memories`, `query_debts`, `query_health`) qua `tool_calls`, chạy SQL cục bộ và tổng hợp phản hồi chính xác.
- **Định tuyến Model thông minh (`app/ai/llm_client.py`):** `select_model_for_feature` tự động chọn `google/gemini-2.5-flash` cho câu phức tạp/đa hành động/truy vấn lịch sử và `google/gemini-2.5-flash-lite` cho hỏi đáp nhanh.
- **Truy vấn lịch sử & mốc ngày tùy ý:** Không còn bó hẹp trong hôm nay/tháng hiện tại.
- **Tính toán Python xác định (`try_deterministic_finance_answer`):** Tính tổng chi, tách khoản hoàn (`Refund / Excluded`) và giải trình câu hỏi nối tiếp theo khung giờ (`từ 3 giờ chiều đến giờ`, `chiều nay`, `những gì mà nhiều thế`) ngay ở backend trước khi gọi LLM (hoạt động cả khi chưa cấu hình API key).

### 2. Hành động Toàn diện, Chống Mơ hồ & Xác nhận An toàn
- **Hỗ trợ CRUD đầy đủ + Undo (`app/ai/telegram_actions.py`):** `split_transaction`, `update_debt`, `partial_settle_debt`, `delete_debt`, `update_calendar_event`, `delete_calendar_event` (đồng bộ Google Calendar), `update_exam`, `delete_exam`, `update_note`, `delete_note`, `log_health`.
- **Giải quyết mơ hồ (`_resolve_unique_match`):** Khi nhiều todo/habit/debt/giao dịch khớp tên/mô tả, hiển thị lựa chọn thay vì đoán bừa (`disambig`).
- **Xác nhận 2 bước cho thao tác xóa (`confirm_destructive`):** Trả preview và nút `✅ Xác nhận` / `❌ Hủy` (`confirmop:` / `cancelop:`) thay vì xóa ngay lập tức.

### 3. SePay, Đa phương tiện, Nhắc nhở & Trí nhớ Dài hạn
- **Lưu lịch sử thông báo chủ động (`send_logged_telegram_message`):** Nhật ký briefing sáng, nhắc nợ đến hạn, nhắc việc nhanh đều được lưu vào `telegram_chat_history`.
- **Đối soát số dư & Hoàn tiền thẻ (`app/main.py`, `detect_balance_drift_and_refund_pairs`):** Lưu cột `balance` khi cập nhật SePay, phát hiện lệch số dư và cặp trừ tiền/hoàn tiền (VD: Grab) kèm nút 1 chạm `pairrefund:`.
- **OCR hóa đơn nhiều mục (`items[]` + `ocrsplit:`):** Trích xuất từng món trên hóa đơn và cho phép tách nhanh thành nhiều giao dịch.
- **Typing Heartbeat & Gom Album (`_TypingHeartbeat`, `_ALBUM_BUFFERS`):** Giữ trạng thái `typing` liên tục 4s/lần; gom album ảnh `media_group_id` trong 0.9s; mở rộng đọc PDF tới 25 trang / 12.000 ký tự.
- **Chưng cất trí nhớ dài hạn (`_distill_chat_memory_if_needed`):** Tự động trích xuất quy tắc/sở thích bền vững sang bảng `notes` trước khi tỉa bớt `telegram_chat_history`.

### 4. Web AI Chat Drawer & Kiểm thử E2E
- **Web AI Chat Parity (`static/index.html`, `static/js/ai_chat_drawer.js`, `POST /api/ai/chat/upload`, `POST /api/ai/action`):** Cho phép đính kèm ảnh/hóa đơn/PDF/TXT/CSV trực tiếp trong drawer `#aiChatDrawer`, hiển thị thẻ xác nhận, lựa chọn mơ hồ và tách hóa đơn OCR tương tác.
- **Bộ test E2E Replay (`tests/test_ai_assistant_e2e_replay.py`):** Kiểm thử đầy đủ 7 kịch bản đa lượt (tính toán khung giờ, 2-step tool calling, CRUD + Undo, mơ hồ + xác nhận, audit SePay, chưng cất trí nhớ, Web API upload & action).
