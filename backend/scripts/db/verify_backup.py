"""
Verify a pg_dump backup before any Alembic stamp / upgrade / downgrade
of a protected database. Writes <backup>.manifest.json, which
alembic/env.py requires (-x backup_manifest=...).

    venv\\Scripts\\python scripts\\db\\verify_backup.py ^
        --backup D:\\backups\\poliverse_ai_2026-12-11.dump --database poliverse_ai

Stop the API (and anything else writing to the database) BEFORE taking
the dump and keep it stopped until the migration is done: the restored
data is compared with the live data.

Steps (the source URL comes from DATABASE_URL, never the command line):
  1. `pg_restore --list`: custom format, database name, archive created
     less than 24 h ago, every YouTube table with data and every
     sequence value. Size and SHA-256 of the file are recorded.
  2. A consistent fingerprint of the source data (one REPEATABLE READ,
     READ ONLY transaction): per table row count, highest id and a hash
     of every row, plus last_value / is_called of every YouTube
     sequence (needs SELECT privilege on the sequences).
  3. The script CREATES ITS OWN new database
     poliverse_restore_check_<time>_<random> (from template0, on the
     same server, through the maintenance database "postgres"), and
     restores the archive into it with
     `pg_restore --exit-on-error --single-transaction`. A truncated or
     damaged archive makes pg_restore fail: the backup is rejected.
  4. The same fingerprint of the restored copy must equal the source.
  5. The restore database is dropped again (--keep-restore keeps it).
     Only a database with the poliverse_restore_check_ prefix that this
     run created is ever dropped; protected databases are never written.

The manifest is sealed with a SHA-256 of its content (detects edits).
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

from _common import checked_url, read_only_connection, url_from_env

from sqlalchemy import create_engine, pool, text

from app.migration_safety import (
    BACKUP_MANIFEST_KIND,
    FORBIDDEN_LIBPQ_ENV,
    NEWS_TABLES,
    YOUTUBE_TABLES,
    MigrationSafetyError,
    check_archive_listing,
    check_restore_database_name,
    iso,
    new_restore_database_name,
    parse_archive_listing,
    protected_names,
    seal,
    server_identity,
    sha256_file,
    data_fingerprints,
    utc_now,
)

TABLES = YOUTUBE_TABLES + NEWS_TABLES


class PostgresOperations:
    """The real operations (PostgreSQL server and pg_restore)."""

    def __init__(self, source_url, pg_restore, maintenance_db="postgres"):
        self.source_url = checked_url(source_url)
        self.pg_restore = pg_restore
        if maintenance_db in protected_names() or maintenance_db == self.source_url.database:
            raise MigrationSafetyError("The maintenance database must not be a protected database.")
        self.admin_url = self.source_url.set(database=maintenance_db)

    def list_archive(self, backup):
        result = subprocess.run(
            [self.pg_restore, "--list", backup],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        return result.returncode, result.stdout

    def snapshot(self, database=None):
        url = self.source_url if database is None else self.source_url.set(database=database)
        with read_only_connection(url) as connection:
            return server_identity(connection), data_fingerprints(connection, TABLES)

    def _admin(self, statement, **params):
        engine = create_engine(self.admin_url, poolclass=pool.NullPool,
                               hide_parameters=True, isolation_level="AUTOCOMMIT")
        try:
            with engine.connect() as connection:
                return connection.execute(text(statement), params).all() \
                    if statement.lstrip().upper().startswith("SELECT") \
                    else connection.execute(text(statement))
        finally:
            engine.dispose()

    def _quoted(self, name):
        check_restore_database_name(name, self.source_url.database)
        return '"' + name + '"'  # name is [A-Za-z0-9_] only (checked)

    def create_database(self, name):
        quoted = self._quoted(name)
        if self._admin("SELECT 1 FROM pg_database WHERE datname = :name", name=name):
            raise MigrationSafetyError(f"Database {name} already exists; refusing to reuse it.")
        self._admin(f"CREATE DATABASE {quoted} TEMPLATE template0")

    def drop_database(self, name):
        self._admin(f"DROP DATABASE IF EXISTS {self._quoted(name)}")

    def restore(self, backup, name):
        self._quoted(name)
        url = self.source_url
        env = {k: v for k, v in os.environ.items() if k not in FORBIDDEN_LIBPQ_ENV}
        if url.password:
            env["PGPASSWORD"] = str(url.password)
        command = [self.pg_restore, "--exit-on-error", "--single-transaction",
                   "--no-password", "--dbname", name,
                   "--host", url.host or "localhost", "--port", str(url.port or 5432)]
        if url.username:
            command += ["--username", url.username]
        command.append(backup)
        result = subprocess.run(command, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", env=env)
        errors = [line for line in result.stderr.splitlines() if "error" in line.lower()]
        return result.returncode, errors[:10]


def write_manifest(path, manifest) -> None:
    """
    Write the sealed manifest atomically: a temporary file in the same
    folder, flushed to disk, then os.replace() onto the manifest path.
    An interrupted write leaves the previous file untouched (never a
    partly written manifest) and removes its temporary file.
    """
    folder = os.path.dirname(path) or "."
    descriptor, temporary = tempfile.mkstemp(
        prefix=os.path.basename(path) + ".", suffix=".tmp", dir=folder
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(seal(manifest), handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def verify(backup, database, ops, *, keep_restore=False, now=None, out=print) -> int:
    """
    Run every check; write the manifest. Returns the exit code.

    The manifest path is overwritten with an UNVERIFIED manifest before
    any check runs, so a failed, refused or crashed run can never leave
    an earlier passing manifest behind; only a fully successful run
    writes "verified": true.
    """
    backup = os.path.abspath(backup)
    path = backup + ".manifest.json"

    manifest = {
        "kind": BACKUP_MANIFEST_KIND,
        "database": database,
        "verified": False,
        "backup_file": backup,
        "status": "verification started; not completed",
    }
    # Replace any earlier manifest FIRST. If that is impossible, stop:
    # an earlier manifest must never stand in for this verification.
    try:
        write_manifest(path, manifest)
    except OSError as error:
        if os.path.exists(path):
            out(
                f"Refusing to verify: cannot replace the existing manifest {path} "
                f"({error.__class__.__name__}: {error.strerror or error}). "
                "That file comes from an EARLIER run and does not describe this "
                "verification; do not use it. Make it writable (or delete it) "
                "and run the verification again."
            )
            return 1
        # No folder for it: then no earlier manifest exists either.

    def fail(problem, message=None):
        manifest.update({"verified": False, "status": "failed", "problem": problem})
        if os.path.isdir(os.path.dirname(path)):
            write_manifest(path, manifest)
        out(message or problem)
        return 1

    if not os.path.isfile(backup) or os.path.getsize(backup) == 0:
        return fail("backup file is missing or empty", "Backup file is missing or empty.")
    size, sha256 = os.path.getsize(backup), sha256_file(backup)
    manifest.update({"size_bytes": size, "sha256": sha256})

    # 1. archive listing
    code, listing = ops.list_archive(backup)
    if code != 0:
        manifest["archive_problems"] = ["pg_restore --list could not read the archive"]
        manifest["status"] = "failed"
        write_manifest(path, manifest)
        out("pg_restore could not read the archive.")
        return 1
    info = parse_archive_listing(listing)
    problems = check_archive_listing(info, database, now)
    manifest.update({
        "archive_format": info["format"],
        "archive_created_at": info["created_at"],
        "archive_created_zone_assumed": info["created_zone_assumed"],
        "dumped_from": info["dumped_from"],
        "dumped_by": info["dumped_by"],
        "archive_tables_with_data": sorted(info["table_data"]),
        "archive_problems": problems,
    })
    if problems:
        manifest["status"] = "failed"
        write_manifest(path, manifest)
        for problem in problems:
            out(f"  PROBLEM: {problem}")
        out("Archive check: FAILED")
        return 1
    if info["created_zone_assumed"]:
        out("  note: archive time zone read as this machine's local time")

    # 2. consistent source fingerprint
    source_identity, source = ops.snapshot()
    if source_identity.get("database") != database:
        return fail("source database is not the database named by --database",
                    "The source database (DATABASE_URL) is not the database named by --database.")

    # 3. restore into a new database created here
    name = new_restore_database_name(now)
    check_restore_database_name(name, database)
    ops.create_database(name)
    restored, restored_identity, errors = {}, {}, []
    try:
        restore_code, errors = ops.restore(backup, name)
        if restore_code == 0:
            restored_identity, restored = ops.snapshot(name)
    finally:
        if not keep_restore:
            ops.drop_database(name)

    if restore_code == 0 and restored_identity.get("database") != name:
        out("The restored copy was read from the wrong database.")
        restore_code = -1

    # The file must not have changed while it was being checked.
    unchanged = os.path.getsize(backup) == size and sha256_file(backup) == sha256

    data_match = (bool(source) and set(YOUTUBE_TABLES) <= set(source)
                  and bool(source.get("sequences")) and source == restored)
    ok = restore_code == 0 and data_match and unchanged

    manifest.update({
        "verified": ok,
        "status": "verified" if ok else "failed",
        "source_identity": source_identity,
        "restore_database": name,
        "restore_database_kept": keep_restore,
        "restore_exit_code": restore_code,
        "restore_errors": errors,
        "fingerprints": {"source": source, "restored": restored},
        "verified_at": iso(utc_now()),
    })
    write_manifest(path, manifest)

    for table in TABLES:
        if table in source or table in restored:  # sequences: compared, not listed
            left = (source.get(table) or {}).get("rows")
            right = (restored.get(table) or {}).get("rows")
            same = "same" if source.get(table) == restored.get(table) else "DIFFERENT"
            out(f"  {table:<14} source {left!s:>8}  restored {right!s:>8}  {same}")
    if restore_code != 0:
        out(f"  pg_restore failed (exit code {restore_code}).")
        for line in errors:
            out(f"    {line}")
    if not unchanged:
        out("  The backup file changed during verification.")
    if restore_code == 0 and not data_match:
        out("  Restored data differs from the live data: was the API still writing?")
    out(f"Manifest: {path}")
    out(f"Backup verification: {'PASSED' if ok else 'FAILED'}")
    return 0 if ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--backup", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--pg-restore", help="path to pg_restore(.exe)")
    parser.add_argument("--maintenance-db", default="postgres")
    parser.add_argument("--keep-restore", action="store_true",
                        help="keep the restore database for inspection")
    parser.add_argument("--source-url-env", default="DATABASE_URL")
    args = parser.parse_args(argv)

    pg_restore = args.pg_restore or shutil.which("pg_restore")
    if not pg_restore:
        print("pg_restore not found: pass --pg-restore <path to pg_restore.exe>.")
        return 1
    try:
        ops = PostgresOperations(url_from_env(args.source_url_env), pg_restore,
                                 args.maintenance_db)
        return verify(args.backup, args.database, ops, keep_restore=args.keep_restore)
    except MigrationSafetyError as error:
        print(f"Refused: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
