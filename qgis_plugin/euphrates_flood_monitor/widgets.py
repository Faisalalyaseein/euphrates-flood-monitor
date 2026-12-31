"""Boxes that the mouse wheel cannot change.

Qt lets the wheel step a date, number or list box under the pointer, even while the person is only scrolling the panel:
the year of the inundation week moved to 2028 and no images were found. Here the wheel is passed on to the panel.
"""
from qgis.PyQt.QtCore import QDate, QEvent, Qt
from qgis.PyQt.QtWidgets import QComboBox, QDateEdit, QSpinBox


class _NoWheel:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()                  # the scroll area takes it


class DateBox(_NoWheel, QDateEdit):
    """A date box that never offers a future day. The limit is renewed each time the box is used:
    QGIS often stays open past midnight, and a limit set when the panel was built would hide today."""

    def allow_today(self):
        today = QDate.currentDate()
        if self.maximumDate() != today:
            self.setMaximumDate(today)

    def event(self, e):
        if e.type() in (QEvent.Show, QEvent.Enter, QEvent.FocusIn, QEvent.MouseButtonPress, QEvent.KeyPress):
            self.allow_today()
        return super().event(e)


class NumberBox(_NoWheel, QSpinBox):
    pass


class ListBox(_NoWheel, QComboBox):
    pass
