"""Detect method-name collisions between StrikeMachine and its mixins.

With ``class StrikeMachine(QMainWindow, MixinA, MixinB)`` a method defined
in the class body wins over every mixin, and among mixins the one listed
first wins *silently*.  This script parses the source with ``ast`` (no
import, no Qt needed) and reports:

  1. names defined more than once inside the same class body
     (the later ``def`` silently replaces the earlier one);
  2. names defined in more than one place among StrikeMachine + its mixins;
  3. mixin methods named like a QMainWindow attribute (changeEvent, ...)
     while the mixin is listed after the Qt base -> Qt wins, mixin never
     runs.  Mixins must therefore come BEFORE QMainWindow in the bases.

Usage:
    python scripts/check_mixins.py              # auto-detect main window file
    python scripts/check_mixins.py path/to/file.py

Exit code 0 = no collision, 1 = collision found, 2 = class not found.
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

    # Collect every class defined in the mixins package.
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

    # Order matters: main class first, then mixins in base order (= MRO).
    owners = [(MAIN_CLASS, main_file, main_cls)] + [
        (m, mixin_defs[m][0], mixin_defs[m][1]) for m in used_mixins
    ]

    # 1. duplicates inside one class body
    for owner, path, cls in owners:
        seen: dict[str, list[int]] = defaultdict(list)
        for name, line in _methods(cls):
            seen[name].append(line)
        for name, lines in seen.items():
            if len(lines) > 1:
                problems += 1
                print(f"[DUP-IN-CLASS] {owner}.{name} defined at lines "
                      f"{lines} in {rel(path)} -> last one wins")

    # 2. collisions across main class + mixins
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

    # 3. Qt names.  A mixin listed AFTER a Qt base is shadowed by Qt for
    #    every name Qt also defines (e.g. changeEvent never runs).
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
