"""Lịch sử sản xuất: database, bảng history (cuộn/chunk), tìm kiếm theo thời gian.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import sqlite3
import threading
from PySide6.QtCore import QDateTime, QTime, QTimer, Qt
from PySide6.QtWidgets import QApplication, QHeaderView, QTableWidget, QTableWidgetItem
from pathlib import Path
from datetime import datetime

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class HistoryMixin:
    def _init_history_database(self: "StrikeMachine"):
        """Khởi tạo SQLite Database - Không xóa bảng cũ"""
        db_folder = Path(self.stk_mch_folder) / "DB_address"
        db_folder.mkdir(parents=True, exist_ok=True)
        
        self.history_db_path = db_folder / "history.db"
        
        try:
            self.conn = sqlite3.connect(str(self.history_db_path), check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")

            cursor = self.conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='history'")
            table_exists = cursor.fetchone() is not None

            if not table_exists:
                self.conn.execute('''
                    CREATE TABLE history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        "No." TEXT,
                        "Name." TEXT,
                        "Group." TEXT,
                        "Pressure SV." TEXT,
                        "Pressure." TEXT,
                        "Furnace SV." TEXT,
                        "T-Furnace." TEXT,
                        "Temperature SV." TEXT,
                        "Front." TEXT,
                        "Middle." TEXT,
                        "End." TEXT,
                        "Date." TEXT
                    )
                ''')
            for col_name in ["Pressure SV.", "Furnace SV.", "Temperature SV."]:
                try:
                    self.conn.execute(f'ALTER TABLE history ADD COLUMN "{col_name}" TEXT DEFAULT ""')
                    self.logger.info(f"Migrated: added column '{col_name}'")
                except Exception:
                    pass
            self.conn.commit()
            self.logger.info(f"SQLite DB ready: {self.history_db_path}")

            result = self.conn.execute(
                'SELECT MAX(CAST("No." AS INTEGER)) FROM history'
            ).fetchone()[0]
            self._history_batch_counter = result if result else 0

        except Exception as e:
            self.logger.error(f"SQLite init error: {e}")
            self.conn = None

    def _db_row_to_ui(self: "StrikeMachine", row, stt: str) -> list:
        return [
            stt,
            str(row["Name."]         or ""),
            str(row["Group."]        or ""),
            str(row["Pressure."]     or ""),
            str(row["T-Furnace."]    or ""),
            str(row["Front."]        or ""),
            str(row["Middle."]       or ""),
            str(row["End."]          or ""),
            str(row["Date."]         or ""),
        ]

    def _init_table_list_history(self: "StrikeMachine"):
        """
        Tải dữ liệu từ database vào table list_history
        \n Chỉ load tối đa {self._table_display} dòng cuối để tránh lag khi có nhiều dữ liệu.
        """
        if not self.conn:
            return
        try:
            cursor = self.conn.cursor()

            total_db = self.conn.execute('SELECT COUNT(*) FROM history').fetchone()[0]

            cursor.execute(
                'SELECT * FROM history ORDER BY id DESC LIMIT ?',
                (self._table_display,)
            )
            rows = cursor.fetchall()
            rows.reverse()  # ASC lại

            self._all_rows_cache = []
            for idx, row in enumerate(rows):
                stt = row[1] if row[1] else str(total_db - len(rows) + idx + 1)
                formatted = self._db_row_to_ui(row, stt)
                self._all_rows_cache.append(formatted)

            self._db_offset = total_db - len(rows)
            self._displayed_start = 0
            self._history_at_latest = True

            self._render_chunk(0, len(self._all_rows_cache))

            self._apply_span(self.ui.list_history)

            self.ui.list_history.verticalScrollBar().valueChanged.connect(
                self._on_history_scroll
            )
            self.ui.list_history.scrollToBottom()
            self.logger.info(f"Total {total_db:,} records, showing last {self._table_display}")
            # self._resize_table_columns(self.ui.list_history)
            self._all_rows_cache.clear()

        except Exception as e:
            self.logger.error(f"Error loading history: {e}")

    def add_row_to_list_history(self: "StrikeMachine", product_name, groups: list[dict]):
        """
        groups = [
            {"group": "Group A", ...},
            {"group": "Group B", ...},
            {"group": "Group C", ...},
        ]
        """
        try:
            if not hasattr(self, 'conn') or self.conn is None:
                return

            unit_suffix = "°F" if self._current_unit == 1 else "°C"
            def fmt(v):
                return f"{v:.1f}{unit_suffix}"

            today_date = datetime.now().strftime("%H:%M - %d/%m/%Y")

            sv_widget_map = {
                "a": (self.ui.pressure_sv_a_5, self.ui.t0_sv, self.ui.pressure_sv_a_1),
                "b": (self.ui.pressure_sv_b_5, self.ui.t0_sv, self.ui.pressure_sv_b_1),
                "c": (self.ui.pressure_sv_c_5, self.ui.t0_sv, self.ui.pressure_sv_c_1),
            }

            for g in groups:
                group_key = g["group"].replace("Group ", "").strip().lower()

                pressure_sv_widget, oven_sv_widget, temp_sv_widget = sv_widget_map.get(group_key, (None, None, None))

                pressure_sv_val = float(pressure_sv_widget.text()) if pressure_sv_widget else 0.0
                oven_sv_val     = float(oven_sv_widget.text())     if oven_sv_widget     else 0.0
                temp_sv_val     = float(temp_sv_widget.text())     if temp_sv_widget     else 0.0

                db_row = [
                    "",                              # [0]  batch_no
                    product_name,                    # [1]  Name.
                    g["group"],                      # [2]  Group.
                    f"{pressure_sv_val:.2f} bar",    # [3]  Pressure SV.
                    f"{g['pressure']:.2f} bar",      # [4]  Pressure.
                    fmt(self.for_display_temp(oven_sv_val)),                # [5]  Furnace SV.
                    fmt(self.for_display_temp(g["temp"])),                  # [6]  T-Furnace.
                    fmt(self.for_display_temp(temp_sv_val)),                # [7]  Temperature SV.
                    fmt(self.for_display_temp(g["front"])),                 # [8]  Front.
                    fmt(self.for_display_temp(g["mid"])),                   # [9]  Middle.
                    fmt(self.for_display_temp(g["end"])),                   # [10] End.
                    today_date                       # [11] Date.
                ]

                ui_row = [
                    db_row[0],   # No.
                    db_row[1],   # Name.
                    db_row[2],   # Group.
                    db_row[4],   # Pressure.
                    db_row[6],   # T-Furnace.
                    db_row[8],   # Front.
                    db_row[9],   # Middle.
                    db_row[10],  # End.
                    db_row[11],  # Date.
                ]

                self._pending_rows.append((db_row, ui_row))

            # Flush khi đủ 3 rows (1 batch = 3 groups)
            if len(self._pending_rows) >= 3:
                self._flush_history()

        except Exception as e:
            self.logger.error(f"[add_row_to_list_history] Error: {e}")

    def _flush_history(self: "StrikeMachine"):
        if not self._pending_rows or not self.conn:
            return

        batch = self._pending_rows[:3]
        self._pending_rows = self._pending_rows[3:]

        self._history_batch_counter += 1
        batch_no = str(self._history_batch_counter)

        db_rows = []
        ui_rows = []
        for db_row, ui_row in batch:
            db_row[0] = batch_no
            ui_row[0] = batch_no
            db_rows.append(db_row)
            ui_rows.append(ui_row)

        try:
            self.conn.executemany('''
                INSERT INTO history (
                    "No.", 
                    "Name.", 
                    "Group.",
                    "Pressure SV.", 
                    "Pressure.",
                    "Furnace SV.", 
                    "T-Furnace.", 
                    "Temperature SV.",
                    "Front.", 
                    "Middle.", 
                    "End.", 
                    "Date."
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', db_rows)
            self.conn.commit()
        except Exception as e:
            self.logger.error(f"[_flush_history][DB] {e}")

        # Đang xem dữ liệu cũ (cửa sổ đã trượt lên) -> không chèn vào table,
        # dữ liệu mới sẽ hiện khi kéo xuống cuối hoặc khi reset về dòng mới nhất
        if not getattr(self, '_history_at_latest', True):
            return

        table         = self.ui.list_history
        scrollbar     = table.verticalScrollBar()
        was_at_bottom = scrollbar.value() >= scrollbar.maximum() - 5

        table.setUpdatesEnabled(False)
        table.clearSpans()

        removed = 0
        for ui_row in ui_rows:
            row_pos = table.rowCount()
            table.insertRow(row_pos)
            for col, value in enumerate(ui_row):
                table.setItem(row_pos, col,
                    self._make_colored_item(str(value), self._history_batch_counter))

            if table.rowCount() > self._table_display:
                table.removeRow(0)
                removed += 1

        self._db_offset += removed

        table.setUpdatesEnabled(True)
        self._apply_span(self.ui.list_history)

        if was_at_bottom:
            table.scrollToBottom()

    def _apply_span(self: "StrikeMachine", table):
        """
        Merge các row cùng No., Name., Date.
        """
        row_idx = 0
        while row_idx < table.rowCount():
            current_no = table.item(row_idx, 0).text() if table.item(row_idx, 0) else ""
            span = 1

            while (row_idx + span < table.rowCount() and
                table.item(row_idx + span, 0) and
                table.item(row_idx + span, 0).text() == current_no):
                span += 1

            if span > 1:
                for merge_col in [0, 1, 4, 8]:  # No., Name., Date.
                    table.setSpan(row_idx, merge_col, span, 1)

            row_idx += span

    def _render_chunk(self: "StrikeMachine", start: int, end: int):
        chunk = self._all_rows_cache[start:end]
        if not chunk:
            return

        table = self.ui.list_history
        table.setUpdatesEnabled(False)
        self._insert_history_rows(table, table.rowCount(), chunk)
        table.setUpdatesEnabled(True)

    def _history_color_key(self: "StrikeMachine", no: str, fallback: int) -> int:
        """Màu theo số No. của batch để màu không bị lệch khi cửa sổ trượt lên/xuống"""
        try:
            return int(no)
        except (TypeError, ValueError):
            return fallback

    def _insert_history_rows(self: "StrikeMachine", table, start_row: int, rows: list):
        """Chèn các dòng đã format vào table bắt đầu từ start_row"""
        prev_no       = None
        batch_counter = 0
        for i, row_data in enumerate(rows):
            current_no = str(row_data[0]) if row_data[0] else ""
            if current_no != prev_no:
                batch_counter += 1
                prev_no = current_no
            color_key = self._history_color_key(current_no, batch_counter)

            row_pos = start_row + i
            table.insertRow(row_pos)
            for col, value in enumerate(row_data):
                table.setItem(row_pos, col,
                    self._make_colored_item(str(value), color_key))

    def _fetch_history_rows(self: "StrikeMachine", offset: int, count: int) -> list:
        """Lấy count dòng (đã format cho UI) từ vị trí offset theo thứ tự id ASC"""
        if count <= 0 or not self.conn:
            return []
        cursor = self.conn.cursor()
        cursor.execute(
            'SELECT * FROM history ORDER BY id ASC LIMIT ? OFFSET ?',
            (count, offset)
        )
        result = []
        for idx, row in enumerate(cursor.fetchall()):
            stt = row[1] if row[1] else str(offset + idx + 1)
            result.append(self._db_row_to_ui(row, stt))
        return result

    def _history_scroll_step(self: "StrikeMachine") -> int:
        """Số dòng trượt mỗi lần kéo (nửa cửa sổ, làm tròn theo batch 3 dòng)"""
        return max(3, (self._table_display // 2) // 3 * 3)

    def _make_colored_item(self: "StrikeMachine", value: str, batch_counter: int) -> QTableWidgetItem:
        item = QTableWidgetItem(value)
        item.setTextAlignment(Qt.AlignCenter)  # type: ignore
        color = self._COLOR_EVEN if batch_counter % 2 == 0 else self._COLOR_ODD
        # print(f"batch={batch_counter}, color={color.name()}")
        item.setData(Qt.BackgroundRole, color)  # type: ignore
        return item

    def _on_history_scroll(self: "StrikeMachine", value: int):
        sb = self.ui.list_history.verticalScrollBar()
        loading = getattr(self, '_loading_history_chunk', False)
        if value <= sb.minimum():
            if self._db_offset > 0 and not loading:
                self._loading_history_chunk = True
                QTimer.singleShot(1000, self._prepend_history_chunk)
        elif value >= sb.maximum() and not getattr(self, '_history_at_latest', True):
            if not loading:
                self._loading_history_chunk = True
                QTimer.singleShot(1000, self._append_history_chunk)

    def _prepend_history_chunk(self: "StrikeMachine"):
        """
        Kéo lên trên cùng: thêm các dòng cũ hơn vào đầu table và bỏ bớt
        dòng ở cuối để table luôn giữ đúng {self._table_display} dòng.
        """
        table = self.ui.list_history
        sb    = table.verticalScrollBar()
        try:
            if self._db_offset <= 0 or sb.value() > sb.minimum():
                return

            fetch_start = max(0, self._db_offset - self._history_scroll_step())
            new_chunk   = self._fetch_history_rows(fetch_start, self._db_offset - fetch_start)
            if not new_chunk:
                return

            try:
                sb.valueChanged.disconnect(self._on_history_scroll)
            except:
                pass

            table.setUpdatesEnabled(False)
            table.clearSpans()

            self._insert_history_rows(table, 0, new_chunk)
            self._db_offset = fetch_start

            overflow = table.rowCount() - self._table_display
            if overflow > 0:
                for _ in range(overflow):
                    table.removeRow(table.rowCount() - 1)
                self._history_at_latest = False

            self._apply_span(table)
            table.setUpdatesEnabled(True)

            table.scrollTo(
                table.model().index(len(new_chunk), 0),
                QTableWidget.ScrollHint.PositionAtTop
            )

            sb.valueChanged.connect(self._on_history_scroll)

        except Exception as e:
            self.logger.error(f"[_prepend_history_chunk] {e}")
        finally:
            self._loading_history_chunk = False

    def _append_history_chunk(self: "StrikeMachine"):
        """
        Kéo xuống cuối khi đang xem dữ liệu cũ: thêm các dòng mới hơn vào cuối
        table và bỏ bớt dòng ở đầu để table luôn giữ đúng {self._table_display} dòng.
        """
        table = self.ui.list_history
        sb    = table.verticalScrollBar()
        try:
            if getattr(self, '_history_at_latest', True) or sb.value() < sb.maximum():
                return

            step      = self._history_scroll_step()
            end       = self._db_offset + table.rowCount()
            new_chunk = self._fetch_history_rows(end, step)
            if len(new_chunk) < step:
                self._history_at_latest = True
            if not new_chunk:
                return

            try:
                sb.valueChanged.disconnect(self._on_history_scroll)
            except:
                pass

            table.setUpdatesEnabled(False)
            table.clearSpans()

            self._insert_history_rows(table, table.rowCount(), new_chunk)

            overflow = table.rowCount() - self._table_display
            if overflow > 0:
                for _ in range(overflow):
                    table.removeRow(0)
                self._db_offset += overflow

            self._apply_span(table)
            table.setUpdatesEnabled(True)

            table.scrollTo(
                table.model().index(table.rowCount() - len(new_chunk) - 1, 0),
                QTableWidget.ScrollHint.PositionAtBottom
            )

            sb.valueChanged.connect(self._on_history_scroll)

        except Exception as e:
            self.logger.error(f"[_append_history_chunk] {e}")
        finally:
            self._loading_history_chunk = False

    def _on_main_page_changed(self: "StrikeMachine", index: int):
        """Rời khỏi history_page thì đưa list_history về {self._table_display} dòng mới nhất"""
        if self.ui.stackedWidget_2.widget(index) is not self.ui.history_page:
            self._reset_to_latest_table_display()
        elif self._history_at_latest:
            # Table bị ẩn lúc reset nên scrollbar có thể chưa đúng, cuộn lại khi hiện
            QTimer.singleShot(0, self.ui.list_history.scrollToBottom)

    def _reset_to_latest_table_display(self: "StrikeMachine"):
        table = self.ui.list_history
        sb = table.verticalScrollBar()

        if not self.conn:
            return
        if sb.value() >= sb.maximum() - 5 and getattr(self, '_history_at_latest', True):
            return

        try:
            sb.valueChanged.disconnect(self._on_history_scroll)
        except:
            pass

        total_db = self.conn.execute('SELECT COUNT(*) FROM history').fetchone()[0]  # type: ignore

        cursor = self.conn.cursor() # type: ignore
        cursor.execute(
            'SELECT * FROM history ORDER BY id DESC LIMIT ?',
            (self._table_display,)
        )
        rows = cursor.fetchall()
        rows.reverse()

        self._all_rows_cache = []
        for idx, row in enumerate(rows):
            stt = row[1] if row[1] else str(total_db - len(rows) + idx + 1)
            formatted = self._db_row_to_ui(row, stt)
            self._all_rows_cache.append(formatted)

        self._db_offset = total_db - len(rows)
        self._displayed_start = 0
        self._history_at_latest = True

        table.setUpdatesEnabled(False)
        table.clearSpans()
        table.setRowCount(0)
        self._render_chunk(0, len(self._all_rows_cache))
        table.setUpdatesEnabled(True)

        self._apply_span(table)
        table.scrollToBottom()

        sb.valueChanged.connect(self._on_history_scroll)

    def _on_search_changed(self: "StrikeMachine", *args):
        """Hỗ trợ cả textbox và dateTimeChanged"""
        keyword = self.ui.search_data.text().strip().lower()
        group_parts = self.ui.select_group_name.currentText().strip()
        if not self.conn:
            return

        start_date = self.ui.search_data_start_edit.dateTime().toString("yyyy/MM/dd HH:mm")
        end_date = self.ui.search_data_end_edit.dateTime().toString("yyyy/MM/dd HH:mm")
        if not keyword and group_parts in ["All", "全部"] and start_date == end_date:
            self.ui.clear_history_search.hide()
            self.ui.stacked_list_history_page.setCurrentIndex(0)

            self._search_where_clause = ""
            self._search_params = ()
            return
            
        self.ui.clear_history_search.show()
        self.ui.stacked_list_history_page.setCurrentIndex(1)

        try:
            where_clauses = []
            params = []

            if keyword:
                where_clauses.append('LOWER("Name.") LIKE ?')
                params.append(f"%{keyword}%")

            if group_parts not in ["All", "全部"]:
                where_clauses.append('"Group." LIKE ?')
                params.append(f"%{group_parts}%")

            if start_date != end_date:
                where_clauses.append(""" 
                    (SUBSTR("Date.", 15, 4) || '/' || SUBSTR("Date.", 12, 2) || '/' || SUBSTR("Date.", 9, 2) || ' ' || SUBSTR("Date.", 1, 5)) 
                    BETWEEN ? AND ? 
                """)
                params.extend([start_date, end_date])

            where_clauses = [c for c in where_clauses if c.strip()]
            where_clause = " AND ".join(f"({c})" for c in where_clauses)
            self._search_where_clause = where_clause
            self._search_params = tuple(params)

            self._search_fetch_chunk(reset=True)

        except Exception as e:
            self.logger.error(f"Search error: {e}")
            import traceback
            self.logger.error(traceback.format_exc())

    def _search_fetch_chunk(self: "StrikeMachine", reset=False):
        if not hasattr(self, '_search_where_clause'):
            return

        where_clause = self._search_where_clause
        params = self._search_params
        limit = 1002

        if reset:
            self._search_db_offset = 0

        current_offset = self._search_db_offset
        is_reset = reset

        def _fetch():
            conn = None
            try:
                conn = sqlite3.connect(str(self.history_db_path), check_same_thread=False)
                conn.row_factory = sqlite3.Row

                total = conn.execute(
                    f'SELECT COUNT(*) FROM history WHERE {where_clause}', params
                ).fetchone()[0]

                if is_reset:
                    real_offset = max(0, total - limit)
                else:
                    real_offset = max(0, current_offset - limit)

                cursor = conn.cursor()
                cursor.execute(
                    f'SELECT * FROM history WHERE {where_clause} ORDER BY id ASC LIMIT ? OFFSET ?',
                    params + (limit, real_offset)
                )
                rows = cursor.fetchall()
                conn.close()
                self._search_result_ready.emit((total, real_offset, rows))
            except Exception as e:
                self.logger.error(f"_search_fetch_chunk fetch error: {e}")
                self._search_result_ready.emit((0, 0, []))
            finally:
                if conn:
                    conn.close()

        threading.Thread(target=_fetch, daemon=True).start()

    def _on_search_fetched(self: "StrikeMachine", result):
        try:
            total, real_offset, rows = result

            self._search_db_offset = real_offset

            filtered = []
            for row in rows:
                stt = str(row[1]) if row[1] and str(row[1]).strip() else str(row[0])
                row_list = self._db_row_to_ui(row, stt)
                filtered.append(row_list)

            if getattr(self, '_search_prepend', False):
                self._prepend_search_data(filtered)
                self._search_prepend = False
            else:
                self._load_filtered_data(filtered)

        except Exception as e:
            self.logger.error(f"_on_search_fetched error: {e}")
        finally:
            self._loading_search_chunk = False

    def _prepend_search_data(self: "StrikeMachine", new_chunk: list):
        table            = self.ui.list_history_2
        existing_batches = self._count_batches(table)
        prev_no          = None
        batch_counter    = existing_batches

        table.setUpdatesEnabled(False)
        
        for i, row_data in enumerate(new_chunk):
            current_no = str(row_data[0]) if row_data[0] else ""
            if current_no != prev_no:
                batch_counter += 1
                prev_no = current_no

            table.insertRow(i)
            for col, value in enumerate(row_data):
                table.setItem(i, col,
                    self._make_colored_item(str(value), batch_counter))

        table.setUpdatesEnabled(True)

        overflow = table.rowCount() - self._search_table_display
        if overflow > 0:
            for _ in range(overflow):
                table.removeRow(table.rowCount() - 1)

        self._apply_span(table)

        table.scrollTo(
            table.model().index(len(new_chunk), 0),
            QTableWidget.ScrollHint.PositionAtTop
        )

    def _count_batches(self: "StrikeMachine", table) -> int:
        count = 0
        prev = None
        for row in range(table.rowCount()):
            item = table.item(row, 0)
            if item:
                val = item.text()
                if val != prev:
                    count += 1
                    prev = val
        return count

    def _on_search_scroll(self: "StrikeMachine", value: int):
        sb = self.ui.list_history_2.verticalScrollBar()
        if value > sb.minimum() + 50:
            return
        if getattr(self, '_search_db_offset', 0) <= 0:
            return
        if getattr(self, '_loading_search_chunk', False):
            return

        self._loading_search_chunk = True
        self._search_prepend = True
        QTimer.singleShot(1000, self._search_fetch_chunk)

    def _load_filtered_data(self: "StrikeMachine", filtered_data: list):
        table = self.ui.list_history_2
        table.setUpdatesEnabled(False)
        table.setRowCount(0)
        table.setRowCount(len(filtered_data))

        prev_no       = None
        batch_counter = 0

        for row_idx, row_data in enumerate(filtered_data):
            current_no = str(row_data[0]) if row_data[0] else ""
            if current_no != prev_no:
                batch_counter += 1
                prev_no = current_no

            for col, value in enumerate(row_data):
                table.setItem(row_idx, col,
                    self._make_colored_item(str(value), batch_counter))

        row_idx = 0
        while row_idx < table.rowCount():
            current_no = table.item(row_idx, 0).text() if table.item(row_idx, 0) else ""  # type: ignore
            span = 1
            while (row_idx + span < table.rowCount() and
                table.item(row_idx + span, 0) and
                table.item(row_idx + span, 0).text() == current_no):  # type: ignore
                span += 1
            if span > 1:
                for merge_col in [0, 1, 8]:
                    table.setSpan(row_idx, merge_col, span, 1)
            row_idx += span

        table.setUpdatesEnabled(True)
        table.scrollToBottom()
        self._resize_table_columns(table)

    def _resize_table_columns(self: "StrikeMachine", table):
        if not table or table.columnCount() == 0:
            return
        
        screen = QApplication.primaryScreen().availableGeometry()
        is_maximized = (self.width() >= screen.width() - 50 and 
                        self.height() >= screen.height() - 50)

        header = table.horizontalHeader()
        last_col = table.columnCount() - 1
        # if is_maximized:
        #     header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        #     header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        #     header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        #     header.setSectionResizeMode(last_col, QHeaderView.ResizeMode.ResizeToContents)
        # else:
        for col in range(last_col):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)

    def _on_clear_clicked(self: "StrikeMachine"):
        self.ui.search_data.clear()
        self.ui.select_group_name.setCurrentIndex(0)
        self._set_time_search_data_start_edit()
        self._set_time_search_data_end_edit()
        self.ui.search_data.setFocus()
        self.ui.list_history.scrollToBottom()

    def _set_time_search_data_start_edit(self: "StrikeMachine"):
        now = QDateTime.currentDateTime()
        rounded_time, extra_day = self.round_time(now.time())
        
        self.ui.search_data_start_edit.setDateTime(
            QDateTime(now.date().addDays(extra_day), rounded_time)
        )

    def _set_time_search_data_end_edit(self: "StrikeMachine"):
        now = QDateTime.currentDateTime()
        rounded_time, extra_day = self.round_time(now.time())
        
        self.ui.search_data_end_edit.setDateTime(
            QDateTime(now.date().addDays(extra_day), rounded_time)
        )

    def round_time(self: "StrikeMachine", time: QTime):
        minute = time.minute()
        hour = time.hour()

        if minute <= 30:
            return QTime(hour, 30, 0), 0        # (time, ngày cộng thêm)
        else:
            next_hour = hour + 1
            if next_hour >= 24:
                return QTime(0, 0, 0), 1        # Qua ngày mới
            return QTime(next_hour, 0, 0), 0
