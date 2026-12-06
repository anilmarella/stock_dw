"""MCP server over the warehouse datasets. Every tool takes as_of, so no look-ahead."""
import inspect
import json
import logging
import os
import re
from dataclasses import asdict
from pathlib import Path

import duckdb
from mcp.server.mcpserver import MCPServer

import engine
import factors
from panels import load

ROOT = Path(__file__).resolve().parents[1]
DB = Path(os.getenv("STOCK_DW_DB", ROOT / "data/warehouse.duckdb"))
SANDBOX = Path(os.getenv("STOCK_DW_SANDBOX", ROOT / "data/sandbox.duckdb"))
MAX_ROWS = 5000

log = logging.getLogger("serving")
mcp = MCPServer(
    "stock_dw",
    instructions=(
        "Point-in-time US stock data (30 stocks + SPY, daily since 2010). "
        "Every tool needs as_of (YYYY-MM-DD) and returns only what was known on that date. "
        "Use today's date for the latest view. Factors are pandas functions; get_factors shows "
        "the SQL that loaded the data and each factor's code. materialize_factors saves a result "
        "as a table in the sandbox database."
    ),
)


def connect():
    # Connect per call so dbt can still write between calls.
    return duckdb.connect(str(DB), read_only=True)


def to_rows(df):
    if len(df) > MAX_ROWS:
        log.warning("result cut to %d of %d rows", MAX_ROWS, len(df))
        df = df.head(MAX_ROWS)
    return json.loads(df.to_json(orient="records", date_format="iso", date_unit="s"))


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
def get_prices(ticker: str, start: str, end: str, as_of: str) -> list[dict]:
    """Daily prices for one ticker from the prices panel, as known on as_of.
    open/high/low/close/volume/dividend_cash are split-adjusted to the share basis on as_of;
    raw_close is the price as printed that day. version_no > 1 means the value was corrected."""
    params = {"as_of": as_of, "tickers": [ticker.upper()], "start": start, "end": end, "lookback": 0}
    with connect() as con:
        df = load(con, "prices", params)
    return to_rows(df.drop(columns="ticker"))


@mcp.tool()
def list_factors() -> list[dict]:
    """Every factor: name, category, description, grain, output columns and types, inputs
    (panel or factor, days of history needed), code."""
    return [
        {"name": f.name, "category": f.category, "description": f.description, "grain": f.grain,
         "columns": {c: str(col.dtype) for c, col in f.schema.to_schema().columns.items()},
         "inputs": [{"type": type(i).__name__, **asdict(i)} for i in f.inputs],
         "code": inspect.getsource(f.fn)}
        for f in factors.REGISTRY.values()
    ]


@mcp.tool()
def get_factors(factor_names: list[str], as_of: str, tickers: list[str] | None = None,
                start: str = "1900-01-01", end: str | None = None) -> dict:
    """Factor values as known on as_of, one column per factor. end defaults to as_of.
    Factors with different grains (per ticker and day vs per day) come back as separate tables.
    Also returns the SQL that loaded the data and the code of every factor that ran."""
    with connect() as con:
        result, load_sql, code = engine.compute(con, factor_names, as_of, tickers, start, end)
    if isinstance(result, dict):
        tables = {n: {"row_count": len(df), "rows": to_rows(df)} for n, df in result.items()}
        return {"tables": tables, "load_sql": load_sql, "factor_code": code}
    return {"row_count": len(result), "rows": to_rows(result), "load_sql": load_sql, "factor_code": code}


@mcp.tool()
def materialize_factors(table: str, factor_names: list[str], as_of: str, tickers: list[str] | None = None,
                        start: str = "1900-01-01", end: str | None = None) -> dict:
    """Compute factors like get_factors and save them as a table in the sandbox database
    (replacing a table of the same name). All factors must share a grain. The request is logged in _manifest."""
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", table):
        raise ValueError("table must be lowercase letters, digits and _")
    with connect() as con:
        df, _, _ = engine.compute(con, factor_names, as_of, tickers, start, end)
    if isinstance(df, dict):
        raise ValueError("factors have different grains; materialize them in separate tables")
    with duckdb.connect(str(SANDBOX)) as sbx:
        sbx.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM df")
        sbx.execute("""
            CREATE TABLE IF NOT EXISTS _manifest (
                table_name VARCHAR, factors VARCHAR[], tickers VARCHAR[], as_of DATE,
                start_date DATE, end_date DATE, row_count BIGINT, created_at TIMESTAMPTZ
            )""")
        sbx.execute("INSERT INTO _manifest VALUES (?, ?, ?, ?, ?, ?, ?, NOW())",
                    [table, factor_names, tickers, as_of, start, end or as_of, len(df)])
    log.info("saved %s: %d rows to %s", table, len(df), SANDBOX)
    return {"table": table, "row_count": len(df), "database": str(SANDBOX)}


@mcp.tool()
def list_materialized() -> list[dict]:
    """Tables saved in the sandbox and how each was made."""
    if not SANDBOX.exists():
        return []
    with duckdb.connect(str(SANDBOX), read_only=True) as sbx:
        return to_rows(sbx.execute("SELECT * FROM _manifest ORDER BY created_at").df())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    log.info("serving %s", DB)
    mcp.run()
