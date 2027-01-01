"""The switches for talking to Claude: its voice, and the microphone. Both off until he turns them on here."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

import hands
import theme
import voice

_window = None
ABOUT = ("Say \"Claude\" anywhere in the sentence, or turn on the third switch and just talk. \"Claude, stop\" makes it quiet, "
         "\"not you\" tells it that you meant somebody else.\n\n"
         "The microphone is on while it listens, and speech becomes text on this computer. Without the name, your questions and orders go to "
         "Claude with what you said just before, so it can tell if you meant it. Right after an answer, everything you say does. It asks before "
         "it sends, deletes or buys anything in an app, and stays out of passwords, sign-ins, payments and terminals.")
SHOWN = 4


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
        self.guess = QCheckBox("Answer me without \"Claude\"")
        self.guess.clicked.connect(lambda on: self._change(guess=on))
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
        self.test.clicked.connect(lambda: voice._say("Evening, boss. Everything is running. What do you need?"))
        self.teach = QPushButton("Teach it my voice")
        self.teach.clicked.connect(self._teach)
        self.speed = QSlider(Qt.Horizontal)
        self.speed.setRange(80, 180)
        self.speed.setValue(int(voice.settings()["speed"] * 100))
        self.speed.setAccessibleName("How fast it talks")
        self.speed.valueChanged.connect(lambda v: voice.set_speed(v / 100))
        for widget in (self.speak, self.listen, self.guess, self.apps, about, self.note, self.teach):
            layout.addWidget(widget)
        self.voices = QComboBox()
        self.voices.addItems(list(voice.VOICES))
        self.voices.setCurrentText(voice.settings()["voice"])
        self.voices.setAccessibleName("Its voice")
        self.voices.setStyleSheet("QComboBox{font-size:15px;padding:6px 10px;}")
        self.voices.textActivated.connect(self._pick)
        layout.addWidget(self.voices)
        row = QHBoxLayout()
        row.addWidget(QLabel("Slower"))
        row.addWidget(self.speed, 1)
        row.addWidget(QLabel("Faster"))
        layout.addLayout(row)
        layout.addWidget(self.test)
        self.heard = QVBoxLayout()
        self.heard.setSpacing(6)
        layout.addLayout(self.heard)
        self._shown = None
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

    def _pick(self, name):
        voice.set_voice(name)
        voice.hush()
        voice._say("Hey. This is what I sound like. Want to get that last problem done?")

    def _show_heard(self):
        """What it did with the last things it heard, and a button for when that was wrong."""
        lines = voice.lately()[-SHOWN:]
        if lines == self._shown:
            return
        self._shown = lines
        while self.heard.count():
            row = self.heard.takeAt(0)
            while row.count():
                old = row.takeAt(0).widget()
                old.hide()
                old.deleteLater()
        for when, text, what in reversed(lines):
            row = QHBoxLayout()
            label = QLabel(f"{when}  {text[:80] + ': ' if text else ''}{what}")
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setFixedWidth(412 - (110 if text else 0))
            label.setStyleSheet("font-size:14px;")
            label.ensurePolished()
            label.setFixedHeight(label.heightForWidth(label.width()))
            row.addWidget(label, 1)
            if text:
                wrong = QPushButton("Not for it" if what.startswith("answered") else "Was for it")
                wrong.setStyleSheet("QPushButton{font-size:14px;padding:5px 6px;}")
                wrong.setFixedWidth(100)
                wrong.clicked.connect(lambda _on, t=text, w=what, b=wrong: (voice.learn(t, not w.startswith("answered")), b.setText("Got it"), b.setEnabled(False)))
                row.addWidget(wrong, 0, Qt.AlignTop)
            self.heard.addLayout(row)
        self.layout().activate()
        self.setFixedHeight(self.layout().sizeHint().height())

    def _teach(self):
        voice.teach(not voice.status()["teach"])
        self.refresh()

    def _change(self, **switch):
        voice.change(**switch)
        self.refresh()

    def refresh(self):
        now = voice.status()
        self._show_heard()
        self.speak.setChecked(now["speak"])
        self.listen.setChecked(now["listen"])
        self.guess.setChecked(now["guess"])
        self.guess.setEnabled(now["listen"] and voice.knows_him())
        self.guess.setToolTip("" if voice.knows_him() else "Teach it your voice first, or it would answer everyone in the room")
        on = now["speak"] or now["listen"]
        self.note.setText(now["note"] or ("Listening." if now["listening"] else "Starting the microphone..." if now["listen"]
                                          and now["ready"] else "On." if on and now["ready"] else
                                          "The first time, it downloads the voice (about 900 MB)." if not now["ready"] else "Off."))
        self.test.setEnabled(bool(on and now["ready"] and not now["teach"]))
        self.teach.setEnabled(bool(now["ready"]))
        self.teach.setText("Cancel" if now["teach"] else "Teach it my voice again" if voice.knows_him() else "Teach it my voice")
        if now["teach"]:
            self.note.setText(now["teach"] if now["listening"] else "Starting the microphone...")


def open_panel(_parent=None):
    global _window
    if _window is None:
        _window = VoicePanel()
    _window.show()
    _window.raise_()
    _window.activateWindow()
    return _window
