"""Test bộ ghi AI ml_ — 1 file, 1 Hz, đủ cột _ai_expected_keys (strike_machine/data/ai_writer.py) — không cần Qt / PLC / đồng hồ."""
import ast
import csv
import logging
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from strike_machine.data import ai_writer as aw
from strike_machine.data.ai_writer import AiWriter, fmt_value

ROOT = Path(__file__).resolve().parents[1]


def old_expected_keys() -> list:
    """_ai_expected_keys cũ, đọc thẳng từ main_window.py (không cần dựng cửa sổ Qt)."""
    tree = ast.parse((ROOT / "strike_machine/ui/main_window.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Attribute) and t.attr == "_ai_expected_keys" for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("không tìm thấy _ai_expected_keys")


OLD = old_expected_keys()
PERIODS = {"INPUT": 500, "ACTUAL": 100, "ERROR": 1000}


def ts(h, m, s, ms=0, day=14):
    return datetime(2026, 12, day, h, m, s, ms * 1000).timestamp()


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(tmp_path, **kw):
    clock = Clock()
    w = AiWriter(tmp_path, OLD, PERIODS, logging.getLogger("test_ai_writer"), clock=clock, **kw)
    return w, clock


def read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def day_file(root, prefix, day="20261214"):
    d = datetime.strptime(day, "%Y%m%d")
    return root / f"data_ml_{d:%Y_%m_%d}" / f"{prefix}{day}.csv"


def settings_input(**over):
    d = {"P1_TemperatureSetting": 176.52999877929688, "P1_TempLimitHIGH": 200.0, "P1_PressureSetting": 5.5,
         "P1_BitCountTimes": False, "START": False, "P1_Start_Pressure": False}
    d.update(over)
    return d


# ── cột ──
def test_header_is_full_expected_keys():
    assert AiWriter(Path("."), OLD).ai_cols == OLD               # đủ cột, đúng thứ tự như ai_ ban đầu
    for k in ("P1_Current_PressureHose", "P1_Current_Air_FillingTime", "P1_TemperatureSetting",
              "T0_TempOffset", "Out_Valve1_IN", "P1_Start_Pressure"):
        assert k in OLD                                           # áp suất / cài đặt nằm chung 1 file
    assert not any(c.startswith("kWh") for c in OLD)


def test_only_one_file_written(tmp_path):
    w, _ = make(tmp_path)
    w.on_region("INPUT", settings_input(P1_Start_Pressure=True), ts(10, 0, 0))
    for k in range(10):
        w.on_region("ACTUAL", {"P1_Current_PressureHose": 4.56789}, ts(10, 0, 0, k * 100))
    w.tick(ts(10, 0, 1), True, {})
    w.flush()
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.csv"))
    assert files == ["data_ml_2026_12_14/ml_20261214.csv"]
    rows = read(day_file(tmp_path, "ml_"))
    assert len(rows) == 2                                          # 1 dòng / tick, không theo tần số đọc PLC
    r = dict(zip(rows[0], rows[1]))
    assert r["P1_Current_PressureHose"] == "4.568" and r["P1_TemperatureSetting"] == "176.53"
    assert r["P1_Start_Pressure"] == "1"


# ── định dạng ──
@pytest.mark.parametrize("name,value,expected", [
    ("P1_Current_Temp1", 176.52999877929688, "176.53"),
    ("P1_Current_PressureHose", 5.12345, "5.123"),
    ("V_A_HEATER_T0", 229.456, "229.46"),
    ("I_A_HEATER_T0", 22.81049, "22.81"),
    ("P_total_HEATER_T0", 15.0004, "15"),
    ("PF_total_HEATER_T0", 0.98765, "0.988"),
    ("Hz_HEATER_T0", 50.016, "50.02"),
    ("P1_Air_FillingTime", 2000.4, "2000"),
    ("P1_Number_Test_Times", 1234, "1234"),
    ("P1_TempLimitHeater", 300.123, "300.12"),
    ("Out_Heat1", True, "1"),
    ("Hz_AIR_HEATER", None, ""),
])
def test_fmt_value(name, value, expected):
    assert fmt_value(name, value) == expected


def test_ai_row_time_rounding_and_connections(tmp_path):
    w, clock = make(tmp_path)
    w.on_region("ACTUAL", {"P1_Current_Temp1": 176.52999877929688, "Out_Heat1": True,
                           "P1_Number_Test_Times": 7}, ts(15, 55, 24))
    w.on_serial("HEATER_T0", {"V_A_HEATER_T0": 230.004, "Hz_HEATER_T0": None})
    w.on_serial("AIR_HEATER", {"V_A_AIR_HEATER": 231.0})
    w.tick(ts(15, 55, 24, 326), True, {"HEATER_T0": True, "AIR_HEATER": False})
    w.flush()
    rows = read(day_file(tmp_path, "ml_"))
    assert rows[0] == OLD
    r = dict(zip(rows[0], rows[1]))
    assert r["Time."] == "2026-12-14 15:55:24.326" and r["No."] == "1"
    assert r["P1_Current_Temp1"] == "176.53" and r["Out_Heat1"] == "1" and r["P1_Number_Test_Times"] == "7"
    assert r["PLC Connection"] == "1"
    assert r["Serial Connection HEATER_T0"] == "1" and r["Serial Connection AIR_HEATER"] == "0"
    assert r["V_A_HEATER_T0"] == "230" and r["Hz_HEATER_T0"] == ""
    assert not any(c.startswith("kWh") for c in rows[0])   # không còn cột kWh
    assert r["V_A_AIR_HEATER"] == ""                     # đồng hồ mất -> rỗng, không lặp giá trị cũ


def test_plc_stale_blank(tmp_path):
    w, clock = make(tmp_path)
    w.on_region("ACTUAL", {"T0_Current_Temp": 150.0}, ts(10, 0, 0))
    w.on_region("INPUT", settings_input(START=True), ts(10, 0, 0))
    w.on_region("ERROR", {"Alarm_Info": "abc"}, ts(10, 0, 0))
    clock.t += 0.5
    w.tick(ts(10, 0, 0, 500), True, {})
    clock.t += 0.7                                       # 1200 ms
    w.tick(ts(10, 0, 1, 200), False, {})
    w.flush()
    rows = read(day_file(tmp_path, "ml_"))
    r1, r2 = (dict(zip(rows[0], r)) for r in rows[1:])
    assert r1["T0_Current_Temp"] == "150" and r1["START"] == "1"
    assert r2["T0_Current_Temp"] == "" and r2["START"] == ""       # ACTUAL / INPUT quá 1000 ms
    assert r2["Alarm_Info"] == "abc"                     # ERROR đọc 1000 ms -> ngưỡng 2000 ms
    assert r2["PLC Connection"] == "0"


# ── qua nửa đêm ──
def test_midnight_rotation(tmp_path):
    w, clock = make(tmp_path)
    late, early = ts(23, 59, 59, 950), ts(0, 0, 0, 50, day=15)
    w.on_region("ACTUAL", {"P1_Current_PressureHose": 1.0}, late)
    w.tick(late, True, {})
    w.on_region("ACTUAL", {"P1_Current_PressureHose": 2.0}, early)
    w.tick(early, True, {})
    w.flush()                                             # flush sau nửa đêm: dòng vẫn vào đúng ngày của nó
    a = read(day_file(tmp_path, "ml_", "20261214"))
    b = read(day_file(tmp_path, "ml_", "20261215"))
    assert len(a) == len(b) == 2
    assert a[1][0] == "2026-12-14 23:59:59.950"
    assert b[1][0] == "2026-12-15 00:00:00.050"


def test_header_change_makes_v2(tmp_path):
    f = day_file(tmp_path, "ml_")
    f.parent.mkdir(parents=True)
    f.write_text("Time.,old\n", encoding="utf-8")
    w, _ = make(tmp_path)
    w.tick(ts(10, 0, 0), True, {})
    w.flush()
    assert f.read_text(encoding="utf-8") == "Time.,old\n"
    assert read(f.with_name("ml_20261214_v2.csv"))[0] == OLD


# ── maintenance.csv ──
def test_ct_written_appends_maintenance(tmp_path):
    m = tmp_path / "maintenance.csv"
    m.write_text("date,device,action,old_part,new_part,note,by\n2026-11-28,AIR_HEATER_A,replace,a,b,c,Tài\n",
                 encoding="utf-8")
    w, _ = make(tmp_path)
    assert w.ct_written(ts(16, 5, 9), "AIR_HEATER", 80, 150, 8200, "1.0.0/4.0.0")
    rows = read(m)
    assert rows[1] == ["2026-11-28", "AIR_HEATER_A", "replace", "a", "b", "c", "Tài"]        # dòng cũ giữ nguyên
    assert rows[2] == ["2026-12-14 16:05:09", "HYFW_AIR", "config", "CT 80 A", "CT 150 A",
                       "tự ghi CT (ô 8200, fw 1.0.0/4.0.0)", "APP"]


def test_maintenance_created_with_header_if_missing(tmp_path):
    aw.ensure_maintenance_csv(tmp_path)
    assert (tmp_path / "maintenance.csv").read_text(encoding="utf-8") == "date,device,action,old_part,new_part,note,by\n"


# ── dọn file / thư mục cũ ──
def test_cleanup_day_dirs_and_old_root_files(tmp_path):
    from strike_machine.ui.mixins.storage import StorageMixin
    old = datetime.now() - timedelta(days=200)
    today = datetime.now()
    (tmp_path / f"data_ml_{old:%Y_%m_%d}").mkdir()
    (tmp_path / f"data_ml_{old:%Y_%m_%d}" / f"ai_{old:%Y%m%d}.csv").write_text("x", encoding="utf-8")
    (tmp_path / f"data_ml_{today:%Y_%m_%d}").mkdir()
    (tmp_path / "data_ml_rac").mkdir()                                   # tên lạ -> không xoá
    for name in (f"ai_{old:%Y%m%d}.csv", f"ai_press_{old:%Y%m%d}_v2.csv", f"ai_setting_{old:%Y%m%d}.csv.gz",
                 f"ai_{today:%Y%m%d}.csv", f"pv_{old:%Y%m%d}.csv", "maintenance.csv", "SCHEMA.md"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    fake = SimpleNamespace(logger=None, _months_ago=StorageMixin._months_ago,
                           _FILE_DATE_RE=StorageMixin._FILE_DATE_RE)
    assert StorageMixin._delete_old_day_dirs(fake, tmp_path, 3) == 1
    n = sum(StorageMixin._delete_old_files(fake, tmp_path, p, 3) for p in ("ai_", "ai_press_", "ai_setting_"))
    assert n == 3
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([
        f"data_ml_{today:%Y_%m_%d}", "data_ml_rac", f"ai_{today:%Y%m%d}.csv", f"pv_{old:%Y%m%d}.csv",
        "maintenance.csv", "SCHEMA.md"])
