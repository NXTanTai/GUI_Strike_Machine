"""Bảng step / recipe: thêm-xoá step, chạy recipe theo cycle, lưu/tải, xuất-nhập Excel.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import os
import pandas as pd
import json
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QAbstractItemView, QFileDialog
from pathlib import Path
from datetime import datetime
from strike_machine.ui.widgets.message_box import LightThemeMessageBox as ltmessage
from strike_machine.ui.constants import ALARM_WARNING, EXPECTED_ROW_NAMES, TEMP_SV_MIRROR
from PySide6.QtGui import QColor

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class RecipeMixin:
    # ── Bảng Step (list_step) ─────────────────────────────────────────────────
    # Tiêu đề nằm ở horizontalHeader → không có dòng tiêu đề trong bảng
    _STEP_HEADER_ROWS = 0

    def reset_step_btn(self: "StrikeMachine"):
        """Xoá toàn bộ step, kể cả bảng đã lưu (step_recipe.json) — có hỏi xác nhận."""
        if self.ui.list_step.rowCount() <= self._STEP_HEADER_ROWS and not self._recipe_file().is_file():
            return
        if not ltmessage.question(  # type: ignore
                self, self._tr("Clear steps", "清除步驟", "Xoá step"),
                self._tr("Delete all steps?",
                         "刪除所有步驟？",
                         "Xoá toàn bộ step?"),
                self._current_lang):
            return
        self.ui.list_step.setRowCount(self._STEP_HEADER_ROWS)
        try:
            self._recipe_file().unlink(missing_ok=True)
            self.logger.info("[Recipe] Step table cleared, saved file deleted")
        except Exception as e:
            self.logger.exception("[Recipe] Delete saved file failed")
            ltmessage.error(self, "Error", f"Delete failed: {e}", self._current_lang)  # type: ignore
        self._step_saved_snapshot = self._step_snapshot()   # bảng trống = trạng thái đã lưu

    def _selected_step_groups(self: "StrikeMachine") -> list[str]:
        return [g for g, btn in (("A", self.ui.a_select_btn),
                                 ("B", self.ui.b_select_btn)) if btn.isChecked()]

    def _last_step_no(self: "StrikeMachine") -> int:
        """Số step của dòng cuối (0 nếu bảng trống)."""
        table = self.ui.list_step
        for r in range(table.rowCount() - 1, self._STEP_HEADER_ROWS - 1, -1):
            item = table.item(r, 0)
            if item is not None and item.text().strip().isdigit():
                return int(item.text())
        return 0

    def _step_rows(self: "StrikeMachine", step_no: int) -> list[int]:
        """Các dòng thuộc step step_no (dòng đầu chứa số, dòng gộp có item rỗng)."""
        table = self.ui.list_step
        rows = []
        for r in range(self._STEP_HEADER_ROWS, table.rowCount()):
            item = table.item(r, 0)
            if item is None:
                continue
            if item.text().strip() == str(step_no):
                rows.append(r)
            elif rows and item.data(Qt.ItemDataRole.UserRole) == step_no:
                rows.append(r)
        return rows

    def _tr(self: "StrikeMachine", en: str, cn: str, vn: str) -> str:
        return {"cn": cn, "vn": vn}.get(self._current_lang, en)

    def _append_step(self: "StrikeMachine", step_no: int, rows: list) -> None:
        table = self.ui.list_step
        first_row = table.rowCount()
        for k, (g, start_cycle, vals) in enumerate(rows):
            row = table.rowCount()
            table.insertRow(row)
            cells = {0: str(step_no) if k == 0 else "",   # Step No. (chỉ dòng đầu)
                     1: f"Group {g}",                      # Group
                     self._STEP_COL_CYCLE: str(start_cycle)}
            for f, v in zip(self._RECIPE_FIELDS, vals):
                # Ô dùng chung (F.Temp) chỉ ghi ở dòng đầu, gộp ô giống Step No.
                cells[f[0]] = "" if (k > 0 and self._rf_global(f)) else f"{v:.{f[7]}f}"
            for col in range(table.columnCount()):
                item = self._make_colored_item(cells.get(col, ""), step_no)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, step_no)
                if col in (0, 1) or (col == self._STEP_COL_CYCLE and step_no == 1):
                    # Step No. & Group Name cố định; Start Cycle của Step 1 luôn = 0
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(row, col, item)
        if len(rows) > 1:
            for col in self._step_span_cols():
                table.setSpan(first_row, col, len(rows), 1)  # gộp ô Step No. / F.Temp

    def _step_span_cols(self: "StrikeMachine") -> tuple:
        """Các cột gộp chung cho cả step: Step No. + ô dùng chung (F.Temp)."""
        return (0,) + tuple(f[0] for f in self._RECIPE_FIELDS if self._rf_global(f))

    def add_step_btn(self: "StrikeMachine"):
        """
        Thêm 1 step. Chọn cả A và B → 2 dòng (A, B) nhưng chung 1 Step Num.
        Giá trị lấy từ ô SV hiện tại của từng group, Start Cycle lấy từ step_cycle_val
        (Step 1 cố định = 0). Các ô trong bảng có thể double-click để sửa lại.
        """
        groups = self._selected_step_groups()
        if not groups:
            ltmessage.warning(self, self._tr("Warning", "警告", "Cảnh báo"),  # type: ignore
                              self._tr("Please select at least one group (A/B).",
                                       "請至少選擇一個組 (A/B)。",
                                       "Vui lòng chọn ít nhất một Group (A/B)."),
                              self._current_lang)
            return

        problems = self.step_cycle_val_changed()
        if problems:
            ltmessage.warning(self, self._tr("Warning", "警告", "Cảnh báo"),  # type: ignore
                              self._tr("Invalid Start Cycle:", "起始循環無效：",
                                       "Start Cycle không hợp lệ:") + "\n\n" + "\n".join(problems),
                              self._current_lang)
            return

        step_no = self._last_step_no() + 1
        # Step 1 luôn bắt đầu từ cycle 0 (cố định, không sửa được)
        # Ô step_cycle_val = KHOẢNG CÁCH: Start Cycle = Start Cycle lớn nhất trong bảng + giá trị ô
        start_cycle = 0 if step_no == 1 else self._step_last_start() + self.ui.step_cycle_val.value()
        try:
            rows = []
            for g in groups:
                vals = tuple(self._rf_widget(f, g).value() for f in self._RECIPE_FIELDS)
                rows.append((g, start_cycle, vals))
            self._append_step(step_no, rows)
            self.logger.info("[add_step_btn]: Step %d - Group %s, cycle %d",
                             step_no, "+".join(groups), start_cycle)
            self.ui.list_step.scrollToBottom()
        except Exception as e:
            self.logger.exception("[add_step_btn]: Error adding step")
            ltmessage.error(self, "Error", f"Add step failed: {e}", self._current_lang)  # type: ignore

    # ── Kiểm tra ô Start Cycle (step_cycle_val) ───────────────────────────────
    def _step_last_start(self: "StrikeMachine") -> int:
        """Start Cycle lớn nhất đang có trong bảng (0 nếu trống / lỗi)."""
        plan, _ = self._recipe_parse_table()
        return max((st[1] for steps in plan.values() for st in steps), default=0)

    def _step_cycle_problems(self: "StrikeMachine") -> list:
        """Lỗi của khoảng cách Start Cycle đang nhập (rỗng = hợp lệ)."""
        if self._last_step_no() == 0:
            return []                                  # Step 1 luôn = 0, không dùng ô này
        if self.ui.step_cycle_val.value() <= 0:
            return [self._tr("Cycle gap must be greater than 0",
                             "循環間隔必須大於 0",
                             "Khoảng cách cycle phải lớn hơn 0")]
        # Start Cycle > số lần lặp: vẫn cho thêm, chỉ chặn khi Save (save_step_btn)
        return []

    def step_cycle_val_changed(self: "StrikeMachine", *_):
        """Viền đỏ + tooltip + khoá nút Add khi Start Cycle không hợp lệ."""
        box = self.ui.step_cycle_val
        if getattr(self, "_step_cycle_base_qss", None) is None:
            self._step_cycle_base_qss = box.styleSheet()
        problems = self._step_cycle_problems()
        if problems:
            box.setStyleSheet(self._step_cycle_base_qss
                              + "\nQSpinBox{border: 2px solid #DC2626;}")
            box.setToolTip("\n".join(problems))
        else:
            box.setStyleSheet(self._step_cycle_base_qss)
            box.setToolTip("")
        if not self._recipe_plan:                      # đang chạy recipe thì nút đã bị khoá
            self.ui.add_step_btn.setEnabled(not problems)
        return problems

    def _step_cycle_recheck_later(self: "StrikeMachine", *_):
        """Bảng đổi (thêm/xoá/sửa dòng) → kiểm tra lại sau khi bảng cập nhật xong."""
        if not getattr(self, "_step_cycle_pending", False):
            self._step_cycle_pending = True
            QTimer.singleShot(0, self._step_cycle_recheck_now)

    def _step_cycle_recheck_now(self: "StrikeMachine"):
        self._step_cycle_pending = False
        self.step_cycle_val_changed()

    def remove_step_btn(self: "StrikeMachine"):
        """Xoá step cuối cùng (xoá hết các dòng A/B của step đó)."""
        table = self.ui.list_step
        rows = self._step_rows(self._last_step_no())
        if not rows:
            if table.rowCount() > self._STEP_HEADER_ROWS:
                table.removeRow(table.rowCount() - 1)
            return
        if len(rows) > 1:
            for col in self._step_span_cols():
                table.setSpan(rows[0], col, 1, 1)            # bỏ gộp trước khi xoá
        for r in reversed(rows):
            table.removeRow(r)

    # ══════════════════════════════════════════════════════════════════════════
    # Recipe: chạy thông số của group theo từng step, đổi step theo số cycle
    # ──────────────────────────────────────────────────────────────────────────
    # - Px_Number_Test_Times tăng NGAY khi bắt đầu cycle mới → giá trị = cycle đang chạy.
    # - Step có Start Cycle = N áp dụng cho cycle N+1 trở đi: khi bộ đếm lên N+1
    #   (đầu cycle, còn ở giai đoạn dầu) thì ghi ngay thông số xuống PLC.
    # - Mỗi group (A/B) độc lập; group không có trong step → giữ thông số step trước.
    # - Ghi xong đọc lại để kiểm tra; chưa khớp thì ghi lại, quá số lần → alarm.
    # - Recipe chạy khi bấm Start, dừng khi Stop. Trong lúc chạy khoá ô SV + nút thêm/xoá step;
    #   muốn đổi thông số thì sửa trong bảng → áp dụng ngay (_recipe_table_edited).
    # ══════════════════════════════════════════════════════════════════════════
    # (cột bảng, tên ô SV, tag PLC, kiểu đổi đơn vị, key JSON, cột Excel, tên log, số lẻ)
    #   {g} = a/b, {p} = P1/P2. Ô/tag không có {g} → dùng chung (F.Temp = T0, cả máy 1 giá trị)
    _RECIPE_FIELDS = (
        (3, "t0_sv",             "T0_TemperatureSetting", "temp", "f_temp_c", "F.Temp (°C)",       "F",     1),
        (4, "{g}t_tube_sv",      "{p}_TempLimitHeater",   "temp", "p_temp_c", "P.Temp (°C)",       "P",     1),
        (5, "pressure_sv_{g}_1", "{p}_TemperatureSetting","temp", "h_temp_c", "H.Temp (°C)",       "H",     1),
        (6, "pressure_sv_{g}_5", "{p}_PressureSetting",   None,   "pressure", "Pressure",          "Pres",  2),
        (7, "pressure_sv_{g}_6", "{p}_Air_FillingTime",   "ms",   "fill_s",   "Filling Time (s)",  "Fill",  1),
        (8, "pressure_sv_{g}_7", "{p}_Air_HoldingTime",   "ms",   "hold_s",   "Holding Time (s)",  "Hold",  1),
        (9, "pressure_sv_{g}_8", "{p}_Air_ReleaseTime",   "ms",   "bleed_s",  "Bleeding Time (s)", "Bleed", 1),
    )

    _STEP_COL_CYCLE = 2            # cột Start Cycle (ngay sau Group)

    @staticmethod
    def _rf_global(f) -> bool:
        return "{g}" not in f[1]

    def _rf_widget(self: "StrikeMachine", f, g: str):
        return getattr(self.ui, f[1].format(g=g.lower()))

    def _rf_tag(self: "StrikeMachine", f, g: str) -> str:
        return f[2].format(p=self._RECIPE_GROUP_PLC[g])

    _RECIPE_GROUP_PLC   = {"A": "P1", "B": "P2"}

    _RECIPE_VERIFY_MS   = 1500     # chờ bao lâu rồi đọc lại để kiểm tra

    _RECIPE_MAX_RETRY   = 3        # ghi lại quá số lần này mà vẫn sai → alarm (vẫn tiếp tục thử)

    _RECIPE_RETRY_SLOW_MS = 10000  # sau khi alarm: 10 s thử lại 1 lần

    _RECIPE_HL_COLOR    = "#16A34A"   # màu chữ dòng step đang chạy

    _RECIPE_TEXT_COLOR  = "#334155"

    _RECIPE_HL_BG       = "#DCFCE7"   # nền xanh nhẹ dòng step đang chạy

    def _recipe_parse_table(self: "StrikeMachine"):
        """Đọc + kiểm tra bảng. Trả về (plan, errors)."""
        table = self.ui.list_step
        plan: dict = {}
        errors: list = []
        seen = set()
        cur_step = None
        first_row = None                      # dòng đầu của step (chứa ô gộp F.Temp)
        for r in range(self._STEP_HEADER_ROWS, table.rowCount()):
            it0 = table.item(r, 0)
            if it0 is not None and it0.data(Qt.ItemDataRole.UserRole) is not None:
                cur_step = it0.data(Qt.ItemDataRole.UserRole)
                if it0.text().strip() or first_row is None:
                    first_row = r             # dòng đầu step: ô Step No. có số
            step_no = cur_step
            it1 = table.item(r, 1)
            g = (it1.text() if it1 else "").replace("Group", "").strip().upper()
            if step_no is None or g not in self._RECIPE_GROUP_PLC:
                errors.append(f"Row {r + 1}: invalid step / group")
                continue
            if (step_no, g) in seen:
                errors.append(f"Step {step_no}: Group {g} appears twice")
                continue
            seen.add((step_no, g))
            try:
                start = int(float(table.item(r, self._STEP_COL_CYCLE).text()))
                vals = tuple(float(table.item(first_row if self._rf_global(f) else r, f[0]).text())
                             for f in self._RECIPE_FIELDS)
            except Exception:
                errors.append(f"Step {step_no} - Group {g}: invalid number")
                continue
            for f, v in zip(self._RECIPE_FIELDS, vals):
                col = f[0]
                w = self._rf_widget(f, g)
                if not (w.minimum() <= v <= w.maximum()):
                    hdr = table.horizontalHeaderItem(col)
                    name = hdr.text().rstrip(".") if hdr else f"col {col}"
                    errors.append(f"Step {step_no} - Group {g}: {name} = {v:g} "
                                  f"out of range [{w.minimum():g} .. {w.maximum():g}]")
            plan.setdefault(g, []).append((step_no, start, vals, r))

        for g, steps in plan.items():
            steps.sort(key=lambda st: st[0])
            if steps[0][1] != 0:
                errors.append(f"Group {g}: first step (Step {steps[0][0]}) must start at cycle 0")
            for prev, cur in zip(steps, steps[1:]):
                if cur[1] <= prev[1]:
                    errors.append(f"Group {g}: Step {cur[0]} start cycle ({cur[1]}) "
                                  f"must be greater than Step {prev[0]} ({prev[1]})")
        return plan, errors

    def _recipe_start(self: "StrikeMachine"):
        """Gọi khi Start: kiểm tra bảng, khoá UI, áp dụng step theo cycle hiện tại."""
        self._recipe_stop()
        if self.ui.list_step.rowCount() <= self._STEP_HEADER_ROWS:
            return                                   # không có step → chạy SV tay như cũ
        plan, errors = self._recipe_parse_table()
        if errors:
            self.logger.warning("[Recipe] Not started: %s", "; ".join(errors))
            ltmessage.warning(  # type: ignore
                self, self._tr("Warning", "警告", "Cảnh báo"),
                self._tr("Step table has errors, recipe NOT running:",
                         "步驟表有錯誤，配方未執行：",
                         "Bảng step có lỗi, KHÔNG chạy theo step:")
                + "\n\n" + "\n".join(errors[:10]),
                self._current_lang)
            return
        self._recipe_plan = plan
        self._recipe_active = {g: None for g in plan}
        self._recipe_retry = {g: 0 for g in plan}
        self._recipe_verify_token = {g: 0 for g in plan}
        self._recipe_forced = {}
        self._recipe_global = {}
        resume, self._recipe_resume = self._recipe_resume, False
        if resume:
            self._recipe_skip_restore(plan)   # app mở lại khi máy đang chạy → giữ step đã Skip
        else:
            self._recipe_skip_clear()         # Start mới → bỏ Skip cũ
        # Tự lưu bảng đang chạy → app tắt đột ngột thì mở lại vẫn nạp đúng bảng này
        try:
            self._recipe_save_file(plan)
        except Exception:
            self.logger.exception("[Recipe] Auto-save failed")
        self._recipe_lock_ui(True)
        self._step_btn_page(running=True)
        self.logger.info("[Recipe] Started: %s",
                         ", ".join(f"{g}={len(st)} step" for g, st in plan.items()))
        with self._data_lock:
            snapshot = dict(self.actual_data)
        self._recipe_tick(snapshot)

    def _group_count_mode(self: "StrikeMachine", g: str) -> bool:
        """True = group đang chạy theo số lần lặp, False = chạy vô hạn.
        Ưu tiên bit Px_BitCountTimes đọc từ PLC (trạng thái thật của máy), mất kết nối thì theo nút."""
        btn = getattr(self.ui, f"set_cycle_{g.lower()}_btn").isChecked()
        with self._data_lock:
            raw = self.input_data.get(f"{self._RECIPE_GROUP_PLC[g]}_BitCountTimes")
        return bool(raw) if (self.plc_writer_connection and raw is not None) else btn

    def _recipe_check_count_times(self: "StrikeMachine", only_group: str | None = None) -> list:
        """Group đang chạy theo số lần lặp: Start Cycle lớn nhất của step phải <= số lần lặp
        (pressure_sv_x_11), nếu không step đó sẽ không bao giờ chạy. Chạy vô hạn → bỏ qua."""
        if self.ui.list_step.rowCount() <= self._STEP_HEADER_ROWS:
            return []
        plan, errors = self._recipe_parse_table()
        if errors:
            return []                     # lỗi bảng đã được báo trong _recipe_start
        bad = []
        for g, steps in plan.items():
            if only_group is not None and g != only_group:
                continue
            if not steps or not self._group_count_mode(g):
                continue                  # chạy vô hạn → không giới hạn
            count = int(getattr(self.ui, f"pressure_sv_{g.lower()}_11").value())
            step_no, start_cycle = max(((s[0], s[1]) for s in steps), key=lambda x: x[1])
            if start_cycle > count:
                bad.append(self._tr(
                    f"Group {g}: Step {step_no} start cycle ({start_cycle}) > repeat count ({count})",
                    f"Group {g}：步驟 {step_no} 起始循環 ({start_cycle}) > 重複次數 ({count})",
                    f"Group {g}: Step {step_no} có Start Cycle ({start_cycle}) > số lần lặp ({count})"))
        return bad

    def _recipe_cycle_guard(self: "StrikeMachine", g: str, checked: bool, btn, flag_attr: str) -> bool:
        """Khi người dùng BẬT Heat/Pressure của group: nếu cycle của bảng step không phù hợp
        với số lần lặp → cảnh báo, trả nút về OFF, return False. Tắt hoặc lệnh từ PLC → cho qua."""
        if not checked or self.init_signal or getattr(self, flag_attr, False):
            return True
        bad = self._recipe_check_count_times(only_group=g)
        if not bad:
            return True
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)
        self.logger.warning("[Recipe] Group %s blocked, step cycle mismatch: %s", g, "; ".join(bad))
        ltmessage.warning(  # type: ignore
            self, self._tr("Warning", "警告", "Cảnh báo"),
            self._tr("Step cycle does not match the repeat count:",
                     "步驟循環與重複次數不符：",
                     "Cycle của step không phù hợp với số lần lặp:")
            + "\n\n" + "\n".join(bad),
            self._current_lang)
        return False

    def _recipe_stop(self: "StrikeMachine"):
        if not self._recipe_plan:
            return
        self._recipe_lock_ui(False)
        for g in self._recipe_plan:
            self._clear_alarm(f"Recipe {g}")
        self._recipe_plan = None
        self._recipe_active = {}
        self._recipe_forced = {}
        self._recipe_highlight()
        self._recipe_show_step()
        self._step_btn_page(running=False)
        self.logger.info("[Recipe] Stopped")

    def _step_btn_stack(self: "StrikeMachine"):
        """Stacked widget chứa các nút trang step."""
        return getattr(self.ui, "step_btn_stackedWidget", None)

    def _step_btn_page(self: "StrikeMachine", running: bool):
        """Đang chạy recipe → trang có nút Skip Step; dừng → trang nút chỉnh sửa (idx 0)."""
        stack = self._step_btn_stack()
        if stack is None:
            return
        if not running:
            stack.setCurrentIndex(0)
            return
        w = self.ui.skip_step_btn                  # tìm trang chứa skip_step_btn (không phụ thuộc idx)
        while w is not None and w.parentWidget() is not None and stack.indexOf(w) < 0:
            w = w.parentWidget()
        idx = stack.indexOf(w) if w is not None else -1
        stack.setCurrentIndex(idx if idx >= 0 else min(2, stack.count() - 1))

    def skip_step_btn(self: "StrikeMachine"):
        """Chuyển ngay sang step kế tiếp, không đợi tới Start Cycle."""
        if not self._recipe_plan:
            return
        active = [n for n in self._recipe_active.values() if n is not None]
        cur = max(active, default=0)
        nxt = min((st[0] for steps in self._recipe_plan.values() for st in steps if st[0] > cur),
                  default=None)
        if nxt is None:
            ltmessage.information(self, self._tr("Info", "訊息", "Thông báo"),  # type: ignore
                                  self._tr("Already at the last step.", "已是最後一個步驟。",
                                           "Đang ở step cuối cùng."),
                                  self._current_lang)
            return
        with self._data_lock:
            snapshot = dict(self.actual_data)
        # Mỗi group nhảy tới step cuối cùng của nó có số <= nxt (group không có step nxt giữ step trước)
        for g, steps in self._recipe_plan.items():
            target = max((st[0] for st in steps if st[0] <= nxt), default=None)
            if target is not None:
                self._recipe_forced[g] = max(target, self._recipe_forced.get(g, 0))
        self.logger.info("[Recipe] Skip -> Step %d", nxt)
        self._recipe_skip_save(snapshot)
        self._recipe_tick(snapshot)

    # ── Lưu trạng thái Skip (tắt/mở app khi máy vẫn chạy không bị lùi step) ──
    def _recipe_skip_file(self: "StrikeMachine") -> Path:
        return Path(self.stk_mch_folder) / "DB_address" / "step_recipe_skip.json"

    @staticmethod
    def _recipe_plan_sig(plan: dict) -> str:
        import hashlib
        return hashlib.md5(repr(sorted(plan.items())).encode("utf-8")).hexdigest()

    def _recipe_cycle_now(self: "StrikeMachine", g: str, snapshot: dict):
        raw = snapshot.get(f"{self._RECIPE_GROUP_PLC[g]}_Number_Test_Times")
        try:
            return int(raw) if raw is not None else None
        except (TypeError, ValueError):
            return None

    def _recipe_skip_save(self: "StrikeMachine", snapshot: dict):
        try:
            data = {
                "plan_sig": self._recipe_plan_sig(self._recipe_plan),
                "forced": self._recipe_forced,
                "cycles": {g: self._recipe_cycle_now(g, snapshot) for g in self._recipe_forced},
            }
            f = self._recipe_skip_file()
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, f)
        except Exception:
            self.logger.exception("[Recipe] Save skip state failed")

    def _recipe_skip_clear(self: "StrikeMachine"):
        try:
            self._recipe_skip_file().unlink(missing_ok=True)
        except Exception:
            self.logger.exception("[Recipe] Clear skip state failed")

    def _recipe_skip_restore(self: "StrikeMachine", plan: dict):
        """Chỉ khôi phục khi: bảng step không đổi và cycle PLC không bị reset (không nhỏ hơn lúc Skip)."""
        f = self._recipe_skip_file()
        if not f.exists():
            return
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            self.logger.exception("[Recipe] Read skip state failed")
            self._recipe_skip_clear()
            return
        if data.get("plan_sig") != self._recipe_plan_sig(plan):
            self.logger.info("[Recipe] Skip state ignored: step table changed")
            self._recipe_skip_clear()
            return
        with self._data_lock:
            snapshot = dict(self.actual_data)
        for g, step_no in (data.get("forced") or {}).items():
            if g not in plan:
                continue
            saved = (data.get("cycles") or {}).get(g)
            now = self._recipe_cycle_now(g, snapshot)
            if saved is not None and now is not None and now < saved:
                self.logger.info("[Recipe] Skip state ignored for %s: cycle reset (%s < %s)", g, now, saved)
                continue
            self._recipe_forced[g] = int(step_no)
        if self._recipe_forced:
            self.logger.info("[Recipe] Skip state restored: %s", self._recipe_forced)

    def _product_code(self: "StrikeMachine") -> str:
        """Mã sản phẩm ghi vào lịch sử: khi recipe chạy, code_display đang hiện 'Step x'
        nên lấy mã đã lưu trước khi Start."""
        if self._recipe_code_backup is not None:
            return self._recipe_code_backup
        return self.ui.code_display.text()

    def _recipe_show_step(self: "StrikeMachine"):
        """Hiện step đang chạy lên code_display; dừng recipe thì trả lại nội dung cũ."""
        box = self.ui.code_display
        if not self._recipe_plan:
            if self._recipe_code_backup is not None:
                box.setText(self._recipe_code_backup)
                self._recipe_code_backup = None
            box.setReadOnly(False)
            return
        if self._recipe_code_backup is None:
            self._recipe_code_backup = box.text()
        box.setReadOnly(True)
        active = {g: n for g, n in self._recipe_active.items() if n is not None}
        if not active:
            text = ""
        elif len(set(active.values())) == 1:
            text = f"Step {next(iter(active.values()))}"
        else:
            text = " | ".join(f"{g}: Step {n}" for g, n in sorted(active.items()))
        box.setText(text)

    def _recipe_tick(self: "StrikeMachine", snapshot: dict):
        """Gọi mỗi lần đọc ACTUAL: tính step cần chạy theo cycle, đổi step nếu khác."""
        if not self._recipe_plan:
            return
        for g, steps in self._recipe_plan.items():
            raw = snapshot.get(f"{self._RECIPE_GROUP_PLC[g]}_Number_Test_Times")
            forced = self._recipe_forced.get(g)
            if raw is None and forced is None:
                continue
            cycle = int(raw) if raw is not None else 0
            done = max(cycle - 1, 0)     # cycle đang chạy = cycle → đã xong cycle-1
            target = steps[0]
            for st in steps:
                if st[1] <= done or (forced is not None and st[0] <= forced):
                    target = st          # theo cycle, hoặc đã Skip tới (không lùi lại)
                else:
                    break
            if target[0] != self._recipe_active.get(g):
                self._recipe_apply(g, target, cycle)

    def _recipe_apply(self: "StrikeMachine", g: str, step, cycle: int):
        step_no, _, vals, _ = step
        self._recipe_active[g] = step_no
        self._recipe_retry[g] = 0
        self._recipe_update_global()
        self._recipe_set_sv_widgets(g, vals)
        self._recipe_write(g, vals)
        self._recipe_highlight()
        self._recipe_show_step()
        self.logger.info("[Recipe] Group %s -> Step %d (cycle %d): %s", g, step_no, cycle,
                         " ".join(f"{f[6]}={v:g}" for f, v in zip(self._RECIPE_FIELDS, vals)))
        self._recipe_schedule_verify(g, step_no)

    def _recipe_resync(self: "StrikeMachine"):
        if not self._recipe_plan:
            return
        for g, n in self._recipe_active.items():
            if n is None:
                continue
            vals = next(st[2] for st in self._recipe_plan[g] if st[0] == n)
            self._recipe_retry[g] = 0
            self._recipe_write(g, vals)
            self._recipe_schedule_verify(g, n)
            self.logger.info("[Recipe] PLC reconnected -> rewrite Group %s Step %d", g, n)

    def _recipe_update_global(self: "StrikeMachine"):
        """Ô dùng chung (F.Temp/T0) lấy theo group đang ở step cao nhất (bằng nhau → A)."""
        best = None
        for g in sorted(self._recipe_active):
            n = self._recipe_active[g]
            if n is not None and (best is None or n > best[1]):
                best = (g, n)
        if best is None:
            self._recipe_global = {}
            return
        g, n = best
        vals = next(st[2] for st in self._recipe_plan[g] if st[0] == n)
        self._recipe_global = {i: vals[i] for i, f in enumerate(self._RECIPE_FIELDS)
                               if self._rf_global(f)}

    def _recipe_expected(self: "StrikeMachine", g: str, vals) -> list:
        """[(field, giá trị cần có)] — ô dùng chung lấy theo _recipe_global."""
        glob = getattr(self, "_recipe_global", {}) or {}
        return [(f, glob.get(i, v) if self._rf_global(f) else v)
                for i, (f, v) in enumerate(zip(self._RECIPE_FIELDS, vals))]

    def _recipe_set_sv_widgets(self: "StrikeMachine", g: str, vals):
        """Hiển thị thông số step lên các ô SV (không phát signal ghi PLC)."""
        for f, v in self._recipe_expected(g, vals):
            w = self._rf_widget(f, g)
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)
        self._sync_temp_sv_mirror()

    def _recipe_write(self: "StrikeMachine", g: str, vals) -> bool:
        worker = getattr(self, "plc_writer_worker", None)
        if not self.plc_writer_connection or worker is None:
            return False
        for f, v in self._recipe_expected(g, vals):
            kind = f[3]
            if kind == "temp":
                v = self.cal_fah_to_cel(v)
            elif kind == "ms":
                v = self.cal_sec_to_msec(v)
            worker.write_value.emit(self._rf_tag(f, g), v)
        return True

    def _recipe_schedule_verify(self: "StrikeMachine", g: str, step_no: int, delay_ms: int | None = None):
        token = self._recipe_verify_token.get(g, 0) + 1
        self._recipe_verify_token[g] = token
        QTimer.singleShot(delay_ms or self._RECIPE_VERIFY_MS, self,
                          lambda: self._recipe_verify(g, step_no, token))

    def _recipe_verify(self: "StrikeMachine", g: str, step_no: int, token: int):
        """Đọc lại giá trị trên PLC, chưa khớp thì ghi lại; quá số lần → alarm."""
        if (not self._recipe_plan or self._recipe_active.get(g) != step_no
                or self._recipe_verify_token.get(g) != token):
            return                                    # đã dừng / đã sang step khác
        step = next(st for st in self._recipe_plan[g] if st[0] == step_no)
        vals = step[2]
        with self._data_lock:
            src = {**self.input_data, **self.actual_data}
        wrong = []
        for f, v in self._recipe_expected(g, vals):
            kind, suffix = f[3], self._rf_tag(f, g)
            raw = src.get(suffix)
            if raw is None:
                continue                              
            if kind == "temp":
                got, tol = self.for_display_temp(float(raw)), 0.15
            elif kind == "ms":
                got, tol = float(raw) / 1000.0, 0.01
            else:
                got, tol = float(raw), 0.005
            if abs(got - v) > tol:
                wrong.append(f"{suffix}={got:g} (need {v:g})")

        if not wrong:
            self._recipe_retry[g] = 0
            self._clear_alarm(f"Recipe {g}")
            return

        self._recipe_retry[g] += 1
        n = self._recipe_retry[g]
        if n <= self._RECIPE_MAX_RETRY + 1 or n % 10 == 0:
            self.logger.warning("[Recipe] Group %s Step %d mismatch (try %d): %s",
                                g, step_no, n, ", ".join(wrong))
        if n > self._RECIPE_MAX_RETRY:
            self._raise_alarm(f"Recipe {g}", ALARM_WARNING,
                              f"Step {step_no}: PLC chưa nhận thông số ({', '.join(wrong)})")
        self._recipe_write(g, vals)
        # Đã báo alarm → thử lại thưa hơn để không ghi PLC liên tục
        delay = self._RECIPE_VERIFY_MS if n <= self._RECIPE_MAX_RETRY else self._RECIPE_RETRY_SLOW_MS
        self._recipe_schedule_verify(g, step_no, delay)

    def _recipe_highlight(self: "StrikeMachine"):
        """Tô màu chữ + nền xanh nhẹ cho các dòng step đang chạy; dòng khác trả về màu chẵn/lẻ."""
        table = self.ui.list_step
        hl, normal = QColor(self._RECIPE_HL_COLOR), QColor(self._RECIPE_TEXT_COLOR)
        hl_bg = QColor(self._RECIPE_HL_BG)
        active = {(n, g) for g, n in self._recipe_active.items() if n is not None}
        active_steps = {n for n, _ in active}
        cur_step = None
        for r in range(self._STEP_HEADER_ROWS, table.rowCount()):
            it0, it1 = table.item(r, 0), table.item(r, 1)
            if it0 is not None and it0.data(Qt.ItemDataRole.UserRole) is not None:
                cur_step = it0.data(Qt.ItemDataRole.UserRole)
            g = (it1.text() if it1 else "").replace("Group", "").strip().upper()
            base_bg = self._COLOR_EVEN if (cur_step or 0) % 2 == 0 else self._COLOR_ODD
            on = (cur_step, g) in active
            step_on = cur_step in active_steps
            span_cols = self._step_span_cols()
            for c in range(table.columnCount()):
                it = table.item(r, c)
                if it is not None:
                    c_on = step_on if c in span_cols else on   # ô gộp theo trạng thái cả step
                    it.setForeground(hl if c_on else normal)
                    it.setData(Qt.ItemDataRole.BackgroundRole, hl_bg if c_on else base_bg)

    def _recipe_lock_ui(self: "StrikeMachine", locked: bool):
        self.ui.list_step.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked)
        for w in (self.ui.add_step_btn, self.ui.remove_step_btn, self.ui.reset_step_btn,
                  self.ui.save_step_btn, self.ui.import_step_btn, self.ui.a_select_btn, self.ui.b_select_btn,
                  self.ui.step_cycle_val):
            w.setEnabled(not locked)
        if not locked:
            QTimer.singleShot(0, self.step_cycle_val_changed)
        for g in (self._recipe_plan or {}):
            for f in self._RECIPE_FIELDS:
                self._rf_widget(f, g).setReadOnly(locked)
            mirror = TEMP_SV_MIRROR.get(f"pressure_sv_{g.lower()}_1")
            if mirror:
                getattr(self.ui, mirror[1]).setReadOnly(locked)

    def _recipe_table_edited(self: "StrikeMachine", *_):
        """Ô trong bảng đổi khi recipe đang chạy → gom lại, áp dụng 1 lần sau khi bảng cập nhật xong.
        (itemChanged cũng phát khi tô màu dòng; _recipe_apply_table_edit tự bỏ qua nếu số liệu không đổi.)"""
        if not getattr(self, "_recipe_plan", None) or getattr(self, "_recipe_edit_busy", False):
            return
        if not getattr(self, "_recipe_edit_pending", False):
            self._recipe_edit_pending = True
            QTimer.singleShot(0, self._recipe_apply_table_edit)

    def _recipe_apply_table_edit(self: "StrikeMachine"):
        self._recipe_edit_pending = False
        old_plan = self._recipe_plan
        if not old_plan:
            return
        plan, errors = self._recipe_parse_table()
        if not errors and set(plan) != set(old_plan):
            errors = ["Group list changed"]
        if errors:
            self.logger.warning("[Recipe] Table edit rejected: %s", "; ".join(errors))
            self._recipe_edit_busy = True
            try:
                self._step_fill_table(self._recipe_plan_rows(old_plan))   # trả bảng về plan đang chạy
                self._recipe_highlight()
            finally:
                self._recipe_edit_busy = False
            ltmessage.warning(  # type: ignore
                self, self._tr("Warning", "警告", "Cảnh báo"),
                self._tr("Invalid value, change reverted:",
                         "數值無效，已還原：",
                         "Giá trị không hợp lệ, đã trả lại như cũ:")
                + "\n\n" + "\n".join(errors[:10]),
                self._current_lang)
            return

        def _key(p):   # bỏ số dòng (st[3]) khi so sánh
            return {g: [st[:3] for st in steps] for g, steps in p.items()}
        if _key(plan) == _key(old_plan):
            return                                     # chỉ đổi màu / không đổi số liệu

        def _vals(p, g, n):
            return next((st[2] for st in p[g] if st[0] == n), None)
        old_global = dict(getattr(self, "_recipe_global", {}) or {})
        self._recipe_plan = plan
        self._recipe_update_global()
        global_changed = self._recipe_global != old_global
        for g, n in self._recipe_active.items():
            if n is None:
                continue
            new_vals = _vals(plan, g, n)
            if new_vals is None:
                continue
            if global_changed or new_vals != _vals(old_plan, g, n):
                self._recipe_retry[g] = 0
                self._recipe_set_sv_widgets(g, new_vals)
                self._recipe_write(g, new_vals)
                self._recipe_schedule_verify(g, n)
                self.logger.info("[Recipe] Group %s Step %d edited while running: %s", g, n,
                                 " ".join(f"{f[6]}={v:g}" for f, v in zip(self._RECIPE_FIELDS, new_vals)))
        try:
            self._recipe_save_file(plan)               # giữ file khớp bảng đang chạy
        except Exception:
            self.logger.exception("[Recipe] Auto-save after edit failed")
        with self._data_lock:
            snapshot = dict(self.actual_data)
        if self._recipe_forced:
            self._recipe_skip_save(snapshot)           # cập nhật chữ ký bảng cho trạng thái Skip
        self._recipe_tick(snapshot)                    # Start Cycle đổi → có thể sang step khác

    # ── Lưu / nạp bảng step (DB_address/step_recipe.json) ─────────────────────
    def _recipe_file(self: "StrikeMachine") -> Path:
        return Path(self.stk_mch_folder) / "DB_address" / "step_recipe.json"

    def save_step_btn(self: "StrikeMachine"):
        plan, errors = self._recipe_parse_table()
        # Cycle step vs số lần lặp: không chặn ở đây, kiểm tra khi bật Heat/Pressure
        try:
            self._recipe_save_file(plan)
        except Exception as e:
            self.logger.exception("[Recipe] Save failed")
            ltmessage.error(self, "Error", f"Save failed: {e}", self._current_lang)  # type: ignore
            return
        if errors:
            ltmessage.warning(  # type: ignore
                self, self._tr("Warning", "警告", "Cảnh báo"),
                self._tr("Saved, but the table has errors:", "已保存，但表格有錯誤：",
                         "Đã lưu, nhưng bảng còn lỗi:") + "\n\n" + "\n".join(errors[:10]),
                self._current_lang)
        else:
            ltmessage.information(  # type: ignore
                self, self._tr("Info", "訊息", "Thông báo"),
                self._tr("Step table saved.", "步驟表已保存。", "Đã lưu bảng step."),
                self._current_lang)

    def _recipe_plan_rows(self: "StrikeMachine", plan: dict) -> list:
        """plan → list dict (nhiệt độ đổi về °C), sắp theo step, group."""
        rows = []
        for g, steps in plan.items():
            for step_no, start, vals, _ in steps:
                d = {"step": step_no, "group": g, "start_cycle": start}
                for f, v in zip(self._RECIPE_FIELDS, vals):
                    d[f[4]] = round(self.cal_fah_to_cel(v), 3) if f[3] == "temp" else v  # nhiệt độ lưu °C
                rows.append(d)
        rows.sort(key=lambda d: (d["step"], d["group"]))
        return rows

    def _recipe_save_file(self: "StrikeMachine", plan: dict) -> None:
        """Ghi plan ra step_recipe.json (ghi file tạm rồi thay thế → không hỏng file nếu tắt giữa chừng)."""
        rows = self._recipe_plan_rows(plan)
        path = self._recipe_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"version": 1, "steps": rows}, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        self.logger.info("[Recipe] Saved %d rows -> %s", len(rows), path)
        self._step_saved_snapshot = self._step_snapshot()

    def _recipe_load(self: "StrikeMachine"):
        path = self._recipe_file()
        if not path.is_file():
            return
        try:
            rows = json.loads(path.read_text(encoding="utf-8")).get("steps", [])
            n = self._step_fill_table(rows)
            self.logger.info("[Recipe] Loaded %d steps from %s", n, path)
        except Exception:
            self.logger.exception("[Recipe] Load failed: %s", path)
        self._step_saved_snapshot = self._step_snapshot()

    def _step_fill_table(self: "StrikeMachine", rows: list) -> int:
        """Đổ danh sách dict {step, group, start_cycle, <key JSON của _RECIPE_FIELDS>}
        vào list_step (thay toàn bộ bảng). Nhiệt độ trong dict là °C. Trả về số step.
        File cũ (chỉ có temp_c = H.Temp) → F/P.Temp lấy theo ô SV hiện tại."""
        by_step: dict = {}
        for d in rows:
            g = d.get("group")
            if g not in self._RECIPE_GROUP_PLC:
                continue
            vals = []
            for f in self._RECIPE_FIELDS:
                raw = d.get(f[4])
                if raw is None and f[4] == "h_temp_c":
                    raw = d.get("temp_c")
                if raw is None:
                    vals.append(self._rf_widget(f, g).value())
                else:
                    vals.append(self.for_display_temp(float(raw)) if f[3] == "temp" else float(raw))
            by_step.setdefault(int(d["step"]), []).append((g, int(d["start_cycle"]), tuple(vals)))
        self.ui.list_step.setRowCount(self._STEP_HEADER_ROWS)
        for step_no in sorted(by_step):
            self._append_step(step_no, sorted(by_step[step_no], key=lambda x: x[0]))
        return len(by_step)

    # ── Xuất / nhập bảng step ra file Excel ───────────────────────────────────
    # Cột file Excel (nhiệt độ luôn lưu °C để đổi đơn vị hiển thị không bị sai)
    _STEP_XLSX_COLS = (
        (("Step", "step"), ("Group", "group"), ("Start Cycle", "start_cycle"))
        + tuple((f[5], f[4]) for f in _RECIPE_FIELDS)
    )

    def _step_folder(self: "StrikeMachine") -> Path:
        folder = Path(self.stk_mch_folder) / "Step File"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def save_as_step_btn(self: "StrikeMachine"):
        """Xuất bảng step đang hiển thị ra file Excel."""
        if self.ui.list_step.rowCount() <= self._STEP_HEADER_ROWS:
            ltmessage.warning(self, self._tr("Warning", "警告", "Cảnh báo"),  # type: ignore
                              self._tr("Step table is empty.", "步驟表為空。", "Bảng step đang trống."),
                              self._current_lang)
            return
        plan, errors = self._recipe_parse_table()
        if errors:
            ltmessage.warning(  # type: ignore
                self, self._tr("Warning", "警告", "Cảnh báo"),
                self._tr("NOT exported. The table has errors:", "未匯出。表格有錯誤：",
                         "KHÔNG xuất file. Bảng còn lỗi:") + "\n\n" + "\n".join(errors[:10]),
                self._current_lang)
            return
        default = self._step_folder() / f"Step_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        file_str, _ = QFileDialog.getSaveFileName(
            self, "Save Step File", str(default), "Excel Files (*.xlsx)")
        if not file_str:
            return
        path = Path(file_str)
        if path.suffix.lower() != ".xlsx":
            path = path.with_suffix(".xlsx")
        rows = self._recipe_plan_rows(plan)
        df = pd.DataFrame([[d[k] for _, k in self._STEP_XLSX_COLS] for d in rows],
                          columns=[h for h, _ in self._STEP_XLSX_COLS])
        try:
            with pd.ExcelWriter(path, engine="openpyxl") as xw:
                df.to_excel(xw, sheet_name="Steps", index=False)
                ws = xw.sheets["Steps"]
                for i, (h, _) in enumerate(self._STEP_XLSX_COLS):
                    ws.column_dimensions[chr(ord("A") + i)].width = max(10, len(h) + 2)
        except Exception as e:
            self.logger.exception("[save_as_step_btn] Export failed: %s", path)
            ltmessage.error(self, "Error", f"Export failed!\n\n{e}", self._current_lang)  # type: ignore
            return
        self.logger.info("[save_as_step_btn] Exported %d rows -> %s", len(rows), path)
        ltmessage.information(  # type: ignore
            self, self._tr("Info", "訊息", "Thông báo"),
            self._tr("Exported:", "已匯出：", "Đã xuất file:") + f"\n{path}",
            self._current_lang)

    def import_step_btn(self: "StrikeMachine"):
        """Đọc file Excel step → đưa vào bảng (chưa lưu) để người dùng chỉnh rồi bấm Save."""
        file_str, _ = QFileDialog.getOpenFileName(
            self, "Select Step File", str(self._step_folder()), "Excel Files (*.xlsx *.xls)")
        if not file_str:
            return
        path = Path(file_str)
        try:
            df = pd.read_excel(path, sheet_name=0)
        except Exception as e:
            ltmessage.error(self, "Import Error", f"Cannot read file!\n\n{e}", self._current_lang)  # type: ignore
            return

        df.columns = [str(c).strip() for c in df.columns]
        missing = [h for h, _ in self._STEP_XLSX_COLS if h not in df.columns]
        if missing:
            ltmessage.error(  # type: ignore
                self, "Invalid File Format",
                self._tr("Missing columns:", "缺少欄位：", "Thiếu cột:") + "\n" + "\n".join(missing),
                self._current_lang)
            return

        rows, errors = [], []
        for i, rec in df.iterrows():
            if all(pd.isna(rec[h]) for h, _ in self._STEP_XLSX_COLS):
                continue                                         # bỏ dòng trống
            line = int(i) + 2                                   # số dòng trong Excel (có header)
            try:
                d = {k: rec[h] for h, k in self._STEP_XLSX_COLS}
                d["group"] = str(d["group"]).replace("Group", "").strip().upper()
                if d["group"] not in self._RECIPE_GROUP_PLC:
                    raise ValueError(f"group '{rec['Group']}'")
                d["step"] = int(float(d["step"]))
                d["start_cycle"] = int(float(d["start_cycle"]))
                for k in (f[4] for f in self._RECIPE_FIELDS):
                    d[k] = float(d[k])
                    if pd.isna(d[k]):
                        raise ValueError(f"{k} empty")
                rows.append(d)
            except Exception as e:
                errors.append(f"Row {line}: {e}")
        if errors or not rows:
            ltmessage.error(  # type: ignore
                self, "Invalid File Format",
                "\n".join(errors[:10]) if errors else self._tr("No step data.", "沒有步驟資料。",
                                                                "File không có dữ liệu step."),
                self._current_lang)
            return

        if self.ui.list_step.rowCount() > self._STEP_HEADER_ROWS:
            reply = ltmessage.question(  # type: ignore
                self, self._tr("Confirm", "確認", "Xác nhận"),
                self._tr("Replace the current step table with this file?",
                         "以此檔案取代目前的步驟表？",
                         "Thay bảng step hiện tại bằng file này?"),
                self._current_lang)
            if reply != ltmessage.Yes:
                return

        n = self._step_fill_table(rows)
        self.logger.info("[import_step_btn] Imported %d steps from %s", n, path)
        _, table_errors = self._recipe_parse_table()
        table_errors += self._recipe_check_count_times()
        msg = self._tr(f"Imported {n} steps. Edit if needed, then press Save.",
                       f"已匯入 {n} 個步驟。可調整後按 Save 保存。",
                       f"Đã nhập {n} step. Chỉnh sửa nếu cần rồi bấm Save để lưu.")
        if table_errors:
            ltmessage.warning(  # type: ignore
                self, self._tr("Warning", "警告", "Cảnh báo"),
                msg + "\n\n" + self._tr("Please check:", "請檢查：", "Cần kiểm tra:")
                + "\n" + "\n".join(table_errors[:10]),
                self._current_lang)
        else:
            ltmessage.information(self, self._tr("Info", "訊息", "Thông báo"),  # type: ignore
                                  msg, self._current_lang)

    # ── Cảnh báo rời trang step khi bảng chưa lưu ─────────────────────────────
    def _step_snapshot(self: "StrikeMachine") -> tuple:
        """Nội dung bảng step (chữ trong từng ô) để so sánh có thay đổi hay không."""
        t = self.ui.list_step
        return tuple(
            tuple((t.item(r, c).text() if t.item(r, c) else "") for c in range(t.columnCount()))
            for r in range(self._STEP_HEADER_ROWS, t.rowCount())
        )

    def _step_is_dirty(self: "StrikeMachine") -> bool:
        return self._step_snapshot() != self._step_saved_snapshot

    def _step_discard_changes(self: "StrikeMachine"):
        """Bỏ thay đổi chưa lưu: nạp lại bảng đã lưu, chưa lưu lần nào thì xoá trắng."""
        if self._recipe_file().is_file():
            self._recipe_load()
        else:
            self.ui.list_step.setRowCount(self._STEP_HEADER_ROWS)
            self._step_saved_snapshot = self._step_snapshot()
        self.logger.info("[Recipe] Unsaved step changes discarded")

    def _install_step_leave_guard(self: "StrikeMachine"):
        """
        Bọc setCurrentWidget / setCurrentIndex của stackedWidget_2 → mọi lệnh chuyển
        trang trong code đều đi qua _step_can_leave() TRƯỚC khi đổi trang.
        """
        stacked = self.ui.stackedWidget_2
        orig_set_widget = stacked.setCurrentWidget
        orig_set_index = stacked.setCurrentIndex

        def set_widget(w):
            if self._step_can_leave(w):
                orig_set_widget(w)

        def set_index(i):
            if self._step_can_leave(stacked.widget(i)):
                orig_set_index(i)

        stacked.setCurrentWidget = set_widget   # type: ignore[method-assign]
        stacked.setCurrentIndex = set_index     # type: ignore[method-assign]

    def _step_can_leave(self: "StrikeMachine", target) -> bool:
        """Hỏi trước khi rời trang step mà bảng chưa lưu. True = cho chuyển trang."""
        stacked = self.ui.stackedWidget_2
        current = stacked.currentWidget()
        if target is self.ui.step_setting_page:
            if current is not target:
                # Nhớ nút sidebar đang chọn để trả lại nếu người dùng chọn ở lại
                self._step_page_nav_btn = self.ui.left_side_btn_group.checkedButton()
            return True
        if current is not self.ui.step_setting_page or not self._step_is_dirty():
            return True

        stay = ltmessage.question(  # type: ignore
            self, self._tr("Unsaved data", "資料未保存", "Chưa lưu dữ liệu"),
            self._tr("The step table has not been saved. Stay on this page?",
                     "步驟表尚未保存。留在此頁面？",
                     "Bảng step chưa được lưu. Ở lại trang này?"),
            self._current_lang)
        if stay:
            # Nút sidebar vừa bấm đã đổi trạng thái chọn → trả lại nút cũ
            btn = self._step_page_nav_btn
            if btn is not None and not btn.isChecked():
                btn.blockSignals(True)
                btn.setChecked(True)
                btn.blockSignals(False)
            return False
        self._step_discard_changes()
        return True

    def _validate_import_df(self: "StrikeMachine", df) -> tuple[bool, str]:
        """
        Validate DataFrame from imported Excel file.
        Returns: (is_valid: bool, error_message: str)
        """
        errors = []

        if df.shape[1] < 5:
            return False, (
                f"File is missing columns!\n"
            )

        if df.shape[0] < 15:
            return False, (
                f"File is missing data rows!\n"
                f"Required at least 15 rows, current file only has {df.shape[0]} row(s)."
            )

        for i, expected_name in enumerate(EXPECTED_ROW_NAMES):
            row_idx = i + 2
            if row_idx >= df.shape[0]:
                errors.append(f"• Row {row_idx + 1}: Missing parameter '{expected_name}'.")
                continue
            cell_val = str(df.iloc[row_idx][0]).strip() if pd.notna(df.iloc[row_idx][0]) else ""
            if expected_name.lower() not in cell_val.lower():
                errors.append(
                    f"• Row {row_idx + 1}: Parameter name mismatch."
                )

        group_cols = {"Group A": 1, "Group B": 2, "Group C": 3}
        for row_idx in range(2, min(15, df.shape[0])):
            for group_name, col_idx in group_cols.items():
                cell = df.iloc[row_idx][col_idx]
                if pd.isna(cell):
                    continue
                try:
                    float(str(cell).strip())
                except ValueError:
                    pass

        for row_idx in range(9, 13):
            if row_idx >= df.shape[0]:
                break
            cell = df.iloc[row_idx][4]
            if pd.isna(cell):
                continue
            try:
                float(str(cell).strip())
            except ValueError:
                pass

        if errors:
            return False, "File format is invalid:\n\n" + "\n".join(errors)

        return True, ""

    def setup_step_btn(self: "StrikeMachine"):
        if self._any_plc_toggle_on():
            return
        try:
            stk_mch_file = Path(self.stk_mch_folder)/ "Setting File"
            file_str, _ = QFileDialog.getOpenFileName(
                self,
                "Select Group Data File",
                str(stk_mch_file),
                "Excel Files (*.xlsx *.xls)"
            )
            if not file_str:
                return
            path = Path(file_str)

            try:
                df = pd.read_excel(path, sheet_name=0, header=None)
            except Exception as e:
                ltmessage.error(self, "Import Error", f"Cannot read file!\n\nError: {e}")
                return
            is_valid, error_msg = self._validate_import_df(df)
            if not is_valid:
                ltmessage.error(self, "Invalid File Format", error_msg)
                return

            self.ui.code_display.setText(str(df.iloc[0][0]).strip() if pd.notna(df.iloc[0][0]) else "")
            for i in range(2, len(df)):
                column = df.iloc[i]
                name_raw = str(column[0]).strip() if pd.notna(column[0]) else ""
                if name_raw == "" or name_raw.lower() == "nan":
                    break
                try:
                    if i > 8:
                        value_a_raw = str(column[1]).strip()
                        value_a = self.for_display_temp(float(value_a_raw))
                    else:
                        value_a_raw = str(column[1]).strip()
                        value_a = float(value_a_raw)
                except:
                    value_a = 0
                self.list_for_import_a[i-2].blockSignals(True)
                self.list_for_import_a[i-2].setValue(value_a)   # type: ignore
                
                try:
                    if i > 8:
                        value_b_raw = str(column[2]).strip()
                        value_b = self.for_display_temp(float(value_b_raw))
                    else:
                        value_b_raw = str(column[2]).strip()
                        value_b = float(value_b_raw)
                except:
                    value_b = 0
                self.list_for_import_b[i-2].blockSignals(True)
                self.list_for_import_b[i-2].setValue(value_b)   # type: ignore
                
                try:
                    if i > 8:
                        value_c_raw = str(column[3]).strip()
                        value_c = self.for_display_temp(float(value_c_raw))
                    else:
                        value_c_raw = str(column[3]).strip()
                        value_c = float(value_c_raw)
                except:
                    value_c = 0
                self.list_for_import_c[i-2].blockSignals(True)
                self.list_for_import_c[i-2].setValue(value_c)   # type: ignore

                if i >= 9  and i <=12:
                    try:
                        value_t0_raw = str(column[4]).strip()
                        value_t0 = self.for_display_temp(float(value_t0_raw))
                    except:
                        value_t0 = 0
                    self.list_for_import_t0[i-9].blockSignals(True)
                    self.list_for_import_t0[i-9].setValue(value_t0)

            self.ui.at_sv.blockSignals(True)
            self.ui.at_sv.setValue(self.ui.pressure_sv_a_1.value())
            self.ui.bt_sv.blockSignals(True)
            self.ui.bt_sv.setValue(self.ui.pressure_sv_b_1.value())
            self.ui.ct_sv.blockSignals(True)
            self.ui.ct_sv.setValue(self.ui.pressure_sv_c_1.value())
            items_a = [
                self.plc_writer_worker.get_item("P1_CountTimes", self.list_for_import_a[0].value()),                                    # type: ignore
                self.plc_writer_worker.get_item("P1_Oil_Start_Time", (self.cal_sec_to_msec(self.list_for_import_a[1].value()))),        # type: ignore
                self.plc_writer_worker.get_item("P1_Oil_End_Time", (self.cal_sec_to_msec(self.list_for_import_a[2].value()))),          # type: ignore
                self.plc_writer_worker.get_item("P1_Air_FillingTime", (self.cal_sec_to_msec(self.list_for_import_a[3].value()))),       # type: ignore
                self.plc_writer_worker.get_item("P1_Air_HoldingTime", (self.cal_sec_to_msec(self.list_for_import_a[4].value()))),       # type: ignore
                self.plc_writer_worker.get_item("P1_Air_ReleaseTime", (self.cal_sec_to_msec(self.list_for_import_a[5].value()))),       # type: ignore
                self.plc_writer_worker.get_item("P1_PressureSetting", self.list_for_import_a[6].value()),                               # type: ignore
                self.plc_writer_worker.get_item("P1_TemperatureSetting", self.cal_fah_to_cel(self.list_for_import_a[7].value())),                            # type: ignore
                self.plc_writer_worker.get_item("P1_TempLimitHIGH", self.cal_fah_to_cel(self.list_for_import_a[8].value())),                                 # type: ignore
                self.plc_writer_worker.get_item("P1_TempLimitLOW", self.cal_fah_to_cel(self.list_for_import_a[9].value())),                                  # type: ignore
                self.plc_writer_worker.get_item("P1_Temp1Offset", self.cal_fah_to_cel(self.list_for_import_a[10].value())),                                  # type: ignore
                self.plc_writer_worker.get_item("P1_Temp2Offset", self.cal_fah_to_cel(self.list_for_import_a[11].value())),                                  # type: ignore
                self.plc_writer_worker.get_item("P1_Temp3Offset", self.cal_fah_to_cel(self.list_for_import_a[12].value()))                                   # type: ignore
            ]
            items_b = [
                self.plc_writer_worker.get_item("P2_CountTimes", self.list_for_import_b[0].value()),                                    # type: ignore
                self.plc_writer_worker.get_item("P2_Oil_Start_Time", (self.cal_sec_to_msec(self.list_for_import_b[1].value()))),        # type: ignore
                self.plc_writer_worker.get_item("P2_Oil_End_Time", (self.cal_sec_to_msec(self.list_for_import_b[2].value()))),          # type: ignore
                self.plc_writer_worker.get_item("P2_Air_FillingTime", (self.cal_sec_to_msec(self.list_for_import_b[3].value()))),       # type: ignore
                self.plc_writer_worker.get_item("P2_Air_HoldingTime", (self.cal_sec_to_msec(self.list_for_import_b[4].value()))),       # type: ignore
                self.plc_writer_worker.get_item("P2_Air_ReleaseTime", (self.cal_sec_to_msec(self.list_for_import_b[5].value()))),       # type: ignore
                self.plc_writer_worker.get_item("P2_PressureSetting", self.list_for_import_b[6].value()),                               # type: ignore
                self.plc_writer_worker.get_item("P2_TemperatureSetting", self.cal_fah_to_cel(self.list_for_import_b[7].value())),                            # type: ignore
                self.plc_writer_worker.get_item("P2_TempLimitHIGH", self.cal_fah_to_cel(self.list_for_import_b[8].value())),                                 # type: ignore
                self.plc_writer_worker.get_item("P2_TempLimitLOW", self.cal_fah_to_cel(self.list_for_import_b[9].value())),                                  # type: ignore
                self.plc_writer_worker.get_item("P2_Temp1Offset", self.cal_fah_to_cel(self.list_for_import_b[10].value())),                                  # type: ignore
                self.plc_writer_worker.get_item("P2_Temp2Offset", self.cal_fah_to_cel(self.list_for_import_b[11].value())),                                  # type: ignore
                self.plc_writer_worker.get_item("P2_Temp3Offset", self.cal_fah_to_cel(self.list_for_import_b[12].value()))                                   # type: ignore
            ]
            items_c = [
                self.plc_writer_worker.get_item("P3_CountTimes", self.list_for_import_c[0].value()),                                    # type: ignore
                self.plc_writer_worker.get_item("P3_Oil_Start_Time", (self.cal_sec_to_msec(self.list_for_import_c[1].value()))),        # type: ignore
                self.plc_writer_worker.get_item("P3_Oil_End_Time", (self.cal_sec_to_msec(self.list_for_import_c[2].value()))),          # type: ignore
                self.plc_writer_worker.get_item("P3_Air_FillingTime", (self.cal_sec_to_msec(self.list_for_import_c[3].value()))),       # type: ignore
                self.plc_writer_worker.get_item("P3_Air_HoldingTime", (self.cal_sec_to_msec(self.list_for_import_c[4].value()))),       # type: ignore
                self.plc_writer_worker.get_item("P3_Air_ReleaseTime", (self.cal_sec_to_msec(self.list_for_import_c[5].value()))),       # type: ignore
                self.plc_writer_worker.get_item("P3_PressureSetting", self.list_for_import_c[6].value()),                               # type: ignore
                self.plc_writer_worker.get_item("P3_TemperatureSetting", self.cal_fah_to_cel(self.list_for_import_c[7].value())),                            # type: ignore
                self.plc_writer_worker.get_item("P3_TempLimitHIGH", self.cal_fah_to_cel(self.list_for_import_c[8].value())),                                 # type: ignore
                self.plc_writer_worker.get_item("P3_TempLimitLOW", self.cal_fah_to_cel(self.list_for_import_c[9].value())),                                  # type: ignore
                self.plc_writer_worker.get_item("P3_Temp1Offset", self.cal_fah_to_cel(self.list_for_import_c[10].value())),                                  # type: ignore
                self.plc_writer_worker.get_item("P3_Temp2Offset", self.cal_fah_to_cel(self.list_for_import_c[11].value())),                                  # type: ignore
                self.plc_writer_worker.get_item("P3_Temp3Offset", self.cal_fah_to_cel(self.list_for_import_c[12].value()))                                   # type: ignore
            ]
            items_t0 = [
                self.plc_writer_worker.get_item("T0_TemperatureSetting", self.cal_fah_to_cel(self.list_for_import_t0[0].value())),                           # type: ignore
                self.plc_writer_worker.get_item("T0_TempLimitHIGH", self.cal_fah_to_cel(self.list_for_import_t0[1].value())),                                # type: ignore
                self.plc_writer_worker.get_item("T0_TempLimitLOW", self.cal_fah_to_cel(self.list_for_import_t0[2].value())),                                 # type: ignore
                self.plc_writer_worker.get_item("T0_TempOffset", self.cal_fah_to_cel(self.list_for_import_t0[3].value()))                                    # type: ignore
            ]
            self.plc_writer_worker.write_multi.emit(items_a, "A")                                                                       # type: ignore
            self.plc_writer_worker.write_multi.emit(items_b, "B")                                                                       # type: ignore
            self.plc_writer_worker.write_multi.emit(items_c, "C")                                                                       # type: ignore
            self.plc_writer_worker.write_multi.emit(items_t0, "T0")                                                                     # type: ignore
            
            self._unblock_import_widgets()

            self.disable_btn("A", False)
            self.disable_btn("B", False)
            self.disable_btn("C", False)
            self.disable_btn("T0", False)
        except Exception as e:
            # Mở lại signal, tránh các ô SV bị khoá vĩnh viễn (mất đồng bộ + không ghi PLC)
            self._unblock_import_widgets()
            self.logger.error(f"[Main]-[setup_step_btn]: Error occurred - {str(e)}")
