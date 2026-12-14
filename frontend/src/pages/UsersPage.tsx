import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { User } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ConfirmDialog, Dialog, useToast } from "../components/feedback";
import { Icon } from "../components/icons";
import { passwordProblem } from "../components/AccountDialog";
import { ErrorBanner, Mark, PageHead, SkeletonRows, Tag, plural } from "../components/ui";
import { useAsync } from "../hooks/useAsync";

const ROLE_HELP: Record<string, string> = {
  uploader: "Uploads documents and follows their status. Cannot review.",
  reviewer: "Corrects, approves and rejects documents. Cannot approve their own uploads.",
  admin: "Everything a reviewer can do, plus managing users.",
};
const EMPTY = { email: "", full_name: "", password: "", role: "reviewer" };

export function UsersPage() {
  const { user: me } = useAuth();
  const toast = useToast();
  const users = useAsync<User[]>(() => api.users());
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [deactivating, setDeactivating] = useState<User | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [resetting, setResetting] = useState<User | null>(null);
  const [newPassword, setNewPassword] = useState("");
  const [resetProblem, setResetProblem] = useState<string | null>(null);
  const [resetBusy, setResetBusy] = useState(false);
  const [resetError, setResetError] = useState<string | null>(null);

  async function create(e: FormEvent) {
    e.preventDefault();
    // Validated here (not by the browser) so the messages are always in English.
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email.trim())) {
      setProblem("Enter a valid email address.");
      return;
    }
    if (form.password.length < 12) {
      setProblem("The initial password needs at least 12 characters.");
      return;
    }
    setProblem(null);
    setBusy(true);
    setError(null);
    try {
      await api.createUser(form);
      toast({ tone: "ok", title: `Created ${form.email}`, body: "Share the initial password through a separate channel." });
      setForm(EMPTY);
      setAdding(false);
      users.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed");
    } finally {
      setBusy(false);
    }
  }

  async function reset(e: FormEvent) {
    e.preventDefault();
    if (!resetting) return;
    const found = passwordProblem(newPassword);
    setResetProblem(found);
    if (found) return;
    setResetBusy(true);
    setResetError(null);
    try {
      await api.resetPassword(resetting.id, newPassword);
      toast({
        tone: "ok",
        title: `Password reset for ${resetting.email}`,
        body: "Their sessions were ended. Share the new password through a separate channel.",
      });
      setResetting(null);
    } catch (err) {
      setResetError(err instanceof Error ? err.message : "The password could not be reset");
    } finally {
      setResetBusy(false);
    }
  }

  const active = users.data?.filter((u) => u.is_active).length ?? 0;

  return (
    <div className="stack-lg enter">
      <PageHead
        title="Users"
        lede="People in your organisation and what they are allowed to do."
        actions={
          <button className="btn btn--primary" onClick={() => {
              setProblem(null);
              setAdding(true);
            }}>
            <Icon name="plus" size={16} />
            Add user
          </button>
        }
      />
      <section className="panel" aria-labelledby="members-title">
        <div className="panel-head">
          <div className="row" style={{ gap: 10 }}>
            <h2 id="members-title">Members</h2>
            {users.data && <span className="meta">{plural(active, "active member")}</span>}
          </div>
        </div>
        {users.error ? (
          <div className="panel-body">
            <ErrorBanner error={users.error} onRetry={users.reload} />
          </div>
        ) : !users.data ? (
          <SkeletonRows rows={4} cols={4} />
        ) : (
          <div className="table-wrap">
            <table className="table stackable">
              <thead>
                <tr>
                  <th>Person</th>
                  <th>Role</th>
                  <th>Status</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {users.data.map((u) => (
                  <tr key={u.id}>
                    <td className="primary-cell">
                      <strong>{u.full_name || u.email}</strong>
                      {u.id === me?.id && <span className="faint small"> (you)</span>}
                      <span className="sub">{u.email}</span>
                    </td>
                    <td data-label="Role">
                      <Tag outline>{u.role}</Tag>
                    </td>
                    <td data-label="Status">
                      {u.is_active ? (
                        <Mark tone="ok" shape="disc">
                          Active
                        </Mark>
                      ) : (
                        <Mark tone="neutral" shape="square">
                          Deactivated
                        </Mark>
                      )}
                    </td>
                    <td style={{ textAlign: "right" }}>
                      {u.is_active && u.id !== me?.id && (
                        <div className="row" style={{ justifyContent: "flex-end" }}>
                          <button
                            className="btn btn--sm"
                            onClick={() => {
                              setNewPassword("");
                              setResetProblem(null);
                              setResetError(null);
                              setResetting(u);
                            }}
                          >
                            Reset password
                          </button>
                          <button className="btn btn--sm btn--danger" onClick={() => setDeactivating(u)}>
                            Deactivate
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <Dialog
        open={adding}
        title="Add a user"
        onClose={() => setAdding(false)}
        footer={
          <>
            <button className="btn btn--ghost" onClick={() => setAdding(false)} disabled={busy}>
              Cancel
            </button>
            <button className="btn btn--primary" type="submit" form="add-user" disabled={busy}>
              {busy && <span className="spin" aria-hidden="true" />}
              Create user
            </button>
          </>
        }
      >
        <form id="add-user" className="stack" onSubmit={create} noValidate>
          <label className="field">
            <span>Email</span>
            <input type="email" autoComplete="off" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
          </label>
          <label className="field">
            <span>Full name</span>
            <input value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
          </label>
          <label className="field">
            <span>Initial password</span>
            <input
              type="password"
              autoComplete="new-password"
              value={form.password}
              onChange={(e) => setForm({ ...form, password: e.target.value })}
            />
            <span className="hint">At least 12 characters, with upper and lower case and a digit.</span>
          </label>
          <label className="field">
            <span>Role</span>
            <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
              <option value="uploader">Uploader</option>
              <option value="reviewer">Reviewer</option>
              <option value="admin">Admin</option>
            </select>
            <span className="hint">{ROLE_HELP[form.role]}</span>
          </label>
          {problem && (
            <p className="field-error" role="alert">
              {problem}
            </p>
          )}
          {error && <ErrorBanner error={error} />}
        </form>
      </Dialog>

      <Dialog
        open={resetting !== null}
        title={`Reset the password for ${resetting?.email ?? ""}`}
        onClose={() => setResetting(null)}
        footer={
          <>
            <button className="btn btn--ghost" onClick={() => setResetting(null)} disabled={resetBusy}>
              Cancel
            </button>
            <button className="btn btn--primary" type="submit" form="reset-password" disabled={resetBusy}>
              {resetBusy && <span className="spin" aria-hidden="true" />}
              Reset password
            </button>
          </>
        }
      >
        <form id="reset-password" className="stack" onSubmit={reset} noValidate>
          <p className="muted">
            They are signed out everywhere and must use the new password. Share it through a separate channel.
          </p>
          <label className="field">
            <span>New password</span>
            <input type="password" autoComplete="new-password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
            <span className="hint">At least 12 characters, with upper and lower case and a digit.</span>
          </label>
          {resetProblem && (
            <p className="field-error" role="alert">
              {resetProblem}
            </p>
          )}
          {resetError && <ErrorBanner error={resetError} />}
        </form>
      </Dialog>

      <ConfirmDialog
        open={deactivating !== null}
        title={`Deactivate ${deactivating?.email ?? ""}?`}
        confirmLabel="Deactivate"
        danger
        onClose={() => setDeactivating(null)}
        onConfirm={async () => {
          if (!deactivating) return;
          await api.deactivateUser(deactivating.id);
          toast({ tone: "ok", title: `${deactivating.email} deactivated` });
          users.reload();
        }}
      >
        They can no longer sign in. Their past uploads, reviews and audit entries are kept.
      </ConfirmDialog>
    </div>
  );
}
