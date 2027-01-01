import csv
import datetime
import io
import logging
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Body, HTTPException, Query
from pydantic import BaseModel

from app.database import get_db_connection

logger = logging.getLogger("life_hub.hust")
router = APIRouter()
VALID_MODULE_GROUPS = {"LLCT", "TKHCB", "CSCLN", "KTBT", "MOD", "TT_DATN", "GDTC", "GDQP"}
VALID_COURSE_STATUSES = {"completed", "in_progress", "planned"}

HUST_GRADE_MAP: Dict[str, float] = {
    "A+": 4.0,
    "A": 4.0,
    "B+": 3.5,
    "B": 3.0,
    "C+": 2.5,
    "C": 2.0,
    "D+": 1.5,
    "D": 1.0,
    "F": 0.0,
}

BLOCK_META = [
    {"key": "LLCT", "label": "Lý luận chính trị & Pháp luật", "required": 13},
    {"key": "TKHCB", "label": "Toán và Khoa học cơ bản", "required": 32},
    {"key": "CSCLN", "label": "Cơ sở cốt lõi ngành", "required": 48},
    {"key": "KTBT", "label": "Kiến thức bổ trợ", "required": 9},
    {"key": "MOD", "label": "Tự chọn định hướng (Mô đun)", "required": 22},
    {"key": "TT_DATN", "label": "Thực tập & Đồ án tốt nghiệp", "required": 8},
]

MODULE_NAMES = {
    "MOD1": "Mô đun 1: Hệ thống sản xuất tự động",
    "MOD2": "Mô đun 2: Thiết bị tự động",
    "MOD3": "Mô đun 3: Robot",
    "MOD4": "Mô đun 4: Hệ thống cơ điện tử thông minh",
}

REGULATIONS_SUMMARY = {
    "source_url": "https://ctsv.hust.edu.vn/so-tay-sv",
    "grading_scale": [
        {"letter": "A+", "score_10": "9.5 - 10.0", "point_4": 4.0},
        {"letter": "A", "score_10": "8.5 - 9.4", "point_4": 4.0},
        {"letter": "B+", "score_10": "8.0 - 8.4", "point_4": 3.5},
        {"letter": "B", "score_10": "7.0 - 7.9", "point_4": 3.0},
        {"letter": "C+", "score_10": "6.5 - 6.9", "point_4": 2.5},
        {"letter": "C", "score_10": "5.5 - 6.4", "point_4": 2.0},
        {"letter": "D+", "score_10": "5.0 - 5.4", "point_4": 1.5},
        {"letter": "D", "score_10": "4.0 - 4.9", "point_4": 1.0},
        {"letter": "F", "score_10": "< 4.0 (hoặc điểm liệt)", "point_4": 0.0},
    ],
    "classifications": [
        {"rank": "Xuất sắc", "range": "3.60 - 4.00"},
        {"rank": "Giỏi", "range": "3.20 - 3.59"},
        {"rank": "Khá", "range": "2.50 - 3.19"},
        {"rank": "Trung bình", "range": "2.00 - 2.49"},
        {"rank": "Yếu / Kém", "range": "< 2.00"},
    ],
    "notes": [
        "Điểm liệt: Điểm thành phần (QT hoặc Thi) dưới 3.0 (hoặc dưới 5.0 với đồ án/khóa luận) bị nhận điểm F.",
        "Học cải thiện: Được đăng ký học lại học phần có điểm D, D+ (hoặc C tùy quy định) để lấy điểm cao nhất tính CPA.",
        "GDTC & GDQP: Bắt buộc hoàn thành 5 học phần GDTC (Lý luận TDTT + 4 môn tự chọn) và 4 học phần GDQP-AN để xét tốt nghiệp.",
        "Tốt nghiệp Cử nhân KT Cơ điện tử 2025: 132 TC tính CPA (LLCT 13 + TKHCB 32 + CSCLN 48 + KTBT 9 + MOD 22 + TT 2 + ĐATN 6) và CPA >= 2.00.",
    ],
}

# Tuple format:
# (code, name, credits, module_group, module_tags, recommended_term, is_elective,
#  status, semester, qt_score, exam_score, letter_grade, grade_point, class_code, schedule_info, notes)
SEED_COURSES = [
    # --- 20251 Completed ---
    ("ME2002", "Nhập môn cơ điện tử", 3, "CSCLN", "", 1, 0, "completed", "20251", 10.0, 8.5, "A", 4.0, "165228", "", ""),
    ("MI1111", "Giải tích I", 4, "TKHCB", "", 1, 0, "completed", "20251", 8.5, 6.5, "B", 3.0, "165218", "", ""),
    ("MI1141", "Đại số", 4, "TKHCB", "", 1, 0, "completed", "20251", 9.0, 3.5, "C", 2.0, "165221", "", ""),
    ("SSH1111", "Triết học Mác - Lênin", 3, "LLCT", "", 1, 0, "completed", "20251", 9.0, 8.5, "A", 4.0, "165225", "", ""),
    ("MIL1210", "Đường lối quốc phòng và an ninh của ĐCSVN", 0, "GDQP", "", 1, 0, "completed", "20251", 7.0, 5.5, "C", 2.0, "165840", "", ""),
    ("MIL1220", "Công tác quốc phòng và an ninh", 0, "GDQP", "", 1, 0, "completed", "20251", 7.5, 4.5, "C", 2.0, "165841", "", ""),
    ("MIL1230", "Quân sự chung", 0, "GDQP", "", 1, 0, "completed", "20251", 7.5, 6.5, "C+", 2.5, "165844", "", ""),
    ("MIL1240", "Kỹ thuật chiến đấu bộ binh và chiến thuật", 0, "GDQP", "", 1, 0, "completed", "20251", 9.0, 9.5, "A", 4.0, "165846", "", ""),
    ("PE1014", "Lý luận TDTT", 0, "GDTC", "", 1, 0, "completed", "20251", None, 6.0, "C", 2.0, "757242", "", ""),

    # --- 20252 Completed ---
    ("EM1170", "Pháp luật đại cương", 2, "LLCT", "", 2, 0, "completed", "20252", 8.0, 8.0, "B+", 3.5, "167096", "", ""),
    ("IT1110", "Tin học đại cương", 4, "TKHCB", "", 2, 0, "completed", "20252", 10.0, 8.5, "A", 4.0, "167097", "", ""),
    ("MI1121", "Giải tích II", 3, "TKHCB", "", 2, 0, "completed", "20252", 7.5, 5.0, "C", 2.0, "167085", "", ""),
    ("PH1110", "Vật lý đại cương I", 3, "TKHCB", "", 2, 0, "completed", "20252", 8.5, 7.5, "B", 3.0, "167089", "", ""),
    ("SSH1121", "Kinh tế chính trị Mác - Lênin", 2, "LLCT", "", 2, 0, "completed", "20252", 9.0, 7.5, "B+", 3.5, "167094", "", ""),

    # --- 20261 In Progress ---
    ("PH1120", "Vật lý đại cương II", 3, "TKHCB", "", 3, 0, "in_progress", "20261", None, None, "", None, "173258 / 173260 / 769518",
     "LT: Sáng T5 06:45-08:15 D9-301 (Code: t8xwzf3) | BT: Sáng T3 10:15-11:45 D3-405 tuần lẻ (Code: zktywz8) | TN: Chiều T3 15:05-17:10 D3-202 tuần 4-9", ""),
    ("ME2011", "Đồ họa kỹ thuật I", 3, "TKHCB", "", 3, 0, "in_progress", "20261", None, None, "", None, "175201",
     "Sáng T3 06:45-09:10 | D8-205 | Tuần 2-9, 11-18", ""),
    ("ME3213", "Kỹ thuật lập trình trong CĐT", 3, "CSCLN", "", 5, 0, "in_progress", "20261", None, None, "", None, "173101",
     "BLearning (Code: bbosei0) | Chiều T3 12:30-14:00 | D7-405 | Tuần 2-9, 11-18", ""),
    ("ME2032", "Công nghệ cơ khí cơ bản", 2, "CSCLN", "", 2, 0, "in_progress", "20261", None, None, "", None, "172995",
     "Sáng T4 09:20-11:45 | D3-403 | Tuần 2-9, 11-18 (bù 05-12-2026 D5-302)", ""),
    ("SSH1131", "Chủ nghĩa xã hội khoa học", 2, "LLCT", "", 3, 0, "in_progress", "20261", None, None, "", None, "175395 / 175397",
     "Sáng T4 06:45-09:10 | D6-208 | Code: w613mqb (LT tuần chẵn / BT tuần lẻ)", ""),
    ("ME3123", "Thiết kế mỹ thuật công nghiệp", 2, "KTBT", "", 3, 1, "in_progress", "20261", None, None, "", None, "175121",
     "Sáng T5 09:20-11:45 | D8-504 | Tuần 2-9, 11-18 (bù 03-01-2027 online q60cfz1 tiết 10-12)", ""),
    ("EE2012", "Kỹ thuật điện", 2, "CSCLN", "", 4, 0, "in_progress", "20261", None, None, "", None, "173267",
     "Sáng T6 06:45-09:10 | TC-302 | Tuần 2-9, 11-18", ""),
    ("PE2501", "Cầu lông 1", 0, "GDTC", "", 3, 1, "in_progress", "20261", None, None, "", None, "767629",
     "Chiều T4 14:00-15:00 | NTD | Tuần 2-9, 11-18", ""),
    ("PE1015", "Thể dục tay không", 0, "GDTC", "", 3, 1, "in_progress", "20261", None, None, "", None, "767384",
     "Chiều T5 14:00-15:00 | SVD | Tuần 2-9, 11-18", ""),

    # --- Planned: LLCT ---
    ("SSH1141", "Lịch sử Đảng cộng sản Việt Nam", 2, "LLCT", "", 4, 0, "planned", "", None, None, "", None, "", "", ""),
    ("SSH1151", "Tư tưởng Hồ Chí Minh", 2, "LLCT", "", 4, 0, "planned", "", None, None, "", None, "", "", ""),

    # --- Planned: Toán & Khoa học cơ bản ---
    ("MI2020", "Xác suất thống kê", 3, "TKHCB", "", 3, 0, "planned", "", None, None, "", None, "", "", ""),
    ("MI1131", "Giải tích III", 3, "TKHCB", "", 3, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME2111", "Phương pháp số trong kỹ thuật", 2, "TKHCB", "", 4, 0, "planned", "", None, None, "", None, "", "", ""),

    # --- Planned: Cơ sở cốt lõi ngành ---
    ("ME2112", "Cơ học kỹ thuật 1", 2, "CSCLN", "", 3, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME2102", "Sức bền vật liệu", 2, "CSCLN", "", 4, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME2201", "Đồ họa kỹ thuật II", 2, "CSCLN", "", 4, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME2211", "Cơ học kỹ thuật II", 3, "CSCLN", "", 4, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ET2012", "Kỹ thuật điện tử", 2, "CSCLN", "", 4, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME3302", "Đồ án thiết kế hệ thống Cơ điện tử 1", 3, "CSCLN", "", 5, 0, "planned", "", None, None, "", None, "", "", ""),
    ("HE2012", "Kỹ thuật nhiệt", 2, "CSCLN", "", 5, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME3012", "Cấu trúc dữ liệu và thuật toán", 2, "CSCLN", "", 5, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME3210", "Nguyên lý máy", 2, "CSCLN", "", 5, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4181", "Phương pháp phần tử hữu hạn", 2, "CSCLN", "", 5, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME2013", "Vật liệu kỹ thuật", 2, "CSCLN", "", 5, 0, "planned", "", None, None, "", None, "", "", ""),
    ("TE3602", "Kỹ thuật thủy khí", 2, "CSCLN", "", 5, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4511", "Cảm biến & xử lý tín hiệu", 2, "CSCLN", "", 5, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME3031", "Công nghệ chế tạo máy", 3, "CSCLN", "", 6, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME3072", "Kỹ thuật đo", 2, "CSCLN", "", 6, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME3209", "Robotics", 3, "CSCLN", "", 6, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME3216", "Chi tiết máy", 2, "CSCLN", "", 6, 0, "planned", "", None, None, "", None, "", "", ""),

    # --- Planned: Kiến thức bổ trợ ---
    ("ME2021", "Technical Writing and Presentation", 3, "KTBT", "", 3, 0, "planned", "", None, None, "", None, "", "", "Bắt buộc"),
    ("CH2021", "Đổi mới sáng tạo và khởi nghiệp", 2, "KTBT", "", 4, 1, "planned", "", None, None, "", None, "", "", "Tự chọn KTBT"),
    ("ED3220", "Kỹ năng mềm", 2, "KTBT", "", 4, 1, "planned", "", None, None, "", None, "", "", "Tự chọn KTBT"),
    ("ED3280", "Tâm lý học ứng dụng", 2, "KTBT", "", 4, 1, "planned", "", None, None, "", None, "", "", "Tự chọn KTBT"),
    ("EM1010", "Quản trị học đại cương", 2, "KTBT", "", 4, 1, "planned", "", None, None, "", None, "", "", "Tự chọn KTBT"),
    ("EM1180", "Văn hóa kinh doanh và tinh thần khởi nghiệp", 2, "KTBT", "", 4, 1, "planned", "", None, None, "", None, "", "", "Tự chọn KTBT"),
    ("ET3262", "Tư duy công nghệ và thiết kế kỹ thuật", 2, "KTBT", "", 4, 1, "planned", "", None, None, "", None, "", "", "Tự chọn KTBT"),
    ("ME3124", "Thiết kế quảng bá sản phẩm", 2, "KTBT", "", 4, 1, "planned", "", None, None, "", None, "", "", "Tự chọn KTBT"),

    # --- Planned: Tự chọn định hướng (Mô đun 1-4) ---
    ("ME4601", "Thực tập xưởng Hệ thống SXTĐ", 2, "MOD", "MOD1", 4, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4602", "Thực tập xưởng TBTĐ", 2, "MOD", "MOD2", 4, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4603", "Thực tập xưởng Robot", 2, "MOD", "MOD3", 4, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4604", "Thực tập xưởng HTCĐT TM", 2, "MOD", "MOD4", 4, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME3215", "Cơ sở máy CNC", 3, "MOD", "MOD1,MOD2", 6, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4513", "Cơ cấu chấp hành và điều khiển", 2, "MOD", "MOD1,MOD2,MOD3", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4112", "Tự động hóa sản xuất", 2, "MOD", "MOD1", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4515", "Song sinh kỹ thuật số", 2, "MOD", "MOD1", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4501", "PLC và mạng công nghiệp", 2, "MOD", "MOD1,MOD2", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4605", "Đồ án thiết kế hệ thống Cơ điện tử 2", 3, "MOD", "MOD1,MOD2,MOD3,MOD4", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4519", "Điều khiển hệ thống Cơ điện tử", 3, "MOD", "MOD1,MOD2,MOD3,MOD4", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4514", "IIoT và ứng dụng", 3, "MOD", "MOD1,MOD4", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4169", "Vi xử lý", 2, "MOD", "MOD2,MOD3,MOD4", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4507", "Robot công nghiệp", 2, "MOD", "MOD2", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4516", "Thiết kế hệ thống điều khiển số", 3, "MOD", "MOD2", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4509", "Xử lý ảnh", 2, "MOD", "MOD3,MOD4", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4512", "Robot tự hành", 2, "MOD", "MOD3", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4518", "Hệ điều hành robot", 3, "MOD", "MOD3", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4517", "AI trong Cơ điện tử", 3, "MOD", "MOD3,MOD4", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4521", "Tương tác người và robot", 2, "MOD", "MOD4", 7, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4508", "Giao diện người máy", 2, "MOD", "MOD4", 7, 0, "planned", "", None, None, "", None, "", "", ""),

    # --- Planned: Thực tập & Đồ án tốt nghiệp ---
    ("ME4258", "Thực tập kỹ thuật", 2, "TT_DATN", "", 8, 0, "planned", "", None, None, "", None, "", "", ""),
    ("ME4992", "Đồ án tốt nghiệp cử nhân", 6, "TT_DATN", "", 8, 0, "planned", "", None, None, "", None, "", "", ""),
]


def _classify_cpa(cpa: float) -> str:
    if cpa >= 3.60:
        return "Xuất sắc"
    if cpa >= 3.20:
        return "Giỏi"
    if cpa >= 2.50:
        return "Khá"
    if cpa >= 2.00:
        return "Trung bình"
    return "Yếu / Kém"


def ensure_hust_seeded(conn) -> None:
    cur = conn.cursor()
    chk = cur.execute(
        "SELECT "
        "(SELECT COUNT(*) FROM hust_profile WHERE id = 1) AS has_prof, "
        "(SELECT COUNT(*) FROM hust_courses) AS course_cnt"
    ).fetchone()
    has_prof = int(chk[0] or 0) if chk else 0
    cnt = int(chk[1] or 0) if chk else 0
    if has_prof == 0:
        cur.execute(
            """
            INSERT OR IGNORE INTO hust_profile (id, program_name, cohort, current_semester, selected_module, target_cpa, total_required_credits)
            VALUES (1, 'Kỹ thuật Cơ điện tử 2025 (K70 - Cử nhân)', 'K70', '20261', 'MOD1', 3.20, 132)
            """
        )
        conn.commit()

    if cnt == 0:
        insert_sql = """
            INSERT OR IGNORE INTO hust_courses (
                code, name, credits, module_group, module_tags, recommended_term, is_elective,
                status, semester, qt_score, exam_score, letter_grade, grade_point,
                class_code, schedule_info, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        if hasattr(conn, "execute_batch"):
            conn.execute_batch([(insert_sql, row) for row in SEED_COURSES])
        else:
            for row in SEED_COURSES:
                cur.execute(insert_sql, row)
            conn.commit()


def compute_hust_summary(conn) -> Dict:
    ensure_hust_seeded(conn)
    profile_row = conn.execute("SELECT * FROM hust_profile WHERE id = 1").fetchone()
    profile = dict(profile_row) if profile_row else {
        "program_name": "Kỹ thuật Cơ điện tử 2025 (K70 - Cử nhân)",
        "cohort": "K70",
        "current_semester": "20261",
        "selected_module": "MOD1",
        "target_cpa": 3.20,
        "total_required_credits": 132,
    }

    courses = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM hust_courses ORDER BY CASE status WHEN 'in_progress' THEN 0 WHEN 'completed' THEN 1 ELSE 2 END, semester DESC, recommended_term ASC, code ASC"
        ).fetchall()
    ]

    selected_mod = (profile.get("selected_module") or "MOD1").upper()
    target_cpa = float(profile.get("target_cpa") or 3.20)
    total_req = int(profile.get("total_required_credits") or 132)

    completed_cpa = [
        c for c in courses
        if c.get("status") == "completed" and int(c.get("credits") or 0) > 0 and c.get("grade_point") is not None
    ]
    in_progress_cpa = [
        c for c in courses
        if c.get("status") == "in_progress" and int(c.get("credits") or 0) > 0
    ]

    earned_credits = sum(int(c.get("credits") or 0) for c in completed_cpa if float(c.get("grade_point") or 0) >= 1.0)
    total_points = sum(int(c.get("credits") or 0) * float(c.get("grade_point") or 0) for c in completed_cpa)
    attempted_cpa_credits = sum(int(c.get("credits") or 0) for c in completed_cpa)
    cpa = round(total_points / attempted_cpa_credits, 2) if attempted_cpa_credits > 0 else 0.0

    in_progress_credits = sum(int(c.get("credits") or 0) for c in in_progress_cpa)
    remaining_credits = max(0, total_req - earned_credits)

    # Semester breakdown
    sem_map: Dict[str, Dict] = {}
    for c in courses:
        sem = (c.get("semester") or "").strip()
        if not sem:
            continue
        if sem not in sem_map:
            sem_map[sem] = {"semester": sem, "cpa_credits": 0, "points": 0.0, "course_count": 0, "status": "completed"}
        sem_map[sem]["course_count"] += 1
        if c.get("status") == "in_progress":
            sem_map[sem]["status"] = "in_progress"
        tc = int(c.get("credits") or 0)
        if tc > 0 and c.get("status") == "completed" and c.get("grade_point") is not None:
            sem_map[sem]["cpa_credits"] += tc
            sem_map[sem]["points"] += tc * float(c["grade_point"])
        elif tc > 0 and c.get("status") == "in_progress":
            sem_map[sem]["cpa_credits"] += tc

    semesters = []
    for sem_key in sorted(sem_map.keys()):
        item = sem_map[sem_key]
        gpa = round(item["points"] / item["cpa_credits"], 2) if (item["cpa_credits"] > 0 and item["status"] == "completed") else None
        semesters.append({
            "semester": sem_key,
            "credits": item["cpa_credits"],
            "gpa": gpa,
            "course_count": item["course_count"],
            "status": item["status"],
        })

    # Block progress
    block_progress = []
    for blk in BLOCK_META:
        key = blk["key"]
        req = blk["required"]
        if key == "MOD":
            blk_courses = [
                c for c in courses
                if c.get("module_group") == "MOD"
                and (
                    selected_mod in [t.strip().upper() for t in (c.get("module_tags") or "").split(",") if t.strip()]
                    or c.get("status") in ("completed", "in_progress")
                )
            ]
        else:
            blk_courses = [c for c in courses if c.get("module_group") == key]

        done_tc = sum(
            int(c.get("credits") or 0)
            for c in blk_courses
            if c.get("status") == "completed" and (c.get("grade_point") is None or float(c.get("grade_point") or 0) >= 1.0)
        )
        prog_tc = sum(int(c.get("credits") or 0) for c in blk_courses if c.get("status") == "in_progress")
        block_progress.append({
            "key": key,
            "label": blk["label"] if key != "MOD" else MODULE_NAMES.get(selected_mod, blk["label"]),
            "required": req,
            "completed": done_tc,
            "in_progress": prog_tc,
            "pct": min(100, round(((done_tc + prog_tc) / req) * 100)) if req > 0 else 0,
        })

    gdtc_courses = [c for c in courses if c.get("module_group") == "GDTC"]
    gdqp_courses = [c for c in courses if c.get("module_group") == "GDQP"]

    # Target CPA analysis
    needed_gpa_current = None
    if in_progress_credits > 0:
        needed_gpa_current = round(
            ((target_cpa * (attempted_cpa_credits + in_progress_credits)) - total_points) / in_progress_credits,
            2,
        )
    needed_gpa_remaining = None
    if remaining_credits > 0:
        needed_gpa_remaining = round(
            ((target_cpa * total_req) - total_points) / remaining_credits,
            2,
        )

    # Retake suggestions (completed courses with grade_point <= 2.5)
    retake_suggestions = []
    for c in completed_cpa:
        gp = float(c.get("grade_point") or 0)
        tc = int(c.get("credits") or 0)
        if gp <= 2.5 and tc > 0:
            gain_pts = tc * (4.0 - gp)
            new_cpa = round((total_points + gain_pts) / attempted_cpa_credits, 2)
            retake_suggestions.append({
                "code": c["code"],
                "name": c["name"],
                "credits": tc,
                "current_grade": c.get("letter_grade") or "",
                "current_point": gp,
                "if_A_cpa": new_cpa,
                "cpa_delta": round(new_cpa - cpa, 2),
            })
    retake_suggestions.sort(key=lambda x: (-x["cpa_delta"], -x["credits"]))

    return {
        "profile": profile,
        "metrics": {
            "cpa": cpa,
            "classification": _classify_cpa(cpa),
            "earned_credits": earned_credits,
            "in_progress_credits": in_progress_credits,
            "remaining_credits": remaining_credits,
            "total_required_credits": total_req,
            "warning_level": "Mức 0",
            "gdtc_done": sum(1 for c in gdtc_courses if c.get("status") == "completed"),
            "gdtc_in_progress": sum(1 for c in gdtc_courses if c.get("status") == "in_progress"),
            "gdtc_required": 5,
            "gdqp_done": sum(1 for c in gdqp_courses if c.get("status") == "completed"),
            "gdqp_required": 4,
        },
        "semesters": semesters,
        "block_progress": block_progress,
        "target_analysis": {
            "target_cpa": target_cpa,
            "needed_gpa_current_term": needed_gpa_current,
            "needed_gpa_remaining_all": needed_gpa_remaining,
        },
        "retake_suggestions": retake_suggestions,
        "regulations_summary": REGULATIONS_SUMMARY,
        "courses": courses,
        "upcoming_exams": _load_upcoming_hust_exams(conn),
    }


class HustProfileUpdate(BaseModel):
    target_cpa: Optional[float] = None
    selected_module: Optional[str] = None
    current_semester: Optional[str] = None
    student_name: Optional[str] = None
    student_id: Optional[str] = None
    class_name: Optional[str] = None
    school_name: Optional[str] = None
    student_email: Optional[str] = None
    admission_year: Optional[str] = None
    high_school: Optional[str] = None
    hometown: Optional[str] = None


class HustCourseUpdate(BaseModel):
    status: Optional[str] = None
    semester: Optional[str] = None
    qt_score: Optional[float] = None
    exam_score: Optional[float] = None
    letter_grade: Optional[str] = None
    qt_weight: Optional[float] = None
    ck_weight: Optional[float] = None
    class_code: Optional[str] = None
    schedule_info: Optional[str] = None
    notes: Optional[str] = None


class HustCourseCreate(BaseModel):
    code: str
    name: str
    credits: int = 2
    module_group: str = "KTBT"
    module_tags: str = ""
    recommended_term: int = 3
    status: str = "in_progress"
    semester: str = "20261"
    class_code: str = ""
    schedule_info: str = ""
    notes: str = ""


class HustSimulatePayload(BaseModel):
    grades: Dict[str, str]


@router.get("/api/hust/summary")
def get_hust_summary():
    conn = get_db_connection()
    try:
        return compute_hust_summary(conn)
    finally:
        conn.close()


@router.put("/api/hust/profile")
def update_hust_profile(payload: HustProfileUpdate):
    conn = get_db_connection()
    try:
        ensure_hust_seeded(conn)
        cur = conn.cursor()
        row = dict(cur.execute("SELECT * FROM hust_profile WHERE id = 1").fetchone())
        target_cpa = float(payload.target_cpa) if payload.target_cpa is not None else float(row.get("target_cpa") or 3.20)
        target_cpa = max(1.0, min(4.0, target_cpa))
        sel_mod = (payload.selected_module or row.get("selected_module") or "MOD1").upper()
        if sel_mod not in MODULE_NAMES:
            sel_mod = "MOD1"
        cur_sem = (payload.current_semester or row.get("current_semester") or "20261").strip()
        s_name = (payload.student_name if payload.student_name is not None else (row.get("student_name") or "")).strip()
        s_id = (payload.student_id if payload.student_id is not None else (row.get("student_id") or "")).strip()
        s_cls = (payload.class_name if payload.class_name is not None else (row.get("class_name") or "")).strip()
        s_sch = (payload.school_name if payload.school_name is not None else (row.get("school_name") or "")).strip()
        s_mail = (payload.student_email if payload.student_email is not None else (row.get("student_email") or "")).strip()
        s_adm = (payload.admission_year if payload.admission_year is not None else (row.get("admission_year") or "")).strip()
        s_hs = (payload.high_school if payload.high_school is not None else (row.get("high_school") or "")).strip()
        s_ht = (payload.hometown if payload.hometown is not None else (row.get("hometown") or "")).strip()
        cur.execute(
            """
            UPDATE hust_profile
            SET target_cpa = ?, selected_module = ?, current_semester = ?,
                student_name = ?, student_id = ?, class_name = ?, school_name = ?,
                student_email = ?, admission_year = ?, high_school = ?, hometown = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
            """,
            (target_cpa, sel_mod, cur_sem, s_name, s_id, s_cls, s_sch, s_mail, s_adm, s_hs, s_ht),
        )
        conn.commit()
        return compute_hust_summary(conn)
    finally:
        conn.close()


@router.put("/api/hust/courses/{course_id}")
def update_hust_course(course_id: int, payload: HustCourseUpdate):
    if payload.status is not None and payload.status not in VALID_COURSE_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status; expected completed, in_progress, or planned")
    for score_name, score_val in (("qt_score", payload.qt_score), ("exam_score", payload.exam_score)):
        if score_val is not None and (not math.isfinite(score_val) or score_val < 0.0 or score_val > 10.0):
            raise HTTPException(status_code=400, detail=f"Invalid {score_name}; expected 0.0 - 10.0")
    if payload.letter_grade is not None:
        lg_norm = payload.letter_grade.strip().upper()
        if lg_norm != "" and lg_norm not in HUST_GRADE_MAP:
            raise HTTPException(status_code=400, detail=f"Invalid letter_grade: {payload.letter_grade}")
    if payload.qt_weight is not None and (not math.isfinite(payload.qt_weight) or payload.qt_weight < 0 or payload.qt_weight > 100):
        raise HTTPException(status_code=400, detail="qt_weight must be between 0 and 100")
    if payload.ck_weight is not None and (not math.isfinite(payload.ck_weight) or payload.ck_weight < 0 or payload.ck_weight > 100):
        raise HTTPException(status_code=400, detail="ck_weight must be between 0 and 100")
    if payload.qt_weight is not None and payload.ck_weight is not None:
        if abs(float(payload.qt_weight) + float(payload.ck_weight) - 100.0) > 1e-6:
            raise HTTPException(status_code=400, detail="qt_weight + ck_weight must equal 100")

    conn = get_db_connection()
    try:
        ensure_hust_seeded(conn)
        cur = conn.cursor()
        existing = cur.execute("SELECT * FROM hust_courses WHERE id = ?", (course_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Course not found")
        row = dict(existing)

        status = payload.status if payload.status in VALID_COURSE_STATUSES else row["status"]
        semester = payload.semester.strip() if payload.semester is not None else (row.get("semester") or "")
        qt_score = payload.qt_score if payload.qt_score is not None else row.get("qt_score")
        exam_score = payload.exam_score if payload.exam_score is not None else row.get("exam_score")
        letter = payload.letter_grade.strip().upper() if payload.letter_grade is not None else (row.get("letter_grade") or "")
        grade_point = HUST_GRADE_MAP.get(letter) if letter in HUST_GRADE_MAP else (None if letter == "" else row.get("grade_point"))
        if letter and letter in HUST_GRADE_MAP and payload.status is None:
            status = "completed"

        class_code = payload.class_code.strip() if payload.class_code is not None else (row.get("class_code") or "")
        schedule_info = payload.schedule_info.strip() if payload.schedule_info is not None else (row.get("schedule_info") or "")
        notes = payload.notes.strip() if payload.notes is not None else (row.get("notes") or "")

        qt_w = payload.qt_weight if payload.qt_weight is not None else (100.0 - payload.ck_weight if payload.ck_weight is not None else None)
        ck_w = payload.ck_weight if payload.ck_weight is not None else (100.0 - qt_w if qt_w is not None else None)
        if qt_w is not None and ck_w is not None and "qt_weight" in row and "ck_weight" in row:
            cur.execute(
                """
                UPDATE hust_courses
                SET status = ?, semester = ?, qt_score = ?, exam_score = ?, letter_grade = ?, grade_point = ?,
                    qt_weight = ?, ck_weight = ?, class_code = ?, schedule_info = ?, notes = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (status, semester, qt_score, exam_score, letter, grade_point, qt_w, ck_w, class_code, schedule_info, notes, course_id),
            )
        else:
            cur.execute(
                """
                UPDATE hust_courses
                SET status = ?, semester = ?, qt_score = ?, exam_score = ?, letter_grade = ?, grade_point = ?,
                    class_code = ?, schedule_info = ?, notes = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (status, semester, qt_score, exam_score, letter, grade_point, class_code, schedule_info, notes, course_id),
            )
        conn.commit()
        return {"status": "success", "summary": compute_hust_summary(conn)}
    finally:
        conn.close()


@router.post("/api/hust/courses")
def create_hust_course(payload: HustCourseCreate):
    code = (payload.code or "").strip().upper()
    name = (payload.name or "").strip()
    if not code or not name:
        raise HTTPException(status_code=400, detail="Course code and name are required")
    credits = int(payload.credits)
    if credits < 0 or credits > 20:
        raise HTTPException(status_code=400, detail="Credits must be between 0 and 20")
    mod_group = (payload.module_group or "KTBT").strip().upper()
    if mod_group not in VALID_MODULE_GROUPS:
        raise HTTPException(status_code=400, detail=f"Invalid module_group: {mod_group}")
    status = (payload.status or "planned").strip()
    if status not in VALID_COURSE_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status; expected completed, in_progress, or planned")

    conn = get_db_connection()
    try:
        ensure_hust_seeded(conn)
        cur = conn.cursor()
        dup = cur.execute("SELECT id FROM hust_courses WHERE code = ?", (code,)).fetchone()
        if dup:
            raise HTTPException(status_code=409, detail=f"Course code {code} already exists")
        cur.execute(
            """
            INSERT INTO hust_courses (code, name, credits, module_group, module_tags, recommended_term, is_elective, status, semester, class_code, schedule_info, notes)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
            """,
            (
                code, name, credits,
                mod_group,
                (payload.module_tags or "").strip(),
                max(1, min(12, int(payload.recommended_term or 3))),
                status,
                (payload.semester or "").strip(),
                (payload.class_code or "").strip(),
                (payload.schedule_info or "").strip(),
                (payload.notes or "").strip(),
            ),
        )
        conn.commit()
        return {"status": "success", "summary": compute_hust_summary(conn)}
    except HTTPException:
        raise
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=400, detail=f"Could not add course: {e}")
    finally:
        conn.close()


@router.post("/api/hust/simulate")
def simulate_hust_cpa(payload: HustSimulatePayload):
    conn = get_db_connection()
    try:
        ensure_hust_seeded(conn)
        rows = [dict(r) for r in conn.execute("SELECT code, credits, status, grade_point FROM hust_courses").fetchall()]
        completed_map = {
            r["code"]: (int(r["credits"] or 0), float(r["grade_point"] or 0))
            for r in rows
            if r["status"] == "completed" and int(r["credits"] or 0) > 0 and r["grade_point"] is not None
        }
        base_tc = sum(tc for tc, _ in completed_map.values())
        base_pts = sum(tc * gp for tc, gp in completed_map.values())

        sim_tc = 0
        sim_pts = 0.0
        replaced_tc = 0
        replaced_pts = 0.0
        course_tc_map = {r["code"]: int(r["credits"] or 0) for r in rows}
        for code, letter in (payload.grades or {}).items():
            code_u = code.strip().upper()
            tc = course_tc_map.get(code_u, 0)
            gp = HUST_GRADE_MAP.get((letter or "").strip().upper())
            if tc > 0 and gp is not None:
                sim_tc += tc
                sim_pts += tc * gp
                if code_u in completed_map:
                    old_tc, old_gp = completed_map[code_u]
                    replaced_tc += old_tc
                    replaced_pts += old_tc * old_gp

        proj_term_gpa = round(sim_pts / sim_tc, 2) if sim_tc > 0 else None
        total_tc = (base_tc - replaced_tc) + sim_tc
        proj_cpa = round(((base_pts - replaced_pts) + sim_pts) / total_tc, 2) if total_tc > 0 else 0.0
        return {
            "simulated_credits": sim_tc,
            "projected_term_gpa": proj_term_gpa,
            "projected_cpa": proj_cpa,
            "projected_classification": _classify_cpa(proj_cpa),
        }
    finally:
        conn.close()


_HUST_SCORE_CUTOFFS: List[Tuple[float, str, float]] = [
    (9.5, "A+", 4.0),
    (8.5, "A", 4.0),
    (8.0, "B+", 3.5),
    (7.0, "B", 3.0),
    (6.5, "C+", 2.5),
    (5.5, "C", 2.0),
    (5.0, "D+", 1.5),
    (4.0, "D", 1.0),
]


def _required_exam_for_letter(min_total_10: float, midterm_score: Optional[float], midterm_weight: float) -> Optional[float]:
    if midterm_score is None:
        return None
    exam_w = 1.0 - midterm_weight
    if exam_w <= 0:
        return None
    needed = (min_total_10 - midterm_score * midterm_weight) / exam_w
    return round(max(0.0, needed), 2)


def compute_gpa_what_if(
    conn,
    target_cpa: Optional[float] = None,
    midterm_score: Optional[float] = None,
    midterm_weight: float = 0.3,
    course_credits: Optional[int] = None,
    course_name: str = "",
) -> Dict[str, Any]:
    """Compute required term GPA and final-exam score thresholds using real hust_courses & hust_profile."""
    if target_cpa is not None and (not math.isfinite(target_cpa) or target_cpa < 0.0 or target_cpa > 4.0):
        raise ValueError("target_cpa must be between 0.0 and 4.0")
    if midterm_score is not None and (not math.isfinite(midterm_score) or midterm_score < 0.0 or midterm_score > 10.0):
        raise ValueError("midterm_score must be between 0.0 and 10.0")
    if not math.isfinite(midterm_weight) or midterm_weight < 0.0 or midterm_weight >= 1.0:
        raise ValueError("midterm_weight must be in [0.0, 1.0)")
    if course_credits is not None and (int(course_credits) < 0 or int(course_credits) > 20):
        raise ValueError("course_credits must be between 0 and 20")

    ensure_hust_seeded(conn)
    profile_row = conn.execute("SELECT * FROM hust_profile WHERE id = 1").fetchone()
    profile = dict(profile_row) if profile_row else {}
    eff_target = float(target_cpa) if target_cpa is not None else float(profile.get("target_cpa") or 3.20)
    total_req = int(profile.get("total_required_credits") or 132)

    try:
        rows = [dict(r) for r in conn.execute("SELECT code, name, credits, status, grade_point, qt_score, qt_weight, ck_weight FROM hust_courses").fetchall()]
    except Exception:
        rows = [dict(r) for r in conn.execute("SELECT code, name, credits, status, grade_point, qt_score FROM hust_courses").fetchall()]
    completed_cpa = [
        r for r in rows
        if r.get("status") == "completed" and int(r.get("credits") or 0) > 0 and r.get("grade_point") is not None
    ]
    in_progress_cpa = [
        r for r in rows
        if r.get("status") == "in_progress" and int(r.get("credits") or 0) > 0
    ]

    attempted_tc = sum(int(r.get("credits") or 0) for r in completed_cpa)
    earned_tc = sum(int(r.get("credits") or 0) for r in completed_cpa if float(r.get("grade_point") or 0) >= 1.0)
    total_pts = sum(int(r.get("credits") or 0) * float(r.get("grade_point") or 0) for r in completed_cpa)
    current_cpa = round(total_pts / attempted_tc, 2) if attempted_tc > 0 else 0.0
    in_prog_tc = sum(int(r.get("credits") or 0) for r in in_progress_cpa)
    remaining_tc = max(0, total_req - earned_tc)

    matched_course: Optional[Dict[str, Any]] = None
    q_name = (course_name or "").strip().lower()
    if q_name:
        for r in in_progress_cpa + rows:
            if q_name == str(r.get("code") or "").strip().lower() or q_name in str(r.get("name") or "").strip().lower():
                matched_course = r
                break

    eff_credits = int(course_credits) if course_credits is not None else (
        int(matched_course.get("credits") or 0) if matched_course else 3
    )
    eff_midterm = midterm_score
    if eff_midterm is None and matched_course and matched_course.get("qt_score") is not None:
        eff_midterm = float(matched_course["qt_score"])
    eff_weight = float(midterm_weight)
    if matched_course and matched_course.get("qt_weight") is not None and abs(midterm_weight - 0.3) < 1e-6:
        try:
            raw_w = float(matched_course["qt_weight"])
            if 0.0 <= raw_w <= 100.0:
                eff_weight = raw_w / 100.0 if raw_w > 1.0 else raw_w
        except Exception:
            pass

    needed_gpa_current = None
    if in_prog_tc > 0:
        needed_gpa_current = round(
            ((eff_target * (attempted_tc + in_prog_tc)) - total_pts) / in_prog_tc,
            2,
        )
    needed_gpa_remaining = None
    if remaining_tc > 0:
        needed_gpa_remaining = round(
            ((eff_target * total_req) - total_pts) / remaining_tc,
            2,
        )

    course_grade_scenarios: List[Dict[str, Any]] = []
    if eff_credits > 0:
        for min_10, letter, gp in _HUST_SCORE_CUTOFFS:
            proj_cpa = round((total_pts + eff_credits * gp) / (attempted_tc + eff_credits), 2) if (attempted_tc + eff_credits) > 0 else gp
            req_exam = _required_exam_for_letter(min_10, eff_midterm, eff_weight)
            feasible = True if req_exam is None else (3.0 <= req_exam <= 10.0)
            if req_exam is not None and req_exam < 3.0:
                # HUST passing floor rule: exam score < 3.0 is point F
                req_exam_capped = 3.0
                feasible = True
            else:
                req_exam_capped = req_exam
            course_grade_scenarios.append({
                "letter_grade": letter,
                "grade_point": gp,
                "min_total_10": min_10,
                "required_final_exam": req_exam_capped,
                "feasible": feasible,
                "projected_cpa": proj_cpa,
                "projected_delta": round(proj_cpa - current_cpa, 2),
            })

    return {
        "current_cpa": current_cpa,
        "classification": _classify_cpa(current_cpa),
        "target_cpa": eff_target,
        "attempted_credits": attempted_tc,
        "earned_credits": earned_tc,
        "in_progress_credits": in_prog_tc,
        "remaining_credits": remaining_tc,
        "needed_gpa_current_term": needed_gpa_current,
        "needed_gpa_remaining_all": needed_gpa_remaining,
        "current_term_feasible": (needed_gpa_current is not None and needed_gpa_current <= 4.0),
        "course_context": {
            "course_code": matched_course.get("code") if matched_course else "",
            "course_name": (matched_course.get("name") if matched_course else course_name.strip()),
            "credits": eff_credits,
            "midterm_score": eff_midterm,
            "midterm_weight": round(eff_weight, 2),
        },
        "course_scenarios": course_grade_scenarios,
    }


@router.get("/api/hust/what-if")
def get_hust_what_if(
    target_cpa: Optional[float] = Query(None, ge=0.0, le=4.0),
    midterm_score: Optional[float] = Query(None, ge=0.0, le=10.0),
    midterm_weight: float = Query(0.3, ge=0.0, lt=1.0),
    course_credits: Optional[int] = Query(None, ge=0, le=20),
    course_name: str = Query(""),
):
    for name, fval in (("target_cpa", target_cpa), ("midterm_score", midterm_score), ("midterm_weight", midterm_weight)):
        if fval is not None and not math.isfinite(fval):
            raise HTTPException(status_code=400, detail=f"Invalid {name}")
    conn = get_db_connection()
    try:
        return compute_gpa_what_if(
            conn,
            target_cpa=target_cpa,
            midterm_score=midterm_score,
            midterm_weight=midterm_weight,
            course_credits=course_credits,
            course_name=course_name,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    finally:
        conn.close()


@router.get("/api/hust/exam-countdown")
def get_hust_exam_countdown():
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    today = datetime.datetime.now(vn_tz).date()
    today_iso = today.isoformat()
    conn = get_db_connection()
    try:
        raw_exams = _load_upcoming_hust_exams(conn)
        exams = []
        for ex in raw_exams:
            d_str = str(ex.get("date") or "").strip()[:10]
            days_until = ex.get("days_until")
            if days_until is not None and days_until < 0:
                continue
            course_name = str(ex.get("course_name") or "").strip()
            course_code = str(ex.get("course_code") or "").strip()
            display_title = f"{course_name} ({course_code})" if course_code else course_name
            exams.append({
                "id": ex.get("id"),
                "date": d_str,
                "start_time": str(ex.get("start_time") or ""),
                "end_time": str(ex.get("end_time") or ""),
                "title": display_title or str(ex.get("title") or "Kỳ thi"),
                "course_name": course_name,
                "course_code": course_code,
                "exam_type": str(ex.get("exam_type") or "midterm"),
                "exam_type_label": str(ex.get("exam_type_label") or ""),
                "location": str(ex.get("location") or ""),
                "topics": str(ex.get("topics") or ""),
                "days_until": days_until,
            })
        next_exam = next((e for e in exams if e.get("days_until") is not None), exams[0] if exams else None)
        return {
            "today": today_iso,
            "next_exam": next_exam,
            "exams": exams,
        }
    finally:
        conn.close()


_EXAM_TYPE_LABELS = {
    "midterm": "Giữa kì",
    "final": "Cuối kì",
    "quiz": "Kiểm tra",
}


def _normalize_exam_type(raw: str) -> str:
    low = (raw or "").strip().lower()
    if any(k in low for k in ("cuối", "cuoi", "final", "ck")):
        return "final"
    if any(k in low for k in ("kiểm tra", "kiem tra", "quiz", "kt", "test", "15p", "1 tiết")):
        return "quiz"
    return "midterm"


def _exam_type_label(exam_type: str) -> str:
    return _EXAM_TYPE_LABELS.get(_normalize_exam_type(exam_type), "Giữa kì")


def _load_upcoming_hust_exams(
    conn,
    prefetched_exams: Optional[List[Any]] = None,
    prefetched_cal: Optional[List[Any]] = None,
) -> List[Dict[str, Any]]:
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    today = datetime.datetime.now(vn_tz).date()
    today_iso = today.isoformat()
    out: List[Dict[str, Any]] = []
    seen_keys = set()

    if prefetched_exams is not None:
        rows = prefetched_exams
    else:
        try:
            rows = conn.execute(
                """
                SELECT * FROM hust_exams
                WHERE date = '' OR date >= ?
                ORDER BY CASE WHEN date = '' THEN 1 ELSE 0 END, date ASC, start_time ASC, id DESC
                """,
                (today_iso,),
            ).fetchall()
        except Exception:
            rows = []

    for r in rows:
        item = dict(r)
        d_str = str(item.get("date") or "").strip()[:10]
        days_until = None
        if len(d_str) == 10:
            try:
                days_until = (datetime.date.fromisoformat(d_str) - today).days
            except Exception:
                days_until = None
        etype = _normalize_exam_type(str(item.get("exam_type") or "midterm"))
        item["exam_type"] = etype
        item["exam_type_label"] = _exam_type_label(etype)
        item["days_until"] = days_until
        out.append(item)
        code_k = str(item.get("course_code") or "").strip().upper()
        name_k = str(item.get("course_name") or "").strip().lower()
        if code_k:
            seen_keys.add((d_str, code_k))
        if name_k:
            seen_keys.add((d_str, name_k))

    if prefetched_cal is not None:
        cal_rows = prefetched_cal
    else:
        try:
            cal_rows = conn.execute(
                """
                SELECT date, start_time, end_time, title, location, description
                FROM calendar_events
                WHERE date >= ? AND (title LIKE '%Thi CK%' OR title LIKE '%Thi GK%' OR title LIKE '%Lịch thi%' OR description LIKE '%Lịch thi%')
                ORDER BY date ASC, start_time ASC
                LIMIT 30
                """,
                (today_iso,),
            ).fetchall()
        except Exception:
            cal_rows = []

    for cr in cal_rows:
        d_str = str(cr["date"] or "").strip()[:10]
        raw_title = str(cr["title"] or "").strip()
        if not raw_title:
            continue
        etype = _normalize_exam_type(raw_title)
        clean_title = re.sub(r"^[^\w\u00C0-\u024F\u1E00-\u1EFF]+", "", raw_title).strip()
        clean_title = re.sub(
            r"^(?:Thi\s+(?:CK|GK|Giữa\s*k[ìy]|Cuối\s*k[ìy]|Kiểm\s*tra)|Lịch\s+thi)\s*:\s*",
            "",
            clean_title,
            flags=re.IGNORECASE,
        ).strip()
        course_code = ""
        m_code = re.search(r"\(([A-Z]{2,4}\d{3,4}[A-Z]?)\)\s*$", clean_title)
        if m_code:
            course_code = m_code.group(1).upper()
            clean_title = clean_title[:m_code.start()].strip()

        if (course_code and (d_str, course_code) in seen_keys) or (clean_title.lower() and (d_str, clean_title.lower()) in seen_keys):
            continue

        days_until = None
        if len(d_str) == 10:
            try:
                days_until = (datetime.date.fromisoformat(d_str) - today).days
            except Exception:
                days_until = None

        out.append({
            "id": None,
            "course_code": course_code,
            "course_name": clean_title or raw_title,
            "exam_type": etype,
            "exam_type_label": _exam_type_label(etype),
            "date": d_str,
            "start_time": str(cr["start_time"] or ""),
            "end_time": str(cr["end_time"] or ""),
            "location": str(cr["location"] or ""),
            "topics": "",
            "notes": str(cr["description"] or ""),
            "source": "calendar",
            "days_until": days_until,
        })

    out.sort(key=lambda x: (1 if not x.get("date") else 0, str(x.get("date") or ""), str(x.get("start_time") or "")))
    return out


class HustExamCreate(BaseModel):
    course_name: str
    course_code: str = ""
    exam_type: str = "midterm"
    date: str = ""
    start_time: str = ""
    end_time: str = ""
    location: str = ""
    topics: str = ""
    notes: str = ""
    source: str = "manual"


@router.get("/api/hust/exams")
def list_hust_exams():
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    today_iso = datetime.datetime.now(vn_tz).date().isoformat()
    conn = get_db_connection()
    try:
        return {"today": today_iso, "exams": _load_upcoming_hust_exams(conn)}
    finally:
        conn.close()


@router.post("/api/hust/exams")
def create_hust_exam(payload: HustExamCreate):
    course_name = (payload.course_name or "").strip()
    if not course_name:
        raise HTTPException(status_code=400, detail="Course name is required")
    course_code = (payload.course_code or "").strip().upper()
    etype = _normalize_exam_type(payload.exam_type)
    date_str = (payload.date or "").strip()[:10]
    start_time = (payload.start_time or "").strip()[:5]
    end_time = (payload.end_time or "").strip()[:5]
    location = (payload.location or "").strip()
    topics = (payload.topics or "").strip()
    notes = (payload.notes or "").strip()
    source = (payload.source or "manual").strip() or "manual"

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO hust_exams (
                course_code, course_name, exam_type, date, start_time, end_time,
                location, topics, notes, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (course_code, course_name, etype, date_str, start_time, end_time, location, topics, notes, source),
        )
        new_id = cur.lastrowid

        if len(date_str) == 10:
            try:
                datetime.date.fromisoformat(date_str)
                cal_title = f"Thi {_exam_type_label(etype)}: {course_name}"
                if course_code:
                    cal_title += f" ({course_code})"
                existing_cal = cur.execute(
                    "SELECT id FROM calendar_events WHERE date = ? AND title = ?",
                    (date_str, cal_title),
                ).fetchone()
                if not existing_cal:
                    cal_desc = f"Lịch thi {_exam_type_label(etype)}"
                    if topics:
                        cal_desc += f". Kiến thức: {topics}"
                    cur.execute(
                        """
                        INSERT INTO calendar_events (
                            id, google_event_id, date, start_time, end_time, all_day,
                            title, location, description, synced_to_google, updated_at
                        ) VALUES (?, '', ?, ?, ?, ?, ?, ?, ?, 0, CURRENT_TIMESTAMP)
                        """,
                        (
                            f"exam:{new_id}",
                            date_str,
                            start_time or "08:00",
                            end_time or start_time or "09:30",
                            0 if start_time else 1,
                            cal_title,
                            location,
                            cal_desc,
                        ),
                    )
            except Exception as cal_exc:
                logger.warning(f"[HUST Exam] Failed to mirror exam {new_id} to calendar_events: {cal_exc}")

        conn.commit()
        return {"status": "success", "id": new_id, "exams": _load_upcoming_hust_exams(conn)}
    finally:
        conn.close()


class HustExamUpdate(BaseModel):
    course_name: Optional[str] = None
    course_code: Optional[str] = None
    exam_type: Optional[str] = None
    date: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    location: Optional[str] = None
    topics: Optional[str] = None
    notes: Optional[str] = None


_HUST_WEEKDAY_MAP = {
    "2": 0, "3": 1, "4": 2, "5": 3, "6": 4, "7": 5, "cn": 6,
}
_HUST_SLOT_RE = re.compile(
    r"(?:Sáng|Chiều|Tối)?\s*(?:T([2-7])|(CN))\s+(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})(?:[^|]*?([A-Z]\d+[A-Z]?-\d{2,4}|TC-\d{2,4}|NTD|SVD))?",
    re.IGNORECASE,
)


def project_hust_classes_for_range(conn, start_iso: str, end_iso: str) -> List[Dict[str, Any]]:
    """Project weekly HUST in_progress course classes into calendar event dicts for [start_iso, end_iso]."""
    try:
        start_d = datetime.date.fromisoformat(start_iso[:10])
        end_d = datetime.date.fromisoformat(end_iso[:10])
    except Exception:
        return []
    if end_d < start_d or (end_d - start_d).days > 366:
        return []

    try:
        courses = conn.execute(
            "SELECT code, name, class_code, schedule_info FROM hust_courses WHERE status = 'in_progress' AND COALESCE(schedule_info, '') != ''"
        ).fetchall()
    except Exception:
        return []

    parsed_slots: List[Dict[str, Any]] = []
    for c in courses:
        code = str(c["code"] or "").strip()
        name = str(c["name"] or "").strip()
        class_code = str(c["class_code"] or "").strip()
        sched = str(c["schedule_info"] or "")
        for m in _HUST_SLOT_RE.finditer(sched):
            wd_key = (m.group(1) or m.group(2) or "").lower()
            wd = _HUST_WEEKDAY_MAP.get(wd_key)
            if wd is None:
                continue
            st_raw = m.group(3)
            en_raw = m.group(4)
            st = f"{int(st_raw.split(':')[0]):02d}:{st_raw.split(':')[1]}"
            en = f"{int(en_raw.split(':')[0]):02d}:{en_raw.split(':')[1]}"
            room = (m.group(5) or "").strip()
            if not room:
                # Try to find room after pipe nearby
                room_m = re.search(r"\b([A-Z]\d+[A-Z]?-\d{2,4}|TC-\d{2,4}|NTD|SVD)\b", sched)
                if room_m:
                    room = room_m.group(1)
            parsed_slots.append({
                "code": code,
                "name": name,
                "class_code": class_code,
                "weekday": wd,
                "start_time": st,
                "end_time": en,
                "location": room,
            })

    if not parsed_slots:
        return []

    out: List[Dict[str, Any]] = []
    cur = start_d
    while cur <= end_d:
        wd = cur.weekday()
        d_iso = cur.isoformat()
        for sl in parsed_slots:
            if sl["weekday"] == wd:
                out.append({
                    "id": f"hust_class:{sl['code']}:{d_iso}:{sl['start_time']}",
                    "date": d_iso,
                    "end_date": d_iso,
                    "start_time": sl["start_time"],
                    "end_time": sl["end_time"],
                    "time": f"{sl['start_time']} - {sl['end_time']}",
                    "all_day": False,
                    "title": f"{sl['name']} ({sl['code']})" if sl["code"] else sl["name"],
                    "source": "hust_class",
                    "subtitle": f"Lớp {sl['class_code']}" if sl["class_code"] else "Lịch học HUST",
                    "location": sl["location"],
                    "status": "scheduled",
                })
        cur += datetime.timedelta(days=1)
    return out


@router.put("/api/hust/exams/{exam_id}")
def update_hust_exam(exam_id: int, payload: HustExamUpdate):
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM hust_exams WHERE id = ?", (exam_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Exam not found")
        ex = dict(row)

        course_name = (payload.course_name if payload.course_name is not None else ex.get("course_name") or "").strip()
        if not course_name:
            raise HTTPException(status_code=400, detail="Course name is required")
        course_code = (payload.course_code if payload.course_code is not None else ex.get("course_code") or "").strip().upper()
        etype = _normalize_exam_type(payload.exam_type if payload.exam_type is not None else str(ex.get("exam_type") or "midterm"))
        date_str = (payload.date if payload.date is not None else str(ex.get("date") or "")).strip()[:10]
        if date_str:
            try:
                datetime.date.fromisoformat(date_str)
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid exam date; expected YYYY-MM-DD")
        start_time = (payload.start_time if payload.start_time is not None else str(ex.get("start_time") or "")).strip()[:5]
        end_time = (payload.end_time if payload.end_time is not None else str(ex.get("end_time") or "")).strip()[:5]
        location = (payload.location if payload.location is not None else str(ex.get("location") or "")).strip()
        topics = (payload.topics if payload.topics is not None else str(ex.get("topics") or "")).strip()
        notes = (payload.notes if payload.notes is not None else str(ex.get("notes") or "")).strip()

        cur.execute(
            """
            UPDATE hust_exams
            SET course_code = ?, course_name = ?, exam_type = ?, date = ?, start_time = ?,
                end_time = ?, location = ?, topics = ?, notes = ?
            WHERE id = ?
            """,
            (course_code, course_name, etype, date_str, start_time, end_time, location, topics, notes, exam_id),
        )

        cal_id = f"exam:{exam_id}"
        if len(date_str) == 10:
            cal_title = f"Thi {_exam_type_label(etype)}: {course_name}"
            if course_code:
                cal_title += f" ({course_code})"
            cal_desc = f"Lịch thi {_exam_type_label(etype)}"
            if topics:
                cal_desc += f". Kiến thức: {topics}"
            cur.execute(
                """
                INSERT INTO calendar_events (
                    id, google_event_id, date, start_time, end_time, all_day,
                    title, location, description, synced_to_google, updated_at
                ) VALUES (?, '', ?, ?, ?, ?, ?, ?, ?, 0, CURRENT_TIMESTAMP)
                ON CONFLICT(id) DO UPDATE SET
                    date = excluded.date,
                    start_time = excluded.start_time,
                    end_time = excluded.end_time,
                    all_day = excluded.all_day,
                    title = excluded.title,
                    location = excluded.location,
                    description = excluded.description,
                    synced_to_google = 0,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    cal_id,
                    date_str,
                    start_time or "08:00",
                    end_time or start_time or "09:30",
                    0 if start_time else 1,
                    cal_title,
                    location,
                    cal_desc,
                ),
            )
        else:
            cur.execute("DELETE FROM calendar_events WHERE id = ?", (cal_id,))

        conn.commit()
        return {"status": "success", "id": exam_id, "exams": _load_upcoming_hust_exams(conn)}
    finally:
        conn.close()


@router.delete("/api/hust/exams/{exam_id}")
def delete_hust_exam(exam_id: int):
    conn = get_db_connection()
    try:
        conn.execute("DELETE FROM hust_exams WHERE id = ?", (exam_id,))
        conn.execute("DELETE FROM calendar_events WHERE id = ?", (f"exam:{exam_id}",))
        conn.commit()
        return {"status": "success", "exams": _load_upcoming_hust_exams(conn)}
    finally:
        conn.close()


@router.post("/api/hust/import-csv")
def import_hust_sis_csv(payload: Dict[str, Any] = Body(...)):
    """Bulk import/update HUST courses/grades or exam rooms from SIS/CTDT CSV or TSV text."""
    raw_csv = str((payload or {}).get("csv_text") or (payload or {}).get("text") or "").strip()
    if not raw_csv:
        raise HTTPException(status_code=400, detail="csv_text is required")
    delimiter = "\t" if "\t" in raw_csv.splitlines()[0] else ","
    reader = csv.DictReader(io.StringIO(raw_csv), delimiter=delimiter)

    def _parse_sis_score(raw_s: str) -> Optional[float]:
        s_clean = (raw_s or "").strip().replace(",", ".")
        if not s_clean:
            return None
        try:
            v = float(s_clean)
            if math.isfinite(v) and 0.0 <= v <= 10.0:
                return round(v, 2)
        except Exception:
            pass
        return None

    updated = 0
    inserted = 0
    exams_added = 0
    row_count = 0
    conn = get_db_connection()
    try:
        ensure_hust_seeded(conn)
        cur = conn.cursor()
        for row in reader:
            row_count += 1
            if row_count > 500:
                break
            norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items() if k}
            code = (norm.get("code") or norm.get("course_code") or norm.get("mã hp") or norm.get("ma hp") or "").upper()
            if not code:
                continue
            name = norm.get("name") or norm.get("course_name") or norm.get("tên hp") or norm.get("ten hp") or code
            semester = norm.get("semester") or norm.get("học kỳ") or norm.get("hoc ky") or ""
            raw_letter = (norm.get("letter_grade") or norm.get("grade") or norm.get("điểm chữ") or norm.get("diem chu") or "").upper()
            letter = raw_letter if raw_letter in HUST_GRADE_MAP else ""
            gp = HUST_GRADE_MAP.get(letter) if letter else None
            qt_raw = norm.get("qt_score") or norm.get("qt") or norm.get("điểm qt") or ""
            ex_raw = norm.get("exam_score") or norm.get("ck") or norm.get("điểm thi") or ""
            qt_val = _parse_sis_score(qt_raw)
            ex_val = _parse_sis_score(ex_raw)
            class_code = norm.get("class_code") or norm.get("mã lớp") or ""
            schedule_info = norm.get("schedule_info") or norm.get("lịch học") or ""

            existing = cur.execute("SELECT id, status FROM hust_courses WHERE code = ?", (code,)).fetchone()
            status_val = "completed" if gp is not None else (norm.get("status") or ("in_progress" if semester else "planned"))
            if status_val not in VALID_COURSE_STATUSES:
                status_val = "planned"

            if existing:
                cur.execute(
                    """
                    UPDATE hust_courses
                    SET status = COALESCE(NULLIF(?, ''), status),
                        semester = COALESCE(NULLIF(?, ''), semester),
                        qt_score = COALESCE(?, qt_score),
                        exam_score = COALESCE(?, exam_score),
                        letter_grade = COALESCE(NULLIF(?, ''), letter_grade),
                        grade_point = COALESCE(?, grade_point),
                        class_code = COALESCE(NULLIF(?, ''), class_code),
                        schedule_info = COALESCE(NULLIF(?, ''), schedule_info),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (status_val, semester, qt_val, ex_val, letter, gp, class_code, schedule_info, existing["id"]),
                )
                updated += 1
            else:
                credits_raw = norm.get("credits") or norm.get("tc") or "2"
                credits = int(credits_raw) if credits_raw.isdigit() else 2
                mod_g = (norm.get("module_group") or "KTBT").upper()
                if mod_g not in VALID_MODULE_GROUPS:
                    mod_g = "KTBT"
                cur.execute(
                    """
                    INSERT INTO hust_courses (code, name, credits, module_group, status, semester, qt_score, exam_score, letter_grade, grade_point, class_code, schedule_info)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (code, name, max(0, min(20, credits)), mod_g, status_val, semester, qt_val, ex_val, letter, gp, class_code, schedule_info),
                )
                inserted += 1

            exam_date = (norm.get("exam_date") or norm.get("ngày thi") or "")[:10]
            exam_room = norm.get("exam_room") or norm.get("phòng thi") or ""
            exam_time = (norm.get("exam_time") or norm.get("giờ thi") or "")[:5]
            if len(exam_date) == 10:
                try:
                    datetime.date.fromisoformat(exam_date)
                    exists_ex = cur.execute(
                        "SELECT id FROM hust_exams WHERE course_code = ? AND date = ?",
                        (code, exam_date),
                    ).fetchone()
                    if not exists_ex:
                        cur.execute(
                            """
                            INSERT INTO hust_exams (course_code, course_name, exam_type, date, start_time, location, source)
                            VALUES (?, ?, 'final', ?, ?, ?, 'sis_csv')
                            """,
                            (code, name, exam_date, exam_time, exam_room),
                        )
                        exams_added += 1
                except Exception:
                    pass

        conn.commit()
        return {
            "status": "ok",
            "updated": updated,
            "inserted": inserted,
            "exams_added": exams_added,
            "summary": compute_hust_summary(conn),
        }
    finally:
        conn.close()
