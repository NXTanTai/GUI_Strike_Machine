"""Điểm vào của Strike Machine App (PyInstaller build từ file này).

Toàn bộ logic khởi động nằm trong strike_machine/app.py.
run() phải được gọi trong `if __name__ == "__main__"`: process con của
multiprocessing (web server) import lại file này dưới tên __mp_main__.
"""
from strike_machine.app import run

if __name__ == "__main__":
    run()
