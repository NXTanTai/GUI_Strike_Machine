"""Hằng số cấp module của cửa sổ chính (chuyển nguyên văn từ main_window.py).

Tách riêng để các mixin dùng chung mà không import vòng qua main_window.
"""


EXCEL_PASSWORD = 'tl@12345'


PLC_STRING_MAX_CHARS = 254 


EXPECTED_ROW_NAMES = [
    "Cycle Setting",
    "Oil Start time",
    "Oil End time",
    "Air Filling time",
    "Air Holding time",
    "Air Bleeding time",
    "Pressure Setting",
    "Temperature Setting",
    "High Alarm Value",
    "Low Alarm Value",
    "Offset Front",
    "Offset Mid",
    "Offset End",
]


SPINBOX_PLC_MAP = {
    # ── Group A ───────────────────────────────────────────────────────────────
    "pressure_sv_a_5":  ("P1_PressureSetting",  None),
    "pressure_sv_a_6":  ("P1_Air_FillingTime",  "sec_to_msec"),
    "pressure_sv_a_7":  ("P1_Air_HoldingTime",  "sec_to_msec"),
    "pressure_sv_a_8":  ("P1_Air_ReleaseTime",  "sec_to_msec"),
    "pressure_sv_a_9":  ("P1_Oil_Start_Time",   "sec_to_msec"),
    "pressure_sv_a_10": ("P1_Oil_End_Time",      "sec_to_msec"),
    "pressure_sv_a_11": ("P1_CountTimes",        None),
 
    # ── Group B ───────────────────────────────────────────────────────────────
    "pressure_sv_b_5":  ("P2_PressureSetting",  None),
    "pressure_sv_b_6":  ("P2_Air_FillingTime",  "sec_to_msec"),
    "pressure_sv_b_7":  ("P2_Air_HoldingTime",  "sec_to_msec"),
    "pressure_sv_b_8":  ("P2_Air_ReleaseTime",  "sec_to_msec"),
    "pressure_sv_b_9":  ("P2_Oil_Start_Time",   "sec_to_msec"),
    "pressure_sv_b_10": ("P2_Oil_End_Time",      "sec_to_msec"),
    "pressure_sv_b_11": ("P2_CountTimes",        None),
 
    # ── Group C ───────────────────────────────────────────────────────────────
    "pressure_sv_c_5":  ("P3_PressureSetting",  None),
    "pressure_sv_c_6":  ("P3_Air_FillingTime",  "sec_to_msec"),
    "pressure_sv_c_7":  ("P3_Air_HoldingTime",  "sec_to_msec"),
    "pressure_sv_c_8":  ("P3_Air_ReleaseTime",  "sec_to_msec"),
    "pressure_sv_c_9":  ("P3_Oil_Start_Time",   "sec_to_msec"),
    "pressure_sv_c_10": ("P3_Oil_End_Time",      "sec_to_msec"),
    "pressure_sv_c_11": ("P3_CountTimes",        None),
 
    # ── Temperature SV ────────────────────────────────────────────────────────
    "t0_sv":            ("T0_TemperatureSetting", "fah_to_cel"),
 
    # ── High Alarm ────────────────────────────────────────────────────────────
    "t0_h_alm_value":   ("T0_TempLimitHIGH",    "fah_to_cel"),
    "at_h_alm_value":   ("P1_TempLimitHIGH",    "fah_to_cel"),
    "bt_h_alm_value":   ("P2_TempLimitHIGH",    "fah_to_cel"),
    "ct_h_alm_value":   ("P3_TempLimitHIGH",    "fah_to_cel"),
 
    # ── Low Alarm ─────────────────────────────────────────────────────────────
    "t0_l_alm_value":   ("T0_TempLimitLOW",     "fah_to_cel"),
    "at_l_alm_value":   ("P1_TempLimitLOW",     "fah_to_cel"),
    "bt_l_alm_value":   ("P2_TempLimitLOW",     "fah_to_cel"),
    "ct_l_alm_value":   ("P3_TempLimitLOW",     "fah_to_cel"),
 
    # ── Offset ────────────────────────────────────────────────────────────────
    "t0_offset_value":      ("T0_TempOffset",   "fah_to_cel"),
    "at_t1_offset_value":   ("P1_Temp1Offset",  "fah_to_cel"),
    "at_t2_offset_value":   ("P1_Temp2Offset",  "fah_to_cel"),
    "at_t3_offset_value":   ("P1_Temp3Offset",  "fah_to_cel"),
    "bt_t1_offset_value":   ("P2_Temp1Offset",  "fah_to_cel"),
    "bt_t2_offset_value":   ("P2_Temp2Offset",  "fah_to_cel"),
    "bt_t3_offset_value":   ("P2_Temp3Offset",  "fah_to_cel"),
    "ct_t1_offset_value":   ("P3_Temp1Offset",  "fah_to_cel"),
    "ct_t2_offset_value":   ("P3_Temp2Offset",  "fah_to_cel"),
    "ct_t3_offset_value":   ("P3_Temp3Offset",  "fah_to_cel"),

    # ── Tube (heater) limit ───────────────────────────────────────────────────
    "at_tube_sv":           ("P1_TempLimitHeater", "fah_to_cel"),
    "bt_tube_sv":           ("P2_TempLimitHeater", "fah_to_cel"),
    "ct_tube_sv":           ("P3_TempLimitHeater", "fah_to_cel"),
}


TEMP_SV_MIRROR = {
    "pressure_sv_a_1": ("P1_TemperatureSetting", "at_sv"),
    "pressure_sv_b_1": ("P2_TemperatureSetting", "bt_sv"),
    "pressure_sv_c_1": ("P3_TemperatureSetting", "ct_sv"),
}


TEMP_SV_REVERSE_MIRROR = {
    "at_sv": "pressure_sv_a_1",
    "bt_sv": "pressure_sv_b_1",
    "ct_sv": "pressure_sv_c_1",
}


CLEAR_GROUP_CONFIG = {
    "A": {"guard_widgets": ("refuel_btn_a","vacuum_btn_a","heat_btn_a"),
          "pressure_sv_obj": "pressure_a_sv_obj", "temp_sv_index": 1,
          "list_import": "list_for_import_a", "plc_prefix": "P1"},
    "B": {"guard_widgets": ("refuel_btn_b","vacuum_btn_b","heat_btn_b"),
          "pressure_sv_obj": "pressure_b_sv_obj", "temp_sv_index": 2,
          "list_import": "list_for_import_b", "plc_prefix": "P2"},
    "C": {"guard_widgets": ("refuel_btn_c","vacuum_btn_c","heat_btn_c"),
          "pressure_sv_obj": "pressure_c_sv_obj", "temp_sv_index": 3,
          "list_import": "list_for_import_c", "plc_prefix": "P3"},
}


CLEAR_GROUP_PLC_TAGS = (
    "CountTimes", "Oil_Start_Time", "Oil_End_Time", "Air_FillingTime",
    "Air_HoldingTime", "Air_ReleaseTime", "PressureSetting", "TemperatureSetting",
)


ALARM_ERROR   = "Error"


ALARM_WARNING = "Warning"


ALARM_TYPE_COLORS = {
    ALARM_ERROR:   "#DC2626",
    ALARM_WARNING: "#D9C706",
}
