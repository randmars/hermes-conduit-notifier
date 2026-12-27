"""conduit_present confirm refuses screen steps, repeats and internal numbers (present_guard).

The first two cases are the asks Rand got on 2026-12-27 and called "annoying asks"."""

import importlib.util
import os
import pathlib
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if "hermes_constants" not in sys.modules:
    _hc = types.ModuleType("hermes_constants")
    _hc.get_hermes_home = lambda: pathlib.Path(os.environ["HERMES_HOME"])
    sys.modules["hermes_constants"] = _hc
if "conduit_push" not in sys.modules:
    _pkg = types.ModuleType("conduit_push")
    _pkg.__path__ = [str(ROOT)]
    sys.modules["conduit_push"] = _pkg


def _load(name, path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


guard = _load("conduit_push.present_guard", ROOT / "present_guard.py")
store_module = _load("conduit_push.present_store", ROOT / "present_store.py")
tool = _load("conduit_push.present_tool", ROOT / "present_tool.py")

NOW = 1_000_000.0
NY = ("Complete NY.gov reCAPTCHA",
      "In Op's open my.ny.gov password-recovery VM browser, complete only the reCAPTCHA human check. Do not press "
      "Continue or change any account setting. Op will then use the existing P11305 reset approval to finish reset.",
      "I completed reCAPTCHA")
BREX = ("Complete Brex two-factor check", "Brex sign-in is at its 2FA prompt in my browser. Enter the code there.",
        "I completed Brex 2FA")


@pytest.mark.parametrize("ask", [NY, BREX])
def test_the_asks_rand_called_annoying_are_refused(ask):
    code, note = guard.refusal(*ask, [], NOW)
    assert code == "screen_step" and "work_propose" in note and "code_from" in note


@pytest.mark.parametrize("label", ["I completed it", "Done", "I've signed in", "Cleared", "I did it"])
def test_a_button_that_reports_the_users_own_act_is_refused(label):
    assert guard.refusal("Shopify sign-in", "Finish the sign-in.", label, [], NOW)[0] == "screen_step"


@pytest.mark.parametrize("title, preview, label", [
    ("Send to Mei?", "**To:** Mei\nRunning 10 minutes late, sorry!", "Send"),
    ("Buy the ferry tickets?", "2 adults, Palma to Ibiza, 14 Jul, EUR 140 on the Amex.", "Buy"),
    ("Delete the 3 draft listings?", "The drafts on the eBay page: lamp, chair, rug.", "Delete"),
    ("Post the review reply?", "Thanks for the kind words! We loved hosting you.", "Post"),
])
def test_ordinary_approvals_pass(title, preview, label):
    assert guard.refusal(title, preview, label, [], NOW) is None


@pytest.mark.parametrize("status", ["confirmed", "declined", "edit", "cancelled"])
def test_the_same_prompt_answered_in_the_last_day_is_not_asked_again(status):
    recent = [{"title": "Send to Mei?", "status": status, "created_at": NOW - 3600}]
    assert guard.refusal("Send to Mei?", "late", "Send", recent, NOW)[0] == "already_asked"
    assert guard.refusal("Send to Mei?", "late", "Send", [{**recent[0], "created_at": NOW - 2 * 86400}], NOW) is None
    assert guard.refusal("Send to Mei?", "late", "Send", [{**recent[0], "status": "waiting"}], NOW) is None
    assert guard.refusal("Send to Jo?", "late", "Send", recent, NOW) is None


def test_a_genuine_delete_with_card_ids_in_its_paths_passes():
    preview = "Delete 25 cleanup candidates:\n- /Volumes/SS080/scratch/.tmp-t_d3472b6d/out (2.1 GB)"
    assert guard.refusal("Delete 25 cleanup candidates (33 GB)?", preview, "Delete listed batch", [], NOW) is None


@pytest.mark.parametrize("title, label", [("Enter IRS sign-in code", "Enter code"),
                                          ("Accept SBA disclosure and sign in", "I accepted and signed in")])
def test_other_screen_steps_seen_this_week_are_refused(title, label):
    preview = "On my browser's page, enter the code / accept and sign in."
    assert guard.refusal(title, preview, label, [], NOW)[0] == "screen_step"


def test_the_tool_refuses_before_anything_is_kept(tmp_path):
    store = store_module.PresentStore(tmp_path, clock=lambda: NOW)
    out = tool._confirm(store, {"title": NY[0], "preview": NY[1], "action_label": NY[2]}, "s1", "op",
                        lambda s: None, lambda: 0.0)
    assert out == {"ok": False, "error": "screen_step", "note": guard.SCREEN_STEP_NOTE}
    assert store._load().get("prompts", []) == []


def test_the_tool_still_keeps_an_ordinary_approval_and_then_refuses_its_repeat(tmp_path):
    store = store_module.PresentStore(tmp_path, clock=lambda: NOW)
    store.exchange({"installation_id": "phone-installation-1", "device": "iPhone", "app_version": "2.0", "results": []})
    args = {"title": "Send to Mei?", "preview": "Running late", "action_label": "Send"}
    first = tool._confirm(store, args, "s1", "op", lambda s: None, lambda: 0.0)
    assert first["ok"] and first["status"] == "waiting", first
    store.cancel(first["id"])
    again = tool._confirm(store, args, "s1", "op", lambda s: None, lambda: 0.0)
    assert again["ok"] is False and again["error"] == "already_asked"
