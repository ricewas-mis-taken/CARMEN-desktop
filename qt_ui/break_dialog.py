"""Pick the first and last day of a break on a calendar."""
from datetime import date, timedelta

from PySide6.QtCore import QDate, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QTextCharFormat
from PySide6.QtWidgets import QCalendarWidget, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

import breaks
import theme

_DEFAULT_DAYS = 7


class _RangeCalendar(QCalendarWidget):
    changed = Signal()

    """A month grid that paints the chosen span as one soft band. The first click sets the first day, the
    second the last."""

    def __init__(self, accent, ink):
        super().__init__()
        self._accent, self._ink = QColor(accent), QColor(ink)
        self._today = QDate.currentDate()
        self.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.setHorizontalHeaderFormat(QCalendarWidget.ShortDayNames)
        self.setFirstDayOfWeek(Qt.Monday)
        self.setGridVisible(False)
        header = QTextCharFormat()                      # quiet weekday names, weekends included
        header.setForeground(QColor("#8A93A6"))
        header.setBackground(QColor("#FFFFFF"))
        for weekday in Qt.DayOfWeek:
            self.setWeekdayTextFormat(weekday, header)
        self.setMinimumDate(self._today)
        self.setMaximumDate(self._today.addDays(breaks.MAX_AHEAD_DAYS))
        self.first, self.last = self._today, self._today
        self._picking_last = False
        self.clicked.connect(self._click)
        self.setMinimumSize(420, 320)
        self.selectionChanged.connect(self.updateCells)
        self.setStyleSheet(
            "QCalendarWidget QWidget{font-size:15px;background:#FFFFFF;color:#1B2230;}"
            "QCalendarWidget QWidget#qt_calendar_navigationbar{background:#FFFFFF;}"
            f"QCalendarWidget QToolButton{{color:{ink};background:transparent;border:none;font-size:17px;"
            "font-weight:700;padding:6px 12px;}}"
            "QCalendarWidget QAbstractItemView{selection-background-color:transparent;outline:0;border:none;}")

    def set_span(self, first, last):
        self.first, self.last = first, last
        self._picking_last = False
        self.setSelectedDate(last)
        self.updateCells()
        self.changed.emit()

    def _click(self, day):
        if self._picking_last and day >= self.first:
            self.set_span(self.first, min(day, self.first.addDays(breaks.MAX_DAYS - 1)))
            return
        self.set_span(day, day)
        self._picking_last = True

    def paintCell(self, painter, rect, day):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(rect, QColor("#FFFFFF"))
        first, last = self.first, self.last
        inside = first <= day <= last
        ends = day in (first, last)
        cell = QRectF(rect).adjusted(0, 4, 0, -4)
        if inside:
            band = QColor(self._accent)
            band.setAlpha(45)
            left = cell.center().x() if day == first else cell.left()
            right = cell.center().x() if day == last else cell.right()
            painter.fillRect(QRectF(left, cell.top(), max(0.0, right - left), cell.height()), band)
        if inside and ends:
            size = cell.height()
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._accent)
            painter.drawEllipse(QRectF(cell.center().x() - size / 2, cell.top(), size, size))
        font = QFont(painter.font())
        font.setPixelSize(15)
        font.setBold(ends and inside)
        painter.setFont(font)
        usable = self.minimumDate() <= day <= self.maximumDate() and day.month() == self.monthShown()
        painter.setPen(QColor("#FFFFFF") if ends and inside else self._ink if usable else QColor("#B8C0CC"))
        painter.drawText(rect, Qt.AlignCenter, str(day.day()))
        painter.restore()


class BreakDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        colours = theme.current_colours()
        ink, accent = colours["ink"], colours["accent"]
        self.setWindowTitle("Take a break")
        self.setStyleSheet("QDialog{background:#FFFFFF;}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(14)

        title = QLabel("Take a break")
        title.setStyleSheet(f"font-size:24px;font-weight:700;color:{ink};")
        layout.addWidget(title)
        hint = QLabel("Click your first day off, then your last. Your streak, goals and reviews wait for you.")
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size:15px;color:#5A6070;")
        layout.addWidget(hint)

        quick = QHBoxLayout()
        pill = (f"QPushButton{{background:#F1F4F9;color:{ink};border:none;border-radius:16px;font-size:14px;"
                "font-weight:600;padding:8px 16px;}QPushButton:hover{background:#E4E9F2;}")
        for text, days in (("3 days", 3), ("1 week", 7), ("2 weeks", 14), ("1 month", 30)):
            chip = QPushButton(text)
            chip.setAutoDefault(False)
            chip.setStyleSheet(pill)
            chip.clicked.connect(lambda _c=False, n=days: self.pick(n))
            quick.addWidget(chip)
        quick.addStretch(1)
        layout.addLayout(quick)

        self.calendar = _RangeCalendar(accent, ink)
        layout.addWidget(self.calendar)

        self._summary = QLabel()
        self._summary.setStyleSheet(f"font-size:16px;font-weight:700;color:{ink};")
        layout.addWidget(self._summary)

        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setStyleSheet(pill)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        go = QPushButton("Start break")
        go.setStyleSheet(f"QPushButton{{background:{ink};color:#FFFFFF;border:none;border-radius:16px;"
                         "font-size:14px;font-weight:700;padding:8px 22px;}")
        go.clicked.connect(self._start)
        row.addWidget(go)
        layout.addLayout(row)

        self.calendar.changed.connect(self._describe)
        self.pick(_DEFAULT_DAYS)

    def pick(self, days):
        """A preset length, from the first day already chosen."""
        first = self.calendar.first
        self.calendar.set_span(first, first.addDays(days - 1))

    def first_day(self):
        return self.calendar.first.toPython()

    def last_day(self):
        return self.calendar.last.toPython()

    def _describe(self):
        first, last = self.first_day(), self.last_day()
        days = (last - first).days + 1
        back = last + timedelta(days=1)
        starts = "" if first == date.today() else f" from {first:%b} {first.day}"
        self._summary.setText(f"{days} day{'' if days == 1 else 's'} off{starts}. Back {back:%A, %b} {back.day}.")

    def _start(self):
        if breaks.start(self.last_day(), self.first_day()) is not None:
            self.accept()
        else:
            self._summary.setText("A break is already running or booked.")
