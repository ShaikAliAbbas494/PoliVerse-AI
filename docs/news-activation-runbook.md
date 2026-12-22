# PoliVerse AI — News Activation and Operations Runbook

Status of this document: written 2026-12-12 against the code in this
repository. Every command below either comes from `docs/database.md`
(the database safety runbook, which stays authoritative for anything
that touches the database) or was checked against the source files
named next to it. If the code changes, re-check the commands.

All backend commands run in `cmd.exe` from `backend\` with the virtual
environment, as in `docs/database.md`. `YOUR_DB_USER`, `YYYY-MM-DD` and
`D:\backups\...` are placeholders.

`psql`, `pg_dump` and `pg_restore` are installed in
`C:\Program Files\PostgreSQL\18\bin` but are **not on `PATH`** on this
machine: call them by full path (e.g.
`"C:\Program Files\PostgreSQL\18\bin\psql.exe"`), add that folder to
`PATH` for the session, or pass `--pg-restore` to `verify_backup.py`.

**Every step that touches the production database `poliverse_ai`, the
GNews account, `main.py` or the frontend live switch needs its own
explicit approval.** Nothing in this runbook is done automatically.

---

## 1. Current architecture and activation status

### Components

| Layer | Files | What it does |
|---|---|---|
| Provider client | `backend/app/services/gnews_client.py` | One fixed endpoint, `GET https://gnews.io/api/v4/search`. Key only in the `X-Api-Key` header. At most 10 results, query ≤ 200 characters, documented query syntax checked before sending. Retries only HTTP 429 and 5xx, at most 2 retries (backoff 1 s, 2 s; a provider Retry-After up to 10 s is honoured, a longer one is reported, not slept). Never retries 400/401/403, timeouts or network errors. Response capped at 2 MiB; connect timeout 5 s, read timeout 10 s. |
| Normalisation | `backend/app/services/news_normalizer.py` | Validates URLs (http/https, ≤ 2048 bytes), text, language and times. The article body is never stored. |
| Analysis | `backend/app/services/news_analysis_service.py` | Sentiment (the same RoBERTa model the YouTube analysis uses) and keyword-rule stance on title + description, **English only**. Other or unknown languages are stored as "not analysed". **Script safeguard** (`script_check`): even when GNews reports `en`, the text is analysed only if at most 10 % of its letters and marks are non-Latin script; Telugu or other non-Latin text is stored unchanged and marked not analysed, with a reason naming the script. |
| Storage | `backend/app/news_models.py`, `backend/app/news_crud.py`, migration `backend/alembic/versions/0002_news_tables.py` | Tables `news_articles` and `news_analyses` (one analysis per article and target). No foreign key or column links them to the YouTube tables. |
| Service | `backend/app/services/news_service.py` | Fetch flow, per-target cooldown (`FetchCooldown`), provider-wide daily-quota gate (`ProviderQuotaGate`), process-local daily request budget (`DailyRequestBudget`), readiness check, listing and summary. |
| API | `backend/app/routers/news_router.py` | `POST /news/fetch` (accepted only from this computer: `local_fetch_refusal`), `GET /news/articles`, `GET /news/summary`. |
| Frontend | `frontend/src/app/news/page.tsx`, `frontend/src/components/news/*`, `frontend/src/lib/newsModel.ts`, `frontend/src/api/news.ts` | The separate `/news` page. Sample data unless `NEWS_LIVE_API` is `true`. |

### Activation status (2026-12-12)

| Item | State |
|---|---|
| Production database `poliverse_ai` | Stamped at `0001_youtube_baseline`. **`0002_news_tables` is NOT applied**: the News tables do not exist. |
| `create_all()` | Removed. The API never creates tables. Startup only reads `alembic_version` and logs the migration status (`docs/database.md` §5 C). |
| News router | Implemented and tested, **not registered** in `backend/main.py`. |
| Frontend | `NEWS_LIVE_API = false`: `/news` shows clearly labelled sample data and sends no request. |
| `GNEWS_API_KEY` | **Not configured.** |
| Backend API | **Stopped.** |
| Tests | Offline backend suite, frontend suite and the guarded PostgreSQL suite (disposable database `poliverse_phase1_test`) pass. Nothing has been verified against production or the real GNews service. |

### What happens on each request (once active)

`POST /news/fetch {"target": "KCR"}`:

0. Local-only guard: the client must be on this computer (loopback address), the request must not have come through a proxy (no `Forwarded`, `X-Forwarded-For`, `X-Forwarded-Host` or `X-Real-IP` header), and a browser `Origin`, if sent, must be a loopback host. Otherwise **403 `fetch_not_allowed`**, before any database or provider work (§17).
1. Target resolved to its canonical key (`kcr`, `revanth reddy`, `brs`, `congress`, `bjp`); anything else is 400.
2. Readiness: both News tables must exist in the search path, else **503 `news_storage_unavailable`** (no cooldown starts).
3. Per-target reservation: one fetch per target at a time; after a provider attempt the target waits `NEWS_FETCH_COOLDOWN_SECONDS` (default 900) or the provider's longer Retry-After → **429 `cooldown`**.
4. Missing key → **503 `not_configured`**, no provider request.
5. **Immediately before every provider attempt, retries included:** the quota gate (while closed → **429 `rate_limited`** until the provider's reset), then the daily request budget (used up → **429 `rate_limited`** until 00:00 UTC; budget `0` → **503 `not_configured`**). A refused attempt is not sent and not counted.
6. Provider call (no database connection is held meanwhile), normalisation, analysis, then one short transaction that stores everything or nothing.

---

## 2. Configuration

### Backend (`backend/.env`, read once at start-up)

`backend/app/database.py` calls `load_dotenv()` when the application is
imported. It copies `backend/.env` into the process environment **without
overriding variables that are already set** in the shell. Values are
read once: **changing `.env` takes effect only after an API restart.**

| Variable | Read in | Required | Meaning |
|---|---|---|---|
| `DATABASE_URL` | `app/database.py`, `alembic/env.py`, `scripts/db/*` | yes | `postgresql+psycopg://YOUR_DB_USER:YOUR_DB_PASSWORD@localhost:5432/poliverse_ai`. Must use `postgresql+psycopg://` and carry no extra query parameters (see `docs/database.md` §1 and §4). It also decides which database Alembic protects. |
| `GNEWS_API_KEY` | `app/services/gnews_client.py` (`API_KEY_ENV`) | for fetching | GNews key. Backend only. Missing → every fetch answers 503 `not_configured` without contacting GNews; listing and summary still work. GNews documents keys as 32 characters `0-9a-f`. The client accepts at most 256 printable ASCII characters without spaces and refuses anything else as a configuration error. |
| `NEWS_FETCH_COOLDOWN_SECONDS` | `app/services/news_service.py` (`COOLDOWN_ENV`) | no | Per-target wait after a provider attempt. Default `900`. Accepted `0` … `86400`; anything else (text, negative, NaN, infinity) logs a WARNING and uses 900. Read once per process. |
| `NEWS_DAILY_REQUEST_BUDGET` | `app/services/news_service.py` (`BUDGET_ENV`) | no | GNews request **attempts** (retries included) this API process may make per **UTC** day. Default `50` (half the Free plan's 100). Accepted: whole numbers `0` … `100000`; `0` switches fetching off (503 `not_configured`). Anything else logs a WARNING and uses 50. Read once per process. **In memory only:** a restart resets it to 0 and every worker process has its own count, so it is **not** a durable or provider-wide daily limit (§10). |
| `ALEMBIC_DATABASE_URL` | `alembic/env.py` | no | **Overrides `DATABASE_URL` for Alembic.** It must not be set — neither in the shell nor in `backend\.env` — when migrating `poliverse_ai`. `set ALEMBIC_DATABASE_URL=` alone is **not** enough (see "Unsetting a variable" below). |
| `YOUTUBE_API_KEY`, `SQL_ECHO` | YouTube service, `app/database.py` | — | Unchanged by News. |

**Unsetting a variable does not override `backend\.env`.** In `cmd`,
`set NAME=` deletes `NAME` from that window's environment; it does not
set it to an empty value. `alembic/env.py` and `app/database.py` then
call `load_dotenv()`, which fills in every variable that is not set, so
a `NAME=...` line in `backend\.env` comes back. To make sure a variable
is really absent, it must be absent from **both** the shell and
`backend\.env`. Check the file by variable name only, without printing
any value (from `backend\`):

```
findstr /B /C:"ALEMBIC_DATABASE_URL=" /C:"MIGRATION_TEST_DATABASE_URL=" /C:"MIGRATION_TEST_CONFIRM=" /C:"WEB_CONCURRENCY=" .env >NUL && echo PRESENT - stop and review .env || echo absent
```

`absent` is required before §5's test runs and before §7. `PRESENT`
means at least one of these names is defined in `backend\.env`: open
the file in an editor (do not print it), remove or comment out the line
after review, and run the check again. (An `ALEMBIC_DATABASE_URL` that
names another database cannot migrate `poliverse_ai` by accident — the
upgrade refuses unless `approve_production` and the backup manifest
match the connected database — but it makes §7 fail with a confusing
refusal.)

`backend/.env.example` lists `DATABASE_URL`, `YOUTUBE_API_KEY`,
`SQL_ECHO`, `GNEWS_API_KEY`, `NEWS_FETCH_COOLDOWN_SECONDS` and
`NEWS_DAILY_REQUEST_BUDGET` (placeholders and defaults only).

### Frontend: `NEWS_LIVE_API` is a code constant, not an environment variable

```ts
// frontend/src/api/news.ts
export const NEWS_LIVE_API = false;
```

There is **no** environment variable for it: setting `NEWS_LIVE_API` in a
shell or `.env` file does nothing. Switching it means editing this line
and rebuilding the frontend (§13). The frontend never sees the GNews key:
it only calls the PoliVerse backend at `http://127.0.0.1:8000`
(`frontend/src/api/backend.ts`).

### CORS

`backend/main.py` takes the allowed origins from `CORS_ALLOWED_ORIGINS`
(`backend/app/cors_settings.py`). Unset, only `http://localhost:3000` and
`http://127.0.0.1:3000` are allowed. To open the site through this
computer's LAN address, list all three origins in `backend\.env` (a value
replaces the default) and put the bare host in `frontend\.env.local`:

```
# backend\.env
CORS_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,http://<LAN-IP>:3000
# frontend\.env.local (Next.js development server only)
NEXT_DEV_ALLOWED_ORIGINS=<LAN-IP>
```

Both are validated at startup: wildcards, paths, trailing slashes and
other malformed entries stop the API or `next dev` / `next build` with an
error. Restart the server after changing either file. A LAN origin in this
list does not allow `POST /news/fetch`, which stays local-only (§17).
The browser cannot
read the `Retry-After` response header (it is not exposed), so the page
uses `retry_after_seconds` from the JSON body instead, which the backend
always sends when known.

---

## 3. GNews plans: Free versus paid

Source: GNews documentation and FAQ (docs.gnews.io, gnews.io/faq),
checked 2026-12-11; pages last updated 14 Nov 2026. Re-check before
activating.

| | Free | Paid |
|---|---|---|
| **Permitted use** | **Non-commercial only** (personal, academic, evaluation). GNews: a commercial project requires a paid plan for as long as it uses the API. Developing and testing an integration that is not yet published or in production is not commercial use. | Commercial use. |
| Requests per day | 100 (resets 00:00 UTC; unused requests do not carry over) | 1,000 – 25,000 |
| Requests per second | 1 (more → HTTP 429) | 10 |
| Articles per request | 10 | up to 100 |
| Freshness | **Articles from the last 12 hours are not returned** | real time |
| History | last 30 days | since 2020 |
| Article content | cut to 250 characters | full (PoliVerse never stores the body anyway) |

**Decision required before activation:** is this deployment
non-commercial? If there is any commercial use, the Free plan must not
be used. This runbook does not make that decision.

Consequences for PoliVerse:

- **Free plan freshness:** a fetch can legitimately return nothing new
  for 12 hours after a story breaks. The page does not explain this yet
  (§17 Gaps).
- **Free plan budget:** one fetch = one request, plus up to two retries
  on 429/5xx. With 5 targets and the default 900 s cooldown, heavy use
  could reach 5 × 4 × 24 = 480 requests a day, far above 100. On the Free
  plan set a longer cooldown, e.g. `NEWS_FETCH_COOLDOWN_SECONDS=7200`
  (≤ 5 × 12 = 60 fetches a day per process). This is a recommendation
  calculated from the code, not a GNews rule.
- **Request budget:** independently of the cooldown, one API process
  makes at most `NEWS_DAILY_REQUEST_BUDGET` attempts (default 50) per
  UTC day, retries included, leaving headroom below the Free plan's
  100 for restarts, testing and other use of the same key. It is a
  local safety margin, not a guarantee: after a restart the count
  starts again at 0 (§10). Keep the budget below the plan's daily
  limit; on a paid plan raise it deliberately.
- **Paid plan:** the code still requests at most 10 articles
  (`FREE_PLAN_MAX_RESULTS` in `gnews_client.py`, `MAX_FETCH_RESULTS` in
  `app/news_schemas.py` and in `frontend/src/lib/newsModel.ts`). Raising
  it is a code change with its own review.

---

## 4. API-key setup (without exposing the key)

The key is entered **by the operator**, never pasted into chats, tickets,
commits, screenshots or frontend code.

1. Create the key in the GNews dashboard. A Free account must have a
   verified e-mail address, or GNews answers 403 (shown in PoliVerse as
   502 `provider_auth`).
2. Confirm `backend/.env` is ignored by Git:
   ```
   git check-ignore -v backend/.env
   ```
   It must print a `.gitignore` rule. If it prints nothing, stop.
3. Open `backend\.env` in an editor and add one line (no quotes, no
   spaces):
   ```
   GNEWS_API_KEY=<your 32-character key>
   ```
   Do not use `NEXT_PUBLIC_*` names, and do not put the key anywhere under
   `frontend\`.
4. Check that it is present and well-formed **without printing it**:
   ```
   venv\Scripts\python -c "import re; from dotenv import dotenv_values; v=(dotenv_values('.env').get('GNEWS_API_KEY') or '').strip(); print('GNEWS_API_KEY:', 'set' if v else 'MISSING', '| 32 hex characters:', bool(re.fullmatch('[0-9a-f]{32}', v)))"
   ```
5. Make sure no shell variable overrides it: `set GNEWS_API_KEY` should
   say the variable is not defined (a shell value wins over `.env`).
6. The key is used only after the next API start (§10).

What the code guarantees (tested): the key travels only in the
`X-Api-Key` request header; it is never in the URL. Error messages and
log lines pass through `redact()`, which removes the key, `apikey=`
values and `X-Api-Key:` values. `GNewsClient.__repr__` never shows it.
Provider error text is used only to classify errors and is never shown
or stored.

---

## 5. Pre-activation checklist

Tick every item before starting §6. Any "no" stops the activation.

- [ ] Plan decided (§3). If any commercial use: a paid plan.
- [ ] Written approval for: the production backup, the `0002_news_tables`
      upgrade, the `main.py` router change, the key, the live switch.
- [ ] `git status` reviewed; the activation changes (§9, §13) are
      prepared on a branch and reviewed, not mixed with other work.
- [ ] The `findstr` name check in §2 ("Unsetting a variable") prints
      `absent`, and `set WEB_CONCURRENCY` reports that the variable is
      not defined.
- [ ] Offline backend suite passes (from `backend\`). `DATABASE_URL` is
      pointed at an unreachable address on purpose, so no test can touch
      a real database. The `set NAME=` lines delete the variables from
      this window; they stay absent only because the `findstr` check
      above confirmed `backend\.env` does not define them either:
      ```
      set MIGRATION_TEST_DATABASE_URL=
      set MIGRATION_TEST_CONFIRM=
      set ALEMBIC_DATABASE_URL=
      set DATABASE_URL=postgresql+psycopg://nobody@127.0.0.1:1/blocked_test_run
      venv\Scripts\python -m pytest -q tests
      ```
      (`DATABASE_URL` set in the shell wins over `backend\.env`.) Close
      this `cmd` window afterwards (the overrides apply only to it).
- [ ] Guarded PostgreSQL suite passes on the disposable database only
      (`docs/database.md` §6; `MIGRATION_TEST_DATABASE_URL` and
      `MIGRATION_TEST_CONFIRM` naming `poliverse_phase1_test`).
- [ ] Frontend (from `frontend\`): `npm test`, `npx tsc --noEmit -p .`,
      `npm run build` all succeed.
- [ ] `pg_dump --version` is 18 or newer (the server is 18.4).
- [ ] At least 2× the database size free on the backup drive.
- [ ] The API and every other writer to `poliverse_ai` are stopped and
      will stay stopped until §8 is complete.
- [ ] Nobody else is running migrations, imports or YouTube collection.

---

## 6. Production backup and verification

Follow `docs/database.md` §5 A steps 1–3 exactly. Summary (the commands
are copied from there):

1. **Stop the API** and anything else writing to `poliverse_ai`. Keep
   it stopped until §8 is done: the backup check compares restored data
   with live data row by row, and the upgrade refuses to run if any
   YouTube row or sequence changed after the backup was verified.
2. **Back up:**
   ```
   pg_dump -U YOUR_DB_USER -h localhost -F c -f D:\backups\poliverse_ai_YYYY-MM-DD.dump poliverse_ai
   ```
3. **Verify the backup** (restores into its own new database
   `poliverse_restore_check_<time>_<random>`, compares, drops it again):
   ```
   venv\Scripts\python scripts\db\verify_backup.py --backup D:\backups\poliverse_ai_YYYY-MM-DD.dump --database poliverse_ai
   ```
   Result: `D:\backups\poliverse_ai_YYYY-MM-DD.dump.manifest.json`. It
   needs a role that may create databases and has SELECT on the YouTube
   sequences. Optional arguments (from `scripts/db/verify_backup.py`):
   `--pg-restore <path to pg_restore.exe>`, `--maintenance-db` (default
   `postgres`), `--keep-restore`, `--source-url-env` (default
   `DATABASE_URL`).
4. **The manifest expires after 24 hours.** If §7 does not run within
   24 hours, or anything wrote to the database meanwhile, repeat §6.
5. Keep the dump and the manifest **outside the repository** (they
   contain collected comments).

**Baseline report (§5 A step 4) is not needed again:** it was required
only for the stamp, which was done on 2026-12-11 (`docs/database.md`,
Status).

---

## 7. Protected migration to `0002_news_tables`

Run every command in this section from `backend\`, in one `cmd`
window, with the API and every other writer to `poliverse_ai` stopped.
This is `docs/database.md` §5 A step 6.

1. **Read-only pre-checks.** First repeat the `findstr` name check from
   §2 ("Unsetting a variable"); it must print `absent`, because
   `set ALEMBIC_DATABASE_URL=` below only removes the variable from
   this window and `load_dotenv()` would bring back a value from
   `backend\.env`:
   ```
   set ALEMBIC_DATABASE_URL=
   venv\Scripts\alembic current
   venv\Scripts\alembic heads
   ```
   `current` must print `0001_youtube_baseline`; `heads` must print
   `0002_news_tables (head)`. Anything else: stop.
2. **Optional schema snapshot before the upgrade** (read-only), used in
   §8:
   ```
   venv\Scripts\python scripts\db\check_baseline.py snapshot --url-env DATABASE_URL --out D:\backups\live_before_news.json
   ```
3. **Upgrade** (approved revision named twice; `head`, relative and
   partial revisions are refused by `alembic/env.py`):
   ```
   venv\Scripts\alembic -x approve_production=poliverse_ai -x approve_revision=0002_news_tables -x backup_manifest=D:\backups\poliverse_ai_YYYY-MM-DD.dump.manifest.json upgrade 0002_news_tables
   ```

What `alembic/env.py` and the migration check, in one transaction
(any failure rolls everything back and records no version):

- the connected server and database are the ones in the manifest;
- the manifest is sealed, < 24 h old, from a successful restore test;
- the live YouTube tables and sequences still equal the manifest's
  fingerprints (any write since the backup stops the upgrade);
- the database is already stamped;
- neither News table already exists anywhere in the `search_path`.

It creates only `news_articles` and `news_analyses` with their indexes
and constraints. It does not modify or drop any YouTube object.

**Never run** `alembic upgrade head` against `poliverse_ai` (refused), and
never use `--sql` for this unless you follow the offline rules in
`docs/database.md` §4.

---

## 8. Database verification after the migration

Still with the API stopped:

1. **Version:**
   ```
   venv\Scripts\alembic current
   ```
   Must print `0002_news_tables (head)`.
2. **Tables and rows** (read-only; `psql` prompts for the password):
   ```
   psql -U YOUR_DB_USER -h localhost -d poliverse_ai -c "SELECT version_num FROM alembic_version;"
   psql -U YOUR_DB_USER -h localhost -d poliverse_ai -c "SELECT count(*) FROM news_articles;"
   psql -U YOUR_DB_USER -h localhost -d poliverse_ai -c "SELECT count(*) FROM news_analyses;"
   psql -U YOUR_DB_USER -h localhost -d poliverse_ai -c "SELECT (SELECT count(*) FROM videos) AS videos, (SELECT count(*) FROM comments) AS comments, (SELECT count(*) FROM sentiments) AS sentiments, (SELECT count(*) FROM youtube_jobs) AS youtube_jobs;"
   ```
   Both News tables must exist and be empty. The YouTube counts must
   equal the values you record with the same query right before the
   backup in §6 (for reference, the last read-only check on 2026-12-11
   found videos 22, comments 4242, sentiments 8894, youtube_jobs 0;
   YouTube collection since then changes these).
3. **Schema difference** (if you made the snapshot in §7 step 2):
   ```
   venv\Scripts\python scripts\db\check_baseline.py snapshot --url-env DATABASE_URL --out D:\backups\live_after_news.json
   venv\Scripts\python scripts\db\check_baseline.py compare --expected D:\backups\live_before_news.json --actual D:\backups\live_after_news.json --report D:\backups\news_schema_diff.json
   ```
   This tool was written to compare against the baseline, so here it
   **prints `MISMATCH` by design**. Read the printed lines:
   - expected: `checked database already has an Alembic version` and
     `reference and checked database are the same database`;
   - expected: `unexpected in actual: ...` lines naming only
     `news_articles`, `news_analyses` and their own indexes, constraints
     and sequences;
   - **anything** naming a YouTube table, column, index, constraint or
     sequence (or any `missing in actual` line) is a failure: do not
     start the API; investigate, and if needed roll back (§15).

---

## 9. Registering the News router

A reviewed code change, separate from the migration. Do it only after
§8 passed.

1. In `backend/main.py`, add next to the other router imports:
   ```python
   from app.routers.news_router import router as news_router
   ```
   and after the existing `app.include_router(...)` lines:
   ```python
   app.include_router(news_router)
   ```
   Nothing else: do not import `app.news_models` into `main.py`, and do
   not add any `create_all`.
2. **Update the tripwire tests in the same change.** They deliberately
   assert that News is not yet registered and will fail after step 1:
   - `backend/tests/test_migration_safety.py`:
     `test_main_and_routers_unchanged_in_their_use_of_the_database`
     (asserts `"news_router" not in main`),
     `test_importing_the_application_does_not_register_news_tables`
     (asserts no `/news` path),
     `test_importing_the_news_router_creates_no_tables` (asserts no
     `/news` path on the main app);
   - `backend/tests/test_startup.py` (asserts no `/news` path at start-up).

   Change them to assert the **new** expectations: exactly
   `/news/fetch`, `/news/articles` and `/news/summary` are registered;
   importing and starting the application still creates no table and
   opens no connection at import time. Do not delete them.

   Already prepared, **no edit needed:**
   `backend/tests/test_news_api.py`:
   `test_news_router_registration_is_safe_in_both_states` (formerly
   `test_router_is_not_registered_in_main_and_uses_sync_handlers`, which
   asserted `"news" not in main.lower()` and would have failed after
   step 1). It accepts exactly two states of `main.py`: no mention of
   News at all, or the step 1 change — one
   `from app.routers.news_router import router as ...` and one
   module-level `app.include_router(...)` without prefix or options, no
   other News import and no `create_all`. In both states it checks that
   every News handler is synchronous and the router has exactly the
   three `/news` paths. A second `include_router`, an import without
   registration, a prefix, a conditional registration or importing
   `app.news_models` into `main.py` makes it fail.
3. Update `docs/database.md` (the **Status** list at the top and §5 C
   step 3) to say the upgrade ran and the router is registered.
4. Run the offline suite (§5) and the guarded PostgreSQL suite again.
   All must pass before §10.

---

## 10. Starting the backend: single worker only

Start command (from `backend\`). No start script exists in the
repository; this is the plain Uvicorn command for `main.py`'s `app`,
listening on the address the frontend calls (`frontend/src/api/backend.ts`):

```
set WEB_CONCURRENCY
venv\Scripts\uvicorn.exe main:app --host 127.0.0.1 --port 8000 --workers 1
```

`set WEB_CONCURRENCY` must report that the variable is not defined.
Uvicorn takes its default worker count from `WEB_CONCURRENCY` when that
variable is set, so without `--workers 1` a value inherited from the
system or user environment would silently start several worker
processes. `--workers 1` overrides it; keep it in the command (and in
any future start script or service definition) even though 1 is the
default.

**Run exactly one Uvicorn worker.** Never use `--workers` with a value
above 1, do not use `--reload`, and do not run several API processes
against the same GNews key. Nothing in the code enforces this: the
protections below assume it. Reasons:

- **The quota gate is process-local.** After a confirmed daily-quota
  exhaustion (GNews 403 "daily quota ... used up") the gate stops every
  target in *this process* until the UTC reset. Another worker process
  has its own gate and keeps calling GNews until it receives its own
  403.
- **The per-target cooldown and the "one fetch per target" reservation
  are process-local too.** N workers can fetch the same target N times
  and use N times the quota.
- **Neither is stored anywhere.** Restarting the API reopens the gate
  and clears all cooldowns. After a restart during quota exhaustion, the
  next fetch reaches GNews once more, gets 403 and closes the gate again
  (one wasted request). Avoid restart loops while the quota is used up.
- **The daily request budget (`NEWS_DAILY_REQUEST_BUDGET`) is
  process-local too.** It counts the attempts of *this process* since
  it started, per UTC day. A restart resets the count to 0 (the same
  day's earlier requests are forgotten); two workers can together make
  twice the budget; another program using the same key is not counted
  at all. It is therefore **not** a durable or provider-wide daily
  limit. Only the provider's own quota (and the gate, once GNews
  confirms it) is.
- **Remaining window (documented in `ProviderQuotaGate`):** an attempt
  that passed the gate check just before another request confirmed the
  quota is already on its way and may still reach GNews (at most one
  per target, so at most 5). No attempt is admitted after the gate has
  closed.
- `--reload` restarts the process on file changes, which also resets
  the gate and the cooldowns; do not use it in production.

Expected start-up log (from `main.py` / `app/migration_status.py`):

```
INFO:     Database migration status: up_to_date (current 0002_news_tables, head 0002_news_tables)
INFO:     Application startup complete.
```

Before the upgrade it would say `behind (current 0001_youtube_baseline,
head 0002_news_tables)` with a WARNING; after §7 that WARNING must be
gone. The API starts even if the check fails, so read the log.

---

## 11. Health and endpoint verification

With `curl.exe` (Windows 10+), from any `cmd` window:

```
curl -s -w " [HTTP %{http_code}]\n" http://127.0.0.1:8000/
curl -s -w " [HTTP %{http_code}]\n" http://127.0.0.1:8000/status
curl -s -w " [HTTP %{http_code}]\n" http://127.0.0.1:8000/db-test
curl -s -o NUL -w "openapi [HTTP %{http_code}]\n" http://127.0.0.1:8000/openapi.json
curl -s -w " [HTTP %{http_code}]\n" "http://127.0.0.1:8000/news/articles?target=KCR"
curl -s -w " [HTTP %{http_code}]\n" "http://127.0.0.1:8000/news/summary?target=KCR"
```

Expected:

| Request | Expected |
|---|---|
| `/` | 200 `{"message":"Welcome to PoliVerse AI Backend","version":"1.0.0"}` |
| `/status` | 200 `{"project":"PoliVerse AI","status":"Running","version":"1.0.0"}` |
| `/db-test` | 200 `{"status":"Connected Successfully","database":"poliverse_ai"}` |
| `/openapi.json` | 200; contains `/news/fetch`, `/news/articles`, `/news/summary` |
| `/news/articles?target=KCR` | 200, `"target":"kcr"`, `"total":0`, `"articles":[]` (before any fetch) |
| `/news/summary?target=KCR` | 200, `"articles":0` |
| `POST /news/fetch` from another computer, or with an `X-Forwarded-For` header | 403 `fetch_not_allowed` (do **not** test against the real provider; §12 makes the only real fetch) |
| Existing YouTube endpoints (e.g. `/compare?target_a=KCR&target_b=Revanth%20Reddy&interval=week`) | 200, unchanged |

A 503 `news_storage_unavailable` on `/news/articles` means the News
tables are not visible: the migration did not run, or `DATABASE_URL`
points elsewhere. Stop and check §8.

---

## 12. First controlled fetch and data verification

One fetch, one target, by hand. Each fetch uses one GNews request (more
only on 429/5xx retries).

1. Fetch:
   ```
   curl -s -w " [HTTP %{http_code}]\n" -X POST http://127.0.0.1:8000/news/fetch -H "Content-Type: application/json" -d "{\"target\":\"KCR\",\"max_results\":10,\"language\":\"en\"}"
   ```
   Expected 200 with `target`, `provider: "gnews"`, `received`,
   `rejected`, `created`, `updated`, `analyzed`, `not_analyzed`, `scope`.
   `received` ≤ 10. On the Free plan `received` may be small or 0
   (12-hour delay).
2. Repeat the same request at once. Expected **429 `cooldown`** with
   `retry_after_seconds` close to `NEWS_FETCH_COOLDOWN_SECONDS`. No
   second GNews request is made.
3. List and summarise:
   ```
   curl -s "http://127.0.0.1:8000/news/articles?target=KCR&page=1&page_size=20"
   curl -s "http://127.0.0.1:8000/news/summary?target=KCR"
   ```
   `total` equals `created` from step 1 (for a first fetch). Each
   article's `analysis.target` is `kcr`; non-English articles have
   `analysis: null` or null labels ("not analysed").
4. Database (read-only):
   ```
   psql -U YOUR_DB_USER -h localhost -d poliverse_ai -c "SELECT count(*) FROM news_articles;"
   psql -U YOUR_DB_USER -h localhost -d poliverse_ai -c "SELECT target, count(*) FROM news_analyses GROUP BY target;"
   psql -U YOUR_DB_USER -h localhost -d poliverse_ai -c "SELECT language, count(*) FROM news_articles GROUP BY language;"
   ```
   Re-run the YouTube count query from §8 step 2: unchanged (unless
   YouTube collection ran meanwhile).
5. Check the API log for errors or tracebacks (§14). Only then fetch a
   second target.

| Fetch answer | Meaning | Action |
|---|---|---|
| 503 `not_configured` | Key missing in the process, or `NEWS_DAILY_REQUEST_BUDGET=0` | §4 / §2; restart required after editing `.env` |
| 403 `fetch_not_allowed` | Not sent from this computer, sent through a proxy, or from a page whose origin is not `localhost` / `127.0.0.1` / `[::1]` | Fetch from this computer; open the site as `http://localhost:3000` |
| 502 `provider_auth` | Key rejected, account not verified, or an unexplained 403 | Check the key and the GNews account; do not retry in a loop |
| 429 `rate_limited`, "The news provider's daily quota is used up" | GNews confirmed its daily quota is used up (gate closed) | Wait; see §14 |
| 429 `rate_limited`, "This server's daily news request budget is used up" | `NEWS_DAILY_REQUEST_BUDGET` reached in this process (UTC day) | Wait until 00:00 UTC; see §14 |
| 429 `rate_limited`, short wait | GNews per-second limit | Wait the stated time |
| 502 `provider_unavailable` | GNews down, timeout, network | Retry later |
| 502 `invalid_provider_response` | Unreadable GNews answer | Retry later; report if persistent |
| 503 `news_storage_unavailable` | News tables not visible | §8 |

---

## 13. Frontend live mode and rebuild

A reviewed code change, after §12 succeeded.

1. In `frontend/src/api/news.ts` change
   ```ts
   export const NEWS_LIVE_API = false;
   ```
   to `true`.
2. Update the test that guards the switch in the same change:
   `frontend/tests/news.test.mjs`, test "no live requests: the fixture
   client is used and GNews is never called from the browser", asserts
   `export const NEWS_LIVE_API = false;`. Change it to the new
   expectation and keep its other checks (no `gnews.io` in the client;
   the dashboard uses `getNewsClient`).
3. Stop the development server first (see step 4), then, from
   `frontend\`:
   ```
   npm test
   npx tsc --noEmit -p .
   npm run build
   ```
4. Serve the new build with `npm run start` (production server, port
   3000), or restart the development server (`npm run dev`) if that is
   how the site is run. A running server does not pick up the switch by
   itself in production mode.
   **Stop the development server first.** `npm run dev` also listens on
   port 3000; while it runs, `npm run start` cannot bind to the port and
   fails (`EADDRINUSE`). Stop it with Ctrl+C in its window and check that
   the port is free before starting the production server:
   ```
   netstat -ano | findstr /R /C:":3000 .*LISTENING"
   ```
   No output means the port is free. Run only one of the two servers at
   a time. (`npm run build` while the development server is running can
   also disturb it, because both use the `.next` folder: stop it before
   step 3's build, too.)
5. Open the site as **`http://localhost:3000`** (or
   `http://127.0.0.1:3000`) on the computer running the backend. A page
   opened through the LAN address (`http://<LAN-IP>:3000`) can list
   stored articles, but its "Fetch news" is refused with 403
   `fetch_not_allowed` (§17). Check at `/news`:
   - the amber "Sample data" notice is gone (it shows only in sample
     mode);
   - "Fetch news" for KCR within the cooldown shows **"Showing stored
     articles"** with the stored list (the backend answers 429
     `cooldown` and the page lists stored articles);
   - article links open in a new tab; the page says the results describe
     article framing, not public opinion, and are never added to YouTube
     comment counts;
   - the YouTube dashboard (`/`, `/compare`) is unchanged.

The page calls `POST /news/fetch` and `GET /news/articles`. It does not
call `GET /news/summary`: its summary is `summarizeArticles()` in
`frontend/src/lib/newsModel.ts` over the first page (20 articles) of
`GET /news/articles` (§17 Gaps).

---

## 14. Monitoring, error handling and quota exhaustion

### What to watch

- **Uvicorn access log:** every `POST /news/fetch` line with its status
  (200, 429, 502, 503). This is currently the most reliable signal.
- **WARNING lines** (printed by default):
  - `News database error: <ErrorType>`: storage failure; the request
    got 503 `news_storage_unavailable`.
  - `News analysis failed: <ErrorType>`: an article was stored without
    analysis.
  - `GNews search lang=en max=10: timed out (attempt N)` /
    `...: network error <ErrorType> (attempt N)`.
  - `NEWS_FETCH_COOLDOWN_SECONDS is invalid; using the default of 900 seconds.`
  - `NEWS_DAILY_REQUEST_BUDGET is invalid; using the default of 50 requests per UTC day.`
  - `GNews reported its daily quota used up; provider calls stop in this
    process for <N> s.`: the quota gate closed.
  - `News daily request budget used up (<limit> provider attempts today,
    UTC); fetches are refused in this process until 00:00 UTC.`: logged
    once per UTC day.
  - `News fetch refused: client is not on this computer.` /
    `...: request came through a proxy.` / `...: browser origin is not
    on this computer.`: the local-only guard refused a fetch (the client
    address is not logged). Repeated lines mean something is trying to
    fetch from outside: investigate.
  - `Database schema is behind the migrations ...` / `Could not check
    the database migration version ...` at start-up.
- **INFO lines from the GNews client** (`GNews search lang=en max=10:
  HTTP <status> (attempt N)`) are emitted at INFO level by
  `app.services.gnews_client`. Uvicorn's default logging does not print
  application INFO lines, so with the start command in §10 they are not
  visible (§17 Gaps).

### Quota exhaustion

- A **confirmed** exhaustion is a GNews 403 whose message mentions the
  quota and not account verification. The fetch answers 429
  `rate_limited` with "The news provider's daily quota is used up. It
  resets at 00:00 UTC." and `retry_after_seconds` until the reset (from
  a usable provider Retry-After, else the "resets at HH:MM UTC" time in
  the message, else 00:00 UTC; always 1 s … 24 h).
- From then on **every target** in this process answers 429
  `rate_limited` without contacting GNews until the reset. Retries in
  progress are stopped at their next attempt.
- An **unclear** 403 (empty, HTML, other text, or mentioning both quota
  and verification) is **not** treated as quota: it answers 502
  `provider_auth` and the gate stays open.
- A GNews **429** is the per-second limit, never the daily quota: the
  client retries it with backoff; the target gets the normal cooldown;
  the gate stays open.
- Do not restart the API to "clear" quota exhaustion: the gate reopens,
  the next fetch spends a request, gets 403 and closes it again.

### Daily request budget

- Separate from the gate: the budget is PoliVerse's own count and
  stops this process **before** the provider quota is reached; the gate
  reacts only **after** GNews confirms its quota is used up.
- Used up → every target answers 429 `rate_limited` ("This server's
  daily news request budget is used up. It resets at 00:00 UTC.") with
  `retry_after_seconds` until 00:00 UTC, without contacting GNews and
  without starting a cooldown. A retry refused by the budget stops the
  fetch (the attempts already sent keep their cooldown).
- The count resets when the UTC date moves forward (05:30 in India). A
  clock set backwards never resets it.
- **A restart resets the count to 0** — the count lives only in the
  memory of the running process and is never stored. Every restart
  during one UTC day (including a crash, a `--reload` restart or a
  restart to change `.env`) starts a fresh budget, so the day's real
  number of GNews attempts can reach (restarts + 1) × the budget. The
  budget is a guard against runaway use within one process, **not** a
  durable daily limit; only the provider's own quota is. Do not restart
  to get more requests, and after any restart compare the day's
  `POST /news/fetch` lines in the access log with the plan's quota.
  To stop fetching at once without removing the key, set
  `NEWS_DAILY_REQUEST_BUDGET=0` and restart (§15).

---

## 15. Rollback and emergency shutdown

Pick the smallest step that solves the problem. Steps 1–3 leave the
News data in place and are fully reversible.

1. **Stop new fetches, keep everything else** — remove the key and
   restart:
   delete the `GNEWS_API_KEY=` line from `backend\.env` (or leave it
   empty), stop the API (Ctrl+C in its window), start it again (§10).
   Every fetch now answers 503 `not_configured` without contacting
   GNews; listing, summary and all YouTube features keep working.
   Alternative that keeps the key in place: set
   `NEWS_DAILY_REQUEST_BUDGET=0` in `backend\.env` and restart. Every
   fetch then answers 503 `not_configured` ("News fetching is switched
   off on this server") without contacting GNews.
2. **Hide News in the browser** — set `NEWS_LIVE_API = false` in
   `frontend/src/api/news.ts`, restore the test expectation, rebuild
   and restart the frontend (§13 in reverse). `/news` shows sample data
   again.
3. **Remove the News API** — revert the §9 change in `backend/main.py`
   (and the test updates), restart the API. All `/news/*` paths answer
   404. YouTube endpoints are unaffected. Do this before step 4.
4. **Remove the News tables** (deletes all stored News data
   permanently). Needs its own approval and a **fresh** verified backup:
   after activation the YouTube data has changed, so the old manifest
   no longer matches (§6, API stopped). Run the `findstr` name check
   from §2 ("Unsetting a variable") first; it must print `absent`. Then
   (`docs/database.md` §4, §5 A "Undo"):
   ```
   set ALEMBIC_DATABASE_URL=
   venv\Scripts\alembic -x approve_production=poliverse_ai -x approve_news_downgrade=poliverse_ai -x backup_manifest=D:\backups\poliverse_ai_YYYY-MM-DD.dump.manifest.json downgrade 0001_youtube_baseline
   ```
   The only allowed destination is `0001_youtube_baseline`; it drops only
   `news_articles` and `news_analyses`. The router must already be
   unregistered (step 3).
5. **Worst case:** restore the verified backup into a new, empty
   database as described in `docs/database.md` §7, check it, then switch
   `DATABASE_URL` to it. Never restore over `poliverse_ai` in place
   without a separate decision.

**Emergency stop of the API:** Ctrl+C in the Uvicorn window (graceful:
"Shutting down … Finished server process"). The database is consistent
at any moment: each fetch stores in one transaction or not at all.

---

## 16. Disabling News without affecting YouTube

- News and YouTube share only the database server and the API process.
  There is no foreign key, column or code path from the YouTube tables
  or routers to the News tables (`docs/database.md` §3 "News tables";
  tripwire tests check that YouTube routers do not import News code).
- §15 steps 1–3 disable News at three levels; none touches a YouTube
  table, endpoint or page.
- Leaving the News tables in place while News is disabled is safe: they
  are only read by the News router. The startup check stays
  `up_to_date`.
- Do **not** downgrade to remove News unless the data must be deleted:
  disabling (steps 1–3) is enough.

---

## 17. Security precautions and troubleshooting

### Security

- The key exists only in `backend\.env` and the API process. It is sent
  only in the `X-Api-Key` header to `gnews.io`, never in a URL, never to
  the browser.
- Never set the key in `frontend\` files, `NEXT_PUBLIC_*` variables,
  command lines, screenshots or chat. To check it, use the §4 step 4
  command, which prints only "set" and the format check.
- Error responses to the browser contain fixed messages only; provider
  text, URLs, database errors and keys are never passed through.
- Backups, manifests and snapshots contain or describe collected data:
  keep them outside the repository, on a protected drive.
- The API listens on `127.0.0.1`. Exposing it on another interface or
  adding origins to CORS is a separate security review.

### Endpoint abuse and the local-only fetch guard

What `POST /news/fetch` costs, if anyone could call it: GNews requests
from the shared daily quota (up to 3 attempts per fetch), CPU time for
the sentiment model, and database writes. Already limited by: 5 fixed
targets only, at most 10 articles, the per-target cooldown, the quota
gate and the daily request budget. Without a further guard, a caller
who can reach the API could still use the whole day's budget in a few
minutes (one fetch per target per cooldown period), and a web page
open in the local browser could try to make the browser send fetches.

The safeguard now in place (`local_fetch_refusal` in
`backend/app/routers/news_router.py`), checked first, before any
database or provider work; refusals answer **403 `fetch_not_allowed`**:

1. The TCP client must be a loopback address (`127.0.0.0/8`, `::1`,
   IPv4-mapped loopback).
2. No proxy forwarding header (`Forwarded`, `X-Forwarded-For`,
   `X-Forwarded-Host`, `X-Real-IP`). Behind a reverse proxy every
   request would arrive from the proxy's (often loopback) address, so
   the address check would prove nothing; the guard therefore refuses
   proxied fetches instead of trusting them.
3. A browser `Origin` header, when present, must name `localhost`, a
   `127.x.x.x` address or `[::1]`. This stops other web sites, including
   DNS-rebinding pages, from making the local browser trigger fetches.
   (Cross-site "simple" requests without JSON are already refused by
   FastAPI's request validation with 422.)

It contains no secret and does not touch the GNews key. `GET
/news/articles`, `GET /news/summary` and every YouTube endpoint are
unchanged and stay as open as before.

**What it is not:** authentication. Any program running on the same
computer can still fetch, within the cooldown, gate and budget. It is
suitable only for the current local, single-operator academic
deployment with the API on `127.0.0.1`.

**Known limits of the Origin and Host checks** (accepted for local use;
each must be closed before any shared deployment):

- **Any loopback origin is accepted, on any port.** The Origin check
  allows every `http(s)://localhost:<port>`, `127.x.x.x:<port>` and
  `[::1]:<port>` origin, not only the PoliVerse frontend on port 3000.
  Another web application running on this computer (a different dev
  server, a local tool with a web UI) can make the browser trigger
  fetches.
- **Requests without an `Origin` header are accepted** from any local
  process: command-line tools, scripts and non-browser programs on this
  computer are not distinguished from the operator.
- **No endpoint validates the `Host` header.** `main.py` has no
  `TrustedHostMiddleware`. The fetch endpoint is protected by its Origin
  check, but `GET /news/articles`, `GET /news/summary` and every
  YouTube endpoint can be read by a DNS-rebinding page (a site whose
  host name is switched to resolve to `127.0.0.1`), which then sees
  stored articles and collected YouTube comments. This predates News.
- Before any shared deployment: add `TrustedHostMiddleware` with
  `allowed_hosts=["127.0.0.1", "localhost"]` (plus the real public host
  name), replace "any loopback origin" with an explicit allow-list of
  the frontend's exact origins, and add the authentication below.

**Required before any public or shared deployment** (each its own
reviewed change):

- Real authentication for `POST /news/fetch` (and preferably for all
  News and YouTube endpoints): for example an authenticating reverse
  proxy or gateway (OAuth2/OIDC sign-in, or mutual TLS), or an
  application-level operator login, with the secret kept outside the
  code and compared in constant time.
- Because the guard refuses proxied fetches, putting the API behind a
  proxy requires replacing the guard with that authentication; do not
  just remove the forwarding-header check.
- Per-client rate limiting at the gateway, on top of the in-process
  cooldown, gate and budget.
- HTTPS, a narrowed CORS list without LAN addresses, and a shared,
  durable request budget (e.g. in the database) if more than one worker
  or host is used.
- Keep the GNews key on the server only, as now.
- If the key may have leaked: revoke it in the GNews dashboard, put the
  new one in `.env` (§4), restart.

### Troubleshooting

| Symptom | Likely cause | Check |
|---|---|---|
| `/news/*` answers 404 | Router not registered, or the API was not restarted after §9 | `/openapi.json` |
| `/news/*` answers 503 `news_storage_unavailable` | Upgrade not applied, wrong database, or search path | §8; `/db-test` |
| Fetch answers 503 `not_configured` | Key missing, or `.env` changed without restart | §4 steps 4–5, restart |
| Fetch always 502 `provider_auth` | Invalid key (401, or 400 for a malformed key), unverified account, or an unexplained 403 | GNews dashboard; key format check |
| Fetch 429 `rate_limited` until 00:00 UTC | Daily quota used up (gate) | Wait; reduce usage; longer cooldown; plan |
| Fetch 429 `cooldown` | Target fetched within `NEWS_FETCH_COOLDOWN_SECONDS`, or a fetch for it is running | Stored articles are listed meanwhile |
| Few or no new articles on the Free plan | 12-hour delay; query matches | §3 |
| Articles listed as "Not analysed" | Non-English or unknown language, or non-Latin script although GNews said English | Expected; only English is analysed. The reason is in `analysis.stance_reason` |
| Fetch 403 `fetch_not_allowed` | Fetch not sent from this computer, sent via a proxy, or from a page not opened as `localhost` | §17 Endpoint abuse; open `http://localhost:3000` |
| Fetch 429 `rate_limited`, "daily news request budget" | `NEWS_DAILY_REQUEST_BUDGET` reached today (UTC) in this process | Wait until 00:00 UTC; do not restart to reset it |
| Start-up log "behind the migrations" | `0002_news_tables` not applied to this database | §7 |
| `alembic ... upgrade` refused | Missing/old manifest, writes since the backup, `head` used, `ALEMBIC_DATABASE_URL` set in the shell or in `backend\.env` | Read the refusal text; §2 "Unsetting a variable"; `docs/database.md` §4 |
| Several `Started server process` lines at start-up | More than one Uvicorn worker (`WEB_CONCURRENCY` set, or `--workers` above 1) | Stop the API; `set WEB_CONCURRENCY`; start with `--workers 1` (§10) |
| Page shows "Showing stored articles" | Normal during a target's cooldown | — |
| Page shows "News fetched, but the article list could not be loaded" | Fetch stored articles, then `GET /news/articles` failed | "Reload article list" (does not fetch again) |

### Known gaps (not blockers for a controlled, single-operator activation)

1. GNews HTTP status lines are INFO and not printed with the default
   Uvicorn logging (the gate closing, the budget running out and guard
   refusals are WARNINGs and are printed).
2. The News settings are not in the settings table of
   `docs/database.md` (they are in `backend/.env.example` and §2).
3. The `/news` page does not call `GET /news/summary` and does not
   mention the Free plan's 12-hour delay.
4. The script safeguard recognises only non-Latin scripts. Latin-script
   text in another language (romanised Telugu, French, ...) reported as
   English is still analysed as English. A missing provider language
   still counts as the requested English, but now passes the script
   check first.
5. The quota gate, the daily request budget and the cooldowns are per
   process and not persisted: a restart resets them and workers do not
   share them (§10).
6. The frontend backend address `http://127.0.0.1:8000` is hard-coded in
   `frontend/src/api/backend.ts`.
7. There is no start script or service definition for the API; the §10
   command is the plain Uvicorn command, not one taken from the
   repository.
8. No endpoint has authentication. `POST /news/fetch` is limited to
   this computer by the local-only guard; any local program can still
   call it. Public deployment needs the measures in §17 "Endpoint
   abuse".
9. The Origin check accepts any loopback origin on any port, and no
   endpoint validates the `Host` header (no `TrustedHostMiddleware`), so
   the read-only endpoints are exposed to DNS rebinding (§17 "Known
   limits of the Origin and Host checks").
