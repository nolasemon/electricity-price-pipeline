import datetime as dt
import json
import logging
import os
import traceback

import pandas as pd
import psycopg
from dotenv import load_dotenv
from entsoe.mappings import Area

from src.analyze import (
    AnalyzeError,
    IngestError,
    avg_over_days,
    cheapest_consecutive_slots,
    cheapest_inconsecutive_avg,
    cheapest_inconsecutive_slots,
    get_date_data,
    get_date_slot_count,
    get_over_threshold,
    is_query_complete,
    query_area_date, get_threshold,
)
from src.common import BIDDING_TZ, ColorFormatter, DataNotAvailable, DataNotPublished

logger = logging.getLogger(__name__)


def area_date_stats(cur, area, date, threshold):
    date_avg = avg_over_days(cur, area, date, 1)
    rows = query_area_date(cur, area, date - dt.timedelta(days=1), 7)
    if is_query_complete(rows, date - dt.timedelta(days=1), 7):
        last_7d_avg = avg_over_days(cur, area, date - dt.timedelta(days=1), n=7)
    else:
        last_7d_avg = None

    threshold = get_threshold(cur, date, area)
    if threshold is None:
        threshold = get_threshold(cur, date)
    high_price_periods = get_over_threshold(cur, area, date, threshold)
    high_price_periods = pd.Series(
        [pd.Timestamp(p[0]).tz_convert(area.tz) for p in high_price_periods]
    )
    high_price_periods = high_price_periods.sort_values()
    groups = (high_price_periods.diff() > pd.Timedelta(minutes=15)).cumsum()
    high_price_periods = high_price_periods.groupby(groups).agg(["min", "max"])
    high_price_periods["max"] = high_price_periods["max"] + pd.Timedelta(minutes=15)

    data = get_date_data(cur, area, date, BIDDING_TZ)
    data["ts"] = data["ts"].dt.tz_convert(area.tz)
    data["price"] = data["price"].apply(float)

    result = {
        "date_avg": date_avg,
        "last_7d_avg": last_7d_avg,
        "cheapest": dict(),
        "high_price": {
            "threshold": threshold,
            "periods": [
                {"start": start.isoformat(), "end": end.isoformat()}
                for _, (start, end) in high_price_periods.iterrows()
            ] if high_price_periods is not None else None,
        },
        "prices": {
            "ts": [t.isoformat() for t in data["ts"]],
            "price": data["price"].tolist(),
        },
    }

    for n in range(4, get_date_slot_count(area, date), 4):
        end, window_sum, *_ = cheapest_consecutive_slots(cur, area, n, date)
        avg_price1 = window_sum / n
        end = pd.Timestamp(end) + pd.Timedelta(minutes=15)
        end = end.tz_convert(area.tz)
        start = end - pd.Timedelta(minutes=n * 15)

        slots = cheapest_inconsecutive_slots(cur, area, n, date)
        avg_price2 = cheapest_inconsecutive_avg(slots)

        result["cheapest"][str(n)] = {
            "consecutive": {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "avg_price": float(avg_price1),
            },
            "nonconsecutive": {
                "slots": [s.isoformat() for s, _, _, _ in slots],
                "avg_price": float(avg_price2),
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
        rows = query_area_date(cur, area, date)
        while not is_query_complete(rows, date) and today - date < dt.timedelta(
            days=1
        ):
            date -= dt.timedelta(days=1)
            rows = query_area_date(cur, area, date)

        if not is_query_complete(rows, date):
            output["areas"][area.name] = {
                "status": "missing",
                "date": date.isoformat(),
            }
            continue

        logger.debug("Chose %s for %s", date, area.meaning)

        output["areas"][area.name] = {
            "tz": area.tz,
            "unit": "EUR/MWh",
            "days": {}
        }
        while len(output["areas"][area.name]["days"]) < 2:
            try:
                stats = area_date_stats(cur, area, date, threshold)
                output["areas"][area.name]["days"][date.isoformat()] = {
                    "status": "ok",
                    **stats,
                }
                date -= dt.timedelta(days=1)
            except (AnalyzeError, DataNotAvailable, DataNotPublished, IngestError):
                logger.exception("Exception occurrred while evaluating statistics")
                output["areas"][area.name]["days"][date.isoformat()] = {
                    "status": "missing",
                    "date": date.isoformat(),
                }

    # tested = output
    # for any in tested:
    #     try:
    #         json.dumps(tested[any])
    #     except TypeError:
    #         print(f"Not serializable {any!r}")
    #         print(f"{tested[any]=}")
    print(json.dumps(output))


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error:
        traceback.print_exc()
