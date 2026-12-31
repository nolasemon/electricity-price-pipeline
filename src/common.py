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


def ensure_tables(cur: psycopg.Cursor):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS prices (
            ts TIMESTAMPTZ,
            area TEXT,
            price NUMERIC,
            PRIMARY KEY (ts, area)
        );
        """)


# Only for areas whose `Area.meaning` doesn't say where they are
MEANINGS = {
    "DE_LU": "Germany and Luxembourg",
    "DK_1": "Western Denmark: Jutland, Funen (Aarhus, Odense)",
    "DK_2": "Eastern Denmark: Zealand, Bornholm (Copenhagen)",
    "IT_NORD": "Northern Italy (Milan, Turin, Genoa, Venice, Bologna)",
    "IT_CNOR": "Central-northern Italy: Tuscany, Marche (Florence, Ancona)",
    "IT_CSUD": "Central-southern Italy: Lazio, Abruzzo, Umbria, Campania (Rome, Naples)",
    "IT_SUD": "Southern Italy: Molise, Apulia, Basilicata (Bari)",
    "IT_CALA": "Italy, Calabria (Catanzaro, Reggio Calabria)",
    "IT_SICI": "Italy, Sicily (Palermo, Catania)",
    "IT_SARD": "Italy, Sardinia (Cagliari)",
    "IT_SACO_AC": "Sardinia-Corsica AC link, for places in Sardinia use IT_SARD",
    "IT_SACO_DC": "Sardinia-Corsica DC link, for places in Sardinia use IT_SARD",
    "NO_1": "South-eastern Norway (Oslo)",
    "NO_2": "South-western Norway (Kristiansand, Stavanger)",
    "NO_3": "Central Norway (Trondheim)",
    "NO_4": "Northern Norway (Tromsø)",
    "NO_5": "Western Norway (Bergen)",
    "SE_1": "Northern Sweden (Luleå)",
    "SE_2": "Central-northern Sweden (Sundsvall)",
    "SE_3": "Central-southern Sweden (Stockholm, Gothenburg)",
    "SE_4": "Southern Sweden (Malmö)",
}

ACTIVE_AREAS = {
    Area[code]: Area[code].meaning if code not in MEANINGS else MEANINGS[code]
    for code in [
        "AT",
        "BE",
        "BG",
        "CH",
        "CZ",
        "DE_LU",
        "DK_1",
        "DK_2",
        "EE",
        "ES",
        "FI",
        "FR",
        "GR",
        "HR",
        "HU",
        "IT_CALA",
        "IT_CNOR",
        "IT_CSUD",
        "IT_NORD",
        "IT_SACO_AC",
        "IT_SACO_DC",
        "IT_SARD",
        "IT_SICI",
        "IT_SUD",
        "LT",
        "LV",
        "NL",
        "NO_1",
        "NO_2",
        "NO_3",
        "NO_4",
        "NO_5",
        "PL",
        "PT",
        "RO",
        "RS",
        "SE_1",
        "SE_2",
        "SE_3",
        "SE_4",
        "SI",
        "SK",
    ]
}


def is_active(area: Area) -> bool:
    return area in ACTIVE_AREAS


def explain_active() -> str:
    return "\n".join(
        f"{code.name}: {meaning}" for code, meaning in ACTIVE_AREAS.items()
    )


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
