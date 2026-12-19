"""Hermes is waiting on you: every chat of this profile with an approval or
a question waiting on the user, for Conduit's "Needs you" list, the counts
on its profile strip and its in-app banner (hermes-conduit issue 1705).

The waits are the ones the hooks keep in the profile's conduit-calls.json
(calls_store.note_waiting), for every chat now, whether or not alert calls
are on. The list only reads: an approval is answered on its chat's own card,
and a question on the card Conduit draws from the row's ``decision`` when
Hermes drew none in the chat (hermes-conduit issue 2556). ``questions`` are
the ones that wait past their turn (work_propose, and a clarify question kept
after it ran out), answered through the Work panel's question route. The list names the
profile's relay gateway (``gateway_id``), so that card's answer is sealed for
the pairing like a notification's (hermes-conduit issue 2683).
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request, Response

from . import core, hermes_calls, watch_local_live

router = core.router

# A wait Hermes gave up on (it denies an approval, or answers a question
# empty, after its timeout) leaves the list this long after, so a late
# answer still finds it there.
WAITING_GRACE_S = 30.0
# Hermes' clarify timeout when it can't be read.
CLARIFY_TIMEOUT_S = 3600.0
# Its own bucket: Conduit reads the list every 20 s per profile while it's
# on screen, which must never crowd out a call's presence or watch renewals
# in the calls routes' bucket.
WAITING_LIMIT = 120
WAITING_WINDOW_S = 60.0
_waiting_limiter = core._MintLimiter(WAITING_LIMIT, WAITING_WINDOW_S,
                                     message="Too many waiting-list reads; try again shortly")


def _clarify_timeout() -> Optional[float]:
    """Hermes' clarify timeout, None when it has none (0). Call in the
    profile's scope."""
    try:
        from tools.clarify_gateway import get_clarify_timeout

        value = float(get_clarify_timeout())
    except Exception:  # noqa: BLE001 — an older or different Hermes
        return CLARIFY_TIMEOUT_S
    return value if value > 0 else None


def _work_waits(home: Path, work=None) -> tuple[list, list]:
    """Workstream session ids and persistent question cards from one snapshot.

    A deleted chat may withdraw a question; validate it after the registry
    transaction closes, before placing cards on Needs you.
    """
    sessions = []
    try:
        work_store = core._plugin_package_module("work_store")
        if not work_store.exists(home):
            return [], []
        work_coord = core._plugin_package_module("work_coord")
        clarify_journal = core._plugin_package_module("clarify_journal")
        store = work_store.Store(home)
        with store.read_snapshot() as snapshot:
            try:
                sessions = snapshot.session_ids()
            except sqlite3.Error:
                pass  # An unreadable registry must not hide a current wait.
            if work is not None:
                work.extend(w for w in snapshot.list(limit=-1) if w.kind == "workstream" and w.session_id
                            and (w.status in ("needs_you","interrupted") or (w.progress or {}).get("screen")))
            rows, closed = work_coord.open_question_data(snapshot)
            titles = snapshot.titles([ref for row in rows for ref in work_store.proposal_refs(row)])
        cards = [work_coord.question_card(row, titles)
                 for row in clarify_journal.asked_again(home, work_coord.current_questions(store, rows, closed))]
    except Exception:  # noqa: BLE001 — the waits still list
        return sessions, []
    return sessions, _locate_question_chats(home, cards)


def _locate_question_chats(home: Path, cards: list) -> list:
    if not cards:
        return cards
    bot_chat = ""
    if any(not card["chat"] for card in cards):
        try:
            bot_chat = core._plugin_package_module("work_tool")._bot_chat_of(Path(home))
        except Exception:  # noqa: BLE001 — the row then names no chat to open
            bot_chat = ""
    try:
        titles = core._plugin_package_module("session_titles").title
    except Exception:  # noqa: BLE001 — rows without a title still list
        titles = None
    for card in cards:
        # The chat its row opens: the one that asked, or the Bot Chat.
        card["session_ids"] = [chat for chat in (card["chat"] or bot_chat,) if chat]
        try:
            card["chat_title"] = titles(card["session_ids"][0]) if titles and card["session_ids"] else ""
        except Exception:  # noqa: BLE001
            card["chat_title"] = ""
    return cards


def _recover_questions(home: Path) -> None:
    """A question whose process died while this one lives (a gateway, a
    chat's helper) goes back on the list the next time it's read."""
    try:
        work_tool = core._plugin_package_module("work_tool")
        (work_tool.copy_for(home) or work_tool).recover_questions(home)
    except Exception:  # noqa: BLE001 — the list still shows what waits
        pass


def waiting_list(*, show_native: bool = False) -> Dict[str, Any]:
    home = core._calls_home()
    ages = {"approval": watch_local_live._hermes_approval_timeout() + WAITING_GRACE_S}
    clarify = _clarify_timeout()
    if clarify is not None:
        ages["question"] = clarify + WAITING_GRACE_S
    store = hermes_calls._calls_store().CallStore(home)
    _recover_questions(home)
    work = []
    sessions, questions = _work_waits(home, work) if show_native else _work_waits(home)
    listed: Dict[str, Any] = {"waiting": store.waiting_list(max_age=ages, leave_out=sessions, inline=show_native)}
    approvals = core._plugin_package_module("needs_you_approvals").Store(home).rows() if show_native else []
    if show_native:
        listed["card_answers"] = True
        if work:
            tool = core._plugin_package_module("work_tool")
            if tool.policy(home) != "off":
                registry = tool.work_store.Store(home)
                broker = None if tool.work_broker.unavailable_reason() else tool.work_broker.Broker(home)
                listed["work"] = [tool._app_row(registry,w,broker=broker) for w in work]
    if approvals:
        represented = {sid for row in approvals for sid in row["session_ids"]}
        listed["waiting"] = sorted([*approvals, *(row for row in listed["waiting"]
            if row["kind"] != "approval" or not represented.intersection(row["session_ids"]))],
            key=lambda row: row["at"], reverse=True)
    if questions:
        listed["questions"] = questions
    # The relay gateway this profile pairs through: a question's card drawn
    # from its row answers through the relay, sealed for this gateway's key
    # on an end-to-end encrypted pairing, and the card came from no push
    # that would have named it (hermes-conduit#2683).
    main = core._load_pairing_state(core._pairing_state_path()) or {}
    gateway_id = main.get("gateway_id")
    if isinstance(gateway_id, str) and gateway_id.strip():
        listed["gateway_id"] = gateway_id.strip()
        # Each device the profile is paired with answers through its own
        # pairing's gateway (hermes-conduit#2758): the main one's above, every
        # device's here by installation id.
        gateways = {}
        for state in (main, *(other for _key, other in core._device_pairings(main))):
            key, gateway = core._installation_key(state.get("installation_id")), state.get("gateway_id")
            if key and isinstance(gateway, str) and gateway.strip():
                gateways[key] = gateway.strip()
        if gateways:
            listed["gateways"] = gateways
    return listed


def _native_admitted(request: Request) -> bool:
    # Preserve the existing sensitive-route gate (including authenticated
    # profile-host IPC); an ordinary loopback visit does not grant approval.
    try:
        from hermes_cli.plugin_host_http_auth import admitted_for_sensitive_route
    except ImportError:
        return False
    return admitted_for_sensitive_route(request)


@router.get("/waiting")
async def get_waiting(request: Request, response: Response, profile: Optional[str] = None) -> Dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        show_native = _native_admitted(request)
        read = lambda: waiting_list(show_native=show_native)
        return {"ok": True, **(await core._run_scoped(profile, core._limited(_waiting_limiter, profile, read)))}
    except core.TokenError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc), headers={"Cache-Control": "no-store"})
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), "Cache-Control": "no-store"}
        raise
    except Exception as exc:
        raise core._unexpected("waiting list", exc, feature="Calls")


# A tap on a card is small: its request, question and answer.
_answer_limiter = core._MintLimiter(WAITING_LIMIT, WAITING_WINDOW_S,
                                    message="Too many answers; try again shortly")
APPROVAL_ANSWER_MAX_BODY_BYTES = 4096
def answer_card(body: Any) -> Dict[str, Any]:
    """The answer to a question tapped on the card Conduit drew from its row's
    ``decision`` (Conduit for desktop, which no notification reaches): the
    clarify loop takes it as it takes a call's (hermes-conduit issue 3626)."""
    if not isinstance(body, dict):
        raise core.TokenError(400, "Expected a JSON object")
    store = hermes_calls._calls_store().CallStore(core._calls_home())
    try:
        # Past Hermes' clarify timeout (and the list's grace) nobody takes the answer, as the list no longer shows it.
        clarify = _clarify_timeout()
        return store.answer_card(body.get("request_id"), body.get("question_id"), body.get("answer"),
                                 max_age=None if clarify is None else clarify + WAITING_GRACE_S)
    except ValueError as exc:
        raise core.TokenError(400, str(exc))


@router.post("/waiting/answer")
async def post_waiting_answer(request: Request, response: Response, profile: Optional[str] = None):
    if not _native_admitted(request):
        raise HTTPException(status_code=401, detail="Unauthorized", headers={"Cache-Control": "no-store"})
    body = await core._read_json_body(request, 16 * 1024)
    if not isinstance(body, dict) or set(body) != {"request_id","question_id","answer"}:
        raise HTTPException(status_code=400, detail="Expected one question answer")
    return await hermes_calls._calls_route(profile, response, lambda: answer_card(body), "Needs you question", _answer_limiter)


@router.post("/waiting/{request_id}/answer")
async def post_native_approval(request_id: str, request: Request, response: Response,
                               profile: Optional[str] = None) -> Dict[str, Any]:
    """Answer exactly the owner dashboard card, never the newest wait."""
    if not _native_admitted(request):
        raise HTTPException(status_code=401, detail="Unauthorized", headers={"Cache-Control": "no-store"})
    body = await core._read_json_body(request, APPROVAL_ANSWER_MAX_BODY_BYTES)
    stores = []

    def answer() -> Dict[str, Any]:
        if (not isinstance(body, dict) or set(body) != {"session_id", "choice"}
                or not isinstance(body["session_id"], str) or body["choice"] not in ("once", "deny")):
            raise core.TokenError(400, "Expected session_id and choice (once or deny)")
        stores.append(core._plugin_package_module("needs_you_approvals").Store(core._calls_home()))
        return stores[0].answer(request_id, body["session_id"], body["choice"])

    result = await hermes_calls._calls_route(profile, response, answer, "Needs you answer", _answer_limiter)
    if result.get("status") != "queued":
        return result
    return {"ok": True, **(await stores[0].delivery(request_id))}
