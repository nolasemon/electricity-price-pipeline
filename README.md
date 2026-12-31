# Electricity price pipeline

Fetches next-day electricity prices for European bidding zones from ENTSO-E, stores them in PostgreSQL, and publishes a static page that answers one question: **when is electricity cheapest tomorrow?**

**Live page:** https://nolasemon.github.io/electricity-prices/

For every bidding zone the page shows the two most recent days in the database, with 15-minute prices, the cheapest consecutive window and the cheapest individual slots for a chosen duration, how the day compares with the previous 7 days, and the periods above a high-price threshold.

## How it works

```
ENTSO-E API ──> ingest.py ──> PostgreSQL ──> generate_stats.py ──> data.json ──> publish.sh ──> static page
                (upsert)                     (SQL analysis)                     (git push)
```

Everything runs in Docker Compose. A scheduler container (supercronic) runs ingest → analysis → publish every hour from 13:15 to 23:15 Brussels time. The page is a single HTML file that reads `data.json`.

## Run it

Needs Docker, an ENTSO-E API key, and a `.env` (see `.env.template`).

```sh
docker compose up -d                # postgres, ingest scheduler, adminer on 127.0.0.1:8080
docker compose up -d --build ingest # after code update
```

Tests need the database running (they create and drop a `test` database):

```sh
docker compose up -d db
uv run pytest
```

## Ask an AI assistant (MCP server)

`scripts/mcp_server.py` is a local [MCP](https://modelcontextprotocol.io) server that lets any LLM application with MCP support query the database. It has one tool, which finds the cheapest consecutive block of a given length inside a time window, e.g. "when should I run a 2-hour wash in Belgium today, between 08:00 and 20:00?". The model only picks the arguments, and the calculation is done in SQL and Python.

The server runs over stdio, so the client starts it. Many clients accept a configuration like this:

```json
{
  "mcpServers": {
    "electricity-prices": {
      "command": "uv",
      "args": ["--directory", "/path/to/this/repo", "run", "-m", "scripts.mcp_server"]
    }
  }
}
```

## Decisions

- **Natural key `(ts, area)`, idempotent upsert on conflict.** Re-running ingest for any day never duplicates rows, so a failed or repeated run is harmless.
- **`timestamptz`, queried by the Brussels market day.** All zones are cleared in one auction for 00:00–24:00 Brussels time. Query bounds are computed in Python, so results don't depend on the database session's timezone.
- **Analysis in SQL with window functions.** Only the result leaves the database. The cheapest window is a rolling sum, computed in one pass.
- **"Not published yet" is a normal state, not an error.** Results appear between 12:55 and 14:20 CET, so a missing day before 14:20 is expected. After 14:20 it is reported as missing.
- **The data holds raw averages, the page does the presentation.** A percentage change is shown only when both prices are positive. With zero or negative prices (common on sunny days) the page shows both prices instead.
- **High-price threshold: a price is "high" if it beats 90% of the area's prices from the previous 30 days.** Each area is judged against its own recent prices, since what counts as expensive differs between countries. The shown day is left out of the comparison, so a sudden spike stands out instead of raising the bar for itself. An area with no history uses the median price of all areas instead.
- **Static page published by `git push`, not a web server.** Nothing to keep running or secure, and it publishes only when the data actually changed.
- **Scheduler inside a container (supercronic), not host cron.** Logs go through Docker, and the image runs on any machine. Supercronic instead of cron because cron drops the environment, so secrets wouldn't reach ingest.

## CI

GitHub Actions, fail-fast, cheap to expensive: lint and format check (ruff) → tests against a throwaway PostgreSQL service container → build the Docker image and smoke-test it (the code imports inside the image, and supercronic accepts the crontab).

## Limitations

- Limited user preferences and nothing is saved.
- Ingest fetches zones one after another (not yet profiled) and does not backfill days it missed.
- The threshold is chosen by the pipeline, not by the user.
- Ingest doesn't check that a fetch is complete, so a page could briefly be built from a partial day.
- Deployment to the server is a manual `git pull` and rebuild.
- No alert set up, failures only show up in the server logs.

## Data and licence

Price data: ENTSO-E Transparency Platform. ENTSO-E owns the data, and this project is not affiliated with ENTSO-E. Contact: see the link on the live page.
