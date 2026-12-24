"""Tạo tests/data/ml_golden_20261214.csv bằng code ai_writer HIỆN TẠI (chạy 1 lần trước khi sửa)."""
import logging
import math
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from strike_machine.data.ai_writer import AiWriter
from tests.test_ai_writer import OLD, PERIODS, Clock


def scenario(w, clock):
    """30 s: ACTUAL 100 ms (áp, nhiệt, bit), INPUT 500 ms, ERROR 1 s, 2 đồng hồ; có mất PLC và mất đồng hồ."""
    t0 = datetime(2026, 12, 14, 10, 0, 0).timestamp()
    for k in range(300):
        t = t0 + k * 0.1
        clock.t = 1000.0 + k * 0.1
        if 150 <= k < 170:                                   # mất PLC 2 s
            pass
        else:
            w.on_region("ACTUAL", {"P1_Current_PressureHose": 2.0 * math.sin(k / 3.0) + 2.0,
                                   "P1_Current_PressureITV": 1.234567 + k / 1000,
                                   "P1_Current_Temp1": 150 + k / 7, "P1_Number_Test_Times": 100 + k // 20,
                                   "Out_Heat1": (k // 7) % 2 == 0, "Out_Valve1_OUT": k % 20 > 10,
                                   "Bit_Alarm": 200 <= k < 210}, t)
            if k % 5 == 0:
                w.on_region("INPUT", {"P1_PressureSetting": 2.45, "P1_Start_Pressure": True, "START": True,
                                      "P1_TemperatureSetting": 144.0}, t)
            if k % 10 == 0:
                w.on_region("ERROR", {"Alarm_Info": "The ITV2 is faulty." if 200 <= k < 210 else ""}, t)
        if k % 2 == 0:
            w.on_serial("AIR_HEATER", {"I_A_AIR_HEATER": 9.87654 + k / 100, "P_A_AIR_HEATER": -2.3456,
                                       "V_A_AIR_HEATER": 223.456})
        if k % 10 == 0:
            w.on_serial("HEATER_T0", {"I_A_HEATER_T0": 20.5 + k / 50, "V_A_HEATER_T0": 224.0})
        if k % 10 == 9:
            w.tick(t, not (150 <= k < 170), {"HEATER_T0": True, "AIR_HEATER": not (100 <= k < 130)})
    w.flush()


if __name__ == "__main__":
    tmp = Path(tempfile.mkdtemp())
    clock = Clock()
    w = AiWriter(tmp, OLD, PERIODS, logging.getLogger("golden"), clock=clock)
    scenario(w, clock)
    shutil.copy(tmp / "data_ml_20261214" / "ml_20261214.csv", Path("tests/data/ml_golden_20261214.csv"))
    print((Path("tests/data/ml_golden_20261214.csv")).read_text(encoding="utf-8").count("\n"), "lines")
