"""File dữ liệu: DB AI, dọn file cũ, thư mục SM, layout DB, Excel có mật khẩu.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import os
import time
import pandas as pd
import io
import msoffcrypto
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog
from pathlib import Path
from datetime import datetime
from strike_machine.ui.widgets.message_box import LightThemeMessageBox as ltmessage
from strike_machine.plc.db_layout import DTYPE_SIZE, parse_db_layout
import re
import shutil
from strike_machine.data.ai_writer import AiWriter, DAY_DIR_FORMAT, DAY_DIR_PREFIX, ensure_maintenance_csv
from strike_machine.config import PLC_SIM
from strike_machine.ui.constants import EXCEL_PASSWORD, PLC_STRING_MAX_CHARS

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class StorageMixin:
    def _init_AI_actual_db(self: "StrikeMachine"):
        self.ai_data_folder = Path(self.stk_mch_folder) / "AI_Training_Data"
        self.ai_data_folder.mkdir(parents=True, exist_ok=True)
        
        # self.fast_buffer = []      # Buffer cho tag nhanh (áp suất, ...)
        # self.slow_buffer = []      # Buffer cho tag chậm
        
        # self.fast_buffer_size = 30    # ~3 giây nếu 100ms
        # self.slow_buffer_size = 10    # ~10 giây nếu 1000ms

        self.data_buffer = []
        self.buffer_size = 10

        self.alarm_data_folder = Path(self.stk_mch_folder) / "Alarm_Log"
        self.alarm_data_folder.mkdir(parents=True, exist_ok=True)

        self._init_ai_writer()

        # Tự động xoá file cũ: lúc khởi động + mỗi 6 giờ (máy chạy liên tục nhiều ngày)
        self._cleanup_old_data_files()
        self._cleanup_timer = QTimer(self)
        self._cleanup_timer.setInterval(6 * 60 * 60 * 1000)
        self._cleanup_timer.timeout.connect(self._cleanup_old_data_files)
        self._cleanup_timer.start()

    def _init_ai_writer(self: "StrikeMachine"):
        """Bộ ghi AI: 1 file ml_YYYYMMDD.csv (1 s/dòng, đủ cột _ai_expected_keys)
        trong AI_Training_Data/data_ml_YYYY_MM_DD/, + maintenance.csv ở gốc."""
        # perf_counter (read_ts của PLC) -> giờ máy: tính 1 lần lúc khởi động
        self._perf_to_wall = time.time() - time.perf_counter()
        self._ai_log_err_last = 0.0
        db = self.db_dict or {}
        try:
            self.ai_writer = AiWriter(
                self.ai_data_folder,
                self._ai_expected_keys,
                region_period_ms={"INPUT": db.get("input_read", 500), "ACTUAL": db.get("data_read", 200),
                                  "ACTUAL_2": db.get("data_read", 200), "ERROR": db.get("error_read", 1500)},
                logger=self.logger,
            )
        except Exception as e:
            self.ai_writer = None
            if self.logger:
                self.logger.error("[AI log] Không khởi tạo được bộ ghi AI: %s", e)
        ensure_maintenance_csv(self.ai_data_folder, self.logger)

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

    def _ai_wall_ts(self: "StrikeMachine", read_ts: float) -> float:
        """read_ts (perf_counter) -> epoch giây giờ máy."""
        return read_ts + self._perf_to_wall

    def _ai_timer_tick(self: "StrikeMachine"):
        """Timer 1 s: 1 dòng ml_ + ghi đĩa."""
        self._data_AI(self.actual_data, self.input_data, self.error_data, self._mapping_serial_data())
        self._flush_buffer(self.data_buffer)

    # Thời gian lưu giữ (tháng)
    _AI_DATA_KEEP_MONTHS = 3

    _ALARM_KEEP_MONTHS   = 1

    @staticmethod
    def _months_ago(months: int) -> datetime:
        """Mốc 00:00 cách hôm nay `months` tháng (theo lịch, VD 31/05 - 3 tháng -> 28/02)"""
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        y, m = divmod(today.year * 12 + today.month - 1 - months, 12)
        m += 1
        last_day = (datetime(y + (m == 12), m % 12 + 1, 1) - datetime(y, m, 1)).days
        return today.replace(year=y, month=m, day=min(today.day, last_day))

    def _delete_old_files(self: "StrikeMachine", folder: Path, prefix: str, keep_months: int) -> int:
        """Xoá file <prefix>...YYYYMMDD[_vN][_partN].csv / .csv.gz cũ hơn keep_months (chỉ file ngay trong folder).
        Ngày lấy từ phần CUỐI tên file (VD ai_press_20261214_v2.csv); không đúng định dạng -> thời gian sửa đổi."""
        cutoff = self._months_ago(keep_months)
        deleted = 0
        for f in [*folder.glob(f"{prefix}*.csv"), *folder.glob(f"{prefix}*.csv.gz")]:
            try:
                m = self._FILE_DATE_RE.search(f.name)
                try:
                    file_date = datetime.strptime(m.group(1), "%Y%m%d") if m else None
                except ValueError:
                    file_date = None
                if file_date is None:
                    file_date = datetime.fromtimestamp(f.stat().st_mtime)
                if file_date < cutoff:
                    f.unlink()
                    deleted += 1
            except Exception as e:
                if self.logger:
                    self.logger.warning("[Cleanup] Không xoá được %s: %s", f, e)
        if deleted and self.logger:
            self.logger.info("[Cleanup] Đã xoá %d file %s* cũ hơn %s trong %s",
                             deleted, prefix, cutoff.strftime("%Y-%m-%d"), folder)
        return deleted

    _FILE_DATE_RE = re.compile(r"(\d{8})(?:_v\d+)?(?:_part\d+)?\.csv(?:\.gz)?$")

    def _delete_old_day_dirs(self: "StrikeMachine", folder: Path, keep_months: int) -> int:
        """Xoá nguyên thư mục data_ml_YYYY_MM_DD cũ hơn keep_months (ngày lấy từ tên thư mục).
        Không đụng file ở gốc (maintenance.csv, ai_* cũ, SCHEMA.md ...)."""
        cutoff = self._months_ago(keep_months)
        deleted = 0
        for d in folder.glob(f"{DAY_DIR_PREFIX}*"):
            if not d.is_dir():
                continue
            try:
                dir_date = datetime.strptime(d.name[len(DAY_DIR_PREFIX):], DAY_DIR_FORMAT)
            except ValueError:
                continue                # tên lạ -> không đoán, không xoá
            if dir_date < cutoff:
                try:
                    shutil.rmtree(d)
                    deleted += 1
                except Exception as e:
                    if self.logger:
                        self.logger.warning("[Cleanup] Không xoá được %s: %s", d, e)
        if deleted and self.logger:
            self.logger.info("[Cleanup] Đã xoá %d thư mục %s* cũ hơn %s trong %s",
                             deleted, DAY_DIR_PREFIX, cutoff.strftime("%Y-%m-%d"), folder)
        return deleted

    def _cleanup_old_data_files(self: "StrikeMachine"):
        """AI data giữ 3 tháng (thư mục data_ml_* + file ai_* cũ ở gốc), alarm log giữ 1 tháng.
        File pv_/press_/event_ (bộ ghi v3 đã bỏ) KHÔNG tự dọn."""
        try:
            self._delete_old_day_dirs(self.ai_data_folder, self._AI_DATA_KEEP_MONTHS)
            # "ai_" ở gốc gồm cả ai_press_ / ai_setting_ (ngày lấy từ cuối tên file)
            for prefix in ("ai_", "ai_press_", "ai_setting_"):
                self._delete_old_files(self.ai_data_folder, prefix, self._AI_DATA_KEEP_MONTHS)
            self._delete_old_files(self.alarm_data_folder, "alarm_", self._ALARM_KEEP_MONTHS)
        except Exception as e:
            if self.logger:
                self.logger.error("[Cleanup] Error: %s", e)

    def _find_stk_mch_folder(self: "StrikeMachine"):
        # print("CURRENT SETTINGS:", self.app_settings.format())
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

        # ALWAYS SAVE
        self.app_settings.setValue("stk_mch_folder", str(stk_mch_folder))
        self.app_settings.sync()

        self.stk_mch_folder = stk_mch_folder

    def _init_db_layout_and_size(self: "StrikeMachine"):
        stk_mch_file = Path(self.stk_mch_folder) / "DB_address"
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
            if not file_str:  # User cancel
                return
            path = Path(file_str)
        
        df = self._read_protected_excel(path, password=EXCEL_PASSWORD)
        if df is None:
            if self.logger:
                self.logger.error("[INIT]: Cannot read DB address file, app will not connect to PLC")
                self.show_loading.emit()
            return

        # Tự nhận diện vùng INPUT / ACTUAL (output) / ERROR (alarm) — hỗ trợ cả file có header (bản cũ)
        # và file chỉ có nhãn vùng Bit_Input / Input / Bit_Output / Output (bản mới)
        try:
            db_dict = parse_db_layout(df, string_max_chars=PLC_STRING_MAX_CHARS, logger=self.logger)
        except Exception as e:
            if self.logger:
                self.logger.error("[INIT]: Invalid DB address file (%s): %s", path, e)
            self.show_loading.emit()
            return

        # File mới không có header -> lấy IP / thời gian ghi đã dùng lần trước
        if db_dict["DB_FORMAT"] == "auto":
            db_dict["ip_plc"]     = self.app_settings.value("plc_ip", db_dict["ip_plc"], type=str)      # type: ignore
            db_dict["write_time"] = self.app_settings.value("plc_write_time", db_dict["write_time"], type=int)  # type: ignore
        else:
            self.app_settings.setValue("plc_ip", db_dict["ip_plc"])
            self.app_settings.setValue("plc_write_time", db_dict["write_time"])
            self.app_settings.sync()

        # Không đọc tag Spare + thu gọn vùng đọc theo tag thực dùng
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
        """
        Tính lại [offset, size) từng vùng đọc CHỈ theo tag thực dùng (đã bỏ Spare).

        PLC PDU 240 → mỗi request tối đa 222 byte; vùng lớn hơn bị snap7 tách
        thành nhiều request. Bỏ byte Spare ở đầu/cuối vùng giúp vùng vừa 1
        request (VD INPUT 252 B → 212 B).
        Tag ACTUAL nằm SAU vùng ERROR (nếu có) → tách thành vùng ACTUAL_2.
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
        # self.ui.db_number_input.setValue(self.db_dict["db_name"]) #type: ignore
        # self.ui.db_data_size_input.setValue(self.db_dict["DB_TOTAL_BYTES"]) #type: ignore
        self.ui.write_time_input.setValue(self.db_dict["write_time"]) #type: ignore
