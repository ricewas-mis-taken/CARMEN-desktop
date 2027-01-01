"""The Carmen tab: talking to Claude (its voice and the microphone, both off until he turns them on here) and what was
last said, both ways. Claude's hands can't use anything on this page (see carmen_hands)."""
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

import hands
import theme
import voice

SHOWN = 30


class VoiceTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        colours = theme.current_colours()
        ink, muted = colours["ink"], colours["muted"]
        self.setStyleSheet(
            f"QLabel{{color:{ink};font-size:14px;background:transparent;}}"
            f"QLabel#Muted{{color:{muted};}}"
            "QFrame#Note{background:#FFFFFF;border:none;border-radius:14px;}"
            f"QCheckBox{{color:{ink};font-size:16px;font-weight:600;background:transparent;}}"
            f"QPushButton#Act{{background:#FFFFFF;color:{ink};border:1px solid #D4D6E0;border-radius:9px;"
            "padding:7px 14px;font-size:14px;font-weight:600;}"
            f"QPushButton#Primary{{background:{ink};color:#FFFFFF;border:none;border-radius:9px;"
            "padding:8px 16px;font-size:14px;font-weight:700;}QPushButton#Primary:disabled,QPushButton#Act:disabled{color:#5E5B75;background:#ECEDF3;}"
            "QComboBox{font-size:15px;padding:6px 10px;}")
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        title = QLabel("Carmen")
        title.setStyleSheet(f"font-size:28px;font-weight:700;color:{ink};")
        root.addWidget(title)
        self.note = self._text(root, "")
        self.note.setStyleSheet("font-weight:600;")

        talking = self._card(root, "Talking")
        self.speak = self._switch(talking, "Claude says things out loud", "Say \"stop\" or press Esc to make it quiet.")
        self.listen = self._switch(talking, "Listen for \"Claude\"", "Say the name anywhere in the sentence. Speech becomes text on this computer.")
        self.guess = self._switch(talking, "Answer me without \"Claude\"",
                                  "What you say goes to Claude with the words just before, so it can tell if you meant it.")
        self.ptt = self.hold = None
        if sys.platform == "darwin":
            self.listen.hide()                              # the microphone is never left open on a Mac
            self.guess.hide()
            self.ptt = self._switch(talking, "Hold Control Command H to talk", "The microphone is open only while you hold it down.")
            self.ptt.clicked.connect(lambda on: self._change(ptt=on))
            self.hold = QPushButton("Hold to talk")
            self.hold.setObjectName("Primary")
            self.hold.pressed.connect(lambda: voice.talk(True))
            self.hold.released.connect(lambda: voice.talk(False))
            talking.addWidget(self.hold)
        self.apps = self._switch(talking, "Claude may use my other apps",
                                 "It asks before it sends, deletes or buys, and stays out of passwords, sign-ins, payments and terminals.")
        self.speak.clicked.connect(lambda on: self._change(speak=on))
        self.listen.clicked.connect(lambda on: self._change(listen=on))
        self.guess.clicked.connect(lambda on: self._change(guess=on))
        self.apps.clicked.connect(hands.allow)

        sound = self._card(root, "Its voice")
        self.voices = QComboBox()
        self.voices.addItems(list(voice.VOICES))
        self.voices.setAccessibleName("Its voice")
        self.voices.textActivated.connect(self._pick)
        sound.addWidget(self.voices)
        row = QHBoxLayout()
        row.addWidget(QLabel("Slower"))
        self.speed = QSlider(Qt.Horizontal)
        self.speed.setRange(80, 180)
        self.speed.setAccessibleName("How fast it talks")
        self.speed.valueChanged.connect(lambda v: voice.set_speed(v / 100))
        row.addWidget(self.speed, 1)
        row.addWidget(QLabel("Faster"))
        sound.addLayout(row)
        buttons = QHBoxLayout()
        self.test = QPushButton("Hear it", objectName="Primary")
        self.test.clicked.connect(lambda: voice._say("Evening, boss. Everything is running. What do you need?", keep=False))
        self.teach = QPushButton("Teach it my voice", objectName="Act")
        self.teach.clicked.connect(self._teach)
        for button in (self.test, self.teach):
            button.setCursor(Qt.PointingHandCursor)
            buttons.addWidget(button)
        buttons.addStretch(1)
        sound.addLayout(buttons)

        self.heard = self._card(root, "Last spoken")
        self.rows = QVBoxLayout()
        self.rows.setSpacing(10)
        self.heard.addLayout(self.rows)
        root.addStretch(1)
        self._shown = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)

    def _card(self, root, heading):
        card = QFrame(objectName="Note")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(10)
        label = QLabel(heading)
        label.setStyleSheet("font-size:18px;font-weight:700;")
        layout.addWidget(label)
        root.addWidget(card)
        return layout

    def _text(self, layout, words, name=""):
        label = QLabel(words, objectName=name)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    def _switch(self, layout, words, about):
        box = QCheckBox(words)
        box.setCursor(Qt.PointingHandCursor)
        layout.addWidget(box)
        self._text(layout, about, "Muted").setContentsMargins(35, 0, 0, 8)      # under its switch, not under the box
        return box

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._timer.start(500)

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def _pick(self, name):
        voice.set_voice(name)
        voice.hush()
        voice._say("Hey. This is what I sound like. Want to get that last problem done?", keep=False)

    def _show_spoken(self):
        """Newest first: what he said, what Claude said back, and a button when it guessed wrong about who was meant."""
        lines = voice.spoken()[-SHOWN:]
        if lines == self._shown:
            return
        self._shown = lines
        while self.rows.count():
            old = self.rows.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        if not lines:
            self._text(self.rows, "Nothing yet. Turn on listening and say \"Claude\".", "Muted")
        for line in reversed(lines):
            holder = QWidget()
            holder.setStyleSheet("background:transparent;")
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(12)
            when = QLabel(line["at"], objectName="Muted")
            when.setFixedWidth(44)
            row.addWidget(when, 0, Qt.AlignTop)
            words = QVBoxLayout()
            words.setSpacing(2)
            text, what = line["text"], line.get("what", "")
            self._text(words, f"{'Carmen' if line['who'] == 'carmen' else 'You'}: {text}" if text else what)
            if text and what:
                self._text(words, what, "Muted")
            row.addLayout(words, 1)
            if text and what:
                wrong = QPushButton("Not for it" if what.startswith("answered") else "Was for it", objectName="Act")
                wrong.clicked.connect(lambda _on, t=text, w=what, b=wrong: (voice.learn(t, not w.startswith("answered")), b.setText("Got it"), b.setEnabled(False)))
                row.addWidget(wrong, 0, Qt.AlignTop)
            self.rows.addWidget(holder)

    def _teach(self):
        voice.teach(not voice.status()["teach"])
        self.refresh()

    def _change(self, **switch):
        voice.change(**switch)
        self.refresh()

    def refresh(self):
        now = voice.status()
        self._show_spoken()
        self.speak.setChecked(now["speak"])
        self.listen.setChecked(now["listen"])
        self.guess.setChecked(now["guess"])
        self.apps.setChecked(hands.allowed())
        if self.ptt:
            self.ptt.setChecked(now["ptt"])
            self.hold.setEnabled(bool(now["ready"]))
        self.guess.setEnabled(now["listen"] and voice.knows_him())
        self.guess.setToolTip("" if voice.knows_him() else "Teach it your voice first, or it would answer everyone in the room")
        self.voices.setCurrentText(now["voice"])
        if not self.speed.isSliderDown():
            self.speed.blockSignals(True)
            self.speed.setValue(int(now["speed"] * 100))
            self.speed.blockSignals(False)
        on = now["speak"] or now["listen"] or (self.ptt is not None and now["ptt"])
        self.note.setText(now["note"] or ("Listening." if now["listening"] else "Starting the microphone..." if now["listen"]
                                          and now["ready"] else "On." if on and now["ready"] else
                                          "The first time, it downloads the voice (about 900 MB)." if not now["ready"] else "Off."))
        self.test.setEnabled(bool(on and now["ready"] and not now["teach"]))
        self.teach.setEnabled(bool(now["ready"]))
        self.teach.setText("Cancel" if now["teach"] else "Teach it my voice again" if voice.knows_him() else "Teach it my voice")
        if now["teach"]:
            self.note.setText(now["teach"] if now["listening"] else "Starting the microphone...")


def open_panel(_parent=None):
    """The Carmen tab, brought to the front."""
    import assistant
    assistant.open_page("carmen")
