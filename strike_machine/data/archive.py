"""Nén CSV cũ thành .csv.gz (không dùng Qt, không xoá dữ liệu).

Áp dụng cho:
- *.csv trong các thư mục AI_Training_Data/data_ml_YYYYMMDD và data_ml_YYYY_MM_DD (chỉ ở gốc AI_Training_Data;
  không đụng Data_2026_12/... hay thư mục khác, không đụng maintenance.csv / run_state.json ở gốc);
- alarm_*.csv trong Alarm_Log.
File "cũ" = ngày trong tên (YYYYMMDD ở cuối tên) cách hôm nay hơn KEEP_DAYS ngày; tên không có ngày
-> dùng thời gian sửa đổi.

Các bước cho 1 file X.csv (lỗi ở bất kỳ bước nào -> giữ nguyên X.csv, lần sau thử lại):
  1. Đã có X.csv.gz -> bỏ qua (không ghi đè).
  2. Đổi tên X.csv -> X.csv.archiving: thất bại nếu file đang bị chương trình khác mở (VD Excel).
  3. Nén ra X.csv.gz.tmp, giải nén đọc lại so từng byte với bản gốc.
  4. os.replace(X.csv.gz.tmp, X.csv.gz) rồi mới xoá X.csv.archiving.
Lần chạy sau còn X.csv.archiving (app tắt giữa chừng) -> trả lại tên X.csv.
Ổ đĩa còn < MIN_FREE_GB -> chỉ log cảnh báo, không tự xoá gì.
"""
import gzip
import logging
import os
import re
import shutil
import threading
from datetime import datetime, timedelta
from pathlib import Path

KEEP_DAYS = 7
MIN_FREE_GB = 5
CHUNK = 1024 * 1024
DAY_DIR_PREFIX = "data_ml_"
DAY_DIR_FORMATS = ("%Y%m%d", "%Y_%m_%d")
_FILE_DATE_RE = re.compile(r"(\d{8})(?:_v\d+)?(?:_part\d+)?\.csv$")
_WORK = ".archiving"


def _file_date(path: Path) -> datetime:
    m = _FILE_DATE_RE.search(path.name)
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y%m%d")
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime)


def _is_day_dir(path: Path) -> bool:
    if not path.is_dir() or not path.name.startswith(DAY_DIR_PREFIX):
        return False
    rest = path.name[len(DAY_DIR_PREFIX):]
    for fmt in DAY_DIR_FORMATS:
        try:
            datetime.strptime(rest, fmt)
            return True
        except ValueError:
            pass
    return False


def candidates(ai_root: Path | None, alarm_root: Path | None) -> list:
    out = []
    if ai_root and Path(ai_root).is_dir():
        for d in sorted(Path(ai_root).iterdir()):
            if _is_day_dir(d):
                out += sorted(d.glob("*.csv"))
    if alarm_root and Path(alarm_root).is_dir():
        out += sorted(Path(alarm_root).glob("alarm_*.csv"))
    return out


def _same(src: Path, gz: Path) -> bool:
    with open(src, "rb") as a, gzip.open(gz, "rb") as b:
        while True:
            x, y = a.read(CHUNK), b.read(CHUNK)
            if x != y:
                return False
            if not x:
                return True


def compress_file(path: Path, logger: logging.Logger | None = None) -> bool:
    """Nén 1 file an toàn (xem đầu module). True nếu đã thay X.csv bằng X.csv.gz."""
    path = Path(path)
    gz = path.with_name(path.name + ".gz")
    if gz.exists():
        return False
    work = path.with_name(path.name + _WORK)
    tmp = path.with_name(path.name + ".gz.tmp")
    try:
        os.replace(path, work)                    # bị mở bởi chương trình khác -> PermissionError
    except OSError as e:
        if logger:
            logger.info("[Archive] Bỏ qua %s (đang mở?): %s", path.name, e)
        return False
    try:
        with open(work, "rb") as src, gzip.open(tmp, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst, CHUNK)
        if not _same(work, tmp):
            raise OSError("nội dung giải nén không khớp")
        os.replace(tmp, gz)
    except OSError as e:
        if logger:
            logger.warning("[Archive] Nén %s lỗi, giữ bản gốc: %s", path.name, e)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        _restore(work, path, logger)
        return False
    try:
        work.unlink()
    except OSError as e:                          # .gz đã đúng; bản gốc xoá lần sau
        if logger:
            logger.warning("[Archive] Đã nén %s nhưng chưa xoá được bản gốc: %s", path.name, e)
    return True


def _restore(work: Path, path: Path, logger) -> None:
    try:
        if work.exists() and not path.exists():
            os.replace(work, path)
    except OSError as e:
        if logger:
            logger.error("[Archive] Không trả lại tên %s: %s", path.name, e)


def recover(ai_root: Path | None, alarm_root: Path | None, logger=None) -> None:
    """Trả lại tên các file .csv.archiving bị bỏ dở (app tắt giữa chừng)."""
    dirs = []
    if ai_root and Path(ai_root).is_dir():
        dirs += [d for d in Path(ai_root).iterdir() if _is_day_dir(d)]
    if alarm_root and Path(alarm_root).is_dir():
        dirs.append(Path(alarm_root))
    for d in dirs:
        for work in d.glob("*.csv" + _WORK):
            path = work.with_name(work.name[: -len(_WORK)])
            gz = path.with_name(path.name + ".gz")
            if gz.exists() and not path.exists():
                try:                              # .gz đã thay xong -> chỉ còn xoá bản gốc
                    if _same(work, gz):
                        work.unlink()
                        continue
                except OSError:
                    pass
            _restore(work, path, logger)
        for tmp in d.glob("*.csv.gz.tmp"):
            try:
                tmp.unlink()
            except OSError:
                pass


def archive_old(ai_root: Path | None, alarm_root: Path | None, keep_days: int = KEEP_DAYS,
                now: datetime | None = None, logger: logging.Logger | None = None) -> int:
    """Nén các CSV cũ hơn keep_days ngày. Trả về số file đã nén."""
    now = now or datetime.now()
    cutoff = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=keep_days)
    recover(ai_root, alarm_root, logger)
    done = 0
    for f in candidates(ai_root, alarm_root):
        try:
            if _file_date(f) < cutoff and compress_file(f, logger):
                done += 1
        except OSError as e:
            if logger:
                logger.warning("[Archive] %s: %s", f.name, e)
    if done and logger:
        logger.info("[Archive] Đã nén %d file CSV cũ hơn %d ngày", done, keep_days)
    check_disk(ai_root or alarm_root, logger)
    return done


def check_disk(path: Path | None, logger: logging.Logger | None = None,
               min_free_gb: float = MIN_FREE_GB) -> float | None:
    """Còn bao nhiêu GB trống; dưới min_free_gb -> log cảnh báo (không xoá gì)."""
    if not path:
        return None
    try:
        free_gb = shutil.disk_usage(path).free / 1024 ** 3
    except OSError:
        return None
    if free_gb < min_free_gb and logger:
        logger.warning("[Archive] Ổ đĩa chứa %s chỉ còn %.1f GB trống (< %d GB) — cần dọn dữ liệu thủ công",
                       path, free_gb, min_free_gb)
    return free_gb


class Archiver:
    """Chạy archive_old ở luồng nền; đang chạy thì lần gọi mới bỏ qua."""

    def __init__(self, ai_root, alarm_root, logger: logging.Logger | None = None):
        self.ai_root, self.alarm_root, self.log = ai_root, alarm_root, logger
        self._thread: threading.Thread | None = None

    def run_async(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        self._thread = threading.Thread(target=self._run, name="csv-archiver", daemon=True)
        self._thread.start()
        return True

    def _run(self) -> None:
        try:
            archive_old(self.ai_root, self.alarm_root, logger=self.log)
        except Exception:
            if self.log:
                self.log.exception("[Archive] Lỗi")
