"""
guard.py
--------
SchemaGuard: an idempotent, low-magic migrator that:
  * Creates tables if absent (optionally partitioned)
  * Adds missing columns (ADD COLUMN IF NOT EXISTS)
  * Ensures PK/UNIQUE/FK constraints exist (FKs can be DEFERRABLE and/or NOT VALID)
  * Ensures indexes exist (btree / gin / partial)
  * Runs under an application-level advisory lock to avoid thundering-herd DDL

Design choices:
  * SQLAlchemy Core for connection management + text execution
  * DDL is emitted as raw PostgreSQL so it's easy to reason about and compare with psql
  * Introspection via information_schema for portability and stability
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple, Any

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
import logging

from .spec import ForeignKey, Index, TableSpec, Unique

#  Identifier safety helper: pass-through for simple names,
# else double-quote and escape embedded quotes.
_SIMPLE = set("abcdefghijklmnopqrstuvwxyz0123456789_")

def _iq(name: str) -> str:
    n = name
    if not n:
        raise ValueError("empty identifier")
    simple = n[0] in ("_",) or ("a" <= n[0] <= "z")
    simple = simple and all(ch in _SIMPLE for ch in n)
    if simple:
        return n
    return '"' + n.replace('"', '""') + '"'


@dataclass(frozen=True)
class GuardConfig:
    """
    Configuration knobs for SchemaGuard.
    """
    dsn: str                                # "postgresql+psycopg://user:pass@host/db?options=..."
    schema: str = "public"
    advisory_lock_key: int = 8844_2025      # any 32-bit int. choose a unique key per app
    statement_timeout_ms: Optional[int] = 0 # 0 => inherit server default


class SchemaGuard:
    """
    Reconcile a set of `TableSpec`s into an idempotent PostgreSQL schema.

    Usage
    -----
    guard = SchemaGuard(cfg)
    guard.ensure([doc_spec, comment_spec, attachment_spec])
    """

    def __init__(self, cfg: GuardConfig) -> None:
        self.cfg = cfg
        self.engine: Engine = create_engine(cfg.dsn, future=True)
        self._log = logging.getLogger(__name__)

    # --- helpers ------------------------------------------------------------

    def _qual(self, name: str) -> str:
        return f'{_iq(self.cfg.schema)}.{_iq(name)}'

    # --- entrypoint ---------------------------------------------------------

    def ensure(self, specs: Sequence[TableSpec]) -> None:
        """
        Top-level reconciliation under a single advisory lock.
        """
        self._log.info("ensuring schema '%s' for %d specs", self.cfg.schema, len(specs))
        with self.engine.begin() as conn:
            # (Optional) tighten statement timeout so DDL doesn't hang forever.
            if self.cfg.statement_timeout_ms is not None:
                conn.exec_driver_sql("SET LOCAL statement_timeout = %s", (self.cfg.statement_timeout_ms,))

            # Advisory lock prevents concurrent reconcilers stepping on each other.
            # Docs: pg_advisory_lock() — application-level, cooperative lock.
            conn.exec_driver_sql("SELECT pg_advisory_lock(%s)", (self.cfg.advisory_lock_key,))

            try:
                for spec in specs:
                    self._ensure_table(conn, spec)
            finally:
                conn.exec_driver_sql("SELECT pg_advisory_unlock(%s)", (self.cfg.advisory_lock_key,))

    # --- per-table ops ------------------------------------------------------

    def _ensure_table(self, conn: Any, spec: TableSpec) -> None:
        # 1) create table if missing (with partition root if requested)
        if not self._table_exists(conn, spec.name):
            self._create_table(conn, spec)
        # 2) add missing columns
        self._add_missing_columns(conn, spec)
        # 3) PK / UNIQUE
        if spec.primary_key:
            self._ensure_pk(conn, spec)
        for uq in spec.uniques:
            self._ensure_unique(conn, spec, uq)
        # 4) FKs
        for fk in spec.foreign_keys:
            self._ensure_fk(conn, spec, fk)
        # 5) indexes
        for idx in spec.indexes:
            self._ensure_index(conn, spec, idx)
        # 6) partitions
        if spec.partitioning:
            self._ensure_partitions(conn, spec)

    # --- introspection ------------------------------------------------------

    def _table_exists(self, conn: Any, table: str) -> bool:
        res = conn.exec_driver_sql(
            """
            select 1
            from information_schema.tables
            where table_schema = %s and table_name = %s
            """,
            (self.cfg.schema, table),
        ).first()
        return bool(res)

    def _existing_columns(self, conn: Any, table: str) -> Tuple[str, ...]:
        rows = conn.exec_driver_sql(
            """
            select column_name
            from information_schema.columns
            where table_schema = %s and table_name = %s
            """,
            (self.cfg.schema, table),
        ).all()
        return tuple(r[0] for r in rows)

    def _constraint_exists(self, conn: Any, name: str) -> bool:
        res = conn.exec_driver_sql(
            """
            select 1
            from information_schema.table_constraints
            where constraint_schema = %s and constraint_name = %s
            """,
            (self.cfg.schema, name),
        ).first()
        return bool(res)

    def _index_exists(self, conn: Any, index_name: str) -> bool:
        res = conn.exec_driver_sql(
            """
            select 1
            from pg_indexes
            where schemaname = %s and indexname = %s
            """,
            (self.cfg.schema, index_name),
        ).first()
        return bool(res)

    # --- create table -------------------------------------------------------

    def _create_table(self, conn: Any, spec: TableSpec) -> None:
        cols = []
        for c in spec.columns:
            default = f" default {c.default_sql}" if c.default_sql else ""
            null = "" if c.nullable else " not null"
            cols.append(f"{_iq(c.name)} {c.type_}{default}{null}")
        if spec.primary_key:
            cols.append(f"primary key ({', '.join(_iq(c) for c in spec.primary_key.columns)})")
        partition = ""
        if spec.partitioning:
            partition = f" partition by range ({_iq(spec.partitioning.key)})"
        sql = f"create table {self._qual(spec.name)} (\n  " + ",\n  ".join(cols) + f"\n){partition};"
        conn.exec_driver_sql(sql)
        self._log.info("created table %s.%s", self.cfg.schema, spec.name)

    # --- add columns --------------------------------------------------------

    def _add_missing_columns(self, conn: Any, spec: TableSpec) -> None:
        existing = set(self._existing_columns(conn, spec.name))
        for c in spec.columns:
            if c.name in existing:
                continue
            default = f" default {c.default_sql}" if c.default_sql else ""
            null = "" if c.nullable else " not null"
            conn.exec_driver_sql(
                f"alter table {self._qual(spec.name)} add column if not exists {_iq(c.name)} {c.type_}{default}{null};"
            )
            self._log.info("added column %s to %s.%s", c.name, self.cfg.schema, spec.name)

    # --- PK / UNIQUE --------------------------------------------------------

    def _ensure_pk(self, conn: Any, spec: TableSpec) -> None:
        # PK name in Postgres defaults to <table>_pkey — keep it simple.
        if not self._constraint_exists(conn, f"{spec.name}_pkey"):
            cols = ", ".join(_iq(c) for c in spec.primary_key.columns)
            conn.exec_driver_sql(
                f"alter table {self._qual(spec.name)} add primary key ({cols});"
            )
            self._log.info("ensured primary key on %s.%s", self.cfg.schema, spec.name)

    def _ensure_unique(self, conn: Any, spec: TableSpec, uq: Unique) -> None:
        if self._constraint_exists(conn, uq.name):
            return
        defer = " deferrable" if uq.deferrable else ""
        init = " initially deferred" if uq.initially_deferred else ""
        cols = ", ".join(_iq(c) for c in uq.columns)
        conn.exec_driver_sql(
            f"alter table {self._qual(spec.name)} add constraint {_iq(uq.name)} unique ({cols}){defer}{init};"
        )
        self._log.info("ensured unique %s on %s.%s", uq.name, self.cfg.schema, spec.name)

    # --- FKs ----------------------------------------------------------------

    def _ensure_fk(self, conn: Any, spec: TableSpec, fk: ForeignKey) -> None:
        if self._constraint_exists(conn, fk.name):
            return
        opts = []
        if fk.on_delete:
            opts.append(f"on delete {fk.on_delete}")
        if fk.deferrable:
            opts.append("deferrable")
            if fk.initially_deferred:
                opts.append("initially deferred")
        if fk.not_valid:
            opts.append("not valid")
        opts_sql = " " + " ".join(opts) if opts else ""
        cols = ", ".join(_iq(c) for c in fk.columns)
        refcols = ", ".join(_iq(c) for c in fk.ref_columns)
        conn.exec_driver_sql(
            f"alter table {self._qual(spec.name)} add constraint {_iq(fk.name)} "
            f"foreign key ({cols}) references {self._qual(fk.ref_table)} ({refcols}){opts_sql};"
        )
        self._log.info("ensured fk %s on %s.%s", fk.name, self.cfg.schema, spec.name)

    # --- indexes ------------------------------------------------------------

    def _ensure_index(self, conn: Any, spec: TableSpec, idx: Index) -> None:
        if self._index_exists(conn, idx.name):
            return
        method = f" using {idx.method}" if idx.method else ""
        unique = " unique" if idx.unique else ""
        where = f" where {idx.where_sql}" if idx.where_sql else ""
        cols = ", ".join(idx.columns)
        conn.exec_driver_sql(
            f"create{unique} index {_iq(idx.name)} on {self._qual(spec.name)}{method} ({cols}){where};"
        )
        self._log.info("ensured index %s on %s.%s", idx.name, self.cfg.schema, spec.name)

    # --- partitions ---------------------------------------------------------

    def _ensure_partitions(self, conn: Any, spec: TableSpec) -> None:
        p = spec.partitioning
        assert p and p.kind == "range", "only RANGE partitioning is demonstrated here"

        for lo, hi in p.ranges:
            part_name = f"{spec.name}_{lo.replace('-','')}_{hi.replace('-','')}" if hi else f"{spec.name}_{lo.replace('-','')}_max"
            exists = conn.exec_driver_sql(
                """
                select 1 from pg_class c
                join pg_inherits i on i.inhrelid = c.oid
                join pg_class p on p.oid = i.inhparent
                join pg_namespace n on n.oid = c.relnamespace
                where n.nspname = %s and p.relname = %s and c.relname = %s
                """,
                (self.cfg.schema, spec.name, part_name),
            ).first()
            if exists:
                continue
            if hi:
                conn.exec_driver_sql(
                    f"create table {self._qual(part_name)} partition of {self._qual(spec.name)} "
                    f"for values from ('{lo}') to ('{hi}');"
                )
            else:
                conn.exec_driver_sql(
                    f"create table {self._qual(part_name)} partition of {self._qual(spec.name)} "
                    f"default;"
                )
