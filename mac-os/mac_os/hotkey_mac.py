"""Control Command H, held down, anywhere on the Mac. Looked at 25 times a second instead of hooked, so nothing typed is
ever read: only whether these three keys are down. macOS asks once for Input Monitoring."""
import logging
import threading
import time

logger = logging.getLogger(__name__)
H = 4                                   # the key's number on every layout's H position
_NEEDED = 0x40000 | 0x100000            # Control and Command
_on_talk, _thread = None, None


def arm(on_talk):
    """`on_talk(True)` when the keys go down, `on_talk(False)` when any comes up. None switches it off."""
    global _on_talk, _thread
    _on_talk = on_talk
    if on_talk is None or _thread is not None:
        return
    import Quartz
    ask = getattr(Quartz, "CGPreflightListenEventAccess", None)
    if ask and not ask():
        Quartz.CGRequestListenEventAccess()
    state = Quartz.kCGEventSourceStateHIDSystemState

    def down():
        return (Quartz.CGEventSourceFlagsState(state) & _NEEDED) == _NEEDED and bool(Quartz.CGEventSourceKeyState(state, H))
    _thread = threading.Thread(target=watch, args=(down,), daemon=True, name="talk-key")
    _thread.start()


def watch(down, sleep=time.sleep, running=lambda: True):
    held = None                         # the callback he is held on, so release always reaches the same one
    while running():
        try:
            now = down() and _on_talk is not None
            if now and held is None:
                held = _on_talk
                held(True)
            elif not now and held is not None:
                let_go, held = held, None
                let_go(False)
        except Exception:
            logger.warning("talk key", exc_info=True)
        sleep(0.04)
