"""Windows itself, without opening its settings: the volume mixer, which speakers are used, the microphone, the language he
types in, the language Windows speaks, and light or dark."""
import ctypes
import logging
import subprocess
import sys
import threading
import time

logger = logging.getLogger(__name__)
# what he calls it: (Windows' tag, primary language number)
LANGUAGES = {"english": ("en-US", 0x09), "chinese": ("zh-Hans-CN", 0x04), "mandarin": ("zh-Hans-CN", 0x04), "pinyin": ("zh-Hans-CN", 0x04),
             "simplified chinese": ("zh-Hans-CN", 0x04), "traditional chinese": ("zh-Hant-TW", 0x04), "spanish": ("es-MX", 0x0A),
             "french": ("fr-FR", 0x0C), "german": ("de-DE", 0x07), "japanese": ("ja-JP", 0x11), "korean": ("ko-KR", 0x12),
             "italian": ("it-IT", 0x10), "portuguese": ("pt-BR", 0x16), "russian": ("ru-RU", 0x19), "vietnamese": ("vi-VN", 0x2A),
             "hindi": ("hi-IN", 0x39), "arabic": ("ar-SA", 0x01), "tagalog": ("fil-PH", 0x64), "filipino": ("fil-PH", 0x64)}
WAIT_FOR_APP = 3600              # seconds a volume for a program that is silent now is kept for when it makes a sound
_waiting = {}                    # program: (what to set, until)
_lock = threading.Lock()


def _windows():
    if sys.platform != "win32":
        raise ValueError("that only works on Windows so far")


def _shell(script, *values, seconds=40):
    """PowerShell. Values go in as arguments, never into the text of the script."""
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "& {" + script + "}", *values], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=seconds, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode or done.stderr.strip():
        raise ValueError((done.stderr.strip().splitlines() or ["Windows refused"])[0][:200])
    return done.stdout.strip()


# --- the volume mixer ---

def _audio():
    _windows()
    import comtypes
    from pycaw.utils import AudioUtilities
    comtypes.CoInitialize()
    return AudioUtilities


def _programs():
    """[(name, its volume slider)], one for each sound a program has open."""
    out = []
    for s in _audio().GetAllSessions():
        try:
            name = s.Process.name() if s.Process else "System sounds"
        except Exception:
            continue                                     # it just closed
        out.append((name, s.SimpleAudioVolume))
    return out


def _named(app, programs):
    import process_aliases
    wanted = str(app or "").strip().lower()
    if not wanted:
        raise ValueError("which program?")
    exact = [s for name, s in programs if process_aliases.same_process(name, wanted)]
    return exact or [s for name, s in programs if wanted.replace(" ", "") in name.lower().replace(" ", "")]


def _title(name):
    return name.removesuffix(".exe").removesuffix(".EXE").replace("_", " ")


def mixer():
    """Every program in Windows' volume mixer, as lines."""
    speakers = _audio().GetSpeakers()
    whole = speakers.EndpointVolume
    lines = [f"everything: {round(whole.GetMasterVolumeLevelScalar() * 100)} percent{', muted' if whole.GetMute() else ''} (on {speakers.FriendlyName})"]
    seen = {}
    for name, slider in _programs():
        seen.setdefault(_title(name), slider)
    return "\n".join(lines + [f"{name}: {round(s.GetMasterVolume() * 100)} percent{', muted' if s.GetMute() else ''}" for name, s in sorted(seen.items())])


def _set(sliders, to, by, mute):
    level = None
    if to is not None or by:
        level = max(0.0, min(1.0, to / 100 if to is not None else max(s.GetMasterVolume() for s in sliders) + by / 100))
    for s in sliders:
        if level is not None:
            s.SetMasterVolume(level, None)
            if level > 0 and mute is None:
                s.SetMute(0, None)
        if mute is not None:
            s.SetMute(int(bool(mute)), None)
    return round(max(s.GetMasterVolume() for s in sliders) * 100)


def set_app(app, to=None, by=0, mute=None, programs=None):
    """One program's slider, the others stay. A program that isn't making a sound has no slider yet: it gets this one when it does."""
    if to is None and not by and mute is None:
        raise ValueError("how loud?")
    found = _named(app, (programs or _programs)())
    name = str(app).strip()
    name = name[:1].upper() + name[1:]
    if not found:
        if by and to is None:
            raise ValueError(f"{name} isn't making a sound, so it has no volume to change yet")
        with _lock:
            _waiting[str(app).strip().lower()] = ((to, 0, mute), time.monotonic() + WAIT_FOR_APP)
        _watch(programs or _programs)
        return f"{name} is silent right now. It will be {'muted' if mute else f'at {to} percent'} as soon as it makes a sound"
    level = _set(found, to, by, mute)
    return f"{name} is muted" if mute else f"{name} is at {level} percent"


_watcher = None


def _watch(programs, sleep=time.sleep):
    global _watcher
    if _watcher is not None and _watcher.is_alive():
        return

    def work():
        while True:
            with _lock:
                for app in [a for a, (_w, until) in _waiting.items() if until < time.monotonic()]:
                    del _waiting[app]
                todo = dict(_waiting)
            if not todo:
                return
            try:
                there = programs()
                for app, (how, _until) in todo.items():
                    if found := _named(app, there):
                        _set(found, *how)
                        with _lock:
                            _waiting.pop(app, None)
            except Exception:
                logger.info("mixer", exc_info=True)
            sleep(1.5)
    _watcher = threading.Thread(target=work, daemon=True, name="mixer")
    _watcher.start()


def set_all(to=None, by=0, mute=None):
    """The volume of the whole computer, exactly."""
    whole = _audio().GetSpeakers().EndpointVolume
    if to is not None or by:
        level = to / 100 if to is not None else whole.GetMasterVolumeLevelScalar() + by / 100
        whole.SetMasterVolumeLevelScalar(max(0.0, min(1.0, level)), None)
    if mute is not None:
        whole.SetMute(int(bool(mute)), None)
    return "Muted" if mute else f"Volume is {round(whole.GetMasterVolumeLevelScalar() * 100)} percent"


def set_mic(mute):
    mic = _audio().GetMicrophone()
    if mic is None:
        raise ValueError("there is no microphone")
    from ctypes import POINTER, cast
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume
    cast(mic.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume)).SetMute(int(bool(mute)), None)
    return "Your microphone is off everywhere, so I can't hear you either. Turn it back on in Windows or type to me" if mute else "Your microphone is on"


def outputs():
    """[(name, id)] of the speakers and headphones that are plugged in."""
    audio = _audio()
    from pycaw.constants import DEVICE_STATE, EDataFlow
    return [(d.FriendlyName, d.id) for d in audio.GetAllDevices(data_flow=EDataFlow.eRender.value, device_state=DEVICE_STATE.ACTIVE.value)]


def set_output(name):
    """Sound comes out of these from now on."""
    there, wanted = outputs(), str(name or "").strip().lower()
    found = [d for d in there if wanted and wanted in str(d[0]).lower()] or [
        d for d in there if any(len(w) > 2 and w in str(d[0]).lower() for w in wanted.split() if w not in ("the", "my", "speaker", "sound", "output"))]
    if not found:
        raise ValueError(f"nothing called {name} is connected. There is: {', '.join(str(n) for n, _ in there)}")
    _audio().SetDefaultDevice(found[0][1])
    return f"Sound goes to {found[0][0]}"


# --- languages ---

def _language(name):
    wanted = " ".join(str(name or "").lower().split())
    found = LANGUAGES.get(wanted) or next((v for k, v in LANGUAGES.items() if k in wanted), None)
    if not found:
        raise ValueError(f"I don't know a language called {name}")
    return found


def _user32():
    u = ctypes.WinDLL("user32")
    u.GetKeyboardLayoutList.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    u.GetForegroundWindow.restype = ctypes.c_void_p
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    u.GetKeyboardLayout.restype = ctypes.c_void_p
    u.LoadKeyboardLayoutW.argtypes, u.LoadKeyboardLayoutW.restype = [ctypes.c_wchar_p, ctypes.c_uint], ctypes.c_void_p
    u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
    return u


def _keyboards(u):
    n = u.GetKeyboardLayoutList(0, None)
    many = (ctypes.c_void_p * n)()
    u.GetKeyboardLayoutList(n, many)
    return [int(k or 0) for k in many]


def typing_language(u=None):
    """Number of the language the window in front types in."""
    u = u or _user32()
    return int(u.GetKeyboardLayout(u.GetWindowThreadProcessId(u.GetForegroundWindow(), None)) or 0) & 0x3FF


def set_typing(name):
    """The language he types in, in the window in front and in the ones he goes to. One he doesn't have yet is added."""
    _windows()
    tag, number = _language(name)
    u, added = _user32(), False
    there = [k for k in _keyboards(u) if k & 0x3FF == number]
    if not there:
        _shell("param($tag) $ErrorActionPreference='Stop'; $l = Get-WinUserLanguageList; if (-not ($l | Where-Object LanguageTag -eq $tag)) "
               "{ $l.Add($tag); Set-WinUserLanguageList $l -Force }", tag)
        added = True
        for _ in range(20):
            there = [k for k in _keyboards(u) if k & 0x3FF == number]
            if there:
                break
            time.sleep(0.25)
    if not there:
        raise ValueError(f"Windows added {name} but hasn't loaded its keyboard yet. Ask again in a minute")
    for attempt in range(60):                                # right after one was added, programs hear of it late
        front = u.GetForegroundWindow()
        if front and attempt % 12 == 0:
            u.PostMessageW(front, 0x50, 0, there[0])         # WM_INPUTLANGCHANGEREQUEST
        time.sleep(0.05)
        if typing_language(u) == number:
            break
    else:
        raise ValueError(f"the window in front didn't take {name}. Click in it and press Windows and space")
    return f"You're typing in {name}" + (", I added it to Windows" if added else "")


def set_windows_language(name):
    """Menus and settings of Windows. Needs the language to be downloaded, and only shows after signing in again."""
    _windows()
    tag, _number = _language(name)
    try:
        have = _shell("(Get-InstalledLanguage).LanguageId -join ','", seconds=60).lower().split(",")
    except ValueError:
        have = []
    match = next((h for h in have if h and (h == tag.lower() or h.split("-")[0] == tag.lower().split("-")[0])), "")
    if not match:
        import os
        os.startfile("ms-settings:regionlanguage")
        return f"Windows hasn't downloaded {name} yet, and that needs you: I opened the page, press Add a language"
    _shell("param($tag) Set-WinUILanguageOverride -Language $tag", match)
    return f"Windows will be in {name} the next time you sign in"


def set_dark(on):
    _windows()
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
        for value in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, value, 0, winreg.REG_DWORD, 0 if on else 1)
    send = ctypes.WinDLL("user32").SendMessageTimeoutW
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
    send(0xFFFF, 0x1A, 0, "ImmersiveColorSet", 2, 200, None)
    return f"Windows is {'dark' if on else 'light'}"


HELP = (
    "COMPUTER: mixer() reads Windows' volume mixer, every program with its volume. app_volume(app, to percent or by plus or minus percent, mute true/false) is one "
    "program's slider, any program, also one that is silent now. volume(to or by percent, mute true/false) is the whole computer. sound_output(name) picks the speakers "
    "or headphones, mic(mute true/false), typing_language(name: English, Chinese and so on) is what he types in and adds it if it isn't there, "
    "windows_language(name) is what Windows itself is written in, dark_mode(on true/false). 'Change my language' without more means what he types in. ")
READS = ("mixer",)


def run(a):
    """One action, or None when it isn't from here."""
    do = a.get("do")
    number = lambda key: int(a[key]) if a.get(key) not in (None, "") else None
    if do == "mixer":
        return mixer()
    if do == "app_volume":
        return set_app(a["app"], number("to"), number("by") or 0, a.get("mute"))
    if do == "volume":
        return set_all(number("to"), number("by") or 0, a.get("mute"))
    if do == "sound_output":
        return set_output(a["name"])
    if do == "mic":
        return set_mic(a.get("mute", True))
    if do == "typing_language":
        return set_typing(a["name"])
    if do == "windows_language":
        return set_windows_language(a["name"])
    if do == "dark_mode":
        return set_dark(a.get("on", True))
    return None
