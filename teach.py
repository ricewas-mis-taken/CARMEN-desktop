"""Opens a fresh Claude chat that teaches one thing, pointed at the brain notes."""
import webbrowser
from urllib.parse import quote

MAX_TOPIC = 600


def prompt(topic):
    return (
        "Teach me this: " + " ".join(str(topic).split())[:MAX_TOPIC] + "\n\n"
        "First read my Obsidian brain: the Google Drive folder named Lucas (lucastangsd@gmail.com). Newer notes "
        "win. Look up what you need yourself (those notes, Canvas) before asking me anything.\n"
        "Teach one small chunk in plain English, then give me one problem with no answer and wait. When I miss "
        "one, explain why and try me again. When we stop, save what I got wrong as a new note in that folder.")


def url(topic):
    return "https://claude.ai/new?q=" + quote(prompt(topic))


def open_chat(topic, open_url=webbrowser.open):
    open_url(url(topic))
