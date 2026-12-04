"""Module Discovery: valid modules register; each invalid candidate is quarantined in isolation."""

import json

from cdip_core.discovery import discover
from cdip_core.manifest import ModuleCatalog
from cdip_core.registry import ModuleRegistry

from conftest import CORE_DIR, manifest_dict


def _registry(contracts, catalog_path):
    return ModuleRegistry(ModuleCatalog.load(catalog_path), contracts)


def _contract(name: str, owner: str) -> str:
    return json.dumps({
        "$schema": "https://json-schema.org/draft/2020-12/schema", "$id": f"cdip://contracts/{name}/1.0.0",
        "x-cdip-contract": {"name": name, "version": "1.0.0", "owner": owner, "status": "draft"},
        "type": "object", "properties": {"document_id": {"type": "string"}}, "required": ["document_id"]})


def test_discovers_real_repository(contracts):
    reg = _registry(contracts, CORE_DIR / "config" / "module_catalog.yaml")
    report = discover(CORE_DIR.parent, reg)
    assert report.registered == ["M00", "M01", "M02", "M03"]  # CR-0002/CR-0004/CR-0006: M01, M02 and M03 authorized
    assert report.quarantined == []


def test_isolated_quarantine_of_invalid_candidates(contracts, catalog_all_implemented, modules_tree):
    modules_tree("M03", "document-repository", manifest_dict(
        contracts={"provides": [{"name": "documents.stored", "version": "1.0.0", "path": "contracts/stored.schema.json"}],
                   "consumes": []},
        capabilities=["documents.store"]),
        files={"contracts/stored.schema.json": _contract("documents.stored", "M03")})
    modules_tree("M04", "document-intelligence", "id: [unclosed")                         # broken YAML
    modules_tree("M05", "vector-engine", None)                                           # missing manifest
    modules_tree("M06", "semantic-search", manifest_dict("M06", "semantic-search"), dirname="m06_wrong_name")
    modules_tree("M07", "cognitive-rag", manifest_dict("M07", "cognitive-rag", unexpected=True))  # schema violation
    modules_tree("M08", "knowledge-graph", manifest_dict(
        "M08", "knowledge-graph",
        contracts={"provides": [{"name": "graph.x", "version": "1.0.0", "path": "contracts/../../m00_core/x.schema.json"}],
                   "consumes": []}))                                                     # path traversal
    modules_tree("M09", "agent-harness", manifest_dict(
        "M09", "agent-harness",
        contracts={"provides": [{"name": "harness.run", "version": "1.0.0", "path": "contracts/run.schema.json"}],
                   "consumes": []}),
        files={"contracts/run.schema.json": "{broken json"})                             # broken contract
    modules_tree("M10", "guardrails-engine", manifest_dict("M10", "guardrails-engine", capabilities=["documents.store"]))
    root = modules_tree("M11", "llm-gateway", "x: '" + "a" * 70000 + "'")                # oversize

    reg = _registry(contracts, catalog_all_implemented)
    report = discover(root, reg)

    assert report.registered == ["M00", "M03"]
    reasons = {q["path"]: q["reason"] for q in report.quarantined}
    assert set(reasons) == {"m04_document_intelligence", "m05_vector_engine", "m06_wrong_name", "m07_cognitive_rag",
                            "m08_knowledge_graph", "m09_agent_harness", "m10_guardrails_engine", "m11_llm_gateway"}
    assert "missing module.yaml" in reasons["m05_vector_engine"]
    assert "directory must be named" in reasons["m06_wrong_name"]
    assert "core.module-manifest" in reasons["m07_cognitive_rag"]
    assert "escapes module directory" in reasons["m08_knowledge_graph"]
    assert "JSONDecodeError" in reasons["m09_agent_harness"]
    assert "reserved namespace" in reasons["m10_guardrails_engine"]
    assert "too large" in reasons["m11_llm_gateway"]
    assert reg.contracts.get("documents.stored", "1.0.0").owner == "M03"


def test_missing_modules_dir_is_reported_not_raised(contracts, catalog_all_implemented, tmp_path):
    report = discover(tmp_path / "nope", _registry(contracts, catalog_all_implemented))
    assert report.registered == [] and "not found" in report.quarantined[0]["reason"]
