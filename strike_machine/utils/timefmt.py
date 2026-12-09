"""Định dạng thời gian (chuyển nguyên văn từ source_edited.py)."""


def fmt_hms(sec: int) -> str:
    h, r = divmod(int(sec), 3600)
    return f"{h:02d}:{r // 60:02d}:{r % 60:02d}"


def fmt_hm(sec: int) -> str:
    h, r = divmod(int(sec), 3600)
    return f"{h} h {r // 60:02d} m"
