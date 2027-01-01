"""Carmen's side of talking out loud: switches, setup, and the worker process that holds the microphone and the voice.

Both switches are off until he turns them on, on this computer only. The speech models are downloaded once
(about 900 MB) and checked against known fingerprints before they are used."""
import hashlib
import json
import logging
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

import paths

SETTINGS = paths.private_path("voice.json")
FOLDER = paths.private_path("voice")
SPOKEN = paths.private_path("spoken.json")      # the last things said to it and by it, kept over a relaunch
KEPT = 60
PACKAGES = ["sherpa-onnx==1.13.8", "sounddevice==0.5.6", "numpy"]        # 2.x of sherpa-onnx can't read text out by itself
_FROM = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
FILES = (          # (address, bytes, sha256, what is there afterwards)
    ("asr-models/silero_vad.onnx", 643854, "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6", "silero_vad.onnx"),
    ("tts-models/kokoro-multi-lang-v1_0.tar.bz2", 349894751,
     "554078e536e7f426be00f3bda601307dbc26b3baa3607af962abe61fe167c25c", "kokoro-multi-lang-v1_0"),
    ("asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2", 482423982,
     "32138e576b4f074155bb3c51f3a7c242c741948b5fce2c6e670cfbf43ccd4775", "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"),
    ("speaker-recongition-models/nemo_en_titanet_small.onnx", 40257283,      # (spelled like that there)
     "ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a039063ca22f515a789e", "nemo_en_titanet_small.onnx"))
SPEED = 1.3
VOICES = {"Heart": 3, "Bella": 2, "Sarah": 9, "Nicole (soft)": 6, "Emma (British)": 21, "Isabella (British)": 22}
VOICE = "Heart"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
logger = logging.getLogger(__name__)
if sys.platform == "darwin":
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "mac-os"))
_lock = threading.RLock()
_worker = None
_state = {"note": "", "busy": False, "listening": False, "speaking": 0, "asked": False, "teach": "", "level": 0.0, "level_at": 0.0, "working": 0, "hushed": False}


def settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return {"speak": bool(data.get("speak")), "listen": bool(data.get("listen")), "guess": bool(data.get("guess")),
            "ptt": bool(data.get("ptt", sys.platform == "darwin")),      # a Mac's mic is open only while he holds the key
            "speed": float(data.get("speed") or SPEED),
            "voice": data.get("voice") if data.get("voice") in VOICES else VOICE}


def status():
    """{"speak", "listen", "ready", "busy", "listening", "note"} for the switches."""
    return {**settings(), "ready": installed(), **_state}


def installed():
    import importlib.util
    return (all(os.path.exists(os.path.join(FOLDER, name)) for *_, name in FILES)
            and all(importlib.util.find_spec(m) for m in ("sherpa_onnx", "sounddevice", "numpy")))


def knows_him():
    return os.path.exists(os.path.join(FOLDER, "me.json"))


def teach(on=True):
    """He says the name a few ways, so it knows how he sounds and stops answering to anyone and anything else."""
    with _lock:
        if not installed():
            return
        _start()
        _state.update(teach="Starting the microphone..." if on else "", note="")
        _send(teach=bool(on))


def set_speed(speed):
    with _lock:
        _keep({**settings(), "speed": round(max(0.8, min(1.8, speed)), 2)})
        _send(speed=settings()["speed"])


def set_voice(name):
    with _lock:
        _keep({**settings(), "voice": name if name in VOICES else VOICE})
        _send(voice=VOICES[settings()["voice"]])


def _keep(now):
    os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump(now, f)


def change(**switches):
    """Turns speaking or listening on or off. The first time, it sets itself up in the background."""
    with _lock:
        now = {**settings(), **{k: bool(v) for k, v in switches.items() if k in ("speak", "listen", "guess", "ptt")}}
        _keep(now)
        _arm(now["ptt"])
        if not (now["speak"] or now["listen"] or now["ptt"]):
            stop()
            return
        if installed():
            _start()
            _send(listen=now["listen"] and not now["ptt"], guess=now["guess"])
        elif not _state["busy"]:
            _state["busy"] = True
            threading.Thread(target=_set_up, daemon=True, name="voice-setup").start()


def start():
    """With Carmen: as he left it. An update that needs another file fetches it here."""
    def wake_up():
        import quick
        try:
            quick.warm()
            quick.warm(kind="backup")
            quick.warm(kind="deep")
        except Exception as e:
            logger.info("no quick Claude: %s", e)
        try:
            import dj
            import music
            dj.prepare()
            music.prepare()
        except Exception:
            logger.info("no media controls", exc_info=True)
        try:
            import dim
            dim.prepare()
        except Exception:
            logger.info("nothing to dim other sound with", exc_info=True)
    threading.Thread(target=wake_up, daemon=True, name="quick-warm").start()
    if settings()["speak"] or settings()["listen"] or settings()["ptt"]:
        change()


def _arm(on):
    """The hold-to-talk key, Control Command H. Only a Mac has it."""
    if sys.platform != "darwin":
        return
    try:
        from mac_os import hotkey_mac
        hotkey_mac.arm(talk if on else None)
    except Exception:
        logger.warning("no hold-to-talk key", exc_info=True)


def talk(on):
    """Held down: the microphone is open. Let go: it closes, and what he said goes to Claude, no name needed."""
    with _lock:
        if not installed():
            return
        _start()
        if on:
            hush()
        _send(ptt=bool(on))


# --- setting up, once ---

def _set_up():
    try:
        if shutil.disk_usage(os.path.dirname(FOLDER)).free < 2_000_000_000:
            raise RuntimeError("it needs 2 GB of free space")
        _state["note"] = "Installing the speech engine..."
        done = subprocess.run([sys.executable, "-m", "pip", "install", "--only-binary=:all:", *PACKAGES], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=900, creationflags=_NO_WINDOW)
        if done.returncode != 0:
            raise RuntimeError((done.stderr or done.stdout or "pip failed").strip().splitlines()[-1][:160])
        import importlib
        importlib.invalidate_caches()
        os.makedirs(FOLDER, exist_ok=True)
        total, had = sum(size for _, size, *_ in FILES), 0
        for address, size, fingerprint, name in FILES:
            if not os.path.exists(os.path.join(FOLDER, name)):
                _fetch(_FROM + address, fingerprint, name, had, total)
            had += size
        _state.update(note="", busy=False)
        change()
    except Exception as e:
        logger.warning("voice setup failed", exc_info=True)
        _state.update(note=f"Setup failed: {e}. Flip the switch again to retry.", busy=False)


def _fetch(address, fingerprint, name, had, total, opener=urllib.request.urlopen):
    part = os.path.join(FOLDER, "download.part")
    check = hashlib.sha256()
    with opener(address, timeout=60) as source, open(part, "wb") as out:
        got = 0
        while chunk := source.read(1 << 20):
            out.write(chunk)
            check.update(chunk)
            got += len(chunk)
            _state["note"] = f"Downloading the voice, {100 * (had + got) // total}%"
    if check.hexdigest() != fingerprint:
        os.remove(part)
        raise RuntimeError("a download came out different from what was expected")
    if address.endswith(".onnx"):
        os.replace(part, os.path.join(FOLDER, name))
        return
    _state["note"] = "Unpacking..."
    fresh = os.path.join(FOLDER, "unpacking")
    shutil.rmtree(fresh, ignore_errors=True)
    with tarfile.open(part, "r:bz2") as packed:
        packed.extractall(fresh, filter="data")
    os.replace(os.path.join(fresh, name), os.path.join(FOLDER, name))       # only whole ones count as installed
    shutil.rmtree(fresh, ignore_errors=True)
    os.remove(part)


# --- the worker ---

def _start():
    global _worker
    if _worker and _worker.poll() is None:
        return
    here = os.path.dirname(os.path.abspath(__file__))
    _worker = subprocess.Popen([sys.executable, os.path.join(here, "voice_worker.py"), FOLDER], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                               creationflags=_NO_WINDOW, cwd=here)
    threading.Thread(target=_read, args=(_worker,), daemon=True, name="voice").start()
    _send(speed=settings()["speed"], voice=VOICES[settings()["voice"]])


def stop():
    global _worker
    with _lock:
        worker, _worker = _worker, None
        _state.update(listening=False, speaking=0, teach="")
    if worker:
        try:
            worker.stdin.close()
            worker.wait(timeout=2)
        except Exception:
            worker.kill()


def _send(**order):
    worker = _worker
    if worker and worker.poll() is None:
        try:
            worker.stdin.write(json.dumps(order) + "\n")
            worker.stdin.flush()
            return True
        except (OSError, ValueError):
            pass
    return False


def _read(worker):
    for line in worker.stdout:
        try:
            _event(json.loads(line))
        except ValueError:
            continue
        except Exception:
            logger.exception("voice event failed")
    if worker is _worker:                    # it died by itself
        _state.update(listening=False, speaking=0, teach="", note="The voice stopped. Flip the switch to start it again.")


def _hear_him(level):
    """For the bar at the bottom of the screen. Not while he is in a call: then he is talking to people."""
    if level and not _state["level"]:
        _state["hidden"] = not _state["asked"] and in_call()
    _state.update(level=0.0 if _state.get("hidden") else level, level_at=time.monotonic())


def hears():
    """How loud he is right now while he talks to it, 0 when he isn't."""
    return _state["level"] if time.monotonic() - _state["level_at"] < 0.6 else 0.0


class at_work:
    """`with at_work():` while an answer is being made: the dots at the bottom of the screen."""

    def __enter__(self):
        with _lock:
            _state["working"] += 1

    def __exit__(self, *_error):
        with _lock:
            _state["working"] -= 1


def working():
    """Claude is on something for him and isn't talking about it yet."""
    import hands
    import mission
    import planner_chat
    import work_list
    return bool(hands.doing or mission.doing) or work_list.active() or ((_state["working"] > 0 or planner_chat.busy()) and not speaking())


def _event(what):
    if "listening" in what:
        _state.update(listening=what["listening"], note="")
    elif "level" in what:
        _hear_him(what["level"])
    elif what.get("teach"):
        _state.update(teach=f"{what['at']} of {what['of']}: {what['teach']}", note="")
    elif what.get("taught"):
        _state.update(teach="", note=what["taught"])
        _say("Got it. I know your voice now." if what.get("ok") else "That was too noisy. Let's try that again.")
    elif what.get("error"):
        _state.update(listening=False, note=what["error"])
    elif what.get("sound"):
        if _said_at["at"]:
            _log("first sound", seconds=round(time.monotonic() - _said_at["at"], 1))
            _said_at["at"] = 0.0
    elif what.get("spoke"):
        _state["speaking"] = max(0, _state["speaking"] - 1)
    elif what.get("stop"):
        import hands
        if not what.get("over") or re.search(r"\bstop\b|cancel|never ?mind", str(what.get("said")), re.I):
            hands.stop()                    # "Claude, stop" also means: hands off. "Shh" only means quiet
        if re.search(r"not you|talking to you|wrong person", str(what.get("said")), re.I):
            not_for_me()
        cut_off()
        _state["hushed"] = True             # and it stays quiet, whatever else comes in, until he talks to it again
    elif what.get("woke"):
        _state["hushed"] = False
        _say(_one_of(("Yeah, boss?", "Go ahead.", "I'm here.", "What do you need?")))
    elif what.get("guess"):
        threading.Thread(target=guessed, args=(what["guess"], what.get("kind") or ""), daemon=True, name="voice-guess").start()
    elif what.get("other"):
        _wrote("", f"not your voice ({what['other']})")
    elif what.get("heard"):
        _missed(what["heard"])
        _wrote(what["heard"], "answered")
        _guesses["answered"] = time.monotonic()
        heard(what["heard"])


# Said only when the answer takes a moment, and about what he asked
_MEANWHILE = (
    (r"\b(screens?|monitors?|see (?:this|what)|look at (?:this|that|my))\b", ("Looking at your screens.", "Reading what you've got up.", "Let me see it.")),
    (r"\b(move|push|shift|reschedule|swap|later|earlier|shorten|extend|longer)\b", ("Shuffling your day around.", "Finding it a new slot.", "Checking what that bumps.")),
    (r"\b(youtube|video|google|search|look up|find)\b", ("Digging that up.", "Pulling it up now.", "Running the search.")),
    (r"\b(play|music|song|spotify|volume|skip)\b", ("Cueing it up.", "Let me get to the music.")),
    (r"\b(remember|note|write (?:that )?down|don't forget)\b", ("Writing that down.", "Filing that away.")),
    (r"\b(unblock|allow|let me|blocked)\b", ("Let me see if that holds up.", "Weighing that one.")),
    (r"\b(open|close|press|click|type|send|tell|switch|turn)\b", ("Getting into it now.", "Hands on it.", "Setting that up.")),
    (r"\b(add|task|board|event|appointment|remind)\b", ("Putting that in.", "Making room for it.")),
    (r"\b(schedule|plan|today|tomorrow|next|week|free|time)\b", ("Checking your day.", "Looking over your schedule.")),
    (r"^(?:why|how|explain|what does|what is|what's|who|when|where)\b", ("Good question. One second.", "Let me make sure I get that right.", "Thinking it through.")),
    (r"", ("Give me a second, boss.", "Working through it.", "Bear with me.")))
_CHAT = re.compile(r"^(?:can you )?(?:open|show|bring up)(?: me)?(?: up)? (?:the |your |our |my )?chat\W*$", re.I)
WAIT_BEFORE_A_WORD = 8
_said_at = {"at": 0.0}
_last = {"said": ""}


def _one_of(lines):
    line = random.choice([x for x in lines if x != _last["said"]] or lines)
    _last["said"] = line
    return line


def meanwhile(text):
    return next(_one_of(lines) for what, lines in _MEANWHILE if re.search(what, text, re.I))


def _still_here(text):
    """"Are you there?" is answered at once, without asking Claude anything."""
    import coach
    line = _one_of(("Yeah, I'm here.", "Still here.", "I can hear you.", "Right here. What's up?"))
    coach.say("me", text)
    _state["asked"] = True
    try:
        coach.say("claude", line, done=True)
    finally:
        _state["asked"] = False


_turn = {"now": 0}
_mine = threading.local()        # which of his sentences this thread is answering


def _still_mine():
    return getattr(_mine, "turn", None) in (None, _turn["now"])


def _log(what, **numbers):
    """Times only, no words, so that what is slow can be seen."""
    try:
        path = os.path.join(FOLDER, "times.log")
        if os.path.exists(path) and os.path.getsize(path) > 200_000:
            os.remove(path)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {what} " + " ".join(f"{k}={v}" for k, v in numbers.items()) + "\n")
    except OSError:
        pass


def cut_off():
    """He talked over it: quiet, and Claude stops writing what nobody will hear."""
    import quick
    import work_list
    hush()
    if not work_list.active():
        quick.interrupt()


def heard(text, reply=None):
    """He said something to Claude: it goes the same way as if he had typed it on the card."""
    import assistant
    import coach
    if assistant.answered(text):
        _remember("you", text)
        return
    cut_off()
    _state["hushed"] = False
    _remember("you", text)
    if _CHAT.search(text):
        import qt_gui_thread
        from qt_ui import coach_card
        qt_gui_thread.run_on_gui_thread(coach_card.open_chat)
        return
    import wake
    if wake.is_there(text):
        return _still_here(text)
    waiting = threading.Timer(WAIT_BEFORE_A_WORD, lambda: turn == _turn["now"] and _say(meanwhile(text)))

    turn = _turn["now"]

    def work():
        _mine.turn = turn
        _state["asked"] = True              # asked out loud: answered out loud, even with the coach's voice off
        waiting.daemon = True
        waiting.start()
        began = time.monotonic()
        try:
            (reply or coach.reply)(text)
            _took(text, time.monotonic() - began)
            _log("answered", seconds=round(time.monotonic() - began, 1), cut=not _still_mine())
        finally:
            waiting.cancel()
            _state["asked"] = False
    _said_at["at"] = time.monotonic()
    threading.Thread(target=work, daemon=True, name="voice-reply").start()


# --- without the name ---

GUESSES_A_DAY = 400
TALKING = 75                     # seconds after an answer in which nearly anything he says is part of the talk
_guesses = {"day": "", "count": 0, "answered": -1e9, "last": "", "waiting": None}
_lately = []                     # [(when, what he said, what was done with it)], newest last, shown in the Carmen tab
_thinking = threading.Lock()


def _learned():
    try:
        with open(os.path.join(FOLDER, "learned.json"), encoding="utf-8") as f:
            data = json.load(f)
        return {"yes": list(data["yes"]), "no": list(data["no"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"yes": [], "no": []}


def learn(text, for_claude):
    """He said so himself, or said it again with the name: an example for the next time."""
    with _lock:
        data = _learned()
        for kind in data:
            data[kind] = [t for t in data[kind] if t.lower() != text.lower()]
        data["yes" if for_claude else "no"].append(text[:200])
        with open(os.path.join(FOLDER, "learned.json"), "w", encoding="utf-8") as f:
            json.dump({k: v[-30:] for k, v in data.items()}, f)


def _saved():
    try:
        with open(SPOKEN, encoding="utf-8") as f:
            return [x for x in json.load(f) if isinstance(x, dict) and {"day", "at", "who", "text"} <= set(x)]
    except (OSError, ValueError, TypeError):
        return []


def _remember(who, text):
    """Only what he said to it and what it said: never what it merely overheard."""
    with _lock:
        rows, now = _saved(), time.time()
        row = {"day": time.strftime("%Y-%m-%d"), "at": time.strftime("%H:%M"), "who": who, "text": text[:600], "stamp": now}
        if rows and who == rows[-1]["who"] == "carmen" and now - rows[-1].get("stamp", 0) < 20:
            row["text"] = f"{rows.pop()['text']} {text}"[:600]      # an answer is said a sentence at a time
        try:
            with open(SPOKEN, "w", encoding="utf-8") as f:
                json.dump((rows + [row])[-KEPT:], f)
        except OSError:
            logger.warning("could not keep what was said", exc_info=True)


def merge_spoken(rows):
    """What was said on his other computer, in the Carmen tab's list too."""
    with _lock:
        mine = _saved()
        have = {(r.get("stamp"), r.get("who")) for r in mine}
        new = [{**r, "far": True} for r in rows if (r.get("stamp"), r.get("who")) not in have]
        if new:
            with open(SPOKEN, "w", encoding="utf-8") as f:
                json.dump(sorted(mine + new, key=lambda r: r.get("stamp", 0))[-KEPT:], f)


def kept():
    return _saved()


def spoken():
    """[{"at", "who": "you"|"carmen"|"", "text", "what"}], oldest first. "what" is what was done with something heard."""
    rows = _saved()
    for when, text, what in lately():
        match = next((r for r in reversed(rows) if r["who"] == "you" and r["text"] == text and not r.get("what")), None)
        if match:
            match["what"] = what
        else:
            rows.append({"at": when, "who": "you" if text else "", "text": text, "what": what})
    return sorted(rows, key=lambda r: (r.get("day", time.strftime("%Y-%m-%d")), r["at"]))


def _wrote(text, what):
    _lately.append((time.strftime("%H:%M"), text, what))
    del _lately[:-30]


def _took(text, seconds):
    for i in range(len(_lately) - 1, -1, -1):
        if _lately[i][1] == text and _lately[i][2].startswith("answered"):
            _lately[i] = (*_lately[i][:2], f"answered in {seconds:.1f} s")
            return


def lately():
    return list(_lately)


def not_for_me():
    if _guesses["last"]:
        learn(_guesses["last"], False)
        _guesses.update(last="", answered=-1e9)


def _missed(text):
    """He had to say it again with the name, so the first time was for Claude too."""
    words = set(re.findall(r"[a-z']+", text.lower()))
    for _, earlier, what in _lately[-4:]:
        old = set(re.findall(r"[a-z']+", earlier.lower()))
        if what.startswith("left alone") and len(old) > 2 and len(old & words) >= 0.5 * len(old):
            learn(earlier, True)


def in_call():
    """He is talking to people: a call in his plan, or another program has the microphone (Discord, Zoom, a game)."""
    from datetime import datetime
    import schedule_inbox
    now = datetime.now()
    if any(b["start"] <= now < b["end"] for b in schedule_inbox.beside(now)):
        return True
    try:
        return sys.platform == "win32" and _others_listen()
    except OSError:
        return False


def _others_listen():
    """Windows keeps, for each program, when it last let go of the microphone: 0 means it still has it."""
    import winreg
    top = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    for path in (top, top + r"\NonPackaged"):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            continue
        with key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                name = winreg.EnumKey(key, i)
                if name == "NonPackaged" or "python" in name.lower():       # Carmen itself
                    continue
                try:
                    with winreg.OpenKey(key, name) as app:
                        if winreg.QueryValueEx(app, "LastUsedTimeStop")[0] == 0:
                            return True
                except OSError:
                    continue
    return False


def guessed(text, kind, reply=None, call=None, now=None):
    """He said something without saying who he meant. Answers only if it was Claude; else not a sound. `kind`: what it
    sounds like by itself ("sure", "maybe" or "")."""
    now = time.monotonic() if now is None else now
    if not settings()["guess"] or _state["teach"]:
        return False
    import assistant
    if assistant.answered(text):
        _wrote(text, "answered")
        return True
    import wake
    if (_state["asked"] or _state["speaking"]) and wake.cuts_off(text):
        _wrote(text, "stopped")
        _event({"stop": True, "said": text, "over": True})
        return False
    talking = now - _guesses["answered"] < TALKING and len(text.split()) > 1
    import instant
    quick_one = instant.find(text)
    if quick_one and (quick_one[0] not in ("song", "window") or talking or "spotify" in text.lower()):
        kind = "sure"                                    # "pause the music": nobody else can do that
    if not kind and not talking:
        _wrote(text, "left alone: not a question or an order")
        return False
    if (call or in_call)():
        _wrote(text, "left alone: you're in a call")
        return False
    if kind == "sure":
        _guesses.update(answered=now, last=text)
        _wrote(text, "answered")
        heard(text)
        return True
    if not _thinking.acquire(blocking=False):
        _guesses["waiting"] = text                       # only the newest is still worth answering
        return False
    try:
        answered = _was_it_me(text, talking, reply, now)
        while (later := _guesses["waiting"]) is not None:
            _guesses["waiting"] = None
            answered = _was_it_me(later, True, reply, time.monotonic()) or answered
        return answered
    finally:
        _thinking.release()


def _was_it_me(text, talking, reply, now):
    """One question to Claude, which answers him or says it wasn't for it."""
    import coach
    day = time.strftime("%Y-%m-%d")
    if _guesses["day"] != day:
        _guesses.update(day=day, count=0)
    if _guesses["count"] >= GUESSES_A_DAY:
        return False
    _guesses["count"] += 1
    learned, before = _learned(), [t for _, t, _ in _lately[-4:] if t]
    about = ("He did not say your name, so first decide if he was talking to you. He sits at his computer with you as his voice assistant and "
             "the microphone is always on. He also talks to family, friends and teammates in games, to himself, and reads out loud. ")
    about += ("You two were talking a moment ago, so a follow-up, an answer, a reaction or a correction is for you unless it is plainly for somebody else. "
              if talking else
              "A question anyone could look up, something about his plan, tasks, apps, screen or schoolwork, or an order only a computer can carry "
              "out is for you. Things about the room, food, people by name, or calls to teammates in a game are not. ")
    about += f"Said just before (oldest first): {json.dumps(before)}. "
    if learned["yes"]:
        about += f"These were for you, he told you so: {json.dumps(learned['yes'][-10:])}. "
    if learned["no"]:
        about += f"These were not: {json.dumps(learned['no'][-10:])}. "
    _state["asked"] = True
    began = _said_at["at"] = time.monotonic()
    _mine.turn = _turn["now"]
    try:
        answered = bool((reply or coach.reply)(text, overheard=about))
    finally:
        _state["asked"] = False
        _mine.turn = None
    _log("answered", seconds=round(time.monotonic() - began, 1), for_it=answered)
    _wrote(text, f"answered in {time.monotonic() - began:.1f} s" if answered else "left alone: Claude thought it wasn't for it")
    if answered:
        _guesses.update(answered=time.monotonic() if reply is None else now, last=text)
    return answered


# --- speaking ---

def _stop_button():
    """While it talks there is a Stop under the dots: a word said over the speakers isn't always heard, a click is."""
    try:
        import qt_gui_thread
        from qt_ui import hands_strip
        qt_gui_thread.run_on_gui_thread(hands_strip.show)
    except Exception:
        logger.debug("no stop button", exc_info=True)


def _say(text, expect=False, keep=True):
    """`expect`: he is in a talk with it, so what he says next counts as the answer."""
    if _state["teach"] or (_state.get("hushed") and keep):
        return False
    if not _send(say=text, **({"expect": True} if expect else {})):
        return False
    _state["speaking"] += 1
    _watch_escape()
    _stop_button()
    if keep:
        _remember("carmen", text)
    return True


_escape_watch = None


def _escape_down():
    if sys.platform == "win32":
        import ctypes
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)
    if sys.platform == "darwin":
        import Quartz
        return bool(Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateHIDSystemState, 53))
    return False


def _until_quiet(down=_escape_down, sleep=time.sleep):
    """While it talks, Esc anywhere shuts it up. Only looked at then, and the key still does what it always did."""
    was = down()                            # one already held from before doesn't count
    while speaking():
        now = down()
        if now and not was:
            _event({"stop": True, "said": "", "over": True})
            return
        was = now
        sleep(0.04)


def _watch_escape():
    global _escape_watch
    if _escape_watch is None or not _escape_watch.is_alive():
        _escape_watch = threading.Thread(target=_until_quiet, daemon=True, name="escape-quiets")
        _escape_watch.start()


def asks(question):
    """A question on the screen, said out loud as well when he is talking to it."""
    return (settings()["speak"] or _state["asked"]) and _say(question, expect=True)


def speaker():
    """Says an answer while it is being written, when he asked out loud or has the voice on."""
    if not (settings()["speak"] or _state["asked"]) or _worker is None or _worker.poll() is not None or _state["teach"]:
        return None
    import coach
    import quick
    from datetime import datetime
    return quick.Speaker(lambda sentence, asks: _still_mine() and _say(sentence, expect=asks),
                         lambda first, sentence: coach._not_again(f"{first} {sentence}", datetime.now()) != first)


def speaks(message):
    """Reads out what Claude says to him, when that is switched on (or he is talking to it), but not into a call."""
    if not _still_mine():
        return True                          # he cut it off: it is in the chat, but not said
    if message.get("spoken"):
        return True                          # said while it was being written
    if message.get("who") != "claude" or not (settings()["speak"] or _state["asked"]):
        return False
    if _state["asked"]:
        return _say(message["text"], expect=message["text"].rstrip().endswith("?"))
    from datetime import datetime
    import schedule_inbox
    now = datetime.now()
    if any(b["start"] <= now < b["end"] for b in schedule_inbox.beside(now)):
        return False
    return _say(message["text"])


def hush():
    _turn["now"] += 1
    _state["speaking"] = 0
    _send(hush=True)


def speaking():
    return _state["speaking"] > 0

