"""Module Registry admission rules and lifecycle."""

from pathlib import Path

import pytest

from cdip_core.lifecycle import TRANSITIONS, InvalidTransition, ModuleState, check_transition
from cdip_core.manifest import ModuleCatalog, ModuleManifest
from cdip_core.registry import ModuleRegistry, RegistrationError

from conftest import CORE_DIR, manifest_dict


def mf(**kw) -> ModuleManifest:
    return ModuleManifest.model_validate(manifest_dict(**kw))


def test_core_is_registered(registry: ModuleRegistry):
    core = registry.get("M00")
    assert core is not None and core.state is ModuleState.RUNNING
    assert core.manifest.runtime.service == "cdip-core"


def test_valid_module_registers(registry: ModuleRegistry):
    record = registry.register(mf(), "self-registration")
    assert record.state is ModuleState.REGISTERED and record.issues == []
    assert [r.manifest.id for r in registry.list()] == ["M00", "M03"]


def test_retired_module_cannot_register_with_real_catalog(contracts):
    # CR-0007: all 8 catalog modules are implemented; retired IDs (M06, M08-M13, M15, M16) are rejected
    real = ModuleRegistry(ModuleCatalog.load(CORE_DIR / "config" / "module_catalog.yaml"), contracts)
    with pytest.raises(RegistrationError, match="not in the module catalog"):
        real.register(mf(module_id="M06", slug="semantic-search"), "self-registration")


def test_real_catalog_lists_the_8_modules_with_authorized_implemented():
    catalog = ModuleCatalog.load(CORE_DIR / "config" / "module_catalog.yaml")
    assert [m.id for m in catalog.modules] == ["M00", "M01", "M02", "M03", "M04", "M05", "M07", "M14"]  # CR-0007
    assert [m.id for m in catalog.modules if m.status == "implemented"] == ["M00", "M01", "M02", "M03", "M04", "M05", "M07", "M14"]  # CR-0002, CR-0004, CR-0006, CR-0007


@pytest.mark.parametrize("overrides,match", [
    ({"id": "M42", "slug": "rogue"}, "not in the module catalog"),
    ({"slug": "other-slug"}, "does not match catalog slug"),
    ({"capabilities": ["guardrails.input"]}, "outside reserved namespace"),
    ({"capabilities": ["harness.execute"]}, "outside reserved namespace"),
    ({"data": {"owns_schemas": ["cdip_m05"], "owns_buckets": []}}, "must be prefixed with 'cdip_m03'"),
    ({"data": {"owns_schemas": [], "owns_buckets": ["cdip-m07-chunks"]}}, "must be prefixed with 'cdip-m03'"),
    ({"contracts": {"provides": [{"name": "documents.stored", "version": "1.0.0", "path": "contracts/x.schema.json"}],
                    "consumes": []}}, "is not registered"),
    ({"contracts": {"provides": [{"name": "core.health-report", "version": "1.0.0", "path": "contracts/x.schema.json"}],
                    "consumes": []}}, "owned by M00"),
])
def test_admission_rules_reject(registry: ModuleRegistry, overrides, match):
    with pytest.raises(RegistrationError, match=match):
        registry.register(mf(**overrides), "self-registration")


def test_foreign_service_name_rejected(registry: ModuleRegistry):
    data = manifest_dict()
    data["runtime"]["service"] = "cdip-aris"  # passes schema prefix, still a CDIP name -> allowed
    registry.register(ModuleManifest.model_validate(data), "self-registration")
    data["runtime"]["service"] = "aris-m01"
    with pytest.raises(RegistrationError, match="must start with 'cdip-'"):
        registry.register(ModuleManifest.model_validate(data), "self-registration")


def test_data_cannot_be_owned_by_two_modules(registry: ModuleRegistry):
    registry.register(mf(), "self-registration")
    # M04 owns cdip_m04 but also tries to claim M03's schema. The per-module prefix rule makes
    # cross-module ownership impossible; the explicit duplicate check is defence in depth.
    other = manifest_dict("M04", "document-intelligence", data={"owns_schemas": ["cdip_m04", "cdip_m03"], "owns_buckets": []})
    with pytest.raises(RegistrationError, match="'cdip_m03' must be prefixed with 'cdip_m04'"):
        registry.register(ModuleManifest.model_validate(other), "self-registration")


def test_unresolved_consumed_contract_blocks_running(registry: ModuleRegistry):
    record = registry.register(mf(contracts={"provides": [], "consumes": ["search.results@^1.0"]}), "self-registration")
    assert record.issues == ["unresolved contract search.results@^1.0"]
    registry.transition("M03", ModuleState.STARTING, "deploy")
    with pytest.raises(InvalidTransition, match="unresolved issues"):
        registry.transition("M03", ModuleState.RUNNING, "deploy")


def test_reregistration_keeps_history(registry: ModuleRegistry):
    registry.register(mf(), "self-registration")
    registry.transition("M03", ModuleState.STARTING, "deploy")
    record = registry.register(mf(version="0.2.0"), "self-registration")
    assert record.manifest.version == "0.2.0" and record.state is ModuleState.REGISTERED
    assert [h["to"] for h in record.history] == ["registered", "starting", "registered"]


def test_core_cannot_be_unregistered(registry: ModuleRegistry):
    with pytest.raises(RegistrationError):
        registry.unregister("M00")
    registry.register(mf(), "self-registration")
    registry.unregister("M03")
    assert registry.get("M03") is None
    with pytest.raises(KeyError):
        registry.unregister("M03")


# ---------------------------------------------------------------- lifecycle
def test_every_state_has_transitions_defined():
    assert set(TRANSITIONS) == set(ModuleState)


@pytest.mark.parametrize("current,target", [
    (ModuleState.REGISTERED, ModuleState.RUNNING),
    (ModuleState.STOPPED, ModuleState.RUNNING),
    (ModuleState.RUNNING, ModuleState.REGISTERED),
    (ModuleState.FAILED, ModuleState.RUNNING),
])
def test_invalid_transitions_raise(current, target):
    with pytest.raises(InvalidTransition):
        check_transition(current, target)


def test_full_lifecycle_path(registry: ModuleRegistry):
    registry.register(mf(), "self-registration")
    for target in (ModuleState.STARTING, ModuleState.RUNNING, ModuleState.DEGRADED, ModuleState.RUNNING,
                   ModuleState.STOPPING, ModuleState.STOPPED, ModuleState.STARTING, ModuleState.FAILED):
        registry.transition("M03", target, "test")
    assert registry.get("M03").state is ModuleState.FAILED


def test_health_driven_transitions(registry: ModuleRegistry):
    registry.register(mf(), "self-registration")
    registry.transition("M03", ModuleState.STARTING, "deploy")
    registry.observe_health("M03", "ok", {"status": "ok"})
    assert registry.get("M03").state is ModuleState.RUNNING
    registry.observe_health("M03", "down", {"status": "down"})
    assert registry.get("M03").state is ModuleState.DEGRADED
    registry.observe_health("M03", "ok", {"status": "ok"})
    assert registry.get("M03").state is ModuleState.RUNNING
    registry.observe_health("M99", "ok", {})  # unknown module: ignored, no exception
