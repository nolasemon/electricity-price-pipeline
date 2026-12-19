from src.ingest import ingest_tomorrow
import logging
import os

import psycopg
from dotenv import load_dotenv
from entsoe.entsoe import EntsoePandasClient
from entsoe.mappings import Area

from src.analyze import should_be_published
from src.common import (
    ColorFormatter,
    create_tables,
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

    areas = list(Area)

    with psycopg.connect(conninfo) as conn:
        create_tables(conn.cursor())
        conn.commit()
        ingest_tomorrow(client, conn, areas)


if __name__ == "__main__":
    main()
