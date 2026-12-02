"""Contract Registry: loading, validation, immutability, versioning and Harness/Guardrails contracts."""

import copy
import json
from pathlib import Path

import pytest
import yaml

from cdip_core.contracts import ContractConflict, ContractError, ContractRegistry, parse_ref, parse_version, version_matches

from conftest import CORE_DIR

EXAMPLES = sorted((CORE_DIR / "contracts" / "examples").glob("*/*.json"))
SCHEMA_FILES = sorted(CORE_DIR.glob("contracts/*/v*/*.schema.json"))


def test_all_core_contracts_load_without_errors(contracts: ContractRegistry):
    assert len(contracts) == len(SCHEMA_FILES) == 23
    groups = {c.name.split(".")[0] for c in contracts.list()}
    assert groups == {"core", "harness", "guardrails"}


def test_every_contract_has_valid_and_invalid_examples(contracts: ContractRegistry):
    names = {c.name for c in contracts.list()}
    with_valid = {p.parent.name for p in EXAMPLES if p.name.startswith("valid")}
    with_invalid = {p.parent.name for p in EXAMPLES if p.name.startswith("invalid")}
    assert names == with_valid == with_invalid


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_contract_examples(contracts: ContractRegistry, example: Path):
    errors = contracts.validate(example.parent.name, "^1.0", json.loads(example.read_text()))
    if example.name.startswith("valid"):
        assert errors == []
    else:
        assert errors, f"{example} should be rejected by its contract"


def _schema() -> dict:
    return json.loads((CORE_DIR / "contracts/core/v1/health-report.schema.json").read_text())


def test_reregistering_identical_contract_is_idempotent(contracts: ContractRegistry):
    before = len(contracts)
    contracts.register(_schema(), owner="M00")
    assert len(contracts) == before


def test_published_contract_is_immutable(contracts: ContractRegistry):
    changed = _schema()
    changed["properties"]["status"]["enum"].append("unknown")
    with pytest.raises(ContractConflict):
        contracts.register(changed, owner="M00")


def test_contract_owner_must_match_registering_module():
    with pytest.raises(ContractError, match="declares owner"):
        ContractRegistry().register(_schema(), owner="M03")


@pytest.mark.parametrize("mutate,match", [
    (lambda s: s.update({"$id": "cdip://contracts/other/1.0.0"}), r"\$id"),
    (lambda s: s.update({"$schema": "http://json-schema.org/draft-07/schema#"}), "2020-12"),
    (lambda s: s.pop("x-cdip-contract"), "metadata"),
    (lambda s: s["x-cdip-contract"].update({"version": "1.0"}), "semantic version"),
    (lambda s: s["x-cdip-contract"].update({"name": "Bad Name"}), "contract name"),
    (lambda s: s.update({"type": "not-a-type"}), "invalid JSON Schema"),
])
def test_malformed_contracts_are_rejected(mutate, match):
    schema = copy.deepcopy(_schema())
    mutate(schema)
    with pytest.raises(ContractError, match=match):
        ContractRegistry().register(schema, owner="M00")


def test_new_version_coexists_and_resolution_picks_highest(contracts: ContractRegistry):
    v110 = _schema()
    v110["$id"] = "cdip://contracts/core.health-report/1.1.0"
    v110["x-cdip-contract"]["version"] = "1.1.0"
    v200 = copy.deepcopy(v110)
    v200["$id"] = "cdip://contracts/core.health-report/2.0.0"
    v200["x-cdip-contract"]["version"] = "2.0.0"
    contracts.register(v110, "M00")
    contracts.register(v200, "M00")
    assert contracts.resolve("core.health-report", "^1.0").version == "1.1.0"
    assert contracts.resolve("core.health-report", "1.0.0").version == "1.0.0"
    assert contracts.resolve("core.health-report", "~1.0").version == "1.0.0"
    assert contracts.resolve("core.health-report", "^2.0").version == "2.0.0"
    assert contracts.resolve("core.health-report", "^3.0") is None


def test_version_helpers():
    assert parse_version("1.2.3") == (1, 2, 3)
    assert version_matches((1, 4, 0), "^1.2") and not version_matches((2, 0, 0), "^1.2")
    assert version_matches((1, 2, 9), "~1.2") and not version_matches((1, 3, 0), "~1.2")
    assert version_matches((1, 2, 7), "1.2") and not version_matches((1, 2, 7), "1.2.6")
    assert parse_ref("core.execution-context@^1.0") == ("core.execution-context", "^1.0")
    for bad in ("1.2", "01.2.3", "v1.2.3"):
        with pytest.raises(ContractError):
            parse_version(bad)
    for bad in ("nover", "core.x@latest", "Core.X@1.0.0"):
        with pytest.raises(ContractError):
            parse_ref(bad)


def test_validation_of_unknown_contract_reports_error(contracts: ContractRegistry):
    assert contracts.validate("core.unknown", "^1.0", {}) == ["contract core.unknown@^1.0 not found"]


def test_broken_contract_file_does_not_block_others(tmp_path: Path):
    good = tmp_path / "good.schema.json"
    good.write_text(json.dumps(_schema()))
    (tmp_path / "broken.schema.json").write_text("{not json")
    loaded, errors = ContractRegistry().load_files(sorted(tmp_path.glob("*.json")), owner="M00")
    assert [c.name for c in loaded] == ["core.health-report"]
    assert len(errors) == 1 and "broken" in errors[0]["path"]


def test_core_manifest_declares_exactly_its_contract_files():
    manifest = yaml.safe_load((CORE_DIR / "module.yaml").read_text())
    declared = {p["path"] for p in manifest["contracts"]["provides"]}
    assert declared == {str(p.relative_to(CORE_DIR)) for p in SCHEMA_FILES}


# ---------------------------------------------------------------- security-relevant contract semantics
def test_retrieved_document_can_never_be_trusted(contracts: ContractRegistry):
    seg = {"segment_id": "seg-00000009", "role": "retrieved_document", "trust": "trusted", "content_ref": "chunk://x"}
    ctx = json.loads((CORE_DIR / "contracts/examples/core.execution-context/valid-1.json").read_text())
    errors = contracts.validate("harness.context-envelope", "^1.0", {"context": ctx, "agent_id": "agent-rag-0001", "segments": [seg]})
    assert errors


def test_policy_decision_without_matching_policy_must_deny(contracts: ContractRegistry):
    pd = json.loads((CORE_DIR / "contracts/examples/guardrails.policy-decision/valid-1.json").read_text())
    pd.update(matched_policy=None, decision="deny")
    assert contracts.validate("guardrails.policy-decision", "^1.0", pd) == []
    pd["decision"] = "require_approval"
    assert contracts.validate("guardrails.policy-decision", "^1.0", pd)


def test_guardrail_verdict_cannot_allow_critical_findings(contracts: ContractRegistry):
    vd = json.loads((CORE_DIR / "contracts/examples/guardrails.verdict/valid-1.json").read_text())
    vd["decision"] = "allow"
    assert contracts.validate("guardrails.verdict", "^1.0", vd)
    vd["findings"][0]["severity"] = "low"
    assert contracts.validate("guardrails.verdict", "^1.0", vd) == []
