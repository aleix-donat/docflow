import { useEffect, useState, type FormEvent } from "react";
import { useAuth } from "../auth/AuthContext";
import { Dialog, useToast } from "./feedback";
import { ErrorBanner } from "./ui";

/** Same rule as the server (the server decides; this only gives the message before the request is sent). */
export function passwordProblem(password: string): string | null {
  if (password.length < 12) return "The new password needs at least 12 characters.";
  if (!/[a-z]/.test(password) || !/[A-Z]/.test(password) || !/[0-9]/.test(password)) {
    return "Use upper and lower case letters and at least one digit.";
  }
  return null;
}

/** Lets a signed-in person change their own password. Other devices are signed out by the server. */
export function ChangePasswordDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { changePassword } = useAuth();
  const toast = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) {
      setCurrent("");
      setNext("");
      setAgain("");
      setProblem(null);
      setError(null);
    }
  }, [open]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    // Validated here (not by the browser) so the messages are always in English.
    const found = !current ? "Enter your current password." : passwordProblem(next) ?? (next !== again ? "The two new passwords do not match." : null);
    setProblem(found);
    if (found) return;
    setBusy(true);
    setError(null);
    try {
      await changePassword(current, next);
      toast({ tone: "ok", title: "Password changed", body: "You were signed out on your other devices." });
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "The password could not be changed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      title="Change your password"
      onClose={onClose}
      footer={
        <>
          <button className="btn btn--ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button className="btn btn--primary" type="submit" form="change-password" disabled={busy}>
            {busy && <span className="spin" aria-hidden="true" />}
            Change password
          </button>
        </>
      }
    >
      <form id="change-password" className="stack" onSubmit={submit} noValidate>
        <label className="field">
          <span>Current password</span>
          <input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        </label>
        <label className="field">
          <span>New password</span>
          <input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
          <span className="hint">At least 12 characters, with upper and lower case and a digit.</span>
        </label>
        <label className="field">
          <span>Repeat the new password</span>
          <input type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
        </label>
        {problem && (
          <p className="field-error" role="alert">
            {problem}
          </p>
        )}
        {error && <ErrorBanner error={error} />}
      </form>
    </Dialog>
  );
}
