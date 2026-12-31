from datetime import datetime

from PySide6.QtCore import QPoint, Qt

import plan_brain
from qt_ui import day_timeline, note_graph


def test_wiki_links_join_notes():
    names, links = plan_brain.graph({"A.md": "[[b]] [[B|again]] [[A]] [[missing]]", "B.md": "[[a#top]]",
                                     "C.md": "alone"})
    assert names == ["A.md", "B.md", "C.md"] and links == [(0, 1)]


def test_dragging_moves_a_note_and_pressing_opens_it(qtbot):
    view = note_graph.NoteGraph()
    qtbot.addWidget(view)
    view.resize(600, 500)
    view.set_graph(["A.md", "B.md"], [(0, 1)])
    view._timer.stop()
    opened = []
    view.opened.connect(opened.append)
    start = view.on_screen(0).toPoint()
    qtbot.mousePress(view, Qt.LeftButton, pos=start)
    qtbot.mouseMove(view, start + QPoint(60, 40))
    qtbot.mouseRelease(view, Qt.LeftButton, pos=start + QPoint(60, 40))
    view._timer.stop()
    assert not opened and (view.on_screen(0).toPoint() - start).manhattanLength() > 40
    qtbot.mouseClick(view, Qt.LeftButton, pos=view.on_screen(0).toPoint())
    assert opened == ["A.md"]


def test_details_show_only_after_pressing_and_short_blocks_keep_full_width(qtbot):
    view = day_timeline.DayTimeline()
    qtbot.addWidget(view)
    view.now = datetime(2027, 1, 4, 9, 0)
    view.resize(600, 800)
    blocks = [{"id": str(m), "title": "t", "note": "long words", "start": datetime(2027, 1, 4, 9, m),
               "end": datetime(2027, 1, 4, 9, m + 15)} for m in (0, 15)]
    view.set_blocks(blocks)
    view.show()
    rects = [r for _, r in view.cards()]
    assert rects[0].width() == rects[1].width() > 400 and not view.detail.isVisible()
    qtbot.mouseClick(view, Qt.LeftButton, pos=rects[0].center().toPoint())
    view.set_blocks(blocks)
    assert view.detail.isVisible() and view.detail_note.text() == "long words"
    qtbot.keyClick(view, Qt.Key_Escape)
    assert not view.detail.isVisible()
