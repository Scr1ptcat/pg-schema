from __future__ import annotations

import argparse
import csv
import sys
from importlib import import_module

from sqlalchemy import create_engine

from pgschema.api import ensure_schema, stage_and_merge, build_upsert_plan


def _resolve_specs(spec_ref: str):  #  deduplicate resolution
    try:
        mod = import_module(spec_ref)
        return getattr(mod, "ALL_SPECS")
    except Exception as exc:  # pragma: no cover
        raise SystemExit(f"Unable to resolve --spec {spec_ref!r}: {exc}")


def _split_list(values: list[str]) -> tuple[str, ...]:
    out: list[str] = []
    for v in values:
        out.extend([p for p in (x.strip() for x in v.split(",")) if p])
    return tuple(out)


def app(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="pg-schema", description="Fast Postgres schema guard + COPY merge")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("ensure-schema", help="Ensure schema from specs")
    p1.add_argument("--dsn", required=True, help="SQLAlchemy DSN, e.g. postgresql+psycopg://user:pass@host:5432/db")
    p1.add_argument("--schema", default="public")
    p1.add_argument("--spec", required=True, help="Dotted module path exposing ALL_SPECS")
    p1.add_argument("--advisory-lock-key", type=int, default=88442025)
    p1.add_argument("--statement-timeout-ms", type=int, default=0)

    p2 = sub.add_parser("stage-merge", help="Stage CSV then guarded UPSERT into a table")
    p2.add_argument("--dsn", required=True)
    p2.add_argument("--table", required=True)
    p2.add_argument("--csv", required=True, help="Path to CSV with header matching target columns")
    p2.add_argument("--conflict", required=True, action="append", help="Conflict key column(s). Repeat or comma-separate.")
    p2.add_argument("--updated-at", required=True, dest="updated_at", help="Freshness guard column")
    p2.add_argument("--exclude-on-update", action="append", default=[], help="Columns never updated (ids, ingestion_timestamp).")
    p2.add_argument("--statement-timeout-ms", type=int, default=0, help="SET LOCAL statement_timeout in transaction [ms]. 0 inherits server default.")
    p2.add_argument("--retries", type=int, default=0, help="Retry attempts for transient DB errors (deadlocks, serialization failures).")
    p2.add_argument("--retry-backoff-ms", type=int, default=100, help="Base backoff between retries in milliseconds (exponential).")

    args = parser.parse_args(argv)

    if args.cmd == "ensure-schema":
        specs = _resolve_specs(args.spec)
        ensure_schema(
            args.dsn,
            specs,
            schema=args.schema,
            advisory_lock_key=args.advisory_lock_key,
            statement_timeout_ms=args.statement_timeout_ms,
        )
        print("Schema ensured.")
        return

    if args.cmd == "stage-merge":
        engine = create_engine(args.dsn, future=True)
        with open(args.csv, newline="") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                raise SystemExit("CSV has no header; cannot infer columns.")
            columns = tuple(reader.fieldnames)
            rows: list[dict[str, str]] = [row for row in reader]
        plan = build_upsert_plan(
            table=args.table,
            columns=columns,
            conflict_cols=_split_list(args.conflict),
            updated_at_col=args.updated_at,
            exclude_on_update=_split_list(args.exclude_on_update or []),
        )
        # NOTE: For parity with demo, we pass strings through unchanged.
        # TODO: Add binary COPY + typed staging derived from TableSpec.
        changed = stage_and_merge(
            engine,
            plan,
            rows,
            statement_timeout_ms=args.statement_timeout_ms,
            retries=args.retries,
            retry_backoff_ms=args.retry_backoff_ms,
        )
        print(changed)
        return


if __name__ == "__main__":  # pragma: no cover
    app(sys.argv[1:])
