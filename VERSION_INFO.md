# THÔNG TIN PHIÊN BẢN 2.100.2 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.100.2`  
**Cấp độ thay đổi:** `PATCH` — Sửa lỗi UI/UX toàn hệ thống & Nâng cấp Cashflow Stacked Bars  
**Thời gian tạo:** 2026-12-16 17:02:00  
**Tiêu đề:** Chuẩn hóa font tiếng Việt, bố cục Overview/Calendar/Planner, khôi phục 3 KPI Finance & biểu đồ Cashflow stacked-bars

---

## 🛠️ Chi tiết kỹ thuật & Thay đổi
- **Font tiếng Việt (`static/index.html`, `static/css/style.css`):** Chuyển font hệ thống sang `'Inter', 'Segoe UI', system-ui, -apple-system, sans-serif` (hỗ trợ Vietnamese subset), khắc phục lỗi fallback glyph ở các dấu tiếng Việt.
- **Overview (`static/index.html`):** Đưa Greeting + Date + Quote sang bên trái, 5 thẻ pulse (`Balance`, `Tasks`, `Habits`, `Mood`, `Speaking`) sang bên phải.
- **Finance (`static/index.html`, `static/js/app.js`, `static/css/style.css`):**
  - Khôi phục 3 thẻ KPI (`Total Income`, `Total Expense`, `Net Balance`) không icon với định dạng `+/-X triệu` và tỷ lệ `%`.
  - Nâng cấp biểu đồ **Cashflow** theo phong cách `bencho.dev/blocks/stacked-bars`: chuyển tab sang `Month | Year` (hiển thị đủ các ngày trong tháng / 12 tháng trong năm), tách thu (trên) & chi (dưới) theo tông màu pastel của Breakdown, kèm hover ring và floating tooltip.
- **Calendar (`static/index.html`, `static/js/calendar_budgets.js`, `static/css/style.css`):** Bỏ `110 items`, `Sync Google`, `Add Event`, `Feeds`; đưa điều hướng tháng + `Today` + `Month | Week` lên header; cho phép cuộn dọc trong từng ô ngày và toàn trang không bị cắt nội dung.
- **Planner (`static/index.html`, `static/js/life_hub.js`, `static/css/style.css`):** Đưa thanh chuyển `Tasks | Habits` lên trên để hiển thị đủ 4 KPI Tasks (`Completion`, `Urgent`, `7-Day Done`, `Category`); ở tab Habits bỏ 4 thẻ thống kê phụ & bộ chọn màu trong heatmap, đặt mặc định thang trắng-đen (`mono`), và tự động gán icon phù hợp nội dung từng thói quen.
