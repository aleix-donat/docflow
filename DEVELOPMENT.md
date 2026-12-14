# Development

## Prerequisites

Python 3.12+, Node 22+, PostgreSQL 16 (or Docker). Git is assumed for normal work.

## Backend

```powershell
cd backend
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env                    # set DATABASE_URL at least
alembic upgrade head
python -m app.cli create-demo-users       # admin@/reviewer@/uploader@demo.local; password printed once
uvicorn app.asgi:app --reload --port 8000
python -m app.worker                      # separate terminal; --once processes one job and exits
```

Set `PROCESSING_MODE=inline` to process uploads inside the API request (no worker; development only).

Other CLI commands:

```powershell
$env:ADMIN_PASSWORD="..."; python -m app.cli create-admin --email you@example.com --org "Your Company"
python -m app.cli generate-samples ..\samples
$env:DEMO_PASSWORD="..."; python scripts\demo_upload.py   # uploads the samples through the API
python -m app.cli purge-documents --older-than-days 365         # dry run: counts finished documents that old
python -m app.cli purge-documents --older-than-days 365 --yes   # deletes them permanently
```

Check the flags with `python -m app.cli --help`.

Checks to run before a commit (the CI runs the same):

```powershell
ruff check app tests evals; mypy app evals; pytest -q
python -m evals.run_eval --mode mock       # accuracy of the offline analyzer; real mode is described in the README
```

### Windows notes

- **Long paths.** If the project lives under a very long path, pip packages with compiled DLLs (SQLAlchemy,
  psycopg, argon2) can fail with "filename too long". Put the virtualenv at a short path
  (for example `C:\venvs\docflow`) or enable Windows long-path support.
- **PostgreSQL without an installer.** The `pgserver` pip package ships PostgreSQL binaries:
  ```powershell
  python -m venv C:\venvs\pg; C:\venvs\pg\Scripts\pip install pgserver
  C:\venvs\pg\Scripts\python -c "import pgserver; s=pgserver.get_server(r'C:\pgdata', cleanup_mode=None); print(s.get_uri())"
  ```
  Create the databases with `psql` from the same package or with any client, then point `DATABASE_URL` at it.

### Migrations

```powershell
alembic revision --autogenerate -m "describe change"   # review the generated file by hand
alembic upgrade head
alembic check                                          # fails if models and migrations drift
```

In Docker, migrations run as the database owner in the one-shot `migrate` service; the API and worker connect
as `app_user`, which has data access but cannot change the schema.

## Frontend

```powershell
cd frontend
npm ci
npm run dev          # http://localhost:5173, proxies /api to http://localhost:8000 (VITE_API_PROXY overrides)
npm test; npm run typecheck; npm run lint; npm run build
```

## Configuration

All configuration comes from environment variables (or `backend/.env`); see `backend/.env.example` and
`backend/app/config.py`. With `ENVIRONMENT=production` the app refuses to start with the development JWT secret
or one shorter than 32 characters, and disables `/docs`.

## Conventions

- Backend: ruff (line length 130, security rules on), mypy with `disallow_untyped_defs`, typed SQLAlchemy 2 models.
  Every state change to a document writes an audit event (`services/audit.py`).
- Money is `Decimal`, never float. Dates are ISO strings in the API.
- Never log document text, tokens or passwords; the JSON log formatter redacts known sensitive keys, but don't rely on it.
- Frontend: no `dangerouslySetInnerHTML` (lint rule); status always shown as icon + label.
- Tests use synthetic documents only.
