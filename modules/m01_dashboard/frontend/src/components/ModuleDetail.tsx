import { useEffect, useState } from "react";
import { api } from "../api";
import { STATUS_META } from "../logic";
import { formatDateTime, label, m00Text, moduleName, t } from "../i18n";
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
          <h2>{module.id} · {moduleName(module.id, module.name)}</h2>
          <p className="muted">{t("detail.catalog", { status: label("catalog_status", module.catalog_status), registered: module.registered ? t("detail.registered") : t("detail.notRegistered") })}</p>
        </div>
        <button type="button" onClick={onBack} data-testid="back-dashboard">{t("detail.back")}</button>
      </div>
      <div className="detail-status">
        <span className={`badge big st-${module.visual_status.toLowerCase()}`} data-testid="detail-status">{STATUS_META[module.visual_status].label}</span>
        <span className="muted">{module.detail}</span>
      </div>
      {module.visual_status === "NOT_IMPLEMENTED" && (
        <p data-testid="not-implemented-note">{t("detail.notImplementedNote")}</p>
      )}
      {error && <p className="error-text">{t("detail.error", { error })}</p>}
      {reg && (
        <>
          <div className="kv">
            <span>{t("detail.version")}</span><b>{reg.version}</b>
            <span>{t("detail.criticality")}</span><b title={reg.criticality}>{label("criticality", reg.criticality)}</b>
            <span>{t("detail.capabilities")}</span><b title={reg.capabilities.join(", ")}>{reg.capabilities.map((c) => label("capability", c)).join(", ") || "—"}</b>
            <span>{t("detail.issues")}</span><b>{reg.issues.length ? reg.issues.map(m00Text).join("; ") : t("common.none")}</b>
            <span>{t("detail.health")}</span><b title={reg.health ? `${reg.health.status} (${reg.health.detail})` : ""}>{reg.health ? `${label("health", reg.health.status)} (${m00Text(reg.health.detail)})` : t("detail.notProbed")}</b>
            <span>{t("detail.registeredAt")}</span><b>{formatDateTime(reg.registered_at)}</b>
          </div>
          <h3>{t("detail.history")}</h3>
          <ol className="history" data-testid="lifecycle-history">
            {reg.history.map((h, i) => (
              <li key={`${h.at}-${i}`} data-from={h.from} data-to={h.to}><span className="event-time">{formatDateTime(h.at)}</span> {label("lifecycle", h.from)} → <b>{label("lifecycle", h.to)}</b> <span className="muted" title={h.reason}>{m00Text(h.reason)}</span></li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}
