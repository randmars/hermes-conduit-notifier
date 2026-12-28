"""Offline diagnostics for ``hermes conduit-push test``.

The command must report delivery separately for every current pairing.  It
must never guess a device type from local state: the relay supplies that
metadata for a pairing it still recognizes.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Pytest imports root ``__init__.py`` during collection.  The production
# package has many optional gateway integrations, so keep this focused offline
# CLI test outside that package import path.
sys.modules.setdefault("__init__", types.ModuleType("__init__"))

if "hermes_constants" not in sys.modules:
    constants = types.ModuleType("hermes_constants")
    constants.get_hermes_home = lambda: pathlib.Path(os.environ["HERMES_HOME"])
    sys.modules["hermes_constants"] = constants
if "conduit_push" not in sys.modules:
    package = types.ModuleType("conduit_push")
    package.__path__ = [str(ROOT)]
    sys.modules["conduit_push"] = package


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


cli = _load("conduit_push._cli_test_push_diagnostics", ROOT / "cli.py")


def _state(installation: str) -> dict[str, str]:
    return {
        "installation_id": installation,
        "gateway_id": f"gateway-{installation}",
        "credential": f"{installation}.gateway.secret",
        "relay_url": "https://relay.example",
    }


def _args(**extra: object) -> argparse.Namespace:
    values = {"conduit_push_action": "test", "corrupt": False}
    values.update(extra)
    return argparse.Namespace(**values)


def test_test_push_reports_every_current_pairing_even_after_a_failure(monkeypatch, capsys):
    pairings = [(None, _state("phone-old")), ("phone-current", _state("phone-current"))]
    calls: list[str] = []

    monkeypatch.setattr(cli, "paired_devices", lambda: pairings)
    monkeypatch.setattr(
        cli,
        "pairing_registration",
        lambda state: {"iphone": {"registered": True}},
    )

    def send(event, installation, state, corrupt=False):
        calls.append(installation or "main")
        if state["installation_id"] == "phone-old":
            return {"delivered": False, "reason": "preferences_disabled"}
        return {"delivered": True}

    monkeypatch.setattr(cli, "_send_test_to_pairing", send)

    assert cli.dispatch(_args()) == 1
    assert calls == ["main", "phone-current"]
    assert capsys.readouterr().out.splitlines() == [
        "iPhone (phone-old): delivered=false reason=preferences_disabled",
        "iPhone (phone-current): delivered=true",
    ]


def test_test_push_reports_unavailable_when_relay_lacks_registration_api(monkeypatch, capsys):
    monkeypatch.setattr(cli, "paired_devices", lambda: [(None, _state("phone-old"))])
    monkeypatch.setattr(cli, "pairing_registration", lambda state: None)
    monkeypatch.setattr(cli, "_send_test_to_pairing", lambda *args, **kwargs: pytest.fail("must not send"))

    assert cli.dispatch(_args()) == 1
    assert capsys.readouterr().out.splitlines() == [
        "iPhone (phone-old): registration=unavailable",
    ]

def test_test_push_never_guesses_watch_from_a_saved_pairing_name(monkeypatch, capsys):
    pairings = [(None, {**_state("old-watch-name"), "gateway_name": "Apple Watch"})]
    monkeypatch.setattr(cli, "paired_devices", lambda: pairings)
    monkeypatch.setattr(cli, "pairing_registration", lambda state: {"iphone": {"registered": False}})
    monkeypatch.setattr(cli, "_send_test_to_pairing", lambda *args, **kwargs: pytest.fail("must not send"))

    assert cli.dispatch(_args()) == 1
    assert capsys.readouterr().out.splitlines() == [
        "iPhone (old-watch-name): delivered=false reason=not_registered",
    ]


def test_test_push_corrupts_each_current_iphone_pairing(monkeypatch, capsys):
    pairings = [(None, _state("phone-one")), ("phone-two", _state("phone-two"))]
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(cli, "load_state", lambda: _state("phone-one"))
    monkeypatch.setattr(cli, "build_outgoing", lambda event, state: {"e2e": {"ct": "sealed"}})
    monkeypatch.setattr(cli, "paired_devices", lambda: pairings)
    monkeypatch.setattr(cli, "pairing_registration", lambda state: {"iphone": {"registered": True}})

    def send(event, installation, state, corrupt=False):
        calls.append((installation or "main", corrupt))
        return {"delivered": True}

    monkeypatch.setattr(cli, "_send_test_to_pairing", send)
    assert cli.dispatch(_args(corrupt=True)) == 0
    assert calls == [("main", True), ("phone-two", True)]
    assert capsys.readouterr().out.splitlines() == [
        "iPhone (phone-one): delivered=true",
        "iPhone (phone-two): delivered=true",
    ]

def test_status_prints_current_iphone_registration_only_when_supported(monkeypatch, capsys):
    state = _state("phone-current")
    monkeypatch.setattr(cli, "load_state", lambda: state)
    monkeypatch.setattr(cli.push_proxy, "status", lambda: None)
    monkeypatch.setattr(cli, "e2e_status", lambda state=None: {"enabled": False, "crypto": True})
    monkeypatch.setattr(cli, "state_path", lambda: pathlib.Path("/redacted/state"))
    monkeypatch.setattr(cli, "pairing_registration", lambda value: {"iphone": {"registered": True}})

    assert cli.dispatch(argparse.Namespace(conduit_push_action="status")) == 0
    output = capsys.readouterr().out
    assert "Current iPhone registration: registered" in output
    assert "gateway.secret" not in output


# Imported after the test functions to keep the production import path explicit.
import pytest  # noqa: E402
