import logging
from pathlib import Path

import pandas as pd

from .helpers import by_ticker

log = logging.getLogger("features")

# Panels: one dataset as known on as_of, keyed by (ticker, about_date), split-adjusted to as_of.
# One file per panel in panels/<name>.sql. Each gets $as_of, $tickers, $start, $end, $lookback.
PANEL_DIR = Path(__file__).parent / "panels"


def panel_sql(name):
    path = PANEL_DIR / f"{name}.sql"
    if not path.exists():
        raise ValueError(f"unknown panel {name!r}: no {path.name} in {PANEL_DIR}")
    return path.read_text()


def load(con, name, params):
    params = {**params, **{k: pd.Timestamp(params[k]).date() for k in ("as_of", "start", "end")}}
    df = con.execute(panel_sql(name), params).df()
    if name == "prices":
        df = df.set_index(["ticker", "about_date"]).sort_index()
        # growth of $1 with dividends reinvested; a return over n days = today / n days ago - 1
        df["tr_index"] = by_ticker(1 + df["total_return"].fillna(0)).cumprod()
    log.info("loaded %s: %d rows", name, len(df))
    return df
