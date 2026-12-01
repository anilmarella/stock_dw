import logging
from pathlib import Path

from .helpers import by_ticker

log = logging.getLogger("features")

# Point-in-time loaders: sql/<input>.sql. Each gets $as_of, $tickers, $start, $end, $lookback.
SQL_DIR = Path(__file__).parent / "sql"


def input_sql(name):
    path = SQL_DIR / f"{name}.sql"
    if not path.exists():
        raise ValueError(f"unknown input {name!r}: no {path.name} in {SQL_DIR}")
    return path.read_text()


def load(con, name, params):
    df = con.execute(input_sql(name), params).df()
    if name == "prices":
        df = df.set_index(["ticker", "about_date"]).sort_index()
        # growth of $1 with dividends reinvested; a return over n days = today / n days ago - 1
        df["tr_index"] = by_ticker(1 + df["total_return"].fillna(0)).cumprod()
    log.info("loaded %s: %d rows", name, len(df))
    return df
