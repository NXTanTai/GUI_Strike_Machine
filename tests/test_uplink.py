import gzip
import json
import math
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from strike_machine.uplink.config import UplinkConfig, UplinkConfigError, load_config
from strike_machine.uplink.spool import Spool
from strike_machine.uplink.uploader import Uploader, build_body, http_post, is_tailscale_url


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class Sender:
    """sender giả: trả lần lượt các mã trong `statuses`; phần tử là Exception thì raise."""
    def __init__(self, *statuses):
        self.statuses = list(statuses)
        self.bodies = []

    def __call__(self, cfg, body):
        self.bodies.append(json.loads(gzip.decompress(body) if cfg.gzip else body))
        s = self.statuses.pop(0) if self.statuses else 200
        if isinstance(s, Exception):
            raise s
        return s

    def seqs(self, i=-1):
        return [r["seq"] for r in self.bodies[i]["batch"]]


def make(tmp_path, sender, **kw):
    cfg = UplinkConfig(server_url="http://x", machine_id="SM-01", token="t", **kw)
    spool = Spool(tmp_path / "spool", mem_max=cfg.mem_max, seg_size=cfg.max_batch, max_bytes=10**7)
    clock = Clock()
    up = Uploader(cfg, spool, sender=sender, clock=clock, wall=lambda: 1_800_000_000.0)
    return up, spool, clock


def feed(up, clock, n, step=1.0):
    for i in range(n):
        up.on_snapshot({"P1_Current_Temp1": float(i)})
        clock.t += step


# ── lấy mẫu ──
def test_sample_one_record_per_second(tmp_path):
    up, spool, clock = make(tmp_path, Sender())
    feed(up, clock, 8, step=0.25)                  # 2 s dữ liệu, 250 ms/lần
    assert spool.pending() == 2
    assert not up.on_snapshot({})                  # snapshot rỗng bỏ qua


def test_nan_becomes_null_and_body_is_valid_json(tmp_path):
    s = Sender()
    up, _, _ = make(tmp_path, s)
    up.on_snapshot({"a": math.nan, "b": math.inf, "c": True, "d": 3})
    up.step()
    rec = s.bodies[0]["batch"][0]
    assert rec["data"] == {"a": None, "b": None, "c": True, "d": 3}
    assert s.bodies[0]["machine_id"] == "SM-01"
    assert rec["seq"] == 1 and rec["session"] == up.session
    assert "T" in rec["ts"] and rec["ts"][-6] in "+-"     # ISO 8601 có múi giờ


# ── gửi ──
def test_success_acks(tmp_path):
    s = Sender(200)
    up, spool, clock = make(tmp_path, s)
    feed(up, clock, 3)
    up.step()
    assert s.seqs() == [1, 2, 3]
    assert spool.pending() == 0 and up.online is True


def test_network_error_keeps_data_on_disk_and_resends_in_order(tmp_path):
    s = Sender(OSError("down"), 503)
    up, spool, clock = make(tmp_path, s)
    feed(up, clock, 3)
    assert up.step() == 1.0                         # lỗi lần 1 -> chờ 1 s
    assert list((tmp_path / "spool").glob("*.jsonl"))   # đã ghi xuống đĩa
    feed(up, clock, 2)
    assert up.step() == 2.0                         # lỗi lần 2 -> chờ 2 s
    up.step()                                       # có mạng lại
    up.step()
    sent = [q for b in s.bodies[2:] for q in (r["seq"] for r in b["batch"])]
    assert sent == [1, 2, 3, 4, 5]
    assert spool.pending() == 0


def test_resume_after_restart_reads_disk(tmp_path):
    up, spool, clock = make(tmp_path, Sender(OSError("down")))
    feed(up, clock, 4)
    up.step()                                       # lỗi -> spill
    s2 = Sender(200)
    up2, spool2, _ = make(tmp_path, s2)             # "khởi động lại"
    assert spool2.pending() == 4
    up2.step()
    assert s2.seqs() == [1, 2, 3, 4]
    assert spool2.pending() == 0


def test_rejected_batch_is_dropped(tmp_path):
    s = Sender(422)
    up, spool, clock = make(tmp_path, s)
    feed(up, clock, 2)
    up.step()
    assert spool.pending() == 0


def test_auth_error_keeps_data_and_waits(tmp_path):
    up, spool, clock = make(tmp_path, Sender(401))
    feed(up, clock, 2)
    assert up.step() == 300.0
    assert spool.pending() == 2


def test_batches_limited_and_catch_up_fast(tmp_path):
    s = Sender(OSError("down"))
    up, spool, clock = make(tmp_path, s, max_batch=3, mem_max=5)
    feed(up, clock, 7)
    up.step()
    assert up.step() == 0.05                        # còn tồn -> gửi tiếp ngay
    assert all(len(b["batch"]) <= 3 for b in s.bodies)
    while spool.pending():
        up.step()
    assert [q for b in s.bodies[1:] for q in (r["seq"] for r in b["batch"])] == list(range(1, 8))


def test_spill_during_send_does_not_drop_new_records(tmp_path):
    spool = Spool(tmp_path, mem_max=100, seg_size=10, max_bytes=10**7)
    for i in range(3):
        spool.push({"seq": i})
    records, token = spool.next_batch()
    spool.spill()                                   # RAM -> đĩa giữa lúc gửi
    spool.push({"seq": 3})
    spool.ack(token)
    assert spool.pending() == 4                     # bản ghi mới không bị xoá nhầm


def test_disk_cap_drops_oldest(tmp_path):
    spool = Spool(tmp_path, mem_max=1, seg_size=1, max_bytes=200)
    for i in range(50):
        spool.push({"seq": i, "pad": "x" * 20})
    records, _ = spool.next_batch()
    assert records[0]["seq"] > 0 and spool.pending() < 50


def test_gzip_body(tmp_path):
    cfg = UplinkConfig(server_url="http://x", machine_id="M", token="t", gzip=True)
    assert json.loads(gzip.decompress(build_body(cfg, [{"seq": 1}])))["batch"] == [{"seq": 1}]


# ── HTTP thật (server cục bộ) ──
def test_http_post_sends_token(tmp_path):
    got = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got["path"] = self.path
            got["auth"] = self.headers["Authorization"]
            got["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(401 if got["auth"] != "Bearer secret" else 204)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}"
        ok = UplinkConfig(server_url=url, machine_id="M", token="secret")
        assert http_post(ok, build_body(ok, [])) == 204
        assert got["path"] == "/api/v1/telemetry" and got["body"]["machine_id"] == "M"
        bad = UplinkConfig(server_url=url, machine_id="M", token="nope")
        assert http_post(bad, build_body(bad, [])) == 401
    finally:
        srv.shutdown()


# ── cấu hình ──
def test_config_ok(tmp_path):
    p = tmp_path / "uplink.json"
    p.write_text(json.dumps({"server_url": "https://s/", "machine_id": "SM-01", "token": "t", "max_batch": 50}))
    cfg = load_config(p)
    assert cfg.telemetry_url == "https://s/api/v1/telemetry" and cfg.max_batch == 50


@pytest.mark.parametrize("raw", [
    "{bad json",
    json.dumps({"server_url": "https://s", "machine_id": "SM-01"}),                       # thiếu token
    json.dumps({"server_url": "ftp://s", "machine_id": "M", "token": "t"}),
    json.dumps({"server_url": "https://s", "machine_id": "M", "token": "t", "tokn": 1}),  # khoá gõ sai
    json.dumps({"server_url": "https://s", "machine_id": "M", "token": "t", "max_batch": 0}),
])
def test_config_errors(tmp_path, raw):
    p = tmp_path / "uplink.json"
    p.write_text(raw)
    with pytest.raises(UplinkConfigError):
        load_config(p)


@pytest.mark.parametrize("url,ok", [
    ("http://100.101.102.103:8000", True), ("http://may-nha.tail1234.ts.net:8000", True),
    ("http://192.168.1.10:8000", False), ("http://example.com", False),
])
def test_is_tailscale_url(url, ok):
    assert is_tailscale_url(url) is ok
