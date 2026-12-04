"""Security policy of M03 that is deliberately NOT configurable.

Document writes (upload, new version, metadata changes, lifecycle actions) stay blocked until M14 (identity and
access management) exists. This is a code constant, not an environment variable: enabling writes in the
operational deployment requires a reviewed code change under an approved Change Request (fail-closed).
Write paths are exercised only in the isolated test environment (tests_isolated/), which builds the application
explicitly with ``create_app(..., ingestion_allowed=True)`` and is never part of the operational deployment.
"""

INGESTION_ALLOWED = False

# Until M14 there is no end-user identity: every request in the operational deployment acts as this technical
# subject. Ownership (and duplicate detection) is always scoped to the subject, never global.
DEFAULT_SUBJECT = "operator:local"
