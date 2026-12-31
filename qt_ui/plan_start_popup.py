"""The "ready?" card shown before a planned block locks. Looks like the mini timer."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

import plan_inbox
import theme

_window = None
WIDTH = 390


class ReadyCard(QWidget):
    def __init__(self, block, snoozes_left, can_put_off, choose):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)     # never steals what he is typing
        self.setWindowTitle("Carmen Focus: ready?")
        self.setFixedWidth(WIDTH)
        self._choose = choose
        colours = theme.current_colours()
        self._background = colours["sidebar"]
        accent = colours["accent"]

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(10)
        small = "color:%s;font-size:14px;" % colours["faint"]
        layout.addWidget(self._label("Ready?", small))
        layout.addWidget(self._label(block["title"], "color:#F7F8FA;font-size:20px;font-weight:600;"))
        if block["todo"]:
            layout.addWidget(self._label(block["todo"], "color:#F7F8FA;font-size:14px;"))
        layout.addWidget(self._label(f"Until {block['end']:%H:%M}. Starts by itself in "
                                     f"{plan_inbox.ANSWER_SECONDS // 60} minutes.", small))

        filled = ("QPushButton{background:%s;color:#FFFFFF;border:none;border-radius:15px;padding:0 10px;"
                  "font-size:14px;font-weight:600;}QPushButton:hover{background:%s;}")
        self.start = self._button("Start now", filled % (accent, theme.darken(accent, 0.12)))
        self.start.clicked.connect(lambda: self._done("start"))
        layout.addWidget(self.start)

        quiet = filled % ("rgba(255,255,255,0.14)", "rgba(255,255,255,0.24)")
        row = QHBoxLayout()
        self.snooze = self._button(f"{plan_inbox.SNOOZE_MINUTES} more min ({snoozes_left} left)", quiet)
        self.snooze.clicked.connect(lambda: self._done("snooze"))
        self.snooze.setVisible(snoozes_left > 0)
        row.addWidget(self.snooze)
        self.later = self._button("Something came up", quiet)
        self.later.clicked.connect(self._ask_why)
        self.later.setVisible(can_put_off)
        row.addWidget(self.later)
        layout.addLayout(row)

        self.reason = QLineEdit(placeholderText=f"What came up? Enter = back in {plan_inbox.LATER_MINUTES} min")
        self.reason.setStyleSheet("QLineEdit{background:rgba(255,255,255,0.10);color:#F7F8FA;border:none;"
                                  "border-radius:10px;padding:7px 10px;font-size:14px;}")
        self.reason.returnPressed.connect(self._put_off)
        self.reason.hide()
        layout.addWidget(self.reason)

    def _label(self, text, style):
        label = QLabel(text)
        label.setTextFormat(Qt.PlainText)     # the text comes from a synced file
        label.setWordWrap(True)
        label.setStyleSheet(style)
        return label

    def _button(self, text, style):
        button = QPushButton(text)
        button.setMinimumHeight(30)
        button.setCursor(Qt.PointingHandCursor)
        button.setStyleSheet(style)
        return button

    def _ask_why(self):
        self.reason.show()
        self.adjustSize()
        self.activateWindow()
        self.reason.setFocus()

    def _put_off(self):
        if self.reason.text().strip():
            self._done("later", self.reason.text())

    def _done(self, choice, reason=""):
        self.close()
        self._choose(choice, reason)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._background))
        painter.drawRoundedRect(self.rect(), 18, 18)


def close_popup():
    global _window
    if _window is not None:
        _window.close()
        _window = None


def show_ready(block, snoozes_left, can_put_off, choose):
    global _window
    close_popup()
    _window = ReadyCard(block, snoozes_left, can_put_off, choose)
    _window.adjustSize()
    screen = QGuiApplication.primaryScreen().availableGeometry()
    _window.move(screen.right() - _window.width() - 24, screen.bottom() - _window.height() - 24)
    _window.show()
