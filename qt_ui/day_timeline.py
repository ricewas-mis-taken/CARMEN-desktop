"""A day drawn as hours: each block is a coloured card as tall as it is long, with a line at the time now."""
from datetime import datetime

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

import theme

HOUR_PX = 128             # a quarter hour fits one title line
GUTTER = 72
TOP = 14
MIN_CARD = 30
MAX_WIDTH = 1100


def _clock(moment):
    return f"{moment:%I:%M}".lstrip("0")


class DayTimeline(QWidget):
    """Titles only. Pressing a block opens its details in place."""
    allow = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._blocks, self._first, self._last, self._cards = [], 8, 18, []
        self.now = None          # tests set this
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self._open = None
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
        row.addStretch(1)
        row.addWidget(close)
        inside.addLayout(row)
        self.detail.hide()

    def set_blocks(self, blocks):
        """blocks: dicts with id, title, start, end (datetimes), and optionally note, color, done."""
        self._blocks = sorted(blocks, key=lambda b: (b["start"], b["end"]))
        now = self.now or datetime.now()
        first = min([b["start"].hour for b in self._blocks] + [now.hour])
        last = max([b["end"].hour + (1 if b["end"].minute else 0) for b in self._blocks] + [now.hour + 4])
        self._first, self._last = first, min(24, max(last, first + 6))
        self.setMinimumHeight(TOP * 2 + (self._last - self._first) * HOUR_PX)
        self._place_detail()
        self.update()

    def open_detail(self, block_id):
        self._open = str(block_id)
        self._place_detail()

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
        self.detail_allow.setVisible(bool(block.get("planned")))
        width = int(min(520, max(280, self.width() - GUTTER - 20)))
        self.detail.setFixedWidth(width)
        layout = self.detail.layout()
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.sizeHint().height()
        self.detail.setFixedHeight(height)
        top = min(int(rect.bottom()) + 4, self.height() - height - 4)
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
        for hour in range(self._first, self._last + 1):
            y = TOP + (hour - self._first) * HOUR_PX
            p.setPen(QPen(QColor("#E7E9F1"), 1))
            p.drawLine(GUTTER - 6, int(y), self.width() - 6, int(y))
            p.setPen(muted)
            label = f"{(hour - 1) % 12 + 1} {'AM' if hour % 24 < 12 else 'PM'}"
            p.drawText(QRectF(0, y - 10, GUTTER - 14, 20), Qt.AlignRight | Qt.AlignVCenter, label)
        title_font = QFont(base)
        title_font.setPixelSize(17)
        title_font.setWeight(QFont.DemiBold)
        p.setFont(title_font)
        accent = QColor(colours["accent"])
        self._cards = self.cards()
        for block, rect in self._cards:
            over = block.get("done") or block["end"] <= now
            current = not over and block["start"] <= now
            if str(block["id"]).startswith("free-"):      # a gap is just words, not another card
                if rect.height() < 28:                    # no room: the empty space says it
                    continue
                p.setPen(muted)
                p.drawText(rect.adjusted(20, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter,
                           f"Free, {block.get('note', '')}")
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(accent.darker(125) if current else QColor("#F4F4F8" if over else "#EAE8F4"))
            p.drawRoundedRect(rect, 10, 10)
            if not over and not current:
                p.setBrush(accent)
                p.drawRoundedRect(QRectF(rect.x() + 6, rect.y() + 6, 4, rect.height() - 12), 2, 2)
            p.setPen(QColor("#FFFFFF") if current else muted if over else ink)
            line = QRectF(rect.x() + 20, rect.y() + max(0, min(8, (rect.height() - 24) / 2)), rect.width() - 28, 24)
            p.drawText(line, Qt.AlignLeft | Qt.AlignVCenter, QFontMetrics(title_font).elidedText(
                " ".join(block["title"].split()), Qt.ElideRight, int(line.width())))
        if self._first <= now.hour < self._last:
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
        if block and str(block["id"]) != self._open:
            self.open_detail(block["id"])
        else:
            self.close_detail()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close_detail()
        else:
            super().keyPressEvent(event)
