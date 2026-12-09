"""Biểu đồ nhiệt độ/áp suất: tạo, vẽ, phóng to, đổi đơn vị.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFont
from strike_machine.ui.widgets.charts import CustomChartWidget

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class ChartsMixin:
    def _update_all_charts(self: "StrikeMachine"):
        self.update_chart_temp()
        self.update_chart_pressure()

    def _render_all_charts(self: "StrikeMachine") -> None:
        """
        Render tuần tự 4 chart trong 1 lần gọi.
        """
        if self._charts_paused:
            return
        # t0 = time.perf_counter()

        self.chart_temp._render_frame()
        self.chart_pressure_a._render_frame()
        self.chart_pressure_b._render_frame()
        self.chart_pressure_c._render_frame()

    def _create_charts(self: "StrikeMachine"):
        font = QFont("Segoe UI", 15)
        font.setWeight(QFont.Weight.Bold)

        # Chart Nhiệt độ (Furnace)
        self.chart_temp = CustomChartWidget(
            title="Furnace",
            num_temp=2,
            num_pressure=0,
            temp_label="Temperature (°C)",
            pressure_label="",
            temp_range=(0, 50),
            pressure_range=(0, 0),
            max_seconds=30,
            chart_font=font
        )

        # Chart Group A
        self.chart_pressure_a = CustomChartWidget(
            title="Group A",
            num_temp=4,
            num_pressure=2,
            temp_label="Temperature (°C)",
            pressure_label="Pressure (bar)",
            temp_range=(0, 50),
            pressure_range=(0, 15),
            max_seconds=30,
            chart_font=font
        )

        # Chart Group B
        self.chart_pressure_b = CustomChartWidget(
            title="Group B",
            num_temp=4,
            num_pressure=2,
            temp_label="Temperature (°C)",
            pressure_label="Pressure (bar)",
            temp_range=(0, 50),
            pressure_range=(0, 15),
            max_seconds=30,
            chart_font=font
        )

        # Chart Group C
        self.chart_pressure_c = CustomChartWidget(
            title="Group C",
            num_temp=4,
            num_pressure=2,
            temp_label="Temperature (°C)",
            pressure_label="Pressure (bar)",
            temp_range=(0, 50),
            pressure_range=(0, 15),
            max_seconds=30,
            chart_font=font
        )

        self.chart_temp.btn_setting.clicked.connect(self.temperature_page_btn)
        self.chart_pressure_a.btn_setting.clicked.connect(self.ui.home_page_btn.click)
        self.chart_pressure_b.btn_setting.clicked.connect(self.ui.home_page_btn.click)
        self.chart_pressure_c.btn_setting.clicked.connect(self.ui.home_page_btn.click)

        self.ui.card_temperature.addWidget(self.chart_temp)
        self.ui.card_pressure_1.addWidget(self.chart_pressure_a)
        self.ui.card_pressure_2.addWidget(self.chart_pressure_b)
        self.ui.card_pressure_3.addWidget(self.chart_pressure_c)
        self._chart_frames = [
            self.ui.card_temperature.parentWidget(),   # frame chứa chart_temp
            self.ui.card_pressure_1.parentWidget(),    # frame chứa chart_pressure_a
            self.ui.card_pressure_2.parentWidget(),    # frame chứa chart_pressure_b
            self.ui.card_pressure_3.parentWidget(),    # frame chứa chart_pressure_c
        ]

        charts = [self.chart_temp, self.chart_pressure_a,
                self.chart_pressure_b, self.chart_pressure_c]

        for idx, chart in enumerate(charts):
            chart.clicked.connect(lambda i=idx: self._toggle_chart_frame(i))

        self._maximized_chart_idx = -1
        QTimer.singleShot(100, self._save_grid_rects)
        self._chart_layouts = [
            self.ui.card_temperature,
            self.ui.card_pressure_1,
            self.ui.card_pressure_2,
            self.ui.card_pressure_3,
        ]

    def _save_grid_rects(self: "StrikeMachine"):
        rects = [f.geometry() for f in self._chart_frames]
        if all(r.width() > 0 and r.height() > 0 for r in rects):
            self._grid_rects = rects
            # print("Grid rects saved:", rects)
        else:
            QTimer.singleShot(100, self._save_grid_rects)

    def _toggle_chart_frame(self: "StrikeMachine", idx: int):
        frames = self._chart_frames
        charts = [self.chart_temp, self.chart_pressure_a,
                self.chart_pressure_b, self.chart_pressure_c]
        grid = self.ui.gridLayout_2
        positions = {0: (0, 0), 1: (0, 1), 2: (1, 0), 3: (1, 1)}
        row, col = positions[idx]

        if self._maximized_chart_idx == idx:
            self._maximized_chart_idx = -1
            grid.setRowStretch(0, 1)
            grid.setRowStretch(1, 1)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            for i, f in enumerate(frames):
                if i != idx:
                    f.show()
        else:
            self._maximized_chart_idx = idx
            other_row = 1 if row == 0 else 0
            other_col = 1 if col == 0 else 0
            grid.setRowStretch(row, 100)
            grid.setRowStretch(other_row, 0)
            grid.setColumnStretch(col, 100)
            grid.setColumnStretch(other_col, 0)
            for i, f in enumerate(frames):
                if i != idx:
                    f.hide()

    def _set_chart_unit(self: "StrikeMachine"):
        if self._current_unit not in (0, 1):
            return
        unit = "°C" if self._current_unit == 0 else "°F"
        name = "Temperature" if self._current_lang == "en" else "温度"
        for chart in (self.chart_temp, self.chart_pressure_a,
                      self.chart_pressure_b, self.chart_pressure_c):
            chart.set_temp_label(f"{name} ({unit})", unit=unit)

    def update_chart_temp(self: "StrikeMachine"):
        self.chart_temp.append_data([
            self.ui.t0_sv.value(),
            self.ui.t0_pv.value()
        ])

    def update_chart_pressure(self: "StrikeMachine"):
        ui = self.ui
        for grp, chart in (("a", self.chart_pressure_a),
                           ("b", self.chart_pressure_b),
                           ("c", self.chart_pressure_c)):
            chart.append_data(
                [getattr(ui, f"pressure_sv_{grp}_1").value(),
                 getattr(ui, f"pressure_pv_{grp}_2").value(),
                 getattr(ui, f"pressure_pv_{grp}_3").value(),
                 getattr(ui, f"pressure_pv_{grp}_4").value()],
                [getattr(ui, f"pressure_sv_{grp}_5").value(),
                 getattr(ui, f"pressure_pv_{grp}_5").value()],
            )
