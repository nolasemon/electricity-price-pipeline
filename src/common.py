import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd
import psycopg
from entsoe.entsoe import EntsoePandasClient
from entsoe.exceptions import NoMatchingDataError
from entsoe.mappings import Area


def create_tables(cur: psycopg.Cursor):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS prices (
            ts TIMESTAMPTZ,
            area TEXT,
            price NUMERIC,
            PRIMARY KEY (ts, area)
        );
        """)

def local_midnight(date: dt.date, area: Area):
    return dt.datetime.combine(date, dt.time(0), tzinfo=ZoneInfo(area.tz))

def fetch_tomorrow_day_ahead_prices(client: EntsoePandasClient, area: Area) -> pd.Series:
    date = dt.datetime.now(tz=ZoneInfo(area.tz)).date() + dt.timedelta(days=1)
    return fetch_day_ahead_prices(client, area, date)


def fetch_day_ahead_prices(client: EntsoePandasClient, area: Area, date: dt.date) -> pd.Series:
    start = local_midnight(date, area)
    start: pd.Timestamp = pd.to_datetime(start)
    end: pd.Timestamp = start + pd.DateOffset(days=1)

    try:
        return client.query_day_ahead_prices(area, start=start, end=end)
    except NoMatchingDataError:
        raise Exception(f"Data for date {date} in area {area.name} is not available")
