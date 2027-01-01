"""Was that sentence for Claude? Works on text written down on this computer, so nothing leaves it unless it was."""
import re

_SURE = {"claude", "claud", "clawd", "clawde", "klaud", "klaude", "claudes", "claude's"}
_MAYBE = {"cloud", "clawed", "clod", "clog", "clogged", "plot", "clot", "laud", "cloude", "clyde", "clause", "pod",
          "blob", "quad", "plaud", "glaud", "vaud", "baud", "vlog", "claw", "plots", "crowd", "claudia", "cloth", "klaus",
          "flawed", "club", "clark", "plug", "plud", "plaw", "haud", "gaud", "clawd"}                          # what the name is misheard as
_ORDERS = {"move", "search", "remember", "remind", "start", "stop", "open", "add", "delete", "remove", "cancel", "push", "make", "tell",
           "show", "play", "find", "look", "google", "what", "what's", "whats", "when", "when's", "how", "how's", "who", "why", "where",
           "can", "could", "should", "do", "am", "pause", "resume", "end", "finish", "switch", "swap", "read", "write", "note", "set",
           "put", "check", "give", "help", "teach", "explain", "send", "close", "shorten", "extend", "quiet", "shut", "never", "moved",
           "searched", "remembered", "started", "added", "opened", "i", "i'm", "im", "please"}
_GREET = {"hey", "ok", "okay", "yo", "hi", "hello", "alright", "so", "um", "uh", "eh", "well"}
_QUIET = re.compile(r"^(?:please |no,? |okay,? |just |bro,? )*(?:stop(?: talking| it)?|be quiet|quiet|shut (?:the (?:hell|fuck|heck) )?up|shush|enough|never ?mind|that's enough|okay stop|not you|(?:i'm |i was |i wasn't )?(?:not )?talking to you|wrong person)\W*$", re.I)


# Shaped like the name: one sound, ending in d or t
NEAR = re.compile(r"^[ckgqpfhb]?[lr]?(?:ua|au|aw|ou|oa|o|a)[a-z]?(?:d|de|t|ed)$")

# Never the name by themselves, however often they were written down while he was teaching it
COMMON = _ORDERS | _GREET | {"a", "the", "he", "she", "it", "but", "god", "good", "cool", "cup", "cut", "could", "call", "come", "got", "lord",
                             "thought", "quiet", "card", "crowd", "cloud", "club", "yes", "yeah", "no", "not", "and", "oh", "go", "blah", "that",
                             "this", "is", "was", "we", "you", "they", "my", "right", "like", "just", "glad", "close", "clock", "clap", "lot", "load", "about", "what", "want"}


def meant(text, also=()):
    """What he said to Claude, "" if he only said the name, or None if it was not for Claude. `also`: how the name comes
    out when he says it, learned from him."""
    words = str(text or "").split()
    bare = [re.sub(r"[^a-z']", "", w.lower()) for w in words]
    at = 0
    while at < len(bare) and at < 2 and bare[at] in _GREET:
        at += 1
    if at >= len(bare):
        return None
    rest = bare[at + 1:]
    while rest and rest[0] in _SURE:                 # "Claude. Claude!"
        at, rest = at + 1, rest[1:]
    if bare[at] in _SURE or bare[at] in also or (bare[at] in _MAYBE and rest and rest[0] in _ORDERS):
        return " ".join(words[at + 1:]).strip(" ,.-")
    return None


_HIS_PLAN = re.compile(r"\b(?:my|the) (?:schedule|plan|board|next block|quick ?notes?|focus session|screen time|screens?|calendar)\b|"
                       r"\bwhat (?:do i have|am i (?:doing|supposed to)|should i (?:do|work on))\b|\bremind me (?:to|at|in|about)\b|"
                       r"\bhow (?:much time|long|many minutes) (?:do i have|is|have i got)? ?left\b|\b(?:on|in|up) youtube\b", re.I)
_ASKING = {"is", "are", "does", "did", "which", "will", "would", "was", "has", "have"} | (_ORDERS - {
    "i", "i'm", "im", "never", "moved", "searched", "remembered", "started", "added", "opened", "am", "please", "stop", "shut", "quiet"})


_SAYS = re.compile(r"^(?:i'm|im|i am|i've|ive|i|i'll|i will) (?:just )?(?:done|finished|finish|going|gonna|tired|back|stuck|sick|taking|need|want|can't|cant|"
                   r"don't want|won't|have to|forgot|changed|skipping|beat|got|solved)\b", re.I)
_THERE = re.compile(r"^(?:hey |yo |hello |ok |okay )*(?:are you (?:there|alive|up|awake|on|working|listening|still there)(?: right now| now)?|(?:can|do) you hear me|"
                    r"you there|hello)\W*$", re.I)
_TOLD = re.compile(r"\b(?:told|tell|asked|ask|asking|use|using|used|with|from|like|called|on|about|by|to|open|my|the|is|does|did|has|was|and|a) $", re.I)


def called(text, also=()):
    """He names it in the middle or at the end: "Help me out here, Claude." Not "I told Claude about it"."""
    for match in re.finditer(r"\b(?:claude|carmen)\b", str(text or ""), re.I):
        before, after = text[:match.start()], text[match.end():]
        if _TOLD.search(before) or re.match(r"'s|\s+(?:code|said|says|is|was|does|did|can|will|has|app|chat)\b", after, re.I):
            continue
        return " ".join((before.rstrip(" ,") + " " + after.lstrip(" ,.!")).split()).strip(" ,") if after.strip(" .,!?") or before.strip(" ,") else ""
    return None


def is_there(text):
    return bool(_THERE.match(str(text or "").strip()))


def request(text):
    """Said without the name: "sure" if only Carmen could be meant, "maybe" if it is a question or an order, else ""."""
    words = str(text or "").split()
    bare = [re.sub(r"[^a-z']", "", w.lower()) for w in words]
    while bare and (bare[0] in _GREET or bare[0] in ("please", "and", "but", "wait", "actually")):
        bare.pop(0)
    if is_there(text):
        return "sure"
    if len(bare) < 3:
        return ""
    asks = bare[0] in _ASKING or str(text).rstrip().endswith("?")
    if _HIS_PLAN.search(text) and asks or re.match(r"remind me\b", " ".join(bare)):
        return "sure"
    return "maybe" if asks or _SAYS.match(" ".join(bare)) or re.search(r"\b(?:remind me|look up|search for|google)\b", text, re.I) else ""


_HANGS = re.compile(r"\b(?:to|and|or|but|for|the|a|an|of|in|on|at|with|from|my|your|his|her|our|their|this|that|is|are|was|were|be|if|when|because|about|into|up to|so|than|as|"
                    r"between|after|before|something for|can you|could you|i want|i need|like|um|uh)\W*$", re.I)


def waits(text):
    """Seconds to wait for the rest: he stops in the middle of a sentence to think, and that is not the end of it."""
    import instant
    text = str(text or "").strip()
    if not text or is_stop(text) or is_there(text) or instant.find(text):
        return 0.0
    if _HANGS.search(text) and not text.endswith("?"):
        return 1.6
    return 0.0 if text[-1] in ".?!" or len(text.split()) < 4 else 0.5


_CUT = re.compile(r"^(?:no+|nope|nah|stop|shut|quiet|wait|hold|hang|okay|ok|enough|never ?mind|be quiet|shush|dude|bro|bruh|hey|yo|claude|hush|listen|whoa|chill|alright)\b", re.I)


def cuts_off(text):
    """A few words said over Claude's voice that only mean: stop talking."""
    words = str(text or "").split()
    return is_stop(text) or (0 < len(words) <= 4 and bool(_CUT.match(words[0])) and not text.rstrip().endswith("?"))


# these mean quiet wherever they are in a short sentence, whatever is said around them
_SHUT = re.compile(r"\b(?:shut (?:the \w+ )?up|shut it|stop (?:talking|speaking|it already)|be quiet|shush|zip it|stfu)\b|\b(?:stop|quiet|enough)\W+(?:stop|quiet|enough)\b", re.I)


def is_stop(text):
    text = str(text or "").strip()
    return bool(_QUIET.match(text)) or (len(text.split()) <= 12 and bool(_SHUT.search(text)))
