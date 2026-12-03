"""Panels: one dataset as known on as_of, keyed by (ticker, about_date), split-adjusted to as_of.

One SQL file per panel (<name>.sql). Each gets $as_of, $tickers, $start, $end, $lookback.
"""
import logging
from pathlib import Path

import pandas as pd

log = logging.getLogger("panels")

PANEL_DIR = Path(__file__).parent


def panel_sql(name):
    path = PANEL_DIR / f"{name}.sql"
    if not path.exists():
        raise ValueError(f"unknown panel {name!r}: no {path.name} in {PANEL_DIR}")
    return path.read_text()


def load(con, name, params):
    params = {**params, **{k: pd.Timestamp(params[k]).date() for k in ("as_of", "start", "end")}}
    df = con.execute(panel_sql(name), params).df().set_index(["ticker", "about_date"]).sort_index()
    if name == "prices":
        # growth of $1 with dividends reinvested; a return over n days = today / n days ago - 1
        df["tr_index"] = (1 + df["total_return"].fillna(0)).groupby(level="ticker").cumprod()
    log.info("loaded %s: %d rows", name, len(df))
    return df
