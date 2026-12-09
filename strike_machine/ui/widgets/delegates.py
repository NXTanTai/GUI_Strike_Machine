"""BackgroundDelegate (chuyển nguyên văn từ source_edited.py)."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import QStyledItemDelegate


class BackgroundDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option, index):
        bg = index.data(Qt.BackgroundRole)  # type: ignore
        if bg:
            painter.fillRect(option.rect, bg)
            option.palette.setColor(QPalette.ColorRole.Base, bg)
        super().paint(painter, option, index)
