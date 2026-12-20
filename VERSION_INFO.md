# THÔNG TIN PHIÊN BẢN 3.0.0 (Life Hub OS)
**Mã phiên bản (SemVer):** `v3.0.0`  
**Cấp độ thay đổi:** `MAJOR` — Đại tu Hệ thống 50 hạng mục (#1–#50: Versioned Migrations, Circuit Breaker, Offline PWA, Modular Routers, SM-2, Health Connect & CI/E2E)  
**Thời gian tạo:** 2026-12-20 08:40:00  
**Tiêu đề:** Life Hub OS v3.0: Kiến trúc DB Migration v11, Turso Circuit Breaker, Offline-First PWA, 5 Module Mở rộng Tài chính/Sức khỏe/Lộ trình/HUST/SpeakUp & CI/Playwright Gate

---

## 🛠️ Chi tiết 50 hạng mục nâng cấp (v3.0.0 — #1–#50)

### 1. Kiến trúc Core, Migration, Turso, Bảo mật & CI (#1–#14, #46–#49)
- **Migrations v11, Indexes & Compression (`app/database.py`, `app/migrations/`):** Bảng `schema_migrations` (`CURRENT_SCHEMA_VERSION = "2026-12-20-v11"`), runner `run_migrations()`, 4 composite indexes (`idx_tx_date_type_cat`, `idx_loc_date_tst`, `idx_todos_status_due`, `idx_habit_logs_hid_date`), và `compress_json_blob`/`decompress_json_blob`.
- **Turso Circuit Breaker, Gist Throttle & Sync Delta (`app/turso_client.py`, `app/cloud_persistence.py`, `app/main.py`, `app/core/sync_helpers.py`):** Circuit breaker (ngắt sau 5 lỗi liên tiếp, 30s half-open) + `execute_pipeline_async()`; Gist cold cooldown 15 phút khi Turso bật; delta export `?since=<ISO>`, merge cấp trường `transactions`, và `POST /api/sync/trigger` trả `200 {"status": "skipped"}` khi local offline/chưa cấu hình secret.
- **Modular Router, Crypto, Maintenance & CI (`app/routers/finance_accounts.py`, `app/crypto_utils.py`, `app/maintenance.py`, `.github/workflows/ci.yml`):** Push VAPID/subscriptions, `rotate-secrets` (Fernet + PBKDF2), `/api/backup/preview-diff`, `compute_system_alerts()`, và GitHub Actions CI chạy JS check + unittest + Golden Evals.

### 2. Finance, Health, Commute, HUST, Planner & SpeakUp (#15–#43)
- **Finance & Subscriptions (`app/routers/finance_accounts.py`, `subscriptions.py`, `finance_extras.py`):** Bảng `accounts`, `savings_goals`, `ledger_audit_logs`, `fx_rates`, tải biên lai `/api/transactions/{id}/receipt`, xuất báo cáo CSV/HTML (`/api/finance/export-report`), và phát hiện định kỳ (`/api/subscriptions/detect-recurring`).
- **Health Connect, GPX, Anomalies & PRs (`app/routers/health.py`):** Webhook `/api/webhook/health-connect`, độ ưu tiên nguồn `_SOURCE_PRIORITY`, nạp `.gpx` (`/api/health/workouts/upload-track`), cảnh báo bất thường (`/api/health/anomalies`), ghi nhanh nước/cân nặng (`/api/health/quick-log`), và kỷ lục cá nhân (`/api/health/prs`).
- **Location/Commute, HUST, Calendar, Planner & SpeakUp (`location.py`, `commute.py`, `hust_academic.py`, `calendar.py`, `english.py`):** Lọc outlier tốc độ >120 km/h & `acc > 100m`, phân loại phương tiện, `/api/commute/analytics`, xuất `.otrc` (`/api/location/owntracks-config`), trọng số `qt_weight`/`ck_weight` + `/api/hust/import-csv`, `gcal_sync_token`, subtasks (`/api/todos/{id}/subtasks`), Pomodoro (`/api/focus/sessions`), và thẻ SM-2 (`/api/english/vocab/due`, `/review`).

### 3. AI Tools, Offline PWA & Kiểm thử (#8, #14, #44–#45, #50)
- **AI v3.0 (`app/ai/ai_tools.py`, `telegram_briefings.py`, `telegram_bot.py`):** 5 tool mới (`query_accounts_and_goals`, `query_recurring_candidates`, `query_health_anomalies_and_prs`, `query_commute_analytics`, `query_vocab_due`), lệnh `/goals`, `/sm2`, `/anomalies`, `/audit`, và `check_and_send_system_alerts()`.
- **Offline PWA & UI v3.0 (`static/js/offline_sync.js`, `static/sw.js`, `static/manifest.json`, `static/index.html`, `static/js/*.js`):** Hàng đợi IndexedDB offline + đồng bộ khi online, `lifehub-v3.0.0`, banner cập nhật SW, phím tắt manifest, hỗ trợ `Escape`/reduced-motion, cùng bộ kiểm thử `tests/test_v3_0_system_upgrades.py` và `tests/e2e_playwright_smoke.py`.

---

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
