import typing
from dataclasses import dataclass
from typing import Callable

import pandera.pandas as pa


@dataclass
class PanelInput:
    """Read a panel (serving/panels/<name>.sql)."""
    name: str
    lookback_days: int  # calendar days of history each output day needs (1 year of trading days ~ 380)
    tickers: list[str] | None = None  # fixed tickers; None = the tickers in the request
    param: str | None = None  # function parameter it's passed as; None = name


@dataclass
class FactorInput:
    """Read another factor's output."""
    name: str
    lookback_days: int
    tickers: list[str] | None = None
    param: str | None = None


@dataclass
class Factor:
    name: str
    category: str
    description: str
    inputs: list[PanelInput | FactorInput]
    fn: Callable
    schema: type[pa.DataFrameModel]  # from the return type: DataFrame[Schema]
    input_schemas: dict[str, type[pa.DataFrameModel]]  # param -> schema, from the parameter types

    @property
    def grain(self):
        return list(self.schema.Config.unique)


REGISTRY: dict[str, Factor] = {}


def factor(category, description, inputs):
    """Register a function as a factor. Its return type DataFrame[Schema] says what it returns:
    the grain columns + one column named after it. A formula change means a new name (vol_63d_v2)."""
    def wrap(fn):
        hints = typing.get_type_hints(fn)
        if "return" not in hints:
            raise TypeError(f"{fn.__name__} needs a return type: -> DataFrame[Schema]")
        schema = typing.get_args(hints.pop("return"))[0]
        if fn.__name__ not in schema.to_schema().columns:
            raise TypeError(f"{fn.__name__}: {schema.__name__} needs a column named {fn.__name__}")
        input_schemas = {p: typing.get_args(t)[0] for p, t in hints.items()}
        REGISTRY[fn.__name__] = Factor(fn.__name__, category, description, inputs, fn, schema, input_schemas)
        return fn
    return wrap
