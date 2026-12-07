"""The queue between a bot's ``conduit_user_computer`` calls and the user's
computers running Conduit (Control from Hermes).

Tools run in the gateway and Conduit for desktop talks to the dashboard, two
processes that share only this profile's home, so the queue is files under
``conduit-pc/`` there:

- ``computers.json``: the computers that offer control, by id: the name the
  user gave it, its platform and when it last asked for work. One that asked
  in the last ``ONLINE_S`` seconds is online.
- ``requests/<id>.json``: one action a chat asked for, waiting for its
  computer. ``.claimed`` once the computer took it.
- ``results/<id>.json``: the computer's answer, read once by the waiting tool.
- ``grants.json``: which chat each computer let in, and when it was last used.
  Stop forgets the grant and records when (``stopped``), so the computer's
  bar goes when Stop was pressed elsewhere.
- ``control/<computer>.json`` in the installation home: which profile/chat
  last acted with consent, and the one pending request, if any. This is a
  scheduling lock; consent and request contents stay in their own profile.
- ``screen-owners.json`` in the installation home, optional: the one profile
  that may control each computer, by the computer's name (``screen_owner``).

Nothing here holds what was typed or seen beyond the one round trip: the
request and result files are removed when the tool reads the answer (an
answer that comes after the tool gave up is removed as it's written), and the
log keeps the action, the chat and the time only.

The dashboard loads this file by path (it can't import the plugin), so it
imports nothing of the plugin's.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import tempfile
import time
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from typing import Any, Callable, Iterator

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]
try:
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

logger = logging.getLogger("hermes.plugins.conduit_push")

DIR = "conduit-pc"
ONLINE_S = 45.0
# A computer that offered control in the last 30 days keeps the tool listed:
# Hermes caches a tool's availability per process, so it can't follow a
# computer going on and offline. The tool says when it's offline.
KNOWN_S = 30 * 86400.0
# A claimed request whose computer never answered is dropped after this.
STALE_S = 300.0
# A chat counts as controlling a computer while it acted this recently: the
# computer's bar stays a minute after the last action.
CONTROLLING_S = 60.0
LOG_MAX_LINES = 500
MAX_NAME_CHARS = 64
MAX_TITLE_CHARS = 120
ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
PLATFORMS = ("windows", "mac", "linux")
GRANT_STATES = ("allowed", "denied")
# One screen holder (Rand, 2026-12-07): the only profile whose Bot Chat may
# control a computer, by the computer's name (matched without case). A computer
# with no owner is open to every bot the user picked, as before.
# ``screen-owners.json`` in the installation's ``conduit-pc/`` replaces this
# whole map: ``{"owners": {"stud": "op"}}``; ``{"owners": {}}`` turns it off.
SCREEN_OWNERS_FILE = "screen-owners.json"
DEFAULT_SCREEN_OWNERS: dict[str, str] = {"stud": "op"}


class PcControlError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class PcControlBusy(Exception):
    """Another action or chat has the computer reserved."""


class PcControlStopped(Exception):
    """The user stopped a reserved action before it reached the queue."""



def clean_id(value: Any, what: str = "id") -> str:
    if not isinstance(value, str) or not ID_RE.match(value):
        raise PcControlError(400, f"{what} must be 8 to 64 letters, digits, - or _")
    return value


def clean_name(value: Any) -> str:
    text = " ".join(str(value or "").split())[:MAX_NAME_CHARS]
    return text or "Computer"


class PcControlStore:
    def __init__(self, home: Path | str, clock: Callable[[], float] = time.time) -> None:
        home = Path(home)
        self.root = home / DIR
        installation_home = home.parent.parent if home.parent.name == "profiles" else home
        self.control_root = Path(installation_home) / DIR / "control"
        self.owners_path = Path(installation_home) / DIR / SCREEN_OWNERS_FILE
        self.scope = str(home.resolve())
        self.clock = clock

    # --- per-device arbitration (shared by the installation's profiles) -------

    @contextmanager
    def _control(self, computer: str) -> Iterator[dict[str, Any]]:
        path = self.control_root / f"{clean_id(computer, 'computer')}.json"
        with _file_lock(path):
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                state = {}
            before = json.dumps(state, sort_keys=True)
            yield state
            if json.dumps(state, sort_keys=True) != before:
                self._write_file(path, state)

    @contextmanager
    def reserve_action(self, computer: str, session: str, request_id: str) -> Iterator[bool]:
        """Reserve before notifying the phone or queueing. Yield whether a prior
        owner makes local consent insufficient; never confer consent here."""
        with self._control(computer) as state:
            now = self.clock()
            pending = state.get("pending") or {}
            owner = state.get("owner")
            different = owner is not None and owner != [self.scope, session]
            if (pending and now - pending["at"] < STALE_S) or (
                    different and state["used"] is not None and now - state["used"] <= CONTROLLING_S):
                raise PcControlBusy
            state["pending"] = {"id": request_id, "home": self.scope, "at": now}
        try:
            yield different
        finally:
            with self._control(computer) as state:
                if (state.get("pending") or {}).get("id") == request_id:
                    del state["pending"]

    def finish_action(self, request: dict[str, Any], result: dict[str, Any]) -> None:
        """A late result after Stop or replacement cannot restore ownership or consent."""
        computer, session = request["computer"], request["session"]
        with self._control(computer) as state:
            pending = state.get("pending") or {}
            if pending.get("id") != request["id"] or pending.get("stopped") or (
                    self.clock() - pending["at"] >= STALE_S or self.stopped_at(computer) > request["at"]):
                return
            grant, code = result.get("grant"), result.get("code")
            if grant in GRANT_STATES:
                self.record_grant(computer, session, grant, request["chat"])
            elif not request["needs_ok"] and (result.get("ok") is not False or code not in ("stopped", "denied")):
                self.touch_grant(computer, session)
            else:
                return
            if grant != "denied" and not self.needs_ok(computer, session):
                state["owner"] = [self.scope, session]
                state["used"] = self.clock()

    # --- the screen's one holder ------------------------------------------------

    def screen_owners(self) -> dict[str, str]:
        """Computer name (casefolded) to the one profile that may control it.
        The file replaces the default map whole; one that can't be read as
        ``{"owners": {name: profile}}`` leaves the default in place, so a
        broken file never opens a computer to every bot."""
        data = _load(self.owners_path)
        owners = data.get("owners") if isinstance(data, dict) else None
        if not isinstance(owners, dict):
            if self.owners_path.exists():
                logger.warning("conduit_push: %s isn't {\"owners\": {...}}; using the default", self.owners_path)
            owners = DEFAULT_SCREEN_OWNERS
        return {" ".join(name.split()).casefold(): profile.strip() for name, profile in owners.items()
                if isinstance(name, str) and name.strip() and isinstance(profile, str) and profile.strip()}

    def screen_owner(self, name: Any) -> str:
        """The only profile that may control the computer of that name; "" when any may."""
        return self.screen_owners().get(clean_name(name).casefold(), "")

    # --- computers ------------------------------------------------------------

    def note_computer(self, computer: str, name: Any, platform: Any) -> dict[str, Any]:
        """A computer asked for work: it's online, under the name it gave."""
        computer = clean_id(computer, "computer")
        platform = platform if platform in PLATFORMS else "windows"
        now = self.clock()
        with self._json("computers.json") as state:
            computers = state.setdefault("computers", {})
            entry = computers.get(computer) if isinstance(computers.get(computer), dict) else {}
            # A write each time would rewrite the file every long poll; the
            # online window is far longer than this.
            if entry.get("name") != clean_name(name) or entry.get("platform") != platform \
                    or now - float(entry.get("seen") or 0) > 10.0:
                computers[computer] = {"name": clean_name(name), "platform": platform, "seen": now}
            return dict(computers[computer])

    def computers(self) -> dict[str, dict[str, Any]]:
        state = self._read("computers.json")
        computers = state.get("computers") if isinstance(state.get("computers"), dict) else {}
        return {key: value for key, value in computers.items() if isinstance(value, dict)}

    def online(self) -> dict[str, dict[str, Any]]:
        now = self.clock()
        return {key: value for key, value in self.computers().items()
                if now - float(value.get("seen") or 0) <= ONLINE_S}

    def known(self) -> bool:
        now = self.clock()
        return any(now - float(value.get("seen") or 0) <= KNOWN_S for value in self.computers().values())

    def forget_computer(self, computer: str) -> None:
        """Control turned off on that computer: it no longer offers it."""
        computer = clean_id(computer, "computer")
        with self._json("computers.json") as state:
            (state.get("computers") or {}).pop(computer, None)
        self.stop(computer)

    # --- grants ---------------------------------------------------------------

    def grant(self, computer: str) -> dict[str, Any] | None:
        state = self._read("grants.json")
        entry = (state.get("computers") or {}).get(computer)
        return entry if isinstance(entry, dict) else None

    def needs_ok(self, computer: str, session: str) -> bool:
        entry = self.grant(computer)
        return not (entry and entry.get("session") == session and entry.get("state") == "allowed")

    def record_grant(self, computer: str, session: str, state: str, chat: str = "") -> None:
        if state not in GRANT_STATES:
            return
        with self._json("grants.json") as grants:
            computers = grants.setdefault("computers", {})
            current = computers.get(computer) if isinstance(computers.get(computer), dict) else None
            if state == "denied" and current and current.get("session") != session:
                # Turning a chat down leaves the chat that has it in place.
                return
            computers[computer] = {"session": session, "chat": chat[:MAX_TITLE_CHARS], "state": state,
                                   "at": self.clock(), "used": self.clock()}

    def hand_over(self, computer: str, session: str, chat: str, same_holder: Callable[[str], bool]) -> bool:
        """On a computer with one screen owner, the user's allow follows the owner from its Bot Chat to a
        workstream it started (and back), so they are asked once, not once per chat. Only an allow still in force
        moves; one the user stopped or denied doesn't, and neither does one a chat is using right now (that stays
        busy). True when ``session`` now holds the allow."""
        with self._control(computer) as state:
            entry = self.grant(computer)
            if not entry or entry.get("state") != "allowed":
                return False
            holder = str(entry.get("session") or "")
            if holder == session:
                return True
            now = self.clock()
            pending = state.get("pending") or {}
            if pending and now - pending["at"] < STALE_S:
                return False
            if now - float(entry.get("used") or 0) <= CONTROLLING_S or not same_holder(holder):
                return False
            with self._json("grants.json") as grants:
                grants.setdefault("computers", {})[computer] = {
                    "session": session, "chat": chat[:MAX_TITLE_CHARS], "state": "allowed",
                    "at": entry.get("at", now), "used": entry.get("used", now)}
            state["owner"] = [self.scope, session]
            return True

    def touch_grant(self, computer: str, session: str) -> None:
        with self._json("grants.json") as grants:
            entry = (grants.get("computers") or {}).get(computer)
            if isinstance(entry, dict) and entry.get("session") == session:
                entry["used"] = self.clock()

    def controlling(self) -> list[dict[str, Any]]:
        """The computers a chat is controlling now: allowed and acting in the
        last ``CONTROLLING_S`` seconds, with the computer's name and the chat."""
        now = self.clock()
        computers = self.computers()
        state = self._read("grants.json")
        found = []
        for computer, entry in (state.get("computers") or {}).items():
            if not isinstance(entry, dict) or entry.get("state") != "allowed" or computer not in computers:
                continue
            if now - float(entry.get("used") or 0) > CONTROLLING_S:
                continue
            found.append({"computer": computer, "name": clean_name(computers[computer].get("name")),
                          "session": str(entry.get("session") or ""), "chat": str(entry.get("chat") or ""),
                          "used": float(entry.get("used") or 0)})
        return found

    def stopped_at(self, computer: str) -> float:
        """When Stop was last pressed for that computer, anywhere; 0 if never."""
        stops = self._read("grants.json").get("stopped")
        value = stops.get(computer) if isinstance(stops, dict) else None
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0

    def stop(self, computer: str) -> int:
        """The user stopped control on that computer: the grant goes, and
        every action queued or under way is answered as stopped unless the
        computer already answered it. The number of actions answered stopped."""
        # Arbitration is an extra scheduling guard, not a dependency of
        # revocation. Malformed metadata must never keep Stop from revoking.
        with ExitStack() as lock:
            try:
                state = lock.enter_context(self._control(computer))
                pending = state.get("pending") or {}
                if pending.get("home") == self.scope:
                    pending["stopped"] = True
                owner = state.get("owner")
                if owner and owner[0] == self.scope:
                    state["used"] = None
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                logger.warning("conduit_push: could not clear computer control arbitration", exc_info=True)
            return self._stop(computer)

    def _stop(self, computer: str) -> int:
        with self._json("grants.json") as grants:
            (grants.get("computers") or {}).pop(computer, None)
            stops = grants.get("stopped") if isinstance(grants.get("stopped"), dict) else {}
            # Only computers still listed, so the file can't grow with ones long gone.
            known = self.computers()
            stops = {key: value for key, value in stops.items() if key in known}
            stops[computer] = self.clock()
            grants["stopped"] = stops
        stopped = 0
        folder = self._dir("requests")
        # Under the queue's lock, which claim() takes too: a poll takes a
        # request either before Stop (it runs, and its answer stands) or
        # after Stop answered it (never run).
        with _file_lock(self.root / "requests"):
            for request in self._requests(include_claimed=True):
                if request.get("computer") != computer:
                    continue
                # The stopped answer goes first: claim() checks for an answer again
                # after it takes a request, so a poll racing this one can't run it.
                # One the computer already answered keeps its answer: it ran.
                result = self._dir("results") / f"{request['id']}.json"
                if not result.exists():
                    self._write_file(result, {"ok": False, "code": "stopped"})
                    stopped += 1
                # Then a waiting one is taken off the queue, so the computer's next
                # poll doesn't even see it.
                waiting = folder / f"{request['id']}.json"
                try:
                    os.replace(waiting, waiting.with_suffix(".claimed"))
                except FileNotFoundError:
                    pass  # already claimed
                except OSError:
                    # Can't move it (Windows holds a file another reader has open):
                    # claim() skips a request that has a result, so it still won't run.
                    logger.debug("conduit_push: couldn't take %s off the queue", waiting, exc_info=True)
        return stopped

    # --- requests -------------------------------------------------------------

    @staticmethod
    def new_id() -> str:
        return secrets.token_urlsafe(12)

    def add_request(self, computer: str, session: str, chat: str, action: str, args: dict[str, Any],
                    request_id: str = "", ask: str = "", *, reserved: bool = False,
                    force_ask: bool = False) -> dict[str, Any]:
        """``ask``: the phone's copy of the ask (present_store.ask_pc), which the computer's dialog follows."""
        with self._control(computer) if reserved else nullcontext({}) as state:
            pending = state.get("pending") or {}
            if reserved and (pending.get("id") != request_id or pending.get("stopped") or
                             self.clock() - pending["at"] >= STALE_S):
                raise PcControlStopped
            return self._add_request(computer, session, chat, action, args, request_id, ask, force_ask,
                                     pending["at"] if reserved else self.clock())

    def _add_request(self, computer: str, session: str, chat: str, action: str, args: dict[str, Any],
                     request_id: str, ask: str, force_ask: bool, started_at: float) -> dict[str, Any]:
        folder = self._dir("requests")
        # Under the queue's lock, which stop() takes too (notifier#1167): the
        # grant is read and the request written either before Stop's scan (Stop
        # answers it stopped) or after Stop forgot the grant (it asks again).
        with _file_lock(self.root / "requests"):
            request = {"id": request_id or self.new_id(), "computer": computer, "session": session,
                       "chat": chat[:MAX_TITLE_CHARS], "action": action, "args": args, "at": started_at,
                       "needs_ok": force_ask or self.needs_ok(computer, session)}
            if ask and request["needs_ok"]:
                request["ask"] = ask
            current = self.grant(computer)
            if request["needs_ok"] and current and current.get("state") == "allowed" \
                    and current.get("session") != session:
                request["takes_over"] = str(current.get("chat") or "")
            self._write_file(folder / f"{request['id']}.json", request)
        return request

    def claim(self, computer: str) -> list[dict[str, Any]]:
        """The requests waiting for this computer, oldest first, marked taken
        so a second poll doesn't run them again."""
        computer = clean_id(computer, "computer")
        taken = []
        # Stop holds the same lock while it answers (stop()).
        with _file_lock(self.root / "requests"):
            for request in self._requests(include_claimed=False):
                if request.get("computer") != computer:
                    continue
                if (self._dir("results") / f"{request['id']}.json").exists():
                    continue  # answered already (stopped): never run it
                path = self._dir("requests") / f"{request['id']}.json"
                try:
                    os.replace(path, path.with_suffix(".claimed"))
                except OSError:
                    continue  # another poll took it, or the tool gave up on it
                if (self._dir("results") / f"{request['id']}.json").exists():
                    continue  # Stop answered it while it was being taken: never run it
                taken.append(request)
        return sorted(taken, key=lambda item: float(item.get("at") or 0))

    def has_waiting(self, computer: str) -> bool:
        return any(request.get("computer") == computer for request in self._requests(include_claimed=False))

    def answer(self, request_id: str, result: dict[str, Any], computer: str) -> bool:
        """The computer's answer to one of its requests. False for a request
        that isn't (or is no longer) waiting for that computer."""
        request_id = clean_id(request_id, "request id")
        folder = self._dir("requests")
        # Under the queue's lock, which stop() takes too: Stop's check for an
        # answer and its stopped write can't fall either side of this one, so
        # an action that ran keeps its answer (notifier#1146 review).
        with _file_lock(self.root / "requests"):
            request = None
            for suffix in (".claimed", ".json"):
                path = folder / f"{request_id}{suffix}"
                data = _load(path)
                if isinstance(data, dict):
                    request = data
                    break
            if request is None or request.get("computer") != computer:
                return False
            path = self._dir("results") / f"{request_id}.json"
            self._write_file(path, result)
        # The tool may have given up and dropped the request meanwhile: then
        # nothing would read or sweep this answer. Unless the tool already
        # read it: then the answer is gone with the request, and it was taken.
        if not any((folder / f"{request_id}{suffix}").exists() for suffix in (".claimed", ".json")):
            if not path.exists():
                return True
            try:
                path.unlink()
            except OSError:
                pass
            return False
        return True

    def take_result(self, request_id: str) -> dict[str, Any] | None:
        path = self._dir("results") / f"{request_id}.json"
        data = _load(path)
        if data is None:
            return None
        self.drop(request_id)
        return data if isinstance(data, dict) else {"ok": False, "code": "bad_answer"}

    def drop(self, request_id: str) -> None:
        for path in (self._dir("requests") / f"{request_id}.json", self._dir("requests") / f"{request_id}.claimed",
                     self._dir("results") / f"{request_id}.json"):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                logger.debug("conduit_push: couldn't remove %s", path, exc_info=True)

    # --- log ------------------------------------------------------------------

    def log(self, computer: str, session: str, action: str, outcome: str) -> None:
        """When, which chat and which action, never what was typed or seen."""
        path = self.root / "log.jsonl"
        line = json.dumps({"at": self.clock(), "computer": computer, "session": session, "action": action,
                           "outcome": outcome})
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with _file_lock(path):
                lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
                lines = (lines + [line])[-LOG_MAX_LINES:]
                self._write_text(path, "\n".join(lines) + "\n")
        except OSError:
            logger.debug("conduit_push: couldn't write the computer control log", exc_info=True)

    # --- files ----------------------------------------------------------------

    def _requests(self, include_claimed: bool) -> list[dict[str, Any]]:
        folder = self.root / "requests"
        if not folder.is_dir():
            return []
        now = self.clock()
        found = []
        for path in folder.iterdir():
            # Claimed ones are read too, so one whose tool went away (a gateway
            # restart) is swept with its result, screenshot and all.
            if path.suffix not in (".json", ".claimed"):
                continue
            data = _load(path)
            if not isinstance(data, dict) or not isinstance(data.get("id"), str):
                continue
            if now - float(data.get("at") or 0) >= STALE_S:
                self.drop(data["id"])
                continue
            if path.suffix == ".json" or include_claimed:
                found.append(data)
        return found

    def _dir(self, name: str) -> Path:
        folder = self.root / name
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _read(self, name: str) -> dict[str, Any]:
        data = _load(self.root / name)
        return data if isinstance(data, dict) else {}

    @contextmanager
    def _json(self, name: str) -> Iterator[dict[str, Any]]:
        path = self.root / name
        self.root.mkdir(parents=True, exist_ok=True)
        with _file_lock(path):
            state = self._read(name)
            before = json.dumps(state, sort_keys=True)
            yield state
            if json.dumps(state, sort_keys=True) != before:
                self._write_file(path, state)

    def _write_file(self, path: Path, data: Any) -> None:
        self._write_text(path, json.dumps(data, ensure_ascii=False))

    @staticmethod
    def _write_text(path: Path, text: str) -> None:
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".conduit-pc-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(text)
            os.replace(temporary, path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Serializes the gateway's and the dashboard's writers of one file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(f".{path.name}.lock"), "a+b") as handle:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        elif msvcrt is not None:
            handle.seek(0)
            for attempt in range(6):  # LK_LOCK gives up after about ten seconds
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    if attempt == 5:
                        raise
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            yield
