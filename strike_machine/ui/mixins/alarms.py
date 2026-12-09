"""Alarm: database, bảng lịch sử, badge, ghi file.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import time
import sqlite3
import csv
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidgetItem
from pathlib import Path
from strike_machine.ui.widgets.message_box import LightThemeMessageBox as ltmessage
from strike_machine.ui.constants import ALARM_TYPE_COLORS, ALARM_WARNING
from PySide6.QtGui import QColor

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class AlarmsMixin:
    # ── Lưu trữ alarm (SQLite: DB_address/alarm.db, cùng thư mục history.db) ──
    # Bảng list_alarm hiển thị lịch sử alarm: mới nhất ở trên cùng, cột No. là
    # số thứ tự của alarm (id trong DB, tăng dần theo thời điểm phát sinh),
    # Không phải số thứ tự hàng. Alarm hết lỗi vẫn giữ trong bảng (cột Type xám).
    _ALARM_RESOLVED_COLOR = "#94A3B8"

    def _init_alarm_database(self: "StrikeMachine"):
        db_folder = Path(self.stk_mch_folder) / "DB_address"
        db_folder.mkdir(parents=True, exist_ok=True)
        self.alarm_db_path = db_folder / "alarm.db"
        self.alarm_conn = None
        try:
            conn = sqlite3.connect(str(self.alarm_db_path), check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS alarm (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    raised_at  TEXT NOT NULL,
                    source     TEXT NOT NULL,
                    type       TEXT NOT NULL,
                    content    TEXT NOT NULL,
                    cleared_at TEXT
                )
            """)
            # Alarm còn mở từ phiên chạy trước → đóng lại tại thời điểm khởi động
            # (nếu lỗi vẫn còn, PLC/worker sẽ báo lại thành alarm mới)
            conn.execute("UPDATE alarm SET cleared_at = ? WHERE cleared_at IS NULL",
                         (time.strftime("%Y-%m-%d %H:%M:%S"),))
            conn.commit()
            self.alarm_conn = conn
        except Exception as e:
            self.logger.error("[Alarm DB] Init error: %s", e)
        self._load_alarm_history()

    def _load_alarm_history(self: "StrikeMachine"):
        """Nạp lại bảng từ DB: _alarm_row_limit alarm mới nhất, mới nhất ở trên."""
        table = self.ui.list_alarm
        table.setUpdatesEnabled(False)
        try:
            table.setRowCount(0)
            if self.alarm_conn is None:
                return
            rows = self.alarm_conn.execute(
                "SELECT id, raised_at, source, type, content, cleared_at "
                "FROM alarm ORDER BY id DESC LIMIT ?", (self._alarm_row_limit,)
            ).fetchall()
            for r in rows:
                self._insert_alarm_row(table.rowCount(), *r)
        except Exception as e:
            self.logger.error("[Alarm DB] Load error: %s", e)
        finally:
            table.setUpdatesEnabled(True)

    def _insert_alarm_row(self: "StrikeMachine", row: int, alarm_id, raised_at: str, source: str,
                          alarm_type: str, content: str, cleared_at=None):
        table = self.ui.list_alarm
        table.insertRow(row)

        no_item = QTableWidgetItem("-" if alarm_id is None else str(alarm_id))
        no_item.setData(Qt.ItemDataRole.UserRole, alarm_id)
        type_item = QTableWidgetItem(alarm_type)
        type_item.setForeground(QColor(ALARM_TYPE_COLORS.get(alarm_type, "#000000")))
        type_font = type_item.font()
        type_font.setBold(True)
        type_item.setFont(type_font)

        table.setItem(row, 0, no_item)                       # No.
        table.setItem(row, 1, QTableWidgetItem(source))      # Name.
        table.setItem(row, 2, type_item)                     # Type.
        table.setItem(row, 3, QTableWidgetItem(raised_at))   # Time.
        table.setItem(row, 4, QTableWidgetItem(content))     # Content

        if cleared_at:
            self._mark_alarm_row_resolved(row, cleared_at)

    def _mark_alarm_row_resolved(self: "StrikeMachine", row: int, cleared_at: str):
        """Alarm đã hết lỗi: chỉ làm xám cột Type (các cột khác giữ màu bình thường)."""
        table = self.ui.list_alarm
        type_item = table.item(row, 2)
        if type_item is not None:
            type_item.setForeground(QColor(self._ALARM_RESOLVED_COLOR))
        for col in range(table.columnCount()):
            item = table.item(row, col)
            if item is not None:
                item.setToolTip(f"Resolved: {cleared_at}")

    def _find_alarm_row(self: "StrikeMachine", alarm_id) -> int:
        table = self.ui.list_alarm
        for row in range(table.rowCount()):
            item = table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == alarm_id:
                return row
        return -1

    def _raise_alarm(self: "StrikeMachine", source: str, alarm_type: str, content: str):
        if not content:
            self._clear_alarm(source)
            return

        active = self._alarm_active_rows.get(source)
        if active is not None:
            same_content = active["content"] == content
            if active["type"] == alarm_type and (same_content or source != "PLC"):
                # Cùng nguồn + cùng loại, lỗi chưa được xoá → chỉ giữ 1 dòng,
                # bỏ qua dù nội dung khác (vd khi reconnect PLC báo luân phiên
                # "Connection closed by peer" / "Connection failed: ...").
                # Riêng "PLC": Alarm_Info khác = lỗi PLC khác → vẫn ghi dòng mới.
                return
            # Đổi loại (Warning ↔ Error) hoặc lỗi PLC mới → đóng alarm cũ, ghi alarm mới
            self._clear_alarm(source)

        raised_at = time.strftime("%Y-%m-%d %H:%M:%S")
        alarm_id = None
        if self.alarm_conn is not None:
            try:
                cur = self.alarm_conn.execute(
                    "INSERT INTO alarm (raised_at, source, type, content) VALUES (?, ?, ?, ?)",
                    (raised_at, source, alarm_type, content),
                )
                self.alarm_conn.commit()
                alarm_id = cur.lastrowid
            except Exception as e:
                self.logger.error("[Alarm DB] Insert error: %s", e)

        table = self.ui.list_alarm
        self._insert_alarm_row(0, alarm_id, raised_at, source, alarm_type, content)
        while table.rowCount() > self._alarm_row_limit:
            table.removeRow(table.rowCount() - 1)

        self._alarm_active_rows[source] = {"id": alarm_id, "type": alarm_type, "content": content}
        self._flush_alarm_to_file(source, alarm_type, content, event="RAISE")
        self._update_alarm_badge()

    def _clear_alarm(self: "StrikeMachine", source: str):
        active = self._alarm_active_rows.pop(source, None)
        if active is None:
            return
        cleared_at = time.strftime("%Y-%m-%d %H:%M:%S")
        if active["id"] is not None:
            if self.alarm_conn is not None:
                try:
                    self.alarm_conn.execute("UPDATE alarm SET cleared_at = ? WHERE id = ?",
                                            (cleared_at, active["id"]))
                    self.alarm_conn.commit()
                except Exception as e:
                    self.logger.error("[Alarm DB] Update error: %s", e)
            row = self._find_alarm_row(active["id"])
            if row >= 0:
                self._mark_alarm_row_resolved(row, cleared_at)
        self._flush_alarm_to_file(source, active["type"], "(resolved)", event="CLEAR")
        self._update_alarm_badge()

    def delete_alarm_history(self: "StrikeMachine"):
        """
        Xoá lịch sử alarm (cả DB lẫn bảng) — dùng cho nút "Xoá lỗi" (chưa gán, sẽ gán khi sửa UI):
            self.ui.<ten_nut>.clicked.connect(self.delete_alarm_history)

        - Hỏi xác nhận trước khi xoá.
        - Alarm ĐANG còn lỗi được giữ lại (nếu xoá, lỗi vẫn còn mà không thấy trên bảng).
        - Số thứ tự (No.) tiếp tục tăng, không đánh lại từ 1.
        """
        titles = {"en": "Delete Alarms", "cn": "删除报警", "vn": "Xoá lỗi"}
        texts = {
            "en": "Delete all resolved alarms?",
            "cn": "删除所有已解除的报警？",
            "vn": "Xoá toàn bộ lỗi đã hết?",
        }
        lang = self._current_lang if self._current_lang in titles else "en"
        if ltmessage.question(self, titles[lang], texts[lang], lang=lang) != ltmessage.Yes:  # type: ignore
            return

        if self.alarm_conn is not None:
            try:
                active_ids = [a["id"] for a in self._alarm_active_rows.values() if a["id"] is not None]
                if active_ids:
                    marks = ",".join("?" * len(active_ids))
                    self.alarm_conn.execute(f"DELETE FROM alarm WHERE id NOT IN ({marks})", active_ids)
                else:
                    self.alarm_conn.execute("DELETE FROM alarm")
                self.alarm_conn.commit()
                self.logger.info("[Alarm DB] Alarm history deleted (kept %d active)", len(active_ids))
            except Exception as e:
                self.logger.error("[Alarm DB] Delete error: %s", e)
        self._load_alarm_history()

    def _update_alarm_badge(self: "StrikeMachine"):
        """Badge chỉ đếm alarm đang active khác Warning (Warning vẫn hiện trong bảng + ghi file)"""
        count = sum(1 for a in self._alarm_active_rows.values() if a["type"] != ALARM_WARNING)
        self._alarm_badge.set_count(count)

    def _flush_alarm_to_file(self: "StrikeMachine", source: str, alarm_type: str, content: str, event: str = "RAISE"):
        try:
            date_str = time.strftime("%Y%m%d")
            file_path = self.alarm_data_folder / f"alarm_{date_str}.csv"
            file_exists = file_path.exists()

            with open(file_path, mode='a', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                if not file_exists:
                    writer.writerow(["datetime", "Source", "Type", "Event", "Content"])
                writer.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), source, alarm_type, event, content])

        except Exception as e:
            if self.logger:
                self.logger.error(f"[Alarm Log] Error: {e}")
