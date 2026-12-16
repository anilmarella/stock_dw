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
        "table; plot charts it."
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
def plot(y: str, as_of: str, panels: list[str] | None = None, factors: list[str] | None = None,
         tickers: list[str] | None = None, start: str = "1900-01-01", end: str | None = None,
         compare_as_of: list[str] | None = None) -> Image:
    """Line chart of one column (y) of get_data's result, one line per ticker (one line for per-day factors).
    Takes get_data's arguments. compare_as_of: optional as_of dates to overlay, to show what changed.
    Reads the full result (no row cap) and returns only the image."""
    per_day = y in REGISTRY and "ticker" not in REGISTRY[y].grain
    fig, ax = plt.subplots(figsize=(10, 5))
    for d in compare_as_of or [as_of]:
        df, _, _ = fetch(d, panels, factors, tickers, start, end or as_of)
        if y not in df:
            raise ValueError(f"{y!r} not in result; columns: {list(df.columns)}")
        groups = [(None, df.drop_duplicates("about_date"))] if per_day else df.groupby("ticker")
        for ticker, g in groups:
            label = " ".join(x for x in [ticker, f"as of {d}" if compare_as_of else None] if x)
            ax.plot(g["about_date"], g[y], label=label or y)
        log.info("plot %s as of %s: %d rows", y, d, len(df))
    ax.set_title(y)
    ax.grid(alpha=0.3)
    ax.legend()
    fig.autofmt_xdate()
    PLOTS.mkdir(parents=True, exist_ok=True)
    path = PLOTS / f"{y}_{datetime.now():%Y%m%d_%H%M%S}.png"
    fig.savefig(path, dpi=120, bbox_inches="tight")
    plt.close(fig)
    log.info("saved %s", path)
    return Image(path=path)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    log.info("serving %s", DB)
    mcp.run()
