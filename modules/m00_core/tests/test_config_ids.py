"""Configuration security and execution identifiers."""

import uuid

import pytest

from cdip_core.config import ConfigError, CoreSettings, assert_owned_resource_name
from cdip_core.ids import context_from_headers, is_valid_id, new_id, uuid7

from conftest import STRONG_TOKEN


def test_secure_defaults():
    s = CoreSettings()
    assert s.bind_host == "127.0.0.1" and s.registration_enabled is False and s.environment == "dev"


def test_non_loopback_bind_requires_explicit_flag():
    with pytest.raises(ValueError, match="allow_non_loopback_bind"):
        CoreSettings(bind_host="0.0.0.0")
    assert CoreSettings(bind_host="0.0.0.0", allow_non_loopback_bind=True).bind_host == "0.0.0.0"


@pytest.mark.parametrize("token", ["changeme", "secret", "short-token", "a" * 40, "ab" * 20])
def test_weak_tokens_rejected(token):
    with pytest.raises(ValueError):
        CoreSettings(registration_token=token)


def test_token_never_rendered():
    s = CoreSettings(registration_token=STRONG_TOKEN)
    for rendering in (repr(s), str(s), s.model_dump_json(), str(s.safe_dump())):
        assert STRONG_TOKEN not in rendering
    assert s.safe_dump()["registration_enabled"] is True


def test_from_env_and_token_file(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text(STRONG_TOKEN + "\n")
    s = CoreSettings.from_env({"CDIP_CORE_PORT": "17001", "CDIP_CORE_REGISTRATION_TOKEN_FILE": str(token_file),
                               "CDIP_CORE_PROBE_ALLOWED_HOSTS": "cdip-m03, localhost", "UNRELATED": "x"})
    assert s.port == 17001 and s.registration_token.get_secret_value() == STRONG_TOKEN
    assert s.probe_allowed_hosts == ("cdip-m03", "localhost")


@pytest.mark.parametrize("env", [
    {"CDIP_CORE_TYPO": "1"},
    {"CDIP_CORE_PORT": "80"},
    {"CDIP_CORE_ENVIRONMENT": "staging"},
    {"CDIP_CORE_BIND_HOST": "example.com"},
    {"CDIP_CORE_PROBE_ALLOWED_HOSTS": "aris-core-hub"},
    {"CDIP_CORE_PROBE_TIMEOUT_S": "0"},
])
def test_invalid_env_rejected(env):
    with pytest.raises(ConfigError):
        CoreSettings.from_env(env)


@pytest.mark.parametrize("name", ["aris-m01", "cdr-core", "cop-api", "langfuse-web-1", "jenkins", "cdip_core", "cdip-", "CDIP-core"])
def test_foreign_or_invalid_resource_names_rejected(name):
    with pytest.raises(ConfigError):
        assert_owned_resource_name(name)


def test_owned_resource_names_accepted():
    for name in ("cdip-core", "cdip-net", "cdip-m03"):
        assert assert_owned_resource_name(name) == name


def test_uuid7_format_and_order():
    ids = [uuid7() for _ in range(200)]
    assert all(u.version == 7 and u.variant == uuid.RFC_4122 for u in ids)
    assert len(set(ids)) == 200
    ms = [u.int >> 80 for u in ids]
    assert ms == sorted(ms)
    assert is_valid_id(new_id())


def test_context_from_headers_sanitizes_input():
    ctx = context_from_headers({"x-correlation-id": "corr-ok-000001", "X-Parent-Execution-ID": "x",
                                "traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01"}, "M00")
    assert ctx.correlation_id == "corr-ok-000001" and ctx.parent_execution_id is None
    assert ctx.traceparent is not None and ctx.outgoing_headers()["X-Parent-Execution-ID"] == ctx.execution_id
    bad = context_from_headers({"X-Correlation-ID": "<script>", "traceparent": "garbage"}, "M00")
    assert is_valid_id(bad.correlation_id) and bad.correlation_id != "<script>" and bad.traceparent is None
