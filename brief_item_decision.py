"""Minimal read projection for an already authorized, exact morning-brief binding.

Not an ingress or a source of authority. The caller must resolve and authorize
both the store and current typed producer scope before calling. Never expose
this as a free-form tool, shell reader, or way to discover bindings.
"""
import re

from . import item_decisions
from .work_broker import profile_of

_KANBAN_ITEM = re.compile(r"kanban:t_[0-9a-f]{8}")


def read(store, *, profile, scope):
    """Return only disposition and native receipt identity; no choice text."""
    unavailable = {"status": "unavailable", "authorizes_execution": False}
    item = scope.get("item") if isinstance(scope, dict) else None
    if (profile != profile_of(store.home) or not isinstance(item, str)
            or _KANBAN_ITEM.fullmatch(item) is None):
        return unavailable
    state = item_decisions.status(store, scope)  # One existing, read-only snapshot.
    result = {"status": state["status"], "authorizes_execution": False}
    if state["status"] == "recorded" and state.get("current") is True:
        return {**result, "id": state["id"], "event_id": state["event_id"], "current": True}
    if state["status"] == "pending":
        return {**result, "id": state["id"]}
    if state["status"] == "missing":
        return result
    return unavailable
