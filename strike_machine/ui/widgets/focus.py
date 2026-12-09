"""install_clear_on_focus (chuyển nguyên văn từ main_window.py)."""
from PySide6.QtCore import QObject, QEvent, QTimer
from PySide6.QtWidgets import QAbstractSpinBox, QLineEdit


def install_clear_on_focus(widget):
    class FocusSelectFilter(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.FocusIn:   # type: ignore
                if isinstance(widget, QAbstractSpinBox):
                    QTimer.singleShot(0, widget.lineEdit().selectAll)
                elif isinstance(widget, QLineEdit):
                    QTimer.singleShot(0, widget.selectAll)
            return False
 
    f = FocusSelectFilter(widget)
    widget.installEventFilter(f)
