"""Xử lý dữ liệu nhận từ PLC/serial: nhiệt độ, áp suất, cycle, AI, alarm, web."""
from typing import TYPE_CHECKING

import time
from PySide6.QtCore import QTimer
from strike_machine.ui.constants import ALARM_ERROR, ALARM_WARNING

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class DataProcessingMixin:
    def _data_temp(self: "StrikeMachine", data: dict):
        try:
            self._current_temp_display_P1([
                float(data.get('P1_Current_Temp1', 0.0)),
                float(data.get('P1_Current_Temp2', 0.0)),
                float(data.get('P1_Current_Temp3', 0.0)),
            ])
            self._current_temp_display_P2([
                float(data.get('P2_Current_Temp1', 0.0)),
                float(data.get('P2_Current_Temp2', 0.0)),
                float(data.get('P2_Current_Temp3', 0.0)),
            ])
            self._current_temp_display_P3([
                float(data.get('P3_Current_Temp1', 0.0)),
                float(data.get('P3_Current_Temp2', 0.0)),
                float(data.get('P3_Current_Temp3', 0.0)),
            ])
        except Exception as e:
            self._raise_alarm("Data Error", ALARM_WARNING, f"PLC Data Processing Error: {e}")

    def _data_AI(self: "StrikeMachine", data_actual: dict, data_input: dict, data_error: dict, data_serial: dict):
        """Ghi 1 dòng dữ liệu AI (timer 1 s); giá trị lấy từ AiWriter (strike_machine/data/ai_writer.py).
        Tham số không dùng, giữ để tương thích lời gọi cũ.
        """
        self._ai_log("tick", time.time(), bool(self.plc_read_connection), dict(self.serial_connection))

    def _flush_buffer(self: "StrikeMachine", buffer: list = None):
        """Ghi buffer AI xuống đĩa (mỗi 1 s và khi đóng app). Lỗi ghi chỉ log."""
        self._ai_log("flush")

    def _data_pressure(self: "StrikeMachine", data: dict):
        try:
            self._current_pressure_display_P1([
                float(data.get('P1_Current_PressureHose', 0.00)),
                float(data.get('P1_Current_Air_FillingTime', 0)/1000),
                float(data.get('P1_Current_Air_HoldingTime', 0)/1000),
                float(data.get('P1_Current_Air_ReleaseTime', 0)/1000),
                float(data.get('P1_Current_PressureITV', 0.00)),
            ])
            self._current_pressure_display_P2([
                float(data.get('P2_Current_PressureHose', 0.00)),
                float(data.get('P2_Current_Air_FillingTime', 0)/1000),
                float(data.get('P2_Current_Air_HoldingTime', 0)/1000),
                float(data.get('P2_Current_Air_ReleaseTime', 0)/1000),
                float(data.get('P2_Current_PressureITV', 0.00)),
            ])
            self._current_pressure_display_P3([
                float(data.get('P3_Current_PressureHose', 0.00)),
                float(data.get('P3_Current_Air_FillingTime', 0)/1000),
                float(data.get('P3_Current_Air_HoldingTime', 0)/1000),
                float(data.get('P3_Current_Air_ReleaseTime', 0)/1000),
                float(data.get('P3_Current_PressureITV', 0.00)),
            ])
        except Exception as e:
            self._raise_alarm("Data Error", ALARM_WARNING, f"PLC Data Processing Error: {e}")

    def _data_cycle(self: "StrikeMachine", data: dict):
        try:
            self._current_cycle_display_P1([
                float(data.get('P1_Current_Oil_Start_Time', 0)/1000),
                float(data.get('P1_Current_Oil_End_Time', 0)/1000),
                int(data.get('P1_Number_Test_Times', 0)),
                int(data.get('P1_Number_Test_Times', 0)),
            ])

            self._current_cycle_display_P2([
                float(data.get('P2_Current_Oil_Start_Time', 0)/1000),
                float(data.get('P2_Current_Oil_End_Time', 0)/1000),
                int(data.get('P2_Number_Test_Times', 0)),
                int(data.get('P2_Number_Test_Times', 0)),
            ])

            self._current_cycle_display_P3([
                float(data.get('P3_Current_Oil_Start_Time', 0)/1000),
                float(data.get('P3_Current_Oil_End_Time', 0)/1000),
                int(data.get('P3_Number_Test_Times', 0)),
                int(data.get('P3_Number_Test_Times', 0)),
            ])
        except Exception as e:
            self._raise_alarm("Data Error", ALARM_WARNING, f"PLC Data Processing Error: {e}")

    def _data_web_socket(self: "StrikeMachine"):
        # Copy dưới lock: Queue pickle ở thread khác,
        # đưa dict gốc vào có thể bị sửa giữa chừng
        with self._data_lock:
            if not (self.input_data or self.actual_data or self.error_data or self.serial_data):
                return
            snapshot = {**self.input_data, **self.actual_data,
                        **self.error_data, **self._flat_serial_data()}
        try:
            self._plc_queue.put_nowait(snapshot)  # type: ignore
        except Exception:
            pass   # queue đầy (web chưa kịp đọc) -> bỏ frame này

    def _data_ready(self: "StrikeMachine", data: dict):
        try:
            if data == {}:
                return
            if self.init_signal:
                self._init_pressure_group_sv_obj([
                    int(data.get('P1_CountTimes', 0)),
                    float(data.get('P1_Oil_Start_Time', 0)/1000),
                    float(data.get('P1_Oil_End_Time', 0)/1000),
                    float(data.get('P1_Air_FillingTime', 0)/1000),
                    float(data.get('P1_Air_HoldingTime', 0)/1000),
                    float(data.get('P1_Air_ReleaseTime', 0)/1000),
                    float(data.get('P1_PressureSetting', 0.00)),
                    self.for_display_temp(float(data.get('P1_TemperatureSetting', 0.0))),
                    self.for_display_temp(float(data.get('P1_TempLimitHIGH', 0.0))),
                    self.for_display_temp(float(data.get('P1_TempLimitLOW', 0.0))),
                    self.for_display_temp(float(data.get('P1_Temp1Offset', 0.0))),
                    self.for_display_temp(float(data.get('P1_Temp2Offset', 0.0))),
                    self.for_display_temp(float(data.get('P1_Temp3Offset', 0.0)))
                ],
                [
                    int(data.get('P2_CountTimes', 0)),
                    float(data.get('P2_Oil_Start_Time', 0)/1000),
                    float(data.get('P2_Oil_End_Time', 0)/1000),
                    float(data.get('P2_Air_FillingTime', 0)/1000),
                    float(data.get('P2_Air_HoldingTime', 0)/1000),
                    float(data.get('P2_Air_ReleaseTime', 0)/1000),
                    float(data.get('P2_PressureSetting', 0.00)),
                    self.for_display_temp(float(data.get('P2_TemperatureSetting', 0.0))),
                    self.for_display_temp(float(data.get('P2_TempLimitHIGH', 0.0))),
                    self.for_display_temp(float(data.get('P2_TempLimitLOW', 0.0))),
                    self.for_display_temp(float(data.get('P2_Temp1Offset', 0.0))),
                    self.for_display_temp(float(data.get('P2_Temp2Offset', 0.0))),
                    self.for_display_temp(float(data.get('P2_Temp3Offset', 0.0)))
                ],
                [
                    int(data.get('P3_CountTimes', 0)),
                    float(data.get('P3_Oil_Start_Time', 0)/1000),
                    float(data.get('P3_Oil_End_Time', 0)/1000),
                    float(data.get('P3_Air_FillingTime', 0)/1000),
                    float(data.get('P3_Air_HoldingTime', 0)/1000),
                    float(data.get('P3_Air_ReleaseTime', 0)/1000),
                    float(data.get('P3_PressureSetting', 0.00)),
                    self.for_display_temp(float(data.get('P3_TemperatureSetting', 0.0))),
                    self.for_display_temp(float(data.get('P3_TempLimitHIGH', 0.0))),
                    self.for_display_temp(float(data.get('P3_TempLimitLOW', 0.0))),
                    self.for_display_temp(float(data.get('P3_Temp1Offset', 0.0))),
                    self.for_display_temp(float(data.get('P3_Temp2Offset', 0.0))),
                    self.for_display_temp(float(data.get('P3_Temp3Offset', 0.0)))
                ],
                [
                    self.for_display_temp(float(data.get('T0_TemperatureSetting', 0.0))),
                    self.for_display_temp(float(data.get('T0_TempLimitHIGH', 0.0))),
                    self.for_display_temp(float(data.get('T0_TempLimitLOW', 0.0))),
                    self.for_display_temp(float(data.get('T0_TempOffset', 0.0)))
                ])
                for tag, obj in zip(("P1_TempLimitHeater", "P2_TempLimitHeater", "P3_TempLimitHeater"),
                                    self.tube_sv_obj):
                    obj.blockSignals(True)
                    obj.setValue(self.for_display_temp(float(data.get(tag, 0.0))))
                    obj.blockSignals(False)
                self.init_signal = False
                return
            
        except Exception as e:
            self.logger.error("[Main]-[_data_ready]:PLC Data Processing Error: %s", e)

    def _data_temp_group(self: "StrikeMachine", data: dict):
        try:
            self._t0_data_filter([
                float(data.get('T0_Current_Temp', 0.0))
            ])
            self._at_data_filter([
                float(data.get('P1_Current_Temp1', 0.0)),
                float(data.get('P1_Current_Temp2', 0.0)),
                float(data.get('P1_Current_Temp3', 0.0))
            ])

            self._bt_data_filter([
                float(data.get('P2_Current_Temp1', 0.0)),
                float(data.get('P2_Current_Temp2', 0.0)),
                float(data.get('P2_Current_Temp3', 0.0))
            ])

            self._ct_data_filter([
                float(data.get('P3_Current_Temp1', 0.0)),
                float(data.get('P3_Current_Temp2', 0.0)),
                float(data.get('P3_Current_Temp3', 0.0))
            ])
            # i_o_group_3 được cập nhật riêng trong _on_region_ready
        except Exception as e:
            self.logger.error("[Main]-[_data_ready]:PLC Data Processing Error: %s", e)

    # Tag của từng ô trong i_o_group_3_obj (cùng thứ tự)
    _I_O_GROUP_3_TAGS = (
        'T0_Current_Temp',
        'P1_Current_Temp1', 'P1_Current_Temp2', 'P1_Current_Temp3',
        'P2_Current_Temp1', 'P2_Current_Temp2', 'P2_Current_Temp3',
        'P3_Current_Temp1', 'P3_Current_Temp2', 'P3_Current_Temp3',
        'P1_Current_PressureHose', 'P2_Current_PressureHose', 'P3_Current_PressureHose',
        'P1_Current_PressureITV', 'P2_Current_PressureITV', 'P3_Current_PressureITV',
    )

    def _update_i_o_group_3(self: "StrikeMachine", data: dict):
        """Cập nhật các ô có tag trong `data`, gọi mỗi khi đọc xong 1 vùng PLC."""
        try:
            for i, (tag, obj) in enumerate(zip(self._I_O_GROUP_3_TAGS, self.i_o_group_3_obj)):
                if tag not in data:
                    continue
                value = float(data[tag])
                v = round(value, 2)
                if v != self._last_i_o_group_3[i]:
                    obj.setValue(value)
                    self._last_i_o_group_3[i] = v
        except Exception as e:
            self.logger.error("[Main]-[_update_i_o_group_3]: %s", e)

    def _data_table(self: "StrikeMachine", data: dict):
        self._process_groups(data)

    def _process_groups(self: "StrikeMachine", data: dict):
        groups = []

        if self.ui.heat_btn_a.isChecked() or self.ui.vacuum_btn_a.isChecked():
            groups.append({
                "group": "Group A",
                "pressure": float(data.get('P1_Current_PressureHose', 0.0)),
                "temp":     float(data.get('T0_Current_Temp', 0.0)),
                "front":    float(data.get('P1_Current_Temp1', 0.0)),
                "mid":      float(data.get('P1_Current_Temp2', 0.0)),
                "end":      float(data.get('P1_Current_Temp3', 0.0))
            })

        if self.ui.heat_btn_b.isChecked() or self.ui.vacuum_btn_b.isChecked():
            groups.append({
                "group": "Group B",
                "pressure": float(data.get('P2_Current_PressureHose', 0.0)),
                "temp":     float(data.get('T0_Current_Temp', 0.0)),
                "front":    float(data.get('P2_Current_Temp1', 0.0)),
                "mid":      float(data.get('P2_Current_Temp2', 0.0)),
                "end":      float(data.get('P2_Current_Temp3', 0.0))
            })

        if self.ui.heat_btn_c.isChecked() or self.ui.vacuum_btn_c.isChecked():
            groups.append({
                "group": "Group C",
                "pressure": float(data.get('P3_Current_PressureHose', 0.0)),
                "temp":     float(data.get('T0_Current_Temp', 0.0)),
                "front":    float(data.get('P3_Current_Temp1', 0.0)),
                "mid":      float(data.get('P3_Current_Temp2', 0.0)),
                "end":      float(data.get('P3_Current_Temp3', 0.0))
            })

        if groups:
            self.add_row_to_list_history(self._product_code(), groups)

    def _data_alarm(self: "StrikeMachine", timeout_token=None):
        """Xử lý Bit_Alarm + Alarm_Info (tìm ở cả vùng ACTUAL và ERROR, tuỳ file DB).

        Bit_Alarm (~100 ms) thường về TRƯỚC Alarm_Info (~1500 ms); ghi ngay sẽ ra nội dung cũ
        và sinh dòng thừa. Vì vậy khi bit vừa bật thì chờ lần đọc ERROR kế tiếp rồi mới ghi;
        quá error_read + 1 s vẫn ghi để không sót lỗi.
        """
        def _get(tag, default):
            if tag in self.actual_data:
                return self.actual_data[tag]
            return self.error_data.get(tag, default)
        try:
            with self._data_lock:
                bit_alarm = bool(_get('Bit_Alarm', False))
                alarm_text = str(_get('Alarm_Info', '') or '').strip()
                info_in_actual = 'Alarm_Info' in self.actual_data

            if not bit_alarm:
                self._alarm_pending = None
                self._raise_alarm("PLC", ALARM_ERROR, "")
                return

            if "PLC" not in self._alarm_active_rows and not info_in_actual:
                if self._alarm_pending is None:
                    # Bit_Alarm vừa bật -> chờ Alarm_Info mới
                    self._alarm_pending_token += 1
                    token = self._alarm_pending_token
                    self._alarm_pending = (self._alarm_err_seq, token)
                    db = getattr(self, "db_dict", None) or {}
                    wait_ms = int(db.get("error_read", 1500)) + 1000
                    QTimer.singleShot(wait_ms, self, lambda t=token: self._data_alarm(timeout_token=t))
                    return
                seq0, token = self._alarm_pending
                fresh = self._alarm_err_seq > seq0          # đã đọc ERROR sau khi bit bật
                timed_out = timeout_token == token
                if not (fresh or timed_out):
                    return

            self._alarm_pending = None
            self._raise_alarm("PLC", ALARM_ERROR, alarm_text or "Unknown PLC Alarm")
        except Exception as e:
            self.logger.error("[Main]-[_data_alarm]:PLC Data Processing Error: %s", e)

    def _data_serial(self: "StrikeMachine", name: str, data: dict):
        # data: dữ liệu 1 đồng hồ (key có hậu tố _<name>)
        #   HEATER_T0  -> "Heater T0 Status"  (serial_data_1..8)
        #   AIR_HEATER -> "Air Heater Status" (serial_data_9..16)
        # A.Power = P_total (kW) cho cả 2 đồng hồ
        if name == "HEATER_T0":
            objs, last = self.i_o_group_4_obj, self._last_i_o_group_4
        elif name == "AIR_HEATER":
            objs, last = self.i_o_group_5_obj, self._last_i_o_group_5
        else:
            return
        try:
            def _to_float(value, default=0.0):
                return default if value is None else float(value)
            keys = ("V_A", "V_B", "V_C", "I_A", "I_B", "I_C", "P_total", "Hz")
            self._serial_data_filter(
                [_to_float(data.get(f"{k}_{name}"), 0.0) for k in keys], objs, last)
        except Exception as e:
            self.logger.error("[Main]-[_data_serial]:Serial Data Processing Error: %s", e)
