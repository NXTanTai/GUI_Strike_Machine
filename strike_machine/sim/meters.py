"""Hai đồng hồ HYFW giả lập trong app, CHỈ dùng khi có plcsim.txt (config.PLC_SIM).

Dòng điện lấy từ DB_MoPhong (DB100) của khối FB_MayAo trong PLCSIM, đưa thẳng vào chỗ nhận số đồng hồ.
Không cần cổng COM. Số đo đi qua đúng bảng thanh ghi và hàm giải mã của hyfw_reader.
"""
import math
import struct
import threading
import time

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from strike_machine.rs485.hyfw_reader import (
    FW_BLOCK, FW_REGISTERS, METER_PROFILES, decode_block, DEFAULT_FW_GEN,
)

SIM_DB = 100                # số DB của DB_MoPhong
SIM_BYTES = 90
SOURCE_S = 0.05             # s, chu kỳ đọc dòng điện
RETRY_S = 2.0               # s, chờ trước khi nối lại PLC
HEARTBEAT_S = 3.0           # s, NhipTim đứng quá lâu -> khối không chạy
FILTER_S = 0.145            # s, bộ lọc trên I² và P như đồng hồ thật
PORT_TEXT = "SIM"


def parse_db(b: bytes) -> dict:
    """90 byte đầu của DB_MoPhong."""
    u, t0a, t0b, t0c, ia, ib = struct.unpack(">6f", b[10:34])
    return {"U": u, "HEATER_T0": (t0a, t0b, t0c), "AIR_HEATER": (ia, ib, 0.0),
            "beat": struct.unpack(">i", b[86:90])[0]}


class SimMeter:
    """Lọc dòng tức thời và tạo thanh ghi FC04 theo đời firmware."""
    def __init__(self, name: str):
        self.name = name
        self.fw_gen = METER_PROFILES.get(name, {}).get("fw_gen", DEFAULT_FW_GEN)
        self._i2, self._p, self._t = [0.0] * 3, [0.0] * 3, None

    def update(self, i, u: float, now: float):
        k = 0.0 if self._t is None else math.exp(-(now - self._t) / FILTER_S)
        self._t = now
        for n in range(3):
            self._i2[n] = i[n] ** 2 + (self._i2[n] - i[n] ** 2) * k
            p = u * i[n] / 1000
            self._p[n] = p + (self._p[n] - p) * k
        self._u = u

    def read(self) -> dict:
        i = [x ** 0.5 if x > 0.01 else 0.0 for x in self._i2]
        p = [x if x > 0.005 else 0.0 for x in self._p]
        s = [self._u * x / 1000 for x in i]
        ps, ss, avg = sum(p), sum(s), sum(i) / 3
        val = {"P_total": ps, "S_total": ss, "PF_total": min(1.0, ps / ss) if ss > 0.001 else 0.0, "Hz": 50.0,
               "I_imbalance": max(abs(x - avg) for x in i) / avg * 100 if avg > 0.05 else 0.0}
        for n, ph in enumerate("ABC"):
            val.update({f"V_{ph}": self._u, f"I_{ph}": i[n], f"P_{ph}": p[n],
                        f"PF_{ph}": min(1.0, p[n] / s[n]) if s[n] > 0.001 else 0.0})
        start, count = FW_BLOCK[self.fw_gen]
        regs = [0] * count
        for key, (addr, dtype, scale) in FW_REGISTERS[self.fw_gen].items():
            v, a = round(val[key] * scale), addr - start
            if dtype.endswith("32"):
                regs[a], regs[a + 1] = (v >> 16) & 0xFFFF, v & 0xFFFF
            else:
                regs[a] = v & 0xFFFF
        return decode_block(regs, start, FW_REGISTERS[self.fw_gen], self.name)


class SimPlcSource:
    """Một kết nối S7 dùng chung cho các đồng hồ; chỉ ĐỌC DB_MoPhong."""
    def __init__(self, ip: str, names, client_factory=None):
        self.ip, self.meters = ip, {n: SimMeter(n) for n in names}
        self._factory = client_factory
        self._lock, self._stop = threading.Lock(), threading.Event()
        self._thread, self._users = None, 0
        self._data, self._error, self._stalled = {}, "", False

    def start(self):
        with self._lock:
            self._users += 1
            if self._thread is None:
                self._stop = threading.Event()
                self._thread = threading.Thread(target=self._run, args=(self._stop,), daemon=True, name="sim-meters")
                self._thread.start()

    def stop(self):
        with self._lock:
            self._users = max(0, self._users - 1)
            if self._users == 0:
                self._stop.set()
                self._thread = None

    def snapshot(self, name: str):
        """(số đo hoặc None, lỗi kết nối, True nếu máy ảo đứng)."""
        with self._lock:
            return self._data.get(name), self._error, self._stalled

    def _run(self, stop):
        factory = self._factory
        if factory is None:
            import snap7
            factory = snap7.client.Client
        client, beat, moved = None, None, time.monotonic()
        while not stop.is_set():
            try:
                if client is None:
                    client = factory()
                    client.connect(self.ip, 0, 1)
                d = parse_db(bytes(client.db_read(SIM_DB, 0, SIM_BYTES)))
                now = time.monotonic()
                if d["beat"] != beat:
                    beat, moved = d["beat"], now
                stalled = now - moved > HEARTBEAT_S
                data = {}
                for n, m in self.meters.items():
                    m.update((0.0,) * 3 if stalled else d.get(n, (0.0,) * 3), d["U"] or 225.0, now)
                    data[n] = m.read()
                with self._lock:
                    self._data, self._error, self._stalled = data, "", stalled
                stop.wait(SOURCE_S)
            except Exception as e:
                with self._lock:
                    self._data, self._error = {}, str(e)[:120] or type(e).__name__
                self._close(client)
                client = None
                stop.wait(RETRY_S)
        self._close(client)

    @staticmethod
    def _close(client):
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                pass


class SimMeterWorker(QObject):
    """Cùng tín hiệu với HYFWSerialRead để cửa sổ chính dùng chung handler."""
    data_ser = Signal(dict)
    error = Signal(str)
    connected = Signal(bool)
    port_name = Signal(str)
    disconnected = Signal()
    finished = Signal()
    config_warning = Signal(str)
    reidentify = Signal(str)
    _stop_read = Signal()

    def __init__(self, name: str, source: SimPlcSource, poll_ms: int = 200):
        super().__init__()
        self._name, self._source, self._poll_ms = name, source, poll_ms
        self._timer, self._ok, self._last_error, self._last_stalled = None, None, None, None
        self._stop_read.connect(self._do_stop)

    @Slot()
    def run(self):
        self._source.start()
        self._timer = QTimer(self)
        self._timer.setInterval(self._poll_ms)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def stop(self):
        self._stop_read.emit()

    @Slot()
    def _do_stop(self):
        if self._timer:
            self._timer.stop()
            self._timer = None
            self._source.stop()
        self.finished.emit()
        # Dừng thẳng QThread: lúc đóng app main thread đang wait(), tín hiệu finished không kịp xử lý
        QThread.currentThread().quit()

    def _poll(self):
        data, err, stalled = self._source.snapshot(self._name)
        if data is None:
            if err and err != self._last_error:
                self._last_error = err
                self.error.emit(f"{self._name} (mô phỏng): không đọc được DB{SIM_DB} trong PLCSIM: {err}")
            if err and self._ok is not False:
                self._ok = False
                self.port_name.emit("None")
                self.connected.emit(False)
            return
        if self._ok is not True:
            self._ok, self._last_error = True, None
            self.port_name.emit(PORT_TEXT)
            self.connected.emit(True)
        if stalled != self._last_stalled:
            self._last_stalled = stalled
            self.config_warning.emit(
                "Máy ảo không chạy: đặt DB_MoPhong.Bat = 1 và gọi FB_MayAo trong OB 100 ms" if stalled else "")
        self.data_ser.emit(data)
