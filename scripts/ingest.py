import datetime as dt
import os

import psycopg
from dotenv import load_dotenv
from entsoe.entsoe import EntsoePandasClient
from entsoe.mappings import Area, lookup_area

from src.common import create_tables, fetch_day_ahead_prices


def ingest(client: EntsoePandasClient, conninfo, areas: list[Area], date: dt.date):
    with psycopg.connect(conninfo) as conn, conn.cursor() as cur:
        create_tables(cur)
        conn.commit()

        for area in areas:
            print(f"Processing {area._name_}")
            try:
                ingest_area(client, cur, area, date)
            except Exception as e:
                print("Exception occurred", e)
                continue
            conn.commit()
            print("Commited")


def ingest_area(client: EntsoePandasClient, cur: psycopg.Cursor, area: Area, date: dt.date):
    print(f"Fetching day ahead prices for {area._name_}")
    series = fetch_day_ahead_prices(client, area, date)
    print("Done")

    cur.execute("SET TimeZone = UTC;")
    cur.executemany(
        """
        INSERT INTO prices (ts, area, price)
        VALUES (%s, %s, %s)
        ON CONFLICT (ts, area)
        DO UPDATE SET price = EXCLUDED.price
        WHERE EXCLUDED.price IS NOT NULL
                """,
        [(ts.isoformat(), area, p) for ts, p in series.items()],
    )


def main():
    load_dotenv()

    client = EntsoePandasClient(api_key=os.environ["API_KEY"])
    conninfo = f"dbname=electricity user={os.environ['POSTGRES_USER']} password={os.environ['POSTGRES_PASSWORD']} host=localhost port=5432"

    areas = [lookup_area(x) for x in ("SK",)]
    date = dt.date(2026, 10, 25)
    ingest(client, conninfo, areas, date)


if __name__ == "__main__":
    main()
