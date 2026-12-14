"""Giao tiếp PLC (snap7): thread đọc/ghi, region, mapping dữ liệu.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import time
from PySide6.QtCore import QThread, QTimer
from typing import Any, List, Optional
from strike_machine.ui.widgets.message_box import LightThemeMessageBox as ltmessage
from strike_machine.plc.reader import PLCReadBlock
from strike_machine.plc.writer import PLCWrite
from strike_machine.ui.constants import ALARM_ERROR, PLC_STRING_MAX_CHARS

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class PlcCommMixin:
    def _setup_plc_threads(self: "StrikeMachine", state: bool):
        if state:
            self.logger.info("PLC Thread set Off")
            return
        
        if not self.db_dict:
            self.hide_loading.emit()
            if self._current_lang == "en":
                title = "Error"
                content = "DB Layout not found! Cannot start PLC threads."
            elif self._current_lang == "cn":
                title = "错误"
                content = "未找到 DB 佈局！無法啟動 PLC 執行緒."
            elif self._current_lang == "vn":
                title = "Lỗi"
                content = "Không tìm thấy dữ liệu DB！Không thể khởi động PLC."
            ltmessage.error(self, title, content, self._current_lang) # type: ignore
            return

        QTimer.singleShot(100, self._start_write_plc_thread)

    def _start_write_plc_thread(self: "StrikeMachine"):
        if getattr(self, "_shutting_down", False):
            return

        if not self._setup_write_plc_thread(
                ip=self.db_dict["ip_plc"],
                db_number=self.db_dict["db_name"],
                db_layout=self.db_dict["DB_LAYOUT"],
                db_size=self.db_dict["DB_TOTAL_BYTES"],
                poll_ms=self.db_dict["write_time"],
                logger_parent=self.stk_mch_folder
            ):
            if self._current_lang == "en":  
                title = "Error"
                content = "Failed to connect to PLC! Try again later."
            elif self._current_lang == "cn":
                title = "错误"
                content = "无法连接 PLC！请稍后再试."
            elif self._current_lang == "vn":
                title = "Lỗi"
                content = "Không thể kết nối với PLC！Vui lòng thử lại sau."
            ltmessage.error(self, title, content, self._current_lang)  # type: ignore

        QTimer.singleShot(100, self._start_read_plc_thread)

    def _start_read_plc_thread(self: "StrikeMachine"):
        if getattr(self, "_shutting_down", False):
            return

        if not self._setup_read_plc_thread(
                ip=self.db_dict["ip_plc"],
                db_number=self.db_dict["db_name"],
                db_layout=self.db_dict["DB_LAYOUT"],
                regions=[
                    ("INPUT",  self.db_dict["offsets_input"], self.db_dict["input_size"], self.db_dict["input_read"]),
                    ("ACTUAL", self.db_dict["offsets_data"],  self.db_dict["data_size"],  self.db_dict["data_read"]),
                    ("ERROR",  self.db_dict["offsets_error"], self.db_dict["error_size"], self.db_dict["error_read"]),
                ] + ([("ACTUAL_2", self.db_dict["offsets_data_2"], self.db_dict["data_size_2"], self.db_dict["data_read"])]
                     if self.db_dict.get("data_size_2") else []),
                logger_parent=self.stk_mch_folder
            ):
            if self._current_lang == "en":
                title = "Error"
                content = "Failed to connect to PLC! Try again later."
            elif self._current_lang == "cn":
                title = "错误"
                content = "无法连接 PLC！请稍后再试."
            elif self._current_lang == "vn":
                title = "Lỗi"
                content = "Không thể kết nối với PLC！Vui lòng thử lại sau."
            ltmessage.error(self, title, content, self._current_lang) # type: ignore

    def _performance_communication(self: "StrikeMachine", elapsed_time: float):
        """Cập nhật thời gian đọc PLC lên UI"""
        current_time = time.time()
        
        if not hasattr(self, '_last_ui_update_time'):
            self._last_ui_update_time = 0.0

        if current_time - self._last_ui_update_time >= 1.0:   # 1 giây
            try:
                self.ui.read_time_input.setValue(elapsed_time)  # type: ignore
                self._last_ui_update_time = current_time
            except Exception as e:
                self.logger.warning(f"Cannot update read_time_input: {e}")

    def _setup_read_plc_thread(
            self: "StrikeMachine",
            regions: list[tuple[str, int, int, int]],
            ip: str = "172.16.100.100",
            db_number: Optional[int] = None,
            db_layout: Optional[list[tuple[str, str, int, Any]]] = None,
            logger_parent = None,
        ):
        try:
            if db_number is None:
                raise ValueError("DB number is not defined. Cannot start PLC read thread.")
            elif db_layout is None:
                raise ValueError("DB layout is not defined. Cannot start PLC read thread.")

            self.plc_read_thread = QThread()
            self.plc_read_worker = PLCReadBlock(
                regions=regions,
                name_module="BLOCK",
                ip=ip,
                db_number=db_number,
                db_layout=db_layout,
                string_max_chars=PLC_STRING_MAX_CHARS,
                logger_parent=logger_parent
            )
            self.plc_read_worker.moveToThread(self.plc_read_thread)

            self.plc_read_thread.started.connect(self.plc_read_worker.run)
            self.plc_read_worker.region_ready.connect(self._on_region_ready)
            self.plc_read_worker.init_data.connect(self._set_init_data)
            self.plc_read_worker.connected.connect(self._read_status_plc)
            self.plc_read_worker.elapsed_time.connect(self._performance_communication)
            self.plc_read_worker.error.connect(self._on_plc_read_error)
            self.plc_read_worker.disconnected.connect(self._on_plc_read_disconnected)
            self.plc_read_worker.finished.connect(self.plc_read_thread.quit)
            self.plc_read_worker.finished.connect(self.plc_read_worker.deleteLater)
            self.plc_read_thread.finished.connect(self.plc_read_thread.deleteLater)

            self.plc_read_thread.start()
            if not self.plc_read_thread.isRunning():
                raise Exception("plc_read_thread failed to start")
        except Exception as e:
            self.logger.info("PLC Reader gone wrong: %s", e)
            return False

        self.worker_dict["plc_read_worker"] = self.plc_read_worker
        return True

    def _on_region_ready(self: "StrikeMachine", region: str, data: dict, read_ts: float):
        if region in ("INPUT", "ACTUAL", "ACTUAL_2"):
            self._update_i_o_group_3(data)   # mỗi tag theo tốc độ đọc của vùng chứa nó
        # Bộ ghi AI: lưu giá trị mới nhất của vùng cho dòng ml_ 1 s kế tiếp
        self._ai_log("on_region", region, data, self._ai_wall_ts(read_ts), bool(self.plc_read_connection))
        if region == "INPUT":
            self._data_input(data, read_ts)
        elif region == "ACTUAL":
            self._data_actual(data)
        elif region == "ERROR":
            self._data_error(data)
        elif region == "ACTUAL_2":
            with self._data_lock:
                self.actual_data.update(data)
            self._tube_data_filter(data)

    def _plc_write(self: "StrikeMachine", tag: str, value):
        """Gửi lệnh ghi PLC từ UI."""
        self.plc_writer_worker.write_value.emit(tag, value)  # type: ignore

    def _on_plc_read_error(self: "StrikeMachine", message: str):
        self.logger.warning("PLC Read error: %s", message)
        self._raise_alarm("PLC Read", ALARM_ERROR, message)

    def _on_plc_read_disconnected(self: "StrikeMachine"):
        self.logger.warning("PLC Read disconnected")
        self._raise_alarm("PLC Read", ALARM_ERROR, "Mất kết nối PLC (Read)")

    def _data_get(self: "StrikeMachine", data: dict):
        with self._data_lock:
            # print("Get: ", len(data))
            self.all_data.update(data)

    _GROUP_UPDATE_S = 0.1

    def _data_actual(self: "StrikeMachine", data: dict):
        with self._data_lock:
            self.actual_data.update(data)
            snapshot = dict(self.actual_data)

        self._recipe_tick(snapshot)   # đổi step theo cycle (không throttle để ghi sớm nhất)
        self._data_pressure(snapshot)

        # Tag alarm có thể nằm ở ACTUAL hoặc ERROR tuỳ file DB -> chỉ đánh giá lại khi giá trị ở ACTUAL đổi
        alarm_key = (snapshot.get('Bit_Alarm'), snapshot.get('Alarm_Info'))
        if alarm_key != self._last_actual_alarm:
            self._last_actual_alarm = alarm_key
            self._data_alarm()

        now = time.monotonic()
        if now - self._last_group_update >= self._GROUP_UPDATE_S:
            self._last_group_update = now
            self._data_temp(snapshot)
            self._data_cycle(snapshot)
            self._data_temp_group(snapshot)

            self._heat_data_filter(snapshot)
            self._valve_data_filter(snapshot)
            self._oil_data_filter(snapshot)
            self._tube_data_filter(snapshot)   # Px_Current_TempHeater (nay nằm trong vùng ACTUAL)
            self._cycle_btn_filter()

    def _data_input(self: "StrikeMachine", data: dict, read_ts: float):
        with self._data_lock:
            self.input_data.update(data)
            snapshot = dict(self.input_data)
        self._detect_btn_obj(snapshot, read_ts)
        self._data_ready(snapshot)
        if not self.init_signal:
            self._is_start_checked(snapshot, read_ts)
            self._is_heat_t0_checked(snapshot, read_ts)

    def _data_error(self: "StrikeMachine", data: dict):
        with self._data_lock:
            self.error_data.update(data)
        self._alarm_err_seq += 1
        self._data_alarm()

    def _mapping_actual_data(self: "StrikeMachine"):
        with self._data_lock:
            return dict(self.actual_data)

    def _mapping_input_data(self: "StrikeMachine"):
        with self._data_lock:
            return dict(self.input_data)

    def _mapping_error_data(self: "StrikeMachine"):
        with self._data_lock:
            return dict(self.error_data)

    def _mapping_serial_data(self: "StrikeMachine"):
        # Dict phẳng gộp từ các đồng hồ (key đã có hậu tố, VD "I_A_HEATER_T0")
        with self._data_lock:
            return self._flat_serial_data()

    def _setup_write_plc_thread(
            self: "StrikeMachine", 
            ip: str = "172.16.100.100", 
            db_number: Optional[int] = None, 
            db_layout: Optional[List] = None, 
            db_size: Optional[int] = None, 
            poll_ms: int = 500,
            logger_parent = None
        ):
        try:
            if db_number is None:
                raise ValueError("DB number is not defined. Cannot start PLC write thread.")
            elif db_layout is None:
                raise ValueError("DB layout is not defined. Cannot start PLC write thread.")
            elif db_size is None:
                raise ValueError("DB size is not defined. Cannot start PLC write thread.")

            self.plc_writer_thread = QThread()
            self.plc_writer_worker = PLCWrite(
                ip=ip, 
                db_number=db_number, 
                db_layout=db_layout,
                db_size=db_size,
                write_ms=poll_ms,
                logger_parent=logger_parent
            )
            self.plc_writer_worker.moveToThread(self.plc_writer_thread)
            self.plc_writer_thread.started.connect(self.plc_writer_worker.run)
            self.plc_writer_worker.connected.connect(self._write_status_plc)
            self.plc_writer_worker.write_multi_done.connect(self.disable_btn)
            self.plc_writer_worker.write_multi_done.connect(self._on_write_multi_done)
            self.plc_writer_worker.write_multi_failed.connect(self._on_write_multi_failed)
            self.plc_writer_worker.write_bool_done.connect(self._on_write_bool_done)
            self.plc_writer_worker.write_bool_failed.connect(self._on_write_bool_failed)
            self.plc_writer_worker.error.connect(self._on_plc_write_error)
            self.plc_writer_worker.disconnected.connect(self._on_plc_write_disconnected)
            self.plc_writer_worker.finished.connect(self.plc_writer_thread.quit)
            self.plc_writer_worker.finished.connect(self.plc_writer_worker.deleteLater)
            self.plc_writer_thread.finished.connect(self.plc_writer_thread.deleteLater)

            self.plc_writer_thread.start()
            
        except Exception as e:
            self.logger.info("PLC Writer gone wrong:", e)
            return False
        self.thread_dict["plc_writer_thread"] = self.plc_writer_thread
        return True

    def _on_plc_write_error(self: "StrikeMachine", message: str):
        # self.logger.warning("PLC Write error: %s", message)
        self._raise_alarm("PLC Write", ALARM_ERROR, message)

    def _on_plc_write_disconnected(self: "StrikeMachine"):
        # self.logger.warning("PLC Write disconnected")
        self._raise_alarm("PLC Write", ALARM_ERROR, "PLC disconnected")
