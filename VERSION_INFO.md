# THÔNG TIN PHIÊN BẢN 2.100.1 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.100.1`  
**Cấp độ thay đổi:** `PATCH` — Sửa lỗi & Chuẩn hóa workspace  
**Thời gian tạo:** 2026-12-15 22:03:00  
**Tiêu đề:** Sửa lỗi Overview ReferenceError, hiển thị HUST Exam Countdown trong /api/bootstrap và chuẩn hóa Git tại D:\life hub

---

## 🛠️ Chi tiết kỹ thuật & Thay đổi
- **`static/js/life_hub.js`:** Đọc `const dashData = lifeState.dashboardData;` trước khi cập nhật các badge sidebar (`sidebarTodosBadge`, `sidebarHabitsBadge`, `sidebarNotebookBadge`), khắc phục lỗi `ReferenceError: data is not defined` trên tab Overview.
- **`static/index.html`:** Cập nhật cache-busting query string `life_hub.js?v=3.14.1`.
- **`app/routers/hust_academic.py` & `app/main.py`:** Cho phép `_load_upcoming_hust_exams()` nhận dữ liệu đã prefetch trong cùng batch của `/api/bootstrap` để gộp lịch thi từ cả `hust_exams` và `calendar_events`, giúp card **HUST Exam Countdown** trên Overview hiển thị đầy đủ lịch thi sắp tới.
- **Chuẩn hóa workspace (`D:\life hub`):** Loại bỏ đường dẫn cứng cũ, cấu hình `.gitignore` và `AGENTS.md` theo quy trình Git chuẩn.
