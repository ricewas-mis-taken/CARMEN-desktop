from mac_os import menubar_timer_mac as m


def test_card_stays_on_the_screen_the_item_is_on():
    assert m.card_x(1700, 324, 1440, 1920) == 1538          # second screen to the right
    assert m.card_x(-500, 324, -1920, 1920) == -662         # second screen to the left
    assert m.card_x(1430, 324, 0, 1440) == 1440 - 324 - 4   # clamped at the right edge
