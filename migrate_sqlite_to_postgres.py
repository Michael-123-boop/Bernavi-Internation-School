"""Copy a Bernavi SQLite database into an empty PostgreSQL database.

Set DATABASE_URL in the environment, then run:
    python migrate_sqlite_to_postgres.py --sqlite "C:\\path\\to\\bernavi.sqlite3"

The script never deletes or modifies the SQLite source database.
"""

import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from postgres_backend import connect, initialize_schema, table_columns


TABLES_IN_FOREIGN_KEY_ORDER = (
    "administrators",
    "roles",
    "permissions",
    "users",
    "user_roles",
    "role_permissions",
    "staff",
    "students",
    "academic_terms",
    "class_groups",
    "subjects",
    "teacher_assignments",
    "assessment_scores",
    "assessment_entries",
    "result_submissions",
    "result_audit_events",
    "notifications",
    "student_fees",
    "student_fee_items",
    "fee_payments",
)
OPTIONAL_TABLES = frozenset(
    (
        "roles",
        "permissions",
        "users",
        "user_roles",
        "role_permissions",
        "staff",
        "teacher_assignments",
        "result_submissions",
        "result_audit_events",
        "notifications",
        "student_fee_items",
    )
)
SERIAL_TABLES = (
    "administrators",
    "roles",
    "permissions",
    "users",
    "staff",
    "students",
    "academic_terms",
    "class_groups",
    "subjects",
    "teacher_assignments",
    "assessment_scores",
    "assessment_entries",
    "result_submissions",
    "result_audit_events",
    "notifications",
    "student_fees",
    "student_fee_items",
    "fee_payments",
)
ORDER_COLUMNS = {
    "user_roles": ("user_id", "role_id"),
    "role_permissions": ("role_id", "permission_id"),
}


def migrate(sqlite_path, database_url):
    source_path = Path(sqlite_path)
    if not source_path.is_file():
        raise FileNotFoundError(f"SQLite database not found: {source_path}")

    with closing(sqlite3.connect(str(source_path))) as source:
        source.row_factory = sqlite3.Row
        integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")
        foreign_key_issues = source.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_key_issues:
            raise RuntimeError(
                f"SQLite database has {len(foreign_key_issues)} foreign-key violations; "
                "resolve them before migrating."
            )
        with closing(connect(database_url)) as target:
            with target:
                initialize_schema(target)

                for table in TABLES_IN_FOREIGN_KEY_ORDER:
                    existing = target.execute(
                        f"SELECT COUNT(*) AS total FROM {table}"
                    ).fetchone()["total"]
                    if existing:
                        raise RuntimeError(
                            f"Target table '{table}' already contains {existing} rows. "
                            "Use a fresh, empty PostgreSQL database to avoid mixing records."
                        )

                copied_counts = {}
                source_tables = {
                    row["name"]
                    for row in source.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall()
                }
                for table in TABLES_IN_FOREIGN_KEY_ORDER:
                    if table not in source_tables:
                        if table in OPTIONAL_TABLES:
                            copied_counts[table] = 0
                            continue
                        raise RuntimeError(
                            f"The SQLite database is missing the required table '{table}'."
                        )

                    source_columns = [
                        row["name"]
                        for row in source.execute(f"PRAGMA table_info({table})").fetchall()
                    ]
                    destination_columns = table_columns(target, table)
                    columns = [name for name in source_columns if name in destination_columns]
                    if table in SERIAL_TABLES and "id" not in columns:
                        raise RuntimeError(f"Table '{table}' has no compatible id column.")

                    order_columns = ORDER_COLUMNS.get(table, ("id",))
                    rows = source.execute(
                        f"SELECT {', '.join(columns)} FROM {table} "
                        f"ORDER BY {', '.join(order_columns)}"
                    ).fetchall()
                    if rows:
                        column_sql = ", ".join(columns)
                        placeholders = ", ".join("?" for _ in columns)
                        target.executemany(
                            f"INSERT INTO {table} ({column_sql}) VALUES ({placeholders})",
                            [tuple(row[column] for column in columns) for row in rows],
                        )
                    copied_counts[table] = len(rows)

                for table in SERIAL_TABLES:
                    target.execute(
                        f"""
                        SELECT setval(
                            pg_get_serial_sequence('{table}', 'id'),
                            COALESCE(MAX(id), 1),
                            MAX(id) IS NOT NULL
                        )
                        FROM {table}
                        """
                    )

                for table, copied in copied_counts.items():
                    actual = target.execute(
                        f"SELECT COUNT(*) AS total FROM {table}"
                    ).fetchone()["total"]
                    if actual != copied:
                        raise RuntimeError(
                            f"Verification failed for '{table}': copied {copied}, found {actual}."
                        )

    return copied_counts


def main():
    parser = argparse.ArgumentParser(description="Migrate Bernavi SQLite data to PostgreSQL.")
    parser.add_argument("--sqlite", required=True, help="Path to the SQLite database backup.")
    args = parser.parse_args()

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("Set DATABASE_URL to the PostgreSQL connection URL before running this script.")

    counts = migrate(args.sqlite, database_url)
    print("Migration completed. The SQLite source file was not changed.")
    for table, count in counts.items():
        print(f"{table}: {count} rows copied and verified.")


if __name__ == "__main__":
    main()
