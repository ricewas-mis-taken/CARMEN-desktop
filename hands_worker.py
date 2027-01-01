"""Uses other Windows apps for hands.py, in its own process: one JSON job per line in, one answer per line out. It goes
through UI Automation, the list of buttons and fields Windows gives screen readers, so nothing moves the mouse."""
import ctypes
import contextlib
import ctypes.wintypes
import json
import re
import subprocess
import sys
import threading
import time

import hands
import process_aliases

HIS_SECONDS = 1.5                # this long after he clicked or alt-tabbed, what comes up is his choice
MOST = 180                       # things listed from one window
LOOK_SECONDS = 6
PRESSABLE = {"Button", "CheckBox", "RadioButton", "ComboBox", "Hyperlink", "ListItem", "MenuItem", "TabItem", "TreeItem", "SplitButton",
             "DataItem", "Slider"}
WRITABLE = {"Edit", "Document"}
CODES = {"enter": 13, "esc": 27, "tab": 9, "space": 32, "up": 38, "down": 40, "left": 37, "right": 39, "home": 36, "end": 35, "pageup": 33,
         "pagedown": 34, "back": 8, "delete": 46, "f5": 116, "plus": 107, "minus": 109}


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


class Previews:
    """Apps built on Chrome sleep while something covers all of them, a full-screen game say, and then can't be pressed. They wake
    up when Windows shows its little previews of the open windows, which they tell by the name of the window those are in. This is
    an empty window of that name, one pixel, off the screen. It has a thread of its own, because a window has to answer Windows."""
    def __init__(self):
        from ctypes import wintypes as w
        self._u = u = ctypes.WinDLL("user32")
        self._proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        class Kind(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("proc", self._proc), ("more", ctypes.c_int), ("extra", ctypes.c_int), ("program", w.HINSTANCE),
                        ("icon", w.HICON), ("cursor", w.HANDLE), ("brush", w.HBRUSH), ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]
        u.DefWindowProcW.argtypes, u.DefWindowProcW.restype = [w.HWND, w.UINT, w.WPARAM, w.LPARAM], ctypes.c_ssize_t
        u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + [w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        u.CreateWindowExW.restype = w.HWND
        self._answer = self._proc(lambda *a: u.DefWindowProcW(*a))
        self._kind, self._message = Kind(proc=self._answer, name="TaskListThumbnailWnd"), w.MSG
        self._thread, self._id, self._up = None, 0, threading.Event()

    def show(self):
        if self._thread is None:
            self._up.clear()
            self._thread = threading.Thread(target=self._stay, daemon=True, name="previews")
            self._thread.start()
            self._up.wait(2)
            time.sleep(0.3)                                  # they need a moment to wake up

    def hide(self):
        if self._thread is not None:
            self._u.PostThreadMessageW(self._id, 0x12, 0, 0)
            self._thread.join(2)
            self._thread = None

    def _stay(self):
        u, self._id = self._u, ctypes.windll.kernel32.GetCurrentThreadId()
        u.RegisterClassW(ctypes.byref(self._kind))
        window = u.CreateWindowExW(0x08000080, self._kind.name, None, 0x80000000, -50, -50, 1, 1, None, None, None, None)
        u.ShowWindow(window, 8)
        self._up.set()
        message = self._message()
        while u.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            u.DispatchMessageW(ctypes.byref(message))
        u.ShowWindow(window, 0)
        u.DestroyWindow(window)


class Shallow:
    """A window as far as Windows knows it, without asking the program behind it anything."""
    ControlTypeName = "WindowControl"

    def __init__(self, handle, name, pid):
        self.NativeWindowHandle, self.Name, self.ProcessId = handle, name, pid


# commands.py's names, as the keys uiautomation sends
FRONT = {"zoom_in": "{Ctrl}{ADD}", "zoom_out": "{Ctrl}{SUBTRACT}", "zoom_reset": "{Ctrl}0", "top": "{Ctrl}{HOME}", "bottom": "{Ctrl}{END}", "find": "{Ctrl}f",
         "full_screen": "{F11}", "address_bar": "{Ctrl}l", "page_down": "{PAGEDOWN}", "page_up": "{PAGEUP}", "back": "{Alt}{LEFT}", "forward": "{Alt}{RIGHT}",
         "new_tab": "{Ctrl}t", "close_tab": "{Ctrl}w", "next_tab": "{Ctrl}{TAB}", "last_tab": "{Ctrl}{Shift}{TAB}", "reopen_tab": "{Ctrl}{Shift}t",
         "new_window": "{Ctrl}n", "reload": "{F5}", "copy": "{Ctrl}c", "paste": "{Ctrl}v", "cut": "{Ctrl}x", "undo": "{Ctrl}z", "redo": "{Ctrl}y",
         "select_all": "{Ctrl}a", "save": "{Ctrl}s", "enter": "{ENTER}", "escape": "{ESC}", "tab": "{TAB}", "desktop": "{Win}d"}
SCROLL = {"scroll_down": -5, "scroll_up": 5, "scroll_down_far": -18, "scroll_up_far": 18}
NEWEST = 15
LATE_SECONDS, STARTING_SECONDS = 2, 8      # how long a window is kept from coming up after a job, and after being started
_SAID_AT = re.compile(r"\b\d{1,2}:\d{2}\s?[AP]M")          # a message in the list carries the time it was sent
_SWITCHER = re.compile(r"where would you like to go|quick ?switcher", re.I)
_FIND_CHAT = re.compile(r"^find or start a conversation", re.I)
_BARE = re.compile(r"[\s,]*\(?direct message(?!s)\)?.*$", re.I)
_COMPOSER = re.compile(r"^message (?:@|#)?\s*(.+)$", re.I)
_SERVER = re.compile(r"^(.+) \(server\)$", re.I)
_CHANNEL = re.compile(r"^(?:(?:unread|\d+ (?:new |unread )?mentions?), )*(.+?) \((text|announcements?|rules|voice|stage) channel\)(.*)$", re.I)
_SEND_NOW = re.compile(r"^(?:send|send now|send anyway|send message|mention everyone|continue)$", re.I)     # its "are you sure" before @everyone
# The buttons of a permission question in the Claude app
_ASKING = re.compile(r"^(?:allow\b|always allow|approve|accept\b|deny\b|reject\b|yes\b)", re.I)


def _letters(text):
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def likeness(heard, name):
    """0 to 1: how much a name on the screen is the one he said. The microphone writes names its own way."""
    a, parts = _letters(heard), [_letters(name)] + [_letters(w) for w in re.split(r"[\s,|()@#]+", str(name))]
    if not a:
        return 0.0
    import difflib
    return max((1.0 if a == p else 0.9 if len(a) > 2 and p.startswith(a) else difflib.SequenceMatcher(None, a, p).ratio() if min(len(a), len(p)) > 3 else 0.0) for p in parts if p) if any(parts) else 0.0


class Worker:
    def __init__(self, auto, process_name, run=subprocess.run, sleep=time.sleep, clock=time.monotonic, begin=subprocess.Popen, user32=None, previews=Previews):
        self._make_previews, self._previews = previews, None
        self._begin = begin
        self._user32 = user32 or getattr(getattr(ctypes, "windll", None), "user32", None)
        self._ui, self._process, self._run, self._sleep, self._clock = auto, process_name, run, sleep, clock
        self._seen = {}              # app as he named it -> (window, [controls])
        self._pretending = set()     # windows that were told they are the active one
        self._wants_front = False    # while held keys are sent: then it really has to be in front for a moment
        self._woken = {}             # handle of a window that was minimized -> how it was
        self._touched = None         # when he last clicked or alt-tabbed

    # --- finding a window ---

    def _open_windows(self):
        """Every window, front first. Asked from Windows itself: through UI Automation each window is asked for its name, and one
        program that hangs held up everything Claude did."""
        user32 = self._user32
        if user32 is None or not hasattr(self._ui, "ControlFromHandle"):
            return self._ui.GetRootControl().GetChildren()
        out, title, cloaked = [], ctypes.create_unicode_buffer(300), ctypes.c_int()

        @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        def each(handle, _):
            if user32.IsWindowVisible(handle) and not user32.IsHungAppWindow(handle):
                ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(handle), 14, ctypes.byref(cloaked), 4)
                if not cloaked.value and user32.GetWindowTextW(handle, title, 300):
                    out.append(Shallow(handle, title.value, self._owner(handle)))
            return 1
        user32.EnumWindows(each, 0)
        return out

    def _owner(self, handle):
        pid = ctypes.c_ulong()
        self._user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        return pid.value

    def _whole(self, window):
        return self._ui.ControlFromHandle(window.NativeWindowHandle) if isinstance(window, Shallow) else window

    def _windows(self, blocked):
        out = []
        for w in self._open_windows():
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
        return self._whole(window)

    # --- jobs ---

    def do(self, job):
        what, app, blocked = job["do"], job.get("app"), job.get("blocked") or []
        if what == "look" and not app:
            shown = [f"- {title[:90]} ({name})" for _w, title, name, no in self._windows(blocked) if not no]
            return {"said": "Open windows, front first:\n" + "\n".join(shown[:40])}
        if what == "look":
            return {"said": self._look(app, blocked, str(job.get("find") or "").lower())}
        if what == "open_app":
            return {"said": self._open(str(app), blocked, bool(job.get("show")))}
        if what == "rest":
            self._rest()
            return {"said": ""}
        if what == "play_song":
            return {"said": self._play_song(job["title"], job.get("artist") or "", job.get("code") or "")}
        if what in ("front", "front_type", "front_press", "where", "selected"):
            return self._in_his_window(what, job, blocked)
        if what == "arrange":
            return {"said": self._arrange(self._window(app, blocked) if app else self._his_window(blocked)[0], str(job["where"]))}
        if what == "rect":
            _window, control = self._control(app, job["n"], blocked)
            return {"rect": self._rect(control), "label": self._label(control)}
        if what in ("at", "click_at"):
            return self._at(what, int(job["x"]), int(job["y"]), str(job.get("how") or ""), blocked)
        if what == "chat_find":
            window = self._discord(blocked)
            with self._unseen(window):
                return self._chat_find(window, str(job["to"]), blocked, str(job.get("server") or ""), bool(job.get("voice")), bool(job.get("channel")))
        if what == "chat_send":
            window = self._discord(blocked)
            with self._unseen(window):
                return {"said": self._chat_send(window, str(job["label"]), str(job["text"]), str(job.get("server") or ""))}
        if what == "start_spotify":
            if self._spotify() is None:
                self._start_spotify()
            return {"said": "Spotify is open"}
        if what == "close_app":
            window = self._window(app, blocked)
            pattern = window.GetPattern(self._ui.PatternId.WindowPattern)
            with self._unseen(window):                       # it may ask whether to save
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
            self._wake(window)
            self._press(window, control)
            return {"said": f"Pressed {label or 'it'} in {app}"}
        self._type(window, control, str(job.get("text", "")), bool(job.get("enter")))
        return {"said": f"Typed into {label or 'it'} in {app}"}

    @staticmethod
    def _label(control):
        return " ".join((control.Name or "").split())[:120]

    def _look(self, app, blocked, find):
        window = self._window(app, blocked)
        with self._unseen(window) if self._minimized(window) else contextlib.nullcontext():
            self._wake(window)
        for again in (True, False):
            lines, controls = self._list(window, find)
            if len(controls) > 4 or find or not again:       # apps built on Chrome only list themselves once asked
                break
            if not controls and self._user32 is None:        # on the Mac it may have to come up once to be readable
                with self._unseen(window):
                    window.SetActive()
            self._sleep(1.5)
        self._seen[str(app).lower()] = (window, controls)
        if process_aliases.same_process(str(app).lower(), "discord"):       # a reply must not be lost to `find` or the cut-off
            said = [name for _make, kind, name in self._named(window) if kind == "ListItem" and _SAID_AT.search(name)][-NEWEST:]
            if said:
                lines = ["Newest messages, oldest first:", *said, "The rest of the window:", *lines]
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

    # --- without him noticing ---

    @staticmethod
    def _web(window):
        """Discord, Spotify, Chrome and everything else built on it."""
        return str(getattr(window, "ClassName", "")).startswith("Chrome_WidgetWin")

    def _wake(self, window):
        """A minimized window shows nothing and can't be pressed without giving it the keyboard. So it is put under every other
        window until the work is done; _rest minimizes it again, as large as it was."""
        user32 = self._user32
        if user32 is None:
            return
        small = self._minimized(window)
        if small:
            self._from_minimized(window)
        if self._web(window):
            try:
                self._previews = self._previews or self._make_previews()
                if small:
                    self._previews.hide()                    # only a window that is already there notices them
                self._previews.show()
                if small:
                    self._surely_awake(window)
            except Exception:                                # it still works when nothing covers it
                self._previews = None

    def _surely_awake(self, window):
        """After being minimized it sometimes sleeps on. Asleep, it refuses even the cursor: then the previews come up again."""
        for _ in range(5):
            page = next((make for make, kind, _name in self._named(window) if kind == "Document"), None)
            try:
                if page is None or self._cursor_in(window, page()):
                    return
            except Exception:                                # that is what asleep looks like
                pass
            self._rouse()

    def _from_minimized(self, window):
        user32, handle = self._user32, window.NativeWindowHandle
        place = (ctypes.c_uint32 * 11)(44)           # WINDOWPLACEMENT: length, flags, how it is shown, then where
        self._woken[handle] = place if user32.GetWindowPlacement(handle, place) else None
        user32.ShowWindow(handle, 4)                                # shown, without the keyboard
        user32.SetWindowPos(handle, 1, 0, 0, 0, 0, 0x13)            # at the bottom, not moved, sized or activated
        self._sleep(0.3)

    def _rest(self):
        pretending, self._pretending = self._pretending, set()
        for handle in pretending:
            if self._user32.GetForegroundWindow() != handle:
                self._active(handle, False)
        woken, self._woken = self._woken, {}
        if self._previews is not None:
            self._previews.hide()
        for handle, place in woken.items():
            try:
                if self._user32.GetForegroundWindow() == handle:    # he went to it himself meanwhile
                    continue
                self._user32.ShowWindow(handle, 7)
                if place is not None:
                    place[2] = 7
                    self._user32.SetWindowPlacement(handle, place)
            except Exception:                                # it was closed
                continue

    def _front(self):
        try:
            if self._user32 is not None and hasattr(self._ui, "ControlFromHandle"):
                handle = self._user32.GetForegroundWindow()
                return Shallow(handle, "", self._owner(handle)) if handle else None
            return self._ui.GetForegroundControl()
        except Exception:
            return None

    @contextlib.contextmanager
    def _unseen(self, window):
        """Whatever in here makes that app come up, also a moment later: what he was in gets the front and the keyboard back at once.
        Watched from the side, because a page can bring itself up long after the step that caused it."""
        before = self._front()
        if before is None or before.NativeWindowHandle == window.NativeWindowHandle:
            yield
            return
        over, held = threading.Event(), threading.Lock()

        def check():
            with held:
                self._note_touch()
                now = self._front()
                if not self._wants_front and now is not None and now.NativeWindowHandle != before.NativeWindowHandle and now.ProcessId == window.ProcessId:
                    self._give_back(before, now.NativeWindowHandle)
                    return True
            return False

        def watch():
            while not over.wait(0.01):
                try:
                    check()
                except Exception:                            # a window that just closed
                    continue
        watcher = threading.Thread(target=watch, daemon=True, name="front") if self._user32 is not None else None
        if watcher:
            watcher.start()
        try:
            yield
        finally:
            self._wants_front = False
            until = self._clock() + 0.3
            while not check() and self._clock() < until:
                self._sleep(0.05)
            over.set()
            if watcher:
                watcher.join(1)
                self._keep_behind(before, window.ProcessId, LATE_SECONDS)

    def _keep_behind(self, before, pid, seconds):
        """Discord can bring itself up a moment after the job is over. Watched for a little longer, without holding anything up."""
        def watch():
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                time.sleep(0.02)
                try:
                    self._note_touch()
                    now = self._front()
                    if not self._wants_front and now is not None and now.ProcessId == pid and now.NativeWindowHandle != before.NativeWindowHandle:
                        self._give_back(before, now.NativeWindowHandle)
                except Exception:                            # a window that just closed
                    continue
        threading.Thread(target=watch, daemon=True, name="behind").start()

    def _note_touch(self):
        """A click, Alt or the Windows key: that is him moving between windows."""
        pressed = getattr(self._user32, "GetAsyncKeyState", None)
        if pressed and any(pressed(key) & 0x8000 for key in (0x01, 0x12, 0x5B)):
            self._touched = self._clock()

    def _his_doing(self):
        self._note_touch()
        return self._touched is not None and self._clock() - self._touched < HIS_SECONDS

    def _give_back(self, before, taker):
        user32, his = self._user32, before.NativeWindowHandle
        if user32 is not None and self._his_doing():         # he brought it up himself: never push it away again
            return
        if user32 is None:
            before.SetActive()
            return
        user32.SetForegroundWindow(his)
        if user32.GetForegroundWindow() != his:                     # Windows refuses a background program, but not one tied to the window in front
            me, other = ctypes.windll.kernel32.GetCurrentThreadId(), user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
            user32.AttachThreadInput(me, other, 1)
            user32.SetForegroundWindow(his)
            user32.AttachThreadInput(me, other, 0)
        if user32.GetForegroundWindow() != his:
            user32.ShowWindow(taker, 6)                             # minimizing it hands the front to the next one, which is his
        else:
            user32.SetWindowPos(taker, 1, 0, 0, 0, 0, 0x13)         # and under everything again, not left lying over other windows

    def _post(self, handle, code):
        """One key for a window that isn't in front."""
        bits = self._user32.MapVirtualKeyW(code, 0) << 16 | (1 << 24 if 33 <= code <= 46 else 0)
        self._user32.PostMessageW(handle, 0x100, code, 1 | bits)
        self._sleep(0.03)
        self._user32.PostMessageW(handle, 0x101, code, ctypes.c_long(0xC0000001 | bits))

    @contextlib.contextmanager
    def _holding(self, window, held):
        """ctrl or shift down for that program alone: programs ask Windows whether ctrl is down, and Windows keeps that per program.
        His own keyboard doesn't change."""
        if not held:
            yield
            return
        user32, kernel32 = self._user32, ctypes.windll.kernel32
        me, other = kernel32.GetCurrentThreadId(), user32.GetWindowThreadProcessId(window.NativeWindowHandle, None)
        was, now = (ctypes.c_ubyte * 256)(), (ctypes.c_ubyte * 256)()
        tied = user32.AttachThreadInput(me, other, 1)
        try:
            user32.GetKeyboardState(was)
            ctypes.memmove(now, was, 256)
            for name in held:
                now[{"ctrl": 0x11, "shift": 0x10}[name]] = now[{"ctrl": 0xA2, "shift": 0xA0}[name]] = 0x80
            user32.SetKeyboardState(now)
            yield
            self._sleep(0.12)                                # it has to read the key while it is still down
        finally:
            user32.SetKeyboardState(was)
            if tied:
                user32.AttachThreadInput(me, other, 0)

    def _old_way(self, control):
        return control.GetPattern(self._ui.PatternId.LegacyIAccessiblePattern) if self._user32 is not None else None

    def _press(self, window, control):
        kind, old = control.ControlTypeName.removesuffix("Control"), self._old_way(control)
        if old and (self._web(window) or kind in ("Button", "CheckBox", "RadioButton") and control.NativeWindowHandle):
            for again in (False, True, True) if self._web(window) else (False,):
                try:
                    if again:
                        self._rouse()
                    if old.DefaultAction and old.DoDefaultAction(waitTime=0.05):
                        return
                    break
                except Exception:                            # asleep
                    continue
        with self._unseen(window):
            self._press_any(control)

    def _press_any(self, control):
        ids = self._ui.PatternId
        for pattern_id, method in ((ids.InvokePattern, "Invoke"), (ids.TogglePattern, "Toggle"), (ids.SelectionItemPattern, "Select"),
                                   (ids.ExpandCollapsePattern, "Expand"), (ids.LegacyIAccessiblePattern, "DoDefaultAction")):
            pattern = control.GetPattern(pattern_id)
            if pattern:
                getattr(pattern, method)()
                return
        raise ValueError("that can't be pressed")

    def _in_front(self, window):
        self._wants_front = True
        if window.NativeWindowHandle in self._pretending:    # else it doesn't notice that it really is now
            self._pretending.discard(window.NativeWindowHandle)
            self._active(window.NativeWindowHandle, False)
            self._sleep(0.05)
        quick = {"waitTime": 0.05} if self._user32 is not None else {}
        for bring in (window.SetActive, window.SetFocus):    # Windows often refuses the first from a background program
            bring(**quick)
            front = self._front()
            if front and front.NativeWindowHandle == window.NativeWindowHandle:
                return
        raise ValueError("that window didn't come to the front, so I didn't type")

    def _no_approving(self, window, app):
        """Enter or Space in the Claude app is fine, except when it is asking him to allow something: that answer is his."""
        if "claude" in app.lower() and any(kind in PRESSABLE and _ASKING.match(name or "") for _m, kind, name in self._named(window)):
            raise ValueError("the Claude app is asking him to allow something, so I don't press that: he answers it")

    def _type(self, window, control, text, enter):
        if control.IsPassword:
            raise ValueError("I don't type passwords")
        if hands.NEVER_NAMES.search(self._label(control)):
            raise ValueError("I don't type into terminals")
        text = text.replace("\r", "")
        self._wake(window)
        app = self._process(window.ProcessId) if enter else ""
        if enter:
            self._no_approving(window, app)
        if self._user32 is not None and self._type_unseen(window, control, text, enter):
            return
        with self._unseen(window):
            self._type_in_front(window, control, text, enter)

    def _made_sure(self, window, control):
        """A posted Enter can be dropped by a window that is behind. In a message box, text still there means it was: press
        a real one, and say so if even that did nothing. Only Enter again, never the text."""
        label = self._label(control)
        if not (_COMPOSER.match(label) or "claude" in self._process(window.ProcessId).lower()):
            return                                               # a search box keeps its words after Enter
        for again in (True, False):
            self._sleep(0.5)
            if not self._written(control, label):
                return
            if again:
                with self._unseen(window):
                    self._in_front(window)
                    control.SetFocus()
                    self._ui.SendKeys("{Enter}", waitTime=0.1)
        raise ValueError("the text is still in the box, so it didn't send")

    def _has(self, control, text):
        pattern = control.GetPattern(self._ui.PatternId.ValuePattern)
        return bool(pattern) and " ".join(text.split()) in " ".join(str(pattern.Value or "").split())

    def _type_unseen(self, window, control, text, enter):
        """Types where the window is. Apps built on Chrome get real letters: Discord doesn't notice a text that is merely put there.
        False when it has to be done in front, with nothing sent yet."""
        old, web = self._old_way(control), self._web(window)
        handle = window.NativeWindowHandle if web else control.NativeWindowHandle
        if not old or enter and not handle:
            return False
        try:
            if web and not self._cursor_in(window, control):       # the cursor goes in it, the window stays where it is
                return False
            there = control.GetPattern(self._ui.PatternId.ValuePattern)
            value = str(there.Value or "").strip() if there else ""
            if web and "\n" not in text and len(text) <= 600:
                if value and value != self._label(control):
                    old.SetValue("", waitTime=0.05)
                units = text.encode("utf-16-le")
                for i in range(0, len(units), 2):
                    self._user32.PostMessageW(handle, 0x102, int.from_bytes(units[i:i + 2], "little"), 1)
                    self._sleep(0.002)
                self._sleep(0.15)
            if not self._has(control, text):
                old.SetValue(text, waitTime=0.1)
                if not self._has(control, text):
                    return False
            if enter:
                self._post(handle, 13)
        except Exception:
            return False
        if enter:
            self._made_sure(window, control)
        return True

    def _type_in_front(self, window, control, text, enter):
        pattern = control.GetPattern(self._ui.PatternId.ValuePattern)
        if not pattern or pattern.IsReadOnly or not pattern.SetValue(text):
            self._in_front(window)
            control.SetFocus()
            plain = " ".join(text.split("\n"))               # a new line is Enter, and Enter sends
            if plain:
                self._ui.SendKeys("".join({"{": "{{}", "}": "{}}"}.get(c, c) for c in plain), interval=0.005)
        if enter:
            self._in_front(window)
            control.SetFocus()
            self._ui.SendKeys("{Enter}", **({"waitTime": 0.1} if self._user32 is not None else {}))

    def _key(self, combo, app, blocked):
        parts = hands.keys(combo)
        window = self._window(app, blocked) if app else None
        if window is not None and parts[-1] in ("enter", "space"):
            self._no_approving(window, self._process(window.ProcessId))
        # Enter goes the real way below: posted to a window behind, it is often dropped
        if window is not None and self._user32 is not None and self._web(window) and parts[-1] not in (*hands._ALONE, "enter") and "alt" not in parts:
            self._wake(window)
            self._active(window.NativeWindowHandle)
            with self._holding(window, parts[:-1]):
                self._post(window.NativeWindowHandle, CODES.get(parts[-1]) or ord(parts[-1].upper()))
            return f"Pressed {combo}"
        if window is None and parts[-1] not in hands._ALONE:
            raise ValueError("say which app the keys are for")
        last = parts[-1] if len(parts[-1]) == 1 else "{" + {"plus": "ADD", "minus": "SUBTRACT"}.get(parts[-1], parts[-1]).upper() + "}"
        with self._unseen(window) if window is not None else contextlib.nullcontext():
            if window is not None:
                self._in_front(window)
                self._sleep(0.1)                             # held keys only count for the window in front: for a moment it is
            self._ui.SendKeys("".join("{" + p.upper() + "}" for p in parts[:-1]) + last, **({"waitTime": 0.1} if self._user32 is not None else {}))
        return f"Pressed {combo}"

    # --- the window he is in himself ---

    def _his_window(self, blocked):
        """(control, program) of the window in front, unless it isn't Claude's to use."""
        if self._user32 is None:
            raise ValueError("that only works on Windows so far")
        front = self._front()
        if front is None:
            raise ValueError("there is no window in front")
        title = next((w.Name for w in self._open_windows() if w.NativeWindowHandle == front.NativeWindowHandle), "")
        app = self._process(front.ProcessId)
        if no := hands.never(app, title) or (f"{app} is blocked by what is running" if any(process_aliases.same_process(app, b) for b in blocked) else ""):
            raise ValueError(no)
        return self._whole(front), app

    def _in_his_window(self, what, job, blocked):
        window, app = self._his_window(blocked)
        if what == "selected":
            return {"said": self._selected()}
        if what == "front_type":
            plain = " ".join(str(job["text"]).split())       # a new line is Enter, and Enter sends
            focused = self._ui.GetFocusedControl()
            if focused is not None and focused.IsPassword:
                raise ValueError("I don't type passwords")
            self._ui.SendKeys("".join({"{": "{{}", "}": "{}}"}.get(c, c) for c in plain), interval=0.004, waitTime=0)
            return {"said": "Typed."}
        if what == "front":
            return {"said": self._command(window, app, str(job["command"]))}
        found = self._by_name(window, str(job["name"]))
        if found is None:
            return {"missing": f"nothing on {app.removesuffix('.exe')} is clearly called {job['name']}"}
        control = found[0]()
        if what == "where":
            return {"rect": self._rect(control), "label": found[2]}
        if hands.RISKY.search(found[2]) or hands.not_in_claude({"do": "press"}, found[2], app):
            return {"missing": f"{found[2]} is not pressed without asking"}
        self._press(window, control)
        return {"said": f"Pressed {found[2]}."}

    def _command(self, window, app, name):
        if name in SCROLL:
            clicks = SCROLL[name]
            (self._ui.WheelUp if clicks > 0 else self._ui.WheelDown)(abs(clicks), interval=0.01, waitTime=0)
        elif name in ("minimize", "maximize"):
            return self._arrange(window, name)
        else:
            if name == "enter":
                self._no_approving(window, app)
            self._ui.SendKeys(FRONT[name], waitTime=0)
        return "Done."

    def _by_name(self, window, wanted):
        """The one thing in that window with this name, or None when there is none or when it could be several."""
        said, rows = _letters(wanted), []
        for make, kind, name in self._named(window):
            if kind in PRESSABLE and name and said:
                plain = _letters(name)
                points = 3 if plain == said else 2 if plain.startswith(said) and len(said) > 3 else 1 if said in plain and len(said) > 4 else 0
                if points:
                    rows.append((points, make, kind, name))
        best = [r for r in rows if r[0] == max((r[0] for r in rows), default=0)]
        visible = []
        for _points, make, kind, name in best[:12]:
            try:
                if not make().IsOffscreen:
                    visible.append((make, kind, name))
            except Exception:
                continue
        return visible[0] if len(visible) == 1 else None

    def _selected(self):
        control = self._ui.GetFocusedControl()
        for _ in range(8):
            if control is None:
                break
            pattern = None if control.IsPassword else control.GetPattern(self._ui.PatternId.TextPattern)
            if pattern:
                text = "\n".join(r.GetText(6000) for r in pattern.GetSelection() or []).strip()
                if text:
                    return text[:6000]
            control = control.GetParentControl()
        raise ValueError("nothing is selected")

    @staticmethod
    def _rect(control):
        r = control.BoundingRectangle
        if r.right <= r.left or r.bottom <= r.top:
            raise ValueError("that isn't on the screen right now")
        return [r.left, r.top, r.right, r.bottom]

    def _arrange(self, window, where):
        """Puts a window on a half of its screen, in the middle, or on the next screen."""
        user32, handle = self._user32, window.NativeWindowHandle
        if user32 is None:
            raise ValueError("that only works on Windows so far")
        if where in ("minimize", "maximize", "restore"):
            user32.ShowWindow(handle, {"minimize": 6, "maximize": 3, "restore": 9}[where])
            return "Done."
        screens = self._screens()
        box = (ctypes.c_long * 4)()
        user32.GetWindowRect(handle, box)
        middle = ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
        here = next((i for i, (x, y, r, b) in enumerate(screens) if x <= middle[0] < r and y <= middle[1] < b), 0)
        big = bool(user32.IsZoomed(handle))
        if self._minimized(window) or big:
            user32.ShowWindow(handle, 9)
            user32.GetWindowRect(handle, box)
        if where in ("other", "next"):
            if len(screens) < 2:
                raise ValueError("there is only one screen")
            x, y, r, b = screens[(here + 1) % len(screens)]
            wide, high = min(box[2] - box[0], r - x), min(box[3] - box[1], b - y)
            user32.SetWindowPos(handle, 0, x + (r - x - wide) // 2, y + (b - y - high) // 2, wide, high, 0x4)
            if big:
                user32.ShowWindow(handle, 3)
            return "Done."
        x, y, r, b = screens[here]
        half, edge = (r - x) // 2, 7                         # Windows draws a window 7 pixels smaller than it says
        places = {"left": (x - edge, y, half + 2 * edge, b - y + edge), "right": (x + half - edge, y, r - x - half + 2 * edge, b - y + edge),
                  "top": (x - edge, y, r - x + 2 * edge, (b - y) // 2 + edge), "bottom": (x - edge, y + (b - y) // 2, r - x + 2 * edge, (b - y) // 2 + edge),
                  "center": (x + (r - x) // 6, y + (b - y) // 10, (r - x) * 2 // 3, (b - y) * 4 // 5)}
        if where not in places:
            raise ValueError("left, right, top, bottom, center, other, maximize, minimize or restore")
        user32.SetWindowPos(handle, 0, *places[where], 0x40)
        return "Done."

    def _screens(self):
        """The part of each screen a window can fill, left to right."""
        out = []

        class Info(ctypes.Structure):
            _fields_ = [("size", ctypes.c_ulong), ("whole", ctypes.c_long * 4), ("work", ctypes.c_long * 4), ("flags", ctypes.c_ulong)]

        @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        def each(screen, _dc, _rect, _more):
            info = Info(size=ctypes.sizeof(Info))
            if self._user32.GetMonitorInfoW(ctypes.c_void_p(screen), ctypes.byref(info)):
                out.append(tuple(info.work))
            return 1
        self._user32.EnumDisplayMonitors(None, None, each, 0)
        return sorted(out)

    def _at(self, what, x, y, how, blocked):
        """What is at that spot, and a real click there for what has no button Windows knows. The mouse goes back to where it was."""
        if self._user32 is None:
            raise ValueError("that only works on Windows so far")
        control = self._ui.ControlFromPoint(x, y)
        if control is None:
            raise ValueError("there is nothing there")
        top = self._user32.GetAncestor(control.NativeWindowHandle or self._user32.WindowFromPoint(ctypes.wintypes.POINT(x, y)), 2)
        owner = next((w for w in self._open_windows() if w.NativeWindowHandle == top), None)
        app = self._process(owner.ProcessId if owner else control.ProcessId)
        if no := self._refused(app, owner.Name if owner else "", blocked):
            raise ValueError(no)
        if what == "at":
            return {"label": self._label(control), "process": app}
        was = ctypes.wintypes.POINT()
        self._user32.GetCursorPos(ctypes.byref(was))
        down, up = (0x8, 0x10) if how == "right" else (0x2, 0x4)
        self._user32.SetCursorPos(x, y)
        for _ in range(2 if how == "double" else 1):
            self._sleep(0.03)
            self._user32.mouse_event(down, 0, 0, 0, 0)
            self._sleep(0.02)
            self._user32.mouse_event(up, 0, 0, 0, 0)
        self._sleep(0.05)
        self._user32.SetCursorPos(was.x, was.y)
        return {"said": "Clicked there"}

    # --- texting somebody on Discord ---

    def _discord(self, blocked):
        """Its window, started behind everything when it is closed. Its little "updating" window comes first and doesn't count."""
        if self._user32 is None:
            raise ValueError("texting only works on Windows so far")
        before = None
        for again in (False, True):
            until = self._clock() + (12 if again else 0.1)
            while True:
                for w, title, app, no in self._windows(blocked):
                    if process_aliases.same_process(app, "discord") and "updater" not in title.lower():
                        if no:
                            raise ValueError(no)
                        window = self._whole(w)
                        if before is not None and self._user32 is not None:     # just started: it comes up by itself when ready
                            self._keep_behind(before, window.ProcessId, STARTING_SECONDS)
                        return window
                if self._clock() >= until:
                    break
                self._sleep(0.4)
            if not again:
                before = self._front()
                self._open("Discord", blocked)
        raise ValueError("Discord didn't open")

    def _wait_for(self, window, pick, seconds):
        """The first thing on it that `pick` wants out of [(make, kind, name)], as soon as it is there."""
        until = self._clock() + seconds
        while True:
            try:
                found = pick(self._named(window))
            except Exception:                                # it was drawing itself again
                found = None
            if found or self._clock() >= until:
                return found
            self._sleep(0.15)

    @staticmethod
    def _field(pattern):
        return lambda seen: next(((make, name) for make, kind, name in seen if kind in ("Edit", "ComboBox", "Document") and pattern.search(name)), None)

    def _chat_find(self, window, to, blocked, server="", voice=False, channel=False):
        """Opens the chat with that person, or that channel. {"label": what its box is called, "who": whose it is, "server"}."""
        self._wake(window)
        if not self._wait_for(window, lambda seen: len([1 for _m, kind, name in seen if name and kind in PRESSABLE]) > 8, 12):
            raise ValueError("Discord is still loading")
        if server or voice or channel or to.startswith("#"):
            return self._channel_find(window, to.lstrip("# "), blocked, server, voice)
        def direct(seen, like=0.9):                                    # his list of chats, when it is on the screen
            rows = [(likeness(to, _BARE.sub("", name)), -len(name), i) for i, (_m, kind, name) in enumerate(seen) if kind in ("Hyperlink", "ListItem", "TreeItem") and _BARE.search(name)]
            top = max(rows, default=(0, 0, 0))
            return seen[top[2]] if top[0] >= like else None

        def click(row):
            self._press(window, row[0]())
            who = _BARE.sub("", row[2])
            chat = self._wait_for(window, lambda seen: (c := self._field(_COMPOSER)(seen)) and likeness(who, _COMPOSER.search(c[1])[1]) >= 0.72 and c, 2.5)
            return chat and {"label": chat[1], "who": _COMPOSER.search(chat[1])[1]}
        row = self._wait_for(window, direct, 0)
        if not row and any(_letters(name) == _letters(to) for _m, name, _k, _rest, _i in self._channels(self._named(window))):
            return self._channel_find(window, to, blocked, "", False)      # a channel of the server he is in, not a stranger of that name
        if row and (chat := click(row)):
            return chat
        nearest = ""
        for query in ("@" + to, to):                         # @ leaves out channels and servers
            self._search_chat(window, query, blocked)
            chat = self._wait_for(window, lambda seen: None if self._field(_SWITCHER)(seen) else self._field(_COMPOSER)(seen), 1.5)
            if chat:
                who = _COMPOSER.search(chat[1])[1]
                if likeness(to, who) >= 0.72 and not re.match(r"message\s+#", chat[1], re.I):
                    return {"label": chat[1], "who": who}
                nearest = who
        if self._wait_for(window, self._field(_SWITCHER), 0):
            self._post(window.NativeWindowHandle, 27)
        row = self._wait_for(window, lambda seen: direct(seen, 0.72), 0.5)       # Aidan, who writes himself aiden: he sees the name before it goes out
        if row and (chat := click(row)):
            return chat
        self._note(window, to)
        raise ValueError(f"nobody there is called {to}" + (f", the nearest is {nearest}" if nearest else "") + "." + self._chats(window))

    @staticmethod
    def _here(seen):
        """The server that is open, or "" in his own chats."""
        return next((m[1] for _make, kind, name in seen if kind == "Group" and (m := _SERVER.match(name))), "")

    @staticmethod
    def _channels(seen):
        """[(make, name, kind, what it says behind it, where)] of the channels in the list on the left."""
        return [(make, m[1], m[2].lower(), m[3], i) for i, (make, _kind, name) in enumerate(seen) if (m := _CHANNEL.match(name))]

    def _channel_find(self, window, to, blocked, server, voice):
        """A channel of a server. What is open afterwards has to be that channel in that server, or nothing is sent."""
        def there(seen):
            return (name := self._here(seen)) and (not server or likeness(server, name) >= 0.72) and name
        where = self._wait_for(window, there, 0)
        if not where and server:
            heard = sorted((w for w in re.findall(r"\w+", server) if len(w) > 3 and w.lower() != server.lower()), key=len, reverse=True)
            for query in (server, *heard[:2]):               # "normal boys" finds nothing, "normal" finds The Normal Bois
                self._search_chat(window, "*" + query, blocked)            # * is servers only
                where = self._wait_for(window, there, 2.5)
                if where:
                    break
            if not where:
                if self._wait_for(window, self._field(_SWITCHER), 0):
                    self._post(window.NativeWindowHandle, 27)
                raise ValueError(f"he is in no server called {server}")
        if not where:
            raise ValueError(f"say which server {to} is in: message(to, text, server)")
        fits = ("voice", "stage") if voice else ("text", "announcement", "announcements", "rules")
        found = lambda seen: [c for c in self._channels(seen) if c[2] in fits]
        self._wait_for(window, found, 2)                     # the list fills a moment after the server opens
        seen = self._named(window)
        rows = found(seen)
        best = max(rows, key=lambda c: (_letters(c[1]) == _letters(to), likeness(to, c[1])), default=None)
        if best and likeness(to, best[1]) < 0.72:
            best = None
        free = [c for c in rows if "locked" not in c[3]]
        if best is None and voice and len(free) == 1:        # "the voice channel", and there is one: he sees its name before it goes out
            best = free[0]
        names = ", ".join(c[1] for c in rows)[:400] or "none"
        if best is None and voice:
            raise ValueError(f"{where} has no voice channel called {to}. It has: {names}")
        if best is None:                                     # not in the part of the list that is drawn
            self._search_chat(window, "#" + to, blocked)
        elif voice:                                          # pressing the channel itself would join the call
            chat = next((make for make, _k, name in seen[best[4]:best[4] + 8] if re.match("open chat$", name, re.I)), None)
            if chat is None:
                self._note(window, to)
                raise ValueError(f"the chat of {best[1]} doesn't open without joining the call")
            self._press(window, chat())
        else:
            self._press(window, best[0]())
        name = best[1] if best else to

        def open_now(seen):
            return there(seen) == where and next((n for _m, k, n in seen if k in ("Edit", "ComboBox", "Document") and (m := _COMPOSER.match(n))
                                                  and not re.match(r"message\s+@", n, re.I) and likeness(name, m[1]) >= 0.72), None)
        label = self._wait_for(window, open_now, 4)
        if not label:
            self._note(window, to)
            raise ValueError(f"{name} didn't open in {where}, so nothing was sent. Its channels: {names}")
        real = _COMPOSER.match(label)[1]
        return {"label": label, "server": where, "channel": real, "who": f"the {real} voice chat in {where}" if voice else f"#{real} in {where}"}

    def _search_chat(self, window, query, blocked):
        """Discord's own search for a chat: types the name and takes the first one, like he would."""
        box = self._wait_for(window, self._field(_SWITCHER), 0)
        for wanted in (_FIND_CHAT, re.compile(r"^direct messages", re.I), _FIND_CHAT):
            if box:
                break
            button = self._wait_for(window, lambda seen, wanted=wanted: next((make for make, kind, name in seen if kind not in ("Edit", "Text") and wanted.search(name)), None), 0.6)
            if button:
                self._press(window, button())
                box = self._wait_for(window, self._field(_SWITCHER), 1.2)
        for _ in range(3):                                   # no such button on this page of Discord
            if not box:
                self._key("ctrl+k", "discord", blocked)
                box = self._wait_for(window, self._field(_SWITCHER), 1.2)
        if not box:
            self._note(window, query)
            raise ValueError("Discord's search didn't open")
        control = box[0]()
        if not self._type_in(window, control, box[1], query):
            raise ValueError("Discord's search didn't take the name")
        self._sleep(0.8)                                     # it searches while you type
        self._note(window, query)
        self._post(window.NativeWindowHandle, 13)

    def _chats(self, window):
        """Who he wrote with lately, so that a name the microphone got wrong can be put right."""
        try:
            names = [_BARE.sub("", name) for _m, kind, name in self._named(window)
                     if kind in ("ListItem", "Hyperlink", "TreeItem") and re.search("direct message", name, re.I) and not re.match("direct messages", name, re.I)]
        except Exception:
            names = []
        return f" His chats: {', '.join(list(dict.fromkeys(n.strip() for n in names if n.strip()))[:25])}" if names else ""

    def _written(self, control, label):
        """What is in a message box. An empty one may say its own name, or hold an invisible character."""
        pattern = control.GetPattern(self._ui.PatternId.ValuePattern)
        value = " ".join(re.sub("[\ufeff\u200b]", "", str(pattern.Value or "")).split()) if pattern else ""
        return "" if value == " ".join(label.split()) else value

    def _chat_send(self, window, label, text, server=""):
        text = " ".join(text.split())
        self._wake(window)
        if server and self._here(self._named(window)) != server:           # every server has a #general
            raise ValueError("another server is open now, so nothing was sent")
        box = self._wait_for(window, lambda seen: next((make for make, kind, name in seen if kind in ("Edit", "Document", "ComboBox") and name == label), None), 1.5)
        if not box:
            raise ValueError("another chat is open now, so nothing was sent")
        control = box()
        draft = self._written(control, label)
        if draft and _letters(draft) != _letters(text):
            raise ValueError("there is something unsent in that chat's box already, so I left it alone")
        if not draft and not self._type_in(window, control, label, text):      # the same text still there from before only needs its Enter
            raise ValueError("the text didn't arrive whole in the box, so it isn't sent")
        def sent(seconds):
            until, pressed = self._clock() + seconds, False
            while self._clock() < until:
                self._sleep(0.15)
                if not self._written(control, label):
                    return True
                sure = None if pressed or "@" not in text else next((make for make, kind, name in self._named(window) if kind == "Button" and _SEND_NOW.match(name)), None)
                if sure:                                     # "you are about to mention 40 people": he said yes to that already
                    self._press(window, sure())
                    pressed = True
            return False
        for again in (False, True):                          # the first Enter can go to a list of emoji or names over the box
            if again:
                self._rouse()
                self._cursor_in(window, control)
            self._post(window.NativeWindowHandle, 13)
            if sent(1.2):
                return self._seen_in_chat(window, text)
        try:                                                 # it takes no keys behind the others: up for a moment, and back
            self._in_front(window)
            control.SetFocus()
            if self._written(control, label):
                self._ui.SendKeys("{Enter}", **({"waitTime": 0.1} if self._user32 is not None else {}))
        finally:
            done = sent(1.5)
            self._wants_front = False
        if done:
            return self._seen_in_chat(window, text)
        raise ValueError("it is typed in the box but Discord took no Enter, so it is NOT sent")

    def _seen_in_chat(self, window, text):
        """The box is empty. Whether it really shows up in the chat is worth knowing before he is told so."""
        piece = max((_letters(p) for p in re.split(r"[@#:]\S+", text)), key=len)[:40]
        shown = lambda seen: any(piece in _letters(name) for _m, kind, name in seen[-250:] if kind in ("Text", "ListItem", "Group"))
        return "Sent" if not piece or self._wait_for(window, shown, 2.5) else "Left the box, but it doesn't show in the chat yet"

    def _type_in(self, window, control, label, text):
        """Real letters in that box, looked at afterwards, and once more when they didn't land."""
        for again in (False, True, True, True):
            if again:
                self._rouse()
            if self._cursor_in(window, control):
                for _ in range(len(self._written(control, label))):
                    self._post(window.NativeWindowHandle, 8)
                self._letters_to(window, text)
                if self._arrived(control, label, text):
                    return True
        return False

    def _rouse(self):
        """It can doze off again halfway, for instance when Windows hides previews of its own."""
        if self._previews is not None:
            self._previews.hide()
            self._sleep(0.15)
            self._previews.show()
        else:
            self._sleep(0.3)

    def _cursor_in(self, window, control):
        """An app built on Chrome brings itself up when the cursor is put in it, and takes no letters after it was put back. Told
        first that it is the active window, it does neither: 10 of 10 on a real Windows, 5 of 10 without."""
        old = self._old_way(control)
        if self._web(window):
            self._active(window.NativeWindowHandle)
        return bool(old and old.Select(1, waitTime=0.05))

    def _active(self, handle, yes=True):
        """Only says so; Windows' real front window stays what it is. _rest takes it back, or Discord would think he is reading it."""
        if yes:
            self._pretending.add(handle)
            self._user32.PostMessageW(handle, 0x0006, 1, 0)     # WM_ACTIVATE, WM_SETFOCUS
            self._user32.PostMessageW(handle, 0x0007, 0, 0)
            self._sleep(0.05)
        else:
            self._user32.PostMessageW(handle, 0x0008, 0, 0)     # WM_KILLFOCUS, WM_ACTIVATE
            self._user32.PostMessageW(handle, 0x0006, 0, 0)

    def _arrived(self, control, label, text):
        for _ in range(8):
            if self._written(control, label) == text:
                return True
            self._sleep(0.1)
        return False

    def _letters_to(self, window, text):
        """Real letters, to where the cursor is in a window that isn't in front."""
        units = text.encode("utf-16-le")
        for i in range(0, len(units), 2):
            self._user32.PostMessageW(window.NativeWindowHandle, 0x102, int.from_bytes(units[i:i + 2], "little"), 1)
            self._sleep(0.003)
        self._sleep(0.1)

    def _note(self, window, to):
        """What Discord showed, for when a name isn't found."""
        import paths
        try:
            with open(paths.private_path("discord_seen.txt"), "w", encoding="utf-8") as f:
                f.write(f"looked for: {to}\n" + "\n".join(f"{kind}: {name}" for _m, kind, name in self._named(window) if name and kind != "Text")[:12000])
        except Exception:
            pass

    def _start_spotify(self):
        program = self._spotify_program()
        if not program:
            self._open("Spotify", [])
        elif self._user32 is not None:
            self._start_unseen(lambda: self._begin([program, "--minimized"]))
        else:
            self._begin([program, "--minimized"])

    def _play_song(self, title, artist, code=""):
        """In Spotify without showing it: its search box is filled in and the play button of exactly that song pressed where it
        is, behind everything or minimized. If that doesn't work it says so; Spotify is never brought up for it."""
        seen, window = [], self._spotify()
        if window is None:
            self._start_spotify()
            until = self._clock() + 6
            while window is None and self._clock() < until:
                self._sleep(0.4)
                window = self._spotify()
        if window is None:
            raise ValueError("Spotify didn't start")
        with self._awake(window):
            boxes = [(make, name) for make, kind, name in self._named(window) if kind in ("Edit", "ComboBox") and _SEARCH_BOX.search(name)]
            box = min(boxes, key=lambda b: "what do you want" not in b[1].lower())[0] if boxes else None
            if box and self._quietly(box(), f"{title} {artist}".strip()):
                seen = self._press_song(window, title, artist, 4.5)
                if seen is None:
                    return f"Playing {title}"
        self._write_down(title, artist, seen)
        raise ValueError(f"Spotify didn't show a play button for {title}" + (f" by {artist}" if artist else ""))

    def _spotify(self):
        return next((self._whole(w) for w, _t, app, _no in self._windows([]) if process_aliases.same_process(app, "spotify")), None)

    @staticmethod
    def _spotify_program():
        import os
        path = os.path.join(os.environ.get("APPDATA", ""), "Spotify", "Spotify.exe")
        return path if os.path.exists(path) else ""

    @contextlib.contextmanager
    def _awake(self, window):
        self._wake(window)
        try:
            yield
        finally:
            if self._woken or self._pretending or self._previews is not None:
                self._sleep(0.2)
                self._rest()

    def _minimized(self, window):
        try:
            return bool(self._ui.IsIconic(window.NativeWindowHandle))
        except Exception:
            return False

    def _press_song(self, window, title, artist, seconds):
        """Waits for that song to be listed and plays it. None when it did, else what was there."""
        until, seen = self._clock() + seconds, []
        while self._clock() < until:
            self._sleep(0.25)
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
            pattern.DoDefaultAction(waitTime=0.05) if pattern else self._press_any(control)
            return True
        pattern = pattern or control.GetPattern(self._ui.PatternId.ValuePattern)
        return bool(pattern and pattern.SetValue(text, waitTime=0.05))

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

    def _open(self, name, blocked, show=False):
        """`show` when he wants to look at it himself. Otherwise it is only there to be used."""
        try:
            window = self._window(name, blocked)
        except ValueError:
            window = None                                    # not open, or not allowed: that is said below
        if window is not None and process_aliases.same_process(self._process(window.ProcessId), name.strip().lower()):
            if not show:
                return f"{name} is open, behind his windows"
            try:
                self._woken.pop(window.NativeWindowHandle, None)
                self._in_front(window)
                return f"{name} is in front"
            except ValueError:
                pass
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
        address, calls = "shell:AppsFolder\\" + found["AppID"], getattr(ctypes, "windll", None)
        if show or self._user32 is None or calls is None:
            self._run(["explorer.exe", address], timeout=15)
            self._sleep(3)
            return f"Opened {found['Name']}"
        self._start_unseen(lambda: calls.shell32.ShellExecuteW(None, "open", address, None, None, 7))
        return f"Opened {found['Name']}, minimized"

    def _start_unseen(self, start):
        """Asks for it minimized. Most apps come up anyway, so whatever new window takes the front is minimized and his gets it back."""
        before, old = self._front(), {c.NativeWindowHandle for c in self._open_windows()}
        start()
        until, came = self._clock() + 9, None
        while self._clock() < until and (came is None or self._clock() < came + 2.5):      # a splash first, then the real one
            self._sleep(0.03)
            now = self._user32.GetForegroundWindow()
            if now and now not in old and not self._his_doing():
                came = self._clock()
                if before is not None:
                    self._give_back(before, now)
                self._user32.ShowWindow(now, 7)
            elif came is None and any(c.NativeWindowHandle not in old and (c.Name or "").strip() for c in self._open_windows()):
                came = self._clock()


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
