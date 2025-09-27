# pgschema

A generic, reusable package for **idempotent PostgreSQL DDL** + **fast COPY→merge upserts**.

- Core uses **SQLAlchemy Core** + **psycopg3 COPY** + **guarded `ON CONFLICT … WHERE`**.
- No domain metadata is baked in. You bring your own `TableSpec` set and (optional) transforms.
- Optional scaffolding: `pg-schema scaffold --out ./my_specs` writes starter `specs.py` and `transforms.py`.

## TL;DR

```bash
pip install -e .

# Scaffold a new spec set
pg-schema scaffold --out ./my_specs

# Edit my_specs/specs.py (define ALL_SPECS)
# Ensure schema
pg-schema ensure-schema --dsn postgresql+psycopg://user:pass@localhost:5432/postgres --spec my_specs.specs

# Bulk merge from CSV (keep strings, no type coercion)
pg-schema stage-merge --dsn postgresql+psycopg://... --table widgets --csv rows.csv \
  --conflict id --updated-at updated_at --exclude-on-update id \
  --statement-timeout-ms 0 --retries 2 --retry-backoff-ms 200
```

See `examples/` for a minimal working spec set (widgets).

## Why this shape?

* **SchemaGuard**: explicit, idempotent PostgreSQL DDL under a single **advisory lock**; adds columns, ensures PK/UNIQUE/FK, indexes, and (optional) RANGE partitions.  
* **CopyStager**: `COPY` → `DISTINCT ON` → `INSERT … ON CONFLICT DO UPDATE WHERE excluded.updated_at > target.updated_at` to avoid **lost updates**.

## Bring-your-own metadata

Define your tables via `pgschema.core.spec.TableSpec` (no ORMs required). Keep business mapping in your transforms module.

Safety notes
- Identifiers are validated and safely double-quoted when necessary; simple lowercase names pass through unquoted.
- COPY/UPSERT path can apply a local `statement_timeout` and retries for transient errors (e.g., deadlocks, serialization failures).
