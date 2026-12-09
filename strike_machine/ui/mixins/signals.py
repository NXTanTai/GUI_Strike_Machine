"""Nối signal của nút và spinbox với handler ghi PLC.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

from PySide6.QtCore import QEasingCurve, QTimer
from strike_machine.ui.widgets.focus import install_clear_on_focus
from strike_machine.ui.constants import SPINBOX_PLC_MAP, TEMP_SV_MIRROR, TEMP_SV_REVERSE_MIRROR

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class SignalsMixin:
    ###########################################################################################
    #############################------ Button Function Setup ------###########################
    def _setup_btn_signals(self: "StrikeMachine"):
        # Duration = 1 ms → expand/collapse gần như tức thì (thư viện bỏ qua giá trị 0)
        self.ui.left_side_menu_widget.customizeQCustomSlideMenu(
            defaultWidth = 70,
            defaultHeight = "parent",
            collapsedWidth = 70,
            collapsedHeight = "parent",
            expandedWidth = 175,
            expandedHeight = "parent",
            animationDuration = 1,
            animationEasingCurve = QEasingCurve.Linear,  # type: ignore
            collapsingAnimationDuration = 1,
            collapsingAnimationEasingCurve = QEasingCurve.Linear,  # type: ignore
            expandingAnimationDuration = 1,
            expandingAnimationEasingCurve = QEasingCurve.Linear,  # type: ignore
        )
        self.ui.open_side_menu_btn.clicked.connect(self._on_menu_toggle)
        self.ui.logo_btn.installEventFilter(self)
        
        ### Left side menu button
        self.ui.home_page_btn.clicked.connect(self.pressure_page_btn)
        self.ui.setup_step_btn.clicked.connect(self.step_setting_page_btn)
        self.ui.chart_page_btn.clicked.connect(self.home_page_btn)
        self.ui.device_page_btn.clicked.connect(self.device_page_btn)
        self.ui.history_page_btn.clicked.connect(self.history_page_btn)
        self.ui.alarm_page_btn.clicked.connect(self.alarm_page_btn)

        self.ui.eng_language.clicked.connect(self.set_language_en)
        self.ui.vn_language.clicked.connect(self.set_language_vn)
        self.ui.cn_language.clicked.connect(self.set_language_cn)

        self.ui.next_group_page_btn.clicked.connect(self.next_previous_pressure_page)

        self.ui.return_page_btn.clicked.connect(lambda: self.ui.home_page_btn.click())
        self.ui.reset_step_btn.clicked.connect(self.reset_step_btn)
        self.ui.add_step_btn.clicked.connect(self.add_step_btn)
        self.ui.remove_step_btn.clicked.connect(self.remove_step_btn)
        # Kiểm tra Start Cycle ngay khi nhập / đổi group / đổi số lần lặp / bảng thay đổi
        self.ui.step_cycle_val.valueChanged.connect(self.step_cycle_val_changed)
        for w in (self.ui.a_select_btn, self.ui.b_select_btn):
            w.toggled.connect(self.step_cycle_val_changed)
        self.ui.list_step.itemChanged.connect(self._step_cycle_recheck_later)
        self.ui.list_step.itemChanged.connect(self._recipe_table_edited)
        _m = self.ui.list_step.model()
        _m.rowsInserted.connect(self._step_cycle_recheck_later)
        _m.rowsRemoved.connect(self._step_cycle_recheck_later)
        _m.modelReset.connect(self._step_cycle_recheck_later)
        QTimer.singleShot(0, self.step_cycle_val_changed)
        self.ui.save_step_btn.clicked.connect(self.save_step_btn)
        self.ui.save_as_step_btn.clicked.connect(self.save_as_step_btn)
        self.ui.import_step_btn.clicked.connect(self.import_step_btn)
        self.ui.skip_step_btn.clicked.connect(self.skip_step_btn)
        self._step_btn_page(running=False)   # mở app: trang nút chỉnh sửa (Designer đang để idx 1)
        self.ui.back_connection_page_btn.clicked.connect(lambda: self.ui.stackedWidget_3.setCurrentWidget(self.ui.connection_page))
        self.ui.back_home_page_btn.clicked.connect(lambda: self.ui.home_page_btn.click())

        self.ui.temp_unit_selection_combox.currentIndexChanged.connect(lambda: QTimer.singleShot(50, self._set_cur_unit))

        # self.ui.plc_io_btn.installEventFilter(self)
        
        self.ui.plc_io_btn.clicked.connect(self.i_o_page_btn)
        self.ui.cmd_btn.installEventFilter(self)

        self.ui.start_stop_btn.clicked.connect(lambda: self.start_stop_btn("Start", self.ui.start_stop_btn))
        self.ui.stop_start_btn.clicked.connect(lambda: self.start_stop_btn("Stop", self.ui.stop_start_btn))

        self.ui.heat_btn_a.toggled.connect(lambda checked: self.heating_btn("A", checked, self.ui.heat_btn_a)) 
        self.ui.heat_btn_b.toggled.connect(lambda checked: self.heating_btn("B", checked, self.ui.heat_btn_b))
        self.ui.heat_btn_c.toggled.connect(lambda checked: self.heating_btn("C", checked, self.ui.heat_btn_c))
        self.ui.heat_on_btn_t0.clicked.connect(lambda: self.heating_btn_t0("T0_On", self.ui.heat_on_btn_t0))
        self.ui.heat_off_btn_t0.clicked.connect(lambda: self.heating_btn_t0("T0_Off", self.ui.heat_off_btn_t0))

        self.ui.vacuum_btn_a.toggled.connect(lambda checked: self.pumping_btn("A", checked, self.ui.vacuum_btn_a))
        self.ui.vacuum_btn_b.toggled.connect(lambda checked: self.pumping_btn("B", checked, self.ui.vacuum_btn_b))
        self.ui.vacuum_btn_c.toggled.connect(lambda checked: self.pumping_btn("C", checked, self.ui.vacuum_btn_c))

        # self.ui.refuel_btn_a.toggled.connect(lambda checked: self.fill_oil_btn("A", checked, self.ui.refuel_btn_a))
        # self.ui.refuel_btn_b.toggled.connect(lambda checked: self.fill_oil_btn("B", checked, self.ui.refuel_btn_b))
        # self.ui.refuel_btn_c.toggled.connect(lambda checked: self.fill_oil_btn("C", checked, self.ui.refuel_btn_c))

        self.ui.set_cycle_a_btn.toggled.connect(lambda checked: self.cycle_loop_btn("A", checked, self.ui.set_cycle_a_btn))
        self.ui.set_cycle_b_btn.toggled.connect(lambda checked: self.cycle_loop_btn("B", checked, self.ui.set_cycle_b_btn))
        self.ui.set_cycle_c_btn.toggled.connect(lambda checked: self.cycle_loop_btn("C", checked, self.ui.set_cycle_c_btn))

        self.ui.clear_data_btn.clicked.connect(self.clear_data_btn)

        self.ui.reset_cycle_a_btn.installEventFilter(self)
        self.ui.reset_cycle_b_btn.installEventFilter(self)
        self.ui.reset_cycle_c_btn.installEventFilter(self)
        
        self.ui.clear_group_a.installEventFilter(self)
        self.ui.clear_group_b.installEventFilter(self)
        self.ui.clear_group_c.installEventFilter(self)

        self.ui.search_data.textChanged.connect(self._on_search_changed)
        self.ui.select_group_name.currentTextChanged.connect(self._on_search_changed)
        self.ui.search_data_start_edit.dateTimeChanged.connect(self._on_search_changed)
        self.ui.search_data_end_edit.dateTimeChanged.connect(self._on_search_changed)
        self.ui.clear_history_search.clicked.connect(self._on_clear_clicked)
        self.ui.export_all_tables_to_excel_btn.clicked.connect(self.export_all_tables_to_excel_btn)
        self.ui.list_history_2.verticalScrollBar().valueChanged.connect(self._on_search_scroll)
        self.ui.stackedWidget_2.currentChanged.connect(self._on_main_page_changed)
        # Chart nằm ở menu_page → rời trang này thì dừng render (data vẫn append)
        self.ui.stackedWidget_2.currentChanged.connect(
            lambda i: setattr(self, "_charts_paused",
                              self.ui.stackedWidget_2.widget(i) is not self.ui.menu_page))
        # Rời trang step mà bảng chưa lưu → hỏi TRƯỚC khi chuyển trang
        self._install_step_leave_guard()

        # NOTE (refactor): Trước đây ở đây có 1 dict `spinbox_map` trỏ tới 47 hàm
        # on_*_changed riêng lẻ (~90 dòng lặp theo pattern group A/B/C). Toàn bộ
        # logic đó đã được thay bằng SPINBOX_PLC_MAP + _make_plc_handler(), xem
        # _setup_spinbox_handlers() bên dưới — kết quả đã được đối chiếu 1:1 với
        # 47 handler cũ (cùng PLC tag, cùng transform, cùng widget mirror).
        # install_clear_on_focus(self.ui.db_file_path_edit)
        # install_clear_on_focus(self.ui.plc_ip_address_edit)
        # install_clear_on_focus(self.ui.db_number_input)
        # install_clear_on_focus(self.ui.db_data_size_input)
        # install_clear_on_focus(self.ui.error_display)

        # protect_widgets_on_stacked(self.ui.stackedWidget_2, [
        #     (self.ui.db_file_path_edit,   None, None),
        #     (self.ui.plc_ip_address_edit, None, None),
        #     # (self.ui.db_number_input,     None, None),
        #     # (self.ui.db_data_size_input,  None, None),
        # ])

        self._setup_spinbox_handlers()

    def _get_transform(self: "StrikeMachine", key: str):
        if key == "sec_to_msec":
            return self.cal_sec_to_msec
        if key == "fah_to_cel":
            return self.cal_fah_to_cel
        return None

    def _make_plc_handler(self: "StrikeMachine", widget_name: str, plc_key: str, transform_key):
        def handler(value):
            if not self.plc_writer_connection:
                return
            transform = self._get_transform(transform_key)
            v = transform(value) if transform else value
            self.plc_writer_worker.write_value.emit(plc_key, v)  # type: ignore
        return handler

    def _make_temp_sv_handler(self: "StrikeMachine", widget_name: str, plc_key: str, mirror_widget: str):
        def handler(value):
            # Ghi PLC
            if self.plc_writer_connection:
                self.plc_writer_worker.write_value.emit(  # type: ignore
                    plc_key, self.cal_fah_to_cel(value)
                )
            # Đồng bộ sang widget kép (at_sv / bt_sv / ct_sv)
            mirror = getattr(self.ui, mirror_widget)
            mirror.blockSignals(True)
            mirror.setValue(value)
            mirror.blockSignals(False)
        return handler

    def _make_mirror_sv_handler(self: "StrikeMachine", widget_name: str, target_widget: str):
        def handler(value):
            target = getattr(self.ui, target_widget)
            target.setValue(value)   # trigger pressure_sv_X_1 handler → ghi PLC
        return handler

    def _on_table_write_cycle_changed(self: "StrikeMachine", value: float):
        """Đảm bảo table_write_cycle không nhỏ hơn read_time."""
        if (value * 1000) < self.ui.read_time_input.value():
            self.ui.table_write_cycle.setValue(
                float(self.ui.read_time_input.value()) / 1000
            )

    def _setup_spinbox_handlers(self: "StrikeMachine"):
        for widget_name, (plc_key, transform_key) in SPINBOX_PLC_MAP.items():
            spinbox = getattr(self.ui, widget_name)
            install_clear_on_focus(spinbox)
            spinbox.setKeyboardTracking(False)
            spinbox.valueChanged.connect(
                self._make_plc_handler(widget_name, plc_key, transform_key)
            )
    
        for widget_name, (plc_key, mirror_widget) in TEMP_SV_MIRROR.items():
            spinbox = getattr(self.ui, widget_name)
            install_clear_on_focus(spinbox)
            spinbox.setKeyboardTracking(False)
            spinbox.valueChanged.connect(
                self._make_temp_sv_handler(widget_name, plc_key, mirror_widget)
            )
    
        for widget_name, target_widget in TEMP_SV_REVERSE_MIRROR.items():
            spinbox = getattr(self.ui, widget_name)
            install_clear_on_focus(spinbox)
            spinbox.setKeyboardTracking(False)
            spinbox.valueChanged.connect(
                self._make_mirror_sv_handler(widget_name, target_widget)
            )
    
        self.ui.table_write_cycle.setKeyboardTracking(False)
        self.ui.table_write_cycle.valueChanged.connect(
            self._on_table_write_cycle_changed
        )
