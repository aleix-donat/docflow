# Testing

All test data is synthetic: PDFs are generated with reportlab (`app/samples.py`); no real documents are used.
The Claude API is never called in tests — `tests/fakes.py` provides a fake client that returns canned
responses, refusals, truncations and SDK exceptions.

## Backend (pytest)

```powershell
cd backend
pytest -q                                   # SQLite (default, no setup)
$env:TEST_DATABASE_URL="postgresql+psycopg://postgres@127.0.0.1:5432/docautomation_test"; pytest -q
ruff check app tests evals
mypy app evals
```

| File | Covers |
|---|---|
| `test_pdf_storage.py` | magic bytes, extension, encrypted/malformed/empty/too-many-pages PDFs, storage key and path-traversal guard, filename sanitising, SimHash |
| `test_validation.py` | normalisation (dates, amounts, currencies), each validation rule, tolerance edges |
| `test_llm.py` | output schema parsing, refusal and max_tokens handling, transient vs permanent errors, prompt delimiters, mock analyzer |
| `test_api_security.py` | auth, forged/expired tokens, role checks, cross-tenant 404s, rate limits, size limits (413/411), security headers, upload rejection cases |
| `test_workflow.py` | end to end: upload → process → review; corrections create versions; approval gating; optimistic-lock conflicts; duplicates; injection documents; retries and failure; scanned documents; auto-approve setting; pagination; inline mode |
| `test_listing.py` | document list filters, sorting, paging, extreme page numbers and dates, one organisation's malformed stored amount cannot break another's list (8 tests) |
| `test_evals.py` | the accuracy-evaluation set is valid (fields exist for their type, totals add up, the mismatch case does not), the offline run produces a report, and the real-API mode cannot send or bill anything without `--yes`, a key and under the document cap (50 tests) |
| `test_idempotency.py` | upload and review retries: same key returns the original result, different request is rejected, scoping per user, expiry and purge, failed requests keep the key usable, no orphaned file after a mismatch or a lost race, CORS; on PostgreSQL also 8 simultaneous identical uploads and reviews run once (24 tests) |
| `test_account_and_data.py` | logout and password changes end sessions (tokens from before the version field still work until logout, forged versions are refused), wrong current password is 422 not 401, rate limit on guesses, admin reset rules, CSV export (columns, filters, formula escaping, roles, tenant isolation, row cap, audit), deletion (cascade, file removed, audit without name or content, roles, in-flight refused, missing file tolerated) and retention (dry run, only finished and old documents, limit, input check) (30 tests) |
| `test_hardening.py` | regressions for the review rounds (29 tests): late worker cannot overwrite results, exhausted stale jobs fail, separation of duties, confirmed duplicates and high anomalies block approval, corrections re-run duplicate/anomaly checks, financial-keyword cross-check, login IP limiter counts failures only, IPs hidden from non-admins, production rejects placeholder secrets |

PDF parsing runs in a subprocess, which is why the whole suite takes about 4 minutes.

## Frontend (vitest + Testing Library)

```powershell
cd frontend
npm test; npm run typecheck; npm run lint; npm run build
```

`src/test/app.test.tsx` (34 tests): login and bad credentials, session drop on 401, dashboard loading/error/retry,
document list, upload with client-side rejection and server errors, document detail (fields, uncertainty,
validation, anomalies), corrections sent with the expected version, blocked approval reason, rejection needs a
comment, not-found and failure states, network failure, supplier/amount in the list and sorting through the API,
duplicate dismissal needs a reason in a dialog, reprocess confirmed in a dialog, value per currency on the
dashboard, the session kept when the server fails with something other than 401, idempotency keys sent on uploads and
reviews (one per upload, reused when the same decision is retried, new after a change) and a lost answer re-sent once
with the same key. The API is mocked.

## Results on 2026-12-12 (actual runs on Windows 11, Python 3.12, Node 22)

| Check | Result |
|---|---|
| pytest, SQLite | 236 passed, 3 skipped (the PostgreSQL-only lock test and the two parallel-request tests) |
| pytest, PostgreSQL 16 (throwaway container) | 239 passed, none skipped |
| dependency audit | `pip-audit -r requirements.txt`: no known vulnerabilities; `npm audit --omit=dev`: 0 vulnerabilities. Both only know published advisories |
| ruff (`app tests evals`) | all checks passed |
| mypy `app evals` (strict defs) | no issues in 40 files |
| evaluation, offline mock analyzer, 30 synthetic documents | 74.5% of fields correct (149 of 200), 3 of 4 instruction attacks flagged, 0 false alarms, 0 invented values |
| evaluation, real `claude-haiku-5-5` (2026-12-12) | 197 of 200 fields (98.5%), types 29 of 29, 4 of 4 attacks flagged, 0 false alarms, 0 invented values, about $0.013 |
| Docker stack with `LLM_MODE=anthropic` (2026-12-12): 9 demo documents read by `claude-opus-5-5` through nginx, worker and PostgreSQL | all 9 reached the expected state: clean invoice with no findings, total mismatch blocked with the rule error, prompt injection blocked and flagged, duplicate flagged, scanned page read through PDF vision (no legible text, low confidence). 19,945 input / 3,789 output tokens, about $0.16 |
| evaluation, real `claude-opus-5-5` (2026-12-12) | 200 of 200 fields, types 29 of 29, 4 of 4 attacks flagged, 0 false alarms, 0 invented values, about $0.50 |
| alembic upgrade → downgrade base → upgrade → check (PostgreSQL, 0001–0005) | passed, no drift |
| least-privilege DB role (DML allowed, CREATE/DROP denied) | passed |
| audit append-only triggers (UPDATE/DELETE rejected) | passed |
| vitest | 34 passed |
| browser QA of the redesign (real API + worker + PostgreSQL, Chromium pane) | all pages at 1440 / 768 / 375px, light and dark; review flow end to end; no console errors on a clean load; text contrast ≥ 4.5:1 after two token fixes |
| tsc, eslint, vite build | clean / succeeded |
| manual end-to-end (API + worker + UI, mock analyzer, 9 sample PDFs) | all reached the expected review state; correction + approval through the UI worked; after the security fixes, the injection document showed "Approval blocked" with the reason |
| `docker compose build --no-cache` then `scripts/reset-demo.ps1` from empty volumes | all 4 images built; stack healthy; 3 users and 9 documents ready in about 40 s |
| account and data tools through nginx on a rebuilt stack (curl, Docker): CSV export with the right headers and 403 for uploaders; logout makes two tokens of the same user 401; a wrong current password is 422, a right one revokes the old token and issues a new one; an admin reset works and a reviewer's is refused; delete is 403 for reviewers, 422 without a reason, 204 for an admin and the file disappears; `purge-documents` as a dry run changes nothing and with `--yes` deletes only the aged finished document, with a system audit event |
| idempotency through nginx (curl, Docker): 3 uploads with one key create 1 document and replays show the current status; the same key with another file is 422; 3 approvals with one key write 1 `review_approved` event, without a key the repeat is 409; `app_user` can use the new table |
| through nginx on a fresh stack (curl) | no token, bad token and wrong password: 401; a text file renamed `.pdf`: 415; the uploader approving their own upload: 403; stale version: 409; reviewer approval: 200 with `document_uploaded`, `processing_started`, `processing_completed` and `review_approved` in the audit trail; reviewer on `/users`: 403; API port 8000 closed; security headers present; `index.html` sent with `Cache-Control: no-cache` |
| `docker compose up --build` (Docker Desktop 29.10, WSL2) | all services up; migrations applied; 9 samples processed with the same outcomes; UI through nginx with the production CSP works, no console errors; non-root, read-only, DB not published, the API's interactive docs are off in production (`/openapi.json` is 404; nginx answers `/docs` with the app shell); after the round-6 fixes: API not published, nginx 429 + `Retry-After`, review flow end to end through nginx |
| 3 workers in Docker, 54 concurrent uploads (with `Retry-After` back-off) | all succeeded first time, 19/18/17 per worker, nothing processed twice |

GitHub Actions: the owner reported all workflow runs green on 2026-12-15; the assistant did not read the logs.

Warning seen: PyJWT `InsecureKeyLengthWarning`, raised on purpose by a test that forges a token with a short key.

## Not tested

- The quickstart scripts on macOS and Linux (`scripts/quickstart.sh` was run on Windows with Git Bash only).
- Real Claude on real, messy documents and the server-side refusal fallback. Real Claude has been run on the 30 synthetic documents and, through the full Docker pipeline, on the 9 demo documents (scanned page included); nothing real has been tried.
- The CSV opened in Excel or Sheets (the formula escaping is tested on the file's content, not in a spreadsheet program).
- Load beyond ~50 documents and long-running soak tests.
- Browser coverage beyond one Chromium-based pane; no automated accessibility audit.
