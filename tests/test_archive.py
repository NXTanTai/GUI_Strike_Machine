"""Test nén CSV cũ (strike_machine/data/archive.py) — thay cho việc tự xoá sau 3 tháng / 1 tháng."""
import gzip
import logging
import os
from datetime import datetime, timedelta

import pytest

from strike_machine.data import archive as ar

NOW = datetime(2026, 12, 24, 9, 0, 0)
LOG = logging.getLogger("test_archive")


def day(n):
    return NOW - timedelta(days=n)


@pytest.fixture
def tree(tmp_path):
    ai, alarm = tmp_path / "AI_Training_Data", tmp_path / "Alarm_Log"
    old, new = day(10), day(3)
    files = {}
    for d in (f"data_ml_{old:%Y%m%d}", f"data_ml_{old:%Y_%m_%d}", f"data_ml_{new:%Y%m%d}"):
        (ai / d).mkdir(parents=True)
        for prefix in ("ml_", "ml_200ms_", "ml_100ms_"):
            stamp = d[-8:].replace("_", "") if "_" not in d[8:] else d[8:].replace("_", "")
            f = ai / d / f"{prefix}{stamp}.csv"
            f.write_text(f"Time.,x\n{prefix},{d}\n" * 500, encoding="utf-8")
            files[f] = f.read_bytes()
    (ai / "Data_2026_12" / f"data_ml_{old:%Y%m%d}").mkdir(parents=True)      # thư mục lưu trữ của người dùng
    keep = [ai / "maintenance.csv", ai / "run_state.json", ai / "Data_2026_12" / f"data_ml_{old:%Y%m%d}" / "ml_x.csv",
            ai / f"ml_{old:%Y%m%d}.csv"]                                          # file ở gốc không đụng
    for f in keep:
        f.write_text("x", encoding="utf-8")
    alarm.mkdir()
    for d in (old, new):
        f = alarm / f"alarm_{d:%Y%m%d}.csv"
        f.write_text("datetime,Source\n" + "a,b\n" * 100, encoding="utf-8")
        files[f] = f.read_bytes()
    return ai, alarm, files, keep


def test_compress_old_only_and_content_identical(tree):
    ai, alarm, files, keep = tree
    n = ar.archive_old(ai, alarm, now=NOW, logger=LOG)
    assert n == 7                                          # 2 thư mục cũ x 3 file + 1 alarm
    for f, data in files.items():
        is_old = f"{day(10):%Y%m%d}" in f.name
        gz = f.with_name(f.name + ".gz")
        if is_old:
            assert not f.exists() and gzip.decompress(gz.read_bytes()) == data
        else:
            assert f.exists() and not gz.exists()          # dưới 7 ngày: không đụng
    assert all(f.exists() for f in keep)
    assert not list(ai.rglob("*.tmp")) and not list(ai.rglob("*.archiving"))
    assert ar.archive_old(ai, alarm, now=NOW, logger=LOG) == 0                  # chạy lại: không làm gì


def test_never_overwrite_existing_gz(tree):
    ai, alarm, files, _ = tree
    f = next(f for f in files if f.parent == alarm and f"{day(10):%Y%m%d}" in f.name)
    gz = f.with_name(f.name + ".gz")
    gz.write_bytes(b"cu")
    ar.archive_old(ai, alarm, now=NOW)
    assert gz.read_bytes() == b"cu" and f.read_bytes() == files[f]


def test_error_keeps_original(tree, monkeypatch):
    ai, alarm, files, _ = tree
    monkeypatch.setattr(ar, "_same", lambda a, b: False)   # giải nén không khớp
    assert ar.archive_old(ai, alarm, now=NOW, logger=LOG) == 0
    for f, data in files.items():
        assert f.read_bytes() == data and not f.with_name(f.name + ".gz").exists()
    assert not list(ai.rglob("*.tmp")) and not list(ai.rglob("*.archiving"))


def test_file_in_use_is_skipped(tree, monkeypatch):
    ai, alarm, files, _ = tree
    real = os.replace

    def busy(a, b):
        if str(b).endswith(".archiving"):
            raise PermissionError("đang mở trong Excel")
        return real(a, b)
    monkeypatch.setattr(ar.os, "replace", busy)
    assert ar.archive_old(ai, alarm, now=NOW) == 0
    assert all(f.read_bytes() == d for f, d in files.items())


def test_recover_interrupted_run(tree):
    ai, alarm, files, _ = tree
    f = next(iter(files))
    work = f.with_name(f.name + ".archiving")
    os.replace(f, work)                                    # app tắt giữa chừng
    ar.recover(ai, alarm)
    assert f.read_bytes() == files[f] and not work.exists()


def test_low_disk_only_warns(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(ar.shutil, "disk_usage", lambda p: type("U", (), {"free": 2 * 1024 ** 3})())
    with caplog.at_level(logging.WARNING, logger="test_archive"):
        assert round(ar.check_disk(tmp_path, LOG)) == 2
    assert "2.0 GB" in caplog.text


def test_archiver_runs_in_background(tree):
    ai, alarm, files, _ = tree
    a = ar.Archiver(ai, alarm, LOG)
    assert a.run_async()
    a._thread.join(10)
    assert not a._thread.is_alive()
    old = [f for f in files if f"{day(10):%Y%m%d}" in f.name]   # cũ hơn 7 ngày so với giờ thật -> đã nén
    assert old and all(not f.exists() and f.with_name(f.name + ".gz").exists() for f in old)
