"""API errors: stable technical codes + messages in Spanish (es-ES, ADR-018)."""

from __future__ import annotations

MESSAGES = {
    "ingestion_disabled": "Las escrituras de documentos requieren un usuario autenticado por el servicio de identidad (M14).",
    "unauthenticated": "Se requiere iniciar sesión.",
    "forbidden": "No tienes permisos para esta operación.",
    "identity_unavailable": "El servicio de identidad no está disponible; la operación se ha denegado por seguridad.",
    "not_found": "El documento solicitado no existe.",
    "version_not_found": "La versión solicitada no existe.",
    "invalid_metadata": "Los metadatos del documento no son válidos.",
    "invalid_pdf": "El fichero no es un PDF válido.",
    "too_large": "El documento supera el tamaño máximo permitido.",
    "quota_exceeded": "Se ha alcanzado la cuota de almacenamiento del repositorio.",
    "insufficient_storage": "No queda espacio suficiente en el almacenamiento del repositorio.",
    "checksum_mismatch": "La suma SHA-256 recibida no coincide con el contenido.",
    "invalid_transition": "La acción no está permitida en el estado actual del documento.",
    "legal_hold": "El documento está bajo retención legal y no puede eliminarse ni purgarse.",
    "document_quarantined": "El documento está en cuarentena por un fallo de integridad.",
    "content_unavailable": "El contenido del documento no está disponible.",
    "integrity_still_failing": "La integridad del contenido sigue sin verificarse; no se puede liberar.",
    "database_unavailable": "La base de datos del repositorio no está disponible. Inténtalo de nuevo más tarde.",
    "storage_error": "Error de almacenamiento del repositorio.",
    "invalid_request": "La solicitud no es válida.",
    "internal_error": "Error interno del repositorio.",
    # CR-0009: multiformat files and resumable uploads
    "invalid_file": "El archivo no es válido o su contenido no corresponde a su extensión.",
    "unsupported_format": "Formato no admitido. Formatos válidos: PDF, XLSX, XLS, DOCX, PPTX, CSV, TXT, MD, JSON y XML.",
    "format_disabled": "Este formato de archivo está deshabilitado por el administrador.",
    "invalid_settings": "La configuración de almacenamiento no es válida.",
    "too_many_uploads": "Has alcanzado el número máximo de cargas abiertas a la vez. Espera a que terminen.",
    "block_too_large": "El bloque supera el tamaño máximo de bloque.",
    "size_exceeded": "Se ha recibido más contenido del tamaño declarado.",
    "offset_mismatch": "El bloque no continúa donde terminó el anterior; reanuda desde la posición indicada.",
    "upload_busy": "Esta carga se está escribiendo desde otra conexión.",
    "upload_not_open": "Esta carga ya no está abierta.",
    "upload_incomplete": "La carga aún no ha recibido todos los bytes.",
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: str | None = None):
        super().__init__(code)
        self.status, self.code, self.detail = status, code, detail

    def body(self, correlation_id: str) -> dict:
        err = {"code": self.code, "message": MESSAGES.get(self.code, MESSAGES["internal_error"]),
               "correlation_id": correlation_id}
        if self.detail:
            err["detail"] = self.detail
        return {"error": err}
