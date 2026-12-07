import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd
import psycopg
from entsoe.mappings import Area

from src.common import DataNotPublished, local_midnight

SLOT_DURATION = 15 * 60


class IngestError(Exception):
    # TODO: check if request for data was sent, but data wasn't sent back
    pass


class AnalyzeError(Exception):
    pass


def get_slot_count(area: Area, date: dt.date):
    return (
        local_midnight(date + dt.timedelta(days=1), area).timestamp() - local_midnight(date, area).timestamp()
    ) // SLOT_DURATION


def query_area_date(cur: psycopg.Cursor, area: Area, date: dt.date):
    return cur.execute(
        """
        SELECT ts, area, price
        FROM prices
        WHERE area = %(area)s AND %(date)s::date + INTERVAL '1 day' > ts AND ts >= %(date)s::date
    """,
        dict(area=area.name, date=date.isoformat()),
    ).fetchall()


def is_query_empty(cur: psycopg.Cursor, area: Area, date: dt.date):
    rows = query_area_date(cur, area, date)
    return len(rows) == 0


def may_be_published(area: Area, on: dt.date, now: dt.datetime):
    local_now = now.astimezone(ZoneInfo(area.tz))
    return (on <= local_now.date()) or (
        on <= local_now.date() + dt.timedelta(days=1) and local_now.hour >= 20 and local_now.minute >= 15
    )


def should_be_published(area: Area, on: dt.date, now: dt.datetime):
    # returns whether data should be published already on `on` date
    # TODO: check if request for data was sent, but data wasn't sent back
    local_now = now.astimezone(ZoneInfo(area.tz))
    return (on <= local_now.date()) or (
        on <= local_now.date() + dt.timedelta(days=1) and local_now.hour >= 20 and local_now.minute >= 15
    )


def query_area_date_exceptions(cur: psycopg.Cursor, area: Area, date: dt.date):
    if is_query_empty(cur, area, date):
        if not may_be_published(area, date, dt.datetime.now()):
            raise ValueError(f"Data for date {date} in area {area.name} are not meant to be published yet")
        if not should_be_published(area, date, dt.datetime.now()):
            raise DataNotPublished(f"Data for date {date} in area {area.name} might not be published yet")
        # TODO: check if request for data was sent, but data wasn't sent back
        raise IngestError(f"Data for date {date} in area {area.name} is not in the database")


def inconsecutive(cur: psycopg.Cursor, area: Area, n: int, date: dt.date):
    cur.execute(f"SET TimeZone = '{area.tz}';")
    if n <= 0:
        raise ValueError(f"n must be positive, got {n}")
    if n > (c := get_slot_count(area, date)):
        raise ValueError(f"n must fit in one day ({c}), got {n}")
    query_area_date_exceptions(cur, area, date)
    return cur.execute(
        """
        WITH cte AS (
            SELECT *, row_number() OVER (ORDER BY price ASC) AS rn
            FROM prices
            WHERE area = %(area)s AND (%(date)s::date + INTERVAL '1 day') > ts AND ts >= %(date)s::date)
        SELECT *
        FROM cte
        WHERE area = %(area)s AND rn <= %(n)s
        """,
        dict(area=area._name_, n=n, date=date.isoformat()),
    ).fetchall()


def consecutive(cur: psycopg.Cursor, area: Area, n: int, date: dt.date):
    if n <= 0:
        raise ValueError(f"n must be positive, got {n}")
    cur.execute(f"SET TimeZone = '{area.tz}';")
    if n > (c := get_slot_count(area, date)):
        raise ValueError(f"n must be fit in one day ({c}), got {n}")
    query_area_date_exceptions(cur, area, date)
    return cur.execute(
        """
        WITH cte AS (
            SELECT *, SUM(price) OVER (
                ORDER BY ts
                ROWS BETWEEN %(n)s - 1 PRECEDING AND CURRENT ROW
            ) AS window_sum, row_number() OVER (ORDER BY ts) as rn
            FROM prices
            WHERE area = %(area)s AND (%(date)s::date + INTERVAL '1 day') > ts AND ts >= %(date)s::date)
        SELECT *
        FROM cte
        WHERE rn >= %(n)s
        ORDER BY window_sum
        LIMIT 1
        """,
        dict(area=area._name_, n=n, date=date.isoformat()),
    ).fetchone()


def consecutive_comparison(cur: psycopg.Cursor, area: Area, n: int, date: dt.date):
    cur.execute(f"SET TimeZone = '{area.tz}';")
    query_area_date_exceptions(cur, area, date)
    result = consecutive(cur, area, n, date)
    end, *_ = result
    factor = cur.execute(
        """
        SELECT avg1d.price / cheapest.price, avg1d.price, cheapest.price
        FROM (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(date)s::date + INTERVAL '1 day' > ts AND ts >= %(date)s::date) avg1d,
            (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(end)s + INTERVAL '15 minutes' >= ts AND ts > %(end)s - INTERVAL '%(minutes)s minutes') cheapest
        """,
        dict(area=(area), date=date.isoformat(), end=end, minutes=n * 15),
    ).fetchone()
    if factor is None or len(factor) < 1:
        raise AnalyzeError("Faulty query")
    return end, factor[0]


def compare(cur: psycopg.Cursor, area: Area, date: dt.date):
    cur.execute(f"SET TimeZone = '{area.tz}';")
    query_area_date_exceptions(cur, area, date)
    result = cur.execute(
        """
        SELECT avg1d.price / avg7d.price
        FROM (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(date)s::date + INTERVAL '1 day' > ts AND ts >= %(date)s::date) avg1d,
            (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(date)s::date > ts AND ts >= %(date)s::date - INTERVAL '7 days') avg7d
        """,
        dict(area=area.name, date=date.isoformat()),
    ).fetchone()
    if result is None or len(result) < 1:
        raise AnalyzeError("Faulty query")
    return result[0]


def get_data(cur: psycopg.Cursor, area: Area, date: dt.date):
    cur.execute(f"SET TimeZone = '{area.tz}';")
    return pd.DataFrame(
        data=query_area_date(cur, area, date),
        columns=["ts", "area", "price"],
    )


def get_over_threshold(cur: psycopg.Cursor, area: Area, date: dt.date, threshold: float):
    cur.execute(f"SET TimeZone = '{area.tz}';")
    query_area_date_exceptions(cur, area, date)
    return cur.execute(
        """
        SELECT ts, area, price
        FROM prices
        WHERE area = %(area)s AND %(date)s::date + INTERVAL '1 day' > ts AND ts >= %(date)s::date AND price > %(th)s
        """,
        dict(area=area.name, date=date.isoformat(), th=threshold),
    ).fetchall()
