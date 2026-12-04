from sqlalchemy.sql.schema import SchemaItem

# Advisory locks are scoped to one database, so one key serves every database.
MIGRATION_LOCK_KEY = 4_815_162_342

# Objects Alembic cannot reflect faithfully (e.g. expression indexes with COLLATE);
# their revisions write them by hand and autogenerate leaves them alone.
_HAND_WRITTEN_INDEXES: frozenset[str] = frozenset()


def include_object(
    object_: SchemaItem,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: SchemaItem | None,
) -> bool:
    """Tell autogenerate whether to compare a schema object: every one except the hand-written indexes."""
    return not (type_ == 'index' and name in _HAND_WRITTEN_INDEXES)
