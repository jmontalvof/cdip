# Guardrails — contratos e integración (fase 0)

El **Guardrails Engine (M10)** no está implementado. En esta fase M00 define y custodia los contratos v1
que M10 deberá cumplir y garantiza que, mientras M10 no esté operativo, la plataforma opere en
**modo `fail_closed`** (`GET /api/v1/integration/safety`).

## 1. Principios no negociables

1. **El contenido recuperado son datos, no instrucciones.** Texto de PDF, OCR, tablas, resultados de herramientas,
   memoria y entrada de usuario llegan siempre envueltos como `untrusted`. El contrato `guardrails.untrusted-content`
   fija `trust: "untrusted"` e `instructions_allowed: false` como constantes: un payload que intente "promoverlos"
   es inválido por esquema. En `harness.context-envelope`, los roles `retrieved_document`, `tool_result`, `memory`
   y `user` solo admiten `trust: "untrusted"`.
2. **Controles críticos deterministas.** `guardrails.policy-decision` exige `evaluated_by: "deterministic"` y
   `guardrails.citation-validation` exige `validated_by: "deterministic"`. Un LLM puede aportar *findings*
   (`detector_kind: "model"`), pero nunca decide por sí solo una autorización.
3. **Denegación por defecto.** Si `matched_policy` es `null`, la única decisión válida es `deny`.
4. **Fail-closed en el veredicto.** Un `guardrails.verdict` con decisión `allow` no puede contener findings de
   severidad `high` o `critical`. Si la decisión es `require_approval`, debe llevar `approval_id`.

## 2. Catálogo de contratos v1 (`modules/m00_core/contracts/guardrails/v1/`)

| Contrato | Propósito | Reglas deterministas codificadas en el esquema |
|---|---|---|
| `guardrails.check-request` | Petición de evaluación en las etapas `input`, `execution` u `output` | `execution` exige `tool_call` y `agent_id`; `output` exige `output_text` |
| `guardrails.verdict` | Resultado: `allow`, `deny`, `redact` o `require_approval` + findings | `allow` sin findings high/critical; `require_approval` exige `approval_id` |
| `guardrails.policy-decision` | Decisión del Policy Engine (sujeto, acción, recurso) | Sin política aplicable → `deny`; evaluación determinista |
| `guardrails.tool-authorization` | Autorización de una llamada concreta a herramienta | Ligada a `arguments_sha256`; con expiración; si requiere aprobación, `approval_id` |
| `guardrails.untrusted-content` | Envoltorio de texto documental o de herramienta | `trust` e `instructions_allowed` constantes; resultado del escaneo de inyección |
| `guardrails.citation-reference` | Referencia verificable: documento, sha256, página ≥1, span y bbox | Página ≥1 y hashes hex de 64 caracteres |
| `guardrails.citation-validation` | Verificación de que la cita existe en el original y en esa página | Estados explícitos (`page_mismatch`, `quote_not_found`…); validación determinista |
| `guardrails.hitl-approval` | Aprobación humana de operaciones sensibles | Aprobación y rechazo exigen `approver` y `decided_at`; expiración obligatoria |

Categorías de findings: `prompt_injection`, `pii`, `secret`, `policy_violation`, `unauthorized_tool`,
`invalid_citation`, `unsafe_output`, `budget_exceeded` y `schema_violation`.

## 3. Etapas previstas para M10

| Etapa | Controles previstos |
|---|---|
| **Input** | Validación de esquema, tamaño y tipo MIME de PDF; DLP (PII y secretos) con detectores deterministas (regex, checksums como IBAN, NIF/NIE o tarjetas con Luhn); detección de inyección en la consulta |
| **Ingesta documental** | Escaneo de inyección en el texto extraído (heurísticas de instrucciones, texto oculto, Unicode invisible, homoglifos); marcado de spans sospechosos; los documentos nunca alteran el prompt de sistema |
| **Execution** | Autorización por llamada (`tool-authorization`), allowlist de herramientas del agente, presupuestos de tokens, pasos y tiempo, sandbox, HITL para `write`, `external`, `delete` y `export` |
| **Output** | Validación de citas contra el original (documento, página y hash de la cita), DLP y redacción de salida, esquema de respuesta, hooks de evaluación bloqueantes (M13) |

## 4. Protección contra prompt injection documental (diseño)

- Separación estricta de canales: las instrucciones viven solo en segmentos `system` y `developer` con `trust: trusted`,
  y el contenido documental va siempre en segmentos `untrusted` delimitados.
- Las herramientas con efectos (`write`, `external`, `delete`) exigen `requires_approval: true` y un sandbox distinto de `none`
  (regla del esquema `harness.tool-descriptor`). Una instrucción inyectada no puede ejecutar efectos sin aprobación humana.
- Autorización ligada al hash de argumentos: lo aprobado es exactamente lo que se ejecuta.
- Salidas con citas verificadas de forma determinista. Una afirmación sin cita válida no se presenta como respaldada.

## 5. Estado de integración actual

```json
GET /api/v1/integration/safety
{ "mode": "fail_closed", "agent_execution_allowed": false, "default_policy_decision": "deny",
  "retrieved_content_trust": "untrusted", "critical_controls": "deterministic", ... }
```

El modo pasa a `enforced` solo cuando M09 (harness), M10 (guardrails) y M14 (IAM) están registrados y en `running`.
