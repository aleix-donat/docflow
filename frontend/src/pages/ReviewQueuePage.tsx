import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { QueueItem } from "../api/types";
import { Icon, StatusGlyph } from "../components/icons";
import { Empty, ErrorBanner, Money, PageHead, SkeletonRows, fmtAge, fmtDate, humanize, plural } from "../components/ui";
import { useAsync } from "../hooks/useAsync";
import { riskColor } from "./DashboardPage";

type Filter = "all" | "errors" | "anomalies" | "duplicates";
const FILTERS: { id: Filter; label: string; test: (d: QueueItem) => boolean }[] = [
  { id: "all", label: "All", test: () => true },
  { id: "errors", label: "With rule errors", test: (d) => d.error_count > 0 },
  { id: "anomalies", label: "With anomalies", test: (d) => d.anomaly_count > 0 },
  { id: "duplicates", label: "Possible duplicate", test: (d) => d.duplicate_count > 0 },
];

function Count({ n, tone, shape, label }: { n: number; tone: string; shape: "diamond" | "triangle" | "ring"; label: string }) {
  return (
    <span className={`count ${n ? "" : "zero"}`} style={n ? { ["--_c" as string]: tone } : undefined} title={`${n} ${label}`}>
      <StatusGlyph shape={shape} size={9} />
      {n}
      <span className="sr-only"> {label}</span>
    </span>
  );
}

export function ReviewQueuePage() {
  const q = useAsync<QueueItem[]>(() => api.queue());
  const navigate = useNavigate();
  const [filter, setFilter] = useState<Filter>("all");
  const items = q.data ?? [];
  const shown = items.filter(FILTERS.find((f) => f.id === filter)!.test);

  return (
    <div className="stack-lg enter">
      <PageHead
        title="Review queue"
        lede="Documents waiting for a human decision, highest risk first: high anomalies, then possible duplicates, then rule errors."
        actions={
          <>
            {items[0] && (
              <Link className="btn btn--primary" to={`/documents/${items[0].id}`}>
                Start with the first
                <Icon name="chevronRight" size={16} />
              </Link>
            )}
            <button className="btn" onClick={q.reload}>
              <Icon name="refresh" size={16} />
              Refresh
            </button>
          </>
        }
      />
      <section className="panel" aria-label="Queue">
        <div className="toolbar" style={{ alignItems: "center" }}>
          <div className="seg" role="group" aria-label="Show">
            {FILTERS.map((f) => (
              <button key={f.id} aria-pressed={filter === f.id} onClick={() => setFilter(f.id)}>
                {f.label}
                <span className="n">{items.filter(f.test).length}</span>
              </button>
            ))}
          </div>
          <div className="spacer" />
          {q.data && <span className="small muted">{plural(items.length, "document")} waiting</span>}
        </div>
        {q.error ? (
          <div className="panel-body">
            <ErrorBanner error={q.error} onRetry={q.reload} />
          </div>
        ) : q.loading && !q.data ? (
          <SkeletonRows cols={6} />
        ) : items.length === 0 ? (
          <Empty title="Queue is clear">Nothing is waiting for a reviewer. New documents appear here after the AI has read them.</Empty>
        ) : shown.length === 0 ? (
          <Empty title="Nothing in this view">
            <button className="btn btn--sm" onClick={() => setFilter("all")}>
              Show all
            </button>
          </Empty>
        ) : (
          <div className="table-wrap">
            <table className="table stackable">
              <thead>
                <tr>
                  <th className="risk-bar" aria-label="Risk" />
                  <th>Document</th>
                  <th className="num">Amount</th>
                  <th>Checks</th>
                  <th>Why it is here</th>
                  <th className="num">Waiting</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((d) => (
                  <tr key={d.id} className="row-link" onClick={() => navigate(`/documents/${d.id}`)}>
                    <td className="risk-bar">
                      <i style={{ ["--_c" as string]: riskColor(d) }} />
                    </td>
                    <td className="primary-cell" style={{ maxWidth: 320 }}>
                      <Link to={`/documents/${d.id}`} className="wrap-anywhere" onClick={(e) => e.stopPropagation()}>
                        {d.original_filename}
                      </Link>
                      <span className="sub">
                        {[d.supplier_name, d.document_type && humanize(d.document_type)].filter(Boolean).join(", ") || "Not classified"}
                      </span>
                    </td>
                    <td className="num" data-label="Amount">
                      <Money amount={d.total_amount} currency={d.currency} />
                    </td>
                    <td data-label="Checks">
                      <span className="row" style={{ gap: 12, flexWrap: "nowrap" }}>
                        <Count n={d.error_count} tone="var(--err)" shape="diamond" label="rule errors" />
                        <Count n={d.warning_count} tone="var(--warn)" shape="triangle" label="warnings" />
                        <Count n={d.anomaly_count} tone="var(--warn)" shape="ring" label="anomalies" />
                        {d.duplicate_count > 0 && (
                          <span className="tag tag--err" title="Possible duplicate">
                            Duplicate?
                          </span>
                        )}
                      </span>
                    </td>
                    <td data-label="Reasons" className="small muted">
                      {d.review_reasons.map(humanize).join(", ") || "Standard review"}
                    </td>
                    <td className="num" data-label="Waiting" title={fmtDate(d.created_at)}>
                      {fmtAge(d.created_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
