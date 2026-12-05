import datetime
import os

import numpy as np
import pandas as pd
import psycopg
import pytest
from dotenv import load_dotenv
from entsoe.mappings import Area

from analyze import compare, consecutive, inconsecutive
from common import create_tables

prices_simulated: dict[str, pd.Series] = {}


@pytest.fixture(scope="module")
def conn():
    load_dotenv()
    conninfo = f"dbname=postgres user={os.environ['POSTGRES_USER']} password={os.environ['POSTGRES_PASSWORD']} host=localhost port=5432"
    with psycopg.connect(conninfo, autocommit=True) as pconn:
        with pconn.cursor() as pcur:
            pcur.execute("CREATE DATABASE test;")
            conninfo = f"dbname=test user={os.environ['POSTGRES_USER']} password={os.environ['POSTGRES_PASSWORD']} host=localhost port=5432"
            with psycopg.connect(conninfo) as conn:
                yield conn
            pcur.execute("DROP DATABASE test;")


@pytest.fixture
def clean_db(conn):
    create_tables(conn.cursor())
    yield conn
    conn.execute("TRUNCATE TABLE prices")
    conn.commit()


@pytest.fixture
def populated(conn):
    cur: psycopg.Cursor = conn.cursor()
    create_tables(cur)
    conn.commit()

    np.random.seed(1)
    index = pd.date_range(
        start=pd.to_datetime("2026-05-09"),
        end=pd.to_datetime("2026-07-09 23:59"),
        freq="15min",
        tz="UTC",
    )
    alpha = 2
    for area in (Area.SK, Area.SE, Area.SI):
        prices = (
            np.random.randint(1, 300) + np.random.randn(index.shape[0]).cumsum() * alpha
        )
        prices = np.where(prices < 0, -prices, prices)
        prices = np.where(prices > 300, 2 * 300 - prices, prices)
        prices = np.clip(prices, 0, 300)

        cur.executemany(
            """
            INSERT INTO prices (ts, area, price)
            VALUES (%s, %s, %s)
            ON CONFLICT (ts, area)
            DO UPDATE SET price = EXCLUDED.price
            WHERE EXCLUDED.price IS NOT NULL
                    """,
            [(ts.isoformat(), area.name, p) for ts, p in zip(index, prices)],
        )
        conn.commit()
        prices_simulated[area.name] = pd.Series(prices, index)
    yield conn
    conn.execute("TRUNCATE TABLE prices")
    conn.commit()


def test_populated(populated):
    data = pd.read_sql("SELECT * from prices", populated)
    assert data.shape[0] == sum(map(len, prices_simulated.values()))
    assert data["price"].min() > 0
    assert data["price"].max() <= 300
    assert len(data["area"].unique()) >= 3


def test_inconsecutive(populated):
    entries = inconsecutive(
        populated.cursor(), Area.SK, n=12, date=datetime.date(2026, 7, 9)
    )
    df = pd.DataFrame(entries, columns=["ts", "area", "price", "row_number()"])
    df["ts"] = pd.to_datetime(df["ts"])
    assert (df["area"] == Area.SK.name).all()
    assert df.shape[0] == 12


def test_consecutive(populated):
    ts, area, price, window_sum, rn = consecutive(
        populated.cursor(), Area.SK, n=12, date=datetime.date(2026, 7, 9)
    )
    try:
        ts = pd.to_datetime(ts)
    except ValueError:
        assert False, "ts is not in time format"
    assert area == Area.SK.name
    start = np.argwhere(prices_simulated[area].index == ts)[0]
    assert len(start) == 1
    start = start[0]
    assert np.isclose(
        float(window_sum), prices_simulated[area][start - 11 : start + 1].sum()
    )


def test_compare(populated):
    date = datetime.date(2026, 7, 9)
    factor = compare(populated.cursor(), Area.SK, date=date)

    series = prices_simulated[Area.SK.name]
    today_mask = series.index.date == date  # ty:ignore[unresolved-attribute]
    week_mask = (series.index.date < date) & (  # ty:ignore[unresolved-attribute]
        series.index.date >= date - datetime.timedelta(days=7)  # ty:ignore[unresolved-attribute]
    )

    expected = series[today_mask].mean() / series[week_mask].mean()
    assert np.isclose(float(factor), expected)
