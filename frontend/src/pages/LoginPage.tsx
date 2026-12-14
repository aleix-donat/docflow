import { useState, type FormEvent } from "react";
import { Navigate } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { BrandMark } from "../components/icons";
import { Wordmark } from "../components/Layout";
import { ErrorBanner } from "../components/ui";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function LoginPage() {
  const { user, login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [fieldError, setFieldError] = useState<string | null>(null);

  if (user) return <Navigate to="/" replace />;

  async function submit(e: FormEvent) {
    e.preventDefault();
    // Validated here (not by the browser) so the messages are always in English.
    if (!EMAIL_RE.test(email.trim())) {
      setError(null);
      setFieldError("Enter a valid email address.");
      return;
    }
    if (!password) {
      setError(null);
      setFieldError("Enter your password.");
      return;
    }
    setFieldError(null);
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="signin">
      <aside className="signin-story">
        <div className="brand">
          <BrandMark />
          <Wordmark />
        </div>
        <div className="stack-lg">
          <p className="statement">
            Invoices, receipts and contracts, read by AI and <em>signed off by people.</em>
          </p>
          <ol className="flow">
            <li>
              <span>
                <b>Upload</b>PDFs are checked before anything reads them.
              </span>
            </li>
            <li>
              <span>
                <b>Read and check</b>Fields are extracted, totals and dates are tested, duplicates are flagged.
              </span>
            </li>
            <li>
              <span>
                <b>Decide</b>Nothing is approved until a reviewer has looked at it.
              </span>
            </li>
          </ol>
        </div>
        <p className="fine">Internal tool, authorised staff only. Every action is recorded.</p>
      </aside>
      <main className="signin-form-wrap">
        <form className="signin-form" onSubmit={submit} aria-label="Sign in" noValidate>
          <div>
            <h1>Sign in</h1>
            <p className="muted" style={{ marginTop: 6 }}>
              Use the account your administrator created for you.
            </p>
          </div>
          {error && <ErrorBanner error={error} />}
          {fieldError && (
            <p className="field-error" role="alert">
              {fieldError}
            </p>
          )}
          <label className="field">
            <span>Email</span>
            <input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label className="field">
            <span>Password</span>
            <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          <button className="btn btn--primary btn--block" type="submit" disabled={busy}>
            {busy && <span className="spin" aria-hidden="true" />}
            {busy ? "Signing in" : "Sign in"}
          </button>
        </form>
      </main>
    </div>
  );
}
