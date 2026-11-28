import os
import unittest

from postgres_backend import connect, initialize_schema, table_columns
from app import app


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
            "students",
            "academic_terms",
            "class_groups",
            "subjects",
            "assessment_scores",
            "assessment_entries",
            "student_fees",
            "fee_payments",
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
