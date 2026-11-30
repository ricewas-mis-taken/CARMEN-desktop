"""Labels can be highlighted and copied, except where selecting would break a click."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from qt_ui import selectable_text


def _selectable(label):
    return bool(label.textInteractionFlags() & Qt.TextSelectableByMouse)


def test_plain_label_becomes_selectable(qtbot, qapp):
    selectable_text.install(qapp)
    host = QWidget()
    QVBoxLayout(host).addWidget(label := QLabel("16 reviews due"))
    qtbot.addWidget(host)
    host.show()
    assert _selectable(label)


def test_label_on_a_clickable_card_stays_clickable(qtbot, qapp):
    selectable_text.install(qapp)

    class Card(QWidget):
        def mousePressEvent(self, event):
            pass

    host = QWidget()
    card = Card(host)
    label = QLabel("click me", card)
    button = QPushButton(host)
    inner = QLabel("in a button", button)
    opted = QLabel("no", host)
    opted.setProperty("selectable", False)
    qtbot.addWidget(host)
    host.show()
    assert not _selectable(label) and not _selectable(inner) and not _selectable(opted)
