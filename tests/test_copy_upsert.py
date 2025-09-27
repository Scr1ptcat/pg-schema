from __future__ import annotations
import os, pytest
from sqlalchemy import create_engine
from pgschema.api import ensure_schema, stage_and_merge, build_upsert_plan
from pgschema.core.spec import Column, PrimaryKey, Index, TableSpec, Partitioning

@pytest.mark.db
def test_copy_upsert_guard_generic():
    dsn = os.environ.get("PGSCHEMA_TEST_DSN", "postgresql+psycopg://postgres:postgres@localhost:5432/postgres")
    engine = create_engine(dsn, future=True)

    widgets = TableSpec(
        name="widgets",
        columns=(
            Column("id","text", nullable=False),
            Column("value","text"),
            Column("updated_at","timestamp with time zone", default_sql="now()"),
        ),
        primary_key=PrimaryKey(("id",)),
        indexes=(Index("idx_widgets_updated_at", ("updated_at",)),),
    )
    ensure_schema(dsn, (widgets,))

    plan = build_upsert_plan(
        table="widgets",
        columns=("id","value","updated_at"),
        conflict_cols=("id",),
        updated_at_col="updated_at",
        exclude_on_update=("id",),
    )

    changed1 = stage_and_merge(engine, plan, [
        {"id":"w1","value":"A","updated_at":"2025-02-20T12:00:00Z"},
    ])
    assert changed1 >= 1

    changed2 = stage_and_merge(engine, plan, [
        {"id":"w1","value":"A-older","updated_at":"2025-02-19T12:00:00Z"},
    ])
    assert changed2 == 0

    changed3 = stage_and_merge(engine, plan, [
        {"id":"w1","value":"A-newer","updated_at":"2025-02-21T12:00:00Z"},
    ])
    assert changed3 >= 1
