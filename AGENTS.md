# QUY TẮC DỰ ÁN LIFE HUB OS (`D:\life hub`)

## 📌 QUY TRÌNH GIT & PHÁT HÀNH CHUẨN (SEMANTIC VERSIONING)
Mọi thay đổi mã nguồn, sửa lỗi hoặc thêm tính năng được quản lý trực tiếp bằng Git tại `D:\life hub` (không dùng thư mục mirror `update/` hay đóng gói zip `versions/`):

1. **Chuẩn đánh phiên bản (`MAJOR.MINOR.PATCH`):**
   - **PATCH (`x.y.Z`):** Sửa lỗi nhỏ, tinh chỉnh CSS/padding/text, tối ưu nhỏ.
   - **MINOR (`x.Y.0`):** Thêm tính năng mới, module/tab mới, biểu đồ mới, cơ chế sync mới.
   - **MAJOR (`X.0.0`):** Đại tu kiến trúc hoặc thay đổi mô hình hệ thống cốt lõi.
2. **Kiểm tra trước khi commit (Pre-commit Gate):**
   - Kiểm tra asset integrity, cú pháp JS & static invariants: `py scripts/check_assets.py`
   - Kiểm tra cú pháp Python: `py -m compileall -q app tests`
   - Chạy toàn bộ unit tests (cô lập DB/Turso): `$env:SKIP_INITIAL_SEED="1"; $env:TURSO_DATABASE_URL=""; $env:TURSO_AUTH_TOKEN=""; py -m unittest discover -s "D:\life hub\tests" -p "test_*.py" -v`
   - Chạy Golden Assistant Eval: `$env:SKIP_INITIAL_SEED="1"; $env:TURSO_DATABASE_URL=""; $env:TURSO_AUTH_TOKEN=""; py -m tests.evals.golden_assistant_eval`
3. **Commit & Tag trên Git:**
   - Cập nhật file `VERSION` (và `VERSION_INFO.md` khi phát hành phiên bản mới).
   - Thực hiện `git add`, `git commit -m "<type>: <mô tả>"` (chỉ push hoặc gắn tag `vX.Y.Z` khi người dùng yêu cầu).
   - Luôn đảm bảo `.gitignore` loại trừ `.env`, `*.db*`, `__pycache__/`, `.git_mirror/`.
