# Architecture

## Components

| Component | Tech | Role |
|---|---|---|
| `api` | FastAPI, SQLAlchemy 2, Pydantic 2 | HTTP API under `/api/v1`, auth, upload validation, review, dashboard |
| `worker` | same codebase, `python -m app.worker` | Claims jobs from the DB queue and runs the processing pipeline |
| `db` | PostgreSQL 16 | All state: users, documents, extractions, jobs, audit trail |
| storage | local filesystem volume | Original PDFs under server-generated keys `<org_id>/<uuid>.pdf` |
| `web` | React 19 + TypeScript + Vite, served by nginx | Dashboard, upload, review UI; nginx proxies `/api` |
| LLM | Anthropic SDK (`claude-opus-5-5` default) or offline `MockAnalyzer` | Classification + structured extraction |

There is no message broker: the job queue is a PostgreSQL table, claimed with `FOR UPDATE SKIP LOCKED`.
That keeps the deployment to one stateful service; it is adequate for moderate volume (see HANDOFF.md).

## Backend layout

```
backend/app/
  main.py            create_app(): middleware, CORS, error handlers, routers
  config.py          pydantic-settings Settings (all config from env)
  models.py          SQLAlchemy models, enums, constraints, partial unique indexes
  schemas.py         API request/response models
  deps.py            auth dependencies, role checks, tenant-scoped document lookup
  security.py        Argon2id, JWT, sliding-window rate limiter
  middleware.py      correlation id, body-size guard, security headers, access log
  api/               auth.py, documents.py, dashboard.py (+ health)
  services/
    pdf.py           magic-byte check, pypdf inspection, text extraction, SimHash
    storage.py       staged writes, safe keys, path-traversal guard
    llm.py           JSON schema, system prompt, AnthropicAnalyzer, MockAnalyzer, output parsing
    injection.py     heuristic prompt-injection scan
    normalize.py     dates, amounts (Decimal), currencies, identifiers
    validation.py    business rules → errors / warnings
    anomalies.py     anomaly detection
    duplicates.py    multi-signal duplicate detection
    pipeline.py      process_job: the three-phase processing pipeline
    review.py        corrections, approve/reject, blocking-issue checks
    jobs.py          enqueue, claim, stale requeue, retry backoff
    audit.py         audit event writer
  worker.py, cli.py, samples.py
```

## Processing pipeline (`services/pipeline.py`)

The pipeline never holds a database transaction open while waiting on the LLM.

1. **Load (short transaction).** Mark the job and document `processing`, read the PDF bytes.
2. **Analyse (no transaction).** Extract text with pypdf. If the average text per page is below
   `SCANNED_CHARS_PER_PAGE_THRESHOLD` (40), the PDF is treated as scanned and, when `LLM_ALLOW_PDF_VISION`, sent to Claude as a PDF
   document block; otherwise it goes to manual review. Text is truncated to `MAX_LLM_TEXT_CHARS`. The injection
   scanner runs over the text. The analyzer returns a schema-constrained JSON object that is re-validated with Pydantic.
3. **Persist (one transaction).** Normalise values, write a new classification and extraction version, run
   validation, anomalies and duplicate detection, compute review reasons, set status, write audit events.

Failures: transient errors (timeouts, 429, 5xx) are retried with exponential backoff (30 s · 2ⁿ⁻¹, capped at
15 min) up to `JOB_MAX_ATTEMPTS` (3); permanent errors (bad request, auth, refusal, unreadable PDF) mark the job and
document `failed`. Jobs stuck in `running` past `JOB_STALE_AFTER_SECONDS` (600) are requeued.

## Data model (main tables)

- `organizations`, `users` (role: admin / reviewer / uploader; `is_active`)
- `documents` — status, sha256, display filename, storage key, page count, `text_simhash`, `review_reasons`,
  `version` (optimistic lock via SQLAlchemy `version_id_col`)
- `classifications` — append-only; partial unique index allows one `is_current` per document
- `extractions` → `extracted_fields` — append-only versions; `source` = ai | human; one current per document
- `validation_results`, `anomalies`, `duplicate_candidates` (status open / confirmed / dismissed)
- `reviews` — decision, comment, reviewer, acknowledged issues
- `processing_jobs` — partial unique index: at most one queued/running job per document
- `audit_events` — actor, action, entity, details (no document text), correlation id

Enums are stored as constrained VARCHAR with CHECK constraints so they can evolve with plain migrations.

## Key design decisions

| Decision | Why |
|---|---|
| Human review is the default for every document | Requirement: AI output must not become approved data on its own. `AUTO_APPROVE_CLEAN_DOCUMENTS` exists but is off, and even when on, it only applies to documents with zero issues from a real model. |
| Corrections create a new extraction version | Original AI output stays inspectable; nothing is silently overwritten. |
| Approval blocked by validation errors, strong or confirmed duplicates, and high anomalies | Unless the reviewer explicitly acknowledges the issues with a comment, which is audited. The uploader cannot approve their own document. |
| Results written only by the owning worker run | Phase 3 re-checks job ownership under a row lock, so a run that outlived its lease writes nothing. |
| No tools given to the model, closed output schema | Document text cannot make the model take actions; the worst it can do is produce wrong field values, which validation and review catch. |
| DB-backed queue | One fewer moving part; transactional enqueue with the upload. |
| Mock analyzer as default | The system runs end to end without credentials or cost; mock output is always labelled and forced into review. |
| Idempotency keys on upload and review | A client that loses the answer can retry without creating a second document or hitting a version conflict. The key is stored in the same transaction as the effect (so a crash leaves neither or both), only as a SHA-256 fingerprint plus the resource id, scoped to organisation + user + operation, for 24 hours. Same key and request: the current state of the resource comes back with `Idempotent-Replayed: true`. Same key, different request: 422. Failed requests store nothing. Parallel twins are serialised by the document row lock (review) or the unique constraint (upload). |
| Sessions that the server can end | Each user has a `token_version`, copied into every token. Logging out, changing a password or an admin reset raises it, and any token carrying an older number is refused on the next request. It is per user (all devices), not per token, which avoids a denylist table. Tokens issued before the field existed count as version 0. |
| CSV export escapes formulas; deletion keeps a trace | A spreadsheet runs a cell that starts with `=`, so text from PDFs is prefixed with an apostrophe. Deleting a document removes rows and file but the audit event keeps the hash, size, reason and actor, never the name or contents. Retention only touches finished documents. |
| Decimal for money | No float rounding in totals checks. |

## Frontend

`frontend/src`: `api/` (typed client, token store), `auth/`, `components/` (UI kit, SVG charts), `pages/`
(Login, Dashboard, Documents, DocumentDetail, ReviewQueue, Issues, Users). Plain CSS design system in
`styles.css` with light/dark themes; status is always shown as icon + label, never colour alone.
