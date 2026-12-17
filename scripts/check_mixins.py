"""Kiểm tra trùng tên method giữa StrikeMachine và các mixin.

Khi trùng tên, Python âm thầm chọn class đứng trước trong MRO. Script đọc source bằng ast
(không cần Qt) và báo:
  1. tên khai báo nhiều lần trong cùng 1 class (def sau đè def trước);
  2. tên có ở nhiều nơi trong StrikeMachine + mixin;
  3. method mixin trùng tên của QMainWindow (changeEvent, ...) mà mixin đứng sau Qt
     -> không bao giờ chạy, nên mixin phải đứng TRƯỚC QMainWindow.

python scripts/check_mixins.py                  # tự tìm file cửa sổ chính
python scripts/check_mixins.py path/to/file.py

Mã thoát: 0 = không trùng, 1 = có trùng, 2 = không tìm thấy class.
"""
from __future__ import annotations

import ast
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CANDIDATES = [
    ROOT / "strike_machine" / "ui" / "main_window.py",
    ROOT / "source_edited.py",
]
MIXIN_DIR = ROOT / "strike_machine" / "ui" / "mixins"
MAIN_CLASS = "StrikeMachine"


def _methods(cls: ast.ClassDef) -> list[tuple[str, int]]:
    return [
        (node.name, node.lineno)
        for node in cls.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def _classes(path: Path) -> dict[str, ast.ClassDef]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}


def _qt_names() -> set[str] | None:
    try:
        from PySide6.QtWidgets import QMainWindow
    except Exception:
        return None
    return set(dir(QMainWindow))


def _base_name(expr: ast.expr) -> str:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        return expr.attr
    return ast.unparse(expr)


def main(argv: list[str]) -> int:
    if len(argv) > 1:
        main_file = Path(argv[1]).resolve()
    else:
        main_file = next((p for p in CANDIDATES if p.exists()), None)
        if main_file is None:
            print("ERROR: main window file not found")
            return 2

    main_classes = _classes(main_file)
    if MAIN_CLASS not in main_classes:
        print(f"ERROR: class {MAIN_CLASS} not found in {main_file}")
        return 2
    main_cls = main_classes[MAIN_CLASS]

    # Gom mọi class trong package mixins
    mixin_defs: dict[str, tuple[Path, ast.ClassDef]] = {}
    if MIXIN_DIR.is_dir():
        for f in sorted(MIXIN_DIR.glob("*.py")):
            for name, cls in _classes(f).items():
                mixin_defs[name] = (f, cls)

    bases = [_base_name(b) for b in main_cls.bases]
    used_mixins = [b for b in bases if b in mixin_defs]
    unused = sorted(set(mixin_defs) - set(used_mixins))

    rel = lambda p: p.relative_to(ROOT).as_posix()  # noqa: E731
    print(f"Main class : {MAIN_CLASS} in {rel(main_file)}")
    print(f"Bases (MRO order): {', '.join(bases) or '-'}")
    print(f"Mixins found: {len(mixin_defs)}, used: {len(used_mixins)}")

    problems = 0

    # Đúng thứ tự MRO: class chính trước, rồi tới các mixin
    owners = [(MAIN_CLASS, main_file, main_cls)] + [
        (m, mixin_defs[m][0], mixin_defs[m][1]) for m in used_mixins
    ]

    # 1. Trùng trong cùng 1 class
    for owner, path, cls in owners:
        seen: dict[str, list[int]] = defaultdict(list)
        for name, line in _methods(cls):
            seen[name].append(line)
        for name, lines in seen.items():
            if len(lines) > 1:
                problems += 1
                print(f"[DUP-IN-CLASS] {owner}.{name} defined at lines "
                      f"{lines} in {rel(path)} -> last one wins")

    # 2. Trùng giữa class chính và các mixin
    where: dict[str, list[str]] = defaultdict(list)
    for owner, path, cls in owners:
        for name in dict.fromkeys(n for n, _ in _methods(cls)):
            where[name].append(owner)
    for name, owner_list in sorted(where.items()):
        if len(owner_list) > 1:
            problems += 1
            print(f"[COLLISION] {name}: {' > '.join(owner_list)} "
                  f"(winner: {owner_list[0]})")

    for name in unused:
        print(f"[WARN] mixin {name} ({rel(mixin_defs[name][0])}) "
              f"is not a base of {MAIN_CLASS}")

    # 3. Trùng tên Qt: mixin đứng SAU lớp Qt thì bị Qt che mất
    qt_names = _qt_names()
    if qt_names is None:
        print("[INFO] PySide6 not importable - Qt name check skipped")
    else:
        qt_pos = next((i for i, b in enumerate(bases) if b not in mixin_defs), len(bases))
        for i, b in enumerate(bases):
            if b not in mixin_defs:
                continue
            path, cls = mixin_defs[b]
            for name, line in _methods(cls):
                if name not in qt_names:
                    continue
                if i > qt_pos:
                    problems += 1
                    print(f"[SHADOWED-BY-QT] {b}.{name} ({rel(path)}:{line}) "
                          f"is listed after {bases[qt_pos]} -> never called")
                else:
                    print(f"[INFO] {b}.{name} overrides Qt (mixin before Qt: OK)")

    print(f"Methods in {MAIN_CLASS} body: {len(_methods(main_cls))}")
    print("OK - no collision" if problems == 0 else f"FOUND {problems} problem(s)")
    return 0 if problems == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
