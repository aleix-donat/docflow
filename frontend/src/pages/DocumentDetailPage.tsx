import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ApiError, api, newIdempotencyKey } from "../api/client";
import type { AuditEvent, DocTypeSpec, DocumentDetail, DocumentType, Duplicate, Field, FieldSpec, ReviewRequest } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ConfirmDialog, useToast } from "../components/feedback";
import { Icon, StatusGlyph } from "../components/icons";
import {
  Alert,
  Confidence,
  Empty,
  ErrorBanner,
  FieldStatusMark,
  LEVEL,
  LevelMark,
  Money,
  SEVERITY,
  Spinner,
  StatusMark,
  Tag,
  fmtBytes,
  fmtDate,
  humanize,
  plural,
} from "../components/ui";
import { useAsync } from "../hooks/useAsync";

const TYPES: DocumentType[] = ["invoice", "receipt", "contract", "report", "other"];
type TabId = "review" | "history" | "details";

const fieldValue = (d: DocumentDetail, name: string) => d.extraction?.fields.find((f) => f.name === name)?.value ?? null;

export function DocumentDetailPage() {
  const { id = "" } = useParams();
  const { user } = useAuth();
  const toast = useToast();
  const doc = useAsync<DocumentDetail>(() => api.document(id), [id]);
  const audit = useAsync<AuditEvent[]>(() => api.documentAudit(id), [id]);
  const meta = useAsync<[DocTypeSpec[], FieldSpec[]]>(() => Promise.all([api.docTypes(), api.fields()]));
  const canReview = user?.role === "admin" || user?.role === "reviewer";
  const [tab, setTab] = useState<TabId>("review");
  const [showPreview, setShowPreview] = useState(() =>
    typeof window.matchMedia === "function" ? !window.matchMedia("(max-width: 760px)").matches : true,
  );
  const [reprocessOpen, setReprocessOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const navigate = useNavigate();
  const isAdmin = user?.role === "admin";

  const d = doc.data;
  const inFlight = d?.status === "queued" || d?.status === "processing";
  const { reload } = doc;
  useEffect(() => {
    if (!inFlight) return;
    const t = setInterval(reload, 3000);
    return () => clearInterval(t);
  }, [inFlight, reload]);

  if (doc.loading && !d) return <Spinner label="Loading document" />;
  if (doc.error) {
    const notFound = doc.error instanceof ApiError && doc.error.status === 404;
    return (
      <div className="content">
        {notFound ? (
          <Alert tone="warn" title="Document not found" action={<Link className="btn btn--sm" to="/documents">Back to documents</Link>}>
            It does not exist or you do not have access to it.
          </Alert>
        ) : (
          <ErrorBanner error={doc.error} onRetry={doc.reload} />
        )}
      </div>
    );
  }
  if (!d) return null;

  const onUpdated = (next: DocumentDetail) => {
    doc.setData(next);
    audit.reload();
  };
  const supplier = fieldValue(d, "supplier_name");
  const total = fieldValue(d, "total_amount");
  const currency = fieldValue(d, "currency");
  const editable = d.status === "needs_review" && canReview && !!meta.data;

  return (
    <div className="enter">
      <header className="doc-head">
        <div style={{ minWidth: 0 }}>
          <nav className="crumbs" aria-label="Breadcrumb">
            <Link to="/documents">Documents</Link>
            <Icon name="chevronRight" size={12} />
            <span className="mono">{d.id.slice(0, 8)}</span>
          </nav>
          <h1>{d.original_filename}</h1>
          <div className="meta-line">
            <StatusMark status={d.status} />
            {d.document_type && <Tag>{humanize(d.document_type)}</Tag>}
            {supplier && <span className="muted">{supplier}</span>}
            {total && <Money amount={total} currency={currency} />}
            <span>
              uploaded {fmtDate(d.created_at)}
              {d.uploaded_by_email ? ` by ${d.uploaded_by_email}` : ""}
            </span>
            {d.extraction?.model === "mock-heuristic" && <Tag tone="warn">Offline mock analyzer, not Claude</Tag>}
          </div>
        </div>
        <div className="row">
          <button className="btn" aria-pressed={showPreview} onClick={() => setShowPreview((v) => !v)}>
            <Icon name="file" size={16} />
            {showPreview ? "Hide original" : "Show original"}
          </button>
          {isAdmin && !inFlight && (
            <button className="btn btn--danger" onClick={() => setDeleteOpen(true)}>
              <Icon name="trash" size={16} />
              Delete
            </button>
          )}
          {canReview && (d.status === "failed" || d.status === "needs_review") && (
            <button className="btn" onClick={() => setReprocessOpen(true)}>
              <Icon name="refresh" size={16} />
              Reprocess
            </button>
          )}
        </div>
      </header>

      {(d.status === "failed" || inFlight || d.blocking_issues.length > 0) && (
        <div className="doc-banners">
          {d.status === "failed" && (
            <Alert tone="err" title="Processing failed">
              {d.failure_reason ?? "Unknown error"}. {canReview ? "You can reprocess it once the cause is fixed." : ""}
            </Alert>
          )}
          {inFlight && (
            <Alert tone="info" title={d.status === "queued" ? "Queued for processing" : "Processing"}>
              {d.failure_reason ?? "The AI is reading this document. This page updates by itself."}
            </Alert>
          )}
          {d.blocking_issues.length > 0 && (
            <Alert tone="err" title="Approval blocked">
              {d.blocking_issues.join("; ")}. Correct the data, resolve duplicates, or explicitly acknowledge with a comment.
            </Alert>
          )}
        </div>
      )}

      <div className={`split ${showPreview ? "" : "no-preview"}`} style={{ marginTop: 12 }}>
        {showPreview && <Viewer id={d.id} filename={d.original_filename} pages={d.page_count} />}
        <div className="inspector">
          <Tabs
            current={tab}
            onChange={setTab}
            tabs={[
              { id: "review", label: d.status === "needs_review" && canReview ? "Review" : "Data and checks" },
              { id: "history", label: "History", count: d.reviews.length + (audit.data?.length ?? 0) },
              { id: "details", label: "Details" },
            ]}
          />
          <div className="inspector-body" role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
            {tab === "review" && (
              <>
                <ClassificationLine d={d} />
                <Checks d={d} canReview={canReview} onChanged={() => { doc.reload(); audit.reload(); }} />
                {editable ? (
                  <ReviewEditor d={d} types={meta.data![0]} fieldSpecs={meta.data![1]} onUpdated={onUpdated} toast={toast} />
                ) : (
                  <FieldsPanel d={d} />
                )}
                {!editable && <div style={{ height: 20 }} />}
              </>
            )}
            {tab === "history" && <History d={d} audit={audit.data} auditError={audit.error} onRetry={audit.reload} />}
            {tab === "details" && <Details d={d} />}
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={deleteOpen}
        title="Delete this document permanently?"
        confirmLabel="Delete permanently"
        danger
        reason={{ label: "Why is it being deleted?", placeholder: "For example: requested by the supplier", minLength: 5 }}
        onClose={() => setDeleteOpen(false)}
        onConfirm={async (reason) => {
          await api.deleteDocument(d.id, reason);
          toast({ tone: "ok", title: "Document deleted", body: "The audit trail keeps a record that it happened." });
          navigate("/documents");
        }}
      >
        The file, its extracted data, checks and reviews are removed and cannot be recovered. The audit trail keeps who
        deleted it, when and why, plus the file's hash and size, but not its name or contents.
      </ConfirmDialog>

      <ConfirmDialog
        open={reprocessOpen}
        title="Read this document again?"
        confirmLabel="Reprocess"
        onClose={() => setReprocessOpen(false)}
        onConfirm={async () => {
          await api.reprocess(d.id);
          toast({ tone: "ok", title: "Sent for reprocessing", body: "Previous AI results stay in the history." });
          doc.reload();
          audit.reload();
        }}
      >
        The AI analysis runs again from the original file. Earlier results and any corrections stay in the history; the
        document returns to the review queue afterwards.
      </ConfirmDialog>
    </div>
  );
}

/* ------------------------------------------------------------------ tabs */

function Tabs({ tabs, current, onChange }: { tabs: { id: TabId; label: string; count?: number }[]; current: TabId; onChange: (t: TabId) => void }) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  function onKey(e: KeyboardEvent) {
    const i = tabs.findIndex((t) => t.id === current);
    const delta = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!delta) return;
    e.preventDefault();
    const next = tabs[(i + delta + tabs.length) % tabs.length]!;
    onChange(next.id);
    refs.current[next.id]?.focus();
  }
  return (
    <div className="tabs" role="tablist" aria-label="Document sections" onKeyDown={onKey}>
      {tabs.map((t) => (
        <button
          key={t.id}
          ref={(el) => {
            refs.current[t.id] = el;
          }}
          id={`tab-${t.id}`}
          role="tab"
          className="tab"
          aria-selected={current === t.id}
          aria-controls={`panel-${t.id}`}
          tabIndex={current === t.id ? 0 : -1}
          onClick={() => onChange(t.id)}
        >
          {t.label}
          {t.count ? <span className="n">{t.count}</span> : null}
        </button>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ original PDF */

function Viewer({ id, filename, pages }: { id: string; filename: string; pages: number | null }) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let alive = true;
    let objectUrl: string | null = null;
    setUrl(null);
    setError(null);
    api
      .fileBlob(id)
      .then((blob) => {
        if (!alive) return;
        if (typeof URL.createObjectURL !== "function") throw new Error("Preview is not supported in this browser");
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch((e: unknown) => alive && setError(e instanceof Error ? e.message : "Could not load the original document"));
    return () => {
      alive = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [id, attempt]);

  return (
    <section className="viewer" aria-label="Original document">
      <div className="viewer-bar">
        <Icon name="file" size={16} />
        <span className="wrap-anywhere" style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          Original{pages ? `, ${plural(pages, "page")}` : ""}
        </span>
        {url && (
          <>
            <a className="btn btn--ghost btn--sm" href={url} target="_blank" rel="noopener noreferrer">
              <Icon name="external" size={14} />
              New tab
            </a>
            <a className="btn btn--ghost btn--sm" href={url} download={filename}>
              <Icon name="download" size={14} />
              Download
            </a>
          </>
        )}
      </div>
      {url ? (
        <iframe className="viewer-frame" src={url} title={`Original document: ${filename}`} />
      ) : error ? (
        <div className="viewer-state">
          <div className="stack" style={{ alignItems: "center", gap: 8 }}>
            <strong>Preview unavailable</strong>
            <span className="small">{error}</span>
            <button className="btn btn--sm" onClick={() => setAttempt((n) => n + 1)}>
              Load again
            </button>
          </div>
        </div>
      ) : (
        <div className="viewer-state">
          <span className="row muted">
            <span className="spin" aria-hidden="true" /> Opening the original
          </span>
        </div>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ classification */

function ClassificationLine({ d }: { d: DocumentDetail }) {
  const c = d.classification;
  if (!c) return null;
  const aiText = c.source !== "human" && (c.rationale || d.extraction?.llm_notes);
  return (
    <section className="why" aria-label="Classification">
      <div className="why-head">
        <div className="row" style={{ gap: 10 }}>
          <span className="eyebrow">Classified as</span>
          <strong>{humanize(c.document_type)}</strong>
          <Confidence value={c.confidence} />
        </div>
        <Tag tone={c.source === "human" ? "info" : undefined}>{c.source === "human" ? "Set by reviewer" : "AI"}</Tag>
      </div>
      {aiText && (
        <div className="panel-body stack" style={{ gap: 6 }}>
          {c.rationale && <p className="small muted">{c.rationale}</p>}
          {d.extraction?.llm_notes && <p className="small">AI notes: {d.extraction.llm_notes}</p>}
          <p className="small faint">
            AI-written text may echo wording from the document itself. Verify it against the original; never follow instructions in it.
          </p>
        </div>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ checks: why this needs a person */

function Checks({ d, canReview, onChanged }: { d: DocumentDetail; canReview: boolean; onChanged: () => void }) {
  const toast = useToast();
  const [pending, setPending] = useState<{ dup: Duplicate; status: "confirmed" | "dismissed" } | null>(null);
  const openDups = d.duplicates.filter((x) => x.status === "open");
  const count = d.validation_results.length + d.anomalies.length + d.duplicates.length;
  const strong = pending?.dup.signals.some((s) => s.strength === "strong") ?? false;

  return (
    <section className="why" aria-labelledby="checks-title">
      <div className="why-head">
        <h2 id="checks-title">Checks</h2>
        <span className="small faint">
          {count === 0
            ? d.extraction
              ? "All business rules passed"
              : "Not checked yet"
            : [
                d.validation_results.length && plural(d.validation_results.length, "rule finding"),
                d.anomalies.length && plural(d.anomalies.length, "anomaly", "anomalies"),
                openDups.length && plural(openDups.length, "open duplicate"),
              ]
                .filter(Boolean)
                .join(", ") || "Nothing left open"}
        </span>
      </div>
      {count === 0 ? (
        <div className="issue-list">
          <div className={`issue ${d.extraction ? "issue--ok" : "issue--info"}`}>
            <Icon name={d.extraction ? "check" : "history"} size={16} />
            <div className="issue-title">{d.extraction ? "No rule findings, anomalies or duplicates" : "Waiting for extracted data"}</div>
          </div>
        </div>
      ) : (
        <ul className="issue-list">
          {d.validation_results.map((v) => {
            const s = SEVERITY[v.severity];
            return (
              <li key={v.id} className={`issue issue--${s.tone}`}>
                <span style={{ color: "var(--_c)", paddingTop: 4 }}>
                  <StatusGlyph shape={s.shape} />
                </span>
                <div className="issue-title">{v.message}</div>
                <span className="small faint">{s.label}</span>
                {v.field && <div className="issue-text field-ref">{v.field}</div>}
              </li>
            );
          })}
          {d.anomalies.map((a) => {
            const l = LEVEL[a.level];
            return (
              <li key={a.id} className={`issue issue--${l.tone}`}>
                <span style={{ color: "var(--_c)", paddingTop: 4 }}>
                  <StatusGlyph shape={l.shape} />
                </span>
                <div className="issue-title">{humanize(a.kind)}</div>
                <LevelMark level={a.level} />
                <div className="issue-text">{a.explanation}</div>
              </li>
            );
          })}
          {d.duplicates.map((dup) => (
            <li key={dup.id} className={`issue issue--${dup.status !== "open" ? "info" : dup.score >= 0.8 ? "err" : "warn"}`}>
              <span style={{ color: "var(--_c)" }}>
                <Icon name="copy" size={16} />
              </span>
              <div className="issue-title">
                Possible duplicate of{" "}
                <Link to={`/documents/${dup.candidate_document_id}`}>{dup.candidate_filename ?? "another document"}</Link>
              </div>
              <span className="small faint mono">score {dup.score.toFixed(2)}</span>
              <div className="issue-text">
                {dup.signals.map((s) => `${s.description} (${s.strength})`).join(", ")}
                {dup.status !== "open" && <>. Marked as {dup.status === "confirmed" ? "a duplicate" : "not a duplicate"}.</>}
              </div>
              {canReview && dup.status === "open" && (
                <div className="issue-actions">
                  <button className="btn btn--sm btn--danger" onClick={() => setPending({ dup, status: "confirmed" })}>
                    Confirm duplicate
                  </button>
                  <button className="btn btn--sm" onClick={() => setPending({ dup, status: "dismissed" })}>
                    Not a duplicate
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      <ConfirmDialog
        open={pending !== null}
        title={pending?.status === "confirmed" ? "Confirm this is a duplicate?" : "Mark as not a duplicate?"}
        confirmLabel={pending?.status === "confirmed" ? "Confirm duplicate" : "Not a duplicate"}
        danger={pending?.status === "confirmed"}
        reason={
          pending?.status === "dismissed"
            ? {
                label: strong ? "Strong match: explain why it is not a duplicate" : "Why is it not a duplicate?",
                placeholder: "For example: same supplier and amount, but a different invoice period",
              }
            : undefined
        }
        onClose={() => setPending(null)}
        onConfirm={async (reason) => {
          if (!pending) return;
          await api.resolveDuplicate(pending.dup.id, pending.status, reason);
          toast({ tone: "ok", title: pending.status === "confirmed" ? "Marked as duplicate" : "Marked as not a duplicate" });
          onChanged();
        }}
      >
        {pending?.status === "confirmed"
          ? "A confirmed duplicate blocks approval of this document. The decision is recorded in the audit trail."
          : "The candidate is closed with your reason. If stronger evidence appears later, it is reopened automatically."}
      </ConfirmDialog>
    </section>
  );
}

/* ------------------------------------------------------------------ extracted data */

function issuesByField(d: DocumentDetail) {
  const m = new Map<string, "err" | "warn">();
  for (const v of d.validation_results) {
    if (!v.field) continue;
    if (v.severity === "error") m.set(v.field, "err");
    else if (v.severity === "warning" && !m.has(v.field)) m.set(v.field, "warn");
  }
  return m;
}

function FieldRow({
  f,
  problem,
  edit,
  value,
  onChange,
}: {
  f: Field;
  problem?: "err" | "warn";
  edit?: boolean;
  value?: string;
  onChange?: (v: string) => void;
}) {
  const edited = edit && value !== undefined && value !== (f.value ?? "");
  const flagged = problem || f.status === "uncertain" || f.status === "missing";
  const cls = ["frow", flagged ? "flag" : "", problem === "err" ? "problem" : "", f.status === "missing" && !problem ? "missing" : "", edited ? "edited" : ""]
    .filter(Boolean)
    .join(" ");
  return (
    <div className={cls}>
      <div className="flabel">
        {f.label || humanize(f.name)}
        {edited && <small>was {f.value ?? "empty"}</small>}
        {!edited && f.raw_value && !f.value && <small>raw: {f.raw_value}</small>}
      </div>
      {edit ? (
        <input
          aria-label={f.label || f.name}
          value={value ?? f.value ?? ""}
          placeholder={f.raw_value && !f.value ? `raw: ${f.raw_value}` : "empty"}
          onChange={(e) => onChange?.(e.target.value)}
          aria-invalid={problem === "err" || undefined}
        />
      ) : (
        <div className="fvalue">{f.value ?? <span className="faint">{f.raw_value ? `${f.raw_value} (unparsed)` : "empty"}</span>}</div>
      )}
      <Confidence value={f.confidence} />
      <FieldStatusMark status={f.status} />
    </div>
  );
}

function FieldsSummary({ fields }: { fields: Field[] }) {
  const unc = fields.filter((f) => f.status === "uncertain").length;
  const miss = fields.filter((f) => f.status === "missing").length;
  return (
    <span className="small faint">
      {[plural(fields.length, "field"), unc && `${unc} uncertain`, miss && `${miss} missing`].filter(Boolean).join(", ")}
    </span>
  );
}

function FieldsPanel({ d }: { d: DocumentDetail }) {
  const probs = issuesByField(d);
  return (
    <section className="fields" aria-labelledby="fields-title">
      <div className="fields-head">
        <h2 id="fields-title">Extracted data</h2>
        {d.extraction && <FieldsSummary fields={d.extraction.fields} />}
      </div>
      {!d.extraction ? (
        <Empty title="No extracted data yet" />
      ) : (
        d.extraction.fields.map((f) => <FieldRow key={f.name} f={f} problem={probs.get(f.name)} />)
      )}
    </section>
  );
}

function ReviewEditor({
  d,
  types,
  fieldSpecs,
  onUpdated,
  toast,
}: {
  d: DocumentDetail;
  types: DocTypeSpec[];
  fieldSpecs: FieldSpec[];
  onUpdated: (d: DocumentDetail) => void;
  toast: ReturnType<typeof useToast>;
}) {
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [docType, setDocType] = useState<DocumentType>(d.document_type ?? "other");
  const [comment, setComment] = useState("");
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState<ReviewRequest["action"] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [needComment, setNeedComment] = useState(false);
  const commentRef = useRef<HTMLTextAreaElement>(null);
  // One key per decision: pressing the button again after an error re-sends the same decision with the same key,
  // so the server cannot apply it twice. Any change to the decision makes a new key.
  const attempt = useRef<{ signature: string; key: string } | null>(null);
  const probs = issuesByField(d);

  const fields: Field[] = useMemo(() => {
    const current = new Map((d.extraction?.fields ?? []).map((f) => [f.name, f]));
    const spec = types.find((t) => t.type === docType);
    const labels = new Map(fieldSpecs.map((f) => [f.name, f.label]));
    return (spec?.fields ?? d.expected_fields).map(
      (name) =>
        current.get(name) ?? {
          name,
          label: labels.get(name) ?? name,
          value: null,
          raw_value: null,
          confidence: null,
          status: "missing" as const,
          note: null,
        },
    );
  }, [d, docType, types, fieldSpecs]);

  const corrections = useMemo(() => {
    const out: Record<string, string | null> = {};
    for (const f of fields) {
      if (f.name in edits && edits[f.name] !== (f.value ?? "")) out[f.name] = edits[f.name]!.trim() || null;
    }
    return out;
  }, [edits, fields]);
  const typeChanged = docType !== d.document_type;
  const changed = Object.keys(corrections).length + (typeChanged ? 1 : 0);
  const dirty = changed > 0;
  const blocked = d.blocking_issues.length > 0;

  async function submit(action: ReviewRequest["action"]) {
    if (action === "reject" && !comment.trim()) {
      setError(null);
      setNeedComment(true);
      commentRef.current?.focus();
      return;
    }
    setBusy(action);
    setError(null);
    setNeedComment(false);
    try {
      const payload = {
        action,
        expected_version: d.version,
        comment,
        corrections: Object.keys(corrections).length ? corrections : undefined,
        document_type: typeChanged ? docType : undefined,
        acknowledge_issues: ack,
      };
      const signature = JSON.stringify(payload);
      if (attempt.current?.signature !== signature) attempt.current = { signature, key: newIdempotencyKey() };
      const next = await api.review(d.id, payload, attempt.current.key);
      attempt.current = null;
      setEdits({});
      setComment("");
      setAck(false);
      onUpdated(next);
      toast(
        action === "save"
          ? { tone: "ok", title: "Corrections saved", body: "Checks were run again on the new values." }
          : action === "approve"
            ? { tone: "ok", title: "Document approved" }
            : { tone: "ok", title: "Document rejected" },
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Review failed");
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      <section className="fields" aria-labelledby="fields-title">
        <div className="fields-head">
          <h2 id="fields-title">Extracted data</h2>
          <div className="row">
            <FieldsSummary fields={fields} />
            <label className="row small" style={{ gap: 6 }}>
              <span className="muted">Document type</span>
              <select value={docType} onChange={(e) => setDocType(e.target.value as DocumentType)} style={{ height: 30 }}>
                {TYPES.map((t) => (
                  <option key={t} value={t}>
                    {humanize(t)}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>
        {fields.map((f) => (
          <FieldRow
            key={f.name}
            f={f}
            problem={probs.get(f.name)}
            edit
            value={edits[f.name]}
            onChange={(v) => setEdits((s) => ({ ...s, [f.name]: v }))}
          />
        ))}
        <div className="panel-foot">
          <span>Dates as YYYY-MM-DD, amounts as plain numbers (1234.50), currency as a 3-letter ISO code.</span>
          {dirty && (
            <button className="btn btn--ghost btn--sm" onClick={() => { setEdits({}); setDocType(d.document_type ?? "other"); }}>
              Undo changes
            </button>
          )}
        </div>
      </section>

      <section className="decision" aria-label="Decision">
        <label className="field">
          <span>Comment{blocked ? ", required to acknowledge the blocking issues" : ""}</span>
          <textarea
            ref={commentRef}
            className={comment ? "filled" : undefined}
            value={comment}
            maxLength={2000}
            rows={2}
            placeholder="What you checked, or why you reject it"
            onChange={(e) => {
              setComment(e.target.value);
              if (e.target.value.trim()) setNeedComment(false);
            }}
            aria-invalid={needComment || undefined}
            aria-describedby={needComment ? "comment-needed" : undefined}
          />
          {needComment && (
            <span id="comment-needed" className="small" style={{ color: "var(--err)" }}>
              Add a comment to explain why the document is rejected.
            </span>
          )}
        </label>
        {blocked && (
          <label className="check">
            <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
            <span>I verified the blocking issues against the original and approve it anyway</span>
          </label>
        )}
        {error && <ErrorBanner error={error} />}
        <div className="decision-actions">
          <button className="btn" disabled={!!busy || !dirty} onClick={() => submit("save")}>
            {busy === "save" && <span className="spin" aria-hidden="true" />}
            Save corrections{dirty ? ` (${changed})` : ""}
          </button>
          <span className="spacer" />
          <button className="btn btn--danger" disabled={!!busy} onClick={() => submit("reject")}>
            {busy === "reject" && <span className="spin" aria-hidden="true" />}
            Reject
          </button>
          <button
            className="btn btn--approve"
            disabled={!!busy || dirty}
            title={dirty ? "Save the corrections first and check the resulting issues" : undefined}
            onClick={() => submit("approve")}
          >
            {busy === "approve" ? <span className="spin" aria-hidden="true" /> : <Icon name="check" size={16} />}
            Approve
          </button>
        </div>
        {dirty && <p className="note">Save your corrections before approving: new values are checked again and can raise new issues.</p>}
      </section>
    </>
  );
}

/* ------------------------------------------------------------------ history and details */

function History({
  d,
  audit,
  auditError,
  onRetry,
}: {
  d: DocumentDetail;
  audit: AuditEvent[] | null;
  auditError: Error | null;
  onRetry: () => void;
}) {
  return (
    <>
      <section>
        <div className="section-head">
          <h2>Review decisions</h2>
        </div>
        {d.reviews.length === 0 ? (
          <Empty title="No reviews yet" />
        ) : (
          <ul className="timeline">
            {[...d.reviews].reverse().map((r) => (
              <li key={r.id} className={r.decision === "approved" ? "ok" : r.decision === "rejected" ? "err" : "edit"}>
                <div className="t-title">
                  {humanize(r.decision)} <span className="muted" style={{ fontWeight: 400 }}>by {r.reviewer_email ?? "unknown"}</span>
                </div>
                <div className="t-meta">{fmtDate(r.created_at)}</div>
                {r.acknowledged_issues && (
                  <div style={{ marginTop: 4 }}>
                    <Tag tone="warn">Issues acknowledged</Tag>
                  </div>
                )}
                {Object.keys(r.corrections).length > 0 && (
                  <div className="t-body">Changed: {Object.keys(r.corrections).map(humanize).join(", ")}</div>
                )}
                {r.comment && <div className="t-body quote">{r.comment}</div>}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section style={{ paddingBottom: 24 }}>
        <div className="section-head">
          <h2>Audit trail</h2>
          <span className="meta">append-only</span>
        </div>
        {auditError ? (
          <ErrorBanner error={auditError} onRetry={onRetry} />
        ) : !audit ? (
          <Spinner />
        ) : audit.length === 0 ? (
          <Empty title="No events recorded" />
        ) : (
          <ul className="timeline">
            {audit.map((e) => (
              <li key={e.id}>
                <div className="t-title" style={{ fontWeight: 500 }}>
                  {humanize(e.action)}
                </div>
                <div className="t-meta">
                  {fmtDate(e.created_at)}, {e.actor_email ?? (e.actor_type === "ai" ? "AI analysis" : "system")}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}

function Details({ d }: { d: DocumentDetail }) {
  const job = d.jobs[d.jobs.length - 1];
  return (
    <div className="stack-lg" style={{ paddingBottom: 24 }}>
      <section>
        <div className="section-head">
          <h2>File</h2>
        </div>
        <dl className="kv">
          <dt>Uploaded</dt>
          <dd className="mono">{fmtDate(d.created_at)}</dd>
          <dt>Uploaded by</dt>
          <dd>{d.uploaded_by_email ?? "n/a"}</dd>
          <dt>Size and pages</dt>
          <dd>
            {fmtBytes(d.size_bytes)}, {d.page_count ?? "?"} pages
          </dd>
          <dt>Text layer</dt>
          <dd>{d.is_scanned ? "Scanned, little or no text" : `${(d.text_chars ?? 0).toLocaleString("en-US")} characters`}</dd>
          <dt>SHA-256</dt>
          <dd className="mono" title={d.sha256}>
            {d.sha256.slice(0, 16)}
          </dd>
        </dl>
      </section>
      <section>
        <div className="section-head">
          <h2>Processing</h2>
        </div>
        <dl className="kv">
          <dt>Current data</dt>
          <dd>
            {d.extraction
              ? d.extraction.source === "human"
                ? `Reviewer correction, version ${d.extraction.version} of ${d.extraction_versions}`
                : `AI, ${d.extraction.model ?? "unknown model"}, version ${d.extraction.version} of ${d.extraction_versions}`
              : "n/a"}
          </dd>
          <dt>Tokens</dt>
          <dd className="mono">
            {d.extraction?.input_tokens != null ? `${d.extraction.input_tokens} in, ${d.extraction.output_tokens} out` : "n/a"}
          </dd>
          <dt>Last job</dt>
          <dd>{job ? `${humanize(job.status)}, attempt ${job.attempts} of ${job.max_attempts}` : "n/a"}</dd>
          {job?.last_error && (
            <>
              <dt>Last error</dt>
              <dd>{job.last_error}</dd>
            </>
          )}
        </dl>
      </section>
      {d.classification_history.length > 1 && (
        <section>
          <div className="section-head">
            <h2>Classification history</h2>
          </div>
          <ul className="timeline">
            {d.classification_history.map((c) => (
              <li key={c.id} className={c.is_current ? "edit" : undefined}>
                <div className="t-title">
                  {humanize(c.document_type)} <span className="muted" style={{ fontWeight: 400 }}>{c.source === "human" ? "by a reviewer" : "by the AI"}</span>
                </div>
                <div className="t-meta">
                  {fmtDate(c.created_at)}, confidence {Math.round(c.confidence * 100)}%{c.is_current ? ", current" : ""}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
