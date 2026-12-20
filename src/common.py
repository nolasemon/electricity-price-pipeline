import datetime as dt
import logging
from zoneinfo import ZoneInfo

import pandas as pd
import psycopg
from entsoe.entsoe import EntsoePandasClient
from entsoe.exceptions import NoMatchingDataError
from entsoe.mappings import Area

BIDDING_AREA = Area.BE
BIDDING_TZ = ZoneInfo(BIDDING_AREA.tz)

LEVEL_COLORS = {
    logging.DEBUG: "\033[36m",  # cyan
    logging.INFO: "\033[32m",  # green
    logging.WARNING: "\033[33m",  # yellow
    logging.ERROR: "\033[31m",  # red
    logging.CRITICAL: "\033[1;31m",  # bold red
}
RESET = "\033[0m"


class ColorFormatter(logging.Formatter):
    def format(self, record):
        record.levelcolor = LEVEL_COLORS.get(record.levelno, "")
        record.reset = RESET
        return super().format(record)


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


def local_midnight(date: dt.date, area: Area | ZoneInfo = BIDDING_TZ):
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
    start_dt = local_midnight(date, BIDDING_TZ)
    start: pd.Timestamp = pd.to_datetime(start_dt)
    end: pd.Timestamp = start + pd.DateOffset(days=1)

    try:
        return client.query_day_ahead_prices(area, start=start, end=end)
    except NoMatchingDataError as e:
        # if date has already passed or begin and data still isn't there
        # one might suspect it won't be published
        if start_dt <= dt.datetime.now(BIDDING_TZ):
            raise DataNotAvailable(
                f"Data for date {date} in area {area.meaning} is not available"
            ) from e
        else:
            raise DataNotPublished(
                f"Data for date {date} in area {area.meaning} wasn't published yet"
            ) from e
