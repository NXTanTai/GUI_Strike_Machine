"""Ngôn ngữ (EN/CN/VN) và đổi đơn vị nhiệt độ/áp suất/thời gian.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent
from strike_machine.config import resource_path

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class I18nUnitsMixin:
    def set_language_en(self: "StrikeMachine"):
        self._app.removeTranslator(self._translator)    # type: ignore
        self._current_lang = "en"

    def set_language_cn(self: "StrikeMachine"):
        self._app.removeTranslator(self._translator)    # type: ignore
        self._translator.load(resource_path("translations/tech_link_theme_cn.qm"))
        self._app.installTranslator(self._translator)   # type: ignore
        self._current_lang = "cn"

    def set_language_vn(self: "StrikeMachine"):
        self._app.removeTranslator(self._translator)    # type: ignore
        self._translator.load(resource_path("translations/tech_link_theme_vn.qm"))
        self._app.installTranslator(self._translator)   # type: ignore
        self._current_lang = "vn"

    def changeEvent(self: "StrikeMachine", event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            ip_text = self.ui.plc_ip_address_edit.text()
            db_text = self.ui.db_file_path_edit.text()
            self.ui.retranslateUi(self)
            charts = [self.chart_temp, self.chart_pressure_a,
                        self.chart_pressure_b, self.chart_pressure_c]
            if self._current_lang == "cn":
                self.ui.plc_ip_address_edit.setPlaceholderText("请输入IP地址: 172.16.100.***")
                self.ui.db_file_path_edit.setPlaceholderText("输入路径文件夹")
                
                charts[0].btn_setting.setText("烤箱")
                charts[0].plot.setLabel("left", "温度 (°C)") if self._current_unit == 0 else charts[0].plot.setLabel("left", "温度 (°F)")
                
                charts[1].btn_setting.setText("A组")
                charts[1].plot.setLabel("left", "温度 (°C)") if self._current_unit == 0 else charts[1].plot.setLabel("left", "温度 (°F)")
                charts[1].plot.plotItem.axes["right"]["item"].setLabel("压力 (bar)")    # type: ignore
                
                charts[2].btn_setting.setText("B组")
                charts[2].plot.setLabel("left", "温度 (°C)") if self._current_unit == 0 else charts[2].plot.setLabel("left", "温度 (°F)")
                charts[2].plot.plotItem.axes["right"]["item"].setLabel("压力 (bar)")    # type: ignore
                
                charts[3].btn_setting.setText("C组")
                charts[3].plot.setLabel("left", "温度 (°C)") if self._current_unit == 0 else charts[3].plot.setLabel("left", "温度 (°F)")
                charts[3].plot.plotItem.axes["right"]["item"].setLabel("压力 (bar)")    # type: ignore

                self.ui.start_stop_btn.setText("开始") if not self.ui.start_stop_stacked.currentIndex() == 1 else self.ui.start_stop_btn.setText("停止")

            elif self._current_lang == "vn":
                self.ui.plc_ip_address_edit.setPlaceholderText("Vui lòng nhập địa chỉ IP: 172.16.100.***")
                self.ui.db_file_path_edit.setPlaceholderText("Nhập đường dẫn thư mục")
                
                charts[0].btn_setting.setText("Lò sấy")
                charts[0].plot.setLabel("left", "Nhiệt độ (°C)") if self._current_unit == 0 else charts[0].plot.setLabel("left", "Nhiệt độ (°F)")
                
                charts[1].btn_setting.setText("Nhóm A")
                charts[1].plot.setLabel("left", "Nhiệt độ (°C)") if self._current_unit == 0 else charts[1].plot.setLabel("left", "Nhiệt độ (°F)")
                charts[1].plot.plotItem.axes["right"]["item"].setLabel("Áp suất (bar)")    # type: ignore
                
                charts[2].btn_setting.setText("Nhóm B")
                charts[2].plot.setLabel("left", "Nhiệt độ (°C)") if self._current_unit == 0 else charts[2].plot.setLabel("left", "Nhiệt độ (°F)")
                charts[2].plot.plotItem.axes["right"]["item"].setLabel("Áp suất (bar)")    # type: ignore
                
                charts[3].btn_setting.setText("Nhóm C")
                charts[3].plot.setLabel("left", "Nhiệt độ (°C)") if self._current_unit == 0 else charts[3].plot.setLabel("left", "Nhiệt độ (°F)")
                charts[3].plot.plotItem.axes["right"]["item"].setLabel("Áp suất (bar)")    # type: ignore

                self.ui.start_stop_btn.setText("Bật") if not self.ui.start_stop_stacked.currentIndex() == 1 else self.ui.start_stop_btn.setText("Tắt")

            elif self._current_lang == "en":
                self.ui.plc_ip_address_edit.setPlaceholderText("Enter IP Address: 172.16.100.***")
                self.ui.db_file_path_edit.setPlaceholderText("Enter Path Folder")
                
                charts[0].btn_setting.setText("Furnace")
                charts[0].plot.setLabel("left", "Temperature (°C)") if self._current_unit == 0 else charts[0].plot.setLabel("left", "Temperature (°F)")
                
                charts[1].btn_setting.setText("Group A")
                charts[1].plot.setLabel("left", "Temperature (°C)") if self._current_unit == 0 else charts[1].plot.setLabel("left", "Temperature (°F)")
                charts[1].plot.plotItem.axes["right"]["item"].setLabel("Pressure (bar)")    # type: ignore
                
                charts[2].btn_setting.setText("Group B")
                charts[2].plot.setLabel("left", "Temperature (°C)") if self._current_unit == 0 else charts[2].plot.setLabel("left", "Temperature (°F)")
                charts[2].plot.plotItem.axes["right"]["item"].setLabel("Pressure (bar)")    # type: ignore
                
                charts[3].btn_setting.setText("Group C")
                charts[3].plot.setLabel("left", "Temperature (°C)") if self._current_unit == 0 else charts[3].plot.setLabel("left", "Temperature (°F)")
                charts[3].plot.plotItem.axes["right"]["item"].setLabel("Pressure (bar)")    # type: ignore
                
                self.ui.start_stop_btn.setText("Start") if not self.ui.start_stop_stacked.currentIndex() == 1 else self.ui.start_stop_btn.setText("Stop")
            self.ui.plc_ip_address_edit.setText(ip_text)
            self.ui.db_file_path_edit.setText(db_text)

    def _set_cur_unit(self: "StrikeMachine"):
        index = self.ui.temp_unit_selection_combox.currentIndex()
        for i in range(len(self.cel_fah_change)):
            self.cel_fah_change[i].setCurrentIndex(index)
        self._current_unit = index
        self._set_sv_widget_pressure_obj()
        self._set_sv_widget_temperature_obj()
        self._set_chart_unit()

    def _set_sv_widget_pressure_obj(self: "StrikeMachine"):
        self.pressure_a_sv_obj[0].blockSignals(True)
        self.pressure_a_sv_obj[0].setValue(self.convert_cel_fah(self.pressure_a_sv_obj[0].value()))
        self.pressure_a_sv_obj[0].blockSignals(False)
        self.pressure_b_sv_obj[0].blockSignals(True)
        self.pressure_b_sv_obj[0].setValue(self.convert_cel_fah(self.pressure_b_sv_obj[0].value()))
        self.pressure_b_sv_obj[0].blockSignals(False)
        self.pressure_c_sv_obj[0].blockSignals(True)
        self.pressure_c_sv_obj[0].setValue(self.convert_cel_fah(self.pressure_c_sv_obj[0].value()))
        self.pressure_c_sv_obj[0].blockSignals(False)

    def _set_sv_widget_temperature_obj(self: "StrikeMachine"):
        for i in range(4):
            self.temp_sv_obj[i].blockSignals(True)
            self.temp_sv_obj[i].setValue(self.convert_cel_fah(self.temp_sv_obj[i].value()))         # type: ignore
            self.temp_sv_obj[i].blockSignals(False)

            self.temp_h_alm_obj[i].blockSignals(True)
            self.temp_h_alm_obj[i].setValue(self.convert_cel_fah(self.temp_h_alm_obj[i].value()))   # type: ignore
            self.temp_h_alm_obj[i].blockSignals(False)

            self.temp_l_alm_obj[i].blockSignals(True)
            self.temp_l_alm_obj[i].setValue(self.convert_cel_fah(self.temp_l_alm_obj[i].value()))   # type: ignore
            self.temp_l_alm_obj[i].blockSignals(False)

        for i in range(len(self.temp_offset_obj)):
            self.temp_offset_obj[i].blockSignals(True)
            self.temp_offset_obj[i].setValue(self.convert_cel_fah(self.temp_offset_obj[i].value())) # type: ignore
            self.temp_offset_obj[i].blockSignals(False)

        for obj in self.tube_sv_obj + self.tube_pv_obj:
            obj.blockSignals(True)
            obj.setValue(self.convert_cel_fah(obj.value()))   # type: ignore
            obj.blockSignals(False)

    def for_display_temp(self: "StrikeMachine", celsius):
        if self._current_unit == 1:
            return celsius * 9/5 + 32
        return celsius

    def convert_cel_fah(self: "StrikeMachine", temp):
        if self._current_unit == 1:
            return temp * 9/5 + 32
        elif self._current_unit == 0:
            return (temp - 32) * 5/9

    def cal_fah_to_cel(self: "StrikeMachine", temp):
        if self._current_unit == 1:
            return (temp - 32) * 5/9
        return temp

    def cal_sec_to_msec(self: "StrikeMachine", time_sec):
        return time_sec * 1000

    def apply_group_to_ui(self: "StrikeMachine", group_dict: dict, widgets: list):
        for widget, value in zip(widgets, group_dict.values()):
            widget.blockSignals(True)
            try:
                if hasattr(widget, 'setValue'):
                    widget.setValue(float(value))
            finally:
                widget.blockSignals(False)
