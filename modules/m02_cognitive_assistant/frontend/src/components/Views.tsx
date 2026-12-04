import { featureText, reasonText, statusLabel, t } from "../i18n";
import { featureOf } from "../logic";
import type { Feature, FeatureKey, PortalStatus } from "../types";

export function Availability({ feature }: { feature: Feature }) {
  return (
    <div className={`availability av-${feature.status.toLowerCase()}`} data-testid={`availability-${feature.key}`}
         data-status={feature.status} data-reason={feature.reason ?? ""}>
      <span className={`pill pill-${feature.status.toLowerCase()}`}>{statusLabel(feature.status)}</span>
      {!feature.available && <span className="availability-text">{reasonText(feature.reason)}</span>}
    </div>
  );
}

/** Home view: conversation area + natural-language composer. Controls stay disabled until really available. */
export function ConversationView({ status }: { status: PortalStatus | null }) {
  const conversation = featureOf(status, "new_conversation");
  const query = featureOf(status, "query");
  const attach = featureOf(status, "attach_pdf");
  return (
    <section className="conversation card" data-testid="view-new_conversation">
      <div className="card-head">
        <div>
          <h1>{featureText("new_conversation").title}</h1>
          <p className="muted">{featureText("new_conversation").description}</p>
        </div>
      </div>
      <Availability feature={conversation} />
      <div className="conversation-body" data-testid="conversation-body">
        <div className="empty">
          <div className="empty-icon" aria-hidden="true">💬</div>
          <p className="empty-title">{t("conversation.empty")}</p>
          <p className="muted">{t("conversation.hint")}</p>
        </div>
      </div>
      <div className="composer" data-testid="composer">
        <label className="sr-only" htmlFor="query">{t("composer.label")}</label>
        <textarea id="query" data-testid="query-input" rows={3} placeholder={t("composer.placeholder")}
                  disabled={!query.available} aria-disabled={!query.available}
                  title={query.available ? "" : reasonText(query.reason) || t("composer.disabled")} />
        <div className="composer-actions">
          <button type="button" data-testid="attach-pdf" disabled={!attach.available} aria-disabled={!attach.available}
                  title={attach.available ? "" : reasonText(attach.reason)}>📎 {t("composer.attach")}</button>
          <span className="muted small" data-testid="composer-note">{query.available ? "" : t("composer.disabled")}</span>
          <button type="button" className="primary-btn" data-testid="send" disabled={!query.available} aria-disabled={!query.available}>
            {t("composer.send")}
          </button>
        </div>
      </div>
    </section>
  );
}

/** Any other portal function: what it will do and its real availability. No placeholder data. */
export function SectionView({ featureKey, status }: { featureKey: FeatureKey; status: PortalStatus | null }) {
  const f = featureOf(status, featureKey);
  const text = featureText(featureKey);
  return (
    <section className="section card" data-testid={`view-${featureKey}`}>
      <h1>{text.title}</h1>
      <p className="muted">{text.description}</p>
      <Availability feature={f} />
      {!f.available && (
        <div className="empty">
          <p className="empty-title">{t("section.unavailable")}</p>
          <p className="muted">{t("section.noData")}</p>
        </div>
      )}
    </section>
  );
}

export function SidePanel({ status }: { status: PortalStatus | null }) {
  return (
    <aside className="side" data-testid="side-panel" aria-label={t("side.aria")}>
      {(["references", "processing_progress"] as FeatureKey[]).map((key) => (
        <div key={key} className="card side-card" data-testid={`side-${key}`}>
          <h2>{featureText(key).title}</h2>
          <p className="muted small">{featureText(key).description}</p>
          <Availability feature={featureOf(status, key)} />
        </div>
      ))}
      <p className="muted small privacy">🛡 {t("footer.privacy")}</p>
    </aside>
  );
}
