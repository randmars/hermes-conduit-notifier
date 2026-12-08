"""Two checks on a question before it reaches Rand's Needs you list (Stud branch).

``repeat_of``: whether a card's new question makes him repeat himself (his rule of 2026-12-06: any
number of questions, never the same one twice). A question is a repeat when it offers him an answer
he already gave on that card, or asks again what he already answered there in other words. A new
question on the same card is not a repeat, however many the card has asked.

``not_his_job``: whether the question should reach him at all (his "Does it need Rand?" rules of
2026-12-06 and 12-07): it hands him a step a bot can do, it is a status note with nothing to
decide, it asks about a chore only his hands can do, or it asks for a choice the rules already
settle. The asker is told what to do instead.

No I/O here: both are pure functions of the text, so the board job and the tool share them."""
from __future__ import annotations

import re

_STOP = frozenset(
    "the and for with that this then now not but you your his her its are was will can may one once only still "
    "after from into over per via any all has have had been did done does don use run try again please rand "
    "card task ask asks reply tap answer latest prior same new old".split())
_PREFIX = re.compile(r"^[A-Z][a-z]+ · t_[0-9a-f]+[^:]{0,60}:\s*")
_REFS = re.compile(r"\bP\d+\b|\bt_[0-9a-f]{6,}\b")
QUESTION_SHARE = 0.5
ANSWER_SHARE = 0.7
ANSWERED = ("answered", "approved", "declined")


def words(text: str) -> set[str]:
    """What a question or an answer is about: its words without the card prefix, earlier question numbers,
    one-time codes and filler, so "after your P684 tap ... fresh code M5P2" reads the same as the last one."""
    text = _REFS.sub("", _PREFIX.sub("", text or ""))
    out = set()
    for word in re.findall(r"[a-z][a-z0-9.\-]*", text.lower()):
        word = word.strip(".-")
        if len(word) < 3 or word in _STOP or sum(ch.isdigit() for ch in word) >= 2:
            continue
        out.add(word[:-1] if word.endswith("s") and len(word) > 4 else word)
    return out


def repeat_of(text: str, choices: list, history: list[dict]):
    """(earlier row, "answer" | "question") when this ask repeats one Rand answered on the same card,
    else None. ``history`` is that card's earlier questions, any order; only answered ones count."""
    asked = words(text)
    rows = sorted((row for row in history if row.get("status") in ANSWERED and row.get("answer")),
                  key=lambda row: row.get("created_at") or 0, reverse=True)
    for row in rows:
        said = words(str(row["answer"]))
        if len(said) >= 2:
            for choice in choices or []:
                offer = words(str(choice))
                if len(offer) >= 2 and len(offer & said) / min(len(offer), len(said)) >= ANSWER_SHARE \
                        and len(offer & said) / len(offer | said) >= 0.5:
                    return row, "answer"
        earlier = words(row.get("text") or "")
        both = len(asked & earlier)
        # A short question shares its frame with the next step ("install X?" then "start X?"): it must
        # match almost word for word. A long one that shares half its words is the same obstacle again.
        need = QUESTION_SHARE if min(len(asked), len(earlier)) >= 12 else 0.8
        if both >= 6 and both / len(asked | earlier) >= need:
            return row, "question"
    return None


def refusal(row: dict, why: str) -> str:
    """What the worker is told in place of a second ask."""
    back = ("you are offering him an answer he already gave" if why == "answer"
            else "this is the question he already answered, in other words")
    return (f"Not sent: {back}. Rand answered {row['id']} on this card: «{row.get('answer')}». He will not be "
            "asked to say it again. Act on that answer now. If you already did and the obstacle is still there, "
            "his saying it again cannot clear it: do not ask. Try another way you have (mail codes and "
            "verification links through the Google read-only tools or the google bot; a Kanban worker never "
            "uses real-screen control and never asks him to turn Control on). If nothing works, block this card "
            "once (kind capability) with the exact error, what you tried, and the one thing only he can do. A "
            "question that is new, about something he has not answered, is fine to ask.")


# ---- Does it need Rand? (2026-12-06; harness/hermes/does-it-need-rand.md in randmars/thot) ----
# An ask that hands the owner a step a bot can do, or a choice the rules already settle, is sent
# back with the route to take instead. "Tried:" in the question, naming what failed on that route,
# lets a step ask through: the check stops reflex asks, not real dead ends.
#
# Built from the shapes of a week of real asks (2026-12-01 to 12-07, 1,682 of them, read on Stud
# and never copied here): what gave an ask away was almost always its choices, which had the owner
# say "I'll clear it", "I'll sign in", "Control on", "Unlocked", or only acknowledge a status note.

_SCREEN = ("Screen route: only Op's live Bot Chat holds the screen. An Op Kanban worker writes the one exact step on "
           "its card and blocks with a reason that starts \"Op's governing Bot Chat, desktop control on Stud:\"; "
           "any other bot files one ready Kanban card to op describing the screen job. Op's live chat asks Rand "
           "once for consent and does the step itself.")
_HANDS = ("If only his hands can do it (a passkey or Touch ID prompt, a cable, a phone in his pocket), it is not a "
          "question: create one Kanban card assigned to `rand` that states the one step and what done looks like, "
          "link it as the parent of your card, and block on it (kind dependency). Your card resumes by itself "
          "when he closes his. From a live chat with him, say the one step once in your reply instead.")

_OTC = (r"(?:otp|passcode|(?:(?:sms|text(?:ed)?|e-?mail(?:ed)?|mfa|2fa|2sv|one[- ]time|verification|security|sign-?in|login|"
        r"6-digit|device)\W+(?:\w+\W+)?|\b(?:the|a|that|this|fresh|new)\s+)code)")                  # a one-time code
_ME = r"(?:\bi(?:['’]ll| will| can|['’]m going to)?|\byou(?:['’]ll| will)?|\brand(?: will)?)"   # who a choice makes act
_SOON = r"(?:\s+\w+){0,2}?\s+"                                                               # "I will just ..."

# (kind, pattern over the question, pattern over one choice), most specific kind first.
_STEPS = (
    ("code",
     re.compile(r"\b(enter|type|relay|paste|read|send)\w*\b[^.?!]{0,50}\b" + _OTC + r"\b|\b(sms|text|email)\b"
                r"[^.?!]{0,30}\b(code|otp)\b[^.?!]{0,60}\b(you|your phone|rand)\b|\breply with (the )?code\b", re.I),
     re.compile(r"\b(clear|complete|finish|do|approve|pass|handle)\w*\b[^.?!]{0,40}\b(mfa|2fa|2-step|two[- ]step|"
                r"two[- ]factor|2sv|otp|sms)\b|\b(type|enter|paste|read|relay|give|do|get|grab)\w*\b[^.?!]{0,30}\b" + _OTC + r"\b|"
                r"\byou\s+(type|enter)\b|" + _ME + _SOON + r"(open|click|tap|follow)\b[^.?!]{0,40}\blink\b|"
                r"\bcode is\b|\breply with (the )?code\b|" + _ME + _SOON + r"finish\b[^.?!]{0,30}\boauth\b", re.I)),
    ("blocked browser",
     re.compile(r"\b(clear|complete|solve|finish|pass)\w*\b[^.?!]{0,40}\b(h?captcha|recaptcha|cloudflare|turnstile|cf)\b|"
                r"\b(h?captcha|recaptcha|cloudflare)\b[^.?!]{0,60}\b(myself|yourself|you)\b", re.I),
     re.compile(r"\b(clear|complete|solve|finish|pass|do)\w*\b[^.?!]{0,40}\b(h?captcha|recaptcha|cloudflare|turnstile|"
                r"device[- ]verif\w*|device check|bot check)\b", re.I)),
    ("control",
     re.compile(r"\b(turn|switch|enable|open|allow|grant)\w*\b[^.?!]{0,50}\bcontrol\b|\bcontrol\b[^.?!]{0,30}\b"
                r"(is |still )?(offline|off|denied)\b|\bop\b\W{0,6}(bot )?screen\b|hermes desktop|"
                r"\bneeds?\b[^.?!]{0,20}\b(stud|desktop|computer|screen)[- ]control\b|\buse your (chrome|safari)\b|"
                r"\byour (chrome|safari) on (stud|maxi)\b", re.I),
     re.compile(r"\bcontrol\b[^.?!]{0,25}\b(on|confirmed|enabled|granted)\b|\b(turn|switch|enable|allow|grant)\w*\b"
                r"[^.?!]{0,40}\bcontrol\b|\b(free|open) stud chrome\b|\bscreen is free\b|\bhold(s|ing)? (the )?screen\b|"
                r"\bcobrowse\b|\bop\b\W{0,6}(bot )?screen\b|\b(stud|his|your) (real|daily|regular) chrome\b|"
                r"\bop (uses|drives)\b[^.?!]{0,20}\b(chrome|safari)\b|\blet op drive\b", re.I)),
    ("command",
     re.compile(r"\b(run|type|paste)\b[^.?!]{0,60}\b(terminal|sudo)\b|\bsudo [a-z]", re.I),
     re.compile(_ME + _SOON + r"(run|type|paste)\b[^.?!]{0,40}\b(command|terminal|script|sudo)\b|\brun it yourself\b", re.I)),
    ("password",
     re.compile(r"\bupdate (this|that|the) login\b[^?!]{0,60}\breply when done\b|"
                r"\b(type|enter|update|fix|set)\w*\b[^.?!]{0,50}\bpassword\b[^.?!]{0,40}\b(yourself|myself)\b|"
                r"\b(you|rand)\b[^.?!]{0,20}\b(must|need to|has to|should)\s+(type|enter|update|fix|set)\b[^.?!]{0,40}"
                r"\bpassword\b", re.I),
     re.compile(_ME + _SOON + r"(update|fix|change|set|correct|sort|type|enter)\w*\b[^.?!]{0,40}\b(password|credentials?)\b|"
                r"\byou\s+update\b[^.?!]{0,30}\blogin\b|\bi\s+(fixed|updated|changed|corrected)\b[^.?!]{0,40}"
                r"\b(password|credentials?)\b|\bpassword updated\b", re.I)),
    ("sign-in",
     re.compile(r"\bsign in yourself\b|\b(you|rand)\s+(must|need to|have to|has to|should)\s+(sign|log)[ -]in\b|"
                r"\bneeds?\s+(you|rand)\s+to\s+(sign|log)[ -]in\b|(?:^|[.!?:]\s+)(sign|log) in(to)? (to )?[^.?!]{0,80}"
                r"(,| and | then | or )", re.I),
     re.compile(_ME + _SOON + r"(sign|log)[ -]in\b|^\W*signed in\b|^\W*sign in (to|at|on)\b", re.I)),
    ("his hands",
     re.compile(r"\bunlock it\b[^.?!]{0,40}\b(then|and) (tell|reply|let)\b|\b(please )?(click|tap|press) allow\b|"
                r"\bneeds? one phone tap\b", re.I),
     re.compile(r"\b(complete|finish|approve|use|do)\w*\b[^.?!]{0,30}\b(passkey|touch ?id|face ?id|security key)\b|"
                r"^\W*unlocked\b|" + _ME + _SOON + r"(finish )?unlock\b|" + _ME + _SOON + r"(click|tap|press)\s+(allow|it)\b|"
                r"\bi\s+(saw it and )?clicked\s+allow\b|\bi['’]m at my phone\b", re.I)),
    ("physical step",
     re.compile(r"\bplease (power|plug|unplug|reconnect|turn on)\b|\b(power on|plug in|reconnect)\b[^.?!]{0,60}\b(then|and) "
                r"(tell|reply|let me know)\b", re.I),
     re.compile(_ME + _SOON + r"(plug|power|wake|attach|reattach|reconnect|switch on)\b|" + _ME + _SOON + r"connect\b[^.?!]{0,30}"
                r"\b(drive|disk|cable|usb|hd\d+|backup|ipad|iphone|phone|serial)\b|^\W*(powered on|plugged in|"
                r"reconnect(ed)?|attached|already reattached)\b|\bi['’]ll run (the )?checklist\b", re.I)),
    ("your step",
     re.compile(r"\bon (stud|maxi|your (mac|phone|iphone|ipad))\b,? (please )?(open|go to|click|run|launch)\b|"
                r"\bplease (open|click|run|paste|install|restart|launch)\b|\b(open|go to)\b[^.?!]{0,60}→|"
                r"\bneeds you at (stud|maxi|the (mac|keyboard))\b|\bonly you can (do|open|use)\b|"
                r"\b(then )?reply when done\b|(?:^|[.!?:]\s+)(unlock it\b|click allow\b|tap allow\b|plug in\b|"
                r"power on\b|open (it|this|your|stud|chrome|safari|hermes|conduit|lines|1password|the app)\b)[^.?!]{0,80}"
                r"(,| and | then )", re.I),
     re.compile(_ME + _SOON + r"(export|pull|read|check|do|run|open|click|clear|mint|issue|look)\b[^.?!]{0,50}"
                r"\b(myself|yourself)\b|" + _ME + _SOON + r"(paste|pull|export|drop|send)\b[^.?!]{0,50}\b(headers?|rows?|"
                r"statement|screenshot|inventory|copies|fields|facts)\b|^\W*(paste|upload)\b|\bi(?:['’]ll| will)\s+clear\b|"
                r"\bi\s+(already\s+)?(clicked|cleared|ran)\b|\bi\s+(finished|did|completed)\b[^.?!]{0,40}\b(retest|test|"
                r"check|checklist)\b|" + _ME + _SOON + r"(do|run)\s+(it|this|that)\s+now\b[^.?!]{0,20}\b(report|reply)\b|"
                r"\bi\s+mint\b|\byou\s+(open|click|check|run|go to)\b|\bowner-attended\b|\brand looks\b|"
                r"^\W*(emptied|cleared|pasted|entered|clicked|enrolled)\b|"
                r"^\W*done\s*[—–:,-]+\s*(i\s+)?(\w+\s+){0,3}?(updated|cleared|ran|picked|clicked|pasted|entered|enrolled|"
                r"opened|installed|reattached)\b", re.I)),
)
_ROUTES = {
    "control": "Do not ask Rand to switch Control on, free the screen or work on Op Screen. " + _SCREEN,
    "blocked browser": "A site that blocks your browser is not Rand's to clear. Use the service's API or CLI where "
                       "one exists; otherwise Op's visible browser profile, then his Chrome or Safari with his "
                       "consent. " + _SCREEN,
    "code": "A bot permitted to use the Login enters the code or opens the link itself. Ask the google bot for a mail "
            "code or link, or the beeper bot for a text code, start a fresh sign-in so it is current, and enter it. "
            "Never write the code anywhere. Prefer a passkey or authenticator where the site offers one, and tell "
            "Op when a site that texts codes also offers an authenticator.",
    "command": "Do not ask Rand to type a command. Run it yourself; if your terminal refuses it, card the machine's "
               "own bot (Sis on Stud, Hermaxi on Maxi) with the exact command.",
    "password": "Do not ask Rand to type or fix a password. Check the fill first; then one question on which Login "
                "to use; then one question on whether he wants a reset, which Op does itself. For a test, create a "
                "test account.",
    "sign-in": "Do not ask Rand to sign in. Sign-in goes to Op: message op, or file one ready Kanban card assigned "
               "to op, naming the site, the saved Login if you know it and the exact read you need. Op signs in "
               "with the saved Login in its own browser and posts the result on your card; a read-only sign-in "
               "needs no answer from Rand. A site that refuses bots goes to its API or CLI, then to Op's visible "
               "browser profile; a cold sign-in in a headless browser is not retried.",
    "his hands": "A passkey prompt, Touch ID, an unlock or a system Allow prompt is not a question for Needs you. "
                 "Try what a bot can do first (an authenticator code saved on the Login; Op's screen route). "
                 + _HANDS,
    "physical step": "A step only Rand's hands can do is not a question, and nobody asks him whether it is done. "
                     + _HANDS,
    "your step": "Do not hand Rand a step a bot can do, and do not ask him to report what he sees. MCP, API or CLI "
                 "first. A step on a machine goes to that machine's bot (Sis on Stud, Hermaxi on Maxi). A step in "
                 "his browser or a Mac app goes to Op. " + _SCREEN + " " + _HANDS,
}
_AGAIN = (" If you have done that and it truly failed, ask again with \"Tried:\" in the question, saying what you "
          "tried and the exact error, and why Rand can do it when a bot cannot.")

# A choice that only parks or declines: it does not decide whether the ask hands him a step.
_PARK = re.compile(r"^\W*(not now|not yet|no\b|later\b|park\b|hold\b|skip\b|stop\b|drop\b|deny\b|cancel\b|leave\b|pause\b|"
                   r"defer\b|wait\b|retry later\b|keep (it |this )?(parked|blocked|on hold|open)\b|close\b|dismiss\b|"
                   r"withdraw|something else|other\b|different\b)", re.I)

# ---- Not a question at all: every choice only acknowledges ----
_ACK = re.compile(r"^\W*(got it|ok(ay)?\b|seen\b|noted\b|dismiss\b|review (the task|later|it)\b|withdrawn\b|"
                  r"keep (both )?open\b|leave( it)?( open)?\W*$|something is wrong\b|not now\W*$)", re.I)
_REAL_ACK = re.compile(r"^\W*(got it|seen\b|noted\b|dismiss\b|withdrawn\b|review the task\b|ok(ay)?\s*[—–-])", re.I)
_NOTICE = re.compile(r"\bno action is needed\b|\bthis is a test (item|card)\b|\bis obsolete\b|\bwithdrawing stale\b|"
                     r"\bduplicate dismiss\b|\bdismiss (this|accidental)\b|\btest card\b[^.?!]{0,20}\bignore\b|"
                     r"\bprobe only\b|\bignore if you see this\b", re.I)
_STATUS = ("Not sent: this is a status note, not a question. Nothing in it is for Rand to decide, so it does not go "
           "on his Needs you list. Put the status in a comment on your card and carry on. If an earlier question "
           "of yours is stale, withdraw it yourself (work_propose with withdraw); do not ask him to dismiss it.")

# ---- A hands-only chore: no question about tracking it (2026-12-07) ----
_CHORE = re.compile(r"\bphysical (install|work|step)\b[^?!]{0,80}\b(only you|i can['’]t)\b[^?!]{0,80}\bhow should\b|"
                    r"\bwhat should i do with your (home )?task\b|\bhow did it go\b|"
                    r"\byou said you(['’]ll| will)\b[^.?!]{0,60}\b(reply|report)\b", re.I)
_CHORE_PICK = re.compile(r"\bi haven['’]t finished\b|\bi finished\b|\bi['’]m dropping it\b|\bkeep it on my list\b|"
                         r"\bi['’]ll do the \w+ myself\b|^\W*(still to do|mark it done|already done|still pending)\b|"
                         r"\bleave (it )?open for me\b|^\W*done:\s", re.I)
_CHORE_ROUTE = ("Not sent: a chore only Rand's hands can do gets no question (2026-12-07). Do not ask how to track "
                "it, whether to keep it open, or whether it is done. Reassign this card to `rand` with one comment "
                "saying what the chore is and what done looks like, and end your run. If a later software step "
                "depends on it, make that a separate card with this one as its parent.")

# ---- Choices the rules already settle ----
_GATED = re.compile(r"\b(merge|deploy|send|purchase|buy|pay|delete|wipe|install|restart|reboot|apply|write|sign[- ]?in|"
                    r"log[- ]?in|reset|rotate|enable|boot ?out|bootstrap|migrat\w+|publish|issue|mint|grant|copy|charge|payment|"
                    r"book\w*|submit|file|credential\w*|password|token|key|vault|live|prod(uction)?|card[- ]auth\w*|"
                    r"authori[sz]ation|chrome|safari|control|screen)\b|[$€£]\s?\d", re.I)
_DRY = r"(read[- ]only|offline|dry[- ]run|rehearsal|scratch|fixture)"
_DRY_PICK = re.compile(r"^\W*(yes\W+)?(?:(?:op|sis|roi|lin|hank|leo|nellie|thot|\w+bot)\s+)?(start|run|do|finish|check|verify|"
                       r"look|prepare|authorize|approve|re-?run|begin|recheck|release)e?s?\b[^.?!]{0,60}\b" + _DRY + r"\b", re.I)
_LOOK_PICK = re.compile(r"^\W*(yes\W+)?(check|verify|inspect|read|look (at|it up|into)|identify|compare|recheck|"
                        r"prepare|draft)\b(?![^.?!]*\b(fix|change|update|edit|remove|move|replace|continue)\b)", re.I)
_PLAN_ASK = re.compile(r"\bshould i (prepare|draft|write up|scope)\b[^.?!]{0,80}\b(design|plan|draft|proposal)\b", re.I)
_DRY_ASK = re.compile(r"\b(ok|okay|may i|can i|should i|approve|authorize)\b[^.?!]{0,60}\b" + _DRY + r"\b[^.?!]{0,80}\?",
                      re.I)
_DRY_ROUTE = ("Not sent: work that changes nothing live needs no ask (AGENTS.md, 2026-12-06). A read-only check, an "
              "offline rehearsal, a staging or scratch build, a dry run, a fixture test and drafting the exact "
              "artifact for a later gated step need no approval. Do it now and report the result. Ask only for the "
              "live step that follows, naming the exact action.")
_OPEN_PICK = re.compile(r"^\W*(yes\W+)?((open|create|file)\b[^.?!]{0,30}\b(pr|pull request)\b|(post|add) (the|a|one) "
                        r"comment\b|show (only )?the \w+ card\b)", re.I)
_NOT_OURS = re.compile(r"\bupstream\b|\b(aren['’]t|not) yours\b|\bexternal\b|\bpublic repo\b", re.I)
_OPEN_ROUTE = ("Not sent: opening a PR in Rand's own repos, commenting on a card and showing him a card or a draft "
               "are not gated. Do it, then ask only for the gated step (merge, deploy, send), naming the exact "
               "artifact.")

_TRIED = re.compile(r"\btried:", re.I)
# The note some askers put in front of a question; it is not part of what is asked.
_DISCLAIM = re.compile(r"(?:wants your approval\s*)?\(?\s*this tap does not approve[^):]*\)?:?\s*", re.I)


KINDS = tuple(kind for kind, _q, _p in _STEPS) + ("not a question", "chore", "nothing live", "not gated")
_SENT_BACK = "Not sent (Does it need Rand?, harness/hermes/does-it-need-rand.md). "


def _his_step(choice: str):
    """The kind of step this one choice has Rand do, or None."""
    for kind, _question, pick in _STEPS:
        if pick.search(choice):
            return kind
    return None


def _handed_over(text: str, picks: list[str], skip: frozenset):
    """The kind of step this ask hands him, or None. The question may say so outright. Otherwise the
    choices decide: the first one (the recommended one) has him do it, or every choice that is not a
    park or a decline does. One "I'll do it myself" among real alternatives is his to pick."""
    for kind, question, _pick in _STEPS:
        if kind not in skip and question.search(text):
            return kind
    steps = [_his_step(pick) for pick in picks]
    live = [kind for pick, kind in zip(picks, steps) if kind or not _PARK.match(pick)]
    kind = steps[0] if steps and steps[0] else (live[0] if live and all(live) else None)
    return kind if kind and kind not in skip else None


def not_his_job(text: str, choices: list, where: str = "worker", profile: str = ""):
    """(kind, what to do instead) when this ask should not reach Rand, else None.

    ``choices`` are in the order he would see them, the recommended one first. ``where`` is "worker"
    for a headless Kanban worker or the board job, and "chat" for a live chat. In its own live chat Op
    may ask for the screen: that consent is Op's to ask, once (2026-12-07)."""
    text = _DISCLAIM.sub("", _REFS.sub("", text or ""))
    picks = [str(choice) for choice in choices or [] if str(choice).strip()]
    first = picks[0] if picks else ""

    # Not a question: every choice only acknowledges, or the text itself says nothing is needed.
    if picks and all(_ACK.match(pick) for pick in picks) and any(_REAL_ACK.match(pick) for pick in picks):
        return "not a question", _STATUS
    if _NOTICE.search(text) and not any(_GATED.search(pick) for pick in picks):
        return "not a question", _STATUS

    # A chore only his hands can do, tracked by question.
    if _CHORE.search(text) or sum(1 for pick in picks if _CHORE_PICK.search(pick)) >= 2:
        return "chore", _CHORE_ROUTE

    # A step handed to him. "Tried:" lets a real dead end through.
    if not _TRIED.search(text):
        skip = frozenset({"control"}) if (where == "chat" and profile == "op") else frozenset()
        kind = _handed_over(text, picks, skip)
        if kind:
            return kind, _SENT_BACK + _ROUTES[kind] + _AGAIN

    # A choice the rules already settle. Only when the recommended choice names nothing gated.
    if first and not _GATED.search(first):
        only_parks_beside_it = len(picks) >= 2 and all(_PARK.match(pick) for pick in picks[1:])
        if (_DRY_PICK.search(first) or (_LOOK_PICK.search(first) and only_parks_beside_it)
                or ((_DRY_ASK.search(text) or _PLAN_ASK.search(text)) and not _GATED.search(text))):
            return "nothing live", _DRY_ROUTE
    if _OPEN_PICK.search(first) and not _NOT_OURS.search(text + " " + first):
        return "not gated", _OPEN_ROUTE
    return None
