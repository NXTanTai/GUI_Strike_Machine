"""Đồng hồ và tổng thời gian chạy máy (Total Run Time).

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import time
from PySide6.QtCore import QDateTime
from strike_machine.utils.timefmt import fmt_hm, fmt_hms

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class RuntimeMixin:
    def update_clock(self: "StrikeMachine"):
        now = QDateTime.currentDateTime()
        sec = now.toSecsSinceEpoch()
        if sec != self._last_clock_s:          # chỉ vẽ lại khi sang giây mới
            self._last_clock_s = sec
            self.ui.date_displ.setDateTime(now)

    # ---------------- Run time / Heat up time ----------------
    _RUN_TIME_SAVE_S = 60      # chu kỳ lưu Total Run Time vào settings.ini

    _HEAT_UP_TOL_C = 1.0       # coi như đạt nhiệt khi PV >= SV - sai số (°C)

    def _init_run_time(self: "StrikeMachine"):
        """Khởi tạo bộ đếm thời gian chạy máy và thời gian gia nhiệt."""
        self._total_run_s = self.app_settings.value("total_run_time_s", 0, type=int)  # type: ignore
        self._run_start = None          # time.monotonic() lúc nhấn Start, None khi đang Stop
        self._since_start_s = 0
        self._last_run_save = time.monotonic()
        # T0 (Heat Up Time chung), A, B, C: [mốc bắt đầu gia nhiệt, đã đạt nhiệt, số giây hiển thị]
        self._heat_up = {k: [None, False, 0] for k in ("T0", "A", "B", "C")}
        self.ui.total_run_time_val.setText(fmt_hm(self._total_run_s))

    def _save_run_time(self: "StrikeMachine"):
        total = self._total_run_s
        if self._run_start is not None:
            total += int(time.monotonic() - self._run_start)
        self.app_settings.setValue("total_run_time_s", total)
        self._last_run_save = time.monotonic()

    def _update_run_time(self: "StrikeMachine"):
        try:
            now = time.monotonic()
            running = self.ui.start_stop_stacked.currentIndex() == 1

            # Cur.Run Time: đếm từ lúc Start, giữ nguyên giá trị khi Stop
            if running and self._run_start is None:
                self._run_start = now
            elif not running and self._run_start is not None:
                self._total_run_s += int(now - self._run_start)
                self._run_start = None
                self._save_run_time()
            if self._run_start is not None:
                self._since_start_s = int(now - self._run_start)
                if now - self._last_run_save >= self._RUN_TIME_SAVE_S:
                    self._save_run_time()

            def _set(widget, text):             # tick 250 ms -> chỉ setText khi chữ đổi
                if widget.text() != text:
                    widget.setText(text)

            total_s = self._total_run_s + (self._since_start_s if self._run_start is not None else 0)
            _set(self.ui.total_run_time_val, fmt_hm(total_s))
            _set(self.ui.since_start_time_val, fmt_hms(self._since_start_s))

            # Heat Up Time: đếm từ lúc bật gia nhiệt đến khi nhiệt độ PV đạt Temp Setting
            with self._data_lock:
                actual = dict(self.actual_data)
                inp = dict(self.input_data)

            def _f(tag):
                v = actual.get(tag, inp.get(tag))
                return None if v is None else float(v)

            groups = (
                ("T0", self.ui.heat_t0_stacked.currentIndex() == 1, ("T0_Current_Temp",),
                 "T0_TemperatureSetting", self.ui.heat_up_time_val),
                ("A", self.ui.heat_btn_a.isChecked(), ("P1_Current_Temp1", "P1_Current_Temp2", "P1_Current_Temp3"),
                 "P1_TemperatureSetting", self.ui.a_heat_up_time_val),
                ("B", self.ui.heat_btn_b.isChecked(), ("P2_Current_Temp1", "P2_Current_Temp2", "P2_Current_Temp3"),
                 "P2_TemperatureSetting", self.ui.b_heat_up_time_val),
                ("C", self.ui.heat_btn_c.isChecked(), ("P3_Current_Temp1", "P3_Current_Temp2", "P3_Current_Temp3"),
                 "P3_TemperatureSetting", self.ui.c_heat_up_time_val),
            )
            for key, heating, pv_tags, sv_tag, widget in groups:
                state = self._heat_up[key]
                if not heating:
                    state[0] = None             # tắt gia nhiệt -> giữ giá trị cuối, lần bật sau đếm lại
                else:
                    if state[0] is None:
                        state[0], state[1], state[2] = now, False, 0
                    if not state[1]:
                        state[2] = int(now - state[0])
                        pvs = [_f(t) for t in pv_tags]
                        sv = _f(sv_tag)
                        if sv and sv > 0 and all(p is not None for p in pvs) \
                                and min(pvs) >= sv - self._HEAT_UP_TOL_C:  # type: ignore
                            state[1] = True     # đã đạt nhiệt -> dừng đếm
                _set(widget, fmt_hms(state[2]))
        except Exception as e:
            self.logger.error(f"[Main]-[_update_run_time]: Error occurred - {str(e)}")
