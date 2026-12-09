"""Sinh lại các file tự động của giao diện (KHÔNG sửa tay các file này).

    python scripts/build_ui.py            # .ui -> main_window_ui.py  +  .ts -> .qm
    python scripts/build_ui.py --rcc      # thêm: .qrc -> *_rc.py
    python scripts/build_ui.py --ts       # thêm: cập nhật .ts từ .ui (pyside6-lupdate)
    python scripts/build_ui.py --all      # tất cả
    python scripts/build_ui.py --dry-run  # chỉ in lệnh, không chạy

Nguồn / đích:
    forms/tech_link_theme_edited.ui -> strike_machine/ui/generated/main_window_ui.py
                                   (uic -g python --from-imports → "from . import icon_rc")
    <include> trong .ui (*.qrc) -> strike_machine/ui/generated/<tên qrc viết thường>_rc.py
                                   (đường dẫn qrc tương đối tính từ thư mục chứa .ui;
                                    file qrc nằm ngoài repo → thiếu thì bỏ qua + cảnh báo)
    translations/tech_link_theme_{en,vn,cn}.ts -> translations/tech_link_theme_{en,vn,cn}.qm

Dùng uic / rcc / lrelease / lupdate đi kèm PySide6 đang cài (.venv) để đúng phiên bản
Qt mà app chạy (xem requirements.txt: PySide6 6.11).
"""
import argparse
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI_FILE = ROOT / "forms" / "tech_link_theme_edited.ui"
GEN_DIR = ROOT / "strike_machine" / "ui" / "generated"
UI_OUT = GEN_DIR / "main_window_ui.py"
TS_FILES = [ROOT / "translations" / f"tech_link_theme_{lang}.ts" for lang in ("en", "vn", "cn")]


def qt_tool(name: str) -> str:
    """Đường dẫn tool Qt đi kèm PySide6 (uic, rcc, lrelease, lupdate)."""
    import PySide6
    pkg = Path(PySide6.__file__).resolve().parent
    for cand in (pkg / f"{name}.exe", pkg / name, pkg / "Qt" / "libexec" / name):
        if cand.is_file():
            return str(cand)
    found = shutil.which(f"pyside6-{name}")
    if found:
        return found
    sys.exit(f"[build_ui] Không tìm thấy tool '{name}' trong {pkg}")


def run(cmd: list, dry: bool) -> None:
    shown = " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd)
    print(">", shown)
    if not dry:
        subprocess.run([str(c) for c in cmd], check=True, cwd=ROOT)


def qrc_includes(ui_file: Path) -> list[Path]:
    """Các file .qrc mà .ui include (thẻ <resources><include location=...>)."""
    root = ET.parse(ui_file).getroot()
    out = []
    for inc in root.iter("include"):
        loc = inc.get("location")
        if loc and loc.lower().endswith(".qrc"):
            out.append((ui_file.parent / loc).resolve())
    return out


def build_ui(dry: bool) -> None:
    run([qt_tool("uic"), "-g", "python", "--from-imports", UI_FILE, "-o", UI_OUT], dry)


def build_rcc(dry: bool) -> int:
    missing = 0
    for qrc in qrc_includes(UI_FILE):
        out = GEN_DIR / f"{qrc.stem.lower()}_rc.py"
        if not qrc.is_file():
            print(f"[build_ui] CẢNH BÁO: không thấy {qrc} -> giữ nguyên {out.name}")
            missing += 1
            continue
        run([qt_tool("rcc"), "-g", "python", qrc, "-o", out], dry)
    return missing


def build_ts(dry: bool) -> None:
    for ts in TS_FILES:
        run([qt_tool("lupdate"), UI_FILE, "-ts", ts], dry)


def build_qm(dry: bool) -> None:
    for ts in TS_FILES:
        if ts.is_file():
            run([qt_tool("lrelease"), ts, "-qm", ts.with_suffix(".qm")], dry)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rcc", action="store_true", help="sinh lại *_rc.py từ các .qrc")
    ap.add_argument("--ts", action="store_true", help="cập nhật .ts từ .ui (lupdate) trước khi lrelease")
    ap.add_argument("--all", action="store_true", help="= --rcc --ts")
    ap.add_argument("--no-ui", action="store_true", help="bỏ qua uic")
    ap.add_argument("--no-qm", action="store_true", help="bỏ qua lrelease")
    ap.add_argument("--dry-run", action="store_true", help="chỉ in lệnh")
    a = ap.parse_args()
    dry = a.dry_run

    if not a.no_ui:
        build_ui(dry)
    missing = build_rcc(dry) if (a.rcc or a.all) else 0
    if a.ts or a.all:
        build_ts(dry)
    if not a.no_qm:
        build_qm(dry)
    print("[build_ui] Xong" + (f" ({missing} qrc không tìm thấy)" if missing else ""))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
