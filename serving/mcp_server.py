"""MCP server over the warehouse datasets. Every tool takes as_of, so no look-ahead."""
import inspect
import json
import logging
import os
import re
from pathlib import Path

import duckdb
from mcp.server.mcpserver import MCPServer

import features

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
        "Use today's date for the latest view. Features are pandas functions; get_features shows "
        "the SQL that loaded the data and each feature's code. materialize_features saves a result "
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
    """Daily prices for one ticker. adj_close is split-adjusted as someone on as_of would have seen it."""
    return query(
        """
        WITH px AS (
            SELECT prc.*
            FROM datasets.ds_price_daily AS prc
            INNER JOIN datasets.ds_security AS sec ON prc.security_key = sec.security_key
            WHERE sec.ticker = UPPER(?) AND prc.about_date <= CAST(? AS DATE) AND prc.known_as_of <= CAST(? AS DATE)
                AND (prc.known_until IS NULL OR prc.known_until > CAST(? AS DATE))
        ),
        as_of_basis AS (
            SELECT cuml_split_factor AS cuml_split_factor_as_of FROM px ORDER BY about_date DESC LIMIT 1
        )
        SELECT
            px.about_date, px.open, px.high, px.low, px.close, px.volume,
            px.dividend_cash, px.split_factor,
            px.close * px.cuml_split_factor / as_of_basis.cuml_split_factor_as_of AS adj_close,
            px.version_no, px.known_as_of
        FROM px, as_of_basis
        WHERE px.about_date BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
        ORDER BY px.about_date
        """,
        [ticker, as_of, as_of, as_of, start, end],
    )


@mcp.tool()
def list_features() -> list[dict]:
    """Every feature: name, category, description, inputs (dataset -> days of history needed), code."""
    return [
        {"name": f.name, "category": f.category, "description": f.description, "inputs": f.inputs,
         "code": inspect.getsource(f.fn)}
        for f in features.REGISTRY.values()
    ]


@mcp.tool()
def get_features(names: list[str], as_of: str, tickers: list[str] | None = None,
                 start: str = "1900-01-01", end: str | None = None) -> dict:
    """Feature values (one row per ticker and day, one column per feature) as known on as_of.
    end defaults to as_of. Also returns the SQL that loaded the data and each feature's code."""
    with connect() as con:
        df, load_sql, code = features.compute(con, names, as_of, tickers, start, end)
    return {"row_count": len(df), "rows": to_rows(df), "load_sql": load_sql, "feature_code": code}


@mcp.tool()
def materialize_features(table: str, names: list[str], as_of: str, tickers: list[str] | None = None,
                         start: str = "1900-01-01", end: str | None = None) -> dict:
    """Compute features like get_features and save them as a table in the sandbox database
    (replacing a table of the same name). The request is logged in the _manifest table."""
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", table):
        raise ValueError("table must be lowercase letters, digits and _")
    with connect() as con:
        df, _, _ = features.compute(con, names, as_of, tickers, start, end)
    with duckdb.connect(str(SANDBOX)) as sbx:
        sbx.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM df")
        sbx.execute("""
            CREATE TABLE IF NOT EXISTS _manifest (
                table_name VARCHAR, features VARCHAR[], tickers VARCHAR[], as_of DATE,
                start_date DATE, end_date DATE, row_count BIGINT, created_at TIMESTAMPTZ
            )""")
        sbx.execute("INSERT INTO _manifest VALUES (?, ?, ?, ?, ?, ?, ?, NOW())",
                    [table, names, tickers, as_of, start, end or as_of, len(df)])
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
