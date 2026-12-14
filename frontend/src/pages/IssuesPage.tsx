import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { AnomalyLevel, AnomalyListItem, Duplicate } from "../api/types";
import { Icon } from "../components/icons";
import { Empty, ErrorBanner, LevelMark, PageHead, SkeletonRows, fmtDate, humanize, plural } from "../components/ui";
import { useAsync } from "../hooks/useAsync";

const LEVELS: { id: "" | AnomalyLevel; label: string }[] = [
  { id: "", label: "All levels" },
  { id: "high", label: "High" },
  { id: "medium", label: "Medium" },
  { id: "low", label: "Low" },
];

export function IssuesPage() {
  const [level, setLevel] = useState<"" | AnomalyLevel>("");
  const anomalies = useAsync<AnomalyListItem[]>(() => api.anomalies(level || undefined), [level]);
  const dups = useAsync<Duplicate[]>(() => api.duplicates());

  return (
    <div className="stack-lg enter">
      <PageHead
        title="Anomalies & duplicates"
        lede="Signals raised on documents that are still open. Each is resolved inside the document it belongs to."
        actions={
          <button className="btn" onClick={() => { anomalies.reload(); dups.reload(); }}>
            <Icon name="refresh" size={16} />
            Refresh
          </button>
        }
      />

      <section className="panel" aria-labelledby="dups-title">
        <div className="panel-head">
          <div className="row" style={{ gap: 10 }}>
            <h2 id="dups-title">Possible duplicates</h2>
            {dups.data && <span className="meta">{plural(dups.data.length, "open pair")}</span>}
          </div>
        </div>
        {dups.error ? (
          <div className="panel-body">
            <ErrorBanner error={dups.error} onRetry={dups.reload} />
          </div>
        ) : dups.loading && !dups.data ? (
          <SkeletonRows rows={3} cols={4} />
        ) : dups.data!.length === 0 ? (
          <Empty title="No open duplicate candidates" />
        ) : (
          <div className="table-wrap">
            <table className="table stackable">
              <thead>
                <tr>
                  <th>Document</th>
                  <th>Looks like</th>
                  <th className="num">Score</th>
                  <th>Evidence</th>
                </tr>
              </thead>
              <tbody>
                {dups.data!.map((d) => (
                  <tr key={d.id}>
                    <td className="primary-cell">
                      <Link to={`/documents/${d.document_id}`} className="wrap-anywhere">
                        {d.document_filename ?? "Open to decide"}
                      </Link>
                      <span className="sub mono">flagged {fmtDate(d.created_at)}</span>
                    </td>
                    <td data-label="Looks like">
                      <Link to={`/documents/${d.candidate_document_id}`} className="wrap-anywhere">
                        {d.candidate_filename ?? "another document"}
                      </Link>
                    </td>
                    <td className="num" data-label="Score">
                      <span style={{ color: d.score >= 0.8 ? "var(--err)" : "var(--warn)" }}>{d.score.toFixed(2)}</span>
                    </td>
                    <td className="small muted" data-label="Evidence">
                      {d.reason}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="panel" aria-labelledby="anom-title">
        <div className="panel-head">
          <div className="row" style={{ gap: 10 }}>
            <h2 id="anom-title">Anomalies</h2>
            {anomalies.data && <span className="meta">{plural(anomalies.data.length, "open item")}</span>}
          </div>
          <div className="seg" role="group" aria-label="Filter by level">
            {LEVELS.map((l) => (
              <button key={l.id} aria-pressed={level === l.id} onClick={() => setLevel(l.id)}>
                {l.label}
              </button>
            ))}
          </div>
        </div>
        {anomalies.error ? (
          <div className="panel-body">
            <ErrorBanner error={anomalies.error} onRetry={anomalies.reload} />
          </div>
        ) : anomalies.loading && !anomalies.data ? (
          <SkeletonRows rows={4} cols={4} />
        ) : anomalies.data!.length === 0 ? (
          <Empty title={level ? `No open ${level}-level anomalies` : "No open anomalies"} />
        ) : (
          <div className="table-wrap">
            <table className="table stackable">
              <thead>
                <tr>
                  <th>Level</th>
                  <th>What</th>
                  <th>Document</th>
                  <th>Detected</th>
                </tr>
              </thead>
              <tbody>
                {anomalies.data!.map((a) => (
                  <tr key={a.id}>
                    <td data-label="Level">
                      <LevelMark level={a.level} />
                    </td>
                    <td className="primary-cell" style={{ maxWidth: 460 }}>
                      <strong>{humanize(a.kind)}</strong>
                      <span className="sub">{a.explanation}</span>
                    </td>
                    <td data-label="Document">
                      <Link to={`/documents/${a.document_id}`} className="wrap-anywhere">
                        {a.document_filename}
                      </Link>
                    </td>
                    <td className="mono nowrap" data-label="Detected">
                      {fmtDate(a.created_at)}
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
