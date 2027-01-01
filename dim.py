"""Turns everything else on this computer down while Claude talks, and back to exactly what it was. Runs in the voice worker.

Windows remembers each program's volume for good, so what it was is written down first: if this dies in the middle of a
sentence, the next start puts it back."""
import json
import os
import subprocess
import sys
import threading
import time

LEVEL = 0.2                      # of what it was
TAIL = 0.7                       # seconds after the last word, so it doesn't jump up between two sentences
STEPS, STEP_SECONDS = 6, 0.025
PACKAGES = ["pycaw==20260927"]


def prepare():
    """The part that reaches other programs' volume, once. Without it he still hears Claude, only not dimmed around it."""
    import importlib.util
    if sys.platform == "win32" and importlib.util.find_spec("pycaw") is None:
        subprocess.run([sys.executable, "-m", "pip", "install", "--only-binary=:all:", *PACKAGES], capture_output=True, timeout=300,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)


class _WindowsSound:
    def __init__(self, session):
        self.name, self._volume = session.InstanceIdentifier, session.SimpleAudioVolume

    def get(self):
        return self._volume.GetMasterVolume()

    def set(self, level):
        self._volume.SetMasterVolume(level, None)


class _MacSound:
    """The Mac has no volume per program, but the players have their own."""

    def __init__(self, name):
        self.name = name

    def _tell(self, what):
        return subprocess.run(["osascript", "-e", f'tell application "{self.name}" to {what}'], capture_output=True, text=True, timeout=3).stdout.strip()

    def get(self):
        return int(self._tell("get sound volume")) / 100

    def set(self, level):
        self._tell(f"set sound volume to {round(level * 100)}")


def _sounds():
    """Every other program that can make a sound."""
    if sys.platform == "win32":
        import comtypes
        from pycaw.utils import AudioUtilities
        comtypes.CoInitialize()
        return [_WindowsSound(s) for s in AudioUtilities.GetAllSessions() if s.ProcessId != os.getpid()]
    if sys.platform == "darwin":
        running = subprocess.run(["ps", "-axco", "command"], capture_output=True, text=True, timeout=3).stdout.split("\n")
        return [_MacSound(name) for name in ("Spotify", "Music") if name in running]
    return []


class Dimmer:
    def __init__(self, path, sounds=_sounds, sleep=time.sleep, tail=TAIL):
        self._path, self._sounds, self._sleep, self._tail = path, sounds, sleep, tail
        self._was = {}                                   # name: (volume before, the lower one it was set to)
        self._lock, self._wanted = threading.Lock(), threading.Event()
        self._until = 0.0
        self._over = False
        threading.Thread(target=self._run, daemon=True, name="dim").start()

    def down(self):
        self._until = float("inf")
        self._wanted.set()

    def up(self):
        self._until = time.monotonic() + self._tail

    def close(self):
        """At once, without fading: this process is about to end."""
        self._over = True
        with self._lock:
            self._restore(steps=1)

    def _run(self):
        try:
            self._put_back()
        except Exception:
            pass                                         # no sound device, or the part isn't installed yet
        while not self._over:
            self._wanted.wait()
            self._wanted.clear()
            try:
                with self._lock:
                    if not self._over:
                        self._lower()
                while time.monotonic() < self._until and not self._over:
                    self._sleep(0.05)
                if not self._wanted.is_set():
                    with self._lock:
                        self._restore()
            except Exception:
                continue

    def _lower(self):
        todo = []
        for sound in self._sounds():
            if sound.name in self._was:
                continue
            level = sound.get()
            if level > 0.01:
                self._was[sound.name] = (level, level * LEVEL)
                todo.append((sound, level))
        if not todo:
            return
        with open(self._path, "w", encoding="utf-8") as f:
            json.dump({name: was for name, was in self._was.items()}, f)
        self._fade([(s, a, a * LEVEL) for s, a in todo])

    def _restore(self, steps=STEPS):
        if self._was:
            self._fade([(s, s.get(), self._was[s.name][0]) for s in self._sounds() if s.name in self._was and self._ours(s)], steps)
        self._was = {}
        if os.path.exists(self._path):
            os.remove(self._path)

    def _ours(self, sound):
        """False when he moved that slider himself meanwhile: then it stays where he put it."""
        return abs(sound.get() - self._was[sound.name][1]) < 0.03

    def _fade(self, changes, steps=STEPS):
        for i in range(1, steps + 1):
            for sound, a, b in changes:
                try:
                    sound.set(a + (b - a) * i / steps)
                except Exception:
                    continue                             # that program just closed
            if i < steps:
                self._sleep(STEP_SECONDS)

    def _put_back(self):
        """After a crash in the middle of a sentence."""
        if not os.path.exists(self._path):
            return
        with open(self._path, encoding="utf-8") as f:
            self._was = {name: tuple(was) for name, was in json.load(f).items()}
        with self._lock:
            self._restore(steps=1)


def set_app(app, to=None, by=0):
    """Turns one program to `to` percent, or by `by`, and leaves the rest alone. Returns what it is at now."""
    if sys.platform == "darwin":
        found = [s for s in _sounds() if s.name.lower() == app.lower()]
    elif sys.platform == "win32":
        import comtypes
        import process_aliases
        from pycaw.utils import AudioUtilities
        comtypes.CoInitialize()
        found = [_WindowsSound(s) for s in AudioUtilities.GetAllSessions() if s.Process and process_aliases.same_process(s.Process.name(), app)]
    else:
        found = []
    if not found:
        raise ValueError(f"{app} isn't making any sound right now")
    level = max(0.0, min(1.0, to / 100 if to is not None else max(s.get() for s in found) + by / 100))
    for sound in found:
        sound.set(level)
    return round(level * 100)
