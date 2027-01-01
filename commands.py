"""Everyday commands for the window he is in, done at once: "scroll down", "new tab", "copy", "click Save", "put Discord on the
left". The wording is adapted from OpenSky (MIT, see THIRD_PARTY.txt). Anything else goes to Claude."""
import re

_IT = r"(?:\s+(?:it|this|that|(?:the|this|my) (?:page|text|file|window|tab|screen|document|code)))?"
# (what he says, name of the command, which hands_worker.FRONT knows)
TABLE = [(re.compile(rf"^(?:{said})$", re.I), name) for said, name in (
    (rf"zoom in|make{_IT} (?:bigger|larger)|enlarge{_IT}", "zoom_in"), (rf"zoom out|make{_IT} smaller", "zoom_out"),
    (r"(?:reset (?:the )?zoom|normal size|actual size)", "zoom_reset"),
    (r"scroll (?:down )?a lot|scroll way down", "scroll_down_far"), (r"scroll up a lot|scroll way up", "scroll_up_far"),
    (r"scroll(?: down)?(?: a (?:bit|little))?", "scroll_down"), (r"scroll up(?: a (?:bit|little))?", "scroll_up"),
    (r"(?:scroll|go) (?:all the way )?(?:up )?to the top|scroll all the way up", "top"), (r"(?:scroll|go) (?:all the way )?(?:down )?to the bottom|scroll all the way down", "bottom"),
    (r"(?:open )?find (?:on|in) (?:the|this) page|search this page", "find"), (r"(?:toggle |go )?full ?screen", "full_screen"),
    (r"(?:go to (?:the )?)?address bar", "address_bar"), (r"page down", "page_down"), (r"page up", "page_up"),
    (r"go back(?: a page)?", "back"), (r"go forward(?: a page)?", "forward"), (r"(?:open )?(?:a )?new tab", "new_tab"), (r"close (?:the |this )?tab", "close_tab"),
    (r"(?:go to )?(?:the )?next tab", "next_tab"), (r"(?:go to )?(?:the )?(?:previous|last) tab", "last_tab"), (r"reopen (?:the )?(?:closed |last )?tab", "reopen_tab"),
    (r"(?:open )?(?:a )?new window", "new_window"), (r"(?:refresh|reload)(?: the page| it| this)?", "reload"),
    (rf"copy{_IT}", "copy"), (rf"paste{_IT}", "paste"), (rf"cut{_IT}", "cut"), (rf"undo{_IT}", "undo"), (rf"redo{_IT}", "redo"),
    (r"select (?:all|everything)", "select_all"), (rf"save{_IT}", "save"), (r"(?:hit|press) enter", "enter"), (r"(?:hit|press) escape", "escape"), (r"(?:hit|press) tab", "tab"),
    (rf"minimi[sz]e{_IT}", "minimize"), (rf"maximi[sz]e{_IT}", "maximize"), (r"show (?:me )?(?:the |my )?desktop|minimi[sz]e everything", "desktop"))]
SAID = {"zoom_in": "Bigger.", "zoom_out": "Smaller.", "copy": "Copied.", "paste": "Pasted.", "undo": "Undone.", "redo": "Redone.", "save": "Saved."}
_POLITE = re.compile(r"^(?:please|can you|could you|would you|ok(?:ay)?|hey|yo|now|and|then|just|claude|carmen)[\s,]+", re.I)
_TAIL = re.compile(r",?\s(?:please|for me|now|real quick|rq)$", re.I)
_TYPE = re.compile(r"^type(?: out)?:? (.+)$", re.I | re.S)
_CLICK = re.compile(r"^(?:click|press|hit|tap)(?: on)? (?:the |on )?[\"“]?(.+?)[\"”]?(?: (?:button|link|tab|icon|checkbox))?$", re.I)
_WHERE = re.compile(r"^(?:where(?:'s| is)|show me|point (?:at|to)) (?:the )?(.+?) (?:button|link|tab|icon|menu|setting)$", re.I)
_PLACE = re.compile(r"^(?:put|move|snap|send) (?:the )?(.+?) (?:on|to|in|onto) (?:the |my )?(?:(left|right)(?: (?:side|half))?|(top|bottom) half|(other|second|next) (?:screen|monitor|display)|(middle|center))(?: of (?:the |my )?screen)?$", re.I)
_MIN = re.compile(r"^(minimi[sz]e|maximi[sz]e) (?:the )?(.+)$", re.I)
_NOT_AN_APP = re.compile(r"\b(?:block|task|session|lesson|anki|review|calc|physics|chinese|homework|food|dinner|lunch|break|calendar|board|note|it all|everything)\b", re.I)


def clean(text):
    said = " ".join(str(text or "").split()).rstrip(" .,!?")
    while (shorter := _POLITE.sub("", said)) != said:
        said = shorter
    return _TAIL.sub("", said)


def parse(text):
    """{"do": ..} for the worker, or None."""
    said = clean(text)
    if not said or len(said) > 200:
        return None
    if m := _TYPE.match(said):
        return {"do": "front_type", "text": " ".join(str(text).split()).split(" ", 1)[1] if said.lower() == str(text).strip().lower() else m[1]}
    if len(said) > 70:
        return None
    for pattern, name in TABLE:
        if pattern.match(said):
            return {"do": "front", "command": name}
    if m := _WHERE.match(said):
        return {"do": "where", "name": m[1]}
    if (m := _PLACE.match(said)) and not _NOT_AN_APP.search(m[1]):
        return {"do": "arrange", "app": _app(m[1]), "where": (m[2] or m[3] or ("other" if m[4] else "center")).lower()}
    if (m := _MIN.match(said)) and not _NOT_AN_APP.search(m[2]):
        return {"do": "arrange", "app": _app(m[2]), "where": "minimize" if m[1].lower().startswith("min") else "maximize"}
    if m := _CLICK.match(said):
        return {"do": "front_press", "name": m[1]} if len(m[1].split()) <= 5 and not re.match(r"(?:play|pause|next|stop|it|that|this|here|there|on)$", m[1], re.I) else None
    return None


def _app(name):
    return "" if name.lower() in ("it", "this", "that", "this window", "the window", "window") else re.sub(r"^my | (?:app|window)$", "", name, flags=re.I)


def run(job, send=None):
    """Does it. Returns what to say; most things are seen, so they say nothing much."""
    import hands
    import instant
    try:
        answer = hands.front(job, send)
    except ValueError as e:
        if "no open window" in str(e):                       # it sounded like a program and isn't one
            raise instant.Think(str(e)) from e
        raise
    if job["do"] == "front":
        return SAID.get(job["command"], "Done.")
    return answer
