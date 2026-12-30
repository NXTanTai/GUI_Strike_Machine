"""File dữ liệu: dữ liệu AI, nén file cũ, thư mục SM, layout DB, Excel có mật khẩu."""
from typing import TYPE_CHECKING

import os
import time
import pandas as pd
import io
import msoffcrypto
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog
from pathlib import Path
from strike_machine.ui.widgets.message_box import LightThemeMessageBox as ltmessage
from strike_machine.plc.db_layout import DTYPE_SIZE, parse_db_layout
from strike_machine.data.ai_writer import AiWriter, ensure_maintenance_csv
from strike_machine.data.archive import Archiver
from strike_machine.config import PLC_SIM, SIM_FOLDER
from strike_machine.ui.constants import EXCEL_PASSWORD, PLC_STRING_MAX_CHARS

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class StorageMixin:
    def _init_AI_actual_db(self: "StrikeMachine"):
        self.ai_data_folder = Path(self.stk_mch_folder) / "AI_Training_Data"
        self.ai_data_folder.mkdir(parents=True, exist_ok=True)
        
        self.data_buffer = []
        self.buffer_size = 10

        self.alarm_data_folder = Path(self.stk_mch_folder) / "Alarm_Log"
        self.alarm_data_folder.mkdir(parents=True, exist_ok=True)

        self._init_ai_writer()

        # Nén CSV cũ hơn 7 ngày thành .csv.gz (không xoá): lúc khởi động và mỗi 6 giờ, ở luồng nền
        self._archiver = Archiver(self.ai_data_folder, self.alarm_data_folder, self.logger)
        self._cleanup_old_data_files()
        self._cleanup_timer = QTimer(self)
        self._cleanup_timer.setInterval(6 * 60 * 60 * 1000)
        self._cleanup_timer.timeout.connect(self._cleanup_old_data_files)
        self._cleanup_timer.start()

    def _init_ai_writer(self: "StrikeMachine"):
        """Tạo bộ ghi dữ liệu AI (xem strike_machine/data/ai_writer.py); ghi đĩa ở luồng nền."""
        self._ai_log_err_last = 0.0
        db = self.db_dict or {}
        try:
            self.ai_writer = AiWriter(
                self.ai_data_folder,
                self._ai_expected_keys,
                region_period_ms={"INPUT": db.get("input_read", 500), "ACTUAL": db.get("data_read", 200),
                                  "ACTUAL_2": db.get("data_read", 200), "ERROR": db.get("error_read", 1500)},
                logger=self.logger,
                context=self._ai_cycle_context,
            )
            self.ai_writer.start_background(1.0)
        except Exception as e:
            self.ai_writer = None
            if self.logger:
                self.logger.error("[AI log] Không khởi tạo được bộ ghi AI: %s", e)
        ensure_maintenance_csv(self.ai_data_folder, self.logger)

    def _ai_cycle_context(self: "StrikeMachine", group: str) -> tuple:
        """(stage, product_code) cho dòng ml_100ms_ ở đầu chu kỳ: step recipe của nhóm (rỗng nếu không chạy recipe)."""
        stage = (self._recipe_active or {}).get(group) if self._recipe_plan else None
        return ("" if stage is None else str(stage)), self._product_code()

    def _ai_log(self: "StrikeMachine", method: str, *args):
        """Gọi AiWriter.<method>(*args); lỗi chỉ log (tối đa 1 lần/phút), không làm dừng app."""
        ai = getattr(self, "ai_writer", None)
        if ai is None:
            return
        try:
            getattr(ai, method)(*args)
        except Exception as e:
            now = time.monotonic()
            if self.logger and now - self._ai_log_err_last >= 60:
                self._ai_log_err_last = now
                self.logger.exception("[AI log] %s lỗi: %s", method, e)

    @staticmethod
    def _ai_wall_ts(read_ts: float) -> float:
        """read_ts (perf_counter lúc đọc PLC) -> giờ máy, tính lại mỗi lần nhận.
        Cùng đồng hồ time.time() với ml_ (độ lệch tính 1 lần lúc khởi động sẽ trôi khi app chạy nhiều ngày).
        """
        return time.time() - (time.perf_counter() - read_ts)

    @staticmethod
    def _ai_mono(read_ts: float) -> float:
        """read_ts -> time.monotonic() lúc đọc (khoảng thời gian trong chu kỳ không bị đồng bộ giờ làm sai)."""
        return time.monotonic() - (time.perf_counter() - read_ts)

    def _ai_timer_tick(self: "StrikeMachine"):
        """Timer 1 s: thêm 1 dòng ml_; luồng nền của AiWriter ghi xuống đĩa."""
        self._data_AI(self.actual_data, self.input_data, self.error_data, self._mapping_serial_data())
        ai = getattr(self, "ai_writer", None)
        if ai is not None and not ai.background:
            self._flush_buffer(self.data_buffer)      # luồng nền không chạy -> ghi trên luồng này như cũ

    def _cleanup_old_data_files(self: "StrikeMachine"):
        """Nén CSV cũ (data_ml_*/ và Alarm_Log/alarm_*) thành .csv.gz ở luồng nền; không xoá dữ liệu.
        Xem strike_machine/data/archive.py.
        """
        try:
            self._archiver.run_async()
        except Exception as e:
            if self.logger:
                self.logger.error("[Archive] Error: %s", e)

    def _find_stk_mch_folder(self: "StrikeMachine"):
        stk_mch_folder = Path(self.app_settings.value("stk_mch_folder", "C:\\SM_PRD", type=str)) # type: ignore

        if not stk_mch_folder.is_dir():
            self.hide_loading.emit()
            response = ltmessage.question(
                self,
                "Warning",
                "Data Folder not found! Create a new one?"
            )

            if response != ltmessage.Yes:
                self.show_loading.emit()
                return None

            parent_folder = QFileDialog.getExistingDirectory(
                self,
                "Select a Path for SM_PRD folder",
                str(stk_mch_folder.parent),
                QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks # type: ignore
            )

            self.show_loading.emit()
            if not parent_folder:
                return None

            stk_mch_folder = Path(parent_folder) / "SM_PRD"

            stk_mch_folder.mkdir(
                parents=True,
                exist_ok=True
            )

        # Luôn lưu lại đường dẫn
        self.app_settings.setValue("stk_mch_folder", str(stk_mch_folder))
        self.app_settings.sync()

        # Thư mục chứa file Excel địa chỉ DB (luôn là SM_PRD thật)
        self.stk_mch_root = stk_mch_folder
        if PLC_SIM:
            stk_mch_folder = stk_mch_folder / SIM_FOLDER
            (stk_mch_folder / "DB_address").mkdir(parents=True, exist_ok=True)

        self.stk_mch_folder = stk_mch_folder

    def _init_db_layout_and_size(self: "StrikeMachine"):
        stk_mch_file = Path(self.stk_mch_root) / "DB_address"
        file_name = "DB Memory Address Default.xlsx"
        path = os.path.join(stk_mch_file, file_name)
        if not os.path.isfile(path):
            self.hide_loading.emit()
            file_str, _ = QFileDialog.getOpenFileName(
                self,
                "Select DB Address File",
                str(stk_mch_file),
                "Excel Files (*.xlsx *.xls)"
            )
            if not file_str:  # người dùng huỷ
                return
            path = Path(file_str)
        
        df = self._read_protected_excel(path, password=EXCEL_PASSWORD)
        if df is None:
            if self.logger:
                self.logger.error("[INIT]: Cannot read DB address file, app will not connect to PLC")
                self.show_loading.emit()
            return

        # Tự nhận diện vùng INPUT / ACTUAL / ERROR, hỗ trợ cả file có header (cũ) và chỉ có nhãn vùng (mới)
        try:
            db_dict = parse_db_layout(df, string_max_chars=PLC_STRING_MAX_CHARS, logger=self.logger)
        except Exception as e:
            if self.logger:
                self.logger.error("[INIT]: Invalid DB address file (%s): %s", path, e)
            self.show_loading.emit()
            return

        # File mới không có header -> dùng IP / thời gian ghi của lần trước
        if db_dict["DB_FORMAT"] == "auto":
            db_dict["ip_plc"]     = self.app_settings.value("plc_ip", db_dict["ip_plc"], type=str)      # type: ignore
            db_dict["write_time"] = self.app_settings.value("plc_write_time", db_dict["write_time"], type=int)  # type: ignore
        else:
            self.app_settings.setValue("plc_ip", db_dict["ip_plc"])
            self.app_settings.setValue("plc_write_time", db_dict["write_time"])
            self.app_settings.sync()

        # Bỏ tag Spare, thu gọn vùng đọc theo tag thực dùng
        db_dict["DB_LAYOUT"] = [t for t in db_dict["DB_LAYOUT"] if not t[0].lower().startswith("spare")]
        self._shrink_read_regions(db_dict)

        if PLC_SIM:
            db_dict["ip_plc"] = "172.16.100.50"

        if self.logger:
            self.logger.info(
                "[INIT]: DB%d (%s) | INPUT [%d..%d) %d tags | ACTUAL [%d..%d) %d tags | ERROR [%d..%d) %d tags | total %d bytes",
                db_dict["db_name"], db_dict["DB_FORMAT"],
                db_dict["offsets_input"], db_dict["offsets_input"] + db_dict["input_size"], len(db_dict["DB_REGIONS"]["INPUT"]),
                db_dict["offsets_data"],  db_dict["offsets_data"]  + db_dict["data_size"],  len(db_dict["DB_REGIONS"]["ACTUAL"]),
                db_dict["offsets_error"], db_dict["offsets_error"] + db_dict["error_size"], len(db_dict["DB_REGIONS"]["ERROR"]),
                db_dict["DB_TOTAL_BYTES"],
            )

        self.db_dict = db_dict
        self._gui_update_connection_group(stk_mch_file)

    @staticmethod
    def _shrink_read_regions(db_dict: dict) -> None:
        """Tính lại [offset, size) từng vùng đọc theo tag thực dùng (đã bỏ Spare).

        PDU 240 -> mỗi request tối đa 222 byte, vùng lớn hơn bị tách nhiều request;
        bỏ byte Spare ở đầu/cuối giúp vừa 1 request (VD INPUT 252 -> 212 byte).
        Tag ACTUAL nằm SAU vùng ERROR -> tách thành vùng ACTUAL_2.
        """
        def tag_end(dt: str, off: int) -> int:
            return off + (2 + PLC_STRING_MAX_CHARS if dt == "STRING" else DTYPE_SIZE.get(dt, 1))

        region_of = {n: rg for rg, names in db_dict["DB_REGIONS"].items() for n in names}
        spans: dict[str, list[tuple[int, int]]] = {}
        for n, dt, off, _ in db_dict["DB_LAYOUT"]:
            spans.setdefault(region_of.get(n), []).append((off, tag_end(dt, off)))

        def apply(k_off: str, k_size: str, sp: list[tuple[int, int]]) -> None:
            if sp:
                start = min(s for s, _ in sp)
                db_dict[k_off], db_dict[k_size] = start, max(e for _, e in sp) - start

        apply("offsets_input", "input_size", spans.get("INPUT", []))
        apply("offsets_error", "error_size", spans.get("ERROR", []))

        err_start = db_dict["offsets_error"]
        err_end   = err_start + db_dict["error_size"]
        actual    = spans.get("ACTUAL", [])
        has_error = bool(spans.get("ERROR"))
        main = [sp for sp in actual if not has_error or sp[0] < err_start]
        ext  = [sp for sp in actual if has_error and sp[0] >= err_end]
        apply("offsets_data", "data_size", main)

        db_dict["offsets_data_2"] = min(s for s, _ in ext) if ext else 0
        db_dict["data_size_2"]    = (max(e for _, e in ext) - db_dict["offsets_data_2"]) if ext else 0

    def _read_protected_excel(self: "StrikeMachine", path, password=None, sheet_name=None):
        df_dict = None

        if password:
            try:
                with open(path, "rb") as f:
                    office_file = msoffcrypto.OfficeFile(f)
                    office_file.load_key(password=password)
                    decrypted = io.BytesIO()
                    office_file.decrypt(decrypted)
                df_dict = pd.read_excel(decrypted, sheet_name=None, header=None, engine='openpyxl')
            except Exception as e:
                if self.logger:
                    self.logger.warning("[EXCEL]: Encrypted read failed (%s), trying plain read...", e)

        if df_dict is None:
            try:
                df_dict = pd.read_excel(path, sheet_name=None, header=None, engine='openpyxl')
            except Exception as e:
                if self.logger:
                    self.logger.error("[EXCEL]: Cannot read file: %s", e)
                return None

        if sheet_name and sheet_name in df_dict:
            return df_dict[sheet_name]

        return next(iter(df_dict.values()))

    def _gui_update_connection_group(self: "StrikeMachine", path_get):
        self.ui.plc_ip_address_edit.setText(self.db_dict["ip_plc"]) #type: ignore
        self.ui.db_file_path_edit.setText(str(path_get))
        self.ui.write_time_input.setValue(self.db_dict["write_time"]) #type: ignore
