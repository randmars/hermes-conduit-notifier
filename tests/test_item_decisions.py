from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from types import SimpleNamespace

from test_work import BOT_CHAT, call, home, hermes, on, work  # noqa: F401

SCOPE = {"item": "board-alpha/item-1", "action": "choose-timing", "target": "client-1", "artifact_revision": "rev-1"}
ARGS = {"text": "Which timing should this item use?", "choices": ["Later", "Now"], "decision_scope": SCOPE}


def payload_for(store, proposal, event=None, **extra):
    from conduit_push import item_decisions as decisions
    return {"scope": SCOPE, "event_id": event or str(uuid4()), "choice": "Later",
            "binding": store.proposal(proposal)["decision_binding"],
            "profile": decisions.work_broker.profile_of(store.home), **extra}


def test_native_record_prevents_exact_repeat_without_dispatch(on, hermes, monkeypatch):
    from conduit_push import item_decisions as decisions

    on.set_meta("item_decisions_v1", "1")
    def forbidden(*a, **kw):
        raise AssertionError("a record must not dispatch")
    monkeypatch.setattr(work, "app_act", forbidden)
    monkeypatch.setattr(work, "_queue_wake", forbidden)
    assert decisions.status(on, SCOPE)["status"] == "missing"
    first = call("work_propose", ARGS, session_id=BOT_CHAT)
    assert first["status"] == "pending" and first["created"]
    proposal = first["id"]
    pending = call("work_propose", ARGS)
    assert pending["id"] == proposal and pending["created"] is False
    assert on.proposal(proposal)["status"] == "open"
    assert on.proposals_open() == []
    payload = payload_for(on, proposal)
    receipt = decisions.record(on, proposal, payload, actor="fixture")
    assert receipt["status"] == "recorded" and receipt["choice"] == "Later"
    assert receipt["authorizes_execution"] is False
    assert decisions.record(on, proposal, payload, actor="fixture") == receipt
    assert call("work_propose", ARGS, session_id=BOT_CHAT)["choice"] == "Later"
    assert call("work_propose", {**ARGS, "choices": ["Later", "Never"]})["error"] == "conflict"
    assert on.outbox_rows("", "line_answer") == []
    assert len(decisions.history(on, SCOPE)) == 1


def test_legacy_projections_hide_open_and_recorded_choices_before_limit(on, hermes):
    from conduit_push import item_decisions as decisions, work_coord

    on.set_meta("item_decisions_v1", "1")
    ordinary = on.proposal_add([], "Ordinary question", choices=["One", "Two"])
    scoped = call("work_propose", ARGS)["id"]
    assert [r["id"] for r in work_coord.open_questions(on)] == [ordinary]
    assert scoped not in {r["id"] for r in work_coord.app_items(on)}
    on.proposal_answer(ordinary, "dismissed", "")
    receipt = decisions.record(on, scoped, payload_for(on, scoped), actor="fixture")
    assert receipt["status"] == "recorded"
    assert [r["id"] for r in on.proposals_answered(limit=1)] == [ordinary]
    assert [r["id"] for r in on.proposals(since=0, limit=1)] == [ordinary]
    assert scoped not in {r["id"] for r in work_coord.app_items(on)}
    assert decisions.status(on, SCOPE) == receipt


def test_wrong_scope_conflicts_legacy_refuses_and_explicit_replacement(on, hermes):
    from conduit_push import item_decisions as decisions

    on.set_meta("item_decisions_v1", "1")
    first = call("work_propose", ARGS)
    proposal = first["id"]
    changed = {**SCOPE, "artifact_revision": "rev-2"}
    assert decisions.status(on, changed)["status"] == "missing"
    distinct = call("work_propose", {**ARGS, "decision_scope": changed})
    assert distinct["id"] != proposal and distinct["status"] == "pending"
    for field in ("item", "action", "target"):
        assert decisions.status(on, {**SCOPE, field: SCOPE[field] + "-other"})["status"] == "missing"
    event = str(uuid4())
    body = payload_for(on, proposal, event)
    assert decisions.record(on, distinct["id"], body, actor="fixture")["error"] == "not_now"
    assert on.proposal_answer(proposal, "approved") is None
    assert not work.app_act(on.home, proposal, "answer", {"choice": "Later"})["ok"]
    assert not call("work_propose", {"id": proposal, "answer": "Later"})["ok"]
    assert decisions.record(on, proposal, body, actor="fixture")["ok"]
    assert decisions.record(on, proposal, {**body, "choice": "Now"}, actor="fixture")["error"] == "conflict"
    other = {**body, "event_id": str(uuid4()), "choice": "Now"}
    assert decisions.record(on, proposal, other, actor="fixture")["error"] == "conflict"
    assert decisions.record(on, proposal, {**other, "replaces_event_id": event}, actor="fixture")["choice"] == "Now"
    assert decisions.record(on, proposal, body, actor="fixture")["current"] is False
    assert decisions.status(on, SCOPE)["choice"] == "Now"
    assert len(decisions.history(on, SCOPE)) == 2


def test_a_same_number_and_scope_in_another_store_does_not_bind(on, hermes, tmp_path):
    from conduit_push import item_decisions as decisions

    on.set_meta("item_decisions_v1", "1")
    proposal = call("work_propose", ARGS)["id"]
    another = type(on)(tmp_path / "profiles" / "second")
    another.set_meta("item_decisions_v1", "1")
    fresh = decisions.propose(another, SCOPE, ARGS["text"], ARGS["choices"], "", before_create=lambda: None, max_open=10)
    assert fresh["id"] == proposal
    payload = payload_for(on, proposal)
    assert decisions.record(on, proposal, payload, actor="fixture")["ok"]
    assert decisions.record(another, proposal, payload, actor="fixture")["error"] == "not_now"
    assert decisions.record(another, proposal, {**payload, "profile": "second"}, actor="fixture")["error"] == "not_now"
    assert decisions.status(another, SCOPE)["status"] == "pending"


def test_store_unavailable_never_surfaces_ask(tmp_path, on, hermes):
    from conduit_push import item_decisions as decisions

    store = type(on)(tmp_path / "missing")
    assert decisions.status(store, SCOPE)["status"] == "unavailable"
    assert not store.path.exists()
    assert call("work_propose", ARGS)["status"] == "unavailable"  # supported client not yet enabled
    assert on.proposals_open() == []
    on.path.write_bytes(b"not sqlite")
    assert call("work_propose", ARGS)["status"] == "unavailable"


def test_concurrent_replacements_have_only_one_winner(on, hermes):
    from conduit_push import item_decisions as decisions

    on.set_meta("item_decisions_v1", "1")
    proposal = call("work_propose", ARGS)["id"]
    event = str(uuid4())
    assert decisions.record(on, proposal, payload_for(on, proposal, event), actor="fixture")["ok"]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: decisions.record(on, proposal, payload_for(
            on, proposal, choice="Now", replaces_event_id=event), actor="fixture"), range(2)))
    assert sum(result["ok"] for result in results) == 1


def test_first_party_http_only_and_same_event_readback(on, hermes, monkeypatch, tmp_path):
    import importlib.util
    import json
    import sys
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from test_work import ROOT
    from conduit_push import item_decisions as decisions

    on.set_meta("item_decisions_v1", "1")
    proposal = call("work_propose", ARGS)["id"]
    body = payload_for(on, proposal)
    spec = importlib.util.spec_from_file_location("item_decisions_test_api", ROOT / "dashboard" / "api" / "__init__.py",
                                                  submodule_search_locations=[str(ROOT / "dashboard" / "api")])
    api = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, api)
    spec.loader.exec_module(api)
    monkeypatch.setattr(api.core, "_calls_home", lambda: on.home)
    monkeypatch.setattr(api.core, "_plugin_package_module", lambda name: decisions if name == "item_decisions" else work)
    # The first-party gate is tested here as an admission predicate; the
    # fixture deliberately avoids importing the installed host package.
    monkeypatch.setattr(api.waiting, "_native_admitted", lambda request: bool(
        getattr(request.state, "native_http_principal", None)
        or getattr(request.state, "session", None)))
    def no_execute(*args, **kwargs):
        raise AssertionError("record-only reached an executor")
    monkeypatch.setattr(work, "app_act", no_execute)
    monkeypatch.setattr(work, "_queue_wake", no_execute)
    app = FastAPI()
    app.include_router(api.router)

    @app.middleware("http")
    async def verified_fixture_principal(request, call_next):
        # Simulate only the outer middleware's already-verified principal stamps.
        kind = request.headers.get("x-fixture-auth")
        if kind == "native":
            request.state.native_http_principal = {"profile_id": str(on.home), "purpose": "native-http"}
        if kind == "other":
            request.state.native_http_principal = {"profile_id": str(tmp_path / "other"), "purpose": "native-http"}
        if kind == "relay":
            request.state.hosted_http_authenticated = True
        if kind in ("dashboard", "shared-token"):
            request.state.session = SimpleNamespace(user_id="operator", issuer="test", provider=(
                "basic" if kind == "dashboard" else "session-token"))
        return await call_next(request)

    client = TestClient(app)
    url = f"/workstreams/{proposal}/record_decision"
    auth = {"x-fixture-auth": "native"}
    assert client.post(url, json=body).status_code == 401
    assert client.post(url, json=body, headers={"x-fixture-auth": "relay"}).status_code == 401
    assert client.post(url, json=body, headers={"x-fixture-auth": "shared-token"}).status_code == 401
    assert client.post(url, json=body, headers={"x-fixture-auth": "other"}).status_code == 403
    assert client.post(url, json={**body, "profile": "other"}, headers=auth).status_code == 409
    assert client.post(url, json={**body, "authorizes_execution": True}, headers=auth).status_code == 400
    duplicate_scope = json.dumps(body).replace('"item":', '"item":"elsewhere","item":')
    assert client.post(url, content=duplicate_scope,
                       headers={**auth, "content-type": "application/json"}).status_code == 400
    assert decisions.history(on, SCOPE) == []
    recorded = client.post(url, json=body, headers=auth)
    assert recorded.status_code == 200, recorded.text
    assert recorded.json()["authorizes_execution"] is False
    assert recorded.headers["cache-control"] == "no-store"
    assert client.post(url, json=body, headers=auth).json() == recorded.json()
    status = client.post("/workstreams/item-decision-status", json={"scope": SCOPE, "profile": "default"}, headers=auth)
    assert status.json() == recorded.json()
    assert call("work_propose", ARGS)["choice"] == "Later"
    assert len(decisions.history(on, SCOPE)) == 1
    # A separately signed-in operator can explicitly replace, but cannot reuse
    # a different principal's event ID. No former event becomes current again.
    dashboard = {"x-fixture-auth": "dashboard"}
    app.state.auth_required = True
    assert client.post(url, json=body, headers=dashboard).status_code == 409
    replace = {**body, "event_id": str(uuid4()), "choice": "Now", "replaces_event_id": body["event_id"]}
    assert client.post(url, json=replace, headers=dashboard).json()["choice"] == "Now"
    assert client.post(url, json=body, headers=auth).json()["current"] is False


def test_regular_native_answer_keeps_its_existing_dispatch(on, hermes, monkeypatch):
    monkeypatch.setattr(work, "_bot_chat_of", lambda _: BOT_CHAT)
    seen = []
    monkeypatch.setattr(work, "_queue_wake", lambda *args, **kwargs: seen.append(args))
    proposal = on.proposal_add([], "Which timing?", choices=["Later", "Now"])
    assert work.app_act(on.home, proposal, "answer", {"choice": "Later"})["status"] == "answered"
    assert on.proposal(proposal)["answer"] == "Later"
    assert len(seen) == 1
