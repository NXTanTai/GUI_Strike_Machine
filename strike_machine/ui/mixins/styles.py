"""Scale icon/font/nút theo màn hình và stylesheet các widget.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, QTimer, Qt
from PySide6.QtWidgets import QAbstractButton, QAbstractItemView, QHeaderView, QWidget
from strike_machine.ui.widgets.delegates import BackgroundDelegate

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class StylesMixin:
    def _scale_icons(self: "StrikeMachine", factor: float = 0.8) -> None:
        """Scale iconSize của mọi QAbstractButton theo factor. Chạy 1 lần sau setupUi."""
        for btn in self.findChildren(QAbstractButton):
            size = btn.iconSize()
            if size.width() <= 0 or size.height() <= 0:
                continue
            new_w = max(1, round(size.width()  * factor))
            new_h = max(1, round(size.height() * factor))
            btn.setIconSize(QSize(new_w, new_h))

    def _scale_button_boxes(self: "StrikeMachine", factor: float = 0.8) -> None:
        """
        Scale minimumSize/maximumSize của các nút có icon theo factor
        để khung nút co theo cùng tỉ lệ với icon
        """
        QWIDGETSIZE_MAX = 16777215

        def _scaled(v: int) -> int:
            if v <= 0 or v >= QWIDGETSIZE_MAX:
                return v
            return max(1, round(v * factor))

        for btn in self.findChildren(QAbstractButton):
            if btn.icon().isNull():
                continue
            min_size = btn.minimumSize()
            max_size = btn.maximumSize()
            btn.setMinimumSize(QSize(_scaled(min_size.width()), _scaled(min_size.height())))
            btn.setMaximumSize(QSize(_scaled(max_size.width()), _scaled(max_size.height())))

    def _scale_fonts(self: "StrikeMachine", factor: float = 0.8) -> None:
        """
        Scale pointSize font của mọi widget theo factor
        Chạy 1 lần sau setupUi
        """
        for widget in self.findChildren(QWidget):
            f = widget.font()
            pt = f.pointSize()
            if pt <= 0:
                continue
            new_pt = max(1, round(pt * factor))
            if new_pt == pt:
                continue
            f.setPointSize(new_pt)
            widget.setFont(f)

    def _init_screen(self: "StrikeMachine"):
        self._set_style()
        self.ui.home_page_btn.click()
        self.ui.clear_history_search.hide()
        self._set_time_search_data_start_edit()
        self._set_time_search_data_end_edit()
        self._search_result_ready.connect(
            self._on_search_fetched,
            Qt.ConnectionType.QueuedConnection
        )
        self.ui.stacked_list_history_page.setCurrentIndex(0)

    def _set_style(self: "StrikeMachine"):
        self._i_o_group_1_style()
        self._i_o_group_2_style()
        self._i_o_group_3_style()
        self._i_o_group_4_style()
        self._back_page_widget_styles()
        self._list_step_style()

    def _list_step_style(self: "StrikeMachine"):
        """Cho list_step giống list_alarm / list_history (font, QSS, header, chiều cao dòng)."""
        src, table = self.ui.list_alarm, self.ui.list_step
        # Delegate vẽ màu nền item (chẵn/lẻ) giống list_history
        table.setItemDelegate(BackgroundDelegate(table))
        table.setFont(src.font())
        table.setPalette(src.palette())
        table.setStyleSheet(src.styleSheet())
        table.setFrameShape(src.frameShape())
        table.setVerticalScrollBarPolicy(src.verticalScrollBarPolicy())
        table.setSelectionMode(src.selectionMode())
        table.setSelectionBehavior(src.selectionBehavior())
        table.setAutoScrollMargin(src.autoScrollMargin())
        table.setAlternatingRowColors(False)
        table.setWordWrap(True)
        # Giữ double-click để sửa giá trị step
        table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked)

        h, sh = table.horizontalHeader(), src.horizontalHeader()
        h.setVisible(True)
        h.setMinimumSectionSize(sh.minimumSectionSize())
        h.setStretchLastSection(True)
        h.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)   # 8 cột chia đều bề ngang

        v = table.verticalHeader()
        v.setVisible(False)
        v.setDefaultSectionSize(src.verticalHeader().defaultSectionSize())

        QTimer.singleShot(0, self._recipe_load)   # nạp bảng step đã lưu (nếu có)

    def _i_o_group_1_style(self: "StrikeMachine"):
        self.ui.i_o_group_1.setStyleSheet("""
            QWidget{
                border: 2px solid #E5E5E5; 
                border-radius: 20px;
            }
            QGroupBox {
                border: 2px solid #E5E5E5;
                border-radius: 6px;
                margin-top: 10px;
                padding-top: 10px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
                color: #374151;
            }

            QLabel {
                color: #D12323;
                border: none;
            }

            QSpinBox {
                border: 1px solid #D1D5DB;
                border-radius: 6px;
                padding: 8px 12px;
                background-color: #F9FAFB;
            }
            QSpinBox:focus {
                border: 2px solid #0B7EC8;
                background-color: white;
            }

            QLineEdit {
                border: 1px solid #D1D5DB;
                border-radius: 6px;
                padding: 8px 12px;
                background-color: #F9FAFB;
            }
            QLineEdit:focus {
                border: 2px solid #0B7EC8;
                background-color: white;
            }
        """)

    def _i_o_group_2_style(self: "StrikeMachine"):
        self.ui.i_o_group_2.setStyleSheet("""
            QGroupBox {
                border: 2px solid #E5E5E5;
                border-radius: 6px;
                margin-top: 10px;
                padding-top: 10px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
                color: #374151;
            }

            QLabel {
                color: #D12323;
                border: none;
            }

            QSpinBox {
                border: 1px solid #D1D5DB;
                border-radius: 6px;
                padding: 8px 12px;
                background-color: #F9FAFB;
            }
            QSpinBox:focus {
                border: 2px solid #0B7EC8;
                background-color: white;
            }

            QLineEdit {
                border: 1px solid #D1D5DB;
                border-radius: 6px;
                padding: 8px 12px;
                background-color: #F9FAFB;
            }
            QLineEdit:focus {
                border: 2px solid #0B7EC8;
                background-color: white;
            }
            """)

    def _i_o_group_3_style(self: "StrikeMachine"):
        self.ui.i_o_group_3.setStyleSheet("""
            QGroupBox {
                border: 2px solid #E5E5E5;
                border-radius: 6px;
                margin-top: 10px;
                padding-top: 10px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
                color: #374151;
            }

            QLabel {
                border: none;
                color: #E6AC2E;
            }

            QDoubleSpinBox {
                border: 3px solid #E5E5E5; 
                border-radius: 10px;
                color: #10B981;
                background-color: white;
            }
            QLineEdit {
                border: 1px solid #D1D5DB;
                border-radius: 6px;
                padding: 8px 12px;
                background-color: #F9FAFB;
            }
            QLineEdit:focus {
                border: 2px solid #0B7EC8;
                background-color: white;
            }
            """)

    def _i_o_group_4_style(self: "StrikeMachine"):
        # Dùng chung cho group đồng hồ HEATER_T0 (i_o_group_4) và AIR_HEATER (i_o_group_5)
        for group in (self.ui.i_o_group_4, self.ui.i_o_group_5):
            group.setStyleSheet(self._I_O_SERIAL_QSS)

    _I_O_SERIAL_QSS = """
            QGroupBox {
                border: 2px solid #E5E5E5;
                border-radius: 6px;
                margin-top: 10px;
                padding-top: 10px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
                color: #374151;
            }

            QLabel {
                border: none;
                color: #E6AC2E;
            }

            QDoubleSpinBox {
                border: 3px solid #E5E5E5; 
                border-radius: 10px;
                color: #10B981;
                background-color: white;
            }
            QLineEdit {
                border: 1px solid #D1D5DB;
                border-radius: 6px;
                padding: 8px 12px;
                background-color: #F9FAFB;
            }
            QLineEdit:focus {
                border: 2px solid #0B7EC8;
                background-color: white;
            }
            """

    def _back_page_widget_styles(self: "StrikeMachine"):
        self.ui.back_page_widget.setStyleSheet("""
            QPushButton {
                background-color: white;
                color: #0B7EC8;
                border: 2px solid #0B7EC8;
                padding: 4px 4px;
                border-radius: 8px;
            }
            QPushButton:hover {
                background-color: #F0F9FF;
            }
            QPushButton:pressed {
                background-color: #E0F2FE;
            }
        """)

    def _test_marquee_label(self: "StrikeMachine"):
        test_text = "Strike Machine System - Running Normally - No Error Detected"

    def _paint_pv_obj(self: "StrikeMachine", color):
        for obj in self.pressure_a_pv_obj + self.pressure_b_pv_obj + self.pressure_c_pv_obj + self.temp_pv_obj + self.tube_pv_obj:
            obj.setStyleSheet(f"""
                QDoubleSpinBox {{
                    color: {color};}}
                QSpinBox {{
                    color: {color};}}""")

    def _paint_sv_obj(self: "StrikeMachine", color):
        for obj in self.pressure_a_sv_obj + self.pressure_b_sv_obj + self.pressure_c_sv_obj\
              + self.temp_offset_obj + self.temp_h_alm_obj + self.temp_l_alm_obj + self.temp_sv_obj + self.tube_sv_obj:
            obj.setStyleSheet(f"""
                QDoubleSpinBox {{
                    color: {color};}}
                QDoubleSpinBox:hover {{
                    border: 2px solid {color};
                }}
                QSpinBox {{
                    color: {color};}}
                QSpinBox:hover {{
                    border: 2px solid {color};
                }}
            """)
