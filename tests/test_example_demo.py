from __future__ import annotations
import os, importlib, pytest
from pgschema.api import ensure_schema
from examples.specs import ALL_SPECS

@pytest.mark.db
def test_minimal_demo():
    dsn = os.environ.get("PGSCHEMA_TEST_DSN", "postgresql+psycopg://postgres:postgres@localhost:5432/postgres")
    ensure_schema(dsn, ALL_SPECS)

    demo = importlib.import_module("examples.minimal_demo")
    changed = demo.main()
    assert changed > 0
