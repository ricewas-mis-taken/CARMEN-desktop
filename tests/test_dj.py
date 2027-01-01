"""Spotify through his account: no window, and only the tools it needs."""
import json

import pytest

import dj
import instant
import music
import quick


@pytest.fixture(autouse=True)
def own_files(tmp_path, monkeypatch):
    for name in ("DENY_PATH", "LOG_PATH", "RULES_PATH"):
        monkeypatch.setattr(dj, name, str(tmp_path / name))
    monkeypatch.setattr(dj, "_now", {"live": None, "missing": "", "tried": 0.0})
    monkeypatch.setattr(dj, "prepare", lambda: None)


TOOLS = ["mcp__claude_ai_Spotify__search", "mcp__claude_ai_Spotify__start_playback"]


def player(*answers, tools=TOOLS, servers=()):
    """Stands in for Claude Code. Each answer is a text, or an error to raise."""
    asked, left = [], list(answers)

    class Player:
        alive, turns = True, 0

        def __init__(self, folder):
            self.tools, self.servers, self.closed = [t for t in tools if not any(t.startswith(d + "__") for d in dj.denied())], list(servers), False
            asked.append("new")

        def ask(self, text, seconds=0):
            if text.startswith("Say ok"):
                return "ok"
            asked.append(text)
            answer = left.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        def close(self):
            asked.append("closed")
    return Player, asked


def go(make, words="play my smiley face part two playlist", start=lambda: None):
    return dj.do(words, start, make=make, sleep=lambda s: None)


def test_it_plays_a_playlist_and_says_so():
    make, asked = player('{"say": "Your smiley face part two playlist."}')
    assert go(make) == "Your smiley face part two playlist." and asked == ["new", "play my smiley face part two playlist"]


def test_a_playlist_it_did_not_find_is_looked_for_in_the_list_of_his_own():
    """':(' was second in his own list, but a search for the name only gives strangers' playlists."""
    make, asked = player('{"no": "could not find your frowny face playlist"}', '{"say": "Your frowny face playlist."}')
    assert go(make, "play my frowny face playlist") == "Your frowny face playlist."
    assert "exactly 'my playlists'" in asked[-1] and len(asked) == 3
    make, asked = player('{"no": "could not find that song"}')
    dj._now["live"] = None
    with pytest.raises(ValueError, match="that song"):
        go(make, "play some song")
    assert len(asked) == 2


def test_it_never_sees_his_mail():
    make, asked = player('{"say": "Ok."}', tools=TOOLS + ["mcp__claude_ai_Gmail__send_message", "mcp__other__x"])
    go(make)
    assert dj.denied() == ["mcp__claude_ai_Gmail", "mcp__other"] and asked[:3] == ["new", "closed", "new"]


def test_a_closed_spotify_is_started_and_tried_again():
    make, asked = player('{"no": "device"}', '{"say": "Sweater Weather."}')
    started = []
    assert go(make, start=lambda: started.append(1)) == "Sweater Weather." and started == [1]


def test_a_dead_line_is_replaced_once():
    make, asked = player(RuntimeError("Claude Code stopped"), '{"say": "Playing."}')
    assert go(make) == "Playing." and asked.count("new") == 2


def test_no_connection_is_not_tried_at_every_sentence():
    make, asked = player(tools=[], servers=[{"name": "claude.ai Spotify", "status": "needs-auth"}])
    for _ in range(3):
        with pytest.raises(dj.Away, match="needs-auth"):
            go(make)
    assert asked.count("new") == 1


def test_a_missing_permission_opens_the_page_that_gives_it(monkeypatch):
    import webbrowser
    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    make, _ = player('{"no": "permission"}')
    with pytest.raises(ValueError, match="connect it again"):
        music.ask_spotify("add this to my gym playlist", line=lambda words, start: go(make, words))
    assert opened == ["https://claude.ai/customize/connectors"]


def test_what_is_not_music_goes_back_to_claude():
    make, _ = player('{"no": "not music"}')
    with pytest.raises(dj.NotMusic):
        go(make)


def test_the_command_gives_it_spotify_and_nothing_else(tmp_path, monkeypatch):
    got = {}
    monkeypatch.setattr(dj.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(dj.Player, "_open", lambda self, command, folder, env, popen, first="": got.update(command=command, env=env))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    with open(dj.DENY_PATH, "w") as f:
        json.dump(["mcp__claude_ai_Gmail", "Bash; rm", dj.SERVER], f)
    dj.Player(str(tmp_path / "music"))
    line = got["command"]
    assert line[line.index("--tools") + 1] == "" and line[line.index("--allowedTools") + 1] == dj.SERVER and "--strict-mcp-config" not in line
    assert line[line.index("--disallowedTools") + 1].split(",")[-1] == "mcp__claude_ai_Gmail" and "ANTHROPIC_API_KEY" not in got["env"]


def test_it_reads_from_claude_code_which_tools_there_are():
    lines = iter([json.dumps({"type": "system", "subtype": "init", "tools": TOOLS, "mcp_servers": [{"name": "claude.ai Spotify", "status": "connected"}]}),
                  json.dumps({"type": "result", "result": "ok"})])

    class Process:
        stdin = type("In", (), {"write": lambda s, t: None, "flush": lambda s: None})()
        stdout = lines
        poll = staticmethod(lambda: None)
    live = quick.Live.__new__(quick.Live)
    live._open(["claude"], ".", {}, lambda *a, **k: Process())
    assert live.ask("hi") == "ok" and live.tools == TOOLS


@pytest.mark.parametrize("said", ["can you go to my smiley face number two playlist and start playing that one?", "play the album Blonde", "change the album",
                                  "switch to my party playlist", "play something by Drake", "shuffle my liked songs", "add Starboy to the queue",
                                  "can you change the album to 1989 by Taylor Swift", "My playlist, play Smiley Face Part 2", "play something else",
                                  "add this song to my gym playlist", "save this to my playlist called Instrumentos"])
def test_albums_and_playlists_need_no_second_claude(said, monkeypatch):
    monkeypatch.setattr(music, "ask_spotify", lambda words: words)
    kind, do = instant.find(said)
    assert kind == "song" and do() == said


@pytest.mark.parametrize("said", ["what album is this", "add a block for my playlist app", "play a youtube video from my playlist", "delete my playlist",
                                  "is my playlist good", "add fifteen minutes of Anki", "go to my tasks"])
def test_what_is_something_else_stays_with_claude(said):
    assert instant.find(said) is None


def test_a_blocked_spotify_stays_blocked(monkeypatch):
    import session_manager
    monkeypatch.setattr(session_manager, "is_active", lambda: True)
    monkeypatch.setattr(session_manager, "is_blocked", lambda app: True)
    with pytest.raises(ValueError, match="blocked"):
        music.ask_spotify("play my playlist", line=lambda *a: pytest.fail("asked"))
