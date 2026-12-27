"""Boxes that the mouse wheel cannot change.

Qt lets the wheel step a date, number or list box under the pointer, even while the person is only scrolling the panel:
the year of the inundation week moved to 2028 and no images were found. Here the wheel is passed on to the panel.
"""
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QComboBox, QDateEdit, QSpinBox


class _NoWheel:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()                  # the scroll area takes it


class DateBox(_NoWheel, QDateEdit):
    pass


class NumberBox(_NoWheel, QSpinBox):
    pass


class ListBox(_NoWheel, QComboBox):
    pass
