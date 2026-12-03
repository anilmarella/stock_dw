"""SKETCH of the proposed factor style. Not imported or registered; the engine and registry don't support it yet.

A factor is an independent function:
- inputs: a list of what it reads.
    PanelInput("prices", lookback_days=7)          the prices panel, from 7 days before my first day
    PanelInput("prices", lookback_days=380, tickers=["SPY"], arg="spy")   always SPY, passed as `spy`
    FactorInput("pe_ratio", lookback_days=380)     another factor's output, from 380 days before my first day
  lookback_days are calendar days (1 year of trading days ~ 380 calendar days).
- Each input arrives as a plain dataframe (argument named `arg`, default the input's name),
  already limited to what was known on as_of.
- grain: the key columns of the rows it returns, e.g. ["ticker", "about_date"] or just ["about_date"].
- It returns a dataframe: the grain columns + one value column named after the factor.

The tool call fixes tickers, start, end and as_of. Before running anything, the engine walks the inputs
backwards from start to find how early to load each panel, e.g. for pe_zscore_252d from 2024-01-01:
    pe_zscore_252d needs pe_ratio from 2024-01-01 - 380 days = 2022-12-17
    pe_ratio needs prices, earnings from 2022-12-17 - 7 days  = 2022-12-10
It loads the panels from 2022-12-10, runs pe_ratio, then pe_zscore_252d, and returns only 2024-01-01 onward.
"""
from dataclasses import dataclass

import numpy as np

from .registry import factor


# ---- these two would live in registry.py ----

@dataclass
class PanelInput:
    """Read a panel (serving/panels/<name>.sql)."""
    name: str
    lookback_days: int  # calendar days needed before this factor's first output day
    tickers: list[str] | None = None  # fixed tickers; None = the tickers in the request
    arg: str | None = None  # argument name in the function; None = name


@dataclass
class FactorInput:
    """Read another factor's output."""
    name: str
    lookback_days: int
    arg: str | None = None


TICKER_DAY = ["ticker", "about_date"]


# ---------- momentum ----------

@factor(
    category="momentum",
    description="Return from 12 months ago to 1 month ago, dividends included (classic 12-1 momentum).",
    grain=TICKER_DAY,
    inputs=[PanelInput("prices", lookback_days=380)],
)
def mom_12_1(prices):
    df = prices.sort_values(TICKER_DAY).copy()
    by_stock = df.groupby("ticker")
    daily_return = (df["close"] + df["dividend_cash"]) / by_stock["close"].shift(1) - 1
    # what $1 is worth over time with dividends reinvested; return between two days = later / earlier - 1
    df["value"] = (1 + daily_return.fillna(0)).groupby(df["ticker"]).cumprod()
    value = df.groupby("ticker")["value"]
    df["mom_12_1"] = value.shift(21) / value.shift(252) - 1
    return df[TICKER_DAY + ["mom_12_1"]]


@factor(
    category="momentum",
    description="Last month's return, dividends included (short-term reversal: recent winners tend to dip).",
    grain=TICKER_DAY,
    inputs=[PanelInput("prices", lookback_days=40)],
)
def ret_21d(prices):
    df = prices.sort_values(TICKER_DAY).copy()
    daily_return = (df["close"] + df["dividend_cash"]) / df.groupby("ticker")["close"].shift(1) - 1
    df["value"] = (1 + daily_return.fillna(0)).groupby(df["ticker"]).cumprod()
    df["ret_21d"] = df["value"] / df.groupby("ticker")["value"].shift(21) - 1
    return df[TICKER_DAY + ["ret_21d"]]


# ---------- volatility ----------

@factor(
    category="volatility",
    description="Annualised volatility of daily returns over 3 months.",
    grain=TICKER_DAY,
    inputs=[PanelInput("prices", lookback_days=100)],
)
def vol_63d(prices):
    df = prices.sort_values(TICKER_DAY).copy()
    df["daily_return"] = (df["close"] + df["dividend_cash"]) / df.groupby("ticker")["close"].shift(1) - 1
    daily_vol = df.groupby("ticker")["daily_return"].transform(lambda s: s.rolling(63).std())
    df["vol_63d"] = daily_vol * np.sqrt(252)
    return df[TICKER_DAY + ["vol_63d"]]


@factor(
    category="volatility",
    description="How much the stock moves when SPY moves 1%, over 1 year.",
    grain=TICKER_DAY,
    inputs=[
        PanelInput("prices", lookback_days=380),
        PanelInput("prices", lookback_days=380, tickers=["SPY"], arg="spy"),
    ],
)
def beta_252d(prices, spy):
    def with_daily_return(p):
        p = p.sort_values(TICKER_DAY).copy()
        p["daily_return"] = (p["close"] + p["dividend_cash"]) / p.groupby("ticker")["close"].shift(1) - 1
        return p

    stocks = with_daily_return(prices)
    market = with_daily_return(spy)[["about_date", "daily_return"]].rename(columns={"daily_return": "market"})
    df = stocks.merge(market, on="about_date", how="left").sort_values(TICKER_DAY)

    window = df.groupby("ticker")
    cov = window.apply(lambda g: g["daily_return"].rolling(252).cov(g["market"])).reset_index(level=0, drop=True)
    var = window["market"].transform(lambda s: s.rolling(252).var())
    df["beta_252d"] = cov / var  # covariance with the market / variance of the market
    return df[TICKER_DAY + ["beta_252d"]]


# ---------- value ----------

@factor(
    category="value",
    description="Price / trailing 12-month EPS known that day. Empty when EPS is zero or negative.",
    grain=TICKER_DAY,
    inputs=[
        PanelInput("prices", lookback_days=7),
        PanelInput("earnings", lookback_days=7),
    ],
)
def pe_ratio(prices, earnings):
    df = prices.merge(earnings, on=TICKER_DAY, how="left")
    df["pe_ratio"] = (df["close"] / df["eps_ttm"]).where(df["eps_ttm"] > 0)
    return df[TICKER_DAY + ["pe_ratio"]]


@factor(
    category="value",
    description="Trailing 12-month EPS known that day / price (inverse P/E, works with losses).",
    grain=TICKER_DAY,
    inputs=[
        PanelInput("prices", lookback_days=7),
        PanelInput("earnings", lookback_days=7),
    ],
)
def earnings_yield(prices, earnings):
    df = prices.merge(earnings, on=TICKER_DAY, how="left")
    df["earnings_yield"] = df["eps_ttm"] / df["close"]
    return df[TICKER_DAY + ["earnings_yield"]]


# ---------- liquidity ----------

@factor(
    category="liquidity",
    description="Average dollars traded per day over 1 month.",
    grain=TICKER_DAY,
    inputs=[PanelInput("prices", lookback_days=40)],
)
def avg_dollar_volume_21d(prices):
    df = prices.sort_values(TICKER_DAY).copy()
    df["dollars"] = df["close"] * df["volume"]
    df["avg_dollar_volume_21d"] = df.groupby("ticker")["dollars"].transform(lambda s: s.rolling(21).mean())
    return df[TICKER_DAY + ["avg_dollar_volume_21d"]]


# ---------- built from other factors ----------

@factor(
    category="value",
    description="How expensive the stock is vs its own last year: (P/E - 1-year average P/E) / 1-year std.",
    grain=TICKER_DAY,
    inputs=[FactorInput("pe_ratio", lookback_days=380)],
)
def pe_zscore_252d(pe_ratio):
    df = pe_ratio.sort_values(TICKER_DAY).copy()
    window = df.groupby("ticker")["pe_ratio"]
    mean = window.transform(lambda s: s.rolling(252).mean())
    std = window.transform(lambda s: s.rolling(252).std())
    df["pe_zscore_252d"] = (df["pe_ratio"] - mean) / std
    return df[TICKER_DAY + ["pe_zscore_252d"]]


@factor(
    category="composite",
    description="Value + momentum: average of each stock's daily percentile rank on earnings yield and 12-1 momentum.",
    grain=TICKER_DAY,
    inputs=[
        FactorInput("earnings_yield", lookback_days=0),
        FactorInput("mom_12_1", lookback_days=0),
    ],
)
def value_momentum(earnings_yield, mom_12_1):
    df = earnings_yield.merge(mom_12_1, on=TICKER_DAY)
    by_day = df.groupby("about_date")
    df["value_momentum"] = (by_day["earnings_yield"].rank(pct=True) + by_day["mom_12_1"].rank(pct=True)) / 2
    return df[TICKER_DAY + ["value_momentum"]]


@factor(
    category="market",
    description="Median P/E across all stocks each day (how expensive the market is).",
    grain=["about_date"],  # one row per day, not per stock
    inputs=[FactorInput("pe_ratio", lookback_days=0)],
)
def market_median_pe(pe_ratio):
    df = pe_ratio.groupby("about_date", as_index=False)["pe_ratio"].median()
    return df.rename(columns={"pe_ratio": "market_median_pe"})
