##مسؤول عن الجدولة الزمنية (بواسطة job-queue و tzdata) لتشغيل الإيجنت أوتوماتيكياً في مواعيد محددة
##عامل import random مع ZoneInfo و next_sunday و candidate_weeks — ده بيكشف إن الجدولة فيها عنصر عشوائية محسوب (Jitter) عشان مواعيد النشر على لينكدإن تبان بشرية، وفيه دالة format_slot_ar لعرض الموعد بالعربي في تيليجرام.


"""Rotating weekly schedule.

Post 0 goes out on Sunday, post 1 on Monday, post 2 on Tuesday ... post 6 on
Saturday, then back to Sunday. The time of day is also picked at random inside
a window (seeded by the post number, so it is stable across restarts) so posts
never go out at exactly the same time.

Two rotation modes:
- "weekly" (default): exactly one post per calendar week (Sunday-Saturday).
  Once every 7 weeks this means a Saturday post followed by a Sunday post.
- "8days": a post every 8 days, which gives the same Sun, Mon, Tue... rotation
  with even spacing, but one calendar week in every 8 has no post.
"""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

WEEKDAY_NAMES_AR = {
    0: "الاتنين",
    1: "التلات",
    2: "الأربعاء",
    3: "الخميس",
    4: "الجمعة",
    5: "السبت",
    6: "الأحد",
}

MONTH_NAMES_AR = {
    1: "يناير", 2: "فبراير", 3: "مارس", 4: "أبريل", 5: "مايو", 6: "يونيو",
    7: "يوليو", 8: "أغسطس", 9: "سبتمبر", 10: "أكتوبر", 11: "نوفمبر", 12: "ديسمبر",
}


def next_sunday(today: date) -> date:
    """Today if it is Sunday, otherwise the coming Sunday."""
    return today + timedelta(days=(6 - today.weekday()) % 7)


ROTATIONS = ("weekly", "8days")


def period_days(rotation: str) -> int:
    return 8 if rotation == "8days" else 7


def post_day(anchor_sunday: date, week: int, rotation: str = "weekly") -> date:
    """Calendar day of post number `week`."""
    if rotation == "8days":
        return anchor_sunday + timedelta(days=8 * week)
    return anchor_sunday + timedelta(days=7 * week + (week % 7))


def post_time(anchor_sunday: date, week: int, start: time, end: time) -> time:
    start_min = start.hour * 60 + start.minute
    end_min = end.hour * 60 + end.minute
    rng = random.Random(f"{anchor_sunday.isoformat()}#{week}")
    minute_of_day = rng.randint(start_min, end_min)
    return time(minute_of_day // 60, minute_of_day % 60)


def post_slot(
    anchor_sunday: date, week: int, tz: ZoneInfo, start: time, end: time, rotation: str = "weekly"
) -> datetime:
    day = post_day(anchor_sunday, week, rotation)
    return datetime.combine(day, post_time(anchor_sunday, week, start, end), tzinfo=tz)


def current_index(anchor_sunday: date, now: datetime, rotation: str = "weekly") -> int:
    return (now.date() - anchor_sunday).days // period_days(rotation)


def candidate_weeks(anchor_sunday: date, now: datetime, rotation: str = "weekly") -> list[int]:
    """Post numbers whose slot could be close to `now` (previous, current and next)."""
    current = current_index(anchor_sunday, now, rotation)
    return [w for w in (current - 1, current, current + 1) if w >= 0]


def format_slot_ar(slot: datetime) -> str:
    """e.g. 'الأحد 8 نوفمبر الساعة 10:47'."""
    return (
        f"{WEEKDAY_NAMES_AR[slot.weekday()]} {slot.day} {MONTH_NAMES_AR[slot.month]} "
        f"الساعة {slot.strftime('%H:%M')}"
    )
