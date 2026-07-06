from entsoe import EntsoePandasClient, mappings
from entsoe.exceptions import NoMatchingDataError
import pandas as pd
import os
from dotenv import load_dotenv
import argparse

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

    now = pd.Timestamp('now', tz="UTC")
    tomorrow = now.floor('D') + pd.Timedelta(days=1)

    start = tomorrow
    end = start + pd.Timedelta(days=1)

    try:
        result = client.query_day_ahead_prices(args.area, start=start, end=end)
    except NoMatchingDataError:
        print("Data has't been published yet")
        return

    print(result.to_json())


if __name__ == "__main__":
    main()
