"""Features as plain pandas functions, computed on request as of a date.

A feature gets dataframes that hold only what was known on as_of, indexed by (ticker, about_date),
and returns a Series on the same index. It never reads the warehouse itself, so it can't see the future.

registry.py  @feature decorator and REGISTRY
inputs.py    loads sql/<input>.sql (point-in-time, one file per dataset)
helpers.py   building blocks for feature formulas
definitions.py  the features (where people add new ones)
engine.py    compute(): load inputs, run features, trim to the asked-for rows
"""
from . import definitions  # noqa: F401  (importing registers the features)
from .engine import compute
from .registry import REGISTRY

__all__ = ["REGISTRY", "compute"]
