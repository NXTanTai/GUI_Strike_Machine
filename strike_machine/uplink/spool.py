"""Bộ đệm bản ghi chờ gửi: RAM trước, tràn hoặc mất mạng thì ghi xuống đĩa.

Thứ tự gửi: đoạn trên đĩa (cũ nhất trước) -> bản ghi trong RAM.
Mỗi đoạn trên đĩa là 1 file .jsonl, tối đa seg_size dòng = 1 lần gửi.
"""
import json
import logging
import threading
import time
from collections import deque
from pathlib import Path
from typing import Optional


class Spool:
    def __init__(self, folder, mem_max: int, seg_size: int, max_bytes: int,
                 logger: Optional[logging.Logger] = None):
        self.folder = Path(folder)
        self.mem_max = mem_max
        self.seg_size = seg_size
        self.max_bytes = max_bytes
        self.log = logger or logging.getLogger(__name__)
        self._mem = deque()
        self._lock = threading.Lock()
        self._last_name = 0

    # ── vào ──
    def push(self, record: dict) -> None:
        with self._lock:
            self._mem.append(record)
            if len(self._mem) > self.mem_max:
                self._spill_locked()

    def spill(self) -> None:
        """Ghi toàn bộ RAM xuống đĩa (gọi khi gửi lỗi, để tắt máy không mất dữ liệu)."""
        with self._lock:
            self._spill_locked()

    # ── ra ──
    def next_batch(self):
        """-> (records, token) hoặc ([], None). Gọi ack(token) khi server đã nhận."""
        with self._lock:
            for seg in self._segments():
                records = self._read_segment(seg)
                if records:
                    return records, ("disk", seg)
                seg.unlink(missing_ok=True)          # file rỗng/hỏng hết
            n = min(len(self._mem), self.seg_size)
            if n:
                records = [self._mem[i] for i in range(n)]
                return records, ("mem", records)
            return [], None

    def ack(self, token) -> None:
        if token is None:
            return
        kind, value = token
        with self._lock:
            if kind == "disk":
                value.unlink(missing_ok=True)
            else:
                # RAM có thể đã bị spill giữa chừng (bản ghi đã sang đĩa, sẽ gửi lại, server bỏ trùng)
                # -> chỉ bỏ đúng những bản ghi vừa gửi còn nằm đầu hàng đợi
                for r in value:
                    if not self._mem or self._mem[0] is not r:
                        break
                    self._mem.popleft()

    def pending(self) -> int:
        with self._lock:
            disk = 0
            for seg in self._segments():
                try:
                    with open(seg, "rb") as f:
                        disk += sum(1 for _ in f)
                except OSError:
                    pass
            return disk + len(self._mem)

    # ── nội bộ ──
    def _segments(self):
        try:
            return sorted(self.folder.glob("*.jsonl"))
        except OSError:
            return []

    def _new_name(self) -> Path:
        n = max(time.time_ns(), self._last_name + 1)      # tên tăng dần = thứ tự thời gian
        self._last_name = n
        return self.folder / f"{n:020d}.jsonl"

    def _spill_locked(self) -> None:
        if not self._mem:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            records = list(self._mem)
            for i in range(0, len(records), self.seg_size):
                path = self._new_name()
                tmp = path.with_suffix(".tmp")
                with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                    for r in records[i:i + self.seg_size]:
                        f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
                tmp.replace(path)                         # không để lại file ghi dở
            self._mem.clear()
        except Exception as e:
            self.log.error("[Uplink] Không ghi được bộ đệm xuống đĩa: %s", e)
            while len(self._mem) > self.mem_max:          # giữ RAM trong giới hạn
                self._mem.popleft()
            return
        self._enforce_cap_locked()

    def _enforce_cap_locked(self) -> None:
        segs = self._segments()
        sizes = []
        for s in segs:
            try:
                sizes.append(s.stat().st_size)
            except OSError:
                sizes.append(0)
        total, dropped = sum(sizes), 0
        for seg, size in zip(segs, sizes):
            if total <= self.max_bytes:
                break
            seg.unlink(missing_ok=True)
            total -= size
            dropped += 1
        if dropped:
            self.log.warning("[Uplink] Bộ đệm đĩa vượt %d MB — đã bỏ %d đoạn cũ nhất",
                             self.max_bytes // (1024 * 1024), dropped)

    def _read_segment(self, seg: Path) -> list:
        records = []
        try:
            with open(seg, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass                              # dòng hỏng -> bỏ
        except OSError as e:
            self.log.error("[Uplink] Không đọc được %s: %s", seg.name, e)
        return records
