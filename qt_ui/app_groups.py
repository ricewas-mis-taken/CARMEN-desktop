"""Groups in the blocklist picker: tick a whole kind of app at once, save your own sets, and search.

Built-in groups come from the app's name (Games, Social & chat, ...). Your own groups are the names you saved,
kept in config.json under "appGroups"."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QInputDialog, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget

import config
import process_aliases
import screentime_categories

_SOCIAL = {"discord", "messages", "facetime", "whatsapp", "telegram", "signal", "slack", "snapchat", "instagram",
           "messenger", "wechat", "teams", "skype", "zoom", "zoom.us"}
_BROWSERS = {"chrome", "msedge", "safari", "firefox", "arc", "bravebrowser", "brave", "opera", "vivaldi"}
BUILT_IN = ("Social & chat", "Games", "Entertainment", "Browsers")
_MAX_PER_ROW = 4

_CHIP = ("QPushButton{background:#F4F5F8;border:1.5px solid transparent;border-radius:13px;padding:6px 11px;"
         "font-size:12.5px;font-weight:600;}QPushButton:hover{background:#E7E3FB;}"
         "QPushButton:checked{background:#E7E3FB;border-color:#8B7BE8;}")


def group_of(process_name):
    key = process_aliases.canonical(process_name)
    if key in _SOCIAL:
        return "Social & chat"
    if key in _BROWSERS:
        return "Browsers"
    return screentime_categories.categorize_app(process_name)


def saved_groups():
    groups = config.load_config().get("appGroups") or {}
    return {str(n): [str(a) for a in apps] for n, apps in groups.items() if isinstance(apps, list)}


def save_group(name, apps):
    config.update_config(lambda cfg: cfg.update({"appGroups": {**(cfg.get("appGroups") or {}), name: sorted(apps)}}))


def delete_group(name):
    config.update_config(lambda cfg: cfg.update(
        {"appGroups": {k: v for k, v in (cfg.get("appGroups") or {}).items() if k != name}}))


class GroupBar(QWidget):
    """checkboxes: the checklist's live {key_lower: (QCheckBox, key)}. app_keys: the keys that are apps
    (browser-profile rows are never part of a group)."""

    def __init__(self, checkboxes, app_keys):
        super().__init__()
        self._boxes = checkboxes
        self._apps = {k.lower() for k in app_keys}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search apps")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        layout.addWidget(self.search)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(6)
        layout.addLayout(self._rows)
        self._chips = []
        for box, _key in self._boxes.values():
            box.toggled.connect(self._sync)
        self.rebuild()

    def members(self, name):
        if name in BUILT_IN:
            return [k for k in self._apps if group_of(self._boxes[k][1]) == name]
        wanted = {process_aliases.canonical(a) for a in saved_groups().get(name, [])}
        return [k for k in self._apps if process_aliases.canonical(self._boxes[k][1]) in wanted]

    def toggle(self, name):
        """Ticks the whole group, or unticks it if it is already all ticked."""
        keys = self.members(name)
        on = not all(self._boxes[k][0].isChecked() for k in keys)
        for k in keys:
            self._boxes[k][0].setChecked(on)
        self._sync()

    def filter(self, text):
        wanted = text.strip().lower()
        for box, _key in self._boxes.values():
            box.setVisible(wanted in box.text().lower())

    def save_ticked(self, name):
        ticked = [self._boxes[k][1] for k in self._apps if self._boxes[k][0].isChecked()]
        if name.strip() and ticked and name.strip() not in BUILT_IN:
            save_group(name.strip(), ticked)
            self.rebuild()

    def _ask_name(self):
        name, ok = QInputDialog.getText(self, "Save group", "Name for the ticked apps:")
        if ok:
            self.save_ticked(name)

    def _menu(self, chip, name):
        menu = QMenu(chip)
        menu.addAction(f"Delete group “{name}”", lambda: (delete_group(name), self.rebuild()))
        menu.exec(chip.mapToGlobal(chip.rect().bottomLeft()))

    def _chip(self, text, checkable=True):
        chip = QPushButton(text.replace("&", "&&"))      # a single & is a hidden shortcut mark, not a letter
        chip.setCheckable(checkable)
        chip.setCursor(Qt.PointingHandCursor)
        chip.setStyleSheet(_CHIP)
        return chip

    def rebuild(self):
        while self._rows.count():
            row = self._rows.takeAt(0).layout()
            while row.count():
                widget = row.takeAt(0).widget()
                if widget is not None:
                    widget.setParent(None)
                    widget.deleteLater()
        self._chips = []
        row = None
        names = [n for n in BUILT_IN if self.members(n)] + sorted(saved_groups())
        buttons = []
        for name in names:
            chip = self._chip(f"{name} ({len(self.members(name))})")
            chip.clicked.connect(lambda _=False, n=name: self.toggle(n))
            if name not in BUILT_IN:
                chip.setToolTip("Right-click to delete this group")
                chip.setContextMenuPolicy(Qt.CustomContextMenu)
                chip.customContextMenuRequested.connect(lambda _p, c=chip, n=name: self._menu(c, n))
            self._chips.append((name, chip))
            buttons.append(chip)
        save = self._chip("+ Save ticked as group", checkable=False)
        save.clicked.connect(self._ask_name)
        buttons.append(save)
        for index, button in enumerate(buttons):
            if index % _MAX_PER_ROW == 0:
                row = QHBoxLayout()
                row.setSpacing(6)
                self._rows.addLayout(row)
            row.addWidget(button)
        for r in range(self._rows.count()):
            self._rows.itemAt(r).layout().addStretch(1)
        self._sync()

    def _sync(self, *_):
        for name, chip in self._chips:
            keys = self.members(name)
            chip.setChecked(bool(keys) and all(self._boxes[k][0].isChecked() for k in keys))
