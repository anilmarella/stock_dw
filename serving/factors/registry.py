from dataclasses import dataclass
from typing import Callable


@dataclass
class Factor:
    name: str
    category: str
    description: str
    # argument name -> {"panel": panel name, "days": history needed before the first output day,
    #                   "tickers": fixed tickers, or None for the tickers asked for}
    panels: dict[str, dict]
    fn: Callable


REGISTRY: dict[str, Factor] = {}


def factor(category, description, panels):
    """Register a function as a factor. A formula change means a new name (vol_63d_v2).

    panels: {"prices": 380} loads the prices panel for the tickers asked for, 380 days back.
            {"spy": {"panel": "prices", "days": 380, "tickers": ["SPY"]}} always loads SPY's prices as `spy`.
    """
    specs = {}
    for arg, spec in panels.items():
        if isinstance(spec, int):
            spec = {"panel": arg, "days": spec}
        specs[arg] = {"panel": spec["panel"], "days": spec["days"], "tickers": spec.get("tickers")}

    def wrap(fn):
        REGISTRY[fn.__name__] = Factor(fn.__name__, category, description, specs, fn)
        return fn
    return wrap
