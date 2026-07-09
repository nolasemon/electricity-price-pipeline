import os

import psycopg
from dotenv import load_dotenv
from entsoe.entsoe import EntsoePandasClient
from entsoe.mappings import Area, lookup_area

from common import fetch_day_ahead_prices


def ingest(client: EntsoePandasClient, conninfo, areas: list[Area]):
    with psycopg.connect(conninfo) as conn:
        with conn.cursor() as cur:
            create_tables(cur)
            conn.commit()

            for area in areas:
                print(f"Processing {area._name_}")
                if ingest_area(client, cur, area):
                    print(f"Didn't found data for {area}")
                    continue
                conn.commit()
                print("Commited")


def create_tables(cur: psycopg.Cursor):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS prices (
            ts TIMESTAMPTZ,
            area TEXT,
            price NUMERIC,
            PRIMARY KEY (ts, area)
        );
        """)


def ingest_area(client: EntsoePandasClient, cur: psycopg.Cursor, area: Area):
    print(f"Fetching day ahead prices for {area._name_}")
    series = fetch_day_ahead_prices(client, area)
    print("Done")

    if series is None:
        return True

    cur.executemany(
        """
        INSERT INTO prices (ts, area, price)
        VALUES (%s, %s, %s)
        ON CONFLICT (ts, area)
        DO UPDATE SET price = EXCLUDED.price
        WHERE EXCLUDED.price IS NOT NULL
                """,
        [(ts.tz_convert("UTC").isoformat(), area, p) for ts, p in series.items()],  # ty:ignore[unresolved-attribute]
    )
    return False


def main():
    load_dotenv()

    client = EntsoePandasClient(api_key=os.environ["API_KEY"])
    conninfo = f"dbname=electricity user={os.environ['POSTGRES_USER']} password={os.environ['POSTGRES_PASSWORD']} host=localhost port=5432"

    areas = [lookup_area(x) for x in ("FI", "FR", "SK", "DE_LU")]
    ingest(client, conninfo, areas)


if __name__ == "__main__":
    main()
