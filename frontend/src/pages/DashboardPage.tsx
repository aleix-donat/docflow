import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { AuditEvent, QueueItem, Stats } from "../api/types";
import { BarList, Pipeline, ThroughputChart } from "../components/charts";
import { Icon } from "../components/icons";
import { Empty, ErrorBanner, Money, PageHead, SectionHead, Spinner, fmtAge, fmtDay, fmtTime, humanize, plural } from "../components/ui";
import { useAsync } from "../hooks/useAsync";

export function riskColor(d: Pick<QueueItem, "error_count" | "anomaly_count" | "duplicate_count" | "priority">) {
  if (d.priority >= 3 || d.duplicate_count > 0) return "var(--err)";
  if (d.error_count > 0 || d.anomaly_count > 0) return "var(--warn-mark)";
  return "var(--line-strong)";
}

export function DashboardPage() {
  const stats = useAsync<Stats>(() => api.stats());
  // Work events only: sign-ins are kept in the audit log but are noise on an operations overview.
  const activity = useAsync<AuditEvent[]>(() =>
    api.activity(60).then((ev) => ev.filter((e) => !e.action.startsWith("login") && !e.action.startsWith("logout")).slice(0, 8)),
  );
  const queue = useAsync<QueueItem[]>(() => api.queue());

  if (stats.loading && !stats.data) return <Spinner />;
  if (stats.error) return <ErrorBanner error={stats.error} onRetry={stats.reload} />;
  const s = stats.data!;
  const a = s.open_anomalies_by_level;
  const inFlight = s.by_status.queued + s.by_status.processing;
  const value = s.value_by_currency ?? [];
  const currencies = [...new Set(value.map((v) => v.currency))];
  const pending = value.filter((v) => v.status === "needs_review");
  const oldest = queue.data?.length ? queue.data.reduce((o, d) => (d.created_at < o.created_at ? d : o)) : null;
  const next = queue.data?.[0];
  const decisions = new Map((s.decisions_last_14_days ?? []).map((d) => [d.date, d]));
  const days = s.uploads_last_14_days.map((u) => ({
    date: u.date,
    received: u.count,
    approved: decisions.get(u.date)?.approved ?? 0,
    rejected: decisions.get(u.date)?.rejected ?? 0,
  }));

  function refresh() {
    stats.reload();
    activity.reload();
    queue.reload();
  }

  return (
    <div className="stack-lg enter">
      <PageHead
        title="Overview"
        lede="What needs a person, what could not be read, and how much money is passing through review."
        actions={
          <button className="btn" onClick={refresh}>
            <Icon name="refresh" size={16} />
            Refresh
          </button>
        }
      />

      <section className="attention" aria-label="Work waiting">
        <div className={`attention-main ${s.needs_review > 0 ? "has-work" : ""}`}>
          <div className="eyebrow">Waiting for a reviewer</div>
          <div className="hero-line">
            <span className="hero-num">{s.needs_review}</span>
            <span className="hero-label">{s.needs_review === 1 ? "document needs a decision" : "documents need a decision"}</span>
          </div>
          <p className="muted">
            {s.needs_review === 0
              ? "Nothing is waiting. New uploads appear here once the AI has read them."
              : [
                  oldest ? `Oldest has waited ${fmtAge(oldest.created_at)}.` : null,
                  inFlight ? `${plural(inFlight, "more document")} still being read.` : null,
                ]
                  .filter(Boolean)
                  .join(" ")}
          </p>
          {pending.length > 0 && (
            <div className="row" style={{ gap: 16 }}>
              {pending.map((p) => (
                <span key={p.currency} className="small muted">
                  <Money amount={p.total} currency={p.currency} /> across the {plural(p.count, "document")} with a total
                </span>
              ))}
            </div>
          )}
          <div className="row" style={{ marginTop: 4 }}>
            {next ? (
              <Link className="btn btn--primary" to={`/documents/${next.id}`}>
                Review highest risk first
                <Icon name="chevronRight" size={16} />
              </Link>
            ) : null}
            <Link className="btn" to="/review">
              Open the queue
            </Link>
          </div>
        </div>
        <div className="attention-side">
          <Link className="signal" to="/review">
            <div>
              <div>Validation errors</div>
              <div className="sub">
                {s.validation_warnings ? `and ${plural(s.validation_warnings, "warning")}` : "no warnings"} on open documents
              </div>
            </div>
            <span className={`signal-num ${s.validation_errors ? "alerting" : ""}`}>{s.validation_errors}</span>
          </Link>
          <Link className="signal" to="/issues">
            <div>
              <div>High-level anomalies</div>
              <div className="sub">
                {a.medium} medium, {a.low} low
              </div>
            </div>
            <span className={`signal-num ${a.high ? "alerting" : ""}`}>{a.high}</span>
          </Link>
          <Link className="signal" to="/issues">
            <div>
              <div>Possible duplicates</div>
              <div className="sub">waiting for a decision</div>
            </div>
            <span className={`signal-num ${s.open_duplicates ? "alerting" : ""}`}>{s.open_duplicates}</span>
          </Link>
        </div>
      </section>

      <section className="kpis" aria-label="Totals">
        <div className="kpi">
          <div className="eyebrow">Documents</div>
          <div className="kpi-value">{s.total_documents}</div>
          <div className="kpi-sub">
            {s.by_status.approved} approved, {s.by_status.rejected} rejected
          </div>
        </div>
        <div className="kpi">
          <div className="eyebrow">Could not be processed</div>
          <div className="kpi-value" style={s.failed ? { color: "var(--err)" } : undefined}>
            {s.failed}
          </div>
          <div className="kpi-sub">
            <Link to="/documents?status=failed">See failures</Link>
          </div>
        </div>
        <div className="kpi">
          <div className="eyebrow">Approved value</div>
          <div className="kpi-value">
            {value.filter((v) => v.status === "approved").length === 0 ? (
              <span className="faint">n/a</span>
            ) : (
              value
                .filter((v) => v.status === "approved")
                .slice(0, 1)
                .map((v) => <Money key={v.currency} amount={v.total} currency={v.currency} />)
            )}
          </div>
          <div className="kpi-sub">
            {value.filter((v) => v.status === "approved").length > 1 ? "plus other currencies, see below" : "sum of extracted totals"}
          </div>
        </div>
        <div className="kpi">
          <div className="eyebrow">AI tokens read</div>
          <div className="kpi-value">{s.tokens_used.input.toLocaleString("en-US")}</div>
          <div className="kpi-sub">{s.tokens_used.output.toLocaleString("en-US")} written, since the start</div>
        </div>
      </section>

      <div className="dash-grid">
        <div className="stack-lg">
          <section>
            <SectionHead title="Received and decided" meta="last 14 days, per day" />
            <ThroughputChart data={days} label="Uploads per day and reviewer decisions per day over the last 14 days" />
          </section>
          <section>
            <SectionHead title="Where documents are now" meta={plural(s.total_documents, "document")} />
            <Pipeline byStatus={s.by_status} />
          </section>
          {currencies.length > 0 && (
            <section>
              <SectionHead title="Value by currency" meta="sum of extracted totals, current data" />
              <table className="value-table">
                <thead>
                  <tr>
                    <th scope="col">Currency</th>
                    <th scope="col">Awaiting review</th>
                    <th scope="col">Approved</th>
                  </tr>
                </thead>
                <tbody>
                  {currencies.map((c) => {
                    const p = value.find((v) => v.currency === c && v.status === "needs_review");
                    const ap = value.find((v) => v.currency === c && v.status === "approved");
                    return (
                      <tr key={c}>
                        <td>{c}</td>
                        <td className="money">{p ? <Money amount={p.total} /> : <span className="faint">0.00</span>}</td>
                        <td className="money">{ap ? <Money amount={ap.total} /> : <span className="faint">0.00</span>}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              <p className="small faint" style={{ marginTop: 8 }}>
                Values as extracted or corrected; amounts in different currencies are never added together.
              </p>
            </section>
          )}
        </div>

        <div className="stack-lg">
          <section>
            <SectionHead title="Next up" meta="highest risk first">
              <Link to="/review" className="small">
                All
              </Link>
            </SectionHead>
            {queue.error ? (
              <ErrorBanner error={queue.error} onRetry={queue.reload} />
            ) : queue.loading && !queue.data ? (
              <Spinner />
            ) : queue.data!.length === 0 ? (
              <Empty title="Queue is clear">Nothing is waiting for a reviewer.</Empty>
            ) : (
              <ul className="queue-list">
                {queue.data!.slice(0, 5).map((d) => (
                  <li key={d.id}>
                    <Link to={`/documents/${d.id}`}>
                      <span className="risk" style={{ ["--_c" as string]: riskColor(d) }} aria-hidden="true" />
                      <span style={{ minWidth: 0 }}>
                        <span className="ql-name" style={{ display: "block" }}>
                          {d.original_filename}
                        </span>
                        <span className="small faint">
                          {[d.supplier_name, d.document_type && humanize(d.document_type)].filter(Boolean).join(", ") || "Not classified"}
                        </span>
                      </span>
                      <span style={{ textAlign: "right" }}>
                        <Money amount={d.total_amount} currency={d.currency} />
                        <span className="small faint" style={{ display: "block" }}>
                          {fmtAge(d.created_at)}
                        </span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section>
            <SectionHead title="By document type" />
            {Object.keys(s.by_type).length === 0 ? (
              <Empty title="No documents yet" />
            ) : (
              <BarList
                items={Object.entries(s.by_type)
                  .sort((x, y) => y[1] - x[1])
                  .map(([k, v]) => ({ label: humanize(k), value: v, to: k === "unclassified" ? undefined : `/documents?document_type=${k}` }))}
              />
            )}
          </section>

          <section>
            <SectionHead title="Recent activity" />
            {activity.error ? (
              <ErrorBanner error={activity.error} onRetry={activity.reload} />
            ) : activity.loading && !activity.data ? (
              <Spinner />
            ) : activity.data!.length === 0 ? (
              <Empty title="No activity yet" />
            ) : (
              <ul className="feed">
                {activity.data!.map((e) => {
                  const today = fmtDay(e.created_at) === fmtDay(new Date().toISOString());
                  return (
                    <li key={e.id}>
                      <time dateTime={e.created_at}>{today ? fmtTime(e.created_at) : fmtDay(e.created_at).slice(5)}</time>
                      <div>
                        {e.entity_type === "document" && e.entity_id ? (
                          <Link to={`/documents/${e.entity_id}`} style={{ color: "var(--text)" }}>
                            {humanize(e.action)}
                          </Link>
                        ) : (
                          humanize(e.action)
                        )}
                        <div className="actor">{e.actor_email ?? (e.actor_type === "ai" ? "AI analysis" : "System")}</div>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
