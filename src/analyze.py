import datetime as dt
import decimal
import logging
from math import ceil
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import psycopg
from entsoe.mappings import Area

from src.common import BIDDING_AREA, BIDDING_TZ, DataNotPublished, local_midnight

SLOT_DURATION = 15 * 60

logger = logging.getLogger(__name__)


class IngestError(Exception):
    # TODO: check if request for data was sent, but data wasn't sent back
    pass


class AnalyzeError(Exception):
    pass


def get_slot_count(start: dt.datetime, end: dt.datetime) -> int:
    """Get number of slots that start in the range [start, end),
    same as `start <= ts AND ts < end` in SQL"""
    return ceil(end.timestamp() / SLOT_DURATION) - ceil(
        start.timestamp() / SLOT_DURATION
    )


def get_date_slot_count(area: Area, date: dt.date, n: int = 1) -> int:
    return get_slot_count(
        local_midnight(date - dt.timedelta(days=n - 1), area),
        local_midnight(date + dt.timedelta(days=1), area),
    )


def entries_count(
    cur: psycopg.Cursor,
    area: Area,
    start: dt.datetime,
    end: dt.datetime,
) -> int:
    result = cur.execute(
        """
        SELECT COUNT(*)
        FROM prices
        WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s
    """,
        dict(area=area.name, start=start, end=end),
    ).fetchone()
    if result is None or len(result) != 1:
        raise AnalyzeError("Faulty query")
    return int(result[0])


def entries_count_over_days(
    cur: psycopg.Cursor,
    area: Area,
    date: dt.date,
    n: int = 1,
    tz: ZoneInfo | None = None,
) -> int:
    return entries_count(
        cur,
        area,
        local_midnight(date - dt.timedelta(days=n - 1)),
        local_midnight(date + dt.timedelta(days=1)),
    )


def is_query_empty(cur: psycopg.Cursor, area: Area, date: dt.date):
    return entries_count_over_days(cur, area, date) == 0


def is_query_complete(cur: psycopg.Cursor, area: Area, date: dt.date, n=1):
    rows = entries_count_over_days(cur, area, date, n)
    slots = get_date_slot_count(BIDDING_AREA, date, n)
    return rows >= slots


def may_be_published(date: dt.date, now: dt.datetime | None = None):
    if now is None:
        local_now = dt.datetime.now(BIDDING_TZ)
    else:
        local_now = now.astimezone(BIDDING_TZ)
    return local_now >= dt.datetime.combine(
        date - dt.timedelta(days=1),
        dt.time(12, 55),
        BIDDING_TZ,
    )


def should_be_published(date: dt.date, now: dt.datetime | None = None):
    # returns whether data for given date should be already published
    # TODO: check if request for data was sent, but data wasn't sent back
    if now is None:
        local_now = dt.datetime.now(BIDDING_TZ)
    else:
        local_now = now.astimezone(BIDDING_TZ)
    return local_now >= dt.datetime.combine(
        date - dt.timedelta(days=1),
        dt.time(14, 20),
        BIDDING_TZ,
    )


def query_area_date_exceptions(cur: psycopg.Cursor, area: Area, date: dt.date):
    rows_count = entries_count_over_days(cur, area, date)
    slots_count = get_date_slot_count(area, date)
    if rows_count < slots_count:
        if not may_be_published(date):
            raise ValueError(
                f"Data for date {date} in area {area.meaning} is not published yet"
            )
        if not should_be_published(date):
            raise DataNotPublished(
                f"Data for date {date} in area {area.meaning} might not be published yet"
            )
        # TODO: check if request for data was sent, but data wasn't sent back
        raise IngestError(
            f"Data for date {date} in area {area.meaning} is not in the database"  # not fully
        )


def cheapest_inconsecutive_slots(
    cur: psycopg.Cursor,
    area: Area,
    n: int,
    date: dt.date,
) -> list[tuple[dt.datetime, str, decimal.Decimal, int]]:
    query_area_date_exceptions(cur, area, date)
    if n <= 0:
        raise ValueError(f"n must be positive, got {n}")
    rows_count = entries_count_over_days(cur, area, date)
    if n > rows_count:
        raise ValueError(f"n must fit in one day ({rows_count}), got {n}")
    return cur.execute(
        """
        WITH cte AS (
            SELECT ts, area, price, row_number() OVER (ORDER BY price ASC) AS rn
            FROM prices
            WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s
        )
        SELECT ts, area, price, rn
        FROM cte
        WHERE area = %(area)s AND rn <= %(n)s
        """,
        dict(
            n=n,
            area=area.name,
            start=local_midnight(date),
            end=local_midnight(date + dt.timedelta(days=1)),
        ),
    ).fetchall()


def cheapest_inconsecutive_avg(
    slots: list[tuple[dt.datetime, str, decimal.Decimal, int]],
) -> float:
    df = pd.DataFrame(slots, columns=["ts", "area", "price", "row_number()"])
    return df["price"].mean()


def avg_over_days(cur: psycopg.Cursor, area: Area, date: dt.date, n: int = 1):
    """Returns average price in given area over n days ending on date"""
    scope = dict(
        area=area.name,
        n=n,
        start=local_midnight(date - dt.timedelta(days=n - 1)),
        end=local_midnight(date + dt.timedelta(days=1)),
    )
    avg_1d = cur.execute(
        """
        SELECT AVG(price) as price
        FROM prices
        WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s
        """,
        scope,
    ).fetchone()
    if avg_1d is None:
        raise AnalyzeError("Faulty query")
    if avg_1d[0] is None:
        return 0
    return float(avg_1d[0])


def cheapest_consecutive_slots(
    cur: psycopg.Cursor, area: Area, n: int, date: dt.date
) -> tuple[dt.datetime, float, int]:
    """Returns last timestamp of window of n slots with lowest sum in given date"""
    return cheapest_consecutive_slots_timerange(
        cur,
        area,
        n,
        start=local_midnight(date),
        end=local_midnight(date + dt.timedelta(days=1)),
    )


def cheapest_consecutive_slots_timerange(
    cur: psycopg.Cursor,
    area: Area,
    n: int,
    start: dt.datetime,
    end: dt.datetime,
) -> tuple[dt.datetime, float, int]:
    rows_count = entries_count(cur, area, start, end)
    slots_count = get_slot_count(start, end)
    if rows_count < slots_count:
        # last market day the window needs, `end` itself is exclusive
        date = (end - dt.timedelta(seconds=1)).astimezone(BIDDING_TZ).date()
        prices = f"Prices for {date} (Brussels market day) in area {area.name}"
        expected = f"expected on {date - dt.timedelta(days=1)} between 12:55 and 14:20 Brussels time"
        if not may_be_published(date):
            raise ValueError(f"{prices} are not published yet, {expected}")
        if not should_be_published(date):
            raise DataNotPublished(f"{prices} may not be published yet, {expected}")
        raise IngestError(
            f"Some prices between {start} and {end} in area {area.name} are missing from the database"
        )
    if n <= 0:
        raise ValueError(f"n must be positive, got {n}")
    if n > rows_count:
        raise ValueError(f"n must fit in one day ({rows_count}), got {n}")
    result = cur.execute(
        """
        WITH cte AS (
            SELECT ts, area, price, SUM(price) OVER (
                ORDER BY ts
                ROWS BETWEEN %(n)s - 1 PRECEDING AND CURRENT ROW
            ) AS window_sum, row_number() OVER (ORDER BY ts) as rn
            FROM prices
            WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s
        )
        SELECT ts, window_sum, rn
        FROM cte
        WHERE rn >= %(n)s
        ORDER BY window_sum
        LIMIT 1
        """,
        dict(n=n, area=area.name, start=start, end=end),
    ).fetchone()
    if result is None:
        raise AnalyzeError("Faulty query")
    ts, window_sum, rn = result
    return ts, float(window_sum), rn


def cheapest_consecutive_mcp(
    cur: psycopg.Cursor,
    area: Area,
    minutes: int,
    start: dt.datetime,
    end: dt.datetime,
) -> tuple[dt.datetime, dt.datetime, float]:
    """Finds cheapest consecutive `minutes` in restricted window from `start` to `end` in areas timezone"""
    if minutes <= 0:
        raise ValueError(f"minutes must be positive, got {minutes}")
    if start >= end:
        raise ValueError(f"start ({start}) must be before end ({end})")
    ceil_slots = ceil(minutes * 60 / SLOT_DURATION)
    window_end = end
    end -= dt.timedelta(minutes=14, seconds=59)
    if ceil_slots > get_slot_count(start, end):
        raise ValueError(
            f"{minutes} minutes don't fit between {start} and {window_end}, counting only whole 15-minute slots"
        )
    slots_end, window_sum, _rn = cheapest_consecutive_slots_timerange(
        cur, area, ceil_slots, start, end
    )
    res_end = slots_end.astimezone(ZoneInfo(area.tz)) + dt.timedelta(minutes=15)
    res_start = res_end - dt.timedelta(minutes=ceil_slots * 15)
    return res_start, res_end, window_sum / ceil_slots


def cheapest_consecutive_avg(
    cur: psycopg.Cursor, area: Area, n: int, win_end: dt.datetime
):
    result = cur.execute(
        """
        SELECT AVG(price) as price
        FROM prices
        WHERE area = %(area)s AND %(win_start)s <= ts AND ts < %(win_end)s
        """,
        dict(
            area=area.name,
            win_start=win_end - dt.timedelta(minutes=(n - 1) * 15),
            win_end=win_end + dt.timedelta(minutes=15),
        ),
    ).fetchone()
    if result is None:
        raise AnalyzeError("Faulty query")
    return float(result[0])


def get_date_data(
    cur: psycopg.Cursor, area: Area, date: dt.date, tz: ZoneInfo | None = None
):
    entries = cur.execute(
        """
        SELECT ts, area, price
        FROM prices
        WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s
    """,
        dict(
            area=area.name,
            start=local_midnight(date),
            end=local_midnight(date + dt.timedelta(days=1)),
        ),
    ).fetchall()
    return pd.DataFrame(
        data=entries,
        columns=np.array(["ts", "area", "price"]),
    )


def get_threshold(cur: psycopg.Cursor, date: dt.date, area: Area | None = None):
    if area is not None:
        result = cur.execute(
            """
            SELECT percentile_cont(0.9) WITHIN GROUP (ORDER BY price)
            FROM prices
            WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s
            """,
            dict(
                area=area.name,
                start=local_midnight(date) - dt.timedelta(days=30),
                end=local_midnight(date),
            ),
        ).fetchone()
    else:
        result = cur.execute(
            """
            SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY price)
            FROM prices
            WHERE %(start)s <= ts AND ts < %(end)s
            """,
            dict(
                start=local_midnight(date) - dt.timedelta(days=30),
                end=local_midnight(date),
            ),
        ).fetchone()
    if result is None:
        raise AnalyzeError("Faulty query")
    if result[0] is None:
        return None
    logger.debug("%s, %s", area.meaning if area is not None else "Global", result)
    return round(float(result[0]), 2)


def get_over_threshold(
    cur: psycopg.Cursor, area: Area, date: dt.date, threshold: float
):
    query_area_date_exceptions(cur, area, date)
    return cur.execute(
        """
        SELECT ts, area, price
        FROM prices
        WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s AND price > %(th)s
        """,
        dict(
            area=area.name,
            start=local_midnight(date),
            end=local_midnight(date + dt.timedelta(days=1)),
            th=threshold,
        ),
    ).fetchall()
