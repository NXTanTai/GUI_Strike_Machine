"""Giao tiếp RS485 (HYFW): thread, tốc độ, trạng thái cổng."""
from typing import TYPE_CHECKING

import time
from collections import deque
import serial.tools.list_ports as list_ports
from PySide6.QtCore import QObject, QThread, QTimer, Slot
from strike_machine.rs485.hyfw_reader import HYFWSerialRead, REIDENTIFY_S
from strike_machine.rs485.hyfw_identify import (
    CT_AUTOFIX_DEFAULT, CT_AUTOFIX_MODES, HYFWIdentifier, build_profiles, candidate_ports,
)
from strike_machine.config import PLC_SIM
from strike_machine.ui.constants import ALARM_WARNING

if TYPE_CHECKING:
    from strike_machine.ui.main_window import StrikeMachine


# Excel thiếu dòng CT_/COM_ -> 1 đồng hồ, tự dò cổng CH340, không kiểm tra CT
_SERIAL_METERS_FALLBACK = {"HEATER_T0": {"ct": None, "port": None}}

# Chu kỳ kiểm tra danh sách cổng COM (cổng mới xuất hiện -> dò lại)
PORT_WATCH_MS = 5000
# Còn đồng hồ chưa nhận diện -> dò lại định kỳ (VD đã cắm USB nhưng chưa cấp nguồn)
IDLE_REIDENTIFY_S = 60.0


class _SerialRelay(QObject):
    """Nhận signal của 1 worker rồi gọi handler của cửa sổ kèm tên đồng hồ.
    Relay sống ở main thread nên slot chạy đúng thread UI; nối thẳng lambda vào signal
    thì lambda chạy trong worker thread -> sửa UI sai thread (đã kiểm tra trên PySide6 6.11).
    """
    def __init__(self, win: "StrikeMachine", name: str):
        super().__init__(win)
        self._win = win
        self._name = name

    @Slot(dict)
    def data(self, data: dict):
        self._win._data_port_com(self._name, data)

    @Slot(str)
    def error(self, msg: str):
        self._win._on_serial_error(self._name, msg)

    @Slot(bool)
    def connected(self, ok: bool):
        self._win._on_serial_connected(self._name, ok)

    @Slot()
    def disconnected(self):
        self._win._on_serial_disconnected(self._name)

    @Slot(str)
    def port_name(self, port: str):
        self._win._serial_port_check(self._name, port)

    @Slot(str)
    def config(self, msg: str):
        self._win._on_serial_config(self._name, msg)

    @Slot(str)
    def reidentify(self, msg: str):
        self._win._on_serial_reidentify(self._name, msg)


class SerialCommMixin:
    def _setup_serial_threads(self: "StrikeMachine"):
        meters = (self.db_dict or {}).get("SERIAL_METERS") or _SERIAL_METERS_FALLBACK
        if self.logger:
            self.logger.info("[INIT]: Serial meters: %s", meters)

        self._serial_meters_cfg = meters
        self._serial_profiles = build_profiles(meters)      # tên -> {fw_gen, id, ct, port}
        self._serial_cfg_notes = {}        # tên -> ghi chú lần dò / ghi CT (alarm "Config <TÊN>")
        self._serial_cfg_worker = {}       # tên -> cảnh báo cấu hình từ worker
        self._serial_lost_since = {}       # tên -> monotonic lúc mất kết nối
        self._serial_suspect = set()       # đồng hồ nghi bị đọc nhầm
        self._serial_ct_failed = {}        # tên -> cổng đã ghi CT thất bại (không ghi lần 2)
        self._serial_retired = []          # (worker, thread, relay) đã dừng, chờ dọn
        self._identify_thread = None
        self._identifier = None
        self._identify_old = []            # (thread, identifier) đã xong, giữ tới khi thread dừng hẳn
        self._identify_pending = None      # lý do dò lại được yêu cầu trong lúc đang dò
        self._serial_last_identify = 0.0

        # settings.ini: hyfw_ct_autofix = dryrun | true | false, mặc định dryrun
        mode = str(self.app_settings.value("hyfw_ct_autofix", "") or "").strip().lower()
        if mode not in CT_AUTOFIX_MODES:
            if mode and self.logger:
                self.logger.warning("[INIT]: hyfw_ct_autofix=%s không hợp lệ -> dùng %s", mode, CT_AUTOFIX_DEFAULT)
            if not mode:
                self.app_settings.setValue("hyfw_ct_autofix", CT_AUTOFIX_DEFAULT)
                self.app_settings.sync()
            mode = CT_AUTOFIX_DEFAULT
        self._ct_autofix_mode = mode
        if self.logger:
            self.logger.info("[INIT]: Serial profiles: %s | hyfw_ct_autofix=%s", self._serial_profiles, mode)

        for name in meters:
            self.serial_data[name] = {}
            self.serial_connection[name] = False
            self.serial_ports[name] = "None"

        if PLC_SIM and self._start_sim_meters():
            return

        # Dò toàn bộ cổng 1 lần rồi mới khởi động worker
        self._serial_known_ports = self._list_com_ports()
        self._serial_watch_timer = QTimer(self)
        self._serial_watch_timer.setInterval(PORT_WATCH_MS)
        self._serial_watch_timer.timeout.connect(self._serial_watch)
        self._serial_watch_timer.start()
        self.all_timer.append(self._serial_watch_timer)
        self._serial_identify("khởi động")

    def _start_sim_meters(self: "StrikeMachine") -> bool:
        """Mô phỏng: đồng hồ giả trong app, lấy dòng từ DB_MoPhong. False -> dùng cổng COM như máy thật
        (settings.ini: sim_meters = rs485, để thử phần đọc RS485 với hmi_dong_ho.py).
        """
        if str(self.app_settings.value("sim_meters", "") or "").strip().lower() == "rs485":
            return False
        from strike_machine.sim.meters import SimMeterWorker, SimPlcSource
        names = list(self._serial_meters_cfg)
        source = SimPlcSource((self.db_dict or {}).get("ip_plc") or "172.16.100.50", names)
        if self.logger:
            self.logger.info("[SIM]: Đồng hồ giả lập %s, đọc từ PLC ảo %s", names, source.ip)
        for name in names:
            self._run_serial_worker(name, SimMeterWorker(name, source))
        return True

    def _start_serial_worker(self: "StrikeMachine", name: str, port: str, fw_gen: int, device_id: int):
        """Tạo thread + worker cho đồng hồ đã nhận diện: cổng cố định, bảng thanh ghi theo fw_gen."""
        cfg = self._serial_meters_cfg.get(name) or {}
        worker = HYFWSerialRead(
            name_module=name,
            port=port,                       # cổng đã nhận diện
            port_keyword="CH340",
            device_id=device_id,
            poll_ms=200,
            retry_ms=3000,
            scan_ms=1000,
            connect_timeout=5.0,
            timeout=0.5,                     # s, mỗi lượt gửi (worker tự thử lại)
            retries=0,
            ct_rated=cfg.get("ct"),
            fw_gen=fw_gen,
            logger_parent=self.stk_mch_folder
        )
        self._run_serial_worker(name, worker)

    def _run_serial_worker(self: "StrikeMachine", name: str, worker):
        """Chạy worker trong QThread riêng và nối tín hiệu qua relay."""
        thread = QThread()
        worker.moveToThread(thread)

        relay = _SerialRelay(self, name)
        thread.started.connect(worker.run)
        worker.data_ser.connect(relay.data)
        worker.finished.connect(thread.quit)

        worker.error.connect(relay.error)
        worker.config_warning.connect(relay.config)     # alarm "Config <TÊN>"
        worker.reidentify.connect(relay.reidentify)     # số đo bất thường -> dò lại
        worker.disconnected.connect(relay.disconnected)
        worker.connected.connect(relay.connected)
        worker.port_name.connect(relay.port_name)

        self._serial_cfg_worker[name] = ""
        self.serial_relays[name] = relay
        self.serial_workers[name] = worker
        self.serial_threads[name] = thread
        thread.start()

    def _stop_serial_worker(self: "StrikeMachine", name: str):
        """Dừng worker, không chờ (cổng được nhả trong thread của worker). Trả về QThread để chờ."""
        worker = self.serial_workers.pop(name, None)
        thread = self.serial_threads.pop(name, None)
        relay = self.serial_relays.pop(name, None)
        if worker is not None:
            try:
                worker.stop()
            except Exception:
                pass
        if thread is not None:
            self._serial_retired.append((worker, thread, relay))
        return thread

    # ── Nhận diện / dò lại ──
    @staticmethod
    def _list_com_ports() -> set:
        try:
            return {p.device for p in list_ports.comports()}
        except Exception:
            return set()

    def _serial_identify(self: "StrikeMachine", reason: str):
        """Dò + nhận diện ở QThread riêng.
        Chỉ dừng worker mất kết nối / nghi đọc nhầm; worker đang tốt giữ nguyên, không dò cổng của nó.
        """
        if self._identify_thread is not None:
            self._identify_pending = reason
            return
        healthy = {n for n in self.serial_workers
                   if self.serial_connection.get(n) and n not in self._serial_suspect}
        wait_threads = [self._stop_serial_worker(n) for n in list(self.serial_workers) if n not in healthy]
        targets = {n: p for n, p in self._serial_profiles.items() if n not in healthy}
        if not targets:
            return
        exclude = {self.serial_ports.get(n) for n in healthy}
        ports = candidate_ports([p.get("port") for p in targets.values()], "CH340", exclude)
        if self.logger:
            self.logger.info("[HYFW identify] Dò cổng (%s): %s cho %s", reason, ports or "không có cổng", list(targets))

        no_write = {n for n in targets if n in self._serial_ct_failed}
        thread = QThread()
        ident = HYFWIdentifier(ports, targets, self._ct_autofix_mode, no_write,
                               [t for t in wait_threads if t is not None], self.logger)
        ident.moveToThread(thread)
        thread.started.connect(ident.run)
        ident.done.connect(self._on_serial_identified)
        ident.done.connect(thread.quit)
        # KHÔNG dùng deleteLater: phải giữ tham chiếu tới khi thread dừng hẳn,
        # bỏ QThread lúc còn chạy -> app chết (0xC0000409)
        thread.finished.connect(self._prune_identify_old)
        self._identify_thread, self._identifier = thread, ident
        self._serial_last_identify = time.monotonic()
        thread.start()

    def _prune_identify_old(self: "StrikeMachine"):
        """Bỏ tham chiếu các thread dò đã dừng hẳn."""
        self._identify_old = [(t, i) for t, i in self._identify_old if t.isRunning()]

    def _on_serial_identified(self: "StrikeMachine", result: dict):
        # Thread dò vẫn đang chạy -> giữ tham chiếu tới khi finished
        self._identify_old.append((self._identify_thread, self._identifier))
        self._identify_thread = None
        self._identifier = None
        # Dọn worker cũ đã dừng hẳn
        keep = []
        for worker, thread, relay in self._serial_retired:
            if thread.isRunning():
                keep.append((worker, thread, relay))
                continue
            for obj in (worker, relay, thread):
                if obj is not None:
                    obj.deleteLater()
        self._serial_retired = keep

        now = time.time()
        for name, info in (result.get("meters") or {}).items():
            port = info.get("port")
            if port:
                pr = info["probe"]
                plan, res = info.get("ct_plan") or {}, info.get("ct_result")
                if self._serial_ct_failed.get(name) not in (None, port):
                    self._serial_ct_failed.pop(name)        # đồng hồ ở cổng khác -> kết nối mới
                if res and res.get("ok") is False:
                    self._serial_ct_failed[name] = port
                self._serial_suspect.discard(name)
                self._serial_lost_since.pop(name, None)
                if res and res.get("ok"):
                    # Ghi CT thành công -> thêm 1 dòng maintenance.csv
                    self._ai_log("ct_written", now, name, plan.get("old_A"), plan.get("new_A"),
                                 plan.get("addr"), pr.get("fw_str") or f"v{pr.get('fw_gen')}")
                self._start_serial_worker(name, port, pr["fw_gen"], pr["device_id"])
            else:
                self.serial_connection[name] = False
                self.serial_read_connection = False
                self._serial_lost_since.pop(name, None)
                self._ai_log("meter_connection", name, False)
            self._serial_cfg_notes[name] = list(info.get("notes") or [])
            self._refresh_serial_config_alarm(name)

        if self._identify_pending:
            reason, self._identify_pending = self._identify_pending, None
            self._serial_identify(reason)

    def _on_serial_reidentify(self: "StrikeMachine", name: str, message: str):
        """Nghi đọc nhầm đồng hồ -> alarm Config + dò lại."""
        self._serial_suspect.add(name)
        self._serial_cfg_notes[name] = [message]
        self._refresh_serial_config_alarm(name)
        self._serial_identify(f"{name}: số đo bất thường")

    def _serial_watch(self: "StrikeMachine"):
        """Mỗi 5 s: dò lại nếu có cổng COM mới, worker mất kết nối > REIDENTIFY_S,
        hoặc còn đồng hồ chưa nhận diện.
        """
        ports = self._list_com_ports()
        new = ports - self._serial_known_ports
        self._serial_known_ports = ports
        now = time.monotonic()
        reason = None
        if new:
            reason = f"có cổng mới {', '.join(sorted(new))}"
        else:
            lost = [n for n, t0 in self._serial_lost_since.items()
                    if n in self.serial_workers and now - t0 > REIDENTIFY_S]
            if lost:
                reason = f"{', '.join(lost)} mất kết nối > {REIDENTIFY_S:.0f} s"
            elif (any(n not in self.serial_workers for n in self._serial_profiles)
                  and now - self._serial_last_identify > IDLE_REIDENTIFY_S):
                reason = "còn đồng hồ chưa nhận diện"
        if reason:
            self._serial_identify(reason)

    def _refresh_serial_config_alarm(self: "StrikeMachine", name: str):
        """Alarm "Config <TÊN>" = ghi chú lần dò / ghi CT + cảnh báo của worker; không còn gì -> xoá alarm."""
        parts = list(self._serial_cfg_notes.get(name) or [])
        worker_msg = self._serial_cfg_worker.get(name)
        if worker_msg:
            parts.append(worker_msg)
        if parts:
            self._raise_alarm(f"Config {name}", ALARM_WARNING, "; ".join(parts))
        else:
            self._clear_alarm(f"Config {name}")

    def _data_port_com(self: "StrikeMachine", name: str, data: dict):
        self._serial_rate_tick(name)
        self._ai_log("on_serial", name, data)                   # cho dòng dữ liệu AI kế tiếp
        with self._data_lock:
            self.serial_data.setdefault(name, {}).update(data)
            snapshot = dict(self.serial_data[name])
        # Cập nhật màn hình ngay, không chờ timer
        self._data_serial(name, snapshot)

    def _flat_serial_data(self: "StrikeMachine") -> dict:
        """Gộp dữ liệu các đồng hồ thành dict phẳng (key có hậu tố tên đồng hồ).
        KHÔNG tự lấy _data_lock, nơi gọi phải giữ lock nếu cần.
        """
        flat = {}
        for d in self.serial_data.values():
            flat.update(d)
        return flat

    # ── Đo tốc độ cập nhật serial (riêng từng đồng hồ) ──
    _SERIAL_RATE_WINDOW = 50       # số lần nhận gần nhất dùng để tính

    def _serial_rate_tick(self: "StrikeMachine", name: str):
        """Lưu khoảng cách giữa 2 lần nhận dữ liệu serial."""
        now = time.perf_counter()
        if not hasattr(self, "_serial_rate_dt"):
            self._serial_rate_dt = {}
            self._serial_rate_last = {}
        dts = self._serial_rate_dt.setdefault(name, deque(maxlen=self._SERIAL_RATE_WINDOW))
        last = self._serial_rate_last.get(name)
        if last is not None:
            dt = now - last
            if dt < 5.0:                          # bỏ qua khoảng mất kết nối
                dts.append(dt)
        self._serial_rate_last[name] = now

    def serial_update_rate(self: "StrikeMachine", name: str = "HEATER_T0") -> dict | None:
        """Tốc độ cập nhật thực tế của đồng hồ `name` -> {avg_ms, hz, min_ms, max_ms, last_ms, samples};
        None nếu chưa đủ dữ liệu.
        """
        dts = list(getattr(self, "_serial_rate_dt", {}).get(name, ()))
        if not dts:
            return None
        avg = sum(dts) / len(dts)
        return {
            "avg_ms":  avg * 1000,
            "hz":      1.0 / avg if avg > 0 else 0.0,
            "min_ms":  min(dts) * 1000,
            "max_ms":  max(dts) * 1000,
            "last_ms": dts[-1] * 1000,
            "samples": len(dts),
        }

    def _on_serial_error(self: "StrikeMachine", name: str, message: str):
        self.logger.warning("Serial %s error: %s", name, message)
        self._raise_alarm(f"Serial {name}", ALARM_WARNING, message)

    def _on_serial_config(self: "StrikeMachine", name: str, message: str):
        """Cảnh báo cấu hình (CT / đấu dây / hệ số P) -> alarm "Config <TÊN>"; rỗng = khớp -> xoá alarm.
        connected(True) KHÔNG xoá alarm này.
        """
        if message:
            self.logger.warning("Serial %s config: %s", name, message)
        self._serial_cfg_worker[name] = message
        self._refresh_serial_config_alarm(name)     # gộp với ghi chú lần dò / ghi CT

    def _on_serial_connected(self: "StrikeMachine", name: str, ok: bool):
        self.serial_connection[name] = ok
        self._ai_log("meter_connection", name, ok)          # ml_200ms_: mất kết nối -> ô rỗng ngay
        if ok:
            self._serial_lost_since.pop(name, None)
        else:
            self._serial_lost_since.setdefault(name, time.monotonic())
        # True khi mọi đồng hồ đều kết nối
        self.serial_read_connection = all(self.serial_connection.values())
        source = f"Serial {name}"
        if ok:
            self._clear_alarm(source)
        elif source not in self._alarm_active_rows:
            # Giữ nội dung lỗi chi tiết từ _on_serial_error nếu đã có
            self._raise_alarm(source, ALARM_WARNING, f"{name}: Port COM lost connection")

    def _on_serial_disconnected(self: "StrikeMachine", name: str):
        self.logger.warning("Serial %s disconnected", name)
        self._ai_log("meter_connection", name, False)
        self._raise_alarm(f"Serial {name}", ALARM_WARNING, f"{name}: Port COM lost connection")

    def _serial_port_check(self: "StrikeMachine", name: str, is_name: str):
        self.serial_ports[name] = is_name
        text = " / ".join(self.serial_ports.values())      # VD "COM5 / COM6"
        if self.ui.port_display.text() != text:
            self.ui.port_display.setText(text)
