"""The director plans and Carmen sends; nothing is ever started with permission checks off."""
import json
import types

import pytest

import mission

CHAT = {"id": "abc", "title": "Website", "cwd": ".", "at": 5, "mode": "", "model": "", "status": "closed", "peer": ""}


def fake(calls, agents="[]", answer="done"):
    def run(command, input="", **kw):
        calls.append((command, input))
        out = agents if command[1] == "agents" else answer(command, input) if callable(answer) else answer
        return types.SimpleNamespace(returncode=0, stdout=out, stderr="")
    return run


@pytest.fixture(autouse=True)
def here(monkeypatch, tmp_path):
    import coach
    monkeypatch.setattr(coach, "_claude", lambda: "claude")
    monkeypatch.setattr(mission, "CACHE", str(tmp_path / "mission.json"))


def test_the_list_leaves_out_archived_and_marks_what_is_open():
    records = [{"cliSessionId": "abc", "cwd": "x", "title": "Website", "lastActivityAt": 2},
               {"cliSessionId": "old", "cwd": "x", "isArchived": True}]
    rows = mission.chats(fake([], json.dumps([{"sessionId": "abc", "name": "Website", "status": "busy"},
                                              {"sessionId": "helper", "name": "lucas-f1", "kind": "interactive"}])), records)
    assert [(r["id"], r["status"]) for r in rows] == [("abc", "working")]


def test_a_closed_chat_is_resumed_without_turning_checks_off():
    calls = []
    assert "answered: done" in mission.tell(CHAT, "fix it", run=fake(calls))
    command = calls[-1][0]
    assert command[command.index("--resume") + 1] == "abc" and command[command.index("--permission-mode") + 1] == "acceptEdits"
    assert "bypassPermissions" not in command and "--dangerously-skip-permissions" not in command


def test_an_open_chat_is_messaged_not_resumed():
    calls = []
    open_now = json.dumps([{"sessionId": "abc", "name": "Website", "status": "idle"}])
    mission.tell(CHAT, "fix it", run=fake(calls, open_now, "SENT"))
    assert "SendMessage" in calls[-1][0] and "--resume" not in calls[-1][0]


def test_a_risky_order_to_an_unchecked_chat_needs_his_yes():
    calls = []
    with pytest.raises(ValueError):
        mission.tell({**CHAT, "mode": "bypassPermissions"}, "delete the old branch", confirm=lambda q: False, run=fake(calls))
    assert calls == []


def test_the_director_plans_and_only_real_chats_get_messages():
    calls = []
    plan = json.dumps({"say": "On it.", "send": [{"id": "abc", "text": "ship it"}, {"id": "nope", "text": "x"}]})
    reply = mission.direct("ship the site", rows=[CHAT],
                           run=fake(calls, answer=lambda command, text: plan if "claude-sonnet-5-6" in command else "shipped"))
    assert "On it." in reply and "shipped" in reply and "isn't there" in reply


def test_each_chat_it_directs_is_said_and_listed(monkeypatch):
    said = []
    monkeypatch.setattr(mission, "listener", lambda: said.append((mission.doing, [i["state"] for i in mission.items])))
    plan = json.dumps({"say": "On it.", "send": [{"id": "abc", "text": "ship it"}]})
    mission.direct("ship the site", rows=[CHAT], run=fake([], answer=lambda command, text: plan if "claude-sonnet-5-6" in command else "shipped"))
    assert (f"Directing {CHAT['title']} chat", ["doing"]) in said
    assert said[-1] == ("", ["done"])


def test_stop_leaves_the_rest_unsent(monkeypatch):
    calls = []
    monkeypatch.setattr(mission, "listener", lambda: mission.doing.startswith("Directing") and mission.stop())
    plan = json.dumps({"say": "", "send": [{"id": "abc", "text": "one"}, {"id": "abc", "text": "two"}]})
    reply = mission.direct("both", rows=[CHAT], run=fake(calls, answer=lambda command, text: plan if "claude-sonnet-5-6" in command else "did"))
    assert "Stopped" in reply and [i["state"] for i in mission.items][1] == "left"


def test_it_searches_whole_histories_when_it_needs_to(tmp_path, monkeypatch):
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "abc.jsonl").write_text('{"text": "deployed lucastang.dev/parent"}', encoding="utf-8")
    assert mission.find(["lucastang.dev", "parent"], [CHAT], root=str(tmp_path))[0]["id"] == "abc"
    plans = iter([json.dumps({"search": ["lucastang.dev"]}), json.dumps({"say": "It's the website one."})])
    calls = []
    assert mission.direct("which chat made the page", rows=[CHAT], run=fake(calls, answer=lambda c, t: next(plans) if "claude-sonnet-5-6" in c else "{}")) == "It's the website one."
