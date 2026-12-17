"""Lưu trữ alarm: SQLite (DB_address/alarm.db) và CSV theo ngày (không dùng Qt)."""
import csv
import sqlite3
import time

CSV_HEADER = ["datetime", "Source", "Type", "Event", "Content"]


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def open_db(path, now: str | None = None):
    """Mở (tạo nếu chưa có) alarm.db. Alarm còn mở từ phiên trước được đóng lại;
    nếu lỗi vẫn còn, PLC/worker sẽ báo lại thành alarm mới.
    """
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS alarm (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            raised_at  TEXT NOT NULL,
            source     TEXT NOT NULL,
            type       TEXT NOT NULL,
            content    TEXT NOT NULL,
            cleared_at TEXT
        )
    """)
    conn.execute("UPDATE alarm SET cleared_at = ? WHERE cleared_at IS NULL",
                 (now or _now(),))
    conn.commit()
    return conn


def fetch_latest(conn, limit: int) -> list:
    """[(id, raised_at, source, type, content, cleared_at)], mới nhất trước."""
    return conn.execute(
        "SELECT id, raised_at, source, type, content, cleared_at "
        "FROM alarm ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()


def insert(conn, raised_at: str, source: str, alarm_type: str, content: str) -> int:
    """Ghi alarm mới, trả về id (số No. hiển thị)."""
    cur = conn.execute(
        "INSERT INTO alarm (raised_at, source, type, content) VALUES (?, ?, ?, ?)",
        (raised_at, source, alarm_type, content),
    )
    conn.commit()
    return cur.lastrowid


def mark_cleared(conn, alarm_id: int, cleared_at: str) -> None:
    conn.execute("UPDATE alarm SET cleared_at = ? WHERE id = ?",
                 (cleared_at, alarm_id))
    conn.commit()


def delete_resolved(conn, active_ids: list) -> None:
    """Xoá lịch sử, giữ lại các alarm đang còn lỗi (active_ids)."""
    if active_ids:
        marks = ",".join("?" * len(active_ids))
        conn.execute(f"DELETE FROM alarm WHERE id NOT IN ({marks})", active_ids)
    else:
        conn.execute("DELETE FROM alarm")
    conn.commit()


def decide_raise(active: dict | None, source: str, alarm_type: str, content: str) -> str:
    """Quyết định khi `source` báo alarm; `active` = alarm đang mở của source hoặc None.

    "new"     : chưa có alarm mở -> ghi mới
    "skip"    : cùng loại, lỗi chưa hết -> bỏ qua dù nội dung khác (VD các lỗi reconnect).
                Riêng "PLC": Alarm_Info khác = lỗi khác -> không bỏ qua
    "replace" : đổi loại hoặc lỗi PLC mới -> đóng alarm cũ, ghi alarm mới
    """
    if active is None:
        return "new"
    same_content = active["content"] == content
    if active["type"] == alarm_type and (same_content or source != "PLC"):
        return "skip"
    return "replace"


def append_csv(folder, source: str, alarm_type: str, event: str, content: str) -> None:
    """Ghi 1 dòng vào <folder>/alarm_<yyyymmdd>.csv (file mới thì tạo header)."""
    date_str = time.strftime("%Y%m%d")
    file_path = folder / f"alarm_{date_str}.csv"
    file_exists = file_path.exists()

    with open(file_path, mode='a', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(CSV_HEADER)
        writer.writerow([_now(), source, alarm_type, event, content])
