# DocFlow: AI business document automation

**DocFlow reads business documents (invoices, receipts, contracts) with artificial intelligence, checks the result
with independent rules, and makes a person approve it before it counts.** The AI proposes, the rules check, a human
decides, and every step is recorded.

![The DocFlow overview screen: what needs a person right now](docs/images/overview.png)

**New here? Watch the demo first:** [docs/DocFlow_demo.mp4](docs/DocFlow_demo.mp4) (2½ minutes, no sound: labels on
screen explain each step). On GitHub, click the file to play it in the browser.

## The problem it solves

Companies receive invoices and receipts as PDF files, and someone retypes each one into a system. That is slow, people
make mistakes, the same invoice can arrive twice, and a document can even hide instructions meant to fool an AI.
DocFlow reads the PDF, extracts the supplier, dates, amounts and tax, checks that the numbers add up, flags anything
suspicious, and puts every document in front of a human reviewer. Nothing is approved automatically.

```
upload PDF ─► check the file ─► private storage ─► job queue
   ─► worker reads the text ─► Claude (or an offline mock) classifies and extracts the fields
   ─► rules: totals, dates, anomalies, duplicates ─► review queue ─► a person corrects / approves / rejects
   ─► dashboard, CSV export and an audit trail that cannot be edited
```

**Status: a working prototype, not a production product.** It has been tested only on made-up documents. The backend
and frontend test suites pass, and the whole stack has been run end to end in Docker. The GitHub Actions workflow
runs the same checks on every push; the repository owner confirmed all its runs were green on 2026-12-15. See [HANDOFF.md](HANDOFF.md) for what is and is
not verified.

## Try it in 5 minutes

**You only need [Docker Desktop](https://www.docker.com/products/docker-desktop/)** (free for personal use; it also
works on macOS and Linux). No programming tools, no API key and no money: the demo uses an offline analyzer by default.

1. **Download the project:** click the green **Code** button on GitHub, then **Download ZIP**, and unzip it. (Or, if
   you use git: `git clone https://github.com/aleix-donat/docflow.git`.)
2. **Start Docker Desktop** and wait until it says it is running.
3. **Open a terminal in the project folder and run one command:**

   Windows (PowerShell):

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\quickstart.ps1
   ```

   macOS, Linux, or Git Bash on Windows:

   ```bash
   bash scripts/quickstart.sh
   ```

   The first run takes a few minutes while Docker builds the images. The script creates a `.env` file with random
   secrets, starts everything, creates three demo users, loads nine sample documents, and prints the password.
4. **Open http://localhost:8080** and sign in as `reviewer@demo.local` with the password the script printed (it is also
   saved in the file `.demo-password`).

To stop it: `docker compose down`. To wipe it and start over: `docker compose down -v`, then run the script again.

### A 10-minute guided tour

Sign in as **reviewer@demo.local**. The nine sample documents in the `samples` folder each show something different:

| Document | What it demonstrates | What to try |
|---|---|---|
| `receipt_coffee.pdf` | A clean receipt | Open it, compare the original (left) with the extracted fields (right), write a comment and **Approve** |
| `invoice_total_mismatch.pdf` | Subtotal plus tax does not equal the total | See "Approval blocked" and the rule error. Fix the total, or approve with a written reason |
| `invoice_prompt_injection.pdf` | Hidden text that tries to give orders to the AI | See the high-risk anomaly. The AI's output is checked and the text is treated as data, never as a command |
| `invoice_duplicate_of_clean.pdf` | The same invoice arriving twice | See the evidence for the match and choose **Confirm duplicate** or **Not a duplicate** (a reason is required) |
| `invoice_high_amount.pdf` | An unusually large amount | See the warning and the anomaly |
| `invoice_clean.pdf` | A clean invoice (the original of the duplicate) | Compare it with its copy |
| `contract_services.pdf`, `report_quarterly.pdf` | Other document types | See how they are classified |
| `scanned_invoice.pdf` | A page with no readable text | See low confidence and manual entry |

Then try these:

- **History tab** of a document you approved: who did what and when. The log cannot be edited, even by the application.
- **Documents → Export CSV:** download the list for a spreadsheet.
- **Uploader account** (`uploader@demo.local`): upload a PDF of your own (use only non-sensitive documents). The
  uploader cannot approve their own upload; a second person is required.
- **Admin account** (`admin@demo.local`): the **Users** page, where users are added, deactivated or given a new password.
- **Sign in as the uploader in a private window** to act as two different people at the same time.

In the default **mock mode** the reading is done by a simple offline heuristic: every result is labelled "Offline mock
analyzer, not Claude" and always goes to a human. The screenshots below were taken with the real model, so some values
differ from what you will see. See [Using real Claude](#using-real-claude) to switch it on.

| | |
|---|---|
| ![Approval blocked until a person fixes it or explains it](docs/images/approval-blocked.png) | ![The rule that fired: subtotal plus tax does not equal the total](docs/images/rule-error.png) |
| ![A hidden instruction in the document, flagged as a high-risk anomaly](docs/images/prompt-injection.png) | ![A possible duplicate, with the evidence for the match](docs/images/possible-duplicate.png) |

### If something goes wrong

| Problem | What to do |
|---|---|
| "Docker is installed but not running" | Open Docker Desktop and wait until it reports that it is running |
| "port is already allocated" or the page does not load | Another program uses port 8080. Close it, or run `docker compose down` and try again |
| The script says the API did not become ready | Run `docker compose logs api migrate` to see why. The first start can need a minute more on a slow computer |
| You lost the demo password | Run `docker compose down -v` and then the script again: it creates a new one |
| PowerShell refuses to run the script | Use the command exactly as shown, with `-ExecutionPolicy Bypass` |

## What it can do

- **For people using it:** upload PDFs and follow their status; review each document with the original beside the
  extracted data and a confidence bar per field; correct fields; approve or reject with a comment; search and filter;
  a dashboard of what needs attention; export to CSV; change your own password.
- **Safeguards:** nothing is approved automatically; the uploader cannot approve their own upload; totals that do not
  add up block approval; likely duplicates are flagged with evidence; hidden instructions inside a document are
  detected and ignored; financial data is never corrected silently.
- **For administrators:** three roles (uploader, reviewer, admin); deactivate users; reset a colleague's password;
  delete a document permanently with a recorded reason; a retention command that removes old finished documents.

## Technology

Python 3.12 with FastAPI, SQLAlchemy 2, Alembic and Pydantic; PostgreSQL 16; the Anthropic SDK (Claude); React 19 with
TypeScript and Vite; nginx; Docker Compose; pytest, vitest, ruff, mypy and ESLint; GitHub Actions. The
[project guide](docs/DocFlow_project_guide.pdf) explains each piece in plain words.

## Run it without Docker (for developers; verified on Windows 11)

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

To switch the Docker demo to Claude (optional, costs money; reading the 9 sample documents with `claude-opus-5-5`
costs about 16 US cents):

1. Create an API key in the [Anthropic Console](https://console.anthropic.com/) and keep it private.
2. In the `.env` file in the project folder set `LLM_MODE=anthropic` and `ANTHROPIC_API_KEY=` followed by your key.
   Never commit `.env` (it is already ignored by git) and never paste the key into an issue or a chat.
3. Start from a clean demo so the sample documents are read again: `docker compose down -v`, then run the quickstart
   script again. Every document you upload from now on is a paid call.

To go back to the free offline analyzer, set `LLM_MODE=mock` and repeat step 3.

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

## License

DocFlow is released under the [MIT License](LICENSE): you may use, copy, modify and distribute it, including for
commercial use, as long as the copyright notice is kept. It comes with no warranty, and it is a prototype that has
only been tested on synthetic documents (see the status above). The libraries and fonts it uses keep their own
licenses.

## Documentation

| File | Contents |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, data model, pipeline, design decisions |
| [SECURITY.md](SECURITY.md) | Threat model, controls, known risks |
| [TESTING.md](TESTING.md) | Test suites, how to run them, latest results |
| [DEVELOPMENT.md](DEVELOPMENT.md) | Local setup, configuration, conventions |
| [LICENSE](LICENSE) | MIT License |
| [CHANGELOG.md](CHANGELOG.md) | Version history |
| [HANDOFF.md](HANDOFF.md) | State of the work, unverified items, next steps, model allocation |
| [docs/DocFlow_project_guide.pdf](docs/DocFlow_project_guide.pdf) | Five-page guide to explain the project to anyone: what it does, the tools and languages used, plain-words glossary, security, measured results, limits and likely questions |
| [docs/DocFlow_demo.mp4](docs/DocFlow_demo.mp4) | The 2½-minute silent demo video (on-screen labels, no sound) |
| [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) | Script for recording a narrated demo, and `scripts/reset-demo.ps1` to reset the demo data |

API reference: http://localhost:8000/docs when `ENVIRONMENT=development` (local run, or Docker with `compose.dev.yml`).
