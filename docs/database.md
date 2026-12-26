# PoliVerse AI — Database

This document describes how the PostgreSQL database is set up today,
the Alembic migration setup (Phase 1) and the runbook for bringing the
existing database under Alembic.

**Status:**

- The real database `poliverse_ai` **has been stamped** at
  `0001_youtube_baseline` (runbook A steps 1-5, done 2026-12-11 with a
  verified backup and baseline report). It is **not yet upgraded** to
  `0002_news_tables`: the News tables do not exist there yet.
- `main.py` **no longer creates tables**. At startup it only reads the
  Alembic version and logs a warning when the database is behind
  (section 5 C). Until step 6 of runbook A is run, every API start on
  `poliverse_ai` logs "Database schema is behind the migrations" — that
  is expected and harmless.
- The News router (`app/routers/news_router.py`) exists but is **not
  registered** in `main.py`.

## 1. Connection and settings

Configuration lives in `backend/.env` (never committed; see
`backend/.env.example` for the variable names).

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | SQLAlchemy URL. Must start with `postgresql+psycopg://` — the backend uses the **psycopg 3** driver (`psycopg[binary]` in `backend/requirements.txt`). Write the driver explicitly: SQLAlchemy 2.1 also uses psycopg 3 for a plain `postgresql://` URL, but older SQLAlchemy versions use `psycopg2`, which is not a dependency. |
| `YOUTUBE_API_KEY` | YouTube Data API v3 key. |
| `SQL_ECHO` | Optional, default `false`. `true` logs SQL statements for debugging. |
| `ALEMBIC_DATABASE_URL` | Optional. Points Alembic and the scripts at another (disposable) database instead of `DATABASE_URL`. |
| `ALEMBIC_PROTECTED_DATABASES` | Optional, comma-separated extra database names treated as protected (in addition to `poliverse_ai`). |
| `MIGRATION_TEST_DATABASE_URL`, `MIGRATION_TEST_CONFIRM` | Only for the opt-in PostgreSQL tests (section 6). |

`backend/app/database.py` creates the engine with:

- `echo` driven by `SQL_ECHO` (off by default);
- `hide_parameters=True`, so bound values such as comment text are
  never written to logs or included in database error messages.

## 2. How the schema is created

**Only by Alembic migrations** (`backend/alembic/versions/`). The API
never creates, alters or drops tables.

Until Phase 3, `backend/main.py` called
`Base.metadata.create_all(bind=engine)` on import. That created any
table of `models.py` that did not exist (never altering existing ones),
so a new model would have become a real table at the next start
without review. The live YouTube tables were built that way and by
hand-written SQL, which is why the baseline migration
`0001_youtube_baseline` reproduces them exactly (section 3).

### Tables

| Table | Model | Purpose |
|---|---|---|
| `videos` | `Video` | Analysed YouTube videos |
| `comments` | `Comment` | Top-level YouTube comments (link to `videos.id`) |
| `sentiments` | `Sentiment` | Per-comment analysis for a target: whole-comment sentiment + target-aware stance (link to `comments.id`) |
| `youtube_jobs` | `YouTubeJob` | Defined but currently unused (background analysis jobs keep their state in memory, not in this table) |

### Known differences between the live database and `models.py`

The live tables were created with hand-written SQL, not by
`create_all`, so they do not exactly match the models. Inspected
read-only (structure only) during planning:

| Table | Live database | `models.py` |
|---|---|---|
| `videos` | `title`, `channel_name` nullable; unique constraint `videos_youtube_video_id_key` | NOT NULL; index `ix_videos_*` |
| `comments` | `video_id` and `comment_id` nullable; unique constraint `comments_comment_id_key`; no index on `video_id` | NOT NULL |
| `sentiments` | `stance_confidence` is `VARCHAR(20)`; no index on `comment_id`; no unique `(comment_id, stance_target)` | same |
| `youtube_jobs` | `youtube_url` NOT NULL; defaults `'Pending'` and `0` | nullable; no defaults |

`sentiments.stance_target` stores the target text as typed when a
video was analysed (for example both `Congress` and `CONGRESS`).
The home dashboard does not read stored rows: it shows only the
`target_summary` of the video analysed in the current session
(`POST /youtube/fetch-comments`).

These differences are **not** being changed in Phase 0 or Phase 1:
the baseline migration reproduces the live schema, not `models.py`.
Aligning them would be a separate, optional migration that needs its
own approval and a check for NULL values first.

## 3. Alembic setup

All commands run from `backend/` with the virtual environment, e.g.
`venv\Scripts\alembic history`.

| File | Purpose |
|---|---|
| `alembic.ini` | Configuration. Contains **no** database URL. |
| `alembic/env.py` | Chooses the database and enforces the safety rules (section 4). Prints only the database name. |
| `alembic/versions/0001_youtube_baseline.py` | The live YouTube schema, written by hand. Refuses to run if any YouTube table exists; its downgrade always refuses. |
| `alembic/versions/0002_news_tables.py` | Creates only `news_articles` and `news_analyses`. Its downgrade drops only those two tables. |
| `app/news_models.py` | SQLAlchemy models of the News tables (separate from `app/models.py`). |
| `app/news_crud.py` | `save_news_analysis()`: one analysis per article and target, updated in place when reprocessed. |
| `app/migration_safety.py` | The safety rules (pure functions, unit-tested). |
| `app/schema_snapshot.py` | Read-only catalog snapshot and comparison of two PostgreSQL schemas. |
| `app/migration_status.py` | Read-only startup check, run by `main.py`'s lifespan (§5 C): logs the migration state and a WARNING when the database is behind or not under Alembic. It never creates or changes anything, and the API starts anyway. |
| `scripts/db/verify_backup.py` | Verifies a `pg_dump` archive by restoring it into a new database it creates (and drops), comparing the data with the live database; writes the sealed backup manifest. |
| `scripts/db/check_baseline.py` | Proves a database matches the baseline before stamping; writes the baseline report. |

Database selection in `env.py` (first match wins): a connection passed
in by tests → `ALEMBIC_DATABASE_URL` → `DATABASE_URL`.

Autogenerate (`alembic revision --autogenerate`) ignores the YouTube
tables, because the live schema intentionally differs from `models.py`.
Always review generated migrations by hand.

### News tables

- `news_articles`: one row per article. Unique `(provider, article_url)`;
  unique `(provider, provider_article_id)` when an id is given;
  indexes on `published_at` and `content_hash`; URL ≤ 2048 **bytes**
  (not characters: the unique index has a byte limit, and Telugu text
  takes 3 bytes per character);
  `content_hash` is a 64-character SHA-256. Time-zone-aware timestamps.
  No full article text is stored.
- `news_analyses`: one row per `(article_id, target)` (unique);
  `target` is the canonical key (e.g. `congress`), so `Congress` and
  `CONGRESS` share one row. Deleting an article deletes its analyses
  (`ON DELETE CASCADE`). CHECK constraints: labels must be valid or
  NULL; confidences must be NULL or between 0 and 1; a confidence
  requires its label. `stance_confidence` is a heuristic rule score,
  not a probability.
- No foreign key or column links News tables and YouTube tables.

## 4. Safety rules (enforced by `alembic/env.py`)

**Database URLs** (every PostgreSQL URL: Alembic, scripts, tests) must
use `postgresql+psycopg://`, name one plain database, and carry no query
parameter except `sslmode`, `sslrootcert`, `sslcert`, `sslkey`,
`sslcrl`, `connect_timeout` and `application_name`. Parameters such as
`dbname`, `host`, `hostaddr`, `port`, `service` or `options` would make
libpq connect somewhere other than the URL says, so they are refused, as
are multi-host URLs and the variables `PGSERVICE`, `PGSERVICEFILE`,
`PGHOSTADDR` and `PGOPTIONS`. `DATABASE_URL` must be set (an unusable
one makes every database protected).

A PostgreSQL database is **protected** when any of these holds: its URL
came from `DATABASE_URL`; its host, port and database name equal those
of `DATABASE_URL`; `DATABASE_URL` is missing or unusable; or its name is
`poliverse_ai` or listed in `ALEMBIC_PROTECTED_DATABASES`.

"Same host" is recognised only for `localhost`, `127.0.0.1`, `::1` and
an empty host. Another hostname, a LAN IP (for example `192.168.1.50`)
or a DNS alias of the same machine is **not** recognised as the same
server, so a database reached that way counts as protected only by its
name: the protected list, or the same name as the application database
(also checked again after connecting). To protect a copy under another
name, add it to `ALEMBIC_PROTECTED_DATABASES`.

**After connecting**, before any other check, the server is asked who
it is (`current_database()`, port, cluster system identifier). If the
database differs from the URL, or the connected database is protected
but the URL was classified as disposable, everything stops. Evidence
files must come from this same database and server.

Read-only commands (`current`, `history`, `heads`, `check`) are allowed.
Anything Alembic does not recognise counts as a write.

| Operation on a **protected** database | Required |
|---|---|
| any write (`upgrade`, `downgrade`, `stamp`) | `-x approve_production=<database>` **and** `-x backup_manifest=<file>` from `verify_backup.py`: archive created < 24 h ago, restored by the script into its own new database with `pg_restore` exit code 0, restored data identical to the live data, backup file unchanged (size, SHA-256), made on this server |
| `stamp` | additionally: target exactly `0001_youtube_baseline`; no `alembic_version` yet; `-x baseline_report=<file>` with result `match`, report and both snapshots < 24 h old, made with the **current** `0001_youtube_baseline.py` (SHA-256), made on this server, and the live schema digest at stamp time equal to the report's |
| `upgrade` | additionally: `-x approve_revision=<full revision id>`, and the destination must be exactly that revision (`head`, relative or partial ids and unknown revisions are refused); the database must already be stamped |
| `downgrade` | additionally: separate `-x approve_news_downgrade=<database>`; target exactly `0001_youtube_baseline` (News tables only) |
| anything else that writes | refused |

Immediately before any protected `stamp`, `upgrade` or `downgrade` runs
(in the same transaction), the live YouTube tables and sequences are
fingerprinted again and must equal the source fingerprints in the
backup manifest. Any write since the backup was verified (a new or
edited row, a used sequence value) stops the migration: stop the API,
make and verify a new backup, retry.

**Offline SQL (`--sql`)** never connects, but the SQL can be run by hand,
so it needs the same approval and evidence as online for the same
operations. The checks that need a connection cannot run: server
identity, current Alembic version, live schema digest, and the live
YouTube table and sequence fingerprints. Offline SQL therefore cannot
prove that the data still equals the verified backup. Before running
generated SQL: keep the API (and every other writer) stopped, make and
verify a **fresh** backup with the API already stopped, then run the
file in one transaction (`psql --single-transaction -v ON_ERROR_STOP=1`).
The output starts with a warning header saying this. Prefer running
Alembic online, which performs every check.

On **any** database, a downgrade below the baseline (`base`) is refused,
and the baseline's own downgrade always raises. A non-protected
PostgreSQL database must be named explicitly with
`-x disposable_database=<database>` before it is changed, online or
offline. The table guards in both migrations look through the whole
`search_path`, so YouTube tables in `public` are found even if another
schema comes first.

The checks and the migration run in one transaction: if anything fails,
PostgreSQL rolls everything back and no version is recorded.

**Evidence files** (backup manifest, schema snapshots, baseline report)
are sealed with a SHA-256 of their content, and snapshot digests are
recomputed when comparing. An edited file is refused. The seal detects
edits; it is not a signature and does not stop deliberate forgery by
someone who can run the scripts. Keep these files with the backup.

## 5. Runbook

Every step that touches the real database needs its own explicit
approval. Keep backups and evidence files **outside the repository**
(they describe or contain collected comments). All evidence expires
after 24 hours.

### A. Existing database (`poliverse_ai`)

1. **Stop the API** (and anything else writing to the database) and keep
   it stopped until step 7: the backup check compares the restored data
   with the live data, row by row.
2. **Back up.** Check `pg_dump --version` is 18 or newer (the server is
   18.4), then:
   ```
   pg_dump -U YOUR_DB_USER -h localhost -F c -f D:\backups\poliverse_ai_YYYY-MM-DD.dump poliverse_ai
   ```
3. **Verify the backup.** The script checks the archive, takes a
   consistent fingerprint of the live data (read-only: per table row
   count, highest id and a hash of every row, plus `last_value` and
   `is_called` of the four YouTube sequences), creates its own
   new database `poliverse_restore_check_<time>_<random>` (through the
   maintenance database `postgres`), restores the archive into it with
   `pg_restore --exit-on-error --single-transaction`, compares, and
   drops that database again (`--keep-restore` keeps it). It needs a role
   that may create databases and has SELECT on the YouTube sequences
   (without it the script refuses instead of skipping them); the password is passed to `pg_restore`
   through `PGPASSWORD`, never on the command line.
   ```
   venv\Scripts\python scripts\db\verify_backup.py --backup D:\backups\poliverse_ai_YYYY-MM-DD.dump --database poliverse_ai
   ```
   Result: `D:\backups\poliverse_ai_YYYY-MM-DD.dump.manifest.json`.
   The script first overwrites that file with an unverified manifest,
   so a failed, refused or interrupted run never leaves an earlier
   passing manifest behind.
4. **Check the baseline** (read-only on the real database):
   ```
   createdb -U YOUR_DB_USER -h localhost poliverse_baseline_ref
   set ALEMBIC_DATABASE_URL=postgresql+psycopg://YOUR_DB_USER:YOUR_DB_PASSWORD@localhost:5432/poliverse_baseline_ref
   venv\Scripts\alembic -x disposable_database=poliverse_baseline_ref upgrade 0001_youtube_baseline
   venv\Scripts\python scripts\db\check_baseline.py snapshot --url-env ALEMBIC_DATABASE_URL --out D:\backups\ref.json
   venv\Scripts\python scripts\db\check_baseline.py snapshot --url-env DATABASE_URL --out D:\backups\live.json
   venv\Scripts\python scripts\db\check_baseline.py compare --expected D:\backups\ref.json --actual D:\backups\live.json --report D:\backups\baseline_report.json
   ```
   Any difference stops the process; it must be understood and the
   baseline corrected before going on. Changing
   `0001_youtube_baseline.py` afterwards invalidates the report.
5. **Stamp** (records the version only; no table or row changes):
   ```
   set ALEMBIC_DATABASE_URL=
   venv\Scripts\alembic -x approve_production=poliverse_ai -x backup_manifest=D:\backups\poliverse_ai_YYYY-MM-DD.dump.manifest.json -x baseline_report=D:\backups\baseline_report.json stamp 0001_youtube_baseline
   ```
6. **Upgrade** (creates the News tables only). The approved revision is
   named twice, as the approval and as the destination; `head` is refused:
   ```
   venv\Scripts\alembic -x approve_production=poliverse_ai -x approve_revision=0002_news_tables -x backup_manifest=D:\backups\poliverse_ai_YYYY-MM-DD.dump.manifest.json upgrade 0002_news_tables
   ```
7. **Confirm:** `alembic current` shows `0002_news_tables`; row counts
   are unchanged; a new snapshot of the YouTube tables equals the one
   from step 4. Then start the API again.

**Undo:** `downgrade 0001_youtube_baseline` (needs
`-x approve_news_downgrade=poliverse_ai` as well) removes only the News
tables. Worst case: restore the verified backup.

### B. Fresh database

A new database **must be migrated before the API starts**: the API
does not create tables any more, so the YouTube endpoints fail until
the migrations have run.
```
set ALEMBIC_DATABASE_URL=postgresql+psycopg://YOUR_DB_USER:YOUR_DB_PASSWORD@localhost:5432/<name>
venv\Scripts\alembic -x disposable_database=<name> upgrade head
```
(`-x disposable_database=<name>` is required for every non-protected
PostgreSQL database.) Then start the API; the startup log should say
`Database migration status: up_to_date`.

**Limitation: a developer's own application database.** These commands
work only for a database that is **not protected** (section 4). A
database whose host, port and name equal those in `DATABASE_URL` *is*
protected, so a new developer's own database, once `DATABASE_URL`
points at it, cannot be migrated this way: `upgrade` asks for the
production approvals and verified backup of runbook A. A simpler, safe
first-time path for that case has **not yet been designed and
reviewed**. Until it has been:

- do not change, blank or remove `DATABASE_URL`, and do not add
  `-x disposable_database` for that database, to make the guard treat it
  as disposable — that bypasses the protection;
- ask the project maintainer how to initialise the development
  database;
- never use the production database (`poliverse_ai`) for development.

### C. Startup migration check (replaces `create_all`)

1. **Done (Phase 3):** `Base.metadata.create_all(bind=engine)` was
   removed from `main.py`. Importing `main` creates no tables and opens
   no database connection.
2. At startup (FastAPI lifespan, not at import) `main.py` calls
   `app.migration_status.warn_if_database_behind(engine)` in a worker
   thread. It only **reads** `alembic_version` and logs:
   - `up_to_date`: nothing else;
   - `behind`: a WARNING naming the current and head revisions
     (expected on `poliverse_ai` until runbook A step 6);
   - `unversioned` / `unknown_revision`: a WARNING;
   - database unreachable: a WARNING with only the error type.

   The API **always starts**; one INFO line
   (`Database migration status: <state> (current ..., head ...)`) is
   logged by uvicorn, and the result is kept in
   `app.state.migration_status`.
3. Still pending, each a separate approved step: run runbook A step 6
   (upgrade `poliverse_ai` to `0002_news_tables`), then register the
   News router. Until then `main.py` must not import `app.news_models`,
   `app.news_crud`, `app.services.news_service` or the News router
   (tests enforce this).

Changes to `main.py` take effect only when the API is restarted.

## 6. Tests

- `tests/test_migrations_sqlite.py` and `tests/test_migration_safety.py`
  run with every `pytest`, on temporary SQLite files only.
- `tests/test_startup.py` starts the real `main.app` (ASGI lifespan) in a
  subprocess with PostgreSQL blocked and `create_all` recorded, against
  temporary SQLite files that are up to date, behind, unversioned,
  empty or at an unknown revision, and against an unreachable server.
  It checks that startup only reads, creates nothing and always starts.
- `tests/test_migrations_postgres.py` is **skipped** unless a disposable
  PostgreSQL database is given:
  ```
  set MIGRATION_TEST_DATABASE_URL=postgresql+psycopg://YOUR_DB_USER:YOUR_DB_PASSWORD@localhost:5432/poliverse_migtest
  set MIGRATION_TEST_CONFIRM=poliverse_migtest
  ```
  The tests refuse protected databases and work only inside temporary
  schemas they create and drop. One test declares that disposable
  database protected (`ALEMBIC_PROTECTED_DATABASES`, test only) to run a
  full protected stamp with evidence.
- `tests/test_news_postgres.py` (News migration, API, budget and
  safeguards on PostgreSQL) uses the same two variables but runs **only
  on the database named exactly `poliverse_phase1_test`**:
  `MIGRATION_TEST_DATABASE_URL` must point at a database of that name,
  `MIGRATION_TEST_CONFIRM` must be `poliverse_phase1_test`, and the
  target must not be protected. Without the two variables the file is
  skipped. With any other database name (including the
  `poliverse_migtest` settings above) its tests **fail with
  "Refusing: these tests run only on the database
  'poliverse_phase1_test'"** before any connection is opened, so a full
  `pytest` run with the `poliverse_migtest` settings reports those
  failures. `tests/test_migrations_postgres.py` accepts any disposable,
  unprotected database, so pointing both variables at
  `poliverse_phase1_test` runs both PostgreSQL files together:
  ```
  set MIGRATION_TEST_DATABASE_URL=postgresql+psycopg://YOUR_DB_USER:YOUR_DB_PASSWORD@localhost:5432/poliverse_phase1_test
  set MIGRATION_TEST_CONFIRM=poliverse_phase1_test
  ```
  It works only inside temporary schemas it creates and drops, never
  calls GNews (fake transport, dummy key), and never touches
  `poliverse_ai`. `poliverse_phase1_test` must be a disposable database
  that holds nothing worth keeping.
- `verify_backup.py` is tested against a fake server (no connection);
  its real restore has to be tried once on a disposable server.

## 7. Backups (general)

```
pg_dump -U YOUR_DB_USER -h localhost -F c -f poliverse_ai_backup.dump poliverse_ai
pg_restore --list poliverse_ai_backup.dump
```

`verify_backup.py` (runbook A, step 3) does the restore test itself.
To restore manually into a new, empty database:

```
createdb -U YOUR_DB_USER -h localhost poliverse_ai_restored
pg_restore -U YOUR_DB_USER -h localhost -d poliverse_ai_restored poliverse_ai_backup.dump
```

Keep backups out of the repository; they contain collected comments.
