import datetime as dt
import logging

import pandas as pd
import psycopg
import requests
from entsoe.entsoe import EntsoePandasClient
from entsoe.exceptions import (
    InvalidBusinessParameterError,
    InvalidPSRTypeError,
    PaginationError,
)
from entsoe.mappings import Area

from src.analyze import should_be_published
from src.common import (
    BIDDING_TZ,
    DataNotAvailable,
    DataNotPublished,
    fetch_day_ahead_prices,
)

logger = logging.getLogger(__name__)


def ingest(client: EntsoePandasClient, conn, areas: list[Area], date: dt.date):
    with conn.cursor() as cur:
        for area in areas:
            try:
                logger.debug("Ingesting %s %s", area.meaning, date)
                ingest_area(client, cur, area, date)
                conn.commit()
                logger.info("Commited %s %s", area.meaning, date)
            except DataNotAvailable:
                logger.exception("Requested unavailable data %s %s", area.meaning, date)
            except DataNotPublished:
                if should_be_published(date):
                    logger.error(
                        "Requested data for %s %s still is not published",
                        area.meaning,
                        date,
                    )
                else:
                    logger.info(
                        "Requested data for %s %s still is not published",
                        area.meaning,
                        date,
                    )
            except (
                requests.RequestException,
                InvalidBusinessParameterError,
                InvalidPSRTypeError,
                PaginationError,
            ):
                logger.exception(
                    "Exception occurred while requesting data for %s %s",
                    area.meaning,
                    date,
                )


def ingest_tomorrow(client: EntsoePandasClient, conn, areas: list[Area]):
    date = dt.datetime.now(BIDDING_TZ).date() + dt.timedelta(days=1)
    ingest(client, conn, areas, date)


def ingest_area(
    client: EntsoePandasClient, cur: psycopg.Cursor, area: Area, date: dt.date
):
    logger.debug("Fetching day ahead prices for %s %s", area.meaning, date)
    series = fetch_day_ahead_prices(client, area, date)
    logger.debug("Done")

    cur.execute("SET TimeZone = UTC;")
    cur.executemany(
        """
        INSERT INTO prices (ts, area, price)
        VALUES (%s, %s, %s)
        ON CONFLICT (ts, area)
        DO UPDATE SET price = EXCLUDED.price
        WHERE EXCLUDED.price IS NOT NULL
                """,
        [
            (ts.isoformat(), area, p)
            for ts, p in zip(pd.DatetimeIndex(series.index), series)
        ],
    )
