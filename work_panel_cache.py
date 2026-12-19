"""Single-flight, short-lived Work registry snapshots, keyed by bot home."""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import Future
from pathlib import Path
from threading import Lock
import time
from typing import Callable, TypeVar, cast

_T = TypeVar("_T")

# Cover nearby polls. DB and WAL fingerprints still invalidate changed rows.
_TTL = 2.0
_MAX = 64
_lock = Lock()
_cache: OrderedDict[Path, tuple[tuple, float, object]] = OrderedDict()
_flights: dict[Path, tuple[tuple | None, Future[object]]] = {}


def _stamp(path: Path) -> tuple | None:
    result = []
    for candidate in (path, path.with_name(path.name + "-wal")):
        try:
            info = candidate.stat()
        except FileNotFoundError:
            if candidate == path:
                return None
            result.append(None)
        except OSError:
            return None
        else:
            result.append(None if candidate != path and info.st_size == 0 else
                          (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
    return tuple(result)


def read(path: Path, load: Callable[[], _T]) -> _T:
    """Share overlapping fills; never cache failed or changed-during-read data."""
    while True:
        stamp = _stamp(path)
        with _lock:
            hit = _cache.get(path)
            if stamp is not None and hit and hit[0] == stamp and hit[1] > time.monotonic():
                _cache.move_to_end(path)
                return cast(_T, hit[2])
            flight = _flights.get(path)
            if flight is None:
                future = Future()
                _flights[path] = (stamp, future)
                break
        generation, future = flight
        if generation == stamp:
            return cast(_T, future.result())
        # The pending read began before our observed change. Let it finish,
        # then check the files again rather than serving its result to us.
        try:
            future.result()
        except Exception:
            pass

    try:
        value = load()
        if stamp is not None and stamp == _stamp(path):
            with _lock:
                _cache[path] = (stamp, time.monotonic() + _TTL, value)
                _cache.move_to_end(path)
                while len(_cache) > _MAX:
                    _cache.popitem(last=False)
    except BaseException as exc:
        future.set_exception(exc)
        raise
    else:
        future.set_result(value)
        return value
    finally:
        with _lock:
            del _flights[path]
