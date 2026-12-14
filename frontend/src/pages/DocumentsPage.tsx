import { useEffect, useRef, useState, type DragEvent, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import type { DocumentPage, DocumentSort } from "../api/types";
import { useToast } from "../components/feedback";
import { Icon } from "../components/icons";
import {
  Empty,
  ErrorBanner,
  Money,
  PageHead,
  SkeletonRows,
  StatusMark,
  fmtBytes,
  fmtDate,
  humanize,
  plural,
  statusLabel,
} from "../components/ui";
import { useAsync } from "../hooks/useAsync";

const MAX_BYTES = 10 * 1024 * 1024;
const PAGE_SIZE = 20;
const STATUSES = ["needs_review", "queued", "processing", "approved", "rejected", "failed"] as const;
const TYPES = ["invoice", "receipt", "contract", "report", "other"] as const;
const SORTS: { value: DocumentSort; label: string }[] = [
  { value: "newest", label: "Newest first" },
  { value: "oldest", label: "Oldest first" },
  { value: "amount_desc", label: "Amount, high to low" },
  { value: "amount_asc", label: "Amount, low to high" },
  { value: "name", label: "File name A to Z" },
  { value: "status", label: "Status" },
];

interface UploadResult {
  name: string;
  ok: boolean;
  message: string;
  id?: string;
}

export function Uploader({ onUploaded }: { onUploaded: () => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<UploadResult[]>([]);
  const toast = useToast();

  async function uploadFiles(files: FileList | File[]) {
    setBusy(true);
    const out: UploadResult[] = [];
    for (const f of Array.from(files)) {
      // Client-side checks are for convenience only; the server re-validates everything.
      if (!f.name.toLowerCase().endsWith(".pdf")) {
        out.push({ name: f.name, ok: false, message: "Only PDF files are accepted" });
        continue;
      }
      if (f.size > MAX_BYTES) {
        out.push({ name: f.name, ok: false, message: "File is larger than 10 MB" });
        continue;
      }
      try {
        const doc = await api.upload(f);
        out.push({ name: f.name, ok: true, message: "Uploaded and queued for processing", id: doc.id });
      } catch (e) {
        out.push({ name: f.name, ok: false, message: e instanceof Error ? e.message : "Upload failed" });
      }
    }
    setResults(out);
    setBusy(false);
    if (input.current) input.current.value = "";
    const ok = out.filter((r) => r.ok).length;
    if (ok) toast({ tone: "ok", title: `${plural(ok, "file")} sent for reading`, body: "Status updates in the list below." });
    onUploaded();
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDrag(false);
    if (e.dataTransfer.files.length) void uploadFiles(e.dataTransfer.files);
  }

  return (
    <div className="stack" style={{ gap: 8 }} id="upload">
      <div
        className={`intake ${drag ? "drag" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={onDrop}
      >
        <span className="intake-icon" aria-hidden="true">
          <Icon name="upload" size={20} />
        </span>
        <div className="intake-text">
          <strong>Drop PDF files here to add them</strong>
          <span className="small muted">PDF only, up to 10 MB and 50 pages each. Use synthetic or non-sensitive documents for demos.</span>
        </div>
        <button className="btn btn--primary" disabled={busy} onClick={() => input.current?.click()}>
          {busy ? <span className="spin" aria-hidden="true" /> : <Icon name="plus" size={16} />}
          {busy ? "Uploading" : "Choose files"}
        </button>
        <input
          ref={input}
          type="file"
          accept="application/pdf,.pdf"
          multiple
          hidden
          aria-label="Upload PDF files"
          data-testid="file-input"
          onChange={(e) => e.target.files && void uploadFiles(e.target.files)}
        />
      </div>
      {results.length > 0 && (
        <div className="upload-results" aria-live="polite">
          <ul>
            {results.map((r, i) => (
              <li key={i}>
                <span className={`mark mark--${r.ok ? "ok" : "err"}`}>
                  <Icon name={r.ok ? "check" : "alert"} size={16} />
                </span>
                <span style={{ minWidth: 0 }}>
                  <span className="wrap-anywhere" style={{ fontWeight: 600, display: "block" }}>
                    {r.name}
                  </span>
                  <span className="small muted">{r.message}</span>
                </span>
                {r.id ? (
                  <Link to={`/documents/${r.id}`} className="small">
                    Open
                  </Link>
                ) : (
                  <span />
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function SortHeader({
  label,
  asc,
  desc,
  current,
  onSort,
  className,
}: {
  label: string;
  asc: DocumentSort;
  desc: DocumentSort;
  current: DocumentSort;
  onSort: (s: DocumentSort) => void;
  className?: string;
}) {
  const active = current === asc || current === desc;
  const dir = current === asc ? "ascending" : current === desc ? "descending" : "none";
  return (
    <th className={className} aria-sort={dir}>
      <button className="sort-btn" data-active={active} onClick={() => onSort(current === desc ? asc : desc)}>
        {label}
        <Icon name={current === asc ? "sortAsc" : current === desc ? "sortDesc" : "sortNone"} size={13} />
      </button>
    </th>
  );
}

/**
 * Date filter typed as YYYY-MM-DD. A native date input shows the browser's own language and format
 * (for example dd/mm/aaaa), so the format is fixed here instead.
 */
function IsoDateInput({ value, onCommit }: { value: string; onCommit: (v: string) => void }) {
  const [text, setText] = useState(value);
  const [bad, setBad] = useState(false);
  useEffect(() => {
    setText(value);
    setBad(false);
  }, [value]);

  function change(v: string) {
    setText(v);
    if (v === "") {
      setBad(false);
      onCommit("");
      return;
    }
    const valid = /^\d{4}-\d{2}-\d{2}$/.test(v) && !Number.isNaN(Date.parse(`${v}T00:00:00Z`)) && new Date(`${v}T00:00:00Z`).toISOString().startsWith(v);
    setBad(!valid && v.length >= 10);
    if (valid) onCommit(v);
  }

  return (
    <>
      <input
        type="text"
        inputMode="numeric"
        placeholder="YYYY-MM-DD"
        maxLength={10}
        autoComplete="off"
        value={text}
        aria-invalid={bad || undefined}
        onChange={(e) => change(e.target.value)}
      />
      {bad && <span className="field-error">Use the format YYYY-MM-DD.</span>}
    </>
  );
}

export function DocumentsPage() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const status = params.get("status") ?? "";
  const type = params.get("document_type") ?? "";
  const q = params.get("q") ?? "";
  const from = params.get("date_from") ?? "";
  const to = params.get("date_to") ?? "";
  const sort = (params.get("sort") as DocumentSort | null) ?? "newest";
  const page = Number(params.get("page") ?? "1") || 1;
  const [filtersOpen, setFiltersOpen] = useState(false);
  const { user } = useAuth();
  const toast = useToast();
  const [exporting, setExporting] = useState(false);
  const canExport = user?.role === "admin" || user?.role === "reviewer";

  async function exportCsv() {
    setExporting(true);
    try {
      const { blob, filename } = await api.exportCsv({ status, document_type: type, q, date_from: from, date_to: to, sort });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      link.click();
      URL.revokeObjectURL(url);
      toast({ tone: "ok", title: "CSV downloaded", body: "It contains the documents matching the current filters." });
    } catch (e) {
      toast({ tone: "err", title: "Export failed", body: e instanceof Error ? e.message : "The export failed" });
    } finally {
      setExporting(false);
    }
  }

  const docs = useAsync<DocumentPage>(
    () => api.documents({ status, document_type: type, q, date_from: from, date_to: to, sort, page, page_size: PAGE_SIZE }),
    [status, type, q, from, to, sort, page],
  );

  // Keep the list live while something is still being read.
  const { reload } = docs;
  const inFlight = docs.data?.items.some((d) => d.status === "queued" || d.status === "processing") ?? false;
  useEffect(() => {
    if (!inFlight) return;
    const t = setInterval(reload, 4000);
    return () => clearInterval(t);
  }, [inFlight, reload]);

  useEffect(() => {
    if (location.hash === "#upload") document.getElementById("upload")?.scrollIntoView({ block: "start" });
  }, [location.hash]);

  function setParam(updates: Record<string, string>) {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(updates)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    if (!("page" in updates)) next.delete("page");
    setParams(next);
  }

  function onSearch(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setParam({ q: String(new FormData(e.currentTarget).get("q") ?? "").trim() });
  }

  const filtered = !!(status || type || q || from || to);
  const total = docs.data?.total ?? 0;
  const pages = docs.data ? Math.max(1, Math.ceil(total / docs.data.page_size)) : 1;
  const chips: { key: string; label: ReactNode }[] = [
    q && { key: "q", label: <>Matches "{q}"</> },
    status && { key: "status", label: statusLabel(status as (typeof STATUSES)[number]) },
    type && { key: "document_type", label: humanize(type) },
    from && { key: "date_from", label: <>From {from}</> },
    to && { key: "date_to", label: <>Until {to}</> },
  ].filter(Boolean) as { key: string; label: ReactNode }[];

  return (
    <div className="stack-lg enter">
      <PageHead
        title="Documents"
        lede="Every uploaded file, its current state, and the key figures the AI found in it."
        actions={
          canExport && (
            <button className="btn" onClick={exportCsv} disabled={exporting}>
              {exporting ? <span className="spin" aria-hidden="true" /> : <Icon name="download" size={16} />}
              Export CSV
            </button>
          )
        }
      />
      <Uploader onUploaded={docs.reload} />

      <section className="panel" aria-label="Document list">
        <div className={`toolbar ${filtersOpen ? "open" : ""}`}>
          <form className="search" role="search" onSubmit={onSearch} key={q}>
            <Icon name="search" size={16} />
            <input name="q" type="search" defaultValue={q} aria-label="Filter by file name or supplier" placeholder="File name or supplier" />
          </form>
          <button className="btn filters-toggle" aria-expanded={filtersOpen} onClick={() => setFiltersOpen((v) => !v)}>
            <Icon name="filter" size={16} />
            Filters
          </button>
          <label className="field">
            <span>Status</span>
            <select aria-label="Filter by status" value={status} onChange={(e) => setParam({ status: e.target.value })}>
              <option value="">Any status</option>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {statusLabel(s)}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Type</span>
            <select aria-label="Filter by type" value={type} onChange={(e) => setParam({ document_type: e.target.value })}>
              <option value="">Any type</option>
              {TYPES.map((s) => (
                <option key={s} value={s}>
                  {humanize(s)}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Uploaded from</span>
            <IsoDateInput value={from} onCommit={(v) => setParam({ date_from: v })} />
          </label>
          <label className="field">
            <span>to</span>
            <IsoDateInput value={to} onCommit={(v) => setParam({ date_to: v })} />
          </label>
          <label className="field">
            <span>Sort</span>
            <select aria-label="Sort documents" value={sort} onChange={(e) => setParam({ sort: e.target.value === "newest" ? "" : e.target.value })}>
              {SORTS.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
          </label>
          <div className="spacer" />
          <button className="btn btn--ghost" onClick={docs.reload} aria-label="Reload the list" title="Reload the list">
            <Icon name="refresh" size={16} />
          </button>
        </div>
        {chips.length > 0 && (
          <div className="filters-applied">
            <span>Filtered by</span>
            {chips.map((c) => (
              <span className="chip" key={c.key}>
                {c.label}
                <button aria-label="Remove filter" onClick={() => setParam({ [c.key]: "" })}>
                  <Icon name="close" size={12} />
                </button>
              </span>
            ))}
            <button
              className="btn btn--ghost btn--sm"
              onClick={() => setParams(sort === "newest" ? {} : { sort })}
            >
              Clear all
            </button>
          </div>
        )}

        {docs.error ? (
          <div className="panel-body">
            <ErrorBanner error={docs.error} onRetry={docs.reload} />
          </div>
        ) : docs.loading && !docs.data ? (
          <SkeletonRows />
        ) : docs.data!.items.length === 0 ? (
          filtered ? (
            <Empty title="No documents match these filters.">
              <button className="btn btn--sm" onClick={() => setParams({})}>
                Clear filters
              </button>
            </Empty>
          ) : (
            <Empty title="No documents yet">Upload a PDF above; it is read automatically and then waits for review.</Empty>
          )
        ) : (
          <>
            <div className="table-wrap">
              <table className="table stackable">
                <thead>
                  <tr>
                    <SortHeader label="Document" asc="name" desc="name" current={sort} onSort={(s) => setParam({ sort: s })} />
                    <th>Type</th>
                    <SortHeader label="Status" asc="status" desc="status" current={sort} onSort={(s) => setParam({ sort: s })} />
                    <SortHeader label="Amount" className="num" asc="amount_asc" desc="amount_desc" current={sort} onSort={(s) => setParam({ sort: s })} />
                    <th>Doc. date</th>
                    <SortHeader label="Uploaded" asc="oldest" desc="newest" current={sort} onSort={(s) => setParam({ sort: s === "newest" ? "" : s })} />
                    <th className="num">Size</th>
                  </tr>
                </thead>
                <tbody>
                  {docs.data!.items.map((d) => (
                    <tr key={d.id} className="row-link" onClick={() => navigate(`/documents/${d.id}`)}>
                      <td className="primary-cell" style={{ maxWidth: 340 }}>
                        <Link to={`/documents/${d.id}`} className="wrap-anywhere" onClick={(e) => e.stopPropagation()}>
                          {d.original_filename}
                        </Link>
                        <span className="sub">{d.supplier_name ?? (d.status === "queued" || d.status === "processing" ? "Being read" : "No supplier found")}</span>
                      </td>
                      <td data-label="Type">{d.document_type ? humanize(d.document_type) : <span className="faint">n/a</span>}</td>
                      <td data-label="Status">
                        <div>
                          <StatusMark status={d.status} />
                          {d.status === "failed" && d.failure_reason ? (
                            <span className="sub">{d.failure_reason}</span>
                          ) : d.status === "needs_review" && d.review_reasons.length > 0 ? (
                            <span className="sub">{d.review_reasons.map(humanize).join(", ")}</span>
                          ) : null}
                        </div>
                      </td>
                      <td data-label="Amount" className="num">
                        <Money amount={d.total_amount} currency={d.currency} />
                      </td>
                      <td data-label="Document date" className="mono nowrap">
                        {d.document_date ?? <span className="faint">n/a</span>}
                      </td>
                      <td data-label="Uploaded" className="mono nowrap">
                        {fmtDate(d.created_at)}
                      </td>
                      <td data-label="Size" className="num hide-sm">
                        {fmtBytes(d.size_bytes)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="panel-foot">
              <span>
                {(page - 1) * PAGE_SIZE + 1} to {Math.min(page * PAGE_SIZE, total)} of {plural(total, "document")}
                {inFlight && <span className="faint">, updating while files are read</span>}
              </span>
              <Pager page={page} pages={pages} onPage={(p) => setParam({ page: String(p) })} />
            </div>
          </>
        )}
      </section>
    </div>
  );
}

function Pager({ page, pages, onPage }: { page: number; pages: number; onPage: (p: number) => void }) {
  if (pages <= 1) return null;
  const nums = [...new Set([1, page - 1, page, page + 1, pages])].filter((n) => n >= 1 && n <= pages).sort((a, b) => a - b);
  return (
    <nav className="pager" aria-label="Pages">
      <button disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page">
        <Icon name="chevronLeft" size={14} />
      </button>
      {nums.map((n, i) => (
        <span key={n} className="row" style={{ gap: 4 }}>
          {i > 0 && n - nums[i - 1]! > 1 && <span className="faint">…</span>}
          <button aria-current={n === page ? "page" : undefined} onClick={() => onPage(n)}>
            {n}
          </button>
        </span>
      ))}
      <button disabled={page >= pages} onClick={() => onPage(page + 1)} aria-label="Next page">
        <Icon name="chevronRight" size={14} />
      </button>
    </nav>
  );
}
