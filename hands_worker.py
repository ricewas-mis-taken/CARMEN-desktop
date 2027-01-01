"""Uses other Windows apps for hands.py, in its own process: one JSON job per line in, one answer per line out. It goes
through UI Automation, the list of buttons and fields Windows gives screen readers, so nothing moves the mouse."""
import ctypes
import contextlib
import json
import re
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


_SEARCH_BOX = re.compile(r"what do you want to (?:play|listen)|search", re.I)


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
    def __init__(self, auto, process_name, run=subprocess.run, sleep=time.sleep, clock=time.monotonic, begin=subprocess.Popen, user32=None):
        self._begin = begin
        self._user32 = user32 or getattr(getattr(ctypes, "windll", None), "user32", None)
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
            return {"said": self._play_song(job["title"], job.get("artist") or "", job.get("code") or "")}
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

    def _play_song(self, title, artist, code=""):
        """In Spotify without showing it: its search box is filled in and the play button of exactly that song pressed where it
        is, behind everything or minimized. Only when that can't be done is it opened with the song, and put back at once."""
        import urllib.parse
        seen = []
        window = self._spotify()
        if window is None and self._spotify_program():
            self._begin([self._spotify_program(), "--minimized"])
            until = self._clock() + 9
            while window is None and self._clock() < until:
                self._sleep(0.4)
                window = self._spotify()
        if window is not None:
            try:
                with self._awake(window):
                    boxes = [(make, name) for make, kind, name in self._named(window) if kind in ("Edit", "ComboBox") and _SEARCH_BOX.search(name)]
                    box = min(boxes, key=lambda b: "what do you want" not in b[1].lower())[0] if boxes else None
                    if box and self._quietly(box(), f"{title} {artist}".strip()):
                        seen = self._press_song(window, title, artist, 4.5)
                        if seen is None:
                            return f"Playing {title}"
            except Exception:
                seen = []          # it went away or wouldn't be filled in: opened with the song instead
        before = self._ui.GetForegroundControl()
        small = window is None or self._minimized(window)
        try:
            for search in [urllib.parse.quote(f"{title} {artist}".strip())] + ([f"isrc:{code}"] if code else []):
                self._run(["explorer.exe", "spotify:search:" + search], timeout=15)
                until = self._clock() + 4
                while self._clock() < until and self._spotify() is None:
                    self._sleep(0.3)
                window = self._spotify()
                self._behind(before)
                if window is None:
                    continue
                seen = self._press_song(window, title, artist, 5, before)
                if seen is None:
                    return f"Playing {title}"
            self._write_down(title, artist, seen)
            raise ValueError(f"Spotify didn't show a play button for {title}" + (f" by {artist}" if artist else ""))
        finally:
            self._behind(before)
            if small and window is not None:
                try:
                    self._ui.ShowWindow(window.NativeWindowHandle, 7)        # minimized, without giving it the keyboard
                except Exception:
                    pass

    def _spotify(self):
        return next((w for w, _t, app, _no in self._windows([]) if process_aliases.same_process(app, "spotify")), None)

    @staticmethod
    def _spotify_program():
        import os
        path = os.path.join(os.environ.get("APPDATA", ""), "Spotify", "Spotify.exe")
        return path if os.path.exists(path) else ""

    @contextlib.contextmanager
    def _awake(self, window):
        """A minimized window can't be pressed without giving it the keyboard. So it is put under every other window for that
        moment and then minimized again, as large as it was."""
        user32, handle = self._user32, window.NativeWindowHandle
        if user32 is None or not self._minimized(window):
            yield
            return
        place = (ctypes.c_uint32 * 11)(44)           # WINDOWPLACEMENT: length, flags, how it is shown, then where
        known = user32.GetWindowPlacement(handle, place)
        user32.ShowWindow(handle, 4)                                # shown, without the keyboard
        user32.SetWindowPos(handle, 1, 0, 0, 0, 0, 0x13)            # at the bottom, not moved, sized or activated
        try:
            self._sleep(0.3)
            yield
        finally:
            self._sleep(0.2)
            user32.ShowWindow(handle, 7)
            if known:
                place[2] = 7
                user32.SetWindowPlacement(handle, place)

    def _minimized(self, window):
        try:
            return bool(self._ui.IsIconic(window.NativeWindowHandle))
        except Exception:
            return False

    def _behind(self, before):
        """What he was looking at goes back to the front."""
        try:
            if before is not None and not process_aliases.same_process(self._process(before.ProcessId), "spotify"):
                self._ui.SetForegroundWindow(before.NativeWindowHandle)
        except Exception:
            pass

    def _press_song(self, window, title, artist, seconds, before=None):
        """Waits for that song to be listed and plays it. None when it did, else what was there."""
        until, seen = self._clock() + seconds, []
        while self._clock() < until:
            self._sleep(0.25)
            self._behind(before)
            seen = [(make, kind, name) for make, kind, name in self._named(window) if name]
            best = song_button(((make, name) for make, kind, name in seen if kind in ("Button", "Hyperlink", "DataItem", "ListItem", "Custom", "Group")), title, artist)
            if best is not None:
                self._quietly(best())
                return None
        return seen

    def _quietly(self, control, text=None):
        """Presses it, or fills it in, by the older of Windows' two ways: the newer one gives that window the keyboard, and a
        game would lose it."""
        pattern = control.GetPattern(self._ui.PatternId.LegacyIAccessiblePattern)
        if text is None:
            pattern.DoDefaultAction() if pattern else self._press(control)
            return True
        pattern = pattern or control.GetPattern(self._ui.PatternId.ValuePattern)
        return bool(pattern and pattern.SetValue(text))

    @staticmethod
    def _write_down(title, artist, seen):
        """What Spotify did show, so the next version knows its names."""
        import paths
        try:
            with open(paths.private_path("spotify_seen.txt"), "w", encoding="utf-8") as f:
                f.write(f"looked for: {title} | {artist}\n" + "\n".join(f"{kind}: {name}" for _make, kind, name in seen[:400]))
        except OSError:
            pass

    def _named(self, window):
        """[(function that gives the control, kind, name)] of everything in a window. Asked for in one go: one by one, a page of
        Spotify took longer than the song."""
        whole = getattr(self._ui, "uiautomation", self._ui)
        if not hasattr(whole, "_AutomationClient"):
            return [((lambda c=c: c), c.ControlTypeName.removesuffix("Control"), self._label(c)) for c, _ in self._ui.WalkControl(window, maxDepth=40)]
        client = whole._AutomationClient.instance().IUIAutomation
        cache = client.CreateCacheRequest()
        for prop in (30003, 30005):                          # kind and name
            cache.AddProperty(prop)
        found = window.Element.FindAllBuildCache(4, client.ControlViewCondition, cache)
        out = []
        for i in range(found.Length):
            element = found.GetElement(i)
            kind = whole.ControlTypeNames.get(element.CachedControlType, "").removesuffix("Control")
            out.append(((lambda e=element: whole.Control.CreateControlFromElement(e)), kind, " ".join((element.CachedName or "").split())[:160]))
        return out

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
