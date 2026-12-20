import datetime as dt
import os

import numpy as np
import pandas as pd
import psycopg
import pytest
from dotenv import load_dotenv
from entsoe.mappings import Area

from src.analyze import (
    compare,
    consecutive,
    consecutive_comparison,
    inconsecutive,
    may_be_published,
    should_be_published,
)
from src.common import BIDDING_TZ, create_tables, local_midnight

prices_simulated: dict[str, pd.Series] = {}
AREAS = (Area.DE_LU, Area.UK, Area.IT_CSUD, Area.SK, Area.SE, Area.SI)
MIN = 0
MAX = 300
START_DATE = pd.to_datetime("2026-01-01")
END_DATE = pd.to_datetime("2026-12-31 23:59")


def test_may_be_published():
    date = dt.date(2026, 1, 1)
    assert not may_be_published(date + dt.timedelta(days=1), local_midnight(date))
    assert may_be_published(date, local_midnight(date))
    assert may_be_published(
        date + dt.timedelta(days=1),
        dt.datetime.combine(date, dt.time(12, 55), BIDDING_TZ),
    )
    assert not may_be_published(
        date + dt.timedelta(days=1),
        dt.datetime.combine(date, dt.time(12, 54), BIDDING_TZ),
    )
    assert may_be_published(
        date + dt.timedelta(days=1),
        dt.datetime.combine(date, dt.time(13, 00), BIDDING_TZ),
    )


def test_should_be_published():
    date = dt.date(2026, 1, 1)
    assert not should_be_published(date + dt.timedelta(days=1), local_midnight(date))
    assert should_be_published(date, local_midnight(date))
    assert should_be_published(
        date + dt.timedelta(days=1),
        dt.datetime.combine(date, dt.time(14, 20), BIDDING_TZ),
    )
    assert not should_be_published(
        date + dt.timedelta(days=1),
        dt.datetime.combine(date, dt.time(14, 19), BIDDING_TZ),
    )
    assert should_be_published(
        date + dt.timedelta(days=1),
        dt.datetime.combine(date, dt.time(15, 00), BIDDING_TZ),
    )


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
        tz=BIDDING_TZ,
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


def consecutive_algo(xs, n):
    xs = np.array(xs)
    cs = xs.cumsum()
    cs = np.c_[0, cs.reshape(1, -1)].squeeze()
    window_sums = np.array([cs[i + n] - cs[i] for i in range(len(cs) - n)])
    min_ind = window_sums.argmin() + n - 1
    return min_ind


@pytest.mark.parametrize(
    "xs, n, ans",
    [
        [[5, 4, 3, 4, 5], 2, 3],
        [[5, 4, 3, 5, 6], 3, 3],
        [[5, 4, 3, 5, 6], 4, 3],
        [
            [
                5,
                4,
                3,
                5,
                6,
                7,
                8,
                9,
                10000,
                200,
                200,
                200,
                200,
                200,
                200,
                200,
                200,
                200,
                200,
            ],
            10,
            18,
        ],
    ],
)
def test_consecutive_algo(xs, n, ans):
    end = consecutive_algo(xs, n)
    print(len(xs))
    assert sum(xs[end - (n - 1) : end + 1]) == sum(xs[ans - (n - 1) : ans + 1])


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("n", [12])
# @pytest.mark.parametrize("n", (12, 2, 45, 1))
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
    end = np.argwhere(prices_simulated[area.name].index == ts)[0][0]
    assert float(window_sum) == pytest.approx(
        prices_simulated[area.name][end - (n - 1) : end + 1].sum()
    )

    date_mask = prices_simulated[area.name].index.date == date
    # print(
    #     dict(
    #         start=local_midnight(date),
    #         startI=prices_simulated[area.name][date_mask].index.min(),
    #         end=local_midnight(date + dt.timedelta(days=1)),
    #         endI=prices_simulated[area.name][date_mask].index.max(),
    #     )
    # )
    offset = np.argwhere(date_mask)[0][0]
    true_end = offset + consecutive_algo(prices_simulated[area.name][date_mask], n)
    assert prices_simulated[area.name][end - (n - 1) : end + 1].sum() == pytest.approx(
        prices_simulated[area.name][true_end - (n - 1) : true_end + 1].sum()
    )


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("n", (12, 2, 45, 1))
@pytest.mark.parametrize("date", (dt.date(2026, 7, 9),))
def test_consecutive_comparison(populated, area, n, date):
    _win_end, factor, avg_cheap = consecutive_comparison(
        populated.cursor(), area, n=n, date=date
    )

    date_mask = prices_simulated[area.name].index.date == date
    offset = np.argwhere(date_mask)[0][0]
    win_end_true = offset + consecutive_algo(prices_simulated[area.name][date_mask], n)
    avg_cheap_true = prices_simulated[area.name][win_end_true - (n - 1) : win_end_true + 1].mean()
    avg_day_true = prices_simulated[area.name][date_mask].mean()

    assert float(avg_cheap) == pytest.approx(avg_cheap_true)
    assert float(factor) == pytest.approx(avg_day_true / avg_cheap_true)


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
    today_mask = (series.index >= local_midnight(date)) & (
        series.index < local_midnight(date + dt.timedelta(days=1))
    )
    week_mask = (series.index < local_midnight(date)) & (
        series.index >= local_midnight(date - dt.timedelta(days=7))
    )

    expected = series[today_mask].mean() / series[week_mask].mean()
    assert float(factor) == pytest.approx(expected)
