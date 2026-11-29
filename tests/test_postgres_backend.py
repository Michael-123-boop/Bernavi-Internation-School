import os
import sqlite3
import tempfile
import unittest

from postgres_backend import connect, initialize_schema, table_columns
from app import app, init_db
from migrate_sqlite_to_postgres import migrate


@unittest.skipUnless(
    os.environ.get("DATABASE_URL"),
    "Set DATABASE_URL to run tests that require a PostgreSQL test database.",
)
class PostgresBackendTests(unittest.TestCase):
    def setUp(self):
        database_url = os.environ["DATABASE_URL"]
        self.db = connect(database_url)
        with self.db:
            initialize_schema(self.db)

    def tearDown(self):
        self.db.close()

    def test_schema_contains_all_application_tables(self):
        expected = {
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
            "student_fees",
            "student_fee_items",
            "fee_payments",
            "payment_details",
            "financial_adjustments",
            "school_expenses",
            "attendance_records",
            "attendance_registers",
            "school_announcements",
            "syllabus_coverage",
            "staff_reviews",
            "student_documents",
            "student_guardians",
            "student_movement_history",
        }
        actual = {
            row["table_name"]
            for row in self.db.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = current_schema()
                """
            ).fetchall()
        }
        self.assertTrue(expected.issubset(actual))

    def test_schema_migration_columns_are_present(self):
        self.assertIn("gender", table_columns(self.db, "students"))
        self.assertIn("admission_number_is_temporary", table_columns(self.db, "students"))
        self.assertIn("is_closed", table_columns(self.db, "academic_terms"))
        self.assertIn("end_date", table_columns(self.db, "academic_terms"))


    def test_flask_setup_and_dashboard_use_postgresql(self):
        client = app.test_client()
        setup_page = client.get("/setup")
        self.assertEqual(setup_page.status_code, 200)
        with client.session_transaction() as browser_session:
            csrf_token = browser_session["csrf_token"]

        response = client.post(
            "/setup",
            data={
                "csrf_token": csrf_token,
                "username": "postgresadmin",
                "password": "postgres-test-password-123",
                "password_confirmation": "postgres-test-password-123",
            },
        )
        self.assertEqual(response.status_code, 302)
        dashboard = client.get("/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Bernavi", dashboard.data)


    def test_sqlite_to_postgres_migration_preserves_existing_records(self):
        database_url = os.environ["DATABASE_URL"]
        migration_url = os.environ["MIGRATION_DATABASE_URL"]
        previous_database_url = app.config.get("DATABASE_URL")
        previous_database_path = app.config["DATABASE"]
        os.environ.pop("DATABASE_URL", None)

        try:
            with tempfile.TemporaryDirectory() as folder:
                sqlite_path = os.path.join(folder, "source.sqlite3")
                app.config["DATABASE_URL"] = None
                app.config["DATABASE"] = sqlite_path
                init_db()

                with sqlite3.connect(sqlite_path) as source:
                    source.execute(
                        """
                        INSERT INTO administrators (username, password_hash, created_at)
                        VALUES (?, ?, ?)
                        """,
                        ("migratedadmin", "test-password-hash", "2026-01-01"),
                    )
                    source.execute(
                        """
                        INSERT INTO students (
                            admission_number, first_name, last_name, grade_level, stream,
                            guardian_name, guardian_phone, guardian_email, enrollment_date,
                            gender, admission_number_is_temporary, archived_at, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "BIS-MIG-001", "Ama", "Mensah", "JHS 1", "A",
                            "Kofi Mensah", "0200000000", "", "2026-01-01",
                            "", 0, None, "2026-01-01", "2026-01-01",
                        ),
                    )

                copied = migrate(sqlite_path, migration_url)
                self.assertEqual(copied["administrators"], 1)
                self.assertEqual(copied["students"], 1)

                with connect(migration_url) as migrated_db:
                    administrator = migrated_db.execute(
                        "SELECT username FROM administrators WHERE username = ?",
                        ("migratedadmin",),
                    ).fetchone()
                    student = migrated_db.execute(
                        "SELECT admission_number, first_name FROM students WHERE admission_number = ?",
                        ("BIS-MIG-001",),
                    ).fetchone()
                    self.assertEqual(administrator["username"], "migratedadmin")
                    self.assertEqual(student["first_name"], "Ama")
        finally:
            app.config["DATABASE_URL"] = previous_database_url
            app.config["DATABASE"] = previous_database_path
            os.environ["DATABASE_URL"] = database_url

    def test_sqlite_insert_ignore_and_qmark_translation(self):
        with self.db:
            self.db.execute(
                """
                INSERT OR IGNORE INTO class_groups (grade_level, stream, created_at)
                VALUES (?, ?, ?)
                """,
                ("JHS 1", "CI", "2026-01-01"),
            )
            self.db.execute(
                """
                INSERT OR IGNORE INTO class_groups (grade_level, stream, created_at)
                VALUES (?, ?, ?)
                """,
                ("JHS 1", "CI", "2026-01-02"),
            )
        count = self.db.execute(
            "SELECT COUNT(*) AS total FROM class_groups WHERE grade_level = ? AND stream = ?",
            ("JHS 1", "CI"),
        ).fetchone()["total"]
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
