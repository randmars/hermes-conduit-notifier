"""Scheduled-window producer binding: stable key across fires, uncertain-commit restart, refusals.
Disposable state, synthetic aggregate counts only."""
import json
import sqlite3

import pytest

from test_headless_ingress import hi, env, n_props, work, feed, home, hermes, on, store_mod  # noqa: F401

TARGET = "needs_you:default"
NP = {"scheduled_window": {"hellm": ["report"]}}


@pytest.fixture
def wenv(env, tmp_path):
    b = tmp_path / "window_bindings.json"
    b.write_text(json.dumps({"bindings": [{"job_id": "hellm-daily", "owner": str(env.home.resolve()),
                                           "target": TARGET, "producer": "hellm", "classes": ["report"],
                                           "enabled": True}]}))
    env.wb = b
    cfg = json.loads((env.home / "headless_ingress.json").read_text())
    cfg["producers"] = NP
    cfg["scheduled_window"] = {"bindings": str(b), "target": TARGET}
    (env.home / "headless_ingress.json").write_text(json.dumps(cfg))
    env.cfg = cfg
    env.ing = hi.for_home(env.home)
    return env


def wpay(**over):
    p = {"producer": "hellm", "action_class": "report", "source_type": "scheduled_window",
         "source": {"job_id": "hellm-daily", "window_id": "2026-12-02", "target": TARGET},
         "notice_id": "w-2026-12-02", "title": "heLLM window 2026-12-02",
         "body": "synthetic counts: requests=10 errors=1 fallbacks=0"}
    p.update(over)
    return p


def test_same_window_on_a_later_fire_is_the_same_key_and_card(wenv):
    first = wenv.ing.create_notice(wpay())
    again = hi.submit_notice(wenv.home, wpay())  # later fire, new process, same window
    assert first["ok"] and again["ok"] and again["replayed"] and again["key"] == first["key"]
    assert again["id"] == first["id"] and again["accepted_at"] == first["accepted_at"] and n_props(wenv) == 1
    other = wenv.ing.create_notice(wpay(source={"job_id": "hellm-daily", "window_id": "2026-12-03", "target": TARGET},
                                        notice_id="w-2026-12-03"))
    assert other["ok"] and other["key"] != first["key"] and n_props(wenv) == 2


def test_readback_exact_and_dismiss_only(wenv):
    out = wenv.ing.create_notice(wpay())
    r = wenv.ing.notice_readback(out["key"])
    assert r["ok"] and r["actions"] == ["dismiss"] and r["choices"] == [] and r["producer"] == "hellm"
    assert r["notice"]["body"] == wpay()["body"] and r["source"]["window_id"] == "2026-12-02"
    for act, body in (("approve", {}), ("decline", {}), ("answer", {"choice": "x"}), ("reply_text", {"text": "y", "at": wenv.store.proposal(out["id"])["created_at"]})):
        res = work.app_act(wenv.home, out["id"], act, body)
        assert res["ok"] is False and res["error"] in ("not_answerable", "unknown_action")
    assert not wenv.store._read("SELECT * FROM outbox")


def test_uncertain_commit_restart_reconciles_without_duplicate(wenv, monkeypatch):
    """Commit lands, the producer dies before seeing the reply; a restarted producer resubmits."""
    real = hi.Ingress.create_notice
    box = {}

    def commit_then_die(self, payload):
        box["out"] = real(self, payload)
        raise TimeoutError("reply lost")
    monkeypatch.setattr(hi.Ingress, "create_notice", commit_then_die)
    with pytest.raises(TimeoutError):
        hi.submit_notice(wenv.home, wpay())
    monkeypatch.undo()
    assert n_props(wenv) == 1
    fresh = hi.for_home(wenv.home)  # restart
    again = fresh.create_notice(wpay())
    assert again["replayed"] and again["key"] == box["out"]["key"] and n_props(wenv) == 1
    assert fresh.notice_readback(again["key"])["ok"]
    assert wenv.store._read("SELECT COUNT(*) c FROM headless_receipts WHERE kind='accepted'")[0]["c"] == 1


def test_same_window_changed_counts_conflicts_no_second_card(wenv):
    wenv.ing.create_notice(wpay())
    res = wenv.ing.create_notice(wpay(body="synthetic counts: requests=11 errors=1 fallbacks=0"))
    assert res["error"] == "conflict" and n_props(wenv) == 1


@pytest.mark.parametrize("over,err", [
    ({"source": {"job_id": "hellm-daily", "window_id": "w", "target": "needs_you:other"}}, "wrong_scope"),
    ({"source": {"job_id": "other-job", "window_id": "w", "target": TARGET}}, "stale_source"),
    ({"source": {"job_id": "hellm-daily", "window_id": "w", "target": TARGET, "profile": "lin"}}, "invalid_payload"),
    ({"source": {"job_id": "hellm-daily", "window_id": "w"}}, "invalid_payload"),
    ({"producer": "other"}, "unregistered_producer"),
    ({"action_class": "reminder"}, "hard_gated"),
    ({"action_class": "reversible_question"}, "hard_gated"),
    ({"choices": ["a", "b"]}, "invalid_payload"),
    ({"recommended": "a"}, "invalid_payload"),
    ({"profile": "lin"}, "invalid_payload"),
    ({"source_type": "cron"}, None),
])
def test_refusals_write_nothing(wenv, over, err):
    res = wenv.ing.create_notice(wpay(**over))
    assert res["ok"] is False and (err is None or res["error"] == err), res
    assert n_props(wenv) == 0


def test_wider_registry_grant_than_binding_is_refused(wenv):
    cfg = dict(wenv.cfg)
    cfg["producers"] = {"scheduled_window": {"hellm": ["report", "reminder"]}}
    (wenv.home / "headless_ingress.json").write_text(json.dumps(cfg))
    ing = hi.for_home(wenv.home)
    assert ing.create_notice(wpay(action_class="reminder"))["error"] == "hard_gated"
    assert ing.create_notice(wpay())["ok"] and n_props(wenv) == 1


def test_wrong_owner_binding_and_disabled_binding_refuse(wenv):
    data = json.loads(wenv.wb.read_text())
    data["bindings"][0]["owner"] = "/somebody/else"
    wenv.wb.write_text(json.dumps(data))
    assert wenv.ing.create_notice(wpay())["error"] == "wrong_scope"
    data["bindings"][0].update(owner=str(wenv.home.resolve()), enabled=False)
    wenv.wb.write_text(json.dumps(data))
    assert wenv.ing.create_notice(wpay())["error"] == "stale_source"
    assert n_props(wenv) == 0


def test_no_target_fallback_when_unconfigured(wenv):
    cfg = dict(wenv.cfg)
    cfg["scheduled_window"] = {"bindings": str(wenv.wb)}
    (wenv.home / "headless_ingress.json").write_text(json.dumps(cfg))
    with pytest.raises(KeyError):
        hi.for_home(wenv.home)


def test_existing_sources_unchanged_and_cron_key_still_per_fire(wenv):
    assert "cron" in wenv.ing.adapters and "scheduled_window" in wenv.ing.adapters
    assert wenv.ing.adapters["cron"].ref({"job_id": "J1", "execution_id": "E1"}) != \
        wenv.ing.adapters["cron"].ref({"job_id": "J1", "execution_id": "E2"})


def _rebind(wenv, **over):
    data = json.loads(wenv.wb.read_text())
    data["bindings"][0].update(over)
    wenv.wb.write_text(json.dumps(data))


@pytest.mark.parametrize("over,err", [
    ({"enabled": False}, "stale_source"),
    ({"owner": "/somebody/else"}, "wrong_scope"),
    ({"target": "needs_you:other"}, "wrong_scope"),
    ({"producer": "other"}, "hard_gated"),
    ({"classes": []}, "hard_gated"),
])
def test_replay_of_accepted_key_requires_current_binding(wenv, over, err):
    first = wenv.ing.create_notice(wpay())
    assert first["ok"]
    _rebind(wenv, **over)
    for res in (wenv.ing.create_notice(wpay()), hi.submit_notice(wenv.home, wpay())):
        assert res["ok"] is False and res["error"] == err, res
        assert "key" not in res and "accepted_at" not in res and "id" not in res
    # a changed body on a revoked binding must refuse too, not report conflict
    assert wenv.ing.create_notice(wpay(body="synthetic counts: requests=1"))["error"] == err
    assert n_props(wenv) == 1


def test_replay_after_binding_restored_is_same_card(wenv):
    first = wenv.ing.create_notice(wpay())
    _rebind(wenv, enabled=False)
    assert wenv.ing.create_notice(wpay())["ok"] is False
    _rebind(wenv, enabled=True)
    again = wenv.ing.create_notice(wpay())
    assert again["ok"] and again["replayed"] and again["key"] == first["key"] and n_props(wenv) == 1


def test_replay_with_unreadable_bindings_refuses(wenv):
    assert wenv.ing.create_notice(wpay())["ok"]
    wenv.wb.write_text("{not json")
    res = wenv.ing.create_notice(wpay())
    assert res["ok"] is False and res["error"] == "stale_source" and "key" not in res
    wenv.wb.unlink()
    assert wenv.ing.create_notice(wpay())["error"] == "stale_source"


def test_binding_replacement_during_validation_cannot_mix_versions(wenv):
    """Each binding version fails a different condition; alternating reads would pass every
    separate check. One snapshot per call means each call refuses, new admission and replay alike."""
    first = wenv.ing.create_notice(wpay())
    assert first["ok"]
    good = json.loads(wenv.wb.read_text())["bindings"][0]
    a = dict(good, classes=[])                      # right owner/target, class not allowed
    b = dict(good, owner="/somebody/else")          # class allowed, wrong owner
    ad = wenv.ing.adapters["scheduled_window"]
    reads = []

    def flip(job_id):
        reads.append(job_id)
        return (a, b)[(len(reads) - 1) % 2]
    ad._binding = flip
    for start in (0, 1):
        for payload in (wpay(), wpay(notice_id="W2")):
            reads.clear()
            reads.extend([None] * start)   # start on either version
            res = wenv.ing.create_notice(payload)
            assert res["ok"] is False and "key" not in res and "id" not in res, res
    assert n_props(wenv) == 1
    del ad._binding
    assert wenv.ing.create_notice(wpay())["replayed"] is True


import pytest

_MALFORMED = [
    lambda g: dict(g, enabled="false"), lambda g: dict(g, enabled=1), lambda g: dict(g, enabled="yes"),
    lambda g: dict(g, enabled=None), lambda g: dict(g, enabled=False),
    lambda g: dict(g, classes="notice"), lambda g: dict(g, classes=[1]), lambda g: dict(g, classes=None),
    lambda g: dict(g, producer=["x"]), lambda g: dict(g, owner=5), lambda g: dict(g, target=None),
]


def _assert_bare(res):
    assert res["ok"] is False and not ({"key", "id", "accepted_at", "card", "receipt"} & set(res)), res


@pytest.mark.parametrize("mut", range(len(_MALFORMED)))
def test_malformed_or_nonboolean_binding_refuses_new_and_replay(wenv, mut):
    first = wenv.ing.create_notice(wpay())
    assert first["ok"]
    good = json.loads(wenv.wb.read_text())
    good_b = good["bindings"][0]
    n = n_props(wenv)
    wenv.wb.write_text(json.dumps({"bindings": [_MALFORMED[mut](good_b)]}))
    _assert_bare(wenv.ing.create_notice(wpay()))                    # replay
    _assert_bare(wenv.ing.create_notice(wpay(notice_id="W9")))      # new
    assert n_props(wenv) == n
    wenv.wb.write_text(json.dumps(good))
    assert wenv.ing.create_notice(wpay())["replayed"] is True


@pytest.mark.parametrize("raw", ['{"bindings": 5}', '{"bindings": [3]}', '[]', 'null', '{}', '{not json'])
def test_malformed_binding_file_structure_refuses_without_raising(wenv, raw):
    assert wenv.ing.create_notice(wpay())["ok"]
    wenv.wb.write_text(raw)
    _assert_bare(wenv.ing.create_notice(wpay()))
    _assert_bare(wenv.ing.create_notice(wpay(notice_id="W9")))
