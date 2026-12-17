// «Archivos y cargas»: accepted formats, quotas and resumable-upload settings of the repository. There is no fixed file
// size limit: an empty maximum means «sin límite fijo»; quotas, free space and resources always apply.
import { useEffect, useState } from "react";
import { admin } from "../api";
import { t, type UiKey } from "../i18n";
import type { StorageSettings, StorageSettingsInput } from "../types";

const MiB = 1024 * 1024, GiB = 1024 * MiB;
type NumberField = Exclude<keyof StorageSettingsInput, "enabled_formats">;
const FIELDS: { key: NumberField; label: UiKey; unit: number; optional?: boolean }[] = [
  { key: "max_file_bytes", label: "files.maxFile", unit: MiB, optional: true },
  { key: "storage_quota_bytes", label: "files.quota", unit: GiB },
  { key: "user_quota_bytes", label: "files.userQuota", unit: GiB, optional: true },
  { key: "min_free_bytes", label: "files.minFree", unit: GiB },
  { key: "upload_chunk_bytes", label: "files.block", unit: MiB },
  { key: "upload_session_ttl_h", label: "files.ttl", unit: 1 },
  { key: "max_parallel_uploads", label: "files.parallel", unit: 1 },
  { key: "zip_max_ratio", label: "files.zipRatio", unit: 1 },
  { key: "zip_max_entries", label: "files.zipEntries", unit: 1 },
];

export function toForm(s: StorageSettingsInput): Record<string, string> {
  return Object.fromEntries(FIELDS.map((f) => [f.key, s[f.key] === null ? "" : String(Number((s[f.key]! / f.unit).toFixed(3)))]));
}

/** Untouched fields keep their exact stored value (no rounding); null means «no limit». */
export function toSettings(current: StorageSettingsInput, form: Record<string, string>, formats: string[]): StorageSettingsInput | null {
  const original = toForm(current);
  const out: Record<string, unknown> = { enabled_formats: formats };
  for (const f of FIELDS) {
    const text = (form[f.key] ?? "").trim().replace(",", ".");
    if (text === original[f.key]) out[f.key] = current[f.key];
    else if (text === "") { if (!f.optional) return null; out[f.key] = null; }
    else {
      const n = Number(text);
      if (!Number.isFinite(n) || n < 0) return null;
      out[f.key] = f.unit === 1 ? n : Math.round(n * f.unit);
    }
  }
  return out as unknown as StorageSettingsInput;
}

export function FileSettings() {
  const [current, setCurrent] = useState<StorageSettings | null>(null);
  const [form, setForm] = useState<Record<string, string>>({});
  const [formats, setFormats] = useState<string[]>([]);
  const [message, setMessage] = useState<{ error: boolean; text: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const show = (s: StorageSettings) => { setCurrent(s); setForm(toForm(s)); setFormats(s.enabled_formats); };
  useEffect(() => { admin.storageSettings().then(show).catch((e) => setMessage({ error: true, text: (e as Error).message })); }, []);
  const save = async () => {
    if (!current) return;
    const next = toSettings(current, form, formats);
    if (!next) { setMessage({ error: true, text: t("files.invalid") }); return; }
    setSaving(true); setMessage(null);
    try {
      show(await admin.saveStorageSettings(next));
      setMessage({ error: false, text: t("files.saved") });
    } catch (e) { setMessage({ error: true, text: (e as Error).message }); } finally { setSaving(false); }
  };
  return (
    <section className="card" data-testid="file-settings">
      <div className="card-head"><h2>{t("files.title")}</h2></div>
      <p className="muted">{t("files.help")}</p>
      {message && <div className={`banner ${message.error ? "error" : ""}`} role="status" data-testid="file-settings-message">{message.text}</div>}
      {current && (
        <>
          <div className="stats">
            {FIELDS.map((f) => (
              <label key={f.key} className="stat">
                <span className="muted">{t(f.label)}</span>
                <input inputMode="decimal" value={form[f.key] ?? ""} placeholder={f.optional ? t("files.noLimit") : undefined}
                       data-testid={`files-${f.key}`} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
              </label>
            ))}
          </div>
          <fieldset>
            <legend>{t("files.formats")}</legend>
            {current.formats.map((f) => (
              <label key={f.format}>
                <input type="checkbox" checked={formats.includes(f.format)} data-testid={`files-format-${f.format}`}
                       onChange={(e) => setFormats(e.target.checked ? [...formats, f.format] : formats.filter((x) => x !== f.format))} /> {f.label}{" "}
              </label>
            ))}
          </fieldset>
          <button type="button" className="btn" disabled={saving || !formats.length} onClick={() => void save()} data-testid="files-save">{t("files.save")}</button>
          <p className="muted" data-testid="files-revision">{t("files.revision", { n: current.revision })}</p>
        </>
      )}
    </section>
  );
}
