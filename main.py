import argparse
import os

from dotenv import load_dotenv
from entsoe import EntsoePandasClient, mappings
from entsoe.mappings import lookup_area

from common import fetch_tomorrow_day_ahead_prices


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
    result = fetch_tomorrow_day_ahead_prices(client, lookup_area(args.area))
    if result is not None:
        print(result.to_json())


if __name__ == "__main__":
    main()
