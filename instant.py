"""What needs no thinking is done here, on this computer, the moment he says it."""
import re

_WANT = r"^(?:please |hey |ok |okay |yo |now |just |can you |could you |will you |would you |go |i want you to )*"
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
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "fifty": 50, "a": 6}
_SONG = re.compile(_WANT + r"(?:play|put on|change (?:the )?(?:song|music) to|switch (?:the )?(?:song|music )?to|throw on)(?: me)?(?: the song)? (.+?)"
                   r"(?: (?:on|in|from) (?:my )?spotify)?" + _END, re.I)
_NOT_A_SONG = re.compile(r"^(?:a |the |some |my |something|anything|it|that|this|with|around|game|games|video|videos|chess|roblox|rivals|valorant|\d)|"
                         r"\b(?:game|video|youtube|playlist|album|podcast|episode|match|round|music|songs)\b", re.I)


def find(text):
    """(what it is, function that does it and returns what to say), or None if it takes thinking."""
    said = " ".join(str(text or "").split())
    import music
    if match := _VOLUME.match(said):
        return "volume", lambda: music.control("louder", min(100, int(match[1])))
    if match := _STEP.match(said):
        by = int(match[2]) if match[2].isdigit() else _NUMBERS.get(match[2].lower())
        if by:
            by = by * 2 if "step" in said.lower() else by
            return "volume", lambda: music.step("louder" if match[1] else "quieter", min(100, by))
    for rule, what in _RULES:
        if re.match(_WANT + rf"(?:{rule})" + _END, said, re.I):
            return "music", lambda what=what: music.control(what)
    if re.match(r"^what(?:'s| is) (?:this song|playing|the song|this song called)" + _END, said, re.I):
        return "music", _what_plays
    match = _SONG.match(said)
    if match and not _NOT_A_SONG.search(match[1]) and len(match[1]) > 1:
        return "song", lambda: music.play_song(match[1].strip(" .,?!"))
    return None


def _what_plays():
    import music
    now = music.now_playing()
    return f"{now['title']} by {now['artist']}." if now and now["title"] else "Nothing that I can see."
