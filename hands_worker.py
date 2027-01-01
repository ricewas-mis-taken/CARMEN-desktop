"""Uses other Windows apps for hands.py, in its own process: one JSON job per line in, one answer per line out. It goes
through UI Automation, the list of buttons and fields Windows gives screen readers, so nothing moves the mouse."""
import json
import subprocess
import sys
import time

import hands
import process_aliases

MOST = 180                       # things listed from one window
LOOK_SECONDS = 6
PRESSABLE = {"Button", "CheckBox", "RadioButton", "ComboBox", "Hyperlink", "ListItem", "MenuItem", "TabItem", "TreeItem", "SplitButton",
             "DataItem", "Slider"}
WRITABLE = {"Edit", "Document"}


def tokens(text):
    """"{CTRL}{SHIFT}t", the way SendKeys is given it, as ["CTRL", "SHIFT", "t"]."""
    out, at = [], 0
    while at < len(text):
        end = text.find("}", at + 2) if text[at] == "{" else -1
        out.append(text[at + 1:end] if end > 0 else text[at])
        at = end + 1 if end > 0 else at + 1
    return out


def song_button(named, title, artist):
    """The control that plays this song by this artist, out of (control, name) pairs; another artist's version never counts."""
    import music
    song, who = music._plain(title), music._plain(artist)
    best, most = None, 0
    for control, name in named:
        words = music._plain(name)
        if not words.startswith("play ") or song not in words:
            continue
        points = 1 + (4 if who and who in words else 0) + (2 if words in (f"play {song}", f"play {song} by {who}") else 0)
        if " by " in words.replace(song, "", 1) and who and who not in words:
            continue
        if who and who not in words and words != f"play {song}":
            continue
        if points > most:
            best, most = control, points
    return best if not who or most >= 5 else None


class Worker:
    def __init__(self, auto, process_name, run=subprocess.run, sleep=time.sleep, clock=time.monotonic):
        self._ui, self._process, self._run, self._sleep, self._clock = auto, process_name, run, sleep, clock
        self._seen = {}              # app as he named it -> (window, [controls])

    # --- finding a window ---

    def _windows(self, blocked):
        out = []
        for w in self._ui.GetRootControl().GetChildren():
            title, app = (w.Name or "").strip(), self._process(w.ProcessId)
            if title and title != "Program Manager" and w.ControlTypeName in ("WindowControl", "PaneControl"):
                out.append((w, title, app, self._refused(app, title, blocked)))
        return out

    @staticmethod
    def _refused(app, title, blocked):
        if any(process_aliases.same_process(app, b) for b in blocked):
            return f"{app} is blocked by what is running"
        if app.lower() in ("python.exe", "pythonw.exe") and "carmen" in title.lower():
            return "use the app name Carmen for Carmen's own windows"
        return hands.never(app, title)

    def _window(self, name, blocked):
        wanted = str(name or "").strip().lower()
        if not wanted:
            raise ValueError("which app?")
        found = [w for w in self._windows(blocked) if process_aliases.same_process(w[2], wanted)]
        found = found or [w for w in self._windows(blocked) if wanted in w[1].lower() or wanted in w[2].lower()]
        if not found:
            raise ValueError(f"no open window for {name}. open_app starts it")
        window, _title, _app, no = found[0]          # the frontmost one of them
        if no:
            raise ValueError(no)
        return window

    # --- jobs ---

    def do(self, job):
        what, app, blocked = job["do"], job.get("app"), job.get("blocked") or []
        if what == "look" and not app:
            shown = [f"- {title[:90]} ({name})" for _w, title, name, no in self._windows(blocked) if not no]
            return {"said": "Open windows, front first:\n" + "\n".join(shown[:40])}
        if what == "look":
            return {"said": self._look(app, blocked, str(job.get("find") or "").lower())}
        if what == "open_app":
            return {"said": self._open(str(app), blocked)}
        if what == "play_song":
            return {"said": self._play_song(job["title"], job.get("artist") or "")}
        if what == "close_app":
            window = self._window(app, blocked)
            pattern = window.GetPattern(self._ui.PatternId.WindowPattern)
            if not pattern or not pattern.Close():
                raise ValueError("it wouldn't close")
            return {"said": f"Closed {app}"}
        if what == "key":
            return {"said": self._key(job["keys"], app, blocked)}
        window, control = self._control(app, job["n"], blocked)
        label, kind = self._label(control), control.ControlTypeName.removesuffix("Control")
        if what == "about":
            return {"label": label if kind not in WRITABLE else "", "field": label if kind in WRITABLE else "",
                    "process": self._process(window.ProcessId), "item": kind in ("ListItem", "TreeItem", "DataItem", "TabItem")}
        if what == "press":
            self._press(control)
            return {"said": f"Pressed {label or 'it'} in {app}"}
        self._type(window, control, str(job.get("text", "")), bool(job.get("enter")))
        return {"said": f"Typed into {label or 'it'} in {app}"}

    @staticmethod
    def _label(control):
        return " ".join((control.Name or "").split())[:120]

    def _look(self, app, blocked, find):
        window = self._window(app, blocked)
        for again in (True, False):
            lines, controls = self._list(window, find)
            if len(controls) > 4 or find or not again:       # apps built on Chrome only list themselves once asked
                break
            if not controls:
                window.SetActive()                           # a minimized window has nothing on screen to read
            self._sleep(1.5)
        self._seen[str(app).lower()] = (window, controls)
        return f"{window.Name[:90]}\n" + ("\n".join(lines) or "Nothing readable in this window.")

    def _list(self, window, find):
        until, lines, controls, last = self._clock() + LOOK_SECONDS, [], [], ""
        for control, _depth in self._ui.WalkControl(window, maxDepth=40):
            if self._clock() > until or len(lines) >= MOST:
                lines.append("(there is more: look again with find)")
                break
            try:
                kind, label = control.ControlTypeName.removesuffix("Control"), self._label(control)
                if kind not in PRESSABLE and kind not in WRITABLE and not (kind == "Text" and label and label != last):
                    continue
                if control.IsOffscreen or (find and find not in label.lower()):
                    continue
                if kind == "Text":
                    lines.append(label)
                    last = label
                    continue
                state = "" if control.IsEnabled else ", off"
                if kind in WRITABLE:
                    state += ", password" if control.IsPassword else self._value(control)
                if kind == "CheckBox":
                    box = control.GetPattern(self._ui.PatternId.TogglePattern)
                    state += (", on" if box.ToggleState else ", not on") if box else ""
                controls.append(control)
                lines.append(f"[{len(controls)}] {kind.lower()}: {label or '(no name)'}{state}")
                last = label
            except Exception:                                # it went away while being read
                continue
        return lines, controls

    def _value(self, control):
        pattern = control.GetPattern(self._ui.PatternId.ValuePattern)
        value = " ".join(str(pattern.Value or "").split()) if pattern else ""
        return f" = \"{value[:200]}\"" if value else ""

    def _control(self, app, n, blocked):
        window = self._window(app, blocked)                  # checked again: its title may be a sign-in page by now
        seen = self._seen.get(str(app).lower())
        if not seen or not 1 <= int(n) <= len(seen[1]) or not self._ui.ControlsAreSame(seen[0], window):
            raise ValueError("look at that window first")
        return window, seen[1][int(n) - 1]

    def _press(self, control):
        ids = self._ui.PatternId
        for pattern_id, method in ((ids.InvokePattern, "Invoke"), (ids.TogglePattern, "Toggle"), (ids.SelectionItemPattern, "Select"),
                                   (ids.ExpandCollapsePattern, "Expand"), (ids.LegacyIAccessiblePattern, "DoDefaultAction")):
            pattern = control.GetPattern(pattern_id)
            if pattern:
                getattr(pattern, method)()
                return
        raise ValueError("that can't be pressed")

    def _in_front(self, window):
        for bring in (window.SetActive, window.SetFocus):    # Windows often refuses the first from a background program
            bring()
            front = self._ui.GetForegroundControl()
            if front and front.NativeWindowHandle == window.NativeWindowHandle:
                return
        raise ValueError("that window didn't come to the front, so I didn't type")

    def _type(self, window, control, text, enter):
        if control.IsPassword:
            raise ValueError("I don't type passwords")
        if hands.NEVER_NAMES.search(self._label(control)):
            raise ValueError("I don't type into terminals")
        pattern = control.GetPattern(self._ui.PatternId.ValuePattern)
        text = text.replace("\r", "")
        if not pattern or pattern.IsReadOnly or not pattern.SetValue(text):
            self._in_front(window)
            control.SetFocus()
            plain = " ".join(text.split("\n"))               # a new line is Enter, and Enter sends
            if plain:
                self._ui.SendKeys("".join({"{": "{{}", "}": "{}}"}.get(c, c) for c in plain), interval=0.005)
        if enter:
            self._in_front(window)
            control.SetFocus()
            self._ui.SendKeys("{Enter}")

    def _key(self, combo, app, blocked):
        parts = hands.keys(combo)
        if app:
            self._in_front(self._window(app, blocked))
        elif parts[-1] not in hands._ALONE:
            raise ValueError("say which app the keys are for")
        last = parts[-1] if len(parts[-1]) == 1 else "{" + parts[-1].upper() + "}"
        self._ui.SendKeys("".join("{" + p.upper() + "}" for p in parts[:-1]) + last)
        return f"Pressed {combo}"

    def _play_song(self, title, artist):
        """Spotify's own search, then the play button of exactly that song. His window comes back to the front."""
        import urllib.parse
        before = self._ui.GetForegroundControl()
        self._run(["explorer.exe", "spotify:search:" + urllib.parse.quote(f"{title} {artist}".strip())], timeout=15)
        until, best = self._clock() + 9, None
        try:
            while self._clock() < until:
                self._sleep(0.5)
                windows = [w for w, _t, app, _no in self._windows([]) if process_aliases.same_process(app, "spotify")]
                if not windows:
                    continue
                best = song_button(((c, self._label(c)) for c, _ in self._ui.WalkControl(windows[0], maxDepth=40)
                                    if c.ControlTypeName in ("ButtonControl", "HyperlinkControl", "DataItemControl", "ListItemControl")), title, artist)
                if best is not None:
                    break
            if best is None:
                raise ValueError(f"Spotify didn't show {title}" + (f" by {artist}" if artist else ""))
            self._press(best)
            return f"Playing {title}"
        finally:
            if before is not None and before.ControlTypeName and not process_aliases.same_process(self._process(before.ProcessId), "spotify"):
                try:
                    self._ui.SetForegroundWindow(before.NativeWindowHandle)
                except Exception:
                    pass

    def _open(self, name, blocked):
        done = self._run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                          "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        apps = json.loads(done.stdout or "[]")
        apps = [a for a in (apps if isinstance(apps, list) else [apps]) if a.get("Name") and a.get("AppID")]
        wanted = name.strip().lower()
        match = ([a for a in apps if a["Name"].lower() == wanted] or [a for a in apps if a["Name"].lower().startswith(wanted)]
                 or [a for a in apps if wanted and wanted in a["Name"].lower()])
        if not match:
            raise ValueError(f"no app called {name} on this computer")
        found = min(match, key=lambda a: len(a["Name"]))
        no = self._refused(found["Name"], found["Name"], blocked) or hands.never("", found["Name"], starting=True) or hands.never(found["AppID"].replace("\\", "/").rsplit("/", 1)[-1])
        if no:
            raise ValueError(no)
        self._run(["explorer.exe", "shell:AppsFolder\\" + found["AppID"]], timeout=15)
        self._sleep(3)
        return f"Opened {found['Name']}"


def _process_name(pid):
    import psutil
    try:
        return psutil.Process(pid).name()
    except Exception:
        return ""


def main():
    out = sys.stdout
    sys.stdout = sys.stderr                                  # the library prints; answers must stay clean
    sys.stdin.reconfigure(encoding="utf-8")
    out.reconfigure(encoding="utf-8")
    import uiautomation
    uiautomation.Logger.SetLogFile("")
    uiautomation.SetGlobalSearchTimeout(2)
    worker = Worker(uiautomation, _process_name)
    for line in sys.stdin:
        try:
            answer = worker.do(json.loads(line))
        except Exception as e:
            answer = {"error": str(e)[:300] or type(e).__name__}
        out.write(json.dumps(answer) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
