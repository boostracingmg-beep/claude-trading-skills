"""Market hours and the last fully closed daily bar for each asset class.

The strategy runs on daily bars. A bar is only used once it is closed, so a
continuous cycle never decides on a half-formed candle:
  * US stocks: NYSE 09:30-16:00 New York time, Mon-Fri (exchange holidays are
    not modelled: on a holiday the app simply finds no new bar).
  * Crypto: 24/7; Yahoo's daily crypto bar is the UTC day.
  * Forex: Sunday 22:00 UTC to Friday 22:00 UTC; the daily bar is treated as
    closed at 23:00 UTC (after the New York 17:00 roll-over).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from autotrader.assets import B3, CRYPTO, FOREX, STOCK

NY = ZoneInfo("America/New_York")
SP = ZoneInfo("America/Sao_Paulo")


def _utc(now: datetime | None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)


def _prev_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def is_open(kind: str, now: datetime | None = None) -> bool:
    u = _utc(now)
    if kind == CRYPTO:
        return True
    if kind == FOREX:
        wd, h = u.weekday(), u.hour
        if wd == 5:
            return False
        if wd == 4:
            return h < 22
        if wd == 6:
            return h >= 22
        return True
    if kind == B3:
        sp = u.astimezone(SP)
        return sp.weekday() < 5 and time(10, 0) <= sp.time() < time(17, 0)
    ny = u.astimezone(NY)
    return ny.weekday() < 5 and time(9, 30) <= ny.time() < time(16, 0)


def last_closed_bar(kind: str, now: datetime | None = None) -> date:
    """Date of the most recent daily bar that is complete."""
    u = _utc(now)
    if kind == CRYPTO:
        return u.date() - timedelta(days=1)
    if kind == FOREX:
        d = u.date() if u.hour >= 23 else u.date() - timedelta(days=1)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        return d
    if kind == B3:  # B3 cash market closes ~17:00-18:00 Sao Paulo time
        sp = u.astimezone(SP)
        if sp.weekday() < 5 and sp.time() >= time(18, 0):
            return sp.date()
        return (
            _prev_weekday(sp.date())
            if sp.weekday() < 5
            else _prev_weekday(sp.date() + timedelta(days=1))
        )
    ny = u.astimezone(NY)
    if ny.weekday() < 5 and ny.time() >= time(16, 0):
        return ny.date()
    return (
        _prev_weekday(ny.date())
        if ny.weekday() < 5
        else _prev_weekday(ny.date() + timedelta(days=1))
    )


def open_markets(kinds, now: datetime | None = None) -> list[str]:
    return [k for k in (STOCK, CRYPTO, FOREX, B3) if k in set(kinds) and is_open(k, now)]
