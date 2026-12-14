# ĐÓNG APP TRƯỚC KHI CHẠY (app giữ cổng COM). Script CHỈ ĐỌC (FC03 / FC04), không ghi gì vào đồng hồ.
"""Chẩn đoán đồng hồ điện HYFW qua Modbus RTU — chỉ đọc.

    python scripts/hyfw_probe.py --port COM6 --id 1 [--meter AIR_HEATER] [--repeat 10]

In ra:
  a) Firmware (FC04 4148..4161, giải mã ASCII): v2 ở 4148-4150 (phần cứng) / 4151-4153 (phần mềm),
     v1 ở 4156-4158 / 4159-4161 — in cả 2 vị trí, đánh dấu vị trí nào là ASCII hợp lệ.
  b) Cấu hình FC03 8193..8200: số thô, diễn giải theo manual V2.1 và theo firmware v1 (lệch 1 ô).
  c) Dump thô FC04 4096..4163: địa chỉ | u16 | s16 | u32/s32 ghép với ô kế tiếp.
  d) Giá trị giải mã theo METER_REGISTERS của --meter (không truyền: tự chọn theo vùng 5376+),
     kèm tỉ lệ k = P / (V × I × PF / 1000) cho từng pha.
  e) --repeat N: đọc N lần cách nhau 1 s, in min/max từng giá trị và các thanh ghi thô có thay đổi
     (bật lần lượt heater ống A, rồi B, đo ampe kìm để đối chiếu).
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from strike_machine.rs485.hyfw_reader import (  # noqa: E402
    CT_SELECTION_A, METER_BLOCK, METER_REGISTERS, PRIMARY_COUNT, PRIMARY_START, WIRING_NAME,
    decode_block, decode_i16, decode_u32, power_ratio, power_ratio_total,
)

FW_START, FW_END = 4148, 4161
FW_SLOTS = (("v2", 4148, 4151), ("v1", 4156, 4159))    # (tên, phần cứng 3 ô, phần mềm 3 ô)
DUMP_START, DUMP_END = 4096, 4163
CFG_START, CFG_END = 8193, 8200

# Diễn giải cấu hình
_V21 = {
    8193: ("địa chỉ Modbus", None),
    8194: ("kiểu khung 485", {0: "8N1", 1: "8E1", 2: "8O1"}),
    8195: ("baud", {0: "1200", 1: "2400", 2: "4800", 3: "9600"}),
    8196: ("kiểu đấu dây", WIRING_NAME),
    8197: ("PT", None),
    8198: ("CT", None),
    8199: ("CT selection", {k: f"{v} A" for k, v in CT_SELECTION_A.items()}),
    8200: ("điện áp định mức thứ cấp", {0: "220V L-N/380V L-L", 1: "57.7V L-N/100V L-L"}),
}
# Firmware v1: 8193..8196 như V2.1; cụm CT lệch 1 ô (8199 = CT, 8200 = CT selection)
_V1 = {**{a: _V21[a] for a in range(8193, 8197)},
       8197: ("?", None), 8198: ("?", None),
       8199: ("CT", None),
       8200: ("CT selection", {k: f"{v} A" for k, v in CT_SELECTION_A.items()})}


# ── Hàm thuần (có test) ──────────────────────────────────────────────────────
def regs_to_ascii(regs) -> str:
    """Mỗi thanh ghi = 2 ký tự (byte cao trước). Bỏ ký tự NUL."""
    return "".join(chr(b) for r in regs for b in ((r >> 8) & 0xFF, r & 0xFF) if b)


def is_version_text(text: str) -> bool:
    """ASCII hợp lệ: không rỗng, chỉ gồm chữ số và dấu '.'."""
    return bool(text) and all(c.isdigit() or c == "." for c in text)


def firmware_info(regs, start: int = FW_START) -> list[tuple]:
    """regs: thanh ghi start..FW_END -> [(tên, (hw_addr, hw_text, hw_ok), (sw_addr, sw_text, sw_ok))]."""
    out = []
    for name, hw, sw in FW_SLOTS:
        h = regs_to_ascii(regs[hw - start: hw - start + 3])
        s = regs_to_ascii(regs[sw - start: sw - start + 3])
        out.append((name, (hw, h, is_version_text(h)), (sw, s, is_version_text(s))))
    return out


def dump_rows(start: int, regs) -> list[tuple]:
    """[(addr, u16, s16, u32, s32)] — u32/s32 ghép với ô kế tiếp (word cao ở địa chỉ thấp); ô cuối: None."""
    rows = []
    for i, v in enumerate(regs):
        if v is None or not isinstance(v, int):
            rows.append((start + i, v, None, None, None))
            continue
        nxt = regs[i + 1] if i + 1 < len(regs) and isinstance(regs[i + 1], int) else None
        u32 = decode_u32(v, nxt) if nxt is not None else None
        s32 = (u32 - (1 << 32) if u32 >= 1 << 31 else u32) if u32 is not None else None
        rows.append((start + i, v, decode_i16(v), u32, s32))
    return rows


def config_rows(regs, start: int = CFG_START) -> list[tuple]:
    """[(addr, raw, diễn giải V2.1, diễn giải v1)]."""
    def fmt(table, a, raw):
        name, m = table[a]
        if raw is None or not isinstance(raw, int):
            return f"{name}: {raw}"
        return f"{name} = {m.get(raw, f'{raw} (ngoài miền)')}" if m else f"{name} = {raw}"
    return [(start + i, raw, fmt(_V21, start + i, raw), fmt(_V1, start + i, raw)) for i, raw in enumerate(regs)]


def phase_ratios(data: dict, meter: str) -> dict:
    g = lambda k: data.get(f"{k}_{meter}")
    if "P_A" in METER_REGISTERS[meter]:
        return {ph: power_ratio(g(f"V_{ph}"), g(f"I_{ph}"), g(f"PF_{ph}"), g(f"P_{ph}")) for ph in "ABC"}
    return {"total": power_ratio_total([g(f"V_{p}") for p in "ABC"], [g(f"I_{p}") for p in "ABC"],
                                       g("PF_total"), g("P_total"))}


# ── Đọc Modbus (chỉ FC03 / FC04) ─────────────────────────────────────────────
class Probe:
    def __init__(self, port: str, dev: int, baud: int, timeout: float):
        from pymodbus.client import ModbusSerialClient
        self.dev = dev
        self.c = ModbusSerialClient(port=port, baudrate=baud, parity="N", stopbits=1, bytesize=8,
                                    timeout=timeout, retries=1)
        if not self.c.connect():
            sys.exit(f"Không mở được {port} (app đang chạy?)")

    def read(self, fc: int, addr: int, count: int):
        """-> list thanh ghi | 'E<mã>' (đồng hồ trả lỗi) | 'NR' (không phản hồi)."""
        from pymodbus.exceptions import ModbusIOException
        fn = self.c.read_input_registers if fc == 4 else self.c.read_holding_registers
        try:
            r = fn(address=addr, count=count, device_id=self.dev)
        except ModbusIOException:
            return "NR"
        if r.isError():
            return f"E{getattr(r, 'exception_code', '?')}"
        return list(r.registers)

    def read_range(self, fc: int, start: int, end: int) -> list:
        """Đọc 1 lệnh; lỗi -> đọc từng ô (ô lỗi ghi 'E2' / 'NR')."""
        regs = self.read(fc, start, end - start + 1)
        if isinstance(regs, list):
            return regs
        out = []
        for a in range(start, end + 1):
            v = self.read(fc, a, 1)
            out.append(v[0] if isinstance(v, list) else v)
        return out

    def close(self):
        self.c.close()


def _fmt(v, nd=3):
    return "-" if v is None else (f"{v:.{nd}f}" if isinstance(v, float) else str(v))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Chẩn đoán đồng hồ HYFW (CHỈ ĐỌC). Đóng app trước khi chạy.")
    ap.add_argument("--port", required=True)
    ap.add_argument("--id", type=int, default=1, help="địa chỉ Modbus (device_id)")
    ap.add_argument("--meter", choices=sorted(METER_REGISTERS), help="bảng thanh ghi dùng để giải mã")
    ap.add_argument("--repeat", type=int, default=1, help="số lần đọc (cách nhau 1 s) cho min/max")
    ap.add_argument("--baud", type=int, default=9600)
    ap.add_argument("--timeout", type=float, default=0.5)
    a = ap.parse_args(argv)

    p = Probe(a.port, a.id, a.baud, a.timeout)
    try:
        print(f"== Đồng hồ {a.port} id={a.id} (chỉ đọc)")

        # a) Firmware
        fw = p.read_range(4, FW_START, FW_END)
        print("\n-- a) Firmware (FC04 4148..4161)")
        if all(not isinstance(v, int) for v in fw):
            print("   không hỗ trợ:", fw[0])
        else:
            fw = [v if isinstance(v, int) else 0 for v in fw]
            for name, (ha, h, hok), (sa, s, sok) in firmware_info(fw):
                print(f"   [{name}] phần cứng @{ha}: {h!r:12} {'✓ ASCII hợp lệ' if hok else '✗'}   "
                      f"phần mềm @{sa}: {s!r:12} {'✓ ASCII hợp lệ' if sok else '✗'}")

        # b) Cấu hình
        print("\n-- b) Cấu hình FC03 8193..8200")
        print(f"   {'addr':>5} | {'thô':>6} | {'theo manual V2.1':38} | theo firmware v1 (lệch 1 ô)")
        for addr, raw, v21, v1 in config_rows(p.read_range(3, CFG_START, CFG_END)):
            print(f"   {addr:5} | {str(raw):>6} | {v21:38} | {v1}")

        # c) Dump thô
        print(f"\n-- c) Dump FC04 {DUMP_START}..{DUMP_END}")
        dump = p.read_range(4, DUMP_START, DUMP_END)
        print(f"   {'addr':>5} | {'u16':>6} | {'s16':>6} | {'u32 (+ô sau)':>12} | {'s32':>12}")
        for addr, u16, s16, u32, s32 in dump_rows(DUMP_START, dump):
            print(f"   {addr:5} | {str(u16):>6} | {_fmt(s16):>6} | {_fmt(u32):>12} | {_fmt(s32):>12}")

        # d) Giải mã
        meter = a.meter
        if not meter:
            probe = p.read(4, PRIMARY_START, 2)
            meter = "HEATER_T0" if isinstance(probe, list) else "AIR_HEATER"
            print(f"\n   (không truyền --meter: vùng {PRIMARY_START} -> {probe if not isinstance(probe, list) else 'OK'}"
                  f" -> dùng bảng {meter})")
        start, count = METER_BLOCK.get(meter, (PRIMARY_START, PRIMARY_COUNT))

        samples, dumps = [], []
        for n in range(max(1, a.repeat)):
            if n:
                time.sleep(1.0)
                dumps.append(p.read_range(4, DUMP_START, DUMP_END))
            regs = p.read(4, start, count)
            if not isinstance(regs, list):
                print(f"   lần {n + 1}: đọc {start}x{count} lỗi {regs}")
                continue
            samples.append(decode_block(regs, start, METER_REGISTERS[meter], meter))
        if not samples:
            return 1

        last = samples[-1]
        print(f"\n-- d) Giải mã theo bảng {meter} ({start}..{start + count - 1})")
        for k, v in last.items():
            print(f"   {k:24} = {_fmt(v)}")
        for ph, k in phase_ratios(last, meter).items():
            print(f"   k pha {ph:5} = {_fmt(k, 2)}" + ("" if k is not None else "  (I ≤ 1 A hoặc |PF| < 0.1)"))

        # e) min/max
        if len(samples) > 1:
            print(f"\n-- e) {len(samples)} lần đọc, cách nhau 1 s: min / max")
            for k in last:
                vals = [s[k] for s in samples if s.get(k) is not None]
                if vals:
                    flag = "  <- thay đổi" if min(vals) != max(vals) else ""
                    print(f"   {k:24} {min(vals):>12.3f} {max(vals):>12.3f}{flag}")
            all_dumps = [dump] + dumps
            changed = [DUMP_START + i for i in range(len(dump))
                       if len({d[i] for d in all_dumps if i < len(d)}) > 1]
            print("   thanh ghi thô 4096..4163 có thay đổi:", changed or "không có")
        return 0
    finally:
        p.close()


if __name__ == "__main__":
    sys.exit(main())
