"""
spec.py
--------
Small helper types for describing table schemas and constraints. These objects
are intentionally *plain* so you can easily inspect/print/log them during
idempotent migrations.

Nothing here touches the database; it’s just structured data you can feed into
SchemaGuard.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple

@dataclass(frozen=True)
class Column:
    """
    Column specification for a table.

    Parameters
    ----------
    name:
        Column name in PostgreSQL.
    type_:
        PostgreSQL type, e.g. 'text', 'timestamp with time zone', 'jsonb', 'text[]'.
        Use native types rather than SQLAlchemy types to keep a 1:1 with DDL.
    nullable:
        Whether the column allows NULLs. For runtime upgrades, start with NULLABLE
        to avoid table rewrites; add NOT NULL only when you have data coverage.
    default_sql:
        Optional default expression (server-side) as raw SQL, e.g. 'now()'.
    comment:
        Optional human-readable documentation stored in pg_catalog.
    """
    name: str
    type_: str
    nullable: bool = True
    default_sql: Optional[str] = None
    comment: Optional[str] = None


@dataclass(frozen=True)
class PrimaryKey:
    """
    Primary key definition. Composite keys are supported.
    """
    columns: Tuple[str, ...]


@dataclass(frozen=True)
class Unique:
    """
    Unique constraint definition.
    """
    name: str
    columns: Tuple[str, ...]
    deferrable: bool = False
    initially_deferred: bool = False


@dataclass(frozen=True)
class ForeignKey:
    """
    Foreign key definition.

    Notes
    -----
    * `deferrable=True, initially_deferred=True` is useful for bulk loads where
      you COPY child rows before parent rows and want referential integrity
      checked at COMMIT time (see PostgreSQL docs on DEFERRABLE constraints).
    * `not_valid=True` lets you add constraints online and VALIDATE later.
    """
    name: str
    columns: Tuple[str, ...]
    ref_table: str
    ref_columns: Tuple[str, ...]
    on_delete: Optional[str] = None   # e.g. 'cascade', 'restrict', 'set null'
    deferrable: bool = False
    initially_deferred: bool = False
    not_valid: bool = False


@dataclass(frozen=True)
class Index:
    """
    Index definition.

    Examples
    --------
    * B-tree for time range scans: Index('idx_comments_updated_at', ['updated_at'])
    * GIN on JSONB containment:    Index('idx_analysis_semantic', ['semantic_categories jsonb_path_ops'], method='gin')
    """
    name: str
    columns: Tuple[str, ...]               # raw column expressions, order preserved
    method: Optional[str] = None           # e.g. 'btree', 'gin'
    unique: bool = False
    where_sql: Optional[str] = None        # partial index predicate


@dataclass(frozen=True)
class Partitioning:
    """
    Declarative partitioning strategy.

    Example
    -------
    Partitioning(kind='range', key='updated_at', partitions=[
        ('2025-01-01', '2025-02-01'),
        ('2025-02-01', '2025-03-01'),
        ('default', None),
    ])
    """
    kind: str                               # 'range' or 'list' (we use range here)
    key: str
    ranges: Tuple[Tuple[str, str], ...] = () # inclusive lower, exclusive upper string literals
    create_default: bool = True              # create a DEFAULT partition if missing


@dataclass(frozen=True)
class TableSpec:
    """
    Full table specification used by SchemaGuard to make DDL idempotent.

    Only includes the minimum signals we need to *reconcile* schemas:
    - columns (add-if-missing)
    - primary key
    - unique constraints
    - foreign keys
    - indexes
    - optional partitioning
    """
    name: str
    columns: Tuple[Column, ...]
    primary_key: Optional[PrimaryKey] = None
    uniques: Tuple[Unique, ...] = ()
    foreign_keys: Tuple[ForeignKey, ...] = ()
    indexes: Tuple[Index, ...] = ()
    partitioning: Optional[Partitioning] = None
