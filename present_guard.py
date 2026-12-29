"""What ``conduit_present confirm`` refuses before a prompt reaches Needs you.

A confirm prompt is for the user to OK something the agent will do ("Send to Mei?"). On 2026-12-27 bots used it
to hand Rand a step on their own browser screen instead: "Complete NY.gov reCAPTCHA ... in Op's VM browser" with
an "I completed reCAPTCHA" button, no way to reach that screen from his phone, two hours after he had answered the
same human check. He asked to fix "these annoying asks". Two refusals, each with what to do instead:

- ``screen_step``: the prompt asks the user to do a step on a bot's screen (a CAPTCHA or human check, a sign-in
  code, a passkey, an approval on a page), or its button reports the user's own act ("I completed ...").
  A Needs you card cannot take him to that screen, and the bot should first use a way in that meets no check.
- ``already_asked``: the same prompt (same title) was answered, declined or taken back in the last day. An
  answer stands, and "Not now" stands too.

Measured on every kept prompt (2026-12-27): the six screen-step asks of the week are refused and every genuine
approval passes. A check for internal numbers was tried and dropped: card ids sit inside the file paths of
genuine storage deletes, and refusing a real approval costs more than an untidy one.
"""

from __future__ import annotations

import re
from typing import Any, Optional

REPEAT_WINDOW_S = 24 * 3600

# A button that reports what the user did, not an action the agent will take.
_SELF_REPORT = re.compile(r"^\s*(i\s*(have\s*|'ve\s*)?)?(completed|did|done|finished|cleared|passed|solved|entered|"
                          r"approved|accepted|verified|signed\s*in|logged\s*in)\b", re.IGNORECASE)
# A step only a person at the screen can do.
_CHECK = re.compile(r"\b(re)?captcha\b|\bhcaptcha\b|human[- ]check|bot[- ]check|\b2fa\b|two[- ]factor|"
                    r"\bmfa\b|one[- ]time code|verification code|sign[- ]in code|security code|passkey|"
                    r"security key|cloudflare (check|challenge)|press (and hold|& hold)", re.IGNORECASE)
_DO = re.compile(r"\b(complete|clear|solve|pass|enter|type|tap|click|approve|finish|do)\b", re.IGNORECASE)
_SCREEN = re.compile(r"\bbrowser\b|\bscreen\b|\btab\b|\bwindow\b|\bVM\b|\bpage\b", re.IGNORECASE)
_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset("a an the to for of on in at and or your my this that with please now".split())

SCREEN_STEP_NOTE = (
    "Not sent: a Needs you card can't take Rand to your screen, and an 'I completed' button makes him report "
    "back. First use a way in that meets no check: a browser session that is already signed in, Sign in with "
    "Google where the account has it, or browser_vault enter_code with code_from=text or email for a texted or "
    "emailed code. If only Rand can do the step, ask once with work_propose: one plain line naming the site and "
    "why only he can do it, starting 'Tried:' with what you tried. Then notice when the step is done and carry "
    "on; never ask him to report it.")
ALREADY_ASKED_NOTE = ("Not sent: this was already {status} in the last day. That answer stands; act on it, or "
                      "report what blocks you without asking again.")


def _key(title: Any) -> str:
    return " ".join(w for w in _WORD.findall(str(title or "").lower()) if w not in _STOP)


def refusal(title: Any, preview: Any, action_label: Any, recent: list[dict[str, Any]],
            now: float) -> Optional[tuple[str, str]]:
    """(error code, note) when the prompt must not be shown, else None. ``recent`` is the profile's kept prompts."""
    title_s, preview_s, label_s = str(title or ""), str(preview or ""), str(action_label or "")
    text = f"{title_s}\n{preview_s}"
    if _SELF_REPORT.match(label_s) or (_CHECK.search(text) and _DO.search(text) and _SCREEN.search(text)):
        return "screen_step", SCREEN_STEP_NOTE
    key = _key(title_s)
    for prompt in recent:
        if (prompt.get("status") in ("confirmed", "declined", "edit", "cancelled")
                and _key(prompt.get("title")) == key and key
                and now - float(prompt.get("created_at") or 0) <= REPEAT_WINDOW_S):
            status = {"confirmed": "confirmed", "declined": "declined ('Not now')", "edit": "answered",
                      "cancelled": "taken back"}[prompt["status"]]
            return "already_asked", ALREADY_ASKED_NOTE.format(status=status)
    return None
