"""Xuất bảng ra Excel.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import os
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QFileDialog
from pathlib import Path
from datetime import datetime
from strike_machine.ui.widgets.message_box import LightThemeMessageBox as ltmessage
from strike_machine.data.excel_export import ExportWorker

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class ExportMixin:
    def export_all_tables_to_excel_btn(self: "StrikeMachine"):
        current_date = datetime.now().strftime("%d-%m-%Y")
        if self._current_lang == "cn":
            name = self.ui.search_data.text().strip() or "历史记录"
            group = "组"
        elif self._current_lang == "vn":
            name = self.ui.search_data.text().strip() or "Lịch sử"
            group = "Nhóm"
        else:
            name = self.ui.search_data.text().strip() or "History"
            group = "Group"
        default_filename_done = f"{name} - {group} {self.ui.select_group_name.currentText()} {current_date}"
        list_history_folder = Path(self.stk_mch_folder) / "Excel"
        list_history_folder.mkdir(parents=True, exist_ok=True)  
        filename_done = list_history_folder / f"{default_filename_done}.xlsx"
        if self.ui.stacked_list_history_page.currentIndex() == 0:
            if self._current_lang == "en":
                title = "Export All File"
                content = "This might take a while. Do you want to continue?"
            elif self._current_lang == "cn":
                title = "导出全部文件"
                content = "这可能需要一段时间. 是否继续?"
            elif self._current_lang == "vn":
                title = "Xuất toàn bộ lịch sử"
                content = "Việc này sẽ mất một lúc. Tiếp tục?"
            reply = ltmessage.question(
                self, title, content, lang=self._current_lang  # type: ignore
            )
            if reply == ltmessage.Yes:
                pass
            else:
                return
        self.export_table_to_excel(str(filename_done))

    def export_table_to_excel(self: "StrikeMachine", default_filename: str = "export"):
        if getattr(self, '_exporting', False):
            return

        file_path, _ = QFileDialog.getSaveFileName(
            self, "Save Excel File", default_filename, "Excel Files (*.xlsx)"
        )
        if not file_path:
            return
        if not file_path.endswith(".xlsx"):
            file_path += ".xlsx"

        self._exporting = True
        # if self._current_lang == "en":
        #     text_disp = "Exporting... Please wait."
        # elif self._current_lang == "cn":
        #     text_disp = "导出中... 请等待."
        # elif self._current_lang == "vn":
        #     text_disp = "Đang tạo file..."
        # self.ui.error_display.setText(text_disp) # type: ignore
        self._export_thread = QThread()
        if self.ui.stacked_list_history_page.currentIndex() == 0:
            self._export_worker = ExportWorker(
                self.history_db_path,  # type: ignore
                file_path,
                lang=self._current_lang,
            )
        elif self.ui.stacked_list_history_page.currentIndex() == 1:
            self._export_worker = ExportWorker(
                db_path=self.history_db_path,   # type: ignore
                file_path=file_path,
                name=self.ui.search_data.text(),
                group=self.ui.select_group_name.currentText(),
                start_date=self.ui.search_data_start_edit.dateTime().toString("yyyy/MM/dd HH:mm"),
                end_date=self.ui.search_data_end_edit.dateTime().toString("yyyy/MM/dd HH:mm"),
                lang=self._current_lang,
            )
        self._export_worker.moveToThread(self._export_thread)

        self._export_thread.started.connect(self._export_worker.run)
        self._export_worker.finished.connect(self._on_export_done)
        self._export_worker.finished.connect(self._export_thread.quit)
        self._export_worker.finished.connect(self._export_worker.deleteLater)
        self._export_thread.finished.connect(self._export_thread.deleteLater)

        self._export_thread.start()
        self.ui.export_all_tables_to_excel_btn.setEnabled(False)

    def _on_export_done(self: "StrikeMachine", file_path: str, error: str):
        self._exporting = False
        # self.ui.error_display.setText("")
        if error:
            if self._current_lang == "en":
                title = "Error"
                content = f"Export failed:\n{error}"
            elif self._current_lang == "cn":
                title = "错误"
                content = f"导出失败:\n{error}"
            elif self._current_lang == "vn":
                title = "Lỗi"
                content = f"Xuất file lỗi:\n{error}"
            ltmessage.error(self, title, content, lang=self._current_lang) # type: ignore
        else:
            if self._current_lang == "en":
                title = "Export Success"
                content = f"Go to Save Folder?"
            elif self._current_lang == "cn":
                title = "导出成功"
                content = "是否前往保存文件夹？"
            elif self._current_lang == "vn":
                title = "Xuất dữ liệu thành công"
                content = "Chuyển đến thư mục lưu trữ?"
            reply = ltmessage.custom(
                self, title, content, # type: ignore
                msg_type="success", lang=self._current_lang
            )
            if reply == ltmessage.Yes:
                folder = str(Path(file_path.split("|")[0]).parent)
                os.startfile(folder)
            else:
                pass
        self.ui.export_all_tables_to_excel_btn.setEnabled(True)
