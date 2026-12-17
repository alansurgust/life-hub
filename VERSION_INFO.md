# THÔNG TIN PHIÊN BẢN 2.101.0 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.101.0`  
**Cấp độ thay đổi:** `MINOR` — Đại tu giao diện 4 tab (Overview, Finance, Calendar kiểu Google Calendar, Planner) & tính năng Ghi chú giao dịch  
**Thời gian tạo:** 2026-12-17 20:36:00  
**Tiêu đề:** Bố cục Google Calendar (Day/Week/Month/Year), tinh gọn Overview/Finance/Planner và sửa Weekly AI Review + Transaction Notes

---

## 🛠️ Chi tiết kỹ thuật & Thay đổi
- **Backend & Database (`app/database.py`, `app/models.py`, `app/main.py`, `app/ai/telegram_actions.py`):**
  - Thêm cột `note TEXT DEFAULT ''` vào bảng `transactions` (kèm migration an toàn `CURRENT_SCHEMA_VERSION = "2026-12-17-v8"`).
  - Bổ sung endpoint `PATCH /api/transactions/{trans_id}/note`, hỗ trợ trường `note` trong `PUT /api/transactions/{trans_id}` và action `add_transaction`/`edit_transaction` của AI/Telegram.
  - Sửa lỗi `KeyError: 0` trong `POST /api/dashboard/weekly-review` khi chạy trên Turso bằng `execute_batch_results`.
- **Overview (`static/index.html`, `static/js/life_hub.js`):**
  - Đưa ngày tháng (`#dashHeroDate`) lên trên lời chào như văn bản thuần (bỏ pill/dot), gỡ bỏ icon pastel trên 5 thẻ Pulse và phóng to cỡ chữ hiển thị.
  - Gỡ giới hạn `.slice(0, 5)` ở `Exam Countdown` để hiển thị đầy đủ tất cả kỳ thi sắp tới.
- **Finance (`static/index.html`, `static/css/style.css`, `static/js/context_meter.js`, `static/js/app.js`, `static/js/calendar_budgets.js`):**
  - Chuẩn hóa 3 thẻ KPI dùng định dạng VND có dấu chính xác (`+8.459.977 ₫`, `-6.526.379 ₫`, ...).
  - Gỡ nút chuyển `Field | Bar` ở thẻ Breakdown (khóa cố định chế độ `Bar`).
  - Cập nhật biểu đồ **Cashflow** (`Month` & `Year`) hiển thị một khối đặc màu xanh lá (thu) và đỏ (chi) cân đối cho từng cột.
  - Đặt **Monthly Budgets** (dạng thanh tiến độ 1 dòng không cần cuộn) và **Debts** song song 50/50.
  - Thu gọn **Mini Calendar** thành ô vuông gọn (bỏ dòng tổng kết chân lịch), loại bỏ thanh cuộn ngang bảng **Transactions** và hỗ trợ bấm xem/sửa **Note** trực tiếp trên từng giao dịch.
- **Calendar (`static/index.html`, `static/js/calendar_budgets.js`):**
  - Tái thiết kế theo phong cách Google Calendar với sidebar trái (`+ Create` + lịch tháng thu gọn bấm lọc ngày), cụm điều hướng trên header (`Today`, `< Title >`, dropdown `Day | Week | Month | Year` cùng phím tắt `D`/`W`/`M`/`Y`).
  - Bổ sung chế độ xem **Day** theo giờ, **Week** theo giờ, **Month** toàn chiều rộng (2–3 event chip + nút `+X more` mở popover chi tiết, bấm vào số ngày để nhảy sang chế độ Day), và lưới 12 tháng **Year**.
- **Planner (`static/index.html`, `static/js/life_hub.js`):**
  - **Tasks:** Đưa `Categories Context Meter` (`#todoCategoryMeter`) lên thay thẻ KPI thứ 4 và mở rộng biểu đồ `Progress (7 days)` tràn toàn bộ chiều ngang.
  - **Habits:** Ẩn 3 thẻ KPI đầu trang, chia `#habitListContainer` thành lưới 2 cột và thay thanh `Last 7 days` / dropdown `Month Grid` bằng lưới lịch tháng ô vuông đen-trắng hiển thị sẵn cạnh mỗi thói quen (bấm trực tiếp từng ngày để check-in/bỏ tick).
