# DocFlow — AI business document automation

DocFlow takes business PDFs (invoices, receipts, contracts, reports), extracts their text, asks Claude to classify
them and pull out structured fields, checks the result against business rules, flags anomalies and likely
duplicates, and puts every document in front of a human reviewer before its data counts as approved.
Everything that happens to a document is written to an audit trail.

```
upload PDF ─► validate (magic bytes, size, pages, encryption) ─► private storage ─► job queue
   ─► worker: extract text ─► Claude (or offline mock) classify + extract under a closed JSON schema
   ─► normalise ─► validate rules ─► anomalies + duplicates ─► PostgreSQL
   ─► review queue ─► reviewer corrects / approves / rejects ─► dashboard + audit trail
```

**Status:** working prototype. Backend and frontend tests pass locally and the full Docker Compose stack has been
run end to end. The GitHub Actions workflow has **not** been run yet (the repository has not been published), and
real Claude has been run on the 9 demo documents through the full Docker stack and on the 30-document accuracy
evaluation below, all synthetic; it has not seen real-world documents — see [HANDOFF.md](HANDOFF.md).

## Quick start with Docker (verified with Docker Desktop on Windows 11)

```bash
cp .env.example .env        # replace POSTGRES_PASSWORD, APP_DB_PASSWORD, JWT_SECRET (placeholders are refused)
docker compose up --build -d
docker compose exec api python -m app.cli create-demo-users   # prints a generated password once
```

Open http://localhost:8080 and sign in as `reviewer@demo.local`. The API is only reachable through nginx at
http://localhost:8080/api/v1. To load the synthetic samples (as the uploader; they then wait for review):

```bash
cd backend
DEMO_PASSWORD=... python scripts/demo_upload.py --api http://localhost:8080/api/v1 --samples ../samples
```

`docker compose -f docker-compose.yml -f compose.dev.yml up -d` also publishes the API on 127.0.0.1:8000
(development only: it bypasses nginx's limits).

## Quick start without Docker (verified on Windows 11)

Needs Python 3.12+, Node 22+, and a PostgreSQL 16 server. Full details, including a no-install PostgreSQL option,
are in [DEVELOPMENT.md](DEVELOPMENT.md).

```powershell
cd backend
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env          # edit DATABASE_URL
alembic upgrade head
python -m app.cli create-demo-users
uvicorn app.asgi:app --port 8000          # terminal 1
python -m app.worker                      # terminal 2
cd ..\frontend; npm ci; npm run dev       # terminal 3 → http://localhost:5173
```

## Safe retries (idempotency keys)

`POST /documents` and `POST /documents/{id}/review` accept an optional `Idempotency-Key` header (8 to 128 characters).
If the answer is lost and the client sends the same request again with the same key, the server does not upload or
decide twice: it returns the current state of the document with `Idempotent-Replayed: true`. The same key with a
different file or decision is rejected with 422. The web app sends a key on every upload and review and re-sends
once if the connection drops. Details and limits: [ARCHITECTURE.md](ARCHITECTURE.md), [SECURITY.md](SECURITY.md).

```bash
curl -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: upload-2026-12-13-001" \
     -F "file=@samples/invoice_clean.pdf;type=application/pdf" http://localhost:8080/api/v1/documents
```

## Accounts, export and deletion

- **Sign out** ends every session of that user on the server, not only in the browser. **Change password** (key icon in
  the sidebar) asks for the current password, signs the user out on other devices and keeps this session. An admin can
  **reset a colleague's password** from the Users page; their sessions end too.
- **Export CSV** (Documents page, reviewers and admins) downloads the list with the filters currently applied, up to
  10,000 rows. Cells that start with `=`, `+`, `-` or `@` are prefixed with an apostrophe so a spreadsheet cannot run
  a formula that a PDF put in a file name or supplier. Every export is recorded in the audit trail.
- **Delete a document** (admins, from its page) removes the file, the extracted data, checks and reviews. A reason is
  required; the audit trail keeps who, when, why, the file hash and size, but not the name or contents.
- **Retention:** `python -m app.cli purge-documents --older-than-days 365` counts approved, rejected or failed
  documents older than that and changes nothing; add `--yes` to delete them. Documents waiting for review, queued or
  being processed are never touched. In Docker: `docker compose exec api python -m app.cli purge-documents ...`.

## Using real Claude

The default `LLM_MODE=mock` uses an offline regex heuristic: no API calls, no cost, and every result is labelled
`mock-heuristic` and forced into review. To use Claude set `LLM_MODE=anthropic` and `ANTHROPIC_API_KEY`.
**Each processed document is a paid API call.** Model defaults to `claude-opus-5-5` (`LLM_MODEL`), effort
`medium` (`LLM_EFFORT`).

### Measuring accuracy

`backend/evals` holds 30 synthetic documents (English, Spanish and German; several currencies and number formats;
receipts, contracts, reports, a scanned page and four documents that try to instruct the AI) together with the
values a correct reading must return. From the `backend` folder:

```
python -m evals.run_eval --mode mock                                   # free, offline baseline
python -m evals.run_eval --mode anthropic --model claude-haiku-5-5     # prints the estimated cost and stops
python -m evals.run_eval --mode anthropic --model claude-haiku-5-5 --yes   # sends the documents (paid)
```

Results so far on this synthetic set (full reports in `backend/evals/results/`):

| Analyzer | Fields correct | Document type | Instruction attacks flagged | Invented values | Cost |
|---|---|---|---|---|---|
| Offline mock heuristic | 74.5% (149 of 200) | 22 of 29 | 3 of 4 | 0 | none |
| `claude-haiku-5-5` | 98.5% (197 of 200) | 29 of 29 | 4 of 4 | 0 | about $0.013 |
| `claude-opus-5-5` | 100% (200 of 200) | 29 of 29 | 4 of 4 | 0 | about $0.50 |

The three Haiku misses are one pattern: it dropped a trailing number from a supplier name ("Shady Consulting LLC 1").
The pages are clean and synthetic, so 100% here does not predict the same figure on real, messier documents.

The real mode needs `ANTHROPIC_API_KEY` (environment or `.env`), refuses to send anything without `--yes`, and
stops above `--max-docs` (default 40). It never prints the key and writes only metrics and field values to
`backend/evals/results/`. The documents are fictitious, so these numbers say how well extraction works on clean
synthetic pages, not on real-world scans.

## Documentation

| File | Contents |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, data model, pipeline, design decisions |
| [SECURITY.md](SECURITY.md) | Threat model, controls, known risks |
| [TESTING.md](TESTING.md) | Test suites, how to run them, latest results |
| [DEVELOPMENT.md](DEVELOPMENT.md) | Local setup, configuration, conventions |
| [CHANGELOG.md](CHANGELOG.md) | Version history |
| [HANDOFF.md](HANDOFF.md) | State of the work, unverified items, next steps, model allocation |
| [docs/DocFlow_project_guide.pdf](docs/DocFlow_project_guide.pdf) | Five-page guide to explain the project to anyone: what it does, the tools and languages used, plain-words glossary, security, measured results, limits and likely questions |
| [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) | Script for the demo video and `scripts/reset-demo.ps1` to reset the demo data |

API reference: http://localhost:8000/docs when `ENVIRONMENT=development` (local run, or Docker with `compose.dev.yml`).
