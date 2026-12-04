# Separación entre el portal del usuario final y el Dashboard administrativo

Estado: **diseño documentado (ADR-017), sin implementar.** Fecha: 2026-12-03.
Este documento no crea módulos, no cambia el catálogo de M00 y no modifica recursos protegidos.
DP-014 aprobada el 2026-12-03: **opción A** (el portal es el frontend de M02). Idioma de ambos productos: es-ES (ADR-018).

## 1. Dos productos, dos audiencias

| | Dashboard administrativo (M01, implementado) | Portal del usuario final (futuro) |
|---|---|---|
| Audiencia | Operadores y administradores de CDIP | Usuarios de negocio que trabajan con documentos |
| Propósito | Estado de la plataforma: módulos, salud, contratos, seguridad, recursos, eventos | Trabajo cognitivo: adjuntar PDF, preguntar al asistente, buscar, ver citas en la página, informes |
| Datos que muestra | Solo **metadatos operativos y agregados** (recuentos, estados, latencias). Nunca contenido documental | Contenido documental del usuario, respuestas con citas verificables, sus propios informes |
| Operaciones | Solo lectura (GET); en el futuro, acciones de operación autorizadas vía M00 y M14 | Escritura del usuario (cargas, conversaciones), siempre a través de Harness y Guardrails |
| Módulos que consume | M00 (hoy) y M12 (métricas, futuro) | M02, M03, M06, M07, M15 y M16 por sus APIs y contratos |
| Rol IAM previsto (M14) | `cdip.admin`, `cdip.operator` | `cdip.user` (con alcance por documento y colección) |

## 2. Reglas de separación

1. **Frontends independientes.** Cada uno se compila en su propio módulo y contenedor. No se comparte código importándolo
   (ARCH002/ARCH003). Si en el futuro se quiere un sistema visual común, se publicará como paquete versionado propio,
   no como import entre módulos.
2. **Orígenes distintos.** El Dashboard está en `127.0.0.1:17001`; el portal tendrá su propio puerto `170NN` y, tras M14,
   su propio hostname. Así se evitan cookies y sesiones compartidas y se mantienen CSP distintas.
3. **Sin fuga de contenido hacia el Dashboard.** El Dashboard solo recibe agregados mediante contratos de métricas (M12),
   nunca texto, fragmentos, nombres de fichero ni consultas de usuario. Esto lo debe garantizar el contrato
   (como ya ocurre con `value: null` en `dashboard.overview`).
4. **Sin superficie administrativa en el portal.** El portal no expone el registro de módulos, ni el ciclo de vida,
   ni los contratos, ni el token de registro, ni el estado interno de M00.
5. **El acceso al Cognitive Assistant desde M01 es solo un enlace.** El cajón actual (`NOT_IMPLEMENTED`) se sustituirá por
   un enlace al portal cuando exista. M01 no embeberá el chat, no hará de proxy de las conversaciones y no enviará datos
   del usuario.
6. **Exposición.** Ambos siguen en loopback más túnel SSH hasta que M14 (DP-008) y TLS (DP-009) estén implementados.
   El portal no podrá exponerse antes que el Dashboard, porque maneja datos documentales.
7. **Fallos aislados.** Una caída del portal no afecta al Dashboard ni al revés. El Dashboard mostrará el estado del
   módulo que aloje el portal como cualquier otro módulo.

## 3. Ubicación del portal (DP-014, aprobada: opción A)

| Opción | Descripción | Ventajas | Inconvenientes |
|---|---|---|---|
| **A (recomendada)** | El portal es el frontend de **M02 Cognitive Assistant**, que compone M03, M06, M07, M15 y M16 por sus APIs (patrón BFF, como M01) | No requiere un módulo nuevo ni ampliar el catálogo (activar M02 sí requiere la CR habitual de estado, CR-0004); M02 ya es la entrada conversacional del usuario | M02 acumula más responsabilidad de UI |
| B | Un módulo nuevo `user-portal` (M17) como BFF del usuario final | Separación máxima de la UI | Requiere una CR sobre el catálogo de M00 (17 → 18 módulos) y cambiar el contrato `dashboard.overview` (exactamente 17 nodos) en una versión 2.0.0 |
| C | Cada módulo funcional publica su propia UI (micro-frontends) | Máximo desacoplamiento | Experiencia fragmentada y más superficie de seguridad |

Requisitos para implementar el portal: autorización expresa de la fase, aprobar DP-014 y, si se elige B, una CR del catálogo.
