"""Factor definitions: add new factors here.

A factor is a function decorated with @factor(category=..., description=..., panels=...).
- panels: panel name -> calendar days of history needed before the first output day.
  A panel is one dataset as known on as_of (serving/panels/<name>.sql):
    prices    open, high, low, close, volume, dividend_cash, total_return, tr_index (growth of $1)
    earnings  eps_ttm (last 4 quarters, as filed by that day), last_quarter_end, filed_date
- Each argument is named after a panel and gets a dataframe indexed by (ticker, about_date).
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
    growth = prices["tr_index"].groupby(level="ticker")
    return growth.shift(21) / growth.shift(252) - 1


@factor(
    category="momentum",
    description="Last month's return, dividends included (short-term reversal: recent winners tend to dip).",
    panels={"prices": 40},
)
def ret_21d(prices):
    growth = prices["tr_index"].groupby(level="ticker")
    return prices["tr_index"] / growth.shift(21) - 1


# ---------- volatility ----------

@factor(
    category="volatility",
    description="Annualised volatility of daily returns over 3 months.",
    panels={"prices": 100},
)
def vol_63d(prices):
    daily_vol = prices["total_return"].groupby(level="ticker").transform(lambda s: s.rolling(63).std())
    return daily_vol * np.sqrt(252)


@factor(
    category="volatility",
    description="How much the stock moves when SPY moves 1%, over 1 year.",
    panels={"prices": 380},
)
def beta_252d(prices):
    stock = prices["total_return"]
    spy = stock.xs("SPY", level="ticker")
    market = pd.Series(spy.reindex(stock.index.get_level_values("about_date")).to_numpy(), index=stock.index)
    both = pd.DataFrame({"stock": stock, "market": market})
    # beta = covariance with the market / variance of the market
    return both.groupby(level="ticker", group_keys=False).apply(
        lambda g: g["stock"].rolling(252).cov(g["market"]) / g["market"].rolling(252).var()
    )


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
