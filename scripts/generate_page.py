import traceback
import datetime
import os

import pandas as pd
import plotly.express as px
import psycopg
from dotenv import load_dotenv
from entsoe.mappings import Area
from jinja2 import Environment, FileSystemLoader

from src.analyze import compare, consecutive_comparison, get_data, get_over_threshold


def main():
    load_dotenv()

    conninfo = f"dbname=electricity user={os.environ['POSTGRES_USER']} password={os.environ['POSTGRES_PASSWORD']} host={os.environ['POSTGRES_HOST']} port=5432"

    conn = psycopg.connect(conninfo=conninfo)
    cur = conn.cursor()

    environment = Environment(loader=FileSystemLoader("templates/"))
    template = environment.get_template("index.html")

    week_cmp_tpl = environment.get_template("week_cmp.html")

    with open("static/index.html", "w") as file:
        area = Area.FI
        duration = 3 * 4
        date = datetime.date(2026, 7, 11)
        threshold = 25

        try:
            end, factor = consecutive_comparison(cur, area, duration, date)
            factor_vs7d = compare(cur, area, date)
            high_price_periods = get_over_threshold(cur, area, date, threshold)
            data = get_data(cur, area, date)
        except Exception as e:
            print(f"Data is not available for {date.isoformat()}")
            file.write(template.render(data_available=False, address="XXX"))
            traceback.print_exc()
            return
        end = pd.Timestamp(end) + pd.Timedelta(minutes=15)
        end = end.tz_convert(area.tz)
        start = end - pd.Timedelta(minutes=duration * 15)

        if factor_vs7d:
            week_cmp_html = week_cmp_tpl.render(
                week_data_available=True,
                percents_vs7d=100 * abs(factor_vs7d - 1),
                cheaper_vs7d=factor_vs7d < 1,
            )
        else:
            week_cmp_html = week_cmp_tpl.render(week_data_available=False)

        high_price_periods = pd.Series(
            [pd.Timestamp(p[0]).tz_convert(area.tz) for p in high_price_periods]
        )
        high_price_periods = high_price_periods.sort_values()
        groups = (high_price_periods.diff() > pd.Timedelta(minutes=15)).cumsum()
        high_price_periods = high_price_periods.groupby(groups).agg(["min", "max"])
        high_price_periods["max"] = high_price_periods["max"] + pd.Timedelta(minutes=15)

        data["ts"] = data["ts"].dt.tz_convert(area.tz)
        fig = px.bar(data, x="ts", y="price", template="plotly_dark")
        fig.add_vline(x=start)
        fig.add_vline(x=end)

        file.write(
            template.render(
                data_available=True,
                date=date.strftime("%a %-d %b"),
                week_cmp_html=week_cmp_html,
                hours=duration / 4,
                cheapest_3hours=f"{start.strftime('%H:%M')}-{end.strftime('%H:%M')}",
                percents=100 * (factor - 1),
                threshold=threshold,  # euro / 1 MWh
                high_price_periods=", ".join(
                    [
                        f"{start.strftime('%H:%M')}-{end.strftime('%H:%M')}"
                        for _, (start, end) in high_price_periods.iterrows()
                    ]
                ),
                fig=fig.to_html(
                    full_html=False,
                    config=dict(displayModeBar=False),
                    include_plotlyjs="cdn",
                ),
            )
        )


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error:
        traceback.print_exc()
