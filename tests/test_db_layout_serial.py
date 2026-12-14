"""Test đọc cấu hình đồng hồ điện (CT_<TÊN>: / COM_<TÊN>:) trong file DB Memory Address."""
import pandas as pd

from strike_machine.plc.db_layout import parse_db_layout

NCOL = 7          # A..G
NROW = 187        # có ô rác G187 = "s"


def _sheet(serial_rows=True, com_t0=5, com_air=6):
    """
    Dựng DataFrame giả (header=None) theo bố cục file 'DB Memory Address Default.xlsx':
      dòng 1-8   : header cũ (IP, Write Time, Offset/Size/Read từng vùng, DB)
      dòng 9-10  : CT_<TÊN>: / COM_<TÊN>:
      dòng 11    : tiêu đề bảng Name / Type / Address
      dòng 12+   : tag; nhãn vùng ở cột E
    """
    rows = [[None] * NCOL for _ in range(NROW)]

    def put(r, c, v):            # r: số dòng Excel (1-based), c: "A".."G"
        rows[r - 1]["ABCDEFG".index(c)] = v

    put(1, "A", "IP:");             put(1, "B", "172.16.100.100"); put(1, "C", "DB1")
    put(2, "A", "Write Time:");     put(2, "B", 100)
    put(3, "A", "Offset Input:");   put(3, "B", 0)
    put(4, "A", "Input Size:");     put(4, "B", 252)
    put(5, "A", "Offset Data:");    put(5, "B", 252)
    put(6, "A", "Data Size:");      put(6, "B", 152)
    put(7, "A", "Offset Error:");   put(7, "B", 404)
    put(8, "A", "Error Size:");     put(8, "B", 256)
    if serial_rows:
        put(9,  "A", "CT_HEATER_T0:");  put(9,  "B", 400); put(9,  "C", "COM_HEATER_T0:");  put(9,  "D", com_t0)
        put(10, "A", "CT_AIR_HEATER:"); put(10, "B", 150); put(10, "C", "COM_AIR_HEATER:"); put(10, "D", com_air)

    put(11, "A", "Name"); put(11, "B", "Type"); put(11, "C", "Address")

    # INPUT 0..252
    put(12, "A", "Start");        put(12, "B", "Bool");  put(12, "C", 0.0); put(12, "E", "Bit_Input")
    put(13, "A", "In_Value");     put(13, "B", "Int");   put(13, "C", 250)
    # ACTUAL 252..404
    put(14, "A", "T0_Current_Temp"); put(14, "B", "Real"); put(14, "C", 252); put(14, "E", "Output")
    put(15, "A", "Out_Last");     put(15, "B", "Real");  put(15, "C", 400)
    # ERROR 404..660
    put(16, "A", "Alarm_Bits");   put(16, "B", "Word");  put(16, "C", 404); put(16, "E", "Alarm")
    put(17, "A", "Alarm_Last");   put(17, "B", "DInt");  put(17, "C", 656)

    put(187, "G", "s")           # ô rác
    return pd.DataFrame(rows)


def test_serial_meters_from_header():
    db = parse_db_layout(_sheet())
    assert db["SERIAL_METERS"] == {
        "HEATER_T0":  {"ct": 400, "port": "COM5"},
        "AIR_HEATER": {"ct": 150, "port": "COM6"},
    }


def test_serial_meters_com_text_and_float():
    db = parse_db_layout(_sheet(com_t0="COM5", com_air=6.0))
    assert db["SERIAL_METERS"]["HEATER_T0"]["port"] == "COM5"
    assert db["SERIAL_METERS"]["AIR_HEATER"]["port"] == "COM6"


def test_serial_meters_missing_rows():
    db = parse_db_layout(_sheet(serial_rows=False))
    assert db["SERIAL_METERS"] == {}


def test_serial_meters_bad_com_ignored():
    db = parse_db_layout(_sheet(com_t0="s"))
    assert db["SERIAL_METERS"]["HEATER_T0"] == {"ct": 400, "port": None}


def test_regions_unchanged():
    for serial_rows in (True, False):
        db = parse_db_layout(_sheet(serial_rows=serial_rows))
        assert (db["offsets_input"], db["input_size"]) == (0, 252)
        assert (db["offsets_data"],  db["data_size"])  == (252, 152)
        assert (db["offsets_error"], db["error_size"]) == (404, 256)
        assert db["DB_TOTAL_BYTES"] == 660
        assert db["db_name"] == 1
        assert db["ip_plc"] == "172.16.100.100"
        assert db["DB_REGIONS"]["INPUT"]  == ["Start", "In_Value"]
        assert db["DB_REGIONS"]["ACTUAL"] == ["T0_Current_Temp", "Out_Last"]
        assert db["DB_REGIONS"]["ERROR"]  == ["Alarm_Bits", "Alarm_Last"]
        assert db["DB_WARNINGS"] == []
