import datetime as dt

from cat_detect.config import DecisionConfig
from cat_detect.decision import Action, SprayDecider
from cat_detect.types import Detection

CAT = Detection("cat", 0.9, (0.4, 0.5, 0.6, 0.8))
WEAK_CAT = Detection("cat", 0.3, (0.4, 0.5, 0.6, 0.8))
TINY_CAT = Detection("cat", 0.9, (0.50, 0.50, 0.51, 0.51))
PERSON = Detection("person", 0.8, (0.0, 0.0, 0.2, 0.9))
NOON = dt.datetime(2026, 12, 25, 12, 0)


def feed(dec, frames, start=0.0, step=0.33, wall=NOON):
    out = []
    t = start
    for dets in frames:
        out.append(dec.update(dets, t, wall))
        t += step
    return out


def test_needs_required_hits_in_window():
    dec = SprayDecider(DecisionConfig(window_frames=4, required_hits=3))
    actions = [r.action for r in feed(dec, [[CAT], [CAT], [CAT]])]
    assert actions == [Action.WATCHING, Action.WATCHING, Action.SPRAY]


def test_three_of_four_with_a_miss():
    dec = SprayDecider(DecisionConfig(window_frames=4, required_hits=3))
    actions = [r.action for r in feed(dec, [[CAT], [], [CAT], [CAT]])]
    assert actions[-1] is Action.SPRAY


def test_single_flicker_does_not_spray():
    dec = SprayDecider(DecisionConfig(window_frames=4, required_hits=3))
    actions = [r.action for r in feed(dec, [[CAT], [], [], [CAT], [], []])]
    assert Action.SPRAY not in actions


def test_old_hits_expire_by_window_sec():
    dec = SprayDecider(DecisionConfig(window_frames=4, required_hits=3, window_sec=5))
    feed(dec, [[CAT], [CAT]], start=0, step=0.3)
    r = dec.update([CAT], 20.0, NOON)  # 20秒後の1枚だけでは撒かない
    assert r.action is Action.WATCHING


def test_low_confidence_and_tiny_boxes_are_ignored():
    dec = SprayDecider(DecisionConfig(cat_conf=0.5, min_cat_area=0.002))
    actions = [r.action for r in feed(dec, [[WEAK_CAT], [TINY_CAT]] * 3)]
    assert set(actions) == {Action.IDLE}


def test_roi_filters_by_center():
    dec = SprayDecider(DecisionConfig(roi=[0.0, 0.0, 0.3, 0.3]))
    assert dec.update([CAT], 0, NOON).action is Action.IDLE
    dec = SprayDecider(DecisionConfig(roi=[0.3, 0.4, 0.7, 1.0]))
    assert dec.update([CAT], 0, NOON).action is Action.WATCHING


def test_person_blocks_and_holds():
    dec = SprayDecider(DecisionConfig(block_hold_sec=30, required_hits=3))
    r = dec.update([CAT, PERSON], 0.0, NOON)
    assert r.action is Action.BLOCKED
    # 人が消えても30秒は撒かない
    actions = [r.action for r in feed(dec, [[CAT]] * 10, start=1.0)]
    assert set(actions) == {Action.BLOCKED}
    # 30秒たてば猫を数え直して撒く
    actions = [r.action for r in feed(dec, [[CAT]] * 3, start=31.0)]
    assert actions[-1] is Action.SPRAY


def test_person_outside_roi_still_blocks():
    dec = SprayDecider(DecisionConfig(roi=[0.3, 0.4, 0.7, 1.0]))
    assert dec.update([CAT, PERSON], 0, NOON).action is Action.BLOCKED


def test_cooldown_after_spray():
    dec = SprayDecider(DecisionConfig(cooldown_sec=60, required_hits=1, window_frames=1))
    assert dec.update([CAT], 0, NOON).action is Action.SPRAY
    dec.record_spray(0)
    assert dec.update([CAT], 30, NOON).action is Action.COOLDOWN
    assert dec.update([CAT], 61, NOON).action is Action.SPRAY


def test_failed_spray_does_not_start_cooldown():
    dec = SprayDecider(DecisionConfig(required_hits=1, window_frames=1))
    assert dec.update([CAT], 0, NOON).action is Action.SPRAY
    # record_spray を呼ばなければ次も SPRAY（ESP32 に届かなかった場合）
    assert dec.update([CAT], 1, NOON).action is Action.SPRAY


def test_hourly_limit():
    dec = SprayDecider(DecisionConfig(cooldown_sec=1, max_sprays_per_hour=2, required_hits=1, window_frames=1))
    for t in (0, 10):
        assert dec.update([CAT], t, NOON).action is Action.SPRAY
        dec.record_spray(t)
    assert dec.update([CAT], 20, NOON).action is Action.RATE_LIMITED
    assert dec.update([CAT], 3601, NOON).action is Action.SPRAY


def test_active_hours_across_midnight():
    cfg = DecisionConfig(active_hours=[18, 7], required_hits=1, window_frames=1)
    dec = SprayDecider(cfg)
    assert dec.update([CAT], 0, dt.datetime(2026, 12, 25, 12)).action is Action.OUTSIDE_HOURS
    assert dec.update([CAT], 1, dt.datetime(2026, 12, 25, 23)).action is Action.SPRAY
    assert SprayDecider(cfg).update([CAT], 0, dt.datetime(2026, 12, 25, 3)).action is Action.SPRAY


def test_history_resets_after_spray():
    dec = SprayDecider(DecisionConfig(cooldown_sec=0, required_hits=3))
    feed(dec, [[CAT]] * 3)
    dec.record_spray(1.0)
    r = dec.update([CAT], 1.5, NOON)
    assert r.action is Action.WATCHING and r.hits == 1
