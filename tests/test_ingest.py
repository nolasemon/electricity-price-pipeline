import datetime as dt
import os

import numpy as np
import pandas as pd
import psycopg
import pytest
import requests
from dotenv import load_dotenv
from entsoe.mappings import Area

from src.common import BIDDING_TZ, create_tables
from src.ingest import ingest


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
    conn.commit()
    yield conn
    conn.execute("TRUNCATE TABLE prices")
    conn.commit()


def fake_fetch(client, area, date):
    if area == Area.SK:
        raise requests.ConnectionError("simulated")
    rng = np.random.default_rng(list(Area).index(area))
    return pd.Series(
        data=rng.random(96),
        index=pd.date_range(
            pd.to_datetime(date).tz_localize(BIDDING_TZ),
            pd.to_datetime(date + dt.timedelta(days=1)).tz_localize(BIDDING_TZ),
            freq=pd.Timedelta(15, unit="m"),
            inclusive="left",
        ),
    )


def test_ingest_runs_past_exceptions(monkeypatch, clean_db):
    monkeypatch.setattr("src.ingest.fetch_day_ahead_prices", fake_fetch)
    date = dt.date(2026, 12, 19)
    start = dt.datetime.combine(date, dt.time(0), BIDDING_TZ)
    end = dt.datetime.combine(date + dt.timedelta(days=1), dt.time(0), BIDDING_TZ)

    areas = [Area.SK, Area.DE_LU, Area.PL, Area.CZ]

    ingest(None, clean_db, areas, date)

    with clean_db.cursor() as cur:
        rows = cur.execute(
            """
        SELECT area, count(*) FROM prices
        WHERE ts >= %(start)s AND ts < %(end)s
        GROUP BY area
        """,
            dict(start=start, end=end),
        ).fetchall()
    assert sorted(rows) == [("CZ", 96), ("DE_LU", 96), ("PL", 96)]
