# M00 Core — frontend components

M00 has **no user interface** of its own. Platform dashboards belong to **M01 — Dashboard**.

What M00 provides to frontends is a typed, read-only view of its public API:

- `src/coreApi.ts` — TypeScript types mirroring the Core HTTP API (`/api/v1/*`, `/health/*`)
  plus a minimal `fetch` client with correlation-ID propagation.

Rules:

- Other modules' frontends must **not import this file** (cross-module imports are forbidden, rule ARCH003).
  They consume the HTTP API and the JSON Schema contracts published at `/api/v1/contracts`.
- No build tooling is installed in phase 0 (Node.js is not present on the host); the file has
  not been compiled. Type checking will be added together with M01.
