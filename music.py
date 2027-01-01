"""Music without asking Claude anything: pause, next, volume, and playing a song by name. Windows tells every program what is
playing and lets it be paused; where that isn't there, the media keys do it."""
import asyncio
import json
import logging
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)
_KEYS = {"play": 0xB3, "pause": 0xB3, "next": 0xB0, "previous": 0xB1, "louder": 0xAF, "quieter": 0xAE, "mute": 0xAD}
SAID = {"play": "Playing.", "pause": "Paused.", "next": "Next one.", "previous": "Going back.", "louder": "Louder.", "quieter": "Quieter.", "mute": "Done."}
# Versions nobody means unless they say so
_NOT_IT = re.compile(r"karaoke|tribute|cover|made famous|originally performed|in the style of|instrumental|lullaby|8.?bit|nightcore|sped up|slowed|"
                     r"remix|acoustic|live\b|piano version|workout", re.I)


def _plain(text):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", re.sub(r"[('’]", "", str(text).lower().replace("&", " and "))).split())


# --- what is playing ---

PACKAGES = ["winrt-runtime", "winrt-Windows.Media.Control", "winrt-Windows.Foundation", "winrt-Windows.Foundation.Collections", "winrt-Windows.Storage.Streams"]


def prepare():
    """The part that reads Windows' media controls, once, in the background. Until it is there the media keys do the work."""
    if sys.platform != "win32":
        return
    try:
        _manager()
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "--only-binary=:all:", *PACKAGES], capture_output=True, timeout=300,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)

def _manager():
    try:
        from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    except ImportError:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    return Manager


async def _session():
    """Spotify if it has anything, else what Windows calls current."""
    manager = await _manager().request_async()
    sessions = list(manager.get_sessions())
    return next((s for s in sessions if "spotify" in str(s.source_app_user_model_id).lower()), None) or manager.get_current_session()


async def _act(what):
    session = await _session()
    if session is None:
        return None
    return await {"play": session.try_play_async, "pause": session.try_pause_async, "next": session.try_skip_next_async,
                  "previous": session.try_skip_previous_async}[what]()


async def _playing():
    session = await _session()
    if session is None:
        return None
    about = await session.try_get_media_properties_async()
    return {"title": about.title, "artist": about.artist, "playing": int(session.get_playback_info().playback_status) == 4}


def now_playing():
    """{"title", "artist", "playing"} or None."""
    try:
        if sys.platform == "win32":
            return asyncio.run(_playing())
        if sys.platform == "darwin":
            out = _script('tell application "Spotify" to (name of current track) & "\\n" & (artist of current track) & "\\n" & (player state as string)')
            title, artist, state = (out.split("\n") + ["", "", ""])[:3]
            return {"title": title, "artist": artist, "playing": state == "playing"} if title else None
    except Exception:
        logger.info("can't tell what is playing", exc_info=True)
    return None


def _script(text):
    return subprocess.run(["osascript", "-e", text], capture_output=True, text=True, timeout=5).stdout.strip()


def _key(code, times=1):
    import ctypes
    for _ in range(times):
        ctypes.windll.user32.keybd_event(code, 0, 1, 0)
        ctypes.windll.user32.keybd_event(code, 0, 3, 0)


def control(what, amount=None):
    """Does it at once. Returns what to say."""
    if what not in SAID:
        raise ValueError(f"I can't do {what} with music")
    if sys.platform == "darwin":
        if what in ("louder", "quieter", "mute"):
            step = {"louder": "+ 15", "quieter": "- 15"}.get(what)
            _script(f"set volume output volume {amount}" if amount is not None else f"set volume output volume ((output volume of (get volume settings)) {step})"
                    if step else "set volume output muted (not (output muted of (get volume settings)))")
        else:
            _script('tell application "Spotify" to ' + {"next": "next track", "previous": "previous track"}.get(what, what))
        return SAID[what]
    if what in ("louder", "quieter"):
        if amount is not None:                           # each press is two percent
            _key(_KEYS["quieter"], 50)
            _key(_KEYS["louder"], max(0, min(50, round(amount / 2))))
            return f"Volume {amount}."
        _key(_KEYS[what], 6)
        return SAID[what]
    if what != "mute":
        try:
            if asyncio.run(_act(what)):
                return SAID[what]
        except Exception:
            logger.info("no media controls, pressing the key", exc_info=True)
    _key(_KEYS[what])
    return SAID[what]


def step(what, percent):
    """Louder or quieter by that much."""
    if sys.platform == "darwin":
        _script(f"set volume output volume ((output volume of (get volume settings)) {'+' if what == 'louder' else '-'} {percent})")
    else:
        _key(_KEYS[what], max(1, round(percent / 2)))
    return f"{'Up' if what == 'louder' else 'Down'} {percent}."


# --- a song by name ---

def _get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Carmen"}), timeout=4) as r:
        return json.load(r)


codes = {}                       # (title, artist): the recording's own code, by which Spotify finds exactly that one


def _codes(found):
    for t in found:
        codes.setdefault((_plain(t["title"]), _plain(t["artist"]["name"])), t.get("isrc") or "")
    return found


def find(query, get=_get):
    """(title, artist) of the version people mean: the most listened to one that has that name."""
    wanted, by = query.strip(), ""
    if match := re.match(r"(.+?) by (.+)$", wanted, re.I):
        wanted, by = match[1], match[2]
    term = urllib.parse.quote(f"{wanted} {by}".strip())
    songs = []
    try:
        songs = [(t["title"], t["artist"]["name"], int(t.get("rank") or 0)) for t in _codes(get(f"https://api.deezer.com/search?limit=40&q={term}")["data"])]
    except Exception:
        logger.info("deezer did not answer", exc_info=True)
    if not songs:
        try:
            found = get(f"https://itunes.apple.com/search?entity=song&limit=25&term={term}")["results"]
            songs = [(t["trackName"], t["artistName"], 1000 - i) for i, t in enumerate(found)]
        except Exception:
            logger.info("itunes did not answer", exc_info=True)
    best = None
    for title, artist, rank in songs:
        if _NOT_IT.search(f"{title} {artist}") and not _NOT_IT.search(query):
            continue
        name = _plain(re.sub(r"\s*[(\[].*", "", title))
        tight = _plain(wanted).replace(" ", "")              # the microphone writes "Sweaterweather"
        fits = (2 if name.replace(" ", "") == tight else 1 if tight in _plain(title).replace(" ", "") else 0) + (
            3 if by and _plain(by) in _plain(artist) else -3 if by else 0)
        score = (fits, rank)
        if best is None or score > best[0]:
            best = (score, title, artist)
    if best is None or best[0][0] < 1:
        return (wanted, by)
    return re.sub(r"\s*[(\[](?:feat|ft|with)\b.*", "", best[1], flags=re.I), best[2]


def _may_play():
    import session_manager
    if session_manager.is_active() and session_manager.is_blocked("Spotify.exe"):
        raise ValueError("Spotify is blocked by what is running")


def ask_spotify(words, order=None, line=None, press=None):
    """An album, a playlist, the queue, a song: whatever he says about music, straight to his Spotify account. `order` is how hands
    reach other apps, for the one thing that needs it: starting Spotify."""
    _may_play()
    import dj
    start = (lambda: order({"do": "start_spotify"})) if order else dj.start_spotify
    try:
        return (line or dj.do)(words, start)
    except dj.Permission as e:
        import webbrowser
        webbrowser.open("https://claude.ai/customize/connectors")
        raise ValueError("Spotify only lets me play, not change playlists. I opened the page: disconnect Spotify there, connect it again and allow everything, then ask me again") from e
    except dj.Away as e:
        if press:
            return press()
        raise ValueError(f"only single songs work right now: {e}. Connect Spotify at claude.ai, under Connectors") from e


def play_song(query, artist="", order=None, get=_get, playing=now_playing, sleep=time.sleep, line=None):
    """Plays it in Spotify. Returns what to say. Where his account can't be reached, the song's button is pressed behind his windows."""
    return ask_spotify(f"play {query}" + (f" by {artist}" if artist else ""), order, line, lambda: _press_song(query, artist, order, get, playing, sleep))


def _press_song(query, artist, order, get, playing, sleep):
    title, who = (query, artist) if artist else find(query, get)
    if sys.platform == "darwin":
        raise ValueError("Spotify has to be connected to your Claude account for that (claude.ai, Connectors)")
    import hands
    (order or hands.order)({"do": "play_song", "title": title, "artist": who, "code": codes.get((_plain(title), _plain(who)), ""), "blocked": []})
    for _ in range(8):
        now = playing()
        if now is None:
            break                                        # Windows can't tell us: believe the button
        if now["playing"] and _plain(title) in _plain(now["title"]):
            return f"{title} by {now['artist'] or who}."
        sleep(0.4)
    else:
        raise ValueError(f"I pressed play on {title} by {who}, but something else is on")
    return f"{title} by {who}." if who else f"{title}."
