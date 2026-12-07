"""Rejoin through the plugin HTTP handlers with Stud Hermes' typed SQLite store."""
import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

pytest.importorskip("persistence_assembly")
from hermes_cli.plugin_host_http_auth import with_hosted_admission


@pytest.fixture
def mounted(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("gpt_live_typed_fixture", root / "dashboard/plugin_api.py")
    assert spec is not None and spec.loader is not None
    api = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, api)
    spec.loader.exec_module(api)
    seen = []
    monkeypatch.setattr(api.gpt_live, "_gpt_live_settings", lambda: {})
    monkeypatch.setattr(api.gpt_live, "_upstream_voice_live", lambda: None)

    def stub(sdp, config, post, ga_config):
        seen.append([(x["role"], x["content"][0]["text"]) for x in config.get("initial_items", [])
                     if x.get("role") in {"user", "assistant"}])
        return {"auth": "subscription", "session": {"id": "rtc_fixture"},
                "transport": {"type": "webrtc", "sdp": "v=0 fixture"}}

    monkeypatch.setattr(api.gpt_live, "_plugin_gpt_live_session", stub)
    inner = FastAPI()
    inner.include_router(api.router)

    @inner.middleware("http")
    async def native_stamp(request: Request, call_next):
        if request.headers.get("x-fixture-native") == "owner":
            request.state.native_http_principal = {"profile_id": str(home)}
        return await call_next(request)

    outer = FastAPI()
    outer.mount("/native", inner)
    outer.mount("/hosted", with_hosted_admission(inner, True))
    outer.mount("/denied", with_hosted_admission(inner, False))
    with TestClient(outer) as client:
        yield client, api, home, seen


def rejoin(client, sid, history, lane):
    headers = {"x-fixture-native": "owner"} if lane == "native" else {}
    bind = client.post(f"/{lane}/gpt-live/history-binding", json={"session_id": sid}, headers=headers)
    assert bind.status_code == 200, bind.text
    body = {"sdp": "v=0 fixture", "history_binding": bind.json()["binding"], **history}
    mint = client.post(f"/{lane}/gpt-live/session", json=body, headers=headers)
    assert mint.status_code == 200, mint.text
    assert client.post(f"/{lane}/gpt-live/session", json=body, headers=headers).status_code == 403


@pytest.mark.parametrize("history", [{}, {"history": []}], ids=["omitted", "empty"])
@pytest.mark.parametrize("lane", ["native", "hosted"])
def test_rejoin_excludes_persisted_voice_from_mixed_chat(mounted, history, lane):
    client, api, home, seen = mounted
    sid = "synthetic-mixed-chat"
    voice = api.voice_calls
    with api.core._hermes_store().open_store(home) as db:
        db.ensure_session(sid, "desktop")
        db.append_messages_batch(sid, [
            {"role": "user", "content": "typed question"},
            voice._row_message({"role": "user", "content": "saved speech", "index": 0}, "fixture:call"),
            voice._row_message({"role": "assistant", "content": "saved spoken reply", "index": 1}, "fixture:call"),
            {"role": "assistant", "content": "typed answer"},
            {"role": "user", "content": "legacy receipt alias", "message_id": "conduit-voice:old:0"},
            {"role": "user", "content": "(voice) legacy chat voice request"},
            {"role": "user", "content": "[Background job started from a Conduit voice conversation. fixture]\n\nlegacy job"},
            {"role": "user", "content": "[The next request from the same Conduit voice conversation. fixture]\n\nlegacy next"},
            {"role": "user", "content": "legacy delegation\n\n[Recent voice conversation, for context only. fixture]\nUser: spoken words"},
            {"role": "user", "content": "[System: hidden synthetic scaffold]"},
            {"role": "user", "content": "typed note about a (voice) label"},
        ])
        assert db.has_platform_message_id(sid, "conduit-voice:fixture:call:0")
        assert db.has_platform_message_id(sid, "conduit-voice:old:0")
    assert client.post("/denied/gpt-live/history-binding", json={"session_id": sid}).status_code == 401
    rejoin(client, sid, history, lane)
    assert seen == [[("user", "typed question"), ("assistant", "typed answer"),
                     ("user", "typed note about a (voice) label")]]


@pytest.mark.parametrize("marker", ["end_reason", "call_tag"])
def test_rejoin_excludes_receiptless_standalone_voice_rows(mounted, marker):
    client, api, home, seen = mounted
    sid = "synthetic-saved-call"
    voice = api.voice_calls
    with api.core._hermes_store().open_store(home) as db:
        db.ensure_session(sid, voice.VOICE_SESSION_SOURCE)
        db.append_messages_batch(sid, [{"role": "user", "content": "unmarked old transcript"},
                                       {"role": "assistant", "content": "unmarked old reply"}])
        if marker == "end_reason":
            db.end_session(sid, voice.VOICE_END_REASON)
        else:
            voice._set_voice_tag(db, sid, {"kind": "call", "engine": "gpt-live"})
    rejoin(client, sid, {"history": []}, "hosted")
    assert seen == [[]]


@pytest.mark.parametrize("source", ["kanban", "tool", "oneshot"])
def test_history_binding_excludes_internal_listing_sources(mounted, source):
    client, api, home, seen = mounted
    sid = "synthetic-internal-session"
    with api.core._hermes_store().open_store(home) as db:
        db.ensure_session(sid, source)
        db.append_messages_batch(sid, [{"role": "user", "content": "not visible in a human picker"}])
    bind = client.post("/hosted/gpt-live/history-binding", json={"session_id": sid})
    assert bind.status_code == 404, bind.text
    assert seen == []
