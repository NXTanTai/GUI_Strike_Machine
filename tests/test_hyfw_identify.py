"""Test nhận diện đồng hồ HYFW theo nội dung + tự ghi CT (strike_machine/rs485/hyfw_identify.py)
và lớp kiểm tra số đo của worker. Client Modbus giả + đồng hồ giả, không mở cổng thật."""
import logging
import re
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QTimer
from pymodbus.exceptions import ModbusIOException

from strike_machine.rs485 import hyfw_identify as hi
from strike_machine.rs485 import hyfw_reader as h

_app = QCoreApplication.instance() or QCoreApplication([])
ROOT = Path(__file__).resolve().parents[1]


class R:
    def __init__(self, regs=None, code=None):
        self.registers, self.exception_code = regs, code

    def isError(self):
        return self.exception_code is not None


def ascii_regs(text: str, n: int = 3) -> list:
    b = text.encode().ljust(2 * n, b"\0")
    return [(b[i] << 8) | b[i + 1] for i in range(0, 2 * n, 2)]


class FakeMeter:
    """Đồng hồ giả: gen 2 (ASCII 4148, có 5376+) hoặc gen 1 (ASCII 4156, 5376 Illegal Address)."""

    def __init__(self, gen, dev_id, ct_code, wiring=0, addr_reg=None, ascii_4148=None,
                 write_mode="ok"):
        self.gen, self.dev_id = gen, dev_id
        self.input = {a: 1000 + a % 97 for a in range(4096, 4170)}      # số đo bất kỳ
        if gen == 2:
            self._put(self.input, 4148, ascii_regs("2.0.0") + ascii_regs("4.2.1"))
        else:
            self._put(self.input, 4156, ascii_regs("1.0.0") + ascii_regs("4.0.0"))
        if ascii_4148:                                                  # số đo tình cờ giống ASCII
            self._put(self.input, 4148, ascii_regs(ascii_4148[0]) + ascii_regs(ascii_4148[1]))
        self.holding = {a: 0 for a in range(8193, 8201)}
        self.holding.update({8193: dev_id if addr_reg is None else addr_reg, 8194: 3, 8196: wiring, 8197: 1})
        layout = h.FW_LAYOUT[gen]
        self.holding[layout["ct_ratio"]] = 1
        self.holding[layout["ct_sel"]] = ct_code
        self.write_mode = write_mode            # ok | ignore (đọc lại không đổi) | reject (trả lỗi)

    @staticmethod
    def _put(store, start, regs):
        for i, v in enumerate(regs):
            store[start + i] = v


class FakeClient:
    def __init__(self, *meters, fail_config_reads=0):
        self.meters = {m.dev_id: m for m in meters}
        self.writes, self.calls = [], []
        self.fail_config_reads = fail_config_reads
        self.closed = False

    def _meter(self, device_id):
        m = self.meters.get(device_id)
        if m is None:
            raise ModbusIOException("No response")
        return m

    def read_input_registers(self, address, count, device_id):
        self.calls.append(("FC04", address, count, device_id))
        m = self._meter(device_id)
        if address >= h.PRIMARY_START and m.gen == 1:
            return R(code=2)
        return R([m.input.get(a, 0) for a in range(address, address + count)])

    def read_holding_registers(self, address, count, device_id):
        self.calls.append(("FC03", address, count, device_id))
        m = self._meter(device_id)
        if address == h.CONFIG_START and count == h.CONFIG_COUNT and self.fail_config_reads:
            self.fail_config_reads -= 1
            raise ModbusIOException("No response")
        return R([m.holding.get(a, 0) for a in range(address, address + count)])

    def write_register(self, address, value, device_id):
        self.writes.append((address, value, device_id))
        m = self._meter(device_id)
        if m.write_mode == "reject":
            return R(code=4)
        if m.write_mode == "ok":
            m.holding[address] = value
        return R([value])

    def close(self):
        self.closed = True


T0 = lambda **k: FakeMeter(2, 1, k.pop("ct", 5), **k)          # HEATER_T0: v2, id 1, CT 400 A
AIR = lambda **k: FakeMeter(1, 101, k.pop("ct", 2), **k)       # AIR_HEATER: v1, id 101, CT 150 A

EXCEL = {"HEATER_T0": {"ct": 400, "port": "COM6"}, "AIR_HEATER": {"ct": 150, "port": "COM8"}}
LOG = logging.getLogger("test_hyfw_identify")


# ── probe_port ──
def test_probe_v2():
    p = hi.probe_port(FakeClient(T0()), 1)
    assert (p["fw_gen"], p["fw_str"], p["primary"]) == (2, "2.0.0/4.2.1", True)
    assert (p["modbus_id"], p["wiring"], p["ct_ratio"], p["ct_sel"], p["ct_A"]) == (1, 0, 1, 5, 400)


def test_probe_v1():
    p = hi.probe_port(FakeClient(AIR()), 101)
    assert (p["fw_gen"], p["fw_str"], p["primary"]) == (1, "1.0.0/4.0.0", False)
    assert (p["modbus_id"], p["ct_ratio"], p["ct_sel"], p["ct_A"]) == (101, 1, 2, 150)     # CT ở 8199/8200


def test_probe_v1_fake_ascii_rejected_by_primary():
    p = hi.probe_port(FakeClient(AIR(ascii_4148=("2.0.0", "4.2.1"))), 101)
    assert p["fw_ascii_gen"] == 2 and p["primary"] is False
    assert p["fw_gen"] is None and p["ct_sel"] is None


def test_probe_no_response():
    assert hi.probe_port(FakeClient(T0()), 101) is None
    assert hi.probe_ids(FakeClient(AIR()), [1, 101])["device_id"] == 101


# ── identify ──
def probes_of(**clients):
    return {port: hi.probe_ids(c, [1, 101]) for port, c in clients.items()}


def run_identify(probes, excel=EXCEL):
    profiles = hi.build_profiles(excel)
    return hi.identify(probes, profiles, {n: p["port"] for n, p in profiles.items()})


def test_identify_same_as_excel():
    assign, warns, certain = run_identify(probes_of(COM6=FakeClient(T0()), COM8=FakeClient(AIR())))
    assert assign == {"HEATER_T0": "COM6", "AIR_HEATER": "COM8"}
    assert warns == [] and certain == {"HEATER_T0", "AIR_HEATER"}


def test_identify_swapped_ports_id_1_101():
    assign, warns, certain = run_identify(probes_of(COM6=FakeClient(AIR()), COM8=FakeClient(T0())))
    assert assign == {"HEATER_T0": "COM8", "AIR_HEATER": "COM6"}
    assert certain == {"HEATER_T0", "AIR_HEATER"}
    assert sorted(warns) == ["AIR_HEATER tìm thấy ở COM6 (Excel ghi COM8)",
                             "HEATER_T0 tìm thấy ở COM8 (Excel ghi COM6)"]


def two_v1_profiles(ct_a, ct_b):
    return {"A": {"fw_gen": 1, "id": 1, "ct": ct_a, "port": "COM1"},
            "B": {"fw_gen": 1, "id": 1, "ct": ct_b, "port": "COM2"}}


def test_identify_two_v1_arbitrated_by_ct():
    probes = probes_of(COM1=FakeClient(FakeMeter(1, 1, 1)), COM2=FakeClient(FakeMeter(1, 1, 2)))   # 80 A / 150 A
    assign, warns, certain = hi.identify(probes, two_v1_profiles(150, 80), {"A": "COM1", "B": "COM2"})
    assert assign == {"A": "COM2", "B": "COM1"}
    assert certain == set()                                   # nhờ phân xử CT -> không chắc chắn
    assert all("tìm thấy ở" in w for w in warns)


def test_identify_two_v1_same_ct_not_assigned():
    probes = probes_of(COM1=FakeClient(FakeMeter(1, 1, 2)), COM2=FakeClient(FakeMeter(1, 1, 2)))
    assign, warns, certain = hi.identify(probes, two_v1_profiles(150, 150), {"A": "COM1", "B": "COM2"})
    assert assign == {} and certain == set()
    assert "Không phân biệt được A: COM1, COM2" in warns and "Không phân biệt được B: COM1, COM2" in warns


def test_identify_missing_meter():
    assign, warns, _ = run_identify(probes_of(COM6=FakeClient(T0()), COM8=FakeClient()))
    assert assign == {"HEATER_T0": "COM6"}
    assert warns == ["Không tìm thấy AIR_HEATER"]


def test_identify_excel_id_overrides_profile():
    excel = {"HEATER_T0": {"ct": 400, "port": "COM6", "id": 5}, "AIR_HEATER": EXCEL["AIR_HEATER"]}
    profiles = hi.build_profiles(excel)
    assert profiles["HEATER_T0"]["id"] == 5 and profiles["AIR_HEATER"]["id"] == 101
    # Đồng hồ v2 ở địa chỉ 1 không còn khớp; ở địa chỉ 5 thì khớp
    p1 = {"COM6": hi.probe_ids(FakeClient(T0()), [5, 101]), "COM8": hi.probe_ids(FakeClient(AIR()), [5, 101])}
    assert p1["COM6"] is None
    p5 = {"COM6": hi.probe_ids(FakeClient(FakeMeter(2, 5, 5)), [5, 101]), "COM8": p1["COM8"]}
    assign, warns, certain = hi.identify(p5, profiles, {"HEATER_T0": "COM6", "AIR_HEATER": "COM8"})
    assert assign == {"HEATER_T0": "COM6", "AIR_HEATER": "COM8"} and warns == []


# ── ghi CT ──
def run_all(clients: dict, mode="true", excel=EXCEL, no_write=()):
    return hi.run_identification(list(clients), hi.build_profiles(excel), mode, clients.get,
                                 no_write, LOG, sleep=lambda s: None)


def test_ct_wrong_written_to_correct_cell_per_fw_gen():
    t0c, airc = FakeClient(T0(ct=3)), FakeClient(AIR(ct=1))         # 200 A / 80 A -> phải 400 / 150
    res = run_all({"COM6": t0c, "COM8": airc})
    assert t0c.writes == [(8199, 5, 1)] and airc.writes == [(8200, 2, 101)]
    assert t0c.meters[1].holding[8199] == 5 and airc.meters[101].holding[8200] == 2
    for name in ("HEATER_T0", "AIR_HEATER"):
        m = res["meters"][name]
        assert m["ct_result"]["ok"] is True and m["notes"] == []
    assert t0c.closed and airc.closed


def test_ct_readback_mismatch_no_second_write():
    t0c = FakeClient(T0(ct=3, write_mode="ignore"))
    res = run_all({"COM6": t0c, "COM8": FakeClient(AIR())})
    m = res["meters"]["HEATER_T0"]
    assert t0c.writes == [(8199, 5, 1)] and m["ct_result"]["ok"] is False
    assert "ghi CT thất bại" in m["notes"][0]
    # lần dò sau (cùng kết nối): không ghi lần 2
    res2 = run_all({"COM6": t0c, "COM8": FakeClient(AIR())}, no_write={"HEATER_T0"})
    assert t0c.writes == [(8199, 5, 1)]
    assert "không ghi lại lần 2" in res2["meters"]["HEATER_T0"]["notes"][0]


def test_ct_write_rejected():
    t0c = FakeClient(T0(ct=3, write_mode="reject"))
    res = run_all({"COM6": t0c, "COM8": FakeClient(AIR())})
    assert res["meters"]["HEATER_T0"]["ct_result"]["ok"] is False
    assert len(t0c.writes) == 1


def test_ct_target_out_of_range_not_written():
    airc = FakeClient(AIR(ct=40))
    res = run_all({"COM6": FakeClient(T0()), "COM8": airc})
    assert airc.writes == []
    assert "ngoài 0..12" in res["meters"]["AIR_HEATER"]["notes"][0]


def test_ct_not_written_when_arbitrated():
    excel = {"A": {"ct": 150, "port": "COM1"}, "B": {"ct": 80, "port": "COM2"}}
    plan = hi.plan_ct_fix("A", 150, 1, 1, [[1, 3, 0, 0, 1, 0, 1, 1]] * 3, certain=False, ambiguous=False)
    assert plan["action"] == "refuse" and "phân xử" in plan["reason"]
    # chạy đủ luồng: 2 đồng hồ v1 cùng id 1 -> gán nhờ CT -> không lệnh ghi nào
    c1, c2 = FakeClient(FakeMeter(1, 1, 2)), FakeClient(FakeMeter(1, 1, 1))
    profiles = {"A": {"fw_gen": 1, "id": 1, **excel["A"]}, "B": {"fw_gen": 1, "id": 1, **excel["B"]}}
    res = hi.run_identification(["COM1", "COM2"], profiles, "true", {"COM1": c1, "COM2": c2}.get, (), LOG,
                                sleep=lambda s: None)
    assert res["meters"]["A"]["port"] == "COM1" and not res["meters"]["A"]["certain"]
    assert c1.writes == [] and c2.writes == []


def test_ct_not_written_when_round_ambiguous():
    plan = hi.plan_ct_fix("A", 400, 2, 1, [[1, 3, 0, 0, 1, 1, 3, 0]] * 3, certain=True, ambiguous=True)
    assert plan["action"] == "refuse" and "không phân biệt được" in plan["reason"]


def test_ct_dryrun_sends_no_write(caplog):
    t0c, airc = FakeClient(T0(ct=3)), FakeClient(AIR(ct=1))
    with caplog.at_level(logging.WARNING, logger=LOG.name):
        res = run_all({"COM6": t0c, "COM8": airc}, mode="dryrun")
    assert t0c.writes == [] and airc.writes == []
    assert any("SẼ ghi CT HEATER_T0" in r.getMessage() and "ô 8199" in r.getMessage() for r in caplog.records)
    assert any("SẼ ghi CT AIR_HEATER" in r.getMessage() and "ô 8200" in r.getMessage() for r in caplog.records)
    assert "dryrun" in res["meters"]["HEATER_T0"]["notes"][0]


def test_ct_false_mode_only_warns():
    t0c = FakeClient(T0(ct=3))
    res = run_all({"COM6": t0c, "COM8": FakeClient(AIR())}, mode="false")
    assert t0c.writes == [] and "hyfw_ct_autofix=false" in res["meters"]["HEATER_T0"]["notes"][0]


@pytest.mark.parametrize("ct_excel,reason", [(5, "cài CT ratio bằng tay"), (120, "CT 120 A không có trong bảng")])
def test_ct_excel_5_or_120_not_written(ct_excel, reason):
    t0c = FakeClient(T0(ct=3))
    excel = {"HEATER_T0": {"ct": ct_excel, "port": "COM6"}}
    res = run_all({"COM6": t0c}, excel=excel)
    assert t0c.writes == []
    assert reason in res["meters"]["HEATER_T0"]["notes"][0]


def test_ct_not_written_when_8193_differs_from_device_id():
    t0c = FakeClient(T0(ct=3, addr_reg=7))          # trả lời ở id 1 nhưng ô 8193 = 7
    res = run_all({"COM6": t0c, "COM8": FakeClient(AIR())})
    assert t0c.writes == []
    assert "ô 8193 = 7 khác địa chỉ đang hỏi (1)" in res["meters"]["HEATER_T0"]["notes"][0]


def test_ct_not_written_when_unstable():
    t0c = FakeClient(T0(ct=3), fail_config_reads=0)
    clients = {"COM6": t0c, "COM8": FakeClient(AIR())}
    # probe đọc cấu hình 1 lần; cho 1 trong 3 lần đọc sau lỗi
    orig = t0c.read_holding_registers
    n = {"i": 0}

    def flaky(address, count, device_id):
        n["i"] += 1
        if n["i"] == 3:
            raise ModbusIOException("No response")
        return orig(address, count, device_id)
    t0c.read_holding_registers = flaky
    res = run_all(clients)
    assert t0c.writes == [] and "chưa ổn định" in res["meters"]["HEATER_T0"]["notes"][0]


def test_wiring_v2_must_be_0_or_1_v1_only_logged():
    p2 = hi.plan_ct_fix("T0", 400, 2, 1, [[1, 3, 0, 7, 1, 1, 3, 0]] * 3, True, False)
    assert p2["action"] == "refuse" and "đấu dây" in p2["reason"]
    p1 = hi.plan_ct_fix("AIR", 150, 1, 101, [[101, 3, 0, 7, 1, 0, 1, 1]] * 3, True, False)
    assert p1["action"] == "write" and (p1["addr"], p1["new_code"]) == (8200, 2)


def test_ct_correct_nothing_to_do():
    t0c, airc = FakeClient(T0()), FakeClient(AIR())
    res = run_all({"COM6": t0c, "COM8": airc})
    assert t0c.writes == airc.writes == []
    assert all(m["notes"] == [] for m in res["meters"].values())


def test_only_one_write_command_in_code():
    """Lệnh ghi DUY NHẤT xuống đồng hồ: write_register trong hyfw_identify.apply_ct_fix."""
    pat = re.compile(r"\.write_(register|registers|coil|coils)\(")
    hits = []
    for folder in ("strike_machine", "scripts"):
        for f in (ROOT / folder).rglob("*.py"):
            for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if pat.search(line) and not line.lstrip().startswith("#"):
                    hits.append((f.relative_to(ROOT).as_posix(), i))
    assert [p for p, _ in hits] == ["strike_machine/rs485/hyfw_identify.py"], hits


# ── lớp kiểm tra số đo (worker) ──
def good(name="HEATER_T0"):
    return {f"V_A_{name}": 230.0, f"V_B_{name}": 231.0, f"V_C_{name}": 2.0,
            f"Hz_{name}": 50.0, f"PF_total_{name}": 0.99}


def bad(name="HEATER_T0"):
    return {**good(name), f"V_A_{name}": 23.0, f"Hz_{name}": 499.0}


def test_sanity_problem_rules():
    assert h.sanity_problem(good(), "HEATER_T0") is None
    assert h.sanity_problem({"V_A_X": 0.0, "Hz_X": 0.0, "PF_A_X": 0.0}, "X") is None      # mất áp: Hz 0 hợp lệ
    assert "V_A=23.0" in h.sanity_problem(bad(), "HEATER_T0")
    assert "PF_B=1.500" in h.sanity_problem({"PF_B_X": 1.5}, "X")


@pytest.fixture
def worker():
    w = h.HYFWSerialRead(name_module="HEATER_T0", device_id=1, ct_rated=400, fw_gen=2)
    w._running = True
    w._poll_timer, w._retry_timer = QTimer(), QTimer()

    class C:
        connected = True

        def close(self):
            pass
    w._client, w._active_port = C(), "COM6"
    feed = []
    w._read_all = lambda: feed.pop(0)
    ev = {"error": [], "connected": [], "reid": [], "data": 0}
    w.error.connect(ev["error"].append)
    w.connected.connect(ev["connected"].append)
    w.reidentify.connect(ev["reid"].append)
    w.data_ser.connect(lambda d: ev.__setitem__("data", ev["data"] + 1))
    return w, feed, ev


def test_sanity_9_bad_then_good_no_report(worker):
    w, feed, ev = worker
    feed += [bad()] * 9 + [good()] + [bad()] * 9
    for _ in range(19):
        w._poll()
    assert ev["error"] == [] and ev["reid"] == [] and False not in ev["connected"]
    assert ev["data"] == 19


def test_sanity_10_bad_reports_and_requests_reidentify(worker):
    w, feed, ev = worker
    feed += [bad()] * 10
    for _ in range(10):
        w._poll()
    assert len(ev["reid"]) == 1 and "nghi đọc nhầm đồng hồ" in ev["reid"][0]
    assert len(ev["error"]) == 1 and ev["connected"][-1] is False
    assert w._client is None and not w._retry_timer.isActive()     # không tự thử lại cổng này
    assert ev["data"] == 9


def test_worker_tables_follow_fw_gen():
    w1 = h.HYFWSerialRead(name_module="HEATER_T0", fw_gen=1)        # tên T0 nhưng đồng hồ v1 -> bảng 4096+
    assert (w1._block_start, w1._registers) == (4096, h.FW_REGISTERS[1])
    w2 = h.HYFWSerialRead(name_module="AIR_HEATER", fw_gen=2)
    assert (w2._block_start, w2._registers) == (h.PRIMARY_START, h.FW_REGISTERS[2])
    assert h.HYFWSerialRead(name_module="AIR_HEATER")._fw_gen == 1   # không truyền -> theo hồ sơ


# ── luồng dò trong cửa sổ: QThread thật, dò giả ──
def test_identify_flow_keeps_thread_alive_until_finished(monkeypatch):
    """Hồi quy: bỏ tham chiếu QThread dò lúc thread còn chạy -> app chết (0xC0000409) ngay sau lần dò."""
    import time as _time
    from PySide6.QtCore import QObject
    from strike_machine.ui.mixins import serial_comm as sc

    fake_result = {"meters": {
        "HEATER_T0": {"port": "COM8", "certain": True, "notes": [], "ct_plan": None, "ct_result": None,
                      "probe": {"device_id": 1, "fw_gen": 2, "fw_str": "2.0.0/4.2.1", "modbus_id": 1}},
        "AIR_HEATER": {"port": "COM6", "certain": True, "notes": [], "ct_plan": None, "ct_result": None,
                       "probe": {"device_id": 101, "fw_gen": 1, "fw_str": "1.0.0/4.0.0", "modbus_id": 101}},
    }, "warnings": [], "probes": {}}
    monkeypatch.setattr(hi, "run_identification", lambda *a, **k: dict(fake_result))
    monkeypatch.setattr(sc, "candidate_ports", lambda *a, **k: ["COM6", "COM8"])

    class Host(QObject, sc.SerialCommMixin):
        pass

    w = Host()
    w.logger = LOG
    w.serial_workers, w.serial_threads, w.serial_relays = {}, {}, {}
    w.serial_connection = {"HEATER_T0": False, "AIR_HEATER": False}
    w.serial_ports = {"HEATER_T0": "None", "AIR_HEATER": "None"}
    w._serial_profiles = hi.build_profiles(EXCEL)
    w._serial_meters_cfg = EXCEL
    w._serial_suspect, w._serial_ct_failed, w._serial_retired = set(), {}, []
    w._serial_cfg_notes, w._serial_cfg_worker, w._serial_lost_since = {}, {}, {}
    w._identify_thread = w._identifier = w._identify_pending = None
    w._identify_old = []
    w._serial_last_identify = 0.0
    w._ct_autofix_mode = "dryrun"
    started, alarms = [], []
    w._start_serial_worker = lambda name, port, fw, dev: started.append((name, port, fw, dev))
    w._ai_log = lambda *a: None
    w._refresh_serial_config_alarm = lambda name: alarms.append(name)

    w._serial_identify("test")
    deadline = _time.monotonic() + 5
    while (not started or w._identify_old) and _time.monotonic() < deadline:
        _app.processEvents()
        _time.sleep(0.01)
    assert sorted(started) == [("AIR_HEATER", "COM6", 1, 101), ("HEATER_T0", "COM8", 2, 1)]
    assert w._identify_thread is None and w._identify_old == []      # thread đã dừng hẳn rồi mới bỏ tham chiếu
