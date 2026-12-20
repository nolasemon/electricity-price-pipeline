import datetime as dt
import decimal
import logging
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


def get_date_slot_count(area: Area, date: dt.date, n: int = 1) -> int:
    return int(
        (
            local_midnight(date + dt.timedelta(days=1), area).timestamp()
            - local_midnight(date - dt.timedelta(days=n - 1), area).timestamp()
        )
        // SLOT_DURATION
    )


def query_area_date(
    cur: psycopg.Cursor,
    area: Area,
    date: dt.date,
    n: int = 1,
    tz: ZoneInfo | None = None,
) -> list[tuple[dt.datetime, str, decimal.Decimal]]:
    return cur.execute(
        """
        SELECT ts, area, price
        FROM prices
        WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s
    """,
        dict(
            area=area.name,
            start=local_midnight(date - dt.timedelta(days=n - 1)),
            end=local_midnight(date + dt.timedelta(days=1)),
        ),
    ).fetchall()


def is_query_empty(cur: psycopg.Cursor, area: Area, date: dt.date):
    rows = query_area_date(cur, area, date)
    return len(rows) == 0


def is_query_complete(rows, date: dt.date, n=1):
    slots = get_date_slot_count(BIDDING_AREA, date, n)
    return len(rows) >= slots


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
    rows = query_area_date(cur, area, date)
    if not is_query_complete(rows, date):
        if not may_be_published(date):
            raise ValueError(
                f"Data for date {date} in area {area.meaning} are not meant to be published yet"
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
    cur: psycopg.Cursor, area: Area, n: int, date: dt.date
) -> list[tuple[dt.datetime, str, decimal.Decimal, int]]:
    query_area_date_exceptions(cur, area, date)
    if n <= 0:
        raise ValueError(f"n must be positive, got {n}")
    rows = query_area_date(cur, area, date)
    if n > len(rows):
        raise ValueError(f"n must fit in one day ({len(rows)}), got {n}")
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


def avg_over_days(cur: psycopg.Cursor, area: Area, date: dt.date, n: int):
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
    query_area_date_exceptions(cur, area, date)
    if n <= 0:
        raise ValueError(f"n must be positive, got {n}")
    rows = query_area_date(cur, area, date)
    if n > len(rows):
        raise ValueError(f"n must fit in one day ({len(rows)}), got {n}")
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
        dict(
            n=n,
            area=area.name,
            start=local_midnight(date),
            end=local_midnight(date + dt.timedelta(days=1)),
        ),
    ).fetchone()
    if result is None:
        raise AnalyzeError("Faulty query")
    ts, window_sum, rn = result
    return ts, float(window_sum), rn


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
    return pd.DataFrame(
        data=query_area_date(cur, area, date, 1, tz),
        columns=np.array(["ts", "area", "price"]),
    )


def get_threshold(cur: psycopg.Cursor, date: dt.date, area: Area | None = None):
    if area is not None:
        result = cur.execute(
            """
            WITH cte AS (
                SELECT percentile_cont(0.6) WITHIN GROUP (ORDER BY price) as price
                FROM prices
                WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s
                GROUP BY EXTRACT(HOUR FROM ts)
            )
            SELECT avg(price)
            FROM cte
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
