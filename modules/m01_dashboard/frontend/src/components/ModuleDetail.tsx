import { useEffect, useState } from "react";
import { api } from "../api";
import { STATUS_META, formatTime } from "../logic";
import type { ModuleDetailResponse, ModuleView } from "../types";

export function ModuleDetail({ module, tick, onBack }: { module: ModuleView; tick: number; onBack: () => void }) {
  const [detail, setDetail] = useState<ModuleDetailResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api.module(module.id).then((d) => { if (alive) { setDetail(d); setError(null); } })
      .catch((e: Error) => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, [module.id, tick]);

  const reg = detail?.registry;
  return (
    <section className="card module-detail" data-testid="module-detail" data-module={module.id}>
      <div className="card-head">
        <div>
          <h2>{module.id} · {module.name}</h2>
          <p className="muted">Catálogo: {module.catalog_status} · {module.registered ? "registrado en M00" : "no registrado en M00"}</p>
        </div>
        <button type="button" onClick={onBack} data-testid="back-dashboard">← Panel principal</button>
      </div>
      <div className="detail-status">
        <span className={`badge big st-${module.visual_status.toLowerCase()}`} data-testid="detail-status">{STATUS_META[module.visual_status].label}</span>
        <span className="muted">{module.detail}</span>
      </div>
      {module.visual_status === "NOT_IMPLEMENTED" && (
        <p data-testid="not-implemented-note">Módulo pendiente de implementación. No se muestran métricas ni estados operativos porque no existen.</p>
      )}
      {error && <p className="error-text">No se pudo obtener el detalle: {error}</p>}
      {reg && (
        <>
          <div className="kv">
            <span>Versión</span><b>{reg.version}</b>
            <span>Criticidad</span><b>{reg.criticality}</b>
            <span>Capacidades</span><b>{reg.capabilities.join(", ") || "—"}</b>
            <span>Incidencias</span><b>{reg.issues.length ? reg.issues.join("; ") : "ninguna"}</b>
            <span>Salud</span><b>{reg.health ? `${reg.health.status} (${reg.health.detail})` : "no sondeado"}</b>
            <span>Registrado</span><b>{formatTime(reg.registered_at)}</b>
          </div>
          <h3>Historial de ciclo de vida (M00)</h3>
          <ol className="history" data-testid="lifecycle-history">
            {reg.history.map((h, i) => (
              <li key={`${h.at}-${i}`}><span className="event-time">{formatTime(h.at)}</span> {h.from} → <b>{h.to}</b> <span className="muted">{h.reason}</span></li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}
