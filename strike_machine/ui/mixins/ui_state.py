"""Khoá/mở các nhóm điều khiển (oil, pressure, heat, nút)."""
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class UiStateMixin:
    # Ô SV luôn cho chỉnh ở mọi chế độ; giữ các hàm (và tham số) dưới đây cho nơi gọi cũ.
    def disable_oil_group(self: "StrikeMachine", channel, status):
        """Không còn khoá ô SV dầu khi chạy."""
        return

    def disable_pressure_group(self: "StrikeMachine", channel, status):
        """Khi chạy chỉ khoá nút chọn chế độ lặp (set_cycle_x_btn)."""
        btn = {"A": self.ui.set_cycle_a_btn,
               "B": self.ui.set_cycle_b_btn,
               "C": self.ui.set_cycle_c_btn}.get(channel)
        if btn is not None:
            btn.setEnabled(status)

    def disable_heat_group(self: "StrikeMachine", channel, status):
        """Không còn khoá ô SV nhiệt khi gia nhiệt."""
        return

    def disable_btn(self: "StrikeMachine", channel, status):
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
