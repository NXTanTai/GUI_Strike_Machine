"""Đường dẫn và cờ cấu hình dùng chung. Chạy bằng .py: thư mục gốc là nơi chứa main.py."""
import os
import sys
from pathlib import Path


BASE_DIR = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent.parent


settings_path = str(BASE_DIR / "settings.ini")


def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS # type: ignore
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)


def get_exe_dir():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    else:
        return Path(__file__).parent.parent


SIMULATE = (get_exe_dir() / "simulate.txt").is_file()

PLC_SIM = (get_exe_dir() / "plcsim.txt").is_file()

# Khi mô phỏng, mọi file của app ghi vào SM_PRD\<tên này>, không lẫn với dữ liệu máy thật
SIM_FOLDER = "Simulation_Data"
