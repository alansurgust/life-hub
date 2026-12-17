# THÔNG TIN PHIÊN BẢN 2.102.1 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.102.1`  
**Cấp độ thay đổi:** `PATCH` — Căn thẳng lề trái/phải và đồng bộ độ dài tuyệt đối cho tất cả 9 thanh tiến độ Budgets  
**Thời gian tạo:** 2026-12-17 22:13:00  
**Tiêu đề:** Dùng CSS Grid `subgrid` đồng bộ độ dài toàn bộ thanh tiến độ ở card Monthly Budgets

---

## 🛠️ Chi tiết kỹ thuật & Thay đổi
- **Budgets Alignment (`static/index.html`, `static/js/calendar_budgets.js`):**
  - Chuyển `#monthlyBudgetsGrid` sang lưới 3 cột (`minmax(116px, max-content) minmax(64px, 1fr) max-content`) và từng hàng sang `grid-template-columns: subgrid`.
  - Cột chữ số bên phải tự động khớp chiều rộng của dòng dài nhất (`2.488.000 / 5.000.000 ₫`), căn lề phải thẳng hàng, giúp tất cả 9 thanh tiến độ có cùng điểm bắt đầu, cùng điểm kết thúc và cùng chiều dài bằng thanh ngắn nhất.
