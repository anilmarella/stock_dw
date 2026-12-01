import inspect
import logging

import pandas as pd

from .inputs import input_sql, load
from .registry import REGISTRY

log = logging.getLogger("features")


def compute(con, names, as_of, tickers=None, start="1900-01-01", end=None):
    """Features as known on as_of, one row per ticker and day. Returns (df, load_sql, code)."""
    unknown = set(names) - set(REGISTRY)
    if unknown:
        raise ValueError(f"unknown features: {sorted(unknown)}. Known: {sorted(REGISTRY)}")
    feats = [REGISTRY[n] for n in names]
    tickers = [t.upper() for t in tickers] if tickers else None
    end = end or as_of

    needed = {"prices": 0}  # prices give the grid of trading days
    for f in feats:
        for inp, days in f.inputs.items():
            needed[inp] = max(needed.get(inp, 0), days)

    frames, load_sql = {}, {}
    for inp, lookback in needed.items():
        params = {"as_of": pd.Timestamp(as_of).date(), "tickers": tickers, "start": pd.Timestamp(start).date(),
                  "end": pd.Timestamp(end).date(), "lookback": lookback}
        frames[inp] = load(con, inp, params)
        load_sql[inp] = {"sql": input_sql(inp), "params": {k: str(v) for k, v in params.items()}}

    prices = frames["prices"]
    out = pd.DataFrame(index=prices.index)
    for f in feats:
        out[f.name] = f.fn(**{inp: frames[inp] for inp in f.inputs})

    # lookback rows fed the formulas; return only the requested tickers and days
    out = out.reset_index()
    days = pd.to_datetime(out["about_date"])
    keep = (days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end))
    if tickers:
        keep &= out["ticker"].isin(tickers)
    out = out[keep].reset_index(drop=True)
    log.info("computed %d features: %d rows", len(feats), len(out))
    return out, load_sql, {f.name: inspect.getsource(f.fn) for f in feats}
