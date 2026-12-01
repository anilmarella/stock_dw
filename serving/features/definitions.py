"""Feature definitions: add new features here.

A feature is a function decorated with @feature(category, description, inputs).
- inputs: dataset -> calendar days of history needed before the first output day ("prices", "eps_annual").
- Each argument is named after an input and gets a dataframe holding only what was known on as_of,
  indexed by (ticker, about_date). Return a Series on the same index.
- Join datasets with latest_known (by filing date, never period end).
- Changing a formula means a new name (vol_21d_v2).
"""
import numpy as np
import pandas as pd

from .helpers import latest_known, period_return, rolling
from .registry import feature


# ---------- price ----------

@feature("price", "Daily total return (dividends included).", {"prices": 7})
def ret_1d(prices):
    return prices["total_return"]


@feature("price", "1-month total return (21 trading days).", {"prices": 40})
def ret_21d(prices):
    return period_return(prices, 21)


@feature("price", "3-month total return.", {"prices": 100})
def ret_63d(prices):
    return period_return(prices, 63)


@feature("price", "12-month total return.", {"prices": 380})
def ret_252d(prices):
    return period_return(prices, 252)


@feature("price", "Return from 12 months ago to 1 month ago (momentum).", {"prices": 380})
def mom_12_1(prices):
    return period_return(prices, 252, skip=21)


@feature("price", "Annualised volatility of daily returns, 1 month.", {"prices": 40})
def vol_21d(prices):
    return rolling(prices["total_return"], 21, "std") * np.sqrt(252)


@feature("price", "Annualised volatility of daily returns, 3 months.", {"prices": 100})
def vol_63d(prices):
    return rolling(prices["total_return"], 63, "std") * np.sqrt(252)


@feature("price", "How much the stock moves when SPY moves 1%, over 1 year.", {"prices": 380})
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


@feature("price", "Drop from the 1-year high, dividends included.", {"prices": 380})
def drawdown_252d(prices):
    return prices["tr_index"] / rolling(prices["tr_index"], 252, "max") - 1


@feature("price", "Average dollars traded per day over 1 month (liquidity).", {"prices": 40})
def avg_dollar_volume_21d(prices):
    return rolling(prices["close"] * prices["volume"], 21, "mean")


# ---------- valuation ----------

@feature("valuation", "Latest annual EPS (last 10-K filed by that day) / close.", {"prices": 7, "eps_annual": 450})
def earnings_yield(prices, eps_annual):
    eps = latest_known(prices, eps_annual)
    # put EPS on the day's share basis, so a split after the 10-K doesn't distort it
    eps_today = eps["eps"] * eps["split_index_at_filed"] / prices["split_index"]
    return eps_today / prices["close"]
