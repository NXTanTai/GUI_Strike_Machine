"""Giao tiếp RS485 (HYFW): thread, tốc độ, trạng thái cổng.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import time
from PySide6.QtCore import QThread
from strike_machine.rs485.hyfw_reader import HYFWSerialRead
from strike_machine.ui.constants import ALARM_WARNING

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class SerialCommMixin:
    def _setup_serial_threads(self: "StrikeMachine"):
        self.serial_data_thread = QThread()
        self.serial_data_worker = HYFWSerialRead(
            name_module="HEATER_0",
            port_keyword="CH340",
            device_id=1,
            poll_ms=200,
            retry_ms=3000,
            scan_ms=1000,
            connect_timeout=5.0,
            logger_parent=self.stk_mch_folder
        )
        self.serial_data_worker.moveToThread(self.serial_data_thread)

        self.serial_data_thread.started.connect(self.serial_data_worker.run)
        self.serial_data_worker.data_ser.connect(self._data_port_com)
        self.serial_data_worker.finished.connect(self.serial_data_thread.quit)

        self.serial_data_worker.error.connect(self._on_serial_error)
        self.serial_data_worker.disconnected.connect(self._on_serial_disconnected)
        self.serial_data_worker.connected.connect(self._on_serial_connected)
        self.serial_data_worker.port_name.connect(self._serial_port_check)

        self.serial_data_thread.start()

    def _data_port_com(self: "StrikeMachine", data: dict):
        self._serial_rate_tick()
        with self._data_lock:
            self.serial_data.update(data)
            snapshot = dict(self.serial_data)
        # Cập nhật màn hình ngay khi có dữ liệu serial (không chờ timer)
        self._data_serial(snapshot)

    # ── Đo tốc độ cập nhật serial ─────────────────────────────────────────────
    _SERIAL_RATE_WINDOW = 50       # số lần nhận gần nhất dùng để tính

    def _serial_rate_tick(self: "StrikeMachine"):
        """Gọi mỗi lần nhận 1 gói dữ liệu serial: lưu khoảng cách giữa 2 lần nhận."""
        now = time.perf_counter()
        if not hasattr(self, "_serial_rate_dt"):
            from collections import deque
            self._serial_rate_dt = deque(maxlen=self._SERIAL_RATE_WINDOW)
            self._serial_rate_last = None
        if self._serial_rate_last is not None:
            dt = now - self._serial_rate_last
            if dt < 5.0:                          # bỏ khoảng mất kết nối / reconnect
                self._serial_rate_dt.append(dt)
        self._serial_rate_last = now

    def serial_update_rate(self: "StrikeMachine") -> dict | None:
        """Tốc độ cập nhật serial thực tế (theo lúc dữ liệu tới app).
        Trả về {avg_ms, hz, min_ms, max_ms, last_ms, samples} hoặc None nếu chưa đủ dữ liệu."""
        dts = list(getattr(self, "_serial_rate_dt", ()))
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

    def _on_serial_error(self: "StrikeMachine", message: str):
        self.logger.warning("Serial error: %s", message)
        self._raise_alarm("Serial", ALARM_WARNING, message)

    def _on_serial_connected(self: "StrikeMachine", ok: bool):
        if self.serial_read_connection != ok:
            self.serial_read_connection = ok
        if ok:
            self._clear_alarm("Serial")
        elif "Serial" not in self._alarm_active_rows:
            # Giữ nguyên nội dung lỗi chi tiết từ _on_serial_error nếu đã có
            self._raise_alarm("Serial", ALARM_WARNING, "Port COM lost connection")

    def _on_serial_disconnected(self: "StrikeMachine"):
        self.logger.warning("Serial disconnected")
        self._raise_alarm("Serial", ALARM_WARNING, "Port COM lost connection")

    def _serial_port_check(self: "StrikeMachine", is_name: str):
        if self.ui.port_display.text() != is_name:
            self.ui.port_display.setText(is_name)
