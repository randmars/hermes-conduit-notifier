"""ask_repeat.would_refuse (report-only): which asks it would send back, and with what to do instead. Nothing is refused by it: the tool only reports its answer.

The cases are shapes, not text: each one is written here to match the form of asks that reached him
in the week of 2026-12-01 (who the choices make act, what they acknowledge, what they ask leave
for). No real ask, site, person or account is copied."""
import pytest

from test_turn_end_pushes import ROOT, _load

ask_repeat = _load("conduit_push.ask_repeat", ROOT / "ask_repeat.py")

REFUSED = [
    # --- Control: a worker asks him to switch it on, or reports that he did ---
    ("control", "The statement read is ready, but Stud Control is still off for this run.",
     ["Control on now, retry the read", "Not now"]),
    ("control", "Two mail threads need their headers read.",
     ["I'll turn Control from Hermes ON on Stud now", "Park it"]),
    ("control", "The dashboard sign-in is blocked in the bot browser.",
     ["Allow Op once on stud regular Chrome for this page", "Park it", "Stop"]),
    # --- A site that blocks the bot's browser ---
    ("blocked browser", "The portal showed a CAPTCHA after the password.",
     ["I'll clear the CAPTCHA in the bot browser", "Park it"]),
    ("blocked browser", "Both banks stopped the read-only sign-in.",
     ["I'll clear device verification once", "One bank only", "Skip"]),
    # --- One-time codes and links ---
    ("code", "Password accepted. The site texted a code to the phone ending 00.",
     ["I'll enter the SMS code on the open tab", "Park until later", "Stop"]),
    ("code", "Sign-in filled. The texted second step is up and this run cannot prompt for it.",
     ["I'll type the SMS code into the open tab", "Pause the card", "Stop"]),
    # --- A command for him to type ---
    ("command", "Run `sudo example-tool --check` in Terminal on Stud, then tell me.",
     ["Done", "Not now"]),
    # --- Passwords ---
    ("password", "The saved Login was refused at the sign-in page.",
     ["I'll type the password into the sign-in form myself", "Park it", "Deny"]),
    # --- Sign-ins handed to him ---
    ("sign-in", "The receipts page needs a signed-in session.",
     ["I'll sign in on Stud Chrome", "Park it"]),
    ("sign-in", "The benefit check needs the account page. Sign in to the card site in Chrome on Stud, or drop it.",
     ["I'll sign in", "Drop the check"]),
    ("sign-in", "A billing admin has to open the console in Chrome on Stud for the read.",
     ["I'll sign in to the console", "Park it"]),
    ("sign-in", "The bot browser was refused. Sign in yourself, or park it?",
     ["Yes", "Park it"]),
    # --- Steps only his hands can do: a card for him, not a question ---
    ("his hands", "The vault app is locked on Stud. Unlock it (Touch ID), then tell me so I can continue.",
     ["Unlocked — continue now", "Still locked, try later", "Cancel"]),
    ("his hands", "The device-code page is on the passkey step.",
     ["I'll complete the passkey on Stud now", "Retry after I can attend", "Stop"]),
    ("his hands", "A system prompt is waiting on Stud.",
     ["I'll click Allow now", "Not now"]),
    ("physical step", "The backup drive is not attached, so the restore cannot start.",
     ["I'll plug in the drive", "Stop the restore"]),
    ("physical step", "The second unit is still not on the network.",
     ["Powered on — still no pairing prompt", "Can't tonight, hold the card", "Skip it"]),
    # --- A step a bot can do, or a report of what he sees ---
    ("your step", "The edge cache is stale in the site's portal; the origin is clean.",
     ["Not yet — I will Clear Site Cache now", "I already clicked Clear Site Cache", "Close the task"]),
    ("your step", "The header read is blocked in the bot browser.",
     ["I'll paste the two thread headers myself", "Cancel this read"]),
    ("your step", "The phone test still needs one run before the review.",
     ["I finished the phone retest", "Hold — do this later"]),
    ("your step", "The read needs the signed PDF from the portal.",
     ["Upload the PDF to the card", "Park it"]),
    # --- A status note: nothing to decide ---
    ("not a question", "Address fields verified. The result is on the review card.",
     ["Got it", "Review later"]),
    ("not a question", "This is a test item: no action is needed.",
     ["Got it", "Something is wrong"]),
    ("not a question", "Withdrawing stale P12; superseded by P14.",
     ["Withdrawn", "Keep open"]),
    # --- A chore only his hands can do: no question about tracking it ---
    ("chore", "Closet hooks are a physical install only you can do. How should I track it?",
     ["Keep this card open until you say done", "Add a reminder", "Close the card"]),
    ("chore", "The reminder was delivered. What should I do with your home task to patch the wall?",
     ["Still to do: keep it on my list", "Done: it is patched", "Dropped: close it"]),
    ("chore", "The cables are physical; I cannot plug them in.",
     ["Already done — close this card", "Still need it — leave open for me", "No longer needed"]),
    # --- Choices the rules already settle ---
    ("nothing live", "Two reports about the runner disagree.",
     ["Yes, check read-only and report", "Not now"]),
    ("nothing live", "The handoff stopped before I could check the original decision.",
     ["Start read-only follow-up", "Leave it parked"]),
    ("nothing live", "The trace design is reviewed.",
     ["Run the trace patch tests offline", "Hold for final review"]),
    ("nothing live", "Nobody has checked the senders page yet.",
     ["Yes: Op does the read-only senders check", "No: leave it alone"]),
    ("nothing live", "The scope check waits on the child card.",
     ["Yes — start the read-only scope check", "Hold until the board owner decides"]),
    ("not gated", "The daily check flagged noise; most of it is the checker itself.",
     ["Yes, open the PR", "No, ignore it"]),
    ("not gated", "The other chat never received your go-ahead.",
     ["Yes, post the comment on the card", "Not now"]),
]

ALLOWED = [
    # gated approvals and real decisions
    ("Squash-merge PR 12 at head abc1234? Checks are green and the review is clean.",
     ["Yes, squash-merge at abc1234", "No, hold the merge"]),
    ("Delete the 7 GB rebuildable set, or keep it in quarantine?",
     ["Delete the 7 GB set", "Keep in quarantine"]),
    ("Approve production import (backup, then upsert)? The dry run passed.",
     ["Approve production import", "Hold — dry-run only; no production write"]),
    ("Approve one supplier authorization test (no charge) on the scratch page.",
     ["Approve auth test $40 scratch", "Approve dry run only", "Hold"]),
    ("With the old tool retiring, should the old mail be copied back?",
     ["Yes, count it first (dry run)", "No, keep the archive", "Wait"]),
    # the failed-Login ladder: which Login, then whether to reset
    ("Two saved Logins could match this site. Which one?",
     ["The personal one", "The work one", "Park it"]),
    ("Tried: one fill on the right origin; the site answered that it isn't right.",
     ["Yes — Op resets the password on that Login", "Try the other Login", "Park"]),
    ("The read is still blocked after one fill.",
     ["Reset the password on that Login (Op)", "Point Op at a different Login", "Stop",
      "I'll update the password myself in 1Password"]),
    # only he has it
    ("No saved Login matches this site.",
     ["Yes — I'll save a Login in 1Password", "No — skip the sign-in", "Not now"]),
    ("The portal wants the agency code on the Login.",
     ["I'll type the Agency Code in Other now", "Point Op at the onboarding mail", "Stop"]),
    ("How many doses are left? Type the number.",
     ["I'll type the number", "0 left"]),
    ("I drafted a short catch-up message for you to send.",
     ["Looks good, I will paste it myself", "Edit it first", "Hold, do not use it"]),
    # not his own repos
    ("The fix is committed locally. It would go to repos that aren't yours, so I need your OK.",
     ["Open the upstream PR now", "Keep it as a local patch"]),
    # a real dead end, said as one
    ("Tried: asked the google bot for the mail code twice; both expired before the fill.",
     ["I'll enter the email code on the open tab", "Park"]),
]


@pytest.mark.parametrize("kind,text,choices", REFUSED, ids=[f"{k}:{t[:28]}" for k, t, _ in REFUSED])
def test_refused_with_the_route(kind, text, choices):
    hit = ask_repeat.would_refuse(text, choices)
    assert hit is not None, "should not reach Rand"
    assert hit[0] == kind
    assert hit[1].startswith("Not sent")


@pytest.mark.parametrize("text,choices", ALLOWED, ids=[t[:36] for t, _ in ALLOWED])
def test_a_real_question_goes_through(text, choices):
    assert ask_repeat.would_refuse(text, choices) is None


def test_every_kind_is_covered_and_says_what_to_do_instead():
    said = {kind: ask_repeat.would_refuse(text, choices)[1] for kind, text, choices in REFUSED}
    assert set(said) == set(ask_repeat.KINDS)
    assert "Kanban card assigned to op" in said["sign-in"] and "read-only sign-in needs no answer" in said["sign-in"]
    assert "google bot" in said["code"] and "beeper bot" in said["code"]
    assert "assigned to `rand`" in said["his hands"] and "assigned to `rand`" in said["physical step"]
    assert "Reassign this card to `rand`" in said["chore"]
    assert "comment on your card" in said["not a question"]
    assert "Do it now and report" in said["nothing live"]
    assert "not gated" in said["not gated"]
    assert "Op's live Bot Chat holds the screen" in said["control"]
    for kind in ("control", "blocked browser", "code", "command", "password", "sign-in", "his hands",
                 "physical step", "your step"):
        assert "Tried:" in said[kind], kind  # a real dead end may still ask
    for kind in ("not a question", "chore", "nothing live", "not gated"):
        assert "Tried:" not in said[kind], kind


def test_tried_lets_a_step_through_but_not_a_status_note():
    step = ("Password accepted; a text code went to the phone.", ["I'll enter the SMS code on the open tab", "Park"])
    assert ask_repeat.would_refuse(*step)[0] == "code"
    assert ask_repeat.would_refuse("Tried: beeper bot has no access to that number. " + step[0], step[1]) is None
    assert ask_repeat.would_refuse("Tried: everything. Result is on the card.", ["Got it", "Review later"])[0] == "not a question"


def test_one_do_it_myself_among_real_alternatives_is_his_to_pick():
    text = "The metrics proof needs a member session."
    assert ask_repeat.would_refuse(text, ["Add the test member to the allowlist", "I will sign in once myself", "Hold"]) is None
    # ... but not when it is the recommended choice, or the only one that is not a park
    assert ask_repeat.would_refuse(text, ["I will sign in once myself", "Add the test member", "Hold"])[0] == "sign-in"
    assert ask_repeat.would_refuse(text, ["Park it", "I will sign in once myself", "Not now"])[0] == "sign-in"


def test_op_may_ask_for_the_screen_in_its_own_live_chat_only():
    text = "Op needs the screen once to open one tab in your Chrome on Stud."
    choices = ["Now", "When Stud is quiet", "Set a time", "No"]
    assert ask_repeat.would_refuse(text, choices, "chat", "op") is None
    assert ask_repeat.would_refuse(text, choices, "worker", "op")[0] == "control"
    assert ask_repeat.would_refuse(text, choices, "chat", "hank")[0] == "control"
    # Op's live chat still does not hand him a code or a sign-in
    assert ask_repeat.would_refuse("The site texted a code.", ["I'll enter the SMS code", "Park"], "chat", "op")[0] == "code"


def test_a_gated_step_is_never_read_as_changing_nothing():
    for first in ("Yes, check read-only and then deploy", "Approve read-only sign-in with the saved Login",
                  "Run the dry run, then send the result to the client", "Start the read-only check in his Chrome",
                  "Approve scratch test $40"):
        assert ask_repeat.would_refuse("Next step?", [first, "Not now"]) is None, first


def test_question_numbers_and_card_ids_are_not_read_as_words():
    # A card id is hex: t_deadbeef has no meaning; a question number names an earlier ask, not this one.
    assert ask_repeat.would_refuse("After P684 and P691 on t_abc12345: which Login should the read use?",
                                  ["The personal one", "The work one"]) is None
    assert ask_repeat._REFS.sub("", "P684 on t_abc12345 asks") == " on  asks"


def test_empty_and_odd_input_is_no_hit():
    assert ask_repeat.would_refuse("", []) is None
    assert ask_repeat.would_refuse(None, None) is None
    assert ask_repeat.would_refuse("Which one?", ["", "  "]) is None


def test_the_does_not_approve_note_is_not_part_of_the_question():
    # Without the note taken out, "approve" in it would read as a gated approval and let these through.
    for note in ("(this tap does not approve) ", "Wants your approval (this tap does not approve): "):
        assert ask_repeat.would_refuse(note + "The report is on the card.", ["Got it", "Review later"])[0] == "not a question"
        assert ask_repeat.would_refuse(note + "The read needs a session.", ["I'll sign in on Stud Chrome", "Park"])[0] == "sign-in"


# ---- Real approvals that must always reach him (Grok's adversarial review, 2026-12-07) ----
# Each one tripped a pattern in the first build. Anything that names a gated action now goes through,
# and the patterns themselves were narrowed.
NEVER_REFUSED = [
    # a credential change said either way round, and a re- verb (report-only review, 2026-12-08)
    ("Update this Login in 1Password, then reply when done. Title: example.com (primary).",
     ["Done — password updated on the primary", "Park until I fix it", "Drop this check"]),
    ("Please resend the contract to the client.", ["Got it", "Review later"]),
    ("The release is staged.", ["Redeploy it", "Not now"]),
    ("The room hold lapsed.", ["Rebook it", "Not now"]),
    ("Delete the 7 GB rebuildable set, or keep it in quarantine?", ["OK - delete the 7 GB set", "Not now"]),
    ("Delete the 7 GB rebuildable set, or keep it in quarantine? Reply when done.", ["Delete the 7 GB set", "Keep in quarantine"]),
    ("Only you can do the merge. Squash-merge PR 12 at head abc1234?", ["Yes, squash-merge at abc1234", "No, hold the merge"]),
    ("Please restart Stud with an authenticated restart?", ["Yes, authrestart", "No, leave it up"]),
    ("Should I send the code to the client today?", ["Yes, send it", "No"]),
    ("Read the code and approve the deploy?", ["Yes, deploy", "No, hold the deploy"]),
    ("PR 12 is reviewed and CI is green. Squash-merge?", ["The code is ready, merge it", "No, hold the merge"]),
    ("Squash-merge PR 12 at head abc1234? The hook runs sudo systemctl restart app.",
     ["Yes, squash-merge at abc1234", "No, hold the merge"]),
    ("Do not use Hermes Desktop for this. Squash-merge PR 12 at head abc1234?",
     ["Yes, squash-merge at abc1234", "No, hold the merge"]),
    ("Change control is off tonight. Approve the production deploy?", ["Yes, deploy", "No, hold"]),
    ("Book the hotel for the trip?", ["Book it through cobrowse", "Not now"]),
    ("Sign in the party, then charge the incidentals?", ["Yes, charge them", "Hold"]),
    ("The guest paid the deposit in cash.", ["I will log in the payment and send it", "Hold"]),
    ("Rotate the production security key?", ["Approve the security key rotation", "Hold"]),
    ("The client is waiting on the invoice.", ["I'll attach the PDF and send it", "Hold"]),
    ("The vendor invoice is due.", ["I'll clear the invoice and pay", "Hold"]),
    ("How did it go with the supplier? Approve the $2400 purchase?", ["Yes, approve the purchase", "No, hold"]),
    ("You said you'll approve it if CI is green and reply in the thread. Squash-merge PR 12?",
     ["Yes, squash-merge at abc1234", "No, hold the merge"]),
    ("Squash-merge PR 12 at head abc1234?", ["I finished the review, merge", "I haven't finished, hold"]),
    ("The old Login is obsolete. Which saved Login should the read use?", ["The personal one", "The work one"]),
    ("CI is green and the review is clean.", ["Yes, open the PR and merge it", "No, hold the merge"]),
    ("The vendor invoice for $2400 is due.", ["Check the invoice and wire the money", "Not now"]),
    # and look-alikes of the step patterns with nothing gated in them
    ("How did it go with the supplier? Which one should Hank use next?", ["The first supplier", "The second supplier"]),
    ("Change control is off tonight. Which window suits the maintenance?", ["Wednesday", "Thursday"]),
    ("The agency code on the Login is missing.", ["I'll type the Agency Code in Other now", "Stop"]),
    ("Which test should run first?", ["I'll paste the test plan myself", "Use the default order"]),
    # second review (2026-12-07): each hid a gated action from the first gate check, or was too loose
    ("Should I send the login code to the client today?", ["Yes", "No"]),
    ("Checks passed. On Stud, please open 1Password and reset his password. Which Login?", ["The personal one", "The work one"]),
    ("On Stud, please open the release page and do not postpone the deploy?", ["Yes", "No"]),
    ("Please send the wire details to the vendor, then reply when done.", ["Done", "Not now"]),
    ("On Stud, please open Mail. Should the contract get sent to the client?", ["Yes", "No"]),
    ("On Stud, please open the console and release it to production.", ["Yes", "Not now"]),
    ("On Stud, please open Terminal and restart after the backup.", ["Yes", "Not now"]),
    ("On Stud, please open Safari and approve $2400 for the vendor.", ["Yes", "Not now"]),
    ("You said you'll read the draft and reply today. Which ending do you want?", ["The short one", "The long one"]),
    ("Which hotel do you prefer?", ["The cobrowse one", "The other one"]),
    ("Which subject line should the client get?", ["Read the short one", "Not now"]),
    ("The old Login is obsolete. Which saved Login should the read use.", ["The personal one", "The work one"]),
    ("On Stud, please open the release page.", ["No delay, deploy now", "Leave it"]),
    # third review (2026-12-07)
    ("I emailed the payment link to the vendor, then reply when done.", ["Done", "Not now"]),
    ("Have you sent the link to the client? Reply when done.", ["Done", "Not now"]),
    ("On Stud, please open Terminal and restart the login service.", ["Yes", "Not now"]),
    ("On Stud, please open the security page and enable 2FA on the bank account.", ["Yes", "Not now"]),
    ("On Stud, please open the provider page and mint a new API key.", ["Yes", "Not now"]),
    ("Reply with the code name you prefer.", ["Atlas", "Beacon"]),
    ("Please open with the short version or the long one?", ["The short one", "The long one"]),
    ("Please run the numbers by me: which budget do you want?", ["The lean one", "The full one"]),
    ("Which draft should the editor see?", ["I finished the short one", "I finished the long one"]),
    ("How long was the vendor call?", ["I ran long", "It was short"]),
    ("Which photo should the listing use?", ["The one Rand looks happy in", "The dock"]),
    ("When can you talk?", ["I'm at my phone until 4", "After dinner"]),
    ("Should I start a read-only check? Which hotel do you want?", ["The marina", "The hill"]),
    ("The probe only runs on weekdays. Which saved Login should the read use.", ["The personal one", "The work one"]),
    ("Please reinstall the gateway, then reply when done.", ["Yes", "Not now"]),
    # fourth review (2026-12-07)
    ("Please turn on the comments in the draft. Which tone should they use?", ["The warmer one", "The shorter one"]),
    ("Please plug the hole in the second paragraph. Which tone should that sentence use?", ["The warmer one", "The shorter one"]),
    ("Please power through the names. Which ones should stay?", ["Keep all of them", "Only the active ones"]),
    ("Please turn on 2FA for the bank account.", ["Yes", "Not now"]),
    ("Which 2FA should the bank account use?", ["Do SMS", "Do the authenticator"]),
    ("The import is ready. Which run should I do?", ["Run the dry run on the scratch copy", "Write it to production"]),
    ("Please sign in yourself if this tap does not approve the send.", ["Yes", "No"]),
    ("Which draft should the editor see?", ["Done: the short one", "Done: the long one"]),
    ("Which opening should the note use?", ["You open with the joke", "You open with the ask"]),
    ("Which headline should the login page use?", ["You update the login headline", "Keep the old one"]),
    ("I read the security code in the manual. Which style should the guide use?", ["The short one", "The long one"]),
    ("Log in at noon, or later?", ["Noon", "Later"]),
    ("What should I do with your task about the shirts? Which color do you want?", ["The blue one", "The black one"]),
    ("The new menu needs one phone tap. Does the spacing look right?", ["Spacing is fine", "Too tight"]),
    # fifth review (2026-12-07)
    ("Who should see the pricing page?", ["Signed in users only", "Anyone with the link"]),
    ("The new menu needs one phone tap. Does the spacing look right?", ["I'll tap it to check", "Spacing is fine"]),
    ("Which names should stay on the Mac list?", ["I'll power through them tonight", "Only the active ones"]),
    ("Which tab should the phone guide open with?", ["I clicked the examples tab", "Use the overview"]),
    ("I read the security code in the manual. Which style should the guide use?", ["Read the security code aloud", "Skip the example"]),
    ("Which review should the Mac build get?", ["Do a fresh code review", "Ship what we have"]),
    ("Should the warning stay in the guide?", ["Keep", "Ignore"]),
    ("No action is needed on the stale probe. I still need a title for the guide.", ["The short title", "The long title"]),
    ("Which job do you want this week?", ["I'll do the shirts myself", "I'll do the hems myself"]),
    ("Should the patch stay a scratch rehearsal or go live?", ["Run the scratch rehearsal first", "Push it live"]),
    ("Roll it back tonight?", ["I'll sign in on Stud and do it", "Leave it"]),
    ("Cut over tonight?", ["I'll sign in on Stud and do it", "Leave it"]),
    ("Should Op reset it on that saved Login? The other way is you fix the password yourself.", ["Yes, Op resets it", "Leave it"]),
    # sixth review (2026-12-07)
    ("Switch over tonight?", ["I'll sign in on Stud and do it", "Leave it"]),
    ("Turn it live tonight?", ["I'll sign in on Stud and do it", "Leave it"]),
    ("The bank login rejected the saved secret.", ["I'll fix the password tonight", "Leave it"]),
    ("The bank login rejected the saved secret.", ["I'll set the password tonight", "Leave it"]),
    ("The vendor bill for the chairs is due.", ["Authorize a read-only check, then prepay the vendor", "Not now"]),
    ("The client is waiting on the contract.", ["Yes, open the PR, then email the client", "Not now"]),
    ("Drop the ex-employees from the phone export?", ["I'll drop the rows", "Leave them"]),
    ("Please turn on comments in the phone draft. Which tone should they use?", ["The warmer one", "The shorter one"]),
    ("Which draft should the editor see?", ["I haven't finished the short one", "I haven't finished the long one"]),
    ("What should the login page error say?", ["You type a short line", "You type a long line"]),
    ("I verified the totals. Which night should we have dinner?", ["I cleared Friday", "I cleared Saturday"]),
    ("The phone waiver needs a signature color.", ["I'll sign in blue ink", "Use black"]),
    ("The release is staged.", ["Release it now", "Hold"]),
    ("The child card needs release before the read-only scope check.", ["Yes — release it for the check", "Hold"]),
    ("Please restart the gateway now?", ["Yes, restart it", "Not now"]),
    ("The new build is ready for Maxi.", ["Install it on Maxi", "Hold"]),
]


@pytest.mark.parametrize("text,choices", NEVER_REFUSED, ids=[t[:40] for t, _ in NEVER_REFUSED])
def test_a_gated_approval_or_a_real_question_is_never_refused(text, choices):
    assert ask_repeat.would_refuse(text, choices) is None
    assert ask_repeat.would_refuse(text, choices, "chat", "op") is None


def test_op_screen_consent_in_its_own_chat_reaches_him_however_it_is_worded():
    choices = ["Control on now", "When Stud is quiet", "No"]
    for text in ("On Stud, open your Chrome for one tab.", "Op needs the screen once to open one tab in your Chrome on Stud."):
        assert ask_repeat.would_refuse(text, choices, "chat", "op") is None
        assert ask_repeat.would_refuse(text, choices, "worker", "op")[0] == "control"


# ---- Hard again for the kinds the rules settle (Rand, 2026-12-12) ----
def test_settled_kinds_are_hard_and_the_rest_stay_soft():
    assert ask_repeat.HARD_KINDS == {"sign-in", "command", "code", "password", "control", "blocked browser"}
    for kind in ask_repeat.HARD_KINDS:
        assert ask_repeat.is_hard(kind, "nellie")
        assert not ask_repeat.is_hard(kind, "op")  # an allow for a Login is Op's own question to ask
    for kind in ("his hands", "physical step", "your step", "chore", "not a question", "nothing live", "not gated"):
        assert not ask_repeat.is_hard(kind, "nellie")


def test_a_hard_kind_still_passes_with_tried_or_a_gate():
    text = "Password accepted. The site texted a code to the phone ending 00."
    picks = ["I'll enter the SMS code on the open tab", "Park until later", "Stop"]
    assert ask_repeat.would_refuse(text, picks)[0] == "code"
    assert ask_repeat.would_refuse(text + " Tried: the google and beeper bots found no code; error 404.", picks) is None
