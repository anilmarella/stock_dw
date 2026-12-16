"""MCP server over the warehouse datasets. Every tool takes as_of, so no look-ahead."""
import inspect
import json
import logging
import os
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import duckdb
import matplotlib
import pandas as pd
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.utilities.types import Image

import engine
from factors import REGISTRY
from panels import SCHEMAS, panel_sql

ROOT = Path(__file__).resolve().parents[1]
DB = Path(os.getenv("STOCK_DW_DB", ROOT / "data/warehouse.duckdb"))
SANDBOX = Path(os.getenv("STOCK_DW_SANDBOX", ROOT / "data/sandbox.duckdb"))
PLOTS = ROOT / "data/plots"
MAX_ROWS = 5000

log = logging.getLogger("serving")
mcp = MCPServer(
    "stock_dw",
    instructions=(
        "Point-in-time US stock data, daily since 2010; list_securities shows which stocks. "
        "Every data tool needs as_of (YYYY-MM-DD) and returns only what was known on that date. "
        "Use today's date for the latest view. Panels are datasets as known on as_of (list_panels); "
        "factors are pandas functions on them (list_factors). get_data returns any panels and factors "
        "in one table with the SQL and code that made it; materialize saves the same as a sandbox "
        "table; plot charts it with your matplotlib code and returns exact values."
    ),
)


def connect():
    # Connect per call so dbt can still write between calls.
    return duckdb.connect(str(DB), read_only=True)


def to_rows(df):
    if len(df) > MAX_ROWS:
        log.warning("result cut to %d of %d rows", MAX_ROWS, len(df))
    return json.loads(df.head(MAX_ROWS).to_json(orient="records", date_format="iso", date_unit="s"))


def fetch(as_of, panels=None, factors=None, tickers=None, start="1900-01-01", end=None):
    """The one data path: panels and factors as known on as_of, joined in one table. No row cap."""
    with connect() as con:
        return engine.compute(con, as_of, panels or [], factors or [], tickers, start, end)


def query(sql, params):
    with connect() as con:
        return to_rows(con.execute(sql, params).df())


@mcp.tool()
def list_securities(as_of: str) -> list[dict]:
    """Securities with price data known on as_of."""
    return query(
        """
        SELECT sec.ticker, sec.name, sec.cik, MIN(prc.about_date) AS data_available_from
        FROM datasets.ds_security AS sec
        INNER JOIN datasets.ds_price_daily AS prc ON sec.security_key = prc.security_key
        WHERE prc.known_as_of <= CAST(? AS DATE)
        GROUP BY ALL
        ORDER BY sec.ticker
        """,
        [as_of],
    )


@mcp.tool()
def list_panels() -> list[dict]:
    """Every panel (a dataset as known on as_of, split-adjusted to the share basis on as_of):
    name, grain, columns and types, SQL."""
    return [
        {"name": n, "grain": list(m.Config.unique),
         "columns": {c: str(col.dtype) for c, col in m.to_schema().columns.items()},
         "sql": panel_sql(n)}
        for n, m in SCHEMAS.items()
    ]


@mcp.tool()
def list_factors() -> list[dict]:
    """Every factor: name, category, description, grain, output columns and types, inputs
    (panel or factor, days of history needed), code."""
    return [
        {"name": f.name, "category": f.category, "description": f.description, "grain": f.grain,
         "columns": {c: str(col.dtype) for c, col in f.schema.to_schema().columns.items()},
         "inputs": [{"type": type(i).__name__, **asdict(i)} for i in f.inputs],
         "code": inspect.getsource(f.fn)}
        for f in REGISTRY.values()
    ]


@mcp.tool()
def get_data(as_of: str, panels: list[str] | None = None, factors: list[str] | None = None,
             tickers: list[str] | None = None, start: str = "1900-01-01", end: str | None = None) -> dict:
    """Panels and factors as known on as_of, in one table keyed by ticker and day. end defaults to as_of.
    Per-day factors repeat on every ticker. A column found in two panels is prefixed with its panel name.
    In prices, raw_close is the price as printed that day and version_no > 1 means a corrected value.
    Also returns the SQL that loaded the panels and the code of every factor that ran."""
    df, load_sql, code = fetch(as_of, panels, factors, tickers, start, end)
    return {"row_count": len(df), "truncated": len(df) > MAX_ROWS, "rows": to_rows(df),
            "load_sql": load_sql, "factor_code": code}


@mcp.tool()
def materialize(table: str, as_of: str, panels: list[str] | None = None, factors: list[str] | None = None,
                tickers: list[str] | None = None, start: str = "1900-01-01", end: str | None = None) -> dict:
    """Get data like get_data and save it as a table in the sandbox database (replacing a table of the
    same name). The request is logged in _manifest."""
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", table):
        raise ValueError("table must be lowercase letters, digits and _")
    df, _, _ = fetch(as_of, panels, factors, tickers, start, end)
    with duckdb.connect(str(SANDBOX)) as sbx:
        sbx.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM df")
        sbx.execute("""
            CREATE TABLE IF NOT EXISTS _manifest (
                table_name VARCHAR, factors VARCHAR[], tickers VARCHAR[], as_of DATE,
                start_date DATE, end_date DATE, row_count BIGINT, created_at TIMESTAMPTZ
            )""")
        sbx.execute("ALTER TABLE _manifest ADD COLUMN IF NOT EXISTS panels VARCHAR[]")
        sbx.execute("""
            INSERT INTO _manifest (table_name, panels, factors, tickers, as_of, start_date, end_date, row_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, NOW())""",
                    [table, panels, factors, tickers, as_of, start, end or as_of, len(df)])
    log.info("saved %s: %d rows to %s", table, len(df), SANDBOX)
    return {"table": table, "row_count": len(df), "database": str(SANDBOX)}


@mcp.tool()
def list_materialized() -> list[dict]:
    """Tables saved in the sandbox and how each was made."""
    if not SANDBOX.exists():
        return []
    with duckdb.connect(str(SANDBOX), read_only=True) as sbx:
        return to_rows(sbx.execute("SELECT * FROM _manifest ORDER BY created_at").df())


@mcp.tool()
def plot(code: str, as_of: str, panels: list[str] | None = None, factors: list[str] | None = None,
         tickers: list[str] | None = None, start: str = "1900-01-01", end: str | None = None,
         compare_as_of: list[str] | None = None) -> list[Image | str]:
    """Chart get_data's result with your own matplotlib code. Takes get_data's arguments plus code.
    code runs with df (the full result, no row cap), pd, plt, fig and ax (one axes, 10x5) defined;
    draw on ax or replace fig. compare_as_of: fetch once per as_of date and stack the results,
    with an as_of column to tell them apart.
    Returns the image and, for each numeric column named in code, the dates its value changed
    (or its range, if it changes often), so you can quote exact numbers."""
    dates = compare_as_of or [as_of]
    frames = [fetch(d, panels, factors, tickers, start, end or as_of)[0].assign(as_of=pd.Timestamp(d))
              for d in dates]
    df = pd.concat(frames, ignore_index=True)
    if not compare_as_of:
        df = df.drop(columns="as_of")
    fig, ax = plt.subplots(figsize=(10, 5))
    env = {"df": df, "pd": pd, "plt": plt, "fig": fig, "ax": ax}
    try:
        exec(code, env)
    except Exception as e:
        plt.close("all")
        log.warning("plot code failed: %s", e)
        raise ValueError(f"plot code failed: {type(e).__name__}: {e}; columns: {list(df.columns)}")
    fig = plt.gcf()
    PLOTS.mkdir(parents=True, exist_ok=True)
    path = PLOTS / f"plot_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
    fig.savefig(path, dpi=120, bbox_inches="tight")
    plt.close("all")
    log.info("plot: %d rows, saved %s", len(df), path)
    return [Image(path=path), summarize(df, code)]


def summarize(df, code):
    keys = [c for c in ("ticker", "as_of") if c in df]
    lines = []
    for col in df.select_dtypes("number").columns:
        if not re.search(rf"\b{col}\b", code):
            continue
        for key, g in (df.groupby(keys) if keys else [((), df)]):
            name = " ".join(str(k.date() if isinstance(k, pd.Timestamp) else k) for k in key)
            g = g.dropna(subset=[col])
            steps = g[g[col].ne(g[col].shift())]
            if len(steps) <= 12:
                vals = ", ".join(f"{v:.4g} from {d:%Y-%m-%d}" for d, v in zip(steps["about_date"], steps[col]))
            else:
                vals = (f"{len(g)} days, first {g[col].iloc[0]:.4g}, last {g[col].iloc[-1]:.4g}, "
                        f"min {g[col].min():.4g}, max {g[col].max():.4g}")
            lines.append(f"{col} {name}: {vals}".replace("  ", " "))
    return "\n".join(lines) or "no numeric columns named in code"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    log.info("serving %s", DB)
    mcp.run()
