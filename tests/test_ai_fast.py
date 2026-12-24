"""Test ml_200ms_ / ml_100ms_ / run_id / ghi nền (strike_machine/data/ai_writer.py, cycle_log.py, run_state.py).
Đồng hồ giả, không cần Qt / PLC / đồng hồ điện.
"""
import csv
import json
import logging
import random
import threading
from datetime import datetime
from itertools import pairwise
from pathlib import Path

import pytest

from strike_machine.data import ai_writer as aw
from strike_machine.data.ai_writer import FAST_COLS, AiWriter, DailyCsv
from strike_machine.data.cycle_log import CYCLE_COLS
from tests._make_ml_golden import scenario
from tests.test_ai_writer import OLD, PERIODS, Clock

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("test_ai_fast")
DAY0 = datetime(2026, 12, 14, 10, 0, 0).timestamp()


def rows_of(path) -> list:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


class Rig:
    """1 AiWriter + đồng hồ giả; read(t, ...) = 1 lần đọc vùng ACTUAL ở giây t (tính từ start)."""

    def __init__(self, root, start=DAY0, context=None, run_state_path=None):
        self.root = Path(root)
        self.clock = Clock()
        self.mono0, self.wall0 = self.clock.t, start
        self.w = AiWriter(self.root, OLD, PERIODS, LOG, clock=self.clock,
                          context=context or (lambda g: ("3", "HOSE-X")), run_state_path=run_state_path)
        self.w.meter_connection("AIR_HEATER", True)

    def at(self, t):
        self.clock.t = self.mono0 + t
        return self.wall0 + t, self.clock.t

    def read(self, t, region="ACTUAL", **tags):
        wall, mono = self.at(t)
        tags.setdefault("P1_Current_PressureHose", 0.0)
        self.w.on_region(region, tags, wall, True, mono)

    def serial(self, t, **tags):
        self.at(t)
        self.w.on_serial("AIR_HEATER", tags)

    def file(self, prefix, day="20261214"):
        self.w.flush()
        return rows_of(self.root / f"data_ml_{day}" / f"{prefix}{day}.csv")


# ── 1. ml_ không đổi ──
def test_ml_unchanged_vs_golden(tmp_path):
    clock = Clock()
    w = AiWriter(tmp_path, OLD, PERIODS, LOG, clock=clock)
    scenario(w, clock)
    got = (tmp_path / "data_ml_20261214" / "ml_20261214.csv").read_bytes()
    assert got == (ROOT / "data" / "ml_golden_20261214.csv").read_bytes()


# ── 2. nhịp 200 ms ──
@pytest.mark.parametrize("jitter", [0.0, 0.02])
def test_fast_200ms_from_100ms_reads(tmp_path, jitter):
    rig = Rig(tmp_path)
    rnd = random.Random(1)
    for k in range(600):                                   # 60 s, đọc 100 ms ± jitter
        rig.read(k * 0.1 + rnd.uniform(-jitter, jitter), P1_Current_PressureHose=k / 100)
    rows = rig.file("ml_200ms_")
    t = [datetime.fromisoformat(r["Time."]).timestamp() for r in rows]
    gaps = [b - a for a, b in pairwise(t)]
    assert 299 <= len(rows) <= 301
    assert all(0.2 - 2 * jitter - 1e-6 <= g <= 0.2 + 2 * jitter + 1e-6 for g in gaps)
    assert abs(sum(gaps) / len(gaps) - 0.2) < 0.002            # không trôi sang 300 ms
    assert [int(r["No."]) for r in rows] == list(range(1, len(rows) + 1))
    assert list(rows[0]) == list(FAST_COLS)


def test_fast_time_is_read_time_not_write_time(tmp_path):
    rig = Rig(tmp_path)
    rig.read(0.0, P1_Current_PressureHose=1.0)
    rig.at(5.0)                                            # ghi muộn hơn nhiều
    assert rig.file("ml_200ms_")[0]["Time."] == "2026-12-14 10:00:00.000"


# ── 3. alarm -> 100 ms, giữ 60 s ──
def test_fast_alarm_switches_to_every_read(tmp_path):
    rig = Rig(tmp_path)
    for k in range(1000):                                  # 100 s
        t = k * 0.1
        rig.read(t, P1_Current_PressureHose=1.0, Bit_Alarm=10.0 <= t < 12.0)
    rows = rig.file("ml_200ms_")
    t = [round(datetime.fromisoformat(r["Time."]).timestamp() - DAY0, 1) for r in rows]
    before = [x for x in t if x < 10.0]
    during = [x for x in t if 10.0 <= x < 72.0]            # bit tắt lúc 12 s, giữ thêm 60 s
    after = [x for x in t if x >= 72.0]
    assert len(before) == 50                               # 200 ms
    assert len(during) == 620                              # mọi lần đọc
    assert all(round(b - a, 1) == 0.2 for a, b in pairwise(after))
    assert 139 <= len(after) <= 141


# ── 4 / 7. chu kỳ biết trước đáp án ──
HOSE = [0.0, 0.5, 1.0, 1.5, 1.9, 2.0, 2.0, 2.0, 1.0, 0.1]
HEAT = [1, 1, 1, 0, 0, 0, 0, 1, 1, 0]


def run_cycles(rig, n_cycles, station="P1", counter0=100, offset=0.0, period=1.0, hose=None, heat=None,
               p_set=2.0, skip=(), stop_at=None):
    """Mỗi chu kỳ 10 lần đọc cách đều (period/10); bộ đếm tăng ở lần đọc đầu chu kỳ."""
    hose, heat = hose or HOSE, heat or HEAT
    n = len(hose)
    for c in range(n_cycles):
        for j in range(n):
            t = offset + c * period + j * period / n
            if t in skip:
                continue
            on = bool(heat[j])
            rig.serial(t, I_A_AIR_HEATER=10.0 if on else 0.0, P_A_AIR_HEATER=-2.0 if on else 0.0,
                       I_B_AIR_HEATER=7.0 if on else 0.0, P_B_AIR_HEATER=-1.0 if on else 0.0)
            idx = 1 if station == "P1" else 2
            rig.read(t, **{
                f"{station}_Number_Test_Times": counter0 + c,
                f"{station}_Start_Pressure": not (stop_at is not None and t >= stop_at),
                f"{station}_Current_PressureHose": hose[j],
                f"{station}_Current_PressureITV": hose[j] + 0.1,
                f"{station}_PressureSetting": p_set,
                f"{station}_Current_TempHeater": 300.0 + j,
                f"Out_Heat{idx}": on,
            })


def test_cycle_row_values(tmp_path):
    rig = Rig(tmp_path)
    run_cycles(rig, 4)
    rows = rig.file("ml_100ms_")
    assert list(rows[0]) == list(CYCLE_COLS)
    assert [r["cycle"] for r in rows] == ["100", "101", "102"]     # chu kỳ 103 còn dở
    first, r = rows[0], rows[1]
    assert first["complete"] == "0"                                # khởi động giữa chu kỳ (không thấy đầu)
    assert r == {
        "Time.": "2026-12-14 10:00:01.000", "No.": "2", "station": "P1", "cycle": "101", "complete": "1",
        "run_id": "R20261214_100000_A", "stage": "3", "product_code": "HOSE-X",
        "cycle_ms": "1000", "P_set": "2", "P_peak": "2", "P_mean": "1.2", "P_residual": "0.1",
        "t_rise_ms": "400", "ITV_peak": "2.1", "ITV_mean": "1.3", "core_min": "300", "core_max": "309",
        "duty_heat": "0.5", "n_switch": "2", "I_max": "10", "P_heat_mean": "1", "n_samples": "10",
    }
    # 7. chuyển 0->1 ở ranh giới (mẫu cuối = 0, mẫu đầu chu kỳ sau = 1) đếm đúng 1 lần, vào chu kỳ sau
    assert first["n_switch"] == "1" and rows[2]["n_switch"] == "2"
    assert rig.w.close() is None
    rows = rows_of(tmp_path / "data_ml_20261214" / "ml_100ms_20261214.csv")
    assert rows[-1]["cycle"] == "103" and rows[-1]["complete"] == "0" and rows[-1]["cycle_ms"] == ""  # 6. đóng app


def test_t_rise_blank_when_never_reached(tmp_path):
    rig = Rig(tmp_path)
    run_cycles(rig, 3, hose=[0.5] * 10)
    assert rig.file("ml_100ms_")[1]["t_rise_ms"] == ""


# ── 5. 2 trạm lệch nhịp ──
def test_two_stations_independent(tmp_path):
    rig = Rig(tmp_path)
    for k in range(60):                                    # 6 s, đọc 100 ms, cả 2 trạm trong cùng lần đọc
        t = k * 0.1
        rig.serial(t, I_A_AIR_HEATER=10.0, I_B_AIR_HEATER=7.0, P_A_AIR_HEATER=-2.0, P_B_AIR_HEATER=-1.0)
        rig.read(t, P1_Number_Test_Times=100 + k // 10, P1_Start_Pressure=True, P1_Current_PressureHose=2.0,
                 P1_PressureSetting=2.0, Out_Heat1=True,
                 P2_Number_Test_Times=500 + (k + 5) // 15, P2_Start_Pressure=True, P2_Current_PressureHose=5.0,
                 P2_PressureSetting=5.0, Out_Heat2=False)
    rows = rig.file("ml_100ms_")
    p1 = [r for r in rows if r["station"] == "P1" and r["complete"] == "1"]
    p2 = [r for r in rows if r["station"] == "P2" and r["complete"] == "1"]
    assert {r["cycle_ms"] for r in p1} == {"1000"} and {r["cycle_ms"] for r in p2} == {"1500"}
    assert {r["P_peak"] for r in p1} == {"2"} and {r["P_peak"] for r in p2} == {"5"}
    assert {r["I_max"] for r in p1} == {"10"} and {r["I_max"] for r in p2} == {"7"}
    assert {r["duty_heat"] for r in p1} == {"1"} and {r["duty_heat"] for r in p2} == {"0"}
    assert {r["run_id"][-1] for r in p1} == {"A"} and {r["run_id"][-1] for r in p2} == {"B"}
    assert [int(r["No."]) for r in rows] == list(range(1, len(rows) + 1))


# ── 6. complete = 0 ──
def test_incomplete_on_data_gap(tmp_path):
    rig = Rig(tmp_path)
    # chu kỳ 102 (2.0..3.0 s) mất 6 lần đọc liên tiếp = 700 ms
    run_cycles(rig, 5, skip={round(2.2 + i * 0.1, 10) for i in range(6)} | {2.2, 2.3, 2.4, 2.5, 2.6, 2.7})
    by = {r["cycle"]: r for r in rig.file("ml_100ms_")}
    assert by["101"]["complete"] == "1" and by["102"]["complete"] == "0" and by["103"]["complete"] == "1"
    assert by["102"]["n_samples"] == "4"


def test_incomplete_on_counter_jump(tmp_path):
    rig = Rig(tmp_path)
    run_cycles(rig, 2, counter0=100)
    run_cycles(rig, 3, counter0=105, offset=2.0)           # 101 -> 105
    by = {r["cycle"]: r for r in rig.file("ml_100ms_")}
    assert by["101"]["complete"] == "0" and by["105"]["complete"] == "1"


def test_stop_closes_row_and_no_rows_while_stopped(tmp_path):
    rig = Rig(tmp_path)
    run_cycles(rig, 3, stop_at=2.5)                        # dừng cấp áp giữa chu kỳ 102
    for k in range(30):                                    # dừng 3 s, bộ đếm đứng yên
        rig.read(3.0 + k * 0.1, P1_Number_Test_Times=102, P1_Start_Pressure=False, P1_Current_PressureHose=0.0)
    run_cycles(rig, 3, counter0=102, offset=6.05)          # cấp áp lại giữa chu kỳ 102
    rows = rig.file("ml_100ms_")
    assert [(r["cycle"], r["complete"], r["cycle_ms"]) for r in rows] == [
        ("100", "0", "1000"), ("101", "1", "1000"),
        ("102", "0", ""),                                  # bị dừng giữa chừng
        ("102", "0", "1000"),                              # chạy lại giữa chu kỳ: không thấy đầu
        ("103", "1", "1000"),
    ]


# ── 8. run_id ──
def test_run_id_kept_across_restart(tmp_path):
    rig = Rig(tmp_path)
    run_cycles(rig, 3)
    rig.w.close()
    st = json.loads((tmp_path / "run_state.json").read_text(encoding="utf-8"))
    assert st["P1"] == {"run_id": "R20261214_100000_A", "last_counter": 102}
    rig2 = Rig(tmp_path, start=DAY0 + 3600)                # khởi động lại 1 giờ sau, bộ đếm không giảm
    run_cycles(rig2, 3, counter0=103)
    rows = rig2.file("ml_100ms_")
    assert {r["run_id"] for r in rows} == {"R20261214_100000_A"}


def test_run_id_changes_when_counter_drops(tmp_path):
    rig = Rig(tmp_path)
    run_cycles(rig, 3, counter0=100)
    run_cycles(rig, 3, counter0=0, offset=3.0)             # đổi mẫu: PLC về 0
    rows = rig.file("ml_100ms_")
    old = [r for r in rows if r["run_id"] == "R20261214_100000_A"]
    new = [r for r in rows if r["run_id"] == "R20261214_100003_A"]
    assert [r["cycle"] for r in old] == ["100", "101", "102"] and old[-1]["complete"] == "0"
    assert [(r["cycle"], r["complete"]) for r in new] == [("0", "0"), ("1", "1")]
    st = json.loads((tmp_path / "run_state.json").read_text(encoding="utf-8"))
    assert st["P1"]["run_id"] == "R20261214_100003_A"      # đổi đợt -> ghi ngay


def test_single_bad_read_does_not_change_run(tmp_path):
    rig = Rig(tmp_path)
    run_cycles(rig, 2)
    rig.read(2.0, P1_Number_Test_Times=0, P1_Start_Pressure=True, P1_Current_PressureHose=9.9)  # đọc sai 1 lần
    run_cycles(rig, 3, counter0=101, offset=2.1)
    rows = rig.file("ml_100ms_")
    assert {r["run_id"] for r in rows} == {"R20261214_100000_A"}
    assert all(r["P_peak"] != "9.9" for r in rows)          # mẫu sai bị bỏ


def test_corrupt_run_state_logged_and_recreated(tmp_path, caplog):
    (tmp_path / "run_state.json").write_text("{hỏng", encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="test_ai_fast"):
        rig = Rig(tmp_path)
    assert "run_state.json" in caplog.text
    run_cycles(rig, 2)
    rig.w.close()
    assert json.loads((tmp_path / "run_state.json").read_text(encoding="utf-8"))["P1"]["run_id"] == "R20261214_100000_A"


def test_run_state_written_on_change_periodically_and_close(tmp_path, monkeypatch):
    from strike_machine.data import run_state as rs
    writes = []
    real = rs.os.replace
    monkeypatch.setattr(rs.os, "replace", lambda a, b: (writes.append(Path(b).name), real(a, b))[1])
    rig = Rig(tmp_path)
    run_cycles(rig, 3)                                     # 30 lần đọc, chưa flush -> chưa ghi
    assert writes == []
    rig.w.flush()
    assert writes == ["run_state.json"]                    # đợt mới -> ghi ngay
    run_cycles(rig, 3, counter0=103, offset=3.0)
    rig.w.flush()
    assert len(writes) == 1                                # chỉ bộ đếm đổi, chưa tới 60 s -> không ghi
    rig.clock.t += 61
    rig.w.flush()
    assert len(writes) == 2                                # định kỳ ~1 phút
    rig.w.close()
    assert len(writes) == 2                                # không có gì mới -> không ghi lại
    assert json.loads((tmp_path / "run_state.json").read_text(encoding="utf-8"))["P1"]["last_counter"] == 105


# ── 9. ô rỗng ──
def test_blank_when_plc_stale_or_meter_lost(tmp_path):
    rig = Rig(tmp_path)
    rig.serial(0.0, I_A_AIR_HEATER=10.0, P_A_AIR_HEATER=-2.5)
    wall, mono = rig.at(0.0)
    rig.w.on_region("INPUT", {"Out_Heat0": True}, wall, True, mono)
    rig.read(0.0, P1_Current_PressureHose=1.0)
    rig.read(0.15, P1_Current_PressureHose=1.0)            # chưa tới lượt
    rig.read(0.2, P1_Current_PressureHose=1.0)
    rig.read(1.2, P1_Current_PressureHose=1.0)             # INPUT 500 ms -> quá 1000 ms
    rig.w.meter_connection("AIR_HEATER", False)
    rig.read(1.4, P1_Current_PressureHose=1.0)
    r = rig.file("ml_200ms_")
    assert [x["Time."][-6:] for x in r] == ["00.000", "00.200", "01.200", "01.400"]
    assert r[0]["Out_Heat0"] == "1" and r[0]["I_A_AIR_HEATER"] == "10" and r[0]["P_A_AIR_HEATER"] == "-2.5"
    assert r[1]["age_ms_AIR_HEATER"] == "200"
    assert r[2]["Out_Heat0"] == ""                         # PLC quá hạn
    assert r[3]["I_A_AIR_HEATER"] == "" and r[3]["age_ms_AIR_HEATER"] == ""   # mất đồng hồ
    assert r[0]["P2_Current_PressureHose"] == ""           # chưa từng đọc


# ── 10. đa luồng + lỗi ghi ──
def test_threads_add_while_flushing_no_loss_no_dup(tmp_path):
    f = DailyCsv(tmp_path, "x_", ["Time.", "id"], LOG)
    stop = threading.Event()

    def flusher():
        while not stop.is_set():
            f.flush()
    th = threading.Thread(target=flusher)
    th.start()
    producers = [threading.Thread(target=lambda p=p: [f.add(DAY0, [p, i]) for i in range(5000)]) for p in range(4)]
    for p in producers:
        p.start()
    for p in producers:
        p.join()
    stop.set()
    th.join()
    f.flush()
    rows = rows_of(tmp_path / "data_ml_20261214" / "x_20261214.csv")
    got = [(r["Time."], r["id"]) for r in rows]
    assert len(got) == 20000 and len(set(got)) == 20000
    for p in range(4):                                     # thứ tự trong từng luồng giữ nguyên
        assert [int(i) for t, i in got if t == str(p)] == list(range(5000))


def test_write_error_then_recover_keeps_rows(tmp_path, monkeypatch):
    f = DailyCsv(tmp_path, "x_", ["Time.", "id"], LOG)
    real = DailyCsv._write_day
    fails = {"n": 3}

    def flaky(self, day, text):
        if fails["n"] > 0:
            fails["n"] -= 1
            raise OSError("ổ đĩa đầy")
        real(self, day, text)
    monkeypatch.setattr(DailyCsv, "_write_day", flaky)
    for i in range(10):
        f.add(DAY0, ["a", i])
        f.flush()                                          # 3 lần đầu lỗi
    assert [r["id"] for r in rows_of(tmp_path / "data_ml_20261214" / "x_20261214.csv")] == [str(i) for i in range(10)]
    assert f.pending() == 0


def test_buffer_limit_kept_on_error(tmp_path, monkeypatch):
    monkeypatch.setattr(aw, "MAX_BUFFER_ROWS", 5)
    f = DailyCsv(tmp_path, "x_", ["Time.", "id"], LOG)
    monkeypatch.setattr(DailyCsv, "_write_day", lambda self, d, t: (_ for _ in ()).throw(OSError("x")))
    for i in range(8):
        f.add(DAY0, ["a", i])
        f.flush()
    assert f.pending() == 5


def test_background_thread_writes_and_close_flushes(tmp_path):
    rig = Rig(tmp_path)
    rig.w.start_background(0.05)
    run_cycles(rig, 3)
    rig.w.close(timeout=2)
    assert not rig.w.background
    d = tmp_path / "data_ml_20261214"
    assert len(rows_of(d / "ml_100ms_20261214.csv")) == 3      # 2 xong + 1 chốt lúc đóng
    assert len(rows_of(d / "ml_200ms_20261214.csv")) == 15


# ── 11. nửa đêm ──
def test_midnight_rows_go_to_start_day(tmp_path):
    start = datetime(2026, 12, 14, 23, 59, 58).timestamp()
    rig = Rig(tmp_path, start=start)
    run_cycles(rig, 4, period=1.0)                         # chu kỳ 102 bắt đầu 00:00:00 ngày 15
    rig.w.close()
    a = rows_of(tmp_path / "data_ml_20261214" / "ml_100ms_20261214.csv")
    b = rows_of(tmp_path / "data_ml_20261215" / "ml_100ms_20261215.csv")
    assert [r["cycle"] for r in a] == ["100", "101"] and [r["cycle"] for r in b] == ["102", "103"]
    assert a[-1]["cycle_ms"] == "1000"                     # chu kỳ 23:59:59 kết thúc sau nửa đêm vẫn ở ngày 14
    fa = rows_of(tmp_path / "data_ml_20261214" / "ml_200ms_20261214.csv")
    fb = rows_of(tmp_path / "data_ml_20261215" / "ml_200ms_20261215.csv")
    assert fa[-1]["Time."] == "2026-12-14 23:59:59.800" and fb[0]["Time."] == "2026-12-15 00:00:00.000"


def test_ml_1s_name_filter():
    ok = ["ml_20261214.csv", "ml_20261214_v2.csv", "ml_20261214.csv.gz"]
    bad = ["ml_200ms_20261214.csv", "ml_100ms_20261214.csv.gz", "ml_2026121.csv", "xml_20261214.csv"]
    assert all(aw.ML_1S_RE.match(n) for n in ok) and not any(aw.ML_1S_RE.match(n) for n in bad)
