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
