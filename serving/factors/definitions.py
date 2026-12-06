"""Factor definitions: add new factors here.

A factor is an independent function:
- inputs: a list of what it reads.
    PanelInput("prices", lookback_days=7)          the prices panel, with 7 days of history before each output day
    PanelInput("prices", lookback_days=380, tickers=["SPY"], param="spy")   always SPY, passed as `spy`
    FactorInput("ret_1d", lookback_days=40)        another factor's output, with 40 days of history
  lookback_days are calendar days of history each output day needs (1 year of trading days ~ 380).
- Each input arrives as a plain dataframe holding only what was known on as_of.
  Panels (serving/panels/<name>.sql), keyed by ticker, about_date:
    prices    open, high, low, close, volume, dividend_cash (split-adjusted to as_of), raw_close, version_no,
              known_as_of
    earnings  eps_last_quarter, eps_ttm (last 4 quarters), eps_annual (last fiscal year), last_quarter_end,
              last_fiscal_year_end, known_as_of (filing they came from)
  A factor input has that factor's grain columns + its value column.
- Its types say what goes in and what comes out: def ret_21d(ret_1d: DataFrame[Ret1d]) -> DataFrame[Ret21d].
  The return schema holds the grain (key columns, from TickerDay or Day) + one column named after the factor.
  The engine checks every result against it: column names, types, no duplicate keys, no empty keys.
- Factors comparing stocks (ranks, medians) only see the tickers in the request.
- Changing a formula means a new name (vol_63d_v2).
"""
import numpy as np
import pandera.pandas as pa
from pandera.typing import DataFrame, Series

from panels import Earnings, Prices

from .registry import FactorInput, PanelInput, factor


## Common dataframe models

class TickerDay(pa.DataFrameModel):
    """One row per ticker and day."""
    ticker: Series[str]
    about_date: Series[pa.DateTime]

    class Config:
        unique = ["ticker", "about_date"]  # the grain
        strict = True  # no extra columns


class Day(pa.DataFrameModel):
    """One row per day."""
    about_date: Series[pa.DateTime]

    class Config:
        unique = ["about_date"]
        strict = True


# ---------- return ----------

class Ret1d(TickerDay):
    ret_1d: Series[float] = pa.Field(nullable=True)


@factor(
    category="return",
    description="Daily return, dividends included (0.01 = +1%). The base for the other return factors.",
    inputs=[PanelInput("prices", lookback_days=7)],
)
def ret_1d(prices: DataFrame[Prices]) -> DataFrame[Ret1d]:
    df = prices.sort_values(["ticker", "about_date"]).copy()
    prev_close = df.groupby("ticker")["close"].shift(1)
    df["ret_1d"] = (df["close"] + df["dividend_cash"]) / prev_close - 1
    return df[["ticker", "about_date", "ret_1d"]]


# ---------- momentum ----------

class Ret21d(TickerDay):
    ret_21d: Series[float] = pa.Field(nullable=True)


@factor(
    category="momentum",
    description="Last month's return, dividends included (short-term reversal: recent winners tend to dip).",
    inputs=[FactorInput("ret_1d", lookback_days=40)],
)
def ret_21d(ret_1d: DataFrame[Ret1d]) -> DataFrame[Ret21d]:
    df = ret_1d.sort_values(["ticker", "about_date"]).copy()
    # compound 21 daily returns: (1 + r1) x (1 + r2) x ... - 1
    growth = (1 + df["ret_1d"]).groupby(df["ticker"]).transform(lambda s: s.rolling(21).apply(np.prod, raw=True))
    df["ret_21d"] = growth - 1
    return df[["ticker", "about_date", "ret_21d"]]


class Mom121(TickerDay):
    mom_12_1: Series[float] = pa.Field(nullable=True)


@factor(
    category="momentum",
    description="Return from 12 months ago to 1 month ago, dividends included (classic 12-1 momentum).",
    inputs=[FactorInput("ret_1d", lookback_days=380)],
)
def mom_12_1(ret_1d: DataFrame[Ret1d]) -> DataFrame[Mom121]:
    df = ret_1d.sort_values(["ticker", "about_date"]).copy()
    # compound the 231 daily returns that end 21 trading days ago
    growth = (1 + df["ret_1d"]).groupby(df["ticker"]).transform(
        lambda s: s.rolling(231).apply(np.prod, raw=True).shift(21)
    )
    df["mom_12_1"] = growth - 1
    return df[["ticker", "about_date", "mom_12_1"]]


# ---------- volatility ----------

class Vol63d(TickerDay):
    vol_63d: Series[float] = pa.Field(nullable=True)


@factor(
    category="volatility",
    description="Annualised volatility of daily returns over 3 months.",
    inputs=[FactorInput("ret_1d", lookback_days=100)],
)
def vol_63d(ret_1d: DataFrame[Ret1d]) -> DataFrame[Vol63d]:
    df = ret_1d.sort_values(["ticker", "about_date"]).copy()
    df["vol_63d"] = df.groupby("ticker")["ret_1d"].transform(lambda s: s.rolling(63).std()) * np.sqrt(252)
    return df[["ticker", "about_date", "vol_63d"]]


class Beta252d(TickerDay):
    beta_252d: Series[float] = pa.Field(nullable=True)


@factor(
    category="volatility",
    description="How much the stock moves when SPY moves 1%, over 1 year.",
    inputs=[
        FactorInput("ret_1d", lookback_days=380),
        FactorInput("ret_1d", lookback_days=380, tickers=["SPY"], param="spy"),
    ],
)
def beta_252d(ret_1d: DataFrame[Ret1d], spy: DataFrame[Ret1d]) -> DataFrame[Beta252d]:
    market = spy[["about_date", "ret_1d"]].rename(columns={"ret_1d": "market"})
    df = ret_1d.merge(market, on="about_date", how="left").sort_values(["ticker", "about_date"])
    both_known = df["ret_1d"].notna() & df["market"].notna()
    df["stock"], df["market"] = df["ret_1d"].where(both_known), df["market"].where(both_known)

    def avg(column):  # 1-year rolling mean within each stock
        return df.groupby("ticker")[column].transform(lambda s: s.rolling(252).mean())

    df["stock_x_market"], df["market_sq"] = df["stock"] * df["market"], df["market"] ** 2
    # beta = covariance with the market / variance of the market
    cov = avg("stock_x_market") - avg("stock") * avg("market")
    var = avg("market_sq") - avg("market") ** 2
    df["beta_252d"] = cov / var
    return df[["ticker", "about_date", "beta_252d"]]


# ---------- value ----------

class PeRatio(TickerDay):
    pe_ratio: Series[float] = pa.Field(nullable=True)


@factor(
    category="value",
    description="Price / trailing 12-month EPS known that day. Empty when EPS is zero or negative.",
    inputs=[
        PanelInput("prices", lookback_days=7),
        PanelInput("earnings", lookback_days=7),
    ],
)
def pe_ratio(prices: DataFrame[Prices], earnings: DataFrame[Earnings]) -> DataFrame[PeRatio]:
    df = prices.merge(earnings, on=["ticker", "about_date"], how="left")
    df["pe_ratio"] = (df["close"] / df["eps_ttm"]).where(df["eps_ttm"] > 0)
    return df[["ticker", "about_date", "pe_ratio"]]


class EarningsYield(TickerDay):
    earnings_yield: Series[float] = pa.Field(nullable=True)


@factor(
    category="value",
    description="Trailing 12-month EPS known that day / price (inverse P/E, works with losses).",
    inputs=[
        PanelInput("prices", lookback_days=7),
        PanelInput("earnings", lookback_days=7),
    ],
)
def earnings_yield(prices: DataFrame[Prices], earnings: DataFrame[Earnings]) -> DataFrame[EarningsYield]:
    df = prices.merge(earnings, on=["ticker", "about_date"], how="left")
    df["earnings_yield"] = df["eps_ttm"] / df["close"]
    return df[["ticker", "about_date", "earnings_yield"]]


class PeZscore252d(TickerDay):
    pe_zscore_252d: Series[float] = pa.Field(nullable=True)


@factor(
    category="value",
    description="How expensive the stock is vs its own last year: (P/E - 1-year average P/E) / 1-year std.",
    inputs=[FactorInput("pe_ratio", lookback_days=380)],
)
def pe_zscore_252d(pe_ratio: DataFrame[PeRatio]) -> DataFrame[PeZscore252d]:
    df = pe_ratio.sort_values(["ticker", "about_date"]).copy()
    window = df.groupby("ticker")["pe_ratio"]
    mean = window.transform(lambda s: s.rolling(252).mean())
    std = window.transform(lambda s: s.rolling(252).std())
    df["pe_zscore_252d"] = (df["pe_ratio"] - mean) / std
    return df[["ticker", "about_date", "pe_zscore_252d"]]


# ---------- liquidity ----------

class AvgDollarVolume21d(TickerDay):
    avg_dollar_volume_21d: Series[float] = pa.Field(nullable=True)


@factor(
    category="liquidity",
    description="Average dollars traded per day over 1 month.",
    inputs=[PanelInput("prices", lookback_days=40)],
)
def avg_dollar_volume_21d(prices: DataFrame[Prices]) -> DataFrame[AvgDollarVolume21d]:
    df = prices.sort_values(["ticker", "about_date"]).copy()
    df["dollars"] = df["close"] * df["volume"]
    df["avg_dollar_volume_21d"] = df.groupby("ticker")["dollars"].transform(lambda s: s.rolling(21).mean())
    return df[["ticker", "about_date", "avg_dollar_volume_21d"]]


# ---------- combined ----------

class ValueMomentum(TickerDay):
    value_momentum: Series[float] = pa.Field(nullable=True)


@factor(
    category="composite",
    description="Value + momentum: average of each stock's daily percentile rank on earnings yield and 12-1 "
                "momentum, among the tickers in the request.",
    inputs=[
        FactorInput("earnings_yield", lookback_days=0),
        FactorInput("mom_12_1", lookback_days=0),
    ],
)
def value_momentum(
    earnings_yield: DataFrame[EarningsYield], mom_12_1: DataFrame[Mom121]
) -> DataFrame[ValueMomentum]:
    df = earnings_yield.merge(mom_12_1, on=["ticker", "about_date"])
    by_day = df.groupby("about_date")
    df["value_momentum"] = (by_day["earnings_yield"].rank(pct=True) + by_day["mom_12_1"].rank(pct=True)) / 2
    return df[["ticker", "about_date", "value_momentum"]]


class MedianPe(Day):
    median_pe: Series[float] = pa.Field(nullable=True)


@factor(
    category="market",
    description="Median P/E across the tickers in the request, each day (how expensive they are as a group).",
    inputs=[FactorInput("pe_ratio", lookback_days=0)],
)
def median_pe(pe_ratio: DataFrame[PeRatio]) -> DataFrame[MedianPe]:
    df = pe_ratio.groupby("about_date", as_index=False)["pe_ratio"].median()
    return df.rename(columns={"pe_ratio": "median_pe"})
