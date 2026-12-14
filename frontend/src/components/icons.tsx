/** Inline stroke icons drawn for docflow on a 20px grid (1.6px stroke). No icon font, no dependency. */
const PATHS = {
  overview: "M3 3h6v8H3zM11 3h6v5h-6zM11 10h6v7h-6zM3 13h6v4H3z",
  documents: "M5 2.5h7l3.5 3.5v11.5H5zM12 2.5V6h3.5M8 10h5M8 13h5",
  review: "M4 3h12v14H4zM7.5 10.2l2 2 3.5-4",
  issues: "M10 3 18 16.5H2zM10 8.5v3.5M10 14.3v.2",
  users: "M7.5 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM2.5 17c.4-3 2.4-4.6 5-4.6s4.6 1.6 5 4.6M13 3.3a3 3 0 0 1 0 5.4M15 12.6c1.4.6 2.3 2 2.5 4.4",
  search: "M9 15A6 6 0 1 0 9 3a6 6 0 0 0 0 12zM13.5 13.5 17.5 17.5",
  upload: "M10 13V3.5M6 7.5l4-4 4 4M3.5 13v3.5h13V13",
  menu: "M3 5.5h14M3 10h14M3 14.5h14",
  close: "M5 5l10 10M15 5 5 15",
  logout: "M8 3.5H4v13h4M12.5 6.5 16 10l-3.5 3.5M16 10H8",
  key: "M12.5 3.5a4 4 0 1 0 0 8 4 4 0 0 0 0-8ZM9.7 10.3 3.5 16.5v-2.2H5.7V12.1h2.2",
  trash: "M4.5 6h11M8 6V4h4v2M6 6l.7 10h6.6L14 6M8.5 9v4.5M11.5 9v4.5",
  chevronRight: "M8 5l5 5-5 5",
  chevronLeft: "M12 5l-5 5 5 5",
  chevronDown: "M5 8l5 5 5-5",
  sortAsc: "M10 15V5M6 9l4-4 4 4",
  sortDesc: "M10 5v10M6 11l4 4 4-4",
  sortNone: "M7 8l3-3 3 3M7 12l3 3 3-3",
  refresh: "M16 10a6 6 0 1 1-1.8-4.3M16 3.5v3.3h-3.3",
  external: "M11.5 3.5h5v5M16.5 3.5 9 11M14 11.5v5H3.5V6h5",
  download: "M10 3.5V13M6 9l4 4 4-4M3.5 16.5h13",
  check: "M4 10.5 8 14.5 16 6",
  info: "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM10 9v5M10 6.2v.2",
  alert: "M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM10 6v5M10 13.8v.2",
  file: "M5 2.5h7l3.5 3.5v11.5H5zM12 2.5V6h3.5",
  copy: "M7 7h10v10H7zM13 7V3H3v10h4",
  history: "M3.5 10a6.5 6.5 0 1 0 2-4.7M3.5 3.5v3h3M10 6.5V10l2.5 1.5",
  queue: "M3 5h14M3 10h14M3 15h8",
  plus: "M10 4v12M4 10h12",
  filter: "M3 4.5h14l-5.5 6.5v5l-3-1.5V11z",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 18, title }: { name: IconName; size?: number; title?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? "img" : undefined}
    >
      {title && <title>{title}</title>}
      <path d={PATHS[name]} />
    </svg>
  );
}

/** The docflow mark: a sheet with a folded corner, passing into a solid "checked" block. */
export function BrandMark({ className = "brand-mark" }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 26 26" aria-hidden="true">
      <path d="M3 2.5h10.5l5 5V20H3z" fill="none" stroke="var(--chrome-text)" strokeWidth="1.8" strokeLinejoin="round" />
      <path d="M13.5 2.5v5h5" fill="none" stroke="var(--chrome-text)" strokeWidth="1.8" strokeLinejoin="round" />
      <rect x="12" y="13" width="12" height="11" rx="2" fill="var(--chrome-active)" />
      <path d="m15 18.6 2.1 2.1 3.9-4.2" fill="none" stroke="var(--chrome)" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/**
 * Status glyphs: each state has its own shape so it reads without colour.
 *   filled disc = done, half disc = waiting on a person, ring = waiting on the system,
 *   square = stopped by a person, diamond = error, triangle = warning.
 */
export type Glyph = "disc" | "half" | "ring" | "ringPulse" | "square" | "diamond" | "triangle" | "dot";

export function StatusGlyph({ shape, size = 10 }: { shape: Glyph; size?: number }) {
  const s = size;
  const c = s / 2;
  return (
    <svg width={s} height={s} viewBox={`0 0 ${s} ${s}`} aria-hidden="true">
      {shape === "disc" && <circle cx={c} cy={c} r={c - 0.5} fill="currentColor" />}
      {shape === "half" && (
        <>
          <circle cx={c} cy={c} r={c - 1} fill="none" stroke="currentColor" strokeWidth="1.6" />
          <path d={`M${c} 1 A ${c - 1} ${c - 1} 0 0 1 ${c} ${s - 1} Z`} fill="currentColor" />
        </>
      )}
      {(shape === "ring" || shape === "ringPulse") && (
        <circle
          className={shape === "ringPulse" ? "pulse" : undefined}
          cx={c}
          cy={c}
          r={c - 1}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeDasharray={shape === "ringPulse" ? "2.2 1.6" : undefined}
        />
      )}
      {shape === "square" && <rect x="1" y="1" width={s - 2} height={s - 2} rx="1" fill="currentColor" />}
      {shape === "diamond" && <path d={`M${c} 0.5 ${s - 0.5} ${c} ${c} ${s - 0.5} 0.5 ${c}Z`} fill="currentColor" />}
      {shape === "triangle" && <path d={`M${c} 0.8 ${s - 0.3} ${s - 0.8} 0.3 ${s - 0.8}Z`} fill="currentColor" />}
      {shape === "dot" && <circle cx={c} cy={c} r={c / 2} fill="currentColor" />}
    </svg>
  );
}
