import type { ReactNode } from "react";
import type { AnomalyLevel, DocumentStatus, FieldStatus, Severity } from "../api/types";
import { Icon, StatusGlyph, type Glyph } from "./icons";

export type Tone = "ok" | "warn" | "err" | "info" | "neutral";

/* ------------------------------------------------------------------ status marks: shape + word */

export function Mark({ tone = "neutral", shape, children, title }: { tone?: Tone; shape: Glyph; children: ReactNode; title?: string }) {
  return (
    <span className={`mark mark--${tone}`} title={title}>
      <StatusGlyph shape={shape} />
      {children}
    </span>
  );
}

const STATUS: Record<DocumentStatus, { tone: Tone; shape: Glyph; label: string }> = {
  queued: { tone: "info", shape: "ring", label: "Queued" },
  processing: { tone: "info", shape: "ringPulse", label: "Processing" },
  needs_review: { tone: "warn", shape: "half", label: "Needs review" },
  approved: { tone: "ok", shape: "disc", label: "Approved" },
  rejected: { tone: "neutral", shape: "square", label: "Rejected" },
  failed: { tone: "err", shape: "diamond", label: "Failed" },
};
export const statusLabel = (s: DocumentStatus) => STATUS[s].label;
export const statusTone = (s: DocumentStatus) => STATUS[s].tone;

export function StatusMark({ status }: { status: DocumentStatus }) {
  const s = STATUS[status];
  return (
    <Mark tone={s.tone} shape={s.shape}>
      {s.label}
    </Mark>
  );
}

export const SEVERITY: Record<Severity, { tone: Tone; shape: Glyph; label: string }> = {
  error: { tone: "err", shape: "diamond", label: "Error" },
  warning: { tone: "warn", shape: "triangle", label: "Warning" },
  info: { tone: "info", shape: "ring", label: "Info" },
};

export function SeverityMark({ severity }: { severity: Severity }) {
  const s = SEVERITY[severity];
  return (
    <Mark tone={s.tone} shape={s.shape}>
      {s.label}
    </Mark>
  );
}

export const LEVEL: Record<AnomalyLevel, { tone: Tone; shape: Glyph; label: string }> = {
  high: { tone: "err", shape: "diamond", label: "High" },
  medium: { tone: "warn", shape: "triangle", label: "Medium" },
  low: { tone: "info", shape: "ring", label: "Low" },
};

export function LevelMark({ level }: { level: AnomalyLevel }) {
  const l = LEVEL[level];
  return (
    <Mark tone={l.tone} shape={l.shape}>
      {l.label}
    </Mark>
  );
}

const FIELD: Record<FieldStatus, { tone: Tone; shape: Glyph; label: string }> = {
  missing: { tone: "neutral", shape: "ring", label: "Missing" },
  uncertain: { tone: "warn", shape: "triangle", label: "Uncertain" },
  extracted: { tone: "neutral", shape: "dot", label: "Extracted" },
  corrected: { tone: "info", shape: "square", label: "Corrected" },
  validated: { tone: "ok", shape: "disc", label: "Validated" },
};

export function FieldStatusMark({ status }: { status: FieldStatus }) {
  const f = FIELD[status];
  return (
    <Mark tone={f.tone} shape={f.shape}>
      {f.label}
    </Mark>
  );
}

export function Tag({ tone, outline, children }: { tone?: Exclude<Tone, "neutral">; outline?: boolean; children: ReactNode }) {
  return <span className={`tag ${tone ? `tag--${tone}` : ""} ${outline ? "tag--outline" : ""}`}>{children}</span>;
}

/** Model confidence as five ticks plus the number, so it is readable at a glance and exactly. */
export function Confidence({ value }: { value: number | null }) {
  if (value === null || value === undefined) return <span className="faint small">n/a</span>;
  const pct = Math.round(value * 100);
  const on = Math.max(1, Math.round(value * 5));
  const cls = value < 0.6 ? "low" : value < 0.85 ? "mid" : "";
  return (
    <span className={`conf ${cls}`} title={`Model-reported confidence ${pct}%`}>
      <span className="conf-ticks" aria-hidden="true">
        {[0, 1, 2, 3, 4].map((i) => (
          <i key={i} className={i < on ? "on" : ""} />
        ))}
      </span>
      {pct}%
    </span>
  );
}

/* ------------------------------------------------------------------ surfaces */

export function Panel({
  title,
  meta,
  actions,
  children,
  bodyClass = "panel-body",
  id,
}: {
  title?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  bodyClass?: string;
  id?: string;
}) {
  return (
    <section className="panel" aria-labelledby={id && title ? `${id}-title` : undefined}>
      {(title || actions) && (
        <div className="panel-head">
          <div className="row" style={{ gap: 10 }}>
            {typeof title === "string" ? <h2 id={id ? `${id}-title` : undefined}>{title}</h2> : title}
            {meta && <span className="meta">{meta}</span>}
          </div>
          {actions && <div className="row">{actions}</div>}
        </div>
      )}
      <div className={bodyClass}>{children}</div>
    </section>
  );
}

export function SectionHead({ title, meta, children }: { title: string; meta?: ReactNode; children?: ReactNode }) {
  return (
    <div className="section-head">
      <h2>{title}</h2>
      <div className="row">
        {meta && <span className="meta">{meta}</span>}
        {children}
      </div>
    </div>
  );
}

export function PageHead({
  title,
  lede,
  crumbs,
  actions,
}: {
  title: ReactNode;
  lede?: ReactNode;
  crumbs?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="page-head">
      <div>
        {crumbs && <nav className="crumbs" aria-label="Breadcrumb">{crumbs}</nav>}
        <h1>{title}</h1>
        {lede && <p className="lede">{lede}</p>}
      </div>
      {actions && <div className="row">{actions}</div>}
    </header>
  );
}

/* ------------------------------------------------------------------ feedback states */

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div className="loading" role="status">
      <span className="spin" aria-hidden="true" />
      {label}
    </div>
  );
}

/** Table-shaped placeholder while the first page loads. */
export function SkeletonRows({ rows = 6, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div role="status" aria-label="Loading" style={{ padding: "6px 16px" }}>
      {Array.from({ length: rows }, (_, r) => (
        <div key={r} style={{ display: "grid", gridTemplateColumns: `2fr repeat(${cols - 1}, 1fr)`, gap: 24, padding: "14px 0", borderBottom: "1px solid var(--line)" }}>
          {Array.from({ length: cols }, (_, c) => (
            <span key={c} className="skeleton" style={{ width: `${c === 0 ? 70 : 40 + ((r * 7 + c * 13) % 45)}%` }} />
          ))}
        </div>
      ))}
    </div>
  );
}

export function ErrorBanner({ error, onRetry }: { error: Error | string; onRetry?: () => void }) {
  const msg = typeof error === "string" ? error : error.message;
  return (
    <div className="alert alert--err" role="alert">
      <Icon name="alert" />
      <div className="alert-title">Request failed</div>
      <div className="alert-body">{msg}</div>
      {onRetry && (
        <div className="alert-action">
          <button className="btn btn--sm" onClick={onRetry}>
            <Icon name="refresh" size={15} />
            Try again
          </button>
        </div>
      )}
    </div>
  );
}

export function Alert({
  tone,
  title,
  children,
  action,
}: {
  tone: "ok" | "warn" | "err" | "info";
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  const icon = tone === "ok" ? "check" : tone === "info" ? "info" : "alert";
  return (
    <div className={`alert alert--${tone}`} role={tone === "err" ? "alert" : "status"}>
      <Icon name={icon} />
      <div className="alert-title">{title}</div>
      {children && <div className="alert-body">{children}</div>}
      {action && <div className="alert-action">{action}</div>}
    </div>
  );
}

export function Empty({ title, children, action, center }: { title: string; children?: ReactNode; action?: ReactNode; center?: boolean }) {
  return (
    <div className={`empty ${center ? "center" : ""}`}>
      <div className="empty-title">{title}</div>
      {children && <div className="small">{children}</div>}
      {action}
    </div>
  );
}

/* ------------------------------------------------------------------ numbers and dates */

const amountFmt = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Amounts arrive as decimal strings and are shown exactly as stored (rounded to cents for display only). */
export function fmtAmount(amount: string | null | undefined): string | null {
  if (amount === null || amount === undefined || amount === "") return null;
  const n = Number(amount);
  return Number.isFinite(n) ? amountFmt.format(n) : amount;
}

export function Money({ amount, currency }: { amount: string | null | undefined; currency?: string | null }) {
  const v = fmtAmount(amount);
  if (v === null) return <span className="faint">n/a</span>;
  return (
    <span className="money">
      {v}
      {currency && <span className="ccy">{currency}</span>}
    </span>
  );
}

const p2 = (n: number) => String(n).padStart(2, "0");
/** Compact, sortable timestamps: 2026-12-11 14:05 */
export const fmtDate = (s: string) => {
  const d = new Date(s);
  return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
};
export const fmtDay = (s: string) => {
  const d = new Date(s);
  return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
};
export const fmtTime = (s: string) => {
  const d = new Date(s);
  return `${p2(d.getHours())}:${p2(d.getMinutes())}`;
};
/** "4 min", "3 h", "2 d": how long something has been waiting. */
export function fmtAge(s: string, now = Date.now()): string {
  const mins = Math.max(0, Math.round((now - new Date(s).getTime()) / 60000));
  if (mins < 60) return `${mins} min`;
  const h = Math.round(mins / 60);
  if (h < 48) return `${h} h`;
  return `${Math.round(h / 24)} d`;
}
export const fmtBytes = (n: number) => (n < 1024 * 1024 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`);
export const humanize = (s: string) => s.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
