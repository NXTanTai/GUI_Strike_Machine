"""Process gửi dữ liệu: đọc snapshot từ Queue -> bản ghi -> POST lô lên máy chủ.

Body gửi lên (POST {server_url}/api/v1/telemetry, Authorization: Bearer <token>):
    {"machine_id": "SM-01", "sent_at": "...",
     "batch": [{"session": "...", "seq": 1, "ts": "2026-12-18T15:55:24.326+07:00", "data": {...}}, ...]}
- (machine_id, session, seq) là duy nhất -> server dùng để bỏ bản ghi gửi trùng.
- session đổi mỗi lần app khởi động; seq tăng dần trong session.
- Giá trị NaN/Inf gửi thành null.

Phản hồi của server:
- 2xx            -> đã nhận, xoá khỏi bộ đệm.
- 400/413/422    -> lô bị từ chối vĩnh viễn: ghi log và bỏ lô (không kẹt hàng đợi).
- 401/403        -> sai token: giữ dữ liệu, thử lại thưa (tối đa 5 phút).
- khác / lỗi mạng -> giữ dữ liệu, ghi RAM xuống đĩa, thử lại sau 1 -> 2 -> ... 60 s.
"""
import gzip
import ipaddress
import json
import logging
import logging.handlers
import math
import os
import queue as queue_mod
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from strike_machine.uplink.config import CONFIG_FILE, UplinkConfig, UplinkConfigError, load_config
from strike_machine.uplink.spool import Spool

LOG_DIR = "UplinkLog"
SPOOL_DIR = "UplinkSpool"

BACKOFF_MAX_S = 60.0
AUTH_BACKOFF_S = 300.0
DROP_STATUSES = (400, 413, 422)
AUTH_STATUSES = (401, 403)


def is_tailscale_url(url: str) -> bool:
    """Địa chỉ trong mạng Tailscale (100.64.0.0/10 hoặc *.ts.net): đường truyền đã mã hoá WireGuard."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host.endswith(".ts.net"):
        return True
    try:
        return ipaddress.ip_address(host) in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


def iso_now(ts: Optional[float] = None) -> str:
    """epoch -> "2026-12-18T15:55:24.326+07:00" (giờ máy, có múi giờ)."""
    dt = datetime.fromtimestamp(time.time() if ts is None else ts).astimezone()
    return dt.isoformat(timespec="milliseconds")


def clean_value(v):
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    return str(v)                       # kiểu lạ (numpy, ...) -> chuỗi, không làm hỏng JSON


def make_record(session: str, seq: int, ts: float, data: dict) -> dict:
    return {"session": session, "seq": seq, "ts": iso_now(ts),
            "data": {str(k): clean_value(v) for k, v in data.items()}}


def build_body(cfg: UplinkConfig, records: list) -> bytes:
    body = json.dumps({"machine_id": cfg.machine_id, "sent_at": iso_now(), "batch": records},
                      ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return gzip.compress(body) if cfg.gzip else body


def http_post(cfg: UplinkConfig, body: bytes) -> int:
    """Gửi 1 request; trả về mã HTTP. Lỗi mạng -> raise OSError."""
    headers = {"Content-Type": "application/json",
               "Authorization": f"Bearer {cfg.token}",
               "User-Agent": "StrikeMachine-Uplink/1"}
    if cfg.gzip:
        headers["Content-Encoding"] = "gzip"
    req = urllib.request.Request(cfg.telemetry_url, data=body, headers=headers, method="POST")
    ctx = None
    if cfg.telemetry_url.startswith("https://") and not cfg.verify_tls:
        ctx = ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(req, timeout=cfg.timeout_s, context=ctx) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code


class Uploader:
    """Phần logic không phụ thuộc process/Queue -> test được bằng sender và clock giả."""

    def __init__(self, cfg: UplinkConfig, spool: Spool,
                 sender: Callable[[UplinkConfig, bytes], int] = http_post,
                 logger: Optional[logging.Logger] = None,
                 clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time):
        self.cfg = cfg
        self.spool = spool
        self.sender = sender
        self.log = logger or logging.getLogger(__name__)
        self._clock = clock
        self._wall = wall
        self.session = str(int(wall() * 1000))
        self._seq = 0
        self._last_sample = None
        self._fail = 0                  # số lần gửi lỗi liên tiếp
        self._err_last = -math.inf
        self.online = None              # None = chưa gửi lần nào

    # ── vào ──
    def on_snapshot(self, data: dict) -> bool:
        """Snapshot mới từ app (250 ms/lần) -> lấy 1 bản ghi mỗi sample_s. True nếu đã ghi."""
        if not data:
            return False
        now = self._clock()
        if self._last_sample is not None and now - self._last_sample < self.cfg.sample_s * 0.95:
            return False
        self._last_sample = now
        self._seq += 1
        self.spool.push(make_record(self.session, self._seq, self._wall(), data))
        return True

    # ── gửi ──
    def step(self) -> float:
        """Gửi tối đa 1 lô. Trả về số giây nên chờ trước lần gọi kế tiếp."""
        records, token = self.spool.next_batch()
        if not records:
            return self.cfg.send_interval_s
        try:
            status = self.sender(self.cfg, build_body(self.cfg, records))
        except Exception as e:                        # mạng / DNS / timeout / TLS
            return self._failed(f"lỗi kết nối: {e}")

        if 200 <= status < 300:
            self.spool.ack(token)
            if self.online is not True:
                self.log.info("[Uplink] Đã kết nối %s", self.cfg.telemetry_url)
            self.online, self._fail = True, 0
            # còn tồn -> gửi tiếp ngay (gửi bù sau khi mất mạng)
            more, _ = self.spool.next_batch()
            return 0.05 if more else self.cfg.send_interval_s
        if status in DROP_STATUSES:
            self.spool.ack(token)
            self.log.error("[Uplink] Server từ chối lô %d bản ghi (HTTP %d) — đã bỏ lô", len(records), status)
            return self.cfg.send_interval_s
        if status in AUTH_STATUSES:
            self._failed(f"HTTP {status} — kiểm tra token / machine_id")
            return AUTH_BACKOFF_S
        return self._failed(f"HTTP {status}")

    def _failed(self, reason: str) -> float:
        self._fail += 1
        if self.online is not False or self._clock() - self._err_last >= 60:   # log tối đa 1 lần/phút
            self._err_last = self._clock()
            self.log.warning("[Uplink] Gửi lỗi (%s), đang chờ: %d bản ghi", reason, self.spool.pending())
        self.online = False
        self.spool.spill()                             # tắt app lúc mất mạng cũng không mất dữ liệu
        return min(BACKOFF_MAX_S, 2.0 ** (self._fail - 1))


# ── chạy trong process riêng ──
def _setup_logger(base_dir: Path) -> logging.Logger:
    logger = logging.getLogger("uplink")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger
    try:
        log_dir = base_dir / LOG_DIR
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            log_dir / "uplink.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s",
                                          datefmt="%Y-%m-%d %H:%M:%S"))
        logger.addHandler(fh)
    except Exception:
        logger.addHandler(logging.NullHandler())
    return logger


def _reader(q, uploader: Uploader, stop: threading.Event) -> None:
    """Lấy snapshot từ Queue liên tục để app không bị đầy hàng đợi khi đang gửi chậm."""
    while not stop.is_set():
        try:
            data = q.get(timeout=0.5)
        except queue_mod.Empty:
            continue
        except (EOFError, OSError):
            uploader.log.warning("[Uplink] Queue đã đóng — dừng đọc dữ liệu")
            stop.set()
            break
        try:
            uploader.on_snapshot(data)
        except Exception as e:
            uploader.log.error("[Uplink] Lỗi xử lý snapshot: %s", e)


def run_uploader(q, base_dir: str) -> None:
    """Điểm vào của process. base_dir = thư mục chứa exe/.py (có uplink.json)."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")

    base = Path(base_dir)
    log = _setup_logger(base)
    try:
        cfg = load_config(base / CONFIG_FILE)
    except UplinkConfigError as e:
        log.error("[Uplink] Cấu hình lỗi, không gửi dữ liệu: %s", e)
        return
    if cfg.server_url.startswith("http://") and not is_tailscale_url(cfg.server_url):
        log.warning("[Uplink] server_url dùng http:// — token và dữ liệu gửi không mã hoá")
    if not cfg.verify_tls:
        log.warning("[Uplink] verify_tls = false — không kiểm tra chứng chỉ server")

    spool = Spool(base / SPOOL_DIR, mem_max=cfg.mem_max, seg_size=cfg.max_batch,
                  max_bytes=int(cfg.spool_max_mb * 1024 * 1024), logger=log)
    up = Uploader(cfg, spool, logger=log)
    log.info("[Uplink] Khởi động: machine_id=%s, server=%s, đang chờ trong bộ đệm: %d",
             cfg.machine_id, cfg.telemetry_url, spool.pending())

    stop = threading.Event()
    threading.Thread(target=_reader, args=(q, up, stop), daemon=True, name="uplink-reader").start()
    try:
        while not stop.is_set():
            try:
                delay = up.step()
            except Exception as e:
                log.error("[Uplink] Lỗi không mong muốn: %s", e)
                delay = 5.0
            stop.wait(delay)
    finally:
        spool.spill()
        log.info("[Uplink] Dừng")
