"""
Read-only PostgreSQL schema snapshot and comparison.

Used to prove that the live database has exactly the schema of the
baseline migration before it is stamped (scripts/db/check_baseline.py,
alembic/env.py). Data is never read; only system catalogs.

Compared object kinds (user schemas only, alembic_version excluded):
  schemas, extensions, relations (tables, views, sequences, ...;
  persistence and row-level security), columns (position, type,
  NOT NULL, default, identity, generated, collation), constraints
  (PK, UNIQUE, FK incl. ON DELETE/UPDATE, CHECK, NOT NULL, EXCLUDE;
  deferrable/validated), indexes (full definition, valid),
  sequences (type, start, increment, min, max, cache, cycle, owning
  column), triggers, views and materialized views, functions and
  procedures (full definition; aggregates and window functions by
  signature only), user types (enum, domain, range, composite) and
  domain constraints, rules, row-level security policies, comments on
  tables, views, sequences and columns, table inheritance and
  partitioning, storage options, replica identity, access method,
  tablespace, extended statistics, event triggers.

Not compared (reported for information): ownership and privileges,
which a freshly created database cannot reproduce.
"""

import hashlib
import json

from sqlalchemy import text


EXCLUDED_TABLES = ("alembic_version",)

USER_SCHEMA = (
    "{ns}.nspname NOT IN ('pg_catalog', 'information_schema') "
    "AND {ns}.nspname NOT LIKE 'pg\\_toast%' "
    "AND {ns}.nspname NOT LIKE 'pg\\_temp%'"
)


def _user(ns="n"):
    return USER_SCHEMA.format(ns=ns)


def _not_extension_member(oid_expr, catalog):
    return (
        "NOT EXISTS (SELECT 1 FROM pg_depend e "
        f"WHERE e.objid = {oid_expr} AND e.classid = '{catalog}'::regclass "
        "AND e.deptype = 'e')"
    )


QUERIES = {
    "schemas": f"""
        SELECT n.nspname AS schema
        FROM pg_namespace n
        WHERE {_user()}
    """,
    "extensions": """
        SELECT extname AS name, extversion AS version
        FROM pg_extension
    """,
    "relations": f"""
        SELECT n.nspname AS schema, c.relname AS name, c.relkind AS kind,
               c.relpersistence AS persistence,
               c.relrowsecurity AS row_security,
               c.relforcerowsecurity AS force_row_security,
               c.reloptions::text AS options,
               c.relreplident::text AS replica_identity,
               am.amname AS access_method,
               ts.spcname AS tablespace,
               c.relispartition AS is_partition
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_am am ON am.oid = c.relam
        LEFT JOIN pg_tablespace ts ON ts.oid = c.reltablespace
        WHERE {_user()} AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f', 'c')
          AND {_not_extension_member('c.oid', 'pg_class')}
    """,
    "columns": f"""
        SELECT n.nspname AS schema, c.relname AS "table", a.attname AS name,
               row_number() OVER (PARTITION BY c.oid ORDER BY a.attnum) AS position,
               format_type(a.atttypid, a.atttypmod) AS type,
               a.attnotnull AS not_null,
               pg_get_expr(d.adbin, d.adrelid) AS "default",
               a.attidentity AS "identity",
               a.attgenerated AS generated,
               CASE WHEN a.attcollation = 0 THEN NULL ELSE co.collname END AS collation
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        LEFT JOIN pg_collation co ON co.oid = a.attcollation
        WHERE {_user()} AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND a.attnum > 0 AND NOT a.attisdropped
          AND {_not_extension_member('c.oid', 'pg_class')}
    """,
    "constraints": f"""
        SELECT n.nspname AS schema, c.relname AS "table", con.conname AS name,
               con.contype AS type,
               pg_get_constraintdef(con.oid, true) AS definition,
               con.condeferrable AS deferrable,
               con.condeferred AS deferred,
               con.convalidated AS validated
        FROM pg_constraint con
        JOIN pg_class c ON c.oid = con.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE {_user()}
    """,
    "indexes": f"""
        SELECT n.nspname AS schema, t.relname AS "table", i.relname AS name,
               pg_get_indexdef(ix.indexrelid) AS definition,
               ix.indisunique AS "unique", ix.indisprimary AS "primary",
               ix.indisvalid AS valid
        FROM pg_index ix
        JOIN pg_class i ON i.oid = ix.indexrelid
        JOIN pg_class t ON t.oid = ix.indrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE {_user()}
    """,
    "sequences": f"""
        SELECT n.nspname AS schema, c.relname AS name,
               format_type(s.seqtypid, NULL) AS type,
               s.seqstart::text AS start, s.seqincrement::text AS increment,
               s.seqmin::text AS min, s.seqmax::text AS max,
               s.seqcache::text AS cache, s.seqcycle AS cycle,
               ot.relname AS owned_by_table, oa.attname AS owned_by_column
        FROM pg_sequence s
        JOIN pg_class c ON c.oid = s.seqrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_depend dep ON dep.objid = s.seqrelid
             AND dep.classid = 'pg_class'::regclass
             AND dep.refclassid = 'pg_class'::regclass
             AND dep.deptype IN ('a', 'i')
        LEFT JOIN pg_class ot ON ot.oid = dep.refobjid
        LEFT JOIN pg_attribute oa ON oa.attrelid = dep.refobjid
             AND oa.attnum = dep.refobjsubid
        WHERE {_user()}
    """,
    "triggers": f"""
        SELECT n.nspname AS schema, c.relname AS "table", t.tgname AS name,
               pg_get_triggerdef(t.oid, true) AS definition,
               t.tgenabled::text AS enabled
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE {_user()} AND NOT t.tgisinternal
    """,
    "views": f"""
        SELECT n.nspname AS schema, c.relname AS name, c.relkind AS kind,
               pg_get_viewdef(c.oid, true) AS definition
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE {_user()} AND c.relkind IN ('v', 'm')
    """,
    "functions": f"""
        SELECT n.nspname AS schema, p.proname AS name,
               pg_get_function_identity_arguments(p.oid) AS arguments,
               p.prokind AS kind,
               CASE WHEN p.prokind IN ('f', 'p')
                    THEN md5(pg_get_functiondef(p.oid)) END AS definition_md5
        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE {_user()} AND {_not_extension_member('p.oid', 'pg_proc')}
    """,
    "types": f"""
        SELECT n.nspname AS schema, t.typname AS name, t.typtype AS kind,
               CASE t.typtype
                   WHEN 'e' THEN (SELECT string_agg(e.enumlabel, ',' ORDER BY e.enumsortorder)
                                  FROM pg_enum e WHERE e.enumtypid = t.oid)
                   WHEN 'd' THEN format_type(t.typbasetype, t.typtypmod)
               END AS detail
        FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
        WHERE {_user()}
          AND (t.typtype IN ('e', 'd', 'r', 'm')
               OR (t.typtype = 'c' AND EXISTS (
                   SELECT 1 FROM pg_class rc
                   WHERE rc.oid = t.typrelid AND rc.relkind = 'c')))
          AND {_not_extension_member('t.oid', 'pg_type')}
    """,
    "domain_constraints": f"""
        SELECT n.nspname AS schema, t.typname AS domain, con.conname AS name,
               pg_get_constraintdef(con.oid, true) AS definition,
               con.convalidated AS validated
        FROM pg_constraint con
        JOIN pg_type t ON t.oid = con.contypid
        JOIN pg_namespace n ON n.oid = t.typnamespace
        WHERE {_user()}
    """,
    "inheritance": f"""
        SELECT n.nspname AS schema, c.relname AS "table",
               pn.nspname AS parent_schema, p.relname AS parent,
               i.inhseqno AS position,
               pg_get_expr(c.relpartbound, c.oid) AS partition_bound
        FROM pg_inherits i
        JOIN pg_class c ON c.oid = i.inhrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_class p ON p.oid = i.inhparent
        JOIN pg_namespace pn ON pn.oid = p.relnamespace
        WHERE {_user()}
    """,
    "statistics": f"""
        SELECT n.nspname AS schema, s.stxname AS name,
               pg_get_statisticsobjdef(s.oid) AS definition
        FROM pg_statistic_ext s
        JOIN pg_namespace n ON n.oid = s.stxnamespace
        WHERE {_user()}
    """,
    "event_triggers": """
        SELECT evtname AS name, evtevent AS event, evtenabled::text AS enabled,
               evtfoid::regproc::text AS function, evttags::text AS tags
        FROM pg_event_trigger
    """,
    "rules": """
        SELECT schemaname AS schema, tablename AS "table", rulename AS name,
               definition
        FROM pg_rules
        WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
    """,
    "policies": """
        SELECT schemaname AS schema, tablename AS "table", policyname AS name,
               permissive, roles::text AS roles, cmd, qual, with_check
        FROM pg_policies
    """,
    "comments": f"""
        SELECT n.nspname AS schema, c.relname AS "table",
               d.objsubid AS column_number, d.description
        FROM pg_description d
        JOIN pg_class c ON c.oid = d.objoid AND d.classoid = 'pg_class'::regclass
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE {_user()}
    """,
}

# Identity of a row within its kind (the rest are compared fields).
KEYS = {
    "schemas": ("schema",),
    "extensions": ("name",),
    "relations": ("schema", "name"),
    "columns": ("schema", "table", "name"),
    "constraints": ("schema", "table", "name"),
    "indexes": ("schema", "table", "name"),
    "sequences": ("schema", "name"),
    "triggers": ("schema", "table", "name"),
    "views": ("schema", "name"),
    "functions": ("schema", "name", "arguments"),
    "types": ("schema", "name"),
    "rules": ("schema", "table", "name"),
    "policies": ("schema", "table", "name"),
    "comments": ("schema", "table", "column_number"),
    "domain_constraints": ("schema", "domain", "name"),
    "inheritance": ("schema", "table", "parent_schema", "parent"),
    "statistics": ("schema", "name"),
    "event_triggers": ("name",),
}

INFO_QUERIES = {
    "owners": f"""
        SELECT n.nspname AS schema, c.relname AS name,
               pg_get_userbyid(c.relowner) AS owner
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE {_user()} AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
    """,
}


def _excluded(kind, row) -> bool:
    names = set(EXCLUDED_TABLES)
    if row.get("table") in names:
        return True
    if kind in ("relations", "views") and row.get("name") in names:
        return True
    if kind == "sequences" and row.get("owned_by_table") in names:
        return True
    if kind == "relations" and row.get("kind") == "c" and row.get("name") in names:
        return True
    return False


def _plain(value):
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    return str(value)


def _rows(connection, sql, kind):
    rows = []
    for mapping in connection.execute(text(sql)).mappings():
        row = {key: _plain(value) for key, value in mapping.items()}
        if not _excluded(kind, row):
            rows.append(row)
    keys = KEYS.get(kind)
    rows.sort(key=lambda r: json.dumps([r.get(k) for k in keys] if keys else r,
                                       sort_keys=True, default=str))
    return rows


def take_snapshot(connection) -> dict:
    """
    Snapshot the schema through an open SQLAlchemy connection.
    PostgreSQL only. Issues SELECT statements on system catalogs.
    """
    if connection.dialect.name != "postgresql":
        raise ValueError("Schema snapshots are only supported on PostgreSQL.")

    objects = {kind: _rows(connection, sql, kind) for kind, sql in QUERIES.items()}
    info = {kind: _rows(connection, sql, kind) for kind, sql in INFO_QUERIES.items()}

    database = connection.execute(text("SELECT current_database()")).scalar()
    version = connection.execute(text("SHOW server_version")).scalar()

    revision = None
    has_version = connection.execute(
        text("SELECT to_regclass('alembic_version') IS NOT NULL")
    ).scalar()
    if has_version:
        revision = ",".join(
            sorted(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())
        ) or None

    return {
        "database": database,
        "server_version": version,
        "alembic_revision": revision,
        "objects": objects,
        "info": info,
        "digest": digest(objects),
    }


def digest(objects: dict) -> str:
    """SHA-256 of the canonical JSON of the compared objects."""
    canonical = json.dumps(objects, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


SINGULAR = {"indexes": "index", "policies": "policy",
            "statistics": "statistics object", "inheritance": "inheritance"}


def _label(kind, key):
    name = SINGULAR.get(kind, kind[:-1] if kind.endswith("s") else kind)
    return f"{name} " + ".".join(str(part) for part in key if part is not None)


def compare(expected: dict, actual: dict) -> list:
    """
    Differences between two snapshot "objects" dicts, as readable
    strings. Empty list = identical schemas.
    """
    differences = []
    for kind in sorted(set(expected) | set(actual)):
        keys = KEYS.get(kind)
        if keys is None:
            if expected.get(kind) != actual.get(kind):
                differences.append(f"{kind}: differ")
            continue
        left = {tuple(row.get(k) for k in keys): row for row in expected.get(kind, [])}
        right = {tuple(row.get(k) for k in keys): row for row in actual.get(kind, [])}
        for key in sorted(set(left) - set(right), key=str):
            differences.append(f"missing in actual: {_label(kind, key)}")
        for key in sorted(set(right) - set(left), key=str):
            differences.append(f"unexpected in actual: {_label(kind, key)}")
        for key in sorted(set(left) & set(right), key=str):
            a, b = left[key], right[key]
            for field in sorted(set(a) | set(b)):
                if a.get(field) != b.get(field):
                    differences.append(
                        f"{_label(kind, key)}: {field} expected "
                        f"{a.get(field)!r}, actual {b.get(field)!r}"
                    )
    return differences
