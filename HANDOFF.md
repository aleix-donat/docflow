# Handoff

State as of 2026-12-12. This is a working prototype, not a production-ready or fully secure system.

## Done and verified (commands actually run, results observed)

- Backend: FastAPI app, worker, pipeline, review workflow, auth, tenancy, audit trail, dashboards.
  **239 pytest tests pass on PostgreSQL 16; 236 pass + 3 PostgreSQL-only skipped on SQLite**; ruff clean; mypy
  clean (40 files). `backend/evals` is an accuracy evaluation on 30 synthetic documents (results in the README and TESTING.md).
- Migrations: `0001` (schema), `0002` (audit append-only triggers), `0003` (narrower app role), `0004` (idempotency keys), `0005` (user token version). Upgrade, downgrade
  to base, upgrade again and `alembic check` all pass on PostgreSQL. Least-privilege role and audit triggers checked by script.
- Frontend: React/TS, redesigned with its own design system ([frontend/DESIGN.md](frontend/DESIGN.md)). 34 vitest
  tests pass; tsc, eslint clean; production build succeeds. Browser QA against the real API + worker + PostgreSQL:
  every page at 1440px, 768px and 375px, light and dark; a full review (correct the total, save, confirm the
  duplicate in the dialog, reject with a comment) with the original PDF shown inline; text contrast measured.
- Manual end-to-end run on Windows: API + worker + Vite UI against PostgreSQL with the mock analyzer and the 9
  synthetic PDFs; correction and approval through the UI; approval blocking shown after the security fixes.
- Six review rounds by separate read-only Opus agents (security, architecture, then verification of each round
  of fixes). Every critical/high/medium finding was fixed with regression tests, except those marked Open in
  [SECURITY.md](SECURITY.md), which lists every finding and its status.
- Docker Compose (Docker Desktop 29.10 on Windows 11 / WSL2): all images build; `db` healthy, `migrate` applies
  0001–0005 and exits 0, `api` healthy, `worker` and `web` up. `create-demo-users` and the 9 samples through the
  API give the same outcomes as the local run. Through nginx on :8080 the UI works with the shipped CSP (inline PDF
  from `blob:`, self-hosted fonts, no console errors). Checked: api/worker run as `app` on a read-only filesystem,
  the database port is not published, the API's interactive docs are off in production, `app_user` cannot CREATE, audit rows cannot be
  updated.
- Three workers against PostgreSQL (Docker, `--scale worker=3`): 54 uploads processed 19/18/17 per worker, every
  job succeeded on its first attempt, no document processed twice, one current extraction each.
- Sixth Opus review (deployment, frontend auth, PDF preview, redesign API) after Docker ran: one medium and several
  low findings, fixed or recorded as open in SECURITY.md (round 6). Re-checked in Docker afterwards: port 8000
  closed, new headers present, 0003 applied, `migrate` gets only `DATABASE_URL`, nginx returns 429 with
  `Retry-After`, full review flow (blocked approval, duplicate confirmed, rejection) through nginx.
- PDF parsing isolated in a separate limited process (see SECURITY.md for what it does and does not protect).

## Written but NOT verified

| Item | Why not verified | How to verify |
|---|---|---|
| `.github/workflows/ci.yml` | The repository is on GitHub, but the result of the first run has not been checked | Open the Actions tab of the repository and read the first run |
| Real Claude on messy, real-world documents; the server-side refusal fallback | Real Claude has run on 30 synthetic documents (Haiku 98.5%, Opus 100%) and through the full Docker pipeline on the 9 demo documents, scanned page included. Real calls cost money | Try a few real, anonymised documents; watch for refusals |
| UI in Firefox and Safari | Only a Chromium-based pane was used | Open the review screen in both; the PDF viewer is the browser's own |

## Features that need real credentials

- Claude classification and extraction (`ANTHROPIC_API_KEY`, `LLM_MODE=anthropic`). Without it, the offline mock
  analyzer runs: its output is labelled `mock-heuristic` and every document is forced into review.
- OCR of scanned PDFs (done by Claude PDF vision). Without a key, scanned documents go to manual entry.

## Known limitations

- No TLS, MFA or SSO. Sessions are ended per user (logout, password change or reset), not per device. No e-mail
  notifications, webhooks, e-mail intake or accounting integration; CSV export is the only way data leaves the system.
- In-process rate limiter (per API replica).
- Local-disk storage; no malware scanning; no encryption at rest beyond the host's.
- PDF parsing is process-isolated, but not a full sandbox (it can read files the app user can read; on Windows only
  the timeout applies). Upload inspection still runs during the request, bounded to 4 at a time.
- No worker heartbeat; no DB `lock_timeout`. Open items L2–L7 in SECURITY.md.
- Policy decision pending: should non-sensitive corrections that clear errors, or a dismissed duplicate, also require
  a second person before approval (review round 4, L4)?
- Duplicate field matching looks back over the 2,000 most recent documents (SHA-256 matching has no limit).
- Reprocessing makes a new AI extraction current over human corrections (history kept) — L4.
- Uploaders can read all documents in their organisation.
- Every load of the inline PDF preview writes a `document_file_accessed` audit event (intended: viewing is access).
  In development React StrictMode loads it twice per visit.
- The local demo database still lists the 9 samples uploaded before the project moved folder; their PDFs stayed in
  the old folder's `data/uploads`, so their preview shows "The original file is not in storage". Re-run
  `backend/scripts/demo_upload.py` on a fresh database to get a clean demo. The Docker stack has its own clean demo data.
- Only English/Spanish/German/French billing keywords in the classification cross-check.

## Recommended next steps (in order)

1. Run CI for real (needs a GitHub repository and the owner's authorization to push); fix whatever breaks. Docker
   Compose already runs locally. — Sonnet, medium effort.
2. Done on 2026-12-12: the evaluation set (see `backend/evals/results/`) and the Docker stack with
   `LLM_MODE=anthropic`. Next: record the demo with it, and grow the set with harder, messier documents. — Sonnet, medium.
3. Move upload inspection out of the request; stronger sandbox for the parser (seccomp/no network). — Sonnet to
   implement, **Opus review** (security).
4. TLS termination (then HSTS); pin CI actions by SHA, base images by digest, Python dependencies with hashes
   (SECURITY.md round 6 D6). Per-IP limits at nginx are done. — Sonnet.
5. Decide on reprocess semantics after human corrections (L4) and uploader read scope (L2). — product decision,
   then Sonnet.
6. Object storage with server-side encryption; malware scanning hook. — **Opus** for the design review.
7. httpOnly cookie sessions with CSRF protection instead of `sessionStorage` tokens. — Sonnet, **Opus review**.

## Model and effort allocation actually used

| Work | Model actually used | Note |
|---|---|---|
| Architecture, backend, AI pipeline, frontend, tests, Docker/CI, docs, fixes | Claude Sonnet 5.5 (main session) | Model reported by the environment when this file was written |
| Security review, architecture review, verification of each round of fixes (5 rounds), and a deployment/frontend review after Docker ran (round 6) | Opus (separate read-only agents, requested with the agent tool's `opus` model option) | A real model switch for those tasks; they read code only and ran nothing. The architecture was designed by Sonnet and reviewed afterwards by Opus |
| Fable | Not used | No problem judged exceptional enough |

## Tasks not reviewed with the recommended model

- Docker/nginx and the frontend auth model were reviewed by Opus in round 6 (after Docker ran).
- The Opus reviews covered the backend pipeline, review, PDF and config code; they did not test anything at runtime.

## Local environment notes (this build machine only)

- Python venv lived at a short path because of Windows long-path limits; PostgreSQL ran via the `pgserver` pip
  package (port changed between runs). Neither is part of the project.
- Demo users were created with a generated password that was never committed.
