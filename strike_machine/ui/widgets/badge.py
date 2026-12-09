"""NotificationBadge (chuyển nguyên văn từ source_edited.py)."""
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import QLabel, QAbstractButton


class NotificationBadge(QLabel):
    """
    Badge đỏ hiển thị số lượng (kiểu chuông thông báo) ở góc trên bên phải icon của button.
    """
    def __init__(self, button: QAbstractButton, icon_left: int = 20):
        super().__init__(button)
        self._button    = button
        self._icon_left = icon_left  # padding-left của button (vị trí x của icon)
        self.setAlignment(Qt.AlignCenter)  # type: ignore
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet(
            "QLabel {"
            "  background-color: rgb(239, 68, 68);"
            "  color: white;"
            "  border-radius: 9px;"
            "  font-size: 10pt;"
            "  font-weight: bold;"
            "  padding: 0px 5px;"
            "}"
        )
        self.setFixedHeight(18)
        self.hide()
        button.installEventFilter(self)

    def set_count(self, count: int):
        if count <= 0:
            self.hide()
            return
        self.setText("99+" if count > 99 else str(count))
        self.setFixedWidth(max(18, self.sizeHint().width()))
        self._reposition()
        self.show()
        self.raise_()

    def _reposition(self):
        icon = self._button.iconSize()
        icon_top = (self._button.height() - icon.height()) // 2
        x = self._icon_left + icon.width() - self.width() // 2
        y = max(0, icon_top - self.height() // 2)
        self.move(x, y)

    def eventFilter(self, obj, event):
        if obj is self._button and event.type() == QEvent.Type.Resize:
            self._reposition()
        return super().eventFilter(obj, event)
