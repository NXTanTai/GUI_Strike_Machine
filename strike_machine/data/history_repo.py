"""SQLite cho lịch sử sản xuất (DB_address/history.db).

Tách từ strike_machine/ui/mixins/history.py: chỉ SQL và xử lý dữ liệu,
không dùng Qt. Câu SQL giữ nguyên như trong mixin cũ (chỉ khác thụt lề).
"""
import sqlite3

# Cột cũ chưa có trong DB tạo bởi phiên bản trước -> ALTER TABLE thêm vào
MIGRATED_COLUMNS = ("Pressure SV.", "Furnace SV.", "Temperature SV.")

# Nhãn "tất cả group" của combobox (EN / CN)
ALL_GROUP_LABELS = ("All", "全部")


def open_db(path):
    """Mở (tạo nếu chưa có) history.db. Trả về (conn, các cột vừa migrate)."""
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")

    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='history'")
    table_exists = cursor.fetchone() is not None

    if not table_exists:
        conn.execute('''
            CREATE TABLE history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                "No." TEXT,
                "Name." TEXT,
                "Group." TEXT,
                "Pressure SV." TEXT,
                "Pressure." TEXT,
                "Furnace SV." TEXT,
                "T-Furnace." TEXT,
                "Temperature SV." TEXT,
                "Front." TEXT,
                "Middle." TEXT,
                "End." TEXT,
                "Date." TEXT
            )
        ''')
    migrated = []
    for col_name in MIGRATED_COLUMNS:
        try:
            conn.execute(f'ALTER TABLE history ADD COLUMN "{col_name}" TEXT DEFAULT ""')
            migrated.append(col_name)
        except Exception:
            pass
    conn.commit()
    return conn, migrated


def max_batch_no(conn) -> int:
    """Số No. (batch) lớn nhất đã lưu, 0 nếu chưa có."""
    result = conn.execute(
        'SELECT MAX(CAST("No." AS INTEGER)) FROM history'
    ).fetchone()[0]
    return result if result else 0


def count(conn) -> int:
    return conn.execute('SELECT COUNT(*) FROM history').fetchone()[0]


def fetch_latest(conn, limit: int) -> list:
    """`limit` dòng mới nhất, trả về theo thứ tự id tăng dần."""
    cursor = conn.cursor()
    cursor.execute(
        'SELECT * FROM history ORDER BY id DESC LIMIT ?',
        (limit,)
    )
    rows = cursor.fetchall()
    rows.reverse()  # ASC lại
    return rows


def fetch_range(conn, offset: int, count: int) -> list:
    """`count` dòng từ vị trí `offset` theo thứ tự id ASC."""
    cursor = conn.cursor()
    cursor.execute(
        'SELECT * FROM history ORDER BY id ASC LIMIT ? OFFSET ?',
        (count, offset)
    )
    return cursor.fetchall()


def insert_rows(conn, db_rows: list) -> None:
    """Ghi các dòng [No., Name., Group., Pressure SV., Pressure., Furnace SV.,
    T-Furnace., Temperature SV., Front., Middle., End., Date.]."""
    conn.executemany('''
        INSERT INTO history (
            "No.",
            "Name.",
            "Group.",
            "Pressure SV.",
            "Pressure.",
            "Furnace SV.",
            "T-Furnace.",
            "Temperature SV.",
            "Front.",
            "Middle.",
            "End.",
            "Date."
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', db_rows)
    conn.commit()


def row_to_ui(row, stt: str) -> list:
    """Dòng DB -> 9 cột hiển thị (No., Name., Group., Pressure., T-Furnace.,
    Front., Middle., End., Date.)."""
    return [
        stt,
        str(row["Name."]         or ""),
        str(row["Group."]        or ""),
        str(row["Pressure."]     or ""),
        str(row["T-Furnace."]    or ""),
        str(row["Front."]        or ""),
        str(row["Middle."]       or ""),
        str(row["End."]          or ""),
        str(row["Date."]         or ""),
    ]


def build_search_filter(keyword: str, group: str, start_date: str, end_date: str):
    """Điều kiện WHERE cho ô tìm kiếm. keyword đã lower(); ngày dạng
    'yyyy/MM/dd HH:mm' (start == end nghĩa là không lọc theo ngày).
    Trả về (where_clause, params)."""
    where_clauses = []
    params = []

    if keyword:
        where_clauses.append('LOWER("Name.") LIKE ?')
        params.append(f"%{keyword}%")

    if group not in ALL_GROUP_LABELS:
        where_clauses.append('"Group." LIKE ?')
        params.append(f"%{group}%")

    if start_date != end_date:
        # "Date." lưu dạng "HH:mm - dd/MM/yyyy" -> đổi sang "yyyy/MM/dd HH:mm" để so sánh
        where_clauses.append("""
            (SUBSTR("Date.", 15, 4) || '/' || SUBSTR("Date.", 12, 2) || '/' || SUBSTR("Date.", 9, 2) || ' ' || SUBSTR("Date.", 1, 5))
            BETWEEN ? AND ?
        """)
        params.extend([start_date, end_date])

    where_clauses = [c for c in where_clauses if c.strip()]
    where_clause = " AND ".join(f"({c})" for c in where_clauses)
    return where_clause, tuple(params)


def search_page(db_path, where_clause: str, params: tuple, limit: int,
                current_offset: int, reset: bool):
    """Một trang kết quả tìm kiếm (mở kết nối riêng, dùng được từ thread khác).

    reset=True  -> `limit` dòng cuối cùng khớp điều kiện
    reset=False -> `limit` dòng ngay trước current_offset (kéo lên xem cũ hơn)
    Trả về (total, real_offset, rows).
    """
    conn = None
    try:
        conn = sqlite3.connect(str(db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row

        total = conn.execute(
            f'SELECT COUNT(*) FROM history WHERE {where_clause}', params
        ).fetchone()[0]

        if reset:
            real_offset = max(0, total - limit)
        else:
            real_offset = max(0, current_offset - limit)

        cursor = conn.cursor()
        cursor.execute(
            f'SELECT * FROM history WHERE {where_clause} ORDER BY id ASC LIMIT ? OFFSET ?',
            params + (limit, real_offset)
        )
        rows = cursor.fetchall()
        return total, real_offset, rows
    finally:
        if conn:
            conn.close()
