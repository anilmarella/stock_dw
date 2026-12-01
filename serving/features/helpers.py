import pandas as pd


def by_ticker(series):
    return series.groupby(level="ticker", group_keys=False)


def rolling(series, days, how):
    # Empty until the window has `days` values.
    return by_ticker(series).transform(lambda s: getattr(s.rolling(days, min_periods=days), how)())


def period_return(prices, days, skip=0):
    idx = by_ticker(prices["tr_index"])
    return idx.shift(skip) / idx.shift(days) - 1


def latest_known(frame, events, on="filed_date", order="period_end"):
    """For each row of frame, the latest event with `on` <= about_date, same ticker.
    Among events filed together (a 10-K repeats past years), keeps the one with the highest `order`."""
    events = events.sort_values([on, order]).drop_duplicates(["ticker", on], keep="last")
    left = frame.reset_index()[["ticker", "about_date"]].reset_index()
    left["about_date"] = pd.to_datetime(left["about_date"])
    events = events.assign(**{on: pd.to_datetime(events[on])}).sort_values(on)
    merged = pd.merge_asof(left.sort_values("about_date"), events, left_on="about_date", right_on=on, by="ticker")
    return merged.set_index("index").sort_index().set_axis(frame.index)
