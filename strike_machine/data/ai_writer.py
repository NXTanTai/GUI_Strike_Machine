"""Ghi dữ liệu huấn luyện AI (không dùng Qt).

AI_Training_Data/
    data_ml_YYYYMMDD/ml_YYYYMMDD.csv        1 dòng/giây, cột = _ai_expected_keys (đúng tên, đúng thứ tự)
    data_ml_YYYYMMDD/ml_200ms_YYYYMMDD.csv  áp suất / van / heater theo lần đọc PLC: 200 ms/dòng,
                                            100 ms/dòng khi Bit_Alarm bật và 60 s sau khi tắt
    data_ml_YYYYMMDD/ml_100ms_YYYYMMDD.csv  mỗi chu kỳ của mỗi trạm 1 dòng (xem cycle_log.py)
    maintenance.csv                         người dùng tự điền; app tạo header và thêm dòng khi ghi CT
    run_state.json                          run_id + bộ đếm gần nhất của từng trạm (xem run_state.py)

Quy tắc:
- "Time." có mili-giây (2026-12-14 15:55:24.326); dòng được ghi vào thư mục ngày theo "Time." của nó.
- Làm tròn theo tên cột (xem decimals_for); bit, bộ đếm, thời gian ms ghi số nguyên.
- Mất kết nối -> ô RỖNG, không ghi 0 hay lặp giá trị cũ. PLC: quá max(PLC_STALE_MS, 2 x chu kỳ đọc vùng);
  đồng hồ điện: serial_connection[name] = False.
- Header đổi trong ngày -> file _v2, _v3, ... Lỗi ghi chỉ log.
- Ghi đĩa ở 1 luồng nền (start_background), theo lô ~1 s; luồng giao diện chỉ thêm dòng vào buffer.
"""
import csv
import io
import logging
import math
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from strike_machine.data.cycle_log import CYCLE_COLS, Sample, StationCycles
from strike_machine.data.run_state import RUN_STATE_FILE, RunState

PLC_STALE_MS = 1000             # ms; dữ liệu PLC cũ hơn mức này -> ô rỗng
MAX_BUFFER_ROWS = 200_000       # số dòng tối đa giữ trong RAM khi ghi đĩa lỗi

DAY_DIR_PREFIX = "data_ml_"
DAY_DIR_FORMAT = "%Y%m%d"
OLD_DAY_DIR_FORMATS = ("%Y_%m_%d",)    # tên thư mục kiểu cũ, chỉ dùng khi dọn dữ liệu
AI_PREFIX = "ml_"
FAST_PREFIX = "ml_200ms_"
CYCLE_PREFIX = "ml_100ms_"
# Tên file 1 giây (ml_YYYYMMDD[_vN].csv[.gz]) — "ml_*.csv" khớp cả ml_200ms_ / ml_100ms_
ML_1S_RE = re.compile(r"^ml_\d{8}(_v\d+)?\.csv(\.gz)?$")

# ── ml_200ms_ ──
FAST_COLS = (
    "Time.", "No.",
    "P1_Number_Test_Times", "P2_Number_Test_Times",
    "P1_Current_PressureHose", "P1_Current_PressureITV",
    "P2_Current_PressureHose", "P2_Current_PressureITV",
    "Out_Valve1_IN", "Out_Valve1_OUT", "Out_Valve2_IN", "Out_Valve2_OUT",
    "Out_Heat0", "Out_Heat1", "Out_Heat2",
    "I_A_AIR_HEATER", "I_B_AIR_HEATER", "P_A_AIR_HEATER", "P_B_AIR_HEATER",
    "age_ms_AIR_HEATER",
)
FAST_METER = "AIR_HEATER"
FAST_PERIOD_S = 0.2             # nhịp thường
FAST_TOL_S = 0.05               # dung sai: đọc 100 ms rung ±20 ms vẫn ra 200 ms, không trôi thành 300 ms
ALARM_HOLD_S = 60.0             # sau khi Bit_Alarm tắt vẫn ghi mọi lần đọc thêm 60 s
PRESSURE_TAGS = ("P1_Current_PressureHose", "P2_Current_PressureHose")   # vùng chứa tag này -> tạo dòng
METER_MAX_AGE_S = 2.0           # số đo đồng hồ cũ hơn -> không dùng trong ml_100ms_

# Trạm -> (nhóm, heater, dòng, công suất); P3 không dùng
STATIONS = (
    ("P1", "A", "Out_Heat1", "I_A_AIR_HEATER", "P_A_AIR_HEATER"),
    ("P2", "B", "Out_Heat2", "I_B_AIR_HEATER", "P_B_AIR_HEATER"),
)

METERS = ("HEATER_T0", "AIR_HEATER")
METER_DEVICE = {"HEATER_T0": "HYFW_T0", "AIR_HEATER": "HYFW_AIR"}

MAINTENANCE_COLUMNS = ("date", "device", "action", "old_part", "new_part", "note", "by")


# ── Định dạng giá trị ──
_INT_RE = re.compile(r"Times?$")       # thời gian ms / bộ đếm, VD Air_FillingTime, CountTimes


def decimals_for(name: str) -> int:
    if "Temp" in name:                 # nhiệt độ
        return 2
    if "Pressure" in name:             # áp suất
        return 3
    if name.startswith(("V_", "Hz_")):
        return 2
    return 3                           # I, P, S, PF và các cột còn lại


def fmt_value(name: str, value) -> str:
    """Giá trị -> ô CSV; None / NaN -> rỗng (KHÔNG ghi 0)."""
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
    """epoch -> "2026-12-14 15:55:24.326" (giờ máy)."""
    return datetime.fromtimestamp(ts).isoformat(sep=" ", timespec="milliseconds")


def day_of(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y%m%d")


def day_dir_name(day: str) -> str:
    """"20261214" -> "data_ml_20261214"."""
    return DAY_DIR_PREFIX + datetime.strptime(day, "%Y%m%d").strftime(DAY_DIR_FORMAT)


def perf_to_wall(read_ts: float, offset: float) -> float:
    """read_ts (perf_counter) -> epoch; offset = time.time() - time.perf_counter() lúc khởi động."""
    return read_ts + offset


def csv_line(cells) -> str:
    sio = io.StringIO()
    csv.writer(sio, lineterminator="\n").writerow(cells)
    return sio.getvalue()


# ── File CSV theo ngày (trong thư mục data_ml_YYYYMMDD) ──
class DailyCsv:
    """Giữ dòng trong RAM, flush() mới ghi. Chọn file theo ngày "Time." của từng dòng.

    An toàn đa luồng: add() (luồng giao diện) và flush() (luồng nền) dùng chung _lock chỉ để tráo buffer;
    ghi đĩa nằm ngoài _lock. Ghi lỗi -> phần chưa ghi được trả lại ĐẦU buffer (giữ thứ tự), vẫn theo
    MAX_BUFFER_ROWS. _flush_lock bảo đảm mỗi lúc chỉ 1 lần flush (luồng nền + lúc đóng app).
    """

    def __init__(self, root: Path, prefix: str, header, logger: logging.Logger | None = None):
        self.root = Path(root)
        self.prefix = prefix
        self.header = list(header)
        self._header_line = csv_line(self.header)
        self.log = logger
        self._lock = threading.Lock()
        self._flush_lock = threading.Lock()
        self._buf = []                  # [(day, line)]
        self._paths = {}                # day -> Path đã chọn (kể cả _vN); chỉ luồng flush dùng
        self._err_last = -math.inf
        self._overflow_logged = False
        self.closed = False

    def add(self, ts: float, cells) -> None:
        item = (day_of(ts), csv_line(cells))
        with self._lock:
            if self.closed:
                return
            self._buf.append(item)
            self._trim_locked()

    def _trim_locked(self) -> None:
        if len(self._buf) > MAX_BUFFER_ROWS:
            del self._buf[: len(self._buf) - MAX_BUFFER_ROWS]
            if not self._overflow_logged and self.log:
                self._overflow_logged = True
                self.log.error("[AI log] Buffer %s đầy (%d dòng) — bỏ dòng cũ nhất", self.prefix, MAX_BUFFER_ROWS)

    def pending(self) -> int:
        with self._lock:
            return len(self._buf)

    def flush(self) -> None:
        with self._flush_lock:
            with self._lock:
                buf, self._buf = self._buf, []
            i = 0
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
                if self.log and now - self._err_last >= 60:     # log tối đa 1 lần/phút
                    self._err_last = now
                    self.log.error("[AI log] Ghi %s lỗi: %s", self.prefix, e)
            finally:
                if i < len(buf):
                    with self._lock:
                        self._buf[:0] = buf[i:]
                        self._trim_locked()

    def path_for(self, day: str) -> Path:
        """File của ngày; header khác file đã có -> dùng _v2, _v3, ..."""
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
        if len(self._paths) > 4:            # chỉ nhớ vài ngày gần nhất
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


# ── maintenance.csv ──
def ensure_maintenance_csv(root: Path, logger: logging.Logger | None = None) -> Path:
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
    """Dòng maintenance.csv khi app ghi CT thành công."""
    return [
        datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
        METER_DEVICE.get(name, f"HYFW_{name}"),
        "config",
        f"CT {old_a if old_a is not None else '?'} A",
        f"CT {new_a} A",
        f"tự ghi CT (ô {addr}, fw {fw})",
        "APP",
    ]


def append_maintenance(root: Path, row: list, logger: logging.Logger | None = None) -> bool:
    """Thêm 1 dòng vào cuối file; chưa có file thì tạo header trước."""
    path = ensure_maintenance_csv(root, logger)
    try:
        with open(path, "a", encoding="utf-8", newline="") as f:
            f.write(csv_line(row))
        return True
    except Exception as e:
        if logger:
            logger.error("[AI log] Không ghi được %s: %s", path, e)
        return False


# ── Bộ ghi chính ──
class AiWriter:
    """expected_keys: tên + thứ tự cột của ml_ (_ai_expected_keys).
    region_period_ms: vùng PLC -> chu kỳ đọc (ms), để tính ngưỡng quá hạn.
    clock: đồng hồ đơn điệu (giây), cùng gốc với tham số mono của on_region; test thay bằng đồng hồ giả.
    context: context(nhóm "A"/"B") -> (stage, product_code), gọi ở đầu mỗi chu kỳ (luồng giao diện).

    on_region / on_serial / tick / meter_connection / close: gọi từ luồng giao diện.
    flush / luồng nền: chỉ chạm vào buffer của DailyCsv (có khoá) và RunState (có khoá).
    """

    def __init__(self, root, expected_keys, region_period_ms: dict | None = None,
                 logger: logging.Logger | None = None, clock: Callable[[], float] = time.monotonic,
                 context: Callable[[str], tuple] | None = None, run_state_path=None):
        self.root = Path(root)
        self.log = logger or logging.getLogger(__name__)
        self._clock = clock
        self.ai_cols = list(expected_keys)
        self.ai = DailyCsv(self.root, AI_PREFIX, self.ai_cols, self.log)
        self.fast = DailyCsv(self.root, FAST_PREFIX, FAST_COLS, self.log)
        self.cycles = DailyCsv(self.root, CYCLE_PREFIX, CYCLE_COLS, self.log)
        self._known = set(self.ai_cols)
        self._warned = set()

        self._period_ms = dict(region_period_ms or {})
        self._plc = {}              # tag -> giá trị mới nhất
        self._tag_region = {}       # tag -> vùng PLC chứa nó
        self._region_rx = {}        # vùng -> clock() lần nhận gần nhất
        self._meter = {}            # tên đồng hồ -> dict key có hậu tố
        self._meter_rx = {}         # tên đồng hồ -> clock() lần nhận số đo gần nhất
        self._meter_ok = {}         # tên đồng hồ -> đang kết nối
        self._ai_no = 0

        # ml_200ms_
        self._fast_no = 0
        self._fast_next = None      # mốc (mono) của dòng kế tiếp ở nhịp 200 ms
        self._alarm_until = -math.inf

        # ml_100ms_
        self._cycle_no = 0
        self.runs = RunState(run_state_path or self.root / RUN_STATE_FILE, self.log, clock=clock)
        self._stations = [
            (StationCycles(st, grp, self.runs, self.cycles.add, context or (lambda g: ("", "")),
                           next_no=self._next_cycle_no), heat, cur, pwr)
            for st, grp, heat, cur, pwr in STATIONS
        ]

        # luồng nền
        self._bg: threading.Thread | None = None
        self._bg_stop = threading.Event()
        self._bg_period = 1.0
        self.closed = False

        # Cột đồng hồ -> tên đồng hồ (để trống cột khi mất kết nối)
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

    def _stale(self, region: str | None) -> bool:
        """True nếu vùng PLC chưa nhận dữ liệu hoặc đã quá hạn."""
        if region is None:
            return True
        last = self._region_rx.get(region)
        if last is None:
            return True
        limit = max(PLC_STALE_MS, 2 * self._period_ms.get(region, 0)) / 1000.0
        return self._clock() - last > limit

    def _plc_cell(self, tag: str) -> str:
        return "" if self._stale(self._tag_region.get(tag)) else fmt_value(tag, self._plc.get(tag))

    def _plc_fresh(self, tag: str):
        """Giá trị PLC còn hạn, None nếu quá hạn / chưa có / NaN."""
        if self._stale(self._tag_region.get(tag)):
            return None
        v = self._plc.get(tag)
        if isinstance(v, float) and not math.isfinite(v):
            return None
        return v

    def _meter_fresh(self, name: str) -> bool:
        return bool(self._meter_ok.get(name)) and name in self._meter_rx

    def _next_cycle_no(self) -> int:
        self._cycle_no += 1
        return self._cycle_no

    # ── dữ liệu vào ──
    def on_region(self, region: str, data: dict, ts: float = 0.0, plc_conn: bool = True,
                  mono: float | None = None) -> None:
        """Lưu giá trị mới nhất của 1 vùng PLC cho dòng ml_ kế tiếp.
        Vùng chứa áp suất -> thêm dòng ml_200ms_ (nếu tới lượt) và nạp mẫu cho ml_100ms_.
        ts: giờ máy lúc đọc; mono: đồng hồ đơn điệu lúc đọc (None -> clock() lúc nhận).
        """
        self._warn_unknown(data.keys())
        self._plc.update(data)
        for k in data:
            self._tag_region[k] = region
        self._region_rx[region] = self._clock()
        if any(t in data for t in PRESSURE_TAGS):
            mono = self._clock() if mono is None else mono
            self._fast_row(ts, mono)
            self._feed_cycles(ts, mono)

    def on_serial(self, name: str, data: dict) -> None:
        self._warn_unknown(data.keys())
        self._meter.setdefault(name, {}).update(data)
        self._meter_rx[name] = self._clock()

    def meter_connection(self, name: str, ok: bool) -> None:
        """Đồng hồ kết nối / mất kết nối (serial_connection[name])."""
        self._meter_ok[name] = bool(ok)

    # ── ml_200ms_ ──
    def _fast_due(self, mono: float) -> bool:
        if self._plc_fresh("Bit_Alarm"):
            self._alarm_until = math.inf                   # đang alarm
        elif self._alarm_until == math.inf:
            self._alarm_until = mono + ALARM_HOLD_S        # lần đọc đầu thấy bit tắt -> giữ thêm 60 s
        if mono < self._alarm_until:                       # alarm: ghi mọi lần đọc
            self._fast_next = mono + FAST_PERIOD_S
            return True
        nxt = self._fast_next
        if nxt is None or mono - nxt >= FAST_PERIOD_S:     # lần đầu / sau khoảng mất dữ liệu: đặt lại mốc
            self._fast_next = mono + FAST_PERIOD_S
            return True
        if mono >= nxt - FAST_TOL_S:
            self._fast_next = nxt + FAST_PERIOD_S          # theo mốc, không theo lần đọc -> không trôi
            return True
        return False

    def _fast_row(self, ts: float, mono: float) -> None:
        if not self._fast_due(mono):
            return
        self._fast_no += 1
        meter_ok = self._meter_fresh(FAST_METER)
        values = self._meter.get(FAST_METER, {})
        cells = []
        for c in FAST_COLS:
            if c == "Time.":
                cells.append(time_str(ts))
            elif c == "No.":
                cells.append(str(self._fast_no))
            elif c == "age_ms_AIR_HEATER":
                rx = self._meter_rx.get(FAST_METER)
                cells.append(str(round(max(0.0, mono - rx) * 1000)) if meter_ok else "")
            elif c.endswith("_" + FAST_METER):
                cells.append(fmt_value(c, values.get(c)) if meter_ok else "")
            else:
                cells.append(self._plc_cell(c))
        self.fast.add(ts, cells)

    # ── ml_100ms_ ──
    def _feed_cycles(self, ts: float, mono: float) -> None:
        rx = self._meter_rx.get(FAST_METER)
        meter_ok = self._meter_fresh(FAST_METER) and rx is not None and mono - rx <= METER_MAX_AGE_S
        values = self._meter.get(FAST_METER, {}) if meter_ok else {}
        for sc, heat_tag, cur_tag, pwr_tag in self._stations:
            st = sc.station
            counter = self._plc_fresh(f"{st}_Number_Test_Times")
            running = self._plc_fresh(f"{st}_Start_Pressure")
            heat = self._plc_fresh(heat_tag)
            sc.feed(Sample(
                mono=mono, ts=ts,
                counter=None if counter is None else int(counter),
                running=None if running is None else bool(running),
                hose=self._plc_fresh(f"{st}_Current_PressureHose"),
                itv=self._plc_fresh(f"{st}_Current_PressureITV"),
                p_set=self._plc_fresh(f"{st}_PressureSetting"),
                core=self._plc_fresh(f"{st}_Current_TempHeater"),
                heat=None if heat is None else bool(heat),
                i=values.get(cur_tag), p=values.get(pwr_tag),
            ))

    # ── ml_ (1 s) ──
    def tick(self, ts: float, plc_conn: bool, meter_conn: dict) -> None:
        self._meter_ok.update({k: bool(v) for k, v in meter_conn.items()})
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
        """App ghi CT thành công -> thêm 1 dòng maintenance.csv."""
        return append_maintenance(self.root, ct_written_row(ts, name, old_a, new_a, addr, fw), self.log)

    def flush(self) -> None:
        """Ghi cả 3 file + run_state.json (nếu tới hạn). Gọi từ luồng nền, hoặc trực tiếp khi không có luồng nền."""
        for f in (self.ai, self.fast, self.cycles):
            f.flush()
        self.runs.save_if_due()

    def start_background(self, period_s: float = 1.0) -> None:
        """Ghi đĩa ở luồng nền mỗi period_s giây."""
        if self._bg is not None:
            return
        self._bg_period = period_s
        self._bg_stop.clear()
        self._bg = threading.Thread(target=self._bg_loop, name="ai-writer", daemon=True)
        self._bg.start()

    @property
    def background(self) -> bool:
        return self._bg is not None and self._bg.is_alive()

    def _bg_loop(self) -> None:
        while not self._bg_stop.wait(self._bg_period):
            self._safe_flush()
        self._safe_flush()                                 # lần cuối khi dừng

    def _safe_flush(self) -> None:
        try:
            self.flush()
        except Exception:
            self.log.exception("[AI log] Luồng ghi nền lỗi")

    def close(self, timeout: float = 5.0) -> None:
        """Đóng app: chốt chu kỳ đang dở, ghi hết buffer, dừng luồng nền (tối đa timeout giây)."""
        if self.closed:
            return
        for sc, *_ in self._stations:
            sc.close()
        if self._bg is not None:
            self._bg_stop.set()
            self._bg.join(timeout)
            if self._bg.is_alive():
                self.log.error("[AI log] Luồng ghi nền chưa dừng sau %.0f s — bỏ qua để app không treo", timeout)
            self._bg = None
        else:
            self._safe_flush()
        self.runs.save_if_due(force=True)
        for f in (self.ai, self.fast, self.cycles):
            f.closed = True
        self.closed = True
