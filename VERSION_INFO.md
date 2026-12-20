# THÔNG TIN PHIÊN BẢN 2.106.1 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.106.1`  
**Cấp độ thay đổi:** `PATCH` — Sửa nhanh 5 điểm người dùng phản hồi qua video (`2026-12-20 08-02-47.mp4`)  
**Thời gian tạo:** 2026-12-20 08:15:00  
**Tiêu đề:** Làm sạch Cashflow/Budgets/Transactions, khôi phục card lưới Subscriptions, sửa Calendar Schedule & Day/3Day/Week, snap đường Routes map & thêm cột Hệ số học phần HUST

---

## 🛠️ Chi tiết Thay đổi
- **Finance (`static/js/app.js`, `static/js/calendar_budgets.js`, `static/index.html`):**
  - Biểu đồ Cashflow bỏ hẳn các vạch stub ở những ngày `income === 0` / `expense === 0`.
  - Thanh tiến độ Budgets sửa nền track từ biến mực tối (`--soft-muted`) sang nền sáng `#EFECE6` (dark mode `bg-white/15`) để dễ phân biệt phần đã tiêu và còn lại.
  - Ẩn 2 pill `Whole month` và `137 items` khỏi tiêu đề card Transactions.
- **Subscriptions (`static/js/life_hub.js`):** Khôi phục hiển thị `#subscriptionsGrid` về dạng lưới card đa cột trực quan (hiển thị rõ tên, chu kỳ, hạn còn lại, giá, thanh tiến độ chu kỳ, lịch sử gia hạn và nút `Renew / Edit / Delete`).
- **Calendar (`static/js/calendar_budgets.js`):**
  - `_xcalParseTimeMinutes` chuyển các sự kiện cả ngày (`00:00 - 23:59` hoặc `>= 23h`) lên dải `All day` thay vì vẽ khối dọc kín 24 giờ trên Day / 3 Day / Week.
  - Header tháng `sticky` ở chế độ Schedule dùng `z-20` và nền `.material-chrome` đục tránh bị chữ/thẻ đè cắt.
- **Routes Map (`static/js/location_tracker.js`):** Gom cụm các điểm GPS đứng yên trong bán kính `70m` thành 1 chấm gọn (bỏ mạng nhện), và dùng OSRM Map Matching (`/match/v1/driving/...`, kèm cache theo ngày và fallback polyline) để vẽ lộ trình bám sát đường đi.
- **HUST Academic (`static/js/hust_academic.js`, `static/index.html`):** Bổ sung cột **`Hệ số`** (`QT/CK`, VD `50/50`, `40/60`, `30/70`) theo bảng trọng số chuẩn HUST cho cả bảng học phần chuẩn và mô đun tự chọn.
