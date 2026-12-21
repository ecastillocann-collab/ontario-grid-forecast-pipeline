from __future__ import annotations

from datetime import date, timedelta


def _easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm for Easter Sunday."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> date:
    """Return the n-th occurrence (1-indexed) of weekday (0=Mon..6=Sun) in month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def ontario_statutory_holidays(year: int) -> dict[date, str]:
    """Return Ontario's 9 statutory holidays for a given year."""
    easter = _easter_sunday(year)
    good_friday = easter - timedelta(days=2)

    # Victoria Day: Monday strictly preceding May 25
    may_24 = date(year, 5, 24)
    victoria_day = may_24 - timedelta(days=may_24.weekday())

    return {
        date(year, 1, 1): "New Year's Day",
        _nth_weekday_of_month(year, 2, 0, 3): "Family Day",
        good_friday: "Good Friday",
        victoria_day: "Victoria Day",
        date(year, 7, 1): "Canada Day",
        _nth_weekday_of_month(year, 9, 0, 1): "Labour Day",
        _nth_weekday_of_month(year, 10, 0, 2): "Thanksgiving Day",
        date(year, 12, 25): "Christmas Day",
        date(year, 12, 26): "Boxing Day",
    }


def is_ontario_holiday(d: date) -> bool:
    return d in ontario_statutory_holidays(d.year)
