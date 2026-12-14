import os
import sys
import struct
import time
import threading
import logging
import logging.handlers
from datetime import datetime
from typing import Any, Optional

import serial.tools.list_ports as list_ports
from pymodbus.client import ModbusSerialClient
from pymodbus.exceptions import ModbusException, ModbusIOException
from strike_machine.utils.log_handlers import MonthlyRotatingFileHandler

from PySide6.QtCore import QObject, QTimer, Signal, Slot, QThread, Qt

# ── Chống báo lỗi do nhiễu (đóng cắt contactor heater) ──
# Mỗi lần đọc = 1 lượt gửi + tự thử lại tối đa READ_RETRIES lượt (pymodbus retries = 0, timeout 0.5 s/lượt).
# Chỉ báo mất kết nối khi FAIL_LIMIT lần đọc liên tiếp đều lỗi cả 3 lượt, HOẶC quá STALE_S giây không đọc được.
READ_RETRIES  = 2
FAIL_LIMIT    = 3
STALE_S       = 5.0
FAIL_STATS_S  = 3600          # chu kỳ ghi log thống kê lỗi lẻ (60 phút)

# ── Tự kiểm tra hệ số công suất: k = P_đọc / (V × I × PF / 1000) ──
K_OK_RANGE     = (0.8, 1.2)   # bình thường
K_ERROR_RANGE  = (0.2, 5.0)   # ngoài khoảng này -> nghi sai hệ số chia P (ERROR); còn lại -> WARNING
K_MIN_I        = 1.0          # chỉ tính khi I > 1 A
K_MIN_PF       = 0.1          # |PF| quá nhỏ -> k vô nghĩa, bỏ qua
K_CONFIRM_N    = 10           # chỉ log khi lệch liên tục 10 lần đọc liền (tránh lúc contactor đóng/cắt)

# ── Vùng Primary (giá trị sơ cấp, đã tính CT) — FC04, theo manual HYFW Modbus Register V2.1 ──
# Đọc 1 lệnh 5376..5454 (79 thanh ghi). Giá trị 32 bit: word cao ở địa chỉ thấp.
# KHÔNG nhân thêm CT ratio.
PRIMARY_START = 5376
PRIMARY_COUNT = 5454 - PRIMARY_START + 1      # 79

# Tên key: <thông số>_<TÊN ĐỒNG HỒ>   (VD "I_A_AIR_HEATER")
# (address, kiểu, hệ số chia)
_REG_V = {
    "V_A": (5376, "u32", 100),
    "V_B": (5378, "u32", 100),
    "V_C": (5380, "u32", 100),
}
_REG_I = {
    "I_A": (5394, "u32", 1000),
    "I_B": (5396, "u32", 1000),
    "I_C": (5398, "u32", 1000),
}

METER_REGISTERS: dict[str, dict[str, tuple[int, str, int]]] = {
    # Heater buồng 3 pha (Out_Heat0)
    "HEATER_T0": {
        **_REG_V, **_REG_I,
        "P_total":     (5410, "s32", 1000),    # kW
        "S_total":     (5426, "u32", 1000),    # kVA
        "PF_total":    (5431, "s16", 1000),
        "Hz":          (5432, "u16", 100),
        "I_imbalance": (5434, "u16", 100),
    },
    # 3 heater ống khí 230 VAC 1 pha: pha A/B/C = heater ống A/B/C (Out_Heat1/2/3).
    # Có thể chung 1 pha nguồn -> KHÔNG đọc điện áp dây / mất cân bằng áp / thứ tự pha.
    # Đồng hồ firmware v1 ("1.0.0"/"4.0.0"): KHÔNG có vùng Primary 5376+ -> đọc vùng 4096+ (FC04).
    # Bảng dò thực tế 2026-12-14 (CT pha C kẹp chung dây C heater T0: I_C khớp T0 ±0.3%,
    # S_C = V_C x I_C, PF_C = P_C / S_C). Giá trị đã là sơ cấp (đã tính CT), không nhân CT.
    # Pha A/B suy theo cùng quy luật với pha C, chưa kiểm chứng riêng.
    "AIR_HEATER": {
        "V_A":         (4096, "u16", 100),     # V
        "V_B":         (4097, "u16", 100),
        "V_C":         (4098, "u16", 100),
        "I_A":         (4109, "u32", 1000),    # A
        "I_B":         (4111, "u32", 1000),
        "I_C":         (4113, "u32", 1000),
        "P_A":         (4119, "s32", 100),     # kW
        "P_B":         (4121, "s32", 100),
        "P_C":         (4123, "s32", 100),
        "P_total":     (4125, "s32", 100),
        "PF_A":        (4143, "s16", 1000),
        "PF_B":        (4144, "s16", 1000),
        "PF_C":        (4145, "s16", 1000),
        "Hz":          (4147, "u16", 100),
    },
}
# Vùng đọc 1 lệnh FC04 (start, count) theo đồng hồ; mặc định vùng Primary 5376..5454
# HEATER_T0 chỉ cần tới I_imbalance (5434): 59 thanh ghi ~150 ms thay vì 79 thanh ghi ~194 ms
# (ở 9600 baud, 79 thanh ghi gần chạm chu kỳ đọc 200 ms)
METER_BLOCK = {
    "HEATER_T0":  (PRIMARY_START, 5434 - PRIMARY_START + 1),   # 5376..5434, 59 thanh ghi
    "AIR_HEATER": (4096, 4147 - 4096 + 1),                     # 4096..4147, 52 thanh ghi
}
DEFAULT_METER_TYPE = "HEATER_T0"

# ── Cấu hình đồng hồ (FC03, CHỈ ĐỌC) ──
CONFIG_START = 8193           # 8193 địa chỉ Modbus .. 8200 (CT selection của firmware v1)
CONFIG_COUNT = 8200 - CONFIG_START + 1
# Địa chỉ (CT ratio, CT selection) theo đồng hồ. Mặc định theo manual V2.1: 8198 / 8199.
# AIR_HEATER (firmware v1) lệch 1 ô: 8199 = CT ratio, 8200 = CT selection
# (đọc thực tế: 8198 = 0 và 8200 = 2 nằm ngoài miền hợp lệ của manual V2.1).
CT_CONFIG_ADDR_DEFAULT = (8198, 8199)
CT_CONFIG_ADDR = {"AIR_HEATER": (8199, 8200)}   # theo tên (cũ) — worker nay dùng FW_LAYOUT theo đời firmware
CT_SELECTION_A = {0: 30, 1: 80, 2: 150, 3: 200, 4: 250, 5: 400, 6: 600,
                  7: 800, 8: 1000, 9: 1500, 10: 2000, 11: 3000, 12: 5}
WIRING_NAME = {0: "3P4W", 1: "3P3W"}

# Góc pha (FC04, u16, độ 0..359, không chia): 5445-5447 U-U, 5448-5450 U-I, 5451-5453 I-I,
# 5454 cờ thứ tự pha (0 bất thường, 1 bình thường)
ANGLE_START = 5445
ANGLE_COUNT = 5454 - ANGLE_START + 1
# Đồng hồ KHÔNG đọc góc pha: AIR_HEATER (firmware v1, không có vùng 5445+ -> Illegal data address)
NO_ANGLE_METERS = {"AIR_HEATER"}

# ── Hồ sơ đồng hồ: nhận diện bằng NỘI DUNG (địa chỉ Modbus = dấu hiệu chính, đời firmware = kiểm tra chéo),
# số COM trong Excel chỉ là gợi ý. "id" bị ghi đè bởi dòng ID_<TÊN>: trong Excel (nếu có).
METER_PROFILES = {
    "HEATER_T0":  {"fw_gen": 2, "id": 1},
    "AIR_HEATER": {"fw_gen": 1, "id": 101},
}
# Vị trí theo đời firmware: chuỗi ASCII phiên bản (FC04), CT ratio / CT selection (FC03)
FW_LAYOUT = {
    2: {"ascii": (4148, 4153), "ct_ratio": 8198, "ct_sel": 8199},
    1: {"ascii": (4156, 4161), "ct_ratio": 8199, "ct_sel": 8200},
}
# Bảng thanh ghi / vùng đọc theo đời firmware (không theo tên): v2 vùng Primary 5376+, v1 vùng 4096+
FW_REGISTERS = {2: METER_REGISTERS["HEATER_T0"], 1: METER_REGISTERS["AIR_HEATER"]}
FW_BLOCK = {2: METER_BLOCK["HEATER_T0"], 1: METER_BLOCK["AIR_HEATER"]}
FW_NO_ANGLE = {1}                     # firmware v1 không có vùng góc pha 5445+
DEFAULT_FW_GEN = 2

# ── Lớp kiểm tra thứ hai khi đang chạy: số đo phải hợp lý, sai liên tục -> nghi đọc nhầm đồng hồ ──
SANE_V = (180.0, 260.0)               # điện áp pha hợp lệ ...
SANE_V_OFF = 5.0                      # ... hoặc < 5 V (pha bị cắt sau contactor)
SANE_HZ = (45.0, 55.0)                # chỉ xét khi có ít nhất 1 pha có áp (mất áp -> đồng hồ báo Hz = 0)
SANE_CONFIRM_N = 10                   # sai liên tục 10 lần đọc liền mới báo
# Worker mất kết nối liên tục quá chừng này (s) -> dò lại toàn bộ cổng
REIDENTIFY_S = 10.0

# Mã lỗi Modbus "Illegal Data Address"
MODBUS_ILLEGAL_ADDRESS = 2

# Cổng COM đang được worker giữ (dùng chung giữa các worker) -> tự dò không lấy trùng
_claimed_ports: set[str] = set()
_ports_lock = threading.Lock()


class ModbusIllegalAddress(ModbusException):
    """Thiết bị trả lỗi Illegal Data Address (không hỗ trợ vùng thanh ghi)."""


def decode_u32(high: int, low: int, word_order_big_endian: bool = True) -> int:
    """Ghép 2 thanh ghi 16-bit thành số unsigned 32-bit."""
    if word_order_big_endian:
        raw = struct.pack(">HH", high, low)
    else:
        raw = struct.pack(">HH", low, high)
    return struct.unpack(">I", raw)[0]


def decode_i16(value: int) -> int:
    """Chuyển thanh ghi 16-bit unsigned -> signed."""
    return struct.unpack(">h", struct.pack(">H", value))[0]


def decode_s32(high: int, low: int, word_order_big_endian: bool = True) -> int:
    """Ghép 2 thanh ghi 16-bit thành số signed 32-bit."""
    return struct.unpack(">i", struct.pack(">I", decode_u32(high, low, word_order_big_endian)))[0]


def decode_value(regs, offset: int, dtype: str, scale: int, word_order_big_endian: bool = True) -> float:
    """Giải mã 1 thông số tại vị trí `offset` trong list thanh ghi."""
    if dtype == "u32":
        raw = decode_u32(regs[offset], regs[offset + 1], word_order_big_endian)
    elif dtype == "s32":
        raw = decode_s32(regs[offset], regs[offset + 1], word_order_big_endian)
    elif dtype == "s16":
        raw = decode_i16(regs[offset])
    else:  # u16
        raw = regs[offset]
    return raw / scale


def decode_block(regs, start: int, table: dict, suffix: str, word_order_big_endian: bool = True) -> dict:
    """
    Giải mã list thanh ghi đọc từ địa chỉ `start` theo bảng `table`
    ({tên: (address, kiểu, chia)}) -> {"<tên>_<suffix>": giá trị}.
    """
    return {
        f"{name}_{suffix}": decode_value(regs, addr - start, dtype, scale, word_order_big_endian)
        for name, (addr, dtype, scale) in table.items()
    }


def power_ratio(v, i, pf, p) -> Optional[float]:
    """
    k = P_đọc / (V × I × PF / 1000) cho 1 pha (V: V, I: A, P: kW).
    None nếu thiếu số liệu, I <= K_MIN_I, |PF| < K_MIN_PF.
    """
    if None in (v, i, pf, p) or i <= K_MIN_I or abs(pf) < K_MIN_PF:
        return None
    expected = v * i * pf / 1000
    return p / expected if expected else None


def power_ratio_total(vs, is_, pf, p) -> Optional[float]:
    """k cho tổng 3 pha: P_total / (Σ V_x·I_x × PF_total / 1000) (đồng hồ chỉ có P/PF tổng)."""
    if None in (pf, p) or None in vs or None in is_ or max(is_) <= K_MIN_I or abs(pf) < K_MIN_PF:
        return None
    expected = sum(v * i for v, i in zip(vs, is_)) * pf / 1000
    return p / expected if expected else None


def classify_k(k: Optional[float]) -> str:
    """'ok' | 'warn' (0.2 ≤ k < 0.8 hoặc 1.2 < k ≤ 5) | 'error' (k < 0.2 hoặc k > 5) | 'none'."""
    if k is None:
        return "none"
    if K_OK_RANGE[0] <= k <= K_OK_RANGE[1]:
        return "ok"
    if K_ERROR_RANGE[0] <= k <= K_ERROR_RANGE[1]:
        return "warn"
    return "error"


def sanity_problem(data: dict, name: str) -> Optional[str]:
    """Số đo bất hợp lý (nghi đọc nhầm bảng thanh ghi / nhầm đồng hồ) -> mô tả; hợp lý -> None.
    V pha trong 180..260 hoặc < 5; Hz trong 45..55 (khi có áp); PF trong -1..1."""
    bad = []
    vs = []
    for ph in "ABC":
        v = data.get(f"V_{ph}_{name}")
        if v is None:
            continue
        vs.append(v)
        if not (v < SANE_V_OFF or SANE_V[0] <= v <= SANE_V[1]):
            bad.append(f"V_{ph}={v:.1f}")
    hz = data.get(f"Hz_{name}")
    if hz is not None and any(v >= SANE_V_OFF for v in vs) and not SANE_HZ[0] <= hz <= SANE_HZ[1]:
        bad.append(f"Hz={hz:.2f}")
    suffix = f"_{name}"
    for key, pf in data.items():
        if key.startswith("PF_") and key.endswith(suffix) and pf is not None and not -1.0 <= pf <= 1.0:
            bad.append(f"{key[:-len(suffix)]}={pf:.3f}")
    return ", ".join(bad) or None


def angle_note(deg: int) -> str:
    """Diễn giải góc U–I (độ 0..359) để kiểm tra đấu CT."""
    d = deg % 360
    if min(d, 360 - d) <= 30:
        return "đúng"
    if abs(d - 180) <= 30:
        return "CT lắp ngược?"
    if abs(d - 120) <= 30 or abs(d - 240) <= 30:
        return "CT nhầm pha?"
    return "bất thường"


def find_serial_port(keyword: str = "CH340", exclude: Optional[set] = None) -> Optional[str]:
    """
    Quét danh sách cổng COM hiện có, trả về tên cổng (VD: 'COM7') đầu tiên
    có description/manufacturer chứa `keyword` (không phân biệt hoa thường),
    bỏ qua các cổng trong `exclude` (cổng đã có worker khác giữ).
    Trả về None nếu không tìm thấy.
    """
    keyword_low = keyword.lower()
    exclude = exclude or set()
    try:
        ports = list_ports.comports()
    except Exception:
        return None

    for p in ports:
        if p.device in exclude:
            continue
        desc = (p.description or "")
        manu = (getattr(p, "manufacturer", "") or "")
        hwid = (getattr(p, "hwid", "") or "")
        if keyword_low in desc.lower() or keyword_low in manu.lower() or keyword_low in hwid.lower():
            return p.device
    return None

class HYFWSerialRead(QObject):
    """
    Object dùng để lấy dữ liệu từ đồng hồ đo điện HYFW qua Modbus RTU (Serial).
    \n
    Có thể tạo nhiều Object để đọc nhiều đồng hồ (nhiều device_id trên cùng
    1 cổng COM - bus RS485, hoặc nhiều cổng COM khác nhau).
    \n
    Cổng COM có thể tự động dò theo `port_keyword` (mặc định "CH340"), hoặc
    ép cứng bằng cách truyền `port="COM7"`.
    """

    init_data    = Signal()
    data_ser   = Signal(dict)
    error        = Signal(str)
    connected    = Signal(bool)
    port_name     = Signal(str)
    disconnected = Signal()
    finished     = Signal()
    elapsed_time = Signal(float)
    config_warning = Signal(str)        # cảnh báo cấu hình (CT / kiểu đấu dây / hệ số P); "" = cấu hình khớp
    config_info  = Signal(dict)         # kết quả _check_config (địa chỉ, kiểu đấu dây, CT) cho bộ ghi sự kiện
    reidentify   = Signal(str)          # số đo bất thường liên tục -> yêu cầu dò lại cổng (kèm lý do)

    _stop_read   = Signal()

    def __init__(
        self,
        name_module: str            = "No 1.",
        port:        Optional[str]  = None,        # None -> tự động dò theo port_keyword
        port_keyword: str           = "CH340",      # từ khóa nhận diện: "USB-SERIAL CH340"
        baudrate:    int            = 9600,
        parity:      str            = "N",
        stopbits:    int            = 1,
        bytesize:    int            = 8,
        device_id:   int            = 1,
        timeout:     float          = 0.5,           # timeout mỗi lượt gửi
        retries:     int            = 0,             # retries của pymodbus (tự thử lại trong _read_retry)
        word_order_big_endian: bool = True,
        poll_ms:     int            = 1000,
        retry_ms:    int            = 5000,          # thời gian chờ trước khi thử kết nối lại 
        scan_ms:     int            = 3000,           # thời gian giữa các lần quét 
        connect_timeout: float      = 5.0,             # timeout tối đa cho 1 lần thử kết nối cổng
        ct_rated:    Optional[int]  = None,            # dòng định mức CT (A) trong Excel -> so với CT selection
        fw_gen:      Optional[int]  = None,            # đời firmware đã nhận diện; None -> theo METER_PROFILES
        logger_parent               = None,
        parent: Optional[QObject]   = None,
    ):
        super().__init__(parent)
        self._name_module   = name_module
        self._fixed_port    = port
        self._port_keyword  = port_keyword
        self._baudrate      = baudrate
        self._parity        = parity
        self._stopbits      = stopbits
        self._bytesize      = bytesize
        self._device_id     = device_id
        self._timeout       = timeout
        self._retries       = retries
        self._word_order_big_endian = word_order_big_endian
        self._poll_ms        = poll_ms
        self._retry_ms       = retry_ms
        self._scan_ms        = scan_ms
        self._connect_timeout = connect_timeout
        self.logger          = None
        self.folder           = logger_parent

        self._client:      Optional[ModbusSerialClient] = None
        self._active_port: Optional[str] = None
        self._poll_timer:  Optional[QTimer] = None
        self._retry_timer: Optional[QTimer] = None
        self._running     = False
        self._ct_rated    = ct_rated
        self._claimed_port: Optional[str] = None

        # Bảng thanh ghi / ô CT / góc pha theo ĐỜI FIRMWARE đã nhận diện (không theo tên);
        # chưa truyền fw_gen -> theo hồ sơ tên, tên lạ -> v2
        if fw_gen not in FW_LAYOUT:
            fw_gen = METER_PROFILES.get(name_module, {}).get("fw_gen", DEFAULT_FW_GEN)
        self._fw_gen = fw_gen
        self._registers = FW_REGISTERS[fw_gen]
        self._block_start, self._block_count = FW_BLOCK[fw_gen]
        # Số đo bất thường liên tiếp (lớp kiểm tra thứ hai)
        self._sane_streak = 0
        # True khi đồng hồ trả "Illegal Data Address" cho vùng dữ liệu (_block_start+)
        self._primary_unsupported = False
        # Đã báo "không phản hồi" cho lần mất kết nối hiện tại (tránh raise alarm lặp)
        self._no_response_reported = False

        # Chống nhiễu: số lần đọc lỗi cả 3 lượt LIÊN TIẾP, thời điểm đọc được gần nhất
        self._clock = time.monotonic          # test thay bằng đồng hồ giả
        self._fail_count = 0
        self._last_ok_time: float = 0.0
        # Thống kê lỗi lẻ theo giờ
        self._stats_start: float = 0.0
        self._stats_attempt_fail = 0          # số lượt gửi lỗi
        self._stats_read_fail = 0             # số lần đọc lỗi cả 3 lượt
        self._stats_max_streak = 0            # dài nhất bao nhiêu lần đọc lỗi liên tiếp

        # _check_config chỉ chạy ở lần kết nối đầu tiên của mỗi cổng / khi đổi cổng
        self._config_port: Optional[str] = None
        # Cảnh báo cấu hình (alarm "Config <TÊN>"): từ _check_config + kiểm tra hệ số P
        self._config_problems: list[str] = []
        self._k_problems: list[str] = []
        # Kiểm tra hệ số P: số lần lệch liên tiếp theo pha, mức đã log trong lần kết nối này
        self._k_streak: dict[str, int] = {}
        self._k_logged: set[tuple[str, str]] = set()

        self._last_error_log_time: float = 0.0
        self._last_scan_log_time:  float = 0.0


    def _init_logger(self):
        if not self.folder:
            self.logger = None
            return

        logger_name = f"{__name__}.{self._name_module}"
        self.logger = logging.getLogger(logger_name)
        for handler in self.logger.handlers[:]:
            self.logger.removeHandler(handler)

        log_dir = self.folder / "Serial Log"
        os.makedirs(log_dir, exist_ok=True)

        file_handler = MonthlyRotatingFileHandler(
            base_log_dir=log_dir,
            prefix=f"SERIAL_READ_{self._name_module}",
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding='utf-8'
        )

        file_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        file_handler.setFormatter(file_formatter)
        self.logger.addHandler(file_handler)

        if not getattr(sys, 'frozen', False):
            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(file_formatter)
            self.logger.addHandler(stream_handler)

        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False  # tránh in trùng qua root logger

    @Slot()
    def run(self):
        self._running = True
        self._init_logger()
        if self.logger:
            self.logger.info(f"[SERIAL READ {self._name_module}]: Serial Read {self._name_module} init")

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(self._poll_ms)
        self._poll_timer.timeout.connect(self._poll)

        self._retry_timer = QTimer(self)
        self._retry_timer.setInterval(self._scan_ms)   # bắt đầu bằng nhịp quét (chưa biết có cổng hay không)
        self._retry_timer.timeout.connect(self._try_connect)

        self._stop_read.connect(self._do_stop, Qt.QueuedConnection)  # type: ignore

        self._try_connect()

    @Slot()
    def stop(self):
        self._running = False
        self._stop_read.emit()

    def set_poll_interval(self, ms: int):
        self._poll_ms = ms
        if self._poll_timer and self._poll_timer.isActive():
            self._poll_timer.setInterval(ms)

    def set_retry_interval(self, ms: int):
        self._retry_ms = ms

    def set_scan_interval(self, ms: int):
        self._scan_ms = ms

    @Slot(int)
    def set_interval(self, interval: int):
        if self._poll_timer:
            self._poll_timer.setInterval(interval)  # type: ignore

    @Slot()
    def _do_stop(self):
        if self._poll_timer:
            self._poll_timer.stop()
            self._poll_timer.deleteLater()
            self._poll_timer = None

        if self._retry_timer:
            self._retry_timer.stop()
            self._retry_timer.deleteLater()
            self._retry_timer = None

        self._disconnect_serial()
        self.finished.emit()
        QThread.currentThread().quit()

    @Slot()
    def _try_connect(self):
        if not self._running:
            return
        if self._client and self._client.connected:
            return

        port_found = self._connect_serial()

        if not self._running:
            self._disconnect_serial()
            return

        if self._client and self._client.connected:
            if self._retry_timer and self._retry_timer.isActive():
                self._retry_timer.stop()
            # Mở được cổng chưa chắc có đồng hồ: chỉ báo kết nối khi đồng hồ trả lời.
            # Kiểm tra cấu hình đầy đủ chỉ ở lần kết nối đầu của cổng / khi đổi cổng;
            # reconnect sau nhiễu chỉ thăm dò nhanh 8193.
            if self._config_port != self._active_port:
                responded = self._check_config()
                if responded:
                    self._config_port = self._active_port
            else:
                responded = self._probe_device()
            if not responded:
                # Báo lỗi trước khi ngắt: connected(False) thấy alarm đã có -> không raise thêm dòng
                if not self._no_response_reported:
                    self._no_response_reported = True
                    msg = (f"Đồng hồ {self._name_module} ({self._active_port}) không phản hồi "
                           f"(device_id={self._device_id})")
                    self._log(logging.ERROR, "%s", msg)
                    self.error.emit(msg)
                self._disconnect_serial()
                if self._retry_timer:
                    self._retry_timer.setInterval(self._retry_ms)
                    self._retry_timer.start()
                return
            self._no_response_reported = False
            self.connected.emit(True)
            self.init_data.emit()
            self._primary_unsupported = False
            self._fail_count = 0
            self._last_ok_time = self._clock()
            if not self._stats_start:
                self._stats_start = self._last_ok_time
            self._k_streak.clear()
            self._k_logged.clear()
            self._sane_streak = 0
            if self._poll_timer and not self._poll_timer.isActive():
                self._poll_timer.setInterval(self._poll_ms)
                self._poll_timer.start()
            if self.logger:
                self.logger.info(
                    f"[SERIAL READ {self._name_module}]: Connected to {self._active_port}, "
                    f"started reading device_id={self._device_id} every {self._poll_ms} ms"
                )
        else:
            interval = self._retry_ms if port_found else self._scan_ms
            if self._retry_timer:
                if self._retry_timer.interval() != interval:
                    self._retry_timer.setInterval(interval)
                if not self._retry_timer.isActive():
                    self._retry_timer.start()

    def _connect_serial(self) -> bool:
        """
        Thử tìm cổng COM và kết nối.
        Trả về True nếu tìm thấy cổng phù hợp (dù kết nối thành công hay
        không), False nếu không tìm thấy cổng nào khớp `port_keyword`.
        """
        if not self._running:
            return False

        # Giữ cổng ngay khi chọn (trong lock) để worker tự dò khác không lấy trùng
        with _ports_lock:
            if self._fixed_port:
                port = self._fixed_port if self._fixed_port not in _claimed_ports else None
            else:
                port = find_serial_port(self._port_keyword, exclude=_claimed_ports)
            if port:
                _claimed_ports.add(port)
                self._claimed_port = port

        if not port:
            # now = time.time()
            # if now - self._last_scan_log_time >= 5:
            #     if self.logger:
            #         self.logger.warning(
            #             f"[SERIAL READ {self._name_module}]: Khong tim thay cong '%s'", self._port_keyword
            #         )
            #     self._last_scan_log_time = now
            self.connected.emit(False)
            self._client = None
            self._active_port = None
            self.port_name.emit("None")
            return False  
        
        result = {"client": None, "error": None}
        done   = threading.Event()

        def _do_connect():
            try:
                c = ModbusSerialClient(
                    port=port,
                    baudrate=self._baudrate,
                    parity=self._parity,
                    stopbits=self._stopbits,
                    bytesize=self._bytesize,
                    timeout=self._timeout,
                    retries=self._retries,
                )
                ok = c.connect()
                if ok:
                    result["client"] = c  # type: ignore

                else:
                    result["error"] = f"Khong the mo cong {port}"  # type: ignore
            except Exception as exc:
                result["error"] = exc  # type: ignore
            finally:
                done.set()

        t = threading.Thread(target=_do_connect, daemon=True)
        t.start()
        done.wait(timeout=self._connect_timeout)

        if not self._running:
            if result["client"]:
                try:
                    result["client"].close()
                except Exception:
                    pass
            self._release_port()
            return True

        if not done.is_set():
            msg = f"Timeout ({self._connect_timeout}s) khi ket noi cong {port}"
        elif result["client"]:
            self._client = result["client"]
            self._active_port = port
            self.port_name.emit(port)
            return True
        else:
            msg = f"Connection failed: {result['error']}"

        # now = time.time()
        # if now - self._last_error_log_time >= 5:
        #     if self.logger:
        #         self.logger.error(f"[SERIAL READ {self._name_module}]: %s", msg)
        #     self._last_error_log_time = now
        self.error.emit(msg)
        self.connected.emit(False)
        self._client = None
        self._active_port = None
        self._release_port()
        self.port_name.emit("None")
        return True 

    def _disconnect_serial(self):
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
        self._active_port = None
        self._release_port()
        self.port_name.emit("None")
        self.connected.emit(False)

    def _release_port(self):
        """Trả cổng COM đang giữ cho worker khác (tự dò) dùng."""
        if self._claimed_port:
            with _ports_lock:
                _claimed_ports.discard(self._claimed_port)
            self._claimed_port = None

    def _log(self, level: int, msg: str, *args):
        if self.logger:
            self.logger.log(level, f"[SERIAL READ {self._name_module}]: " + msg, *args)

    def _check_config(self) -> bool:
        """
        Kiểm tra cấu hình đồng hồ lúc kết nối — CHỈ ĐỌC, KHÔNG GHI gì vào đồng hồ.
        - FC03 8193..8200: địa chỉ Modbus, kiểu đấu dây (phải 3P4W), CT ratio, CT selection (so với Excel)
          (địa chỉ CT ratio / CT selection theo CT_CONFIG_ADDR)
        - FC04 5445..5454: góc pha + cờ thứ tự pha -> chỉ ghi log để kiểm tra lỗi đấu CT
          (bỏ qua với đồng hồ trong NO_ANGLE_METERS)
        Trả về False nếu đồng hồ không phản hồi (timeout) -> người gọi coi như chưa kết nối.
        Lỗi khác ở đây chỉ ghi log (đồng hồ vẫn trả lời).
        """
        name = self._name_module
        try:
            regs = self._read_retry(self._read_holding_registers, CONFIG_START, CONFIG_COUNT)
            addr, wiring = regs[8193 - CONFIG_START], regs[8196 - CONFIG_START]
            layout = FW_LAYOUT[self._fw_gen]
            ratio_addr, sel_addr = layout["ct_ratio"], layout["ct_sel"]
            ct_ratio, ct_sel = regs[ratio_addr - CONFIG_START], regs[sel_addr - CONFIG_START]
            ct_sel_a = CT_SELECTION_A.get(ct_sel)
            self._log(logging.INFO,
                      "Config: address=%s, wiring=%s (%s), CT ratio@%d=%s, CT selection@%d=%s (%s A), Excel CT=%s A",
                      addr, wiring, WIRING_NAME.get(wiring, "?"), ratio_addr, ct_ratio, sel_addr, ct_sel,
                      ct_sel_a if ct_sel_a is not None else "?", self._ct_rated)

            problems = []
            if addr != self._device_id:
                self._log(logging.WARNING, "Địa chỉ Modbus trong đồng hồ (%s) khác device_id (%s)",
                          addr, self._device_id)
            if wiring != 0:
                problems.append(f"kiểu đấu dây đọc được {wiring} ({WIRING_NAME.get(wiring, '?')}), yêu cầu 0 (3P4W)")
            if self._ct_rated is not None and ct_sel_a != self._ct_rated:
                problems.append(f"CT selection đọc được {ct_sel} ({ct_sel_a if ct_sel_a is not None else '?'} A), "
                                f"Excel CT_{name} = {self._ct_rated} A")
            if problems:
                self._log(logging.WARNING, "Đồng hồ %s: %s", name, "; ".join(problems))
            # Lần kiểm tra mới thay toàn bộ cảnh báo cấu hình cũ (khớp -> emit "" để clear alarm "Config <TÊN>")
            self._config_problems = problems
            self._k_problems = []
            self._emit_config_warning()
            self.config_info.emit({
                "address": addr, "wiring": wiring, "wiring_name": WIRING_NAME.get(wiring, "?"),
                "ct_ratio": ct_ratio, "ct_selection": ct_sel, "ct_selection_A": ct_sel_a,
                "ct_excel_A": self._ct_rated, "port": self._active_port,
            })
        except ModbusIOException:
            return False        # không phản hồi -> _try_connect ghi log / báo lỗi 1 lần
        except Exception as exc:
            self._log(logging.WARNING, "Không đọc được cấu hình 8193..8200: %s", exc)

        if self._fw_gen in FW_NO_ANGLE:
            return True

        try:
            regs = self._read_input_registers(ANGLE_START, ANGLE_COUNT)
            uu, ui, ii, seq = regs[0:3], regs[3:6], regs[6:9], regs[9]
            ui_txt = ", ".join(f"{ph}={deg}° ({angle_note(deg)})" for ph, deg in zip("abc", ui))
            bad_ui = any(angle_note(deg) != "đúng" for deg in ui)
            self._log(logging.WARNING if bad_ui else logging.INFO,
                      "Góc U–I: %s (pha không có dòng thì góc không có nghĩa)", ui_txt)
            # 5454 dạng bit: chỉ xét bit0 (1 = thứ tự pha bình thường), VD 33 = 0b100001 -> bình thường
            seq_ok = bool(seq & 1)
            self._log(logging.INFO if seq_ok else logging.WARNING,
                      "Góc U–U ab/bc/ca=%s, I–I=%s, cờ thứ tự pha=%s (0b%s, bit0 -> %s)",
                      uu, ii, seq, format(seq, "b"), "bình thường" if seq_ok else "BẤT THƯỜNG")
        except Exception as exc:
            self._log(logging.WARNING, "Không đọc được góc pha %d..%d: %s",
                      ANGLE_START, ANGLE_START + ANGLE_COUNT - 1, exc)
        return True

    @Slot()
    def _poll(self):
        if not self._running or not self._client or not self._client.connected:
            self._reconnect()
            return

        try:
            result = self._read_all()
            self._fail_count = 0
            self._last_ok_time = self._clock()
            if self._primary_unsupported:
                # Đã đọc lại được -> về nhịp đọc bình thường, báo kết nối lại để xoá alarm
                self._primary_unsupported = False
                if self._poll_timer:
                    self._poll_timer.setInterval(self._poll_ms)
                self._log(logging.INFO, "Đọc được vùng %d+ trở lại", self._block_start)
                self.connected.emit(True)
            if self._check_sanity(result):
                return                      # nghi đọc nhầm đồng hồ: đã ngắt, chờ dò lại
            self.data_ser.emit(result)

        except ModbusIllegalAddress as exc:
            # Đồng hồ vẫn trả lời nhưng không hỗ trợ vùng dữ liệu: giữ cổng mở,
            # chỉ thử lại theo retry_ms (không reconnect lặp -> không sinh alarm liên tục)
            if not self._primary_unsupported:
                self._primary_unsupported = True
                msg = f"Đồng hồ {self._name_module} không hỗ trợ vùng {self._block_start}+ ({exc})"
                self._log(logging.ERROR, "%s", msg)
                self.error.emit(msg)
                self.connected.emit(False)
            if self._poll_timer:
                self._poll_timer.setInterval(self._retry_ms)
        except Exception as exc:
            # Lỗi cả 3 lượt (thường do nhiễu đóng/cắt contactor): lỗi lẻ chỉ log, bỏ qua chu kỳ này;
            # chỉ báo mất kết nối khi đủ FAIL_LIMIT lần liên tiếp hoặc quá STALE_S không đọc được
            self._fail_count += 1
            self._stats_read_fail += 1
            self._stats_max_streak = max(self._stats_max_streak, self._fail_count)
            age = self._clock() - self._last_ok_time
            if self._fail_count < FAIL_LIMIT and age < STALE_S:
                self._log(logging.WARNING, "Đọc lỗi lẻ (lần %d liên tiếp, %.1f s chưa có dữ liệu): %s",
                          self._fail_count, age, exc)
            else:
                msg = (f"{self._name_module}: mất dữ liệu ({self._fail_count} lần đọc lỗi liên tiếp, "
                       f"{age:.1f} s chưa có dữ liệu): {exc}")
                self._log(logging.ERROR, "%s", msg)
                self.error.emit(msg)
                self._reconnect()           # -> _disconnect_serial emit connected(False)
        self._maybe_log_stats()

    def _check_sanity(self, data: dict) -> bool:
        """
        Lớp kiểm tra thứ hai: số đo bất hợp lý LIÊN TỤC SANE_CONFIRM_N lần đọc -> emit error,
        ngắt kết nối (connected(False)), emit reidentify để cửa sổ dò lại cổng. Trả về True khi đã ngắt.
        Worker KHÔNG tự thử lại cổng này (cửa sổ sẽ dừng worker và dò lại).
        """
        problem = sanity_problem(data, self._name_module)
        if not problem:
            self._sane_streak = 0
            return False
        self._sane_streak += 1
        if self._sane_streak < SANE_CONFIRM_N:
            return False
        self._sane_streak = 0
        msg = f"Đồng hồ {self._name_module}: số đo bất thường, nghi đọc nhầm đồng hồ ({problem})"
        self._log(logging.ERROR, "%s (%s, fw v%s)", msg, self._active_port, self._fw_gen)
        self.error.emit(msg)
        if self._poll_timer:
            self._poll_timer.stop()
        if self._retry_timer:
            self._retry_timer.stop()
        self._disconnect_serial()           # -> connected(False)
        self.reidentify.emit(msg)
        return True

    @Slot()
    def _reconnect(self):
        if not self._running:
            return
        if self._poll_timer:
            self._poll_timer.stop()
        self._disconnect_serial()
        if self._retry_timer:
            self._retry_timer.setInterval(self._scan_ms)
            self._retry_timer.start()

    def _read_retry(self, read_fn, address: int, count: int):
        """
        Gọi read_fn(address, count) tối đa 1 + READ_RETRIES lượt. Mỗi lượt lỗi tăng bộ đếm
        "lượt gửi lỗi" theo giờ. Illegal Data Address (đồng hồ có trả lời) -> raise ngay, không thử lại.
        Lỗi cả 3 lượt -> raise lỗi của lượt cuối.
        """
        last_exc: Optional[Exception] = None
        for _ in range(1 + READ_RETRIES):
            try:
                return read_fn(address, count)
            except ModbusIllegalAddress:
                raise
            except Exception as exc:
                last_exc = exc
                self._stats_attempt_fail += 1
                if not self._running:
                    break
        raise last_exc  # type: ignore[misc]

    def _probe_device(self) -> bool:
        """Thăm dò nhanh lúc reconnect (đã kiểm tra cấu hình cổng này): FC03 8193, 1 thanh ghi."""
        try:
            self._read_retry(self._read_holding_registers, CONFIG_START, 1)
        except ModbusIOException:
            return False
        except Exception:
            pass                # đồng hồ có trả lời (lỗi khác) -> coi như có đồng hồ
        return True

    def _emit_config_warning(self):
        """Gộp cảnh báo cấu hình + hệ số P -> alarm "Config <TÊN>" ("" = khớp, mixin clear alarm)."""
        problems = self._config_problems + self._k_problems
        self.config_warning.emit(f"Đồng hồ {self._name_module}: " + "; ".join(problems) if problems else "")

    def _maybe_log_stats(self):
        """Mỗi FAIL_STATS_S (60 phút) ghi 1 dòng INFO thống kê lỗi lẻ rồi đặt lại bộ đếm."""
        now = self._clock()
        if not self._stats_start:
            self._stats_start = now
            return
        if now - self._stats_start < FAIL_STATS_S:
            return
        self._log(logging.INFO,
                  "%s: %d lượt gửi lỗi, %d lần đọc lỗi cả %d lượt / %d phút, dài nhất %d lần liên tiếp",
                  self._name_module, self._stats_attempt_fail, self._stats_read_fail,
                  1 + READ_RETRIES, round((now - self._stats_start) / 60), self._stats_max_streak)
        self._stats_start = now
        self._stats_attempt_fail = self._stats_read_fail = self._stats_max_streak = 0

    @staticmethod
    def _check_result(result, address: int):
        if result.isError():
            if getattr(result, "exception_code", None) == MODBUS_ILLEGAL_ADDRESS:
                raise ModbusIllegalAddress(f"Illegal data address @{address}: {result}")
            raise ModbusException(f"Loi doc thanh ghi @{address}: {result}")

    def _read_input_registers(self, address: int, count: int):
        """Function code 04 - Read Input Registers."""
        result = self._client.read_input_registers(
            address=address, count=count, device_id=self._device_id
        )
        self._check_result(result, address)
        return result.registers

    def _read_holding_registers(self, address: int, count: int):
        """Function code 03 - Read Holding Registers (vùng 2XXX cấu hình)."""
        result = self._client.read_holding_registers(
            address=address, count=count, device_id=self._device_id
        )
        self._check_result(result, address)
        return result.registers

    def _check_power_ratio(self, data: dict):
        """
        Tự kiểm tra hệ số chia P: k = P_đọc / (V × I × PF / 1000) theo pha (AIR_HEATER) hoặc tổng (HEATER_T0).
        Chỉ log khi lệch LIÊN TỤC K_CONFIRM_N lần đọc liền; mỗi mức (WARNING / ERROR) log 1 lần mỗi kết nối.
        ERROR (nghi sai hệ số chia P) -> thêm vào alarm "Config <TÊN>". KHÔNG tự sửa hệ số.
        """
        n = self._name_module
        g = lambda key: data.get(f"{key}_{n}")
        if "P_A" in self._registers:
            ratios = {ph: power_ratio(g(f"V_{ph}"), g(f"I_{ph}"), g(f"PF_{ph}"), g(f"P_{ph}")) for ph in "ABC"}
        else:
            ratios = {"total": power_ratio_total([g(f"V_{ph}") for ph in "ABC"], [g(f"I_{ph}") for ph in "ABC"],
                                                 g("PF_total"), g("P_total"))}
        for ph, k in ratios.items():
            level = classify_k(k)
            if level in ("ok", "none"):
                self._k_streak[ph] = 0
                continue
            self._k_streak[ph] = self._k_streak.get(ph, 0) + 1
            if self._k_streak[ph] < K_CONFIRM_N or (ph, level) in self._k_logged:
                continue
            self._k_logged.add((ph, level))
            if level == "error":
                msg = f"nghi sai hệ số chia P pha {ph}: k = {k:.2f}"
                self._log(logging.ERROR, "%s", msg)
                if msg not in self._k_problems:
                    self._k_problems.append(msg)
                    self._emit_config_warning()
            else:
                self._log(logging.WARNING, "P pha %s lệch so với V×I×PF: k = %.2f (kiểm tra CT / đầu áp)", ph, k)

    def _read_all(self) -> dict:
        """
        Đọc vùng dữ liệu của đồng hồ bằng 1 lệnh FC04 (mặc định Primary 5376..5454, 79 thanh ghi;
        AIR_HEATER 4096..4147, 52 thanh ghi — xem METER_BLOCK), giải mã theo
        bảng của loại đồng hồ. Không đọc kWh (16384).
        """
        def _read_block(address, count):
            regs = self._read_input_registers(address, count)
            if len(regs) < count:
                raise ModbusException(f"Thiếu dữ liệu: nhận {len(regs)}/{count} thanh ghi")
            return regs

        # Tự thử lại tối đa READ_RETRIES lượt (timeout 0.5 s/lượt); lỗi cả 3 lượt -> raise cho _poll đếm
        regs = self._read_retry(_read_block, self._block_start, self._block_count)
        data: dict[str, Any] = decode_block(regs, self._block_start, self._registers,
                                            self._name_module, self._word_order_big_endian)
        self._check_power_ratio(data)
        return data
