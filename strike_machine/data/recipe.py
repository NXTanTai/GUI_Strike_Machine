"""Recipe / bảng step: logic thuần (không dùng Qt).

Tách từ strike_machine/ui/mixins/recipe.py. Phần UI chỉ đọc text các ô của
bảng list_step rồi gọi các hàm ở đây; nội dung và thứ tự thông báo lỗi giữ
nguyên như trước.

plan = {"A": [(step_no, start_cycle, vals, row), ...], "B": [...]}
       vals theo thứ tự RECIPE_FIELDS, row = dòng trong bảng (0-based).
"""
import hashlib
import json
import os

import pandas as pd

# (cột bảng, tên ô SV, tag PLC, kiểu đổi đơn vị, key JSON, cột Excel, tên log, số lẻ)
#   {g} = a/b, {p} = P1/P2. Ô/tag không có {g} → dùng chung (F.Temp = T0, cả máy 1 giá trị)
RECIPE_FIELDS = (
    (3, "t0_sv",             "T0_TemperatureSetting", "temp", "f_temp_c", "F.Temp (°C)",       "F",     1),
    (4, "{g}t_tube_sv",      "{p}_TempLimitHeater",   "temp", "p_temp_c", "P.Temp (°C)",       "P",     1),
    (5, "pressure_sv_{g}_1", "{p}_TemperatureSetting","temp", "h_temp_c", "H.Temp (°C)",       "H",     1),
    (6, "pressure_sv_{g}_5", "{p}_PressureSetting",   None,   "pressure", "Pressure",          "Pres",  2),
    (7, "pressure_sv_{g}_6", "{p}_Air_FillingTime",   "ms",   "fill_s",   "Filling Time (s)",  "Fill",  1),
    (8, "pressure_sv_{g}_7", "{p}_Air_HoldingTime",   "ms",   "hold_s",   "Holding Time (s)",  "Hold",  1),
    (9, "pressure_sv_{g}_8", "{p}_Air_ReleaseTime",   "ms",   "bleed_s",  "Bleeding Time (s)", "Bleed", 1),
)

STEP_COL_CYCLE = 2            # cột Start Cycle (ngay sau Group)

RECIPE_GROUP_PLC = {"A": "P1", "B": "P2"}


def is_global(f) -> bool:
    """Field dùng chung cho mọi group (ô SV không có {g})."""
    return "{g}" not in f[1]


# ── Parse + kiểm tra bảng step ───────────────────────────────────────────────
def parse_step_rows(rows, limit_of, header_of,
                    fields=RECIPE_FIELDS, groups=RECIPE_GROUP_PLC):
    """Kiểm tra các dòng của bảng step. Trả về (plan, errors).

    rows      : iterable (row, step_no, group_text, start_text, value_texts)
                - step_no None = dòng không thuộc step nào
                - start_text / value_texts[i]: text của ô, None nếu ô trống
    limit_of  : (field, group) -> (min, max) của ô SV tương ứng
    header_of : cột -> text tiêu đề cột (None nếu không có)
    """
    plan: dict = {}
    errors: list = []
    seen = set()
    for r, step_no, group_text, start_text, value_texts in rows:
        g = group_text.replace("Group", "").strip().upper()
        if step_no is None or g not in groups:
            errors.append(f"Row {r + 1}: invalid step / group")
            continue
        if (step_no, g) in seen:
            errors.append(f"Step {step_no}: Group {g} appears twice")
            continue
        seen.add((step_no, g))
        try:
            start = int(float(start_text))
            vals = tuple(float(t) for t in value_texts)
        except Exception:
            errors.append(f"Step {step_no} - Group {g}: invalid number")
            continue
        for f, v in zip(fields, vals):
            col = f[0]
            lo, hi = limit_of(f, g)
            if not (lo <= v <= hi):
                hdr = header_of(col)
                name = hdr.rstrip(".") if hdr is not None else f"col {col}"
                errors.append(f"Step {step_no} - Group {g}: {name} = {v:g} "
                              f"out of range [{lo:g} .. {hi:g}]")
        plan.setdefault(g, []).append((step_no, start, vals, r))

    errors += check_plan_order(plan)
    return plan, errors


def check_plan_order(plan: dict) -> list:
    """Sắp step của từng group (tại chỗ) và kiểm tra Start Cycle:
    step đầu phải bắt đầu ở cycle 0, các step sau tăng dần."""
    errors = []
    for g, steps in plan.items():
        steps.sort(key=lambda st: st[0])
        if steps[0][1] != 0:
            errors.append(f"Group {g}: first step (Step {steps[0][0]}) must start at cycle 0")
        for prev, cur in zip(steps, steps[1:]):
            if cur[1] <= prev[1]:
                errors.append(f"Group {g}: Step {cur[0]} start cycle ({cur[1]}) "
                              f"must be greater than Step {prev[0]} ({prev[1]})")
    return errors


# ── Kiểm tra chu kỳ ──────────────────────────────────────────────────────────
def check_count_times(plan: dict, count_mode_of, count_of, only_group=None) -> list:
    """Group chạy theo số lần lặp: Start Cycle lớn nhất của step phải <= số lần
    lặp, nếu không step đó sẽ không bao giờ chạy. Group chạy vô hạn -> bỏ qua.

    count_mode_of(g) -> True nếu group chạy theo số lần lặp
    count_of(g)      -> số lần lặp
    Trả về [(group, step_no, start_cycle, count)] của các group vi phạm.
    """
    bad = []
    for g, steps in plan.items():
        if only_group is not None and g != only_group:
            continue
        if not steps or not count_mode_of(g):
            continue                  # chạy vô hạn → không giới hạn
        count = count_of(g)
        step_no, start_cycle = max(((s[0], s[1]) for s in steps), key=lambda x: x[1])
        if start_cycle > count:
            bad.append((g, step_no, start_cycle, count))
    return bad


def target_step(steps: list, raw_cycle, forced):
    """Step cần chạy của 1 group. Trả về (step, cycle).

    raw_cycle : Px_Number_Test_Times đọc từ PLC (tăng ngay khi bắt đầu cycle
                mới -> = cycle đang chạy, đã xong cycle-1); None = chưa đọc được
    forced    : step đã Skip tới (không lùi lại), None nếu không Skip
    Step có Start Cycle = N áp dụng từ cycle N+1.
    """
    cycle = int(raw_cycle) if raw_cycle is not None else 0
    done = max(cycle - 1, 0)     # cycle đang chạy = cycle → đã xong cycle-1
    target = steps[0]
    for st in steps:
        if st[1] <= done or (forced is not None and st[0] <= forced):
            target = st          # theo cycle, hoặc đã Skip tới (không lùi lại)
        else:
            break
    return target, cycle


def plan_sig(plan: dict) -> str:
    """Chữ ký của plan (để biết bảng step có đổi so với lúc lưu trạng thái Skip)."""
    return hashlib.md5(repr(sorted(plan.items())).encode("utf-8")).hexdigest()


# ── Lưu / tải step_recipe.json ───────────────────────────────────────────────
def plan_rows(plan: dict, to_celsius, fields=RECIPE_FIELDS) -> list:
    """plan → list dict (nhiệt độ đổi về °C bằng to_celsius), sắp theo step, group."""
    rows = []
    for g, steps in plan.items():
        for step_no, start, vals, _ in steps:
            d = {"step": step_no, "group": g, "start_cycle": start}
            for f, v in zip(fields, vals):
                d[f[4]] = round(to_celsius(v), 3) if f[3] == "temp" else v  # nhiệt độ lưu °C
            rows.append(d)
    rows.sort(key=lambda d: (d["step"], d["group"]))
    return rows


def save_plan_file(path, rows: list) -> None:
    """Ghi rows ra file JSON (ghi file tạm rồi thay thế → không hỏng file nếu tắt giữa chừng)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"version": 1, "steps": rows}, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_plan_rows(path) -> list:
    return json.loads(path.read_text(encoding="utf-8")).get("steps", [])


# ── Kiểm tra file Excel nhập vào ─────────────────────────────────────────────
def validate_import_df(df, expected_row_names) -> tuple[bool, str]:
    """
    Validate DataFrame from imported Excel file.
    Returns: (is_valid: bool, error_message: str)
    """
    errors = []

    if df.shape[1] < 5:
        return False, (
            f"File is missing columns!\n"
        )

    if df.shape[0] < 15:
        return False, (
            f"File is missing data rows!\n"
            f"Required at least 15 rows, current file only has {df.shape[0]} row(s)."
        )

    for i, expected_name in enumerate(expected_row_names):
        row_idx = i + 2
        if row_idx >= df.shape[0]:
            errors.append(f"• Row {row_idx + 1}: Missing parameter '{expected_name}'.")
            continue
        cell_val = str(df.iloc[row_idx][0]).strip() if pd.notna(df.iloc[row_idx][0]) else ""
        if expected_name.lower() not in cell_val.lower():
            errors.append(
                f"• Row {row_idx + 1}: Parameter name mismatch."
            )

    group_cols = {"Group A": 1, "Group B": 2, "Group C": 3}
    for row_idx in range(2, min(15, df.shape[0])):
        for group_name, col_idx in group_cols.items():
            cell = df.iloc[row_idx][col_idx]
            if pd.isna(cell):
                continue
            try:
                float(str(cell).strip())
            except ValueError:
                pass

    for row_idx in range(9, 13):
        if row_idx >= df.shape[0]:
            break
        cell = df.iloc[row_idx][4]
        if pd.isna(cell):
            continue
        try:
            float(str(cell).strip())
        except ValueError:
            pass

    if errors:
        return False, "File format is invalid:\n\n" + "\n".join(errors)

    return True, ""
