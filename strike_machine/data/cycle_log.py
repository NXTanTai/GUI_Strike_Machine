"""ml_100ms_YYYYMMDD.csv: MỖI CHU KỲ CỦA MỖI TRẠM MỘT DÒNG (không dùng Qt).

Tên file nói về NGUỒN dữ liệu: dòng được tính từ MỌI lần đọc PLC (~100 ms) của vùng chứa áp suất,
KHÔNG tính từ file ml_200ms_ (file đó đã bỏ bớt mẫu).

- Chu kỳ = khoảng giữa 2 lần Px_Number_Test_Times đổi; P1 và P2 tính độc lập.
- complete = 0 khi: chu kỳ đang dở lúc app khởi động / sau khi trạm cấp áp lại / sau khi đổi đợt,
  có khoảng mất dữ liệu > GAP_S, bộ đếm nhảy quá 1, trạm dừng cấp áp giữa chừng, app đóng.
- Px_Start_Pressure = 0 -> đóng dòng đang dở; trong lúc dừng không tạo dòng.
- Bộ đếm giảm 2 lần đọc liên tiếp -> đợt mới (run_state.py); 1 lần đọc sai đơn lẻ -> bỏ mẫu đó.
- Khoảng thời gian tính bằng đồng hồ đơn điệu (mono), Time. theo giờ máy (ts) của lần đọc đầu chu kỳ.
- Giá trị None/NaN bỏ qua; đại lượng không có mẫu nào -> ô rỗng.
"""
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from strike_machine.data.run_state import RunState

GAP_S = 0.5                     # mất dữ liệu > 500 ms -> complete = 0
RISE_FRAC = 0.9                 # t_rise: áp ống >= 90 % P_set

CYCLE_COLS = (
    "Time.", "No.", "station", "cycle", "complete", "run_id", "stage", "product_code",
    "cycle_ms", "P_set", "P_peak", "P_mean", "P_residual", "t_rise_ms",
    "ITV_peak", "ITV_mean", "core_min", "core_max", "duty_heat", "n_switch",
    "I_max", "P_heat_mean", "n_samples",
)


@dataclass
class Sample:
    """1 lần đọc PLC của 1 trạm; None = không có / quá hạn."""
    mono: float                     # đồng hồ đơn điệu (s) lúc đọc
    ts: float                       # giờ máy (epoch) lúc đọc
    counter: int | None          # Px_Number_Test_Times
    running: bool | None         # Px_Start_Pressure
    hose: float | None = None    # Px_Current_PressureHose
    itv: float | None = None     # Px_Current_PressureITV
    p_set: float | None = None   # Px_PressureSetting
    core: float | None = None    # Px_Current_TempHeater
    heat: bool | None = None     # Out_HeatN
    i: float | None = None       # dòng heater (A), pha của trạm trên AIR_HEATER
    p: float | None = None       # công suất heater (kW), giữ dấu


class _Stat:
    """min / max / tổng / số mẫu, bỏ qua None."""
    __slots__ = ("hi", "lo", "n", "sum")

    def __init__(self):
        self.n, self.sum, self.lo, self.hi = 0, 0.0, math.inf, -math.inf

    def add(self, v: float | None) -> None:
        if v is None:
            return
        self.n += 1
        self.sum += v
        self.lo = min(self.lo, v)
        self.hi = max(self.hi, v)

    @property
    def mean(self):
        return self.sum / self.n if self.n else None

    @property
    def max(self):
        return self.hi if self.n else None

    @property
    def min(self):
        return self.lo if self.n else None


@dataclass
class _Cycle:
    counter: int
    start_mono: float
    start_ts: float
    ok: bool                        # còn có thể complete = 1
    run_id: str
    stage: str
    product: str
    p_set: float | None
    last_mono: float = 0.0
    n: int = 0
    hose: _Stat = field(default_factory=_Stat)
    itv: _Stat = field(default_factory=_Stat)
    core: _Stat = field(default_factory=_Stat)
    cur: _Stat = field(default_factory=_Stat)
    pabs: _Stat = field(default_factory=_Stat)
    residual: float | None = None
    t_rise_ms: float | None = None
    heat_on_s: float = 0.0          # thời gian heater bật (s)
    heat_known_s: float = 0.0       # thời gian biết trạng thái heater (s)
    n_switch: int = 0


def _num(v, nd: int) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return ""
    s = f"{v:.{nd}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _clean(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None if v is None else float(v)
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


class StationCycles:
    """Gom mẫu của 1 trạm thành dòng chu kỳ. emit(ts_start, cells) nhận dòng đã xong."""

    def __init__(self, station: str, group: str, runs: RunState,
                 emit: Callable[[float, list], None],
                 context: Callable[[str], tuple] = lambda group: ("", ""),
                 next_no: Callable[[], int] | None = None):
        self.station = station      # "P1"
        self.group = group          # "A"
        self.runs = runs
        self.emit = emit
        self.context = context
        self._next_no = next_no or self._own_no
        self._no = 0
        self.cur: _Cycle | None = None
        self.prev: Sample | None = None      # mẫu hợp lệ gần nhất (để tính thời gian heater / chuyển 0->1)
        self.prev_counter: int | None = None
        self.pending: Sample | None = None   # mẫu có bộ đếm giảm, chờ lần đọc sau xác nhận

    def _own_no(self) -> int:
        self._no += 1
        return self._no

    # ── vào ──
    def feed(self, s: Sample) -> None:
        if s.counter is None or s.running is None:
            return                              # thiếu dữ liệu: coi như mất mẫu (bắt bằng GAP_S)
        ref = self.prev_counter if self.prev_counter is not None else self.runs.last_counter(self.station)
        if ref is not None and s.counter < ref:
            if self.pending is None:
                self.pending = s                # có thể là 1 lần đọc sai -> chờ
                return
            first, self.pending = self.pending, None
            self._close(next_mono=None)         # chu kỳ bị cắt bởi lần đổi mẫu
            self.prev = None
            self.prev_counter = None
            self.runs.new_run(self.station, self.group, first.ts)
            self._accept(first)
            self._accept(s)
            return
        self.pending = None                     # lần trước là đọc sai đơn lẻ -> bỏ mẫu đó
        self._accept(s)

    def _accept(self, s: Sample) -> None:
        self.runs.ensure(self.station, self.group, s.ts)
        self.runs.set_counter(self.station, s.counter)
        self.prev_counter = s.counter

        if not s.running:
            if self.cur is not None:
                self._close(next_mono=None)     # dừng cấp áp giữa chừng
            self.prev = s
            return

        cur = self.cur
        if cur is not None and s.mono - cur.last_mono > GAP_S:
            cur.ok = False
        if cur is None:
            self._start(s, ok=False)            # không thấy đầu chu kỳ
        elif s.counter != cur.counter:
            jump = s.counter - cur.counter
            gap = s.mono - cur.last_mono > GAP_S
            self._interval(cur, s)              # khoảng cuối chu kỳ cũ -> chu kỳ cũ
            if jump != 1:
                cur.ok = False
            self._close(next_mono=s.mono)
            self._start(s, ok=not gap)
        else:
            self._interval(cur, s)
            self._add(cur, s)
        self.prev = s

    # ── chu kỳ ──
    def _start(self, s: Sample, ok: bool) -> None:
        stage, product = self.context(self.group)
        c = _Cycle(counter=s.counter, start_mono=s.mono, start_ts=s.ts, ok=ok,
                   run_id=self.runs.run_id(self.station) or "", stage=stage or "", product=product or "",
                   p_set=_clean(s.p_set))
        self.cur = c
        # chuyển 0 -> 1 đúng ranh giới: mẫu "1" thuộc chu kỳ mới, đếm ở đây (chu kỳ cũ không đếm)
        if self.prev is not None and self.prev.running and self.prev.heat is False and s.heat is True \
                and s.mono - self.prev.mono <= GAP_S:
            c.n_switch += 1
        self._add(c, s)

    def _interval(self, c: _Cycle, s: Sample) -> None:
        """Khoảng [prev, s] tính theo trạng thái heater của prev, vào chu kỳ c; chuyển 0->1 tại s đếm vào c
        (trừ khi s mở chu kỳ mới — khi đó _start đếm)."""
        p = self.prev
        if p is None or not p.running:
            return
        dt = s.mono - p.mono
        if dt <= 0 or dt > GAP_S:
            return
        if p.heat is not None:
            c.heat_known_s += dt
            if p.heat:
                c.heat_on_s += dt
        if s.counter == c.counter and p.heat is False and s.heat is True:
            c.n_switch += 1

    @staticmethod
    def _add(c: _Cycle, s: Sample) -> None:
        c.n += 1
        c.last_mono = s.mono
        hose = _clean(s.hose)
        c.hose.add(hose)
        if hose is not None:
            c.residual = hose
        if c.p_set is None:
            c.p_set = _clean(s.p_set)
        if (c.t_rise_ms is None and hose is not None and c.p_set and c.p_set > 0
                and hose >= RISE_FRAC * c.p_set):
            c.t_rise_ms = (s.mono - c.start_mono) * 1000
        c.itv.add(_clean(s.itv))
        c.core.add(_clean(s.core))
        c.cur.add(_clean(s.i))
        p = _clean(s.p)
        c.pabs.add(None if p is None else abs(p))

    def _close(self, next_mono: float | None) -> None:
        c, self.cur = self.cur, None
        if c is None:
            return
        complete = c.ok and next_mono is not None
        duty = c.heat_on_s / c.heat_known_s if c.heat_known_s > 0 else None
        cells = [
            datetime.fromtimestamp(c.start_ts).isoformat(sep=" ", timespec="milliseconds"),
            str(self._next_no()), self.station, str(c.counter), "1" if complete else "0",
            c.run_id, c.stage, c.product,
            "" if next_mono is None else str(round((next_mono - c.start_mono) * 1000)),
            _num(c.p_set, 3), _num(c.hose.max, 3), _num(c.hose.mean, 3), _num(c.residual, 3),
            "" if c.t_rise_ms is None else str(round(c.t_rise_ms)),
            _num(c.itv.max, 3), _num(c.itv.mean, 3), _num(c.core.min, 2), _num(c.core.max, 2),
            _num(duty, 3), str(c.n_switch), _num(c.cur.max, 3), _num(c.pabs.mean, 3), str(c.n),
        ]
        self.emit(c.start_ts, cells)

    def close(self) -> None:
        """App đóng: chốt chu kỳ đang dở (complete = 0)."""
        self.pending = None
        self._close(next_mono=None)
