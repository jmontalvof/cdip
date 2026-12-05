import { useState } from "react";
import { api, ApiError } from "../api";
import { t } from "../i18n";
import type { Session } from "../types";
import { Logo, Notice } from "./Shell";

export function Login({ onLogin }: { onLogin: (s: Session) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username || !password) { setError(t("login.missing")); return; }
    setBusy(true);
    setError(null);
    try {
      onLogin(await api.login(username.trim(), password));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("error.generic"));
    } finally {
      setBusy(false);
      setPassword("");
    }
  };
  return (
    <div className="login-wrap" data-testid="login">
      <form className="login-card" onSubmit={submit} noValidate>
        <div className="login-brand"><Logo /><div><strong>CDIP</strong><div className="muted">{t("app.subtitle")}</div></div></div>
        <h1>{t("login.title")}</h1>
        <p className="muted">{t("login.subtitle")}</p>
        <label>{t("login.username")}
          <input data-testid="login-username" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} maxLength={64} />
        </label>
        <label>{t("login.password")}
          <input data-testid="login-password" type="password" autoComplete="current-password" value={password}
                 onChange={(e) => setPassword(e.target.value)} maxLength={256} />
        </label>
        {error && <Notice kind="error" testId="login-error">{error}</Notice>}
        <button className="btn primary" type="submit" disabled={busy} data-testid="login-submit">{busy ? t("login.busy") : t("login.submit")}</button>
        <p className="muted small">{t("login.privacy")}</p>
      </form>
    </div>
  );
}
