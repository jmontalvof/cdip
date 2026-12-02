# Agent Harness — contratos e integración (fase 0)

El **Agent Harness (M09)** no está implementado. M00 publica los contratos v1 que lo definen, para que
M02, M07, M08, M10, M11, M12 y M13 se construyan contra una interfaz estable.

Ubicación: `modules/m00_core/contracts/harness/v1/`. Todos los contratos tienen `owner: M00` y declaran
`intended_provider` (el módulo que los implementará).

## Mapa de requisitos → contratos

| Requisito | Contrato | Proveedor previsto | Reglas relevantes |
|---|---|---|---|
| Agent Registry | `harness.agent-descriptor` | M09 | `allowed_tools` explícito; `risk_level` high o critical exige `hitl_required_for` no vacío; `max_steps` entre 1 y 200 |
| Agent Lifecycle | `harness.agent-lifecycle-event` (estados en `agent-descriptor`) | M09 | Estados `draft → registered → validated → active ↔ suspended → retired` |
| Tool Registry | `harness.tool-descriptor` | M09 | Contratos de entrada y salida obligatorios; `side_effects` declarados; efectos ⇒ aprobación + sandbox |
| Tool authorization | `guardrails.tool-authorization` | M10 | Por llamada y ligada al hash de argumentos |
| Context Manager | `harness.context-envelope` | M09 | Segmentos con rol y confianza; documentos, herramientas, memoria y usuario siempre `untrusted` |
| Memory Manager | `harness.memory-record` | M09 | Alcance, clasificación, PII, procedencia y **expiración obligatoria** |
| State Manager / Checkpoints | `harness.state-checkpoint` | M09 | Integridad por `state_sha256`; `resumable` |
| Policy Engine | `guardrails.policy-decision` | M10 | Determinista y deny-by-default |
| Execution Sandbox | `harness.execution-policy.sandbox` | M09 | Red `none` o allowlist solo de hosts `cdip-*`; FS `none`, `read-only` o `scratch`; límites de memoria y CPU |
| Retry y Timeout | `harness.execution-policy.retry`, `timeout_ms`, `step_timeout_ms` | M09 | `max_attempts` ≤10; backoff explícito |
| Token Budget | `harness.execution-policy.token_budget` (y en `agent-descriptor`) | M09 / M11 | Máximos de entrada, salida y total; `on_exhausted: stop` o `require_approval` |
| Model Router | `harness.model-route` | M11 | Datos `confidential` o `restricted` ⇒ `deployment: local` (regla de esquema); `decided_by: deterministic` |
| Tracing | `harness.trace-span` (+ `core.execution-context`) | M12 | Compatible con OpenTelemetry; prohíbe atributos `prompt`, `completion`, `document_text`, `content`, `password` y `token` |
| Evaluation Hooks | `harness.evaluation-hook` | M13 | Hooks bloqueantes ⇒ `sampling_rate: 1` y umbrales obligatorios |
| HITL | `guardrails.hitl-approval` | M10 | Expiración; aprobador y fecha de decisión obligatorios |
| Identificación y correlación | `core.execution-context` | M00 (implementado) | UUIDv7, `X-Correlation-ID`, `X-Parent-Execution-ID`, `traceparent` |

## Ciclo de ejecución previsto (M09, referencia)

```
request ─▶ execution-context ─▶ guardrails(input) ─▶ policy-decision ─▶ model-route
        ─▶ [loop ≤ max_steps]
              context-envelope ─▶ LLM (M11) ─▶ tool call?
                 └▶ tool-authorization (+ hitl-approval si procede) ─▶ sandbox ─▶ tool_result (untrusted)
              state-checkpoint · trace-span · token budget · timeout/retry
        ─▶ guardrails(output) + citation-validation ─▶ evaluation-hook(pre_output) ─▶ respuesta
```

Cualquier fallo de guardrail, presupuesto, timeout o autorización termina en **denegación** (fail-closed),
con traza y `correlation_id`.

## Garantías que M00 ya aplica

- Solo el módulo M09 puede declarar capacidades `harness.*`, y solo M10 `guardrails.*` (namespace reservado en el catálogo).
- Sin M09, M10 y M14 en `running`, `agent_execution_allowed` es `false`.
- Los 18 contratos harness y guardrails están bloqueados por sha256; cualquier cambio exige una versión nueva.
