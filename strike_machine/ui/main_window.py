# pyside6-uic tech_link_theme_edited.ui -o tech_link_theme_edited_ui.py
# pyside6-rcc Icon.qrc -o Icon_rc.py
# pyside6-rcc icons.qrc -o icons_rc.py

# pyside6-lupdate tech_link_theme_edited.ui -ts tech_link_theme_en.ts
# pyside6-lupdate tech_link_theme_edited.ui -ts tech_link_theme_vn.ts
# pyside6-lupdate tech_link_theme_edited.ui -ts tech_link_theme_cn.ts

import sys
import os
import time 
import pandas as pd
import io
import msoffcrypto
import logging
import sqlite3
import queue
import threading
import subprocess
import tempfile
import psutil
import webbrowser
import json
import csv
from PySide6.QtCore import (
    Qt, QTimer, QObject, Slot,
    QTime, QSettings, QDateTime,
    QEvent, QThread, QEasingCurve, 
    QTranslator, Signal
)
from PySide6.QtGui import (
    QFont,
    QPalette, QColor
)
from PySide6.QtWidgets import (
    QHeaderView, QAbstractSpinBox, QStyledItemDelegate,
    QApplication, QLineEdit,
    QFileDialog, QTableWidget, QTableWidgetItem,
    QAbstractButton, QLabel, QAbstractItemView
)
from typing import List, Optional, Tuple, Any
from pathlib import Path
from datetime import datetime
from strike_machine.ui.generated.main_window_ui import Ui_MainWindow
# QMainWindow của Custom_Widgets (không phải của PySide6): trước đây được
# đưa vào qua `from Custom_Widgets import *`, đè lên bản PySide6 import ở trên.
from Custom_Widgets import QMainWindow  # type: ignore
from strike_machine.ui.widgets.charts import CustomChartWidget
from strike_machine.ui.widgets.message_box import LightThemeMessageBox as ltmessage
from strike_machine.ui.widgets.console_window import ConsoleWindow
from strike_machine.plc.simulator import DataSimulator
from strike_machine.plc.reader import PLCRead, PLCReadBlock
from strike_machine.plc.writer import PLCWrite
from strike_machine.rs485.hyfw_reader import HYFWSerialRead
from strike_machine.data.excel_export import ExportWorker
from strike_machine.plc.db_layout import parse_db_layout, DTYPE_SIZE
from strike_machine.utils.log_handlers import MonthlyRotatingFileHandler, SafePipeLogHandler
from strike_machine.config import BASE_DIR, settings_path, resource_path, get_exe_dir, SIMULATE, PLC_SIM
from strike_machine.utils.timefmt import fmt_hms, fmt_hm
from strike_machine.ui.widgets.badge import NotificationBadge
from strike_machine.ui.widgets.delegates import BackgroundDelegate
from strike_machine.ui.widgets.focus import install_clear_on_focus
from strike_machine.ui.constants import (
    EXCEL_PASSWORD, PLC_STRING_MAX_CHARS, EXPECTED_ROW_NAMES, SPINBOX_PLC_MAP,
    TEMP_SV_MIRROR, TEMP_SV_REVERSE_MIRROR, CLEAR_GROUP_CONFIG, CLEAR_GROUP_PLC_TAGS,
    ALARM_ERROR, ALARM_WARNING, ALARM_TYPE_COLORS,
)
from strike_machine.ui.mixins.navigation import NavigationMixin
from strike_machine.ui.mixins.runtime import RuntimeMixin
from strike_machine.ui.mixins.export import ExportMixin
from strike_machine.ui.mixins.ui_state import UiStateMixin
from strike_machine.ui.mixins.serial_comm import SerialCommMixin
from strike_machine.ui.mixins.styles import StylesMixin
from strike_machine.ui.mixins.charts import ChartsMixin
from strike_machine.ui.mixins.console import ConsoleMixin
from strike_machine.ui.mixins.i18n_units import I18nUnitsMixin
from strike_machine.ui.mixins.alarms import AlarmsMixin
from strike_machine.ui.mixins.storage import StorageMixin
from strike_machine.ui.mixins.signals import SignalsMixin
from strike_machine.ui.mixins.plc_comm import PlcCommMixin
from strike_machine.ui.mixins.data_processing import DataProcessingMixin
from strike_machine.ui.mixins.display import DisplayMixin
from strike_machine.ui.mixins.controls import ControlsMixin
from strike_machine.ui.mixins.history import HistoryMixin
from strike_machine.ui.mixins.recipe import RecipeMixin

os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "0"
os.environ["QT_SCALE_FACTOR"] = "1"
os.environ["QT_FONT_DPI"] = "96" # 1024x768

class StrikeMachine(NavigationMixin, RuntimeMixin, ExportMixin, UiStateMixin, SerialCommMixin, StylesMixin, ChartsMixin, ConsoleMixin, I18nUnitsMixin, AlarmsMixin, StorageMixin, SignalsMixin, PlcCommMixin, DataProcessingMixin, DisplayMixin, ControlsMixin, HistoryMixin, RecipeMixin, QMainWindow):
    _search_result_ready    = Signal(object)
    hide_loading            = Signal()
    show_loading            = Signal()

    def __init__(self, on_hide_loading=None, on_show_loading=None, info_system=None, plc_queue=None, parent=None, scale_factor: float = 1.0):
        super().__init__(parent)
        if on_hide_loading:
            self.hide_loading.connect(on_hide_loading)
        if on_show_loading:
            self.show_loading.connect(on_show_loading)
        self._info_system = info_system
        self._plc_queue = plc_queue
        self.app_settings = QSettings(
            settings_path,
            QSettings.Format.IniFormat
        )
        # self.logger.info("INIT SETTINGS:", self.app_settings.format())
        self._find_stk_mch_folder()
        self._init_logger()
        self.logger.info("----------------------------------------------------------------------------")
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)        
        self._scale_factor = scale_factor
        _BASE_W, _BASE_H = 1280, 960
        target_w = round(_BASE_W * scale_factor)
        target_h = round(_BASE_H * scale_factor)
        self.resize(target_w, target_h)
        self._scale_icons(scale_factor)
        self._scale_button_boxes(scale_factor)
        self._scale_fonts(scale_factor)

        self._init_app_data()
        self._init_db_layout_and_size()
        self._init_AI_actual_db()
        self._init_timer()
        self._init_group_object()
        self._init_list_unit()
        self._create_charts()
        self._init_history_database()
        self._init_alarm_database()
        self._init_table_list_history()
        self._paint_pv_obj("#E53935")
        self._paint_sv_obj("#43A047")
        self._setup_btn_signals()
        self._setup_plc_threads(SIMULATE)
        self._setup_serial_threads()
        self._translator = QTranslator()
        self._init_screen()

        # test_text = "Hello Hello Hello"
        # self.ui.error_display.setText(test_text)
        # print(f"MarqueeLabel setText: '{self.ui.error_display.text()}' \nWidget visible: {self.ui.error_display.isVisible()} \nWidget size: {self.ui.error_display.size()}")
    
        # self.logger.info("Fast sampling (100ms) enabled for pressure & critical tags")

    def showEvent(self, event):# type: ignore
        super().showEvent(event)

    def _init_logger(self):
        self.logger = logging.getLogger(__name__)
        for handler in self.logger.handlers[:]:
            self.logger.removeHandler(handler)

        log_dir = self.stk_mch_folder / "Strike Machine Log"
        os.makedirs(log_dir, exist_ok=True)

        file_handler = MonthlyRotatingFileHandler(
            base_log_dir=log_dir,
            prefix="TL_SM",
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding='utf-8'
        )

        file_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        file_handler.setFormatter(file_formatter)
        self.logger.addHandler(file_handler)

        if not getattr(sys, 'frozen', False):
            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(file_formatter)
            self.logger.addHandler(stream_handler)

        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.MouseButtonDblClick:
            double_click_actions = {
                self.ui.logo_btn        :self._on_logo_clicked,
                # self.ui.plc_io_btn      :self.i_o_page_btn,
                self.ui.cmd_btn         :self.cmd_btn,

                self.ui.reset_cycle_a_btn: lambda: self.reset_cycle_btn("A"),
                self.ui.reset_cycle_b_btn: lambda: self.reset_cycle_btn("B"),
                self.ui.reset_cycle_c_btn: lambda: self.reset_cycle_btn("C"),

                self.ui.clear_group_a: self.clear_group_a_btn,
                self.ui.clear_group_b: self.clear_group_b_btn,
                self.ui.clear_group_c: self.clear_group_c_btn,

            }
            if obj in double_click_actions:
                double_click_actions[obj]()
        return super().eventFilter(obj, event)

    def _init_app_data(self):
        self._app = QApplication.instance()
        self._lastpos = None
        self.ui.list_history.setItemDelegate(BackgroundDelegate(self.ui.list_history))
        self.ui.list_history_2.setItemDelegate(BackgroundDelegate(self.ui.list_history_2))
        self._last_history_time = 0.0
        self.db_dict = None
        self._COLOR_EVEN = QColor("#E2F1FD")
        self._COLOR_ODD  = QColor("#FFFFFF")

        self._pending_rows = []
        self._all_rows_cache = []
        self._table_display = 102
        self._search_table_display = 1000
        self._displayed_offset = 0
        self.history_db_path = None
        self.conn = None
        self.ai_sql_db = None
        self._history_batch_counter = 0
        self._ai_data_batch_counter = 0
        self._ai_warned_keys: set = set()
        self._db_offset = 0
        self._history_at_latest = True
        self._charts_paused = False
        self._search_keyword = ""
        self._search_offset = 0
        self._search_total = 0
        self._search_db_offset = 0
        self._loading_search_chunk = False
        self._search_scroll_connected = False
        self._exporting = False

        self._search_thread = None
        self._search_worker = None
        self._search_prepend = False

        self._current_unit = 0
        self._current_lang = "en"
        self._current_search_type = "name"

        self._original_data: list = []
        self._last_export_time = 0
        self.db_dict: Optional[dict] = None
        
        self.user = False
        self.worker_dict = {}
        self.thread_dict = {}
        self.all_data = {}
        self.actual_data = {}
        self.input_data = {}
        self.error_data = {}
        self.serial_data = {}
        self._data_lock = threading.Lock()
        
        self._last_i_o_group_3: list = [None] * 16
        self._last_i_o_group_4: list = [None] * 8
        self._last_group_a:     list = [None] * 9
        self._last_group_b:     list = [None] * 9
        self._last_group_c:     list = [None] * 9
        self._last_group_a_avg: float | None = None
        self._last_group_b_avg: float | None = None
        self._last_group_c_avg: float | None = None
        self._last_t0_pv:       float | None = None
        self._last_cycle:       list = [None] * 3
        self._last_at:          float | None = None
        self._last_bt:          float | None = None
        self._last_ct:          float | None = None
        self._last_itv:         list = [None] * 3

        self._last_cur_temp_a:         list = [None] * 3
        self._last_cur_temp_b:         list = [None] * 3
        self._last_cur_temp_c:         list = [None] * 3

        self._last_cur_pressure_a:         list = [None] * 5
        self._last_cur_pressure_b:         list = [None] * 5
        self._last_cur_pressure_c:         list = [None] * 5

        self._last_cur_cycle_a:         list = [None] * 4
        self._last_cur_cycle_b:         list = [None] * 4
        self._last_cur_cycle_c:         list = [None] * 4

        self._pending_cmd = {}
        self._ai_expected_keys = [
            "Time.", "No.", "PLC Connection", "Serial Connection",

            "V_A_HEATER_0", "V_B_HEATER_0", "V_C_HEATER_0",
            "I_A_HEATER_0", "I_B_HEATER_0", "I_C_HEATER_0",
            "total_active_power_kW_HEATER_0", "total_reactive_power_kvar_HEATER_0",
            "total_apparent_power_kVA_HEATER_0","frequency_Hz_HEATER_0",
            
            "T0_Current_Temp",

            "P1_Current_TempHeater", "P2_Current_TempHeater", "P3_Current_TempHeater",
            "P1_TempLimitHeater", "P2_TempLimitHeater", "P3_TempLimitHeater",

            "P1_Current_Air_FillingTime", "P1_Current_Air_HoldingTime", "P1_Current_Air_ReleaseTime",
            "P1_Current_Oil_End_Time", "P1_Current_Oil_Start_Time", "P1_Current_PressureHose",
            "P1_Current_PressureITV", "P1_Current_Temp1", "P1_Current_Temp2", "P1_Current_Temp3",
            "P1_Number_Test_Times",
            "P2_Current_Air_FillingTime", "P2_Current_Air_HoldingTime", "P2_Current_Air_ReleaseTime",
            "P2_Current_Oil_End_Time", "P2_Current_Oil_Start_Time", "P2_Current_PressureHose",
            "P2_Current_PressureITV", "P2_Current_Temp1", "P2_Current_Temp2", "P2_Current_Temp3",
            "P2_Number_Test_Times",
            "P3_Current_Air_FillingTime", "P3_Current_Air_HoldingTime", "P3_Current_Air_ReleaseTime",
            "P3_Current_Oil_End_Time", "P3_Current_Oil_Start_Time", "P3_Current_PressureHose",
            "P3_Current_PressureITV", "P3_Current_Temp1", "P3_Current_Temp2", "P3_Current_Temp3",
            "P3_Number_Test_Times",
            
            "P1_Air_FillingTime", "P1_Air_HoldingTime", "P1_Air_ReleaseTime", "P1_BitCountTimes",
            "P1_CountTimes", "P1_Oil_End_Time", "P1_Oil_Start_Time", "P1_PressureHoseOffset",
            "P1_PressureITVOffset", "P1_PressureSetting",  "P1_Temp1Offset", "P1_Temp2Offset", "P1_Temp3Offset",
            "P1_TempLimitHIGH", "P1_TempLimitLOW", "P1_TemperatureSetting",
            "P2_Air_FillingTime", "P2_Air_HoldingTime", "P2_Air_ReleaseTime", "P2_BitCountTimes",
            "P2_CountTimes", "P2_Oil_End_Time", "P2_Oil_Start_Time", "P2_PressureHoseOffset",
            "P2_PressureITVOffset", "P2_PressureSetting",  "P2_Temp1Offset", "P2_Temp2Offset", "P2_Temp3Offset",
            "P2_TempLimitHIGH", "P2_TempLimitLOW", "P2_TemperatureSetting",
            "P3_Air_FillingTime", "P3_Air_HoldingTime", "P3_Air_ReleaseTime", "P3_BitCountTimes",
            "P3_CountTimes", "P3_Oil_End_Time", "P3_Oil_Start_Time", "P3_PressureHoseOffset",
            "P3_PressureITVOffset", "P3_PressureSetting","P3_Temp1Offset", "P3_Temp2Offset", "P3_Temp3Offset",
            "P3_TempLimitHIGH", "P3_TempLimitLOW", "P3_TemperatureSetting",
            "T0_TemperatureSetting", "T0_TempLimitHIGH", "T0_TempLimitLOW",
            "T0_TempOffset",

            "START", "STOP",
            "T0_Start_Heat", "T0_Stop_Heat", 
            "P1_Start_Heat", "P1_Start_Oil",
            "P1_Start_Pressure",
            "P2_Start_Heat", "P2_Start_Oil",
            "P2_Start_Pressure",
            "P3_Start_Heat", "P3_Start_Oil",
            "P3_Start_Pressure", 

            "Out_Heat0", "Out_Fan1", "Out_Fan2",
            "Out_Heat1", "Out_Valve1_IN", "Out_Valve1_OUT", "Out_Valve1_OIL",
            "Out_Heat2", "Out_Valve2_IN", "Out_Valve2_OUT", "Out_Valve2_OIL",
            "Out_Heat3", "Out_Valve3_IN", "Out_Valve3_OUT", "Out_Valve3_OIL",

            "Bit_Alarm", 
            "Alarm_Info",
        ]

        self.init_signal = False

        self._alarm_active_rows = {}
        self._alarm_badge = NotificationBadge(self.ui.alarm_page_btn)
        self._alarm_row_limit = 200

        self.plc_read_worker = None
        self.plc_read_connection = False
        self.plc_read_thread = None
        self.plc_writer_worker = None
        self.plc_writer_connection = False
        self.plc_writer_thread = None
        self.serial_data_worker = None
        self.serial_data_thread = None
        self.serial_read_connection = False

        self.default_temp_room = 25.0

        self._sv_cycle_state("All", False)
        self._set_cycle_state("All")
        self._shutting_down = False
        self._button_flag()

    def _init_timer(self):
        self.all_timer = []

        self._last_group_update = 0.0
        self._last_actual_alarm = (None, None)
        self._alarm_err_seq = 0          # số lần đã nhận dữ liệu vùng ERROR
        self._alarm_pending = None       # (err_seq lúc Bit_Alarm bật, token) khi đang chờ Alarm_Info
        self._alarm_pending_token = 0

        # Recipe (bảng step): {group: [(step_no, start_cycle, values, row), ...]}
        self._recipe_plan: dict | None = None
        self._recipe_active: dict = {}        # group -> step_no đang chạy
        self._recipe_retry: dict = {}         # group -> số lần ghi lại do đọc về chưa khớp
        self._recipe_verify_token: dict = {}  # group -> token, huỷ lần kiểm tra cũ
        self._recipe_code_backup: str | None = None  # nội dung code_display trước khi chạy recipe
        self._recipe_forced: dict = {}        # group -> step_no tối thiểu do Skip Step (không đợi cycle)
        self._recipe_resume = False           # Start do đồng bộ PLC (máy đang chạy sẵn) → khôi phục Skip
        # Bảng step lúc lưu/nạp gần nhất → so sánh để biết còn thay đổi chưa lưu
        self._step_saved_snapshot: tuple = ()
        self._step_page_nav_btn = None       # nút sidebar đang chọn khi vào trang step

        self.data_table = QTimer(self)
        self.all_timer.append(self.data_table)
        self.data_table.setInterval(1000)
        self.data_table.timeout.connect(lambda: self._data_table(self._mapping_actual_data()))
        # self.data_table.start()

        # Gửi dữ liệu sang web server (chỉ khi có web_on.txt cạnh file exe/.py)
        if self._plc_queue is not None:
            self.data_web_socket = QTimer(self)
            self.all_timer.append(self.data_web_socket)
            self.data_web_socket.setInterval(250)
            self.data_web_socket.timeout.connect(self._data_web_socket)
            self.data_web_socket.start()


        # self.timer_stacked_pressure_page = QTimer(self)
        # self.all_timer.append(self.timer_stacked_pressure_page)
        
        self.chart_timer = QTimer(self)
        self.all_timer.append(self.chart_timer)
        self.chart_timer.setInterval(self.db_dict["data_read"] if self.db_dict else 200)
        self.chart_timer.timeout.connect(self._update_all_charts)
        self.chart_timer.timeout.connect(self._render_all_charts)
        self.chart_timer.start()
        
        self._history_flush_timer = QTimer(self)
        self.all_timer.append(self._history_flush_timer)
        self._history_flush_timer.setInterval(1000)
        self._history_flush_timer.timeout.connect(self._flush_history)
        self._history_flush_timer.start()


        # Đồng hồ & bộ đếm giờ tick 250 ms (chỉ vẽ lại khi số giây đổi).
        # Tick 1000 ms + sai số QTimer (~5-10%) làm số giây hiển thị bị nhảy
        # (VD 00:00:05 -> 00:00:07) vì có lúc 2 tick rơi vào 2 giây cách nhau.
        self._last_clock_s = None
        self.datetime_timer = QTimer(self)
        self.all_timer.append(self.datetime_timer)
        self.datetime_timer.timeout.connect(self.update_clock)
        self.datetime_timer.start(250)
        self.update_clock()

        self._init_run_time()
        self.run_time_timer = QTimer(self)
        self.all_timer.append(self.run_time_timer)
        self.run_time_timer.timeout.connect(self._update_run_time)
        self.run_time_timer.start(250)
        
        self.data_training_ai_timer = QTimer(self)
        self.all_timer.append(self.data_training_ai_timer)
        self.data_training_ai_timer.setInterval(1000)
        self.data_training_ai_timer.timeout.connect(lambda: self._data_AI(self.actual_data, self.serial_data, self.input_data, self.error_data))
        self.data_training_ai_timer.start()

        # elapsed_ms = (time.perf_counter() - t0) * 1000

        # if elapsed_ms > 80:
        #     self._chart_render_timer.setInterval(200)
        # elif elapsed_ms < 40 and self._chart_render_timer.interval() > 100:
        #     self._chart_render_timer.setInterval(100)

    def _init_group_object(self):
        """
        [0] = [2]
        [1] = [3]
        [2] = [4]
        [3] = [5]
        [4] = [6]
        [5] = [7]
        [6] = [8]
        [7] = [9]
        [8] = [10]
        [9] = [11]
        [10] = [12]
        """
        self.pressure_a_pv_obj = tuple(
            getattr(self.ui, f"pressure_pv_a_{i}") 
            for i in range(2, 13)
        )
 
        self.pressure_b_pv_obj = tuple(
            getattr(self.ui, f"pressure_pv_b_{i}") 
            for i in range(2, 13)
        )

        self.pressure_c_pv_obj = tuple(
            getattr(self.ui, f"pressure_pv_c_{i}") 
            for i in range(2, 13)
        )

        skip_value = frozenset({2, 3, 4})
        """
        [0] = 1
        [1] = 5
        [2] = 6
        [3] = 7
        [4] = 8
        [5] = 9
        [6] = 10
        [7] = 11
        """
        self.pressure_a_sv_obj = tuple(
            getattr(self.ui, f"pressure_sv_a_{i}") 
            for i in range(1, 12) if i not in skip_value
        )

        self.pressure_b_sv_obj = tuple(
            getattr(self.ui, f"pressure_sv_b_{i}") 
            for i in range(1, 12) if i not in skip_value
        )

        self.pressure_c_sv_obj = tuple(
            getattr(self.ui, f"pressure_sv_c_{i}") 
            for i in range(1, 12) if i not in skip_value
        )

        self.current_temp_a_pv_obj = (
            self.ui.pressure_pv_a_2,
            self.ui.pressure_pv_a_3,
            self.ui.pressure_pv_a_4
        )

        self.current_temp_b_pv_obj = (
            self.ui.pressure_pv_b_2,
            self.ui.pressure_pv_b_3,
            self.ui.pressure_pv_b_4
        )

        self.current_temp_c_pv_obj = (
            self.ui.pressure_pv_c_2,
            self.ui.pressure_pv_c_3,
            self.ui.pressure_pv_c_4
        )

        self.current_pressure_a_pv_obj = (
            self.ui.pressure_pv_a_5,
            self.ui.pressure_pv_a_6,
            self.ui.pressure_pv_a_7,
            self.ui.pressure_pv_a_8,
            self.ui.pressure_pv_a_12
        )

        self.current_pressure_b_pv_obj = (
            self.ui.pressure_pv_b_5,
            self.ui.pressure_pv_b_6,
            self.ui.pressure_pv_b_7,
            self.ui.pressure_pv_b_8,
            self.ui.pressure_pv_b_12
        )

        self.current_pressure_c_pv_obj = (
            self.ui.pressure_pv_c_5,
            self.ui.pressure_pv_c_6,
            self.ui.pressure_pv_c_7,
            self.ui.pressure_pv_c_8,
            self.ui.pressure_pv_c_12
        )

        self.current_cycle_a_pv_obj = (
            self.ui.pressure_pv_a_9,
            self.ui.pressure_pv_a_10,
            self.ui.pressure_pv_a_11,
            self.ui.cycle_a_displ_3,
        )

        self.current_cycle_b_pv_obj = (
            self.ui.pressure_pv_b_9,
            self.ui.pressure_pv_b_10,
            self.ui.pressure_pv_b_11,
            self.ui.cycle_b_displ_3,
        )

        self.current_cycle_c_pv_obj = (
            self.ui.pressure_pv_c_9,
            self.ui.pressure_pv_c_10,
            self.ui.pressure_pv_c_11,
            self.ui.cycle_c_displ_3,
        )

        self.temp_pv_obj = (
            self.ui.t0_pv,
            self.ui.at_pv,
            self.ui.bt_pv,
            self.ui.ct_pv
        )

        self.temp_sv_obj = (
            self.ui.t0_sv,
            self.ui.at_sv,
            self.ui.bt_sv,
            self.ui.ct_sv
        )

        self.temp_h_alm_obj = (
            self.ui.t0_h_alm_value,
            self.ui.at_h_alm_value,
            self.ui.bt_h_alm_value,
            self.ui.ct_h_alm_value
        )

        self.temp_l_alm_obj = (
            self.ui.t0_l_alm_value,
            self.ui.at_l_alm_value,
            self.ui.bt_l_alm_value,
            self.ui.ct_l_alm_value
        )

        self.tube_pv_obj = (self.ui.at_tube_pv, self.ui.bt_tube_pv, self.ui.ct_tube_pv)
        self.tube_sv_obj = (self.ui.at_tube_sv, self.ui.bt_tube_sv, self.ui.ct_tube_sv)

        self.temp_offset_obj = (
            self.ui.t0_offset_value,
            self.ui.at_t1_offset_value,
            self.ui.at_t2_offset_value,
            self.ui.at_t3_offset_value,
            self.ui.bt_t1_offset_value,
            self.ui.bt_t2_offset_value,
            self.ui.bt_t3_offset_value,
            self.ui.ct_t1_offset_value,
            self.ui.ct_t2_offset_value,
            self.ui.ct_t3_offset_value
        )

        self.list_for_import_a = (
            self.ui.pressure_sv_a_11,
            self.ui.pressure_sv_a_9,
            self.ui.pressure_sv_a_10,
            self.ui.pressure_sv_a_6,
            self.ui.pressure_sv_a_7,
            self.ui.pressure_sv_a_8,
            self.ui.pressure_sv_a_5,
            self.ui.pressure_sv_a_1,
            self.ui.at_h_alm_value,
            self.ui.at_l_alm_value,
            self.ui.at_t1_offset_value,
            self.ui.at_t2_offset_value,
            self.ui.at_t3_offset_value
        )
        self.list_for_import_b = (
            self.ui.pressure_sv_b_11,
            self.ui.pressure_sv_b_9,
            self.ui.pressure_sv_b_10,
            self.ui.pressure_sv_b_6,
            self.ui.pressure_sv_b_7,
            self.ui.pressure_sv_b_8,
            self.ui.pressure_sv_b_5,
            self.ui.pressure_sv_b_1,
            self.ui.bt_h_alm_value,
            self.ui.bt_l_alm_value,
            self.ui.bt_t1_offset_value,
            self.ui.bt_t2_offset_value,
            self.ui.bt_t3_offset_value
        )
        self.list_for_import_c = (
            self.ui.pressure_sv_c_11,
            self.ui.pressure_sv_c_9,
            self.ui.pressure_sv_c_10,
            self.ui.pressure_sv_c_6,
            self.ui.pressure_sv_c_7,
            self.ui.pressure_sv_c_8,
            self.ui.pressure_sv_c_5,
            self.ui.pressure_sv_c_1,
            self.ui.ct_h_alm_value,
            self.ui.ct_l_alm_value,
            self.ui.ct_t1_offset_value,
            self.ui.ct_t2_offset_value,
            self.ui.ct_t3_offset_value
        )
        self.list_for_import_t0 = (
            self.ui.t0_sv,
            self.ui.t0_h_alm_value,
            self.ui.t0_l_alm_value,
            self.ui.t0_offset_value
        )

        _sw = lambda i: getattr(self.ui, f"i_o_group_1_switch_{i}")
        # (tag PLC, switch) theo từng nhóm
        self.io_heat_obj  = tuple(zip(("Out_Heat0", "Out_Heat1", "Out_Heat2", "Out_Heat3"),
                                      (_sw(1), _sw(2), _sw(6), _sw(10))))
        # Valve: (tag IN, tag OUT, switch)
        # Tên tag đã qua normalize_name (db_layout_parser): '-' -> '_'
        self.io_valve_obj = (("Out_Valve1_IN", "Out_Valve1_OUT", _sw(3)),
                             ("Out_Valve2_IN", "Out_Valve2_OUT", _sw(7)),
                             ("Out_Valve3_IN", "Out_Valve3_OUT", _sw(11)))
        self.io_oil_obj   = tuple(zip(("Out_Valve1_OIL", "Out_Valve2_OIL", "Out_Valve3_OIL"),
                                      (_sw(4), _sw(8), _sw(12))))
        # Switch hiển thị trạng thái nút cycle A/B/C
        self.io_cycle_obj = ((self.ui.set_cycle_a_btn, _sw(5)),
                             (self.ui.set_cycle_b_btn, _sw(9)),
                             (self.ui.set_cycle_c_btn, _sw(13)))
        self.i_o_group_3_obj = (
            self.ui.t0_value,
            self.ui.t1_1_value,
            self.ui.t1_2_value,
            self.ui.t1_3_value,
            self.ui.t2_1_value,
            self.ui.t2_2_value,
            self.ui.t2_3_value,
            self.ui.t3_1_value,
            self.ui.t3_2_value,
            self.ui.t3_3_value,
            self.ui.p1_value,
            self.ui.p2_value,
            self.ui.p3_value,
            self.ui.fp1_value,
            self.ui.fp2_value,
            self.ui.fp3_value
        )
        self.i_o_group_4_obj = (
            self.ui.serial_data_1,
            self.ui.serial_data_2,
            self.ui.serial_data_3,
            self.ui.serial_data_4,
            self.ui.serial_data_5,
            self.ui.serial_data_6,
            self.ui.serial_data_7,
            self.ui.serial_data_8,
        )

    def _init_list_unit(self):
        self.cel_fah_change = [
            self.ui.stacked_cel_fah_press_a_1,
            self.ui.stacked_cel_fah_press_a_2,
            self.ui.stacked_cel_fah_press_a_3,
            self.ui.stacked_cel_fah_press_a_4,

            self.ui.stacked_cel_fah_press_b_1,
            self.ui.stacked_cel_fah_press_b_2,
            self.ui.stacked_cel_fah_press_b_3,
            self.ui.stacked_cel_fah_press_b_4,

            self.ui.stacked_cel_fah_press_c_1,
            self.ui.stacked_cel_fah_press_c_2,
            self.ui.stacked_cel_fah_press_c_3,
            self.ui.stacked_cel_fah_press_c_4,

            self.ui.stacked_cel_fah_temp_t0_1,
            self.ui.stacked_cel_fah_temp_t0_2,
            self.ui.stacked_cel_fah_temp_t0_3,
            self.ui.stacked_cel_fah_temp_t0_4,
            self.ui.stacked_cel_fah_temp_t0_5,

            self.ui.stacked_cel_fah_temp_a_1,
            self.ui.stacked_cel_fah_temp_a_2,
            self.ui.stacked_cel_fah_temp_a_3,
            self.ui.stacked_cel_fah_temp_a_4,
            self.ui.stacked_cel_fah_temp_a_5,
            self.ui.stacked_cel_fah_temp_a_6,
            self.ui.stacked_cel_fah_temp_a_7,
            self.ui.stacked_cel_fah_temp_a_8,
            self.ui.stacked_cel_fah_temp_a_9,

            self.ui.stacked_cel_fah_temp_b_1,
            self.ui.stacked_cel_fah_temp_b_2,
            self.ui.stacked_cel_fah_temp_b_3,
            self.ui.stacked_cel_fah_temp_b_4,
            self.ui.stacked_cel_fah_temp_b_5,
            self.ui.stacked_cel_fah_temp_b_6,
            self.ui.stacked_cel_fah_temp_b_7,
            self.ui.stacked_cel_fah_temp_b_8,
            self.ui.stacked_cel_fah_temp_b_9,

            self.ui.stacked_cel_fah_temp_c_1,
            self.ui.stacked_cel_fah_temp_c_2,
            self.ui.stacked_cel_fah_temp_c_3,
            self.ui.stacked_cel_fah_temp_c_4,
            self.ui.stacked_cel_fah_temp_c_5,
            self.ui.stacked_cel_fah_temp_c_6,
            self.ui.stacked_cel_fah_temp_c_7,
            self.ui.stacked_cel_fah_temp_c_8,
            self.ui.stacked_cel_fah_temp_c_9
        ]

        # self.chart_temp._render_timer.stop()
        # self.chart_pressure_a._render_timer.stop()
        # self.chart_pressure_b._render_timer.stop()
        # self.chart_pressure_c._render_timer.stop()

        # self.ui.error_display._speed = 50

            # self._init_table_list_history()

    @Slot()
    def _on_force_quit(self):
        self._cleanup()
        QApplication.instance().quit()

    def resizeEvent(self, event): # type: ignore
        super().resizeEvent(event)
        if hasattr(self, '_maximized_chart_idx') and self._maximized_chart_idx == -1:
            QTimer.singleShot(50, self._save_grid_rects)
            
    def closeEvent(self, event):
        self._shutting_down = True
        if self._current_lang == "en":
            title = "Exit Confirmation"
            content = "Are you sure you want to exit?"
        elif self._current_lang == "cn":
            title = "退出确认"
            content = "您确定要退出吗？"
        elif self._current_lang == "vn":
            title = "Xác nhận thoát"
            content = "Bạn có chắc chắn muốn thoát không?"
        reply = ltmessage.question(
            self, title, content, lang=self._current_lang # type: ignore
        )

        if reply == ltmessage.Yes:
            self.logger.info("Application is closing...")
            try:
                self._cleanup()
            except Exception as e:
                pass
            event.accept()
        else:
            event.ignore()
        
    def _cleanup(self):
        try:
            self._save_run_time()
        except Exception:
            pass
        try:
            if getattr(self, "alarm_conn", None) is not None:
                self.alarm_conn.close()
                self.alarm_conn = None
        except Exception:
            pass
        for timer in getattr(self, 'all_timer', []):
            if timer.isActive():
                timer.stop()
            timer.deleteLater()
        self.all_timer.clear()
        self.hide()
        workers = [
            getattr(self, 'plc_read_worker', None),
            getattr(self, 'plc_read_data_worker', None),
            getattr(self, 'plc_read_input_worker', None),
            getattr(self, 'plc_read_error_worker', None),
            getattr(self, 'plc_writer_worker', None),
            getattr(self, 'serial_data_worker', None),
        ]
        for worker in workers:
            if worker:
                try:
                    worker.stop()
                except:
                    pass

        threads = [
            getattr(self, 'plc_read_thread', None),
            getattr(self, 'plc_read_data_thread', None),
            getattr(self, 'plc_read_input_thread', None),
            getattr(self, 'plc_read_error_thread', None),
            getattr(self, 'plc_writer_thread', None),
            getattr(self, 'serial_data_thread', None),
        ]
        for thread in threads:
            if thread and thread.isRunning():
                try:
                    thread.wait()
                except:
                    pass