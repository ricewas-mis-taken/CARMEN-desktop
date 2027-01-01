"""Mission Control: no page of its own. It slides in on the right when he tells Claude to direct his chats, as the list of a
job does on the left: the chats it is about, a line on each, and it leaves once he has had time to read it."""
from PySide6.QtCore import QPoint
from PySide6.QtGui import QGuiApplication

import mission
from qt_ui.work_panel import MARGIN, WIDTH, WorkPanel

_window = None


class MissionCard(WorkPanel):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Mission Control")

    def _read(self):
        items = [dict(i) for i in mission.items]
        # a job that is done closes like any other; a list of his chats is there to be read, so it stays longer
        self.linger = 30 if items and all(i["state"] == "left" for i in items) else None
        return items

    def _halt(self):
        mission.stop()

    def _heading(self):
        if self._finished and all(i["state"] == "left" for i in self._items):
            return "Your chats"
        return super()._heading()

    @staticmethod
    def _second(item):
        return item["note"][:90]

    def _place(self, shown):
        area = QGuiApplication.primaryScreen().availableGeometry()
        x = area.right() - WIDTH - MARGIN if shown else area.right() + 1
        return QPoint(x, area.top() + (area.height() - self.height()) // 2)


def show():
    global _window
    if _window is None:
        _window = MissionCard()
    _window.refresh()
