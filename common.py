import pandas as pd
from entsoe.entsoe import EntsoePandasClient
from entsoe.exceptions import NoMatchingDataError
from entsoe.mappings import Area


def fetch_day_ahead_prices(client: EntsoePandasClient, area: Area) -> pd.Series | None:
    now = pd.Timestamp("now", tz="UTC")
    tomorrow: pd.Timestamp = now.floor("D") + pd.Timedelta(days=1)  # ty:ignore[invalid-assignment]

    start = tomorrow
    end: pd.Timestamp = start + pd.Timedelta(days=1)  # ty:ignore[invalid-assignment]

    try:
        return client.query_day_ahead_prices(area, start=start, end=end)
    except NoMatchingDataError:
        print("Data has't been published yet")
        return
