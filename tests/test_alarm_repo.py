import csv
import itertools

import pytest

from strike_machine.data import alarm_repo as repo


@pytest.fixture
def conn(tmp_path):
    c = repo.open_db(tmp_path / "alarm.db", now="2026-01-01 00:00:00")
    yield c
    c.close()


def test_open_db_closes_alarms_left_open(tmp_path):
    path = tmp_path / "alarm.db"
    c = repo.open_db(path)
    open_id = repo.insert(c, "2026-01-01 08:00:00", "PLC", "Error", "boom")
    done_id = repo.insert(c, "2026-01-01 08:01:00", "Serial", "Warning", "slow")
    repo.mark_cleared(c, done_id, "2026-01-01 08:02:00")
    c.close()

    c = repo.open_db(path, now="2026-01-02 09:00:00")        # mở app lần sau
    rows = {r[0]: r for r in repo.fetch_latest(c, 10)}
    assert rows[open_id][5] == "2026-01-02 09:00:00"          # được đóng lúc khởi động
    assert rows[done_id][5] == "2026-01-01 08:02:00"          # giữ nguyên
    c.close()


def test_insert_returns_increasing_ids_and_fetch_newest_first(conn):
    ids = [repo.insert(conn, f"t{i}", "S", "Error", f"c{i}") for i in range(5)]
    assert ids == sorted(ids) and len(set(ids)) == 5
    rows = repo.fetch_latest(conn, 3)
    assert [r[0] for r in rows] == ids[::-1][:3]
    assert rows[0][1:] == ("t4", "S", "Error", "c4", None)


def test_delete_resolved_keeps_active_and_numbering_continues(conn):
    ids = [repo.insert(conn, "t", "S", "Error", str(i)) for i in range(4)]
    repo.delete_resolved(conn, [ids[1], ids[3]])
    assert sorted(r[0] for r in repo.fetch_latest(conn, 10)) == [ids[1], ids[3]]
    new_id = repo.insert(conn, "t", "S", "Error", "x")
    assert new_id > ids[-1]                                   # No. không đánh lại từ đầu
    repo.delete_resolved(conn, [])
    assert repo.fetch_latest(conn, 10) == []


def _old_rule(active, source, alarm_type, content):
    """Bản copy nguyên văn nhánh xử lý cũ trong AlarmsMixin._raise_alarm, để đối chiếu."""
    if active is not None:
        same_content = active["content"] == content
        if active["type"] == alarm_type and (same_content or source != "PLC"):
            return "skip"
        return "replace"
    return "new"


@pytest.mark.parametrize("source, act_type, act_content, alarm_type, content", list(itertools.product(
    ["PLC", "PLC Read", "Serial"], ["Error", "Warning"], ["a", "b"], ["Error", "Warning"], ["a", "b"])))
def test_decide_raise_matches_old_rule(source, act_type, act_content, alarm_type, content):
    active = {"id": 1, "type": act_type, "content": act_content}
    assert repo.decide_raise(active, source, alarm_type, content) == \
        _old_rule(active, source, alarm_type, content)


def test_decide_raise_examples():
    assert repo.decide_raise(None, "PLC", "Error", "x") == "new"
    reconnect = {"type": "Error", "content": "Connection closed by peer"}
    assert repo.decide_raise(reconnect, "PLC Read", "Error", "Connection failed") == "skip"
    plc = {"type": "Error", "content": "Alarm 1"}
    assert repo.decide_raise(plc, "PLC", "Error", "Alarm 2") == "replace"     # alarm PLC mới
    assert repo.decide_raise(plc, "PLC", "Error", "Alarm 1") == "skip"
    assert repo.decide_raise(plc, "PLC", "Warning", "Alarm 1") == "replace"   # đổi loại


def test_append_csv_header_once(tmp_path):
    repo.append_csv(tmp_path, "PLC", "Error", "RAISE", "boom")
    repo.append_csv(tmp_path, "PLC", "Error", "CLEAR", "(resolved)")
    files = list(tmp_path.glob("alarm_*.csv"))
    assert len(files) == 1
    with open(files[0], newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert rows[0] == repo.CSV_HEADER
    assert [r[1:] for r in rows[1:]] == [["PLC", "Error", "RAISE", "boom"],
                                         ["PLC", "Error", "CLEAR", "(resolved)"]]
