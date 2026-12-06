"""compute(): run the requested factors and the factors they read, on panels loaded as known on as_of.

The request fixes tickers, start, end and as_of. Walking the inputs backwards from start gives the first day
each factor must produce and how early to load each panel; then panels are loaded once, factors run in
dependency order, and only the requested factors and days are returned.
"""
import inspect
import logging

import pandas as pd

from factors import REGISTRY
from factors.registry import FactorInput, PanelInput
from panels import SCHEMAS, load, panel_names, panel_sql

log = logging.getLogger("engine")

clash = set(REGISTRY) & set(panel_names())
if clash:
    raise ValueError(f"factor names clash with panel names: {sorted(clash)}")

# each parameter's type must be the schema of what it's given
for f in REGISTRY.values():
    for inp in f.inputs:
        param = inp.param or inp.name
        if isinstance(inp, PanelInput):
            given = SCHEMAS.get(inp.name)
        else:
            given = REGISTRY[inp.name].schema if inp.name in REGISTRY else None
        if given is None:
            raise ValueError(f"{f.name}: unknown input {inp.name!r}")
        if f.input_schemas.get(param) is not given:
            raise TypeError(f"{f.name}: parameter {param} must be typed DataFrame[{given.__name__}]")


def compute(con, factor_names, as_of, tickers=None, start="1900-01-01", end=None):
    """Returns (result, load_sql, code). result is one dataframe when all requested factors share a grain,
    else {factor: dataframe}."""
    unknown = set(factor_names) - set(REGISTRY)
    if unknown:
        raise ValueError(f"unknown factors: {sorted(unknown)}. Known: {sorted(REGISTRY)}")
    asked = tuple(sorted(t.upper() for t in tickers)) if tickers else ()  # () = all tickers
    start, end = pd.Timestamp(start), pd.Timestamp(end or as_of)

    def tickers_for(inp, current):
        return tuple(sorted(inp.tickers)) if inp.tickers else current

    # 1. which (factor, tickers) must run, each after the factors it reads
    order, done = [], set()

    def visit(node, path):
        if node in path:
            raise ValueError(f"factors read each other in a loop: {' -> '.join(n for n, _ in path + [node])}")
        if node in done:
            return
        name, tks = node
        if name not in REGISTRY:
            raise ValueError(f"unknown factor input {name!r}")
        for inp in REGISTRY[name].inputs:
            if isinstance(inp, FactorInput):
                visit((inp.name, tickers_for(inp, tks)), path + [node])
        done.add(node)
        order.append(node)

    for name in factor_names:
        visit((name, asked), [])

    # 2. backwards: the first day each factor must produce
    first_day = {(name, asked): start for name in factor_names}
    for node in reversed(order):
        for inp in REGISTRY[node[0]].inputs:
            if isinstance(inp, FactorInput):
                child = (inp.name, tickers_for(inp, node[1]))
                need = first_day[node] - pd.Timedelta(days=inp.lookback_days)
                first_day[child] = min(first_day.get(child, need), need)

    # 3. each panel once per tickers, from the earliest day anyone needs
    loads = {}
    for node in order:
        for inp in REGISTRY[node[0]].inputs:
            if isinstance(inp, PanelInput):
                key = (inp.name, tickers_for(inp, node[1]))
                need = first_day[node] - pd.Timedelta(days=inp.lookback_days)
                loads[key] = min(loads.get(key, need), need)

    # 4. load panels as known on as_of
    panels, load_sql = {}, {}
    for (panel, tks), load_from in loads.items():
        params = {"as_of": as_of, "tickers": list(tks) or None, "start": load_from, "end": end, "lookback": 0}
        panels[panel, tks] = load(con, panel, params)
        label = f"{panel}[{','.join(tks)}]" if tks != asked else panel
        load_sql[label] = {"sql": panel_sql(panel), "params": {k: str(v) for k, v in params.items()}}

    # 5. forwards: run each factor on its inputs
    outputs = {}
    for node in order:
        f = REGISTRY[node[0]]
        args = {}
        for inp in f.inputs:
            source = panels if isinstance(inp, PanelInput) else outputs
            args[inp.param or inp.name] = source[inp.name, tickers_for(inp, node[1])]
        outputs[node] = f.schema.validate(f.fn(**args).reset_index(drop=True))

    # 6. only the requested factors and days
    result = {}
    for name in factor_names:
        out = outputs[name, asked]
        if "about_date" in out.columns:
            days = pd.to_datetime(out["about_date"])
            out = out[(days >= start) & (days <= end)]
        result[name] = out.reset_index(drop=True)
    log.info("computed %s (+%d inputs): %s rows", list(factor_names), len(order) - len(factor_names),
             {n: len(df) for n, df in result.items()})

    code = {name: inspect.getsource(REGISTRY[name].fn) for name in dict.fromkeys(n for n, _ in order)}
    grains = {tuple(REGISTRY[n].grain) for n in factor_names}
    if len(grains) == 1:
        grain = list(grains.pop())
        frames = iter(result.values())
        merged = next(frames)
        for df in frames:
            merged = merged.merge(df, on=grain, how="outer")
        return merged.sort_values(grain, ignore_index=True), load_sql, code
    return result, load_sql, code
