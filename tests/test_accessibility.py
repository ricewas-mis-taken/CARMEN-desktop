from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QPushButton, QVBoxLayout, QWidget

import theme
from qt_ui import focus_ring


def _lum(colour):
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_text_colours_are_readable_on_white():
    for name, colours in theme.THEMES.items():
        for token in ("ink", "muted", "faint"):
            ratio = 1.05 / (_lum(colours[token]) + 0.05)
            assert ratio >= 4.5, (name, token, round(ratio, 2))


def test_ring_shows_for_the_keyboard_only(qtbot):
    watcher = focus_ring.install()
    window = QWidget()
    layout = QVBoxLayout(window)
    first, second = QPushButton("One"), QPushButton("Two")
    layout.addWidget(first)
    layout.addWidget(second)
    qtbot.addWidget(window)
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    second.setFocus(Qt.TabFocusReason)
    assert watcher.ring is not None and watcher.ring.target is second
    first.setFocus(Qt.MouseFocusReason)
    assert watcher.ring is None


def test_symbol_buttons_have_a_name(qtbot, isolate_review_db, isolate_state, isolate_config):
    import board_store
    from qt_ui import board_tab, home_tab, review_tab, scribe_tab, tasks_tab, focus_tab, today_tab, history_viewer
    board_store.create_task("Essay", 5)
    pages = [board_tab.BoardTab(), home_tab.HomeTab(), review_tab.ReviewTab(), scribe_tab.ScribeTab(),
             tasks_tab.TasksTab(), focus_tab.FocusTab(), today_tab.TodayTab()]
    nameless = []
    for page in pages:
        qtbot.addWidget(page)
        for button in page.findChildren(QAbstractButton):
            text = button.text().strip()
            symbol = not any(c.isalnum() for c in text)
            icon_only = symbol and (text or not button.icon().isNull())
            if icon_only and not button.accessibleName():
                nameless.append((type(page).__name__, text, button.toolTip()))
    assert not nameless, nameless
