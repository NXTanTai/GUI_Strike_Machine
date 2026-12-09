"""
Toàn bộ logic khởi động nằm trong strike_machine/app.py.
"""
# .venv\Scripts\python.exe -m PyInstaller --noconfirm "packaging/Strike Machine App.spec"
# .venv\Scripts\python.exe -m PyInstaller --noconfirm packaging/cmd.spec
from strike_machine.app import run

if __name__ == "__main__":
    run()
