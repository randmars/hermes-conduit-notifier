"""Two checks on a question before it reaches Rand's Needs you list (Stud branch).

``repeat_of``: whether a new question makes him repeat himself (his rule of 2026-12-06: any
number of questions, never the same one twice). History is every answered proposal from any card
or chat in the last 30 days (not only the same card). A question is a repeat when it offers him an
answer he already gave, or asks again what he already answered in other words, with the same
subject/amount differ logic. A new question about different items or amounts is not a repeat.

``not_his_job``: the check that refuses today, a headless worker's ask that hands him a step a bot can
do (his "Does it need Rand?" rules of 2026-12-06). Unchanged.

``would_refuse``: the wider check (2026-12-07). Soft since 2026-12-08 (Rand: "Ship it soft"): the tool
sends a question back once and lets it through when sent again unchanged; report-only while the file
``conduit/ask-guard.off`` exists. It says whether the question should
reach him at all: it hands him a step a bot can do, it is a status note with nothing to decide, it
asks about a chore only his hands can do, or it asks for a choice the rules already settle. A
question that names anything gated is never sent back. Every new question is written to a report
(``report_line``) with no text in it.

No I/O here: all are pure functions of the text, so the board job and the tool share them."""
from __future__ import annotations

import json
import re
from typing import Optional

_STOP = frozenset(
    "the and for with that this then now not but you your his her its are was will can may one once only still "
    "after from into over per via any all has have had been did done does don use run try again please rand "
    "card task ask asks reply tap answer latest prior same new old".split())
_PREFIX = re.compile(r"^[A-Z][a-z]+ · t_[0-9a-f]+[^:]{0,60}:\s*")
_REFS = re.compile(r"\bP\d+\b|\bt_[0-9a-f]{6,}\b")
QUESTION_SHARE = 0.5
ANSWER_SHARE = 0.7
ANSWERED = ("answered", "approved", "declined")

# Cross-card history window (G82): answered proposals older than this are ignored.
REPEAT_DAYS = 30
REPEAT_WINDOW = REPEAT_DAYS * 86400


# Reporting lines (BOTS.md "Reporting lines"). Everyone not listed reports to the Chief of Staff.
COS = "default"
SUPERVISOR = {
    "thot": "lin", "cotery": "lin", "freebuff": "lin", "ciso": "sis",
    "google": "contextforge", "beeper": "contextforge", "intercom": "contextforge",
    "herbot": "contextforge", "chatwoot": "contextforge",
}


def supervisor_of(profile: str) -> str:
    """The profile an ask from ``profile`` climbs to; the Chief of Staff has none."""
    p = (profile or COS).strip() or COS
    if p in ("chief", "chief-of-staff", "cos"):
        p = COS
    return COS if p == COS else SUPERVISOR.get(p, COS)


def climb(profile: str) -> list:
    """Profile, then each supervisor up to the Chief of Staff (last)."""
    out = [(profile or COS).strip() or COS]
    while out[-1] != COS and len(out) < 8:
        out.append(supervisor_of(out[-1]))
    return out


def ownership_target(text: str, choices: list[str], bots: set[str]) -> str | None:
    """Match the Stud bridge's conservative ownership policy (#3600)."""
    who = r"\b(who|which (?:bot|agent|profile))\b[^?.!]{0,40}\b(should|will|can|must|does|handles?|owns?|places?|accepts?|signs?|gives?)\b"
    person = r"\bwho (?:should|can|do|does|will)\b[^?.!]{0,25}\b(ask|give|provide|contact|tell|name)\b"
    if not re.search(who, text, re.I) or re.search(person, text, re.I):
        return None
    if any(re.search(r"\b(approv\w*|authori[sz]e\w*)\b", choice, re.I) for choice in choices):
        return None
    words = f"{text} {' '.join(choices)}"
    if not bots or not re.search(r"\b(?:" + "|".join(re.escape(n) for n in sorted(bots)) + r")\b", words, re.I):
        return None
    areas = [owner for owner, terms in (
        ("junkie", r"shopping|purchas\w*|buy\w*|sell\w*|resale|donat\w*|back ?market|ebay|depop|quote"),
        ("nellie", r"stripe|forum"),
    ) if re.search(rf"\b(?:{terms})\b", words, re.I)]
    if not areas and re.search(r"\b(sign[- ]?in|log[- ]?in|logins?|password|1password|vault|totp|authenticator)\b", words, re.I):
        areas = ["op"]
    return areas[0] if len(areas) == 1 else None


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


# What a question is about when one card covers several things: the items it decides, named the way cards name
# items: "#349", "SKU ROI-349", "ROI-349", "item 349", "asset #349", each read as its number. ``words`` drops
# these (a word with two digits reads as a one-time code), so on their own a question about #349 and the
# answered one about #342 can read the same (junkie, t_5311d38b, 2026-12-08). A code, a year, an error
# number or a listing id is never an item. The choices say which items are decided, so they are read first;
# the text only when no choice names one. Two questions are about different items only when each names
# items and they share none. An amount is not a subject, but a choice at one amount is not the answer he
# gave at another.
_HASH = re.compile(r"#\s?(\d{2,})\b(?!-\d)")  # not an id written in groups, like #12-34567-89012
_NAMED = re.compile(r"\b(?:sku|item|asset|lot)s?\s*(?:(?:numbers?|num\.?|nbr\.?|no\.?)\s*[#:]?|#\s*:?|:)?\s*(?:[a-z]{1,12}-)?(\d{2,})\b(?!-\d)",
                    re.I)
_SKU = re.compile(r"\b(?!(?:HTTPS?|ERR|ERROR|FY|CVE|RFC|ISO|PR|TLS|SHA|MD|UTF|UTC|GMT|GPT|TY|ID|PO|AES|IRS|PIN|OTP|SMS|MFA|"
                  r"TOTP|CODE|FORM|INV|ORDER|BOX|CASE|REF|TICKET|ACCT|CLAIM)-)[A-Z]{2,6}-(\d{3,})\b(?!-\d)")
# "#" after these is a status code, pull request, year, step or line, not an item.
_NOT_ITEM_WORD = frozenset("http https pr prs fy error err code status issue issues ticket step steps option line page row "
                           "rows cve pull request rule section part version v form invoice inv number no box order schedule case account "
                           "acct ref reference ticket claim policy room unit suite flight confirmation".split())
_AMOUNT = re.compile(r"[$€£]\s?(\d[\d,]*(?:\.\d+)?)")
_PORT = re.compile(r"\bport\s+(\d{2,5})\b", re.I)


def _item_number(digits: str) -> Optional[str]:
    """An item number is 3-5 digits and not a year: a shorter one is a line or a box, a longer run is a
    one-time code or a listing, offer or order id."""
    number = digits.lstrip("0") or "0"
    if not 3 <= len(number) <= 5 or (len(number) == 4 and number[:2] in ("19", "20")):
        return None
    return number


def _singular(word):
    """The word and its possible singular forms: "rows" -> row, "boxes" -> box, "policies" -> policy.

    Only a real plural ending is cut, so "vs" and "press" are not read as "v" and "pres"."""
    forms = {word}
    if word.endswith("ies") and len(word) > 4:
        forms.add(word[:-3] + "y")
    elif re.search(r"(?:[sxz]|ch|sh)es$", word) and len(word) > 4:
        forms.update({word[:-2], word[:-1]})  # "boxes" -> box, "cases" -> case
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 2:
        forms.add(word[:-1])
    return forms


def _found(text: str) -> list:
    """(position, item number) for every item a question, choice or answer names, in order."""
    text = _REFS.sub("", str(text or ""))
    found = []
    for hit in _HASH.finditer(text):
        before = text[:hit.start()]
        if before and (before[-1].isalnum() or before[-1] in "#_"):
            continue
        # The label in front, past a colon, bracket, hyphen or quote but not a sentence break: "Form: #1040",
        # "error (#500)", "line item (#12)"; "Hold the room. #349" keeps #349.
        tail = before[-40:].lower()
        label = re.search(r"([a-z]+)[\s:(\[\-'\"]*$", tail)
        word = label.group(1) if label else ""
        if word and (_singular(word) & _NOT_ITEM_WORD
                     or re.search(r"\bline[\s\-]*items?[\s:(\[\-'\"]*$", tail)):
            continue
        found.append((hit.start(), hit.group(1)))
    found += [(hit.start(), hit.group(1)) for hit in _NAMED.finditer(text)
              if not re.search(r"\bline[\s\W]*$", text[:hit.start()], re.I)]
    found += [(hit.start(), hit.group(1)) for hit in _SKU.finditer(text)]
    return sorted((at, number) for at, number in ((at, _item_number(digits)) for at, digits in found) if number)


def items(text: str) -> set[str]:
    """The item numbers a question, choice or answer names."""
    return {number for _at, number in _found(text)}


def _as_list(choices) -> list:
    if isinstance(choices, str):
        try:
            choices = json.loads(choices)
        except ValueError:
            return [choices]
    return [str(choice) for choice in choices] if isinstance(choices, (list, tuple)) else []


def _decided(text: str, choices=None) -> tuple[set, bool]:
    """(the items a question decides, whether its choices name them). The choices say which items are
    decided; when none names one, the first item its text names is the subject (a later number in the
    text, such as a line or a form, is not)."""
    named = set().union(*(items(choice) for choice in _as_list(choices))) if _as_list(choices) else set()
    if named:
        return named, True
    first = _found(text)
    return ({first[0][1]} if first else set()), False


def subject(text: str, choices=None) -> set[str]:
    """The items a question decides (see ``_decided``)."""
    return _decided(text, choices)[0]


def amounts(text: str) -> set[str]:
    """The amounts of money a choice or an answer names, as numbers ($80 and $80.00 are the same)."""
    out = set()
    for raw in _AMOUNT.findall(str(text or "")):
        if "." not in raw and re.fullmatch(r"\d+,\d{2}", raw):
            raw = raw.replace(",", ".")  # 12,50 written the European way
        try:
            out.add(f"{float(raw.replace(',', '')):.2f}")
        except (ValueError, OverflowError):
            continue
    return out


def ports(text: str) -> set[str]:
    """Network ports are scope, never inventory items."""
    return set(_PORT.findall(str(text or "")))


def _when(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _differ(one: set, other: set) -> bool:
    """True only when both name items and they share none."""
    return bool(one and other and not one & other)


def _row_when(row: dict) -> float:
    """When the answer landed: answered_at, else created_at."""
    return _when(row.get("answered_at")) or _when(row.get("created_at"))


def in_repeat_window(row: dict, now: float | None = None, window: float = REPEAT_WINDOW) -> bool:
    """True when an answered row is inside the cross-card lookback (default 30 days).

    Timestamps below 1e9 (before 2001-09) are treated as synthetic ordering keys from
    unit tests, not real wall times, so they stay in-window.
    """
    when = _row_when(row)
    if when <= 0 or when < 1_000_000_000:
        return True
    stamp = float(now if now is not None else __import__("time").time())
    return stamp - when <= window


def recent_answered(history: list[dict], now: float | None = None, window: float = REPEAT_WINDOW) -> list[dict]:
    """Answered rows inside the lookback, newest first. Any card or chat; no same-card filter."""
    rows = [row for row in history
            if row.get("status") in ANSWERED and row.get("answer") and in_repeat_window(row, now, window)]
    return sorted(rows, key=lambda row: _row_when(row), reverse=True)


def repeat_of(text: str, choices: list, history: list[dict], now: float | None = None,
              window: float = REPEAT_WINDOW):
    """(earlier row, "answer" | "question") when this ask repeats one Rand already answered,
    else None. ``history`` is answered proposals from any card or chat (callers pass the last
    30 days across the store); only answered ones inside ``window`` count.

    Standing decisions and prior answers suppress a duplicate ask only. They are never approval
    or execution authority. Distinct scope (items) or amount is never a repeat.

    "Any number of questions, never the same one twice": a question that decides other items than the
    earlier question did, or whose choices decide an item the earlier question, its choices and his answer never named,
    is about something else, so it is not a repeat of that one, however alike the rest reads. A choice about another item, or at an amount his answer did not name, is not his answer."""
    exact = exact_repeat(text, choices, history, now=now, window=window)
    if exact is not None:
        return exact, "exact"
    asked = words(text)
    about, from_choices = _decided(text, choices)
    asked_ports = ports(" ".join([str(text or ""), " ".join(_as_list(choices))]))
    rows = recent_answered(history, now=now, window=window)
    for row in rows:
        before = items(" ".join([str(row.get("text") or ""), " ".join(_as_list(row.get("choices"))), str(row["answer"])]))
        before_ports = ports(" ".join([str(row.get("text") or ""), " ".join(_as_list(row.get("choices"))), str(row["answer"])]))
        if _differ(about, subject(row.get("text"), row.get("choices"))) or (asked_ports and before_ports and asked_ports.isdisjoint(before_ports)) or (from_choices and about - before):
            continue
        said = words(str(row["answer"]))
        if len(said) >= 2:
            for choice in _as_list(choices):
                if amounts(str(choice)) - amounts(str(row["answer"])) or _differ(items(choice), items(row["answer"])):
                    continue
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
            else "this is the exact question he already answered" if why == "exact"
            else "this is the question he already answered, in other words")
    where = "on this card" if row.get("source_id") or row.get("chat") else "earlier"
    if row.get("source_id"):
        where = f"on card {row.get('source_id')}"
    elif row.get("chat"):
        where = "in an earlier chat"
    return (f"Not sent: {back}. Rand answered {row['id']} {where}: «{row.get('answer')}». He will not be "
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

_OTC = (r"(?:otp|passcode|(?:sms|text(?:ed)?|e-?mail(?:ed)?|mfa|2fa|2sv|one[- ]time|verification|sign-?in|login|"
        r"6-digit)\W+(?:\w+\W+)?code)")                     # a one-time code, never bare "the code"
_ME = r"(?:\bi(?:['’]ll| will| can|['’]m going to)?|\byou(?:['’]ll| will)?|\brand(?: will)?)"   # who a choice makes act
_SOON = r"(?:\s+\w+){0,2}?\s+"                                                               # "I will just ..."

# (kind, pattern over the question, pattern over one choice), most specific kind first.
_STEPS = (
    ("code",
     re.compile(r"\b(enter|type|relay|paste|send)\b[^.?!]{0,50}\b" + _OTC + r"\b|\b(sms|text|email)\b"
                r"[^.?!]{0,30}\b(code|otp)\b[^.?!]{0,60}\b(you|your phone|rand)\b", re.I),
     re.compile(_ME + _SOON + r"(clear|complete|finish|pass|handle)\w*\b[^.?!]{0,40}\b(mfa|2fa|2-step|two[- ]step|"
                r"two[- ]factor|2sv|otp|sms)\b|\b(type|enter|paste|relay|give)\b[^.?!]{0,30}\b" + _OTC + r"\b|"
                r"" + _ME + _SOON + r"(open|click|tap|follow)\b[^.?!]{0,40}\blink\b|"
                r"" + _ME + _SOON + r"finish\b[^.?!]{0,30}\boauth\b", re.I)),
    ("blocked browser",
     re.compile(r"\b(clear|complete|solve|finish|pass)\w*\b[^.?!]{0,40}\b(h?captcha|recaptcha|cloudflare|turnstile|cf)\b|"
                r"\b(h?captcha|recaptcha|cloudflare)\b[^.?!]{0,60}\b(myself|yourself|you)\b", re.I),
     re.compile(r"\b(clear|complete|solve|finish|pass|do)\w*\b[^.?!]{0,40}\b(h?captcha|recaptcha|cloudflare|turnstile|"
                r"device[- ]verif\w*|device check|bot check)\b", re.I)),
    ("control",
     re.compile(r"\b(turn|switch|enable|open|allow|grant)\w*\b[^.?!]{0,50}\b(stud|conduit|desktop|computer|screen)\W+control\b|"
                r"\b(stud|conduit|desktop|computer|screen)\W+control\b[^.?!]{0,30}\b(is |still )?(offline|off|denied)\b|"
                r"\bop\b\W{0,6}(bot )?screen\b|"
                r"\bneeds?\b[^.?!]{0,20}\b(stud|desktop|computer|screen)[- ]control\b|\buse your (chrome|safari)\b|"
                r"\byour (chrome|safari) on (stud|maxi)\b", re.I),
     re.compile(r"\bcontrol\b[^.?!]{0,25}\b(on|confirmed|enabled|granted)\b|\b(turn|switch|enable|allow|grant)\w*\b"
                r"[^.?!]{0,40}\bcontrol\b|\b(free|open) stud chrome\b|\bscreen is free\b|\bhold(s|ing)? (the )?screen\b|"
                r"\bop\b\W{0,6}(bot )?screen\b|\b(stud|his|your) (real|daily|regular) chrome\b|"
                r"\bop (uses|drives)\b[^.?!]{0,20}\b(chrome|safari)\b|\blet op drive\b|"
                + _ME + _SOON + r"open\b[^.?!]{0,20}\bhermes desktop\b", re.I)),
    ("command",
     re.compile(r"\b(run|type|paste)\b[^.?!]{0,60}\b(terminal|sudo)\b", re.I),
     re.compile(_ME + _SOON + r"(run|type|paste)\b[^.?!]{0,40}\b(command|terminal|script|sudo)\b|\brun it yourself\b", re.I)),
    ("password",
     re.compile(r"(?!x)x"),  # decided by the choices
     re.compile(_ME + _SOON + r"(update|fix|change|set|correct|sort|type|enter)\w*\b[^.?!]{0,40}\b(password|credentials?)\b|"
                r"\byou\s+update\b[^.?!]{0,30}\b(password|1password)\b|\bi\s+(fixed|updated|changed|corrected)\b[^.?!]{0,40}"
                r"\b(password|credentials?)\b|\bpassword updated\b", re.I)),
    ("sign-in",
     re.compile(r"\bsign in yourself\b|\b(you|rand)\s+(must|need to|have to|has to|should)\s+(sign|log)[ -]in\b|"
                r"\bneeds?\s+(you|rand)\s+to\s+(sign|log)[ -]in\b", re.I),
     re.compile(_ME + _SOON + r"(sign|log)[ -]in\b(?=\s*$|\s+(to|at|on|myself|now|tonight|later|once|again|there|here)\b)|^\W*sign in (to|at|on)\b", re.I)),
    ("his hands",
     re.compile(r"\bunlock it\b[^.?!]{0,40}\b(then|and) (tell|reply|let)\b|\b(please )?(click|tap|press) allow\b", re.I),
     re.compile(r"\b(complete|finish|use|do)\w*\b[^.?!]{0,30}\b(passkey|touch ?id|face ?id)\b|"
                r"^\W*unlocked\b|" + _ME + _SOON + r"(finish )?unlock\b|" + _ME + _SOON + r"(click|tap|press)\s+allow\b|"
                r"\bi\s+(saw it and )?clicked\s+allow\b", re.I)),
    ("physical step",
     re.compile(r"\b(power on|plug in|reconnect)\b[^.?!]{0,60}\b(then|and) (tell|reply|let me know)\b", re.I),
     re.compile(_ME + _SOON + r"(plug (it |\w+ )?in|power (it |\w+ )?(on|off|up)|wake|reattach|reconnect|switch (it |\w+ )?on)\b|" + _ME + _SOON + r"(attach|connect)\b[^.?!]{0,30}"
                r"\b(drive|disk|cable|usb|hd\d+|ipad|iphone|phone|serial|uart)\b|^\W*(powered on|plugged in|"
                r"reconnect(ed)?|attached|already reattached)\b|\bi['’]ll run (the )?checklist\b", re.I)),
    ("your step",
     re.compile(r"(?!x)x"),  # only the choices decide: free-text triggers wrongly refused real questions (review)
     re.compile(_ME + _SOON + r"(export|pull|read|check|do|run|open|click|clear|mint|issue|look)\b[^.?!]{0,50}"
                r"\b(myself|yourself)\b|" + _ME + _SOON + r"(paste|pull|export|drop|send)\b[^.?!]{0,50}\b(headers?|rows?|"
                r"statement|screenshot|inventory|copies|fields|facts)\b|^\W*(paste|upload)\b|"
                r"\bi(?:['’]ll| will)\s+clear\s+(it|them|(the )?(site )?cache)\b|"
                r"\bi\s+(already\s+)?cleared\s+(it|the (site )?cache|cloudflare|the captcha|captcha)\b|\bi\s+(finished|did|completed)\b[^.?!]{0,40}\b(retest|test|"
                r"check|checklist)\b|" + _ME + _SOON + r"(do|run)\s+(it|this|that)\s+now\b[^.?!]{0,20}\b(report|reply)\b|"
                r"\bi\s+mint\b|\bowner-attended\b|"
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
# Every refusal is soft: the same question sent again unchanged goes through (work_tool keeps the record).

# A choice that only parks or declines: it does not decide whether the ask hands him a step.
_PARK = re.compile(r"^\W*(not now|not yet|no\b|later\b|park\b|hold\b|skip\b|stop\b|drop\b|deny\b|cancel\b|leave\b|pause\b|"
                   r"defer\b|wait\b|retry later\b|keep (it |this )?(parked|blocked|on hold|open)\b|close\b|dismiss\b|"
                   r"withdraw|something else|other\b|different\b)", re.I)

# ---- Not a question at all: every choice only acknowledges ----
_ACK_WORDS = frozenset("got it ok okay seen noted dismiss dismissed withdrawn ignore close keep leave open both review later "
                       "the task something is wrong not now an approval probe this".split())
_REAL_ACK = frozenset("got seen noted dismiss dismissed withdrawn".split())


def _ack(choice: str) -> set:
    """The words of a choice when every one of them only acknowledges, else an empty set."""
    words = set(re.findall(r"[a-z]+", choice.lower()))
    return words if words and words <= _ACK_WORDS else set()
_STATUS = ("Not sent: this is a status note, not a question. Nothing in it is for Rand to decide, so it does not go "
           "on his Needs you list. Put the status in a comment on your card and carry on. If an earlier question "
           "of yours is stale, withdraw it yourself (work_propose with withdraw); do not ask him to dismiss it.")

# ---- A hands-only chore: no question about tracking it (2026-12-07) ----
_CHORE = re.compile(r"\bphysical (install|work|step)\b[^?!]{0,80}\b(only you|i can['’]t)\b[^?!]{0,80}\bhow should\b|"
                    r"\bwhat should i do with your home task\b", re.I)
_CHORE_PICK = re.compile(r"\bi haven['’]t finished\b|\bi['’]m dropping it\b|\bkeep it on my list\b|"
                         r"^\W*(still to do|mark it done|already done|still pending)\b|"
                         r"\bleave (it )?open for me\b", re.I)
_CHORE_TEXT = re.compile(r"\b(physical|home task|chore|by hand|reminder)\b", re.I)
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
SOFT = " If this really is a question only Rand can answer, send it again unchanged and it goes through."
# Hard again for the kinds the rules already settle (Rand, 2026-12-12: "ok", to turning the proven
# repeat-ask categories back into hard refusals). The same question sent again unchanged is refused
# again. The ways through stay: "Tried:" with what failed (would_refuse), and anything that names a
# gated action. Op keeps the soft rule: an allow for a Login is Op's own question to ask.
HARD_KINDS = frozenset({"sign-in", "command", "code", "password", "control", "blocked browser"})
HARD = " The rules settle this one, so sending it again unchanged does not go through."


def is_hard(kind: str, profile: str = "") -> bool:
    return kind in HARD_KINDS and profile != "op"
# Anything that names a gated action (AGENTS.md "Hard gates": merge, deploy, send, purchase, payment, booking,
# delete, credential change, a write to a live system) always reaches him, whatever else it says. A wrong
# refusal of a real approval costs far more than a reflex ask that gets through (Grok review, 2026-12-07).
_GATED_ACTION = re.compile(
    r"\b(?:re-?)?(merg\w*|deploy\w*|send|sends|sending|purchas\w*|buy|buys|buying|bought|pay|pays|paid|paying|payments?|charg\w*|"
    r"refund\w*|book|books|booked|booking\w*|reserv\w*|delet\w*|wipe|wipes|wiped|wiping|eras\w*|reboot\w*|"
    r"authrestart|rotat\w*|revok\w*|publish\w*|migrat\w*|transfer\w*|wire|uninstall\w*|"
    r"apply|applied|applying|cutover|cut(ting|s)? over|switch(es|ed|ing)? over|go(es|ing)? live|turn\w*\b[^.?!]{0,10}\blive|"
    r"prepa(y|id|ying)|e-?mail(s|ed|ing)? (it|them|the|him|her|a|an|to)|text(s|ed|ing)? (it|them|him|her|the)|"
    r"drop(s|ped|ping)? (the |those |these )?(rows?|records?|table|data|users?|accounts?|files?|ex-\w+)|"
    r"authoriz\w*|authoris\w*|ship\w*|roll(s|ed|ing)? (it |them |this |that )?back|"
    r"push\w*\b[^.?!]{0,15}\blive|roll ?out|rollback|roll back|invoice\w*|refill|sent|merged|deployed|deleted|restarted|"
    r"rebooted|installed|released|published|migrated|transferred|rotated|revoked|wiped|erased|refunded|reserved)\b|"
    # a restart of a machine or service, not "restart the device-code flow after I can attend"
    r"\brestart\w*|"
    r"(?<!physical )\b(re)?install\w*|\bmint\w*|"
    # a credential change: a change verb next to a credential word ("enable 2FA", "a new API key", "rotate the token")
    r"\b(enabl|disabl|add|remov|chang|updat|reset|rotat|creat|issu|revok|delet|regenerat|new|switch|turn(ing|s|ed)? (on|off)|fix|set|correct|sort|"
    r"set(ting)? up|enrol\w*|choos|pick|use)\w*\b[^.?!]{0,25}"
    r"\b(2fa|mfa|totp|2-step|two[- ]step|two[- ]factor|authenticator|passkeys?|api[- ]keys?|keys?|tokens?|credentials?|"
    r"passwords?|secrets?)\b|\bproduction\b|\bprod\b|\bwrit\w*\b[^.?!]{0,20}\b(live|database|db|registry)\b|"                                  # "a physical install" is a chore
    r"\breleas\w*|"
    r"\bcredential change|\bpassword reset|\breset\w* (the |his |a |that )?password|\b(change|update)\w* (the |his )?2fa",
    re.I)
_MONEY = re.compile(r"[$€£]\s?\d")
_APPROVE = re.compile(r"\bapprov\w*", re.I)                     # a choice that approves something is an approval tap


# The note some askers put in front of a question; it is not part of what is asked.
_DISCLAIM = re.compile(r"(?:wants your approval\s*)?\(\s*this tap does not approve\s*\):?\s*|"
                       r"^\s*wants your approval \(this tap does not approve\):\s*", re.I)


# A credential change said either way round ("update the Login in 1Password", "password updated"): a credential
# word and a change word anywhere in the same question or choice (report-only review, 2026-12-08).
_CRED_NOUN = re.compile(r"\b(1password|2fa|mfa|totp|2-step|two[- ]step|two[- ]factor|authenticator|passkeys?|api[- ]keys?|"
                        r"keys?|tokens?|credentials?|passwords?|secrets?|logins?)\b", re.I)
_CRED_CHANGE = re.compile(r"\b(enabl|disabl|add|remov|chang|updat|reset|rotat|creat|issu|revok|delet|regenerat|new|switch|"
                          r"fix|set|correct|replac|edit|renew|expir|turn)\w*\b", re.I)


def _gated(part: str) -> bool:
    return bool(_GATED_ACTION.search(part) or _MONEY.search(part) or _APPROVE.search(part)
                or (_CRED_NOUN.search(part) and _CRED_CHANGE.search(part)))


def _names_a_gate(text: str, picks: list) -> bool:
    """True when a gated action, an amount of money or an approval is named anywhere in the question or
    in any choice. Nothing is scrubbed first: a second review showed every scrub (negations, past
    tense, parks, "background" sentences) could hide a real approval."""
    return _gated(text) or any(_gated(pick) for pick in picks)


def names_a_gate(text: str, choices: list) -> bool:
    """_names_a_gate on the question as would_refuse reads it (references and the "this tap does not
    approve" disclaimer taken out first), for callers that hold the full, unshortened question."""
    picks = [str(choice) for choice in choices or [] if str(choice).strip()]
    return _names_a_gate(_DISCLAIM.sub("", _REFS.sub("", text or "")), picks)


_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")


def asks_for_a_gate(text: str, choices: list) -> bool:
    """True when what Rand is asked to decide names a gated action, money or an approval: any choice
    (his tap on it is the approval), or a sentence of the question that ends in a question mark. With no
    such sentence the text is read whole, but only when every choice is bare ("Go", "Not now", "Yes,
    both") and so the text is all that says what a tap does. Unlike names_a_gate, the status report
    around the question is not read: "the code was sent, the app is installed" asks him for nothing
    gated. This picks the Needs-you store only (Rand, 2026-12-09, agent-owned questions); it relaxes
    no check."""
    picks = [str(choice) for choice in choices or [] if str(choice).strip()]
    body = _DISCLAIM.sub("", _REFS.sub("", text or ""))
    asked = [part for part in _SENTENCES.split(body) if part.rstrip().rstrip("\"'\u201d\u2019)\u00bb").endswith("?")]
    if not asked and all(len(pick.split()) <= 3 for pick in picks):
        asked = [body]
    return any(_gated(pick) for pick in picks) or any(_gated(part) for part in asked)


KINDS = tuple(kind for kind, _q, _p in _STEPS) + ("not a question", "chore", "nothing live", "not gated")
_SENT_BACK = "Not sent (Does it need Rand?, harness/hermes/does-it-need-rand.md). "


# A tail that only reports back is not a second action.
_REPORT_TAIL = re.compile(r"\s*(,|\band\b|\bthen\b|—|–|-)\s*(report|reply|tell (me|you|op)|let (me|you|op) know|post the result|"
                          r"bring (me|it)\b[^.?!]{0,40}|continue|retry|rerun|re-run|resume)\b[^.?!]{0,30}$", re.I)
_LEAD = re.compile(r"^\W*(yes|ok|okay|sure|no|not yet|done)\b\W*", re.I)  # "Yes, check read-only" is one action
_COMPOUND = re.compile(r"\b(and|then|also|plus)\b|[,;&+]", re.I)


def _one_action(choice: str) -> bool:
    """True when the choice does one thing (a reporting tail aside). A choice with two actions ("I'll sign in
    and do it", "check read-only, then prepay") is never read as only a step or a settled choice: its
    second action may be the real approval (sixth review)."""
    return not _COMPOUND.search(_LEAD.sub("", _REPORT_TAIL.sub("", choice)))


def _his_step(choice: str):
    """The kind of step this one choice has Rand do, or None."""
    if not _one_action(choice):
        return None
    for kind, _question, pick in _STEPS:
        if pick.search(choice):
            return kind
    return None


# A step kind needs an access or device word somewhere in the ask: "Please turn on the comments" or
# "You open with the joke" are not steps (fourth review, 2026-12-07).
_ACCESS = re.compile(r"\b(sign[- ]?in|log[- ]?in|login|logins|password|passkey|1password|captcha|h?captcha|recaptcha|cloudflare|"
                     r"verif\w*|code|otp|2fa|mfa|2sv|sms|text message|control|screen|stud|maxi|mac|chrome|safari|browser|tab|"
                     r"terminal|command|sudo|device|phone|iphone|ipad|unlock\w*|touch ?id|face ?id|cable|drive|hd\d+|usb|"
                     r"power(ed)? (on|off)|plug(ged)? in|unplug\w*|signed in|portal|vault|desktop|allow prompt|permission|keychain|mirroring)\b", re.I)


def _handed_over(text: str, picks: list[str], skip: frozenset):
    """The kind of step this ask hands him, or None. The question may say so outright. Otherwise the
    choices decide: the first one (the recommended one) has him do it, or every choice that is not a
    park or a decline does. One "I'll do it myself" among real alternatives is his to pick."""
    if not _ACCESS.search(" ".join([text] + picks)):
        return None
    for kind, question, _pick in _STEPS:
        if kind not in skip and question.search(text):
            return kind
    steps = [_his_step(pick) for pick in picks]
    live = [kind for pick, kind in zip(picks, steps) if kind or not _PARK.match(pick)]
    kind = steps[0] if steps and steps[0] else (live[0] if live and all(live) else None)
    return kind if kind and kind not in skip else None


def would_refuse(text: str, choices: list, where: str = "worker", profile: str = ""):
    """(kind, what to do instead) when this ask should not reach Rand, else None.

    ``choices`` are in the order he would see them, the recommended one first. ``where`` is "worker"
    for a headless Kanban worker or the board job, and "chat" for a live chat. In its own live chat Op
    may ask for the screen: that consent is Op's to ask, once (2026-12-07)."""
    text = _DISCLAIM.sub("", _REFS.sub("", text or ""))
    picks = [str(choice) for choice in choices or [] if str(choice).strip()]
    first = picks[0] if picks else ""
    if _names_a_gate(text, picks):
        return None

    # Not a question: every choice only acknowledges, or the text says nothing is needed and asks nothing.
    acks = [_ack(pick) for pick in picks]
    if len(picks) >= 2 and all(acks) and any(words & _REAL_ACK for words in acks):
        return "not a question", _STATUS

    # A chore only his hands can do, tracked by question.
    if _CHORE.search(text) or (sum(1 for pick in picks if _CHORE_PICK.search(pick)) >= 2 and _CHORE_TEXT.search(text)):
        return "chore", _CHORE_ROUTE

    # A step handed to him. "Tried:" lets a real dead end through.
    if not _TRIED.search(text):
        skip = frozenset({"control", "your step"}) if (where == "chat" and profile == "op") else frozenset()
        kind = _handed_over(text, picks, skip)
        if kind:
            return kind, _SENT_BACK + _ROUTES[kind] + _AGAIN

    # A choice the rules already settle. Only when the recommended choice names nothing gated.
    if first and not _GATED.search(first) and _one_action(first):
        if _DRY_PICK.search(first):
            return "nothing live", _DRY_ROUTE
    if _OPEN_PICK.search(first) and _one_action(first) and not _NOT_OURS.search(text + " " + first):
        return "not gated", _OPEN_ROUTE
    return None


# ---- Does it need Rand? (Rand, 2026-12-06; harness/hermes/does-it-need-rand.md) ----
# A headless ask that hands Rand a step a bot can do is sent back with the route. "Tried:" in the question,
# naming what failed on that route, lets it through: the check stops reflex asks, not real dead ends.
_LIVE_SCREEN = ("Screen route: a Kanban worker cannot hold the screen. Write the one exact step on your card and block "
           "with a reason that starts \"Op's governing Bot Chat, desktop control on Stud:\" (another bot's worker "
           "cards that step to op). Op's live chat asks Rand once for consent and does the step itself.")
_LIVE_STEPS = (
    ("control", re.compile(r"\b(turn|switch|enable|open|allow|grant)\w*\b[^.?!]{0,50}\bcontrol\b|\bcontrol\b[^.?!]{0,30}\b"
                           r"(is |still )?(offline|off|denied)\b|\bop\b\W{0,6}(bot )?screen\b|hermes desktop", re.I),
     "Do not ask Rand to switch Control on or to work on Op Screen. " + _LIVE_SCREEN),
    ("blocked browser", re.compile(r"\b(clear|complete|solve|finish|pass)\w*\b[^.?!]{0,40}\b(h?captcha|recaptcha|cloudflare|"
                                   r"turnstile|cf)\b|\b(h?captcha|recaptcha|cloudflare)\b[^.?!]{0,60}\b(myself|yourself|you)\b", re.I),
     "A site that blocks your browser is not Rand's to clear. Your own browser first; if it is blocked, his Chrome "
     "or Safari with his consent. " + _LIVE_SCREEN),
    ("code", re.compile(r"\b(enter|type|relay|paste|read|send)\w*\b[^.?!]{0,50}\b(code|otp|passcode)\b|\b(sms|text|email)\b"
                        r"[^.?!]{0,30}\b(code|otp)\b[^.?!]{0,60}\b(you|your phone|rand)\b", re.I),
     "A bot permitted to use the Login enters the code or opens the link itself. Ask the google bot for a mail "
     "code or the beeper bot for a text code, start a fresh sign-in so it is current, and enter it. Never write "
     "the code anywhere. Prefer a passkey or authenticator where the site offers one."),
    ("command", re.compile(r"\b(run|type|paste)\b[^.?!]{0,60}\b(terminal|sudo)\b|\bsudo [a-z]", re.I),
     "Do not ask Rand to type a command. Run it yourself; if your terminal refuses it, card the machine's own "
     "bot (Sis on Stud, Hermaxi on Maxi) with the exact command."),
    ("password", re.compile(r"\b(type|enter|update|fix|set|save)\w*\b[^.?!]{0,50}\bpassword\b[^.?!]{0,40}\b(you|yourself|myself|"
                            r"1password)\b", re.I),
     "Do not ask Rand to type or fix a password. Check the fill first; then one question on which Login to use; "
     "then one question on whether he wants a reset, which Op does itself. For a test, create a test account."),
)
def not_his_job(text: str, choices: list):
    """(kind, what to do instead) when this ask hands Rand a step the SOP gives to a bot, else None."""
    if _TRIED.search(text or ""):
        return None
    whole = " ".join([_REFS.sub("", text or "")] + [str(c) for c in choices or []])
    for kind, pattern, route in _LIVE_STEPS:
        if pattern.search(whole):
            return kind, ("Not sent (Does it need Rand?, harness/hermes/does-it-need-rand.md). " + route +
                          " If you have done that and it truly failed, ask again with \"Tried:\" in the question, "
                          "saying what you tried and the exact error, and why Rand can do it when a bot cannot.")
    return None


def report_line(where: str, profile: str, text: str, choices: list, live_kind) -> dict:
    """One report record for a new question, with no text in it: when, where from, which bot, a key to
    find the question again in the Needs you store, its shape, what ``would_refuse`` would have done,
    whether it names anything gated, and what the check that refuses today did (``live_kind``)."""
    import hashlib
    import json
    import time

    picks = [str(choice) for choice in choices or [] if str(choice).strip()]
    plain = " ".join(str(text or "").split())
    key = hashlib.sha256(json.dumps([plain, picks]).encode()).hexdigest()[:16]
    gated = _names_a_gate(_DISCLAIM.sub("", _REFS.sub("", plain)), picks)
    hit = would_refuse(plain, picks, where, profile)
    return {"t": round(time.time(), 3), "where": where, "profile": profile, "key": key, "chars": len(plain),
            "choices": len(picks), "gated": gated, "would_refuse": hit[0] if hit else None, "refused_now": live_kind}


# ---- Fewer asks, no waiting bots (Rand, 2026-12-19: "I don't want a limit and have bots waiting") ----
# No cap on his list. The system stops generating asks that are not his four calls (a message to another
# person, money out, a delete, big work with no backup) or a step only his hands can do. A repeat of the
# exact same ask is refused outright, and an ask with a recommended option that names none of those is
# settled by the owner bot on its own recommendation, with an audit line. None of this approves anything
# gated: a gated ask still goes to Needs you untouched.

_FOUR_CALLS = re.compile(
    r"\b(reply|replies|respond\w*|messag\w*|dm|notify|announce\w*|forward\w*|invit\w*|follow(?:ing)? up|e-?mail\w*|text(?:s|ed|ing)?|"
    r"whatsapp|imessage|sms|"
    r"no backup|without (?:a |any )?(?:backup|snapshot)|bulk|mass|every|all \d+|"
    r"trash|remove|purge|drop|destroy|discard|quarantine|cancel\w*|unsubscri\w*|"
    # money said in words, and the verbs that spend it (Greptile review, 2026-12-19: "renew it for 40 dollars")
    r"renew\w*|subscri\w*|dollars?|usd|eur|gbp|cents?|fees?|price[sd]?|pricing|cost\w*|spen[dt]\w*|budget\w*|fund\w*|"
    r"upgrad\w*|downgrad\w*|expir\w*|lapse\w*|billing|bill|invoice\w*|plan|tier|licen[sc]e\w*)\b|\d+\s?(?:k|usd|dollars?|bucks)\b",
    re.I)
_RECOMMEND = re.compile(r"\brecommend(?:ed|s|ation)?\b", re.I)


def _flat(text: str) -> str:
    """One string with case and spacing flattened. Punctuation stays: it can name the target
    ("/srv/a-b" and "/srv/a/b" are two paths)."""
    return " ".join(str(text or "").lower().split())


def norm_ask(text: str, choices=None) -> tuple:
    """The question and each choice, compared separately, with ids and the approval disclaimer taken out."""
    body = _flat(_DISCLAIM.sub("", _REFS.sub("", str(text or ""))))
    return (body, tuple(_flat(c) for c in _as_list(choices)))


def exact_repeat(text: str, choices: list, history: list, now: float | None = None,
                 window: float = REPEAT_WINDOW):
    """The earlier row when this ask is the same words and the same choices as one he already answered
    (or declined, or approved) in the lookback. Always a hard stop: no "send again unchanged" route."""
    want = norm_ask(text, choices)
    if not want[0]:
        return None
    for row in recent_answered(history, now=now, window=window):
        if norm_ask(row.get("text"), row.get("choices")) == want:
            return row
    return None


def is_four_calls(text: str, choices: list, context: str = "") -> bool:
    """True when the ask is, or may be, one of his four calls or a step only his hands can do. Wide on
    purpose: a wrong keep costs one ask on his list, a wrong auto-resolve costs a real decision.
    ``context`` is the full, unshortened title and block reason: the question and choices a card shows
    are cut, so a gated word past the cut still counts."""
    picks = [str(c) for c in _as_list(choices) if str(c).strip()]
    full = (str(text or "") + " " + str(context or "")).strip()
    whole = _DISCLAIM.sub("", _REFS.sub("", full)) + " " + " ".join(picks)
    return bool(names_a_gate(full, picks) or asks_for_a_gate(full, picks) or _FOUR_CALLS.search(whole)
                or any(_his_step(p) for p in picks) or _CHORE.search(whole))


def has_recommendation(text: str, choices: list, recommended=None) -> bool:
    """True when a recommended option is stated: passed in, or the ask says recommend/recommended."""
    return bool(str(recommended or "").strip()
                or _RECOMMEND.search(str(text or "")) or any(_RECOMMEND.search(str(c)) for c in _as_list(choices)))


def auto_choice(text: str, choices: list, recommended=None, context: str = ""):
    """The option the owner bot acts on by itself, or None when the ask must reach Rand.

    Needs two or more options, a stated recommendation that is one of them, and nothing in the ask that
    is one of his four calls, a gated action, or a step for his hands. A recommendation to park or wait
    is left to the ordinary path (nothing to act on)."""
    picks = [str(c).strip() for c in _as_list(choices) if str(c).strip()]
    rec = str(recommended or "").strip()
    if len(picks) < 2 or not rec or rec not in picks or _PARK.match(rec):
        return None
    if is_four_calls(text, picks, context):
        return None
    return rec


def stuck_notice(text: str) -> bool:
    """The watchdog's old Needs-you notice ('Card #N ... is stuck for over an hour. <bot> was handed it and
    nothing changed.'). It is a status note for the card's owner, never a question for Rand."""
    return bool(re.fullmatch(r'Card #\d+ "[^\n]*" is stuck for over an hour\. [\w-]+ was handed it and nothing changed\.?',
                             str(text or "").strip()))


def next_rung(owner: str) -> str | None:
    """Who a stuck card is passed to after ``owner``: its supervisor, or None once the Chief of Staff
    already holds it (nothing climbs to Rand)."""
    who = (owner or COS).strip() or COS
    if who == COS:
        return None
    return supervisor_of(who)


AUDIT_NAME = "auto-resolved.jsonl"


def audit_line(kind: str, subject: str, detail: str, path=None, now: float | None = None) -> bool:
    """One audit line per ask settled or redirected without Rand; the daily digest reads these.
    False when it could not be written (the caller then leaves the ask as it was)."""
    import json
    import os
    import time
    target = path or os.path.join(os.path.expanduser("~"), ".hermes", AUDIT_NAME)
    try:
        with open(target, "a") as f:
            f.write(json.dumps({"at": now if now is not None else time.time(), "kind": kind,
                                "subject": subject, "detail": str(detail)[:300]}) + "\n")
        return True
    except OSError:
        return False


def digest_lines(since: float, path=None) -> list:
    """Audit lines newer than ``since`` as plain sentences for the daily digest."""
    import json
    import os
    target = path or os.path.join(os.path.expanduser("~"), ".hermes", AUDIT_NAME)
    out = []
    try:
        with open(target) as f:
            for raw in f:
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                if float(row.get("at") or 0) >= since:
                    out.append(f"{row.get('kind')}: {row.get('subject')} - {row.get('detail')}")
    except OSError:
        pass
    return out
