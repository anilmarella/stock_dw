"""Feature definitions: add new features here.

A feature is a function decorated with @feature(category=..., description=..., panels=...).
- panels: panel name -> calendar days of history needed before the first output day ("prices", "eps_annual").
  A panel is one dataset as known on as_of (panels/<name>.sql).
- Each argument is named after a panel and gets a dataframe holding only what was known on as_of,
  indexed by (ticker, about_date). Return a Series on the same index.
- Prices and EPS are already split-adjusted to the share basis on as_of, so formulas ignore splits.
- Join panels with latest_known (by filing date, never period end).
- Changing a formula means a new name (vol_21d_v2).
"""
import numpy as np
import pandas as pd

from .helpers import latest_known, period_return, rolling
from .registry import feature


# ---------- price ----------

@feature(
    category="price",
    description="Daily total return (dividends included).",
    panels={"prices": 7},
)
def ret_1d(prices):
    return prices["total_return"]


@feature(
    category="price",
    description="1-month total return (21 trading days).",
    panels={"prices": 40},
)
def ret_21d(prices):
    return period_return(prices, 21)


@feature(
    category="price",
    description="3-month total return.",
    panels={"prices": 100},
)
def ret_63d(prices):
    return period_return(prices, 63)


@feature(
    category="price",
    description="12-month total return.",
    panels={"prices": 380},
)
def ret_252d(prices):
    return period_return(prices, 252)


@feature(
    category="price",
    description="Return from 12 months ago to 1 month ago (momentum).",
    panels={"prices": 380},
)
def mom_12_1(prices):
    return period_return(prices, 252, skip=21)


@feature(
    category="price",
    description="Annualised volatility of daily returns, 1 month.",
    panels={"prices": 40},
)
def vol_21d(prices):
    return rolling(prices["total_return"], 21, "std") * np.sqrt(252)


@feature(
    category="price",
    description="Annualised volatility of daily returns, 3 months.",
    panels={"prices": 100},
)
def vol_63d(prices):
    return rolling(prices["total_return"], 63, "std") * np.sqrt(252)


@feature(
    category="price",
    description="How much the stock moves when SPY moves 1%, over 1 year.",
    panels={"prices": 380},
)
def beta_252d(prices):
    ret = prices["total_return"]
    spy = ret.xs("SPY", level="ticker")
    mkt = pd.Series(spy.reindex(prices.index.get_level_values("about_date")).to_numpy(), index=prices.index)
    both = ret.notna() & mkt.notna()
    ret, mkt = ret.where(both), mkt.where(both)
    # beta = covariance with the market / variance of the market
    cov = rolling(ret * mkt, 252, "mean") - rolling(ret, 252, "mean") * rolling(mkt, 252, "mean")
    var = rolling(mkt * mkt, 252, "mean") - rolling(mkt, 252, "mean") ** 2
    return cov / var


@feature(
    category="price",
    description="Drop from the 1-year high, dividends included.",
    panels={"prices": 380},
)
def drawdown_252d(prices):
    return prices["tr_index"] / rolling(prices["tr_index"], 252, "max") - 1


@feature(
    category="price",
    description="Average dollars traded per day over 1 month (liquidity).",
    panels={"prices": 40},
)
def avg_dollar_volume_21d(prices):
    return rolling(prices["close"] * prices["volume"], 21, "mean")


# ---------- valuation ----------

@feature(
    category="valuation",
    description="Latest annual EPS (last 10-K filed by that day) / close.",
    panels={"prices": 7, "eps_annual": 450},
)
def earnings_yield(prices, eps_annual):
    eps = latest_known(prices, eps_annual)
    return eps["eps"] / prices["close"]
