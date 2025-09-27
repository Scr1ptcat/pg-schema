from __future__ import annotations
from sqlalchemy import create_engine
from pgschema.api import ensure_schema, stage_and_merge, build_upsert_plan
from examples.specs import ALL_SPECS

def main() -> int:
    dsn = "postgresql+psycopg://postgres:postgres@localhost:5432/postgres"
    engine = create_engine(dsn, future=True)

    ensure_schema(dsn, ALL_SPECS, schema="public")

    plan = build_upsert_plan(
        table="widgets",
        columns=("id","value","updated_at"),
        conflict_cols=("id",),
        updated_at_col="updated_at",
        exclude_on_update=("id",),
    )

    rows = [
        {"id":"w1","value":"alpha","updated_at":"2025-02-20T12:00:00Z"},
        {"id":"w1","value":"alpha+", "updated_at":"2025-02-21T12:00:00Z"},
    ]

    changed = stage_and_merge(engine, plan, rows, schema="public")
    print(f"Upserted rows: {changed}")
    return int(changed)

if __name__ == "__main__":
    raise SystemExit(main())
