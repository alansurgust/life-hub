# THÔNG TIN PHIÊN BẢN 2.102.2 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.102.2`  
**Cấp độ thay đổi:** `PATCH` — Sửa triệt để các lỗi nhận diện giao dịch, cho vay (`debts`), mốc giờ & câu hỏi nối tiếp của Bot Telegram  
**Thời gian tạo:** 2026-12-19 13:03:00  
**Tiêu đề:** Lưu lịch sử thông báo SePay cho AI, cung cấp `id`/`time` giao dịch, kế thừa intent cho câu hỏi nối tiếp & chống sửa nhầm giao dịch `#123`

---

## 🛠️ Chi tiết kỹ thuật & Thay đổi
- **Lưu lịch sử thông báo SePay & Ngữ cảnh giao dịch (`app/ai/telegram_bot.py`):**
  - `notify_new_transaction_to_telegram` ghi nhận `[TX #id]` vào `telegram_chat_history` để AI biết ngay giao dịch vừa báo khi người dùng trả lời nối tiếp (`"260 này là tiền cho tdat vay"`).
  - Các truy vấn `today_transactions` và `month_transactions` trong `_load_ai_context` bổ sung `id`, `note` và `time` (`HH:MM` giờ VN) để lọc chính xác các mốc như `"từ 3 giờ chiều đến giờ"`.
  - `_load_ai_context` kế thừa intent từ `history_text` khi câu hỏi nối tiếp không lặp lại từ khóa (`"những gì mà nhiều thế"`), tránh rỗng dữ liệu.
  - Bỏ con số giả định `123` trong schema prompt và bổ sung quy tắc `add_debt` (cho vay/nợ) & giải trình chi tiết theo khung giờ.
- **Chốt chặn an toàn khi sửa giao dịch & chống trùng khoản nợ (`app/ai/telegram_actions.py`):**
  - `update_transaction` đối chiếu khớp mô tả và số tiền người dùng nhắc tới trước khi chấp nhận `tx_id`, chặn sửa nhầm giao dịch cũ (`#123` 1.000đ) và tự tìm giao dịch gần nhất khớp số tiền/mô tả.
  - `add_debt` chống tạo trùng khoản nợ giống hệt trong 10 phút.
- **Kiểm thử (`tests/test_assistant_persona.py`):** Bổ sung `test_telegram_tx_id_time_guard_and_followup_finance_intent`.
