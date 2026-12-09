import datetime as dt
import pandas as pd
import logging
import os
from zoneinfo import ZoneInfo

import psycopg
from dotenv import load_dotenv
from entsoe.entsoe import EntsoePandasClient
from entsoe.mappings import Area, lookup_area

from src.analyze import should_be_published
from src.common import (
    DataNotAvailable,
    DataNotPublished,
    create_tables,
    fetch_day_ahead_prices,
    BIDDING_TZ,
)

logger = logging.getLogger(__name__)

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


def ingest(client: EntsoePandasClient, conninfo, areas: list[Area], date: dt.date):
    with psycopg.connect(conninfo) as conn, conn.cursor() as cur:
        create_tables(cur)
        conn.commit()

        for area in areas:
            logger.debug("Processing %s %s", area.name, date)
            try:
                ingest_area(client, cur, area, date)
            except DataNotAvailable:
                logger.exception("Requested unavailable data %s %s", area.tz, date)
                continue
            except DataNotPublished:
                if should_be_published(date):
                    logger.error(
                        "Requested data for %s %s still is not published", area.tz, date
                    )
                else:
                    logger.info(
                        "Requested data for %s %s still is not published", area.tz, date
                    )
                continue
            conn.commit()
            logger.debug("Commited %s %s", area.name, date)


def ingest_tomorrow(client: EntsoePandasClient, conninfo, areas: list[Area]):
    with psycopg.connect(conninfo) as conn, conn.cursor() as cur:
        create_tables(cur)
        conn.commit()

        for area in areas:
            date = dt.datetime.now(BIDDING_TZ).date() + dt.timedelta(days=1)
            logger.debug("Ingesting tommorow %s %s", area.name, date)
            try:
                ingest_area(client, cur, area, date)
            except DataNotAvailable:
                logger.exception("Requested unavailable data %s %s", area.tz, date)
                continue
            except DataNotPublished:
                if should_be_published(date):
                    logger.error(
                        "Requested data for %s %s still is not published", area.tz, date
                    )
                else:
                    logger.info(
                        "Requested data for %s %s still is not published", area.tz, date
                    )
                continue
            conn.commit()
            logger.info("Commited %s %s", area.name, date)


def ingest_area(
    client: EntsoePandasClient, cur: psycopg.Cursor, area: Area, date: dt.date
):
    logger.debug("Fetching day ahead prices for %s %s", area.name, date)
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


def main():
    load_dotenv()
    handler = logging.StreamHandler()
    handler.setFormatter(
        ColorFormatter(
            "%(asctime)s %(levelcolor)s%(levelname)-8s%(reset)s %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S%z",
        )
    )
    logging.basicConfig(level=logging.DEBUG, handlers=[handler])

    client = EntsoePandasClient(api_key=os.environ["API_KEY"])
    conninfo = f"dbname=electricity user={os.environ['POSTGRES_USER']} password={os.environ['POSTGRES_PASSWORD']} host={os.environ['POSTGRES_HOST']} port=5432"

    # areas = list(Area)
    areas = [Area.SK]
    ingest_tomorrow(client, conninfo, areas)


if __name__ == "__main__":
    main()
