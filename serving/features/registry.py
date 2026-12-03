from dataclasses import dataclass
from typing import Callable


@dataclass
class Feature:
    name: str
    category: str
    description: str
    panels: dict[str, int]  # panel name -> calendar days of history needed before the first output day
    fn: Callable


REGISTRY: dict[str, Feature] = {}


def feature(category, description, panels):
    """Register a function as a feature. A formula change means a new name (vol_21d_v2)."""
    def wrap(fn):
        REGISTRY[fn.__name__] = Feature(fn.__name__, category, description, panels, fn)
        return fn
    return wrap
