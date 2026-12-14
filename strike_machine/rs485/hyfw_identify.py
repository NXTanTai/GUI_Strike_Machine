"""Nhận diện đồng hồ HYFW theo NỘI DUNG đồng hồ + tự ghi lại CT selection khi sai.

2 bộ USB CH340 giống hệt nhau (không có số serial) -> số COM trong Excel chỉ là gợi ý.
Mỗi cổng: hỏi lần lượt các địa chỉ Modbus trong hồ sơ (METER_PROFILES / ID_<TÊN> trong Excel),
đọc chuỗi phiên bản firmware + thử vùng Primary 5376 để biết đời firmware.
Một cổng khớp hồ sơ khi địa chỉ (dấu hiệu chính) VÀ đời firmware (kiểm tra chéo) đều khớp.

Ghi CT: lệnh ghi DUY NHẤT xuống đồng hồ trong toàn bộ code (FC06, đúng 1 ô CT selection),
chỉ khi nhận diện chắc chắn + đủ điều kiện an toàn; cờ hyfw_ct_autofix = dryrun | true | false.

Các hàm probe_port / identify / plan_ct_fix / apply_ct_fix / run_identification là hàm thuần
(nhận client đã mở) -> test bằng client giả. HYFWIdentifier chỉ chạy run_identification trong QThread.
"""
import logging
import re
import time
from typing import Callable, Iterable, Optional

import serial.tools.list_ports as list_ports
from pymodbus.client import ModbusSerialClient
from PySide6.QtCore import QObject, Signal, Slot

from strike_machine.rs485.hyfw_reader import (
    CONFIG_COUNT, CONFIG_START, CT_SELECTION_A, FW_LAYOUT, METER_PROFILES,
    MODBUS_ILLEGAL_ADDRESS, PRIMARY_START, WIRING_NAME,
)

# FC04 4148..4161 (14 thanh ghi, 1 lệnh): v2 ASCII ở 4148-4153, v1 ASCII ở 4156-4161
FW_ASCII_START = 4148
FW_ASCII_COUNT = 4161 - FW_ASCII_START + 1
WIRING_ADDR = 8196
PROBE_TIMEOUT = 0.3            # s mỗi lượt hỏi khi dò (địa chỉ sai -> mất chừng này)
PROBE_ATTEMPTS = 2             # lệnh đầu tiên thử 2 lượt (chống nhiễu), các lệnh sau 1 lượt

CT_AUTOFIX_MODES = ("dryrun", "true", "false")
CT_AUTOFIX_DEFAULT = "dryrun"
CT_STABLE_READS = 3            # số lần đọc cụm cấu hình liền trước khi ghi, phải đều thành công
CT_VERIFY_DELAY_S = 0.3        # chờ sau khi ghi rồi đọc lại
CT_SEL_MAX = max(CT_SELECTION_A)          # 12
CT_CODE = {amps: code for code, amps in CT_SELECTION_A.items()}   # A -> mã CT selection
CT_MANUAL_A = 5                # CT loại 5 A: phải cài CT ratio bằng tay, không tự ghi

AMBIGUOUS_PREFIX = "Không phân biệt được"
NOT_FOUND_PREFIX = "Không tìm thấy"

_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


# ── Giải mã ──────────────────────────────────────────────────────────────────
def regs_ascii(regs) -> str:
    """Mỗi thanh ghi = 2 ký tự (byte cao trước). Bỏ NUL và khoảng trắng 2 đầu."""
    return "".join(chr(b) for r in regs for b in ((r >> 8) & 0xFF, r & 0xFF) if b).strip()


def version_at(regs, offset: int) -> Optional[str]:
    """2 chuỗi 3 thanh ghi liền nhau (phần cứng / phần mềm) đều dạng x.y.z -> "2.0.0/4.2.1"; không -> None."""
    parts = [regs_ascii(regs[offset:offset + 3]), regs_ascii(regs[offset + 3:offset + 6])]
    if all(_VERSION_RE.match(p) for p in parts):
        return "/".join(parts)
    return None


def _read(client, fc: str, address: int, count: int, device_id: int, attempts: int = 1):
    """-> (registers | None, exception_code | None). Không phản hồi (mọi lượt) -> raise lỗi lượt cuối."""
    fn = client.read_input_registers if fc == "FC04" else client.read_holding_registers
    last: Optional[Exception] = None
    for _ in range(attempts):
        try:
            r = fn(address=address, count=count, device_id=device_id)
        except Exception as exc:
            last = exc
            continue
        if r is None:
            last = IOError("không có phản hồi")
            continue
        if r.isError():
            return None, getattr(r, "exception_code", None)
        return list(r.registers), None
    raise last if last else IOError("không có phản hồi")


def read_config(client, device_id: int) -> Optional[list]:
    """FC03 8193..8200; lỗi / không phản hồi -> None."""
    try:
        regs, _ = _read(client, "FC03", CONFIG_START, CONFIG_COUNT, device_id)
    except Exception:
        return None
    return regs if regs and len(regs) >= CONFIG_COUNT else None


def config_text(regs: Optional[list]) -> str:
    """Giá trị thô 8193..8200 để log, VD "8193=1 8194=3 ..."."""
    if not regs:
        return "không đọc được"
    return " ".join(f"{CONFIG_START + i}={v}" for i, v in enumerate(regs))


# ── Dò 1 cổng ────────────────────────────────────────────────────────────────
def probe_port(client, device_id: int) -> Optional[dict]:
    """
    Hỏi đồng hồ ở device_id trên client đã mở. Không trả lời -> None.
      a) FC04 4148..4161: ASCII hợp lệ ở 4148-4153 -> v2; ở 4156-4161 (và 4148-4153 KHÔNG hợp lệ) -> v1
      b) FC04 5376 (1 thanh ghi): primary True / False (Illegal Address). v2 phải có, v1 phải không; lệch -> None
      c) FC03 8193..8200: địa chỉ Modbus, kiểu đấu dây, CT ratio / CT selection theo FW_LAYOUT
    """
    try:
        ascii_regs, _ = _read(client, "FC04", FW_ASCII_START, FW_ASCII_COUNT, device_id, PROBE_ATTEMPTS)
    except Exception:
        return None

    fw_gen, fw_str = None, None
    if ascii_regs and len(ascii_regs) >= FW_ASCII_COUNT:
        v2 = version_at(ascii_regs, 0)
        v1 = version_at(ascii_regs, 8)
        if v2:
            fw_gen, fw_str = 2, v2
        elif v1:
            fw_gen, fw_str = 1, v1

    primary: Optional[bool] = None
    try:
        regs, code = _read(client, "FC04", PRIMARY_START, 1, device_id)
        if regs is not None:
            primary = True
        elif code == MODBUS_ILLEGAL_ADDRESS:
            primary = False
    except Exception:
        primary = None

    fw_ascii_gen = fw_gen
    if (fw_gen == 2 and primary is not True) or (fw_gen == 1 and primary is not False):
        fw_gen = None               # ASCII và vùng Primary mâu thuẫn -> không rõ

    cfg = read_config(client, device_id)
    layout = FW_LAYOUT.get(fw_gen)
    ct_ratio = ct_sel = None
    if cfg and layout:
        ct_ratio = cfg[layout["ct_ratio"] - CONFIG_START]
        ct_sel = cfg[layout["ct_sel"] - CONFIG_START]
    return {
        "device_id": device_id,
        "fw_gen": fw_gen,
        "fw_str": fw_str,
        "fw_ascii_gen": fw_ascii_gen,
        "primary": primary,
        "modbus_id": cfg[0] if cfg else None,
        "wiring": cfg[WIRING_ADDR - CONFIG_START] if cfg else None,
        "ct_ratio": ct_ratio,
        "ct_sel": ct_sel,
        "ct_A": CT_SELECTION_A.get(ct_sel) if ct_sel is not None else None,
        "config_raw": cfg,
    }


def probe_ids(client, ids: Iterable[int]) -> Optional[dict]:
    """Thử lần lượt các địa chỉ trong hồ sơ; trả về probe của địa chỉ đầu tiên có trả lời."""
    for dev in ids:
        probe = probe_port(client, dev)
        if probe is not None:
            return probe
    return None


# ── Nhận diện ────────────────────────────────────────────────────────────────
def build_profiles(serial_meters: dict) -> dict:
    """Hồ sơ từng đồng hồ: fw_gen + id từ METER_PROFILES (id bị ghi đè bởi ID_<TÊN> trong Excel),
    ct + port từ Excel. Tên không có hồ sơ -> fw_gen None (chỉ nhận theo địa chỉ, không bao giờ 'chắc chắn')."""
    out = {}
    for name, cfg in serial_meters.items():
        cfg = cfg or {}
        prof = METER_PROFILES.get(name, {})
        out[name] = {
            "fw_gen": prof.get("fw_gen"),
            "id": cfg.get("id") or prof.get("id", 1),
            "ct": cfg.get("ct"),
            "port": cfg.get("port"),
        }
    return out


def identify(probes: dict, profiles: dict, excel_ports: dict) -> tuple[dict, list, set]:
    """
    probes: cổng -> probe (None = không trả lời). profiles: tên -> {fw_gen, id, ct}.
    -> (gán tên -> cổng, danh sách cảnh báo, tập tên gán CHẮC CHẮN chỉ nhờ id + fw_gen).
    - Khớp hồ sơ = địa chỉ đã trả lời == id VÀ fw_gen khớp (CT không dùng để nhận diện).
    - Nhiều cổng cùng khớp: phân xử bằng CT (đúng 1 cổng có ct_A == CT Excel); không được -> không gán.
    - Không cổng nào khớp -> không gán. Gán ở cổng khác Excel -> vẫn gán, kèm cảnh báo lệch COM.
    """
    assign, warnings, certain = {}, [], set()
    for name, prof in profiles.items():
        cands = sorted(
            port for port, pr in probes.items()
            if pr and pr.get("device_id") == prof.get("id")
            and pr.get("fw_gen") is not None
            and (prof.get("fw_gen") is None or pr.get("fw_gen") == prof.get("fw_gen"))
        )
        if len(cands) == 1:
            port = cands[0]
            if prof.get("fw_gen") is not None:
                certain.add(name)
        elif len(cands) > 1:
            ct = prof.get("ct")
            by_ct = [p for p in cands if ct is not None and probes[p].get("ct_A") == ct]
            if len(by_ct) != 1:
                warnings.append(f"{AMBIGUOUS_PREFIX} {name}: {', '.join(cands)}")
                continue
            port = by_ct[0]
        else:
            warnings.append(f"{NOT_FOUND_PREFIX} {name}")
            continue
        assign[name] = port

    # 2 tên cùng rơi vào 1 cổng (VD 2 hồ sơ trùng id + fw_gen + CT) -> không gán cả hai
    by_port: dict[str, list] = {}
    for name, port in assign.items():
        by_port.setdefault(port, []).append(name)
    for port, names in by_port.items():
        if len(names) > 1:
            for n in names:
                assign.pop(n)
                certain.discard(n)
                warnings.append(f"{AMBIGUOUS_PREFIX} {n}: {port}")

    for name, port in assign.items():
        excel = excel_ports.get(name)
        if excel and excel != port:
            warnings.append(f"{name} tìm thấy ở {port} (Excel ghi {excel})")
    return assign, warnings, certain


def warnings_for(name: str, warnings: list) -> list:
    """Cảnh báo không gán được của 1 đồng hồ (không tìm thấy / không phân biệt được)."""
    return [w for w in warnings
            if w == f"{NOT_FOUND_PREFIX} {name}" or w.startswith(f"{AMBIGUOUS_PREFIX} {name}:")]


# ── Ghi CT ───────────────────────────────────────────────────────────────────
def plan_ct_fix(name: str, ct_excel: Optional[int], fw_gen: Optional[int], device_id: int,
                config_reads: list, certain: bool, ambiguous: bool) -> dict:
    """
    Quyết định có ghi CT selection không (CHƯA ghi). config_reads: CT_STABLE_READS lần đọc 8193..8200
    liền nhau (None = lỗi). -> {"action": "none" | "write" | "refuse", "reason", "addr", "old_code",
    "new_code", "old_A", "new_A"}.
    """
    plan = {"action": "none", "reason": "", "addr": None, "old_code": None, "new_code": None,
            "old_A": None, "new_A": ct_excel}

    def refuse(reason):
        plan["action"], plan["reason"] = "refuse", reason
        return plan

    if ct_excel is None:
        plan["reason"] = "Excel không ghi CT"
        return plan
    if ct_excel == CT_MANUAL_A:
        return refuse(f"CT {ct_excel} A (loại 5 A) phải cài CT ratio bằng tay trên đồng hồ, không tự ghi")
    code = CT_CODE.get(ct_excel)
    if code is None:
        return refuse(f"CT {ct_excel} A không có trong bảng CT selection")
    layout = FW_LAYOUT.get(fw_gen)
    if layout is None:
        return refuse("chưa xác định được đời firmware, không biết ô CT selection")
    addr = layout["ct_sel"]
    plan["addr"], plan["new_code"] = addr, code

    last = next((r for r in reversed(config_reads) if r), None)
    if last is None:
        return refuse(f"không đọc được cụm cấu hình {CONFIG_START}..{CONFIG_START + CONFIG_COUNT - 1}")
    cur = last[addr - CONFIG_START]
    plan["old_code"], plan["old_A"] = cur, CT_SELECTION_A.get(cur)
    if cur == code:
        plan["reason"] = "CT đã đúng"
        return plan

    # ── điều kiện an toàn: thiếu 1 điều kiện là không ghi ──
    if not certain:
        return refuse("đồng hồ được nhận diện nhờ phân xử bằng CT (chưa chắc chắn), không tự ghi CT")
    if ambiguous:
        return refuse("lần dò có đồng hồ không phân biệt được, không tự ghi CT")
    recent = config_reads[-CT_STABLE_READS:]
    if len(recent) < CT_STABLE_READS or any(r is None for r in recent):
        return refuse(f"đồng hồ trả lời chưa ổn định ({CT_STABLE_READS} lần đọc cấu hình liền trước chưa đều thành công)")
    if last[0] != device_id:
        return refuse(f"ô {CONFIG_START} = {last[0]} khác địa chỉ đang hỏi ({device_id}), nghi đọc sai cụm cấu hình")
    if not 0 <= cur <= CT_SEL_MAX:
        return refuse(f"ô {addr} = {cur} ngoài 0..{CT_SEL_MAX}, nghi không phải ô CT selection")
    wiring = last[WIRING_ADDR - CONFIG_START]
    if fw_gen == 2 and wiring not in WIRING_NAME:
        # firmware v1: ô 8196 chưa xác nhận -> chỉ log giá trị thô, không bắt buộc
        return refuse(f"ô đấu dây {WIRING_ADDR} = {wiring} không phải 0/1, nghi đọc sai cụm cấu hình")
    plan["action"] = "write"
    return plan


def apply_ct_fix(client, name: str, device_id: int, plan: dict, mode: str,
                 log: logging.Logger, sleep: Callable[[float], None] = time.sleep) -> dict:
    """
    Thực hiện plan "write" theo hyfw_ct_autofix. -> {"written", "ok", "alarm"} (alarm "" = không cần báo).
      false : chỉ cảnh báo.   dryrun: log "SẼ ghi ..." KHÔNG gửi lệnh ghi.
      true  : FC06 đúng 1 ô, chờ CT_VERIFY_DELAY_S, đọc lại FC03 so khớp.
    """
    addr, old_c, new_c = plan["addr"], plan["old_code"], plan["new_code"]
    old_a = plan["old_A"] if plan["old_A"] is not None else "?"
    desc = f"{old_a} A → {plan['new_A']} A (ô {addr}: mã {old_c} → {new_c})"
    if mode == "false":
        log.warning("[HYFW identify] CT %s sai: %s — hyfw_ct_autofix=false, chỉ cảnh báo", name, desc)
        return {"written": False, "ok": None, "alarm": f"CT sai {desc}; hyfw_ct_autofix=false nên không tự ghi"}
    if mode != "true":
        log.warning("[HYFW identify] SẼ ghi CT %s: %s — dryrun, KHÔNG gửi lệnh ghi", name, desc)
        return {"written": False, "ok": None, "alarm": f"CT sai {desc}; dryrun nên chưa ghi"}
    try:
        # FC06 — lệnh ghi DUY NHẤT xuống đồng hồ trong toàn bộ code
        r = client.write_register(address=addr, value=new_c, device_id=device_id)
        if r is None or r.isError():
            raise IOError(f"đồng hồ từ chối lệnh ghi ({r})")
        sleep(CT_VERIFY_DELAY_S)
        regs, code = _read(client, "FC03", addr, 1, device_id)
        if regs is None:
            raise IOError(f"đọc lại ô {addr} lỗi (mã {code})")
        back = regs[0]
    except Exception as exc:
        log.error("[HYFW identify] Ghi CT %s thất bại: %s (%s)", name, desc, exc)
        return {"written": True, "ok": False, "alarm": f"ghi CT thất bại ({desc}): {exc}"}
    if back != new_c:
        log.error("[HYFW identify] Ghi CT %s thất bại: đọc lại ô %d = %s, mong %d", name, addr, back, new_c)
        return {"written": True, "ok": False,
                "alarm": f"ghi CT thất bại: đọc lại ô {addr} = {back}, mong {new_c} "
                         f"(đồng hồ có thể đang đặt mật khẩu ở 8192)"}
    log.warning("[HYFW identify] Đã ghi CT %s: %s A → %s A (ô %d)", name, old_a, plan["new_A"], addr)
    return {"written": True, "ok": True, "alarm": ""}


# ── Một lượt dò đầy đủ ───────────────────────────────────────────────────────
def open_serial_client(port: str, baudrate: int = 9600, timeout: float = PROBE_TIMEOUT):
    """Mở cổng để dò (9600 8N1, pymodbus không tự thử lại). Không mở được -> None."""
    try:
        c = ModbusSerialClient(port=port, baudrate=baudrate, parity="N", stopbits=1, bytesize=8,
                               timeout=timeout, retries=0)
        if c.connect():
            return c
        c.close()
    except Exception:
        pass
    return None


def candidate_ports(excel_ports: Iterable[Optional[str]], keyword: str = "CH340",
                    exclude: Iterable[str] = ()) -> list:
    """Cổng ghi trong Excel trước (theo thứ tự), rồi mọi cổng có keyword trong description/hwid."""
    exclude = set(exclude)
    out = []
    for p in excel_ports:
        if p and p not in exclude and p not in out:
            out.append(p)
    kw = keyword.lower()
    try:
        ports = list_ports.comports()
    except Exception:
        ports = []
    for p in ports:
        text = f"{p.description or ''} {getattr(p, 'manufacturer', '') or ''} {getattr(p, 'hwid', '') or ''}".lower()
        if kw in text and p.device not in exclude and p.device not in out:
            out.append(p.device)
    return out


def run_identification(ports: list, profiles: dict, ct_mode: str, open_client: Callable,
                       no_write: Iterable[str] = (), log: Optional[logging.Logger] = None,
                       sleep: Callable[[float], None] = time.sleep) -> dict:
    """
    Mở từng cổng -> probe với mọi id trong hồ sơ -> nhận diện -> (đồng hồ chắc chắn) kiểm tra / ghi CT -> đóng cổng.
    no_write: tên đồng hồ đã ghi CT thất bại (không ghi lần 2).
    -> {"meters": {tên: {port, certain, probe, config, ct_plan, ct_result, notes}}, "warnings": [...], "probes": {...}}
    """
    log = log or logging.getLogger(__name__)
    no_write = set(no_write)
    ids = []
    for prof in profiles.values():
        if prof.get("id") not in ids:
            ids.append(prof.get("id"))
    clients, probes = {}, {}
    try:
        for port in ports:
            c = open_client(port)
            if c is None:
                log.info("[HYFW identify] %s: không mở được cổng", port)
                probes[port] = None
                continue
            clients[port] = c
            pr = probe_ids(c, ids)
            probes[port] = pr
            if pr is None:
                log.info("[HYFW identify] %s: không đồng hồ nào trả lời (id %s)", port, ids)
            else:
                log.info("[HYFW identify] %s: id=%s, fw=%s (v%s, ASCII v%s, primary=%s), CT selection=%s (%s A)",
                         port, pr["device_id"], pr["fw_str"], pr["fw_gen"], pr["fw_ascii_gen"], pr["primary"],
                         pr["ct_sel"], pr["ct_A"])

        excel_ports = {n: p.get("port") for n, p in profiles.items()}
        assign, warnings, certain = identify(probes, profiles, excel_ports)
        ambiguous = any(w.startswith(AMBIGUOUS_PREFIX) for w in warnings)
        for w in warnings:
            log.warning("[HYFW identify] %s", w)

        meters = {}
        for name, prof in profiles.items():
            port = assign.get(name)
            info = {"port": port, "certain": name in certain, "probe": probes.get(port) if port else None,
                    "config": None, "ct_plan": None, "ct_result": None, "notes": []}
            meters[name] = info
            if not port:
                info["notes"] = [f"Đồng hồ {name}: {w}" for w in warnings_for(name, warnings)] \
                    or [f"Đồng hồ {name}: không nhận diện được"]
                continue
            pr = probes[port]
            dev = pr["device_id"]
            reads = [read_config(clients[port], dev) for _ in range(CT_STABLE_READS)]
            info["config"] = next((r for r in reversed(reads) if r), None)
            log.info("[HYFW identify] %s = %s (id=%s, fw %s, %s), cấu hình thô: %s", name, port, dev, pr["fw_str"],
                     "chắc chắn" if name in certain else "nhờ phân xử CT", config_text(info["config"]))
            plan = plan_ct_fix(name, prof.get("ct"), pr["fw_gen"], dev, reads, name in certain, ambiguous)
            info["ct_plan"] = plan
            if plan["action"] == "refuse":
                log.warning("[HYFW identify] Không ghi CT %s: %s", name, plan["reason"])
                info["notes"].append(f"Đồng hồ {name}: {plan['reason']}")
            elif plan["action"] == "write":
                if name in no_write:
                    msg = "ghi CT đã thất bại trước đó, không ghi lại lần 2"
                    log.warning("[HYFW identify] %s: %s", name, msg)
                    info["notes"].append(f"Đồng hồ {name}: {msg}")
                else:
                    res = apply_ct_fix(clients[port], name, dev, plan, ct_mode, log, sleep)
                    info["ct_result"] = res
                    if res["alarm"]:
                        info["notes"].append(f"Đồng hồ {name}: {res['alarm']}")
        return {"meters": meters, "warnings": warnings, "probes": probes}
    finally:
        for c in clients.values():
            try:
                c.close()
            except Exception:
                pass


class HYFWIdentifier(QObject):
    """Chạy run_identification trong QThread riêng (không chặn GUI); xong emit done(kết quả)."""

    done = Signal(dict)

    def __init__(self, ports: list, profiles: dict, ct_mode: str, no_write: Iterable[str] = (),
                 wait_threads: Iterable = (), logger: Optional[logging.Logger] = None, parent=None):
        super().__init__(parent)
        self._ports = list(ports)
        self._profiles = profiles
        self._ct_mode = ct_mode
        self._no_write = set(no_write)
        self._wait_threads = list(wait_threads)
        self._log = logger or logging.getLogger(__name__)

    @Slot()
    def run(self):
        # Chờ các worker vừa dừng nhả cổng (QThread.wait ở thread này, không chặn GUI)
        for t in self._wait_threads:
            try:
                t.wait(5000)
            except Exception:
                pass
        try:
            result = run_identification(self._ports, self._profiles, self._ct_mode, open_serial_client,
                                        self._no_write, self._log)
        except Exception as exc:
            self._log.exception("[HYFW identify] Lỗi khi dò cổng: %s", exc)
            result = {"meters": {}, "warnings": [f"Lỗi khi dò cổng: {exc}"], "probes": {}}
        result["ports"] = self._ports
        self.done.emit(result)
