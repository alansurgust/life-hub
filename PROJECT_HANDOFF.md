# PROJECT HANDOFF — LIFE HUB OS (`D:\life hub`, `v2.100.0`)

**Ngày cập nhật:** 2026-12-15  
**Workspace chính thức:** `D:\life hub` (đã tách độc lập khỏi `D:\app\finance`)  
**Tech stack:** Python 3.11+ / FastAPI + Uvicorn, SQLite local + Turso Cloud (LibSQL HTTP pipeline), Vanilla HTML/JS/CSS + Tailwind + Chart.js + Leaflet PWA, Telegram Bot & Web AI Chat Drawer (`Tiểu Cường`).

---

## 1. Mục tiêu hiện tại
- Hoàn thiện quá trình chuyển workspace độc lập sang `D:\life hub`, chuẩn hóa Git workflow tại chỗ và kiểm tra/sửa các lỗi phát sinh khi chạy thực tế trên server local (`uvicorn app.main:app --reload --port 8000`).
- Đang chuẩn bị sửa lỗi `ReferenceError: data is not defined` phát hiện khi kiểm tra tab **Overview** trên trình duyệt.

---

## 2. Những gì đã hoàn thành
1. **Loại bỏ đường dẫn cứng `D:\app\finance` sang đường dẫn động (`D:\life hub`):**
   - `app/database.py`: Đổi `DATA_DIR` sang thư mục gốc động của project (`expense_data.db` mặc định nằm tại `D:\life hub`).
   - `tests/test_core.py`, `tests/test_p0_regressions.py`, `tests/test_security_api.py`, `tests/test_wave1.py`: Đổi `sys.path` / `os.chdir` và đường dẫn tĩnh sang `_ROOT_DIR` động theo vị trí file test.
   - `push_github.py`: Đổi `ROOT_DIR`, `repo_dir`, `update_dir` sang đường dẫn động tại `D:\life hub`.
2. **Chuẩn hóa cấu hình Git & Quy tắc dự án:**
   - Tạo `.gitignore` loại trừ `.env`, `.env.*`, `*.db*`, `*.bak`, `*.key`, `*.pem`, `*.p12`, `*.pfx`, `.github_token`, `.git_mirror/`, `__pycache__/`, `*.py[cod]`, `.pytest_cache/`, `versions/`, `update/`.
   - Cập nhật `AGENTS.md` sang quy trình Git chuẩn (Semantic Versioning `MAJOR.MINOR.PATCH`, Pre-commit Gate với `node --check` và `unittest`, commit/tag trực tiếp tại `D:\life hub`, bỏ cơ chế mirror `update/` và đóng gói zip `versions/`).
3. **Kiểm thử & Kiểm tra giao diện thực tế:**
   - `node --check static/js/*.js`: Pass (0 lỗi cú pháp).
   - `SKIP_INITIAL_SEED="1" python -m unittest discover -s "D:\life hub\tests" -p "test_*.py" -v`: **65/65 tests pass** (`3.638s`).
   - Khởi chạy server local `uvicorn app.main:app --reload --port 8000` (kết nối thành công Turso Cloud) và kiểm tra bằng trình duyệt: toàn bộ 11 mục điều hướng (`Overview`, `Finance`, `Subscriptions`, `Calendar`, `Planner`, `Routes`, `Health`, `HUST`, `English`, `Journal`, `Settings`) và **AI Chat Drawer (`Tiểu Cường, Trợ lý AI`)** đều mở và render bình thường.

---

## 3. Các hướng đã thử nhưng thất bại (Quan trọng)
- **Chạy test trước khi sửa đường dẫn cứng:** Trước khi sửa `tests/test_core.py`, `tests/test_p0_regressions.py`, `tests/test_security_api.py`, `tests/test_wave1.py`, việc chạy `unittest` từ `D:\life hub` vẫn âm thầm `sys.path.insert(0, r"D:\app\finance")` và `os.chdir(r"D:\app\finance")` khiến test chạy nhầm trên thư mục cũ. Đã khắc phục triệt để bằng `_ROOT_DIR` động; không được hardcode lại `D:\app\finance` hay `D:\Finance`.
- **Kiểm tra `.env` khi chạy local:** `.env` hiện có `GITHUB_TOKEN`, `GITHUB_GIST_ID`, `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `GWORKSPACE_WEBHOOK_URL`, `GWORKSPACE_SECRET`, `STRAVA_CLIENT_ID`, `STRAVA_CLIENT_SECRET`, `STRAVA_REFRESH_TOKEN`; chưa có `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `SEPAY_*`, `TELEGRAM_BOT_TOKEN` trong `.env` (phụ thuộc vào dữ liệu lưu trong bảng `settings` trên Turso nếu có).

---

## 4. Vấn đề tồn đọng & Lỗi hiện tại
1. **Lỗi JavaScript trên tab Overview (`static/js/life_hub.js` dòng `1310–1336`):**
   - Thông báo lỗi nguyên văn trong Console trình duyệt:
     `Error loading dashboard: ReferenceError: data is not defined` (`http://localhost:8000/static/js/life_hub.js:1334`)
   - UI hiển thị toast: `"Failed to load overview data"` ở góc trên phải (tạm thời che nút `"Tiểu Cường, Trợ lý AI"` cho đến khi tự ẩn).
   - Nguyên nhân: `const data` được khai báo cục bộ trong block `if (forceRefresh || !boot || !lifeState.dashboardData) { ... }` (dòng `1313`), nhưng các dòng `1326`, `1329`, `1332` bên ngoài block lại đọc `data.todos`, `data.habits`, `data.notes` thay vì dùng `lifeState.dashboardData`.
2. **Trạng thái Git tại `D:\life hub`:** Thư mục `D:\life hub` hiện chưa khởi tạo `.git` repo trực tiếp (`Test-Path "D:\life hub\.git"` là `False`).
3. **Lưu ý nhỏ trên Overview:** Card `HUST Exam Countdown` trên Overview hiển thị `"Không có lịch thi sắp tới"` dù trong lịch sử AI chat có dữ liệu thi (cần kiểm tra lại sau khi sửa lỗi `life_hub.js` hoặc kiểm tra bảng `hust_exams`).

---

## 5. Bước tiếp theo cần làm ngay
1. Sửa lỗi `ReferenceError: data is not defined` trong `D:\life hub\static\js\life_hub.js` (dòng `1310–1336`) bằng cách đọc `const dashData = lifeState.dashboardData;` trước khi cập nhật `sidebarTodosBadge`, `sidebarHabitsBadge`, `sidebarNotebookBadge`.
2. Chạy lại Pre-commit Gate theo `AGENTS.md`:
   - `Get-ChildItem "D:\life hub\static\js\*.js" | ForEach-Object { node --check $_.FullName }`
   - `$env:SKIP_INITIAL_SEED="1"; python -m unittest discover -s "D:\life hub\tests" -p "test_*.py" -v`
3. Khởi động lại server local `uvicorn app.main:app --reload --port 8000` (server trước đó đã dừng do hệ thống khởi động lại) và mở lại `http://localhost:8000` trên trình duyệt để xác nhận tab Overview hết lỗi console và không còn toast `"Failed to load overview data"`.
4. Sau khi xác nhận sạch lỗi, hỏi người dùng về việc khởi tạo Git repo trực tiếp tại `D:\life hub` (hoặc cập nhật `VERSION` lên `2.100.1` và commit theo `AGENTS.md`).
