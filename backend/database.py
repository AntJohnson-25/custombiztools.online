"""
Database engine + session management.
Uses SQLite. DB file lives alongside the app so PyInstaller builds
can locate it relative to the executable (see get_app_dir()).
"""
import os
import sys
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base


def get_app_dir() -> str:
    """
    Returns a writable directory for app data.
    - When frozen by PyInstaller, sys.executable points at the .exe,
      so we store data next to it (or in %APPDATA% - see note below).
    - When running from source (dev/testing), use the project folder.
    """
    if getattr(sys, "frozen", False):
        # Running as a PyInstaller-built exe.
        # NOTE: if the exe is installed to Program Files, this folder
        # may not be writable. For production, prefer:
        #   os.path.join(os.environ["APPDATA"], "SentimentInsights")
        # Left as-is here so dev/test behavior is predictable; swap in
        # the APPDATA path when you package the installer.
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(base, "data")
    os.makedirs(data_dir, exist_ok=True)
    return data_dir


DB_PATH = os.path.join(get_app_dir(), "sentiment.db")
DATABASE_URL = f"sqlite:///{DB_PATH}"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},  # needed for FastAPI + bg threads
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# --------------------------------------------------------------- migrations --
# create_all() only creates missing *tables* — it will not add a column to a
# table that already exists. Installs with an existing sentiment.db would
# otherwise break on any new field. No Alembic here; this app ships as a
# single local binary, so additive ALTERs at startup are the right weight.

_COLUMN_ADDITIONS = {
    "questions": {
        "is_required": "BOOLEAN DEFAULT 0",
        "is_archived": "BOOLEAN DEFAULT 0",
    },
}


def run_migrations():
    """Adds any columns the models expect but the database lacks."""
    added = []
    with engine.connect() as conn:
        for table, columns in _COLUMN_ADDITIONS.items():
            found = conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
            if not found:
                continue  # table not created yet; create_all will handle it
            existing = {row[1] for row in found}
            for name, ddl in columns.items():
                if name not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
                    added.append(f"{table}.{name}")
        conn.commit()
    return added