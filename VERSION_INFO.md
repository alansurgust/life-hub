# THÔNG TIN PHIÊN BẢN 2.102.0 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.102.0`  
**Cấp độ thay đổi:** `MINOR` — Tái thiết kế toàn bộ tab Lịch (`#calendar`) theo phong cách Material 3 Expressive của `Debanshu777/XCalendar`  
**Thời gian tạo:** 2026-12-17 21:20:00  
**Tiêu đề:** Giao diện XCalendar Material 3 Expressive (`Schedule` / `Day` / `3 Day` / `Week` / `Month`) với thanh điều hướng pill nổi, huy hiệu Today 9 cánh & thuật toán xếp cột sự kiện

---

## 🛠️ Chi tiết kỹ thuật & Thay đổi
- **XCalendar TopAppBar & Navigation (`static/index.html`, `static/css/style.css`, `static/js/calendar_budgets.js`):**
  - Thanh TopAppBar tích hợp bộ chọn tháng bấm xổ lịch mini nội tuyến (`#xcalMonthDrawer`), ô tìm kiếm trực tiếp (`#xcalSearchInput`), nút lọc nguồn & đồng bộ Google Calendar trên header, và **huy hiệu Today 9 cánh (`MaterialShapes.Cookie9Sided` SVG)**.
  - Thanh điều hướng pill nổi kính mờ ở đáy (`.xcal-bottom-nav` gồm `Schedule | Day | 3 Day | Week | Month`) kèm nút `+` nổi tách rời (`.xcal-fab`) và phím tắt (`S`, `D`, `3`, `W`, `M`, `T`, `/`).
- **5 Chế độ xem XCalendar (`static/js/calendar_budgets.js`):**
  - **Month:** Lưới bo góc ngoài `16px` / trong `8px`, huy hiệu Today 9 cánh, chip ngày lễ giữ chiều cao chuẩn, giới hạn thông minh `+X more` không bị cắt chữ và tự động chừa khoảng trống trên thanh pill đáy.
  - **Schedule:** Banner minh họa theo từng tháng (thành phố theo mùa), phân nhóm theo tuần (`14 – 20 DEC`), cột ngày trái + danh sách thẻ sự kiện bo tròn pastel kèm thanh màu nguồn.
  - **Day / 3 Day / Week:** Lưới giờ dạng các khối ô bo góc riêng biệt (`.xcal-hour-cell`), thuật toán xếp cột sự kiện trùng giờ (`_xcalLayoutDayEvents` tham chiếu `EventLayout.kt` của XCalendar), vạch chỉ giờ hiện tại màu đỏ (`.xcal-now-line`) và bấm trực tiếp vào ô giờ để tạo sự kiện nhanh.
- **Sửa lỗi tương tác (`static/js/life_hub.js`, `static/css/style.css`, `static/js/calendar_budgets.js`):**
  - Thêm `data-no-ripple="true"` trên chip và thẻ giờ để hiệu ứng gợn sóng toàn cục không làm lệch `position: absolute` của sự kiện khi bấm mở popover chi tiết.
