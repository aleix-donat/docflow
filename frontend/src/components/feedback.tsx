import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { Icon } from "./icons";

/* ================================================================== toasts */

interface Toast {
  id: number;
  tone: "ok" | "err" | "info";
  title: string;
  body?: string;
}

const ToastContext = createContext<(t: Omit<Toast, "id">) => void>(() => {});

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const seq = useRef(0);
  const dismiss = useCallback((id: number) => setToasts((ts) => ts.filter((t) => t.id !== id)), []);
  const push = useCallback(
    (t: Omit<Toast, "id">) => {
      const id = ++seq.current;
      setToasts((ts) => [...ts.slice(-3), { ...t, id }]);
      // Errors stay until dismissed; confirmations fade on their own.
      if (t.tone !== "err") setTimeout(() => dismiss(id), 5000);
    },
    [dismiss],
  );
  return (
    <ToastContext.Provider value={push}>
      {children}
      <div className="toasts" aria-live="polite" aria-relevant="additions">
        {toasts.map((t) => (
          <div key={t.id} className={`toast toast--${t.tone}`} role={t.tone === "err" ? "alert" : "status"}>
            <Icon name={t.tone === "ok" ? "check" : t.tone === "err" ? "alert" : "info"} />
            <div className="toast-title">{t.title}</div>
            <button className="icon-btn" aria-label="Dismiss notification" onClick={() => dismiss(t.id)}>
              <Icon name="close" size={15} />
            </button>
            {t.body && <div className="toast-body">{t.body}</div>}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);

/* ================================================================== dialog */

/**
 * Modal built on the native <dialog>: focus trapping, Escape and the inert background come from the browser.
 * (jsdom has no showModal, so it falls back to the `open` attribute there.)
 */
export function Dialog({
  open,
  title,
  onClose,
  children,
  footer,
  wide,
}: {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (open && !el.open) {
      if (typeof el.showModal === "function") el.showModal();
      else el.setAttribute("open", "");
      // Start where the user has to act: the first text field, if the dialog asks for one.
      el.querySelector<HTMLElement>(".dialog-body textarea, .dialog-body input, .dialog-body select")?.focus();
    } else if (!open && el.open) {
      if (typeof el.close === "function") el.close();
      else el.removeAttribute("open");
    }
  }, [open]);
  if (!open) return null;
  return (
    <dialog
      ref={ref}
      className={`dialog ${wide ? "wide" : ""}`}
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => e.target === ref.current && onClose()}
    >
      <div className="dialog-head">
        <h2 id={titleId}>{title}</h2>
        <button className="icon-btn" aria-label="Close" onClick={onClose}>
          <Icon name="close" />
        </button>
      </div>
      <div className="dialog-body">{children}</div>
      {footer && <div className="dialog-foot">{footer}</div>}
    </dialog>
  );
}

/**
 * Confirmation with an optional mandatory reason. Resolves the action itself so the caller only supplies
 * `onConfirm` (which may throw: the message is shown in the dialog and it stays open).
 */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  danger,
  reason,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: string;
  children: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  reason?: { label: string; placeholder?: string; minLength?: number };
  onConfirm: (reason: string) => Promise<void> | void;
  onClose: () => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const reasonId = useId();
  useEffect(() => {
    if (open) {
      setText("");
      setError(null);
    }
  }, [open]);
  const missing = !!reason && text.trim().length < (reason.minLength ?? 1);
  const footer = useMemo(
    () => (
      <>
        <button className="btn btn--ghost" onClick={onClose} disabled={busy}>
          Cancel
        </button>
        <button
          className={`btn ${danger ? "btn--danger" : "btn--primary"}`}
          disabled={busy || missing}
          onClick={async () => {
            setBusy(true);
            setError(null);
            try {
              await onConfirm(text.trim());
              onClose();
            } catch (e) {
              setError(e instanceof Error ? e.message : "The action failed");
            } finally {
              setBusy(false);
            }
          }}
        >
          {busy && <span className="spin" aria-hidden="true" />}
          {confirmLabel}
        </button>
      </>
    ),
    [busy, confirmLabel, danger, missing, onClose, onConfirm, text],
  );
  return (
    <Dialog open={open} title={title} onClose={onClose} footer={footer}>
      <div className="muted">{children}</div>
      {reason && (
        <label className="field" htmlFor={reasonId}>
          <span>{reason.label}</span>
          <textarea
            id={reasonId}
            value={text}
            maxLength={2000}
            placeholder={reason.placeholder}
            onChange={(e) => setText(e.target.value)}
            autoFocus
          />
        </label>
      )}
      {error && (
        <div className="alert alert--err" role="alert">
          <Icon name="alert" />
          <div className="alert-title">Not done</div>
          <div className="alert-body">{error}</div>
        </div>
      )}
    </Dialog>
  );
}
