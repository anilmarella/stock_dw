"""compute(): load the panels the factors need, run the factors, trim to the asked-for rows."""
import inspect
import logging

import pandas as pd

from factors import REGISTRY
from panels import load, panel_sql

log = logging.getLogger("engine")


def compute(con, names, as_of, tickers=None, start="1900-01-01", end=None):
    """Factors as known on as_of, one row per ticker and day. Returns (df, load_sql, code)."""
    unknown = set(names) - set(REGISTRY)
    if unknown:
        raise ValueError(f"unknown factors: {sorted(unknown)}. Known: {sorted(REGISTRY)}")
    chosen = [REGISTRY[n] for n in names]
    tickers = [t.upper() for t in tickers] if tickers else None
    end = end or as_of

    # one load per (panel, tickers), with the most history any factor needs from it
    def key(spec):
        return spec["panel"], tuple(spec["tickers"] or tickers or ())

    grid = ("prices", tuple(tickers or ()))  # the requested tickers' trading days are the output rows
    needed = {grid: 0}
    for f in chosen:
        for spec in f.panels.values():
            needed[key(spec)] = max(needed.get(key(spec), 0), spec["days"])

    frames, load_sql = {}, {}
    for (panel, panel_tickers), lookback in needed.items():
        params = {"as_of": as_of, "tickers": list(panel_tickers) or None, "start": start, "end": end,
                  "lookback": lookback}
        frames[panel, panel_tickers] = load(con, panel, params)
        pinned = panel_tickers != tuple(tickers or ())
        label = f"{panel}[{','.join(panel_tickers)}]" if pinned else panel
        load_sql[label] = {"sql": panel_sql(panel), "params": {k: str(v) for k, v in params.items()}}

    out = pd.DataFrame(index=frames[grid].index)
    for f in chosen:
        out[f.name] = f.fn(**{arg: frames[key(spec)] for arg, spec in f.panels.items()})

    # lookback rows fed the formulas; return only the requested tickers and days
    out = out.reset_index()
    days = pd.to_datetime(out["about_date"])
    keep = (days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end))
    if tickers:
        keep &= out["ticker"].isin(tickers)
    out = out[keep].reset_index(drop=True)
    log.info("computed %d factors: %d rows", len(chosen), len(out))
    return out, load_sql, {f.name: inspect.getsource(f.fn) for f in chosen}
