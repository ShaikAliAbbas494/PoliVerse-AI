"""
Prove that a database has exactly the schema of the YouTube baseline
migration before it is stamped. PostgreSQL only; read-only.

1. Create a DISPOSABLE reference database at the baseline, e.g.
       set ALEMBIC_DATABASE_URL=postgresql+psycopg://...@localhost:5432/poliverse_baseline_ref
       venv\\Scripts\\alembic -x disposable_database=poliverse_baseline_ref upgrade 0001_youtube_baseline

2. Snapshot both databases (system catalogs only, READ ONLY transaction):
       venv\\Scripts\\python scripts\\db\\check_baseline.py snapshot --url-env ALEMBIC_DATABASE_URL --out ref.json
       venv\\Scripts\\python scripts\\db\\check_baseline.py snapshot --url-env DATABASE_URL --out live.json

3. Compare:
       venv\\Scripts\\python scripts\\db\\check_baseline.py compare --expected ref.json --actual live.json --report baseline_report.json

   The report is accepted by alembic/env.py for `stamp` only when it
   is sealed and unmodified, the result is "match", it and both
   snapshots are less than 24 hours old, the reference was built from
   the CURRENT baseline migration file (SHA-256), it comes from the
   same server and database being stamped, and the live schema still
   has the same digest at stamp time.

Snapshots and reports are sealed (SHA-256 of their content) and the
schema digest is recomputed from the objects when comparing: edited
files are rejected. The seal detects edits, it is not a signature.

Compared: sequences, indexes, constraints (PK, UNIQUE, FK actions,
CHECK, NOT NULL), column types / defaults / order, triggers, views,
functions, types, rules, policies, extensions, comments
(app/schema_snapshot.py). URLs are read from environment variables only.
"""

import argparse
import json
import sys

from _common import read_only_connection, url_from_env

from app.migration_safety import (
    BASELINE_REPORT_KIND,
    BASELINE_REVISION,
    MigrationSafetyError,
    baseline_file_sha256,
    check_fresh,
    check_seal,
    iso,
    seal,
    server_identity,
    utc_now,
)
from app.schema_snapshot import compare, digest, take_snapshot

SNAPSHOT_KIND = "poliverse-schema-snapshot"


def snapshot(args) -> int:
    with read_only_connection(url_from_env(args.url_env)) as connection:
        result = take_snapshot(connection)
        result["identity"] = server_identity(connection)
    result["kind"] = SNAPSHOT_KIND
    result["taken_at"] = iso(utc_now())
    # The baseline file this code base has now: a reference snapshot
    # must have been built from it.
    result["baseline_sha256"] = baseline_file_sha256()
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(seal(result), handle, indent=2, sort_keys=True)
    print(
        f"Snapshot of '{result['database']}' "
        f"(revision {result['alembic_revision'] or 'none'}): {args.out}"
    )
    return 0


def check_snapshot(snapshot_: dict, what: str, now=None) -> None:
    """Refuse edited, stale or foreign snapshot files."""
    if snapshot_.get("kind") != SNAPSHOT_KIND:
        raise MigrationSafetyError(f"The {what} is not a schema snapshot.")
    check_seal(snapshot_, what)
    if digest(snapshot_.get("objects") or {}) != snapshot_.get("digest"):
        raise MigrationSafetyError(f"The {what} digest does not match its objects.")
    check_fresh(snapshot_.get("taken_at"), f"The {what}", now or utc_now())


def build_report(expected: dict, actual: dict, now=None) -> dict:
    check_snapshot(expected, "reference snapshot", now)
    check_snapshot(actual, "live snapshot", now)
    differences = compare(expected["objects"], actual["objects"])
    problems = []
    current = baseline_file_sha256()
    if expected.get("baseline_sha256") != current:
        problems.append("reference snapshot was made with a different baseline migration file")
    if expected.get("alembic_revision") != BASELINE_REVISION:
        problems.append(f"reference database is not at {BASELINE_REVISION}")
    if actual.get("alembic_revision"):
        problems.append("checked database already has an Alembic version")
    if expected.get("database") == actual.get("database"):
        problems.append("reference and checked database are the same database")
    return seal({
        "kind": BASELINE_REPORT_KIND,
        "result": "match" if not differences and not problems else "mismatch",
        "expected_database": expected.get("database"),
        "expected_revision": expected.get("alembic_revision"),
        "actual_database": actual.get("database"),
        "actual_revision": actual.get("alembic_revision"),
        "actual_digest": actual.get("digest"),
        "expected_digest": expected.get("digest"),
        "actual_identity": actual.get("identity"),
        "expected_identity": expected.get("identity"),
        "actual_taken_at": actual.get("taken_at"),
        "expected_taken_at": expected.get("taken_at"),
        "baseline_sha256": current,
        "differences": differences,
        "problems": problems,
        "info_not_compared": {
            "expected_owners": expected.get("info", {}).get("owners"),
            "actual_owners": actual.get("info", {}).get("owners"),
        },
        "created_at": iso(utc_now()),
    })


def compare_command(args) -> int:
    with open(args.expected, encoding="utf-8") as handle:
        expected = json.load(handle)
    with open(args.actual, encoding="utf-8") as handle:
        actual = json.load(handle)

    try:
        report = build_report(expected, actual)
    except MigrationSafetyError as error:
        print(f"Refused: {error}")
        return 1
    with open(args.report, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)

    for line in report["problems"] + report["differences"]:
        print(f"  {line}")
    print(f"Baseline check: {report['result'].upper()}  ({args.report})")
    return 0 if report["result"] == "match" else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("snapshot", help="read-only schema snapshot")
    s.add_argument("--url-env", required=True,
                   help="name of the environment variable holding the URL")
    s.add_argument("--out", required=True)
    s.set_defaults(run=snapshot)

    c = sub.add_parser("compare", help="compare two snapshots")
    c.add_argument("--expected", required=True)
    c.add_argument("--actual", required=True)
    c.add_argument("--report", required=True)
    c.set_defaults(run=compare_command)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
