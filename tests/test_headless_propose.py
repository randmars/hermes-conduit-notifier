"""work_propose from a headless Kanban worker (no session API) reaches Needs you."""
import json
import sqlite3

from test_turn_end_pushes import ROOT, _load

work_store = _load("conduit_push.work_store", ROOT / "work_store.py")
work_broker = _load("conduit_push.work_broker", ROOT / "work_broker.py")
work_tool = _load("conduit_push.work_tool", ROOT / "work_tool.py")


def _run(monkeypatch, tmp_path, args, task="t_abc12345"):
    monkeypatch.setenv("CONDUIT_NEEDS_YOU_HOME", str(tmp_path / "rand"))
    if task:
        monkeypatch.setenv("HERMES_KANBAN_TASK", task)
    else:
        monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    monkeypatch.setattr(work_tool, "_home", lambda: tmp_path / "profiles" / "op")
    monkeypatch.setattr(work_broker, "unavailable_reason", lambda: work_broker.UNAVAILABLE_NO_API)
    return work_tool._handle("work_propose", args, "s1")


def _rows(tmp_path):
    con = sqlite3.connect(work_store.path_for(tmp_path / "rand"))
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute("select * from proposals")]


# A question only Rand can answer. (Until 2026-12-08 this fixture asked him to sign in to a site himself,
# which the soft check now sends back: see test_the_wider_check_sends_back_once_on_the_worker_path.)
ASK = {"text": "(this tap does not approve) Two saved Logins could match the forum. Which one should Op use for the read?",
       "choices": ["The personal Login", "The work Login"], "recommended": "The personal Login"}


def test_headless_worker_posts_to_needs_you(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, dict(ASK))
    assert out["ok"] and out["id"].startswith("P"), out
    [row] = _rows(tmp_path)
    assert row["source"] == "kanban" and row["source_id"] == "t_abc12345"
    assert row["status"] == "open"
    assert "does not approve" not in row["text"] and row["text"].startswith("Op · t_abc12345:")
    assert json.loads(row["choices"]) == ASK["choices"] and row["recommended"] == ASK["recommended"]


def test_same_ask_twice_is_one_card(monkeypatch, tmp_path):
    first = _run(monkeypatch, tmp_path, dict(ASK))
    second = _run(monkeypatch, tmp_path, dict(ASK))
    assert first["id"] == second["id"] and len(_rows(tmp_path)) == 1


def test_answered_ask_is_not_reasked(monkeypatch, tmp_path):
    first = _run(monkeypatch, tmp_path, dict(ASK))
    con = sqlite3.connect(work_store.path_for(tmp_path / "rand"))
    con.execute("update proposals set status='answered', answer=?, answered_at=strftime('%s','now') where id=?",
                (ASK["choices"][0], first["id"]))
    con.commit()
    again = _run(monkeypatch, tmp_path, dict(ASK))
    # Rand 2026-12-06 ask_repeat: refuse a re-ask that repeats an answered card question
    assert again.get("ok") is False and again.get("error") == "already_answered"
    assert again.get("id") == first["id"]
    assert "will not be asked to say it again" in (again.get("note") or "").lower() or "already answered" in (again.get("note") or "").lower() or "already gave" in (again.get("note") or "").lower()
    assert len(_rows(tmp_path)) == 1


def test_offering_his_prior_answer_is_refused(monkeypatch, tmp_path):
    first = _run(monkeypatch, tmp_path, dict(ASK))
    con = sqlite3.connect(work_store.path_for(tmp_path / "rand"))
    con.execute("update proposals set status='answered', answer=?, answered_at=strftime('%s','now') where id=?",
                (ASK["choices"][0], first["id"]))
    con.commit()
    # Different wording, but one choice is the answer he already gave
    out = _run(monkeypatch, tmp_path, {
        "text": "Should Op keep waiting on Fora Circle sign-in?",
        "choices": [ASK["choices"][0], "Skip Fora for now"],
        "recommended": ASK["choices"][0],
    })
    assert out.get("ok") is False and out.get("error") == "already_answered"
    assert out.get("id") == first["id"]


def test_choices_still_required(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, {"text": "Go ahead?"})
    assert not out["ok"] and out["error"] == "missing"
    assert not work_store.path_for(tmp_path / "rand").exists() or _rows(tmp_path) == []


def test_not_a_kanban_worker_keeps_old_answer(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, dict(ASK), task="")
    assert not out["ok"] and out["error"] in ("unavailable", "off")
    assert not work_store.path_for(tmp_path / "rand").exists()


# ---- The wider check is report-only (2026-12-08): it writes a line, it refuses nothing ----

HANDED = {"text": "The forum read needs a signed-in session in Chrome on stud.",
          "choices": ["Yes, I'll sign in now", "Not now"], "recommended": "Yes, I'll sign in now"}


def _report(tmp_path):
    path = tmp_path / "rand" / "conduit" / "ask-guard-report.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_the_wider_check_sends_back_once_on_the_worker_path(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, dict(HANDED))
    assert out.get("error") == "not_rands_step" and out.get("kind") == "sign-in" and "send it again unchanged" in out["note"]
    assert not work_store.path_for(tmp_path / "rand").exists() or _rows(tmp_path) == []
    again = _run(monkeypatch, tmp_path, dict(HANDED))
    assert again["ok"] and again["id"].startswith("P")  # sent again unchanged: it reaches Rand
    first, second = _report(tmp_path)
    assert first["where"] == "worker" and first["would_refuse"] == "sign-in" and first["sent_back"] is True
    assert second["sent_back"] is False and first["refused_now"] is None
    assert "forum" not in json.dumps(first) and "sign in" not in json.dumps(first)  # no text in the report


def test_the_check_that_refuses_today_is_unchanged_and_reported(monkeypatch, tmp_path):
    code = {"text": "Please enter the SMS code the site sent you.", "choices": ["Done", "Not now"]}
    out = _run(monkeypatch, tmp_path, dict(code))
    assert out.get("error") == "not_rands_step" and out.get("kind") == "code"
    assert _report(tmp_path)[-1]["refused_now"] == "code"


def test_a_gated_question_reaches_rand_and_is_never_counted_as_a_refusal(monkeypatch, tmp_path):
    gated = {"text": "The release is ready. Merge PR 42 at abc1234?", "choices": ["Merge it", "Not now"]}
    assert _run(monkeypatch, tmp_path, dict(gated))["ok"]
    line = _report(tmp_path)[-1]
    assert line["gated"] is True and line["would_refuse"] is None


def test_a_report_that_cannot_be_written_never_fails_the_question(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("pattern error")

    monkeypatch.setattr(work_tool.ask_repeat, "report_line", boom)
    monkeypatch.setattr(work_tool.ask_repeat, "would_refuse", boom)
    assert _run(monkeypatch, tmp_path, dict(HANDED))["ok"]


def test_a_gated_question_the_old_check_would_refuse_reaches_rand(monkeypatch, tmp_path):
    # Review of PR 15: the old worker check does not look at gates; a gated question is never sent back.
    gated = {"text": "Deploy is blocked. Update the password in 1Password yourself.", "choices": ["Do it", "Not now"]}
    first = _run(monkeypatch, tmp_path, dict(gated))
    assert first.get("error") == "not_rands_step" and "send it again unchanged" in first["note"]
    assert _run(monkeypatch, tmp_path, dict(gated))["ok"]  # sent again unchanged: it reaches Rand


def test_a_gate_word_past_the_shortening_still_counts(monkeypatch, tmp_path):
    # The choice is cut at 60 characters before the check; the gate word after the cut still counts.
    ask = {"text": "The forum read needs a signed-in session in Chrome on stud.",
           "choices": ["Yes, I will sign in on Stud Chrome in my own browser session and then merge PR 42", "Not now"]}
    assert _run(monkeypatch, tmp_path, dict(ask))["ok"]


def test_a_rewording_is_not_sent_back_on_the_worker_path(monkeypatch, tmp_path):
    assert _run(monkeypatch, tmp_path, dict(HANDED, replaces="P3")).get("error") != "not_rands_step"


# Rand, 2026-12-09 (agent-owned questions): an ordinary worker question goes to the asking bot's own store;
# a gated one stays with the Chief of Staff (default).
def _route(monkeypatch, tmp_path, args, profile="contextforge"):
    import pwd as _pwd

    real = tmp_path / "realhome"
    (real / ".hermes" / "profiles" / profile).mkdir(parents=True)
    monkeypatch.delenv("CONDUIT_NEEDS_YOU_HOME", raising=False)
    monkeypatch.setattr(_pwd, "getpwuid", lambda uid: type("P", (), {"pw_dir": str(real)})())
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_abc12345")
    monkeypatch.setattr(work_tool, "_home", lambda: tmp_path / "iso" / "profiles" / profile)
    monkeypatch.setattr(work_broker, "unavailable_reason", lambda: work_broker.UNAVAILABLE_NO_API)
    return real, work_tool._handle("work_propose", args, "s1")


def test_ordinary_worker_ask_goes_to_its_own_store(monkeypatch, tmp_path):
    real, out = _route(monkeypatch, tmp_path, dict(ASK))
    assert out["ok"] and out["store"] == "contextforge", out
    assert work_store.path_for(real / ".hermes" / "profiles" / "contextforge").is_file()
    assert not work_store.path_for(real / ".hermes").is_file()
    assert "--profile contextforge" in out["note"]


def test_gated_worker_ask_stays_with_the_chief_of_staff(monkeypatch, tmp_path):
    gated = {"text": "OK to have Op create a new API key in 1Password and register it on the gateway?",
             "choices": ["Yes, create the key", "Not now"], "recommended": "Yes, create the key"}
    real, out = _route(monkeypatch, tmp_path, gated)
    assert out["ok"] and out["store"] == "default", out
    assert work_store.path_for(real / ".hermes").is_file()
    assert not work_store.path_for(real / ".hermes" / "profiles" / "contextforge").is_file()


# 2026-12-11: the store is picked by what he is asked to decide, not by words in the status report.
# Before, "sent", "installed" or "restarted" anywhere in the report put an ordinary question in the
# Chief of Staff's store (100 of 120 worker questions there in two days were other bots').
REPORTED = {"text": "Vault fill worked and the site sent a code to your phone; the helper was installed and restarted "
                    "earlier, and the payment page was not opened. Which Login should Op use for the read?",
            "choices": ["The personal Login", "The work Login"], "recommended": "The personal Login"}


def test_a_gate_word_in_the_report_keeps_the_ask_in_its_own_store(monkeypatch, tmp_path):
    assert work_tool._gate_named(REPORTED)  # the ask guard still reads the whole text
    real, out = _route(monkeypatch, tmp_path, dict(REPORTED), profile="op")
    assert out["ok"] and out["store"] == "op", out
    assert work_store.path_for(real / ".hermes" / "profiles" / "op").is_file()
    assert not work_store.path_for(real / ".hermes").is_file()


def test_a_gated_choice_stays_with_the_chief_of_staff(monkeypatch, tmp_path):
    asked = {"text": "Checks are green on PR 42 at abc1234. What next?",
             "choices": ["Squash-merge it", "Leave it open"], "recommended": "Leave it open"}
    real, out = _route(monkeypatch, tmp_path, asked)
    assert out["ok"] and out["store"] == "default", out
    assert not work_store.path_for(real / ".hermes" / "profiles" / "contextforge").is_file()


def test_a_gated_question_with_plain_choices_stays_with_the_chief_of_staff(monkeypatch, tmp_path):
    asked = {"text": "Build v1.2 passed every check. OK to change both admin passwords?",
             "choices": ["Yes, both", "No, leave them"], "recommended": "Yes, both"}
    real, out = _route(monkeypatch, tmp_path, asked)
    assert out["ok"] and out["store"] == "default", out


def test_a_gated_ask_with_no_question_mark_is_read_whole(monkeypatch, tmp_path):
    asked = {"text": "The release is ready and waits on you to deploy it", "choices": ["Go", "Not now"]}
    real, out = _route(monkeypatch, tmp_path, asked)
    assert out["ok"] and out["store"] == "default", out


def test_store_choice_fails_towards_the_chief_of_staff():
    assert work_tool._gate_asked({"text": "Which Login?", "choices": ["A", "B"]}) is False
    assert work_tool._gate_asked(None) is True


def test_a_report_with_no_question_mark_and_full_choices_stays_in_its_own_store(monkeypatch, tmp_path):
    asked = {"text": "The earlier notice was sent and the helper was installed. Two saved Logins could match the forum",
             "choices": ["Use the personal Login for the read", "Use the work Login for the read"]}
    real, out = _route(monkeypatch, tmp_path, asked, profile="op")
    assert out["ok"] and out["store"] == "op", out


# Made-up numbers: one job (an IRS payment), asked again after his yes.
IRS = {"text": "Pay IRS $100.00 from Tax Checking ending 0000 on 2026-12-29, cap $100.00.",
       "choices": ["Yes, pay it", "No, keep stopped"], "recommended": "Yes, pay it"}


def _answer_yes(tmp_path):
    work_store.Store(tmp_path / "rand").proposal_answer("P1", "answered", "Yes, pay it")


def test_a_gated_question_from_another_card_is_asked_fresh(monkeypatch, tmp_path):
    """Review (Lin): his yes to a payment on one card is not a yes for another card's payment, even in the
    same words. The other card's question reaches him; it is not refused as already answered."""
    assert _run(monkeypatch, tmp_path, dict(IRS))["ok"]
    _answer_yes(tmp_path)
    again = _run(monkeypatch, tmp_path, dict(IRS), task="t_other999")
    assert again["ok"] and again.get("error") != "already_answered", again
    assert len(_rows(tmp_path)) == 2 and _rows(tmp_path)[-1]["status"] == "open"


def test_an_ordinary_question_from_another_card_gets_his_answer_not_a_new_question(monkeypatch, tmp_path):
    plain = {"text": "Which report layout should the weekly digest use, the short one or the long one?",
             "choices": ["Short layout", "Long layout"], "recommended": "Short layout"}
    assert _run(monkeypatch, tmp_path, dict(plain))["ok"]
    work_store.Store(tmp_path / "rand").proposal_answer("P1", "answered", "Short layout")
    again = _run(monkeypatch, tmp_path, dict(plain), task="t_other999")
    assert not again["ok"] and again["error"] == "already_answered", again
    assert "Short layout" in again["note"] and len(_rows(tmp_path)) == 1


def test_a_changed_amount_is_a_new_question_that_names_the_change(monkeypatch, tmp_path):
    assert _run(monkeypatch, tmp_path, dict(IRS))["ok"]
    _answer_yes(tmp_path)
    bigger = dict(IRS, text=IRS["text"].replace("$100.00", "$900.00"), changed="amount $100.00 -> $900.00")
    out = _run(monkeypatch, tmp_path, bigger, task="t_other999")
    assert out["ok"], out
    assert "Changed since his yes: amount $100.00 -> $900.00." in _rows(tmp_path)[-1]["text"]
