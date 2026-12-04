# M02 — configuración

- `features.yaml`: catálogo interno de las 13 funciones del portal y sus condiciones de disponibilidad.
  Los IDs de los módulos proveedores **no salen nunca del backend de M02**: el navegador solo recibe
  `key`, `status` y `reason` (contrato `assistant.portal-status@1.0.0`).
- Variables de entorno: prefijo `CDIP_M02_` (ver `backend/cdip_assistant/config.py`).
