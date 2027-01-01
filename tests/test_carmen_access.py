"""Claude can read and change the rest of Carmen, and never loosens a running session through it."""
import pytest

import config
import hands
import plan_actions
import session_manager

pytestmark = pytest.mark.usefixtures("isolate_state")


def _run(*actions, confirm=lambda q: False):
    return plan_actions.execute(list(actions), confirm=confirm)


def test_lists_are_made_and_read():
    assert _run({"do": "change_list", "list": "sites", "add": ["https://www.Khan.org/x"]})[0].endswith("added khan.org")
    _run({"do": "change_list", "list": "apps", "add": ["discord.exe"]}, {"do": "save_group", "name": "Chat", "apps": ["Discord.exe"]})
    told = _run({"do": "read_lists"})[0]
    assert "khan.org" in told and "default blocked apps: discord.exe" in told and "app group Chat: discord.exe" in told
    assert config.load_config()["focusRulesVersion"] >= 1


def test_a_running_session_only_gets_stricter():
    config.update_config(lambda cfg: cfg.update(processBlocklist=["discord.exe"]))
    session_manager.start_session(25, "hard", ["discord.exe"], ["khan.org"])
    for change in ({"list": "apps", "where": "session", "remove": ["discord.exe"]},
                   {"list": "sites", "where": "session", "add": ["youtube.com"]},
                   {"list": "apps", "remove": ["discord.exe"]},
                   {"list": "sites", "add": ["youtube.com"]}):
        assert _run({"do": "change_list", **change})[0].startswith("Could not"), change
    _run({"do": "change_list", "list": "sites", "where": "session", "remove": ["khan.org"]},
         {"do": "change_list", "list": "apps", "where": "session", "add": ["steam.exe"]})
    status = session_manager.get_status()
    assert status["domainWhitelist"] == [] and status["processBlocklist"] == ["discord.exe", "steam.exe"]


def test_deleting_and_switching_things_on_need_him():
    _run({"do": "save_group", "name": "Chat", "apps": ["discord.exe"]})
    assert _run({"do": "delete_group", "name": "chat"}) == ["Kept the group Chat"]
    assert _run({"do": "other_apps", "on": True})[0].startswith("Could not")


def test_what_is_read_comes_back_to_claude():
    seen = []

    def step(folder, happened, **kw):
        seen.append(happened)
        return True, "Nothing is blocked."
    reply = '```carmen\n[{"do":"read_lists"}]\n```'
    assert hands.wanted(plan_actions.split(reply)[1])
    said, lines = hands.finish("f", reply, lambda work: work(), lambda q: False, step)
    assert said == "Nothing is blocked." and "default blocked apps" in seen[0] and lines == []


def test_apps_are_found_by_the_name_he_says(monkeypatch):
    import installed_apps
    monkeypatch.setattr(installed_apps, "list_installed_apps",
                        lambda: [{"process_name": "Code.exe", "display_name": "Visual Studio Code"}], raising=False)
    assert _run({"do": "change_list", "list": "apps", "add": ["visual studio"]})[0].endswith("added Code.exe")
    assert "none installed" in _run({"do": "change_list", "list": "apps", "add": ["nonsense"]})[0]


@pytest.mark.parametrize("what", ["tasks", "board", "notes", "sessions", "history", "screentime", "review", "events",
                                  "requests", "settings", "breaks", "score"])
def test_everything_can_be_read(what, isolate_review_db, monkeypatch, tmp_path):
    import quicknote_store
    monkeypatch.setattr(quicknote_store, "PATH", str(tmp_path / "quicknote.json"))
    told = _run({"do": "read_data", "what": what})[0]
    assert told.startswith(f"{what}:"), told
