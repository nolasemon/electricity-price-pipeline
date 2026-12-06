import datetime as dt

import pandas as pd
import psycopg
from entsoe.mappings import Area

from src.common import local_midnight

SLOT_DURATION = 15 * 60


def get_slot_count(area: Area, date: dt.date):
    return (
        local_midnight(date + dt.timedelta(days=1), area).timestamp() - local_midnight(date, area).timestamp()
    ) // SLOT_DURATION


def inconsecutive(cur: psycopg.Cursor, area: Area, n: int, date: dt.date):
    if n <= 0:
        raise ValueError(f"n must be positive, got {n}")
    cur.execute(f"SET TimeZone = '{area.tz}';")
    if n > (c := get_slot_count(area, date)):
        raise ValueError(f"n must fit in one day ({c}), got {n}")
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
    result = consecutive(cur, area, n, date)
    if result is None:
        raise Exception(f"No data was found for date {date}")
    end, *_ = result
    cur.execute(f"SET TimeZone = '{area.tz}';")
    factor = cur.execute(
        """
        SELECT avg1d.price / cheapest.price, avg1d.price, cheapest.price
        FROM (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(date)s::date + INTERVAL '1 day' > ts AND ts >= %(date)s::date) avg1d,
            (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(end)s + INTERVAL '15 minutes' >= ts AND ts > %(end)s - INTERVAL '%(minutes)s minutes') cheapest
        """,
        dict(area=(area), date=date.isoformat(), end=end, minutes=n * 15),
    ).fetchone()
    if factor is None or len(factor) < 1:
        raise Exception(f"No data was found for date {date}")
    return end, factor[0]


def compare(cur: psycopg.Cursor, area: Area, date: dt.date):
    cur.execute(f"SET TimeZone = '{area.tz}';")
    result = cur.execute(
        """
        SELECT avg1d.price / avg7d.price
        FROM (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(date)s::date + INTERVAL '1 day' > ts AND ts >= %(date)s::date) avg1d,
            (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(date)s::date > ts AND ts >= %(date)s::date - INTERVAL '7 days') avg7d
        """,
        dict(area=area.name, date=date.isoformat()),
    ).fetchone()
    if result is None or len(result) < 1:
        raise Exception(f"No data was found for date {date}")
    return result[0]


def get_data(cur: psycopg.Cursor, area: Area, date: dt.date):
    cur.execute(f"SET TimeZone = '{area.tz}';")
    return pd.DataFrame(
        data=cur.execute(
            """
            SELECT ts, area, price
            FROM prices
            WHERE area = %(area)s AND %(date)s::date + INTERVAL '1 day' > ts AND ts >= %(date)s::date
        """,
            dict(area=area.name, date=date.isoformat()),
        ).fetchall(),
        columns=["ts", "area", "price"],
    )


def get_over_threshold(cur: psycopg.Cursor, area: Area, date: dt.date, threshold: float):
    cur.execute(f"SET TimeZone = '{area.tz}';")
    return cur.execute(
        """
        SELECT ts, area, price
        FROM prices
        WHERE area = %(area)s AND %(date)s::date + INTERVAL '1 day' > ts AND ts >= %(date)s::date AND price > %(th)s
        """,
        dict(area=area.name, date=date.isoformat(), th=threshold),
    ).fetchall()
