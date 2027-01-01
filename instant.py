"""What needs no thinking is done here, on this computer, the moment he says it."""
import re

_WANT = r"^(?:please |go (?:on|to|into) (?:my )?spotify and |open (?:up )?(?:my )?spotify and |on spotify,? |hey |ok |okay |yo |now |just |can you |could you |will you |would you |go |i want you to )*"
_END = r"(?: for me| please| now| real quick| rq| again)*\W*$"
_IT = r"(?: (?:the |my |this |that )?(?:music|song|track|it|spotify|playlist|video))?"
_RULES = (
    (r"(?:paused?|stop|turn off|cut|kill)(?: (?:the |my |by |this |that )?(?:music|song|track|spotify|playlist))", "pause"),
    (r"(?:resume|unpause|continue|keep playing|play)(?: (?:the |my |some )?(?:music|song|spotify|playlist))", "play"),
    (r"(?:skip|next)(?: (?:the |my |this |that |a )?(?:music|song|track|it|one))?|(?:play |go to )?(?:the )?next (?:song|track)|(?:change|switch) (?:the |this )?(?:song|track)", "next"),
    (r"(?:go back|previous|last|play the (?:last|previous))(?: (?:a |one |the )?(?:song|track))", "previous"),
    (r"(?:turn (?:it|the music|the volume|volume|that) up|(?:make it |a bit )?louder|volume up|raise the volume)(?: a (?:bit|little))?", "louder"),
    (r"(?:turn (?:it|the music|the volume|volume|that) down|(?:make it |a bit )?quieter|volume down|lower the volume)(?: a (?:bit|little))?", "quieter"),
    (r"(?:un)?mute(?: (?:it|the music|the sound|my computer))?", "mute"))
_VOLUME = re.compile(_WANT + r"(?:set |turn |put )?(?:the )?volume (?:to |at )?(\d{1,3})(?: percent|%)?" + _END, re.I)
_STEP = re.compile(_WANT + r"(?:(increase|raise|turn up|up)|(?:decrease|lower|reduce|turn down|drop)) (?:the |my )?(?:volume|music|sound) (?:by |up |down )?(?:about )?(\w+)(?: (?:steps?|percent|points?|%))?"
                   + _END, re.I)
_RENEW = re.compile(_WANT + r"((?:update|relaunch|restart)(?: and (?:relaunch|restart))?) (?:my )?(?:carmen|yourself|the app)" + _END + r"|" + _WANT + r"(update and re(?:launch|start)) it" + _END, re.I)
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "fifty": 50, "a": 6}
_APP = re.compile(_WANT + r"(?:(?:(raise|increase|turn up)|lower|decrease|reduce|turn down) (?:the |my )?(?:volume|sound) (?:back up |back |up |down )?(?:on|of|for|in) (?:my )?|(?:only )?turn (?:my )?)"
                  r"(spotify|discord|chrome|roblox|the game|my game)(?: (up|down))?(?: (?:by|to) (\d{1,3}))?(?: specifically| only)?(?: a (?:bit|little|lot))?" + _END, re.I)
_SONG = re.compile(_WANT + r"(?:play|put on|change (?:the )?(?:song|music) to|switch (?:the )?(?:song|music )?to|throw on)(?: me)?(?: the song)? (.+?)"
                   r"(?: (?:on|in|from) (?:my )?spotify)?" + _END, re.I)
_NOT_A_SONG = re.compile(r"^(?:a |the |some |my |something|anything|it|that|this|with|around|game|games|video|videos|chess|roblox|rivals|valorant|\d)|"
                         r"\b(?:game|video|youtube|playlist|album|podcast|episode|match|round|music|songs)\b", re.I)


# More than one song: his playlists, albums, and everything said with "on Spotify" in it
_MORE = re.compile(r"\b(?:playlists?|albums?|ep|mixtape|liked songs|discography|on (?:my )?spotify|to (?:the |my )?queue|shuffle|(?:like|heart|save) this (?:song|track)|"
                   r"(?:songs?|music|something|anything|some) (?:by|from|like)|something (?:else|chill|calm|upbeat|hype|sad))\b", re.I)
_DO_IT = re.compile(r"\b(?:play|put|start|switch|change|go to|go on|shuffle|throw|queue|add|like|heart|save|turn)\b", re.I)
_NOT_MUSIC = re.compile(r"\b(?:youtube|videos?|movies?|game|photos?|pictures?|task|block|volume|louder|quieter|delete|remove|rename|share)\b", re.I)


def _more(said):
    first = re.sub(_WANT, "", said, flags=re.I)
    return (len(said) <= 160 and _MORE.search(said) and _DO_IT.search(said) and not _NOT_MUSIC.search(said)
            and not re.match(r"(?:what|which|how|why|who|when|where|is|are|did|does|do you|have|should)\b", first, re.I))


def find(text):
    """(what it is, function that does it and returns what to say), or None if it takes thinking."""
    said = " ".join(str(text or "").split())
    import music
    if match := _VOLUME.match(said):
        return "volume", lambda: music.control("louder", min(100, int(match[1])))
    if (match := _APP.match(said)) and "game" not in match[2].lower():
        louder = bool(match[1]) or (match[3] or "").lower() == "up"
        if match[1] or match[3] or re.search(r"lower|decrease|reduce|down", said, re.I):
            import dim
            to = int(match[4]) if match[4] and " to " in said.lower() else None
            by = (int(match[4]) if match[4] and to is None else 20) * (1 if louder else -1)
            return "volume", lambda: f"{match[2].capitalize()} is at {dim.set_app(match[2], to, by)} percent."
    if match := _STEP.match(said):
        by = int(match[2]) if match[2].isdigit() else _NUMBERS.get(match[2].lower())
        if by:
            by = by * 2 if "step" in said.lower() else by
            return "volume", lambda: music.step("louder" if match[1] else "quieter", min(100, by))
    if match := _RENEW.match(said):
        import plan_actions
        new = "update" in (match[1] or match[2]).lower()
        return "carmen", lambda: f"{plan_actions._renew(new)}. Back in a few seconds."
    for rule, what in _RULES:
        if re.match(_WANT + rf"(?:{rule})" + _END, said, re.I):
            return "music", lambda what=what: music.control(what)
    if re.match(r"^what(?:'s| is) (?:this song|playing|the song|this song called)" + _END, said, re.I):
        return "music", _what_plays
    if _more(said):
        return "song", lambda: music.ask_spotify(said)
    match = _SONG.match(said)
    if match and not _NOT_A_SONG.search(match[1]) and len(match[1]) > 1:
        return "song", lambda: music.play_song(match[1].strip(" .,?!"))
    return None


def _what_plays():
    import music
    now = music.now_playing()
    return f"{now['title']} by {now['artist']}." if now and now["title"] else "Nothing that I can see."
