"""
io.py
-----
High-throughput IO primitives for *bulk* ingestion and merge/upsert.

Strategy
========
1) COPY into a per-transaction TEMP staging table (fastest path from Python)
2) Deduplicate using SELECT DISTINCT ON (conflict key)
3) Single-set MERGE-equivalent:
   INSERT ... ON CONFLICT (key...) DO UPDATE
   SET ... WHERE excluded.updated_at > target.updated_at

Notes
-----
* We rely on psycopg3's `cursor.copy()` under the SQLAlchemy connection via
  `.connection.driver_connection` (DBAPI connection). This keeps SA Core in
  charge of transactions while enabling COPY speed.
* The WHERE guard on the upsert prevents *lost updates* vs. a naive UPSERT.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import time
from typing import Any, Iterable, Mapping, Tuple

from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from .guard import _iq
import logging

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class UpsertPlan:
    table: str
    columns: Tuple[str, ...]            # All columns in the target table we can write
    conflict_cols: Tuple[str, ...]      # Natural/business keys (or PK)
    updated_at_col: str                 # Timestamp guard column
    exclude_on_update: Tuple[str, ...] = ()  # Columns we never update (id, created_at, etc.)


class CopyStager:
    """
    Load rows with COPY, then reconcile into the live table using guarded UPSERT.
    """

    def __init__(
        self,
        engine: Engine,
        schema: str = "public",
        *,
        statement_timeout_ms: int | None = 0,
        retries: int = 0,
        retry_backoff_ms: int = 100,
    ) -> None:
        self.engine = engine
        self.schema = schema
        self.statement_timeout_ms = statement_timeout_ms
        self.retries = max(0, retries)
        self.retry_backoff_ms = max(0, retry_backoff_ms)

    @contextmanager
    def _psycopg_cursor(self, sa_conn: Any):
        """
        Borrow the DBAPI connection from SQLAlchemy, then open a cursor.

        This works with the 'postgresql+psycopg' dialect. SA keeps transaction
        boundaries; we operate within that context.
        """
        raw = sa_conn.connection.driver_connection  # DBAPI connection (psycopg3)
        with raw.cursor() as cur:
            yield cur

    def stage_and_merge(self, plan: UpsertPlan, rows: Iterable[Mapping[str, Any]]) -> int:
        """
        Stage rows into a TEMP table via COPY (binary), then upsert into the target.

        Returns the number of rows inserted/updated in the target.
        """
        rows = list(rows)
        if not rows:
            return 0

        cols = plan.columns
        temp = f"tmp_{plan.table}_stage"

        attempt = 0
        total = len(rows)
        while True:
            try:
                with self.engine.begin() as conn:
                    # Optional per-tx timeout
                    if self.statement_timeout_ms is not None:
                        conn.exec_driver_sql("SET LOCAL statement_timeout = %s", (self.statement_timeout_ms,))

                    # 1) create temp staging table per transaction
                    col_defs = ", ".join(f"null::text as {_iq(c)}" for c in cols)
                    conn.exec_driver_sql(
                        f"create temporary table {_iq(temp)} as select {col_defs} limit 0;"
                    )

                    # 2) COPY into staging
                    with self._psycopg_cursor(conn) as cur:
                        col_list = ", ".join(_iq(c) for c in cols)
                        copy_sql = f"COPY {_iq(temp)} ({col_list}) FROM STDIN WITH (FORMAT CSV)"
                        with cur.copy(copy_sql) as cp:
                            for r in rows:
                                vals = ["" if r.get(c) is None else str(r.get(c)) for c in cols]
                                cp.write_row(vals)
                    log.info("copied %d rows to temp staging", total)

                    # 3) deduplicate by conflict key using DISTINCT ON
                    key = ", ".join(_iq(c) for c in plan.conflict_cols)
                    order = f"{', '.join(_iq(c) for c in plan.conflict_cols)}, {_iq(plan.updated_at_col)} desc"
                    dedup_sql = f"""
                        create temporary table {_iq(temp)}_dedup as
                        select distinct on ({key}) {', '.join(_iq(c) for c in cols)}
                        from {_iq(temp)}
                        order by {order};
                    """
                    conn.exec_driver_sql(dedup_sql)

                    # 4) INSERT .. ON CONFLICT .. DO UPDATE .. WHERE excluded.updated_at > target.updated_at
                    update_cols = set(plan.exclude_on_update).union(set(plan.conflict_cols))
                    assigns = [
                        f"{_iq(c)} = excluded.{_iq(c)}"
                        for c in cols
                        if c not in update_cols
                    ]
                    conflict = ", ".join(_iq(c) for c in plan.conflict_cols)
                    tgt_qual = f"{_iq(self.schema)}.{_iq(plan.table)}"
                    sql = f"""
                        insert into {tgt_qual} ({', '.join(_iq(c) for c in cols)})
                        select {', '.join(_iq(c) for c in cols)} from {_iq(temp)}_dedup
                        on conflict ({conflict}) do update
                        set {', '.join(assigns)}
                        where excluded.{_iq(plan.updated_at_col)} > { _iq(plan.table) }.{_iq(plan.updated_at_col)};
                    """
                    res = conn.exec_driver_sql(sql)
                    log.info("upserted %d rows into %s.%s", res.rowcount or 0, self.schema, plan.table)

                    # TEMP tables drop automatically at tx end
                    return res.rowcount or 0
            except SQLAlchemyError as exc:
                # Retry on transient SQLSTATEs
                if attempt < self.retries and _should_retry(exc):
                    delay = (self.retry_backoff_ms / 1000.0) * (2 ** attempt)
                    log.warning("transient DB error (sqlstate=%s); retry %d in %.3fs", _get_sqlstate(exc), attempt + 1, delay)
                    time.sleep(delay)
                    attempt += 1
                    continue
                raise


def _get_sqlstate(exc: BaseException) -> str | None:
    # SQLAlchemy DBAPIError carries .orig (psycopg.Error) which has .sqlstate
    cur = exc
    visited = 0
    while cur is not None and visited < 3:
        sqlstate = getattr(cur, "sqlstate", None)
        if sqlstate:
            return sqlstate
        cur = getattr(cur, "orig", None)
        visited += 1
    return None


def _should_retry(exc: BaseException) -> bool:
    sqlstate = _get_sqlstate(exc)
    if not sqlstate:
        return False
    #  transient states
    return sqlstate in {"40001", "40P01", "55P03"}
