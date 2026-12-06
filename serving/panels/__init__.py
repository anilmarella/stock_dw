"""Panels: one dataset as known on as_of, keyed by (ticker, about_date), split-adjusted to as_of.

One SQL file per panel (<name>.sql) and a schema class here with the same name, checked on every load.
Each SQL gets $as_of, $tickers, $start, $end, $lookback.
"""
import logging
from pathlib import Path

import pandas as pd
import pandera.pandas as pa
from pandera.typing import Series

log = logging.getLogger("panels")

PANEL_DIR = Path(__file__).parent


class Prices(pa.DataFrameModel):
    ticker: Series[str]
    about_date: Series[pa.DateTime]
    open: Series[float] = pa.Field(nullable=True)
    high: Series[float] = pa.Field(nullable=True)
    low: Series[float] = pa.Field(nullable=True)
    close: Series[float]
    volume: Series[float] = pa.Field(nullable=True)
    dividend_cash: Series[float]
    raw_close: Series[float]
    version_no: Series[int]
    known_as_of: Series[pa.DateTime]

    class Config:
        unique = ["ticker", "about_date"]
        strict = True


class Earnings(pa.DataFrameModel):
    ticker: Series[str]
    about_date: Series[pa.DateTime]
    eps_last_quarter: Series[float] = pa.Field(nullable=True)
    eps_ttm: Series[float] = pa.Field(nullable=True)
    eps_annual: Series[float] = pa.Field(nullable=True)
    last_quarter_end: Series[pa.DateTime] = pa.Field(nullable=True)
    last_fiscal_year_end: Series[pa.DateTime] = pa.Field(nullable=True)
    known_as_of: Series[pa.DateTime]

    class Config:
        unique = ["ticker", "about_date"]
        strict = True


SCHEMAS = {"prices": Prices, "earnings": Earnings}


def panel_names():
    return sorted(p.stem for p in PANEL_DIR.glob("*.sql"))


def panel_sql(name):
    path = PANEL_DIR / f"{name}.sql"
    if not path.exists():
        raise ValueError(f"unknown panel {name!r}: no {path.name} in {PANEL_DIR}")
    return path.read_text()


def load(con, name, params):
    sql = panel_sql(name)
    params = {**params, **{k: pd.Timestamp(params[k]).date() for k in ("as_of", "start", "end")}}
    params = {k: v for k, v in params.items() if f"${k}" in sql}  # DuckDB rejects unused ones
    df = con.execute(sql, params).df().sort_values(["ticker", "about_date"], ignore_index=True)
    log.info("loaded %s: %d rows", name, len(df))
    return SCHEMAS[name].validate(df)
