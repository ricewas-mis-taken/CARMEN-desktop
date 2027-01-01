"""What Claude does when he asks for more than a change to the day: look something up, open something, remember it, or
use any part of Carmen. It is the Ask Claude conversation, reached from the card or by voice."""
import logging
import re
import shutil
import threading

import plan_inbox

# Straight here, without asking the quick coach first
_MORE = re.compile(r"\b(search|look(?:ing)? up|google|youtube|video|website|open|remember|remind|don't forget|note|start a|start the|start my|"
                   r"focus session|pomodoro|theme|page|event|calendar|appointment|board|task|email|weather|news|who (?:is|was)|"
                   r"what does|how do(?:es)?|explain|teach|lesson|end (?:the|this|my)|book|break for|days off|"
                   r"play|music|song|volume|mute|skip|spotify|discord|app|window|screen|tab|button|click|press|type|switch to|settings|"
                   r"unblock|allow|let me|blocked|turn (?:on|off))\b", re.I)
WAIT_SECONDS = 180
logger = logging.getLogger(__name__)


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


def ask_him(question):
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


def use_hands(folder, reply, on_gui=_on_gui, step=None):
    """(Claude's last reply, lines of what was done): while it asks to look at, press or type in windows, it does that first."""
    import hands
    import planner_chat
    return hands.finish(folder, reply, on_gui, lambda question: on_gui(lambda: ask_him(question)), step or planner_chat.step)


def handle(text, on_gui=_on_gui, put=None, step=None):
    """Does it. Returns (what to tell him, whether that ends the talk), or None if Claude could not be reached."""
    import plan_actions
    import planner_chat
    folder = plan_inbox.plan_folder()
    if not folder:
        return "This computer has no brain folder set up, so I can't do that here.", True
    import screens
    put = put or planner_chat.ask
    if screens.wanted(text):                 # he means what he sees: look right away
        try:
            pictures = screens.take()
        except Exception as e:
            logger.warning("no look at the screens", exc_info=True)
            return f"I can't see your screens: {e}.", True
        try:
            ok, reply = put(folder, f"{text}\n({screens.words(*pictures)})", look=pictures[0])
        finally:
            shutil.rmtree(pictures[0], ignore_errors=True)
    else:
        ok, reply = put(folder, text)
    if not ok:
        logger.warning("assistant: %s", reply[:200])
        return None
    reply, _lines = use_hands(folder, reply, on_gui, step)
    said, actions = plan_actions.split(reply)
    results = on_gui(lambda: plan_actions.execute(actions, confirm=ask_him, open_page=open_page)) if actions else []
    failed = [r for r in results if r.startswith(("Could not", "Kept"))]
    if failed:                               # what really happened beats what was announced
        said = "; ".join(failed) + "."
    said = said or "; ".join(results) or "Done."
    return said, not said.rstrip().endswith("?")
