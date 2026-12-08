import logging
import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd
import psycopg
from entsoe.entsoe import EntsoePandasClient
from entsoe.exceptions import NoMatchingDataError
from entsoe.mappings import Area

BIDDING_TZ = ZoneInfo("Europe/Brussels")


class DataNotPublished(Exception):
    pass


class DataNotAvailable(Exception):
    pass


def create_tables(cur: psycopg.Cursor):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS prices (
            ts TIMESTAMPTZ,
            area TEXT,
            price NUMERIC,
            PRIMARY KEY (ts, area)
        );
        """)


def local_midnight(date: dt.date, area: Area | ZoneInfo):
    if isinstance(area, Area):
        area = ZoneInfo(area.tz)
    return dt.datetime.combine(date, dt.time(0), tzinfo=area)


def fetch_tomorrow_day_ahead_prices(
    client: EntsoePandasClient, area: Area
) -> pd.Series:
    date = dt.datetime.now(BIDDING_TZ).date() + dt.timedelta(days=1)
    return fetch_day_ahead_prices(client, area, date)


def fetch_day_ahead_prices(
    client: EntsoePandasClient, area: Area, date: dt.date
) -> pd.Series:
    start = local_midnight(date, BIDDING_TZ)
    start: pd.Timestamp = pd.to_datetime(start)
    end: pd.Timestamp = start + pd.DateOffset(days=1)

    try:
        return client.query_day_ahead_prices(area, start=start, end=end)
    except NoMatchingDataError as e:
        # if date has already passed or begin and data still isn't there
        # one might suspect it won't be published
        if dt.datetime.combine(date, dt.time(0), BIDDING_TZ) <= dt.datetime.now(
            BIDDING_TZ
        ):
            raise DataNotAvailable(
                f"Data for date {date} in area {area.name} is not available"
            ) from e
        else:
            raise DataNotPublished(
                f"Data for date {date} in area {area.name} wasn't published yet"
            ) from e
