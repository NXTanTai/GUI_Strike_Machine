"""Nút điều khiển máy (heat, pump, oil, cycle, start/stop, clear, reset, cmd) và trạng thái lệnh PLC.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import sys
import os
import time
import threading
import subprocess
import tempfile
from PySide6.QtCore import QTimer
from strike_machine.ui.widgets.message_box import LightThemeMessageBox as ltmessage
from strike_machine.ui.constants import (
    ALARM_WARNING,
    CLEAR_GROUP_CONFIG,
    CLEAR_GROUP_PLC_TAGS,
    TEMP_SV_MIRROR,
    TEMP_SV_REVERSE_MIRROR,
)

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class ControlsMixin:
    def _button_flag(self: "StrikeMachine"):
        self._start_flag = False
        self._stop_flag = False
        self._t0_heat_flag = False
        self._t0_stop_flag = False
        self._heating_a_flag = False
        self._heating_b_flag = False
        self._heating_c_flag = False    
        self._vacuum_a_flag = False
        self._vacuum_b_flag = False
        self._vacuum_c_flag = False
        self._oil_a_flag = False
        self._oil_b_flag = False
        self._oil_c_flag = False
        self._count_a_flag = False
        self._count_b_flag = False
        self._count_c_flag = False

    def _set_init_data(self: "StrikeMachine"):
        self.init_signal = True

    def _detect_btn_obj(self: "StrikeMachine", data: dict, read_ts: float):
        """
        Đồng bộ trạng thái nút theo PLC, gọi mỗi khi luồng PLC Read (input) có data mới.
        \n read_ts: time.perf_counter() lúc luồng đọc bắt đầu db_read gói data này
        """
        if self.init_signal:
            return
        sync_map = [
            (self.ui.heat_btn_a,      "P1_Start_Heat",     "_heating_a_flag"),
            (self.ui.vacuum_btn_a,    "P1_Start_Pressure", "_vacuum_a_flag"),
            (self.ui.refuel_btn_a,    "P1_Start_Oil",      "_oil_a_flag"),
            (self.ui.set_cycle_a_btn, "P1_BitCountTimes",  "_count_a_flag"),

            (self.ui.heat_btn_b,      "P2_Start_Heat",     "_heating_b_flag"),
            (self.ui.vacuum_btn_b,    "P2_Start_Pressure", "_vacuum_b_flag"),
            (self.ui.refuel_btn_b,    "P2_Start_Oil",      "_oil_b_flag"),
            (self.ui.set_cycle_b_btn, "P2_BitCountTimes",  "_count_b_flag"),

            (self.ui.heat_btn_c,      "P3_Start_Heat",     "_heating_c_flag"),
            (self.ui.vacuum_btn_c,    "P3_Start_Pressure", "_vacuum_c_flag"),
            (self.ui.refuel_btn_c,    "P3_Start_Oil",      "_oil_c_flag"),
            (self.ui.set_cycle_c_btn, "P3_BitCountTimes",  "_count_c_flag"),
        ]
        def on(tag):
            return bool(data.get(tag, False))
        for btn, tag, flag_name in sync_map:
            if self._should_ignore_status(tag, read_ts):
                continue
            plc_value = on(tag)
            if btn.isChecked() != plc_value:
                setattr(self, flag_name, True)
                btn.setChecked(plc_value)
                setattr(self, flag_name, False)
                # Đồng bộ theo PLC không gửi lệnh write
                self._pending_cmd.pop(tag, None)

    _PULSE_HOLD_MS = 200  # thời gian giữ mức True của lệnh xung STOP / T0_Stop_Heat

    def _is_start_checked(self: "StrikeMachine", data: dict, read_ts: float):
        if self._should_ignore_status("START", read_ts):
            return
        if self.ui.start_stop_stacked.currentIndex() == 1 and not data.get("START", False):
            self.ui.stop_start_btn.click()
        elif self.ui.start_stop_stacked.currentIndex() == 0 and data.get("START", False):
            self._recipe_resume = True          # máy đang chạy sẵn (vd. mở lại app) → giữ Skip
            self.ui.start_stop_btn.click()
            self._recipe_resume = False

    def _is_heat_t0_checked(self: "StrikeMachine", data: dict, read_ts: float):
        if self._should_ignore_status("T0_Start_Heat", read_ts):
            return
        if self.ui.heat_t0_stacked.currentIndex() == 1 and not data.get("T0_Start_Heat", False):
            self.ui.heat_off_btn_t0.click()
        elif self.ui.heat_t0_stacked.currentIndex() == 0 and data.get("T0_Start_Heat", False):
            self.ui.heat_on_btn_t0.click()

    _CMD_ACK_TIMEOUT = 10.0  # dự phòng khi không nhận được write_bool_done/failed

    def _mark_cmd(self: "StrikeMachine", tag: str, value: bool):
        """Ghi nhận lệnh bấm nút vừa gửi xuống PLC, chờ PLC Write xác nhận"""
        if self.init_signal:
            return
        self._pending_cmd[tag] = {"value": bool(value), "t_sent": time.perf_counter(), "t_done": None}

    def _on_write_bool_done(self: "StrikeMachine", name: str, value: bool, t_done: float):
        cmd = self._pending_cmd.get(name)
        if cmd is not None and cmd["value"] == value: # Bỏ qua xác nhận của lệnh cũ nếu đã toggle lại giá trị khác
            cmd["t_done"] = t_done

    def _on_write_multi_done(self: "StrikeMachine", group: str, ok: bool):
        if ok:
            self._clear_alarm(f"PLC Save {group}")

    def _on_write_multi_failed(self: "StrikeMachine", group: str, reason: str):
        self.logger.warning("[Main]-[write_multi]: Group %s save failed: %s", group, reason)
        self.disable_btn(group, True)
        self._raise_alarm(f"PLC Save {group}", ALARM_WARNING, f"Ghi thông số Group {group} xuống PLC thất bại")

    def _on_write_bool_failed(self: "StrikeMachine", name: str, value: bool):
        cmd = self._pending_cmd.get(name)
        if cmd is not None and cmd["value"] == value:
            del self._pending_cmd[name]

    def _should_ignore_status(self: "StrikeMachine", tag: str, read_ts: float) -> bool:
        """
        Bỏ qua trạng thái PLC của tag khi lệnh bấm nút chưa được xác nhận
        """
        cmd = self._pending_cmd.get(tag)
        if cmd is None:
            return False

        if cmd["t_done"] is None:
            if time.perf_counter() - cmd["t_sent"] < self._CMD_ACK_TIMEOUT:
                return True
            del self._pending_cmd[tag]
            return False

        if read_ts <= cmd["t_done"]:
            return True

        del self._pending_cmd[tag]
        return False

    def _init_pressure_group_sv_obj(self: "StrikeMachine", list_init_a, list_init_b, list_init_c, list_init_t0):
        for i in range(len(self.list_for_import_a)):
            self.list_for_import_a[i].blockSignals(True)
            self.list_for_import_a[i].setValue(list_init_a[i])
            self.list_for_import_a[i].blockSignals(False)

            self.list_for_import_b[i].blockSignals(True)
            self.list_for_import_b[i].setValue(list_init_b[i])
            self.list_for_import_b[i].blockSignals(False)

            self.list_for_import_c[i].blockSignals(True)
            self.list_for_import_c[i].setValue(list_init_c[i])
            self.list_for_import_c[i].blockSignals(False)   

        for i in range(len(self.list_for_import_t0)):
            self.list_for_import_t0[i].blockSignals(True)
            self.list_for_import_t0[i].setValue(list_init_t0[i])
            self.list_for_import_t0[i].blockSignals(False)

        self._sync_temp_sv_mirror()

    def _sync_temp_sv_mirror(self: "StrikeMachine"):
        """Đồng bộ at_sv / bt_sv / ct_sv theo pressure_sv_X_1 (không phát signal)"""
        for widget_name, (_, mirror_widget) in TEMP_SV_MIRROR.items():
            mirror = getattr(self.ui, mirror_widget)
            mirror.blockSignals(True)
            mirror.setValue(getattr(self.ui, widget_name).value())
            mirror.blockSignals(False)

    def _unblock_import_widgets(self: "StrikeMachine"):
        for obj in self.list_for_import_a + self.list_for_import_b + self.list_for_import_c + self.list_for_import_t0:
            obj.blockSignals(False)
        for mirror_widget in TEMP_SV_REVERSE_MIRROR:
            getattr(self.ui, mirror_widget).blockSignals(False)

    def _read_status_plc(self: "StrikeMachine", connected: bool):
        page = 0 if connected else 1
        if self.ui.sys_state_stacked_wid_40.currentIndex() != page:
            self.ui.sys_state_stacked_wid_40.setCurrentIndex(page)

        if connected == self.plc_read_connection:
            return

        self.plc_read_connection = connected
        if connected:
            self._clear_alarm("PLC Read")

    def _write_status_plc(self: "StrikeMachine", connected: bool):
        page = 0 if connected else 1
        if self.ui.sys_state_stacked_wid_42.currentIndex() != page:
            self.ui.sys_state_stacked_wid_42.setCurrentIndex(page)

        if connected == self.plc_writer_connection:
            return
        self.plc_writer_connection = connected
        if connected:
            self._clear_alarm("PLC Write")
            self._recipe_resync()

    def heating_btn(self: "StrikeMachine", channel: str, checked: bool, btn=None):
        if (not self.plc_writer_connection and not self.init_signal) or not self.ui.start_stop_stacked.currentIndex() == 1:
            if btn is not None:
                btn.blockSignals(True)
                btn.setChecked(False)
                btn.blockSignals(False)
            return

        tag_map = {
            "A":  "P1_Start_Heat",
            "B":  "P2_Start_Heat",
            "C":  "P3_Start_Heat",
        }
        tag = tag_map.get(channel)
        if not tag:
            return
        if not self._recipe_cycle_guard(channel, checked, btn, f"_heating_{channel.lower()}_flag"):
            return

        self._mark_cmd(tag, checked)

        if channel == "A":
            if not self.init_signal:
                if self._heating_a_flag:
                    self._heating_a_flag = False
                else:
                    self.plc_writer_worker.write_bool.emit("P1_Start_Heat", checked)
            self.disable_heat_group(channel, not checked)
            self.logger.info(f"[Main]-[heating_btn]: Group A Heating {'On' if checked else 'Off'}!")

        elif channel == "B":
            if not self.init_signal:
                if self._heating_b_flag:
                    self._heating_b_flag = False
                else:
                    self.plc_writer_worker.write_bool.emit("P2_Start_Heat", checked)
            self.disable_heat_group(channel, not checked)
            self.logger.info(f"[Main]-[heating_btn]: Group B Heating {'On' if checked else 'Off'}!")

        elif channel == "C":
            if not self.init_signal:
                if self._heating_c_flag:
                    self._heating_c_flag = False
                else:
                    self.plc_writer_worker.write_bool.emit("P3_Start_Heat", checked)
            self.disable_heat_group(channel, not checked)
            self.logger.info(f"[Main]-[heating_btn]: Group C Heating {'On' if checked else 'Off'}!")

        self._update_data_btns()

    def heating_btn_t0(self: "StrikeMachine", channel: str, btn=None):
        if (not self.plc_writer_connection and not self.init_signal) or not self.ui.start_stop_stacked.currentIndex() == 1:
            return

        if channel == "T0_On":
            self._mark_cmd("T0_Start_Heat", True)
            self.plc_writer_worker.write_bool.emit("T0_Start_Heat", True)
            self.disable_heat_group(channel, False)
            self.logger.info("[Main]-[heating_btn]: T0 Heating On!")
            self.ui.heat_t0_stacked.setCurrentIndex(1)

        elif channel == "T0_Off":
            self._mark_cmd("T0_Start_Heat", False)
            self.plc_writer_worker.write_pulse.emit("T0_Stop_Heat", self._PULSE_HOLD_MS)
            self.plc_writer_worker.write_bool.emit("T0_Start_Heat", False)
            self.disable_heat_group(channel, True)
            self.logger.info("[Main]-[heating_btn]: T0 Heating Off!")
            self.ui.heat_t0_stacked.setCurrentIndex(0)

        self._update_data_btns()

    def pumping_btn(self: "StrikeMachine", channel: str, checked: bool, btn=None):
        if (not self.plc_writer_connection and not self.init_signal) or not self.ui.start_stop_stacked.currentIndex() == 1:
            if btn is not None:
                btn.blockSignals(True)
                btn.setChecked(False)
                btn.blockSignals(False)
            return

        tag_map = {
            "A": "P1_Start_Pressure",
            "B": "P2_Start_Pressure",
            "C": "P3_Start_Pressure",
        }
        tag = tag_map.get(channel)
        if not tag:
            return
        if not self._recipe_cycle_guard(channel, checked, btn, f"_vacuum_{channel.lower()}_flag"):
            return

        self._mark_cmd(tag, checked)

        try:
            if not self.init_signal:
                if self._vacuum_a_flag and channel == "A":
                    self._vacuum_a_flag = False
                elif self._vacuum_b_flag and channel == "B":
                    self._vacuum_b_flag = False
                elif self._vacuum_c_flag and channel == "C":
                    self._vacuum_c_flag = False
                else:
                    self.plc_writer_worker.write_bool.emit(tag, checked) #type: ignore

            self.disable_pressure_group(channel, not checked)
            self._sv_cycle_state(channel, not checked)

            self.logger.info(
                f"[Main]-[pumping_btn]: Group {channel} Pressure {'On' if checked else 'Off'}!"
            )
        except Exception as e:
            self.logger.error(f"[Main]-[pumping_btn]: Error occurred - {str(e)}")
        finally:
            self._update_data_btns()

    def _any_plc_toggle_on(self: "StrikeMachine") -> bool:
        """True nếu có bất kỳ nút bật/tắt PLC nào (trừ Start/Stop) đang ON"""
        toggle_btns = (
            self.ui.heat_btn_a, self.ui.heat_btn_b, self.ui.heat_btn_c,
            self.ui.vacuum_btn_a, self.ui.vacuum_btn_b, self.ui.vacuum_btn_c,
            self.ui.refuel_btn_a, self.ui.refuel_btn_b, self.ui.refuel_btn_c,
            self.ui.set_cycle_a_btn, self.ui.set_cycle_b_btn, self.ui.set_cycle_c_btn,
        )
        return any(b.isChecked() for b in toggle_btns) or self.ui.heat_t0_stacked.currentIndex() == 1

    def _update_data_btns(self: "StrikeMachine"):
        """Tạm ngắt clear_data_btn khi có nút bật/tắt PLC đang ON (nút trang step luôn bật)"""
        enabled = not self._any_plc_toggle_on()
        self.ui.setup_step_btn.setEnabled(True)
        self.ui.clear_data_btn.setEnabled(enabled)

    def fill_oil_btn(self: "StrikeMachine", channel: str, checked: bool, btn=None):
        if (not self.plc_writer_connection and not self.init_signal) or not self.ui.start_stop_stacked.currentIndex() == 1:
            if btn is not None:
                btn.blockSignals(True)
                btn.setChecked(False)
                btn.blockSignals(False)
            return

        tag_map = {
            "A": "P1_Start_Oil",
            "B": "P2_Start_Oil",
            "C": "P3_Start_Oil",
        }
        tag = tag_map.get(channel)
        if not tag:
            return

        self._mark_cmd(tag, checked)

        try:
            if not self.init_signal:
                if self._oil_a_flag and channel == "A":
                    self._oil_a_flag = False
                elif self._oil_b_flag and channel == "B":
                    self._oil_b_flag = False
                elif self._oil_c_flag and channel == "C":
                    self._oil_c_flag = False
                else:
                    self.plc_writer_worker.write_bool.emit(tag, checked) #type: ignore

            self.disable_oil_group(channel, not checked)
            self._sv_cycle_state(channel, not checked)

            self.logger.info(
                f"[Main]-[fill_oil_btn]: Group {channel} Oil Filling {'On' if checked else 'Off'}!"
            )
        except Exception as e:
            self.logger.error(f"[Main]-[fill_oil_btn]: Error occurred - {str(e)}")
        finally:
            self._update_data_btns()

    def cycle_loop_btn(self: "StrikeMachine", channel: str, checked: bool, btn=None):
        buttons_map = {
            "A": [self.ui.refuel_btn_a, self.ui.vacuum_btn_a],
            "B": [self.ui.refuel_btn_b, self.ui.vacuum_btn_b],
            "C": [self.ui.refuel_btn_c, self.ui.vacuum_btn_c],
        }

        if (not self.plc_writer_connection and not self.init_signal) or \
        any(b.isChecked() for b in buttons_map.get(channel, [])):
            if btn is not None:
                btn.blockSignals(True)
                btn.setChecked(False)
                btn.blockSignals(False)
            return

        tag_map = {
            "A": "P1_BitCountTimes",
            "B": "P2_BitCountTimes",
            "C": "P3_BitCountTimes",
        }
        tag = tag_map.get(channel)
        if not tag:
            return

        self._mark_cmd(tag, checked)

        try:
            if not self.init_signal:
                if self._count_a_flag and channel == "A":
                    self._count_a_flag = False
                elif self._count_b_flag and channel == "B":
                    self._count_b_flag = False
                elif self._count_c_flag and channel == "C":
                    self._count_c_flag = False
                else:
                    self.plc_writer_worker.write_bool.emit(tag, checked) #type: ignore
                if checked:
                    self.reset_cycle_btn(channel)

            self._sv_cycle_state(channel, checked)
            self._set_cycle_state(channel)

            self.logger.info(
                f"[Main]-[cycle_loop_btn]: Group {channel} Auto Repeat {'Off' if checked else 'On'}!"
            )
        except Exception as e:
            self.logger.error(f"[Main]-[cycle_loop_btn]: Error occurred - {str(e)}")
        finally:
            self._update_data_btns()

    def _sv_cycle_state(self: "StrikeMachine", channel, status):
        if channel == "All":
            if self.ui.pressure_sv_a_11.isEnabled() != status:
                self.ui.pressure_sv_a_11.setEnabled(status)
            if self.ui.pressure_sv_b_11.isEnabled() != status:
                self.ui.pressure_sv_b_11.setEnabled(status)
            if self.ui.pressure_sv_c_11.isEnabled() != status:
                self.ui.pressure_sv_c_11.setEnabled(status)
        if channel == "A":
            if self.ui.pressure_sv_a_11.isEnabled() != status:
                self.ui.pressure_sv_a_11.setEnabled(status)
        if channel == "B":
            if self.ui.pressure_sv_b_11.isEnabled() != status:
                self.ui.pressure_sv_b_11.setEnabled(status)
        if channel == "C":
            if self.ui.pressure_sv_c_11.isEnabled() != status:
                self.ui.pressure_sv_c_11.setEnabled(status)

    def _set_cycle_state(self: "StrikeMachine", channel):
        if channel == "All":
            self.ui.stacked_pressure_sv_a_11.setCurrentIndex(1) if self.ui.set_cycle_a_btn.isChecked() else self.ui.stacked_pressure_sv_a_11.setCurrentIndex(0)
            self.ui.stacked_pressure_sv_b_11.setCurrentIndex(1) if self.ui.set_cycle_b_btn.isChecked() else self.ui.stacked_pressure_sv_b_11.setCurrentIndex(0)
            self.ui.stacked_pressure_sv_c_11.setCurrentIndex(1) if self.ui.set_cycle_c_btn.isChecked() else self.ui.stacked_pressure_sv_c_11.setCurrentIndex(0)
        if channel == "A":
            self.ui.stacked_pressure_sv_a_11.setCurrentIndex(1) if self.ui.set_cycle_a_btn.isChecked() else self.ui.stacked_pressure_sv_a_11.setCurrentIndex(0)
        if channel == "B":
            self.ui.stacked_pressure_sv_b_11.setCurrentIndex(1) if self.ui.set_cycle_b_btn.isChecked() else self.ui.stacked_pressure_sv_b_11.setCurrentIndex(0)
        if channel == "C":
            self.ui.stacked_pressure_sv_c_11.setCurrentIndex(1) if self.ui.set_cycle_c_btn.isChecked() else self.ui.stacked_pressure_sv_c_11.setCurrentIndex(0)

    def start_stop_btn(self: "StrikeMachine", channel: str, btn=None):
        try:            
            if not self.plc_writer_connection and not self.init_signal:
                if self._current_lang == "en":
                    title = "Error"
                    content = "PLC not connected!"
                elif self._current_lang == "cn":
                    title = "错误"
                    content = "PLC 未连接!"
                elif self._current_lang == "vn":
                    title = "Lỗi"
                    content = "PLC mất kết nối!"
                ltmessage.error(self, title, content, self._current_lang)  # type: ignore
                return
            
            if channel == "Start":
                # Người dùng nhấn Start và có bảng step → hỏi trước; không đồng ý thì không làm gì.
                # Start do đồng bộ PLC (máy đang chạy sẵn) thì không hỏi.
                if not self._recipe_resume and self.ui.list_step.rowCount() > self._STEP_HEADER_ROWS:
                    reply = ltmessage.question(  # type: ignore
                        self, self._tr("Confirm", "確認", "Xác nhận"),
                        self._tr("A step table is set. Run by step?",
                                 "已設定步驟表。是否依步驟執行？",
                                 "Đang có bảng step. Bạn có muốn chạy theo step không?"),
                        self._current_lang)
                    if reply != ltmessage.Yes:
                        self.logger.info("[Main]-[start_stop_btn]: Start cancelled (run by step declined)")
                        return
                self.ui.sys_state_stacked_wid_39.setCurrentIndex(1)
                self._mark_cmd("START", True)
                self.plc_writer_worker.write_bool.emit("START", True)   # type: ignore
                self.data_table.start()
                self.ui.start_stop_stacked.setCurrentIndex(1)
                self._recipe_start()
                self.logger.info("[Main]-[start_stop_btn]: System On")
            elif channel == "Stop":
                self.ui.sys_state_stacked_wid_39.setCurrentIndex(0)
                self._mark_cmd("START", False)
                self.plc_writer_worker.write_pulse.emit("STOP", self._PULSE_HOLD_MS)  # type: ignore
                self.plc_writer_worker.write_bool.emit("START", False)               # type: ignore
                QTimer.singleShot(150, self._set_off_oil_btn)
                QTimer.singleShot(150, self._set_off_vacuum_btn)
                QTimer.singleShot(150, self._set_off_heating_btn)
                self.data_table.stop()
                self.ui.start_stop_stacked.setCurrentIndex(0)
                self._recipe_stop()
                self._recipe_skip_clear()       # máy dừng → lần Start sau chạy lại theo cycle
                self._update_data_btns()
                self.logger.info("[Main]-[start_stop_btn]: System Off")
        except Exception as e:
            self.logger.error(f"[Main]-[start_stop_btn]: Error occurred - {str(e)}")

    def _set_off_oil_btn(self: "StrikeMachine"):
        self.ui.refuel_btn_a.blockSignals(True)
        self.ui.refuel_btn_b.blockSignals(True)
        self.ui.refuel_btn_c.blockSignals(True)

        self.ui.refuel_btn_a.setChecked(False)
        self.disable_oil_group("A", True)   
        self.ui.refuel_btn_b.setChecked(False)
        self.disable_oil_group("B", True)   
        self.ui.refuel_btn_c.setChecked(False)
        self.disable_oil_group("C", True)
        self._sv_cycle_state("All", True)
        self._update_data_btns()

        self.ui.refuel_btn_a.blockSignals(False)
        self.ui.refuel_btn_b.blockSignals(False)
        self.ui.refuel_btn_c.blockSignals(False)

    def _set_off_vacuum_btn(self: "StrikeMachine"):
        self.ui.vacuum_btn_a.blockSignals(True)
        self.ui.vacuum_btn_b.blockSignals(True)
        self.ui.vacuum_btn_c.blockSignals(True)

        self.ui.vacuum_btn_a.setChecked(False)        
        self.disable_pressure_group("A", True)
        self.ui.vacuum_btn_b.setChecked(False)        
        self.disable_pressure_group("B", True)
        self.ui.vacuum_btn_c.setChecked(False)
        self.disable_pressure_group("C", True)
        self._sv_cycle_state("All", True)
        self._update_data_btns()

        self.ui.vacuum_btn_a.blockSignals(False)
        self.ui.vacuum_btn_b.blockSignals(False)
        self.ui.vacuum_btn_c.blockSignals(False)

    def _set_off_heating_btn(self: "StrikeMachine"):
        self.ui.heat_btn_a.blockSignals(True)
        self.ui.heat_btn_b.blockSignals(True)
        self.ui.heat_btn_c.blockSignals(True)
        self.ui.heat_on_btn_t0.blockSignals(True)
        self.ui.heat_off_btn_t0.blockSignals(True)

        self.ui.heat_btn_a.setChecked(False)        
        self.disable_heat_group("A", True)
        self.ui.heat_btn_b.setChecked(False)        
        self.disable_heat_group("B", True)
        self.ui.heat_btn_c.setChecked(False)        
        self.disable_heat_group("C", True)
        self.ui.heat_t0_stacked.setCurrentIndex(0)
        self.disable_heat_group("T0", True)
        self._update_data_btns()

        self.ui.heat_btn_a.blockSignals(False)
        self.ui.heat_btn_b.blockSignals(False)
        self.ui.heat_btn_c.blockSignals(False)
        self.ui.heat_on_btn_t0.blockSignals(False)
        self.ui.heat_off_btn_t0.blockSignals(False)

    def clear_data_btn(self: "StrikeMachine"):
        if self._any_plc_toggle_on():
            return

        if self._current_lang == "en":
            title = "Clear Data"
            content = "Set all SV to 0?"
        elif self._current_lang == "cn":
            title = "清除数据"
            content = "是否将所有 SV 设为 0?"
        elif self._current_lang == "vn":
            title = "Xoá dữ liệu"
            content = "Đặt toàn bộ SV về 0?"
        reply = ltmessage.question(
            self, title, content, self._current_lang # type: ignore
        )
        if reply == ltmessage.Yes:
            try:
                self.ui.code_display.setText("")
                for i in range(len(self.pressure_a_sv_obj)):
                    self.pressure_a_sv_obj[i].blockSignals(True)
                    self.pressure_b_sv_obj[i].blockSignals(True)
                    self.pressure_c_sv_obj[i].blockSignals(True)
                    
                    self.pressure_a_sv_obj[i].setValue(0) if i != 0 else self.pressure_a_sv_obj[i].setValue(self.for_display_temp(0))
                    self.pressure_b_sv_obj[i].setValue(0) if i != 0 else self.pressure_b_sv_obj[i].setValue(self.for_display_temp(0))
                    self.pressure_c_sv_obj[i].setValue(0) if i != 0 else self.pressure_c_sv_obj[i].setValue(self.for_display_temp(0))
                    
                    self.pressure_a_sv_obj[i].blockSignals(False)
                    self.pressure_b_sv_obj[i].blockSignals(False)
                    self.pressure_c_sv_obj[i].blockSignals(False)
                    
                for i in range(len(self.temp_sv_obj)):
                    self.temp_sv_obj[i].blockSignals(True)
                    self.temp_sv_obj[i].setValue(self.for_display_temp(0))
                    self.temp_sv_obj[i].blockSignals(False)
                for i in range(len(self.temp_h_alm_obj)):
                    self.temp_h_alm_obj[i].blockSignals(True)
                    self.temp_h_alm_obj[i].setValue(self.for_display_temp(0))
                    self.temp_h_alm_obj[i].blockSignals(False)

                for i in range(len(self.temp_l_alm_obj)):
                    self.temp_l_alm_obj[i].blockSignals(True)
                    self.temp_l_alm_obj[i].setValue(self.for_display_temp(0))
                    self.temp_l_alm_obj[i].blockSignals(False)
                for i in range(len(self.temp_offset_obj)):
                    self.temp_offset_obj[i].blockSignals(True)
                    self.temp_offset_obj[i].setValue(self.for_display_temp(0))
                    self.temp_offset_obj[i].blockSignals(False)
                items_a = [
                    self.plc_writer_worker.get_item("P1_CountTimes", self.list_for_import_a[0].value()),    # type: ignore
                    self.plc_writer_worker.get_item("P1_Oil_Start_Time", self.list_for_import_a[1].value()),    # type: ignore
                    self.plc_writer_worker.get_item("P1_Oil_End_Time", self.list_for_import_a[2].value()),  # type: ignore
                    self.plc_writer_worker.get_item("P1_Air_FillingTime", self.list_for_import_a[3].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P1_Air_HoldingTime", self.list_for_import_a[4].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P1_Air_ReleaseTime", self.list_for_import_a[5].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P1_PressureSetting", self.list_for_import_a[6].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P1_TemperatureSetting", self.cal_fah_to_cel(self.list_for_import_a[7].value())),    # type: ignore
                    self.plc_writer_worker.get_item("P1_TempLimitHIGH", self.cal_fah_to_cel(self.list_for_import_a[8].value())), # type: ignore
                    self.plc_writer_worker.get_item("P1_TempLimitLOW", self.cal_fah_to_cel(self.list_for_import_a[9].value())),  # type: ignore
                    self.plc_writer_worker.get_item("P1_Temp1Offset", self.cal_fah_to_cel(self.list_for_import_a[10].value())),  # type: ignore
                    self.plc_writer_worker.get_item("P1_Temp2Offset", self.cal_fah_to_cel(self.list_for_import_a[11].value())),  # type: ignore
                    self.plc_writer_worker.get_item("P1_Temp3Offset", self.cal_fah_to_cel(self.list_for_import_a[12].value()))   # type: ignore
                ]
                items_b = [
                    self.plc_writer_worker.get_item("P2_CountTimes", self.list_for_import_b[0].value()),    # type: ignore
                    self.plc_writer_worker.get_item("P2_Oil_Start_Time", self.list_for_import_b[1].value()),    # type: ignore
                    self.plc_writer_worker.get_item("P2_Oil_End_Time", self.list_for_import_b[2].value()),  # type: ignore
                    self.plc_writer_worker.get_item("P2_Air_FillingTime", self.list_for_import_b[3].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P2_Air_HoldingTime", self.list_for_import_b[4].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P2_Air_ReleaseTime", self.list_for_import_b[5].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P2_PressureSetting", self.list_for_import_b[6].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P2_TemperatureSetting", self.cal_fah_to_cel(self.list_for_import_b[7].value())),    # type: ignore
                    self.plc_writer_worker.get_item("P2_TempLimitHIGH", self.cal_fah_to_cel(self.list_for_import_b[8].value())), # type: ignore
                    self.plc_writer_worker.get_item("P2_TempLimitLOW", self.cal_fah_to_cel(self.list_for_import_b[9].value())),  # type: ignore
                    self.plc_writer_worker.get_item("P2_Temp1Offset", self.cal_fah_to_cel(self.list_for_import_b[10].value())),  # type: ignore
                    self.plc_writer_worker.get_item("P2_Temp2Offset", self.cal_fah_to_cel(self.list_for_import_b[11].value())),  # type: ignore
                    self.plc_writer_worker.get_item("P2_Temp3Offset", self.cal_fah_to_cel(self.list_for_import_b[12].value()))   # type: ignore
                ]
                items_c = [
                    self.plc_writer_worker.get_item("P3_CountTimes", self.list_for_import_c[0].value()),    # type: ignore
                    self.plc_writer_worker.get_item("P3_Oil_Start_Time", self.list_for_import_c[1].value()),    # type: ignore
                    self.plc_writer_worker.get_item("P3_Oil_End_Time", self.list_for_import_c[2].value()),  # type: ignore
                    self.plc_writer_worker.get_item("P3_Air_FillingTime", self.list_for_import_c[3].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P3_Air_HoldingTime", self.list_for_import_c[4].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P3_Air_ReleaseTime", self.list_for_import_c[5].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P3_PressureSetting", self.list_for_import_c[6].value()),   # type: ignore
                    self.plc_writer_worker.get_item("P3_TemperatureSetting", self.cal_fah_to_cel(self.list_for_import_c[7].value())),    # type: ignore
                    self.plc_writer_worker.get_item("P3_TempLimitHIGH", self.cal_fah_to_cel(self.list_for_import_c[8].value())), # type: ignore
                    self.plc_writer_worker.get_item("P3_TempLimitLOW", self.cal_fah_to_cel(self.list_for_import_c[9].value())),  # type: ignore
                    self.plc_writer_worker.get_item("P3_Temp1Offset", self.cal_fah_to_cel(self.list_for_import_c[10].value())),  # type: ignore
                    self.plc_writer_worker.get_item("P3_Temp2Offset", self.cal_fah_to_cel(self.list_for_import_c[11].value())),  # type: ignore
                    self.plc_writer_worker.get_item("P3_Temp3Offset", self.cal_fah_to_cel(self.list_for_import_c[12].value()))   # type: ignore
                ]
                items_t0 = [
                    self.plc_writer_worker.get_item("T0_TemperatureSetting", self.cal_fah_to_cel(self.list_for_import_t0[0].value())),   # type: ignore
                    self.plc_writer_worker.get_item("T0_TempLimitHIGH", self.cal_fah_to_cel(self.list_for_import_t0[1].value())),    # type: ignore
                    self.plc_writer_worker.get_item("T0_TempLimitLOW", self.cal_fah_to_cel(self.list_for_import_t0[2].value())), # type: ignore
                    self.plc_writer_worker.get_item("T0_TempOffset", self.cal_fah_to_cel(self.list_for_import_t0[3].value()))    # type: ignore
                ]
                self.plc_writer_worker.write_multi.emit(items_a, "A")   # type: ignore
                self.plc_writer_worker.write_multi.emit(items_b, "B")   # type: ignore
                self.plc_writer_worker.write_multi.emit(items_c, "C")   # type: ignore
                self.plc_writer_worker.write_multi.emit(items_t0, "T0") # type: ignore

                if self.plc_writer_connection:
                    if self.ui.set_cycle_a_btn.isChecked():
                        self.ui.set_cycle_a_btn.click()
                    if self.ui.set_cycle_b_btn.isChecked():
                        self.ui.set_cycle_b_btn.click()
                    if self.ui.set_cycle_c_btn.isChecked():
                        self.ui.set_cycle_c_btn.click()
                    self.disable_btn("A", False)
                    self.disable_btn("B", False)
                    self.disable_btn("C", False)
                    self.disable_btn("T0", False)
            except Exception as e:
                if self._current_lang == "en":
                    title = "Error"
                    content = f"Failed to clear data: {e}"
                elif self._current_lang == "cn":
                    title = "错误"
                    content = f"数据清除失败: {e}"
                elif self._current_lang == "vn":
                    title = "Lỗi"
                    content = f"Không thể xoá dữ liệu: {e}"
                ltmessage.error(self, title, content, self._current_lang) # type: ignore

    def _clear_group(self: "StrikeMachine", channel: str):
        cfg = CLEAR_GROUP_CONFIG[channel]
        guard_widgets = [getattr(self.ui, name) for name in cfg["guard_widgets"]]
        if any(btn.isChecked() for btn in guard_widgets):
            return

        all_import_widgets = self.list_for_import_a + self.list_for_import_b + self.list_for_import_c
        try:
            for obj in all_import_widgets:
                obj.blockSignals(True)

            for widget in getattr(self, cfg["pressure_sv_obj"]):
                widget.blockSignals(True)
                widget.setValue(0)
                widget.blockSignals(False)

            temp_widget = self.temp_sv_obj[cfg["temp_sv_index"]]
            temp_widget.blockSignals(True)
            temp_widget.setValue(0)
            temp_widget.blockSignals(False)

            list_import = getattr(self, cfg["list_import"])
            prefix = cfg["plc_prefix"]
            items = [
                self.plc_writer_worker.get_item(f"{prefix}_{tag}", list_import[i].value())
                for i, tag in enumerate(CLEAR_GROUP_PLC_TAGS)
            ]
            self.plc_writer_worker.write_multi.emit(items, channel)

            for obj in all_import_widgets:
                obj.blockSignals(False)

            if self.plc_writer_connection:
                self.disable_btn(channel, False)
        except Exception as e:
            self.logger.error(f"Failed to clear {channel} data: {e}")
            for obj in all_import_widgets:
                obj.blockSignals(False)

    def clear_group_a_btn(self: "StrikeMachine"): self._clear_group("A")

    def clear_group_b_btn(self: "StrikeMachine"): self._clear_group("B")

    def clear_group_c_btn(self: "StrikeMachine"): self._clear_group("C")

    def reset_cycle_btn(self: "StrikeMachine", channel):
        try:
            if channel == "A":
                self.plc_writer_worker.write_value.emit("P1_Number_Test_Times", 0) if self.plc_writer_connection else None #type: ignore
                if self.plc_writer_connection:
                    self.logger.info(f"[Main]-[reset_cycle_a_btn]: Total A Cycle: {self.ui.cycle_a_displ_3.value()}")
                else:
                    self.logger.info(f"[Main]-[reset_cycle_a_btn]: Cannot set Total A Cycle")
            if channel == "B":
                self.plc_writer_worker.write_value.emit("P2_Number_Test_Times", 0) if self.plc_writer_connection else None #type: ignore
                if self.plc_writer_connection:
                    self.logger.info(f"[Main]-[reset_cycle_b_btn]: Total B Cycle: {self.ui.cycle_b_displ_3.value()}")
                else:
                    self.logger.info(f"[Main]-[reset_cycle_b_btn]: Cannot set Total B Cycle")
            if channel == "C":
                self.plc_writer_worker.write_value.emit("P3_Number_Test_Times", 0) if self.plc_writer_connection else None #type: ignore
                if self.plc_writer_connection:
                    self.logger.info(f"[Main]-[reset_cycle_c_btn]: Total C Cycle: {self.ui.cycle_c_displ_3.value()}")
                else:
                    self.logger.info(f"[Main]-[reset_cycle_c_btn]: Cannot set Total C Cycle")
        except Exception as e:
            self.logger.error(f"[Main]-[reset_cycle_btn]: Error occurred - {str(e)}")

    def cmd_btn(self: "StrikeMachine"):
        try:
            if self._is_console_running():
                self._bring_console_to_front()
                return

            self._cleanup_console()

            flag_path = os.path.join(tempfile.gettempdir(), "sm_force_quit.flag")
            if os.path.exists(flag_path):
                os.remove(flag_path)

            if getattr(sys, 'frozen', False):
                cmd = [os.path.join(os.path.dirname(sys.executable), "cmd.exe")]
            else:
                pythonw = sys.executable.replace("python.exe", "pythonw.exe")
                cmd = [pythonw, "-u", os.path.join(os.path.dirname(os.path.dirname(__file__)), "widgets", "console_window.py")]

            creationflags = subprocess.CREATE_BREAKAWAY_FROM_JOB if os.name == 'nt' else 0

            self._console_process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                creationflags=creationflags,
                start_new_session=True
            )
            self._console_stdin_lock = threading.Lock()
            self._attach_log_handler()   # gán log vào lần này
            self._start_console_query_reader()

            if not hasattr(self, '_watch_timer'):
                self._watch_timer = QTimer(self)
                self._watch_timer.timeout.connect(self._watch_console_process)
            self._watch_timer.start(500)

        except Exception as e:
            self.logger.error(f"[cmd_btn] Error: {e}", exc_info=True)
