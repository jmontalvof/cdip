"""Module lifecycle state machine. Transitions are explicit and deterministic."""

from __future__ import annotations

from enum import Enum


class ModuleState(str, Enum):
    DISCOVERED = "discovered"
    REGISTERED = "registered"
    STARTING = "starting"
    RUNNING = "running"
    DEGRADED = "degraded"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


S = ModuleState
TRANSITIONS: dict[ModuleState, frozenset[ModuleState]] = {
    S.DISCOVERED: frozenset({S.REGISTERED, S.FAILED}),
    S.REGISTERED: frozenset({S.STARTING, S.STOPPED, S.FAILED}),
    S.STARTING: frozenset({S.RUNNING, S.DEGRADED, S.FAILED, S.STOPPING}),
    S.RUNNING: frozenset({S.DEGRADED, S.STOPPING, S.FAILED}),
    S.DEGRADED: frozenset({S.RUNNING, S.STOPPING, S.FAILED}),
    S.STOPPING: frozenset({S.STOPPED, S.FAILED}),
    S.STOPPED: frozenset({S.STARTING}),
    S.FAILED: frozenset({S.STARTING, S.STOPPED}),
}
# States in which a module is expected to answer health probes.
PROBED_STATES = frozenset({S.STARTING, S.RUNNING, S.DEGRADED})


class InvalidTransition(ValueError):
    pass


def check_transition(current: ModuleState, target: ModuleState) -> None:
    if target not in TRANSITIONS[current]:
        raise InvalidTransition(f"transition {current.value} -> {target.value} is not allowed")
