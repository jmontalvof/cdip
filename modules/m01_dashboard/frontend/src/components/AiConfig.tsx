// «Motor de IA» → configuración del proveedor LLM (adapters, storage and real tests live in M07).
// Credentials are typed here, sent once to M07 (encrypted there) and never shown again: only "configurada".
import { useEffect, useMemo, useState } from "react";
import { admin, ApiError } from "../api";
import { formatTime, t, type UiKey } from "../i18n";
import type { LlmCandidate, LlmConfigResponse, LlmHistory, LlmProviderId, LlmTest } from "../types";

// Credential field -> label key (i18n keys, not values).
const CRED_LABEL: Record<string, UiKey> = {
  "api_key": "ai.cfg.apiKey", "access_key_id": "ai.cfg.accessKey", "secret_access_key": "ai.cfg.secretKey", "session_token": "ai.cfg.sessionToken",
};

function TestResult({ r }: { r: LlmTest }) {
  return (
    <div className={`banner ${r.status === "ok" ? "" : "error"}`} data-testid="ai-test-result" data-status={r.status}>
      <strong>{r.status === "ok" ? "✓ " : r.status === "pending_validation" ? "⧗ " : "✗ "}{r.message}</strong>
      {r.models.length > 0 && (
        <table className="table small" data-testid="ai-latency"><thead><tr><th>{t("ai.cfg.model")}</th><th>{t("ai.cfg.role")}</th>
          <th>{t("ai.cfg.latency")}</th><th>{t("ai.cfg.firstToken")}</th><th>{t("ai.cfg.answer")}</th></tr></thead>
          <tbody>{r.models.map((m) => (
            <tr key={m.model + m.role} data-testid="ai-latency-row" data-ok={m.ok ? "true" : "false"}>
              <td><code>{m.model}</code></td><td>{m.role === "precise" ? t("ai.cfg.precise") : t("ai.cfg.fast")}</td>
              <td data-testid="ai-latency-ms">{m.latency_ms !== undefined ? `${m.latency_ms} ms` : "—"}</td>
              <td>{m.first_token_ms !== undefined ? `${m.first_token_ms} ms` : "—"}</td>
              <td>{m.ok ? `«${m.sample}»` : <span className="st-error">{m.error}</span>}</td>
            </tr>))}</tbody></table>
      )}
    </div>
  );
}

export function AiConfigPanel() {
  const [data, setData] = useState<LlmConfigResponse | null>(null);
  const [history, setHistory] = useState<LlmHistory | null>(null);
  const [form, setForm] = useState<LlmCandidate | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [modelsMsg, setModelsMsg] = useState<string | null>(null);
  const [test, setTest] = useState<LlmTest | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [confirmExternal, setConfirmExternal] = useState(false);

  const load = async () => {
    try {
      const [c, h] = await Promise.all([admin.aiConfig(), admin.aiHistory()]);
      setData(c); setHistory(h);
      const a = c.active;
      setForm({ provider: a.provider, endpoint: a.endpoint, fast_model: a.fast_model, precise_model: a.precise_model, temperature: a.temperature,
                max_tokens: a.max_tokens, timeout_s: a.timeout_s, extra: { ...a.extra }, credentials: {} });
    } catch (e) { setMsg({ ok: false, text: (e as Error).message }); }
  };
  useEffect(() => { void load(); }, []);

  const info = useMemo(() => data?.providers.find((p) => p.id === form?.provider), [data, form?.provider]);
  if (!data || !form || !info) return <section className="card" data-testid="ai-config"><p className="muted">{msg?.text ?? t("app.loading")}</p></section>;

  const set = (patch: Partial<LlmCandidate>) => { setForm({ ...form, ...patch }); setTest(null); };
  const choose = (id: LlmProviderId) => {
    const p = data.providers.find((x) => x.id === id)!;
    const same = id === data.active.provider;
    setForm({ ...form, provider: id, endpoint: same ? data.active.endpoint : p.default_endpoint, credentials: {},
              extra: same ? { ...data.active.extra } : {}, ...(same ? { fast_model: data.active.fast_model, precise_model: data.active.precise_model }
                                                                    : { fast_model: "", precise_model: "" }) });
    setModels([]); setModelsMsg(null); setTest(null); setConfirmExternal(false);
  };
  const payload = (): LlmCandidate => ({ ...form, endpoint: form.endpoint || undefined,
    credentials: Object.fromEntries(Object.entries(form.credentials).filter(([, v]) => v.trim())) });
  const run = async (label: string, fn: () => Promise<void>) => {
    setBusy(label); setMsg(null);
    try { await fn(); } catch (e) { setMsg({ ok: false, text: e instanceof ApiError ? e.message : (e as Error).message }); }
    finally { setBusy(null); }
  };
  const stored = form.provider === data.active.provider ? data.active.credentials_configured : [];
  const external = info.external && !(form.provider === "openai_compatible" && /^https?:\/\/(cdip-|127\.0\.0\.1|localhost)/.test(form.endpoint ?? ""));
  const ready = !!form.fast_model && !!form.precise_model;

  return (
    <section className="card stack ai-config" data-testid="ai-config" data-provider={data.active.provider}>
      <div className="card-head"><h2>{t("ai.cfg.title")}</h2>
        <span className="muted small" data-testid="ai-active">{t("ai.cfg.active", { p: data.active.provider_label, m: data.active.precise_model, f: data.active.fast_model })}</span></div>
      <p className="muted small">{t("ai.cfg.help")} {data.embeddings.note}</p>
      {msg && <div className={`banner ${msg.ok ? "" : "error"}`} role={msg.ok ? "status" : "alert"} data-testid="ai-msg">{msg.text}</div>}
      {busy && <div className="banner" data-testid="ai-busy"><span className="spinner" /> {busy}…</div>}

      <div className="form-grid">
        <label>{t("ai.cfg.provider")}
          <select value={form.provider} onChange={(e) => choose(e.target.value as LlmProviderId)} data-testid="ai-provider">
            {data.providers.map((p) => <option key={p.id} value={p.id}>{p.label}{p.id === "ollama" ? ` · ${t("ai.cfg.default")}` : ""}</option>)}
          </select></label>
        <label>{t("ai.cfg.endpoint")}
          <input value={form.endpoint ?? ""} onChange={(e) => set({ endpoint: e.target.value })} data-testid="ai-endpoint"
                 placeholder={info.default_endpoint || (form.provider === "azure_openai" ? "https://<recurso>.openai.azure.com" : "https://…")} /></label>
        {info.extra.includes("region") && (
          <label>{t("ai.cfg.region")}<input value={form.extra.region ?? ""} placeholder="eu-west-1" data-testid="ai-region"
                 onChange={(e) => set({ extra: { ...form.extra, region: e.target.value } })} /></label>)}
        {info.extra.includes("api_version") && (
          <label>{t("ai.cfg.apiVersion")}<input value={form.extra.api_version ?? ""} placeholder="2024-10-21" data-testid="ai-api-version"
                 onChange={(e) => set({ extra: { ...form.extra, api_version: e.target.value } })} /></label>)}
        {info.credentials.map((k) => (
          <label key={k}>{t(CRED_LABEL[k])}
            <input type="password" autoComplete="new-password" value={form.credentials[k] ?? ""} data-testid={`ai-cred-${k}`}
                   placeholder={stored.includes(k) ? t("ai.cfg.storedKeep") : t("ai.cfg.notStored")}
                   onChange={(e) => set({ credentials: { ...form.credentials, [k]: e.target.value } })} /></label>))}
        <label>{t("ai.cfg.precise")}
          <input list="ai-models" value={form.precise_model} onChange={(e) => set({ precise_model: e.target.value })} data-testid="ai-precise" /></label>
        <label>{t("ai.cfg.fast")}
          <input list="ai-models" value={form.fast_model} onChange={(e) => set({ fast_model: e.target.value })} data-testid="ai-fast" /></label>
        <datalist id="ai-models">{models.map((m) => <option key={m} value={m} />)}</datalist>
        <label>{t("ai.cfg.temperature")}
          <input type="number" min={0} max={1} step={0.05} value={form.temperature} onChange={(e) => set({ temperature: Number(e.target.value) })} data-testid="ai-temperature" /></label>
        <label>{t("ai.cfg.maxTokens")}
          <input type="number" min={16} max={8192} value={form.max_tokens} onChange={(e) => set({ max_tokens: Number(e.target.value) })} data-testid="ai-max-tokens" /></label>
        <label>{t("ai.cfg.timeout")}
          <input type="number" min={5} max={1800} value={form.timeout_s} onChange={(e) => set({ timeout_s: Number(e.target.value) })} data-testid="ai-timeout" /></label>
      </div>
      {!data.vault_available && info.credentials.length > 0 && <div className="banner error">{t("ai.cfg.noVault")}</div>}

      <div className="row">
        <button type="button" className="btn" disabled={!!busy} data-testid="ai-list-models" onClick={() => void run(t("ai.cfg.listing"), async () => {
          const r = await admin.aiModels(payload());
          setModels(r.models); setModelsMsg(r.listable ? (r.models.length ? t("ai.cfg.modelsFound", { n: r.models.length }) : r.message ?? t("ai.cfg.noModels")) : r.message ?? "");
        })}>{t("ai.cfg.listModels")}</button>
        <button type="button" className="btn" disabled={!!busy || !ready} data-testid="ai-test" onClick={() => void run(t("ai.cfg.testing"), async () => {
          setTest(await admin.aiTest(payload()));
        })}>{t("ai.cfg.test")}</button>
      </div>
      {modelsMsg && <div className="muted small" data-testid="ai-models-msg">{modelsMsg}{models.length > 0 && `: ${models.slice(0, 12).join(", ")}${models.length > 12 ? "…" : ""}`}</div>}
      {test && <TestResult r={test} />}

      {external && (
        <label className="confirm" data-testid="ai-external-warning">
          <input type="checkbox" checked={confirmExternal} onChange={(e) => setConfirmExternal(e.target.checked)} data-testid="ai-confirm-external" />
          {t("ai.cfg.externalConfirm", { p: info.label })}
        </label>)}
      <div className="row">
        <button type="button" className="btn primary" data-testid="ai-activate" disabled={!!busy || !ready || (external && !confirmExternal)}
                onClick={() => void run(t("ai.cfg.activating"), async () => {
                  const r = await admin.aiActivate(payload(), confirmExternal);
                  setTest(r.result); setMsg({ ok: r.activated, text: r.message }); await load();
                })}>{t("ai.cfg.activate")}</button>
        <button type="button" className="btn" data-testid="ai-rollback" disabled={!!busy || !history?.configs.some((c) => c.status === "superseded")}
                onClick={() => { if (window.confirm(t("ai.cfg.rollbackConfirm"))) void run(t("ai.cfg.restoring"), async () => {
                  const r = await admin.aiRollback();
                  setTest(r.result); setMsg({ ok: r.restored, text: r.message }); await load();
                }); }}>{t("ai.cfg.rollback")}</button>
      </div>

      <h3>{t("ai.cfg.history")}</h3>
      <div className="table-wrap"><table className="table small" data-testid="ai-history">
        <thead><tr><th>#</th><th>{t("audit.when")}</th><th>{t("ai.cfg.provider")}</th><th>{t("ai.cfg.precise")}</th><th>{t("ai.cfg.fast")}</th><th>{t("users.state")}</th><th>{t("ai.cfg.by")}</th></tr></thead>
        <tbody>{(history?.configs ?? []).map((c) => (
          <tr key={c.id ?? 0} data-testid="ai-history-row" data-status={c.status}>
            <td>{c.id}</td><td>{formatTime(c.created_at)}</td><td>{c.provider_label}{c.external ? ` · ${t("ai.cfg.externalShort")}` : ""}</td>
            <td><code>{c.precise_model}</code></td><td><code>{c.fast_model}</code></td>
            <td><span className={`badge ${c.status === "active" ? "st-healthy" : c.status === "failed" ? "st-error" : "st-unknown"}`}>{t(`ai.cfg.status.${c.status}` as UiKey)}</span></td>
            <td className="small">{c.created_by}</td></tr>))}</tbody></table></div>
    </section>
  );
}
