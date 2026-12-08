import argparse
import os

import pandas as pd
from dotenv import load_dotenv
from entsoe import EntsoePandasClient, mappings
from entsoe.mappings import lookup_area


def main():
    load_dotenv()

    areas = [z.name for z in mappings.Area]
    parser = argparse.ArgumentParser(description="Get Tomorrow Energy Prices")
    parser.add_argument("--area", choices=areas, help="Area of energy prices")
    args = parser.parse_args()

    if not args.area:
        print("No Area was supplied. Exiting")
        return

    client = EntsoePandasClient(api_key=os.environ["API_KEY"])
    area = lookup_area(args.area)
    result = client.query_day_ahead_prices(
        area,
        pd.to_datetime("2026-12-10").tz_localize(area.tz),
        pd.to_datetime("2026-12-11").tz_localize(area.tz),
    )
    print(result)
    if result is not None:
        print(result.to_json())


if __name__ == "__main__":
    main()
