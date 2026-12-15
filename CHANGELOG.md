# Changelog

Format based on Keep a Changelog. Versions follow SemVer.

## [0.1.0] — 2026-12-12 (unreleased prototype)

### Verified
- GitHub Actions: the owner reported all workflow runs green on 2026-12-15 (read by the owner; the assistant did not see the logs).

### Added (getting started)
- `scripts/quickstart.sh` (macOS, Linux, Git Bash) and `scripts/quickstart.ps1` (Windows): one command from a fresh
  download to a running demo. They check Docker, create `.env` with random secrets if none exists, start the stack,
  create the demo users and load the nine sample documents. They never overwrite `.env` or delete data.
- README rewritten for newcomers: what it is, a demo-video link, requirements, the five-minute start, a guided tour of
  the sample documents, screenshots and a troubleshooting table.
- `docs/DocFlow_demo.mp4` (silent demo with on-screen labels) and `docs/images/` screenshots.
- `LICENSE`: MIT.
- `.gitattributes`: PDFs are binary and text files use LF, so line-ending conversion cannot corrupt the sample PDFs.

### Changed
- Frontend test runner updated to vitest 5 after `npm audit` reported advisories (tinypool, @vitest/mocker) in the
  development-only dependency; `npm audit` is back to 0 findings and the 34 frontend tests still pass.

### Added
- Sessions the server can end: `POST /auth/logout` and every password change or admin reset raise a per-user token
  version (migration `0005`), so older tokens stop working. `POST /auth/change-password` (current password required,
  rate-limited) and `POST /users/{id}/reset-password` (admin), with matching screens.
- CSV export of the filtered document list (`GET /documents/export.csv`, reviewers and admins, 10,000-row cap,
  spreadsheet-formula escaping, audited) and an Export CSV button.
- Permanent document deletion (`DELETE /documents/{id}?reason=`, admin only, audited without name or contents) and a
  retention command, `python -m app.cli purge-documents --older-than-days N [--yes]`, which is a dry run by default.
- Idempotency keys for upload and review (`Idempotency-Key` header, migration `0004`): a retried request returns the
  original result instead of creating a second document or failing with a version conflict. Stored with the effect
  in one transaction, scoped to organisation, user and operation, 24-hour lifetime, hourly purge by the worker; the
  same key with a different request is rejected (422). The web app sends a key per upload and per review decision and
  re-sends once when the connection drops. Tests include 8 simultaneous identical requests on PostgreSQL.
- `docs/DocFlow_project_guide.pdf`: five-page guide that replaces the earlier two-page overview and the presenter
  briefing. It explains what the program does, the tools and languages used, a plain-words glossary, security, the
  measured results, the limits and the questions to expect.
- Accuracy evaluation (`backend/evals`): 30 synthetic documents with known correct values, a runner that scores
  document type, each field, instruction-attack detection, false alarms and invented values, and a cost guard for
  real API runs (estimate first, `--yes` to send, `--max-docs` cap). Offline baseline: 74.5% of fields correct. First real runs: Haiku 98.5%, Opus 100%.

### Fixed
- `scripts/reset-demo.ps1` now waits for the API container's own health status; before, it treated the web proxy's
  reply on `/health/ready` (the app shell) as proof that the API was up.
- `.claude/` (local editor settings) is git-ignored; a test no longer uses a key-shaped string; DEVELOPMENT.md and
  TESTING.md list the evaluation, the `evals` lint/type scope and every test file.

### Changed
- Interface text no longer depends on the browser or Windows language: amounts and counts use a fixed English format
  (`1,250.00`), the upload-date filters are text fields in `YYYY-MM-DD` instead of native date pickers (which show
  the browser's own language), and the sign-in and add-user forms validate themselves with English messages
  instead of the browser's built-in bubbles. The OS file chooser and the browser's built-in PDF toolbar still follow
  the system language and cannot be changed from the page.
- Complete interface redesign with its own design system (see [frontend/DESIGN.md](frontend/DESIGN.md)), replacing
  the interim "operations ledger" theme: graphite sidebar that becomes an icon rail on tablets and a drawer on
  phones, petrol as the only action colour, status shown by shape + word, self-hosted Archivo / Public Sans /
  IBM Plex Mono, tokens in `src/design/tokens.css`.
- Dashboard: work-waiting block with the highest-risk next document, signals (rule errors, high anomalies,
  duplicates), received-vs-decided chart, pipeline by status, value by currency, next-up list, work activity (sign-ins
  filtered out).
- Documents: supplier, amount and document date columns; sortable headers; upload-date range filter; applied-filter
  chips; the list refreshes itself while files are being read.
- Document detail: split workspace with the original PDF inline, tabs (Review / History / Details), one "Checks"
  list (rule findings, anomalies, duplicates), field editor that shows the previous value of edited fields and
  flags fields with findings, sticky decision bar.
- `window.prompt/confirm/alert` replaced by accessible dialogs (duplicate dismissal requires a reason in the dialog;
  reprocess and user deactivation ask in a dialog). Success notifications after saves and decisions.

### Added
- API (read-only, no schema change): list items and review-queue items carry `supplier_name`, `total_amount`,
  `currency`, `document_date` from the current extraction; `GET /documents` accepts `sort`
  (`newest|oldest|name|status|amount_desc|amount_asc`), `date_from`, `date_to`, and `q` also matches the supplier;
  `/dashboard/stats` adds `decisions_last_14_days` and `value_by_currency`. Six tests in `tests/test_listing.py`.
- nginx CSP: `frame-src blob:` (inline PDF viewer) and explicit `font-src 'self'`.
- Duplicates list names the document the duplicate was raised on (`document_filename`).
- `Retry-After` on every 429/503 from the API.

### Security (review round 6, Opus)
- nginx: per-IP request, login and connection limits; body/header timeouts; `Permissions-Policy`, COOP.
- Compose: bounded tmpfs and memory/pids limits everywhere; API no longer published on the host
  (`compose.dev.yml` for development); `migrate` gets only `DATABASE_URL` and is hardened.
- Migration `0003`: app role loses access to `alembic_version` and UPDATE/DELETE on `audit_events`.
- List/dashboard amount queries scoped to the organisation and guarded against malformed stored values;
  `date_to=9999-12-31` and huge `page` no longer cause 500s.
- UI: an expired session while loading the PDF returns to sign-in; a server error no longer signs the user out.
- `.dockerignore` excludes `.env*` from both build contexts.

### Security (review rounds 2–4, all by Opus)
- PDF parsing moved to a separate process: no secrets in its environment, wall-clock timeout, output size cap,
  Linux memory/CPU/file/process limits; at most `MAX_CONCURRENT_PDF_INSPECTIONS` parses at once (503 beyond).
- Duplicate detection serialised per organisation (PostgreSQL advisory lock) and repeated at approval; a duplicate
  found at approval refuses the approval (409) and is shown on reload.
- Approval and corrections are separate steps; four-eyes rule on amounts, identifiers and type changes; confirmed
  duplicates can never be approved; moving a bill to a non-financial type raises a blocking anomaly.
- Document row locks are `FOR NO KEY UPDATE` (fixes a deadlock with the dedup lock); errors while saving results
  no longer leave jobs stuck; settings validator ties the stale-job threshold to the worst-case runtime.
- New settings: `PDF_PARSE_TIMEOUT_SECONDS`, `PDF_PARSE_MEMORY_MB`, `MAX_CONCURRENT_PDF_INSPECTIONS`.

### Added
- PDF upload with server-side validation (magic bytes, size streaming cap, page limit, encrypted/malformed rejection),
  private storage under server-generated keys, SHA-256 fingerprint.
- DB-backed job queue and worker with retries, backoff, stale-job recovery; optional inline processing.
- Text extraction (pypdf), scanned-PDF detection and Claude PDF-vision fallback.
- Claude analysis via the Anthropic SDK: classification and structured extraction under a closed JSON schema,
  refusal / max_tokens handling, server-side refusal fallback, typed retryable vs permanent errors.
- Offline `MockAnalyzer` (default) so the system runs with no credentials.
- Prompt-injection defences: delimited untrusted text, no model tools, heuristic scanner, forced review.
- Normalisation, business-rule validation, anomaly detection, multi-signal duplicate detection.
- Review workflow: versioned corrections, approve/reject with comments, optimistic locking, gated approval.
- Organisations, roles (admin / reviewer / uploader), JWT auth, Argon2id, login and upload rate limits.
- Audit trail for every state change; dashboard statistics, activity, review queue, issues view.
- React + TypeScript dashboard with light/dark themes.
- Alembic migrations `0001_initial_schema` and `0002_audit_append_only` (PostgreSQL triggers).
- Dockerfiles, docker-compose with least-privilege DB role, GitHub Actions workflow (not yet run).
- Documentation set.

### Security (from the independent review — see SECURITY.md)
- Late worker runs can no longer overwrite newer results or approved documents.
- Confirmed duplicates and high-severity anomalies block approval; dismissing a strong duplicate needs a comment.
- Separation of duties (`ALLOW_SELF_APPROVAL`, default false).
- Corrections re-run duplicate detection and amount/supplier anomalies.
- Billing terms in a document classified as non-financial raise an anomaly; auto-approve narrowed.
- Stale jobs out of attempts fail instead of looping.
- Login per-IP limit counts failures only; trusted proxy configured; limiter memory bounded.
- Login IPs hidden from non-admins; compose defaults to production; placeholder secrets rejected.
