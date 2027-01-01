"""The end-of-block card stays big enough for what it is asking."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from qt_ui import finish_card


def test_card_fits_every_step_after_the_first():
    app = QApplication.instance() or QApplication([])
    card = finish_card.FinishCard("USACO review: Blocked Billboard II")
    card.ask_over()
    card.show()
    app.processEvents()
    for step in (card.ask_end, card._what, card._left, card.ask_end):
        step()
        assert card.height() >= card.sizeHint().height() > 150
        app.processEvents()
        assert card.height() >= card.sizeHint().height()
    card._step("How did Blocked Billboard II go?", "This logs the review.",
               [[("Solved it alone", True, card.close), ("Needed help", False, card.close)],
                [("Don't log it", False, card.close)]])
    assert card.height() >= card.sizeHint().height() > 150
    card.close()
