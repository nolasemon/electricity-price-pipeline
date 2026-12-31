import datetime as dt
import os
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import psycopg
import pytest
from dotenv import load_dotenv
from entsoe.mappings import Area

from src.analyze import (
    IngestError,
    avg_over_days,
    cheapest_consecutive_mcp,
    cheapest_consecutive_slots,
    cheapest_inconsecutive_slots,
    may_be_published,
    should_be_published,
)
from src.common import BIDDING_TZ, ensure_tables, local_midnight

prices_simulated: dict[str, pd.Series] = {}
AREAS = (Area.DE_LU, Area.UK, Area.IT_CSUD, Area.SK, Area.SE, Area.SI)
MIN = 0
MAX = 300
START_DATE = pd.to_datetime("2026-01-01")
END_DATE = pd.to_datetime("2026-12-31 23:59")
FLAT_AREA = Area.BE
FLAT_PRICE = 100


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
    url = os.environ["TEST_DATABASE_URL"]
    with (
        psycopg.connect(url, dbname="postgres", autocommit=True) as pconn,
        pconn.cursor() as pcur,
    ):
        pcur.execute("DROP DATABASE IF EXISTS test;")
        pcur.execute("CREATE DATABASE test;")
        with psycopg.connect(url) as conn:
            yield conn
        pcur.execute("DROP DATABASE test;")


@pytest.fixture
def clean_db(conn):
    ensure_tables(conn.cursor())
    yield conn
    conn.execute("TRUNCATE TABLE prices")
    conn.commit()


@pytest.fixture(scope="module")
def populated(conn):
    """Random prices for the whole year in AREAS, rolled back after the module"""
    np.random.seed(1)
    index = pd.date_range(
        start=START_DATE,
        end=END_DATE,
        freq="15min",
        tz=BIDDING_TZ,
    )
    alpha = 2
    with conn.transaction(force_rollback=True):
        cur = conn.cursor()
        ensure_tables(cur)
        for area in AREAS:
            prices = (
                np.random.randint(1, MAX)
                + np.random.randn(index.shape[0]).cumsum() * alpha
            )
            prices = np.where(prices < MIN, MIN + (MIN - prices), prices)
            prices = np.where(prices > MAX, MAX - (prices - MAX), prices)
            prices = np.clip(prices, MIN, MAX)

            cur.executemany(
                "INSERT INTO prices (ts, area, price) VALUES (%s, %s, %s)",
                [(ts, area.name, price) for ts, price in zip(index, prices)],
            )
            prices_simulated[area.name] = pd.Series(prices, index)
        yield conn


def at(text: str) -> dt.datetime:
    """'15 04:00' -> 2026-01-15 04:00 Brussels time"""
    return dt.datetime.fromisoformat(f"2026-01-{text}").replace(
        tzinfo=ZoneInfo(FLAT_AREA.tz)
    )


@pytest.fixture
def insert_flat_prices(conn):
    """Returns a function that inserts flat prices, except for the given periods"""

    def insert(periods: list[tuple[str, str, float]], missing: str | None = None):
        index = pd.date_range(
            at("15 00:00"), at("16 00:00"), freq="15min", inclusive="left"
        )
        prices = pd.Series(FLAT_PRICE, index)
        for start, end, price in periods:
            prices[(index >= at(start)) & (index < at(end))] = price
        if missing is not None:
            prices = prices.drop(at(missing))
        cur = conn.cursor()
        cur.executemany(
            "INSERT INTO prices (ts, area, price) VALUES (%s, %s, %s)",
            [(ts, FLAT_AREA.name, price) for ts, price in prices.items()],
        )
        return cur

    with conn.transaction(force_rollback=True):
        ensure_tables(conn.cursor())
        yield insert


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
    entries = cheapest_inconsecutive_slots(populated.cursor(), area, n=n, date=date)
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
    entries = cheapest_inconsecutive_slots(populated.cursor(), area, n=n, date=date)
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
        cheapest_inconsecutive_slots(populated.cursor(), area, n=n, date=date)


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize(
    "n, date", [(101, dt.date(2026, 10, 25)), (93, dt.date(2026, 3, 29))]
)
def test_inconsecutive_invalid_n_dst(populated, area, n, date):
    with pytest.raises(ValueError):
        cheapest_inconsecutive_slots(populated.cursor(), area, n=n, date=date)


def bf_window_min_sum(xs, n):
    end_idx = -1
    min_sum = float("+inf")
    for i in range(n, len(xs) + 1):
        s = sum(xs[i - n : i])
        if s < min_sum:
            end_idx = i - 1
            min_sum = s
    return end_idx


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("n", (12, 2, 45, 1))
@pytest.mark.parametrize("date", (dt.date(2026, 7, 9),))
def test_consecutive(populated, area, n, date):
    ts, window_sum, _rn = cheapest_consecutive_slots(
        populated.cursor(), area, n=n, date=date
    )
    try:
        ts = pd.to_datetime(ts)
    except ValueError:
        assert False, "ts is not in time format"
    end = np.argwhere(prices_simulated[area.name].index == ts)[0][0]
    assert window_sum == pytest.approx(
        prices_simulated[area.name][end - (n - 1) : end + 1].sum()
    )

    date_mask = prices_simulated[area.name].index.date == date
    offset = np.argwhere(date_mask)[0][0]
    true_end = offset + bf_window_min_sum(prices_simulated[area.name][date_mask], n)
    assert prices_simulated[area.name][end - (n - 1) : end + 1].sum() == pytest.approx(
        prices_simulated[area.name][true_end - (n - 1) : true_end + 1].sum()
    )


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("n", (12, 2, 45, 1))
@pytest.mark.parametrize("date", (dt.date(2026, 7, 9),))
def test_consecutive_avg(populated, area, n, date):
    _ts, window_sum, _rn = cheapest_consecutive_slots(
        populated.cursor(), area, n=n, date=date
    )
    avg_cheap = window_sum / n

    date_mask = prices_simulated[area.name].index.date == date
    offset = np.argwhere(date_mask)[0][0]
    win_end_true = offset + bf_window_min_sum(prices_simulated[area.name][date_mask], n)
    avg_cheap_true = prices_simulated[area.name][
        win_end_true - (n - 1) : win_end_true + 1
    ].mean()
    # avg_day_true = prices_simulated[area.name][date_mask].mean()

    assert avg_cheap == pytest.approx(avg_cheap_true)
    # assert avg1d == pytest.approx(avg_day_true)


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize("date", (dt.date(2026, 7, 9),))
@pytest.mark.parametrize("n", (1, 7, 31))
def test_avg_over_days(populated, area, date, n):
    avg_over = avg_over_days(populated.cursor(), area, date, n)
    series = prices_simulated[area.name]

    days_mask = (series.index >= local_midnight(date - dt.timedelta(days=n - 1))) & (
        series.index < local_midnight(date + dt.timedelta(days=1))
    )
    avg_over_true = series[days_mask].mean()
    assert avg_over == pytest.approx(avg_over_true)


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize(
    "n, date", [(100, dt.date(2026, 10, 25)), (92, dt.date(2026, 3, 29))]
)
def test_consecutive_dst(populated, area, n, date):
    ts, window_sum, _rn = cheapest_consecutive_slots(
        populated.cursor(), area, n=n, date=date
    )
    try:
        ts = pd.to_datetime(ts)
    except ValueError:
        assert False, "ts is not in time format"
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
        cheapest_consecutive_slots(populated.cursor(), area, n=n, date=date)


@pytest.mark.parametrize("area", AREAS)
@pytest.mark.parametrize(
    "n, date", [(101, dt.date(2026, 10, 25)), (93, dt.date(2026, 3, 29))]
)
def test_consecutive_invalid_n_dst(populated, area, n, date):
    with pytest.raises(ValueError):
        cheapest_consecutive_slots(populated.cursor(), area, n=n, date=date)


@pytest.mark.parametrize(
    "periods, window, expected",
    [
        pytest.param(
            [("15 04:00", "15 05:00", 10)],
            ("15 00:00", "16 00:00"),
            ("15 04:00", "15 05:00", 10),
            id="middle of the day",
        ),
        pytest.param(
            [("15 19:00", "15 20:00", 10)],
            ("15 08:00", "15 20:00"),
            ("15 19:00", "15 20:00", 10),
            id="last hour of the window",
        ),
        pytest.param(
            [("15 04:00", "15 05:00", 10), ("15 12:00", "15 13:00", 50)],
            ("15 08:00", "15 20:00"),
            ("15 12:00", "15 13:00", 50),
            id="cheapest is outside the window",
        ),
        pytest.param(
            [("15 08:00", "15 09:15", 10)],
            ("15 08:10", "15 20:00"),
            ("15 08:15", "15 09:15", 10),
            id="start inside a slot",
        ),
        pytest.param(
            [("15 18:45", "15 20:00", 10)],
            ("15 08:00", "15 19:50"),
            ("15 18:45", "15 19:45", 10),
            id="end inside a slot",
        ),
    ],
)
def test_cheapest_in_period(insert_flat_prices, periods, window, expected):
    cur = insert_flat_prices(periods)
    start, end, price = cheapest_consecutive_mcp(
        cur, FLAT_AREA, 60, at(window[0]), at(window[1])
    )
    assert (start, end) == (at(expected[0]), at(expected[1]))
    assert price == pytest.approx(expected[2])


@pytest.mark.parametrize(
    "minutes, start, end, message",
    [
        pytest.param(120, "15 18:00", "15 19:00", "don't fit", id="too long"),
        pytest.param(60, "15 18:10", "15 19:10", "don't fit", id="too few whole slots"),
        pytest.param(
            60, "15 20:00", "15 08:00", "must be before", id="start after end"
        ),
        pytest.param(0, "15 08:00", "15 20:00", "must be positive", id="zero minutes"),
    ],
)
def test_cheapest_in_period_invalid(insert_flat_prices, minutes, start, end, message):
    cur = insert_flat_prices([])
    with pytest.raises(ValueError, match=message):
        cheapest_consecutive_mcp(cur, FLAT_AREA, minutes, at(start), at(end))


def test_cheapest_in_period_missing_slot(insert_flat_prices):
    cur = insert_flat_prices([], missing="15 12:00")
    with pytest.raises(IngestError):
        cheapest_consecutive_mcp(cur, FLAT_AREA, 60, at("15 08:00"), at("15 20:00"))
