"""Lọc dữ liệu theo nhóm và hiển thị giá trị hiện tại P1..P3.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import time

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class DisplayMixin:
    def _data_group_filter(self: "StrikeMachine", list_group_a_recv, list_group_b_recv, list_group_c_recv):
        groups_recv = [list_group_a_recv, list_group_b_recv, list_group_c_recv]
        if not all(isinstance(g, list) for g in groups_recv):
            return

        pv_avg = sum(g[1] for g in groups_recv) / 3

        group_ui_map = [
            ("pressure_pv_a", list_group_a_recv),
            ("pressure_pv_b", list_group_b_recv),
            ("pressure_pv_c", list_group_c_recv),
        ]

        for prefix, data in group_ui_map:
            getattr(self.ui, f"{prefix}_2").setValue(self.for_display_temp(data[2]))
            getattr(self.ui, f"{prefix}_3").setValue(self.for_display_temp(data[3]))
            getattr(self.ui, f"{prefix}_4").setValue(self.for_display_temp(data[4]))
            getattr(self.ui, f"{prefix}_5").setValue(data[0])
            getattr(self.ui, f"{prefix}_12").setValue(data[5])

        btn_map = [
            ("Group A", list_group_a_recv, "heat_btn_a", "vacuum_btn_a"),
            ("Group B", list_group_b_recv, "heat_btn_b", "vacuum_btn_b"),
            ("Group C", list_group_c_recv, "heat_btn_c", "vacuum_btn_c"),
        ]

        active_groups = [
            (label, data)
            for label, data, heat_btn, vacuum_btn in btn_map
            if getattr(self.ui, heat_btn).isChecked() or getattr(self.ui, vacuum_btn).isChecked()
        ]

        if not active_groups:
            return

        now = time.time()
        if now - self._last_history_time < self.ui.table_write_cycle.value():
            return

        self._last_history_time = now

        history_groups = [
            {
                "group": label,
                "pressure": data[0],
                "temp": self.for_display_temp(pv_avg),
                "front": self.for_display_temp(data[2]),
                "mid":   self.for_display_temp(data[3]),
                "end":   self.for_display_temp(data[4]),
            }
            for label, data in active_groups
        ]

        self.add_row_to_list_history(self._product_code(), history_groups)

    def _t0_input_heat_filter(self: "StrikeMachine", list_t0_input_recv):
        if not list_t0_input_recv[1]:
            self.ui.i_o_group_1_switch_1.setCurrentIndex(1)
            if list_t0_input_recv[0]:
                self.ui.i_o_group_1_switch_1.setCurrentIndex(0)

    @staticmethod
    def _apply_switch(pairs, data: dict):
        for tag, obj in pairs:
            obj.setCurrentIndex(int(bool(data.get(tag, False))))

    def _heat_data_filter(self: "StrikeMachine", data: dict):
        """Out_Heat0..3 -> switch 1, 2, 6, 10"""
        self._apply_switch(self.io_heat_obj, data)

    def _valve_data_filter(self: "StrikeMachine", data: dict):
        """Out_Valve1..3-IN/OUT -> switch 3, 7, 11
        0 (off): IN = OUT = False | 1 (on): IN = True | 2 (wait): OUT = True"""
        for tag_in, tag_out, obj in self.io_valve_obj:
            if data.get(tag_in, False):
                idx = 1
            elif data.get(tag_out, False):
                idx = 2
            else:
                idx = 0
            obj.setCurrentIndex(idx)

    def _oil_data_filter(self: "StrikeMachine", data: dict):
        """Out_Valve1..3-OIL -> switch 4, 8, 12"""
        self._apply_switch(self.io_oil_obj, data)

    def _cycle_btn_filter(self: "StrikeMachine"):
        """Trạng thái nút cycle A/B/C -> switch 5, 9, 13"""
        for btn, obj in self.io_cycle_obj:  
            obj.setCurrentIndex(int(btn.isChecked()))

    def _serial_data_filter(self: "StrikeMachine", values, objs, last: list):
        """objs: widget của 1 group đồng hồ, last: cache giá trị đã hiển thị của group đó."""
        for i, (obj, value) in enumerate(zip(objs, values)):
            v = round(value, 2)
            if v != last[i]:
                obj.setValue(value)
                last[i] = v

    def _group_a_data_filter(self: "StrikeMachine", list_group_a_recv):
        try:
            for i, val_a in enumerate(list_group_a_recv):
                v = round(val_a if i >= 3 else self.for_display_temp(val_a), 2)
                self.pressure_a_pv_obj[i].setValue(v)
        except Exception as e:
            self.logger.error("A err: %s", e)

    def _group_b_data_filter(self: "StrikeMachine", list_group_b_recv):
        try:
            for i, val_b in enumerate(list_group_b_recv):
                v = round(val_b if i >= 3 else self.for_display_temp(val_b), 2)
                self.pressure_b_pv_obj[i].setValue(v)
        except Exception as e:
            self.logger.error("B err: %s", e)

    def _group_c_data_filter(self: "StrikeMachine", list_group_c_recv):
        try:
            for i, val_c in enumerate(list_group_c_recv):
                v = round(val_c if i >= 3 else self.for_display_temp(val_c), 2)
                self.pressure_c_pv_obj[i].setValue(v)
        except Exception as e:
            self.logger.error("C err: %s", e)

    def _t0_data_filter(self: "StrikeMachine", list_group_t0_recv):
        v = round(self.for_display_temp(list_group_t0_recv[0]), 2)
        if v != self._last_t0_pv:
            self.temp_pv_obj[0].setValue(v)
            self._last_t0_pv = v

    def _current_temp_display_P1(self: "StrikeMachine", list_temp_a_recv):
        try:
            for i, val_a in enumerate(list_temp_a_recv):
                if val_a != self._last_cur_temp_a[i]:
                    val_a = round(self.for_display_temp(val_a), 1)
                    self.current_temp_a_pv_obj[i].setValue(val_a)
                    self._last_cur_temp_a[i] = val_a
        except Exception as e:
            self.logger.error("A Temperature Display err: %s", e)

    def _current_temp_display_P2(self: "StrikeMachine", list_temp_b_recv):
        try:
            for i, val_b in enumerate(list_temp_b_recv):
                if val_b != self._last_cur_temp_b[i]:
                    val_b = round(self.for_display_temp(val_b), 1)
                    self.current_temp_b_pv_obj[i].setValue(val_b)
                    self._last_cur_temp_b[i] = val_b
        except Exception as e:
            self.logger.error("B Temperature Display err: %s", e)

    def _current_temp_display_P3(self: "StrikeMachine", list_temp_c_recv):
        try:
            for i, val_c in enumerate(list_temp_c_recv):
                if val_c != self._last_cur_temp_c[i]:
                    val_c = round(self.for_display_temp(val_c), 1)
                    self.current_temp_c_pv_obj[i].setValue(val_c)
                    self._last_cur_temp_c[i] = val_c
        except Exception as e:
            self.logger.error("C Temperature Display err: %s", e)

    def _current_pressure_display_P1(self: "StrikeMachine", list_pressure_a_recv):
        try:
            for i, val_a in enumerate(list_pressure_a_recv):
                if val_a != self._last_cur_pressure_a[i]:
                    val_a = round(val_a, 2)
                    self.current_pressure_a_pv_obj[i].setValue(val_a)
                    self._last_cur_pressure_a[i] = val_a
        except Exception as e:
            self.logger.error("A Pressure Display err: %s", e)

    def _current_pressure_display_P2(self: "StrikeMachine", list_pressure_b_recv):
        try:
            for i, val_b in enumerate(list_pressure_b_recv):
                if val_b != self._last_cur_pressure_b[i]:
                    val_b = round(val_b, 2)
                    self.current_pressure_b_pv_obj[i].setValue(val_b)
                    self._last_cur_pressure_b[i] = val_b
        except Exception as e:
            self.logger.error("B Pressure Display err: %s", e)

    def _current_pressure_display_P3(self: "StrikeMachine", list_pressure_c_recv):
        try:
            for i, val_c in enumerate(list_pressure_c_recv):
                if val_c != self._last_cur_pressure_c[i]:
                    val_c = round(val_c, 2)
                    self.current_pressure_c_pv_obj[i].setValue(val_c)
                    self._last_cur_pressure_c[i] = val_c
        except Exception as e:
            self.logger.error("C Pressure Display err: %s", e)

    def _current_cycle_display_P1(self: "StrikeMachine", list_cycle_a_recv):
        try:
            for i, val_a in enumerate(list_cycle_a_recv):
                if val_a != self._last_cur_cycle_a[i]:
                    val_a = round(val_a, 2)
                    self.current_cycle_a_pv_obj[i].setValue(val_a)
                    self._last_cur_cycle_a[i] = val_a
        except Exception as e:
            self.logger.error("A Cycle Display err: %s", e)

    def _current_cycle_display_P2(self: "StrikeMachine", list_cycle_b_recv):
        try:
            for i, val_b in enumerate(list_cycle_b_recv):
                if val_b != self._last_cur_cycle_b[i]:
                    val_b = round(val_b, 2)
                    self.current_cycle_b_pv_obj[i].setValue(val_b)
                    self._last_cur_cycle_b[i] = val_b
        except Exception as e:
            self.logger.error("B Cycle Display err: %s", e)

    def _current_cycle_display_P3(self: "StrikeMachine", list_cycle_c_recv):
        try:
            for i, val_c in enumerate(list_cycle_c_recv):
                if val_c != self._last_cur_cycle_c[i]:
                    val_c = round(val_c, 2)
                    self.current_cycle_c_pv_obj[i].setValue(val_c)
                    self._last_cur_cycle_c[i] = val_c
        except Exception as e:
            self.logger.error("C Cycle Display err: %s", e)

    def _set_cycle_time_unit(self: "StrikeMachine", list_cycle_recv):
        for i, (displ_obj, val) in enumerate(zip(
            [self.ui.cycle_a_displ_3,  self.ui.cycle_b_displ_3,  self.ui.cycle_c_displ_3],
            list_cycle_recv
        )):
            if val != self._last_cycle[i]:
                displ_obj.setValue(val)
                self._last_cycle[i] = val

    def _at_data_filter(self: "StrikeMachine", list_group_at_recv):
        v = round(self.for_display_temp(
            list_group_at_recv[0]), 2)
        if v != self._last_at:
            self.ui.at_pv.setValue(v)
            self._last_at = v

    def _bt_data_filter(self: "StrikeMachine", list_group_bt_recv):
        v = round(self.for_display_temp(
            list_group_bt_recv[0]), 2)
        if v != self._last_bt:
            self.ui.bt_pv.setValue(v)
            self._last_bt = v

    def _ct_data_filter(self: "StrikeMachine", list_group_ct_recv):
        v = round(self.for_display_temp(
            list_group_ct_recv[0]), 2)
        if v != self._last_ct:
            self.ui.ct_pv.setValue(v)
            self._last_ct = v

    def _tube_data_filter(self: "StrikeMachine", data: dict):
        """Px_Current_TempHeater -> at/bt/ct_tube_pv"""
        for tag, obj in zip(("P1_Current_TempHeater", "P2_Current_TempHeater", "P3_Current_TempHeater"),
                            self.tube_pv_obj):
            if tag in data:
                obj.setValue(round(self.for_display_temp(float(data[tag])), 2))
