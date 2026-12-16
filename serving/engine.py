"""compute(): panels and factors as known on as_of, in one table.

The request fixes panels, factors, tickers, start, end and as_of. Walking the inputs backwards from start gives
the first day each factor must produce and how early to load each panel; then panels are loaded once, factors
run in dependency order, and the requested panels and factors are trimmed to start..end and joined onto the
most granular grain (per-day values repeat on every ticker).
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


def compute(con, as_of, panel_names=(), factor_names=(), tickers=None, start="1900-01-01", end=None):
    """Returns (dataframe, load_sql, code)."""
    if not panel_names and not factor_names:
        raise ValueError("ask for at least one panel or factor")
    unknown = set(factor_names) - set(REGISTRY)
    if unknown:
        raise ValueError(f"unknown factors: {sorted(unknown)}. Known: {sorted(REGISTRY)}")
    unknown = set(panel_names) - set(SCHEMAS)
    if unknown:
        raise ValueError(f"unknown panels: {sorted(unknown)}. Known: {sorted(SCHEMAS)}")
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
    loads = {(panel, asked): start for panel in panel_names}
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

    # 6. only the requested panels, factors and days, joined onto the most granular grain
    frames = [(p, panels[p, asked], list(SCHEMAS[p].Config.unique)) for p in panel_names]
    frames += [(n, outputs[n, asked], REGISTRY[n].grain) for n in factor_names]
    seen = {}
    for name, df, grain in frames:
        for c in df.columns.difference(grain):
            seen.setdefault(c, []).append(name)
    trimmed = []
    for name, df, grain in frames:
        if "about_date" in df.columns:
            days = pd.to_datetime(df["about_date"])
            df = df[(days >= start) & (days <= end)]
        clash = {c: f"{name}_{c}" for c in df.columns.difference(grain) if len(seen[c]) > 1}
        trimmed.append((df.rename(columns=clash), grain))

    trimmed.sort(key=lambda t: -len(t[1]))
    result, finest = trimmed[0]
    for df, grain in trimmed[1:]:
        if not set(grain) <= set(finest):
            raise ValueError(f"can't join grain {grain} onto {finest}")
        result = result.merge(df, on=grain, how="outer" if grain == finest else "left")
    result = result.sort_values(finest, ignore_index=True)
    log.info("computed panels %s, factors %s (+%d inputs): %d rows", list(panel_names), list(factor_names),
             len(order) - len(factor_names), len(result))

    code = {name: inspect.getsource(REGISTRY[name].fn) for name in dict.fromkeys(n for n, _ in order)}
    return result, load_sql, code
