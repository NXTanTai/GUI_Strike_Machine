"""Giao tiếp RS485 (HYFW): thread, tốc độ, trạng thái cổng.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import time
from collections import deque
from PySide6.QtCore import QObject, QThread, Slot
from strike_machine.rs485.hyfw_reader import HYFWSerialRead
from strike_machine.ui.constants import ALARM_WARNING

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


# Excel thiếu dòng CT_/COM_ -> 1 đồng hồ, tự dò cổng CH340, không kiểm tra CT (như cách cũ)
_SERIAL_METERS_FALLBACK = {"HEATER_T0": {"ct": None, "port": None}}

# Địa chỉ Modbus (device_id) cài trên mặt từng đồng hồ; tên không có trong bảng -> 1
SERIAL_DEVICE_ID = {"HEATER_T0": 1, "AIR_HEATER": 101}


class _SerialRelay(QObject):
    """
    Nhận signal của 1 worker (thread riêng) rồi gọi handler của cửa sổ kèm tên đồng hồ.
    Relay sống ở main thread nên slot @Slot được Qt queue về main thread.
    (Nối thẳng lambda n=name vào signal thì lambda chạy luôn trong worker thread -> sửa UI sai thread,
    đã kiểm tra trên PySide6 6.11.)
    """
    def __init__(self, win: "StrikeMachine", name: str):
        super().__init__(win)
        self._win = win
        self._name = name

    @Slot(dict)
    def data(self, data: dict):
        self._win._data_port_com(self._name, data)

    @Slot(str)
    def error(self, msg: str):
        self._win._on_serial_error(self._name, msg)

    @Slot(bool)
    def connected(self, ok: bool):
        self._win._on_serial_connected(self._name, ok)

    @Slot()
    def disconnected(self):
        self._win._on_serial_disconnected(self._name)

    @Slot(str)
    def port_name(self, port: str):
        self._win._serial_port_check(self._name, port)


class SerialCommMixin:
    def _setup_serial_threads(self: "StrikeMachine"):
        meters = (self.db_dict or {}).get("SERIAL_METERS") or _SERIAL_METERS_FALLBACK
        if self.logger:
            self.logger.info("[INIT]: Serial meters: %s", meters)

        # 1 QThread + 1 HYFWSerialRead cho mỗi đồng hồ
        for name, cfg in meters.items():
            thread = QThread()
            worker = HYFWSerialRead(
                name_module=name,
                port=cfg.get("port"),            # None -> tự dò CH340 (bỏ qua cổng worker khác đang giữ)
                port_keyword="CH340",
                device_id=SERIAL_DEVICE_ID.get(name, 1),
                poll_ms=200,
                retry_ms=3000,
                scan_ms=1000,
                connect_timeout=5.0,
                ct_rated=cfg.get("ct"),
                logger_parent=self.stk_mch_folder
            )
            worker.moveToThread(thread)

            self.serial_data[name] = {}
            self.serial_connection[name] = False
            self.serial_ports[name] = "None"

            relay = _SerialRelay(self, name)
            thread.started.connect(worker.run)
            worker.data_ser.connect(relay.data)
            worker.finished.connect(thread.quit)

            worker.error.connect(relay.error)
            worker.config_warning.connect(relay.error)
            worker.disconnected.connect(relay.disconnected)
            worker.connected.connect(relay.connected)
            worker.port_name.connect(relay.port_name)

            self.serial_relays[name] = relay
            self.serial_workers[name] = worker
            self.serial_threads[name] = thread
            thread.start()

    def _data_port_com(self: "StrikeMachine", name: str, data: dict):
        self._serial_rate_tick(name)
        with self._data_lock:
            self.serial_data.setdefault(name, {}).update(data)
            snapshot = dict(self.serial_data[name])
        # Cập nhật màn hình ngay khi có dữ liệu serial (không chờ timer)
        self._data_serial(name, snapshot)

    def _flat_serial_data(self: "StrikeMachine") -> dict:
        """Gộp dữ liệu các đồng hồ thành dict phẳng (key đã có hậu tố tên đồng hồ).
        KHÔNG lấy _data_lock — người gọi tự giữ lock nếu cần."""
        flat = {}
        for d in self.serial_data.values():
            flat.update(d)
        return flat

    # ── Đo tốc độ cập nhật serial (riêng từng đồng hồ) ─────────────────────────
    _SERIAL_RATE_WINDOW = 50       # số lần nhận gần nhất dùng để tính

    def _serial_rate_tick(self: "StrikeMachine", name: str):
        """Gọi mỗi lần nhận 1 gói dữ liệu serial: lưu khoảng cách giữa 2 lần nhận."""
        now = time.perf_counter()
        if not hasattr(self, "_serial_rate_dt"):
            self._serial_rate_dt = {}
            self._serial_rate_last = {}
        dts = self._serial_rate_dt.setdefault(name, deque(maxlen=self._SERIAL_RATE_WINDOW))
        last = self._serial_rate_last.get(name)
        if last is not None:
            dt = now - last
            if dt < 5.0:                          # bỏ khoảng mất kết nối / reconnect
                dts.append(dt)
        self._serial_rate_last[name] = now

    def serial_update_rate(self: "StrikeMachine", name: str = "HEATER_T0") -> dict | None:
        """Tốc độ cập nhật serial thực tế của đồng hồ `name` (theo lúc dữ liệu tới app).
        Trả về {avg_ms, hz, min_ms, max_ms, last_ms, samples} hoặc None nếu chưa đủ dữ liệu."""
        dts = list(getattr(self, "_serial_rate_dt", {}).get(name, ()))
        if not dts:
            return None
        avg = sum(dts) / len(dts)
        return {
            "avg_ms":  avg * 1000,
            "hz":      1.0 / avg if avg > 0 else 0.0,
            "min_ms":  min(dts) * 1000,
            "max_ms":  max(dts) * 1000,
            "last_ms": dts[-1] * 1000,
            "samples": len(dts),
        }

    def _on_serial_error(self: "StrikeMachine", name: str, message: str):
        self.logger.warning("Serial %s error: %s", name, message)
        self._raise_alarm(f"Serial {name}", ALARM_WARNING, message)

    def _on_serial_connected(self: "StrikeMachine", name: str, ok: bool):
        self.serial_connection[name] = ok
        # True khi tất cả đồng hồ đều đang kết nối
        self.serial_read_connection = all(self.serial_connection.values())
        source = f"Serial {name}"
        if ok:
            self._clear_alarm(source)
        elif source not in self._alarm_active_rows:
            # Giữ nguyên nội dung lỗi chi tiết từ _on_serial_error nếu đã có
            self._raise_alarm(source, ALARM_WARNING, f"{name}: Port COM lost connection")

    def _on_serial_disconnected(self: "StrikeMachine", name: str):
        self.logger.warning("Serial %s disconnected", name)
        self._raise_alarm(f"Serial {name}", ALARM_WARNING, f"{name}: Port COM lost connection")

    def _serial_port_check(self: "StrikeMachine", name: str, is_name: str):
        self.serial_ports[name] = is_name
        text = " / ".join(self.serial_ports.values())      # VD "COM5 / COM6"
        if self.ui.port_display.text() != text:
            self.ui.port_display.setText(text)
