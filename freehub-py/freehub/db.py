"""Database schema and connection.

The tables mirror the legacy Rails schema exactly (db/schema.rb), so this app can
run directly against the existing MySQL database. SQLite is supported for local
development (see scripts/import_mysql_dump.py).

All datetimes are stored in UTC without timezone info, as Rails did
(config.active_record.default_timezone = :utc).
"""
from sqlalchemy import (
    Boolean, Column, Date, DateTime, Float, Index, Integer, MetaData, String,
    Table, Text, create_engine, event,
)
from sqlalchemy.dialects import sqlite

metadata = MetaData()

# SQLite: store datetimes as 'YYYY-MM-DD HH:MM:SS' (no microseconds) so string
# comparisons in SQL behave like MySQL DATETIME comparisons.
_SQLITE_DT = sqlite.DATETIME(
    storage_format="%(year)04d-%(month)02d-%(day)02d %(hour)02d:%(minute)02d:%(second)02d",
    regexp=r"(\d+)-(\d+)-(\d+) (\d+):(\d+):(\d+)(?:\.\d+)?",
)
DT = DateTime().with_variant(_SQLITE_DT, "sqlite")


def _stamps():
    return [Column("created_at", DT), Column("updated_at", DT)]


def _userstamps():
    return [Column("created_by_id", Integer), Column("updated_by_id", Integer)]


notes = Table(
    "notes", metadata,
    Column("id", Integer, primary_key=True),
    Column("text", Text),
    Column("notable_id", Integer),
    Column("notable_type", String(255)),
    *_userstamps(),
    *_stamps(),
    Index("index_notes_on_notable_type_and_notable_id", "notable_type", "notable_id"),
)

organizations = Table(
    "organizations", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(255)),
    Column("key", String(255), unique=True),
    Column("timezone", String(255)),
    *_stamps(),
    Column("location", String(255)),
)

people = Table(
    "people", metadata,
    Column("id", Integer, primary_key=True),
    Column("first_name", String(255)),
    Column("last_name", String(255)),
    Column("full_name", String(255)),
    Column("street1", String(255)),
    Column("street2", String(255)),
    Column("city", String(255)),
    Column("state", String(255)),
    Column("postal_code", String(255)),
    Column("country", String(255)),
    Column("email", String(255)),
    Column("email_opt_out", Boolean, default=False),
    Column("phone", String(255)),
    Column("staff", Boolean, default=False),
    *_stamps(),
    *_userstamps(),
    Column("organization_id", Integer, index=True),
    Column("yob", Integer),
)

roles = Table(
    "roles", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(40)),
    Column("authorizable_type", String(40)),
    Column("authorizable_id", Integer),
    *_stamps(),
)

roles_users = Table(
    "roles_users", metadata,
    Column("user_id", Integer),
    Column("role_id", Integer),
    *_stamps(),
)

services = Table(
    "services", metadata,
    Column("id", Integer, primary_key=True),
    Column("start_date", Date),
    Column("end_date", Date),
    Column("paid", Boolean, default=False),
    Column("volunteered", Boolean, default=False),
    Column("service_type_id", String(255)),
    Column("person_id", Integer, index=True),
    *_stamps(),
    *_userstamps(),
)

taggings = Table(
    "taggings", metadata,
    Column("id", Integer, primary_key=True),
    Column("tag_id", Integer, index=True),
    Column("taggable_id", Integer),
    Column("tagger_id", Integer),
    Column("tagger_type", String(255)),
    Column("taggable_type", String(255)),
    Column("context", String(255)),
    Column("created_at", DT),
    Index("index_taggings_on_taggable_id_and_taggable_type_and_context",
          "taggable_id", "taggable_type", "context"),
)

tags = Table(
    "tags", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(255)),
)

users = Table(
    "users", metadata,
    Column("id", Integer, primary_key=True),
    Column("login", String(255)),
    Column("email", String(255)),
    Column("name", String(255)),
    Column("crypted_password", String(40)),
    Column("salt", String(40)),
    Column("remember_token", String(255)),
    Column("remember_token_expires_at", DT),
    Column("activation_code", String(40)),
    Column("activated_at", DT),
    Column("reset_code", String(40)),
    *_stamps(),
)

visits = Table(
    "visits", metadata,
    Column("id", Integer, primary_key=True),
    Column("arrived_at", DT, index=True),
    Column("volunteer", Boolean, default=False),
    *_stamps(),
    *_userstamps(),
    Column("person_id", Integer, index=True),
    Column("staff", Boolean),
    Column("member", Boolean),
    Column("start_at", DT),
    Column("end_at", DT),
    Column("duration", Float, default=0.0),
)


def make_engine(url):
    kwargs = {"future": True}
    if url.startswith("mysql"):
        kwargs.update(pool_recycle=3600, pool_pre_ping=True)
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()
    return engine
