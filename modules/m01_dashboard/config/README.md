# M01 Dashboard — configuration

| Source | Purpose |
|---|---|
| `indicators.yaml` | Indicator catalogue: provider module and authorised source of each indicator. |
| `CDIP_M01_*` environment variables | Runtime settings (see `backend/cdip_dashboard/config.py`). |
| `CDIP_M01_REGISTRATION_TOKEN_FILE` | Docker secret used only to self-register with M00. Never committed. |

Unknown `CDIP_M01_*` variables abort start-up. The refresh interval is always clamped to 1–10 s.
