"""A day drawn as hours: each block is a coloured card as tall as it is long, with a line at the time now."""
from datetime import datetime

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

import plan_inbox
import theme

HOUR_PX = 150             # a ten minute break still fits a line of text
GUTTER = 84
TOP = 14
MIN_CARD = 30
PALETTE = ("#5B6CF0", "#0F9D8A", "#C2571B", "#8B4FD8", "#C43D6B", "#2F7DC4")
MAX_WIDTH = 1100


def _clock(moment):
    return f"{moment:%I:%M}".lstrip("0")


class DayTimeline(QWidget):
    """Titles only. Pressing a block opens its details in place."""
    allow = Signal(str)
    remove = Signal(str)       # an appointment
    opened = Signal()          # the details of a block came up

    def __init__(self, parent=None):
        super().__init__(parent)
        self._blocks, self._first, self._last, self._cards = [], 8, 18, []
        self.now = None          # tests set this
        self.today = True        # False when another day is shown: no line at the time now
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self._open, self._pressed_at = None, None
        self.detail = QFrame(self)
        self.detail.setObjectName("Detail")
        ink = theme.current_colours()["ink"]
        self.detail.setStyleSheet(
            f"QFrame#Detail{{background:#FFFFFF;border:2px solid {ink};border-radius:12px;}}"
            f"QLabel{{font-size:15px;color:{ink};background:transparent;}}"
            f"QPushButton{{font-size:14px;font-weight:600;color:{ink};background:#EEEDF5;border:none;"
            "border-radius:8px;padding:7px 14px;}")
        inside = QVBoxLayout(self.detail)
        inside.setContentsMargins(16, 14, 16, 14)
        self.detail_title, self.detail_when, self.detail_note = QLabel(), QLabel(), QLabel()
        self.detail_title.setStyleSheet("font-size:18px;font-weight:700;")
        for label in (self.detail_title, self.detail_when, self.detail_note):
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            inside.addWidget(label)
        row = QHBoxLayout()
        self.detail_allow = QPushButton("Allowed sites and apps")
        self.detail_allow.clicked.connect(lambda: self.allow.emit(self._open))
        close = QPushButton("Close")
        close.clicked.connect(self.close_detail)
        row.addWidget(self.detail_allow)
        self.detail_remove = QPushButton("Delete")
        self.detail_remove.setStyleSheet("QPushButton{color:#FFFFFF;background:#B3261E;}")
        self.detail_remove.clicked.connect(lambda: self.remove.emit(self._open))
        row.addWidget(self.detail_remove)
        row.addStretch(1)
        row.addWidget(close)
        inside.addLayout(row)
        self.detail.hide()

    def set_blocks(self, blocks):
        """blocks: dicts with id, title, start, end (datetimes), and optionally note, color, done."""
        self._blocks = sorted(blocks, key=lambda b: (b["start"], b["end"]))
        now = self.now or datetime.now()
        # start where the day's content starts, not at the top of the hour: that left a blank band
        clock = [now.hour + now.minute / 60] if self.today or not self._blocks else []
        first = min([b["start"].hour + b["start"].minute / 60 for b in self._blocks] + clock)
        last = max([b["end"].hour + (1 if b["end"].minute else 0) for b in self._blocks]
                   + ([now.hour + 4] if clock else []))
        self._first, self._last = first, min(24, max(last, first + 6))
        self.setMinimumHeight(int(TOP * 2 + (self._last - self._first) * HOUR_PX))
        self._place_detail()
        self.update()

    def open_detail(self, block_id, pressed_at=None):
        self._open, self._pressed_at = str(block_id), pressed_at
        self._place_detail()
        self.opened.emit()

    def close_detail(self):
        self._open = None
        self.detail.hide()

    def _place_detail(self):
        found = next(((b, r) for b, r in self.cards() if str(b["id"]) == self._open), None)
        if not found:
            self.close_detail()
            return
        block, rect = found
        self.detail_title.setText(block["title"])
        self.detail_when.setText(f"{_clock(block['start'])} to {_clock(block['end'])}")
        self.detail_note.setText(block.get("note") or "No details for this one.")
        appointment = str(block["id"]).startswith("fam-")
        self.detail_allow.setVisible(bool(block.get("planned")) and not appointment)
        self.detail_remove.setVisible(appointment)
        width = int(min(520, max(280, self.width() - GUTTER - 20)))
        self.detail.setFixedWidth(width)
        layout = self.detail.layout()
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.sizeHint().height()
        self.detail.setFixedHeight(height)
        under = int(rect.bottom()) + 4
        if self._pressed_at is not None:             # under a three hour block is off the screen
            under = min(under, int(self._pressed_at) + 14)
        top = min(under, self.height() - height - 4)
        self.detail.move(GUTTER, max(4, top))
        self.detail.show()
        self.detail.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._open:
            self._place_detail()

    def y_of(self, moment):
        return TOP + (moment.hour + moment.minute / 60 - self._first) * HOUR_PX

    def _lanes(self):
        """(block, lane, lanes in its cluster) so blocks at the same time sit side by side."""
        out, cluster, ends, until = [], [], [], None
        for b in self._blocks:
            top = self.y_of(b["start"])
            end = max(self.y_of(b["end"]), top + 1)       # overlap is about time, not the drawn height
            height = max(MIN_CARD, self.y_of(b["end"]) - top)
            if until is not None and top >= until:
                out += [(blk, lane, len(ends), t, h) for blk, lane, t, h in cluster]
                cluster, ends, until = [], [], None
            lane = next((i for i, end in enumerate(ends) if top >= end), len(ends))
            ends[lane:lane + 1] = [end]
            cluster.append((b, lane, top, height))
            until = max(until or 0, end)
        return out + [(blk, lane, len(ends), t, h) for blk, lane, t, h in cluster]

    def cards(self):
        width = max(80, min(MAX_WIDTH, self.width() - GUTTER - 10))
        return [(b, QRectF(GUTTER + lane * width / count, top + 1, width / count - 6, height - 2))
                for b, lane, count, top, height in self._lanes()]

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(self.rect()), 14, 14)
        colours = theme.current_colours()
        ink, muted = QColor(colours["ink"]), QColor(colours["muted"])
        now = self.now or datetime.now()
        base = QFont(self.font())
        base.setPixelSize(14)
        p.setFont(base)
        title_font = QFont(base)
        title_font.setPixelSize(17)
        title_font.setWeight(QFont.DemiBold)
        p.setFont(title_font)
        time_font = QFont(base)
        self._cards = self.cards()
        index = 0
        for block, rect in self._cards:
            if str(block["id"]).startswith("free-"):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#FFF4DC"))
                p.drawRoundedRect(rect, 10, 10)
                p.setFont(time_font)
                p.setPen(QColor("#7A5200"))
                # a long break says it at the top, with its time, like any block
                tall = rect.height() >= 56
                line = QRectF(rect.x() + 28, rect.y() + 7, rect.width() - 38, 24) if tall else \
                    rect.adjusted(28, 0, -10, 0)
                p.drawText(line, Qt.AlignLeft | Qt.AlignVCenter, f"Eat some pie, {block.get('note', '')}")
                if tall:
                    p.setPen(muted)
                    p.drawText(QRectF(0, line.y(), GUTTER - 14, 24), Qt.AlignRight | Qt.AlignVCenter,
                               _clock(block["start"]))
                continue
            rest = plan_inbox.is_rest(block)            # meals and breaks: grey, bold, and not one of the colours
            colour = QColor("#6B7080") if rest else QColor(PALETTE[index % len(PALETTE)])
            index += not rest
            over = block.get("done") or block["end"] <= now
            current = not over and block["start"] <= now
            fill = QColor("#F1F2F6") if over else QColor(colour)
            if not over:
                fill.setAlpha(70 if current else 34)
            p.setBrush(fill)
            p.setPen(QPen(colour, 2) if current else Qt.NoPen)
            p.drawRoundedRect(rect, 10, 10)
            p.setPen(Qt.NoPen)
            p.setBrush(muted if over else colour)
            tall = rect.height() >= 56
            p.setFont(title_font)
            p.setPen(muted if over else ink)
            top = rect.y() + (7 if tall else (rect.height() - 24) / 2)
            beside = block.get("beside")                # its times would print over those of the work next to it
            if not beside:
                p.drawText(QRectF(0, top, GUTTER - 14, 24), Qt.AlignRight | Qt.AlignVCenter, _clock(block["start"]))
            if tall and not beside:
                p.setFont(time_font)
                p.setPen(muted)
                p.drawText(QRectF(0, top + 24, GUTTER - 14, 20), Qt.AlignRight | Qt.AlignVCenter,
                           _clock(block["end"]))
            p.setPen(Qt.NoPen)
            p.setBrush(muted if over else colour)
            middle = rect.y() + (19 if tall else rect.height() / 2)
            p.drawEllipse(QRectF(rect.x() + 10, middle - 5, 10, 10))
            left, width = rect.x() + 28, rect.width() - 38
            title_font.setWeight(QFont.Bold if rest else QFont.DemiBold)
            p.setFont(title_font)
            p.setPen(muted if over else ink)
            p.drawText(QRectF(left, middle - 12, width, 24), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetrics(title_font).elidedText(" ".join(block["title"].split()), Qt.ElideRight,
                                                           int(width)))
            if tall:
                p.setFont(time_font)
                p.setPen(muted)
                minutes = int((block["end"] - block["start"]).total_seconds() // 60)
                p.drawText(QRectF(left, middle + 13, width, 22), Qt.AlignLeft | Qt.AlignVCenter, f"{_clock(block['start'])} to {_clock(block['end'])}" if beside else f"{minutes} min")
        if self.today and self._first <= now.hour + now.minute / 60 < self._last:
            y = self.y_of(now)
            p.setPen(QPen(QColor("#E5484D"), 2))
            p.drawLine(GUTTER - 6, int(y), self.width() - 6, int(y))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#E5484D"))
            p.drawEllipse(QRectF(GUTTER - 11, y - 5, 10, 10))

    def _at(self, pos):
        return next((b for b, rect in reversed(self.cards()) if rect.contains(pos)), None)

    def mouseMoveEvent(self, event):
        self.setCursor(Qt.PointingHandCursor if self._at(event.position()) else Qt.ArrowCursor)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        block = self._at(event.position())
        if block and str(block["id"]).startswith("free-"):
            block = None
        if block and str(block["id"]) != self._open:
            self.open_detail(block["id"], event.position().y())
        else:
            self.close_detail()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close_detail()
        else:
            super().keyPressEvent(event)
