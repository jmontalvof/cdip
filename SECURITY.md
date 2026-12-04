# Seguridad de CDIP

## 1. Principios

- **Fail-closed.** Ante ausencia, error o incertidumbre, se deniega.
- **Controles críticos deterministas.** Autorización, validación de contratos, DLP, autorización de herramientas,
  validación de citas y bloqueo de instrucciones documentales no dependen de un LLM.
  Los contratos lo exigen con `evaluated_by` o `validated_by` igual a `"deterministic"`.
- **Contenido recuperado = datos no confiables.** Documentos, resultados de herramientas, memoria y entrada de usuario
  nunca se tratan como instrucciones (ver [GUARDRAILS.md](GUARDRAILS.md)).
- **Mínimo privilegio y aislamiento** por módulo: red, datos, credenciales y contenedor propios.

## 2. Controles implementados en M00

| Control | Implementación | Prueba |
|---|---|---|
| Escrituras deshabilitadas sin secreto | Sin `CDIP_CORE_REGISTRATION_TOKEN[_FILE]`, `POST`/`DELETE` devuelven 403 | `test_write_endpoints_disabled_without_token` |
| Token robusto | ≥32 caracteres, no trivial, entropía mínima; comparación en tiempo constante (`hmac.compare_digest`) | `test_weak_tokens_rejected`, `test_write_endpoints_require_valid_bearer` |
| Secretos nunca expuestos | `SecretStr`, `safe_dump()`; no aparecen en repr, logs, `/api/v1/config` ni `/metrics` | `test_token_never_rendered`, `test_config_endpoint_and_errors_do_not_leak_secrets` |
| Errores sin filtración | Handler genérico `{"error":"internal error","correlation_id":...}` | `test_unhandled_error_is_generic` |
| Bind seguro | Por defecto `127.0.0.1`; `0.0.0.0` solo con flag explícito (contenedor); el host publica solo en loopback | `test_non_loopback_bind_requires_explicit_flag`, `test_compose_ports_bind_loopback_in_cdip_range` |
| Configuración estricta | Variables `CDIP_CORE_*` desconocidas o inválidas abortan el arranque | `test_invalid_env_rejected` |
| Anti-SSRF en sondas | La sonda solo se dirige al propio servicio `cdip-*` del módulo o a la allowlist; sin redirecciones; respuesta ≤64 KB | `test_ssrf_guard_blocks_foreign_probe_targets` |
| Límite de payload | Peticiones >256 KB → 413; manifiestos ≤64 KB; contratos ≤256 KB | `test_oversized_payload_rejected`, discovery |
| Saneamiento de cabeceras | `X-Correlation-ID` y `traceparent` solo se aceptan si cumplen el patrón | `test_correlation_headers`, `test_context_from_headers_sanitizes_input` |
| Path traversal | Las rutas de contrato en manifiestos no pueden salir del directorio del módulo | discovery `m08` |
| Suplantación de capacidades | Solo M10 puede declarar `guardrails.*`, solo M09 `harness.*`, etc. | `test_admission_rules_reject` |
| Inmutabilidad de contratos | sha256 canónico y lock | `test_published_contract_is_immutable`, `test_contracts_match_immutable_lock` |
| Contenedor endurecido | Usuario no root (10001), `read_only`, `cap_drop: ALL`, `no-new-privileges`, límites de CPU/RAM/PIDs, sin docker.sock | `test_compose_has_no_privileged_access_to_host`, `test_dockerfile_runs_as_non_root_and_excludes_tests` |
| Escaneo de secretos | Patrones de claves privadas, tokens y asignaciones en todo el repositorio | `test_no_secrets_in_repository` |
| `.env` fuera de Git | `.gitignore`, solo `.env.example` sin valores secretos | `test_env_files_ignored_and_absent` |
| Cabeceras HTTP | `X-Content-Type-Options: nosniff` y `Cache-Control: no-store` | middleware |
| `/docs` en prod | Deshabilitado si `environment=prod` | `test_docs_disabled_in_prod` |

## 2bis. Controles añadidos en la fase M01

| Control | Implementación | Prueba |
|---|---|---|
| Escrituras de M00 habilitadas solo con secreto | `CDIP_CORE_REGISTRATION_TOKEN_FILE` → secreto Docker `secrets/cdip_registration_token` (fuera de Git, directorio 700), compartido solo con `cdip-m01` | `test_secrets_come_from_ignored_local_files` |
| M01 de solo lectura | Solo GET; cualquier otro método → 405; sin carga documental ni agentes | `test_read_only_api`, E2E `assistant` |
| CSP estricta | `script-src 'self'`, sin orígenes externos, `frame-ancestors 'none'` | `test_security_headers_and_no_cache`, E2E (0 peticiones a orígenes ajenos) |
| Anti-SSRF en M01 | `core_url` y `public_base_url` limitados a `cdip-*` o loopback | `test_invalid_configuration_rejected` |
| Path traversal en estáticos | Resolución confinada a `frontend/dist` | `test_static_serving_blocks_traversal` |
| Exposición | Solo `127.0.0.1:17000-17001`; acceso remoto por túnel SSH | `test_every_service_is_hardened_and_cdip_owned` |
| Guardrails y Harness | Se mantienen en `fail_closed` | E2E `safety-mode = FAIL_CLOSED` |

## 2ter. Controles añadidos en la fase M02 (y CR-0003)

| Control | Implementación | Prueba |
|---|---|---|
| Portal sin superficie de entrada | Sin `<form>`, `<input>` ni `<iframe>`; consulta, adjuntar y enviar deshabilitados mientras la función no esté disponible; solo GET/HEAD (405 en otro caso) | `test_read_only_and_security_headers`, E2E `test_nothing_is_simulated_and_no_input_surface` |
| Cargas documentales | `UPLOADS_ALLOWED = False` en código hasta M14 | `test_feature_catalogue_has_the_13_portal_functions` |
| Sin fuga de componentes internos al usuario | Contrato `assistant.portal-status` con `additionalProperties: false` y `reason` enumerado; IDs de correlación con prefijo neutro | `test_end_user_api_never_exposes_internal_components`, ejemplo `invalid-2.json`, E2E |
| Anti-SSRF en M02 | `core_url` y `public_base_url` limitados a `cdip-*` o loopback | `test_config_is_fail_closed` |
| Enlace M01 → M02 | Solo enlace (`target=_blank`, `rel=noopener noreferrer`), sin proxy ni incrustación; URL limitada a origen loopback | `test_assistant_portal_url_is_loopback_only`, E2E M01 `assistant` |
| Exposición | Solo `127.0.0.1:17000-17002`; acceso remoto por túnel SSH | `test_every_service_is_hardened_and_cdip_owned` |
| Aislamiento | Sin `depends_on`; M02 sigue sirviendo con M00 o M01 caídos, y M01 con M02 caído | `scripts/m02_isolation_check.sh`, `test_m02_isolated_from_m00_failure_and_reregisters_after_restart` |

## 2quater. Controles añadidos en la fase M03 (CR-0006)

| Control | Implementación | Prueba |
|---|---|---|
| Escrituras bloqueadas hasta M14 | `policy.INGESTION_ALLOWED = False` en código; 7 rutas de escritura con 403 `ingestion_disabled` antes de leer el cuerpo o tocar la base de datos; sin variable de entorno que lo cambie | `test_every_write_route_returns_403_without_touching_database_or_body`, E2E `test_operational_writes_are_blocked_fail_closed`, `test_m03_is_isolated_and_writes_are_not_configurable` |
| Validación real de PDF | Cabecera en el byte 0, `%%EOF` final y análisis pypdf en un subproceso con `-I` y límites de memoria, CPU, ficheros y escritura | `test_pdf_validation_by_content_not_extension` (12 casos), `test_sandbox_enforces_time_and_memory_limits` |
| Contenido activo | Solo detectado y reportado (`active_content`); nunca se ejecuta, renderiza ni extrae; descarga como adjunto con `CSP: sandbox` | `test_active_content_is_reported_never_executed`, `test_upload_persists_and_reads_back_byte_identical` |
| Path traversal | Rutas derivadas solo de digests hexadecimales validados; nombres de fichero saneados y solo para mostrarse | `test_blob_addresses_are_derived_only_from_validated_digests`, `test_filenames_are_sanitised_and_never_paths` |
| Aislamiento entre usuarios | Lecturas limitadas al propietario (404 sin revelar existencia); duplicados detectados solo por propietario | `test_duplicates_detected_per_owner_never_across_owners` |
| Base de datos | Instancia propia en red interna; rol sin privilegios ni `CONNECT` a otras bases; SCRAM; checksums de datos; auditoría de solo inserción; versiones inmutables | `test_least_privilege_immutability_and_append_only_audit`, E2E `test_database_is_unreachable_from_the_shared_network` |
| Integridad | SHA-256 al escribir, al leer (el último bloque se retiene hasta verificar) y periódico; cuarentena automática | `test_corruption_is_detected_on_read_never_delivered_and_quarantined`, `test_missing_file_and_periodic_verification` |
| Sin envío externo | M03 no hace llamadas salientes salvo a M00; base de datos en red sin salida | `test_compose_resolved.py` |

## 2quinquies. Seguridad e identidad (M14, CR-0007)

| Control | Implementación | Prueba |
|---|---|---|
| Autenticación | scrypt (sal de 16 bytes) y tiempo constante también para usuarios inexistentes | `test_scrypt_hashes_are_salted_and_verifiable` |
| Sesiones | Token opaco de 256 bits (solo su SHA-256 en la base de datos), caducidad de 12 h, inactividad de 2 h y revocación al cambiar la contraseña, el rol o el estado | `test_logout_password_change_and_deactivation_revoke_sessions`, `test_idle_sessions_expire` |
| Fuerza bruta | Bloqueo de 15 min tras 5 fallos, confirmado antes de responder | `test_wrong_password_and_lockout` |
| Autorización | Roles ADMINISTRADOR y USUARIO; los servicios leen, pero no escriben documentos; aislamiento entre usuarios en M03 | `test_roles_and_user_administration`, E2E de M03 `test_authenticated_user_full_document_cycle` |
| Fail-closed | Sin token: 401. Con M14 caído: 503 y la operación se deniega | `test_identity_is_required_and_fail_closed` |
| Secretos | Contraseñas de base de datos, del administrador inicial y tokens de servicio en `secrets/` (permisos 700, fuera de Git), montados como secretos de Docker | `test_secrets_come_from_ignored_local_files` |
| Auditoría | Registro de solo inserción en M14 (autenticación y usuarios) y M03 (documentos) | `test_audit_trail_is_recorded_and_append_only` |

## 3. Riesgos conocidos y pendientes

- **Sin IAM todavía (M14).** El token de registro es un secreto compartido para la máquina, no identidad de usuario.
  Las lecturas de la API del Core no requieren autenticación y solo se publican en `127.0.0.1`.
- **Límite de payload por `Content-Length`.** Un cuerpo `chunked` sin esa cabecera no se limita en el middleware.
  Mitigación prevista: proxy inverso o límite ASGI dedicado al exponer el Core fuera de loopback.
- **Registro en memoria.** Un reinicio pierde los auto-registros hasta que los módulos se registren de nuevo (diseño de fase 0).
- **Sin TLS interno.** El tráfico entre contenedores en `cdip-net` va en claro. Se revisará con M14.
- **Licencias:** el stack inicial incluía componentes AGPL o GPL (PyMuPDF, MinIO, Neo4j) y Redis ≥8 (RSAL/SSPL/AGPL). Hay alternativas permisivas
  recomendadas y pendientes de decisión (ARCHITECTURE §6, DP-001 a DP-004).

## 4. Reporte de vulnerabilidades

Comunicarlas de forma privada al responsable del repositorio. No abrir issues públicos con detalles explotables.
