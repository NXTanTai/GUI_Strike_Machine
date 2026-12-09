"""Điều hướng trang: logo, menu, các nút chuyển page.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import webbrowser

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class NavigationMixin:
    def _on_logo_clicked(self: "StrikeMachine"):
        webbrowser.open("https://www.techlinksilicones.com/")

    def _on_menu_toggle(self: "StrikeMachine"):
        self.ui.left_side_menu_widget.slideMenu()

    def home_page_btn(self: "StrikeMachine"):
        if self.user == True:
            self.user = False
        self.ui.stackedWidget_2.setCurrentWidget(self.ui.menu_page)

    def step_setting_page_btn(self: "StrikeMachine"):
        if self.user == True:
            self.user = False
        self.ui.stackedWidget_2.setCurrentWidget(self.ui.step_setting_page)

    def pressure_page_btn(self: "StrikeMachine"):
        if self.user == True:
            self.user = False
        self.ui.stackedWidget_2.setCurrentWidget(self.ui.temp_press_page)
        self.ui.stackedWidget.setCurrentWidget(self.ui.pressure_page)

    def temperature_page_btn(self: "StrikeMachine"):
        if self.user == True:
            self.user = False
        self.ui.home_page_btn.click()
        self.ui.stackedWidget.setCurrentWidget(self.ui.temperature_page)

    def device_page_btn(self: "StrikeMachine"):
        # self.user = False
        self.ui.stackedWidget_2.setCurrentWidget(self.ui.device_page)
        self.connection_page_btn()

    def connection_page_btn(self: "StrikeMachine"):
        self.ui.stackedWidget_3.setCurrentWidget(self.ui.connection_page)

    def i_o_page_btn(self: "StrikeMachine"):
        self.ui.stackedWidget_3.setCurrentWidget(self.ui.i_o_page)

    def history_page_btn(self: "StrikeMachine"):
        if self.user == True:
            self.user = False
        self.ui.stackedWidget_2.setCurrentWidget(self.ui.history_page)
        self._set_time_search_data_start_edit()
        self._set_time_search_data_end_edit()

    def alarm_page_btn(self: "StrikeMachine"):
        if self.user == True:
            self.user = False
        self.ui.stackedWidget_2.setCurrentWidget(self.ui.alarm_page)

    def next_previous_pressure_page(self: "StrikeMachine"):
        index = self.ui.stackedWidget.currentIndex()
        if index == 0:
            self.ui.stackedWidget.setCurrentIndex(1)
        elif index == 1:
            self.ui.stackedWidget.setCurrentIndex(0)
