import datetime as dt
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


def get_date_slot_count(area: Area, date: dt.date):
    return (
        local_midnight(date + dt.timedelta(days=1), area).timestamp()
        - local_midnight(date, area).timestamp()
    ) // SLOT_DURATION


def query_area_date(
    cur: psycopg.Cursor, area: Area, date: dt.date, tz: ZoneInfo | None = None
):
    return cur.execute(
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


def is_query_empty(cur: psycopg.Cursor, area: Area, date: dt.date):
    rows = query_area_date(cur, area, date)
    return len(rows) == 0


def is_query_full(cur: psycopg.Cursor, area: Area, date: dt.date):
    rows = query_area_date(cur, area, date, BIDDING_TZ)
    slots = get_date_slot_count(BIDDING_AREA, date)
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
    if not is_query_full(cur, area, date):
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


def inconsecutive(cur: psycopg.Cursor, area: Area, n: int, date: dt.date):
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


def inconsecutive_comparison(cur: psycopg.Cursor, area: Area, n: int, date: dt.date):
    query_area_date_exceptions(cur, area, date)
    entries = inconsecutive(cur, area, n, date)
    df = pd.DataFrame(entries, columns=["ts", "area", "price", "row_number()"])
    avg_1d = cur.execute(
        """
        SELECT AVG(price) as price
        FROM prices
        WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s
        """,
        dict(
            area=area.name,
            start=local_midnight(date),
            end=local_midnight(date + dt.timedelta(days=1)),
        ),
    ).fetchone()
    if avg_1d is None or len(avg_1d) < 1:
        raise AnalyzeError("Faulty query")
    slots = df["ts"].tolist()
    avg_price = df["price"].mean()
    day_avg_over_avg = float(avg_1d[0]) / max(0.0001, avg_price)
    return slots, avg_price, day_avg_over_avg


def consecutive(cur: psycopg.Cursor, area: Area, n: int, date: dt.date):
    query_area_date_exceptions(cur, area, date)
    if n <= 0:
        raise ValueError(f"n must be positive, got {n}")
    rows = query_area_date(cur, area, date)
    if n > len(rows):
        raise ValueError(f"n must fit in one day ({len(rows)}), got {n}")
    return cur.execute(
        """
        WITH cte AS (
            SELECT ts, area, price, SUM(price) OVER (
                ORDER BY ts
                ROWS BETWEEN %(n)s - 1 PRECEDING AND CURRENT ROW
            ) AS window_sum, row_number() OVER (ORDER BY ts) as rn
            FROM prices
            WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s
        )
        SELECT ts, area, price, window_sum, rn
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


def consecutive_comparison(cur: psycopg.Cursor, area: Area, n: int, date: dt.date):
    query_area_date_exceptions(cur, area, date)
    result = consecutive(cur, area, n, date)
    win_end, *_ = result
    factor = cur.execute(
        """
        SELECT avg1d.price / CASE WHEN cheapest.price > 0 THEN cheapest.price ELSE 0.001 END, avg1d.price, cheapest.price
        FROM (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s) avg1d,
            (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(win_start)s <= ts AND ts < %(win_end)s) cheapest
        """,
        dict(
            area=area.name,
            start=local_midnight(date),
            end=local_midnight(date + dt.timedelta(days=1)),
            win_start=win_end - dt.timedelta(minutes=(n - 1) * 15),
            win_end=win_end + dt.timedelta(minutes=15),
        ),
    ).fetchone()
    if factor is None or len(factor) < 1:
        raise AnalyzeError("Faulty query")
    return win_end, factor[0], factor[2]


def compare(cur: psycopg.Cursor, area: Area, date: dt.date):
    query_area_date_exceptions(cur, area, date)
    result = cur.execute(
        """
        SELECT avg1d.price / CASE WHEN avg7d.price > 0 THEN avg7d.price ELSE 0.001 END
        FROM (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(start)s <= ts AND ts < %(end)s) avg1d,
            (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(d7_start)s <= ts AND ts < %(d7_end)s) avg7d
        """,
        dict(
            area=area.name,
            start=local_midnight(date),
            end=local_midnight(date + dt.timedelta(days=1)),
            d7_start=local_midnight(date) - dt.timedelta(days=7),
            d7_end=local_midnight(date),
        ),
    ).fetchone()
    if result is None or len(result) < 1:
        raise AnalyzeError("Faulty query")
    return result[0]


def get_data(
    cur: psycopg.Cursor, area: Area, date: dt.date, tz: ZoneInfo | None = None
):
    return pd.DataFrame(
        data=query_area_date(cur, area, date, tz),
        columns=np.array(["ts", "area", "price"]),
    )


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
