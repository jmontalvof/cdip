"""Document lifecycle: explicit transition table (anything not listed is rejected with 409 and audited).

    stored ──archive──► archived ──restore──► stored
    stored | archived | quarantined ──delete──► deleted ──restore──► stored
    deleted ──purge (system, after retention)──► purged
    stored | archived ──quarantine (system, integrity failure)──► quarantined ──release──► stored
legal_hold blocks delete and purge.
"""

from __future__ import annotations

STATES = ("stored", "archived", "deleted", "purged", "quarantined")
USER_ACTIONS = ("archive", "restore", "delete", "release")
SYSTEM_ACTIONS = ("purge", "quarantine")

TRANSITIONS: dict[tuple[str, str], str] = {
    ("archive", "stored"): "archived",
    ("restore", "archived"): "stored",
    ("restore", "deleted"): "stored",
    ("delete", "stored"): "deleted",
    ("delete", "archived"): "deleted",
    ("delete", "quarantined"): "deleted",
    ("purge", "deleted"): "purged",
    ("quarantine", "stored"): "quarantined",
    ("quarantine", "archived"): "quarantined",
    ("release", "quarantined"): "stored",
}
BLOCKED_BY_LEGAL_HOLD = ("delete", "purge")
EVENT_FOR_ACTION = {"archive": "document.archived", "restore": "document.restored", "delete": "document.deleted",
                    "purge": "document.purged", "quarantine": "document.quarantined", "release": "document.released"}


class InvalidTransition(Exception):
    def __init__(self, action: str, state: str):
        super().__init__(f"action {action!r} not allowed in state {state!r}")
        self.action, self.state = action, state


class LegalHold(Exception):
    pass


def next_state(action: str, state: str, legal_hold: bool) -> str:
    target = TRANSITIONS.get((action, state))
    if target is None:
        raise InvalidTransition(action, state)
    if legal_hold and action in BLOCKED_BY_LEGAL_HOLD:
        raise LegalHold(action)
    return target


def accepts_new_version(state: str) -> bool:
    return state == "stored"
