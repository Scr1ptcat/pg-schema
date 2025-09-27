from __future__ import annotations
import os, pytest
from sqlalchemy import create_engine
from pgschema.api import ensure_schema
from pgschema.core.spec import Column, PrimaryKey, Index, TableSpec, Partitioning

@pytest.mark.db
def test_guard_idempotent_generic():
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
        partitioning=Partitioning(kind="range", key="updated_at", ranges=(("2025-01-01","2025-02-01"),), create_default=True),
    )

    ensure_schema(dsn, (widgets,))

    with engine.begin() as conn:
        idx1 = conn.exec_driver_sql(
            "select count(*) from pg_indexes where schemaname=%s and tablename=%s",
            ("public","widgets"),
        ).scalar_one()
        part1 = conn.exec_driver_sql(
            '''select count(*) from pg_inherits i
               join pg_class c on c.oid=i.inhrelid
               join pg_class p on p.oid=i.inhparent
               join pg_namespace n on n.oid=p.relnamespace
               where n.nspname=%s and p.relname=%s''',
            ("public","widgets"),
        ).scalar_one()

    ensure_schema(dsn, (widgets,))

    with engine.begin() as conn:
        idx2 = conn.exec_driver_sql(
            "select count(*) from pg_indexes where schemaname=%s and tablename=%s",
            ("public","widgets"),
        ).scalar_one()
        part2 = conn.exec_driver_sql(
            '''select count(*) from pg_inherits i
               join pg_class c on c.oid=i.inhrelid
               join pg_class p on p.oid=i.inhparent
               join pg_namespace n on n.oid=p.relnamespace
               where n.nspname=%s and p.relname=%s''',
            ("public","widgets"),
        ).scalar_one()

    assert idx2 == idx1
    assert part2 == part1
