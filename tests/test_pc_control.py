"""Control from Hermes: the conduit_user_computer tool, its queue and the
routes Conduit for desktop polls."""

import importlib.util
import json
import os
import pathlib
import sys
import threading
import time
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "/api/plugins/conduit_push"

if "hermes_constants" not in sys.modules:
    _hermes_constants = types.ModuleType("hermes_constants")
    _hermes_constants.get_hermes_home = lambda: pathlib.Path(os.environ["HERMES_HOME"])
    sys.modules["hermes_constants"] = _hermes_constants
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


store_mod = _load("conduit_push.pc_control_store", ROOT / "pc_control_store.py")
tool = _load("conduit_push.pc_control_tool", ROOT / "pc_control_tool.py")
_api_spec = importlib.util.spec_from_file_location("conduit_plugin_api_pc_control", ROOT / "dashboard" / "plugin_api.py")
api = importlib.util.module_from_spec(_api_spec)
_api_spec.loader.exec_module(api)

PC = "asuka-computer-1"
SESSION = "20261127_141500_abcdef"


@pytest.fixture(autouse=True)
def no_titles(monkeypatch):
    monkeypatch.setattr(tool.session_titles, "title", lambda key: "Tidy my downloads")


@pytest.fixture(autouse=True)
def no_screen_owners(monkeypatch):
    # The shipped default (stud -> op) is tested by name below; everything else runs with no owner.
    monkeypatch.setattr(store_mod, "DEFAULT_SCREEN_OWNERS", {})


@pytest.fixture()
def store(tmp_path):
    return store_mod.PcControlStore(tmp_path)


class Desktop(threading.Thread):
    """Conduit on the computer: takes each request and answers it."""

    def __init__(self, store, answer, computer=PC):
        super().__init__(daemon=True)
        self.store, self.answer, self.computer = store, answer, computer
        self.seen = []
        self.done = threading.Event()

    def run(self):
        while not self.done.is_set():
            for request in self.store.claim(self.computer):
                self.seen.append(request)
                self.store.answer(request["id"], self.answer(request), computer=self.computer)
            time.sleep(0.01)


def run_tool(store, args, session=SESSION, answer=None, **kw):
    desktop = Desktop(store, answer) if answer else None
    if desktop:
        desktop.start()
    try:
        return tool.handle(args, session_id=session, store=store, sleep=lambda s: time.sleep(0.005), **kw), desktop
    finally:
        if desktop:
            desktop.done.set()
            desktop.join(1)


def test_offline_when_no_computer_asked(store):
    result, _ = run_tool(store, {"action": "capture"})
    assert json.loads(result)["error"] == "offline"
    assert not store.known()


def test_first_action_asks_then_the_chat_keeps_it(store):
    store.note_computer(PC, "Asuka", "windows")
    result, desktop = run_tool(store, {"action": "click", "element": 4},
                               answer=lambda r: {"ok": True, "grant": "allowed", "message": "clicked"})
    assert json.loads(result)["ok"] is True
    assert desktop.seen[0]["needs_ok"] is True and desktop.seen[0]["chat"] == "Tidy my downloads"
    assert desktop.seen[0]["args"] == {"element": 4}
    _, desktop = run_tool(store, {"action": "key", "keys": "enter"}, answer=lambda r: {"ok": True})
    assert desktop.seen[0]["needs_ok"] is False
    # Nothing of the round trip stays behind but the log.
    assert not list((store.root / "requests").iterdir()) and not list((store.root / "results").iterdir())
    log = (store.root / "log.jsonl").read_text().splitlines()
    assert [json.loads(line)["action"] for line in log] == ["click", "key"]
    assert "enter" not in "".join(log)


def test_another_chat_asks_and_takes_over_once_idle(tmp_path):
    now = [1000.0]
    store = store_mod.PcControlStore(tmp_path, clock=lambda: now[0])
    store.note_computer(PC, "Asuka", "windows")
    first, _ = run_tool(store, {"action": "capture"}, answer=lambda r: {"ok": True, "grant": "allowed"})
    assert json.loads(first)["ok"] is True
    now[0] += store_mod.CONTROLLING_S + 1
    store.note_computer(PC, "Asuka", "windows")
    _, desktop = run_tool(store, {"action": "capture"}, session="other-session",
                          answer=lambda r: {"ok": True, "grant": "allowed"})
    assert desktop and desktop.seen[0]["needs_ok"] is True and desktop.seen[0]["takes_over"] == "Tidy my downloads"
    assert store.grant(PC)["session"] == "other-session"


def test_denied_and_stopped_tell_the_bot_not_to_retry(store):
    store.note_computer(PC, "Asuka", "windows")
    result, _ = run_tool(store, {"action": "capture"}, answer=lambda r: {"ok": False, "grant": "denied"})
    assert json.loads(result)["error"] == "denied"
    assert store.grant(PC)["state"] == "denied"
    result, _ = run_tool(store, {"action": "capture"}, answer=lambda r: {"ok": False, "code": "stopped"})
    assert json.loads(result)["error"] == "stopped"


def test_turning_a_chat_down_leaves_the_chat_that_has_it(store):
    store.record_grant(PC, SESSION, "allowed", "A")
    store.record_grant(PC, "other", "denied", "B")
    assert store.grant(PC)["session"] == SESSION


def test_stop_answers_what_waits_and_forgets_the_grant(store):
    store.note_computer(PC, "Asuka", "windows")
    store.record_grant(PC, SESSION, "allowed", "A")
    request = store.add_request(PC, SESSION, "A", "capture", {})
    assert store.stop(PC) == 1
    assert store.take_result(request["id"])["code"] == "stopped"
    assert store.grant(PC) is None and store.needs_ok(PC, SESSION)


def test_picks_a_computer_by_name_when_two_are_online(store):
    store.note_computer(PC, "Asuka", "windows")
    store.note_computer("mac-computer-1", "Agriass-Air", "mac")
    result, _ = run_tool(store, {"action": "capture"})
    assert json.loads(result)["error"] == "which_computer"
    result, _ = run_tool(store, {"action": "capture", "computer": "nope"})
    assert json.loads(result)["error"] == "unknown_computer"
    desktop = Desktop(store, lambda r: {"ok": True}, computer="mac-computer-1")
    desktop.start()
    try:
        result = tool.handle({"action": "capture", "computer": "agriass-air"}, session_id=SESSION, store=store,
                             sleep=lambda s: time.sleep(0.005))
    finally:
        desktop.done.set()
    assert json.loads(result)["computer"] == "Agriass-Air"


def test_a_computer_quiet_too_long_is_offline(tmp_path):
    now = [1000.0]
    store = store_mod.PcControlStore(tmp_path, clock=lambda: now[0])
    store.note_computer(PC, "Asuka", "windows")
    now[0] += store_mod.ONLINE_S + 1
    assert not store.online() and store.known()


def test_a_claimed_request_whose_tool_went_away_is_swept_with_its_result(tmp_path):
    now = [1000.0]
    store = store_mod.PcControlStore(tmp_path, clock=lambda: now[0])
    store.note_computer(PC, "Asuka", "windows")
    request = store.add_request(PC, SESSION, "A", "capture", {})
    assert store.claim(PC)
    assert store.answer(request["id"], {"ok": True, "image": "aGk="}, computer=PC)
    now[0] += store_mod.STALE_S + 1
    store.has_waiting(PC)
    assert not list((store.root / "requests").iterdir())
    assert not list((store.root / "results").iterdir())


def test_stop_takes_waiting_actions_off_the_queue_and_keeps_answers(store):
    store.note_computer(PC, "Asuka", "windows")
    waiting = store.add_request(PC, SESSION, "A", "click", {"element": 1})
    ran = store.add_request(PC, SESSION, "A", "capture", {})
    store.claim(PC)
    store.add_request(PC, SESSION, "A", "type", {"text": "x"})
    store.answer(ran["id"], {"ok": True}, computer=PC)
    assert store.stop(PC) == 2
    assert store.claim(PC) == []
    assert store.take_result(ran["id"]) == {"ok": True}
    assert store.take_result(waiting["id"]) == {"ok": False, "code": "stopped"}


def test_a_stopped_request_that_couldnt_move_still_never_runs(store, monkeypatch):
    store.note_computer(PC, "Asuka", "windows")
    store.add_request(PC, SESSION, "A", "click", {"element": 1})
    real = store_mod.os.replace

    def held(src, dst, *rest):
        if str(src).endswith(".json") and str(dst).endswith(".claimed"):
            raise PermissionError("in use")
        return real(src, dst, *rest)
    monkeypatch.setattr(store_mod.os, "replace", held)
    assert store.stop(PC) == 1
    monkeypatch.undo()
    assert store.claim(PC) == []


def test_an_answer_after_the_tool_gave_up_is_not_kept(store):
    store.note_computer(PC, "Asuka", "windows")
    request = store.add_request(PC, SESSION, "A", "capture", {})
    store.claim(PC)
    store.drop(request["id"])
    assert store.answer(request["id"], {"ok": True}, computer=PC) is False
    assert not list((store.root / "results").iterdir())


def test_a_poll_that_takes_a_request_as_stop_answers_it_never_runs_it(store, monkeypatch):
    # The poll checked for an answer before Stop wrote one, then took the request.
    store.note_computer(PC, "Asuka", "windows")
    request = store.add_request(PC, SESSION, "A", "click", {"element": 1})
    real = store_mod.os.replace

    def stop_lands_first(src, dst, *rest):
        if str(src).endswith(f"{request['id']}.json") and str(dst).endswith(".claimed"):
            store._write_file(store.root / "results" / f"{request['id']}.json", {"ok": False, "code": "stopped"})
        return real(src, dst, *rest)
    monkeypatch.setattr(store_mod.os, "replace", stop_lands_first)
    assert store.claim(PC) == []
    monkeypatch.undo()
    assert store.take_result(request["id"]) == {"ok": False, "code": "stopped"}


def test_stop_waits_for_a_poll_taking_requests_under_the_queues_lock(store, monkeypatch):
    # notifier#1145 review: Stop's check and write can't fall between a poll's take and its re-check.
    store.note_computer(PC, "Asuka", "windows")
    request = store.add_request(PC, SESSION, "A", "click", {"element": 1})
    real = store_mod.os.replace
    stopper = None
    stopped = threading.Event()

    def stop_during_take(src, dst, *rest):
        nonlocal stopper
        if stopper is None and str(src).endswith(f"{request['id']}.json"):
            stopper = threading.Thread(target=lambda: (store.stop(PC), stopped.set()))
            stopper.start()
            time.sleep(0.2)
            assert not stopped.is_set(), "Stop ran while the poll held the queue"
        return real(src, dst, *rest)
    monkeypatch.setattr(store_mod.os, "replace", stop_during_take)
    taken = store.claim(PC)
    stopper.join(5)
    monkeypatch.undo()
    # Taken before Stop: it runs, and Stop's answer waits for the computer's own.
    assert [item["id"] for item in taken] == [request["id"]]
    assert stopped.is_set()


def test_an_action_queued_as_stop_is_pressed_never_runs_unasked(store, monkeypatch):
    # notifier#1167: add_request's grant read and its write hold the queue's lock, so
    # Stop can't fall between them and leave an unasked action for the next poll.
    store.note_computer(PC, "Asuka", "windows")
    store.record_grant(PC, SESSION, "allowed", "A")
    real = store.needs_ok
    stopper = None
    stopped = threading.Event()

    def stop_after_the_read(computer, session):
        nonlocal stopper
        answer = real(computer, session)
        if stopper is None:
            stopper = threading.Thread(target=lambda: (store.stop(PC), stopped.set()))
            stopper.start()
            time.sleep(0.2)
            assert not stopped.is_set(), "Stop ran between the grant read and the write"
        return answer
    monkeypatch.setattr(store, "needs_ok", stop_after_the_read)
    request = store.add_request(PC, SESSION, "A", "type", {"text": "hi"})
    stopper.join(5)
    monkeypatch.undo()
    assert stopped.is_set()
    # Written before Stop's scan: Stop answered it, so no poll runs it.
    assert request["needs_ok"] is False
    assert store.claim(PC) == []
    assert store.take_result(request["id"]) == {"ok": False, "code": "stopped"}
    # The next action, after Stop, asks again.
    assert store.add_request(PC, SESSION, "A", "type", {"text": "hi"})["needs_ok"] is True


def test_stop_waits_for_an_answer_being_written_so_the_answer_stands(store, monkeypatch):
    # notifier#1146 review: Stop's check and its stopped write can't fall either side of an answer.
    store.note_computer(PC, "Asuka", "windows")
    request = store.add_request(PC, SESSION, "A", "click", {"element": 1})
    store.claim(PC)
    real = store._write_file
    stopper = None
    stopped = threading.Event()

    def stop_during_answer(path, data):
        nonlocal stopper
        if stopper is None and "results" in str(path) and data.get("ok") is True:
            stopper = threading.Thread(target=lambda: (store.stop(PC), stopped.set()))
            stopper.start()
            time.sleep(0.2)
            assert not stopped.is_set(), "Stop ran while the answer was being written"
        real(path, data)
    monkeypatch.setattr(store, "_write_file", stop_during_answer)
    assert store.answer(request["id"], {"ok": True}, computer=PC) is True
    stopper.join(5)
    monkeypatch.undo()
    assert stopped.is_set()
    assert store.take_result(request["id"]) == {"ok": True}


def test_an_answer_the_tool_read_at_once_counts_as_taken(store, monkeypatch):
    store.note_computer(PC, "Asuka", "windows")
    request = store.add_request(PC, SESSION, "A", "capture", {})
    store.claim(PC)
    real = store._write_file

    def read_at_once(path, data):
        real(path, data)
        if "results" in str(path):
            assert store.take_result(request["id"]) == {"ok": True}
    monkeypatch.setattr(store, "_write_file", read_at_once)
    assert store.answer(request["id"], {"ok": True}, computer=PC) is True


def test_no_answer_in_time_drops_the_request(store, monkeypatch):
    store.note_computer(PC, "Asuka", "windows")
    monkeypatch.setattr(tool, "ASK_WAIT_S", 0.05)
    result, _ = run_tool(store, {"action": "capture"})
    assert json.loads(result)["error"] == "no_answer"
    assert not list((store.root / "requests").iterdir())


def test_screenshot_comes_back_as_an_image_with_elements(store):
    store.note_computer(PC, "Asuka", "windows")
    store.record_grant(PC, SESSION, "allowed", "A")
    elements = [{"index": 1, "role": "Button", "label": "Close", "bounds": [10, 0, 40, 30]}]
    result, _ = run_tool(store, {"action": "capture"},
                         answer=lambda r: {"ok": True, "image": "aGk=", "mime": "image/png", "elements": elements,
                                           "window_title": "Conduit", "width": 1394, "height": 1568})
    assert result["_multimodal"] is True
    assert result["content"][1]["image_url"]["url"] == "data:image/png;base64,aGk="
    assert "#1 Button 'Close' @ (10, 0, 40, 30)" in result["text_summary"]


@pytest.mark.parametrize("args, fragment", [
    ({"action": "click"}, "needs element"),
    ({"action": "type", "text": ""}, "needs text"),
    ({"action": "drag", "from_element": 1}, "drag needs"),
    ({"action": "launch_app"}, "needs app"),
    ({"action": "wait", "seconds": "about 5"}, "seconds is a number"),
    ({"action": "wait", "seconds": -1}, "seconds is a number"),
    ({"action": "explode"}, "action must be"),
])
def test_bad_args_never_reach_the_computer(store, args, fragment):
    store.note_computer(PC, "Asuka", "windows")
    result, _ = run_tool(store, args)
    assert fragment in json.loads(result)["note"]
    assert not (store.root / "requests").exists() or not list((store.root / "requests").iterdir())


def test_a_subagent_cant_drive_it(store):
    store.note_computer(PC, "Asuka", "windows")
    result, _ = run_tool(store, {"action": "capture"}, is_child=lambda s: True)
    assert json.loads(result)["error"] == "subagent"


# --- Routes ---------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api.core, "_calls_home", lambda: tmp_path)
    monkeypatch.setattr(api.pc_control, "_pc_limiter", api.core._MintLimiter(1000, 60))
    app = FastAPI()
    app.include_router(api.router, prefix=BASE)
    http = TestClient(app)
    http.store = store_mod.PcControlStore(tmp_path)
    return http


def test_next_marks_the_computer_online_and_hands_over_work(client):
    response = client.get(f"{BASE}/pc/next", params={"computer": PC, "name": "Asuka", "platform": "windows",
                                                      "wait": 0})
    assert response.status_code == 200 and response.json()["requests"] == []
    assert response.headers["cache-control"] == "no-store"
    assert client.store.online()[PC]["name"] == "Asuka"
    request = client.store.add_request(PC, SESSION, "A", "capture", {"mode": "som"})
    taken = client.get(f"{BASE}/pc/next", params={"computer": PC, "wait": 0}).json()["requests"]
    assert [item["id"] for item in taken] == [request["id"]]
    # Taken once: a second poll doesn't run it again.
    assert client.get(f"{BASE}/pc/next", params={"computer": PC, "wait": 0}).json()["requests"] == []
    answered = client.post(f"{BASE}/pc/result", json={"computer": PC, "id": request["id"], "result": {"ok": True}})
    assert answered.json()["taken"] is True
    assert client.store.take_result(request["id"]) == {"ok": True}


def test_busy_and_stop_through_the_desktop_polling_routes(client):
    params = {"computer": PC, "name": "Stud", "platform": "mac", "wait": 0}
    assert client.get(f"{BASE}/pc/next", params=params).json()["requests"] == []

    def perform(session, needs_ok):
        results = []
        worker = threading.Thread(target=lambda: results.append(run_tool(
            client.store, {"action": "capture"}, session=session)[0]), daemon=True)
        worker.start()
        polled = client.get(f"{BASE}/pc/next", params={**params, "wait": 2}).json()["requests"]
        assert len(polled) == 1 and polled[0]["needs_ok"] is needs_ok
        result = {"ok": True, **({"grant": "allowed"} if needs_ok else {})}
        assert client.post(f"{BASE}/pc/result", json={"id": polled[0]["id"], "computer": PC,
                                                     "result": result}).json()["taken"] is True
        worker.join(3)
        assert len(results) == 1 and json.loads(results[0])["ok"] is True

    perform(SESSION, True)
    blocked, _ = run_tool(client.store, {"action": "capture"}, session="other-session")
    assert json.loads(blocked).get("error") == "busy"
    assert client.get(f"{BASE}/pc/next", params=params).json()["requests"] == []
    perform(SESSION, False)
    assert client.post(f"{BASE}/pc/stop", json={"computer": PC}).status_code == 200
    perform("other-session", True)


def test_next_waits_for_work_that_arrives(client):
    client.store.note_computer(PC, "Asuka", "windows")
    timer = threading.Timer(0.3, lambda: client.store.add_request(PC, SESSION, "A", "capture", {}))
    timer.start()
    started = time.monotonic()
    taken = client.get(f"{BASE}/pc/next", params={"computer": PC, "wait": 5}).json()["requests"]
    assert len(taken) == 1 and time.monotonic() - started < 3


def test_another_computers_answer_is_refused(client):
    request = client.store.add_request(PC, SESSION, "A", "capture", {})
    answered = client.post(f"{BASE}/pc/result",
                           json={"computer": "someone-else-1", "id": request["id"], "result": {"ok": True}})
    assert answered.json()["taken"] is False


def test_stop_and_turning_off(client):
    client.store.note_computer(PC, "Asuka", "windows")
    client.store.record_grant(PC, SESSION, "allowed", "A")
    assert client.post(f"{BASE}/pc/stop", json={"computer": PC}).json()["stopped"] == 0
    assert client.store.grant(PC) is None
    assert client.delete(f"{BASE}/pc/computer", params={"computer": PC}).status_code == 200
    assert client.store.computers() == {}


def test_a_bad_computer_id_is_a_400(client):
    response = client.get(f"{BASE}/pc/next", params={"computer": "../x", "wait": 0})
    assert response.status_code == 400


# --- The ask on the phone (stage 2) -------------------------------------------------

present_mod = _load("conduit_push.present_store", ROOT / "present_store.py")
PHONE = "phone-install-1"


def _phone(present, features=("pc-asks",), results=()):
    return present.exchange({"installation_id": PHONE, "features": list(features), "results": list(results)})


@pytest.mark.parametrize("other_profile", [False, True], ids=["same-profile", "another-profile"])
def test_a_competing_chat_cannot_prompt_on_the_mac_or_phone(tmp_path, other_profile):
    first = store_mod.PcControlStore(tmp_path)
    second_home = tmp_path / "profiles" / "second" if other_profile else tmp_path
    second = store_mod.PcControlStore(second_home)
    present = present_mod.PresentStore(second_home)
    _phone(present)
    for store in (first, second):
        store.note_computer(PC, "Stud", "mac")
    action = {"action": "capture"}
    _, desktop = run_tool(first, action, answer=lambda r: {"ok": True, "grant": "allowed"})
    assert desktop and desktop.seen[0]["needs_ok"] is True

    pushed = []
    for _ in range(3):
        result, desktop = run_tool(second, action, session="other-session", present=present,
                                   push=pushed.append, answer=lambda r: {"ok": True, "grant": "allowed"})
        assert json.loads(result).get("error") == "busy"
        assert desktop and desktop.seen == [] and pushed == [] and _phone(present)["prompts"] == []
        result, desktop = run_tool(first, action, answer=lambda r: {"ok": True})
        assert json.loads(result)["ok"] is True and desktop and desktop.seen[0]["needs_ok"] is False

    first.stop(PC)
    _, desktop = run_tool(second, action, session="other-session", present=present,
                          push=pushed.append, answer=lambda r: {"ok": True, "grant": "allowed"})
    assert desktop and desktop.seen[0]["needs_ok"] is True and len(pushed) == 1


def test_competing_first_actions_only_make_one_ask_when_the_mac_was_idle(tmp_path):
    first = store_mod.PcControlStore(tmp_path)
    other_home = tmp_path / "profiles" / "second"
    second = store_mod.PcControlStore(other_home)
    first_phone = present_mod.PresentStore(tmp_path)
    second_phone = present_mod.PresentStore(other_home)
    for phone in (first_phone, second_phone):
        _phone(phone)
    for store in (first, second):
        store.note_computer(PC, "Stud", "mac")
    asking, resume = threading.Event(), threading.Event()
    owner_results, second_pushes = [], []

    def hold_first_ask(_event):
        asking.set()
        if not resume.wait(5):
            raise RuntimeError("test didn't release held phone ask")

    owner = threading.Thread(target=lambda: owner_results.append(run_tool(
        first, {"action": "capture"}, present=first_phone, push=hold_first_ask,
        answer=lambda r: {"ok": True, "grant": "allowed"})), daemon=True)
    owner.start()
    try:
        assert asking.wait(3)
        assert not first.has_waiting(PC)  # the reservation is earlier than the desktop queue
        result, desk = run_tool(second, {"action": "capture"}, session="other-session",
                                present=second_phone, push=second_pushes.append,
                                answer=lambda r: {"ok": True, "grant": "allowed"})
        assert json.loads(result).get("error") == "busy"
        assert desk and not desk.seen and not second_pushes and not _phone(second_phone)["prompts"]
    finally:
        resume.set()
        owner.join(5)
    assert len(owner_results) == 1
    result, desk = owner_results[0]
    assert json.loads(result)["ok"] is True and desk and desk.seen[0]["needs_ok"] is True


def test_switching_profiles_does_not_reuse_the_previous_chats_grant(tmp_path):
    now = [1000.0]
    primary = store_mod.PcControlStore(tmp_path, clock=lambda: now[0])
    secondary = store_mod.PcControlStore(tmp_path / "profiles" / "second", clock=lambda: now[0])
    action = {"action": "capture"}
    allow = lambda r: {"ok": True, "grant": "allowed"}
    primary.note_computer(PC, "Stud", "mac")
    run_tool(primary, action, answer=allow)
    now[0] += store_mod.CONTROLLING_S + 1
    secondary.note_computer(PC, "Stud", "mac")
    # Use the same session ID on purpose: approval must include the profile.
    result, desk = run_tool(secondary, action, answer=allow)
    assert json.loads(result)["ok"] and desk and desk.seen[0]["needs_ok"]
    now[0] += store_mod.CONTROLLING_S + 1
    primary.note_computer(PC, "Stud", "mac")
    assert primary.grant(PC) and not primary.needs_ok(PC, SESSION)  # stale local grant still on disk
    result, desk = run_tool(primary, action, answer=lambda r: {"ok": False, "grant": "denied"})
    assert json.loads(result)["error"] == "denied" and desk and desk.seen[0]["needs_ok"]
    secondary.note_computer(PC, "Stud", "mac")
    result, desk = run_tool(secondary, action, answer=lambda r: {"ok": True})
    assert json.loads(result)["ok"] and desk and not desk.seen[0]["needs_ok"]


def test_the_ask_goes_to_a_phone_that_shows_them_and_its_allow_lets_the_chat_in(store, tmp_path):
    present = present_mod.PresentStore(tmp_path)
    _phone(present)
    store.note_computer(PC, "Asuka", "windows")
    pushed = []

    def desktop_answer(request):
        # The computer follows the phone's copy: the phone answers first.
        prompt = _phone(present)["prompts"][0]
        assert prompt["pc"] == {"computer": PC, "name": "Asuka", "bot": ""}
        assert prompt["title"] == "Allow Hermes to control Asuka?" and "Tidy my downloads" in prompt["preview"]
        assert "session_id" not in prompt or not prompt["session_id"]
        _phone(present, results=[{"id": prompt["id"], "outcome": "confirmed"}])
        assert present.pc_ask(request["ask"])["status"] == "confirmed"
        # Its own dialog's late answer can't overturn it.
        assert present.settle_pc(request["ask"], False, computer=PC) == "confirmed"
        return {"ok": True, "grant": "allowed"}

    result, desktop = run_tool(store, {"action": "capture"}, answer=desktop_answer, present=present,
                               push=pushed.append)
    assert json.loads(result)["ok"] is True
    assert desktop.seen[0]["ask"] and pushed[0]["type"] == "phone.changes" and pushed[0]["mode"] == "alert"
    assert store.grant(PC)["state"] == "allowed"
    # Nothing waits on the phone afterwards, and the chat's next action doesn't ask.
    assert _phone(present)["prompts"] == []
    _, desktop = run_tool(store, {"action": "capture"}, answer=lambda r: {"ok": True}, present=present,
                          push=pushed.append)
    assert "ask" not in desktop.seen[0] and len(pushed) == 1


def test_a_phone_without_the_feature_gets_no_ask_and_the_computer_still_asks(store, tmp_path):
    present = present_mod.PresentStore(tmp_path)
    _phone(present, features=())
    store.note_computer(PC, "Asuka", "windows")
    pushed = []
    _, desktop = run_tool(store, {"action": "capture"}, answer=lambda r: {"ok": True, "grant": "allowed"},
                          present=present, push=pushed.append)
    assert desktop.seen[0]["needs_ok"] is True and "ask" not in desktop.seen[0] and pushed == []


def test_an_ask_nobody_answered_leaves_the_phone_when_the_tool_gives_up(store, tmp_path, monkeypatch):
    present = present_mod.PresentStore(tmp_path)
    _phone(present)
    store.note_computer(PC, "Asuka", "windows")
    monkeypatch.setattr(tool, "ASK_WAIT_S", 0.05)
    result, _ = run_tool(store, {"action": "capture"}, present=present, push=lambda e: None)
    assert json.loads(result)["error"] == "no_answer"
    assert _phone(present)["prompts"] == []


def test_a_phone_edit_or_decline_is_a_no_and_never_an_outcome_for_chats(tmp_path):
    present = present_mod.PresentStore(tmp_path)
    _phone(present)
    prompt = present.ask_pc("Allow?", "Chat: A", pc={"computer": PC, "request": "request-0001", "name": "Asuka"})
    _phone(present, results=[{"id": prompt["id"], "outcome": "edit", "edit_text": "no"}])
    assert present.pc_ask(prompt["id"])["status"] == "declined"
    assert present.status() == [] and present.unreported_outcomes() == []
    # Another computer can't settle it.
    other = present.ask_pc("Allow?", "Chat: A", pc={"computer": PC, "request": "request-0002", "name": "Asuka"})
    assert present.settle_pc(other["id"], True, computer="someone-else-1") == "gone"
    assert present.settle_pc(other["id"], True, computer=PC) == "confirmed"
    # Answered on the computer, so it isn't marked as a phone's tap (hermes-conduit#3424).
    settled = present.pc_ask(other["id"])
    assert settled["via"] == "computer"
    # A phone's answer stays a tap.
    assert present.pc_ask(prompt["id"])["via"] == "tap"


def test_ask_routes_follow_and_settle_the_phones_copy(client, tmp_path):
    present = present_mod.PresentStore(tmp_path)
    _phone(present)
    prompt = present.ask_pc("Allow?", "Chat: A", pc={"computer": PC, "request": "request-0001", "name": "Asuka"})
    ask = lambda computer=PC: client.get(f"{BASE}/pc/ask", params={"computer": computer, "id": prompt["id"]}).json()
    assert ask()["status"] == "waiting"
    assert ask("someone-else-1")["status"] == "gone"
    settled = client.post(f"{BASE}/pc/ask", json={"computer": PC, "id": prompt["id"], "answer": "denied"}).json()
    assert settled["status"] == "denied" and ask()["status"] == "denied"
    # The first answer stands.
    again = client.post(f"{BASE}/pc/ask", json={"computer": PC, "id": prompt["id"], "answer": "allowed"}).json()
    assert again["status"] == "denied"
    assert client.post(f"{BASE}/pc/ask", json={"computer": PC, "id": prompt["id"], "answer": "maybe"}).status_code == 400


def test_state_says_who_is_controlling_and_stop_from_the_phone_reaches_the_computer(client):
    client.store.note_computer(PC, "Asuka", "windows")
    assert client.get(f"{BASE}/pc/state").json()["controlling"] == []
    client.store.record_grant(PC, SESSION, "allowed", "Tidy my downloads")
    controlling = client.get(f"{BASE}/pc/state").json()["controlling"]
    assert [(item["computer"], item["name"], item["session"], item["chat"]) for item in controlling] == [
        (PC, "Asuka", SESSION, "Tidy my downloads")]
    assert client.get(f"{BASE}/pc/next", params={"computer": PC, "wait": 0}).json()["stopped"] is False
    started = time.monotonic()
    threading.Timer(0.3, lambda: client.post(f"{BASE}/pc/stop", json={"computer": PC})).start()
    polled = client.get(f"{BASE}/pc/next", params={"computer": PC, "wait": 10}).json()
    # The open poll comes back once Stop is pressed elsewhere, so the computer's bar goes.
    assert polled["stopped"] is True and time.monotonic() - started < 3
    assert client.get(f"{BASE}/pc/state").json()["controlling"] == []


def test_a_chat_that_stopped_acting_isnt_controlling(tmp_path):
    now = [1000.0]
    store = store_mod.PcControlStore(tmp_path, clock=lambda: now[0])
    store.note_computer(PC, "Asuka", "windows")
    store.record_grant(PC, SESSION, "allowed", "A")
    assert len(store.controlling()) == 1
    now[0] += store_mod.CONTROLLING_S + 1
    assert store.controlling() == []


def test_stop_while_the_first_action_ran_lets_nobody_back_in(store):
    store.note_computer(PC, "Asuka", "windows")

    def answer(request):
        store.stop(PC)  # pressed on the phone while the action ran
        return {"ok": True, "grant": "allowed"}

    run_tool(store, {"action": "capture"}, answer=answer)
    assert store.grant(PC) is None


def test_stop_before_the_first_action_is_queued_cancels_it(store, tmp_path):
    present = present_mod.PresentStore(tmp_path)
    _phone(present)
    store.note_computer(PC, "Stud", "mac")
    result, desktop = run_tool(store, {"action": "capture"}, present=present,
                               push=lambda _: store.stop(PC), answer=lambda r: {"ok": True, "grant": "allowed"})
    assert json.loads(result)["error"] == "stopped"
    assert desktop and not desktop.seen and _phone(present)["prompts"] == []
    assert store.grant(PC) is None


def test_invalid_arbitration_state_does_not_prevent_stop(store):
    store.note_computer(PC, "Stud", "mac")
    run_tool(store, {"action": "capture"}, answer=lambda r: {"ok": True, "grant": "allowed"})
    (store.root / "control" / f"{PC}.json").write_text("{broken")
    request = store.add_request(PC, SESSION, "A", "capture", {})
    assert store.stop(PC) == 1
    assert store.grant(PC) is None and store.take_result(request["id"])["code"] == "stopped"
    result, desktop = run_tool(store, {"action": "capture"}, answer=lambda r: {"ok": True, "grant": "allowed"})
    assert json.loads(result)["error"] == "unavailable" and desktop and not desktop.seen


def test_a_long_name_still_reaches_the_phone_and_a_finished_ask_never_breaks_loads(store, tmp_path):
    present = present_mod.PresentStore(tmp_path)
    _phone(present)
    store.note_computer(PC, "A" * 64, "windows")
    _, desktop = run_tool(store, {"action": "capture"}, answer=lambda r: {"ok": True, "grant": "allowed"},
                          present=present, push=lambda e: None)
    assert desktop.seen[0].get("ask")
    # A finished computer's ask left unreported (a hand-edited file) loads fine.
    path = tmp_path / present_mod.FILE_NAME
    state = json.loads(path.read_text())
    for prompt in state["prompts"]:
        prompt["reported"] = False
    path.write_text(json.dumps(state))
    assert _phone(present)["prompts"] == []


def test_turn_note_names_online_computers_and_the_tool(tmp_path):
    clock = [1000.0]
    store = store_mod.PcControlStore(tmp_path, clock=lambda: clock[0])
    assert tool.note(store) is None
    store.note_computer(PC, "Asuka", "windows")
    store.note_computer("mac-computer-1", "Agriass-Air", "mac")
    text = tool.note(store)
    assert "Agriass-Air, Asuka" in text and "conduit_user_computer" in text and "computer_use" in text
    # Offline: no line, though the tool stays listed (known for 30 days).
    clock[0] += store_mod.ONLINE_S + 1
    assert tool.note(store) is None
    assert store.known()


def test_turn_note_never_raises(tmp_path):
    class Broken:
        def online(self):
            raise OSError("unreadable")

    assert tool.note(Broken()) is None


def test_a_computers_ask_that_cant_be_read_raises_rather_than_reading_as_gone(tmp_path, monkeypatch):
    # The computer's dialog keeps following an ask it can't read for a moment
    # (hermes-conduit#3424): it must not close as if the ask were gone.
    present = present_mod.PresentStore(tmp_path)
    _phone(present)
    prompt = present.ask_pc("Allow Hermes to control Asuka?", "Chat: A",
                            pc={"computer": PC, "request": "req-1", "name": "Asuka", "bot": ""})
    real = type(present.path).read_text

    def busy(path, *args, **kwargs):
        if path == present.path:
            raise PermissionError("busy")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(type(present.path), "read_text", busy)
    with pytest.raises(OSError):
        present.pc_ask(prompt["id"])
    monkeypatch.undo()
    assert present.pc_ask(prompt["id"])["status"] == "waiting"


def test_worker_never_controls_the_computer(store, monkeypatch):
    """HERMES_KANBAN_TASK short-circuits before reserve_action — no lock, no ask, no queue."""
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_x")
    store.note_computer(PC, "Asuka", "windows")
    result, desktop = run_tool(store, {"action": "capture"}, answer=lambda r: {"ok": True, "grant": "allowed"})
    assert json.loads(result)["error"] == "worker"
    assert desktop is not None and desktop.seen == []
    assert not (store.root / "requests").exists() or not list((store.root / "requests").iterdir())
    # A second chat is free to take the computer (worker held no reservation).
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    ok, desktop = run_tool(store, {"action": "capture"}, session="other-session",
                           answer=lambda r: {"ok": True, "grant": "allowed"})
    assert json.loads(ok)["ok"] is True and desktop.seen and desktop.seen[0]["needs_ok"] is True


class _AskPresent:
    def __init__(self, status):
        self.status = status

    def ask_pc(self, *a, **k):
        return {"id": "ask12345"}

    def pc_ask(self, _id):
        return {"status": self.status}

    def withdraw_pc(self, _id):
        return "cancelled"


def test_an_expired_ask_reported_denied_reads_as_no_answer(store):
    store.note_computer(PC, "Asuka", "windows")
    denied = lambda r: {"ok": False, "grant": "denied"}
    result, _ = run_tool(store, {"action": "capture"}, answer=denied, present=_AskPresent("expired"),
                         push=lambda e: None)
    assert json.loads(result)["error"] == "no_answer"
    assert store.grant(PC) is None or store.grant(PC)["state"] != "denied"
    result, _ = run_tool(store, {"action": "capture"}, answer=denied, present=_AskPresent("cancelled"),
                         push=lambda e: None)
    assert json.loads(result)["error"] == "no_answer"
    assert store.grant(PC) is None or store.grant(PC)["state"] != "denied"
    result, _ = run_tool(store, {"action": "capture"}, answer=denied, present=_AskPresent("declined"),
                         push=lambda e: None)
    assert json.loads(result)["error"] == "denied"


def test_denied_while_present_still_waiting_stays_denied(store):
    """Real Don't-Allow can race while present is waiting — must not become no_answer."""
    store.note_computer(PC, "Asuka", "windows")
    denied = lambda r: {"ok": False, "grant": "denied"}
    result, _ = run_tool(store, {"action": "capture"}, answer=denied, present=_AskPresent("waiting"),
                         push=lambda e: None)
    assert json.loads(result)["error"] == "denied"
    grant = store.grant(PC)
    assert grant is not None and grant["state"] == "denied"


# --- One screen holder (Rand, 2026-12-07) -------------------------------------------

ALLOW = lambda r: {"ok": True, "grant": "allowed"}
BOT_CHAT = lambda session: session == SESSION


@pytest.fixture()
def stud_owned_by_op(monkeypatch):
    monkeypatch.setattr(store_mod, "DEFAULT_SCREEN_OWNERS", {"stud": "op"})


def _installation(tmp_path, clock=time.time):
    """Op's and Junkie's stores on one installation, with Stud online in both, and Junkie's phone."""
    op = store_mod.PcControlStore(tmp_path / "profiles" / "op", clock=clock)
    junkie = store_mod.PcControlStore(tmp_path / "profiles" / "junkie", clock=clock)
    for one in (op, junkie):
        one.note_computer(PC, "stud", "mac")
    present = present_mod.PresentStore(tmp_path / "profiles" / "junkie")
    _phone(present)
    return op, junkie, present


def test_the_shipped_default_is_stud_held_by_op(monkeypatch, tmp_path):
    monkeypatch.undo()
    assert store_mod.DEFAULT_SCREEN_OWNERS == {"stud": "op"}
    store = store_mod.PcControlStore(tmp_path)
    assert store.screen_owner("Stud") == "op" and store.screen_owner("mars-maxi") == ""


def test_the_screen_owners_bot_chat_is_asked_once_then_holds_until_stop(tmp_path, stud_owned_by_op):
    now = [1000.0]
    op, _, _ = _installation(tmp_path, clock=lambda: now[0])
    present = present_mod.PresentStore(tmp_path / "profiles" / "op")
    _phone(present)
    pushed = []
    run = lambda answer: run_tool(op, {"action": "capture"}, profile="op", is_bot_chat=BOT_CHAT, present=present,
                                  push=pushed.append, answer=answer)
    result, desktop = run(ALLOW)
    assert json.loads(result)["ok"] is True and desktop.seen[0]["needs_ok"] is True and len(pushed) == 1
    # Job after job, hours apart: never asked again, never released.
    for _ in range(3):
        now[0] += 3 * 3600
        op.note_computer(PC, "stud", "mac")
        result, desktop = run(lambda r: {"ok": True})
        assert json.loads(result)["ok"] is True and desktop.seen[0]["needs_ok"] is False
        assert "ask" not in desktop.seen[0] and len(pushed) == 1
        assert op.grant(PC)["session"] == SESSION and op.grant(PC)["state"] == "allowed"
    # Only Stop ends it: the next action asks again.
    op.stop(PC)
    result, desktop = run(ALLOW)
    assert json.loads(result)["ok"] is True and desktop.seen[0]["needs_ok"] is True and len(pushed) == 2


def test_another_bot_is_refused_before_any_ask_or_reservation(tmp_path, stud_owned_by_op):
    op, junkie, present = _installation(tmp_path)
    pushed = []
    for _ in range(3):
        result, desktop = run_tool(junkie, {"action": "capture"}, session="junkie-chat", profile="junkie",
                                   is_bot_chat=lambda s: True, present=present, push=pushed.append, answer=ALLOW)
        answer = json.loads(result)
        assert answer["ok"] is False and answer["error"] == "not_screen_owner" and answer["owner"] == "op"
        assert "hermes kanban create --assignee op" in answer["note"] and "Don't retry" in answer["note"]
        # Nothing reached the computer, the phone or the per-computer lock.
        assert desktop.seen == [] and pushed == [] and _phone(present)["prompts"] == []
        assert not (junkie.root / "requests").exists() and not junkie.control_root.exists()
        assert junkie.grant(PC) is None
    log = [json.loads(line)["outcome"] for line in (junkie.root / "log.jsonl").read_text().splitlines()]
    assert log == ["not_screen_owner"] * 3
    # So the owner is never locked out by them: no busy.
    result, desktop = run_tool(op, {"action": "capture"}, profile="op", is_bot_chat=BOT_CHAT, answer=ALLOW)
    assert json.loads(result)["ok"] is True and desktop.seen[0]["needs_ok"] is True
    # And they can't take over from the owner once it has gone quiet either.
    result, desktop = run_tool(junkie, {"action": "capture"}, session="junkie-chat", profile="junkie",
                               is_bot_chat=lambda s: True, answer=ALLOW)
    assert json.loads(result)["error"] == "not_screen_owner" and desktop.seen == []
    assert op.grant(PC)["session"] == SESSION


def test_the_owners_other_chats_are_refused_too(tmp_path, stud_owned_by_op):
    op, _, _ = _installation(tmp_path)
    result, desktop = run_tool(op, {"action": "capture"}, session="another-op-chat", profile="op",
                               is_bot_chat=BOT_CHAT, answer=ALLOW)
    assert json.loads(result)["error"] == "not_bot_chat" and desktop.seen == []
    assert not op.control_root.exists() and op.grant(PC) is None


def test_the_owners_kanban_worker_is_still_refused(tmp_path, stud_owned_by_op, monkeypatch):
    op, _, _ = _installation(tmp_path)
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_x")
    result, desktop = run_tool(op, {"action": "capture"}, profile="op", is_bot_chat=lambda s: True, answer=ALLOW)
    assert json.loads(result)["error"] == "worker" and desktop.seen == []
    assert not op.control_root.exists() and op.grant(PC) is None


def test_a_computer_with_no_owner_is_open_as_before(tmp_path, stud_owned_by_op):
    # Another computer on the same installation: any bot, any chat, asks and gets it.
    _, junkie, _ = _installation(tmp_path)
    junkie.note_computer("mac-computer-1", "mars-maxi", "mac")
    desktop = Desktop(junkie, ALLOW, computer="mac-computer-1")
    desktop.start()
    try:
        result = tool.handle({"action": "capture", "computer": "mars-maxi"}, session_id="junkie-chat", store=junkie,
                             sleep=lambda s: time.sleep(0.005), profile="junkie")
    finally:
        desktop.done.set()
        desktop.join(1)
    assert json.loads(result)["ok"] is True and desktop.seen[0]["needs_ok"] is True


def test_the_owners_file_replaces_the_default_and_can_turn_it_off(tmp_path, stud_owned_by_op):
    _, junkie, _ = _installation(tmp_path)
    assert junkie.owners_path == tmp_path / "conduit-pc" / "screen-owners.json"
    junkie.owners_path.parent.mkdir(parents=True, exist_ok=True)
    # Off: Stud is open to every bot again, today's behaviour.
    junkie.owners_path.write_text(json.dumps({"owners": {}}))
    assert junkie.screen_owner("stud") == ""
    result, desktop = run_tool(junkie, {"action": "capture"}, session="junkie-chat", profile="junkie", answer=ALLOW)
    assert json.loads(result)["ok"] is True and desktop.seen[0]["needs_ok"] is True
    junkie.stop(PC)
    # Another owner, another computer; names match without case.
    junkie.owners_path.write_text(json.dumps({"owners": {"Stud": "junkie", "Mars-Maxi": "op"}}))
    assert junkie.screen_owner("STUD") == "junkie" and junkie.screen_owner("mars-maxi") == "op"
    result, _ = run_tool(junkie, {"action": "capture"}, session="junkie-chat", profile="junkie",
                         is_bot_chat=lambda s: True, answer=ALLOW)
    assert json.loads(result)["ok"] is True
    # A file that can't be read as owners never opens the computer: the default stands.
    for broken in ("{broken", json.dumps(["stud"]), json.dumps({"owners": "op"})):
        junkie.owners_path.write_text(broken)
        assert junkie.screen_owner("stud") == "op"


def test_turn_note_leaves_out_a_computer_another_bot_holds(tmp_path, stud_owned_by_op):
    op, junkie, _ = _installation(tmp_path)
    assert "stud" in tool.note(op, profile="op")
    assert tool.note(junkie, profile="junkie") is None
    junkie.note_computer("mac-computer-1", "mars-maxi", "mac")
    text = tool.note(junkie, profile="junkie")
    assert "mars-maxi" in text and "stud" not in text
    assert "stud" in tool.note(junkie)  # no profile given: as before


def test_the_owners_workstream_may_hold_the_screen_but_a_child_may_not(monkeypatch):
    # Op's Bot Chat hands its screen jobs to workstreams, so one of those counts as the holder too.
    work_tool = sys.modules.get("conduit_push.work_tool") or importlib.import_module("conduit_push.work_tool")
    monkeypatch.setattr(work_tool, "is_bot_chat", lambda s, home=None: s == "bot-chat")
    monkeypatch.setattr(work_tool, "is_workstream", lambda s: s == "w80")
    monkeypatch.setattr(work_tool, "_is_child", lambda s: s == "child")
    assert work_tool.holds_screen("bot-chat") and work_tool.holds_screen("w80")
    assert not work_tool.holds_screen("another-op-chat") and not work_tool.holds_screen("")
    monkeypatch.setattr(work_tool, "is_workstream", lambda s: True)
    assert not work_tool.holds_screen("child")


def test_one_allow_covers_the_owners_bot_chat_and_its_workstreams(tmp_path, stud_owned_by_op):
    now = [1000.0]
    op, _, _ = _installation(tmp_path, clock=lambda: now[0])
    holders = lambda s: s in (SESSION, "w80")
    result, desktop = run_tool(op, {"action": "capture"}, profile="op", is_bot_chat=holders, answer=ALLOW)
    assert json.loads(result)["ok"] is True and desktop.seen[0]["needs_ok"] is True
    # While the Bot Chat is still using the screen, its workstream waits: one chat at a time.
    now[0] += 5
    result, desktop = run_tool(op, {"action": "capture"}, session="w80", profile="op", is_bot_chat=holders,
                               answer=ALLOW)
    assert json.loads(result)["error"] == "busy" and desktop.seen == []
    # Once it has gone quiet the workstream takes the same allow over, with no new ask.
    now[0] += 120
    op.note_computer(PC, "stud", "mac")
    result, desktop = run_tool(op, {"action": "capture"}, session="w80", profile="op", is_bot_chat=holders,
                               answer=lambda r: {"ok": True})
    assert json.loads(result)["ok"] is True and desktop.seen[0]["needs_ok"] is False
    assert op.grant(PC)["session"] == "w80" and op.grant(PC)["state"] == "allowed"
    # And back again.
    now[0] += 120
    op.note_computer(PC, "stud", "mac")
    result, desktop = run_tool(op, {"action": "capture"}, profile="op", is_bot_chat=holders,
                               answer=lambda r: {"ok": True})
    assert json.loads(result)["ok"] is True and desktop.seen[0]["needs_ok"] is False


def test_an_allow_held_by_a_chat_that_is_not_a_holder_is_not_handed_over(tmp_path, stud_owned_by_op):
    now = [1000.0]
    op, _, _ = _installation(tmp_path, clock=lambda: now[0])
    op.note_computer(PC, "stud", "mac")
    op.record_grant(PC, "an-old-op-chat", "allowed", "Old chat")
    now[0] += 3600
    op.note_computer(PC, "stud", "mac")
    result, desktop = run_tool(op, {"action": "capture"}, session="w80", profile="op",
                               is_bot_chat=lambda s: s == "w80", answer=ALLOW)
    assert json.loads(result)["ok"] is True and desktop.seen[0]["needs_ok"] is True


def test_a_denied_or_stopped_allow_is_not_handed_over(tmp_path, stud_owned_by_op):
    now = [1000.0]
    op, _, _ = _installation(tmp_path, clock=lambda: now[0])
    op.note_computer(PC, "stud", "mac")
    op.record_grant(PC, SESSION, "denied", "Op")
    now[0] += 3600
    assert op.hand_over(PC, "w80", "W80", lambda s: True) is False
    assert op.grant(PC)["session"] == SESSION and op.grant(PC)["state"] == "denied"
