"""Xử lý dữ liệu nhận từ PLC/serial: nhiệt độ, áp suất, cycle, AI, alarm, web.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import time
import csv
from PySide6.QtCore import QTimer
from strike_machine.ui.constants import ALARM_ERROR, ALARM_WARNING

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class DataProcessingMixin:
    def _data_temp(self: "StrikeMachine", data: dict):
        # def _t(label, fn):
            # t = time.perf_counter()
            # fn()
            # ms = (time.perf_counter() - t) * 1000
            # if ms > 1:
                # print(f"  [{label}] {ms:.1f}ms")
        try:
            # _t("i_o_group_3", lambda: 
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
        # print("AI Data:", data_actual, data_input, data_error, data_serial)
        if not any(isinstance(d, dict) and d for d in (data_actual, data_input, data_error, data_serial)):
            return

        try:
            self._ai_data_batch_counter += 1

            record = dict.fromkeys(self._ai_expected_keys)
            record["Time."] = time.strftime("%H:%M:%S")
            record["No."] = str(self._ai_data_batch_counter)
            record["PLC Connection"] = int(bool(self.plc_read_connection))
            for name, ok in self.serial_connection.items():
                key = f"Serial Connection {name}"
                if key in record:
                    record[key] = int(bool(ok))

            with self._data_lock:  
                for d in (data_actual, data_input, data_error, data_serial):
                    if not isinstance(d, dict) or not d:
                        continue

                    unknown_keys = d.keys() - record.keys() - self._ai_warned_keys
                    self._ai_warned_keys |= unknown_keys
                    if unknown_keys and self.logger:
                        self.logger.warning(f"[AI Training] Key bit not found in schema: {unknown_keys}")

                    # Bit BOOL ghi dạng 1/0 thay vì True/False
                    record.update({k: int(v) if isinstance(v, bool) else v
                                   for k, v in d.items() if k in record})

            self.data_buffer.append(record)

            if len(self.data_buffer) >= self.buffer_size:
                self._flush_buffer(self.data_buffer)
                self.data_buffer = []

        except Exception as e:
            if self.logger:
                self.logger.error(f"[AI Training] Error: {e}")

    def _flush_buffer(self: "StrikeMachine", buffer: list):
        if not buffer:
            return

        date_str = time.strftime("%Y%m%d")
        if getattr(self, "_ai_csv_date", None) != date_str:
            file_path = self.ai_data_folder / f"ai_{date_str}.csv"
            n = 1
            while file_path.exists():
                with open(file_path, newline='', encoding='utf-8') as f:
                    if next(csv.reader(f), None) == self._ai_expected_keys:
                        break
                n += 1
                file_path = self.ai_data_folder / f"ai_{date_str}_v{n}.csv"
            self._ai_csv_date, self._ai_csv_path = date_str, file_path
        file_path = self._ai_csv_path
        file_exists = file_path.exists()

        try:
            with open(file_path, mode='a', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=self._ai_expected_keys, extrasaction='ignore')
                if not file_exists:
                    writer.writeheader()
                writer.writerows(buffer)

        except Exception as e:
            self.logger.error(f"Flush error: {e}")

    def _data_pressure(self: "StrikeMachine", data: dict):
        # def _t(label, fn):
            # t = time.perf_counter()
            # fn()
            # ms = (time.perf_counter() - t) * 1000
            # if ms > 1:
                # print(f"  [{label}] {ms:.1f}ms")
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
        # def _t(label, fn):
            # t = time.perf_counter()
            # fn()
            # ms = (time.perf_counter() - t) * 1000
            # if ms > 1:
                # print(f"  [{label}] {ms:.1f}ms")
        try:
            # _t("group_a", lambda: 
            self._current_cycle_display_P1([
                float(data.get('P1_Current_Oil_Start_Time', 0)/1000),
                float(data.get('P1_Current_Oil_End_Time', 0)/1000),
                int(data.get('P1_Number_Test_Times', 0)),
                int(data.get('P1_Number_Test_Times', 0)),
            ])
            # )

            # _t("group_b", lambda: 
            self._current_cycle_display_P2([
                float(data.get('P2_Current_Oil_Start_Time', 0)/1000),
                float(data.get('P2_Current_Oil_End_Time', 0)/1000),
                int(data.get('P2_Number_Test_Times', 0)),
                int(data.get('P2_Number_Test_Times', 0)),
            ])
            # )

            # _t("group_c", lambda: 
            self._current_cycle_display_P3([
                float(data.get('P3_Current_Oil_Start_Time', 0)/1000),
                float(data.get('P3_Current_Oil_End_Time', 0)/1000),
                int(data.get('P3_Number_Test_Times', 0)),
                int(data.get('P3_Number_Test_Times', 0)),
            ])
            # )
        except Exception as e:
            self._raise_alarm("Data Error", ALARM_WARNING, f"PLC Data Processing Error: {e}")

    def _data_web_socket(self: "StrikeMachine"):
        # Gộp bản sao dữ liệu hiện tại (copy dưới lock — Queue pickle ở thread
        # riêng, nếu đưa dict gốc vào có thể bị sửa giữa chừng khi đang pickle)
        with self._data_lock:
            if not (self.input_data or self.actual_data or self.error_data or self.serial_data):
                return
            snapshot = {**self.input_data, **self.actual_data,
                        **self.error_data, **self._flat_serial_data()}
        try:
            self._plc_queue.put_nowait(snapshot)  # type: ignore
        except Exception:
            pass   # queue đầy (web chưa kịp đọc) → bỏ frame này

    def _data_ready(self: "StrikeMachine", data: dict):
        # def _t(label, fn):
            # t = time.perf_counter()
            # fn()
            # ms = (time.perf_counter() - t) * 1000
            # if ms > 1:
                # print(f"  [{label}] {ms:.1f}ms")
        # print(data)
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
        # def _t(label, fn):
            # t = time.perf_counter()
            # fn()
            # ms = (time.perf_counter() - t) * 1000
            # if ms > 1:
                # print(f"  [{label}] {ms:.1f}ms")
        try:
            # _t("t0_data", lambda: 
            self._t0_data_filter([
                float(data.get('T0_Current_Temp', 0.0))
            ])
            # )
            # _t("at_data", lambda: 
            self._at_data_filter([
                float(data.get('P1_Current_Temp1', 0.0)),
                float(data.get('P1_Current_Temp2', 0.0)),
                float(data.get('P1_Current_Temp3', 0.0))
            ])
            # )

            # _t("bt_data", lambda: 
            self._bt_data_filter([
                float(data.get('P2_Current_Temp1', 0.0)),
                float(data.get('P2_Current_Temp2', 0.0)),
                float(data.get('P2_Current_Temp3', 0.0))
            ])
            # )

            # _t("ct_data", lambda: 
            self._ct_data_filter([
                float(data.get('P3_Current_Temp1', 0.0)),
                float(data.get('P3_Current_Temp2', 0.0)),
                float(data.get('P3_Current_Temp3', 0.0))
            ])
            # i_o_group_3: cập nhật theo tốc độ đọc của từng vùng (xem _on_region_ready)
        except Exception as e:
            self.logger.error("[Main]-[_data_ready]:PLC Data Processing Error: %s", e)

    # Tag tương ứng từng ô trong i_o_group_3_obj (cùng thứ tự)
    _I_O_GROUP_3_TAGS = (
        'T0_Current_Temp',
        'P1_Current_Temp1', 'P1_Current_Temp2', 'P1_Current_Temp3',
        'P2_Current_Temp1', 'P2_Current_Temp2', 'P2_Current_Temp3',
        'P3_Current_Temp1', 'P3_Current_Temp2', 'P3_Current_Temp3',
        'P1_Current_PressureHose', 'P2_Current_PressureHose', 'P3_Current_PressureHose',
        'P1_Current_PressureITV', 'P2_Current_PressureITV', 'P3_Current_PressureITV',
    )

    def _update_i_o_group_3(self: "StrikeMachine", data: dict):
        """Gọi mỗi khi 1 vùng (INPUT / ACTUAL / ACTUAL_2) đọc xong, data = chỉ tag của vùng đó.
        Ô nào có tag trong vùng nào thì cập nhật theo tốc độ đọc của vùng đó."""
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
        # def _t(label, fn):
        #     t = time.perf_counter()
        #     try:
        #         fn()
        #     except Exception as e:
        #         self.logger.error(f"Error in {label}: {e}") if hasattr(self, 'logger') else print(f"Error in {label}: {e}")
        #     ms = (time.perf_counter() - t) * 1000
        #     if ms > 1.0:
        #         print(f"  [{label}] {ms:.1f}ms")

        # # if self.ui.start_stop_btn.isChecked() != 1:
        # #     return

        # # _t("_data_table", lambda: self._process_groups(data))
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
        """Bit_Alarm + Alarm_Info. Thường Bit_Alarm ở vùng ACTUAL, Alarm_Info ở vùng ERROR,
        nhưng tuỳ nhãn vùng trong file DB mà tag có thể rơi vào vùng còn lại -> tìm ở cả 2.

        Bit_Alarm (ACTUAL, ~100 ms) thường về TRƯỚC Alarm_Info (ERROR, ~1500 ms). Nếu ghi
        alarm ngay lúc Bit_Alarm bật thì nội dung là "PLC Alarm" hoặc nội dung CŨ của lỗi
        trước, rồi khi Alarm_Info về lại sinh thêm 1 dòng → lịch sử bị dòng thừa/sai.
        → Khi Bit_Alarm vừa bật: chờ lần đọc vùng ERROR kế tiếp rồi mới ghi; quá thời gian
          chờ (error_read + 1 s) thì vẫn ghi với nội dung đang có để không bỏ sót lỗi."""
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
                    # Bit_Alarm vừa bật → bắt đầu chờ Alarm_Info mới
                    self._alarm_pending_token += 1
                    token = self._alarm_pending_token
                    self._alarm_pending = (self._alarm_err_seq, token)
                    db = getattr(self, "db_dict", None) or {}
                    wait_ms = int(db.get("error_read", 1500)) + 1000
                    QTimer.singleShot(wait_ms, self, lambda t=token: self._data_alarm(timeout_token=t))
                    return
                seq0, token = self._alarm_pending
                fresh = self._alarm_err_seq > seq0          # đã có lần đọc ERROR sau khi bit bật
                timed_out = timeout_token == token
                if not (fresh or timed_out):
                    return

            self._alarm_pending = None
            self._raise_alarm("PLC", ALARM_ERROR, alarm_text or "Unknown PLC Alarm")
        except Exception as e:
            self.logger.error("[Main]-[_data_alarm]:PLC Data Processing Error: %s", e)

    def _data_serial(self: "StrikeMachine", name: str, data: dict):
        # data: dữ liệu 1 đồng hồ (key có hậu tố _<name>)
        #   HEATER_T0  -> group "Heater T0 Status"  (serial_data_1..8)
        #   AIR_HEATER -> group "Air Heater Status" (serial_data_9..16)
        # A.Power: P_total (kW, công suất tác dụng) cho cả 2 đồng hồ.
        # (Trước đây T0 dùng S vì kênh áp/dòng lệch pha; đo lại 2026-12-14: PF_A/B/C ≈ 1.000, P ≈ S.)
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
