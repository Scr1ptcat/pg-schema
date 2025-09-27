from __future__ import annotations
from typing import Iterable, Mapping, Sequence
from sqlalchemy.engine import Engine
from .core.guard import GuardConfig, SchemaGuard
from .core.spec import TableSpec
from .core.io import CopyStager, UpsertPlan

__all__ = ["ensure_schema", "stage_and_merge", "build_upsert_plan", "GuardConfig", "SchemaGuard", "TableSpec", "CopyStager", "UpsertPlan"]

def ensure_schema(dsn: str, specs: Sequence[TableSpec], *, schema: str = "public",
                  advisory_lock_key: int = 88442025, statement_timeout_ms: int | None = 0) -> None:
    """Ensure the database matches the given table specs, idempotently.

    Wraps :class:`SchemaGuard` under a single advisory lock for the entire run.
    """
    cfg = GuardConfig(dsn=dsn, schema=schema, advisory_lock_key=advisory_lock_key,
                      statement_timeout_ms=statement_timeout_ms)
    SchemaGuard(cfg).ensure(specs)

def stage_and_merge(
    engine: Engine,
    plan: UpsertPlan,
    rows: Iterable[Mapping],
    *,
    schema: str = "public",
    statement_timeout_ms: int | None = 0,
    retries: int = 0,
    retry_backoff_ms: int = 100,
) -> int:
    """COPY rows into a temp table, deduplicate with DISTINCT ON, then guarded UPSERT.

    Add optional statement timeout and retry/backoff.
    """
    stager = CopyStager(
        engine,
        schema=schema,
        statement_timeout_ms=statement_timeout_ms,
        retries=retries,
        retry_backoff_ms=retry_backoff_ms,
    )
    return stager.stage_and_merge(plan, rows)

def build_upsert_plan(*, table: str, columns: tuple[str, ...], conflict_cols: tuple[str, ...],
                      updated_at_col: str, exclude_on_update: tuple[str, ...] = ()) -> UpsertPlan:
    """Construct an :class:`UpsertPlan` with an explicit conflict key and freshness guard."""
    return UpsertPlan(table=table, columns=columns, conflict_cols=conflict_cols,
                      updated_at_col=updated_at_col, exclude_on_update=exclude_on_update)
