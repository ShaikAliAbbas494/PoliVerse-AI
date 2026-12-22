"""
Safety rules for Alembic operations (used by alembic/env.py and the
scripts in scripts/db/). Unit-tested without a database server.

URL rules (every PostgreSQL target, before connecting)
------------------------------------------------------
* psycopg 3 driver; an explicit, plain database name;
* no query parameter except a small allow-list (sslmode, ...): libpq
  parameters such as dbname, host, hostaddr, port, service or options
  could silently connect somewhere other than the URL says;
* no multi-host lists; the libpq variables PGSERVICE, PGSERVICEFILE,
  PGHOSTADDR and PGOPTIONS must not be set (they override the URL).

Protected database
------------------
A PostgreSQL target is PROTECTED when ANY of these holds:
  * the URL came from DATABASE_URL (the application database);
  * its host, port and database equal those of DATABASE_URL, where only
    "localhost", "127.0.0.1", "::1" and an empty host count as the same
    host (another hostname or a LAN IP of the same machine is NOT
    recognised as the same server: protection then rests on the name
    rules below and on the post-connect name check);
  * DATABASE_URL is missing or fails the URL rules;
  * its name is in DEFAULT_PROTECTED_DATABASES or in the
    comma-separated ALEMBIC_PROTECTED_DATABASES variable.
After connecting, the server's own answer (current_database(),
port, system identifier) is checked again: a mismatch with the URL,
or a protected database reached through a "non-protected" URL,
stops everything before any check or migration runs.

Write operations (upgrade, downgrade, stamp) on a protected target -
online or as offline SQL - require ALL of:
  * -x approve_production=<database name>
  * -x backup_manifest=<path> from scripts/db/verify_backup.py: sealed,
    archive created < 24 h ago, restored by the script into its own
    new database with pg_restore exit code 0, restored data
    fingerprints equal to a consistent snapshot of the source, backup
    file unchanged (size, SHA-256), source identity = this server;
  * immediately before the migration runs (same transaction): the live
    YouTube tables and sequences still have exactly the fingerprints
    recorded from the source when the backup was verified.
  upgrade additionally:
  * -x approve_revision=<full revision id>, and the destination must
    be exactly that revision ("head", relative or partial ids refused).
  stamp additionally:
  * destination exactly the baseline revision; no version table yet;
  * -x baseline_report=<path> from scripts/db/check_baseline.py:
    sealed, result "match", < 24 h old, made with the current baseline
    file (SHA-256), and (online) its schema digest equal to a fresh
    snapshot of the live database taken just before stamping.
  downgrade additionally:
  * -x approve_news_downgrade=<database name>  (separate approval)
  * destination exactly the baseline revision (News tables only).

A non-protected PostgreSQL target needs -x disposable_database=<name>
before any write or unknown operation. SQLite targets (tests) need
nothing. Unknown Alembic operations are treated as writes.

Evidence files are sealed with a SHA-256 of their content. The seal
detects accidental or careless edits; it is not a signature and does
not stop deliberate forgery by someone who can run the scripts.
"""

import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url


BASELINE_REVISION = "0001_youtube_baseline"
NEWS_REVISION = "0002_news_tables"

YOUTUBE_TABLES = ("videos", "comments", "sentiments", "youtube_jobs")
NEWS_TABLES = ("news_articles", "news_analyses")

YOUTUBE_SEQUENCES = tuple(f"{table}_id_seq" for table in YOUTUBE_TABLES)

DEFAULT_PROTECTED_DATABASES = ("poliverse_ai",)

MAX_EVIDENCE_AGE = timedelta(hours=24)

BACKUP_MANIFEST_KIND = "poliverse-backup-manifest"
BASELINE_REPORT_KIND = "poliverse-baseline-check"

RESTORE_DATABASE_PREFIX = "poliverse_restore_check_"

BACKEND_DIR = Path(__file__).resolve().parents[1]
BASELINE_FILE = BACKEND_DIR / "alembic" / "versions" / "0001_youtube_baseline.py"

# Query parameters that cannot change which server or database is used.
ALLOWED_QUERY_KEYS = frozenset({
    "sslmode", "sslrootcert", "sslcert", "sslkey", "sslcrl",
    "connect_timeout", "application_name",
})

# libpq environment variables that override or redirect a URL.
FORBIDDEN_LIBPQ_ENV = ("PGSERVICE", "PGSERVICEFILE", "PGHOSTADDR", "PGOPTIONS")

DATABASE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,62}$")


class MigrationSafetyError(RuntimeError):
    """An Alembic operation was refused by a safety rule."""


# -----------------------------------------
# OPERATIONS
# -----------------------------------------

# Names of the functions alembic.command passes to env.py
# (EnvironmentContext.context_opts["fn"]); tested against the real
# commands in tests/test_migrations_sqlite.py.
WRITE_OPERATIONS = {
    "upgrade": "upgrade",
    "downgrade": "downgrade",
    "do_stamp": "stamp",
    "do_ensure_version": "ensure_version",
}

READ_ONLY_OPERATIONS = {
    "retrieve_migrations",      # revision --autogenerate, check
    "show_current",             # show current
    "display_version",          # current
    "_display_current_history", # history -i
    "edit_current",             # edit current
    "nothing",                  # merge
}


def classify_operation(fn) -> str:
    """'upgrade' | 'downgrade' | 'stamp' | 'ensure_version' | 'read' | 'unknown'."""
    name = getattr(fn, "__name__", None)
    if name in WRITE_OPERATIONS:
        return WRITE_OPERATIONS[name]
    if name in READ_ONLY_OPERATIONS:
        return "read"
    return "unknown"


# -----------------------------------------
# URL AND TARGET
# -----------------------------------------

@dataclass(frozen=True)
class Target:
    backend: str
    database: str
    protected: bool
    reasons: tuple = ()
    host: str = ""
    port: int = 0

    @property
    def label(self) -> str:
        # Database name only: never user, password or host.
        text_ = f"{self.backend} database '{self.database}'"
        return text_ + (" [PROTECTED]" if self.protected else "")


def _host(value) -> str:
    value = (value or "").strip().lower()
    return "localhost" if value in ("", "localhost", "127.0.0.1", "::1") else value


def postgres_identity(url, environ=None):
    """
    Validate a PostgreSQL URL and return (host, port, database) as the
    driver will really use them. Raises MigrationSafetyError.
    """
    environ = os.environ if environ is None else environ
    url = make_url(url)

    if url.get_backend_name() != "postgresql":
        raise MigrationSafetyError(
            f"Unsupported database backend {url.get_backend_name()!r}: "
            "only PostgreSQL and SQLite (tests) are supported."
        )
    if url.get_driver_name() != "psycopg":
        raise MigrationSafetyError(
            "The URL must use the psycopg 3 driver (postgresql+psycopg://)."
        )

    unsafe = sorted(key for key in url.query if key not in ALLOWED_QUERY_KEYS)
    if unsafe:
        raise MigrationSafetyError(
            f"The database URL has query parameters that could change the "
            f"real server or database: {unsafe}. Remove them."
        )

    set_env = [name for name in FORBIDDEN_LIBPQ_ENV if environ.get(name)]
    if set_env:
        raise MigrationSafetyError(
            f"Unset the libpq variables {set_env}: they override the URL."
        )

    database = url.database or ""
    if not DATABASE_NAME.match(database):
        raise MigrationSafetyError(
            "The database URL must name one plain database "
            "(letters, digits, underscore)."
        )

    host = url.host or environ.get("PGHOST") or ""
    port = url.port or environ.get("PGPORT") or 5432
    if "," in host or "," in str(port):
        raise MigrationSafetyError("Multi-host database URLs are not supported.")
    try:
        port = int(port)
    except ValueError:
        raise MigrationSafetyError("Invalid database port.")

    return _host(host), port, database


def protected_names(environ=None) -> set:
    environ = os.environ if environ is None else environ
    extra = environ.get("ALEMBIC_PROTECTED_DATABASES", "")
    return set(DEFAULT_PROTECTED_DATABASES) | {
        name.strip() for name in extra.split(",") if name.strip()
    }


def application_database(app_url, environ=None):
    """(host, port, database) of DATABASE_URL, or None if unusable."""
    if not app_url:
        return None
    try:
        return postgres_identity(app_url, environ)
    except Exception:
        return None


def describe_target(url, *, app_url, source, environ=None) -> Target:
    """
    url      target URL (str or sqlalchemy URL)
    app_url  DATABASE_URL value (may be None)
    source   "connection" | "ALEMBIC_DATABASE_URL" | "DATABASE_URL" | ...
    """
    url = make_url(url)

    if url.get_backend_name() == "sqlite":
        return Target("sqlite", url.database or ":memory:", False)

    host, port, database = postgres_identity(url, environ)

    reasons = []
    if source == "DATABASE_URL":
        reasons.append("it is the application database (DATABASE_URL)")

    app = application_database(app_url, environ)
    if app is None:
        reasons.append(
            "DATABASE_URL is missing or unusable, so the target cannot "
            "be shown to be a different database"
        )
    elif app == (host, port, database):
        reasons.append("same server and database as DATABASE_URL")

    if database in protected_names(environ):
        reasons.append("its name is on the protected list")

    return Target("postgresql", database, bool(reasons), tuple(reasons), host, port)


# -----------------------------------------
# CONNECTED IDENTITY
# -----------------------------------------

def server_identity(connection) -> dict:
    """
    What the server itself reports (read-only). PostgreSQL: database,
    address, port and - when the role may read it - the cluster's
    system identifier.
    """
    if connection.dialect.name != "postgresql":
        return {"database": connection.engine.url.database, "address": None,
                "port": None, "system_identifier": None}

    row = connection.execute(text(
        "SELECT current_database() AS database, "
        "inet_server_addr()::text AS address, inet_server_port() AS port, "
        "has_function_privilege('pg_control_system()', 'EXECUTE') AS can_read_id"
    )).mappings().one()

    system_identifier = None
    if row["can_read_id"]:
        system_identifier = connection.execute(
            text("SELECT system_identifier::text FROM pg_control_system()")
        ).scalar()

    return {
        "database": row["database"],
        "address": row["address"],
        "port": row["port"],
        "system_identifier": system_identifier,
    }


def check_connected_identity(target: Target, identity: dict, app_url, environ=None) -> None:
    """
    Compare the server's answer with what the URL promised, and
    re-apply the protection rules to the REAL database.
    """
    if target.backend != "postgresql":
        return

    actual = identity.get("database")
    if actual != target.database:
        raise MigrationSafetyError(
            f"Connected to database {actual!r}, but the URL names "
            f"{target.database!r}. Refusing."
        )
    # The server port is not compared with the URL port: port
    # forwarding (Docker, SSH) legitimately makes them differ, and the
    # URL rules already stop libpq from redirecting the connection.

    # Any database with the application database's NAME counts as
    # protected here, whatever server it is on: the safe direction.
    app = application_database(app_url, environ)
    really_protected = actual in protected_names(environ) or (
        app is not None and app[2] == actual
    )
    if really_protected and not target.protected:
        raise MigrationSafetyError(
            f"The connected database {actual!r} is protected, but the URL "
            "was classified as disposable. Refusing."
        )


def check_evidence_identity(identity: dict, recorded: dict, what: str) -> None:
    """The evidence must come from this very server and database."""
    recorded = recorded or {}
    if recorded.get("database") != identity.get("database"):
        raise MigrationSafetyError(f"The {what} is for another database.")
    for key in ("port", "system_identifier"):
        if recorded.get(key) is not None and identity.get(key) is not None \
                and recorded[key] != identity[key]:
            raise MigrationSafetyError(f"The {what} was made on another server ({key}).")


# -----------------------------------------
# EVIDENCE FILES
# -----------------------------------------

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def _parse_time(value):
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def baseline_file_sha256(path=BASELINE_FILE) -> str:
    """SHA-256 of the baseline migration (line endings normalised)."""
    data = Path(path).read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def _canonical(document: dict) -> bytes:
    body = {key: value for key, value in document.items() if key != "integrity"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def seal(document: dict) -> dict:
    """Return a copy with an "integrity" SHA-256 of its content."""
    sealed = dict(document)
    sealed["integrity"] = hashlib.sha256(_canonical(document)).hexdigest()
    return sealed


def check_seal(document: dict, what: str) -> None:
    if document.get("integrity") != hashlib.sha256(_canonical(document)).hexdigest():
        raise MigrationSafetyError(f"The {what} was modified after it was written.")


def _load(path, what):
    if not path:
        raise MigrationSafetyError(f"Missing {what}.")
    try:
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, ValueError) as error:
        raise MigrationSafetyError(f"Cannot read {what} ({error.__class__.__name__}).")
    if not isinstance(document, dict):
        raise MigrationSafetyError(f"The {what} is not a JSON object.")
    return document


def check_fresh(value, what, now):
    moment = _parse_time(value)
    if moment is None:
        raise MigrationSafetyError(f"{what}: missing or invalid timestamp.")
    if moment > now + timedelta(minutes=5):
        raise MigrationSafetyError(f"{what}: timestamp is in the future.")
    if now - moment > MAX_EVIDENCE_AGE:
        raise MigrationSafetyError(
            f"{what} is older than {MAX_EVIDENCE_AGE}; create a new one."
        )
    return moment


def check_restore_database_name(name: str, source_database: str, environ=None) -> None:
    """The restore target must be a new, clearly disposable database."""
    if not (isinstance(name, str) and name.startswith(RESTORE_DATABASE_PREFIX)
            and DATABASE_NAME.match(name)):
        raise MigrationSafetyError(
            f"Restore database must be named {RESTORE_DATABASE_PREFIX}...: {name!r}"
        )
    if name == source_database or name in protected_names(environ):
        raise MigrationSafetyError("The restore target must not be a protected database.")


def new_restore_database_name(now=None) -> str:
    now = now or utc_now()
    return f"{RESTORE_DATABASE_PREFIX}{now:%Y%m%d%H%M%S}_{secrets.token_hex(3)}"


def verify_backup_manifest(path, database: str, now=None, environ=None) -> dict:
    """Validate a verify_backup.py manifest. Raises MigrationSafetyError."""
    now = now or utc_now()
    what = "backup manifest (-x backup_manifest=...)"
    manifest = _load(path, what)

    if manifest.get("kind") != BACKUP_MANIFEST_KIND:
        raise MigrationSafetyError("Not a PoliVerse backup manifest.")
    check_seal(manifest, "backup manifest")
    if manifest.get("database") != database:
        raise MigrationSafetyError("The backup manifest is for a different database.")
    if manifest.get("verified") is not True:
        raise MigrationSafetyError("The backup did not pass verification.")

    # --- archive ---
    if manifest.get("archive_format") != "CUSTOM":
        raise MigrationSafetyError("Only pg_dump custom-format (-F c) archives are accepted.")
    if manifest.get("archive_problems"):
        raise MigrationSafetyError("The backup archive has problems.")
    missing = set(YOUTUBE_TABLES) - set(manifest.get("archive_tables_with_data") or [])
    if missing:
        raise MigrationSafetyError(f"The backup has no data for: {sorted(missing)}.")
    created = check_fresh(manifest.get("archive_created_at"), "The backup archive", now)

    backup = manifest.get("backup_file")
    if not backup or not os.path.isfile(backup):
        raise MigrationSafetyError("The backup file recorded in the manifest is missing.")
    if os.path.getsize(backup) != manifest.get("size_bytes"):
        raise MigrationSafetyError("The backup file size changed since verification.")
    if sha256_file(backup) != manifest.get("sha256"):
        raise MigrationSafetyError("The backup file checksum changed since verification.")

    # --- restore ---
    if manifest.get("restore_exit_code") != 0:
        raise MigrationSafetyError("pg_restore did not succeed for this backup.")
    check_restore_database_name(manifest.get("restore_database"), database, environ)

    fingerprints = manifest.get("fingerprints") or {}
    source, restored = fingerprints.get("source") or {}, fingerprints.get("restored") or {}
    if not set(YOUTUBE_TABLES) <= set(source) or source != restored:
        raise MigrationSafetyError(
            "Restored data does not match the source database snapshot."
        )
    if set((source.get("sequences") or {})) != set(YOUTUBE_SEQUENCES):
        raise MigrationSafetyError(
            "Restored data does not match the source database snapshot "
            "(sequence states missing)."
        )

    verified = check_fresh(manifest.get("verified_at"), "The backup verification", now)
    if created > verified:
        raise MigrationSafetyError("The backup archive is newer than its verification.")

    identity = manifest.get("source_identity") or {}
    if identity.get("database") != database:
        raise MigrationSafetyError("The backup manifest has no source identity.")
    return manifest


def verify_baseline_report(path, database: str, now=None) -> dict:
    """Validate a check_baseline.py report. Raises MigrationSafetyError."""
    now = now or utc_now()
    report = _load(path, "baseline report (-x baseline_report=...)")

    if report.get("kind") != BASELINE_REPORT_KIND:
        raise MigrationSafetyError("Not a PoliVerse baseline report.")
    check_seal(report, "baseline report")
    if report.get("result") != "match":
        raise MigrationSafetyError("The baseline check did not pass.")
    if report.get("actual_database") != database:
        raise MigrationSafetyError("The baseline report is for a different database.")
    if report.get("expected_database") == database:
        raise MigrationSafetyError(
            "The baseline must be compared with a separate database "
            "created by the baseline migration."
        )
    if report.get("expected_revision") != BASELINE_REVISION:
        raise MigrationSafetyError(
            f"The reference database was not at {BASELINE_REVISION}."
        )
    if report.get("actual_revision") not in (None, ""):
        raise MigrationSafetyError("The checked database already has a version.")
    if not report.get("actual_digest"):
        raise MigrationSafetyError("The baseline report has no schema digest.")
    if report.get("baseline_sha256") != baseline_file_sha256():
        raise MigrationSafetyError(
            "The baseline migration file changed since the baseline check; "
            "run scripts/db/check_baseline.py again."
        )
    if (report.get("actual_identity") or {}).get("database") != database:
        raise MigrationSafetyError("The baseline report has no identity for this database.")

    check_fresh(report.get("created_at"), "The baseline report", now)
    check_fresh(report.get("actual_taken_at"), "The live schema snapshot", now)
    check_fresh(report.get("expected_taken_at"), "The reference schema snapshot", now)
    return report


# -----------------------------------------
# DECISIONS
# -----------------------------------------

REVISION_ID = re.compile(r"^[A-Za-z0-9_]+$")
SYMBOLIC_REVISIONS = {"head", "heads", "base"}


def _destinations(destination) -> tuple:
    if destination is None:
        return ()
    if isinstance(destination, (list, tuple)):
        return tuple(str(value) for value in destination)
    return (str(destination),)


def check_before_connect(operation, target: Target, x: dict, destination,
                         now=None, environ=None, known_revisions=None) -> dict:
    """
    Decide whether an operation may run (online, or as offline SQL).
    Returns evidence for check_after_connect(); raises otherwise.
    known_revisions: full revision ids of the script directory (env.py
    passes them, so an approved revision must really exist).
    """
    x = x or {}

    if operation == "read":
        return {}

    if not target.protected:
        if target.backend == "sqlite":
            return {}
        if x.get("disposable_database") != target.database:
            raise MigrationSafetyError(
                f"Refusing to change {target.label}: confirm it is a "
                f"disposable database with "
                f"-x disposable_database={target.database}"
            )
        return {}

    # ----- protected -----
    why = "; ".join(target.reasons)

    if operation in ("unknown", "ensure_version"):
        raise MigrationSafetyError(
            f"Refusing this operation on {target.label} ({why})."
        )

    if x.get("approve_production") != target.database:
        raise MigrationSafetyError(
            f"Refusing to {operation} {target.label} ({why}). "
            f"Explicit approval is required: "
            f"-x approve_production={target.database} together with a "
            f"verified backup (-x backup_manifest=...)."
        )

    evidence = {
        "manifest": verify_backup_manifest(
            x.get("backup_manifest"), target.database, now, environ
        )
    }

    destinations = _destinations(destination)

    if operation == "upgrade":
        approved = x.get("approve_revision")
        if (not approved or approved in SYMBOLIC_REVISIONS
                or not REVISION_ID.match(approved)
                or (known_revisions is not None and approved not in known_revisions)):
            raise MigrationSafetyError(
                "Upgrading a protected database needs the exact approved "
                "revision: -x approve_revision=<full revision id> "
                "(not head, relative or partial ids)."
            )
        if destinations != (approved,):
            raise MigrationSafetyError(
                f"The upgrade destination {destinations} is not the approved "
                f"revision {approved!r}. Run: alembic ... upgrade {approved}"
            )

    if operation == "stamp":
        if destinations != (BASELINE_REVISION,):
            raise MigrationSafetyError(
                f"A protected database may only be stamped with "
                f"{BASELINE_REVISION}."
            )
        evidence["report"] = verify_baseline_report(
            x.get("baseline_report"), target.database, now
        )

    if operation == "downgrade":
        if x.get("approve_news_downgrade") != target.database:
            raise MigrationSafetyError(
                "Downgrading a protected database deletes the News "
                "tables and needs its own approval: "
                f"-x approve_news_downgrade={target.database}"
            )
        if destinations != (BASELINE_REVISION,):
            raise MigrationSafetyError(
                f"A protected database may only be downgraded to "
                f"{BASELINE_REVISION} (News tables only)."
            )

    return evidence


def check_after_connect(operation, target: Target, evidence: dict,
                        current_heads, live_digest=None, identity=None) -> None:
    """Checks that need the live database (read-only)."""
    if not target.protected or operation not in ("stamp", "upgrade", "downgrade"):
        return

    identity = identity or {}
    check_evidence_identity(identity, evidence["manifest"].get("source_identity"),
                            "backup manifest")

    heads = tuple(current_heads or ())

    if operation == "stamp":
        check_evidence_identity(identity, evidence["report"].get("actual_identity"),
                                "baseline report")
        if heads:
            raise MigrationSafetyError(
                "The database already has an Alembic version; refusing to stamp."
            )
        if live_digest != evidence["report"]["actual_digest"]:
            raise MigrationSafetyError(
                "The live schema changed since the baseline check; "
                "run scripts/db/check_baseline.py again."
            )

    if operation in ("upgrade", "downgrade") and not heads:
        raise MigrationSafetyError(
            "The protected database has no Alembic version. Back it up, "
            "verify the baseline and stamp it first; never run the "
            "baseline migration on it."
        )


def _youtube_part(fingerprints) -> dict:
    fingerprints = fingerprints or {}
    part = {table: fingerprints.get(table) for table in YOUTUBE_TABLES}
    part["sequences"] = fingerprints.get("sequences")
    return part


def check_data_unchanged(manifest: dict, live: dict) -> None:
    """
    The live YouTube tables and sequences must equal the source
    fingerprints recorded when the backup was verified: otherwise the
    backup would no longer restore the current data. Called immediately
    before a protected migration runs.
    """
    expected = _youtube_part((manifest.get("fingerprints") or {}).get("source"))
    actual = _youtube_part(live)
    if expected["sequences"] is None or any(expected[t] is None for t in YOUTUBE_TABLES):
        raise MigrationSafetyError("The backup manifest has no source fingerprints.")
    changed = sorted(name for name in expected if expected[name] != actual[name])
    if changed:
        raise MigrationSafetyError(
            f"YouTube data changed since the backup was verified ({', '.join(changed)}). "
            "Stop the API, make and verify a new backup, then retry."
        )


def downgrade_allowed_to(destination) -> None:
    """Every target: never downgrade below the YouTube baseline."""
    for value in _destinations(destination):
        if value == "base" or value.startswith("base") or value == "0":
            raise MigrationSafetyError(
                "Refusing to downgrade below the YouTube baseline: "
                "that would drop the YouTube tables."
            )


# -----------------------------------------
# BACKUP ARCHIVE LISTING (pg_restore --list)
# -----------------------------------------

_ENTRY = re.compile(
    r"^\d+;\s+\d+\s+\d+\s+"
    r"(TABLE DATA|TABLE|SEQUENCE SET|SEQUENCE OWNED BY|SEQUENCE)\s+"
    r"(\S+)\s+(\S+)"
)
_CREATED = re.compile(
    r"^Archive created at (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s*(.*)$", re.I
)
_OFFSET = re.compile(r"^([+-])(\d{2}):?(\d{2})?$")


def parse_archive_time(stamp: str, zone: str, local_zone=None):
    """
    Timestamp of the 'Archive created at' header. pg_dump prints it in
    the local time of the machine that made the dump, with a zone name
    that is not always machine-readable (e.g. "IST", "India Standard
    Time"): UTC/GMT and numeric offsets are honoured, anything else is
    read as THIS machine's local time (the dump is made here).
    Returns (aware datetime, zone_assumed: bool).
    """
    naive = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    zone = (zone or "").strip()
    if zone.upper() in ("UTC", "GMT", "Z"):
        return naive.replace(tzinfo=timezone.utc), False
    match = _OFFSET.match(zone)
    if match:
        sign, hours, minutes = match.groups()
        offset = timedelta(hours=int(hours), minutes=int(minutes or 0))
        return naive.replace(tzinfo=timezone(offset if sign == "+" else -offset)), False
    local_zone = local_zone or datetime.now().astimezone().tzinfo
    return naive.replace(tzinfo=local_zone), True


def parse_archive_listing(listing: str, local_zone=None) -> dict:
    """Parse `pg_restore --list` output (no database involved)."""
    info = {
        "dbname": None,
        "format": None,
        "dumped_from": None,
        "dumped_by": None,
        "created_at": None,
        "created_zone_assumed": None,
        "tables": set(),
        "table_data": set(),
        "sequence_sets": set(),
    }
    headers = {
        "dbname": "dbname",
        "format": "format",
        "dumped from database version": "dumped_from",
        "dumped by pg_dump version": "dumped_by",
    }
    for raw in listing.splitlines():
        line = raw.strip()
        if line.startswith(";"):
            body = line.lstrip(";").strip()
            created = _CREATED.match(body)
            if created:
                try:
                    moment, assumed = parse_archive_time(*created.groups(), local_zone=local_zone)
                    info["created_at"], info["created_zone_assumed"] = iso(moment), assumed
                except ValueError:
                    pass
                continue
            if ":" in body:
                key, _, value = body.partition(":")
                field = headers.get(key.strip().lower())
                if field:
                    info[field] = value.strip()
            continue
        match = _ENTRY.match(line)
        if not match:
            continue
        kind, schema, name = match.groups()
        if schema != "public":
            continue
        if kind == "TABLE":
            info["tables"].add(name)
        elif kind == "TABLE DATA":
            info["table_data"].add(name)
        elif kind == "SEQUENCE SET":
            info["sequence_sets"].add(name)
    return info


def check_archive_listing(info: dict, database: str, now=None) -> list:
    """Problems found in a parsed archive listing (empty = OK)."""
    now = now or utc_now()
    problems = []
    if info.get("dbname") != database:
        problems.append(
            f"archive is of database {info.get('dbname')!r}, expected {database!r}"
        )
    if (info.get("format") or "").upper() != "CUSTOM":
        problems.append("archive is not a pg_dump custom-format (-F c) archive")
    try:
        check_fresh(info.get("created_at"), "archive creation time", now)
    except MigrationSafetyError as error:
        problems.append(str(error))
    for table in YOUTUBE_TABLES:
        if table not in info["tables"]:
            problems.append(f"table {table} missing")
        if table not in info["table_data"]:
            problems.append(f"data of table {table} missing")
    for sequence in YOUTUBE_SEQUENCES:
        if sequence not in info["sequence_sets"]:
            problems.append(f"sequence value {sequence} missing")
    return problems


# -----------------------------------------
# DATA FINGERPRINTS (backup restore check)
# -----------------------------------------

# Fixed output settings so both databases render rows identically.
FINGERPRINT_SETTINGS = (
    "SET LOCAL TimeZone = 'UTC'",
    "SET LOCAL DateStyle = 'ISO, YMD'",
    "SET LOCAL IntervalStyle = 'postgres'",
    "SET LOCAL extra_float_digits = 1",
    "SET LOCAL bytea_output = 'hex'",
)


def table_fingerprints(connection, tables) -> dict:
    """
    Per existing table: row count, highest id and a hash of every row
    in id order. Read-only. Call inside a transaction (PostgreSQL:
    REPEATABLE READ gives one consistent snapshot for all tables).
    """
    existing = set(inspect(connection).get_table_names())
    quote = connection.dialect.identifier_preparer.quote
    result = {}

    if connection.dialect.name == "postgresql":
        for statement in FINGERPRINT_SETTINGS:
            connection.execute(text(statement))
        for table in tables:
            if table not in existing:
                continue
            row = connection.execute(text(
                f"SELECT count(*) AS rows, max(t.id)::text AS max_id, "
                f"md5(coalesce(string_agg(t::text, E'\\n' ORDER BY t.id), '')) AS content "
                f"FROM {quote(table)} AS t"
            )).mappings().one()
            result[table] = {"rows": row["rows"], "max_id": row["max_id"], "content": row["content"]}
        return result

    for table in tables:  # SQLite (tests)
        if table not in existing:
            continue
        rows = connection.execute(text(f"SELECT * FROM {quote(table)} ORDER BY id")).all()
        digest = hashlib.md5("\n".join(repr(tuple(r)) for r in rows).encode("utf-8")).hexdigest()
        max_id = str(max((r[0] for r in rows), default=None)) if rows else None
        result[table] = {"rows": len(rows), "max_id": max_id, "content": digest}
    return result


def sequence_states(connection, sequences) -> dict:
    """
    last_value and is_called of each sequence, in sorted name order.
    PostgreSQL only (SQLite: {}). Read directly from the sequence
    relation, which needs SELECT privilege on it: without it the
    sequence cannot be verified and MigrationSafetyError is raised
    (pg_sequences would show NULL instead, indistinguishable from a
    sequence that was never used). Sequence values are not
    transactional: nothing may call nextval() meanwhile (API stopped).
    """
    if connection.dialect.name != "postgresql":
        return {}
    quote = connection.dialect.identifier_preparer.quote
    states = {}
    for name in sorted(sequences):
        if connection.execute(text("SELECT to_regclass(:name)"), {"name": name}).scalar() is None:
            raise MigrationSafetyError(f"Sequence {name} not found.")
        if not connection.execute(
            text("SELECT has_sequence_privilege(:name, 'SELECT')"), {"name": name}
        ).scalar():
            raise MigrationSafetyError(
                f"No SELECT privilege on sequence {name}: its state cannot be verified."
            )
        row = connection.execute(
            text(f"SELECT last_value::text AS last_value, is_called FROM {quote(name)}")
        ).mappings().one()
        states[name] = {"last_value": row["last_value"], "is_called": bool(row["is_called"])}
    return states


def data_fingerprints(connection, tables) -> dict:
    """Table fingerprints plus the YouTube sequence states ("sequences")."""
    result = table_fingerprints(connection, tables)
    result["sequences"] = sequence_states(connection, YOUTUBE_SEQUENCES)
    return result


def live_youtube_fingerprints(connection) -> dict:
    """
    data_fingerprints of the YouTube tables inside a savepoint that is
    rolled back, so the fixed output settings (SET LOCAL) do not leak
    into the migration transaction. Read-only.
    """
    savepoint = connection.begin_nested()
    try:
        return data_fingerprints(connection, YOUTUBE_TABLES)
    finally:
        savepoint.rollback()
