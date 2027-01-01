"""The card Claude talks to him through while he works, and where he answers. It comes up by itself when there is
something to say, without taking the keyboard from what he is typing."""
import threading

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

import coach
import theme
import voice
from qt_ui import tool_window
from qt_ui.growing_entry import GrowingEntry

WIDTH = 400
SHOWN = 40
TALK_SHARE = 0.6           # of the screen's height; only a talk longer than that scrolls
MARGIN = 24
_window = None
_line = None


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
        self.entry = GrowingEntry("Answer")          # a long answer makes the box taller, it doesn't run off to the side
        self.entry.setStyleSheet("QPlainTextEdit{background:rgba(255,255,255,0.12);color:#F7F8FA;border:none;"
                                 "border-radius:10px;padding:4px 8px;font-size:15px;}")
        self.entry.returnPressed.connect(self._send)
        self.entry.document().documentLayout().documentSizeChanged.connect(lambda _s: QTimer.singleShot(0, self._place))
        self.entry.textChanged.connect(self._stay)
        row.addWidget(self.entry, 1)
        self.send = QPushButton("Send")
        self.send.setCursor(Qt.PointingHandCursor)
        self.send.setStyleSheet(f"QPushButton{{background:{theme.darken(self._accent, 0.2)};color:#FFFFFF;border:none;"
                                "border-radius:10px;padding:9px 16px;font-size:14px;font-weight:700;}"
                                "QPushButton:disabled{background:rgba(255,255,255,0.16);}")
        self.send.clicked.connect(self._send)
        row.addWidget(self.send, 0, Qt.AlignBottom)
        layout.addLayout(row)
        self.answered.connect(self._free)
        self._leaving = QTimer(self)
        self._leaving.setSingleShot(True)
        self._leaving.timeout.connect(self._leave)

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
        self.scroll.setFixedHeight(max(1, min(int(self._screen().height() * TALK_SHARE), height - self.talk.spacing())))
        self._place()

    def _place(self):
        """The bottom edge stays where it is and the card grows upwards. Its height is worked out here: left to
        itself the window gets taller a moment later, downwards, off the screen."""
        self.layout().activate()
        self.setFixedHeight(self.layout().sizeHint().height())
        if self._bottom is not None:
            self.move(self.x(), max(0, self._bottom - self.height()))

    def _screen(self):
        return (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()

    def close_when_read(self, text):
        """The talk is over: it closes by itself, after the time it takes to read (or say) the last line."""
        self._leaving.start(int(1000 * (4 + len(text.split()) / 3)))

    def _stay(self):
        self._leaving.stop()                     # he is writing back

    def _leave(self):
        if self.entry.text().strip() or not self.send.isEnabled():
            return
        if self.underMouse() or voice.speaking():
            self._leaving.start(2000)
            return
        self.close()

    def closeEvent(self, event):
        self._leaving.stop()
        if event.spontaneous() or self.sender() is not self._leaving:
            voice.hush()                         # he closed it: that also means stop talking
        super().closeEvent(event)

    def put_in_corner(self):
        area = QGuiApplication.primaryScreen().availableGeometry()
        self._bottom = area.bottom() - MARGIN
        self.move(QPoint(area.right() - self.width() - MARGIN, 0))
        self._place()

    def _send(self):
        text = self.entry.text().strip()[:1000]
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


class Line(QLabel):
    """What Claude said, in the corner for as long as it takes to read. It takes no focus; a click opens the chat."""

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("CoachLine")
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Open the chat")
        self.setFixedWidth(WIDTH - 60)
        self._gone = QTimer(self)
        self._gone.setSingleShot(True)
        self._gone.timeout.connect(self._go)

    def say(self, text):
        self._background = theme.darken(theme.current_colours()["accent"], 0.55)
        self.setStyleSheet("#CoachLine{background:transparent;color:#F7F8FA;font-size:15px;padding:12px 16px;}")
        self.setText(text)
        self.ensurePolished()
        self.setFixedHeight(self.heightForWidth(self.width()))
        area = QGuiApplication.primaryScreen().availableGeometry()
        self.move(area.right() - self.width() - MARGIN, area.bottom() - self.height() - MARGIN)
        self.show()
        self._gone.start(int(1000 * (3 + len(text.split()) / 3)))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._background))
        painter.drawRoundedRect(QRectF(self.rect()), 14, 14)
        painter.end()
        super().paintEvent(event)

    def _go(self):
        if self.underMouse():
            self._gone.start(1500)
        else:
            self.hide()

    def mousePressEvent(self, _event):
        self.hide()
        open_chat()


def open_chat():
    global _window
    if _window is None:
        _window = CoachCard()
    _window._leaving.stop()
    _window.refresh()
    _window.put_in_corner()
    tool_window.bring_up(_window, activate=False)


def show_message(message=None, spoken=False):
    """Called for every new line of the conversation. The chat never opens by itself: if it is closed, what Claude says is
    heard, or stands in the corner for a moment."""
    global _line
    if _window is not None and _window.isVisible():
        _window.refresh()
        _window._leaving.stop()
        if message and message.get("done"):
            _window.close_when_read(message["text"])
    elif message and message["who"] == "claude" and not spoken:
        _line = _line or Line()
        _line.say(message["text"])
