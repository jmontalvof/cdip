# M00 Core — configuration

| File / source | Purpose |
|---|---|
| `module_catalog.yaml` | Catalog of M00–M16, status (`implemented`/`planned`) and reserved capability namespaces. |
| `CDIP_CORE_*` environment variables | Runtime settings (see `backend/cdip_core/config.py` and `/.env.example`). |
| `CDIP_CORE_REGISTRATION_TOKEN_FILE` | Path to a secret file (Docker secret). Without it, all write endpoints are disabled. |

Unknown `CDIP_CORE_*` variables are rejected at start-up (fail fast, no silent typos).
