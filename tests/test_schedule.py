from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from linkedin_agent.schedule import candidate_weeks, format_slot_ar, next_sunday, post_day, post_slot

TZ = ZoneInfo("Africa/Cairo")
ANCHOR = date(2026, 11, 8)  # a Sunday


def test_next_sunday():
    assert next_sunday(date(2026, 11, 2)) == ANCHOR  # Monday -> next Sunday
    assert next_sunday(ANCHOR) == ANCHOR


def test_weekday_rotates_sunday_monday_tuesday():
    names = [post_day(ANCHOR, w).strftime("%A") for w in range(9)]
    assert names == [
        "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday",
        "Friday", "Saturday", "Sunday", "Monday",
    ]


def test_each_post_is_inside_its_own_week():
    for w in range(30):
        day = post_day(ANCHOR, w)
        assert 0 <= (day - ANCHOR).days - 7 * w <= 6


def test_time_is_in_window_stable_and_varies():
    times = set()
    for w in range(20):
        slot = post_slot(ANCHOR, w, TZ, time(10, 0), time(14, 0))
        assert time(10, 0) <= slot.time() <= time(14, 0)
        assert slot == post_slot(ANCHOR, w, TZ, time(10, 0), time(14, 0))
        times.add(slot.time())
    assert len(times) > 10


def test_candidate_weeks():
    assert candidate_weeks(ANCHOR, datetime(2026, 11, 7, 12, tzinfo=TZ)) == [0]
    assert candidate_weeks(ANCHOR, datetime(2026, 11, 16, 12, tzinfo=TZ)) == [0, 1, 2]


def test_format_slot_ar():
    slot = datetime(2026, 11, 8, 10, 47, tzinfo=TZ)
    assert format_slot_ar(slot) == "الأحد 8 نوفمبر الساعة 10:47"


def test_8days_rotation_is_evenly_spaced():
    days = [post_day(ANCHOR, w, "8days") for w in range(9)]
    assert [d.strftime("%a") for d in days] == ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Mon"]
    assert all((b - a).days == 8 for a, b in zip(days, days[1:]))
    assert candidate_weeks(ANCHOR, datetime(2026, 11, 17, 12, tzinfo=TZ), "8days") == [0, 1, 2]
