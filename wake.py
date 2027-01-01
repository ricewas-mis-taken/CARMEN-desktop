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
_QUIET = re.compile(r"^(?:please )?(?:stop(?: talking| it)?|be quiet|quiet|shut up|shush|enough|never ?mind|that's enough|okay stop)\W*$", re.I)


# Shaped like the name: one sound, ending in d or t
NEAR = re.compile(r"^[ckgqpfhb]?[lr]?(?:ua|au|aw|ou|oa|o|a)[a-z]?(?:d|de|t|ed)$")

# Never the name by themselves, however often they were written down while he was teaching it
COMMON = _ORDERS | _GREET | {"a", "the", "he", "she", "it", "but", "god", "good", "cool", "cup", "cut", "could", "call", "come", "got", "lord",
                             "thought", "quiet", "card", "crowd", "cloud", "club", "yes", "yeah", "no", "not", "and", "oh", "go", "blah", "that",
                             "this", "is", "was", "we", "you", "they", "my", "right", "like", "just", "glad", "close", "clock", "clap"}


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


def is_stop(text):
    return bool(_QUIET.match(str(text or "").strip()))
