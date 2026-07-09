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


def fetch_day_ahead_prices(client: EntsoePandasClient, area: Area) -> pd.Series | None:
    now = pd.Timestamp("now", tz="UTC")
    tomorrow: pd.Timestamp = now.floor("D") + pd.Timedelta(days=1)  # ty:ignore[invalid-assignment]

    start = tomorrow
    end: pd.Timestamp = start + pd.Timedelta(days=1)  # ty:ignore[invalid-assignment]

    try:
        return client.query_day_ahead_prices(area, start=start, end=end)
    except NoMatchingDataError:
        print("Data has't been published yet")
        return
