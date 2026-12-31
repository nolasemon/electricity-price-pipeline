import datetime as dt
import logging
import os
from typing import Annotated
from zoneinfo import ZoneInfo

import psycopg
from dotenv import load_dotenv
from entsoe.mappings import lookup_area
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from src.analyze import IngestError, avg_over_days, cheapest_consecutive_mcp
from src.common import (
    BIDDING_TZ,
    ColorFormatter,
    DataNotAvailable,
    DataNotPublished,
    explain_active,
    is_active,
)

logger = logging.getLogger(__name__)

mcp = MCPServer("electricity-prices", version="1.0.0", subscriptions=False)

# Hints for hosts: tools only read data, and only from our own database.
ELECTRICITY_PRICES_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


class CheapestPrices(BaseModel):
    start: dt.datetime = Field(
        description="Start of the cheapest block, in the area's local time"
    )
    end: dt.datetime = Field(
        description="End of the cheapest block (exclusive), in the area's local time"
    )
    average_price: float = Field(
        description="Average day-ahead price during the block, in EUR/MWh"
    )
    day_average: float = Field(
        description="Average price in EUR/MWh over the whole market day (00:00-24:00 Brussels time) the block falls on, or over both days if it spans two"
    )


@mcp.tool(
    title="Know when the cheapest consecutive hours are",
    annotations=ELECTRICITY_PRICES_ANNOTATIONS,
)
async def get_cheapest_cons_prices(
    area: Annotated[
        str,
        Field(
            min_length=2,
            max_length=10,
            description=f"Bidding zone code, one of:\n{explain_active()}",
        ),
    ],
    minutes: Annotated[
        int,
        Field(
            description="Number of minutes, result will come as if minutes were multiples of 15 minutes"
        ),
    ],
    start: Annotated[
        str,
        Field(
            min_length=16,
            max_length=16,
            description="Start of allowed time window in local timezone in format YYYY-MM-DD hh:mm",
        ),
    ],
    end: Annotated[
        str,
        Field(
            min_length=16,
            max_length=16,
            description="End of allowed time window in local timezone in format YYYY-MM-DD hh:mm",
        ),
    ],
) -> Annotated[CallToolResult, CheapestPrices]:
    """Find the cheapest consecutive block of a given length within a time window,
    for one European bidding zone, using day-ahead electricity prices (EUR/MWh).
    Prices for the next day are usually available from about 13:00-14:20 Brussels time."""
    try:
        area_ = lookup_area(area)
        if not is_active(area_):
            raise ToolError(
                f"Area {area_.name} is not an active area. Active areas are {explain_active()}"
            )
    except ValueError as e:
        raise ToolError(f"Wrong area. Accepted are {explain_active()}") from e

    try:
        start_ = dt.datetime.fromisoformat(start).replace(tzinfo=ZoneInfo(area_.tz))
    except ValueError as e:
        raise ToolError("Wrong start. Should be in ISO-8601 format") from e

    try:
        end_ = dt.datetime.fromisoformat(end).replace(tzinfo=ZoneInfo(area_.tz))
    except ValueError as e:
        raise ToolError("Wrong end. Should be in ISO-8601 format") from e

    try:
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            cur = conn.cursor()
            rstart, rend, avg = cheapest_consecutive_mcp(
                cur, area_, minutes, start_, end_
            )
            first = rstart.astimezone(BIDDING_TZ).date()
            eps = dt.timedelta(minutes=5)
            last = (rend - eps).astimezone(BIDDING_TZ).date()
            n = (last - first).days + 1
            day_average = avg_over_days(cur, area_, last, n)
    except KeyError as e:
        raise ToolError(f"Missing env variable {e}") from e
    except psycopg.OperationalError as e:
        logger.exception("Database connection failed")
        raise ToolError("Cannot connect to the database") from e
    except (ValueError, DataNotAvailable, DataNotPublished, IngestError) as e:
        raise ToolError(str(e)) from e
    except Exception as e:
        logger.exception("Unexpected error")
        raise ToolError("Unknown error") from e

    result = CheapestPrices(
        start=rstart,
        end=rend,
        average_price=avg,
        day_average=day_average,
    )
    # the same data twice: as text for clients that don't read structured content
    return CallToolResult(
        content=[TextContent(type="text", text=result.model_dump_json())],
        structured_content=result.model_dump(mode="json"),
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
    # force: MCPServer has already set up logging, without it this call does nothing
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)

    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
