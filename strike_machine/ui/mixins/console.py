"""Cửa sổ console phụ: gắn log, truy vấn qua stdin/stdout, cờ force-quit.

Method của StrikeMachine, chuyển nguyên văn từ strike_machine/ui/main_window.py.
"""
from typing import TYPE_CHECKING

import os
import logging
import threading
import tempfile
import psutil
import json
from strike_machine.utils.log_handlers import SafePipeLogHandler

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


class ConsoleMixin:
    def _attach_log_handler(self: "StrikeMachine"):
        self._pipe_handler = SafePipeLogHandler(
            self._console_process, stdin_lock=self._console_stdin_lock
            )
        fmt = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        self._pipe_handler.setFormatter(fmt)
        self.logger.addHandler(self._pipe_handler)

    def _start_console_query_reader(self: "StrikeMachine"):
        proc = self._console_process

        def _read_loop():
            try:
                if not proc.stdout:
                    return
                for raw_line in proc.stdout:
                    line = raw_line.rstrip("\n")
                    if not line:
                        continue
                    self._handle_console_query(line)
            except Exception:
                pass

        threading.Thread(target=_read_loop, daemon=True).start()

    def _handle_console_query(self: "StrikeMachine", raw_line: str):
        prefix = "QUERY:"
        if not raw_line.startswith(prefix):
            return
            
        cmd = raw_line[len(prefix):].strip().lower()

        commands = {
            "getplcip": self._console_query_plc_ip,
        }

        handler = commands.get(cmd)
        if handler is None:
            self.logger.warning(f"[console-query] Unknown command: '{cmd}'")
            self._send_console_result(cmd, f"Unknown command: {cmd}")
            return

        try:
            result = handler()
            self._send_console_result(cmd, result)
        except Exception as e:
            error_msg = f"Error while handling '{cmd}': {e}"
            self._send_console_result(cmd, error_msg)
            self.logger.error(error_msg)

    def _send_console_result(self: "StrikeMachine", cmd: str, text: str, level: str = "INFO"):
        if not hasattr(self, '_console_process') or self._console_process is None:
            return
        try:
            payload = {
                "cmd": cmd,
                "text": str(text),
                "level": level
            }
            self._console_process.stdin.write(f"RESULT:{json.dumps(payload, ensure_ascii=False)}\n")
            self._console_process.stdin.flush()
        except Exception as e:
            self.logger.error(f"Failed to send result to console: {e}")

    def _console_query_plc_ip(self: "StrikeMachine"):
        db = self.db_dict if isinstance(self.db_dict, dict) else {}
        ip = db.get("ip_plc", "N/A")
        self._send_console_result("getplcip", ip, "INFO")

    def _watch_console_process(self: "StrikeMachine"):
        if self._is_console_running():
            self._check_force_quit_flag()
            return
        self._cleanup_console()

    def _is_console_running(self: "StrikeMachine"):
        if not hasattr(self, '_console_process') or self._console_process is None:
            return False
        try:
            return self._console_process.poll() is None
        except:
            return False

    def _cleanup_console(self: "StrikeMachine"):
        if hasattr(self, '_watch_timer') and self._watch_timer:
            self._watch_timer.stop()

        if hasattr(self, '_pipe_handler') and self._pipe_handler:
            try:
                self.logger.removeHandler(self._pipe_handler)
                self._pipe_handler.close()
            except Exception:
                pass
            self._pipe_handler = None

        if hasattr(self, '_console_process') and self._console_process:
            try:
                if self._console_process.poll() is None:
                    self._console_process.kill()
            except:
                pass
            self._console_process = None

    def _bring_console_to_front(self: "StrikeMachine"):
        if not hasattr(self, '_console_process') or not self._console_process:
            return
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            target_pids = {self._console_process.pid}
            try:
                proc = psutil.Process(self._console_process.pid)
                for child in proc.children(recursive=True):
                    target_pids.add(child.pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

            WNDENUMPROC = ctypes.WINFUNCTYPE(
                wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
            )

            hwnds = []

            def enum_callback(hwnd, _lparam):
                owner_pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
                if owner_pid.value in target_pids and user32.IsWindow(hwnd):
                    hwnds.append(hwnd)
                return True  # tiếp tục enumerate

            user32.EnumWindows(WNDENUMPROC(enum_callback), 0)

            if not hwnds:
                self.logger.warning(
                    "[cmd_btn] Console process is alive but its window "
                    "wasn't found yet (may still be initializing) - skip, "
                    "keep process running."
                )
                return

            hwnd = hwnds[0]
            user32.ShowWindow(hwnd, 9)   # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
        except Exception as e:
            self.logger.warning(f"[cmd_btn] Cannot focus console: {e}")

    def _check_force_quit_flag(self: "StrikeMachine"):
        flag_path = os.path.join(tempfile.gettempdir(), "sm_force_quit.flag")
        if os.path.exists(flag_path):
            try:
                os.remove(flag_path)
            except Exception:
                pass
            self._cleanup_console()      # Thêm cleanup
            self._on_force_quit()
