"""The cover stays while the blocked window is in front and goes when he leaves it."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qt_ui import enforcer_overlay


def test_cover_stays_over_the_window_until_he_leaves(qtbot):
    here, went = [True], []
    cover = enforcer_overlay.show_cover(555, "Discord.exe", "Discord.exe is blocked", lambda: (10, 10, 600, 400),
                                        lambda hwnd: here[0], lambda: went.append(1))
    qtbot.addWidget(cover)
    assert cover.isVisible() and cover.geometry().width() > 100
    again = enforcer_overlay.show_cover(555, "Discord.exe", "x", lambda: (10, 10, 600, 400), lambda h: True, lambda: None)
    assert again is cover
    qtbot.wait(400)
    assert cover.isVisible()
    here[0] = False
    qtbot.waitUntil(lambda: not cover.isVisible(), timeout=2000)
    assert 555 not in enforcer_overlay._covers


def test_back_to_work_closes_it_and_goes_back(qtbot):
    went = []
    cover = enforcer_overlay.show_cover(556, "Discord.exe", "blocked", lambda: (0, 0, 600, 400),
                                        lambda h: True, lambda: went.append(1))
    qtbot.addWidget(cover)
    cover.back_button.click()
    assert went == [1] and not cover.isVisible()
