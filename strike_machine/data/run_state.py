"""Mã đợt thử (run_id) của từng trạm, lưu ở AI_Training_Data/run_state.json (không dùng Qt).

run_id = "R<YYYYMMDD_HHMMSS lúc bắt đầu đợt>_<nhóm>", VD "R20261224_084612_A".
Bộ đếm chu kỳ giảm (đã xác nhận 2 lần đọc) = thay mẫu ống mới -> đợt mới (xem cycle_log.py).

File:
    {"P1": {"run_id": "R20261224_084612_A", "last_counter": 1234}, "P2": {...}}
Ghi qua file tạm + os.replace; không ghi mỗi lần đọc, chỉ khi đổi đợt, định kỳ ~1 phút và khi đóng app.
"""
import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

RUN_STATE_FILE = "run_state.json"
SAVE_EVERY_S = 60.0


def make_run_id(ts: float, group: str) -> str:
    return datetime.fromtimestamp(ts).strftime("R%Y%m%d_%H%M%S_") + group


class RunState:
    """Đọc/ghi từ luồng giao diện (cập nhật) và luồng nền (save); mọi truy cập qua _lock."""

    def __init__(self, path, logger: logging.Logger | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.path = Path(path)
        self.log = logger or logging.getLogger(__name__)
        self._clock = clock
        self._lock = threading.Lock()
        self._data: dict = {}
        self._dirty = False             # có thay đổi chưa ghi
        self._urgent = False            # đổi đợt -> ghi ngay lần save kế tiếp
        self._last_save = clock()
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise TypeError("không phải object JSON")
            data = {}
            for st, v in raw.items():
                if isinstance(v, dict) and isinstance(v.get("run_id"), str):
                    c = v.get("last_counter")
                    data[st] = {"run_id": v["run_id"], "last_counter": int(c) if isinstance(c, (int, float)) else None}
            self._data = data
        except (OSError, ValueError, TypeError) as e:
            self.log.error("[AI log] %s hỏng (%s) — tạo đợt mới", self.path.name, e)
            self._data = {}

    # ── đọc ──
    def run_id(self, station: str) -> str | None:
        with self._lock:
            return (self._data.get(station) or {}).get("run_id")

    def last_counter(self, station: str) -> int | None:
        with self._lock:
            return (self._data.get(station) or {}).get("last_counter")

    # ── cập nhật ──
    def ensure(self, station: str, group: str, ts: float) -> str:
        """run_id hiện tại; chưa có -> tạo mới."""
        with self._lock:
            cur = (self._data.get(station) or {}).get("run_id")
        return cur or self.new_run(station, group, ts)

    def new_run(self, station: str, group: str, ts: float) -> str:
        rid = make_run_id(ts, group)
        with self._lock:
            self._data[station] = {"run_id": rid, "last_counter": None}
            self._dirty = self._urgent = True
        self.log.info("[AI log] Đợt thử mới %s: %s", station, rid)
        return rid

    def set_counter(self, station: str, counter: int) -> None:
        with self._lock:
            st = self._data.get(station)
            if st is not None and st.get("last_counter") != counter:
                st["last_counter"] = counter
                self._dirty = True

    # ── ghi ──
    def save_if_due(self, force: bool = False) -> None:
        with self._lock:
            due = self._dirty and (force or self._urgent or self._clock() - self._last_save >= SAVE_EVERY_S)
            if not due:
                return
            snapshot = json.dumps(self._data, ensure_ascii=False, indent=1)
            self._dirty = self._urgent = False
            self._last_save = self._clock()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(snapshot, encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as e:
            with self._lock:
                self._dirty = True               # lần sau thử lại
            self.log.error("[AI log] Không ghi được %s: %s", self.path.name, e)
