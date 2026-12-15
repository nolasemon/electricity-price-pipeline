import time
from typing import BinaryIO
from entsoe.entsoe import EntsoePandasClient
import json
import logging
from logging import basicConfig
from src.common import BIDDING_TZ, DataNotAvailable, DataNotPublished, ColorFormatter
import traceback
import datetime
import os

import pandas as pd
import psycopg
from dotenv import load_dotenv
from entsoe.mappings import Area
from jinja2 import Environment, FileSystemLoader
import datetime as dt

from .ingest import ingest_area

from src.analyze import (
    compare,
    consecutive_comparison,
    get_data,
    get_over_threshold,
    inconsecutive,
    inconsecutive_comparison,
    AnalyzeError,
    is_query_full,
)

logger = logging.getLogger(__name__)


def area_date_stats(cur, area, date, threshold):
    factor_vs7d = compare(cur, area, date)
    high_price_periods = get_over_threshold(cur, area, date, threshold)
    data = get_data(cur, area, date, BIDDING_TZ)
    logger.debug("rows %s", len(data))
    data["ts"] = data["ts"].dt.tz_convert(area.tz)
    data["price"] = data["price"].apply(float)
    high_price_periods = pd.Series(
        [pd.Timestamp(p[0]).tz_convert(area.tz) for p in high_price_periods]
    )
    high_price_periods = high_price_periods.sort_values()
    groups = (high_price_periods.diff() > pd.Timedelta(minutes=15)).cumsum()
    high_price_periods = high_price_periods.groupby(groups).agg(["min", "max"])
    high_price_periods["max"] = high_price_periods["max"] + pd.Timedelta(minutes=15)

    result = {
        "ratio_vs_7d_avg": float(factor_vs7d),
        "tz": area.tz,
        "unit": "EUR/MWh",
        "cheapest": dict(),
        "high_price": {
            "threshold": threshold,
            "periods": [
                {"start": start.isoformat(), "end": end.isoformat()}
                for _, (start, end) in high_price_periods.iterrows()
            ],
        },
        "prices": {
            "ts": [t.isoformat() for t in data["ts"]],
            "price": data["price"].tolist(),
        },
    }

    for n in range(4, 92, 4):
        end, factor1, avg_price1 = consecutive_comparison(cur, area, n, date)
        end = pd.Timestamp(end) + pd.Timedelta(minutes=15)
        end = end.tz_convert(area.tz)
        start = end - pd.Timedelta(minutes=n * 15)

        slots, avg_price2, factor2 = inconsecutive_comparison(cur, area, n, date)

        result["cheapest"][str(n)] = {
            "consecutive": {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "avg_price": float(avg_price1),
                "day_avg_over_avg": float(factor1),
            },
            "nonconsecutive": {
                "slots": [s.isoformat() for s in slots],
                "avg_price": float(avg_price2),
                "day_avg_over_avg": float(factor2),
            },
        }
    return result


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

    conninfo = f"dbname=electricity user={os.environ['POSTGRES_USER']} password={os.environ['POSTGRES_PASSWORD']} host={os.environ['POSTGRES_HOST']} port=5432"

    conn = psycopg.connect(conninfo=conninfo)
    cur = conn.cursor()

    output = {"generated_at": dt.datetime.now(BIDDING_TZ).isoformat(), "areas": {}}

    selected_areas = list(Area)
    # date = datetime.date(2026, 10, 7)
    threshold = 25

    # client = EntsoePandasClient(api_key=os.environ["API_KEY"])
    # ingest_area(client, cur, Area.PL, datetime.date(2026, 3, 29))
    # conn.commit()

    for area in selected_areas:
        # find furthest complete day
        today = dt.datetime.now(BIDDING_TZ).date()
        date = today + dt.timedelta(days=1)
        while not is_query_full(cur, area, date) and today - date < dt.timedelta(days=1):
            date -= dt.timedelta(days=1)
        
        if not is_query_full(cur, area, date):
            output["areas"][area.name] = {
                "status": "missing",
                "date": date.isoformat(),
            }
            continue

        logger.debug("Chose %s for %s", date, area.tz)

        try:
            stats = area_date_stats(cur, area, date, threshold)
            output["areas"][area.name] = {
                "status": "ok",
                "date": date.isoformat(),
                **stats,
            }
        except (AnalyzeError, DataNotAvailable, DataNotPublished) as e:
            logger.exception("Exception occurrred while evaluating statistics")
            output["areas"][area.name] = {
                "status": "missing",
                "date": date.isoformat(),
            }

    # tested = output
    # for any in tested:
    #     try:
    #         json.dumps(tested[any])
    #     except TypeError:
    #         print("Not serializable", any)
    #         print(tested[any])
    print(json.dumps(output))


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error:
        traceback.print_exc()
