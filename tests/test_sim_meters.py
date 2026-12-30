"""Test đồng hồ giả lập trong app (chế độ plcsim.txt)."""
import math
import struct
import time

import pytest

from strike_machine.rs485.hyfw_reader import FW_REGISTERS, sanity_problem
from strike_machine.sim.meters import SimMeter, SimPlcSource, parse_db


def db_bytes(u=225.0, t0=(0, 0, 0), a=0.0, b=0.0, beat=0):
    raw = bytearray(90)
    raw[10:34] = struct.pack(">6f", u, *t0, a, b)
    raw[86:90] = struct.pack(">i", beat)
    return bytes(raw)


class FakeClient:
    beat, moving, fail = 0, True, False
    closed = 0

    def connect(self, *a):
        if FakeClient.fail:
            raise OSError("không nối được")

    def db_read(self, db, start, size):
        assert (db, start, size) == (100, 0, 90)
        if FakeClient.moving:
            FakeClient.beat += 1
        return bytearray(db_bytes(t0=(23.8, 23.8, 0.0), a=14.5, beat=FakeClient.beat))

    def disconnect(self):
        FakeClient.closed += 1


@pytest.fixture(autouse=True)
def reset():
    FakeClient.beat, FakeClient.moving, FakeClient.fail, FakeClient.closed = 0, True, False, 0


def wait(cond, s=3.0):
    t = time.monotonic()
    while time.monotonic() - t < s:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_parse_db():
    d = parse_db(db_bytes(t0=(1, 2, 3), a=4, b=5, beat=7))
    assert d == {"U": 225.0, "HEATER_T0": (1, 2, 3), "AIR_HEATER": (4, 5, 0.0), "beat": 7}


@pytest.mark.parametrize("name,gen", [("HEATER_T0", 2), ("AIR_HEATER", 1)])
def test_same_keys_and_sane_values(name, gen):
    m = SimMeter(name)
    m.update((10.0, 10.0, 0.0), 225.0, 0.0)
    d = m.read()
    assert set(d) == {f"{k}_{name}" for k in FW_REGISTERS[gen]}
    assert d[f"I_A_{name}"] == pytest.approx(10.0)
    assert d[f"P_total_{name}"] == pytest.approx(4.5, abs=0.01)
    assert sanity_problem(d, name) is None


def test_filter_like_real_meter():
    m = SimMeter("AIR_HEATER")
    m.update((0, 0, 0), 225.0, 0.0)
    m.update((14.0, 0, 0), 225.0, 0.145)
    assert m.read()["I_A_AIR_HEATER"] == pytest.approx(14.0 * math.sqrt(1 - math.exp(-1)), abs=0.01)


def test_source_reads_then_stops(monkeypatch):
    monkeypatch.setattr("strike_machine.sim.meters.HEARTBEAT_S", 0.3)
    s = SimPlcSource("x", ["HEATER_T0", "AIR_HEATER"], FakeClient)
    s.start(); s.start()
    assert wait(lambda: (s.snapshot("AIR_HEATER")[0] or {}).get("I_A_AIR_HEATER", 0) > 14.4)
    FakeClient.moving = False                      # máy ảo đứng -> dòng về 0
    assert wait(lambda: s.snapshot("AIR_HEATER")[2])
    assert wait(lambda: s.snapshot("AIR_HEATER")[0]["I_A_AIR_HEATER"] < 0.2)
    s.stop()
    assert FakeClient.closed == 0                  # còn một đồng hồ đang dùng
    s.stop()
    assert wait(lambda: FakeClient.closed == 1)


def test_source_reports_connection_error():
    FakeClient.fail = True
    s = SimPlcSource("x", ["HEATER_T0"], FakeClient)
    s.start()
    assert wait(lambda: s.snapshot("HEATER_T0")[1] != "")
    assert s.snapshot("HEATER_T0")[0] is None
    s.stop()
