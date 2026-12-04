"""Integration status of the safety providers (CR-0007: guardrails and model access in M07, identity in M14).

M00 does not implement guardrail logic. It only:
  * publishes the v1 integration contracts (harness.*, guardrails.*; kept unchanged as published history);
  * guarantees, via the catalog's reserved namespaces, that capabilities are provided only by their owner;
  * reports the effective platform safety mode. Without a RUNNING guardrails provider the mode is
    ``fail_closed``: every consumer MUST deny agent execution, tool calls and LLM output release.
This decision is deterministic and independent of any LLM.
"""

from __future__ import annotations

from typing import Any

from .contracts import ContractRegistry
from .lifecycle import ModuleState
from .registry import ModuleRegistry

PROVIDERS = {"guardrails": "M07", "llm": "M07", "iam": "M14"}  # CR-0007
REQUIRED_FOR_AGENTS = ("guardrails", "iam")


def safety_status(registry: ModuleRegistry, contracts: ContractRegistry) -> dict[str, Any]:
    providers: dict[str, Any] = {}
    for namespace, module_id in PROVIDERS.items():
        record = registry.get(module_id)
        running = record is not None and record.state is ModuleState.RUNNING
        providers[namespace] = {"module_id": module_id, "registered": record is not None,
                                "state": record.state.value if record else "not_deployed", "available": running}
    agents_allowed = all(providers[n]["available"] for n in REQUIRED_FOR_AGENTS)
    return {
        "mode": "enforced" if agents_allowed else "fail_closed",
        "agent_execution_allowed": agents_allowed,
        "default_policy_decision": "deny",
        "retrieved_content_trust": "untrusted",
        "critical_controls": "deterministic",
        "providers": providers,
        "contracts": sorted(c.key for c in contracts.list() if c.name.split(".")[0] in ("harness", "guardrails")),
    }
