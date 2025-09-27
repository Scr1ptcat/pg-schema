from pgschema.core.spec import Column, PrimaryKey, Index, TableSpec, Partitioning

# Example: a minimal 'widgets' table you can rename or extend.
widgets = TableSpec(
    name="widgets",
    columns=(
        Column("id", "text", nullable=False),
        Column("value", "text"),
        Column("updated_at", "timestamp with time zone", default_sql="now()"),
    ),
    primary_key=PrimaryKey(("id",)),
    indexes=(Index("idx_widgets_updated_at", ("updated_at",)),),
    partitioning=Partitioning(kind="range", key="updated_at",
                               ranges=(("2025-01-01","2025-02-01"),),
                               create_default=True),
)

ALL_SPECS = (widgets,)
