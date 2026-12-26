# PoliVerse AI

**A Multi-Source Political Sentiment and Public Opinion Analytics Platform Using Deep Learning Techniques**

PoliVerse AI is a web platform that collects public comments on political
YouTube videos and analyses how people talk about a chosen political leader or
party. Every comment is preprocessed, its overall tone is classified with a
transformer-based (RoBERTa) sentiment model, and it receives a target-aware
political stance (support, oppose, neutral and related categories) toward the
chosen target. The dashboard reports sentiment and stance for the comments that
mention that target. Results are stored in PostgreSQL and presented in an
interactive dashboard that also supports a leader-versus-leader comparison.

The platform is designed to grow into a multi-source system. YouTube is the
data source implemented today; a News pipeline has been built but is not yet
active (see [Current implementation status](#15-current-implementation-status)).

> Final-year B.Tech (Data Science) project.

---

## Table of contents

1. [Introduction](#1-introduction)
2. [Problem statement](#2-problem-statement)
3. [Objectives](#3-objectives)
4. [Key features](#4-key-features)
5. [System architecture](#5-system-architecture)
6. [Technology stack](#6-technology-stack)
7. [Machine learning and NLP methodology](#7-machine-learning-and-nlp-methodology)
8. [Database architecture](#8-database-architecture)
9. [Project folder structure](#9-project-folder-structure)
10. [Installation and local setup](#10-installation-and-local-setup)
11. [Environment variables](#11-environment-variables)
12. [API endpoints](#12-api-endpoints)
13. [Testing and verification](#13-testing-and-verification)
14. [Screenshots](#14-screenshots)
15. [Current implementation status](#15-current-implementation-status)
16. [Future enhancements](#16-future-enhancements)
17. [Team members and project guide](#17-team-members-and-project-guide)

[Acknowledgements](#acknowledgements) · [License](#license)

---

## 1. Introduction

Social media comment sections have become a large, informal record of public
opinion about political leaders and parties. Reading them manually does not
scale: a single popular video can attract thousands of comments, written in a
mix of English, Telugu and transliterated text, often sarcastic, short or
consisting only of emojis.

PoliVerse AI automates this analysis. A user pastes a YouTube video link and
names one target (for example *KCR*, *Revanth Reddy*, *BRS*, *BJP* or
*Congress*). The backend fetches the comments through the YouTube Data API v3,
preprocesses them, classifies sentiment with a pretrained transformer model,
determines each comment's stance toward the target, stores everything in
PostgreSQL and returns dashboard-ready summaries.

## 2. Problem statement

Public opinion about political figures is expressed across many online
platforms, at a volume and in a linguistic variety (code-mixed English and
Telugu, slang, emojis) that makes manual analysis slow, subjective and
impossible to repeat consistently. Generic sentiment tools also answer the
wrong question: they measure the overall tone of a comment, not whether the
comment *supports or opposes a specific leader or party*. A comment can be
negative in tone while supporting a leader, or mention several leaders at once.

The problem addressed by this project is to build a reproducible, data-driven
system that collects political comments, identifies the comments that actually
refer to a chosen target, measures both overall sentiment and target-specific
stance, and presents the results in a form that supports comparison between
leaders and over time.

## 3. Objectives

- Collect public comments on political YouTube videos through the official
  YouTube Data API v3.
- Preprocess multilingual, noisy text: language detection, emoji-only
  detection and text cleaning.
- Classify the overall sentiment of each comment with a pretrained deep
  learning (transformer) model.
- Detect whether a comment mentions a chosen leader or party, using a shared
  alias matcher that understands abbreviations and Telugu spellings.
- Determine the comment's stance toward that target with negation-aware,
  target-aware rules.
- Store videos, comments and analysis results in a relational database with
  versioned schema migrations.
- Provide an interactive dashboard, a two-target comparison view and CSV/PDF
  export of results.
- Prepare the architecture for additional sources.

## 4. Key features

**Implemented and active**

- **YouTube comment analysis** – paste a video URL and one target; the backend
  fetches up to 3,000 top-level comments (100 per API page, plain text),
  preprocesses them and stores the results. Sentiment and stance results
  already stored for the same comment and target are reused instead of being
  computed again.
- **Transformer-based sentiment** – each comment is classified as Positive,
  Neutral or Negative by `cardiffnlp/twitter-roberta-base-sentiment-latest`,
  with the model's confidence score.
- **Target-aware stance detection** – each comment is labelled *Support*,
  *Oppose*, *Neutral*, *No Political Stance* or *Uncertain* toward the target,
  with English and Telugu negation handling; the dashboard's stance
  distribution covers the comments that mention the target.
- **Strict target validation** – ambiguous inputs such as "KCR vs Revanth" or
  "BRS KCR" are rejected so that the analysis target is always clear.
- **Background analysis with progress** – the dashboard submits the
  analysis as a background job and shows its progress (queue position,
  comments analysed out of the total). A page reload resumes following the
  job. Job state is kept in the API's memory only (see
  [section 12](#12-api-endpoints)).
- **Per-video target summary** – consistent counts and distributions (comments
  analysed, target mentions, sentiment and stance among those mentions) for the
  video just analysed.
- **Leader comparison** – `/compare` contrasts two targets over all stored
  comments, with an optional date range and a day/week/month timeline. It is
  read-only and computes stance at request time for each target separately.
- **Exports** – CSV export of stored comments with sentiment results
  (`/dataset/export-csv`) and a PDF report generated in the browser (jsPDF).
- **Interactive frontend** – Next.js dashboard with charts (Recharts) for the
  home analysis view and the comparison view.
- **Database migrations and safety** – Alembic manages the schema; the API
  never creates tables itself, and migration commands refuse to change
  protected databases without a verified backup and explicit approval.
- **Configurable CORS** – allowed browser origins are configured through an
  environment variable and validated at startup.

**Built but not active** (details in [section 15](#15-current-implementation-status))

- **News backend** – GNews client, article normalisation, analysis and
  storage, covered by automated tests; its API router is not registered.
- **News page** – implemented in the frontend with sample data only.

## 5. System architecture

```
┌──────────────────────────────────────────────────────────────────────────┐
│  Frontend  (Next.js 16, React 19, TypeScript, Tailwind CSS, Recharts)    │
│   /          YouTube analysis dashboard ──► POST /youtube/jobs + polling │
│   /compare   Leader vs leader view      ──► GET  /compare                │
│   /news      News page (sample data only, no backend calls)              │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │ HTTP / JSON (axios, http://127.0.0.1:8000)
┌───────────────────────────────▼──────────────────────────────────────────┐
│  Backend  (FastAPI, Uvicorn)                          backend/main.py    │
│                                                                          │
│  Routers:  youtube · sentiment · dataset · comparison                    │
│            (news router exists in code but is NOT registered)            │
│                                                                          │
│  Services: youtube_service ──► YouTube Data API v3                       │
│            preprocessing_service (langdetect, cleaning, emoji check)     │
│            sentiment_service (Hugging Face Transformers, RoBERTa)        │
│            target_matcher + stance_service (rule-based, target-aware)    │
│            target_summary · comparison_service                           │
│            youtube_analysis (shared analysis) · youtube_jobs (one        │
│            background worker thread; job state in memory only)           │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │ SQLAlchemy 2 (psycopg 3)
┌───────────────────────────────▼──────────────────────────────────────────┐
│  PostgreSQL   videos · comments · sentiments · youtube_jobs              │
│               (+ news_articles · news_analyses via migration 0002)       │
│  Schema managed by Alembic (backend/alembic)                             │
└──────────────────────────────────────────────────────────────────────────┘
```

**Analysis flow**

The dashboard submits a background job (`POST /youtube/jobs`) and polls its
progress; the synchronous `POST /youtube/fetch-comments` remains available
with an unchanged response. Both run the same analysis
(`backend/app/services/youtube_analysis.py`):

1. Validate the target (exactly one known leader or party).
2. Extract the video ID from the YouTube URL. For a job, submission ends
   here and the remaining steps run in the background worker.
3. Fetch video details from the YouTube Data API.
4. Fetch the comments (before anything is stored, so a YouTube failure
   writes nothing).
5. Save the video, or reuse the stored record.
6. Process each comment: preprocess and store it; classify sentiment and
   analyse stance for the target, unless a stored result for this comment and
   target already exists. Results are committed every 100 comments.
7. Select the comments that mention the target.
8. Compute the sentiment distribution of those comments.
9. Compute the stance distribution of those comments.
10. Build the per-video target summary.
11. Return the response (for a job: the result of
    `GET /youtube/jobs/{job_id}/result`).

## 6. Technology stack

| Layer | Technology |
|---|---|
| Frontend framework | Next.js 16.2 (App Router, Turbopack), React 19.2, TypeScript 5 |
| Styling and charts | Tailwind CSS 4, Recharts 3 |
| Frontend utilities | axios (HTTP client), jsPDF (PDF report) |
| Backend framework | FastAPI, Uvicorn, Pydantic 2 |
| Deep learning / NLP | Hugging Face Transformers, PyTorch, langdetect |
| Data source | YouTube Data API v3 (`google-api-python-client`) |
| Database | PostgreSQL (tested with 18), SQLAlchemy 2, psycopg 3 |
| Schema migrations | Alembic |
| Configuration | python-dotenv (`backend/.env`), Next.js `.env.local` |
| Testing | pytest (backend), Node.js test runner (frontend), ESLint, TypeScript compiler |

Exact version ranges are pinned in `backend/requirements.txt` and
`frontend/package.json`.

## 7. Machine learning and NLP methodology

### 7.1 Preprocessing (`backend/app/services/preprocessing_service.py`)

For every comment the pipeline produces:

- **Language** – detected with `langdetect` (seeded for reproducible results).
- **Emoji-only flag** – stored with each comment. (Independently, the stance
  step classifies symbol-only comments as *No Political Stance*.)
- **Cleaned text** – URLs removed and whitespace normalised, with Telugu and
  English characters preserved. The cleaned text is used for sentiment, target
  matching and stance; the original text is stored and displayed.

### 7.2 Sentiment classification (`backend/app/services/sentiment_service.py`)

- **Model:** [`cardiffnlp/twitter-roberta-base-sentiment-latest`](https://huggingface.co/cardiffnlp/twitter-roberta-base-sentiment-latest),
  a RoBERTa-base model trained on English Twitter data and fine-tuned for
  sentiment analysis, loaded once through the Hugging Face
  `pipeline("sentiment-analysis")` API.
- **Input:** the cleaned comment text, truncated by the tokenizer to 512 tokens.
- **Output:** *Positive*, *Neutral* or *Negative* plus the model's confidence
  score. Empty comments are returned as Neutral with confidence 0.
- **Interpretation:** this is the tone of the **whole comment**, not
  sentiment toward a particular leader. Target-specific opinion is handled by
  the stance step below.

The model is used as a pretrained classifier; no fine-tuning is performed in
this repository.

### 7.3 Target matching (`backend/app/services/target_matcher.py`)

A single alias table and matcher is shared by the YouTube router, the stance
service and the comparison service, so they always agree on whether a comment
mentions a target. Supported targets: **Revanth Reddy, KCR, BJP, Congress and
BRS**, with English, abbreviated, spaced/dotted (e.g. `k.c.r`) and Telugu
spellings. Abbreviations are matched as whole words or inside joined words
(e.g. `jaikcr`) but not inside social-media handles, e-mail addresses or
domains.

### 7.4 Target-aware stance detection (`backend/app/services/stance_service.py`)

Stance is determined by an explainable, rule-based method:

- curated support and oppose keyword lists (English and Telugu);
- **negation handling** with separate English and Telugu negator lists and
  word windows (e.g. "not good" is not counted as support);
- **target-aware clauses**: when a comment names several targets, only the
  parts that refer to the chosen target are evaluated, so a comment praising
  one leader and criticising another is attributed correctly;
- explicit categories for comments with no political content
  (*No Political Stance*) and unclear cases (*Uncertain*).

Each result includes a short reason. The confidence values attached to stance
results are **fixed heuristic scores per rule, not calibrated
probabilities**.

### 7.5 Experiments

`backend/scripts/experiments/zero_shot_stance_experiment.py` is a standalone
script that tries zero-shot stance classification with the multilingual
`MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` model. It is an experiment only: it
is not used by the application and is excluded from the test suite.

### 7.6 News analysis (not active)

The inactive News pipeline reuses the same sentiment model and a keyword-rule
stance method (`keyword_rules_comment_tuned_v1`) for article titles and
descriptions.

### 7.7 Limitations

- **English sentiment scope.** The sentiment model was trained on English
  Twitter data. Its predictions for Telugu, transliterated or code-mixed
  comments have not been evaluated and may be unreliable.
- **Whole-comment sentiment.** Sentiment describes the tone of the entire
  comment, not the commenter's opinion of the selected target.
- **Rule-based stance.** Stance comes from keyword and negation rules, which
  can miss sarcasm, implicit opinions and vocabulary outside the curated lists.
- **Heuristic confidence.** Stance confidence values are fixed per-rule
  scores, not probabilities.
- **No labelled evaluation.** The project has not yet been evaluated against a
  manually labelled dataset, so no accuracy, precision, recall or F1 figures
  are reported.
- **Fixed target list.** Only the five configured leaders and parties are
  recognised.

## 8. Database architecture

PostgreSQL stores all collected data; the schema is created and changed
**only by Alembic migrations** (`backend/alembic/versions`). Full details,
safety rules and runbooks are in [`docs/database.md`](docs/database.md).

| Table | Purpose | Main columns |
|---|---|---|
| `videos` | Analysed YouTube videos | `youtube_video_id`, `title`, `channel_name`, `published_at`, `created_at` |
| `comments` | Collected comments | `video_id` → `videos`, `comment_id`, `author_name`, `comment_text`, `language`, `is_emoji_only`, `likes`, `published_at` |
| `sentiments` | Analysis results per comment and target | `comment_id` → `comments`, `prediction`, `confidence`, `stance_target`, `stance`, `stance_confidence`, `model_name`, `analyzed_at` |
| `youtube_jobs` | Fetch-job table from the baseline schema (not written by the current endpoints; background analysis jobs keep their state in memory) | `youtube_video_id`, `youtube_url`, `video_title`, `fetch_status`, `comments_fetched`, `started_at`, `completed_at`, `error_message` |
| `news_articles` | News articles (inactive pipeline) | created by migration `0002_news_tables` |
| `news_analyses` | News analysis results (inactive pipeline) | created by migration `0002_news_tables` |

**Migrations**

- `0001_youtube_baseline` – the YouTube schema.
- `0002_news_tables` – the two News tables (no changes to YouTube tables).

**Safety design**

- The API never runs `create_all`; at startup it only *reads* the migration
  version and logs a warning if the database is behind.
- `alembic/env.py` classifies databases as *protected* or *disposable*.
  Writing to a protected database requires explicit approval arguments and a
  verified, recently restored backup (`scripts/db/verify_backup.py`).
- Comment timestamps from YouTube (ISO 8601, UTC) are stored as UTC wall-clock
  values in `TIMESTAMP WITHOUT TIME ZONE` columns.

## 9. Project folder structure

```
PoliVerse-AI/
├── backend/
│   ├── main.py              # FastAPI app: CORS, routers, startup migration check
│   ├── requirements.txt     # runtime dependencies (requirements-dev.txt adds pytest)
│   ├── .env.example         # configuration template (placeholders only)
│   ├── alembic/             # migration environment and versions 0001, 0002
│   ├── app/
│   │   ├── routers/         # youtube, sentiment, dataset, comparison (+ unregistered news)
│   │   ├── services/        # YouTube client, preprocessing, sentiment, target matching,
│   │   │                    # stance, summaries, comparison (+ inactive News pipeline)
│   │   ├── utils/           # YouTube video ID extraction
│   │   └── *.py             # database, models, schemas, CRUD, CORS and migration safety
│   ├── scripts/
│   │   ├── db/              # baseline check and backup verification
│   │   └── experiments/     # zero-shot stance experiment (not used by the app)
│   └── tests/               # pytest suite
├── frontend/
│   ├── next.config.ts       # development origins from NEXT_DEV_ALLOWED_ORIGINS
│   ├── src/
│   │   ├── api/             # axios client, comparison and News clients
│   │   ├── app/             # pages: / (dashboard), /compare, /news; dashboard components
│   │   ├── components/news/ # News UI components
│   │   └── lib/             # targets, dashboard summary, News model and sample data
│   └── tests/               # Node.js test runner suites
├── docs/
│   ├── database.md                # database, migrations, safety rules, runbooks
│   └── news-activation-runbook.md # steps required before News can be activated
└── pytest.ini                     # collects backend/tests from the repository root
```

## 10. Installation and local setup

> ⚠️ **Never use the production database for development or testing.**
> Every connection setting in this guide must point at a database **you
> created yourself** for development. Do not connect to, migrate or test
> against the project's production database (`poliverse_ai`) or any database
> you did not create.

### Prerequisites

- Python 3.12 (the project was developed and tested with 3.12)
- Node.js 22 and npm
- PostgreSQL (tested with PostgreSQL 18), running locally
- A YouTube Data API v3 key from the Google Cloud Console
- Enough disk space and bandwidth for PyTorch and the sentiment model: both
  are large downloads (PyTorch is installed by `pip`; the model is downloaded
  from Hugging Face on the first backend start and then cached locally)

The commands below use Windows `cmd.exe`, as in the project documentation.
Backend commands assume the virtual environment is **activated** in that
terminal. On macOS or Linux use `source venv/bin/activate` and forward slashes.

### 1. Clone the repository

```bat
git clone https://github.com/ShaikAliAbbas494/PoliVerse-AI.git
cd PoliVerse-AI
```

### 2. Backend

```bat
cd backend
python -m venv venv
venv\Scripts\activate
python -m pip install -r requirements-dev.txt
copy .env.example .env
```

Then edit `backend\.env` as described in
[Environment variables](#11-environment-variables).

### 3. Database

1. Create an **empty PostgreSQL database of your own** for development and
   put its name in place of `YOUR_DATABASE` in `DATABASE_URL`.
2. The API does not create tables: the schema is created only by Alembic
   migrations, and the YouTube endpoints fail until they have run.
3. **First-time migration of your own development database currently
   requires a separately reviewed safe path.** The migration safety rules
   ([`docs/database.md`](docs/database.md), section 4) treat the database
   named in `DATABASE_URL` as *protected*, so the "Fresh database" commands
   in section 5 B of that document do not apply to it, and a simplified
   first-time procedure has not yet been reviewed. Ask the project maintainer
   how to initialise your development database.
4. Do **not** weaken or work around the safety rules (for example by
   changing or removing `DATABASE_URL` or marking your database as
   disposable) to get past this step.

### 4. Start the backend

With the virtual environment active, in `backend\`:

```bat
python -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

- API: <http://127.0.0.1:8000>
- Interactive documentation (Swagger UI): <http://127.0.0.1:8000/docs>
- The startup log reports the migration status (e.g. `up_to_date`).
- Run exactly **one** worker (`--workers 1`) and do not use `--reload`:
  background analysis jobs and their queue live in the API process's
  memory, so several processes would each have their own jobs, and a
  restart loses them (see [section 12](#12-api-endpoints)).

### 5. Frontend

In a second terminal, starting from the repository root:

```bat
cd frontend
npm ci
npm run dev
```

Open <http://localhost:3000>. The frontend calls the backend at
`http://127.0.0.1:8000`.

## 11. Environment variables

### Backend (`backend/.env`)

Created from `backend/.env.example` in step 2 above. Replace **every**
placeholder (`YOUR_DB_USER`, `YOUR_DB_PASSWORD`, `YOUR_DATABASE`,
`your-youtube-data-api-key`) with your own values.

| Variable | Required | Description |
|---|---|---|
| `DATABASE_URL` | Yes | Connection to **your own** development database: `postgresql+psycopg://YOUR_DB_USER:YOUR_DB_PASSWORD@localhost:5432/YOUR_DATABASE`. The `+psycopg` part selects the psycopg 3 driver. Never the production database. |
| `YOUTUBE_API_KEY` | Yes | YouTube Data API v3 key (Google Cloud Console). |
| `CORS_ALLOWED_ORIGINS` | No | Comma-separated exact browser origins allowed to call the API. Default: `http://localhost:3000,http://127.0.0.1:3000`. A value replaces the default; wildcards, paths and trailing slashes are rejected at startup. |
| `SQL_ECHO` | No | `true` logs SQL statements while debugging (default `false`; parameter values are not logged). |
| `GNEWS_API_KEY` | No | Reserved for the inactive News pipeline. Leave the placeholder. |
| `NEWS_FETCH_COOLDOWN_SECONDS`, `NEWS_DAILY_REQUEST_BUDGET` | No | News pipeline settings (inactive). |

Example with placeholders only:

```env
DATABASE_URL=postgresql+psycopg://YOUR_DB_USER:YOUR_DB_PASSWORD@localhost:5432/YOUR_DATABASE
YOUTUBE_API_KEY=your-youtube-data-api-key
# CORS_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,http://<LAN-IP>:3000
SQL_ECHO=false
```

### Frontend (`frontend/.env.local`, optional)

Only needed to open the development server through a LAN address:

```env
NEXT_DEV_ALLOWED_ORIGINS=<LAN-IP>
```

Host names or IPv4 addresses only (no scheme or port), comma-separated. If you
use a LAN address, also add `http://<LAN-IP>:3000` to `CORS_ALLOWED_ORIGINS`
in `backend/.env`.

### Security notes

- `backend/.env` and `frontend/.env.local` are ignored by Git. **Never commit
  them**, and never share API keys or database passwords in issues,
  screenshots or chat.
- Never place the YouTube or GNews key in frontend code or `NEXT_PUBLIC_*`
  variables; keys are used only by the backend.

## 12. API endpoints

Endpoints served by the running application (`backend/main.py`):

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Welcome message and API version |
| `GET` | `/status` | Service status |
| `GET` | `/db-test` | Development diagnostic (see note below) |
| `POST` | `/youtube/fetch-comments` | Fetches, analyses and stores comments for one video and one target; returns totals, target sentiment and stance distributions, the per-video target summary and the comment list (the request waits for the whole analysis) |
| `POST` | `/youtube/jobs` | Same request body; validates it and queues the analysis as a background job. `202` with the job status (`200` and `"duplicate": true` if the same video and target is already queued or running); `400` as above; `429` with `Retry-After` when 10 jobs are already waiting |
| `GET` | `/youtube/jobs/{job_id}` | Job status and progress: `status` (`queued`, `running`, `completed`, `failed`, `interrupted`), `stage`, `queue_position`, `total_comments`, `processed_comments`, `saved_comments`, timestamps, and a fixed-text `error`; `404` for an unknown or expired job |
| `GET` | `/youtube/jobs/{job_id}/result` | For a completed job, exactly the `POST /youtube/fetch-comments` response; `409` while the job is not completed; `404` for an unknown or expired job |
| `GET` | `/sentiment/summary?target=` | Stored sentiment counts for a target (exact target text, see note below) |
| `GET` | `/sentiment/stance-summary?target=` | Stored stance counts for a target (exact target text, see note below) |
| `GET` | `/dataset/export-csv` | CSV export of stored comments with video and sentiment data |
| `GET` | `/compare?target_a=&target_b=` | Read-only comparison of two targets; optional `start_date`, `end_date` (`YYYY-MM-DD`, UTC) and `interval` (`day`, `week` or `month`; default `week`) |

Example request body for `POST /youtube/fetch-comments` and
`POST /youtube/jobs`:

```json
{
  "url": "https://www.youtube.com/watch?v=VIDEO_ID",
  "target": "KCR"
}
```

Example job status (`GET /youtube/jobs/{job_id}`):

```json
{
  "job_id": "5f0c3a1e9b2d4c6f8a7e1b3d5c9f0a2e",
  "status": "running",
  "stage": "analyzing",
  "video_id": "VIDEO_ID",
  "target": "KCR",
  "video": {"youtube_video_id": "VIDEO_ID", "title": "Assembly debate"},
  "total_comments": 1200,
  "processed_comments": 340,
  "saved_comments": 300,
  "queue_position": null,
  "created_at": "2026-12-24T10:00:00Z",
  "started_at": "2026-12-24T10:00:02Z",
  "finished_at": null,
  "error": null
}
```

**Notes**

- **Sentiment summaries match the target text exactly.** Results are stored
  with the target text as entered when a video was analysed (surrounding
  spaces removed). The summary endpoints compare that text exactly, so
  `?target=KCR` and `?target=kcr` are counted separately. Use the same
  spelling as during analysis. (`/compare` instead uses the shared alias
  matcher.)
- **`/db-test` is for local development only.** It connects to the configured
  database and returns its name. On failure it returns the database driver's
  error message, which can include connection details such as host and user
  name. Keep the API bound to `127.0.0.1`, as in the start command above, and
  never expose this endpoint publicly.
- **Background jobs are kept in memory only.** One worker thread in the API
  process runs the jobs one at a time, in submission order. **Job status and
  results are lost when the API restarts**, and a finished job is kept for
  30 minutes (at most 50 jobs); after that its ID returns 404. Comments and
  analyses already committed (every 100 comments) are **not** lost: submitting
  the video again reuses them, so only the YouTube download is repeated. When
  the API stops, queued jobs and the running job are marked `interrupted`;
  the running job stops before its next comment and only its uncommitted
  part is discarded.
- **One analysis per video and target at a time.** A job and a synchronous
  `fetch-comments` request for the same video and target (`KCR` and `K.C.R`
  count as the same target) never run together: the later one waits for the
  earlier one and then reuses its stored results. Different targets or videos
  do not wait for each other, except that jobs run one at a time.
- **`saved_comments`** counts the comments whose analysis is committed;
  `processed_comments` may be ahead of it by up to 99 uncommitted comments.
- **Errors are fixed texts.** A failed job reports a short code and a fixed
  message (for example `comments_disabled` or `quota_exceeded`, with the same
  text as the synchronous endpoint's error); unexpected errors give a generic
  message. Exception details and stack traces are only written to the server
  log.
- **News endpoints are not available.** `POST /news/fetch`,
  `GET /news/articles` and `GET /news/summary` exist in
  `app/routers/news_router.py`, but the router is not registered, so these
  paths return 404.

The complete schema is available in Swagger UI at `/docs` while the backend
is running.

## 13. Testing and verification

The backend has two kinds of tests:

| Kind | Needs | Runs |
|---|---|---|
| **Offline tests** (default) | No database server, no network | Every `pytest` run |
| **Guarded PostgreSQL integration tests** | A dedicated, disposable PostgreSQL **test** database | Only when explicitly configured; skipped otherwise |

### Offline backend tests (verified configuration)

In a new `cmd.exe` terminal, from `backend\` with the virtual environment
active:

```bat
set PYTHON_DOTENV_DISABLED=1
set DATABASE_URL=postgresql+psycopg://nobody@127.0.0.1:1/blocked_test_run
set YOUTUBE_API_KEY=not-used
python -m pytest -q tests
```

- `PYTHON_DOTENV_DISABLED=1` stops `backend\.env` from being loaded, so the
  tests never see your real configuration.
- `DATABASE_URL` points at an unreachable address, so nothing can connect to a
  real database.
- The tests do not call the YouTube or GNews APIs and do not load the
  transformer models (they are replaced by test stubs).
- The suite covers target matching, stance rules, target summaries, the
  comparison API, the `fetch-comments` endpoint, background analysis jobs
  (queue, progress, shutdown, coordination), CORS configuration,
  migrations and their safety guards, and the inactive News pipeline.
- The `set` commands stay in effect for that terminal. Close it after
  testing and do not reuse it to start the backend; start the backend in a
  separate terminal.

### Guarded PostgreSQL integration tests

These run real migrations and queries, but only against a **separate,
disposable test database** named in `MIGRATION_TEST_DATABASE_URL` and
confirmed by `MIGRATION_TEST_CONFIRM`; the tests refuse any other database.
Follow [`docs/database.md`](docs/database.md), section 6 *Tests*. Never point
these settings at the production database or at your development database.

### Frontend

Run these commands starting from the repository root:

```bat
cd frontend
npm test            # Node.js test runner (tests/*.test.mjs)
npm run lint        # ESLint
npx tsc --noEmit    # TypeScript type check
npm run build       # production build
```

### Latest recorded results

| Check | Result | Recorded |
|---|---|---|
| Offline backend tests | 877 passed, 38 skipped (PostgreSQL integration tests), 0 failed | 2026-12-22 |
| Backend tests with the guarded PostgreSQL integration tests | 866 passed, 0 failed | 2026-12-20, before the 49 CORS configuration tests were added (those use no database) |
| Frontend tests | 61 passed, 0 failed | 2026-12-22 |
| ESLint / TypeScript | 0 problems / 0 errors | 2026-12-22 |
| Production build | Successful | 2026-12-22 |

These results describe software correctness only; see
[Limitations](#77-limitations) regarding model evaluation.

## 14. Screenshots

> Screenshots are not yet included. To add one, save the image under
> `docs/screenshots/` with the file name shown and remove the `<!-- -->`
> around its line.

**Home – YouTube analysis dashboard**
<!-- ![Home dashboard](docs/screenshots/home-dashboard.png) -->
*Placeholder: `docs/screenshots/home-dashboard.png`*

**Analysis results – sentiment and stance charts**
<!-- ![Analysis results](docs/screenshots/analysis-results.png) -->
*Placeholder: `docs/screenshots/analysis-results.png`*

**Leader comparison (`/compare`)**
<!-- ![Leader comparison](docs/screenshots/compare.png) -->
*Placeholder: `docs/screenshots/compare.png`*

**News page in sample-data mode (`/news`)**
<!-- ![News page, sample data](docs/screenshots/news-sample.png) -->
*Placeholder: `docs/screenshots/news-sample.png`*

**PDF report**
<!-- ![PDF report](docs/screenshots/pdf-report.png) -->
*Placeholder: `docs/screenshots/pdf-report.png`*

**Swagger UI (`/docs`)**
<!-- ![Swagger UI](docs/screenshots/swagger.png) -->
*Placeholder: `docs/screenshots/swagger.png`*

## 15. Current implementation status

| Component | Status |
|---|---|
| YouTube comment collection (YouTube Data API v3) | ✅ Implemented – core functionality |
| Preprocessing (language, emoji, cleaning) | ✅ Implemented |
| Sentiment classification (RoBERTa, CardiffNLP) | ✅ Implemented |
| Target matching and target-aware stance detection | ✅ Implemented (rule-based) |
| Per-video target summary dashboard | ✅ Implemented |
| Background analysis jobs with progress | ✅ Implemented – one in-process worker; job state is in memory and lost on API restart (committed analyses are kept) |
| Leader comparison (`/compare`) | ✅ Implemented |
| CSV export and PDF report | ✅ Implemented |
| Alembic migrations and database safety guards | ✅ Implemented |
| Configurable CORS and development origins | ✅ Implemented |
| News backend (GNews client, analysis, storage) | ⚠️ Built and covered by automated tests, but the **router is not registered** – no News endpoints are served |
| News frontend page | ⚠️ Implemented with **sample data only** (`NEWS_LIVE_API = false`); no live News fetching |
| Reddit or other social platforms | ❌ Not implemented |
| Authentication and user accounts | ❌ Not implemented |
| Deployment | ❌ Not deployed; local development only |

Activating News requires a separate, reviewed process documented in
[`docs/news-activation-runbook.md`](docs/news-activation-runbook.md)
(database migration with backup verification, router registration and the
frontend switch). Until then, News data shown in the interface is sample data.

## 16. Future enhancements

- Activate the News pipeline after the reviewed steps in the activation
  runbook, making the platform genuinely multi-source.
- Add further sources such as Reddit (planned; not implemented).
- Design and review a safe first-time setup path for development databases.
- Replace or complement the rule-based stance method with a learned model
  (for example a fine-tuned or zero-shot transformer, building on the existing
  mDeBERTa experiment).
- Create a manually labelled evaluation dataset and report accuracy,
  precision, recall and F1 for sentiment and stance.
- Improve sentiment analysis for Telugu and code-mixed text.
- Expand the alias table to more leaders and parties.
- Durable background jobs that survive an API restart (stored in the
  database, which needs a reviewed migration) and scheduled collection.
- Authentication, rate limiting and HTTPS for a deployed version.
- Containerised deployment.

## 17. Team members and project guide

> To be completed by the project team. Add or remove rows to match the team.

| Role | Name | Roll number |
|---|---|---|
| Team member | [Name] | [Roll number] |
| Team member | [Name] | [Roll number] |

**Project guide:** [Guide name], [Designation]

**Department:** [Department name]

**Institution / University:** [Institution name]

**Academic year:** [Academic year]

---

## Acknowledgements

- [CardiffNLP](https://huggingface.co/cardiffnlp) for the
  `twitter-roberta-base-sentiment-latest` sentiment model.
- [Hugging Face](https://huggingface.co/) for the Transformers library and
  model hosting.
- The [YouTube Data API v3](https://developers.google.com/youtube/v3) by
  Google, used to collect public video comments.

## License

This repository does not contain a LICENSE file. **All rights reserved**:
no permission is granted to copy, modify or distribute this code without the
authors' permission.

---

*Real environment files, API keys and passwords must never be committed to
this repository.*
