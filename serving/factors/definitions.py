"""Factor definitions: add new factors here.

A factor is a function decorated with @factor(category=..., description=..., panels=...).
- panels: argument name -> calendar days of history needed before the first output day,
  e.g. {"prices": 380}. To always load fixed tickers, e.g. a benchmark:
  {"spy": {"panel": "prices", "days": 380, "tickers": ["SPY"]}}.
  A panel is one dataset as known on as_of (serving/panels/<name>.sql):
    prices    open, high, low, close, volume, dividend_cash, raw_close, version_no, known_as_of
    earnings  eps_last_quarter, eps_ttm (last 4 quarters), eps_annual (last fiscal year),
              last_quarter_end, last_fiscal_year_end, known_as_of (filing they came from)
- Each argument gets a dataframe indexed by (ticker, about_date).
  Return a Series on the same index. Panels line up on that index, so plain arithmetic works.
- Values are already split-adjusted to as_of and hold only what was known, so formulas stay simple.
- groupby(level="ticker") keeps rolling windows and shifts inside one stock.
- Changing a formula means a new name (vol_63d_v2).
"""
import numpy as np
import pandas as pd

from .registry import factor


# ---------- momentum ----------

@factor(
    category="momentum",
    description="Return from 12 months ago to 1 month ago, dividends included (classic 12-1 momentum).",
    panels={"prices": 380},
)
def mom_12_1(prices):
    prev_close = prices["close"].groupby(level="ticker").shift(1)
    daily_return = (prices["close"] + prices["dividend_cash"]) / prev_close - 1
    # what $1 is worth over time with dividends reinvested; return between two days = later / earlier - 1
    value = (1 + daily_return.fillna(0)).groupby(level="ticker").cumprod().groupby(level="ticker")
    return value.shift(21) / value.shift(252) - 1


@factor(
    category="momentum",
    description="Last month's return, dividends included (short-term reversal: recent winners tend to dip).",
    panels={"prices": 40},
)
def ret_21d(prices):
    prev_close = prices["close"].groupby(level="ticker").shift(1)
    daily_return = (prices["close"] + prices["dividend_cash"]) / prev_close - 1
    # what $1 is worth over time with dividends reinvested; return between two days = later / earlier - 1
    value = (1 + daily_return.fillna(0)).groupby(level="ticker").cumprod()
    return value / value.groupby(level="ticker").shift(21) - 1


# ---------- volatility ----------

@factor(
    category="volatility",
    description="Annualised volatility of daily returns over 3 months.",
    panels={"prices": 100},
)
def vol_63d(prices):
    prev_close = prices["close"].groupby(level="ticker").shift(1)
    daily_return = (prices["close"] + prices["dividend_cash"]) / prev_close - 1
    daily_vol = daily_return.groupby(level="ticker").transform(lambda s: s.rolling(63).std())
    return daily_vol * np.sqrt(252)


@factor(
    category="volatility",
    description="How much the stock moves when SPY moves 1%, over 1 year.",
    panels={
        "prices": 380,
        "spy": {"panel": "prices", "days": 380, "tickers": ["SPY"]},
    },
)
def beta_252d(prices, spy):
    def daily_return(p):  # with dividends
        return (p["close"] + p["dividend_cash"]) / p["close"].groupby(level="ticker").shift(1) - 1

    stock = daily_return(prices)
    # line up SPY's return for each day next to every stock's row
    by_day = daily_return(spy).droplevel("ticker")
    days = stock.index.get_level_values("about_date")
    mkt = pd.Series(by_day.reindex(days).to_numpy(), index=stock.index)
    both_known = stock.notna() & mkt.notna()
    stock, mkt = stock.where(both_known), mkt.where(both_known)

    def avg(s):  # 1-year rolling mean within each stock
        return s.groupby(level="ticker").transform(lambda x: x.rolling(252).mean())

    # beta = covariance with the market / variance of the market
    return (avg(stock * mkt) - avg(stock) * avg(mkt)) / (avg(mkt * mkt) - avg(mkt) ** 2)


# ---------- value ----------

@factor(
    category="value",
    description="Price / trailing 12-month EPS known that day. Empty when EPS is zero or negative.",
    panels={"prices": 7, "earnings": 7},
)
def pe_ratio(prices, earnings):
    eps = earnings["eps_ttm"]
    return (prices["close"] / eps).where(eps > 0)


@factor(
    category="value",
    description="Trailing 12-month EPS known that day / price (inverse P/E, works with losses).",
    panels={"prices": 7, "earnings": 7},
)
def earnings_yield(prices, earnings):
    return earnings["eps_ttm"] / prices["close"]


# ---------- liquidity ----------

@factor(
    category="liquidity",
    description="Average dollars traded per day over 1 month.",
    panels={"prices": 40},
)
def avg_dollar_volume_21d(prices):
    dollars = prices["close"] * prices["volume"]
    return dollars.groupby(level="ticker").transform(lambda s: s.rolling(21).mean())
