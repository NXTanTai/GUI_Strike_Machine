"""Test chống báo lỗi do nhiễu, không đọc kWh, tự kiểm tra hệ số P (strike_machine/rs485/hyfw_reader.py).
Client Modbus giả + đồng hồ giả, không mở cổng thật."""
import logging

import pytest
from PySide6.QtCore import QCoreApplication, QTimer
from pymodbus.exceptions import ModbusIOException

from strike_machine.rs485 import hyfw_reader as h

_app = QCoreApplication.instance() or QCoreApplication([])


class R:
    def __init__(self, regs=None, code=None):
        self.registers, self.exception_code = regs, code

    def isError(self):
        return self.exception_code is not None


class FakeClient:
    """fail=True: mọi lệnh FC04 vùng dữ liệu không phản hồi."""
    connected = True

    def __init__(self):
        self.fail = False
        self.calls = []

    def read_input_registers(self, address, count, device_id):
        self.calls.append(("FC04", address, count))
        if self.fail:
            raise ModbusIOException("No response")
        return R([0] * count)

    def read_holding_registers(self, address, count, device_id):
        self.calls.append(("FC03", address, count))
        return R([1, 0, 3, 0, 1, 1, 5, 0][:count])      # 8193..8200: addr 1, 3P4W, CT sel 5 = 400 A

    def write_register(self, *a, **k):
        raise AssertionError("KHÔNG được ghi vào đồng hồ")

    def close(self):
        pass


class ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def rig():
    """Worker HEATER_T0 đã 'kết nối' với client giả, đồng hồ giả bắt đầu ở t = 100 s."""
    w = h.HYFWSerialRead(name_module="HEATER_T0", device_id=1, ct_rated=400)
    clock = [100.0]
    w._clock = lambda: clock[0]
    w._running = True
    w._poll_timer, w._retry_timer = QTimer(), QTimer()
    client = FakeClient()

    def fake_connect():
        w._client, w._active_port = client, "COM5"
        return True
    w._connect_serial = fake_connect

    logger = logging.getLogger(f"test_hyfw_{id(w)}")
    logger.propagate = False
    handler = ListHandler()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    w.logger = logger

    ev = {"error": [], "connected": [], "config": [], "info": [], "reconnect": 0}
    w.error.connect(ev["error"].append)
    w.connected.connect(ev["connected"].append)
    w.config_warning.connect(ev["config"].append)
    w.config_info.connect(ev["info"].append)
    orig_reconnect = w._reconnect

    def counting_reconnect():
        ev["reconnect"] += 1
        orig_reconnect()
    w._reconnect = counting_reconnect

    w._try_connect()
    ev["connected"].clear()
    return w, client, clock, ev, handler


def _step(w, client, clock, ok: bool, dt: float = 0.2):
    clock[0] += dt
    client.fail = not ok
    w._poll()


def test_error_only_at_third_consecutive_failure(rig):
    w, client, clock, ev, _ = rig
    seq = [True, False, True, False, False, False]
    for i, ok in enumerate(seq):
        _step(w, client, clock, ok)
        if i < 5:
            assert ev["error"] == [] and ev["reconnect"] == 0, f"bước {i}"
    assert len(ev["error"]) == 1                  # đúng ở lỗi thứ 3 liên tiếp
    assert ev["reconnect"] == 1
    assert ev["connected"] == [False]
    # kết nối lại (retry timer) rồi lần ok cuối
    w._try_connect()
    _step(w, client, clock, True)
    assert ev["connected"] == [False, True]
    assert len(ev["error"]) == 1 and ev["reconnect"] == 1
    assert w._fail_count == 0


def test_isolated_failures_do_not_alarm(rig):
    w, client, clock, ev, handler = rig
    for ok in [True, False, True, False, True, False, False, True]:
        _step(w, client, clock, ok)
    assert ev["error"] == [] and ev["reconnect"] == 0 and ev["connected"] == []
    warns = [r for r in handler.records if r.levelno == logging.WARNING and "lỗi lẻ" in r.getMessage()]
    assert len(warns) == 4


def test_stale_triggers_error_before_fail_limit(rig):
    """STALE_S = 5.0: 2 lần lỗi nhưng đã 5.5 s không có dữ liệu -> báo lỗi."""
    w, client, clock, ev, _ = rig
    _step(w, client, clock, True, dt=0.2)
    _step(w, client, clock, False, dt=3.0)        # lỗi 1, 3.0 s
    assert ev["error"] == []
    _step(w, client, clock, False, dt=2.5)        # lỗi 2, 5.5 s >= STALE_S
    assert len(ev["error"]) == 1 and ev["reconnect"] == 1


def test_each_read_tries_three_times_and_counts_attempts(rig):
    w, client, clock, ev, _ = rig
    client.calls.clear()
    _step(w, client, clock, False)
    block = [c for c in client.calls if c[1] == h.METER_BLOCK["HEATER_T0"][0]]
    assert len(block) == 1 + h.READ_RETRIES == 3
    assert w._stats_attempt_fail == 3 and w._stats_read_fail == 1


def test_hourly_stats_log(rig):
    w, client, clock, ev, handler = rig
    for ok in [False, False, True, False, True]:
        _step(w, client, clock, ok)
    clock[0] += h.FAIL_STATS_S
    _step(w, client, clock, True, dt=0)
    msgs = [r.getMessage() for r in handler.records if r.levelno == logging.INFO and "lượt gửi lỗi" in r.getMessage()]
    assert len(msgs) == 1
    assert "9 lượt gửi lỗi, 3 lần đọc lỗi cả 3 lượt" in msgs[0]
    assert "dài nhất 2 lần liên tiếp" in msgs[0]
    assert w._stats_attempt_fail == 0


def test_check_config_only_once_per_port(rig):
    w, client, clock, ev, _ = rig
    assert len(ev["info"]) == 1 and ev["info"][0]["ct_selection_A"] == 400
    assert ev["config"] == [""]                   # cấu hình khớp -> clear "Config HEATER_T0"
    client.calls.clear()
    for ok in [False, False, False]:
        _step(w, client, clock, ok)
    w._try_connect()                              # reconnect cùng cổng
    full = [c for c in client.calls if c == ("FC03", h.CONFIG_START, h.CONFIG_COUNT)]
    probe = [c for c in client.calls if c == ("FC03", h.CONFIG_START, 1)]
    assert full == [] and len(probe) == 1
    assert len(ev["info"]) == 1 and ev["config"] == [""]


def test_kwh_not_read(rig):
    w, client, clock, ev, handler = rig
    data = w._read_all()
    assert not any(k.startswith("kWh") for k in data)
    assert all(c[1] != 16384 for c in client.calls)          # không gửi lệnh đọc 16384


# ── Hệ số P ──────────────────────────────────────────────────────────────────
def test_power_ratio_values():
    assert h.power_ratio(230, 15.7, 1.0, 3.611) == pytest.approx(1.0, abs=0.01)
    k = h.power_ratio(230, 15.7, 1.0, 0.361)
    assert k == pytest.approx(0.1, abs=0.01) and h.classify_k(k) == "error"
    assert h.classify_k(h.power_ratio(230, 15.7, 1.0, 36.11)) == "error"         # ≈ 10
    assert h.classify_k(h.power_ratio(230, 15.7, 1.0, 1.8)) == "warn"             # ≈ 0.5
    assert h.power_ratio(230, 0.5, 1.0, 0.1) is None                              # I ≤ 1 A
    assert h.power_ratio(230, 15.7, 0.05, 0.1) is None                            # |PF| < 0.1
    assert h.power_ratio(None, 15.7, 1.0, 3.6) is None
    assert h.power_ratio_total([230] * 3, [15.7] * 3, 1.0, 3 * 3.611) == pytest.approx(1.0, abs=0.01)


def _air_data(p_a):
    return {"V_A_AIR_HEATER": 230.0, "I_A_AIR_HEATER": 15.7, "PF_A_AIR_HEATER": 1.0, "P_A_AIR_HEATER": p_a}


def _air_worker():
    w = h.HYFWSerialRead(name_module="AIR_HEATER")
    logger = logging.getLogger(f"test_k_{id(w)}")
    logger.propagate = False
    handler = ListHandler()
    logger.addHandler(handler)
    w.logger = logger
    cfg = []
    w.config_warning.connect(cfg.append)
    return w, handler, cfg


def test_k_nine_off_then_normal_no_log():
    w, handler, cfg = _air_worker()
    for _ in range(9):
        w._check_power_ratio(_air_data(0.361))
    w._check_power_ratio(_air_data(3.611))
    for _ in range(9):
        w._check_power_ratio(_air_data(0.361))
    assert handler.records == [] and cfg == []


def test_k_ten_consecutive_logs_error_once():
    w, handler, cfg = _air_worker()
    for _ in range(25):
        w._check_power_ratio(_air_data(0.361))
    errs = [r for r in handler.records if r.levelno == logging.ERROR]
    assert len(errs) == 1 and "nghi sai hệ số chia P pha A" in errs[0].getMessage()
    assert len(cfg) == 1 and "pha A" in cfg[0]                # alarm "Config AIR_HEATER"


def test_k_warning_level_logs_once_no_alarm():
    w, handler, cfg = _air_worker()
    for _ in range(15):
        w._check_power_ratio(_air_data(1.8))
    warns = [r for r in handler.records if r.levelno == logging.WARNING]
    assert len(warns) == 1 and cfg == []
