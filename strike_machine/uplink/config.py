"""Đọc uplink.json (không dùng Qt)."""
import json
from dataclasses import dataclass, fields
from pathlib import Path

CONFIG_FILE = "uplink.json"
TELEMETRY_PATH = "/api/v1/telemetry"


class UplinkConfigError(ValueError):
    pass


@dataclass(frozen=True)
class UplinkConfig:
    server_url: str                 # VD "https://sm-server.local:8443" (không kèm /api/...)
    machine_id: str                 # VD "SM-01", duy nhất trên server
    token: str                      # token riêng của máy, gửi trong header Authorization
    sample_s: float = 1.0           # khoảng cách tối thiểu giữa 2 bản ghi (app đẩy 250 ms/lần)
    send_interval_s: float = 1.0    # chu kỳ gửi khi mạng tốt
    timeout_s: float = 5.0          # timeout mỗi request
    max_batch: int = 300            # số bản ghi tối đa mỗi request
    mem_max: int = 120              # số bản ghi giữ trong RAM trước khi ghi xuống đĩa
    spool_max_mb: float = 200.0     # dung lượng tối đa bộ đệm trên đĩa; quá thì bỏ đoạn cũ nhất
    verify_tls: bool = True         # False chỉ dùng cho server LAN có chứng chỉ tự ký
    gzip: bool = False              # nén body (server phải giải nén Content-Encoding: gzip)

    @property
    def telemetry_url(self) -> str:
        return self.server_url.rstrip("/") + TELEMETRY_PATH


def load_config(path) -> UplinkConfig:
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise UplinkConfigError(f"Không thấy {path}")
    except json.JSONDecodeError as e:
        raise UplinkConfigError(f"{path.name} sai cú pháp JSON: {e}")
    if not isinstance(raw, dict):
        raise UplinkConfigError(f"{path.name} phải là một object JSON")

    known = {f.name for f in fields(UplinkConfig)}
    unknown = set(raw) - known
    if unknown:
        raise UplinkConfigError(f"{path.name} có khoá lạ: {sorted(unknown)}")
    for key in ("server_url", "machine_id", "token"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise UplinkConfigError(f"{path.name} thiếu '{key}'")
    if not raw["server_url"].startswith(("http://", "https://")):
        raise UplinkConfigError("server_url phải bắt đầu bằng http:// hoặc https://")

    try:
        cfg = UplinkConfig(**raw)
    except TypeError as e:
        raise UplinkConfigError(str(e))
    for name in ("sample_s", "send_interval_s", "timeout_s", "spool_max_mb"):
        if not isinstance(getattr(cfg, name), (int, float)) or getattr(cfg, name) <= 0:
            raise UplinkConfigError(f"{name} phải là số > 0")
    for name in ("max_batch", "mem_max"):
        if not isinstance(getattr(cfg, name), int) or getattr(cfg, name) < 1:
            raise UplinkConfigError(f"{name} phải là số nguyên >= 1")
    return cfg
