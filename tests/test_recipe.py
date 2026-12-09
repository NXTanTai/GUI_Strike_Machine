"""Test logic thuần của bảng step / recipe (strike_machine/data/recipe.py)."""
import pandas as pd
import pytest

from strike_machine.data import recipe as rd

N = len(rd.RECIPE_FIELDS)
OK_VALS = ["10"] * N


def limit_0_100(f, g):
    return 0.0, 100.0


def header_of(col):
    return {6: "Pressure."}.get(col)


def parse(rows):
    return rd.parse_step_rows(rows, limit_0_100, header_of)


# ── parse_step_rows ──────────────────────────────────────────────────────────
def test_parse_valid_table():
    plan, errors = parse([
        (0, 1, "Group A", "0", OK_VALS),
        (1, 1, "Group B", "0", OK_VALS),
        (2, 2, "Group A", "5", ["20"] * N),
    ])
    assert errors == []
    assert set(plan) == {"A", "B"}
    assert plan["A"] == [(1, 0, (10.0,) * N, 0), (2, 5, (20.0,) * N, 2)]
    assert plan["B"] == [(1, 0, (10.0,) * N, 1)]


def test_parse_start_cycle_float_text_truncated():
    plan, errors = parse([(0, 1, "A", "0.0", OK_VALS), (1, 2, "a", "3.9", OK_VALS)])
    assert errors == []
    assert [s[1] for s in plan["A"]] == [0, 3]


def test_parse_invalid_group_or_step():
    _, errors = parse([(0, None, "Group A", "0", OK_VALS), (1, 1, "Group C", "0", OK_VALS)])
    assert errors == ["Row 1: invalid step / group", "Row 2: invalid step / group"]


def test_parse_duplicate_group():
    plan, errors = parse([(0, 1, "Group A", "0", OK_VALS), (1, 1, "Group A", "0", OK_VALS)])
    assert errors == ["Step 1: Group A appears twice"]
    assert len(plan["A"]) == 1


@pytest.mark.parametrize("start, vals", [
    ("abc", OK_VALS), (None, OK_VALS), ("0", ["x"] + OK_VALS[1:]), ("0", OK_VALS[:-1] + [None]),
])
def test_parse_invalid_number(start, vals):
    plan, errors = parse([(0, 1, "Group A", start, vals)])
    assert errors == ["Step 1 - Group A: invalid number"]
    assert plan == {}


def test_parse_out_of_range_uses_header_name():
    vals = list(OK_VALS)
    vals[3] = "150"          # cột 6 = Pressure (có tiêu đề "Pressure.")
    vals[0] = "-1"           # cột 3 không có tiêu đề → "col 3"
    plan, errors = parse([(0, 1, "Group A", "0", vals)])
    assert errors == [
        "Step 1 - Group A: col 3 = -1 out of range [0 .. 100]",
        "Step 1 - Group A: Pressure = 150 out of range [0 .. 100]",
    ]
    assert "A" in plan       # lỗi phạm vi vẫn giữ step trong plan (như cũ)


def test_parse_first_step_must_start_at_zero():
    _, errors = parse([(0, 1, "Group B", "2", OK_VALS)])
    assert errors == ["Group B: first step (Step 1) must start at cycle 0"]


def test_parse_start_cycle_must_increase_and_steps_sorted():
    plan, errors = parse([
        (0, 3, "Group A", "5", OK_VALS),
        (1, 1, "Group A", "0", OK_VALS),
        (2, 2, "Group A", "5", OK_VALS),
    ])
    assert [s[0] for s in plan["A"]] == [1, 2, 3]
    assert errors == ["Group A: Step 3 start cycle (5) must be greater than Step 2 (5)"]


# ── check_count_times ────────────────────────────────────────────────────────
PLAN = {
    "A": [(1, 0, (), 0), (2, 10, (), 1), (3, 30, (), 2)],
    "B": [(1, 0, (), 3), (2, 5, (), 4)],
}


def test_count_times_reports_step_beyond_count():
    bad = rd.check_count_times(PLAN, lambda g: True, lambda g: 20)
    assert bad == [("A", 3, 30, 20)]


def test_count_times_skips_infinite_groups_and_filters():
    assert rd.check_count_times(PLAN, lambda g: False, lambda g: 0) == []
    assert rd.check_count_times(PLAN, lambda g: True, lambda g: 0, only_group="B") == [("B", 2, 5, 0)]
    assert rd.check_count_times(PLAN, lambda g: True, lambda g: 30) == []   # = count vẫn OK


def test_count_times_count_only_read_for_count_mode_groups():
    asked = []
    rd.check_count_times(PLAN, lambda g: g == "B", lambda g: asked.append(g) or 99)
    assert asked == ["B"]


# ── target_step ──────────────────────────────────────────────────────────────
STEPS = [(1, 0, (), 0), (2, 3, (), 1), (3, 6, (), 2)]


@pytest.mark.parametrize("raw, forced, step, cycle", [
    (None, None, 1, 0),
    (0, None, 1, 0),
    (3, None, 1, 3),      # đang chạy cycle 3 → mới xong 2 → vẫn step 1
    (4, None, 2, 4),      # xong cycle 3 → Start Cycle 3 áp dụng
    (7, None, 3, 7),
    (100, None, 3, 100),
    (1, 2, 2, 1),         # đã Skip tới step 2
    (7, 1, 3, 7),         # Skip không làm lùi step
    (5.0, None, 2, 5),
])
def test_target_step(raw, forced, step, cycle):
    target, c = rd.target_step(STEPS, raw, forced)
    assert (target[0], c) == (step, cycle)


# ── plan_sig / plan_rows / lưu-tải ───────────────────────────────────────────
def test_plan_sig_stable_and_sensitive():
    p1 = {"A": [(1, 0, (1.0,), 0)], "B": [(1, 0, (2.0,), 1)]}
    p2 = {"B": [(1, 0, (2.0,), 1)], "A": [(1, 0, (1.0,), 0)]}
    assert rd.plan_sig(p1) == rd.plan_sig(p2)
    assert rd.plan_sig(p1) != rd.plan_sig({"A": [(1, 0, (1.5,), 0)]})


def test_plan_rows_converts_temps_and_sorts():
    vals = (212.0, 32.0, 50.0, 1.5, 100.0, 200.0, 300.0)
    plan = {"B": [(1, 0, vals, 1)], "A": [(2, 4, vals, 2), (1, 0, vals, 0)]}
    rows = rd.plan_rows(plan, lambda f: (f - 32) * 5 / 9)
    assert [(r["step"], r["group"]) for r in rows] == [(1, "A"), (1, "B"), (2, "A")]
    r = rows[0]
    assert r["f_temp_c"] == 100.0 and r["p_temp_c"] == 0.0 and r["h_temp_c"] == 10.0
    assert r["pressure"] == 1.5 and r["fill_s"] == 100.0 and r["bleed_s"] == 300.0
    assert rows[2]["start_cycle"] == 4


def test_save_and_load_plan_file(tmp_path):
    path = tmp_path / "sub" / "step_recipe.json"
    rows = [{"step": 1, "group": "A", "start_cycle": 0, "pressure": 2.5}]
    rd.save_plan_file(path, rows)
    assert rd.load_plan_rows(path) == rows
    assert not path.with_suffix(".json.tmp").exists()


def test_load_plan_rows_without_steps_key(tmp_path):
    path = tmp_path / "r.json"
    path.write_text('{"version": 1}', encoding="utf-8")
    assert rd.load_plan_rows(path) == []


# ── validate_import_df ───────────────────────────────────────────────────────
NAMES = ["Alpha", "Beta", "Gamma"]


def _df(n_rows=15, n_cols=5, names=NAMES):
    data = [[None] * n_cols for _ in range(n_rows)]
    for i, nm in enumerate(names):
        data[i + 2][0] = f"  {nm.upper()} (unit) "
    return pd.DataFrame(data)


def test_validate_ok():
    assert rd.validate_import_df(_df(), NAMES) == (True, "")


def test_validate_missing_columns_and_rows():
    assert rd.validate_import_df(_df(n_cols=4), NAMES) == (False, "File is missing columns!\n")
    ok, msg = rd.validate_import_df(_df(n_rows=10), NAMES)
    assert not ok and "current file only has 10 row(s)" in msg


def test_validate_name_mismatch():
    ok, msg = rd.validate_import_df(_df(names=["Alpha", "Wrong", "Gamma"]), NAMES)
    assert not ok
    assert msg == "File format is invalid:\n\n• Row 4: Parameter name mismatch."
