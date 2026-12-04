"""Security policy of M03 that is deliberately NOT configurable.

CR-0006 blocked every write until M14 existed. CR-0007 (M14 operational): a write is accepted ONLY from a user
authenticated by M14 (session token introspected by M14). There is no anonymous or configuration-based way to
write: without an identity provider (no iam_url) or with M14 unreachable, every write is rejected (fail-closed).

``INGESTION_ALLOWED`` keeps its original meaning: anonymous/unauthenticated ingestion is never allowed.
Test-only builds (tests_isolated/) may pass ``ingestion_allowed=True`` together with a test subject header; the
operational entry point never does.
"""

INGESTION_ALLOWED = False

# Owners are always identities issued by M14 ("user:<uuid>"). Kept for the isolated test harness and for
# backwards compatibility of the CR-0006 deployment (no identity provider).
DEFAULT_SUBJECT = "operator:local"
