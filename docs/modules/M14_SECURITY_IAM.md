# M14 — Seguridad e identidad

| Campo | Valor |
|---|---|
| ID / slug | `M14` / `security-iam` |
| Versión | 0.1.0 |
| Estado | Implementado (CR-0007, fase C) |
| Paquete | `cdip_identity` (`modules/m14_security_iam/backend/cdip_identity`) |
| Servicio | `cdip-m14`, **sin puertos en el host**. Solo accesible desde los módulos por `cdip-net`. |
| Datos | Base de datos `cdip_m14` y esquema `cdip_m14` en `cdip-pg` (ADR-021), con un rol propio sin privilegios |
| Contratos | `iam.introspection`, `iam.user`, `iam.audit-event` e `iam.stats`, todos `@1.0.0` |

## Funciones

- **Autenticación:** usuario y contraseña. Las contraseñas se guardan con **scrypt** (N=2¹⁴, r=8, p=1, sal aleatoria de
  16 bytes) de la biblioteca estándar de Python, sin dependencias criptográficas adicionales. Los usuarios desconocidos
  tardan lo mismo en ser rechazados que los conocidos.
- **Política de contraseñas:** al menos 10 caracteres, con letras y números (configurable).
- **Bloqueo:** 5 intentos fallidos bloquean la cuenta 15 minutos. Los intentos y el bloqueo se confirman en la base de
  datos antes de devolver el error, para que no se pierdan al deshacer la transacción.
- **Sesiones:**
  - token opaco de 256 bits; en la base de datos solo se guarda su SHA-256;
  - duración máxima de 12 h e inactividad máxima de 2 h;
  - cierre de sesión, y revocación de todas las sesiones del usuario al cambiar su contraseña, su rol o su estado.
- **Roles:**
  - `ADMINISTRADOR`: gestión de usuarios y acceso a auditoría y métricas;
  - `USUARIO`: sus documentos y conversaciones.

  Nunca se puede retirar al último administrador activo.
- **Identidades de servicio:** cada módulo tiene un token propio en un secreto de Docker
  (`secrets/cdip_service_token_<mNN>`). Con él, los portales (M01 y M02) inician sesiones y cualquier módulo puede
  introspeccionar el token de un usuario. Los servicios nunca escriben documentos.
- **Autorización en todos los módulos:**
  - cada módulo resuelve la identidad con `POST /api/v1/auth/introspect` y la guarda en caché 15 s;
  - si M14 no responde, la operación se deniega (fail-closed).
- **Auditoría:** registro de solo inserción (triggers que bloquean `UPDATE`, `DELETE` y `TRUNCATE`). Recoge inicios de
  sesión correctos y denegados, bloqueos, cambios de contraseña y gestión de usuarios. Los módulos pueden añadir
  eventos con su identidad de servicio. Nunca se auditan contraseñas.
- **Administrador inicial:** `admin`, creado solo si no existe ningún administrador activo. Su contraseña está en
  `secrets/cdip_admin_initial_password`, en el VPS y fuera de Git. Cámbiala tras el primer acceso.

## API v1

| Método y ruta | Autenticación | Descripción |
|---|---|---|
| `POST /api/v1/auth/login` | Servicio | Inicio de sesión: token, caducidad y usuario |
| `POST /api/v1/auth/introspect` | Servicio | Identidad de un token (`iam.introspection`) |
| `POST /api/v1/audit` | Servicio | Añade un evento de auditoría |
| `POST /api/v1/auth/logout` | Usuario | Cierra la sesión |
| `GET /api/v1/users/me` y `POST /api/v1/users/me/password` | Usuario | Perfil y cambio de contraseña |
| `GET`, `POST /api/v1/users` y `PATCH /api/v1/users/{id}` | Administrador | Alta, rol, activación, desbloqueo y restablecimiento de contraseña |
| `GET /api/v1/audit` y `GET /api/v1/stats` | Administrador o servicio | Auditoría y métricas reales para M01 |

## Pruebas

- **Unitarias (16):** hash, política, identidades de servicio, configuración fail-closed, protección de endpoints sin
  base de datos y contratos.
- **Integración con PostgreSQL real (7, `scripts/cdip_db_integration.sh m14_security_iam`):**
  - login, bloqueo y desbloqueo;
  - roles;
  - último administrador;
  - revocación de sesiones;
  - caducidad por inactividad;
  - auditoría de solo inserción;
  - aislamiento de la base de datos.
