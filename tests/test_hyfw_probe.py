"""Test các hàm thuần của scripts/hyfw_probe.py (không mở cổng thật)."""
import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parent.parent / "scripts" / "hyfw_probe.py"
_spec = importlib.util.spec_from_file_location("hyfw_probe", _PATH)
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


def _ascii_regs(text: str) -> list:
    b = text.encode("ascii")
    b += b"\0" * (len(b) % 2)
    return [(b[i] << 8) | b[i + 1] for i in range(0, len(b), 2)]


def test_regs_to_ascii():
    assert probe.regs_to_ascii([0x312E, 0x302E, 0x3000]) == "1.0.0"
    assert probe.regs_to_ascii(_ascii_regs("4.2.1")) == "4.2.1"
    assert probe.is_version_text("2.0.0")
    assert not probe.is_version_text("")
    assert not probe.is_version_text(probe.regs_to_ascii([65046, 65046, 65046]))


def test_firmware_info_v1_and_v2_slots():
    # AIR_HEATER (v1) đọc thật: 4148..4161
    v1 = [7150, 9920, 65513, 65046, 65046, 65046, 65046, 0, 12590, 12334, 12288, 13358, 12334, 12288]
    (n2, hw2, sw2), (n1, hw1, sw1) = probe.firmware_info(v1)
    assert (n2, hw2[2], sw2[2]) == ("v2", False, False)
    assert (n1, hw1[1], hw1[2], sw1[1], sw1[2]) == ("v1", "1.0.0", True, "4.0.0", True)
    # HEATER_T0 (v2): 4148..4153 = "2.0.0" / "4.2.1"
    v2 = [12846, 12334, 12288, 13358, 12846, 12544] + [0] * 8
    (_, hw2, sw2), (_, hw1, _) = probe.firmware_info(v2)
    assert (hw2[1], hw2[2], sw2[1], sw2[2]) == ("2.0.0", True, "4.2.1", True)
    assert hw1[2] is False


def test_dump_rows():
    rows = probe.dump_rows(4123, [65535, 65290, 437, "E2"])
    assert rows[0] == (4123, 65535, -1, 0xFFFFFF0A, -246)          # P_C = -2.46 kW
    assert rows[1][:3] == (4124, 65290, -246)
    assert rows[2][3] is None                                       # ô sau lỗi -> không ghép
    assert rows[3] == (4126, "E2", None, None, None)


def test_config_rows_v1_interpretation():
    rows = probe.config_rows([101, 0, 3, 0, 3, 0, 1, 2])             # AIR_HEATER đọc thật 8193..8200
    by = {r[0]: r for r in rows}
    assert "CT selection = 80 A" in by[8199][2]                     # V2.1 hiểu sai
    assert "CT selection = 150 A" in by[8200][3]                    # v1: đúng Excel
    assert "ngoài miền" in by[8200][2]


def test_phase_ratios():
    d = {"V_A_AIR_HEATER": 230.0, "I_A_AIR_HEATER": 15.7, "PF_A_AIR_HEATER": 1.0, "P_A_AIR_HEATER": 3.611}
    k = probe.phase_ratios(d, "AIR_HEATER")
    assert k["A"] == pytest.approx(1.0, abs=0.01) and k["B"] is None


def test_script_has_no_write_calls():
    src = _PATH.read_text(encoding="utf-8")
    assert "write_" not in src.replace("# ĐÓNG", "")
