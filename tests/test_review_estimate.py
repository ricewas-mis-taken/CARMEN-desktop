import plan_brain
import review_store


def s(minutes, solved=True):
    return {"durationSeconds": minutes * 60, "selfSolved": solved}


def test_new_or_unsolved_gets_50_and_fast_ones_get_slack():
    assert review_store.estimate_minutes([]) == 50
    assert review_store.estimate_minutes([s(10), s(12, False)]) == 50
    assert review_store.estimate_minutes([s(12), s(9)]) == 20
    assert review_store.estimate_minutes([s(3)]) == 15
    assert review_store.estimate_minutes([s(120)]) == 90


def test_planner_sees_the_minutes():
    text = plan_brain.board_text([], [], [], [("Hoofball", "Simulation", 20)])
    assert "- Hoofball (Simulation): 20 min" in text
