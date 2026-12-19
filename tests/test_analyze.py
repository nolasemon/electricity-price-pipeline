import datetime as dt
import os

import numpy as np
import pandas as pd
import psycopg
import pytest
from dotenv import load_dotenv
from entsoe.mappings import Area

from src.analyze import compare, consecutive, inconsecutive
from src.common import create_tables, local_midnight

prices_simulated: dict[str, pd.Series] = {}
AREAS = (Area.DE_LU, Area.UK, Area.IT_CSUD, Area.SK, Area.SE, Area.SI)
MIN = 0
MAX = 300
START_DATE = pd.to_datetime("2026-01-01")
END_DATE = pd.to_datetime("2026-12-31 23:59")


@pytest.fixture(scope="module")
def conn():
    load_dotenv()
    conninfo = f"dbname=postgres user={os.environ['POSTGRES_USER']} password={os.environ['POSTGRES_PASSWORD']} host=localhost port=5432"
    with psycopg.connect(conninfo, autocommit=True) as pconn, pconn.cursor() as pcur:
        pcur.execute("DROP DATABASE IF EXISTS test;")
        pcur.execute("CREATE DATABASE test;")
        conninfo = f"dbname=test user={os.environ['POSTGRES_USER']} password={os.environ['POSTGRES_PASSWORD']} host=localhost port=5432"
        with psycopg.connect(conninfo) as conn:
            yield conn
        # pcur.execute("DROP DATABASE test;")


@pytest.fixture
def clean_db(conn):
    create_tables(conn.cursor())
    yield conn
    conn.execute("TRUNCATE TABLE prices")
    conn.commit()


@pytest.fixture(scope="module")
def populated(conn):
    cur: psycopg.Cursor = conn.cursor()
    create_tables(cur)
    conn.commit()

    np.random.seed(1)
    index = pd.date_range(
        start=START_DATE,
        end=END_DATE,
        freq="15min",
        tz="UTC",
    )
    alpha = 2
    for area in AREAS:
        prices = (
            np.random.randint(1, MAX) + np.random.randn(index.shape[0]).cumsum() * alpha
        )
        prices = np.where(prices < MIN, -prices, prices)
        prices = np.where(prices > MAX, 2 * MAX - prices, prices)
        prices = np.clip(prices, MIN, MAX)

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
    # conn.execute("TRUNCATE TABLE prices")
    conn.commit()


def test_populated(populated):
    data = pd.read_sql("SELECT * from prices", populated)
    assert data.shape[0] == sum(map(len, prices_simulated.values()))
    assert data["price"].min() >= MIN
    assert data["price"].max() <= MAX
    assert len(data["area"].unique()) == len(AREAS)


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("n", (12, 2, 45, 1, 96))
@pytest.mark.parametrize("date", (dt.date(2026, 7, 9),))
def test_inconsecutive(populated, area, n, date):
    entries = inconsecutive(populated.cursor(), area, n=n, date=date)
    df = pd.DataFrame(entries, columns=["ts", "area", "price", "row_number()"])
    df["ts"] = pd.to_datetime(df["ts"])
    assert (df["area"] == area.name).all()
    assert df.shape[0] == n
    # TODO: check actual slots


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize(
    "n, date", [(100, dt.date(2026, 10, 25)), (92, dt.date(2026, 3, 29))]
)
def test_inconsecutive_dst(populated, area, n, date):
    entries = inconsecutive(populated.cursor(), area, n=n, date=date)
    df = pd.DataFrame(entries, columns=["ts", "area", "price", "row_number()"])
    df["ts"] = pd.to_datetime(df["ts"])
    assert (df["area"] == area.name).all()
    assert df.shape[0] == n
    # TODO: check actual slots


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("n", (0, -5, 97, 10000))
@pytest.mark.parametrize("date", (dt.date(2026, 7, 9),))
def test_inconsecutive_invalid_n(populated, area, n, date):
    with pytest.raises(ValueError):
        inconsecutive(populated.cursor(), area, n=n, date=date)


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize(
    "n, date", [(101, dt.date(2026, 10, 25)), (93, dt.date(2026, 3, 29))]
)
def test_inconsecutive_invalid_n_dst(populated, area, n, date):
    with pytest.raises(ValueError):
        inconsecutive(populated.cursor(), area, n=n, date=date)


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("n", (12, 2, 45, 1))
@pytest.mark.parametrize("date", (dt.date(2026, 7, 9),))
def test_consecutive(populated, area, n, date):
    ts, str_area, _price, window_sum, _rn = consecutive(
        populated.cursor(), area, n=n, date=date
    )
    try:
        ts = pd.to_datetime(ts)
    except ValueError:
        assert False, "ts is not in time format"
    assert str_area == area.name
    start = np.argwhere(prices_simulated[area.name].index == ts)[0]
    assert len(start) == 1
    start = start[0]
    assert float(window_sum) == pytest.approx(
        prices_simulated[area.name][start - (n - 1) : start + 1].sum()
    )


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize(
    "n, date", [(100, dt.date(2026, 10, 25)), (92, dt.date(2026, 3, 29))]
)
def test_consecutive_dst(populated, area, n, date):
    ts, str_area, _price, window_sum, _rn = consecutive(
        populated.cursor(), area, n=n, date=date
    )
    try:
        ts = pd.to_datetime(ts)
    except ValueError:
        assert False, "ts is not in time format"
    assert str_area == area.name
    start = np.argwhere(prices_simulated[area.name].index == ts)[0]
    assert len(start) == 1
    start = start[0]
    assert float(window_sum) == pytest.approx(
        prices_simulated[area.name][start - (n - 1) : start + 1].sum()
    )


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("n", (0, -5, 97, 10000))
@pytest.mark.parametrize("date", (dt.date(2026, 7, 9),))
def test_consecutive_invalid_n(populated, area, n, date):
    with pytest.raises(ValueError):
        consecutive(populated.cursor(), area, n=n, date=date)


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize(
    "n, date", [(101, dt.date(2026, 10, 25)), (93, dt.date(2026, 3, 29))]
)
def test_consecutive_invalid_n_dst(populated, area, n, date):
    with pytest.raises(ValueError):
        consecutive(populated.cursor(), area, n=n, date=date)


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("date", (dt.date(2026, 7, 9),))
def test_compare(populated, area: Area, date: dt.date):
    factor = compare(populated.cursor(), area, date=date)
    series = prices_simulated[area.name]
    today_mask = (series.index >= local_midnight(date, area)) & (
        series.index < local_midnight(date + dt.timedelta(days=1), area)
    )
    week_mask = (series.index < local_midnight(date, area)) & (
        series.index >= local_midnight(date - dt.timedelta(days=7), area)
    )

    expected = series[today_mask].mean() / series[week_mask].mean()
    assert float(factor) == pytest.approx(expected)
