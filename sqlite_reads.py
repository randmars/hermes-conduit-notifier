"""Join the standalone dashboard's SQLite read budget when the host offers it."""
from contextlib import AbstractContextManager, nullcontext
from functools import wraps
from typing import Callable, ParamSpec, TypeVar

try:
    from hermes_cli.dashboard_sqlite import reader_slot as _core_reader_slot
except ModuleNotFoundError as exc:
    if exc.name not in ("hermes_cli", "hermes_cli.dashboard_sqlite"):
        raise
    _core_reader_slot = nullcontext

_P = ParamSpec("_P")
_R = TypeVar("_R")


def reader_slot() -> AbstractContextManager[None]:
    return _core_reader_slot()


def bounded_read(fn: Callable[_P, _R]) -> Callable[_P, _R]:
    """Wrap synchronous helpers that own a short read from open through close."""
    @wraps(fn)
    def read(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        with reader_slot():
            return fn(*args, **kwargs)
    return read
