"""Test giải mã vùng dữ liệu đồng hồ HYFW (strike_machine/rs485/hyfw_reader.py):
HEATER_T0 vùng Primary 5376+, AIR_HEATER (firmware v1) vùng 4096+."""
import pytest

from strike_machine.rs485.hyfw_reader import (
    METER_BLOCK, METER_REGISTERS, PRIMARY_COUNT, PRIMARY_START, angle_note, decode_block,
)


def _regs(values: dict) -> list:
    """values: {address: (kiểu, giá trị thô)} -> list thanh ghi 5376..5454."""
    regs = [0] * PRIMARY_COUNT
    for addr, (dtype, raw) in values.items():
        i = addr - PRIMARY_START
        if dtype in ("u32", "s32"):
            raw &= 0xFFFFFFFF
            regs[i], regs[i + 1] = raw >> 16, raw & 0xFFFF      # word cao ở địa chỉ thấp
        else:
            regs[i] = raw & 0xFFFF
    return regs


RAW = {
    5376: ("u32", 23012),      # V_A 230.12 V
    5378: ("u32", 23050),
    5380: ("u32", 22990),
    5394: ("u32", 123456),     # I_A 123.456 A (> 65535 -> cần word cao)
    5396: ("u32", 5000),
    5398: ("u32", 0),
    5404: ("s32", 28390),      # P_A 28.39 kW
    5406: ("s32", -1150),      # P_B -1.15 kW (CT ngược)
    5408: ("s32", 0),
    5410: ("s32", -100000),    # P_total -100 kW
    5426: ("u32", 85000),      # S_total 85 kVA
    5428: ("s16", 998),        # PF_A 0.998
    5429: ("s16", -500),       # PF_B -0.5
    5430: ("s16", 0),
    5431: ("s16", -987),       # PF_total -0.987
    5432: ("u16", 5000),       # 50.00 Hz
    5434: ("u16", 1234),       # 12.34
}


def test_primary_count():
    assert PRIMARY_START == 5376 and PRIMARY_COUNT == 79


def test_block_covers_table():
    """Mọi thanh ghi trong bảng phải nằm trọn trong vùng đọc 1 lệnh của đồng hồ đó."""
    for name, table in METER_REGISTERS.items():
        start, count = METER_BLOCK.get(name, (PRIMARY_START, PRIMARY_COUNT))
        for key, (addr, dtype, _) in table.items():
            width = 2 if dtype in ("u32", "s32") else 1
            assert start <= addr and addr + width <= start + count, (name, key)


# AIR_HEATER (firmware v1): thanh ghi khác 0 đọc thật 4096..4147 ngày 2026-12-14,
# CT pha C kẹp chung dây C heater T0 (T0 đo I_C = 22.769 A). Đầu áp V_C lệch pha với
# dòng (~120°) nên P_C âm, PF_C ≈ -0.49 — dùng để kiểm tra giải mã số âm.
AIR_REAL = {4096: 22016, 4097: 21998, 4098: 22003, 4099: 22006, 4100: 1187,
            4102: 38117, 4104: 38106, 4106: 38121, 4108: 38115,
            4114: 22812, 4116: 7604, 4118: 5533,
            4123: 65535, 4124: 65290, 4125: 65535, 4126: 65290,
            4132: 437, 4134: 437, 4140: 502, 4142: 502,
            4145: 65045, 4146: 65046, 4147: 5006}


def test_decode_air_heater_real():
    start, count = METER_BLOCK["AIR_HEATER"]
    assert (start, count) == (4096, 52)
    regs = [AIR_REAL.get(start + i, 0) for i in range(count)]
    d = decode_block(regs, start, METER_REGISTERS["AIR_HEATER"], "AIR_HEATER")
    assert set(d) == {f"{k}_AIR_HEATER" for k in (
        "V_A", "V_B", "V_C", "I_A", "I_B", "I_C",
        "P_A", "P_B", "P_C", "P_total", "PF_A", "PF_B", "PF_C", "Hz")}
    assert d["V_A_AIR_HEATER"] == pytest.approx(220.16)
    assert d["V_C_AIR_HEATER"] == pytest.approx(220.03)
    assert d["I_A_AIR_HEATER"] == 0 and d["I_B_AIR_HEATER"] == 0
    assert d["I_C_AIR_HEATER"] == pytest.approx(22.812)          # ≈ I_C của T0
    assert d["P_C_AIR_HEATER"] == pytest.approx(-2.46)
    assert d["P_total_AIR_HEATER"] == pytest.approx(-2.46)
    assert d["PF_C_AIR_HEATER"] == pytest.approx(-0.491)
    assert d["Hz_AIR_HEATER"] == pytest.approx(50.06)


def test_decode_air_heater_u32_high_word():
    start, count = METER_BLOCK["AIR_HEATER"]
    regs = [0] * count
    regs[4109 - start], regs[4110 - start] = 123456 >> 16, 123456 & 0xFFFF   # I_A 123.456 A
    d = decode_block(regs, start, METER_REGISTERS["AIR_HEATER"], "AIR_HEATER")
    assert d["I_A_AIR_HEATER"] == pytest.approx(123.456)


def test_decode_heater_t0():
    d = decode_block(_regs(RAW), PRIMARY_START, METER_REGISTERS["HEATER_T0"], "HEATER_T0")
    assert set(d) == {f"{k}_HEATER_T0" for k in (
        "V_A", "V_B", "V_C", "I_A", "I_B", "I_C",
        "P_total", "S_total", "PF_total", "Hz", "I_imbalance")}
    assert d["V_C_HEATER_T0"] == pytest.approx(229.90)
    assert d["P_total_HEATER_T0"] == pytest.approx(-100.0)
    assert d["S_total_HEATER_T0"] == pytest.approx(85.0)
    assert d["PF_total_HEATER_T0"] == pytest.approx(-0.987)
    assert d["I_imbalance_HEATER_T0"] == pytest.approx(12.34)


@pytest.mark.parametrize("deg, note", [
    (0, "đúng"), (359, "đúng"), (15, "đúng"),
    (180, "CT lắp ngược?"), (175, "CT lắp ngược?"),
    (120, "CT nhầm pha?"), (240, "CT nhầm pha?"),
    (60, "bất thường"),
])
def test_angle_note(deg, note):
    assert angle_note(deg) == note
