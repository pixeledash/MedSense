from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from scheduling import next_call_time

IST = ZoneInfo("Asia/Kolkata")
W = {"start": "09:00", "end": "19:00"}


@pytest.mark.parametrize("now,want", [("08:00", "09:00"), ("12:00", "12:00"), ("19:00", "09:00+1d"), ("23:30", "09:00+1d")])
def test_next_call_time_in_ist(now, want):
    h, m = map(int, now.split(":"))
    got = next_call_time(datetime(2026, 12, 3, h, m, tzinfo=IST), W, "Asia/Kolkata")
    wh, rest = want.split("+")[0], want.partition("+")[2]
    day = 4 if rest else 3
    assert got == datetime(2026, 12, day, *map(int, wh.split(":")), tzinfo=IST)


def test_utc_input_uses_lab_timezone():
    # 02:30 UTC is 08:00 IST
    got = next_call_time(datetime(2026, 12, 3, 2, 30, tzinfo=timezone.utc), W, "Asia/Kolkata")
    assert got == datetime(2026, 12, 3, 9, 0, tzinfo=IST)
