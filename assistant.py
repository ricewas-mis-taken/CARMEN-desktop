"""What Claude does when he asks for more than a change to the day: look something up, open something, remember it, or
use any part of Carmen. It is the Ask Claude conversation, reached from the card or by voice."""
import logging
import os
import re
import shutil
import threading
import time

import plan_inbox

# Straight here, without asking the quick coach first
_MORE = re.compile(r"\b(search|look(?:ing)? up|google|youtube|video|website|open|remember|remind|don't forget|note|start a|start the|start my|"
                   r"focus session|pomodoro|theme|page|event|calendar|appointment|board|task|email|weather|news|who (?:is|was)|"
                   r"what does|how do(?:es)?|explain|teach|lesson|end (?:the|this|my)|book|break for|days off|"
                   r"play|music|song|volume|mute|skip|spotify|discord|text|message|dm|tell|app|window|screen|tab|button|click|press|type|switch to|settings|"
                   r"unblock|allow|let me|blocked|turn (?:on|off)|block(?:list)?|allow ?list|list|group|review|problem|history|"
                   r"screen ?time|score|vacation|notes?|requests?|voice|chats?|mission|canvas|chrome|brows\w*|site|assignments?|grades?)\b", re.I)
WAIT_SECONDS = 180
logger = logging.getLogger(__name__)
_FILES_ONLY = ("move_block", "resize_block", "add_block", "remove_block", "remember", "forget")


def wants_more(text):
    import screens
    return bool(_MORE.search(str(text or ""))) or screens.wanted(text)


def _on_gui(work):
    """Runs `work` on the window's thread and waits for what it returns: actions touch windows."""
    import qt_gui_thread
    done, box = threading.Event(), {}

    def run():
        try:
            box["value"] = work()
        except Exception as e:
            box["error"] = e
        done.set()
    qt_gui_thread.run_on_gui_thread(run)
    if not done.wait(WAIT_SECONDS):
        raise TimeoutError("Carmen's window did not answer")
    if "error" in box:
        raise box["error"]
    return box["value"]


_open = {"box": None, "at": 0.0}        # the question before a text, while it is on the screen
_YES = re.compile(r"(?:(?:yes|yeah|yep|yup|sure|ok(?:ay)?|send(?: it)?|do it|go ahead|please|claude|carmen)[\s,.!]*)+", re.I)
_NO = re.compile(r"(?:(?:no|nope|nah|don'?t(?: send(?: it| that)?)?|do not(?: send(?: it| that)?)?|cancel(?: it| that)?|stop|wait|never ?mind|claude|carmen)[\s,.!]*)+", re.I)


# "Yes, press enter, what do you think?" is a yes too. Said with a but, it is for Claude to read
_YES_SEND = re.compile(r"(?:(?:claude|carmen|oh my god|bro|um|uh)[\s,.]*)*(?:yes|yeah|yep|yup|sure|ok(?:ay)?|send it|please)\b(?=.{0,60}\b(?:send|sent|press|enter|do it|go)\b)", re.I | re.S)
_BUT = re.compile(r"\b(?:no|not|don'?t|do not|but|wait|instead|change|cancel|other|wrong|first|stop(?! (?:popping|asking|showing)))\b", re.I)
_NO_SEND = re.compile(r"(?:(?:claude|carmen)[\s,.]*)*(?:no|nope|nah|don'?t|do not|stop|cancel)\b(?=.{0,40}\b(?:send|it|that)\b)", re.I | re.S)


def answered(text):
    """He said yes or no to "Send to Ion?". Only texts can be answered out loud: deleting and buying stay a click."""
    box, said = _open["box"], str(text or "").strip()
    yes, no = bool(_YES.fullmatch(said) or _YES_SEND.match(said) and not _BUT.search(said)), bool(_NO.fullmatch(said) or _NO_SEND.match(said))
    if box is None or time.monotonic() - _open["at"] > 45 or not (yes or no):
        return False
    import qt_gui_thread
    qt_gui_thread.run_on_gui_thread(box.accept if yes else box.reject)
    return True


def _ask_to_send(question):
    """Says it too, and takes his answer from the microphone. It doesn't take the keyboard from what he is doing."""
    import hands
    import voice
    from PySide6.QtCore import Qt
    from qt_ui import carmen_hands, confirm_dialog
    box = confirm_dialog.ConfirmDialog(None, carmen_hands.ASKS, question, "Send", "No")
    box.setAttribute(Qt.WA_ShowWithoutActivating)
    box.setModal(False)
    for button in (box.yes_button, box.no_button):
        button.setDefault(False)
        button.setAutoDefault(False)
    to, _, text = question.removeprefix(hands.SEND_TO).partition("?\n\n")
    _open.update(box=box, at=time.monotonic())
    try:
        voice.asks(f"Send {to} this: {text[:160]}?")
        return box.exec() == confirm_dialog.QDialog.Accepted
    finally:
        _open["box"] = None


def ask_him(question):
    import hands
    if question.startswith(hands.SEND_TO):
        return _ask_to_send(question)
    from qt_ui import carmen_hands, confirm_dialog
    box = confirm_dialog.ConfirmDialog(None, carmen_hands.ASKS, question, "Yes", "No", risky=True)
    box.yes_button.setDefault(False)             # it can pop up while he is typing: Enter must not say yes
    box.yes_button.setAutoDefault(False)
    box.no_button.setDefault(True)
    return box.exec() == confirm_dialog.QDialog.Accepted


def open_page(key):
    from qt_ui import main_window
    main_window.open_main_window()
    window = main_window._win
    if window is not None and key in getattr(window, "_pages", {}):
        window._show_tab(key)


def use_hands(folder, reply, on_gui=_on_gui, step=None, tell=None):
    """(Claude's last reply, lines of what was done): while it asks to look at, press or type in windows, it does that first."""
    import hands
    import planner_chat
    return hands.finish(folder, reply, on_gui, lambda question: on_gui(lambda: ask_him(question)), step or planner_chat.step, tell=tell)


def _quick(folder, text, look=None, note="", heard=None):
    import quick
    names = sorted(n for n in os.listdir(look) if n.endswith(".jpg")) if look else []
    return quick.ask(folder, text, (look, names) if look else None, heard, note)


def handle(text, on_gui=_on_gui, put=None, step=None, overheard=None, heard=None):
    """Does it. Returns (what to tell him, whether that ends the talk), IGNORED if it wasn't for Claude, or None if Claude
    could not be reached. `heard` gets the answer while it is being written."""
    import coach
    import plan_actions
    import quick
    import screens
    folder = plan_inbox.talk_folder()
    if not folder:
        return "This computer has no brain folder set up, so I can't do that here.", True
    extra = {k: v for k, v in (("note", overheard), ("heard", heard)) if v} if put is None else {}
    if put is None:
        put, step = _quick, step or quick.step
    if screens.wanted(text):                 # he means what he sees: look right away
        try:
            pictures = screens.take()
        except Exception as e:
            logger.warning("no look at the screens", exc_info=True)
            return f"I can't see your screens: {e}.", True
        try:
            ok, reply = put(folder, f"{text}\n({screens.words(*pictures)})" if put is not _quick else f"{text}\n(Above: his screens right now, left to right.)",
                            look=pictures[0], **extra)
        finally:
            shutil.rmtree(pictures[0], ignore_errors=True)
    else:
        ok, reply = put(folder, text, **extra)
    if ok and reply.strip().strip("`.").upper().startswith(quick.IGNORE):
        return coach.IGNORED
    if ok and reply.strip().upper().startswith(quick.PLANNER):
        ok, reply = quick.ask(folder, text, kind="deep", heard=heard)
    if not ok:
        logger.warning("assistant: %s", reply[:200])
        return None
    if heard:
        heard(reply, over=True)
    reply, _lines = use_hands(folder, reply, on_gui, step, tell=lambda said: coach.say("claude", said))
    said, actions = plan_actions.split(reply)
    # Plan and memory edits write into the brain folder on Google Drive, which can stall for seconds: done on
    # the window's thread that froze Carmen until Windows killed it. They touch no window, so they run here.
    run = lambda: plan_actions.execute(actions, confirm=ask_him, open_page=open_page)
    files_only = all(a.get("do") in _FILES_ONLY for a in actions)
    results = (run() if files_only else on_gui(run)) if actions else []
    failed = [r for r in results if r.startswith(("Could not", "Kept"))]
    if failed:                               # what really happened beats what was announced
        said = "; ".join(failed) + "."
        if put is _quick:                    # in its own words, not Carmen's error text
            worded, again = step(folder, f"That did not happen: {said}")
            said = plan_actions.split(again)[0] or said if worded else said
    said = said or "; ".join(results) or "Done."
    return said, not said.rstrip().endswith("?")
