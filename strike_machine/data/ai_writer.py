"""Bộ ghi dữ liệu huấn luyện AI — 1 file/ngày như ai_ ban đầu: đủ mọi cột của _ai_expected_keys, 1 dòng/giây.

AI_Training_Data/
    data_ml_YYYY_MM_DD/
        ml_YYYYMMDD.csv          1 s/dòng, cột = _ai_expected_keys (cùng tên, cùng thứ tự)
    maintenance.csv              người dùng tự điền; app chỉ tạo header + tự thêm dòng khi ghi CT thành công

Quy tắc ghi:
- "Time." = ngày giờ có mili-giây: 2026-12-14 15:55:24.326. Mỗi dòng vào thư mục ngày của chính "Time." của nó.
- Làm tròn theo tên cột (nhiệt 2, áp 3, điện áp 2, dòng 3, kW/kVA 3, PF 3, Hz 2); bit 0/1;
  bộ đếm và thời gian ms ghi số nguyên. None -> ô rỗng.
- Mất kết nối -> ô RỖNG (không 0, không lặp giá trị cũ): cột PLC quá hạn theo vùng của nó
  (ngưỡng = max(PLC_STALE_MS, 2 x chu kỳ đọc vùng)); cột đồng hồ khi serial_connection[name] = False.
- Header đổi trong ngày -> file _v2, _v3, ... Ghi đệm, flush() mới ghi đĩa; lỗi ghi chỉ log.

Python thuần (không import Qt) để test được. Mixin chỉ gọi: on_region / on_serial / tick / flush / close / ct_written.
"""
import csv
import io
import logging
import math
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

PLC_STALE_MS = 1000             # ngưỡng tối thiểu: dữ liệu vùng PLC quá chừng này chưa cập nhật -> ô rỗng
MAX_BUFFER_ROWS = 200_000       # ghi đĩa lỗi kéo dài -> giữ tối đa chừng này dòng/file trong RAM

DAY_DIR_PREFIX = "data_ml_"
DAY_DIR_FORMAT = "%Y_%m_%d"
AI_PREFIX = "ml_"

METERS = ("HEATER_T0", "AIR_HEATER")
METER_DEVICE = {"HEATER_T0": "HYFW_T0", "AIR_HEATER": "HYFW_AIR"}

MAINTENANCE_COLUMNS = ("date", "device", "action", "old_part", "new_part", "note", "by")


# ── Định dạng giá trị ────────────────────────────────────────────────────────
_INT_RE = re.compile(r"Times?$")       # thời gian ms / bộ đếm: Air_FillingTime, Oil_End_Time, Number_Test_Times, CountTimes


def decimals_for(name: str) -> int:
    if "Temp" in name:                 # nhiệt độ, offset / giới hạn nhiệt
        return 2
    if "Pressure" in name:             # áp suất, offset / cài đặt áp
        return 3
    if name.startswith(("V_", "Hz_")):
        return 2
    return 3                           # I_*, I_imbalance, P_*, S_*, PF_*, còn lại


def fmt_value(name: str, value) -> str:
    """Giá trị -> ô CSV. None / NaN -> "" (KHÔNG ghi 0)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        if _INT_RE.search(name) and "Temp" not in name:
            return str(int(round(value)))
        s = f"{value:.{decimals_for(name)}f}"
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return "0" if s in ("-0", "") else s
    return str(value)


def time_str(ts: float) -> str:
    """2026-12-14 15:55:24.326 (giờ máy)"""
    return datetime.fromtimestamp(ts).isoformat(sep=" ", timespec="milliseconds")


def day_of(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y%m%d")


def day_dir_name(day: str) -> str:
    """"20261214" -> "data_ml_2026_12_14"."""
    return DAY_DIR_PREFIX + datetime.strptime(day, "%Y%m%d").strftime(DAY_DIR_FORMAT)


def perf_to_wall(read_ts: float, offset: float) -> float:
    """read_ts (time.perf_counter) -> epoch giây giờ máy; offset = time.time() - time.perf_counter() lúc khởi động."""
    return read_ts + offset


def csv_line(cells) -> str:
    sio = io.StringIO()
    csv.writer(sio, lineterminator="\n").writerow(cells)
    return sio.getvalue()


# ── File CSV theo ngày (trong thư mục data_ml_YYYY_MM_DD) ────────────────────
class DailyCsv:
    """Buffer dòng trong RAM, flush() mới ghi. Thư mục / file theo ngày của "Time." từng dòng."""

    def __init__(self, root: Path, prefix: str, header, logger: Optional[logging.Logger] = None):
        self.root = Path(root)
        self.prefix = prefix
        self.header = list(header)
        self._header_line = csv_line(self.header)
        self.log = logger
        self._buf = []                  # [(day, line)]
        self._paths = {}                # day -> Path đã chọn (kể cả _vN)
        self._err_last = 0.0
        self._overflow_logged = False
        self.closed = False

    def add(self, ts: float, cells) -> None:
        if self.closed:
            return
        self._buf.append((day_of(ts), csv_line(cells)))
        if len(self._buf) > MAX_BUFFER_ROWS:
            del self._buf[: len(self._buf) - MAX_BUFFER_ROWS]
            if not self._overflow_logged and self.log:
                self._overflow_logged = True
                self.log.error("[AI log] Buffer %s đầy (%d dòng) — bỏ dòng cũ nhất", self.prefix, MAX_BUFFER_ROWS)

    def flush(self) -> None:
        buf, i = self._buf, 0
        try:
            while i < len(buf):
                day, j = buf[i][0], i
                while j < len(buf) and buf[j][0] == day:
                    j += 1
                self._write_day(day, "".join(line for _, line in buf[i:j]))
                i = j
            self._overflow_logged = False
        except Exception as e:
            now = time.monotonic()
            if self.log and now - self._err_last >= 60:     # lỗi đĩa kéo dài: log tối đa 1 lần/phút
                self._err_last = now
                self.log.error("[AI log] Ghi %s lỗi: %s", self.prefix, e)
        finally:
            self._buf = buf[i:]

    def path_for(self, day: str) -> Path:
        """File của ngày; file đã có mà header khác -> _v2, _v3, ... (giữ cơ chế cũ của ai_)."""
        if day in self._paths:
            return self._paths[day]
        folder = self.root / day_dir_name(day)
        n = 1
        while True:
            name = f"{self.prefix}{day}.csv" if n == 1 else f"{self.prefix}{day}_v{n}.csv"
            path = folder / name
            if not path.exists() or path.stat().st_size == 0:
                break
            with open(path, "r", encoding="utf-8", newline="") as f:
                if f.readline() == self._header_line:
                    break
            n += 1
        if len(self._paths) > 4:            # chỉ cần nhớ vài ngày gần nhất
            self._paths.clear()
        self._paths[day] = path
        return path

    def _write_day(self, day: str, text: str) -> None:
        path = self.path_for(day)
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists() or path.stat().st_size == 0
        with open(path, "a", encoding="utf-8", newline="") as f:
            if new:
                f.write(self._header_line)
            f.write(text)


# ── maintenance.csv ──────────────────────────────────────────────────────────
def ensure_maintenance_csv(root: Path, logger: Optional[logging.Logger] = None) -> Path:
    path = Path(root) / "maintenance.csv"
    try:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(csv_line(MAINTENANCE_COLUMNS), encoding="utf-8")
    except Exception as e:
        if logger:
            logger.error("[AI log] Không tạo được %s: %s", path, e)
    return path


def ct_written_row(ts: float, name: str, old_a, new_a, addr, fw) -> list:
    """Dòng maintenance.csv khi app tự ghi CT thành công."""
    return [
        datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
        METER_DEVICE.get(name, f"HYFW_{name}"),
        "config",
        f"CT {old_a if old_a is not None else '?'} A",
        f"CT {new_a} A",
        f"tự ghi CT (ô {addr}, fw {fw})",
        "APP",
    ]


def append_maintenance(root: Path, row: list, logger: Optional[logging.Logger] = None) -> bool:
    """Ghi NỐI THÊM 1 dòng (không sửa dòng cũ); chưa có file -> tạo header trước."""
    path = ensure_maintenance_csv(root, logger)
    try:
        with open(path, "a", encoding="utf-8", newline="") as f:
            f.write(csv_line(row))
        return True
    except Exception as e:
        if logger:
            logger.error("[AI log] Không ghi được %s: %s", path, e)
        return False


# ── Bộ ghi chính ─────────────────────────────────────────────────────────────
class AiWriter:
    """
    expected_keys: _ai_expected_keys (nguồn tên + thứ tự cột).
    region_period_ms: vùng PLC -> chu kỳ đọc (ms) để tính ngưỡng quá hạn.
    clock: đồng hồ đơn điệu (giây) để đo độ cũ dữ liệu PLC — test thay bằng đồng hồ giả.
    """

    def __init__(self, root, expected_keys, region_period_ms: Optional[dict] = None,
                 logger: Optional[logging.Logger] = None, clock: Callable[[], float] = time.monotonic):
        self.root = Path(root)
        self.log = logger or logging.getLogger(__name__)
        self._clock = clock
        self.ai_cols = list(expected_keys)
        self.ai = DailyCsv(self.root, AI_PREFIX, self.ai_cols, self.log)
        self._known = set(self.ai_cols)
        self._warned = set()

        self._period_ms = dict(region_period_ms or {})
        self._plc = {}              # tag -> giá trị mới nhất
        self._tag_region = {}       # tag -> vùng PLC chứa nó (ghi nhận lúc nhận dữ liệu)
        self._region_rx = {}        # vùng -> clock() lần nhận gần nhất
        self._meter = {}            # tên đồng hồ -> dict key có hậu tố
        self._ai_no = 0

        # Cột đồng hồ -> tên đồng hồ (để để rỗng khi mất kết nối)
        self._meter_of = {}
        for c in self.ai_cols:
            if c.startswith("Serial Connection"):
                continue
            for m in METERS:
                if c.endswith("_" + m):
                    self._meter_of[c] = m

    # ── tiện ích ──
    def _warn_unknown(self, keys) -> None:
        unknown = set(keys) - self._known - self._warned
        if unknown:
            self._warned |= unknown
            self.log.warning("[AI Training] Key bit not found in schema: %s", unknown)

    def _stale(self, region: Optional[str]) -> bool:
        """Vùng PLC chưa nhận / quá max(PLC_STALE_MS, 2 x chu kỳ đọc) chưa cập nhật."""
        if region is None:
            return True
        last = self._region_rx.get(region)
        if last is None:
            return True
        limit = max(PLC_STALE_MS, 2 * self._period_ms.get(region, 0)) / 1000.0
        return self._clock() - last > limit

    def _plc_cell(self, tag: str) -> str:
        return "" if self._stale(self._tag_region.get(tag)) else fmt_value(tag, self._plc.get(tag))

    # ── dữ liệu vào ──
    def on_region(self, region: str, data: dict, ts: float = 0.0, plc_conn: bool = True) -> None:
        """1 vùng PLC vừa đọc xong: lưu giá trị mới nhất cho dòng 1 s kế tiếp."""
        self._warn_unknown(data.keys())
        self._plc.update(data)
        for k in data:
            self._tag_region[k] = region
        self._region_rx[region] = self._clock()

    def on_serial(self, name: str, data: dict) -> None:
        self._warn_unknown(data.keys())
        self._meter.setdefault(name, {}).update(data)

    # ── ml_ (1 s) ──
    def tick(self, ts: float, plc_conn: bool, meter_conn: dict) -> None:
        self._ai_no += 1
        cells = []
        for c in self.ai_cols:
            if c == "Time.":
                cells.append(time_str(ts))
            elif c == "No.":
                cells.append(str(self._ai_no))
            elif c == "PLC Connection":
                cells.append("1" if plc_conn else "0")
            elif c.startswith("Serial Connection "):
                cells.append("1" if meter_conn.get(c[len("Serial Connection "):]) else "0")
            elif c in self._meter_of:
                m = self._meter_of[c]
                cells.append(fmt_value(c, self._meter.get(m, {}).get(c)) if meter_conn.get(m) else "")
            else:
                cells.append(self._plc_cell(c))
        self.ai.add(ts, cells)

    # ── maintenance + ghi đĩa ──
    def ct_written(self, ts: float, name: str, old_a, new_a, addr, fw) -> bool:
        """App tự ghi CT thành công -> nối thêm 1 dòng maintenance.csv."""
        return append_maintenance(self.root, ct_written_row(ts, name, old_a, new_a, addr, fw), self.log)

    def flush(self) -> None:
        self.ai.flush()

    def close(self) -> None:
        self.ai.flush()
        self.ai.closed = True
