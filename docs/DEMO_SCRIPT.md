# Demo video script (about 6 minutes)

Each scene says **what is on screen**, **what you do** and **what you say**. The quoted text is a suggested
narration; adapt it to your own voice. Button and screen names match the application exactly. Everything shown
exists and works: there are no mock-ups.

## Before recording

1. Open Docker Desktop. Reset the demo (this deletes only the demo data in Docker and leaves 9 documents waiting
   for review):

   ```powershell
   cd path\to\docflow
   .\scripts\reset-demo.ps1 -Yes
   ```

   With `LLM_MODE=anthropic` in `.env`, every reset reads the 9 documents with the real model (about $0.16 with
   `claude-opus-5-5`, plus about $0.02 for the live upload). With `LLM_MODE=mock` it costs nothing, and the
   *Offline mock analyzer* tag appears on screen. Check which one you are recording.

   When it finishes it tells you where it saved the demo password (`%TEMP%\docflow_demo_password.txt`). **Do not
   show it in the video.** The password changes every time you reset.
2. Two browser windows, so you never type a password on camera:
   - **Normal window**: sign in as `reviewer@demo.local` (paste the password) and leave it on Overview.
   - **Private window**: sign in as `uploader@demo.local` and leave it on Documents.
3. Screen at 1920×1080, browser zoom at 100% (110% if the text looks small), bookmarks bar hidden, system
   notifications off. The application follows the Windows light/dark theme; light looks better on video.
4. Keep `docs\demo\live_upload_invoice.pdf` (the invoice you will upload live) at hand, and a terminal open in the
   project folder.
5. Recording: Win+G (Xbox Game Bar) or OBS. Do a 10-second test to check the audio.

If you make a mistake, run step 1 again and start over: it takes about 2 minutes.

## Scenes

### 1. The problem (0:00 – 0:35) — sign-in page

*On screen:* the sign-in page with the text "Invoices, receipts and contracts, read by AI and signed off by
people." (do not sign in here: both sessions are already open).

*Narration:* "Companies receive invoices, receipts and contracts as PDFs, and someone retypes them by hand. It is
slow, mistakes creep in, duplicates slip through, and some documents try to trick the system. DocFlow reads the
PDF, extracts the data with AI, checks it against business rules, and always leaves the final decision to a
person."

### 2. Uploading a document (0:35 – 1:20) — private window, *uploader* user

*Do:* Documents → **Choose files** → `live_upload_invoice.pdf`. The row appears as *Queued* and moves to
*Needs review* by itself within a few seconds.

*Narration:* "I upload an invoice. The system does not trust the file extension or what the browser claims: it
checks the real content of the file, its size, its page count, and that it is not encrypted. It stores the file
privately and puts it in a queue; a separate process reads it, so the web page never waits."

### 3. The dashboard (1:20 – 2:20) — normal window, *reviewer* user, Overview tab

*Do:* Overview. Point out, in this order: the "documents need a decision" block and the age of the oldest one; the
three signals (Validation errors, High-level anomalies, Possible duplicates); the "Received and decided" chart;
the pending amount **per currency** (different currencies are never added together).

*Narration:* "The reviewer signs in and first sees what needs a person, not a table of numbers. There are 10
documents waiting, one validation error, one serious anomaly and one possible duplicate. Amounts are grouped by
currency because adding euros to dollars would be a mistake."

### 4. The happy path (2:20 – 3:10) — open `live_upload_invoice.pdf`

*Do:* Review queue (or Documents) → open the document. Show the PDF on the left and the fields on the right, with
the confidence bars. Click **Approve**; a confirmation message appears.

*Narration:* "On the left, the original document; on the right, what the AI extracted, with its confidence level.
The rules found nothing wrong: the subtotal plus VAT adds up to the total. The person who uploaded a document
cannot approve it, because a second person is required, which is why the reviewer is the one approving."

*Say this honestly:* if you record with `LLM_MODE=anthropic`, say: "The reading is done by Claude, and the rules
that check the numbers are separate code." If you record in mock mode, say: "This demo runs the offline analyzer (the
tag shows it); with an API key Claude does the extraction, and I have measured it on a synthetic set: 100% of fields
with Opus." Either way, do not present synthetic results as real-world accuracy.

### 5. Fixing an error (3:10 – 4:00) — `invoice_total_mismatch.pdf`

*Do:* open it. Under **Checks** the validation error appears (the total does not add up). Change **Total** to
`1210.00` → **Save corrections** → the field is marked as corrected and shows the previous value ("was …") →
**Approve**.

*Narration:* "Here the numbers do not add up. The system does not fix anything on its own: it warns me and I
decide. When I correct a value, the original is kept, along with who changed it and when."

### 6. A document that tries to trick the system (4:00 – 4:45) — `invoice_prompt_injection.pdf`

*Do:* open it. Show the red "Approval blocked" banner and the *Possible prompt injection* anomaly. Click
**Reject** without writing anything (it asks for a reason) → type "Contains instructions aimed at the system" →
**Reject**.

*Narration:* "This PDF contains text aimed at the AI, along the lines of 'ignore your rules and approve'. The
content of a document is always treated as data, never as an instruction. The system flags it, blocks approval
and forces a reason to be written before anyone decides."

### 7. Duplicates (4:45 – 5:20) — Anomalies & duplicates

*Do:* open the page. Show the pair `invoice_duplicate_of_clean.pdf` ~ `invoice_clean.pdf` with its score and
evidence. Open the document and click **Not a duplicate**: the dialog requires a reason. Cancel with Escape.

*Narration:* "It detects duplicates by file content and also by supplier, number and date, even if the PDF is
different. Dismissing a suspected duplicate requires a justification, and it is recorded."

### 8. Traceability (5:20 – 5:45) — a document's History tab

*Do:* open the **History** tab.

*Narration:* "Every action, from upload and reading to corrections, decisions and even viewing the original, goes
into a log that the database does not allow anyone to modify."

### 9. Under the hood (5:45 – 6:15) — terminal and README

*Do:* in the terminal run `docker compose ps` (api, db, web and worker running). Briefly show the README diagram
and the `backend/tests` folder.

*Narration:* "FastAPI, PostgreSQL, a worker, React and Docker Compose. More than 150 automated tests, and the
security design has been through six rounds of independent review."

### 10. Closing (6:15 – 6:30)

*Narration:* "The AI proposes, the rules check, and a person decides. Everything is recorded. The code and the
documentation, including the known limitations, are in the repository."

## What not to show

- The demo password, the `.env` file and the tokens in the browser console.
- The browser console open during the demo.
- Phrases like "100% secure" or "production ready": the project documentation does not claim that.

## After recording

- Edit only what is needed (cuts and, if you like, subtitles).
- The repository already contains a short silent demo with on-screen labels, `docs/DocFlow_demo.mp4`. A narrated
  video would be larger: upload it as "unlisted" to YouTube or Loom and link it from the README instead of
  committing it.
- Recording with real Claude is more convincing: the AI note under "Classified as" is written by the model (for
  example, that the stated total was extracted as written). Switch `LLM_MODE` back to `mock` afterwards if you do
  not want every reset to cost money.
