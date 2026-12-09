import os
import sys
import logging
import logging.handlers
import queue
import threading
from datetime import datetime


class MonthlyRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """
    RotatingFileHandler mở rộng: tự động chuyển sang folder mới
    mỗi khi sang tháng mới (TL_SM_yy_mm), đồng thời vẫn giữ nguyên
    cơ chế rotate theo dung lượng (maxBytes/backupCount) như cũ.
    """

    def __init__(self, base_log_dir, prefix="TL_SM", maxBytes=0, backupCount=0, encoding=None):
        self.base_log_dir = base_log_dir
        self.prefix = prefix
        self._current_month_key = None  # ví dụ "25_09"

        # Tính path ban đầu trước khi gọi super().__init__
        log_filename = self._build_filepath()

        super().__init__(
            log_filename,
            maxBytes=maxBytes,
            backupCount=backupCount,
            encoding=encoding,
        )

    def _build_filepath(self):
        now = datetime.now()
        self._current_month_key = now.strftime("%Y_%m")
        month_folder = f"{self.prefix}_{self._current_month_key}"
        log_dir = os.path.join(self.base_log_dir, month_folder)
        os.makedirs(log_dir, exist_ok=True)

        log_date = now.strftime("%Y_%m_%d")
        return os.path.join(log_dir, f"{self.prefix}_{log_date}.log")

    def _check_month_rollover(self):
        """Kiểm tra xem tháng hiện tại có khác tháng của file đang mở không."""
        now_key = datetime.now().strftime("%Y_%m")
        if now_key != self._current_month_key:
            # Đóng file cũ
            if self.stream:
                self.stream.close()
                self.stream = None

            # Trỏ sang file/folder tháng mới
            new_path = self._build_filepath()
            self.baseFilename = os.path.abspath(new_path)

            # Mở lại stream nếu handler không ở chế độ delay
            if not self.delay:
                self.stream = self._open()

    def emit(self, record):
        try:
            self._check_month_rollover()
            super().emit(record)
        except Exception:
            self.handleError(record)


class SafePipeLogHandler(logging.Handler):
    def __init__(self, process, stdin_lock=None):
        super().__init__()
        self._process = process
        self._queue = queue.Queue(maxsize=500)
        self._broken = False
        self._stdin_lock = stdin_lock or threading.Lock()
        self._worker = threading.Thread(target=self._worker_thread, daemon=True)
        self._worker.start()

    def _worker_thread(self):
        while True:
            try:
                record = self._queue.get(timeout=0.5)
                if record is None:  # Stop signal
                    break
                if self._broken or not self._process or self._process.poll() is not None:
                    continue

                msg = self.format(record) + "\n"
                with self._stdin_lock:
                    self._process.stdin.write(msg)
                    self._process.stdin.flush()
            except queue.Empty:
                continue
            except Exception:
                self._broken = True

    def emit(self, record):
        try:
            if not self._broken:
                self._queue.put_nowait(record)
        except queue.Full:
            pass  # Bỏ qua nếu queue đầy

    def close(self):
        try:
            self._queue.put(None, timeout=0.5)  # Stop worker
            if self._worker.is_alive():
                self._worker.join(timeout=1)
        except:
            pass
        try:
            if self._process and self._process.stdin:
                self._process.stdin.close()
        except:
            pass
        super().close()
