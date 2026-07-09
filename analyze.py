import datetime

import psycopg
from entsoe.mappings import Area


def inconsecutive(cur: psycopg.Cursor, area: Area, n: int, date: datetime.date):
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


def consecutive(cur: psycopg.Cursor, area: Area, n: int, date: datetime.date):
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


def compare(cur: psycopg.Cursor, area: Area, date: datetime.date):
    return cur.execute(
        """
        SELECT avg1d.price / avg7d.price
        FROM (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(date)s::date + INTERVAL '1 day' > ts AND ts >= %(date)s::date) avg1d,
            (SELECT AVG(price) as price FROM prices WHERE area = %(area)s AND %(date)s::date > ts AND ts >= %(date)s::date - INTERVAL '7 days') avg7d
        """,
        dict(area=area.name, date=date.isoformat()),
    ).fetchone()
