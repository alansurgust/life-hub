# THÔNG TIN PHIÊN BẢN 2.103.0 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.103.0`  
**Cấp độ thay đổi:** `MINOR` — Áp dụng `shadcn/ui` Design System, Command Palette (`Ctrl+K`), Sonner Toasts & DataTable cho Life Hub OS  
**Thời gian tạo:** 2026-12-17 22:14:00  
**Tiêu đề:** Chuẩn hóa shadcn Design Tokens (Light/Dark), Command Palette (`Ctrl+K`), Sonner Toast stack, Chart.js tooltip theme & Finance DataTable có sắp xếp cột

---

## 🛠️ Chi tiết kỹ thuật & Thay đổi
- **Shadcn Design Tokens & CSS Primitives (`static/css/style.css`):**
  - Bổ sung hệ biến semantic chuẩn (`--background`, `--foreground`, `--card`, `--popover`, `--primary`, `--secondary`, `--muted`, `--accent`, `--destructive`, `--border`, `--input`, `--ring`, `--radius`) đồng bộ cả chế độ Sáng và `html.warm-dark`.
  - Bổ sung style cho `.sc-cmd-*` (Command Palette), `.sc-toast` (Sonner toast stack), `.sc-dt-*` (DataTable faceted pills & sortable headers) và `.sc-kbd`.
- **Command Palette (`Ctrl+K`), Sonner & Chart Theme (`static/js/shadcn_ui.js`, `static/index.html`):**
  - Thêm nút kích hoạt `Quick jump... Ctrl K` trên top header (`.sc-cmd-trigger`) và phím tắt `Ctrl+K` / `Cmd+K` tìm kiếm nhanh để chuyển tab, kích hoạt action (`+ Add Transaction`, `+ Add Calendar Event`, `+ Quick Add Task`, `Toggle Theme`, `Sync Google`) và tìm trực tiếp trong dữ liệu đã tải.
  - Nâng cấp `showToast` sang Sonner toast stack (`.sc-toast` có status dot, nút đóng nhanh, tự đóng gọn).
  - Áp dụng `Chart.defaults` theo style `shadcn/ui` Charts (bo góc bar, tooltip card viền 1px đồng bộ Light/Dark).
- **Finance Transactions DataTable & API Sort (`app/main.py`, `static/js/app.js`, `static/index.html`):**
  - Cập nhật `GET /api/transactions`: trả về `note`, tìm kiếm cả trong `note`, và hỗ trợ sắp xếp whitelist `sort_by` (`date`, `description`, `category`, `amount`) + `sort_dir` (`asc`, `desc`).
  - Nâng cấp giao diện bảng Transactions với cụm pill lọc loại (`All | Expense | Income | Transfer`), nút `Reset ✕`, và tiêu đề cột bấm sắp xếp trực tiếp (`Time ↓`, `Description & Note ↕`, `Category ↕`, `Amount ↕`).
