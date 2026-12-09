"""Khoá/mở các nhóm điều khiển (oil, pressure, heat, nút).

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class UiStateMixin:
    # Ô SV (pressure/temp/offset/alarm) KHÔNG bị khoá ở bất kỳ chế độ nào → các hàm dưới
    # không còn setEnabled ô SV; giữ hàm (và tham số) để các chỗ gọi cũ không phải sửa.
    def disable_oil_group(self: "StrikeMachine", channel, status):
        """Trước đây khoá ô SV dầu khi chạy — nay luôn cho chỉnh."""
        return

    def disable_pressure_group(self: "StrikeMachine", channel, status):
        """Chỉ khoá nút chọn chế độ lặp (set_cycle_x_btn) khi chạy; ô SV luôn cho chỉnh."""
        btn = {"A": self.ui.set_cycle_a_btn,
               "B": self.ui.set_cycle_b_btn,
               "C": self.ui.set_cycle_c_btn}.get(channel)
        if btn is not None:
            btn.setEnabled(status)

    def disable_heat_group(self: "StrikeMachine", channel, status):
        """Trước đây khoá ô SV nhiệt khi gia nhiệt — nay luôn cho chỉnh."""
        return

    def disable_btn(self: "StrikeMachine", channel, status):
        # print(channel, status)
        if channel == "A":  
            self.ui.refuel_btn_a.setEnabled(status)
            self.ui.vacuum_btn_a.setEnabled(status)
            self.ui.heat_btn_a.setEnabled(status)
            return

        elif channel == "B":
            self.ui.refuel_btn_b.setEnabled(status)
            self.ui.vacuum_btn_b.setEnabled(status)
            self.ui.heat_btn_b.setEnabled(status)
            return

        elif channel == "C":
            self.ui.refuel_btn_c.setEnabled(status)
            self.ui.vacuum_btn_c.setEnabled(status)
            self.ui.heat_btn_c.setEnabled(status)
            return
        
        elif channel in ("T0", "T0_On", "T0_Off"):
            self.ui.heat_on_btn_t0.setEnabled(status)
            self.ui.heat_off_btn_t0.setEnabled(status)
