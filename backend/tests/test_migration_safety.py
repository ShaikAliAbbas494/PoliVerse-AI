"""
Safety rules (app/migration_safety.py), evidence files, backup archive
parsing, schema comparison (app/schema_snapshot.py) and static checks
of the Alembic setup. No database server is involved.
"""

import ast
import importlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app import migration_safety as ms
from app import schema_snapshot as snap
from app.migration_safety import (
    BASELINE_REVISION,
    MigrationSafetyError,
    Target,
    check_after_connect,
    check_before_connect,
    check_archive_listing,
    classify_operation,
    describe_target,
    downgrade_allowed_to,
    iso,
    parse_archive_listing,
    sha256_file,
    utc_now,
    verify_backup_manifest,
    verify_baseline_report,
)

from .migration_helpers import BACKEND


APP_URL = "postgresql+psycopg://user:secret@localhost:5432/poliverse_ai"
PROD = Target("postgresql", "poliverse_ai", True, ("it is the application database",))
SCRATCH = Target("postgresql", "poliverse_scratch", False)
LITE = Target("sqlite", "t.db", False)


def named(name):
    def fn(rev, context):
        return []
    fn.__name__ = name
    return fn


# -----------------------------------------
# OPERATIONS
# -----------------------------------------

@pytest.mark.parametrize("name, expected", [
    ("upgrade", "upgrade"), ("downgrade", "downgrade"), ("do_stamp", "stamp"),
    ("do_ensure_version", "ensure_version"), ("display_version", "read"),
    ("retrieve_migrations", "read"), ("something_new", "unknown"),
])
def test_classify_operation(name, expected):
    assert classify_operation(named(name)) == expected


def test_missing_operation_is_unknown():
    assert classify_operation(None) == "unknown"


# -----------------------------------------
# TARGETS
# -----------------------------------------

def test_sqlite_is_never_protected():
    assert describe_target("sqlite:///x.db", app_url=APP_URL, source="ALEMBIC_DATABASE_URL").protected is False


def test_application_database_is_protected():
    target = describe_target(APP_URL, app_url=APP_URL, source="DATABASE_URL")
    assert target.protected and target.database == "poliverse_ai"


@pytest.mark.parametrize("url", [
    # same server and database as DATABASE_URL, written differently
    "postgresql+psycopg://other:pw@127.0.0.1/poliverse_ai",
    # protected name on another server
    "postgresql+psycopg://u@db.example:5432/poliverse_ai",
])
def test_same_database_through_another_variable_is_protected(url):
    assert describe_target(url, app_url=APP_URL, source="ALEMBIC_DATABASE_URL").protected


def test_extra_protected_names():
    target = describe_target(
        "postgresql+psycopg://u@localhost/poliverse_copy", app_url=APP_URL,
        source="ALEMBIC_DATABASE_URL",
        environ={"ALEMBIC_PROTECTED_DATABASES": "poliverse_copy, other"},
    )
    assert target.protected


def test_unknown_application_database_protects_everything():
    target = describe_target("postgresql+psycopg://u@localhost/scratch", app_url=None,
                             source="ALEMBIC_DATABASE_URL")
    assert target.protected


def test_other_database_is_not_protected():
    target = describe_target("postgresql+psycopg://u@localhost/poliverse_scratch",
                             app_url=APP_URL, source="ALEMBIC_DATABASE_URL", environ={})
    assert not target.protected


@pytest.mark.parametrize("url", ["postgresql+psycopg2://u@localhost/x", "mysql+pymysql://u@h/x"])
def test_wrong_driver_or_backend_rejected(url):
    with pytest.raises(MigrationSafetyError):
        describe_target(url, app_url=APP_URL, source="ALEMBIC_DATABASE_URL")


def test_label_never_contains_credentials_or_host():
    target = describe_target(APP_URL, app_url=APP_URL, source="DATABASE_URL")
    assert "secret" not in target.label and "user" not in target.label
    assert "localhost" not in target.label and "poliverse_ai" in target.label


# -----------------------------------------
# URL RULES AND CONNECTED IDENTITY (audit H1)
# -----------------------------------------

SCRATCH_URL = "postgresql+psycopg://u:p@localhost:5432/poliverse_scratch"


def identity(database, port=5432, sid="7400000000000000001"):
    return {"database": database, "address": "127.0.0.1", "port": port,
            "system_identifier": sid}


@pytest.mark.parametrize("url", [
    SCRATCH_URL + "?dbname=poliverse_ai",
    "postgresql+psycopg://u:p@otherhost:5432/poliverse_scratch?host=localhost&dbname=poliverse_ai",
    "postgresql+psycopg://u:p@otherhost/poliverse_scratch?hostaddr=127.0.0.1",
    SCRATCH_URL + "?port=5433",
    SCRATCH_URL + "?service=production",
    SCRATCH_URL + "?options=-csearch_path%3Dother",
    SCRATCH_URL + "?DBNAME=poliverse_ai",
    SCRATCH_URL + "?target_session_attrs=any",  # anything not on the allow-list
])
def test_url_parameters_that_could_redirect_are_refused(url):
    with pytest.raises(MigrationSafetyError, match="query parameters"):
        describe_target(url, app_url=APP_URL, source="ALEMBIC_DATABASE_URL", environ={})


def test_harmless_url_parameters_allowed():
    target = describe_target(SCRATCH_URL + "?sslmode=require&connect_timeout=5",
                             app_url=APP_URL, source="ALEMBIC_DATABASE_URL", environ={})
    assert not target.protected and target.database == "poliverse_scratch"


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://u:p@localhost:5432/",
    "postgresql+psycopg://u:p@localhost:5432",
    "postgresql+psycopg://u:p@localhost/poliverse scratch",
    "postgresql+psycopg://u:p@localhost/dbname=poliverse_ai",
    "postgresql+psycopg://u:p@localhost/poliverse_ai%20host=x",
])
def test_missing_or_ambiguous_database_name_refused(url):
    with pytest.raises(MigrationSafetyError, match="plain database"):
        describe_target(url, app_url=APP_URL, source="ALEMBIC_DATABASE_URL", environ={})


@pytest.mark.parametrize("variable", ms.FORBIDDEN_LIBPQ_ENV)
def test_libpq_variables_that_redirect_are_refused(variable):
    with pytest.raises(MigrationSafetyError, match="libpq"):
        describe_target(SCRATCH_URL, app_url=APP_URL, source="ALEMBIC_DATABASE_URL",
                        environ={variable: "x"})


def test_unusable_application_url_protects_everything():
    for app_url in (APP_URL + "?dbname=other", "postgresql+psycopg://u@localhost/"):
        target = describe_target(SCRATCH_URL, app_url=app_url,
                                 source="ALEMBIC_DATABASE_URL", environ={})
        assert target.protected


def test_connected_identity_must_match_the_url():
    target = describe_target(SCRATCH_URL, app_url=APP_URL, source="ALEMBIC_DATABASE_URL", environ={})
    ms.check_connected_identity(target, identity("poliverse_scratch"), APP_URL, environ={})
    # e.g. a connection pooler mapping the name to the real database
    with pytest.raises(MigrationSafetyError, match="Connected to database 'poliverse_ai'"):
        ms.check_connected_identity(target, identity("poliverse_ai"), APP_URL, environ={})


def test_port_forwarding_is_not_a_mismatch():
    target = describe_target("postgresql+psycopg://u@localhost:15432/poliverse_scratch",
                             app_url=APP_URL, source="ALEMBIC_DATABASE_URL", environ={})
    ms.check_connected_identity(target, identity("poliverse_scratch", port=5432), APP_URL, environ={})


@pytest.mark.parametrize("environ, database", [
    ({}, "poliverse_ai"),                                            # default list
    ({"ALEMBIC_PROTECTED_DATABASES": "keep_me"}, "keep_me"),         # extra list
])
def test_protection_reapplied_to_the_connected_database(environ, database):
    # A target that was (wrongly) classified as disposable is stopped
    # once the server names a protected database.
    target = Target("postgresql", database, False)
    with pytest.raises(MigrationSafetyError, match="is protected"):
        ms.check_connected_identity(target, identity(database), APP_URL, environ=environ)


def test_identity_check_ignores_sqlite():
    ms.check_connected_identity(LITE, {"database": "other"}, APP_URL, environ={})


def test_sqlite_server_identity(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'i.db'}")
    with engine.connect() as connection:
        assert ms.server_identity(connection)["database"].endswith("i.db")
    engine.dispose()


def test_evidence_must_come_from_this_server():
    ms.check_evidence_identity(identity("poliverse_ai"), identity("poliverse_ai"), "x")
    ms.check_evidence_identity(identity("poliverse_ai", sid=None), identity("poliverse_ai"), "x")
    with pytest.raises(MigrationSafetyError, match="another database"):
        ms.check_evidence_identity(identity("poliverse_ai"), identity("other"), "x")
    with pytest.raises(MigrationSafetyError, match="another server"):
        ms.check_evidence_identity(identity("poliverse_ai"), identity("poliverse_ai", sid="1"), "x")
    with pytest.raises(MigrationSafetyError, match="another server"):
        ms.check_evidence_identity(identity("poliverse_ai"), identity("poliverse_ai", port=5433), "x")
    with pytest.raises(MigrationSafetyError):
        ms.check_evidence_identity(identity("poliverse_ai"), None, "x")


# -----------------------------------------
# EVIDENCE FILES
# -----------------------------------------

RESTORE_DB = "poliverse_restore_check_20261211100000_abcdef"
FINGERPRINTS = {
    table: {"rows": rows, "max_id": str(rows) if rows else None, "content": "c" * 32}
    for table, rows in zip(ms.YOUTUBE_TABLES, (22, 4242, 8894, 0))
}
FINGERPRINTS["sequences"] = {
    name: {"last_value": str(value), "is_called": value > 1}
    for name, value in sorted(zip(ms.YOUTUBE_SEQUENCES, (22, 4242, 8894, 1)))
}


@pytest.fixture
def backup(tmp_path):
    path = tmp_path / "poliverse_ai.dump"
    path.write_bytes(b"PGDMP fake archive bytes")
    return path


def _write(tmp_path, name, document):
    path = tmp_path / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)


def write_manifest(tmp_path, backup, **overrides):
    now = utc_now()
    manifest = {
        "kind": ms.BACKUP_MANIFEST_KIND,
        "database": "poliverse_ai",
        "verified": True,
        "backup_file": str(backup),
        "size_bytes": backup.stat().st_size,
        "sha256": sha256_file(backup),
        "archive_format": "CUSTOM",
        "archive_problems": [],
        "archive_tables_with_data": list(ms.YOUTUBE_TABLES),
        "archive_created_at": iso(now - timedelta(hours=1)),
        "restore_exit_code": 0,
        "restore_database": RESTORE_DB,
        "fingerprints": {"source": FINGERPRINTS, "restored": json.loads(json.dumps(FINGERPRINTS))},
        "verified_at": iso(now - timedelta(minutes=30)),
        "source_identity": identity("poliverse_ai"),
    }
    manifest.update(overrides)
    return _write(tmp_path, "manifest.json", ms.seal(manifest))


def write_report(tmp_path, **overrides):
    now = iso(utc_now())
    report = {
        "kind": ms.BASELINE_REPORT_KIND,
        "result": "match",
        "expected_database": "poliverse_baseline_ref",
        "expected_revision": BASELINE_REVISION,
        "actual_database": "poliverse_ai",
        "actual_revision": None,
        "actual_digest": "d" * 64,
        "actual_identity": identity("poliverse_ai"),
        "baseline_sha256": ms.baseline_file_sha256(),
        "created_at": now,
        "actual_taken_at": now,
        "expected_taken_at": now,
    }
    report.update(overrides)
    return _write(tmp_path, "report.json", ms.seal(report))


def tamper(path, **changes):
    with open(path, encoding="utf-8") as handle:
        document = json.load(handle)
    document.update(changes)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(document, handle)
    return path


def _old(hours):
    return iso(utc_now() - timedelta(hours=hours))


def test_valid_manifest_accepted(tmp_path, backup):
    assert verify_backup_manifest(write_manifest(tmp_path, backup), "poliverse_ai")


@pytest.mark.parametrize("overrides, message", [
    ({"kind": "other"}, "Not a PoliVerse backup"),
    ({"database": "other"}, "different database"),
    ({"verified": False}, "did not pass"),
    ({"archive_format": "PLAIN"}, "custom-format"),
    ({"archive_problems": ["data of table comments missing"]}, "has problems"),
    ({"archive_tables_with_data": ["videos"]}, "no data for"),
    # stale archive, even if verified just now (audit M2)
    ({"archive_created_at": _old(24 * 14)}, "backup archive is older than"),
    ({"archive_created_at": iso(utc_now() + timedelta(hours=2))}, "in the future"),
    ({"archive_created_at": None}, "invalid timestamp"),
    ({"archive_created_at": "2026-12-11T10:00:00"}, "invalid timestamp"),  # no zone
    ({"backup_file": "Z:/nowhere/x.dump"}, "missing"),
    ({"size_bytes": 1}, "size changed"),
    ({"sha256": "0" * 64}, "checksum changed"),
    # restore (audit M3)
    ({"restore_exit_code": 1}, "pg_restore did not succeed"),
    ({"restore_exit_code": None}, "pg_restore did not succeed"),
    ({"restore_database": "poliverse_ai"}, "Restore database must be named"),
    ({"restore_database": None}, "Restore database must be named"),
    ({"fingerprints": {"source": FINGERPRINTS,
                       "restored": {**FINGERPRINTS, "comments": {"rows": 4242, "max_id": "4242", "content": "e" * 32}}}},
     "does not match"),
    ({"fingerprints": {"source": {"videos": FINGERPRINTS["videos"]},
                       "restored": {"videos": FINGERPRINTS["videos"]}}}, "does not match"),
    ({"fingerprints": None}, "does not match"),
    ({"fingerprints": {"source": {k: v for k, v in FINGERPRINTS.items() if k != "sequences"},
                       "restored": {k: v for k, v in FINGERPRINTS.items() if k != "sequences"}}},
     "sequence states missing"),
    ({"verified_at": _old(25)}, "verification is older than"),
    ({"archive_created_at": iso(utc_now() - timedelta(minutes=5)),
      "verified_at": _old(1)}, "newer than its verification"),
    ({"source_identity": {}}, "no source identity"),
])
def test_bad_manifest_refused(tmp_path, backup, overrides, message):
    with pytest.raises(MigrationSafetyError, match=message):
        verify_backup_manifest(write_manifest(tmp_path, backup, **overrides), "poliverse_ai")


@pytest.mark.parametrize("changes", [
    {"size_bytes": 1},
    {"archive_created_at": iso(utc_now())},
    {"restore_exit_code": 0, "verified": True, "note": "edited"},
    {"integrity": "0" * 64},
])
def test_hand_edited_manifest_refused(tmp_path, backup, changes):
    path = tamper(write_manifest(tmp_path, backup), **changes)
    with pytest.raises(MigrationSafetyError, match="modified after it was written"):
        verify_backup_manifest(path, "poliverse_ai")


def test_unsealed_manifest_refused(tmp_path, backup):
    with open(write_manifest(tmp_path, backup), encoding="utf-8") as handle:
        document = json.load(handle)
    del document["integrity"]
    with pytest.raises(MigrationSafetyError, match="modified"):
        verify_backup_manifest(_write(tmp_path, "m.json", document), "poliverse_ai")


def test_restore_database_on_protected_list_refused(tmp_path, backup):
    path = write_manifest(tmp_path, backup)
    with pytest.raises(MigrationSafetyError, match="protected"):
        verify_backup_manifest(path, "poliverse_ai",
                               environ={"ALEMBIC_PROTECTED_DATABASES": RESTORE_DB})


def test_modified_backup_file_refused(tmp_path, backup):
    manifest = write_manifest(tmp_path, backup)
    backup.write_bytes(b"PGDMP fake archive bytez")  # same size, other content
    with pytest.raises(MigrationSafetyError, match="checksum"):
        verify_backup_manifest(manifest, "poliverse_ai")


def test_missing_or_unreadable_manifest_refused(tmp_path):
    with pytest.raises(MigrationSafetyError, match="Missing backup manifest"):
        verify_backup_manifest(None, "poliverse_ai")
    with pytest.raises(MigrationSafetyError, match="Cannot read"):
        verify_backup_manifest(str(tmp_path / "none.json"), "poliverse_ai")
    with pytest.raises(MigrationSafetyError, match="not a JSON object"):
        verify_backup_manifest(_write(tmp_path, "list.json", [1]), "poliverse_ai")


@pytest.mark.parametrize("name, ok", [
    (RESTORE_DB, True),
    ("poliverse_ai", False),
    ("restore_poliverse_ai", False),
    ('poliverse_restore_check_x"; DROP DATABASE poliverse_ai; --', False),
    ("poliverse_restore_check_" + "x" * 60, False),  # over 63 characters
    (None, False),
])
def test_restore_database_names(name, ok):
    if ok:
        ms.check_restore_database_name(name, "poliverse_ai", environ={})
    else:
        with pytest.raises(MigrationSafetyError):
            ms.check_restore_database_name(name, "poliverse_ai", environ={})


def test_new_restore_database_names_are_unique_and_valid():
    names = {ms.new_restore_database_name() for _ in range(20)}
    assert len(names) == 20
    for name in names:
        ms.check_restore_database_name(name, "poliverse_ai", environ={})


def test_valid_report_accepted(tmp_path):
    assert verify_baseline_report(write_report(tmp_path), "poliverse_ai")


@pytest.mark.parametrize("overrides, message", [
    ({"kind": "other"}, "Not a PoliVerse baseline"),
    ({"result": "mismatch"}, "did not pass"),
    ({"actual_database": "x"}, "different database"),
    ({"expected_database": "poliverse_ai"}, "separate database"),
    ({"expected_revision": "0002_news_tables"}, "was not at"),
    ({"actual_revision": "0001_youtube_baseline"}, "already has a version"),
    ({"actual_digest": ""}, "no schema digest"),
    ({"baseline_sha256": "0" * 64}, "baseline migration file changed"),
    ({"baseline_sha256": None}, "baseline migration file changed"),
    ({"actual_identity": None}, "no identity"),
    ({"created_at": _old(48)}, "report is older than"),
    ({"actual_taken_at": _old(48)}, "live schema snapshot is older than"),
    ({"expected_taken_at": None}, "invalid timestamp"),
])
def test_bad_report_refused(tmp_path, overrides, message):
    with pytest.raises(MigrationSafetyError, match=message):
        verify_baseline_report(write_report(tmp_path, **overrides), "poliverse_ai")


def test_hand_edited_report_refused(tmp_path):
    path = tamper(write_report(tmp_path), actual_digest="e" * 64)
    with pytest.raises(MigrationSafetyError, match="modified after it was written"):
        verify_baseline_report(path, "poliverse_ai")


def test_report_rejected_after_the_baseline_file_changes(tmp_path, monkeypatch):
    path = write_report(tmp_path)
    monkeypatch.setattr(ms, "baseline_file_sha256", lambda path=None: "f" * 64)
    with pytest.raises(MigrationSafetyError, match="baseline migration file changed"):
        verify_baseline_report(path, "poliverse_ai")


def test_baseline_hash_ignores_line_endings_only(tmp_path):
    lf, crlf, other = tmp_path / "lf.py", tmp_path / "crlf.py", tmp_path / "o.py"
    lf.write_bytes(b"a = 1\nb = 2\n")
    crlf.write_bytes(b"a = 1\r\nb = 2\r\n")
    other.write_bytes(b"a = 1\nb = 3\n")
    assert ms.baseline_file_sha256(lf) == ms.baseline_file_sha256(crlf)
    assert ms.baseline_file_sha256(lf) != ms.baseline_file_sha256(other)
    assert ms.BASELINE_FILE.is_file()


# -----------------------------------------
# DECISIONS
# -----------------------------------------

def test_reads_always_allowed():
    assert check_before_connect("read", PROD, {}, None) == {}


def test_sqlite_writes_allowed():
    assert check_before_connect("upgrade", LITE, {}, ("head",)) == {}


def test_disposable_postgres_must_be_named():
    with pytest.raises(MigrationSafetyError, match="disposable_database"):
        check_before_connect("upgrade", SCRATCH, {}, ("head",))
    with pytest.raises(MigrationSafetyError):
        check_before_connect("upgrade", SCRATCH, {"disposable_database": "other"}, ("head",))
    assert check_before_connect("upgrade", SCRATCH, {"disposable_database": "poliverse_scratch"}, ("head",)) == {}


@pytest.mark.parametrize("operation", ["unknown", "ensure_version"])
def test_unknown_operations_on_disposable_need_confirmation(operation):
    # audit L1: unknown operations count as writes everywhere
    with pytest.raises(MigrationSafetyError, match="disposable_database"):
        check_before_connect(operation, SCRATCH, {}, None)


@pytest.mark.parametrize("operation", ["upgrade", "downgrade", "stamp"])
def test_protected_write_needs_named_approval(operation):
    for x in ({}, {"approve_production": "yes"}, {"approve_production": "poliverse"}):
        with pytest.raises(MigrationSafetyError, match="Explicit approval"):
            check_before_connect(operation, PROD, x, (BASELINE_REVISION,))


@pytest.mark.parametrize("operation", ["unknown", "ensure_version"])
def test_protected_unknown_operations_refused(operation):
    with pytest.raises(MigrationSafetyError, match="Refusing this operation"):
        check_before_connect(operation, PROD, {"approve_production": "poliverse_ai"}, None)


def test_protected_upgrade_needs_verified_backup(tmp_path, backup):
    x = {"approve_production": "poliverse_ai", "approve_revision": "0002_news_tables"}
    with pytest.raises(MigrationSafetyError, match="backup manifest"):
        check_before_connect("upgrade", PROD, x, ("0002_news_tables",))
    x["backup_manifest"] = write_manifest(tmp_path, backup)
    assert "manifest" in check_before_connect("upgrade", PROD, x, ("0002_news_tables",))


def test_protected_stamp_rules(tmp_path, backup):
    x = {"approve_production": "poliverse_ai", "backup_manifest": write_manifest(tmp_path, backup)}
    with pytest.raises(MigrationSafetyError, match="baseline report"):
        check_before_connect("stamp", PROD, x, (BASELINE_REVISION,))
    x["baseline_report"] = write_report(tmp_path)
    with pytest.raises(MigrationSafetyError, match="only be stamped with"):
        check_before_connect("stamp", PROD, x, ("head",))
    evidence = check_before_connect("stamp", PROD, x, (BASELINE_REVISION,))
    assert evidence["report"]["actual_digest"] == "d" * 64


def test_protected_news_downgrade_needs_separate_approval(tmp_path, backup):
    x = {"approve_production": "poliverse_ai", "backup_manifest": write_manifest(tmp_path, backup)}
    with pytest.raises(MigrationSafetyError, match="approve_news_downgrade"):
        check_before_connect("downgrade", PROD, x, BASELINE_REVISION)
    x["approve_news_downgrade"] = "poliverse_ai"
    with pytest.raises(MigrationSafetyError, match="only be downgraded to"):
        check_before_connect("downgrade", PROD, x, "base")
    check_before_connect("downgrade", PROD, x, BASELINE_REVISION)


HERE = identity("poliverse_ai")
EVIDENCE = {
    "manifest": {"source_identity": HERE},
    "report": {"actual_digest": "abc", "actual_identity": HERE},
}


def test_after_connect_stamp_checks():
    with pytest.raises(MigrationSafetyError, match="already has an Alembic version"):
        check_after_connect("stamp", PROD, EVIDENCE, ("0001_youtube_baseline",), "abc", HERE)
    with pytest.raises(MigrationSafetyError, match="schema changed"):
        check_after_connect("stamp", PROD, EVIDENCE, (), "different", HERE)
    check_after_connect("stamp", PROD, EVIDENCE, (), "abc", HERE)


@pytest.mark.parametrize("operation", ["stamp", "upgrade", "downgrade"])
def test_after_connect_evidence_from_another_server_refused(operation):
    elsewhere = identity("poliverse_ai", sid="999")
    heads = () if operation == "stamp" else (BASELINE_REVISION,)
    with pytest.raises(MigrationSafetyError, match="another server"):
        check_after_connect(operation, PROD, EVIDENCE, heads, "abc", elsewhere)


def test_after_connect_unversioned_protected_upgrade_refused():
    with pytest.raises(MigrationSafetyError, match="no Alembic version"):
        check_after_connect("upgrade", PROD, EVIDENCE, (), None, HERE)
    check_after_connect("upgrade", PROD, EVIDENCE, (BASELINE_REVISION,), None, HERE)
    check_after_connect("upgrade", SCRATCH, {}, ())  # not protected


@pytest.mark.parametrize("destination", ["base", "base+1", "0", ("base",)])
def test_never_below_baseline(destination):
    with pytest.raises(MigrationSafetyError):
        downgrade_allowed_to(destination)


def test_downgrade_to_baseline_allowed():
    downgrade_allowed_to(BASELINE_REVISION)
    downgrade_allowed_to("-1")


# -----------------------------------------
# BACKUP ARCHIVE LISTING
# -----------------------------------------

IST = timezone(timedelta(hours=5, minutes=30))
LISTING_TIME = datetime(2026, 12, 11, 4, 30, tzinfo=timezone.utc)  # 10:00 IST

LISTING = """;
; Archive created at 2026-12-11 10:00:00 India Standard Time
;     dbname: poliverse_ai
;     TOC Entries: 40
;     Compression: gzip
;     Dump Version: 1.16-0
;     Format: CUSTOM
;     Dumped from database version: 18.4
;     Dumped by pg_dump version: 18.4
;
; Selected TOC Entries:
;
215; 1259 16390 TABLE public comments postgres
214; 1259 16389 SEQUENCE public comments_id_seq postgres
4880; 0 0 SEQUENCE OWNED BY public comments_id_seq postgres
217; 1259 16405 TABLE public sentiments postgres
213; 1259 16380 TABLE public videos postgres
219; 1259 16420 TABLE public youtube_jobs postgres
4875; 0 16390 TABLE DATA public comments postgres
4877; 0 16405 TABLE DATA public sentiments postgres
4873; 0 16380 TABLE DATA public videos postgres
4879; 0 16420 TABLE DATA public youtube_jobs postgres
4890; 0 0 SEQUENCE SET public comments_id_seq postgres
4891; 0 0 SEQUENCE SET public sentiments_id_seq postgres
4892; 0 0 SEQUENCE SET public videos_id_seq postgres
4893; 0 0 SEQUENCE SET public youtube_jobs_id_seq postgres
"""


def listing_at(moment):
    """LISTING with the archive time written in UTC."""
    return LISTING.replace("2026-12-11 10:00:00 India Standard Time",
                           f"{moment.astimezone(timezone.utc):%Y-%m-%d %H:%M:%S} UTC")


def test_archive_listing_parsed():
    info = parse_archive_listing(LISTING, local_zone=IST)
    assert info["dbname"] == "poliverse_ai" and info["format"] == "CUSTOM"
    assert info["dumped_by"] == "18.4"
    assert info["table_data"] == set(ms.YOUTUBE_TABLES)
    assert info["created_at"] == iso(LISTING_TIME) and info["created_zone_assumed"] is True
    now = LISTING_TIME + timedelta(hours=2)
    assert check_archive_listing(info, "poliverse_ai", now) == []


@pytest.mark.parametrize("stamp, zone, assumed", [
    ("2026-12-11 04:30:00", "UTC", False),
    ("2026-12-11 04:30:00", "GMT", False),
    ("2026-12-11 10:00:00", "+05:30", False),
    ("2026-12-11 10:00:00", "+0530", False),
    ("2026-12-10 23:30:00", "-05", False),
    ("2026-12-11 10:00:00", "IST", True),
    ("2026-12-11 10:00:00", "", True),
])
def test_archive_time_zones(stamp, zone, assumed):
    moment, was_assumed = ms.parse_archive_time(stamp, zone, local_zone=IST)
    assert moment == LISTING_TIME and was_assumed is assumed


@pytest.mark.parametrize("age, problem", [
    (timedelta(days=14), "older than"),
    (timedelta(hours=-3), "in the future"),
])
def test_stale_or_future_archive_detected(age, problem):
    info = parse_archive_listing(LISTING, local_zone=IST)
    problems = check_archive_listing(info, "poliverse_ai", LISTING_TIME + age)
    assert any(problem in p for p in problems), problems


def test_archive_without_creation_time_detected():
    info = parse_archive_listing(LISTING.replace("; Archive created at", "; Archive made at"),
                                 local_zone=IST)
    problems = check_archive_listing(info, "poliverse_ai", LISTING_TIME)
    assert any("missing or invalid timestamp" in p for p in problems)


def test_archive_problems_detected():
    now = LISTING_TIME + timedelta(hours=1)
    broken = LISTING.replace("4875; 0 16390 TABLE DATA public comments postgres\n", "")
    broken = broken.replace("4893; 0 0 SEQUENCE SET public youtube_jobs_id_seq postgres\n", "")
    problems = check_archive_listing(parse_archive_listing(broken, local_zone=IST), "poliverse_ai", now)
    assert "data of table comments missing" in problems
    assert "sequence value youtube_jobs_id_seq missing" in problems
    assert check_archive_listing(parse_archive_listing(LISTING, local_zone=IST), "other_db", now)
    plain = LISTING.replace("Format: CUSTOM", "Format: PLAIN")
    assert check_archive_listing(parse_archive_listing(plain, local_zone=IST), "poliverse_ai", now)


# -----------------------------------------
# DATA FINGERPRINTS
# -----------------------------------------

def test_fingerprints_detect_changed_rows_not_only_counts(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'c.db'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE videos (id INTEGER PRIMARY KEY, title TEXT)"))
        connection.execute(text("INSERT INTO videos VALUES (1, 'a'), (2, 'b')"))
    with engine.connect() as connection:
        before = ms.table_fingerprints(connection, ms.YOUTUBE_TABLES)
    assert list(before) == ["videos"]  # existing tables only
    assert before["videos"]["rows"] == 2 and before["videos"]["max_id"] == "2"

    with engine.begin() as connection:
        connection.execute(text("UPDATE videos SET title = 'changed' WHERE id = 2"))
    with engine.connect() as connection:
        after = ms.table_fingerprints(connection, ms.YOUTUBE_TABLES)
    assert after["videos"]["rows"] == 2 and after["videos"] != before["videos"]
    engine.dispose()


def test_postgres_fingerprint_query_is_ordered_and_settings_fixed():
    source = Path(ms.__file__).read_text(encoding="utf-8")
    assert "ORDER BY t.id" in source
    assert "SET LOCAL TimeZone = 'UTC'" in source and "extra_float_digits" in source


# -----------------------------------------
# verify_backup.py (a fake PostgreSQL: nothing connects)
# -----------------------------------------

def _script(name):
    scripts = str(BACKEND / "scripts" / "db")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    return importlib.import_module(name)


class FakeOperations:
    """Stands in for PostgresOperations; records every call."""

    def __init__(self, listing=None, list_code=0, restore_code=0, source=None,
                 restored=None, source_database="poliverse_ai", restored_database=None,
                 on_restore=None):
        self.listing = listing if listing is not None else listing_at(utc_now() - timedelta(hours=1))
        self.list_code, self.restore_code = list_code, restore_code
        self.source = FINGERPRINTS if source is None else source
        self.restored = self.source if restored is None else restored
        self.source_database, self.restored_database = source_database, restored_database
        self.on_restore = on_restore
        self.calls = []

    def list_archive(self, backup):
        self.calls.append(("list",))
        return self.list_code, self.listing

    def snapshot(self, database=None):
        self.calls.append(("snapshot", database))
        if database is None:
            return identity(self.source_database), self.source
        return identity(self.restored_database or database), self.restored

    def create_database(self, name):
        self.calls.append(("create", name))

    def restore(self, backup, name):
        self.calls.append(("restore", name))
        if self.on_restore:
            self.on_restore()
        errors = [] if self.restore_code == 0 else ["pg_restore: error: could not read from input file"]
        return self.restore_code, errors

    def drop_database(self, name):
        self.calls.append(("drop", name))

    def kinds(self):
        return [call[0] for call in self.calls]


def run_verify(backup, ops, **kwargs):
    lines = []
    code = _script("verify_backup").verify(str(backup), "poliverse_ai", ops,
                                           out=lines.append, **kwargs)
    return code, str(backup) + ".manifest.json", lines


def test_verify_backup_success_produces_an_accepted_manifest(backup):
    ops = FakeOperations()
    code, path, lines = run_verify(backup, ops)
    assert code == 0 and "Backup verification: PASSED" in lines
    assert ops.kinds() == ["list", "snapshot", "create", "restore", "snapshot", "drop"]
    created = ops.calls[2][1]
    assert created.startswith(ms.RESTORE_DATABASE_PREFIX)
    # restore into, read from and drop exactly the database it created
    assert ops.calls[3][1] == ops.calls[4][1] == ops.calls[5][1] == created
    manifest = verify_backup_manifest(path, "poliverse_ai")
    assert manifest["restore_database"] == created and manifest["restore_exit_code"] == 0


def test_verify_backup_truncated_archive_fails_the_restore(backup):
    ops = FakeOperations(restore_code=1)
    code, path, lines = run_verify(backup, ops)
    assert code == 1 and any("pg_restore failed" in line for line in lines)
    assert ops.kinds()[-1] == "drop"  # its own restore database is removed
    with pytest.raises(MigrationSafetyError):
        verify_backup_manifest(path, "poliverse_ai")


@pytest.mark.parametrize("ops_kwargs", [
    {"listing": listing_at(utc_now() - timedelta(days=3))},                   # stale
    {"listing": listing_at(utc_now()).replace("Format: CUSTOM", "Format: TAR")},
    {"listing": listing_at(utc_now()).replace("4873; 0 16380 TABLE DATA public videos postgres\n", "")},
    {"list_code": 1},                                                         # unreadable
    {"source_database": "other"},                                             # wrong source
])
def test_verify_backup_refuses_before_creating_anything(backup, ops_kwargs):
    ops = FakeOperations(**ops_kwargs)
    code, _, _ = run_verify(backup, ops)
    assert code == 1 and "create" not in ops.kinds()


def test_failed_run_replaces_an_earlier_good_manifest(backup):
    ok, path, _ = run_verify(backup, FakeOperations())
    assert ok == 0
    stale = FakeOperations(listing=listing_at(utc_now() - timedelta(days=3)))
    code, path, _ = run_verify(backup, stale)
    assert code == 1
    with pytest.raises(MigrationSafetyError):
        verify_backup_manifest(path, "poliverse_ai")


@pytest.mark.parametrize("ops_kwargs, message", [
    ({"restored": {**FINGERPRINTS, "videos": {"rows": 22, "max_id": "22", "content": "x"}}}, "differs"),
    ({"source": {"videos": FINGERPRINTS["videos"]}}, "differs"),       # YouTube tables missing
    ({"restored_database": "poliverse_ai"}, "wrong database"),
])
def test_verify_backup_data_problems_fail(backup, ops_kwargs, message):
    code, path, lines = run_verify(backup, FakeOperations(**ops_kwargs))
    assert code == 1 and any(message in line for line in lines), lines
    with pytest.raises(MigrationSafetyError):
        verify_backup_manifest(path, "poliverse_ai")


def test_verify_backup_file_changed_during_verification(backup):
    ops = FakeOperations(on_restore=lambda: backup.write_bytes(b"PGDMP changed!"))
    code, _, lines = run_verify(backup, ops)
    assert code == 1 and any("changed during verification" in line for line in lines)


def test_verify_backup_empty_file(tmp_path):
    empty = tmp_path / "empty.dump"
    empty.write_bytes(b"")
    ops = FakeOperations()
    code, _, _ = run_verify(empty, ops)
    assert code == 1 and ops.calls == []


def test_verify_backup_keep_restore(backup):
    ops = FakeOperations()
    code, _, _ = run_verify(backup, ops, keep_restore=True)
    assert code == 0 and "drop" not in ops.kinds()


def test_verify_backup_drops_its_database_even_if_restore_crashes(backup):
    def crash():
        raise OSError("pg_restore vanished")
    ops = FakeOperations(on_restore=crash)
    with pytest.raises(OSError):
        run_verify(backup, ops)
    assert ops.kinds()[-1] == "drop"


def test_postgres_operations_never_target_protected_databases():
    module = _script("verify_backup")
    with pytest.raises(MigrationSafetyError):
        module.PostgresOperations(APP_URL, "pg_restore", maintenance_db="poliverse_ai")
    with pytest.raises(MigrationSafetyError, match="query parameters"):
        module.PostgresOperations(APP_URL + "?dbname=x", "pg_restore")
    ops = module.PostgresOperations(APP_URL, "pg_restore")  # makes no connection
    assert ops.admin_url.database == "postgres"
    for name in ("poliverse_ai", "postgres", "template1", 'poliverse_restore_check_a"b'):
        with pytest.raises(MigrationSafetyError):
            ops._quoted(name)
    assert ops._quoted(RESTORE_DB) == f'"{RESTORE_DB}"'


def test_restore_command_is_safe(monkeypatch):
    module = _script("verify_backup")
    seen = {}

    class Done:
        returncode, stderr = 0, ""

    def fake_run(command, **kwargs):
        seen["command"], seen["env"] = command, kwargs["env"]
        return Done()

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setenv("PGOPTIONS", "-csearch_path=evil")
    ops = module.PostgresOperations.__new__(module.PostgresOperations)
    ops.source_url = make_url(APP_URL)
    ops.pg_restore = "pg_restore"
    assert ops.restore("x.dump", RESTORE_DB) == (0, [])
    command = seen["command"]
    for flag in ("--exit-on-error", "--single-transaction", "--no-password"):
        assert flag in command
    assert command[command.index("--dbname") + 1] == RESTORE_DB
    assert "secret" not in " ".join(command)          # password only via the environment
    assert seen["env"]["PGPASSWORD"] == "secret"
    assert "PGOPTIONS" not in seen["env"]
    with pytest.raises(MigrationSafetyError):
        ops.restore("x.dump", "poliverse_ai")


def test_script_urls_must_pass_the_url_rules():
    common = _script("_common")
    with pytest.raises(MigrationSafetyError):
        common.checked_url(SCRATCH_URL + "?dbname=poliverse_ai")
    assert common.checked_url("sqlite:///x.db").database == "x.db"


# -----------------------------------------
# SCHEMA SNAPSHOT COMPARISON
# -----------------------------------------

def objects():
    return {
        "sequences": [{"schema": "public", "name": "videos_id_seq", "start": "1",
                       "owned_by_table": "videos", "owned_by_column": "id"}],
        "columns": [{"schema": "public", "table": "videos", "name": "title",
                     "position": 3, "type": "text", "not_null": False, "default": None}],
        "constraints": [{"schema": "public", "table": "comments", "name": "comments_video_id_fkey",
                         "type": "f", "definition": "FOREIGN KEY (video_id) REFERENCES videos(id)"}],
        "indexes": [{"schema": "public", "table": "videos", "name": "videos_pkey",
                     "definition": "CREATE UNIQUE INDEX videos_pkey ON public.videos USING btree (id)"}],
        "triggers": [],
    }


def test_identical_snapshots_have_no_differences():
    assert snap.compare(objects(), objects()) == []
    assert snap.digest(objects()) == snap.digest(json.loads(json.dumps(objects())))


@pytest.mark.parametrize("mutate, expected", [
    (lambda o: o["columns"][0].update(not_null=True), "column public.videos.title: not_null"),
    (lambda o: o["columns"][0].update(default="'x'::text"), "column public.videos.title: default"),
    (lambda o: o["sequences"][0].update(start="100"), "sequence public.videos_id_seq: start"),
    (lambda o: o["sequences"][0].update(owned_by_table=None), "owned_by_table"),
    (lambda o: o["constraints"][0].update(definition="FOREIGN KEY (video_id) REFERENCES videos(id) ON DELETE CASCADE"),
     "constraint public.comments.comments_video_id_fkey: definition"),
    (lambda o: o["indexes"].append({"schema": "public", "table": "videos", "name": "ix_extra", "definition": "x"}),
     "unexpected in actual: index public.videos.ix_extra"),
    (lambda o: o["triggers"].append({"schema": "public", "table": "videos", "name": "trg", "definition": "x"}),
     "unexpected in actual: trigger public.videos.trg"),
    (lambda o: o["constraints"].clear(), "missing in actual: constraint"),
])
def test_differences_detected(mutate, expected):
    actual = objects()
    mutate(actual)
    differences = snap.compare(objects(), actual)
    assert any(expected in line for line in differences), differences
    assert snap.digest(actual) != snap.digest(objects())


def test_snapshot_covers_every_object_kind():
    for kind in ("sequences", "indexes", "constraints", "columns", "triggers", "views",
                 "functions", "types", "rules", "policies", "extensions", "relations",
                 "schemas", "comments", "domain_constraints", "inheritance",
                 "statistics", "event_triggers"):
        assert kind in snap.QUERIES and kind in snap.KEYS
    assert "pg_get_expr(d.adbin" in snap.QUERIES["columns"]            # defaults
    assert "pg_get_constraintdef" in snap.QUERIES["constraints"]       # FK actions, CHECK
    assert "pg_depend" in snap.QUERIES["sequences"]                    # owned-by
    for field in ("reloptions", "relreplident", "amname", "spcname", "relispartition"):
        assert field in snap.QUERIES["relations"]


def test_alembic_version_excluded():
    assert snap._excluded("columns", {"table": "alembic_version"})
    assert snap._excluded("relations", {"name": "alembic_version"})
    assert not snap._excluded("columns", {"table": "videos"})


def test_snapshot_refuses_non_postgres(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 's.db'}")
    with engine.connect() as connection, pytest.raises(ValueError):
        snap.take_snapshot(connection)
    engine.dispose()


def _check_baseline_module():
    return _script("check_baseline")


def make_snapshot(database, revision, objs=None, **overrides):
    check = _check_baseline_module()
    snapshot = {
        "kind": check.SNAPSHOT_KIND, "database": database, "alembic_revision": revision,
        "objects": objs if objs is not None else objects(), "identity": identity(database),
        "taken_at": iso(utc_now()), "baseline_sha256": ms.baseline_file_sha256(),
    }
    snapshot["digest"] = snap.digest(snapshot["objects"])
    snapshot.update(overrides)
    return ms.seal(snapshot)


def test_baseline_report_built_from_snapshots(tmp_path):
    check = _check_baseline_module()
    expected = make_snapshot("poliverse_baseline_ref", BASELINE_REVISION)
    actual = make_snapshot("poliverse_ai", None)
    report = check.build_report(expected, actual)
    assert report["result"] == "match" and report["actual_digest"] == actual["digest"]
    assert report["baseline_sha256"] == ms.baseline_file_sha256()
    assert report["actual_identity"] == identity("poliverse_ai")
    # the report as written is accepted at stamp time
    assert verify_baseline_report(_write(tmp_path, "r.json", report), "poliverse_ai")

    changed = json.loads(json.dumps(objects()))
    changed["indexes"].append({"schema": "public", "table": "v", "name": "x"})
    assert check.build_report(expected, make_snapshot("poliverse_ai", None, changed))["result"] == "mismatch"

    for bad_expected, bad_actual in (
        (make_snapshot("poliverse_baseline_ref", None), actual),          # reference not at baseline
        (expected, make_snapshot("poliverse_ai", BASELINE_REVISION)),     # already versioned
        (expected, make_snapshot("poliverse_baseline_ref", None)),        # same database
        (make_snapshot("poliverse_baseline_ref", BASELINE_REVISION, baseline_sha256="0" * 64), actual),
    ):
        assert check.build_report(bad_expected, bad_actual)["result"] == "mismatch"


def test_edited_or_stale_snapshots_refused():
    check = _check_baseline_module()
    expected = make_snapshot("poliverse_baseline_ref", BASELINE_REVISION)
    actual = make_snapshot("poliverse_ai", None)

    edited = json.loads(json.dumps(actual))
    edited["objects"]["indexes"] = []                       # edited, seal not updated
    with pytest.raises(MigrationSafetyError, match="modified"):
        check.build_report(expected, edited)

    stale_digest = dict(actual, objects={**objects(), "indexes": []})
    with pytest.raises(MigrationSafetyError, match="digest does not match"):
        check.build_report(expected, ms.seal({k: v for k, v in stale_digest.items() if k != "integrity"}))

    with pytest.raises(MigrationSafetyError, match="older than"):
        check.build_report(expected, make_snapshot("poliverse_ai", None, taken_at=_old(30)))
    with pytest.raises(MigrationSafetyError, match="not a schema snapshot"):
        check.build_report(expected, make_snapshot("poliverse_ai", None, kind="other"))


# -----------------------------------------
# STATIC CHECKS
# -----------------------------------------

def read(*parts):
    return (BACKEND.joinpath(*parts)).read_text(encoding="utf-8")


def test_alembic_ini_has_no_database_url():
    active = [line for line in read("alembic.ini").splitlines()
              if line.strip().startswith("sqlalchemy.url")]
    assert active == []
    assert "postgresql" not in read("alembic.ini")


def test_env_never_prints_or_logs_the_url():
    source = read("alembic", "env.py")
    for call in re.findall(r"print_stdout\((.*?)\)\n", source):
        assert "url" not in call.lower()
    assert "print(" not in source
    assert "logging.info" not in source and "logger." not in source


def test_main_and_routers_unchanged_in_their_use_of_the_database():
    main = read("main.py")
    # No automatic table creation anywhere in main.py (Alembic only).
    for forbidden in ("create_all", "metadata.create", "Base.metadata", ".create("):
        assert forbidden not in main, forbidden
    # The News router exists but is NOT registered yet.
    assert "news_router" not in main and "news_service" not in main
    routers = [p for p in (BACKEND / "app" / "routers").glob("*.py") if p.name != "news_router.py"]
    for source in [main] + [p.read_text(encoding="utf-8") for p in routers]:
        assert "news_models" not in source
        assert "news_crud" not in source
        assert "news_service" not in source and "news_router" not in source
    for path in routers:                                  # only main.py checks the version
        assert "migration_status" not in path.read_text(encoding="utf-8")
    news_router = read("app", "routers", "news_router.py")
    for forbidden in ("create_all", "metadata.create", "news_models"):
        assert forbidden not in news_router


def test_migration_check_runs_only_in_the_startup_lifespan():
    """warn_if_database_behind is called inside lifespan(), never at import."""
    tree = ast.parse(read("main.py"))

    def calls_in(node):
        return {
            child.func.id if isinstance(child.func, ast.Name) else getattr(child.func, "attr", None)
            for child in ast.walk(node) if isinstance(child, ast.Call)
        } | {
            arg.id for child in ast.walk(node) if isinstance(child, ast.Call)
            for arg in child.args if isinstance(arg, ast.Name)
        }

    module_level = [node for node in tree.body
                    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    assert not any("warn_if_database_behind" in calls_in(node) for node in module_level)
    lifespan = [node for node in tree.body
                if isinstance(node, ast.AsyncFunctionDef) and node.name == "lifespan"]
    assert len(lifespan) == 1
    assert "warn_if_database_behind" in calls_in(lifespan[0])
    app_call = [node.value for node in tree.body if isinstance(node, ast.Assign)
                and any(getattr(t, "id", None) == "app" for t in node.targets)][0]
    assert any(k.arg == "lifespan" and getattr(k.value, "id", None) == "lifespan"
               for k in app_call.keywords)


def test_baseline_does_not_import_models():
    tree = ast.parse(read("alembic", "versions", "0001_youtube_baseline.py"))
    modules = {
        (node.module if isinstance(node, ast.ImportFrom) else alias.name)
        for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert not any(module and module.startswith("app") for module in modules)


def test_single_linear_history():
    from app.migration_status import migration_heads
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    assert migration_heads() == ("0002_news_tables",)
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    revisions = {r.revision: r.down_revision for r in ScriptDirectory.from_config(config).walk_revisions()}
    assert revisions == {"0002_news_tables": "0001_youtube_baseline", "0001_youtube_baseline": None}


def test_alembic_is_a_declared_dependency():
    assert re.search(r"^alembic>=1\.20,<2\.0", read("requirements.txt"), re.M)


def test_postgres_test_helpers_compare_across_schemas():
    # audit M4: these helpers run only with PostgreSQL, so test them here
    from .test_migrations_postgres import is_news, unqualified

    definition = "CREATE UNIQUE INDEX videos_pkey ON migtest_ab.videos USING btree (id)"
    assert unqualified(definition, "migtest_ab") == "CREATE UNIQUE INDEX videos_pkey ON videos USING btree (id)"
    assert unqualified('ON "migtest_ab".videos', "migtest_ab") == "ON videos"
    assert unqualified(5, "migtest_ab") == 5
    assert is_news({"name": "news_articles_id_seq"})            # sequence as a relation
    assert is_news({"table": "news_analyses", "name": "ix_news_analyses_target"})
    assert is_news({"name": "x", "owned_by_table": "news_articles"})
    assert not is_news({"name": "videos_id_seq", "owned_by_table": "videos"})


# -----------------------------------------
# MODEL REGISTRATION (audit M5)
# -----------------------------------------

IMPORT_APP = r'''
import glob, importlib, json, os, sys, types

# Nothing may reach a database or the network.
import psycopg
attempts = []
def _blocked(*args, **kwargs):
    attempts.append(1)
    raise RuntimeError("database connection attempted")
psycopg.connect = _blocked
psycopg.Connection.connect = classmethod(lambda cls, *a, **k: _blocked())

# Heavy or networked import-time work in the services is stubbed.
transformers = types.ModuleType("transformers")
transformers.pipeline = lambda *a, **k: (lambda *x, **y: [])
sys.modules["transformers"] = transformers
discovery = types.ModuleType("googleapiclient.discovery")
discovery.build = lambda *a, **k: object()
sys.modules.setdefault("googleapiclient", types.ModuleType("googleapiclient"))
sys.modules["googleapiclient.discovery"] = discovery
errors = types.ModuleType("googleapiclient.errors")
errors.HttpError = type("HttpError", (Exception,), {})
sys.modules["googleapiclient.errors"] = errors

# create_all is recorded, never executed.
from sqlalchemy.sql.schema import MetaData
calls = []
def _record(self, bind=None, tables=None, checkfirst=True):
    calls.append(sorted(t.name for t in (tables or self.sorted_tables)))
MetaData.create_all = _record

import main
# Every router main.py can register. news_router is excluded: it is not
# registered yet (checked in test_main_and_routers_unchanged_...) and is
# covered by test_importing_the_news_router_creates_no_tables.
for path in sorted(glob.glob(os.path.join("app", "routers", "*.py"))):
    if os.path.basename(path) != "news_router.py":
        importlib.import_module("app.routers." + os.path.basename(path)[:-3])
if os.environ.get("IMPORT_NEWS_ROUTER") == "1":
    importlib.import_module("app.routers.news_router")

from app.database import Base
print(json.dumps({
    "create_all": calls,
    "connections": len(attempts),
    "registered": sorted(Base.metadata.tables),
    "news_modules": sorted(m for m in sys.modules if m.startswith("app.news")),
    "paths": sorted(main.app.openapi()["paths"]) + sorted({getattr(r, "path", "") or "" for r in main.app.routes}),
}))
'''


def test_importing_the_application_does_not_register_news_tables():
    import os
    import subprocess

    env = dict(os.environ)
    env["DATABASE_URL"] = "postgresql+psycopg://nobody@127.0.0.1:1/blocked_import_check"
    env["YOUTUBE_API_KEY"] = "not-used"
    env["PYTHONPATH"] = str(BACKEND)
    result = subprocess.run([sys.executable, "-c", IMPORT_APP], cwd=str(BACKEND), env=env,
                            capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stderr[-2000:]
    report = json.loads(result.stdout.strip().splitlines()[-1])

    assert report["create_all"] == []                           # no table creation at all
    assert report["connections"] == 0                           # importing main never connects
    assert set(ms.YOUTUBE_TABLES) <= set(report["registered"])  # ORM models still loaded
    assert not set(report["registered"]) & set(ms.NEWS_TABLES)  # News models not registered
    assert report["news_modules"] == []
    assert not any(path.startswith("/news") for path in report["paths"])   # router unregistered
    for path in ("/", "/status", "/db-test", "/compare"):       # existing routes kept
        assert path in report["paths"]


def test_importing_the_news_router_creates_no_tables():
    """
    The (unregistered) News router registers the News models on the
    shared metadata, but importing it never creates tables and never
    connects (main.py itself creates no tables any more).
    """
    import os
    import subprocess

    env = dict(os.environ)
    env["DATABASE_URL"] = "postgresql+psycopg://nobody@127.0.0.1:1/blocked_import_check"
    env["YOUTUBE_API_KEY"] = "not-used"
    env["PYTHONPATH"] = str(BACKEND)
    env["IMPORT_NEWS_ROUTER"] = "1"
    env.pop("GNEWS_API_KEY", None)
    result = subprocess.run([sys.executable, "-c", IMPORT_APP], cwd=str(BACKEND), env=env,
                            capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stderr[-2000:]
    report = json.loads(result.stdout.strip().splitlines()[-1])

    assert report["create_all"] == [] and report["connections"] == 0
    assert set(ms.NEWS_TABLES) <= set(report["registered"])     # models known, not created
    assert not any(path.startswith("/news") for path in report["paths"])
    assert "app.news_models" in report["news_modules"]


# -----------------------------------------
# PINNED UPGRADE REVISION (review M1)
# -----------------------------------------

REVISIONS = {BASELINE_REVISION, "0002_news_tables"}


@pytest.fixture
def approved(tmp_path, backup):
    return {"approve_production": "poliverse_ai", "backup_manifest": write_manifest(tmp_path, backup),
            "approve_revision": "0002_news_tables"}


def test_protected_upgrade_to_the_approved_revision_allowed(approved):
    evidence = check_before_connect("upgrade", PROD, approved, "0002_news_tables",
                                    known_revisions=REVISIONS)
    assert "manifest" in evidence


@pytest.mark.parametrize("revision", [None, "", "head", "heads", "base", "+1", "0002",
                                      "0002_news_tables@head", "0003_not_written_yet"])
def test_protected_upgrade_needs_an_exact_known_revision(approved, revision):
    x = dict(approved, approve_revision=revision)
    with pytest.raises(MigrationSafetyError, match="approve_revision"):
        check_before_connect("upgrade", PROD, x, revision or "0002_news_tables",
                             known_revisions=REVISIONS)


@pytest.mark.parametrize("destination", ["head", "heads", "+1", "0002", BASELINE_REVISION,
                                         ("0002_news_tables", "other")])
def test_protected_upgrade_destination_must_equal_the_approval(approved, destination):
    with pytest.raises(MigrationSafetyError, match="not the approved revision"):
        check_before_connect("upgrade", PROD, approved, destination, known_revisions=REVISIONS)


def test_revision_approval_not_needed_for_disposable_databases():
    assert check_before_connect("upgrade", SCRATCH, {"disposable_database": "poliverse_scratch"},
                                "head", known_revisions=REVISIONS) == {}


# -----------------------------------------
# LIVE DATA = BACKUP SOURCE (review M2)
# -----------------------------------------

def manifest_with(source):
    return {"fingerprints": {"source": source, "restored": source}}


def test_unchanged_live_data_accepted():
    live = json.loads(json.dumps(FINGERPRINTS))
    live["news_articles"] = {"rows": 0, "max_id": None, "content": "x"}  # not compared
    ms.check_data_unchanged(manifest_with(FINGERPRINTS), live)


@pytest.mark.parametrize("change, name", [
    (lambda f: f["comments"].update(content="d" * 32), "comments"),        # edited row
    (lambda f: f["videos"].update(rows=23, max_id="23"), "videos"),        # new row
    (lambda f: f["sequences"]["comments_id_seq"].update(last_value="4243"), "sequences"),
    (lambda f: f["sequences"]["videos_id_seq"].update(is_called=False), "sequences"),
    (lambda f: f.pop("youtube_jobs"), "youtube_jobs"),
])
def test_changed_live_data_refused(change, name):
    live = json.loads(json.dumps(FINGERPRINTS))
    change(live)
    with pytest.raises(MigrationSafetyError, match=f"changed since the backup was verified.*{name}"):
        ms.check_data_unchanged(manifest_with(FINGERPRINTS), live)


@pytest.mark.parametrize("manifest", [
    {}, {"fingerprints": None}, manifest_with({k: v for k, v in FINGERPRINTS.items() if k != "sequences"}),
    manifest_with({k: v for k, v in FINGERPRINTS.items() if k != "videos"}),
])
def test_manifest_without_source_fingerprints_refused(manifest):
    with pytest.raises(MigrationSafetyError, match="no source fingerprints"):
        ms.check_data_unchanged(manifest, json.loads(json.dumps(FINGERPRINTS)))


def test_env_checks_live_data_last_for_protected_writes():
    source = read("alembic", "env.py")
    check = source.index("check_data_unchanged(evidence")
    assert source.index("check_after_connect(operation") < check < source.index("context.run_migrations()", check)
    assert 'operation in ("stamp", "upgrade", "downgrade")' in source


# -----------------------------------------
# SEQUENCE STATE IN FINGERPRINTS (review L1)
# -----------------------------------------

class FakeSequenceConnection:
    """Minimal PostgreSQL-like connection for sequence_states()."""

    class dialect:
        name = "postgresql"

        class identifier_preparer:
            @staticmethod
            def quote(name):
                return '"' + name + '"'

    def __init__(self, states, missing=(), unreadable=()):
        self.states, self.missing, self.unreadable = states, set(missing), set(unreadable)
        self.reads = []

    def execute(self, statement, params=None):
        sql = str(statement)
        connection = self

        class Result:
            def scalar(self):
                name = params["name"]
                if "to_regclass" in sql:
                    return None if name in connection.missing else name
                return name not in connection.unreadable

            def mappings(self):
                return self

            def one(self):
                name = sql.rsplit('"', 2)[1]
                connection.reads.append(name)
                return connection.states[name]

        return Result()


SEQUENCE_ROWS = {name: {"last_value": str(10 + i), "is_called": True}
                 for i, name in enumerate(ms.YOUTUBE_SEQUENCES)}


def test_sequence_states_sorted_and_complete():
    connection = FakeSequenceConnection(SEQUENCE_ROWS)
    states = ms.sequence_states(connection, reversed(ms.YOUTUBE_SEQUENCES))
    assert list(states) == sorted(ms.YOUTUBE_SEQUENCES) == connection.reads
    assert states["videos_id_seq"] == {"last_value": "10", "is_called": True}  # first in YOUTUBE_SEQUENCES


def test_sequence_without_select_privilege_refused():
    connection = FakeSequenceConnection(SEQUENCE_ROWS, unreadable={"comments_id_seq"})
    with pytest.raises(MigrationSafetyError, match="No SELECT privilege on sequence comments_id_seq"):
        ms.sequence_states(connection, ms.YOUTUBE_SEQUENCES)
    assert "comments_id_seq" not in connection.reads  # never read without the privilege


def test_missing_sequence_refused():
    connection = FakeSequenceConnection(SEQUENCE_ROWS, missing={"youtube_jobs_id_seq"})
    with pytest.raises(MigrationSafetyError, match="youtube_jobs_id_seq not found"):
        ms.sequence_states(connection, ms.YOUTUBE_SEQUENCES)


def test_sequence_query_reads_the_relation_not_pg_sequences():
    source = Path(ms.__file__).read_text(encoding="utf-8")
    body = source[source.index("def sequence_states"):source.index("def data_fingerprints")]
    assert "FROM {quote(name)}" in body and "pg_sequences" not in body.split('"""')[2]
    assert "has_sequence_privilege" in body and "sorted(sequences)" in body


def test_data_fingerprints_on_sqlite_have_empty_sequences(tmp_path):
    from .migration_helpers import sqlite_engine

    engine = sqlite_engine(tmp_path / "f.db")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE videos (id INTEGER PRIMARY KEY, title TEXT)"))
        connection.execute(text("INSERT INTO videos VALUES (1, 'a')"))
    with engine.connect() as connection:
        result = ms.data_fingerprints(connection, ms.YOUTUBE_TABLES)
        assert result["sequences"] == {} and result["videos"]["rows"] == 1
        live = ms.live_youtube_fingerprints(connection)   # savepoint, rolled back
        assert live == result and connection.in_transaction()
    engine.dispose()


def test_backup_with_differing_sequence_state_fails(backup):
    restored = json.loads(json.dumps(FINGERPRINTS))
    restored["sequences"]["sentiments_id_seq"]["last_value"] = "1"
    code, path, lines = run_verify(backup, FakeOperations(restored=restored))
    assert code == 1 and any("differs" in line for line in lines)
    with pytest.raises(MigrationSafetyError):
        verify_backup_manifest(path, "poliverse_ai")


def test_backup_without_sequence_states_fails(backup):
    no_sequences = {k: v for k, v in FINGERPRINTS.items() if k != "sequences"}
    code, _, _ = run_verify(backup, FakeOperations(source=no_sequences))
    assert code == 1


# -----------------------------------------
# NO STALE PASSING MANIFEST (review: low)
# -----------------------------------------

def _passing_manifest(backup):
    code, path, _ = run_verify(backup, FakeOperations())
    assert code == 0 and verify_backup_manifest(path, "poliverse_ai")
    return path


def _assert_not_accepted(path):
    with open(path, encoding="utf-8") as handle:
        document = json.load(handle)
    assert document["verified"] is False and document["status"] != "verified"
    with pytest.raises(MigrationSafetyError):
        verify_backup_manifest(path, "poliverse_ai")


def test_missing_backup_file_replaces_an_old_passing_manifest(backup):
    path = _passing_manifest(backup)
    backup.unlink()
    code, path, lines = run_verify(backup, FakeOperations())
    assert code == 1 and "Backup file is missing or empty." in lines
    _assert_not_accepted(path)


def test_empty_backup_file_replaces_an_old_passing_manifest(backup):
    path = _passing_manifest(backup)
    backup.write_bytes(b"")
    code, path, _ = run_verify(backup, FakeOperations())
    assert code == 1
    _assert_not_accepted(path)


def test_wrong_source_database_replaces_an_old_passing_manifest(backup):
    path = _passing_manifest(backup)
    ops = FakeOperations(source_database="other")
    code, path, _ = run_verify(backup, ops)
    assert code == 1 and "create" not in ops.kinds()
    _assert_not_accepted(path)


@pytest.mark.parametrize("ops_kwargs", [
    {"list_code": 1},
    {"listing": listing_at(utc_now() - timedelta(days=3))},
    {"restore_code": 1},
])
def test_other_failures_replace_an_old_passing_manifest(backup, ops_kwargs):
    path = _passing_manifest(backup)
    code, path, _ = run_verify(backup, FakeOperations(**ops_kwargs))
    assert code == 1
    _assert_not_accepted(path)


def test_crash_during_verification_leaves_no_passing_manifest(backup):
    path = _passing_manifest(backup)

    def crash():
        raise OSError("pg_restore vanished")

    with pytest.raises(OSError):
        run_verify(backup, FakeOperations(on_restore=crash))
    _assert_not_accepted(path)


def test_successful_run_marks_the_manifest_verified(backup):
    path = _passing_manifest(backup)
    with open(path, encoding="utf-8") as handle:
        assert json.load(handle)["status"] == "verified"


def test_missing_backup_in_missing_folder_writes_nothing(tmp_path):
    ghost = tmp_path / "no_such_folder" / "x.dump"
    code, path, lines = run_verify(ghost, FakeOperations())
    assert code == 1 and not Path(path).exists()


def test_offline_warning_names_the_unchecked_data_fingerprints():
    source = read("alembic", "env.py")
    warning = source[source.index("OFFLINE_WARNING"):source.index("def _known_revisions")]
    assert "sequence fingerprints" in warning and "API" in warning and "FRESH backup" in warning


# -----------------------------------------
# MANIFEST REPLACEMENT (atomic write)
# -----------------------------------------

def _leftover_temporaries(path):
    folder = Path(path).parent
    return sorted(p.name for p in folder.iterdir() if p.name.endswith(".tmp"))


def test_read_only_existing_manifest(backup):
    import os
    import stat

    path = _passing_manifest(backup)
    before = Path(path).read_bytes()
    os.chmod(path, stat.S_IREAD)
    try:
        code, path, lines = run_verify(backup, FakeOperations())
        if sys.platform == "win32":
            # Windows cannot replace a read-only file: refused, old file untouched
            assert code == 1 and any("cannot replace the existing manifest" in l for l in lines)
            assert any("EARLIER run" in l for l in lines)
            assert Path(path).read_bytes() == before
        else:
            # POSIX replaces it (the folder is writable): a new, complete run
            assert code == 0 and Path(path).read_bytes() != before
    finally:
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    assert _leftover_temporaries(path) == []


def test_permission_denied_replacement_refuses_before_any_check(backup, monkeypatch):
    module = _script("verify_backup")
    path = _passing_manifest(backup)
    before = Path(path).read_bytes()

    def denied(source, target):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(module.os, "replace", denied)
    ops = FakeOperations()
    code, _, lines = run_verify(backup, ops)
    assert code == 1 and ops.calls == []            # nothing checked, nothing created
    assert any("Refusing to verify" in l and "Permission denied" in l for l in lines)
    assert Path(path).read_bytes() == before          # old file neither changed nor half-written
    assert _leftover_temporaries(path) == []


def test_interrupted_first_write_keeps_the_old_file_intact_and_refuses(backup, monkeypatch):
    module = _script("verify_backup")
    path = _passing_manifest(backup)
    before = Path(path).read_bytes()
    real_dump = module.json.dump

    def interrupted(document, handle, **kwargs):
        handle.write('{"kind": "poliverse-backup-manifest", "verif')  # partial
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(module.json, "dump", interrupted)
    code, _, lines = run_verify(backup, FakeOperations())
    monkeypatch.setattr(module.json, "dump", real_dump)
    assert code == 1 and any("Refusing to verify" in l for l in lines)
    assert Path(path).read_bytes() == before          # never a partial manifest
    assert _leftover_temporaries(path) == []


def test_interrupted_final_write_leaves_an_unverified_complete_manifest(backup, monkeypatch):
    module = _script("verify_backup")
    path = _passing_manifest(backup)
    real_dump = module.json.dump
    writes = []

    def second_write_interrupted(document, handle, **kwargs):
        writes.append(document.get("status"))
        if document.get("status") == "verified":
            handle.write('{"verified": tr')
            raise KeyboardInterrupt
        return real_dump(document, handle, **kwargs)

    monkeypatch.setattr(module.json, "dump", second_write_interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_verify(backup, FakeOperations())
    monkeypatch.setattr(module.json, "dump", real_dump)

    assert writes == ["verification started; not completed", "verified"]
    with open(path, encoding="utf-8") as handle:
        document = json.load(handle)                  # complete, valid JSON
    assert document["status"] == "verification started; not completed"
    _assert_not_accepted(path)
    assert _leftover_temporaries(path) == []


def test_successful_replacement_of_an_old_manifest(backup):
    old_path = _passing_manifest(backup)
    with open(old_path, encoding="utf-8") as handle:
        old = json.load(handle)
    code, path, _ = run_verify(backup, FakeOperations())
    assert code == 0 and path == old_path
    with open(path, encoding="utf-8") as handle:
        new = json.load(handle)
    assert new["restore_database"] != old["restore_database"]   # really a new run
    assert new["status"] == "verified" and verify_backup_manifest(path, "poliverse_ai")
    assert _leftover_temporaries(path) == []


def test_manifest_writes_are_atomic_and_still_sealed(tmp_path):
    module = _script("verify_backup")
    path = str(tmp_path / "m.json")
    module.write_manifest(path, {"kind": "x", "value": 1})
    with open(path, encoding="utf-8") as handle:
        document = json.load(handle)
    ms.check_seal(document, "manifest")               # sealing unchanged
    source = Path(module.__file__).read_text(encoding="utf-8")
    body = source[source.index("def write_manifest"):source.index("def verify(")]
    assert "mkstemp" in body and "os.replace" in body and "os.fsync" in body
    assert "open(path" not in body                    # never writes the target in place

