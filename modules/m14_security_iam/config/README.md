# Configuración de M14 — Seguridad e identidad

| Variable | Por defecto | Descripción |
|---|---|---|
| `CDIP_M14_ADMIN_USERNAME` | `admin` | Administrador inicial, creado solo si no existe ningún administrador activo |
| `CDIP_M14_ADMIN_INITIAL_PASSWORD_FILE` | — | Secreto de Docker con su contraseña inicial (`secrets/cdip_admin_initial_password`) |
| `CDIP_M14_SESSION_TTL_S` / `_SESSION_IDLE_S` | `43200` / `7200` | Duración máxima e inactividad de una sesión |
| `CDIP_M14_MAX_FAILED_LOGINS` / `_LOCKOUT_S` | `5` / `900` | Bloqueo temporal tras intentos fallidos |
| `CDIP_M14_MIN_PASSWORD_LENGTH` | `10` | Longitud mínima de contraseña (además: letras y números) |
| `CDIP_M14_SERVICE_IDENTITIES_DIR` | `/run/secrets` | Ficheros `cdip_service_token_<mNN>`: identidades de servicio de los módulos |
| `CDIP_M14_DB_*` | `cdip-pg`, `cdip_m14`, `cdip_m14_app` | Base de datos propia en `cdip-pg` |
