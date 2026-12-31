"""A day drawn as hours: each block is a coloured card as tall as it is long, with a line at the time now."""
from datetime import datetime

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QWidget

import theme

HOUR_PX = 92
GUTTER = 72
TOP = 14
MIN_CARD = 44
PALETTE = ("#5B6CF0", "#0F9D8A", "#C2571B", "#8B4FD8", "#C43D6B", "#2F7DC4")


class DayTimeline(QWidget):
    clicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._blocks, self._first, self._last, self._cards = [], 8, 18, []
        self.now = None          # tests set this
        self.setMouseTracking(True)

    def set_blocks(self, blocks):
        """blocks: dicts with id, title, start, end (datetimes), and optionally note, color, done."""
        self._blocks = sorted(blocks, key=lambda b: (b["start"], b["end"]))
        now = self.now or datetime.now()
        first = min([b["start"].hour for b in self._blocks] + [now.hour])
        last = max([b["end"].hour + (1 if b["end"].minute else 0) for b in self._blocks] + [now.hour + 4])
        self._first, self._last = first, min(24, max(last, first + 6))
        self.setMinimumHeight(TOP * 2 + (self._last - self._first) * HOUR_PX)
        self.update()

    def y_of(self, moment):
        return TOP + (moment.hour + moment.minute / 60 - self._first) * HOUR_PX

    def _lanes(self):
        """(block, lane, lanes in its cluster) so blocks at the same time sit side by side."""
        out, cluster, ends, until = [], [], [], None
        for b in self._blocks:
            top = self.y_of(b["start"])
            height = max(MIN_CARD, self.y_of(b["end"]) - top)
            if until is not None and top >= until:
                out += [(blk, lane, len(ends), t, h) for blk, lane, t, h in cluster]
                cluster, ends, until = [], [], None
            lane = next((i for i, end in enumerate(ends) if top >= end), len(ends))
            ends[lane:lane + 1] = [top + height]
            cluster.append((b, lane, top, height))
            until = max(until or 0, top + height)
        return out + [(blk, lane, len(ends), t, h) for blk, lane, t, h in cluster]

    def cards(self):
        width = max(80, self.width() - GUTTER - 10)
        return [(b, QRectF(GUTTER + lane * width / count, top + 2, width / count - 6, height - 4))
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
        title_font.setPixelSize(16)
        title_font.setWeight(QFont.DemiBold)
        self._cards = self.cards()
        for index, (block, rect) in enumerate(self._cards):
            colour = QColor(block.get("color") or PALETTE[index % len(PALETTE)])
            over = block.get("done") or block["end"] <= now
            fill = QColor("#F1F2F6") if over else QColor(colour)
            if not over:
                fill.setAlpha(34)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(rect, 10, 10)
            p.setBrush(muted if over else colour)
            p.drawRoundedRect(QRectF(rect.x() + 8, rect.y() + 9, 10, 10), 5, 5)
            x, w = rect.x() + 26, int(rect.width() - 34)
            p.setFont(title_font)
            p.setPen(muted if over else ink)
            when = f"{block['start']:%I:%M}".lstrip("0") + " to " + f"{block['end']:%I:%M}".lstrip("0")
            lines = [(title_font, muted if over else ink, block["title"])]
            lines.append((base, muted, when))
            if block.get("note"):
                lines.append((base, muted if over else ink, block["note"]))
            y = rect.y() + 4
            for font, pen, text in lines:
                if y + 20 > rect.bottom() + 1:
                    break
                p.setFont(font)
                p.setPen(pen)
                p.drawText(QRectF(x, y, w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                           QFontMetrics(font).elidedText(" ".join(text.split()), Qt.ElideRight, w))
                y += 20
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
        block = self._at(event.position())
        self.setCursor(Qt.PointingHandCursor if block else Qt.ArrowCursor)
        self.setToolTip("\n".join(x for x in (block["title"], block.get("note")) if x) if block else "")

    def mousePressEvent(self, event):
        block = self._at(event.position())
        if block and event.button() == Qt.LeftButton:
            self.clicked.emit(str(block["id"]))
