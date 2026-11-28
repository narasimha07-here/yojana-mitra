import json

from sqlalchemy import JSON, Column, MetaData, String, Table, create_engine, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine, make_url

from .config import ROOT

metadata = MetaData()
schemes = Table(
    "schemes",
    metadata,
    Column("slug", String(80), primary_key=True),
    Column("record", JSON, nullable=False),
)


def open_database(url: str) -> Engine:
    backend = make_url(url).get_backend_name()
    if backend not in {"sqlite", "postgresql"}:
        raise ValueError("DATABASE_URL must use PostgreSQL or SQLite.")
    args = {"connect_timeout": 3} if backend == "postgresql" else {}
    return create_engine(url, pool_pre_ping=True, connect_args=args)


def initialize_catalogue(engine: Engine) -> None:
    seed = ROOT / "database" / "schemes.json"
    records = json.loads(seed.read_text(encoding="utf-8"))
    insert = postgres_insert if engine.dialect.name == "postgresql" else sqlite_insert

    with engine.begin() as connection:
        metadata.create_all(connection)
        existing = dict(connection.execute(select(schemes.c.slug, schemes.c.record)).all())
        for scheme in records:
            old = existing.get(scheme["slug"])
            if old is None:
                statement = insert(schemes).values(slug=scheme["slug"], record=scheme)
                connection.execute(statement.on_conflict_do_nothing(index_elements=["slug"]))
            elif scheme.get("seed_version", 0) > (old.get("seed_version", 0) if isinstance(old, dict) else 0):
                # Bump "seed_version" in schemes.json to push an edited seed record to the database.
                connection.execute(update(schemes).where(schemes.c.slug == scheme["slug"]).values(record=scheme))


def all_schemes(engine: Engine) -> list[dict]:
    with engine.connect() as connection:
        return connection.execute(select(schemes.c.record).order_by(schemes.c.slug)).scalars().all()


def find_scheme(engine: Engine, slug: str) -> dict | None:
    query = select(schemes.c.record).where(schemes.c.slug == slug)
    with engine.connect() as connection:
        return connection.execute(query).scalar_one_or_none()