# docflow design system

The interface is a working tool for people who check money documents. It should feel like a precise instrument:
calm surfaces, numbers you can audit, state you can read without colour, and one obvious next action.

All values live in [`src/design/tokens.css`](src/design/tokens.css); components and layout in
[`src/design/app.css`](src/design/app.css). Below `tokens.css` no raw colour is used.

## Identity

| | Decision | Why |
|---|---|---|
| Chrome | Graphite sidebar (`--chrome #13171a`), warm stone page (`--bg #f2f1ec`), white working surfaces | Separates navigation from work; warm paper is easier on long review sessions than pure white |
| Action colour | Petrol (`--primary #0b5f66`), used only for interaction: primary buttons, links, focus, selection | One colour means "you can act here"; it is never used for status |
| Status | Green / amber / red / slate-blue / grey, always paired with a **shape and a word** | Readable in greyscale and for colour-blind reviewers |
| Shape | 3–8px radii, hairline borders, no decorative shadows (only popovers and dialogs float) | Crisp, document-like; avoids the soft-card look |
| Brand mark | A sheet with a folded corner passing into a solid "checked" block | The product in one picture: a document, then a decision |

## Typography

Self-hosted through `@fontsource` (no external font requests; CSP stays `font-src 'self'`).

| Role | Face | Use |
|---|---|---|
| Display | Archivo (variable width) | Page titles, big figures, table headers (condensed, uppercase, tracked) |
| Body | Public Sans | All running text and controls |
| Numbers and identifiers | IBM Plex Mono, tabular | Amounts, dates, hashes, counts, field values in the editor |

Scale: 44 hero figure, 26 page title, 15 section, 14 body, 12.5 small, 11.5 micro/eyebrow.
Amounts are right-aligned, tabular, with the ISO currency code in a smaller muted suffix. Currencies are never
summed together.

## Status language

| State | Shape | Colour |
|---|---|---|
| Approved, validated | filled disc | green |
| Needs review | half disc (waiting on a person) | amber |
| Queued | ring (waiting on the system) | slate |
| Processing | dashed ring, pulsing | slate |
| Rejected | square (stopped by a person) | grey |
| Failed, error, high anomaly | diamond | red |
| Warning, medium anomaly, uncertain field | triangle | amber |

Component: `<Mark>` / `<StatusMark>` / `<SeverityMark>` / `<LevelMark>` / `<FieldStatusMark>` in `components/ui.tsx`.
Model confidence is five ticks plus the exact percentage (`<Confidence>`).

## Layout

- **Desktop (> 1100px):** 252px graphite sidebar with counts for actionable work only (review queue, open high
  anomalies + duplicates); sticky top bar with global search (`/` focuses it) and Upload.
- **Tablet (761–1100px):** the sidebar collapses to a 64px icon rail; counts become small badges.
- **Mobile (≤ 760px):** off-canvas drawer (Escape or the scrim closes it); tables become labelled cards; list filters
  fold behind a Filters button; notifications span the width.
- **Document workspace:** split view. Left: the original PDF (fetched with the session token, shown from a
  `blob:` URL typed `application/pdf`). Right: tabs (Review / History / Details) and a sticky decision bar. On
  tablet the PDF stacks above; on mobile it starts hidden and can be shown.

## Components

Buttons (`.btn`, `--primary`, `--approve`, `--danger`, `--ghost`, `--sm`), inputs/selects/textarea, segmented
filter (`.seg`, `aria-pressed`), panels (`.panel`) for working areas and unboxed sections (`.section-head`) for
read-only summaries, tables with sortable headers (`aria-sort`) and keyboard-reachable row links, chips for applied
filters, callouts (`<Alert>`, `<ErrorBanner>`), skeleton rows, empty states with a next step, native `<dialog>`
modals (`<Dialog>`, `<ConfirmDialog>` with an optional mandatory reason), toasts (`useToast`, top right so they never
cover the decision bar), charts (`ThroughputChart`, `Pipeline`, `BarList`).

## Charts

Received vs decided per day: two series on one axis, paired columns with a 2px gap, rounded data ends, recessive
grid, legend with totals, per-day tooltip and a screen-reader table. Series colours were checked with the dataviz
palette validator (light `#008f8c` / `#b8692e` on white; dark `#1b9aa3` / `#d27a36` on `#161a1d`): lightness band,
chroma floor, colour-blind separation and contrast all pass.

## Accessibility checks done

- Measured contrast (WCAG): every text token ≥ 4.5:1 on the surfaces it is used on, in light and dark (lowest:
  `--text-3` on `--surface-sunken` 4.54:1). White on the dark-mode green failed (2.36:1) and was fixed with `--on-ok`.
- Keyboard: skip link, visible focus ring, arrow keys between tabs, Escape closes dialogs and the drawer, focus goes
  to the first field of a dialog that asks for input.
- `prefers-reduced-motion` turns animations off; `prefers-color-scheme` picks the dark palette.

Not done: an automated audit (axe) and a screen-reader pass.
