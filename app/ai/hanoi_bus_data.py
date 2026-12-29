import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.bounded_state import bounded_set

logger = logging.getLogger("life_hub.hanoi_bus")

_BUS_CACHE_LOCK = threading.Lock()
_BUS_STOPS_CACHE: Dict[str, Tuple[float, List[str]]] = {}
_BUS_CACHE_TTL_SEC = 86400.0  # 24h
_BUS_HTTP_CLIENT: Optional[httpx.Client] = None


def _get_bus_http_client() -> httpx.Client:
    global _BUS_HTTP_CLIENT
    with _BUS_CACHE_LOCK:
        if _BUS_HTTP_CLIENT is None or _BUS_HTTP_CLIENT.is_closed:
            _BUS_HTTP_CLIENT = httpx.Client(
                timeout=httpx.Timeout(8.0, connect=4.0),
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
                headers={"User-Agent": "LifeHubOS/3.7 (hanoi bus lookup)"},
            )
        return _BUS_HTTP_CLIENT

HANOI_BUS_DIRECTORY: Dict[str, Dict[str, Any]] = {
    "E01": {
        "name": "VinBus E01 (Mỹ Đình - Ngã Tư Sở - Vinhomes Ocean Park)",
        "corridor": "Bến xe Mỹ Đình - Phạm Hùng - Khuất Duy Tiến - Ngã Tư Sở - Trường Chinh - Minh Khai - Cầu Vĩnh Tuy - Cổ Linh - Vinhomes Ocean Park",
        "key_stops": ["Bến xe Mỹ Đình", "Ngã Tư Sở", "Times City", "Cầu Vĩnh Tuy", "Aeon Mall Long Biên", "Điểm cuối OCP 2,3"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "8.000đ - 9.000đ",
        "user_tip": "Tuyến về Ocean Park: xuống điểm cuối OCP 2,3.",
    },
    "E02": {
        "name": "VinBus E02 (Hào Nam - Hồ Gươm - Vinhomes Ocean Park)",
        "corridor": "Hào Nam - Cát Linh - Văn Miếu - Hồ Gươm - Cầu Chương Dương - Nguyễn Văn Cừ - Cổ Linh - Vinhomes Ocean Park",
        "key_stops": ["Hào Nam", "Hồ Gươm", "Cầu Chương Dương", "Nguyễn Văn Cừ", "Cổ Linh", "Ocean Park"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "8.000đ - 9.000đ",
        "user_tip": "Tuyến kết nối thẳng trung tâm Hồ Gươm và Ocean Park.",
    },
    "E03": {
        "name": "VinBus E03 (Mỹ Đình - ĐH Bách Khoa - Vinhomes Ocean Park)",
        "corridor": "Hàm Nghi (Mỹ Đình) - Thái Hà - Chùa Bộc - Xã Đàn - Đại Cồ Việt (HUST) - Minh Khai - Cầu Vĩnh Tuy - Cổ Linh - Vinhomes Ocean Park",
        "key_stops": ["Mỹ Đình", "Thái Hà", "Ngã 3 Tạ Quang Bửu (HUST)", "Times City", "Aeon Mall Long Biên", "Ngọc Trai 06", "Ngọc Trai 08"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "8.000đ - 9.000đ",
        "user_tip": "Chiều đi HUST: lên ở Ngọc Trai 08 -> xuống Ngã 3 Tạ Quang Bửu. Chiều về OCP: lên đối diện Aeon Mall Long Biên -> xuống Ngọc Trai 06.",
    },
    "E04": {
        "name": "VinBus E04 (Vinhomes Smart City - Vincom Long Biên)",
        "corridor": "Smart City - Đại lộ Thăng Long - Trần Duy Hưng - Nguyễn Chí Thanh - Kim Mã - Phan Đình Phùng - Long Biên - Vincom Long Biên",
        "key_stops": ["Smart City", "BigC Thăng Long", "Kim Mã", "Long Biên", "Vincom Long Biên"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "8.000đ",
    },
    "E05": {
        "name": "VinBus E05 (Long Biên - Cầu Giấy - Vinhomes Smart City)",
        "corridor": "Long Biên - Yên Phụ - Bưởi - Cầu Giấy - Trần Duy Hưng - Đại lộ Thăng Long - Smart City",
        "key_stops": ["Long Biên", "Cầu Giấy", "BigC Thăng Long", "Smart City"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "8.000đ",
    },
    "E06": {
        "name": "VinBus E06 (Giáp Bát - Giải Phóng - Vinhomes Smart City)",
        "corridor": "Bến xe Giáp Bát - Giải Phóng - Kim Đồng - Khuất Duy Tiến - Đại lộ Thăng Long - Smart City",
        "key_stops": ["Giáp Bát", "Giải Phóng", "Khuất Duy Tiến", "Smart City"],
        "hours": "05:00 - 21:00",
        "freq_min": "20 phút",
        "fare": "8.000đ",
    },
    "E07": {
        "name": "VinBus E07 (Cửa Nam / Hồ Gươm - Cầu Giấy - Smart City)",
        "corridor": "Cửa Nam - Hồ Gươm - Điện Biên Phủ - Kim Mã - Cầu Giấy - Mỹ Đình - Smart City",
        "key_stops": ["Cửa Nam", "Hồ Gươm", "Kim Mã", "Cầu Giấy", "Smart City"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "8.000đ",
    },
    "E08": {
        "name": "VinBus E08 (Khu Liên cơ - Minh Khai - Times City)",
        "corridor": "Khu Liên cơ Võ Chí Công - Hoàng Hoa Thám - Liễu Giai - Kim Mã - Lê Duẩn - Trần Khát Chân - Times City",
        "key_stops": ["Võ Chí Công", "Kim Mã", "Công viên Thống Nhất", "Times City"],
        "hours": "05:00 - 21:00",
        "freq_min": "20 phút",
        "fare": "8.000đ",
    },
    "E09": {
        "name": "VinBus E09 (Vinhomes Smart City - Công viên nước Hồ Tây)",
        "corridor": "Smart City - Mễ Trì - Phạm Hùng - Hoàng Quốc Việt - Lạc Long Quân - Công viên nước Hồ Tây",
        "key_stops": ["Smart City", "Keangnam", "Hoàng Quốc Việt", "Hồ Tây"],
        "hours": "05:00 - 21:00",
        "freq_min": "20 phút",
        "fare": "8.000đ",
    },
    "E10": {
        "name": "VinBus E10 (Sân bay Nội Bài - Cầu Nhật Tân - Vinhomes Ocean Park)",
        "corridor": "Nội Bài - Võ Nguyên Giáp - Cầu Nhật Tân - Cầu Đông Trù - Cổ Linh - Aeon Mall Long Biên - Vinhomes Ocean Park",
        "key_stops": ["Nội Bài", "Đông Anh", "Cổ Linh", "Aeon Mall Long Biên", "S2.09 Ocean Park"],
        "hours": "05:00 - 22:00",
        "freq_min": "20-30 phút",
        "fare": "9.000đ",
        "user_tip": "Lên đối diện Aeon Mall Long Biên -> xuống trạm S2.09 (Ocean Park 1).",
    },
    "01": {
        "name": "Tuyến 01 (Bến xe Gia Lâm - Bến xe Yên Nghĩa)",
        "corridor": "Gia Lâm - Cầu Chương Dương - Hàng Đậu - Cửa Nam - Nguyễn Trãi - Hà Đông - Yên Nghĩa",
        "key_stops": ["Gia Lâm", "Hồ Gươm / Hàng Đậu", "Tôn Đức Thắng", "Ngã Tư Sở", "Hà Đông", "Yên Nghĩa"],
        "hours": "05:00 - 21:00",
        "freq_min": "10-15 phút",
        "fare": "7.000đ",
    },
    "02": {
        "name": "Tuyến 02 (Bác Cổ - Bến xe Yên Nghĩa)",
        "corridor": "Bác Cổ - Tràng Tiền - Cửa Nam - Nguyễn Trãi - Hà Đông - Yên Nghĩa",
        "key_stops": ["Bác Cổ", "Tràng Tiền", "Tôn Đức Thắng", "Ngã Tư Sở", "Yên Nghĩa"],
        "hours": "05:00 - 22:30",
        "freq_min": "8-12 phút",
        "fare": "7.000đ",
    },
    "03A": {
        "name": "Tuyến 03A (Bến xe Giáp Bát - Bến xe Gia Lâm)",
        "corridor": "Giáp Bát - Giải Phóng - Lê Duẩn - Ga Hà Nội - Trần Hưng Đạo - Trần Quang Khải - Cầu Chương Dương - Gia Lâm",
        "key_stops": ["Giáp Bát", "Bệnh viện Bạch Mai", "Công viên Thống Nhất", "Ga Hà Nội", "Gia Lâm"],
        "hours": "05:00 - 21:30",
        "freq_min": "10-15 phút",
        "fare": "7.000đ",
    },
    "04": {
        "name": "Tuyến 04 (Long Biên - Bến xe Nước Ngầm)",
        "corridor": "Long Biên - Trần Nhật Duật - Trần Khánh Dư - Lò Đúc - Kim Ngưu - Tam Trinh - Nước Ngầm",
        "key_stops": ["Long Biên", "Nhà Hát Lớn", "Lò Đúc", "Minh Khai", "Nước Ngầm"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "08A": {
        "name": "Tuyến 08A (Long Biên - ĐH Bách Khoa - Đông Mỹ)",
        "corridor": "Long Biên - Hồ Gươm - Phố Huế / Bà Triệu - Bạch Mai - ĐH Bách Khoa - Giải Phóng - Đông Mỹ",
        "key_stops": ["Long Biên", "Bờ Hồ", "Bạch Mai", "ĐH Bách Khoa", "Giáp Bát", "Đông Mỹ"],
        "hours": "05:00 - 22:30",
        "freq_min": "10-15 phút",
        "fare": "7.000đ",
    },
    "08B": {
        "name": "Tuyến 08B (Long Biên - Vạn Phúc Thanh Trì)",
        "corridor": "Long Biên - Bờ Hồ - Bạch Mai - ĐH Bách Khoa - Giải Phóng - Thanh Trì",
        "key_stops": ["Long Biên", "Hồ Gươm", "ĐH Bách Khoa", "Thanh Trì"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
    },
    "09A": {
        "name": "Tuyến 09A (Bờ Hồ - Cầu Giấy - Khu Liên cơ)",
        "corridor": "Bờ Hồ - Lê Thái Tổ - Điện Biên Phủ - Đội Cấn - Cầu Giấy - Võ Chí Công",
        "key_stops": ["Bờ Hồ", "Lăng Bác", "Ngọc Khánh", "Cầu Giấy", "Khu Liên cơ"],
        "hours": "05:00 - 21:00",
        "freq_min": "12-15 phút",
        "fare": "7.000đ",
    },
    "11": {
        "name": "Tuyến 11 (Công viên Thống Nhất - Học viện Nông nghiệp)",
        "corridor": "CV Thống Nhất - Trần Nhân Tông - Trần Khánh Dư - Cầu Chương Dương - Nguyễn Văn Cừ - Trâu Quỳ",
        "key_stops": ["CV Thống Nhất", "Nhà Hát Lớn", "Cầu Chương Dương", "Gia Lâm", "Học viện Nông nghiệp"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
    },
    "18": {
        "name": "Tuyến 18 (ĐH Kinh tế Quốc dân - ĐH Bách Khoa - Vòng quanh nội thành)",
        "corridor": "NEU - Trần Đại Nghĩa (HUST) - Lê Thanh Nghị - Phố Huế - Kim Mã - Láng - Trường Chinh - NEU",
        "key_stops": ["ĐH KTQD", "Trần Đại Nghĩa (HUST)", "Hồ Gươm", "Kim Mã", "Ngã Tư Sở"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
    },
    "21A": {
        "name": "Tuyến 21A (Bến xe Giáp Bát - ĐH Bách Khoa - Bến xe Yên Nghĩa)",
        "corridor": "Giáp Bát - Giải Phóng - Bạch Mai - Đại Cồ Việt (HUST) - Phạm Ngọc Thạch - Ngã Tư Sở - Hà Đông - Yên Nghĩa",
        "key_stops": ["Giáp Bát", "ĐH Bách Khoa", "Ngã Tư Sở", "Hà Đông", "Yên Nghĩa"],
        "hours": "05:00 - 22:00",
        "freq_min": "10-15 phút",
        "fare": "7.000đ",
    },
    "23": {
        "name": "Tuyến 23 (Nguyễn Công Trứ - ĐH Bách Khoa - Nguyễn Công Trứ)",
        "corridor": "Nguyễn Công Trứ - Lê Thanh Nghị (HUST) - Giảng Võ - Kim Mã - Long Biên - Lò Đúc - Nguyễn Công Trứ",
        "key_stops": ["Nguyễn Công Trứ", "Lê Thanh Nghị (HUST)", "Giảng Võ", "Long Biên"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
    },
    "26": {
        "name": "Tuyến 26 (Mai Động - ĐH Bách Khoa - SVĐ Quốc gia Mỹ Đình)",
        "corridor": "Mai Động - Thanh Nhàn - Lê Thanh Nghị (HUST) - Xã Đàn - Thái Hà - Cầu Giấy - Mỹ Đình",
        "key_stops": ["Mai Động", "SVĐ Bách Khoa", "Thái Hà", "Cầu Giấy", "SVĐ Mỹ Đình"],
        "hours": "05:00 - 22:00",
        "freq_min": "10-15 phút",
        "fare": "7.000đ",
    },
    "31": {
        "name": "Tuyến 31 (ĐH Bách Khoa - Hồ Gươm - ĐH Mỏ Địa chất)",
        "corridor": "Trần Đại Nghĩa (HUST) - Lê Thanh Nghị - Phố Huế - Hàng Bài - Hồ Gươm - Phan Đình Phùng - Chèm",
        "key_stops": ["Cổng Trần Đại Nghĩa (HUST)", "Bạch Mai", "Hồ Gươm", "Lạc Long Quân", "Chèm"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "32": {
        "name": "Tuyến 32 (Bến xe Giáp Bát - Nhổn)",
        "corridor": "Giáp Bát - Giải Phóng - Lê Duẩn - Kim Mã - Cầu Giấy - Xuân Thủy - Hồ Tùng Mậu - Nhổn",
        "key_stops": ["Giáp Bát", "CV Thống Nhất", "Kim Mã", "Cầu Giấy", "ĐH Quốc gia", "Nhổn"],
        "hours": "05:00 - 22:30",
        "freq_min": "5-10 phút",
        "fare": "7.000đ",
    },
    "40": {
        "name": "Tuyến 40 (Công viên Thống Nhất - Cầu Vĩnh Tuy - Như Quỳnh)",
        "corridor": "CV Thống Nhất - Đại Cồ Việt (HUST) - Minh Khai - Cầu Vĩnh Tuy - Cổ Linh - Trâu Quỳ - Như Quỳnh",
        "key_stops": ["CV Thống Nhất", "Đại Cồ Việt (HUST)", "Times City", "Aeon Mall Long Biên", "Trâu Quỳ", "Như Quỳnh"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "8.000đ",
    },
    "47A": {
        "name": "Tuyến 47A (Long Biên - Bát Tràng)",
        "corridor": "Long Biên - Cầu Chương Dương - Đê Xuân Quan - Bát Tràng",
        "key_stops": ["Long Biên", "Cầu Chương Dương", "Bát Tràng"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
    },
    "47B": {
        "name": "Tuyến 47B (ĐH Kinh tế Quốc dân / SVĐ Bách Khoa - Kiêu Kỵ)",
        "corridor": "Trần Đại Nghĩa / SVĐ Bách Khoa - Thanh Nhàn - Minh Khai - Cầu Vĩnh Tuy - Cổ Linh (Aeon Mall Long Biên) - Bát Tràng - Kiêu Kỵ",
        "key_stops": ["SVĐ Bách Khoa", "Thanh Nhàn", "Times City", "Đối diện Aeon Mall Long Biên", "Bát Tràng", "Kiêu Kỵ"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
        "user_tip": "Chiều về: lên tại SVĐ Bách Khoa -> xuống đối diện TTTM Aeon Mall Long Biên để đổi sang E01/E03/E10.",
    },
    "52A": {
        "name": "Tuyến 52A (Công viên Thống Nhất - Lệ Chi Gia Lâm)",
        "corridor": "CV Thống Nhất - Trần Khát Chân - Cầu Vĩnh Tuy - Cổ Linh - Trâu Quỳ - Lệ Chi",
        "key_stops": ["CV Thống Nhất", "Times City", "Cổ Linh", "Trâu Quỳ", "Lệ Chi"],
        "hours": "05:00 - 21:00",
        "freq_min": "20 phút",
        "fare": "8.000đ",
    },
    "55A": {
        "name": "Tuyến 55A (Times City - Cầu Giấy)",
        "corridor": "Times City - Minh Khai - Trần Khát Chân - Nguyễn Khoái - Cầu Chương Dương - Hồ Tây - Cầu Giấy",
        "key_stops": ["Times City", "Trần Quang Khải", "Yên Phụ", "Bưởi", "Cầu Giấy"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
    },
    "86": {
        "name": "Tuyến 86 (Ga Hà Nội - Hồ Gươm - Sân bay Nội Bài)",
        "corridor": "Ga Hà Nội - Lê Duẩn - Hồ Gươm - Long Biên - Cầu Nhật Tân - Sân bay Nội Bài",
        "key_stops": ["Ga Hà Nội", "Hồ Gươm", "Long Biên", "Nội Bài T1/T2"],
        "hours": "05:05 - 21:40",
        "freq_min": "25-30 phút",
        "fare": "45.000đ",
    },
    "203": {
        "name": "Tuyến 203 (Bến xe Giáp Bát - Gia Lâm - TP Bắc Ninh)",
        "corridor": "Giáp Bát - Giải Phóng - Cầu Chương Dương - Gia Lâm - Từ Sơn - TP Bắc Ninh",
        "key_stops": ["Giáp Bát", "Giải Phóng (gần HUST)", "Gia Lâm", "Từ Sơn", "TP Bắc Ninh"],
        "hours": "05:00 - 20:30",
        "freq_min": "15-20 phút",
        "fare": "10.000đ - 25.000đ",
    },
    "204": {
        "name": "Tuyến 204 (Long Biên - Thuận Thành Bắc Ninh)",
        "corridor": "Long Biên - Cầu Chương Dương - Gia Lâm - Phú Thị - Thuận Thành",
        "key_stops": ["Long Biên", "Gia Lâm", "Phú Thị", "Thuận Thành"],
        "hours": "05:00 - 20:00",
        "freq_min": "20 phút",
        "fare": "10.000đ - 20.000đ",
    },
    "212": {
        "name": "Tuyến 212 (Bến xe Mỹ Đình - Đông Anh - Từ Sơn - TP Bắc Ninh)",
        "corridor": "Mỹ Đình - Phạm Hùng - Cầu Thăng Long - Đông Anh - Từ Sơn - TP Bắc Ninh",
        "key_stops": ["Mỹ Đình", "Đông Anh", "Từ Sơn", "TP Bắc Ninh"],
        "hours": "05:00 - 20:30",
        "freq_min": "20-25 phút",
        "fare": "15.000đ - 30.000đ",
    },
    "43": {
        "name": "Tuyến 43 (Công viên Thống Nhất - Đông Anh)",
        "corridor": "Công viên Thống Nhất - Trần Nhân Tông - Lý Thường Kiệt - Long Biên - Cầu Chương Dương - Đông Anh",
        "key_stops": ["CV Thống Nhất (gần HUST)", "25 Lý Thường Kiệt", "Long Biên", "Đông Anh"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
    },
    "54": {
        "name": "Tuyến 54 (Long Biên - TP Bắc Ninh)",
        "corridor": "Long Biên - Cầu Chương Dương - Nguyễn Văn Cừ - Ngô Gia Tự - Từ Sơn - TP Bắc Ninh",
        "key_stops": ["Long Biên", "Gia Lâm", "Từ Sơn", "TP Bắc Ninh"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "10.000đ - 20.000đ",
    },
    "10A": {
        "name": "Tuyến 10A (Long Biên - Từ Sơn)",
        "corridor": "Long Biên - Cầu Chương Dương - Ngô Gia Tự - Yên Viên - Từ Sơn",
        "key_stops": ["Long Biên", "Gia Lâm", "Yên Viên", "Từ Sơn"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "8.000đ",
    },
    "10B": {
        "name": "Tuyến 10B (Long Biên - Trung Mầu)",
        "corridor": "Long Biên - Cầu Chương Dương - Gia Lâm - Trung Mầu",
        "key_stops": ["Long Biên", "Gia Lâm", "Trung Mầu"],
        "hours": "05:00 - 20:30",
        "freq_min": "20 phút",
        "fare": "8.000đ",
    },
    "14": {
        "name": "Tuyến 14 (Bờ Hồ - Cổ Nhuế)",
        "corridor": "Bờ Hồ - Hai Bà Trưng - Kim Mã - Hoàng Quốc Việt - Cổ Nhuế",
        "key_stops": ["Bờ Hồ", "Kim Mã", "Hoàng Quốc Việt", "Cổ Nhuế"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "17": {
        "name": "Tuyến 17 (Long Biên - Nội Bài)",
        "corridor": "Long Biên - Cầu Chương Dương - Đông Anh - Sân bay Nội Bài",
        "key_stops": ["Long Biên", "Đông Anh", "Nội Bài"],
        "hours": "05:00 - 22:00",
        "freq_min": "15 phút",
        "fare": "9.000đ",
    },
    "22A": {
        "name": "Tuyến 22A (Bến xe Gia Lâm - KĐT Trung Văn)",
        "corridor": "Gia Lâm - Cầu Chương Dương - Trần Quang Khải - Kim Mã - Nguyễn Trãi - Trung Văn",
        "key_stops": ["Gia Lâm", "Long Biên", "Kim Mã", "Trung Văn"],
        "hours": "05:00 - 21:30",
        "freq_min": "10-15 phút",
        "fare": "7.000đ",
    },
    "24": {
        "name": "Tuyến 24 (Long Biên - Cầu Giấy)",
        "corridor": "Long Biên - Trần Nhật Duật - Minh Khai - Trường Chinh - Láng - Cầu Giấy",
        "key_stops": ["Long Biên", "Minh Khai", "Ngã Tư Sở", "Cầu Giấy"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "25": {
        "name": "Tuyến 25 (Bệnh viện Bệnh Nhiệt đới TW - Giáp Bát)",
        "corridor": "Nam Thăng Long - Lạc Long Quân - Giảng Võ - Xã Đàn - Giải Phóng - Giáp Bát",
        "key_stops": ["Nam Thăng Long", "Giảng Võ", "Xã Đàn", "HUST (Giải Phóng)", "Giáp Bát"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "27": {
        "name": "Tuyến 27 (Bến xe Yên Nghĩa - Bến xe Nam Thăng Long)",
        "corridor": "Yên Nghĩa - Nguyễn Trãi - Láng - Cầu Giấy - Phạm Văn Đồng - Nam Thăng Long",
        "key_stops": ["Yên Nghĩa", "Ngã Tư Sở", "Cầu Giấy", "Nam Thăng Long"],
        "hours": "05:00 - 21:00",
        "freq_min": "10-15 phút",
        "fare": "7.000đ",
    },
    "28": {
        "name": "Tuyến 28 (Bến xe Nước Ngầm - ĐH Mỏ)",
        "corridor": "Nước Ngầm - Giải Phóng - Xã Đàn - Giảng Võ - Cầu Giấy - Cổ Nhuế",
        "key_stops": ["Nước Ngầm", "HUST (Giải Phóng)", "Xã Đàn", "Cầu Giấy", "ĐH Mỏ"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "29": {
        "name": "Tuyến 29 (Bến xe Giáp Bát - Tân Lập)",
        "corridor": "Giáp Bát - Giải Phóng - Nguyễn Xiển - Phạm Hùng - Nhổn - Tân Lập",
        "key_stops": ["Giáp Bát", "Nguyễn Xiển", "Mỹ Đình", "Nhổn"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "8.000đ",
    },
    "30": {
        "name": "Tuyến 30 (KĐT Gamuda - Bến xe Mỹ Đình)",
        "corridor": "Gamuda - Tam Trinh - Trần Khát Chân - Thái Hà - Láng Hạ - Mỹ Đình",
        "key_stops": ["Gamuda", "Trần Khát Chân", "Thái Hà", "Mỹ Đình"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "34": {
        "name": "Tuyến 34 (Bến xe Mỹ Đình - Trung tâm Hành chính Gia Lâm)",
        "corridor": "Mỹ Đình - Cầu Giấy - Kim Mã - Nguyễn Thái Học - Long Biên - Gia Lâm",
        "key_stops": ["Mỹ Đình", "Cầu Giấy", "Kim Mã", "Long Biên", "Gia Lâm"],
        "hours": "05:00 - 21:00",
        "freq_min": "12-15 phút",
        "fare": "7.000đ",
    },
    "35A": {
        "name": "Tuyến 35A (Trần Khánh Dư - Nam Thăng Long)",
        "corridor": "Trần Khánh Dư - Trần Hưng Đạo - Đại Cồ Việt - Phạm Ngọc Thạch - Láng Hạ - Nam Thăng Long",
        "key_stops": ["Trần Khánh Dư", "Đại Cồ Việt (HUST)", "Láng Hạ", "Nam Thăng Long"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "36": {
        "name": "Tuyến 36 (Yên Phụ - KĐT Linh Đàm)",
        "corridor": "Yên Phụ - Bờ Hồ - Hai Bà Trưng - Bạch Mai - Trương Định - Linh Đàm",
        "key_stops": ["Yên Phụ", "Bờ Hồ", "Bạch Mai (HUST)", "Linh Đàm"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "38": {
        "name": "Tuyến 38 (Nam Thăng Long - Mai Động)",
        "corridor": "Nam Thăng Long - Cầu Giấy - Hai Bà Trưng - Bạch Mai - Minh Khai - Mai Động",
        "key_stops": ["Nam Thăng Long", "Cầu Giấy", "Bạch Mai (HUST)", "Mai Động"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "41": {
        "name": "Tuyến 41 (Nam Thăng Long - Giáp Bát)",
        "corridor": "Nam Thăng Long - Yên Phụ - Chu Văn An - Khâm Thiên - Giải Phóng - Giáp Bát",
        "key_stops": ["Nam Thăng Long", "Yên Phụ", "Khâm Thiên", "HUST (Giải Phóng)", "Giáp Bát"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "45": {
        "name": "Tuyến 45 (Times City - Nam Thăng Long)",
        "corridor": "Times City - Minh Khai - Trần Hưng Đạo - Hoàng Diệu - Hoàng Quốc Việt - Nam Thăng Long",
        "key_stops": ["Times City", "Trần Hưng Đạo", "Hoàng Quốc Việt", "Nam Thăng Long"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
    },
    "49": {
        "name": "Tuyến 49 (Trần Khánh Dư - Nhổn)",
        "corridor": "Trần Khánh Dư - Lý Thường Kiệt - Khâm Thiên - Cầu Giấy - Hồ Tùng Mậu - Nhổn",
        "key_stops": ["Trần Khánh Dư", "Lý Thường Kiệt", "Cầu Giấy", "Nhổn"],
        "hours": "05:00 - 21:00",
        "freq_min": "15 phút",
        "fare": "7.000đ",
    },
    "50": {
        "name": "Tuyến 50 (Long Biên - KĐT Vân Canh)",
        "corridor": "Long Biên - Thanh Niên - Liễu Giai - Trần Duy Hưng - Mỹ Đình - Vân Canh",
        "key_stops": ["Long Biên", "Liễu Giai", "Trần Duy Hưng", "Mỹ Đình"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
    },
    "51": {
        "name": "Tuyến 51 (Trần Khánh Dư - CV Cầu Giấy)",
        "corridor": "Trần Khánh Dư - Lạc Trung - Đại Cồ Việt - Xã Đàn - Trung Hòa - CV Cầu Giấy",
        "key_stops": ["Trần Khánh Dư", "Đại Cồ Việt (HUST)", "Xã Đàn", "CV Cầu Giấy"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "7.000đ",
    },
    "55B": {
        "name": "Tuyến 55B (TTTM Aeon Mall Long Biên - Cầu Giấy)",
        "corridor": "Aeon Long Biên - Cầu Vĩnh Tuy - Nguyễn Khoái - Yên Phụ - Lạc Long Quân - Cầu Giấy",
        "key_stops": ["Aeon Long Biên", "Vĩnh Tuy", "Yên Phụ", "Cầu Giấy"],
        "hours": "05:00 - 21:00",
        "freq_min": "20 phút",
        "fare": "7.000đ",
    },
    "58": {
        "name": "Tuyến 58 (Yên Phụ - Mê Linh)",
        "corridor": "Yên Phụ - Nghi Tàm - Cầu Thăng Long - Mê Linh",
        "key_stops": ["Yên Phụ", "Long Biên", "Mê Linh"],
        "hours": "05:00 - 21:00",
        "freq_min": "15-20 phút",
        "fare": "9.000đ",
    },
    "99": {
        "name": "Tuyến 99 (Kim Mã - Ngũ Hiệp)",
        "corridor": "Kim Mã - Khâm Thiên - Giải Phóng - Ngọc Hồi - Ngũ Hiệp",
        "key_stops": ["Kim Mã", "HUST (Giải Phóng)", "Ngọc Hồi", "Ngũ Hiệp"],
        "hours": "05:00 - 21:00",
        "freq_min": "20 phút",
        "fare": "7.000đ",
    },
    "100": {
        "name": "Tuyến 100 (Long Biên - KĐT Đặng Xá)",
        "corridor": "Long Biên - Cầu Chương Dương - Nguyễn Văn Linh - Đặng Xá",
        "key_stops": ["Long Biên", "Gia Lâm", "Đặng Xá"],
        "hours": "05:00 - 21:00",
        "freq_min": "20 phút",
        "fare": "7.000đ",
    },
    "205": {
        "name": "Tuyến 205 (Bến xe Giáp Bát - Hưng Yên)",
        "corridor": "Giáp Bát - Tam Trinh - Cầu Thanh Trì - Ecopark - TP Hưng Yên",
        "key_stops": ["Giáp Bát", "Ecopark", "Hưng Yên"],
        "hours": "05:00 - 20:00",
        "freq_min": "20-25 phút",
        "fare": "15.000đ - 30.000đ",
    },
}


def normalize_bus_line(bus_line: str) -> str:
    raw = re.sub(r"[^a-zA-Z0-9]", "", (bus_line or "").strip()).upper()
    if raw.isdigit() and len(raw) == 1:
        raw = f"0{raw}"
    return raw


def fetch_bus_route_stops_overpass(bus_line: str) -> List[str]:
    line = normalize_bus_line(bus_line)
    if not line:
        return []
    now_m = time.monotonic()
    with _BUS_CACHE_LOCK:
        cached = _BUS_STOPS_CACHE.get(line)
    if cached:
        # Negative-cache empty results for only 5 min (300s) instead of 24h
        ttl = _BUS_CACHE_TTL_SEC if cached[1] else 300.0
        if (now_m - cached[0]) < ttl:
            return list(cached[1])

    stops: List[str] = []
    q = (
        f'[out:json][timeout:8];'
        f'rel["route"="bus"]["ref"="{line}"](20.75,105.55,21.35,106.20);'
        f'out body;'
        f'node(r)["highway"="bus_stop"];'
        f'out body;'
    )
    try:
        client = _get_bus_http_client()
        r = client.post("https://overpass-api.de/api/interpreter", data={"data": q}, timeout=8.0)
        if r.status_code == 200:
            els = r.json().get("elements") or []
            seen = set()
            for el in els:
                if el.get("type") == "node":
                    nm = str((el.get("tags") or {}).get("name") or "").strip()
                    if nm and nm not in seen:
                        seen.add(nm)
                        stops.append(nm)
                        if len(stops) >= 25:
                            break
    except Exception as e:
        logger.debug(f"[HanoiBus] Overpass lookup skipped for {line}: {e}")
    with _BUS_CACHE_LOCK:
        bounded_set(
            _BUS_STOPS_CACHE,
            line,
            (now_m, stops),
            max_items=64,
            ttl_sec=_BUS_CACHE_TTL_SEC,
            ts_getter=lambda v: v[0] if isinstance(v, tuple) and v else None,
            now=now_m,
        )
    return list(stops)


def get_bus_line_info(bus_line: str, fetch_live_stops: bool = True) -> Dict[str, Any]:
    line = normalize_bus_line(bus_line)
    base = dict(HANOI_BUS_DIRECTORY.get(line) or {})
    if not base and line and line[0].isdigit():
        # Try matching base number without letter suffix (e.g. 08 -> 08A)
        for k, v in HANOI_BUS_DIRECTORY.items():
            if k.startswith(line):
                base = dict(v)
                break
    live_stops = fetch_bus_route_stops_overpass(line) if (fetch_live_stops and line) else []
    stops_list = live_stops or list(base.get("key_stops") or [])
    return {
        "line": line,
        "found": bool(base or live_stops),
        "name": base.get("name") or f"Tuyến buýt {line} (Hà Nội)",
        "corridor": base.get("corridor") or "",
        "stops": stops_list,
        "hours": base.get("hours") or "05:00 - 21:00",
        "freq_min": base.get("freq_min") or "15-20 phút",
        "fare": base.get("fare") or "7.000đ - 9.000đ",
        "user_tip": base.get("user_tip") or "",
    }


def format_bus_line_summary(bus_line: str, compact: bool = False) -> str:
    info = get_bus_line_info(bus_line, fetch_live_stops=not compact)
    if not info["line"]:
        return "Hãy nhập mã tuyến buýt cần tra, ví dụ: /bus E03 hoặc /bus 47B"
    if not info["found"]:
        return (
            f"Chưa có dữ liệu chi tiết cho tuyến {info['line']} trong danh bạ.\n"
            f"Bạn có thể hỏi trực tiếp hoặc kiểm tra trên Google Maps / BusMap nhé."
        )
    lines = [f"🚌 {info['name']}"]
    if info["corridor"]:
        lines.append(f"• Lộ trình: {info['corridor']}")
    if info["stops"]:
        max_stops = 8 if compact else 18
        stops_str = " -> ".join(info["stops"][:max_stops])
        if len(info["stops"]) > max_stops:
            stops_str += f" (+{len(info['stops']) - max_stops} trạm)"
        lines.append(f"• Các trạm chính: {stops_str}")
    if not compact:
        lines.append(f"• Giờ chạy: {info['hours']} | Tần suất: {info['freq_min']} | Giá vé: {info['fare']}")
    if info["user_tip"]:
        lines.append(f"• Ghi chú của bạn: {info['user_tip']}")
    return "\n".join(lines)
