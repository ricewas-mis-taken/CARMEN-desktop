"""Options: the popup behind the profile menu. For now it holds the colours."""
from datetime import date
import json
import sys
import os

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog,
    QApplication, QCheckBox, QColorDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

import config
import theme
from qt_ui import ui_kit
from qt_ui.ui_kit import SECONDARY_STYLE, accent, dialog_title, field_label, role_label


def reapply_stylesheet():
    """Repaint the app's stylesheet now. Colours written straight into a widget's own
    style (ink buttons, numerals, Home's cards) update the next time the app starts."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "styles.qss")
    try:
        with open(path, encoding="utf-8") as f:
            QApplication.instance().setStyleSheet(
                ui_kit.with_check_icon(theme.apply_to_stylesheet(f.read(), theme.current_colours())))
    except OSError:
        pass


def ai_summary(days=7):
    import ai_data
    return ai_data.summary_text(days)


def ai_month():
    return ai_summary(30)


def ai_everything():
    import ai_data
    return ai_summary(ai_data.EVERYTHING)


def _mcp_launch():
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    python = sys.executable.replace("pythonw.exe", "python.exe")       # pythonw has no stdin/stdout
    return python, os.path.join(repo, "ai_mcp.py")


def claude_code_command():
    python, script = _mcp_launch()
    return f'claude mcp add --scope user carmen -- "{python}" "{script}"'


def claude_app_config():
    python, script = _mcp_launch()
    return json.dumps({"mcpServers": {"carmen": {"command": python, "args": [script]}}}, indent=2)


class OptionsDialog(QWidget):
    """Options. setup=True is the same set of choices shown once at the end of
    the first tour, so people pick their preferences before they start; it
    leaves out Help (they just finished the tour) and says so in its title."""

    def __init__(self, setup=False):
        super().__init__(None, Qt.WindowStaysOnTopHint)
        self.setObjectName("PopupBg")
        self.setWindowTitle("Your preferences" if setup else "Options")
        self.resize(500, 720)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(24, 22, 24, 20)
        self._layout.setSpacing(10)
        if setup:
            self._layout.addWidget(dialog_title(
                "Set your preferences", "You can change any of these later in Options."))
        else:
            self._layout.addWidget(dialog_title("Options"))
        self._layout.addWidget(field_label("Colours"))
        self._grid = QGridLayout()
        self._grid.setSpacing(10)
        self._layout.addLayout(self._grid)
        self._note = role_label("", "hint", wrap=True)      # kept for callers; never shown
        self._note.hide()
        self._layout.addWidget(field_label("Discord"))
        self._discord_on = self._config_box("Show what I'm doing on my Discord profile", "discordPresence", True)
        self._discord_names = self._config_box("Include task and problem names", "discordShowNames", False)
        self._discord_names.setEnabled(self._discord_on.isChecked())
        self._discord_on.toggled.connect(self._discord_names.setEnabled)
        self._layout.addWidget(field_label("Planning"))
        self._config_box("Ask me to plan tomorrow shortly before I usually stop for the night", "nightlyPrompt", True)
        self._layout.addWidget(field_label("Browser extension"))
        self._extension_note = role_label(self._extension_text(), "hint", wrap=True)
        self._layout.addWidget(self._extension_note)
        self._config_box("Let AI agents (Claude in Chrome) work in their own tabs during a session", "allowAiAgents", True)
        self._layout.addWidget(field_label("Linked guides"))
        self._family_note = role_label(self._family_text(), "hint", wrap=True)
        self._layout.addWidget(self._family_note)
        family_button = QPushButton("Linked guides...")
        family_button.setStyleSheet(SECONDARY_STYLE)
        family_button.setCursor(Qt.PointingHandCursor)
        family_button.clicked.connect(self._open_family)
        self._layout.addWidget(family_button, 0, Qt.AlignLeft)
        self._layout.addWidget(field_label("Start-up"))
        sign_in = "to Windows" if sys.platform == "win32" else "to this computer"
        self._config_box(f"Open Carmen's window when I sign in {sign_in}", "openOnStartup", True)
        if not setup:
            self._add_ai_advice()
            self._layout.addWidget(field_label("Help"))
            self._add_help()
        self._layout.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        done = accent(QPushButton("Start using Carmen" if setup else "Done"))
        done.clicked.connect(self.close)
        row.addWidget(done)
        self._layout.addLayout(row)
        self._fill()
        # The wrapping tour buttons make it taller than the set size, and the rows were squeezed onto each other.
        self.resize(500, max(640, self._layout.totalHeightForWidth(500)))
        self.show()

    def _add_ai_advice(self):
        """Lets an AI look at this data: paste a summary into any chatbot, or connect Claude so it asks itself."""
        from qt_ui.ui_kit import FlowLayout
        self._layout.addWidget(field_label("AI advice"))
        self._layout.addWidget(role_label(
            "Only reads your data. Whatever you paste or let an assistant read is sent to that AI company.",
            "hint", wrap=True))
        holder = QWidget()
        row = FlowLayout(holder, spacing=6)
        for text, make in (("Copy my week for any AI", ai_summary), ("Copy my month", ai_month),
                           ("Copy everything", ai_everything), ("Copy Claude Code setup", claude_code_command),
                           ("Copy Claude app setup", claude_app_config)):
            chip = QPushButton(text)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setStyleSheet(SECONDARY_STYLE + " QPushButton { padding: 6px 14px; border-radius: 12px; font-size: 14px; }")
            chip.clicked.connect(lambda _=False, b=chip, m=make: self._copy(b, m))
            row.addWidget(chip)
        save = QPushButton("Save everything as a .txt file")
        save.setCursor(Qt.PointingHandCursor)
        save.setStyleSheet(SECONDARY_STYLE + " QPushButton { padding: 6px 14px; border-radius: 12px; font-size: 14px; }")
        save.clicked.connect(lambda _=False: self._save_text(save))
        row.addWidget(save)
        self._layout.addWidget(holder)

    def _save_text(self, button):
        """Everything, as a file to attach to a chat that will not take that much pasted text."""
        downloads = os.path.join(os.path.expanduser("~"), "Downloads")
        name = f"carmen-data-{date.today().isoformat()}.txt"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save your Carmen data", os.path.join(downloads, name), "Text files (*.txt)")
        if not path:
            return
        label = button.text()
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(ai_everything())
            button.setText("Saved")
        except OSError:
            button.setText("Could not save there")
        QTimer.singleShot(2000, button, lambda: button.setText(label))

    @staticmethod
    def _copy(button, make):
        QApplication.clipboard().setText(make())
        label = button.text()
        button.setText("Copied")
        QTimer.singleShot(1500, button, lambda: button.setText(label))

    def _add_help(self):
        from qt_ui import tour_runner
        from qt_ui.ui_kit import FlowLayout
        play = accent(QPushButton("Play the whole tour"))
        play.clicked.connect(lambda: self._play(None))
        self._layout.addWidget(play, 0, Qt.AlignLeft)
        holder = QWidget()
        flow = FlowLayout(holder, spacing=6)
        for chapter_id, title, summary in tour_runner.chapter_list():
            chip = QPushButton(title)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setStyleSheet(SECONDARY_STYLE + " QPushButton { padding: 6px 14px; border-radius: 12px; font-size: 14px; }")
            chip.clicked.connect(lambda _=False, c=chapter_id: self._play([c]))
            flow.addWidget(chip)
        self._layout.addWidget(holder)

    def _play(self, chapter_ids):
        """Closes Options, then starts the tour over the main window."""
        from qt_ui import tour_runner
        self.close()
        QTimer.singleShot(250, lambda: tour_runner.start(chapter_ids))

    @staticmethod
    def _extension_text():
        """Which computers have the extension linked, in which browser, and whether it is talking right now."""
        import devices_store
        rows = [r for r in devices_store.summary() if r["links"]]
        if not rows:
            return "Not linked yet."
        pcs, links, live = devices_store.totals()
        lines = [f"Linked on {pcs} computer{'s' if pcs != 1 else ''}, {links} browser{'s' if links != 1 else ''}, {live} connected now."]
        for row in rows:
            who = f" ({row['account']})" if row["account"] else " (not signed in)"
            name = row["computer"] + (" - this computer" if row["this_pc"] else "")
            parts = []
            for link in row["links"]:
                if link["connected"]:
                    parts.append(f"{link['browser']}: connected")
                else:
                    mins = link["seen_seconds"] / 60
                    ago = "a while ago" if mins == float("inf") else (f"{round(mins)} min ago" if mins < 90 else f"{round(mins / 60)} h ago")
                    parts.append(f"{link['browser']}: last seen {ago}")
            lines.append(f"{name}{who} - " + ", ".join(parts))
        return "\n".join(lines)

    @staticmethod
    def _family_text():
        """One line on the family features: off by default, and who is linked once the student has signed in."""
        try:
            if not config.load_config().get("familyEnabled", False):
                return "Off. Sign in to link with a parent or instructor; nothing is shared until you do."
            import family_sync
            snap = family_sync.instance().snapshot()
            names = [l["guideName"] for l in snap["links"] if l["active"]]
            if not names:
                return "Signed in. No one is linked to you, so nothing is shared."
            return f"Linked to {', '.join(names)}. Open this to see what each can see, or to end a link."
        except Exception:
            return "Open this to sign in to a family account and see who is linked to you."

    def _open_family(self):
        from qt_ui import family_panel
        self._family_panel = family_panel.open_panel()

    def _config_box(self, text, key, default):
        box = QCheckBox(text)
        box.setChecked(bool(config.load_config().get(key, default)))
        box.toggled.connect(lambda on, k=key: config.update_config(lambda cfg: cfg.update({k: on})))
        self._layout.addWidget(box)
        return box

    def _fill(self):
        while self._grid.count():
            item = self._grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        setting = theme.load_setting()
        current = setting.get("name") if isinstance(setting, dict) else theme.DEFAULT_THEME
        for i, (name, t) in enumerate(theme.THEMES.items()):
            tile = QPushButton(name)
            tile.setCursor(Qt.PointingHandCursor)
            tile.setFixedHeight(52)
            border = f"2px solid {t['accent']}" if name == current else "1px solid #E7EAF0"
            tile.setStyleSheet(
                f"QPushButton{{background:{t['page']};border:{border};border-radius:12px;"
                f"color:{t['ink']};font-size:14px;font-weight:600;text-align:left;padding:0 14px;}}")
            tile.clicked.connect(lambda _c=False, n=name: self._choose(n))
            self._grid.addWidget(tile, i // 3, i % 3)
        custom = QPushButton("Make your own")
        custom.setCursor(Qt.PointingHandCursor)
        custom.setFixedHeight(52)
        custom.setStyleSheet(SECONDARY_STYLE)
        custom.clicked.connect(self._open_custom)
        self._grid.addWidget(custom, len(theme.THEMES) // 3, len(theme.THEMES) % 3)
        self._note.setText("")

    def _choose(self, name):
        theme.save_setting({"name": name})
        reapply_stylesheet()
        self._fill()

    def _open_custom(self):
        self._dialog = _CustomThemeDialog(on_saved=lambda: (reapply_stylesheet(), self._fill()))


class _CustomThemeDialog(QWidget):
    LABELS = {
        "ink": "Text and buttons", "muted": "Secondary text", "faint": "Hints",
        "accent": "Accent", "page": "Page background", "sidebar": "Sidebar",
    }

    def __init__(self, on_saved):
        super().__init__(None, Qt.WindowStaysOnTopHint)
        self.setObjectName("PopupBg")
        self.setWindowTitle("Your colours")
        self.resize(420, 520)
        self._on_saved = on_saved
        self._colours = dict(theme.current_colours())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(8)
        layout.addWidget(dialog_title("Your colours"))
        self._swatches = {}
        for key in theme.TOKENS:
            row = QHBoxLayout()
            row.addWidget(QLabel(self.LABELS[key]), 1)
            swatch = QPushButton()
            swatch.setFixedSize(76, 30)
            swatch.setCursor(Qt.PointingHandCursor)
            swatch.clicked.connect(lambda _c=False, k=key: self._pick(k))
            self._swatches[key] = swatch
            row.addWidget(swatch)
            layout.addLayout(row)
            self._paint(key)
        layout.addStretch(1)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.close)
        buttons.addWidget(cancel)
        save = accent(QPushButton("Use these"))
        save.clicked.connect(self._save)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        self.show()

    def _paint(self, key):
        self._swatches[key].setStyleSheet(
            f"background:{self._colours[key]};border:1px solid #0003;border-radius:8px;")

    def _pick(self, key):
        chosen = QColorDialog.getColor(QColor(self._colours[key]), self, self.LABELS[key])
        if chosen.isValid():
            self._colours[key] = chosen.name().upper()
            self._paint(key)

    def _save(self):
        theme.save_setting({"name": "Custom", "custom": dict(self._colours)})
        self.close()
        self._on_saved()
