"""Factors as plain pandas functions.

A factor gets panels (dataframes holding only what was known on as_of, indexed by (ticker, about_date))
and returns a Series on the same index. It never reads the warehouse itself, so it can't see the future.

registry.py     @factor decorator and REGISTRY
definitions.py  the factors (where people add new ones)
"""
from . import definitions  # noqa: F401  (importing registers the factors)
from .registry import REGISTRY

__all__ = ["REGISTRY"]
