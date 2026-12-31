"""The card Claude talks to him through while he works, and where he answers. It comes up by itself when there is
something to say, without taking the keyboard from what he is typing."""
import threading

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

import coach
import theme
from qt_ui import tool_window

WIDTH = 400
SHOWN = 40
TALK_HEIGHT = 340          # more than this scrolls
MARGIN = 24
_window = None


class CoachCard(QWidget):
    answered = Signal()

    def __init__(self, reply=coach.reply):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        tool_window.keep_visible(self)
        self.setWindowTitle("Carmen Focus: coach")
        self.setFixedWidth(WIDTH)
        self._reply, self._drag, self._bottom = reply, None, None
        colours = theme.current_colours()
        self._background, self._accent, faint = colours["sidebar"], colours["accent"], colours["faint"]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 18)
        layout.setSpacing(10)
        head = QHBoxLayout()
        self.title = QLabel("Claude")
        self.title.setStyleSheet(f"color:{faint};font-size:14px;font-weight:600;")
        head.addWidget(self.title, 1)
        close = QPushButton("Close")
        close.setCursor(Qt.PointingHandCursor)
        close.setStyleSheet(f"QPushButton{{color:{faint};background:transparent;border:none;font-size:14px;}}"
                            "QPushButton:hover{color:#FFFFFF;}")
        close.clicked.connect(self.close)
        head.addWidget(close)
        layout.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        holder = QWidget()
        holder.setStyleSheet("background:transparent;")
        self.talk = QVBoxLayout(holder)
        self.talk.setContentsMargins(0, 0, 8, 0)
        self.talk.setSpacing(8)
        self.scroll.setWidget(holder)
        self.scroll.viewport().setAutoFillBackground(False)
        bar = self.scroll.verticalScrollBar()
        bar.rangeChanged.connect(lambda _low, high: bar.setValue(high))
        layout.addWidget(self.scroll)
        row = QHBoxLayout()
        self.entry = QLineEdit(placeholderText="Answer")
        self.entry.setMaxLength(1000)
        self.entry.setStyleSheet("QLineEdit{background:rgba(255,255,255,0.12);color:#F7F8FA;border:none;"
                                 "border-radius:10px;padding:9px 12px;font-size:15px;}")
        self.entry.returnPressed.connect(self._send)
        row.addWidget(self.entry, 1)
        self.send = QPushButton("Send")
        self.send.setCursor(Qt.PointingHandCursor)
        self.send.setStyleSheet(f"QPushButton{{background:{theme.darken(self._accent, 0.2)};color:#FFFFFF;border:none;"
                                "border-radius:10px;padding:9px 16px;font-size:14px;font-weight:700;}"
                                "QPushButton:disabled{background:rgba(255,255,255,0.16);}")
        self.send.clicked.connect(self._send)
        row.addWidget(self.send)
        layout.addLayout(row)
        self.answered.connect(self._free)

    def refresh(self):
        while self.talk.count():
            old = self.talk.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        width, height = WIDTH - 40 - 8, 0
        for message in coach.thread()[-SHOWN:]:
            mine = message["who"] == "me"
            label = QLabel(message["text"])
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            label.setStyleSheet("color:#F7F8FA;font-size:15px;border-radius:10px;padding:9px 12px;background:"
                                + (f"{theme.darken(self._accent, 0.2)};margin-left:40px;" if mine
                                   else "rgba(255,255,255,0.10);"))
            label.ensurePolished()
            label.setFixedHeight(label.heightForWidth(width))
            height += label.height() + self.talk.spacing()
            self.talk.addWidget(label)
        self.scroll.setFixedHeight(max(1, min(TALK_HEIGHT, height - self.talk.spacing())))
        self._place()

    def _place(self):
        """The bottom edge stays where it is and the card grows upwards. Its height is worked out here: left to
        itself the window gets taller a moment later, downwards, off the screen."""
        self.layout().activate()
        self.setFixedHeight(self.layout().sizeHint().height())
        if self._bottom is not None:
            self.move(self.x(), max(0, self._bottom - self.height()))

    def put_in_corner(self):
        area = QGuiApplication.primaryScreen().availableGeometry()
        self._bottom = area.bottom() - MARGIN
        self.move(QPoint(area.right() - self.width() - MARGIN, 0))
        self._place()

    def _send(self):
        text = self.entry.text().strip()
        if not text or not self.send.isEnabled():
            return
        self.entry.clear()
        self.send.setEnabled(False)
        self.title.setText("Claude is thinking...")

        def work():
            try:
                self._reply(text)
            finally:
                self.answered.emit()

        threading.Thread(target=work, daemon=True).start()

    def _free(self):
        self.send.setEnabled(True)
        self.title.setText("Claude")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _event):
        if self._drag is not None:
            self._bottom = self.y() + self.height()
        self._drag = None

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._background))
        painter.drawRoundedRect(QRectF(self.rect()), 18, 18)


def show_message(_message=None):
    """Called for every new line of the conversation. His own words never open the card by themselves."""
    global _window
    opened = _window is not None and _window.isVisible()
    if not opened and _message and _message["who"] == "me":
        return
    if _window is None:
        _window = CoachCard()
    _window.refresh()
    if not opened:
        _window.put_in_corner()
        tool_window.bring_up(_window, activate=False)
