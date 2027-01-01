"""Two ways to shut it up that don't depend on being louder than the speakers."""
import voice
import voice_worker


def test_a_quiet_stop_over_its_voice_counts_but_its_own_words_do_not():
    told, heard = [], ["so the answer stop is"]
    ears = voice_worker.Ears(lambda s: heard[0], tell=lambda **k: told.append(k))
    ears.says("The bus stop is on the left.")
    assert not ears.catch_stop([]) and told == []
    ears.says("Poland is the safe pin.")
    assert ears.catch_stop([]) and told[0]["stop"]


def test_escape_while_it_talks_quiets_it(monkeypatch):
    events, keys = [], iter([False, False, True])
    monkeypatch.setattr(voice, "speaking", lambda: True)
    monkeypatch.setattr(voice, "_event", events.append)
    voice._until_quiet(down=lambda: next(keys), sleep=lambda s: None)
    assert events == [{"stop": True, "said": "", "over": True}]
