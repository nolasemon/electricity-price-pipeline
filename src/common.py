import pandas as pd
import psycopg
from entsoe.entsoe import EntsoePandasClient
from entsoe.exceptions import NoMatchingDataError
from entsoe.mappings import Area
from pandas.api.typing import NaTType


def create_tables(cur: psycopg.Cursor):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS prices (
            ts TIMESTAMPTZ,
            area TEXT,
            price NUMERIC,
            PRIMARY KEY (ts, area)
        );
        """)


def fetch_tomorrow_day_ahead_prices(client: EntsoePandasClient, area: Area) -> pd.Series | None:
    now = pd.Timestamp("now", tz=area.tz)
    if isinstance(now, NaTType):
        raise Exception(f"Now in timezone {area.tz} doesn't exist")

    start: pd.Timestamp = now.floor("D") + pd.DateOffset(days=1)
    end: pd.Timestamp = start + pd.DateOffset(days=1)

    try:
        return client.query_day_ahead_prices(area, start=start, end=end)
    except NoMatchingDataError:
        print("Data has't been published yet")
        return None
