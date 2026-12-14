import { useState } from "react";
import { Link } from "react-router-dom";
import type { DocumentStatus } from "../api/types";
import { StatusGlyph } from "./icons";
import { statusLabel } from "./ui";

interface Day {
  date: string;
  received: number;
  approved: number;
  rejected: number;
}

/**
 * Received vs decided per day (two series, one axis, same unit). Paired columns with a 2px gap,
 * per-day hover tooltip, a legend with totals and a screen-reader table.
 */
export function ThroughputChart({ data, label }: { data: Day[]; label: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 640;
  const H = 200;
  const pad = { l: 30, r: 6, t: 12, b: 26 };
  const decided = (d: Day) => d.approved + d.rejected;
  const max = Math.max(1, ...data.map((d) => Math.max(d.received, decided(d))));
  const niceMax = Math.max(4, Math.ceil(max / 4) * 4);
  const iw = W - pad.l - pad.r;
  const ih = H - pad.t - pad.b;
  const step = iw / Math.max(1, data.length);
  const bw = Math.min(14, (step - 10) / 2);
  const y = (v: number) => pad.t + ih - (v / niceMax) * ih;
  const ticks = [niceMax / 2, niceMax];
  const totalIn = data.reduce((a, d) => a + d.received, 0);
  const totalOut = data.reduce((a, d) => a + decided(d), 0);

  // Bars: 3px rounded data end, square at the baseline.
  const bar = (x: number, v: number, cls: string) => {
    if (v <= 0) return null;
    const top = y(v);
    const h = pad.t + ih - top;
    const r = Math.min(3, h, bw / 2);
    return (
      <path
        className={cls}
        d={`M${x} ${top + h} V${top + r} Q${x} ${top} ${x + r} ${top} H${x + bw - r} Q${x + bw} ${top} ${x + bw} ${top + r} V${top + h} Z`}
      />
    );
  };

  return (
    <div className="stack" style={{ gap: 12 }}>
      <div className="legend">
        <span style={{ ["--_c" as string]: "var(--series-1)" }}>
          <i /> Received <b>{totalIn}</b>
        </span>
        <span style={{ ["--_c" as string]: "var(--series-2)" }}>
          <i /> Decided by a reviewer <b>{totalOut}</b>
        </span>
      </div>
      <div className="chart">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} onMouseLeave={() => setHover(null)}>
          {ticks.map((t) => (
            <g key={t}>
              <line className="gridline" x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} />
              <text className="axis" x={pad.l - 8} y={y(t) + 4} textAnchor="end">
                {t}
              </text>
            </g>
          ))}
          {data.map((d, i) => {
            const x0 = pad.l + i * step + (step - (bw * 2 + 2)) / 2;
            const dim = hover !== null && hover !== i ? "dim" : "";
            return (
              <g key={d.date} className={`col ${dim}`}>
                {bar(x0, d.received, "s1")}
                {bar(x0 + bw + 2, decided(d), "s2")}
              </g>
            );
          })}
          <line className="baseline" x1={pad.l} x2={W - pad.r} y1={y(0)} y2={y(0)} />
          {data.map((d, i) =>
            i % 2 === 0 || data.length <= 8 ? (
              <text key={d.date} className="axis" x={pad.l + i * step + step / 2} y={H - 7} textAnchor="middle">
                {d.date.slice(8)}
              </text>
            ) : null,
          )}
          {data.map((d, i) => (
            <rect key={d.date} className="hit" x={pad.l + i * step} y={0} width={step} height={H - pad.b} onMouseEnter={() => setHover(i)} />
          ))}
        </svg>
        {hover !== null && data[hover] && (
          <div
            className="chart-tip"
            style={{
              left: `${Math.min(88, Math.max(12, ((pad.l + hover * step + step / 2) / W) * 100))}%`,
              top: `${(y(Math.max(data[hover].received, decided(data[hover]))) / H) * 100}%`,
            }}
          >
            {data[hover].date}
            <br />
            Received <b>{data[hover].received}</b>, approved <b>{data[hover].approved}</b>, rejected <b>{data[hover].rejected}</b>
          </div>
        )}
        <table className="sr-only">
          <caption>{label}</caption>
          <thead>
            <tr>
              <th>Day</th>
              <th>Received</th>
              <th>Approved</th>
              <th>Rejected</th>
            </tr>
          </thead>
          <tbody>
            {data.map((d) => (
              <tr key={d.date}>
                <th>{d.date}</th>
                <td>{d.received}</td>
                <td>{d.approved}</td>
                <td>{d.rejected}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const PIPE: { status: DocumentStatus; color: string; shape: Parameters<typeof StatusGlyph>[0]["shape"] }[] = [
  { status: "queued", color: "var(--info)", shape: "ring" },
  { status: "processing", color: "var(--info)", shape: "ringPulse" },
  { status: "needs_review", color: "var(--warn-mark)", shape: "half" },
  { status: "approved", color: "var(--ok)", shape: "disc" },
  { status: "rejected", color: "var(--neutral)", shape: "square" },
  { status: "failed", color: "var(--err)", shape: "diamond" },
];

/** Where every document currently is: one segmented bar (state colours + shapes in the legend). */
export function Pipeline({ byStatus }: { byStatus: Record<DocumentStatus, number> }) {
  const total = Object.values(byStatus).reduce((a, b) => a + b, 0);
  return (
    <div>
      <div className="pipeline" role="img" aria-label={PIPE.map((p) => `${statusLabel(p.status)} ${byStatus[p.status]}`).join(", ")}>
        {total > 0 &&
          PIPE.filter((p) => byStatus[p.status] > 0).map((p) => (
            <span
              key={p.status}
              title={`${statusLabel(p.status)}: ${byStatus[p.status]}`}
              style={{ flexGrow: byStatus[p.status], ["--_c" as string]: p.color }}
            />
          ))}
      </div>
      <div className="pipeline-legend">
        {PIPE.map((p) => (
          <Link key={p.status} to={`/documents?status=${p.status}`}>
            <span className="row" style={{ gap: 6, color: p.color }}>
              <StatusGlyph shape={p.shape} />
              <span style={{ color: "var(--text-2)" }}>{statusLabel(p.status)}</span>
            </span>
            <b>{byStatus[p.status]}</b>
          </Link>
        ))}
      </div>
    </div>
  );
}

/** Horizontal bars with direct labels (one series; no legend needed). */
export function BarList({ items }: { items: { label: string; value: number; to?: string }[] }) {
  const max = Math.max(1, ...items.map((i) => i.value));
  return (
    <div className="bars">
      {items.map((it) => (
        <div className="bars-row" key={it.label} title={`${it.label}: ${it.value}`}>
          {it.to ? (
            <Link to={it.to} className="small" style={{ color: "var(--text-2)" }}>
              {it.label}
            </Link>
          ) : (
            <span className="small muted">{it.label}</span>
          )}
          <div className="track">
            <div className="fill" style={{ width: `${(it.value / max) * 100}%` }} />
          </div>
          <span className="num">{it.value}</span>
        </div>
      ))}
    </div>
  );
}
