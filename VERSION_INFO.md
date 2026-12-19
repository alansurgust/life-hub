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
