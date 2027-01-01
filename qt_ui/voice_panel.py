"""The switches for talking to Claude: its voice, and the microphone. Both off until he turns them on here."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton, QVBoxLayout, QWidget

import hands
import theme
import voice

_window = None
ABOUT = ("Say \"Claude\" and then what you want: \"Claude, move physics 20 minutes back\", \"Claude, search binary search on "
         "YouTube\", \"Claude, remember that...\". \"Claude, stop\" makes it quiet.\n\n"
         "While it listens, the microphone is on all the time. Speech is turned into text on this computer and thrown away "
         "unless it starts with \"Claude\". Only what you say after that goes to Claude.\n\n"
         "When it uses an app, the words on that window go to Claude, and a strip on top of the screen has a Stop button. It asks you before "
         "it sends, deletes or buys anything, and stays out of passwords, sign-ins, payments and terminals.")


class VoicePanel(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Window)
        self.setWindowTitle("Voice")
        colours = theme.current_colours()
        ink = colours["ink"]
        self.setStyleSheet(f"QWidget{{background:#FFFFFF;color:{ink};font-size:15px;}}"
                           "QCheckBox{font-size:16px;font-weight:600;padding:6px 0;}"
                           f"QPushButton{{background:{ink};color:#FFFFFF;border:none;border-radius:10px;padding:9px 16px;"
                           "font-size:14px;font-weight:700;}QPushButton:disabled{background:#8D8AA3;}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)
        self.speak = QCheckBox("Claude says things out loud")
        self.listen = QCheckBox("Listen for \"Claude\"")
        self.apps = QCheckBox("Claude may use my other apps")
        self.apps.setChecked(hands.allowed())
        self.apps.clicked.connect(hands.allow)
        about = QLabel(ABOUT)
        about.setWordWrap(True)
        about.setStyleSheet("font-size:14px;")
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("font-size:14px;font-weight:600;")
        self.test = QPushButton("Hear it")
        self.test.clicked.connect(lambda: voice._say("Hey Lucas. Go lock in."))
        for widget in (self.speak, self.listen, self.apps, about, self.note, self.test):
            layout.addWidget(widget)
        self.setFixedWidth(460)
        about.ensurePolished()
        about.setFixedHeight(about.heightForWidth(460 - 48))      # a window doesn't ask wrapped text how tall it is
        self.note.setMinimumHeight(44)                            # two lines, so an error isn't cut off
        self.speak.clicked.connect(lambda on: self._change(speak=on))
        self.listen.clicked.connect(lambda on: self._change(listen=on))
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(500)
        self.refresh()

    def _change(self, **switch):
        voice.change(**switch)
        self.refresh()

    def refresh(self):
        now = voice.status()
        self.speak.setChecked(now["speak"])
        self.listen.setChecked(now["listen"])
        on = now["speak"] or now["listen"]
        self.note.setText(now["note"] or ("Listening." if now["listening"] else "Starting the microphone..." if now["listen"]
                                          and now["ready"] else "On." if on and now["ready"] else
                                          "The first time, it downloads the voice (about 550 MB)." if not now["ready"] else "Off."))
        self.test.setEnabled(bool(on and now["ready"]))


def open_panel(_parent=None):
    global _window
    if _window is None:
        _window = VoicePanel()
    _window.show()
    _window.raise_()
    _window.activateWindow()
    return _window
