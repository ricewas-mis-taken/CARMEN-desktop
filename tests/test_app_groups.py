from PySide6.QtWidgets import QApplication, QCheckBox

from qt_ui import app_groups


def _bar():
    QApplication.instance() or QApplication([])
    names = ["Discord", "Messages", "Steam", "TextEdit", "Google Chrome"]
    boxes = {n.lower(): (QCheckBox(n), n) for n in names}
    return app_groups.GroupBar(boxes, names), boxes


def _ticked(boxes):
    return sorted(k for box, k in boxes.values() if box.isChecked())


def test_a_whole_group_is_ticked_and_unticked_at_once():
    bar, boxes = _bar()
    bar.toggle("Social & chat")
    assert _ticked(boxes) == ["Discord", "Messages"]
    bar.toggle("Social & chat")
    assert _ticked(boxes) == []


def test_one_app_can_be_taken_back_out_of_a_ticked_group():
    bar, boxes = _bar()
    bar.toggle("Social & chat")
    boxes["messages"][0].setChecked(False)
    assert _ticked(boxes) == ["Discord"]
    assert not dict(bar._chips)["Social & chat"].isChecked()


def test_your_own_group_is_saved_and_reused():
    bar, boxes = _bar()
    boxes["steam"][0].setChecked(True)
    boxes["textedit"][0].setChecked(True)
    bar.save_ticked("Study blockers")
    for box, _ in boxes.values():
        box.setChecked(False)
    bar.toggle("Study blockers")
    assert _ticked(boxes) == ["Steam", "TextEdit"]
    app_groups.delete_group("Study blockers")
    assert app_groups.saved_groups() == {}


def test_search_narrows_the_list_without_unticking():
    bar, boxes = _bar()
    boxes["steam"][0].setChecked(True)
    bar.filter("disc")
    assert not boxes["discord"][0].isHidden() and boxes["steam"][0].isHidden()
    assert _ticked(boxes) == ["Steam"]
