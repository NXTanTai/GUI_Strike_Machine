"""Ghi lý do app tắt vào sm_crash.log trong thư mục app (get_exe_dir()).

Phân biệt được:
    1. Thoát bình thường
    2. Lỗi Python không được bắt (kèm traceback)
    3. Crash cứng (segfault, abort, ... thường do driver đồ họa, Qt) qua faulthandler
    4. Bị tắt từ bên ngoài bằng tín hiệu (SIGINT, SIGTERM, SIGBREAK, ...)
    5. Bị kill / rút điện: không ghi được ngay; lần chạy SAU phát hiện qua file lock còn sót
       và ghi PREVIOUS_SESSION_DID_NOT_EXIT_CLEANLY

Thư mục app không ghi được (VD C:\\Program Files) -> dùng %LOCALAPPDATA%\\StrikeMachineApp, rồi thư mục temp.
Không bao giờ raise exception; chạy được với build --noconsole (sys.stderr = None).

Cách dùng (gọi càng sớm càng tốt, trước khi tạo QApplication):
    watchdog = setup_crash_watchdog(get_exe_dir(), role="main")
    app = QApplication(sys.argv)
    app.aboutToQuit.connect(lambda: watchdog.mark_clean_exit("aboutToQuit"))
    exit_code = app.exec()
    watchdog.mark_clean_exit(f"app.exec() returned {exit_code}")
    sys.exit(exit_code)
"""

from __future__ import annotations

import atexit
import faulthandler
import logging
import os
import signal
import sys
import tempfile
import traceback
from datetime import datetime
from pathlib import Path

LOG_FILENAME = "sm_crash.log"


class _NullWatchdog:
    """Watchdog rỗng, dùng khi khởi tạo thất bại: vẫn gọi được mark_clean_exit() / log_custom()
    nên lỗi của watchdog không làm app ngừng khởi động.
    """

    def mark_clean_exit(self, detail: str = "") -> None:
        pass

    def log_custom(self, message: str, level: int = logging.INFO) -> None:
        pass


class CrashWatchdog:
    def __init__(self, app_dir: Path, role: str = "main"):
        self.role = role
        self.app_dir = Path(app_dir)
        self._clean_exit_marked = False

        self._resolve_writable_dir()

        self._log_path = self.app_dir / LOG_FILENAME
        self._lock_path = self.app_dir / f".sm_crash_{role}.lock"

        # 1) Mở file log, dùng chung cho logging và faulthandler
        self._log_file = open(self._log_path, "a", buffering=1, encoding="utf-8")

        self.logger = logging.getLogger(f"crash_watchdog.{role}.{id(self)}")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        handler = logging.StreamHandler(stream=self._log_file)
        handler.setFormatter(
            logging.Formatter(f"%(asctime)s - [{role}] - %(levelname)s - %(message)s")
        )
        self.logger.addHandler(handler)

        # 2) faulthandler: bắt crash cứng
        try:
            self._log_file.write(
                f"\n===== [{role}] Process start: PID={os.getpid()} at {datetime.now()} =====\n"
            )
            self._log_file.flush()
            faulthandler.enable(file=self._log_file, all_threads=True)
        except Exception as e:
            self.logger.error(f"Không bật được faulthandler (native crash sẽ không được ghi): {e}")

        # 3) sys.excepthook: bắt exception Python không được xử lý
        self._prev_excepthook = sys.excepthook
        sys.excepthook = self._on_uncaught_exception

        # 4) Signal handler: bắt tín hiệu tắt từ OS / người dùng
        for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK", "SIGHUP"):
            sig = getattr(signal, sig_name, None)
            if sig is None:
                continue
            try:
                signal.signal(sig, self._on_os_signal)
            except (ValueError, OSError):
                pass

        # 5) File lock: kiểm tra phiên TRƯỚC có thoát sạch không
        self._check_previous_session()
        self._write_heartbeat()

        # 6) atexit: ghi lý do khi process kết thúc
        atexit.register(self._on_process_exit)

        self.logger.info(f"Watchdog initialized. PID={os.getpid()} log_file={self._log_path}")

    # ── Chọn thư mục ghi log ──
    def _resolve_writable_dir(self):
        candidates = [self.app_dir]

        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            candidates.append(Path(local_appdata) / "StrikeMachineApp")

        candidates.append(Path(tempfile.gettempdir()) / "StrikeMachineApp")

        for candidate in candidates:
            try:
                candidate.mkdir(parents=True, exist_ok=True)
                test_file = candidate / ".write_test"
                test_file.write_text("ok", encoding="utf-8")
                test_file.unlink(missing_ok=True)  # type: ignore[call-arg]
                self.app_dir = candidate
                return
            except Exception:
                continue

        # Không thư mục nào ghi được -> tạo thư mục tạm riêng
        self.app_dir = Path(tempfile.mkdtemp(prefix="strike_machine_crash_"))

    # ── Kiểm tra phiên chạy trước ──
    def _check_previous_session(self):
        if self._lock_path.exists():
            try:
                prev_info = self._lock_path.read_text(encoding="utf-8")
            except Exception:
                prev_info = "(không đọc được nội dung lock file)"
            self.logger.warning(
                "PREVIOUS_SESSION_DID_NOT_EXIT_CLEANLY -> lần chạy trước có thể đã bị "
                "kill cứng (Task Manager 'End task', kill -9, mất điện, treo máy...). "
                f"Thông tin phiên trước: {prev_info}"
            )
        else:
            self.logger.info("Không tìm thấy lock file cũ -> phiên chạy trước (nếu có) đã thoát sạch.")

    def _write_heartbeat(self):
        try:
            self._lock_path.write_text(
                f"pid={os.getpid()}\nstarted_at={datetime.now().isoformat()}\n",
                encoding="utf-8",
            )
        except Exception as e:
            self.logger.error(f"Không ghi được lock file: {e}")

    def _remove_heartbeat(self):
        try:
            if self._lock_path.exists():
                self._lock_path.unlink()
        except Exception as e:
            self.logger.error(f"Không xoá được lock file: {e}")

    # ── Các handler bắt lỗi ──
    def _on_uncaught_exception(self, exc_type, exc_value, exc_tb):
        try:
            tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
            self.logger.critical(f"PYTHON_EXCEPTION (app sẽ crash do lỗi code):\n{tb_text}")
        except Exception:
            pass
        try:
            if self._prev_excepthook and sys.stderr is not None:
                self._prev_excepthook(exc_type, exc_value, exc_tb)
        except Exception:
            pass

    def _on_os_signal(self, signum, frame):
        try:
            sig_name = signal.Signals(signum).name
        except Exception:
            sig_name = str(signum)
        self.logger.warning(
            f"OS_SIGNAL nhận được: {sig_name} ({signum}) "
            "-> app bị yêu cầu tắt từ bên ngoài (Task Manager, kill, logoff, tắt máy...)."
        )
        self.mark_clean_exit(f"terminated_by_signal={sig_name}")
        sys.exit(128 + signum)

    def _on_process_exit(self):
        if getattr(self, "_exit_already_logged", False):
            return
        self._exit_already_logged = True

        try:
            if self._clean_exit_marked:
                self.logger.info("CLEAN_EXIT xác nhận qua atexit.")
            else:
                self.logger.warning(
                    "Process kết thúc qua atexit nhưng KHÔNG có mark_clean_exit() nào được gọi "
                    "trước đó -> có thể là crash không rõ nguyên nhân."
                )
        except Exception:
            pass

        self._remove_heartbeat()
        try:
            self._log_file.flush()
            self._log_file.close()
        except Exception:
            pass

    # ── API công khai ──
    def mark_clean_exit(self, detail: str = ""):
        self._clean_exit_marked = True
        try:
            self.logger.info(f"CLEAN_EXIT được đánh dấu. Detail: {detail}")
        except Exception:
            pass

    def log_custom(self, message: str, level: int = logging.INFO):
        try:
            self.logger.log(level, message)
        except Exception:
            pass


def setup_crash_watchdog(app_dir: Path, role: str = "main"):
    """Tạo watchdog. KHÔNG BAO GIỜ raise: khởi tạo thất bại thì trả về _NullWatchdog."""
    try:
        return CrashWatchdog(app_dir=app_dir, role=role)
    except Exception as e:
        try:
            print(f"[crash_watchdog] Khởi tạo thất bại, bỏ qua watchdog: {e}", file=sys.stderr)
        except Exception:
            pass
        return _NullWatchdog()