"""Actual GPT-Live HTTP routes, with fixture-only transcript stores and provider."""
import contextlib
import sys
import types
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from test_gpt_live import BASE, OFFER, api, hermes, openai  # noqa: F401

BIND = f"{BASE}/gpt-live/history-binding"
SESSION = f"{BASE}/gpt-live/session"
SID = "exact-shared-id"


def message(role, text, **fields):
    return {"role": role, "content": text, "session_id": SID, **fields}


@pytest.fixture
def fixture_http(hermes, openai, monkeypatch, tmp_path):
    state = types.SimpleNamespace(reads=[], opens=[], hidden=set(), missing=set(), home=None, rows={})
    homes = {p: tmp_path / p for p in ("alpha", "beta")}
    for p, home in homes.items():
        state.rows[home] = [message("user", f"{p} question"), message("assistant", f"{p} answer")]

    @contextlib.contextmanager
    def scope(profile):
        state.home = homes[profile or "alpha"]
        yield
        state.home = None

    def authorize(request):
        # A fixture dashboard auth seam, not an alternate production auth method.
        if request.headers.get("X-Fixture-Owner") != "yes":
            raise HTTPException(401, "Unauthorized")

    def store(home, *, read_only):
        assert read_only and home == state.home
        state.opens.append(home)
        return types.SimpleNamespace(
            get_session=lambda sid: (None if (home, sid) in state.missing or sid != SID else
                                     {"id": sid, "source": "desktop", "hidden": (home, sid) in state.hidden}),
            get_meta=lambda _: None,
            get_exact_message_page=lambda sid, **kwargs: read(home, sid, **kwargs),
            close=lambda: None,
        )

    def read(home, sid, *, limit, offset):
        state.reads.append((home, sid))
        assert sid == SID
        rows = state.rows[home]
        end = max(0, len(rows) - offset)
        return rows[max(0, end - limit):end]

    constants = types.ModuleType("hermes_constants")
    constants.get_hermes_home = lambda: state.home
    web = types.ModuleType("hermes_cli.web_server")
    web._require_token = authorize
    routers = types.ModuleType("hermes_cli.web_routers")
    sessions = types.ModuleType("hermes_cli.web_routers.sessions")
    sessions._project_for_display = lambda rows, **_: [
        r | {"display_kind": "hidden"} if r["content"] == "[System: fixture scaffold]" else r for r in rows
    ]
    rules = types.ModuleType("session_rules.turns")
    rules.is_compaction_summary_message = lambda row: row.get("_compressed_summary", False)
    rules.withheld_prompt_text = lambda row: row.get("withheld")
    store_sessions = types.ModuleType("persistence.conversation.sessions")
    store_sessions.__dict__["INTERNAL_LISTING_SOURCES"] = ("kanban", "tool", "oneshot")
    for module in (constants, web, routers, sessions, rules, store_sessions):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(api.core, "_profile_scope", scope)
    monkeypatch.setattr(api.core, "_hermes_store", lambda: types.SimpleNamespace(open_store=store))
    monkeypatch.setattr(api.core, "_profile_dir", homes.__getitem__)
    app = FastAPI()

    @app.middleware("http")
    async def native_stamp(request: Request, call_next):
        if home := request.headers.get("X-Fixture-Home"):
            request.state.native_http_principal = {"profile_id": str(homes[home])}
        return await call_next(request)

    app.include_router(api.router, prefix=BASE)
    return TestClient(app), state, homes


OWNER = {"X-Fixture-Owner": "yes"}


def bind(http, profile="alpha", sid=SID, headers=OWNER):
    return http.post(BIND, params={"profile": profile}, headers=headers, json={"session_id": sid})


def post(http, fields, profile="alpha", headers=OWNER):
    return http.post(SESSION, params={"profile": profile}, headers=headers, json={"sdp": OFFER, **fields})


def seeded(openai):
    return [(m["role"], m["content"][0]["text"]) for m in openai.calls[-1][2]["session"]["initial_items"]
            if m.get("role") in {"user", "assistant"}]


@pytest.mark.parametrize("history", [{}, {"history": []}])
def test_rejoin_empty_history_seeds_only_the_bound_profile(fixture_http, openai, history):
    http, state, homes = fixture_http
    ticket = bind(http)
    assert ticket.status_code == 200
    assert state.reads == []
    assert post(http, {"history_binding": ticket.json()["binding"], **history}).status_code == 200
    assert state.reads == [(homes["alpha"], SID)]
    assert seeded(openai) == [("user", "alpha question"), ("assistant", "alpha answer")]
    assert post(http, {"history_binding": ticket.json()["binding"]}).status_code == 403
    assert state.reads == [(homes["alpha"], SID)]
    assert post(http, {"history_binding": bind(http, "beta").json()["binding"]}, "beta").status_code == 200
    assert seeded(openai) == [("user", "beta question"), ("assistant", "beta answer")]


def test_binding_refusals_never_read_transcripts_or_call_provider(fixture_http, openai):
    http, state, homes = fixture_http
    assert bind(http, headers={}).status_code == 401
    assert bind(http, "beta", headers={**OWNER, "X-Fixture-Home": "alpha"}).status_code == 403
    assert state.opens == []
    assert bind(http, sid=SID[:-1]).status_code == 404
    token = bind(http).json()["binding"]
    opens = len(state.opens)
    assert post(http, {"history_binding": token}, headers={}).status_code == 401
    assert post(http, {"history_binding": token}, "beta").status_code == 403
    assert post(http, {"history_binding": "forged"}).status_code == 403
    assert len(state.opens) == opens
    state.hidden.add((homes["alpha"], SID))
    assert post(http, {"history_binding": token}).status_code == 404
    assert state.reads == [] and openai.calls == []


def test_only_empty_history_and_real_binding_can_read(fixture_http, openai):
    http, state, _ = fixture_http
    explicit = {"role": "user", "content": [{"type": "input_text", "text": "explicit"}]}
    assert post(http, {"history": [explicit], "history_binding": "fake"}).status_code == 200
    assert seeded(openai) == [("user", "explicit")]
    assert post(http, {"session_id": SID, "history": []}).status_code == 200
    assert all(i.get("role") not in {"user", "assistant"} for i in
               openai.calls[-1][2]["session"].get("initial_items", []))
    assert post(http, {"history": "bad", "history_binding": "fake"}).status_code == 400
    assert state.opens == []


def test_visible_text_only_and_newest_first_budgets(fixture_http, openai):
    http, state, homes = fixture_http
    home = homes["alpha"]
    exclusions = [message("system", "system"), message("tool", "tool"),
                  message("user", "[System: fixture scaffold]"), message("assistant", "voice", display_kind="conduit_voice_call"),
                  message("user", "hidden", display_kind="hidden"), message("user", ["not plain text"]),
                  message("assistant", "tool combo", tool_calls=[{}]), message("assistant", "old", active=0),
                  message("assistant", "compacted", compacted=1), message("assistant", "summary", _compressed_summary=True),
                  message("user", "withheld", withheld="original"), message("user", "<voice_context>private</voice_context>"),
                  message("user", "foreign row") | {"session_id": "other"}]
    # Force a second page while proving hidden content never gets seeded.
    exclusions += [message("user", "hidden", display_kind="hidden")] * 61
    state.rows[home] = [message("user", str(i)) for i in range(30)] + exclusions
    assert post(http, {"history_binding": bind(http).json()["binding"]}).status_code == 200
    assert seeded(openai) == [("user", str(i)) for i in range(6, 30)]
    state.rows[home] = [message("assistant", str(i) * 1400) for i in range(9)] + exclusions
    assert post(http, {"history_binding": bind(http).json()["binding"]}).status_code == 200
    assert seeded(openai) == [("assistant", str(i) * 1200) for i in range(4, 9)]
