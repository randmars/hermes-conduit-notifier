"""Whether a card's new question makes Rand repeat himself (Rand, 2026-12-06: "I don't care about how
many questions I just don't want to be repeating myself"). A question is a repeat when it offers him an
answer he already gave on that card, or asks again what he already answered there in other words. A new
question on the same card is not a repeat, however many the card has asked."""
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


# ---- Does it need Rand? (Rand, 2026-12-06; harness/hermes/does-it-need-rand.md) ----
# A headless ask that hands Rand a step a bot can do is sent back with the route. "Tried:" in the question,
# naming what failed on that route, lets it through: the check stops reflex asks, not real dead ends.
_SCREEN = ("Screen route: a Kanban worker cannot hold the screen. Write the one exact step on your card and block "
           "with a reason that starts \"Op's governing Bot Chat, desktop control on Stud:\" (another bot's worker "
           "cards that step to op). Op's live chat asks Rand once for consent and does the step itself.")
_NOT_HIS = (
    ("control", re.compile(r"\b(turn|switch|enable|open|allow|grant)\w*\b[^.?!]{0,50}\bcontrol\b|\bcontrol\b[^.?!]{0,30}\b"
                           r"(is |still )?(offline|off|denied)\b|\bop\b\W{0,6}(bot )?screen\b|hermes desktop", re.I),
     "Do not ask Rand to switch Control on or to work on Op Screen. " + _SCREEN),
    ("blocked browser", re.compile(r"\b(clear|complete|solve|finish|pass)\w*\b[^.?!]{0,40}\b(h?captcha|recaptcha|cloudflare|"
                                   r"turnstile|cf)\b|\b(h?captcha|recaptcha|cloudflare)\b[^.?!]{0,60}\b(myself|yourself|you)\b", re.I),
     "A site that blocks your browser is not Rand's to clear. Your own browser first; if it is blocked, his Chrome "
     "or Safari with his consent. " + _SCREEN),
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
_TRIED = re.compile(r"\btried:", re.I)


def not_his_job(text: str, choices: list):
    """(kind, what to do instead) when this ask hands Rand a step the SOP gives to a bot, else None."""
    if _TRIED.search(text or ""):
        return None
    whole = " ".join([_REFS.sub("", text or "")] + [str(c) for c in choices or []])
    for kind, pattern, route in _NOT_HIS:
        if pattern.search(whole):
            return kind, ("Not sent (Does it need Rand?, harness/hermes/does-it-need-rand.md). " + route +
                          " If you have done that and it truly failed, ask again with \"Tried:\" in the question, "
                          "saying what you tried and the exact error, and why Rand can do it when a bot cannot.")
    return None
