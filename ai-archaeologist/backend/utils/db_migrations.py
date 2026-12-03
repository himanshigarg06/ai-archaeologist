"""
utils/db_migrations.py — Safe Database Schema Migrations
==========================================================
Purpose:
    SQLAlchemy's db.create_all() creates NEW tables that don't exist yet,
    but it does NOT alter existing tables — if you add a column to a model
    class, the column is NOT added to an already-created SQLite table.

    This module provides a lightweight migration mechanism that checks for
    missing columns in existing tables and adds them safely using
    ALTER TABLE … ADD COLUMN.

    This avoids the complexity of a full migration tool like Alembic,
    which is overkill for Phase 1.

How it works:
    1. We define the expected columns for each table that may need updates.
    2. At app startup (after db.create_all()), we call run_migrations().
    3. For each table, we compare the actual columns (via PRAGMA table_info)
       with the expected columns.
    4. Any missing columns are added with ALTER TABLE.
    5. Only nullable columns (or columns with defaults) can be added safely
       to existing tables in SQLite — we enforce this.

Student note — why not Alembic?
    Alembic is the standard migration tool for SQLAlchemy, but it requires
    its own configuration, revision files, and migration commands.
    For a student project with a simple schema, this PRAGMA-based approach
    is easier to understand and maintain.  When the project grows, switching
    to Alembic would be recommended.
"""

import logging
import sqlite3

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Column definitions for tables that may need migration
# ---------------------------------------------------------------------------
# Format: table_name -> [(column_name, sql_type, default_value_or_None)]
# Only add columns here when you extend a model that already exists in
# deployed databases.  New tables are handled by db.create_all().

MIGRATIONS = {
    "contributors": [
        ("github_id",        "INTEGER",      None),
        ("avatar_url",       "VARCHAR(512)", None),
        ("profile_url",      "VARCHAR(512)", None),
        ("contributor_type", "VARCHAR(50)",  None),
    ],
    "issues": [
        ("github_id",        "INTEGER",      None),
        ("body",             "TEXT",         None),
        ("labels_json",      "TEXT",         None),
        ("url",              "VARCHAR(512)", None),
    ],
}


def _get_existing_columns(db_engine, table_name: str) -> set[str]:
    """
    Return the set of column names that already exist in a table.

    Uses SQLite's PRAGMA table_info, which returns a row per column:
        (cid, name, type, notnull, dflt_value, pk)

    Returns an empty set if the table does not exist.
    """
    try:
        with db_engine.connect() as conn:
            result = conn.exec_driver_sql(f"PRAGMA table_info({table_name})")
            return {row[1] for row in result}
    except Exception:
        logger.debug("Could not read schema for table '%s'.", table_name)
        return set()


def run_migrations(db_instance):
    """
    Check all tables listed in MIGRATIONS and add any missing columns.

    Args:
        db_instance: The Flask-SQLAlchemy db object (after init_app).

    This function is safe to call multiple times — it only adds columns
    that are genuinely missing.  It logs every change it makes.
    """
    engine = db_instance.engine

    # Quick check: is this actually a SQLite database?
    # This migration mechanism is SQLite-specific (PRAGMA).
    url_str = str(engine.url)
    if "sqlite" not in url_str:
        logger.info("Skipping SQLite migrations (database is not SQLite).")
        return

    changes_made = 0

    for table_name, columns in MIGRATIONS.items():
        existing = _get_existing_columns(engine, table_name)

        if not existing:
            # Table doesn't exist yet — db.create_all() will handle it.
            logger.debug(
                "Table '%s' does not exist yet; skipping migration.",
                table_name,
            )
            continue

        for col_name, col_type, default in columns:
            if col_name in existing:
                continue

            # Build the ALTER TABLE statement
            sql = f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"
            if default is not None:
                sql += f" DEFAULT {default}"

            try:
                with engine.connect() as conn:
                    conn.exec_driver_sql(sql)
                    conn.commit()
                logger.info(
                    "Migration: added column '%s' (%s) to table '%s'.",
                    col_name,
                    col_type,
                    table_name,
                )
                changes_made += 1
            except Exception:
                logger.exception(
                    "Migration FAILED: could not add column '%s' to '%s'.",
                    col_name,
                    table_name,
                )

    if changes_made:
        logger.info("Database migration complete: %d column(s) added.", changes_made)
    else:
        logger.debug("Database migration: no changes needed.")
