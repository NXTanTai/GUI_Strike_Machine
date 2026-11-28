import os
import sys
import struct
import time
import threading
import logging
import logging.handlers
from datetime import datetime
from typing import Any, Optional

import serial.tools.list_ports as list_ports
from pymodbus.client import ModbusSerialClient
from pymodbus.exceptions import ModbusException
from LogFileHandler import MonthlyRotatingFileHandler

from PySide6.QtCore import QObject, QTimer, Signal, Slot, QThread, Qt

CT_RATIO_DEFAULT = 1.5

REALTIME_REGISTERS = {
    # Điện áp / PF / tần số: không liên quan CT
    "V_A_HEATER_0":         dict(address=4096, count=1, scale=100, signed=False, apply_ct=False),
    "V_B_HEATER_0":         dict(address=4097, count=1, scale=100, signed=False, apply_ct=False),
    "V_C_HEATER_0":         dict(address=4098, count=1, scale=100, signed=False, apply_ct=False),

    # Dòng điện: đọc ở thứ cấp -> nhân CT_RATIO ra sơ cấp
    "I_A_HEATER_0":         dict(address=4105, count=1, scale=100, signed=False, apply_ct=True),
    "I_B_HEATER_0":         dict(address=4106, count=1, scale=100, signed=False, apply_ct=True),
    "I_C_HEATER_0":         dict(address=4107, count=1, scale=100, signed=False, apply_ct=True),

    # "LINE_A_B_HEATER_0":         dict(address=4096, count=1, scale=100, signed=False, apply_ct=False),
    # "LINE_B_C_HEATER_0":         dict(address=4097, count=1, scale=100, signed=False, apply_ct=False),
    # "LINE_C_A_HEATER_0":         dict(address=4098, count=1, scale=100, signed=False, apply_ct=False),
    
    # Công suất: tỉ lệ thuận với dòng nên cũng nhân CT_RATIO
    "total_active_power_kW_HEATER_0":     dict(address=4113, count=1, scale=100, signed=True,  apply_ct=True),
    "total_reactive_power_kvar_HEATER_0": dict(address=4117, count=1, scale=100, signed=True,  apply_ct=True),
    "total_apparent_power_kVA_HEATER_0":  dict(address=4121, count=1, scale=100, signed=False, apply_ct=True),

    "power_factor_HEATER_0":              dict(address=4125, count=1, scale=100, signed=True,  apply_ct=False),
    "frequency_Hz_HEATER_0":              dict(address=4126, count=1, scale=100, signed=False, apply_ct=False),
}

ENERGY_REGISTERS = {
    "total_active_energy_kWh":   dict(address=16384, count=2, scale=10),
    "forward_active_energy_kWh": dict(address=16386, count=2, scale=10),
    "reverse_active_energy_kWh": dict(address=16388, count=2, scale=10),
}


def decode_u32(high: int, low: int, word_order_big_endian: bool = True) -> int:
    """Ghép 2 thanh ghi 16-bit thành số unsigned 32-bit."""
    if word_order_big_endian:
        raw = struct.pack(">HH", high, low)
    else:
        raw = struct.pack(">HH", low, high)
    return struct.unpack(">I", raw)[0]


def decode_i16(value: int) -> int:
    """Chuyển thanh ghi 16-bit unsigned -> signed."""
    return struct.unpack(">h", struct.pack(">H", value))[0]


def find_serial_port(keyword: str = "CH340") -> Optional[str]:
    """
    Quét danh sách cổng COM hiện có, trả về tên cổng (VD: 'COM7') đầu tiên
    có description/manufacturer chứa `keyword` (không phân biệt hoa thường).
    Trả về None nếu không tìm thấy.
    """
    keyword_low = keyword.lower()
    try:
        ports = list_ports.comports()
    except Exception:
        return None

    for p in ports:
        desc = (p.description or "")
        manu = (getattr(p, "manufacturer", "") or "")
        hwid = (getattr(p, "hwid", "") or "")
        if keyword_low in desc.lower() or keyword_low in manu.lower() or keyword_low in hwid.lower():
            return p.device
    return None

class HYFWSerialRead(QObject):
    """
    Object dùng để lấy dữ liệu từ đồng hồ đo điện HYFW qua Modbus RTU (Serial).
    \n
    Có thể tạo nhiều Object để đọc nhiều đồng hồ (nhiều device_id trên cùng
    1 cổng COM - bus RS485, hoặc nhiều cổng COM khác nhau).
    \n
    Cổng COM có thể tự động dò theo `port_keyword` (mặc định "CH340"), hoặc
    ép cứng bằng cách truyền `port="COM7"`.
    """

    init_data    = Signal()
    data_ser   = Signal(dict)
    error        = Signal(str)
    connected    = Signal(bool)
    port_name     = Signal(str)
    disconnected = Signal()
    finished     = Signal()
    elapsed_time = Signal(float)

    _stop_read   = Signal()

    def __init__(
        self,
        name_module: str            = "No 1.",
        port:        Optional[str]  = None,        # None -> tự động dò theo port_keyword
        port_keyword: str           = "CH340",      # từ khóa nhận diện: "USB-SERIAL CH340"
        baudrate:    int            = 9600,
        parity:      str            = "N",
        stopbits:    int            = 1,
        bytesize:    int            = 8,
        device_id:   int            = 1,
        timeout:     float          = 2,
        word_order_big_endian: bool = True,
        poll_ms:     int            = 1000,
        retry_ms:    int            = 5000,          # thời gian chờ trước khi thử kết nối lại 
        scan_ms:     int            = 3000,           # thời gian giữa các lần quét 
        connect_timeout: float      = 5.0,             # timeout tối đa cho 1 lần thử kết nối cổng
        ct_ratio:    float          = CT_RATIO_DEFAULT,
        apply_ct:    bool           = True,
        logger_parent               = None,
        parent: Optional[QObject]   = None,
    ):
        super().__init__(parent)
        self._name_module   = name_module
        self._fixed_port    = port
        self._port_keyword  = port_keyword
        self._baudrate      = baudrate
        self._parity        = parity
        self._stopbits      = stopbits
        self._bytesize      = bytesize
        self._device_id     = device_id
        self._timeout       = timeout
        self._word_order_big_endian = word_order_big_endian
        self._poll_ms        = poll_ms
        self._retry_ms       = retry_ms
        self._scan_ms        = scan_ms
        self._connect_timeout = connect_timeout
        self.logger          = None
        self.folder           = logger_parent

        self._client:      Optional[ModbusSerialClient] = None
        self._active_port: Optional[str] = None
        self._poll_timer:  Optional[QTimer] = None
        self._retry_timer: Optional[QTimer] = None
        self._running     = False
        self._ct_ratio = ct_ratio
        self._apply_ct = apply_ct

        self._last_error_log_time: float = 0.0
        self._last_scan_log_time:  float = 0.0

        # Đọc gộp toàn bộ REALTIME_REGISTERS bằng 1 lệnh Modbus.
        # None = chưa thử, True = thiết bị hỗ trợ, False = không hỗ trợ → đọc từng thanh ghi
        self._block_ok: Optional[bool] = None
        self._block_start = min(c["address"] for c in REALTIME_REGISTERS.values())
        self._block_count = max(c["address"] + c["count"] for c in REALTIME_REGISTERS.values()) - self._block_start

    def _init_logger(self):
        if not self.folder:
            self.logger = None
            return

        logger_name = f"{__name__}.{self._name_module}"
        self.logger = logging.getLogger(logger_name)
        for handler in self.logger.handlers[:]:
            self.logger.removeHandler(handler)

        log_dir = self.folder / "Serial Log"
        os.makedirs(log_dir, exist_ok=True)

        file_handler = MonthlyRotatingFileHandler(
            base_log_dir=log_dir,
            prefix=f"SERIAL_READ_{self._name_module}",
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding='utf-8'
        )

        file_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        file_handler.setFormatter(file_formatter)
        self.logger.addHandler(file_handler)

        if not getattr(sys, 'frozen', False):
            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(file_formatter)
            self.logger.addHandler(stream_handler)

        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False  # tránh in trùng qua root logger

    @Slot()
    def run(self):
        self._running = True
        self._init_logger()
        if self.logger:
            self.logger.info(f"[SERIAL READ {self._name_module}]: Serial Read {self._name_module} init")

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(self._poll_ms)
        self._poll_timer.timeout.connect(self._poll)

        self._retry_timer = QTimer(self)
        self._retry_timer.setInterval(self._scan_ms)   # bắt đầu bằng nhịp quét (chưa biết có cổng hay không)
        self._retry_timer.timeout.connect(self._try_connect)

        self._stop_read.connect(self._do_stop, Qt.QueuedConnection)  # type: ignore

        self._try_connect()

    @Slot()
    def stop(self):
        self._running = False
        self._stop_read.emit()

    def set_poll_interval(self, ms: int):
        self._poll_ms = ms
        if self._poll_timer and self._poll_timer.isActive():
            self._poll_timer.setInterval(ms)

    def set_retry_interval(self, ms: int):
        self._retry_ms = ms

    def set_scan_interval(self, ms: int):
        self._scan_ms = ms

    @Slot(int)
    def set_interval(self, interval: int):
        if self._poll_timer:
            self._poll_timer.setInterval(interval)  # type: ignore

    @Slot(float)
    def set_ct_ratio(self, ratio: float):
        self._ct_ratio = ratio

    @Slot(bool)
    def set_apply_ct(self, enabled: bool):
        self._apply_ct = enabled

    @Slot()
    def _do_stop(self):
        if self._poll_timer:
            self._poll_timer.stop()
            self._poll_timer.deleteLater()
            self._poll_timer = None

        if self._retry_timer:
            self._retry_timer.stop()
            self._retry_timer.deleteLater()
            self._retry_timer = None

        self._disconnect_serial()
        self.finished.emit()
        QThread.currentThread().quit()

    @Slot()
    def _try_connect(self):
        if not self._running:
            return
        if self._client and self._client.connected:
            return

        port_found = self._connect_serial()

        if not self._running:
            self._disconnect_serial()
            return

        if self._client and self._client.connected:
            if self._retry_timer and self._retry_timer.isActive():
                self._retry_timer.stop()
            self.init_data.emit()
            if self._poll_timer and not self._poll_timer.isActive():
                self._poll_timer.start()
            # self._get_ct_ratio()
            if self.logger:
                self.logger.info(
                    f"[SERIAL READ {self._name_module}]: Connected to {self._active_port}, "
                    f"started reading device_id={self._device_id} every {self._poll_ms} ms"
                )
        else:
            interval = self._retry_ms if port_found else self._scan_ms
            if self._retry_timer:
                if self._retry_timer.interval() != interval:
                    self._retry_timer.setInterval(interval)
                if not self._retry_timer.isActive():
                    self._retry_timer.start()

    def _connect_serial(self) -> bool:
        """
        Thử tìm cổng COM và kết nối.
        Trả về True nếu tìm thấy cổng phù hợp (dù kết nối thành công hay
        không), False nếu không tìm thấy cổng nào khớp `port_keyword`.
        """
        if not self._running:
            return False

        if self._fixed_port:
            port = self._fixed_port
        else:
            port = find_serial_port(self._port_keyword)

        if not port:
            # now = time.time()
            # if now - self._last_scan_log_time >= 5:
            #     if self.logger:
            #         self.logger.warning(
            #             f"[SERIAL READ {self._name_module}]: Khong tim thay cong '%s'", self._port_keyword
            #         )
            #     self._last_scan_log_time = now
            self.connected.emit(False)
            self._client = None
            self._active_port = None
            self.port_name.emit("None")
            return False  
        
        result = {"client": None, "error": None}
        done   = threading.Event()

        def _do_connect():
            try:
                c = ModbusSerialClient(
                    port=port,
                    baudrate=self._baudrate,
                    parity=self._parity,
                    stopbits=self._stopbits,
                    bytesize=self._bytesize,
                    timeout=self._timeout,
                    retries=1,
                )
                ok = c.connect()
                if ok:
                    result["client"] = c  # type: ignore

                else:
                    result["error"] = f"Khong the mo cong {port}"  # type: ignore
            except Exception as exc:
                result["error"] = exc  # type: ignore
            finally:
                done.set()

        t = threading.Thread(target=_do_connect, daemon=True)
        t.start()
        done.wait(timeout=self._connect_timeout)

        if not self._running:
            if result["client"]:
                try:
                    result["client"].close()
                except Exception:
                    pass
            return True

        if not done.is_set():
            msg = f"Timeout ({self._connect_timeout}s) khi ket noi cong {port}"
        elif result["client"]:
            self._client = result["client"]
            self._active_port = port
            self.port_name.emit(port)   
            self.connected.emit(True)
            return True
        else:
            msg = f"Connection failed: {result['error']}"

        # now = time.time()
        # if now - self._last_error_log_time >= 5:
        #     if self.logger:
        #         self.logger.error(f"[SERIAL READ {self._name_module}]: %s", msg)
        #     self._last_error_log_time = now
        self.error.emit(msg)
        self.connected.emit(False)
        self._client = None
        self._active_port = None
        self.port_name.emit("None")
        return True 

    def _disconnect_serial(self):
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
        self._active_port = None
        self.port_name.emit("None")
        self.connected.emit(False)

    def _get_ct_ratio(self):
        try:
            regs = self._read_input_registers(8199, 1)
            raw = regs[0]
            if raw <= 0:
                raise ValueError(f"Invalid CT ratio: {raw}")
        except Exception as exc:
            self.error.emit(f"Failed to read CT ratio: {exc}")

    @Slot()
    def _poll(self):
        if not self._running or not self._client or not self._client.connected:
            self._reconnect()
            return

        try:
            # t0 = time.perf_counter()
            result = self._read_all()
            # elapsed_ms = (time.perf_counter() - t0) * 1000

            # if self.logger and elapsed_ms > (self._poll_ms * 1.3):
            #     self.logger.warning(
            #         f"[SERIAL READ {self._name_module}]: Slow response %.1fms",
            #         elapsed_ms,
            #     )

            self.data_ser.emit(result)
            # self.elapsed_time.emit(elapsed_ms)

        except ModbusException as exc:
            # if self.logger:
            #     self.logger.warning(f"[SERIAL READ {self._name_module}]: Read error: %s", exc)
            self.error.emit(str(exc))
            self._reconnect()
        except Exception as exc:
            # if self.logger:
            #     self.logger.error(f"[SERIAL READ {self._name_module}]: Unexpected error: %s", exc)
            self.error.emit(str(exc))
            self._reconnect()

    @Slot()
    def _reconnect(self):
        if not self._running:
            return
        if self._poll_timer:
            self._poll_timer.stop()
        self._disconnect_serial()
        if self._retry_timer:
            self._retry_timer.setInterval(self._scan_ms)
            self._retry_timer.start()

    def _read_input_registers(self, address: int, count: int):
        """Function code 04 - Read Input Registers."""
        result = self._client.read_input_registers(
            address=address, count=count, device_id=self._device_id
        )
        if result.isError():
            raise ModbusException(f"Loi doc thanh ghi @{address}: {result}")
        return result.registers

    def _write_single_register(self, address: int, value: int):
        """Function code 06 - Write Single Register."""
        result = self._client.write_register(
            address=address, value=value, device_id=self._device_id
        )
        if result.isError():
            raise ModbusException(f"Loi ghi thanh ghi @{address}: {result}")

    def _decode(self, cfg: dict, raw: int) -> float:
        if cfg["signed"]:
            raw = decode_i16(raw)
        value = raw / cfg["scale"]
        if self._apply_ct and cfg.get("apply_ct", False):
            value *= self._ct_ratio
        return value

    def _read_all(self) -> dict:
        """
        Đọc toàn bộ REALTIME_REGISTERS.

        Ưu tiên đọc gộp 1 lệnh (4096..4126, ~31 thanh ghi): ở 9600 baud mất
        ~100 ms thay vì ~0.5-0.8 s khi gửi 11 lệnh riêng lẻ. Nếu thiết bị
        không cho đọc vắt qua vùng địa chỉ trống thì tự chuyển về đọc từng
        thanh ghi như cũ.
        """
        if self._block_ok is not False:
            try:
                regs = self._read_input_registers(self._block_start, self._block_count)
                if len(regs) < self._block_count:
                    raise ModbusException(f"Thiếu dữ liệu: nhận {len(regs)}/{self._block_count} thanh ghi")
                data = {
                    name: self._decode(cfg, regs[cfg["address"] - self._block_start])
                    for name, cfg in REALTIME_REGISTERS.items()
                }
                if self._block_ok is None and self.logger:
                    self.logger.info(
                        f"[SERIAL READ {self._name_module}]: Đọc gộp %d thanh ghi @%d OK",
                        self._block_count, self._block_start,
                    )
                self._block_ok = True
                return data
            except Exception as exc:
                if self._block_ok:
                    # Đọc gộp vốn chạy tốt → đây là lỗi đường truyền/mất thiết bị.
                    # Báo lỗi ngay để reconnect, không thử 11 lệnh lẻ (mỗi lệnh chờ timeout).
                    raise
                # Chưa từng đọc gộp OK → thử đọc từng thanh ghi. Nếu cách này đọc
                # được thì thiết bị không hỗ trợ đọc gộp; nếu cũng lỗi hết
                # (thiết bị tắt/mất kết nối) thì _read_each raise, giữ _block_ok = None
                # để lần kết nối sau thử đọc gộp lại.
                data = self._read_each()
                self._block_ok = False
                if self.logger:
                    self.logger.warning(
                        f"[SERIAL READ {self._name_module}]: Không đọc gộp được (%s) "
                        f"-> chuyển sang đọc từng thanh ghi", exc,
                    )
                return data

        return self._read_each()

    def _read_each(self) -> dict:
        data: dict[str, Any] = {}
        fail_count = 0
        total = len(REALTIME_REGISTERS)

        for name, cfg in REALTIME_REGISTERS.items():
            if not self._running:
                return data
            try:
                regs = self._read_input_registers(cfg["address"], cfg["count"])
                data[name] = self._decode(cfg, regs[0])
            except Exception as exc:
                data[name] = None
                fail_count += 1
                if self.logger:
                    self.logger.warning(
                        f"[SERIAL READ {self._name_module}]: Read failed [%s]: %s", name, exc
                    )

        if fail_count == total:
            raise ModbusException(
                f"Serial lost"
            )

        return data