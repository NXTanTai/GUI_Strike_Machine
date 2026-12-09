import sqlite3

import pytest

from strike_machine.data import history_repo as repo


def _row(no, name="P1", group="Group A", date="08:15 - 05/03/2026"):
    return [no, name, group, "1.00 bar", "1.10 bar", "100.0°C", "101.0°C",
            "90.0°C", "91.0°C", "92.0°C", "93.0°C", date]


@pytest.fixture
def db(tmp_path):
    conn, migrated = repo.open_db(tmp_path / "history.db")
    yield conn, tmp_path / "history.db", migrated
    conn.close()


def test_open_new_db_creates_table_without_migration(db):
    conn, _, migrated = db
    cols = [r[1] for r in conn.execute("PRAGMA table_info(history)")]
    assert cols[:4] == ["id", "No.", "Name.", "Group."]
    assert "Temperature SV." in cols
    assert migrated == []                      # new table already has every column
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_open_old_db_adds_missing_columns(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute('CREATE TABLE history (id INTEGER PRIMARY KEY AUTOINCREMENT, "No." TEXT, '
                '"Name." TEXT, "Group." TEXT, "Pressure." TEXT, "T-Furnace." TEXT, '
                '"Front." TEXT, "Middle." TEXT, "End." TEXT, "Date." TEXT)')
    old.execute('INSERT INTO history ("No.", "Name.") VALUES ("7", "x")')
    old.commit()
    old.close()

    conn, migrated = repo.open_db(path)
    assert migrated == list(repo.MIGRATED_COLUMNS)
    assert repo.count(conn) == 1                # old data kept
    assert repo.max_batch_no(conn) == 7
    conn.close()

    conn, migrated = repo.open_db(path)         # second open: nothing to migrate
    assert migrated == []
    conn.close()


def test_max_batch_no_empty_and_numeric(db):
    conn, _, _ = db
    assert repo.max_batch_no(conn) == 0
    repo.insert_rows(conn, [_row("2"), _row("10"), _row("9")])
    assert repo.max_batch_no(conn) == 10       # numeric max, not text max ("9")


def test_fetch_latest_and_range_order(db):
    conn, _, _ = db
    repo.insert_rows(conn, [_row(str(i), name=f"N{i}") for i in range(1, 8)])
    assert repo.count(conn) == 7
    latest = repo.fetch_latest(conn, 3)
    assert [r["Name."] for r in latest] == ["N5", "N6", "N7"]       # ascending
    assert [r["Name."] for r in repo.fetch_range(conn, 1, 2)] == ["N2", "N3"]
    assert repo.fetch_range(conn, 10, 5) == []


def test_row_to_ui_picks_display_columns_and_blanks_none(db):
    conn, _, _ = db
    repo.insert_rows(conn, [[None, "Prod", "Group B", None, "2.00 bar", None,
                             "150.0°C", None, "1", "2", "3", "d"]])
    row = repo.fetch_latest(conn, 1)[0]
    assert repo.row_to_ui(row, "5") == ["5", "Prod", "Group B", "2.00 bar",
                                        "150.0°C", "1", "2", "3", "d"]
    conn.execute('UPDATE history SET "Name." = NULL')
    assert repo.row_to_ui(repo.fetch_latest(conn, 1)[0], "5")[1] == ""


@pytest.mark.parametrize("group", ["All", "全部"])
def test_search_filter_empty(group):
    assert repo.build_search_filter("", group, "2026/01/01 08:00", "2026/01/01 08:00") == ("", ())


def test_search_filter_all_parts():
    where, params = repo.build_search_filter("abc", "Group A", "2026/03/01 00:00", "2026/03/05 12:00")
    assert where.count(") AND (") == 2          # 3 clauses joined
    assert where.startswith('(LOWER("Name.") LIKE ?)')
    assert params == ("%abc%", "%Group A%", "2026/03/01 00:00", "2026/03/05 12:00")


def test_search_page_filters_dates_and_pages(db):
    conn, path, _ = db
    rows = []
    for day in range(1, 11):                    # 10 days, 2 products alternating
        name = "Alpha" if day % 2 else "Beta"
        rows.append(_row(str(day), name=name, date=f"10:00 - {day:02d}/03/2026"))
    repo.insert_rows(conn, rows)

    where, params = repo.build_search_filter("", "All", "2026/03/03 00:00", "2026/03/08 23:59")
    total, offset, got = repo.search_page(path, where, params, limit=4, current_offset=0, reset=True)
    assert total == 6                           # days 3..8
    assert offset == 2                          # last 4 of the 6 matches
    assert [r["No."] for r in got] == ["5", "6", "7", "8"]

    total, offset, got = repo.search_page(path, where, params, limit=4, current_offset=2, reset=False)
    assert offset == 0 and [r["No."] for r in got] == ["3", "4", "5", "6"]

    where, params = repo.build_search_filter("alp", "All", "x", "x")
    total, _, got = repo.search_page(path, where, params, limit=100, current_offset=0, reset=True)
    assert total == 5 and all(r["Name."] == "Alpha" for r in got)


def test_search_page_bad_filter_raises(db):
    _, path, _ = db
    with pytest.raises(sqlite3.OperationalError):
        repo.search_page(path, "", (), limit=10, current_offset=0, reset=True)
