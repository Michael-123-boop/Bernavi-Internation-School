import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from io import BytesIO

from werkzeug.security import generate_password_hash

_TEST_BOOTSTRAP_DIRECTORY = tempfile.TemporaryDirectory()
os.environ["BERNAVI_DATABASE_PATH"] = os.path.join(
    _TEST_BOOTSTRAP_DIRECTORY.name, "bootstrap.sqlite3"
)

from app import app, build_class_report, init_db, teacher_remark_for_average


class StudentManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database = app.config["DATABASE"]
        self.original_upload_directory = app.config["STUDENT_UPLOAD_DIRECTORY"]
        app.config.update(
            DATABASE=os.path.join(self.temp_dir.name, "test.sqlite3"),
            STUDENT_UPLOAD_DIRECTORY=os.path.join(self.temp_dir.name, "student_uploads"),
            TESTING=True,
        )
        init_db()
        self.client = app.test_client()

    def tearDown(self):
        app.config["DATABASE"] = self.original_database
        app.config["STUDENT_UPLOAD_DIRECTORY"] = self.original_upload_directory
        app.config["TESTING"] = False
        self.temp_dir.cleanup()

    def csrf_token(self):
        with self.client.session_transaction() as browser_session:
            return browser_session["csrf_token"]

    def create_admin(self):
        self.client.get("/setup")
        response = self.client.post(
            "/setup",
            data={
                "csrf_token": self.csrf_token(),
                "username": "schooladmin",
                "password": "a-strong-password-123",
                "password_confirmation": "a-strong-password-123",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")
        self.client.get("/")

    def create_role_user(self, username, password, role_code):
        created_at = "2026-01-01T00:00:00+00:00"
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            role_id = db.execute(
                "SELECT id FROM roles WHERE code = ?", (role_code,)
            ).fetchone()[0]
            cursor = db.execute(
                """
                INSERT INTO users (
                    username, password_hash, is_active, created_at, updated_at
                ) VALUES (?, ?, 1, ?, ?)
                """,
                (
                    username,
                    generate_password_hash(password),
                    created_at,
                    created_at,
                ),
            )
            user_id = cursor.lastrowid
            db.execute(
                """
                INSERT INTO user_roles (user_id, role_id, created_at)
                VALUES (?, ?, ?)
                """,
                (user_id, role_id, created_at),
            )
            db.commit()
        return user_id

    def student_details(self, **overrides):
        details = {
            "admission_number": "BIS-2026-001",
            "first_name": "Ama",
            "last_name": "Mensah",
            "grade_level": "JHS 1",
            "stream": "A",
            "guardian_name": "Kofi Mensah",
            "guardian_phone": "+233 20 000 0000",
            "guardian_email": "",
            "enrollment_date": "2026-09-01",
        }
        details.update(overrides)
        return details

    def enroll_student(self, **overrides):
        response = self.client.post(
            "/students/new",
            data={
                "csrf_token": self.csrf_token(),
                **self.student_details(**overrides),
            },
        )
        self.assertEqual(response.status_code, 302)

    def add_term(self, name, role):
        response = self.client.post(
            "/academics",
            data={
                "csrf_token": self.csrf_token(),
                "action": "create_term",
                "academic_year": "2026-2027",
                "term_name": name,
                "role": role,
            },
        )
        self.assertEqual(response.status_code, 302)

    def add_subject(self, grade="JHS 1", stream="A", name="Mathematics"):
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            if db.execute(
                """
                SELECT 1 FROM subjects
                WHERE grade_level = ? AND stream = ? AND name = ?
                """,
                (grade, stream, name),
            ).fetchone():
                return
        response = self.client.post(
            "/academics",
            data={
                "csrf_token": self.csrf_token(),
                "action": "create_subject",
                "grade_level": grade,
                "stream": stream,
                "subject_name": name,
            },
        )
        self.assertEqual(response.status_code, 302)

    def test_setup_creates_the_first_administrator_and_restricts_dashboard(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/setup", response.headers["Location"])

        response = self.client.post(
            "/setup",
            data={
                "csrf_token": self.csrf_token(),
                "username": "schooladmin",
                "password": "short",
                "password_confirmation": "short",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Choose a password with at least 12 characters", response.data)

        self.create_admin()
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            account = db.execute(
                """
                SELECT users.username, roles.code
                FROM users
                JOIN user_roles ON user_roles.user_id = users.id
                JOIN roles ON roles.id = user_roles.role_id
                WHERE users.username = ?
                """,
                ("schooladmin",),
            ).fetchone()
        self.assertEqual(account, ("schooladmin", "administrator"))

        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Administrator dashboard", response.data)
        self.assertIn(b"All students", self.client.get("/students").data)

        response = self.client.get("/setup")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")

    def test_existing_administrator_is_migrated_without_changing_password_hash(self):
        created_at = "2026-01-01T00:00:00+00:00"
        password_hash = generate_password_hash("legacy-password-for-test")
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.execute(
                """
                INSERT INTO administrators (id, username, password_hash, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (23, "legacyadmin", password_hash, created_at),
            )
            db.commit()

        init_db()

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            migrated = db.execute(
                """
                SELECT users.id, users.password_hash, users.is_active, roles.code
                FROM users
                JOIN user_roles ON user_roles.user_id = users.id
                JOIN roles ON roles.id = user_roles.role_id
                WHERE users.username = ?
                """,
                ("legacyadmin",),
            ).fetchone()
        self.assertEqual(migrated, (23, password_hash, 1, "administrator"))

    def test_accountant_dashboard_and_permissions_limit_existing_routes(self):
        self.create_admin()
        with self.client.session_transaction() as browser_session:
            administrator_id = browser_session["user_id"]
            browser_session["administrator_id"] = administrator_id
            browser_session.pop("user_id")
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as browser_session:
            self.assertEqual(browser_session["user_id"], administrator_id)
            self.assertNotIn("administrator_id", browser_session)

        self.client.post(
            "/logout",
            data={"csrf_token": self.csrf_token()},
        )
        self.create_role_user("feeaccountant", "accountant-test-password", "accountant")
        self.client.get("/login")
        response = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "feeaccountant",
                "password": "accountant-test-password",
            },
        )
        self.assertEqual(response.status_code, 302)

        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Accountant dashboard", response.data)
        self.assertEqual(self.client.get("/fees").status_code, 200)
        self.assertEqual(self.client.get("/students/new").status_code, 403)
        self.assertEqual(self.client.get("/reports").status_code, 403)

    def test_management_roles_receive_distinct_dashboard_content(self):
        self.create_admin()
        role_users = {
            "proprietor": self.create_role_user(
                "owner", "proprietor-test-password", "proprietor"
            ),
            "accountant": self.create_role_user(
                "bursar", "accountant-test-password", "accountant"
            ),
            "secretary": self.create_role_user(
                "secretary", "secretary-test-password", "secretary"
            ),
            "headteacher": self.create_role_user(
                "principal", "headteacher-test-password", "headteacher"
            ),
        }
        expected_titles = {
            "proprietor": b"Proprietor dashboard",
            "accountant": b"Accountant dashboard",
            "secretary": b"Secretary dashboard",
            "headteacher": b"Headteacher dashboard",
        }
        for role_code, user_id in role_users.items():
            with self.client.session_transaction() as browser_session:
                browser_session["user_id"] = user_id
            response = self.client.get("/")
            self.assertEqual(response.status_code, 200, role_code)
            self.assertIn(expected_titles[role_code], response.data, role_code)

        with self.client.session_transaction() as browser_session:
            administrator_id = self.create_role_user(
                "adminbackup", "administrator-test-password", "administrator"
            )
            browser_session["user_id"] = administrator_id
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Administrator dashboard", response.data)

    def test_inactive_user_cannot_sign_in(self):
        self.create_admin()
        self.client.post(
            "/logout",
            data={"csrf_token": self.csrf_token()},
        )
        user_id = self.create_role_user(
            "disabledaccountant", "accountant-test-password", "accountant"
        )
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.execute("UPDATE users SET is_active = 0 WHERE id = ?", (user_id,))
            db.commit()
        self.client.get("/login")
        response = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "disabledaccountant",
                "password": "accountant-test-password",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"username or password was not recognized", response.data)

    def test_seven_school_roles_have_separate_permission_boundaries(self):
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            roles = {
                code
                for (code,) in db.execute("SELECT code FROM roles").fetchall()
            }
            permissions_by_role = {
                role_code: {
                    permission_code
                    for (permission_code,) in db.execute(
                        """
                        SELECT permissions.code
                        FROM permissions
                        JOIN role_permissions
                            ON role_permissions.permission_id = permissions.id
                        JOIN roles ON roles.id = role_permissions.role_id
                        WHERE roles.code = ?
                        """,
                        (role_code,),
                    ).fetchall()
                }
                for role_code in roles
            }

        self.assertEqual(
            roles,
            {
                "proprietor",
                "administrator",
                "accountant",
                "secretary",
                "headteacher",
                "class_teacher",
                "subject_teacher",
            },
        )
        self.assertIn(
            "approvals.major_finance", permissions_by_role["proprietor"]
        )
        self.assertIn("finance.report", permissions_by_role["proprietor"])
        self.assertNotIn(
            "finance.record_payment", permissions_by_role["proprietor"]
        )
        self.assertIn("finance.record_payment", permissions_by_role["accountant"])
        self.assertNotIn("results.approve", permissions_by_role["accountant"])
        self.assertNotIn("attendance.submit_assigned", permissions_by_role["accountant"])
        self.assertNotIn("finance.record_payment", permissions_by_role["secretary"])
        self.assertNotIn("results.approve", permissions_by_role["secretary"])
        self.assertIn("results.approve", permissions_by_role["headteacher"])
        self.assertIn("results.publish", permissions_by_role["headteacher"])
        self.assertNotIn("finance.record_payment", permissions_by_role["headteacher"])
        self.assertIn(
            "attendance.submit_assigned",
            permissions_by_role["class_teacher"],
        )
        self.assertIn(
            "results.comment_assigned",
            permissions_by_role["class_teacher"],
        )
        self.assertIn(
            "assessments.submit_assigned",
            permissions_by_role["subject_teacher"],
        )
        self.assertNotIn(
            "assessments.manage",
            permissions_by_role["subject_teacher"],
        )
        self.assertIn(
            "results.submit_assigned",
            permissions_by_role["subject_teacher"],
        )
        self.assertNotIn("results.publish", permissions_by_role["subject_teacher"])
        self.assertNotIn("parent_guardian", roles)

    def test_legacy_teacher_role_is_upgraded_to_subject_teacher(self):
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.execute(
                """
                UPDATE roles
                SET code = 'teacher', name = 'Teacher'
                WHERE code = 'subject_teacher'
                """
            )
            db.commit()

        init_db()

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            role = db.execute(
                "SELECT code, name FROM roles WHERE code = 'subject_teacher'"
            ).fetchone()
        self.assertEqual(role, ("subject_teacher", "Subject Teacher"))

    def test_admin_creates_staff_account_and_teacher_only_sees_assigned_subjects(self):
        self.create_admin()
        self.add_term("Term 1", "current")
        self.enroll_student(
            admission_number="BIS-TEACH-A",
            first_name="Ama",
            grade_level="JHS 1",
            stream="A",
        )
        self.enroll_student(
            admission_number="BIS-TEACH-B",
            first_name="Kojo",
            grade_level="JHS 1",
            stream="B",
        )

        response = self.client.post(
            "/staff",
            data={
                "csrf_token": self.csrf_token(),
                "action": "create_staff",
                "username": "subjectteacher",
                "password": "subject-teacher-password",
                "staff_number": "ST-001",
                "first_name": "Sana",
                "last_name": "Teacher",
                "job_title": "Mathematics Teacher",
                "staff_type": "teaching",
                "phone": "",
                "email": "",
                "role_codes": ["subject_teacher"],
            },
        )
        self.assertEqual(response.status_code, 302)

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.row_factory = sqlite3.Row
            staff = db.execute(
                """
                SELECT staff.id, users.id AS user_id
                FROM staff JOIN users ON users.id = staff.user_id
                WHERE users.username = ?
                """,
                ("subjectteacher",),
            ).fetchone()
            class_a = db.execute(
                """
                SELECT id FROM class_groups
                WHERE grade_level = 'JHS 1' AND stream = 'A'
                """
            ).fetchone()["id"]
            class_b = db.execute(
                """
                SELECT id FROM class_groups
                WHERE grade_level = 'JHS 1' AND stream = 'B'
                """
            ).fetchone()["id"]
            mathematics = db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'JHS 1' AND stream = 'A' AND name = 'Mathematics'
                """
            ).fetchone()["id"]

        response = self.client.post(
            "/staff",
            data={
                "csrf_token": self.csrf_token(),
                "action": "assign_teacher",
                "staff_id": staff["id"],
                "class_group_id": class_a,
                "subject_id": mathematics,
                "assignment_role": "subject_teacher",
                "academic_year": "2026-2027",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"TEACHER LOGIN ACTIVATED", response.data)
        temporary_password = re.search(
            rb'data-credential="password"><code>([^<]+)</code>', response.data
        ).group(1).decode()
        staff_page = self.client.get("/staff")
        self.assertEqual(staff_page.status_code, 200)
        self.assertIn(b"Staff & teacher assignments", staff_page.data)
        self.assertIn(b"Mathematics Teacher", staff_page.data)

        with self.client.session_transaction() as browser_session:
            admin_user_id = browser_session["user_id"]
        response = self.client.post(
            "/logout",
            data={"csrf_token": self.csrf_token()},
        )
        self.assertEqual(response.status_code, 302)
        self.client.get("/login")
        response = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "subjectteacher",
                "password": temporary_password,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/change-password")
        self.assertNotEqual(staff["user_id"], admin_user_id)
        self.assertEqual(self.client.get("/change-password").status_code, 200)
        response = self.client.post(
            "/change-password",
            data={
                "csrf_token": self.csrf_token(),
                "current_password": temporary_password,
                "new_password": "new-subject-teacher-password",
                "password_confirmation": "new-subject-teacher-password",
            },
        )
        self.assertEqual(response.status_code, 302)

        response = self.client.get("/my-classes")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"JHS 1", response.data)
        self.assertIn(b"Mathematics", response.data)
        self.assertNotIn(b"JHS 1 \xc2\xb7 B", response.data)

        roster = self.client.get(
            f"/my-classes/{class_a}?academic_year=2026-2027"
        )
        self.assertEqual(roster.status_code, 200)
        self.assertIn(b"Ama", roster.data)
        self.assertIn(b"Mathematics", roster.data)
        self.assertNotIn(b"English", roster.data)
        self.assertEqual(
            self.client.get(
                f"/my-classes/{class_b}?academic_year=2026-2027"
            ).status_code,
            404,
        )

    def test_staff_login_is_generated_once_and_requires_first_login_password_change(self):
        self.create_admin()
        self.add_term("Term 1", "current")
        self.enroll_student(
            admission_number="BIS-TEACH-AUTO",
            first_name="Amina",
            grade_level="JHS 1",
            stream="A",
        )
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            class_group_id = db.execute(
                """
                SELECT id FROM class_groups
                WHERE grade_level = 'JHS 1' AND stream = 'A'
                """
            ).fetchone()[0]
            subject_id = db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'JHS 1' AND stream = 'A' AND name = 'Mathematics'
                """
            ).fetchone()[0]
            academic_year = db.execute(
                "SELECT academic_year FROM academic_terms WHERE name = 'Term 1'"
            ).fetchone()[0]

        response = self.client.post(
            "/staff",
            data={
                "csrf_token": self.csrf_token(),
                "action": "create_staff",
                "staff_number": "ST-300",
                "first_name": "Amina",
                "last_name": "Teacher",
                "job_title": "Class and Mathematics Teacher",
                "staff_type": "teaching",
                "role_codes": ["class_teacher", "subject_teacher"],
            },
        )
        self.assertEqual(response.status_code, 302)
        username = "staff-st-300"
        self.assertEqual(username, "staff-st-300")

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.row_factory = sqlite3.Row
            account = db.execute(
                """
                SELECT users.id, users.is_active, users.must_change_password,
                       staff.id AS staff_id
                FROM users JOIN staff ON staff.user_id = users.id
                WHERE users.username = ?
                """,
                (username,),
            ).fetchone()
            role_codes = {
                row["code"] for row in db.execute(
                    """
                    SELECT roles.code FROM roles
                    JOIN user_roles ON user_roles.role_id = roles.id
                    WHERE user_roles.user_id = ?
                    """,
                    (account["id"],),
                ).fetchall()
            }
        self.assertEqual(account["must_change_password"], 1)
        self.assertEqual(account["is_active"], 0)
        self.assertEqual(role_codes, {"class_teacher", "subject_teacher"})

        edit_page = self.client.get(f"/staff/{account['staff_id']}/edit")
        self.assertEqual(edit_page.status_code, 200)
        edit_response = self.client.post(
            f"/staff/{account['staff_id']}/edit",
            data={
                "csrf_token": self.csrf_token(),
                "first_name": "Amina",
                "last_name": "Teacher Updated",
                "staff_number": "ST-300",
                "job_title": "Class and Mathematics Teacher",
                "phone": "",
                "email": "",
                "username": username,
            },
        )
        self.assertEqual(edit_response.status_code, 302)

        assignment_common = {
            "csrf_token": self.csrf_token(),
            "action": "assign_teacher",
            "staff_id": str(account["staff_id"]),
            "class_group_id": str(class_group_id),
            "academic_year": academic_year,
        }
        class_assignment = self.client.post(
            "/staff",
            data={**assignment_common, "assignment_role": "class_teacher"},
        )
        self.assertEqual(class_assignment.status_code, 200)
        self.assertIn(b"TEACHER LOGIN ACTIVATED", class_assignment.data)
        issued_username = re.search(
            rb'data-credential="username"><code>([^<]+)</code>',
            class_assignment.data,
        ).group(1).decode()
        temporary_password = re.search(
            rb'data-credential="password"><code>([^<]+)</code>',
            class_assignment.data,
        ).group(1).decode()
        self.assertEqual(issued_username, username)
        self.assertGreaterEqual(len(temporary_password), 12)
        subject_assignment = self.client.post(
            "/staff",
            data={
                **assignment_common,
                "assignment_role": "subject_teacher",
                "subject_id": str(subject_id),
            },
        )
        self.assertEqual(subject_assignment.status_code, 302)

        self.client.post("/logout", data={"csrf_token": self.csrf_token()})
        self.client.get("/login")
        login = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": username,
                "password": temporary_password,
            },
        )
        self.assertEqual(login.status_code, 302)
        self.assertEqual(login.headers["Location"], "/change-password")
        protected_page = self.client.get("/my-classes")
        self.assertEqual(protected_page.status_code, 302)
        self.assertEqual(protected_page.headers["Location"], "/change-password")

        password_change = self.client.post(
            "/change-password",
            data={
                "csrf_token": self.csrf_token(),
                "current_password": temporary_password,
                "new_password": "A-new-secure-password-2026",
                "password_confirmation": "A-new-secure-password-2026",
            },
        )
        self.assertEqual(password_change.status_code, 302)
        my_classes = self.client.get("/my-classes")
        self.assertEqual(my_classes.status_code, 200)
        self.assertIn(b"Class Teacher", my_classes.data)
        self.assertIn(b"Subject Teacher", my_classes.data)
        roster = self.client.get(
            f"/my-classes/{class_group_id}?academic_year={academic_year}"
        )
        self.assertEqual(roster.status_code, 200)
        self.assertIn(b"Social Studies", roster.data)
        gradebook = self.client.get(
            f"/assessments?term_id=1&grade=JHS%201&stream=A&subject_id={subject_id}"
        )
        self.assertEqual(gradebook.status_code, 200)

    def test_teacher_assignment_rejects_a_subject_from_another_class(self):
        self.create_admin()
        self.add_term("Term 1", "current")
        self.enroll_student(
            admission_number="BIS-ASSIGN-A",
            first_name="Ama",
            grade_level="JHS 1",
            stream="A",
        )
        self.enroll_student(
            admission_number="BIS-ASSIGN-B",
            first_name="Kojo",
            grade_level="JHS 1",
            stream="B",
        )
        self.client.post(
            "/staff",
            data={
                "csrf_token": self.csrf_token(),
                "action": "create_staff",
                "username": "teacherone",
                "password": "teacher-one-password",
                "staff_number": "ST-002",
                "first_name": "Ama",
                "last_name": "Teacher",
                "job_title": "Subject Teacher",
                "staff_type": "teaching",
                "role_codes": ["subject_teacher"],
            },
        )
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            staff_id = db.execute(
                "SELECT id FROM staff WHERE staff_number = 'ST-002'"
            ).fetchone()[0]
            class_a = db.execute(
                "SELECT id FROM class_groups WHERE grade_level = 'JHS 1' AND stream = 'A'"
            ).fetchone()[0]
            mathematics_b = db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'JHS 1' AND stream = 'B' AND name = 'Mathematics'
                """
            ).fetchone()[0]

        response = self.client.post(
            "/staff",
            data={
                "csrf_token": self.csrf_token(),
                "action": "assign_teacher",
                "staff_id": staff_id,
                "class_group_id": class_a,
                "subject_id": mathematics_b,
                "assignment_role": "subject_teacher",
                "academic_year": "2026-2027",
            },
            follow_redirects=True,
        )
        self.assertIn(
            b"Choose a subject offered by the selected class",
            response.data,
        )
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM teacher_assignments").fetchone()[0],
                0,
            )

    def test_student_can_be_enrolled_archived_and_restored(self):
        self.create_admin()
        response = self.client.post(
            "/students/new",
            data={"csrf_token": self.csrf_token(), **self.student_details()},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Ama Mensah", response.data)

        response = self.client.post(
            "/students/1/archive",
            data={"csrf_token": self.csrf_token()},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"Ama Mensah", response.data)
        self.assertIn(b"Student removed from the active roster", response.data)

        response = self.client.get("/students?status=archived")
        self.assertIn(b"Ama Mensah", response.data)
        response = self.client.post(
            "/students/1/restore",
            data={"csrf_token": self.csrf_token()},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No archived students", response.data)
        response = self.client.get("/students")
        self.assertIn(b"Ama Mensah", response.data)

    def test_duplicate_admission_number_is_rejected(self):
        self.create_admin()
        for first_name in ("Ama", "Kojo"):
            response = self.client.post(
                "/students/new",
                data={
                    "csrf_token": self.csrf_token(),
                    **self.student_details(first_name=first_name),
                },
            )
        self.assertIn(b"That admission number is already in use", response.data)
        response = self.client.get("/students")
        self.assertIn(b"Ama Mensah", response.data)
        self.assertNotIn(b"Kojo Mensah", response.data)

    def test_incomplete_student_details_and_confirmed_gender_are_supported(self):
        self.create_admin()
        details = self.student_details(
            guardian_name="",
            guardian_phone="",
            enrollment_date="",
            gender="Boy",
        )
        response = self.client.post(
            "/students/new",
            data={"csrf_token": self.csrf_token(), **details},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Not provided", response.data)
        self.assertIn(b"Needs details", response.data)
        self.assertIn(b"Boy", response.data)

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.execute(
                "UPDATE students SET admission_number_is_temporary = 1 WHERE admission_number = ?",
                ("BIS-2026-001",),
            )
            db.commit()
        response = self.client.get("/students")
        self.assertIn(b"Provisional", response.data)

    def test_class_and_academic_pages_render(self):
        self.create_admin()
        self.enroll_student()
        for path, expected in (
            ("/classes", b"All grade classes are ready with the correct subjects."),
            ("/classes/JHS%201?stream=A", b"JHS 1"),
            ("/academics", b"Academic terms"),
            ("/assessments", b"Assessment"),
            ("/reports", b"Term reports"),
            ("/fees", b"Student fees"),
        ):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIn(expected, response.data, path)

    def test_grade_classes_and_default_subjects_are_created_automatically(self):
        self.create_admin()
        response = self.client.get("/classes")
        self.assertEqual(response.status_code, 200)
        for grade in ("Upper Primary 4", "Upper Primary 5", "Upper Primary 6", "JHS 1", "JHS 2", "JHS 3"):
            self.assertIn(grade.encode(), response.data)

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            primary_subjects = {
                row[0]
                for row in db.execute(
                    """
                    SELECT name FROM subjects
                    WHERE grade_level = 'Upper Primary 4' AND stream = ''
                    """
                ).fetchall()
            }
            jhs_subjects = {
                row[0]
                for row in db.execute(
                    """
                    SELECT name FROM subjects
                    WHERE grade_level = 'JHS 3' AND stream = ''
                    """
                ).fetchall()
            }
        expected_primary = {
            "Creative Arts", "Mathematics", "RME", "Natural Science",
            "History", "Dagbani", "ICT", "French", "English",
        }
        expected_jhs = {
            "Mathematics", "RME", "Social Studies", "Career Technology",
            "Entrepreneurship", "Science", "Creative Arts", "History",
            "Dagbani", "French", "ICT", "English",
        }
        self.assertEqual(primary_subjects, expected_primary)
        self.assertEqual(jhs_subjects, expected_jhs)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            for grade in ("JHS 1", "JHS 2", "JHS 3"):
                subjects = {
                    row[0]
                    for row in db.execute(
                        "SELECT name FROM subjects WHERE grade_level = ? AND stream = ''",
                        (grade,),
                    ).fetchall()
                }
                self.assertEqual(subjects, expected_jhs, grade)

        empty_roster = self.client.get("/classes/JHS%203")
        self.assertEqual(empty_roster.status_code, 200)
        self.assertIn(b"No students enrolled in this class yet", empty_roster.data)
        self.assertIn(b"RME", empty_roster.data)

        self.enroll_student(grade_level="Upper Primary 4", stream="B")
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            stream_subjects = {
                row[0]
                for row in db.execute(
                    """
                    SELECT name FROM subjects
                    WHERE grade_level = 'Upper Primary 4' AND stream = 'B'
                    """
                ).fetchall()
            }
        self.assertEqual(stream_subjects, expected_primary)
        self.enroll_student(
            admission_number="BIS-JHS-001",
            grade_level="JHS 2",
            stream="C",
        )
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            jhs_stream_subjects = {
                row[0]
                for row in db.execute(
                    """
                    SELECT name FROM subjects
                    WHERE grade_level = 'JHS 2' AND stream = 'C'
                    """
                ).fetchall()
            }
        self.assertEqual(jhs_stream_subjects, expected_jhs)

    def test_empty_primary_placeholder_is_hidden_when_students_use_streams(self):
        self.create_admin()
        self.enroll_student(grade_level="Upper Primary 6", stream="A")

        response = self.client.get("/classes")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Upper Primary 6", response.data)
        self.assertIn(b"/classes/Upper%20Primary%206?stream=A", response.data)
        self.assertNotIn(b'/classes/Upper%20Primary%206?stream=">', response.data)

    def test_jhs_and_upper_primary_five_show_as_single_classes(self):
        self.create_admin()

        response = self.client.get("/classes")

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            b'class-card-name">JHS 1</span>\n        <span class="class-card-stream">Single class',
            response.data,
        )
        self.assertIn(
            b'class-card-name">Upper Primary 5</span>\n        <span class="class-card-stream">Single class',
            response.data,
        )

    def test_existing_default_subjects_are_renamed_to_the_school_lists(self):
        created_at = "2026-01-01T00:00:00+00:00"
        old_primary = (
            "Mathematics", "French", "ICT/Computing", "Dagbani",
            "Science", "English", "History", "Creative Arts",
        )
        old_jhs = old_primary + ("Social Studies", "Career Technology")
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.execute(
                "DELETE FROM subjects WHERE grade_level = 'Upper Primary 4' AND stream = ''"
            )
            db.execute(
                "DELETE FROM subjects WHERE grade_level = 'JHS 3' AND stream = ''"
            )
            db.executemany(
                """
                INSERT INTO subjects (grade_level, stream, name, created_at)
                VALUES (?, '', ?, ?)
                """,
                [
                    ("Upper Primary 4", name, created_at)
                    for name in old_primary
                ]
                + [
                    ("JHS 3", name, created_at)
                    for name in old_jhs
                ],
            )
            old_ict_id = db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'Upper Primary 4' AND stream = ''
                  AND name = 'ICT/Computing'
                """
            ).fetchone()[0]
            old_science_id = db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'Upper Primary 4' AND stream = ''
                  AND name = 'Science'
                """
            ).fetchone()[0]
            db.commit()

        init_db()

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            migrated_primary = {
                row[0]
                for row in db.execute(
                    """
                    SELECT name FROM subjects
                    WHERE grade_level = 'Upper Primary 4' AND stream = ''
                    """
                ).fetchall()
            }
            migrated_jhs = {
                row[0]
                for row in db.execute(
                    """
                    SELECT name FROM subjects
                    WHERE grade_level = 'JHS 3' AND stream = ''
                    """
                ).fetchall()
            }
            self.assertEqual(
                db.execute(
                    "SELECT name FROM subjects WHERE id = ?", (old_ict_id,)
                ).fetchone()[0],
                "ICT",
            )
            self.assertEqual(
                db.execute(
                    "SELECT name FROM subjects WHERE id = ?", (old_science_id,)
                ).fetchone()[0],
                "Natural Science",
            )
        self.assertEqual(migrated_primary, {
            "Creative Arts", "Mathematics", "RME", "Natural Science",
            "History", "Dagbani", "ICT", "French", "English",
        })
        self.assertEqual(migrated_jhs, {
            "Mathematics", "RME", "Social Studies", "Career Technology",
            "Entrepreneurship", "Science", "Creative Arts", "History",
            "Dagbani", "French", "ICT", "English",
        })

    def test_assessments_calculate_scores_and_shared_class_positions(self):
        self.create_admin()
        self.enroll_student(admission_number="BIS-001", first_name="Ama")
        self.enroll_student(admission_number="BIS-002", first_name="Kojo")
        self.enroll_student(admission_number="BIS-003", first_name="Esi")
        self.add_term("Term 1", "current")
        self.add_subject()

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            ids = [row[0] for row in db.execute(
                "SELECT id FROM students ORDER BY admission_number"
            ).fetchall()]
            term_id = db.execute(
                "SELECT id FROM academic_terms WHERE name = 'Term 1'"
            ).fetchone()[0]
            subject_ids = [
                row[0]
                for row in db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'JHS 1' AND stream = 'A' AND name = 'Mathematics'
                """
                ).fetchall()
            ]
            subject_ids.extend(
                row[0]
                for row in db.execute(
                    """
                    SELECT id FROM subjects
                    WHERE grade_level = 'JHS 1' AND stream = 'A'
                      AND name != 'Mathematics'
                    """
                ).fetchall()
            )
        subject_id = subject_ids[0]

        gradebook = self.client.get(
            f"/assessments?term_id={term_id}&grade=JHS%201&stream=A&subject_id={subject_id}"
        )
        self.assertEqual(gradebook.status_code, 200)
        for component, item_number in (
            ("homework", 5),
            ("exercise", 5),
            ("test", 2),
            ("midterm", 1),
            ("exam", 1),
        ):
            self.assertIn(
                f'name="score_{ids[0]}_{component}_{item_number}"'.encode(),
                gradebook.data,
            )
        self.assertIn(b"homework and exercises /5; class tests /10; midterm /20; exam /100", gradebook.data)
        self.assertIn(b"Class test 1 score out of 10", gradebook.data)

        for selected_subject_id in subject_ids:
            data = {
                "csrf_token": self.csrf_token(),
                "term_id": str(term_id),
                "grade": "JHS 1",
                "stream": "A",
                "subject_id": str(selected_subject_id),
            }
            for index, student_id in enumerate(ids):
                is_tied_pair = index < 2
                component_entries = {
                    "homework": (5, "4" if is_tied_pair else "3"),
                    "exercise": (5, "3" if is_tied_pair else "2"),
                    "test": (2, "9" if is_tied_pair else "7"),
                    "midterm": (1, "14" if is_tied_pair else "10"),
                    "exam": (1, "90" if is_tied_pair else "80"),
                }
                for component, (count, score) in component_entries.items():
                    for item_number in range(1, count + 1):
                        data[f"score_{student_id}_{component}_{item_number}"] = score
            response = self.client.post("/assessments", data=data)
            self.assertEqual(response.status_code, 302)

        response = self.client.get(
            f"/reports?term_id={term_id}&grade=JHS%201&stream=A"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.count(b"Open report"), 3)
        self.assertIn(b">1</td>", response.data)
        self.assertIn(b">3</td>", response.data)

        response = self.client.get(
            f"/reports/student/{ids[0]}?term_id={term_id}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"84.00", response.data)
        self.assertIn(b"Subject position", response.data)
        self.assertIn(b"Overall class position", response.data)
        self.assertIn(b"Excellent performance; keep up the strong effort.", response.data)

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.row_factory = sqlite3.Row
            _students, _subjects, report_rows = build_class_report(
                db, term_id, "JHS 1", "A"
            )
        positions_by_admission = {
            row["student"]["admission_number"]: row["subjects"][0]["position"]
            for row in report_rows
        }
        self.assertEqual(
            positions_by_admission,
            {"BIS-001": 1, "BIS-002": 1, "BIS-003": 3},
        )

    def test_terms_are_created_as_pairs_and_closed_terms_lock_marks(self):
        self.create_admin()
        self.enroll_student()
        self.add_term("Term 1", "current")
        self.add_subject()

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            student_id = db.execute("SELECT id FROM students LIMIT 1").fetchone()[0]
            term_id, = db.execute(
                "SELECT id FROM academic_terms WHERE name = 'Term 1'"
            ).fetchone()
            term_two_role, = db.execute(
                "SELECT role FROM academic_terms WHERE name = 'Term 2'"
            ).fetchone()
            subject_id = db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'JHS 1' AND stream = 'A' AND name = 'Mathematics'
                """
            ).fetchone()[0]
        self.assertEqual(term_two_role, "next")

        mark_data = {
            "csrf_token": self.csrf_token(),
            "term_id": str(term_id),
            "grade": "JHS 1",
            "stream": "A",
            "subject_id": str(subject_id),
            f"score_{student_id}_homework_1": "4",
        }
        response = self.client.post("/assessments", data=mark_data)
        self.assertEqual(response.status_code, 302)

        response = self.client.post(
            "/academics",
            data={
                "csrf_token": self.csrf_token(),
                "action": "close_term",
                "term_id": str(term_id),
                "end_date": "2026-11-20",
            },
        )
        self.assertEqual(response.status_code, 302)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            closed, end_date = db.execute(
                "SELECT is_closed, end_date FROM academic_terms WHERE id = ?",
                (term_id,),
            ).fetchone()
            promoted_role, = db.execute(
                "SELECT role FROM academic_terms WHERE name = 'Term 2'"
            ).fetchone()
        self.assertEqual((closed, end_date, promoted_role), (1, "2026-11-20", "current"))

        report = self.client.get(
            f"/reports/student/{student_id}?term_id={term_id}"
        )
        self.assertEqual(report.status_code, 200)
        self.assertIn(b"20 November 2026", report.data)
        self.assertIn(b"Remark pending completion", report.data)
        gradebook_url = (
            f"/assessments?term_id={term_id}&grade=JHS%201&stream=A"
            f"&subject_id={subject_id}"
        )
        gradebook = self.client.get(gradebook_url)
        self.assertEqual(gradebook.status_code, 200)
        self.assertIn(b"read-only", gradebook.data)
        self.assertIn(b"disabled", gradebook.data)

        mark_data[f"score_{student_id}_homework_1"] = "5"
        response = self.client.post("/assessments", data=mark_data)
        self.assertEqual(response.status_code, 302)
        locked_page = self.client.get(gradebook_url)
        self.assertIn(b"term is closed", locked_page.data)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            saved_score, = db.execute(
                """
                SELECT score FROM assessment_entries
                WHERE term_id = ? AND subject_id = ? AND student_id = ?
                  AND component = 'homework' AND item_number = 1
                """,
                (term_id, subject_id, student_id),
            ).fetchone()
        self.assertEqual(saved_score, 4)

        response = self.client.post(
            "/academics",
            data={
                "csrf_token": self.csrf_token(),
                "action": "reopen_term",
                "term_id": str(term_id),
            },
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.post("/assessments", data=mark_data)
        self.assertEqual(response.status_code, 302)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            saved_score, = db.execute(
                """
                SELECT score FROM assessment_entries
                WHERE term_id = ? AND subject_id = ? AND student_id = ?
                  AND component = 'homework' AND item_number = 1
                """,
                (term_id, subject_id, student_id),
            ).fetchone()
        self.assertEqual(saved_score, 5)

    def test_teacher_remarks_follow_requested_average_bands(self):
        self.assertEqual(
            teacher_remark_for_average(80),
            "Excellent performance; keep up the strong effort.",
        )
        self.assertEqual(
            teacher_remark_for_average(70),
            "Very good progress; continue working consistently.",
        )
        self.assertEqual(
            teacher_remark_for_average(60),
            "Good progress; focus on subjects needing improvement.",
        )
        self.assertEqual(
            teacher_remark_for_average(50),
            "Satisfactory effort; regular practice will help.",
        )
        self.assertEqual(
            teacher_remark_for_average(49.99),
            "Needs additional support and consistent practice.",
        )
        self.assertEqual(
            teacher_remark_for_average(None),
            "Remark pending completion of all subject marks.",
        )

    def test_assessments_save_partial_entries_and_reject_invalid_marks(self):
        self.create_admin()
        self.enroll_student()
        self.add_term("Term 1", "current")
        self.add_subject()
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            student_id = db.execute(
                "SELECT id FROM students LIMIT 1"
            ).fetchone()[0]
            term_id = db.execute(
                "SELECT id FROM academic_terms WHERE name = 'Term 1'"
            ).fetchone()[0]
            subject_id = db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'JHS 1' AND stream = 'A' AND name = 'Mathematics'
                """
            ).fetchone()[0]

        data = {
            "csrf_token": self.csrf_token(),
            "term_id": str(term_id),
            "grade": "JHS 1",
            "stream": "A",
            "subject_id": str(subject_id),
            f"score_{student_id}_homework_1": "4",
        }
        response = self.client.post("/assessments", data=data)
        self.assertEqual(response.status_code, 302)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            saved = db.execute(
                """
                SELECT component, score, maximum FROM assessment_entries
                WHERE student_id = ?
                """,
                (student_id,),
            ).fetchone()
            self.assertEqual(saved, ("homework", 4.0, 5.0))

        invalid_data = {
            **data,
            f"score_{student_id}_exercise_1": "6",
        }
        response = self.client.post("/assessments", data=invalid_data)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Class exercise 1 must be between 0 and 5", response.data)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM assessment_entries WHERE student_id = ?",
                    (student_id,),
                ).fetchone()[0],
                1,
            )

    def test_assigned_teacher_results_require_complete_marks_and_follow_approval_workflow(self):
        self.create_admin()
        self.enroll_student()
        self.add_term("Term 1", "current")
        self.add_subject()
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            student_id = db.execute(
                "SELECT id FROM students LIMIT 1"
            ).fetchone()[0]
            term_id, academic_year = db.execute(
                "SELECT id, academic_year FROM academic_terms WHERE name = 'Term 1'"
            ).fetchone()
            class_group_id = db.execute(
                """
                SELECT id FROM class_groups
                WHERE grade_level = 'JHS 1' AND stream = 'A'
                """
            ).fetchone()[0]
            subject_id = db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'JHS 1' AND stream = 'A' AND name = 'Mathematics'
                """
            ).fetchone()[0]
            other_subject_id = db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'JHS 1' AND stream = 'A'
                  AND name != 'Mathematics'
                ORDER BY name
                LIMIT 1
                """
            ).fetchone()[0]
        teacher_id = self.create_role_user(
            "mathteacher", "subject-teacher-password", "subject_teacher"
        )
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.execute(
                """
                INSERT INTO staff (
                    user_id, staff_number, first_name, last_name, job_title,
                    staff_type, phone, email, is_active, created_at, updated_at
                ) VALUES (?, 'T-001', 'Math', 'Teacher', 'Teacher',
                          'teaching', '', '', 1, '2026-01-01', '2026-01-01')
                """,
                (teacher_id,),
            )
            staff_id = db.execute(
                "SELECT id FROM staff WHERE user_id = ?", (teacher_id,)
            ).fetchone()[0]
            admin_id = db.execute(
                "SELECT id FROM users WHERE username = 'schooladmin'"
            ).fetchone()[0]
            db.execute(
                """
                INSERT INTO teacher_assignments (
                    staff_id, class_group_id, subject_id, academic_year,
                    role_code, is_active, created_by, created_at
                ) VALUES (?, ?, ?, ?, 'subject_teacher', 1, ?, '2026-01-01')
                """,
                (staff_id, class_group_id, subject_id, academic_year, admin_id),
            )
            db.commit()

        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = teacher_id
        out_of_scope = self.client.post(
            "/assessments",
            data={
                "csrf_token": self.csrf_token(),
                "action": "save",
                "term_id": str(term_id),
                "grade": "JHS 1",
                "stream": "A",
                "subject_id": str(other_subject_id),
            },
        )
        self.assertEqual(out_of_scope.status_code, 403)
        query = (
            f"term_id={term_id}&grade=JHS%201&stream=A&subject_id={subject_id}"
        )
        self.assertEqual(self.client.get(f"/assessments?{query}").status_code, 200)
        incomplete = self.client.post(
            "/assessments",
            data={
                "csrf_token": self.csrf_token(),
                "action": "submit",
                "term_id": str(term_id),
                "grade": "JHS 1",
                "stream": "A",
                "subject_id": str(subject_id),
            },
        )
        self.assertEqual(incomplete.status_code, 302)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            self.assertIsNone(
                db.execute(
                    "SELECT id FROM result_submissions WHERE term_id = ? AND subject_id = ?",
                    (term_id, subject_id),
                ).fetchone()
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM notifications").fetchone()[0], 0
            )

        marks = {
            "homework": (5, "4"),
            "exercise": (5, "4"),
            "test": (2, "8"),
            "midterm": (1, "16"),
            "exam": (1, "80"),
        }
        gradebook_data = {
            "csrf_token": self.csrf_token(),
            "term_id": str(term_id),
            "grade": "JHS 1",
            "stream": "A",
            "subject_id": str(subject_id),
        }
        for component, (count, score) in marks.items():
            for item_number in range(1, count + 1):
                gradebook_data[
                    f"score_{student_id}_{component}_{item_number}"
                ] = score
        self.assertEqual(
            self.client.post("/assessments", data=gradebook_data).status_code, 302
        )
        submit_data = {**gradebook_data, "action": "submit"}
        self.assertEqual(
            self.client.post("/assessments", data=submit_data).status_code, 302
        )
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            status, = db.execute(
                """
                SELECT status FROM result_submissions
                WHERE term_id = ? AND subject_id = ?
                """,
                (term_id, subject_id),
            ).fetchone()
            self.assertEqual(status, "submitted")
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM notifications").fetchone()[0], 1
            )

        changed_marks = {**gradebook_data, f"score_{student_id}_homework_1": "3"}
        locked = self.client.post("/assessments", data=changed_marks)
        self.assertEqual(locked.status_code, 409)

        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = admin_id
        notification_page = self.client.get("/notifications")
        self.assertEqual(notification_page.status_code, 200)
        self.assertIn(b"Results submitted for review", notification_page.data)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            notification_id = db.execute(
                "SELECT id FROM notifications WHERE user_id = ?", (admin_id,)
            ).fetchone()[0]
        marked_read = self.client.post(
            "/notifications",
            data={
                "csrf_token": self.csrf_token(),
                "notification_id": str(notification_id),
            },
        )
        self.assertEqual(marked_read.status_code, 302)
        self.assertEqual(self.client.get("/results/review").status_code, 200)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            submission_id = db.execute(
                "SELECT id FROM result_submissions WHERE term_id = ? AND subject_id = ?",
                (term_id, subject_id),
            ).fetchone()[0]
        for action, expected_status in (
            ("review", "reviewed"),
            ("approve", "approved"),
        ):
            transition = self.client.post(
                "/results/review",
                data={
                    "csrf_token": self.csrf_token(),
                    "submission_id": str(submission_id),
                    "action": action,
                },
            )
            self.assertEqual(transition.status_code, 302)
            with closing(sqlite3.connect(app.config["DATABASE"])) as db:
                status, = db.execute(
                    "SELECT status FROM result_submissions WHERE id = ?",
                    (submission_id,),
                ).fetchone()
            self.assertEqual(status, expected_status)

        proprietor_id = self.create_role_user(
            "schoolowner", "proprietor-test-password", "proprietor"
        )
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = proprietor_id
        unpublished_report = self.client.get(
            f"/reports/student/{student_id}?term_id={term_id}"
        )
        self.assertEqual(unpublished_report.status_code, 200)
        self.assertIn(b"Only published subject results", self.client.get(
            f"/reports?term_id={term_id}&grade=JHS%201&stream=A"
        ).data)
        self.assertNotIn(b"80.00", unpublished_report.data)

        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = admin_id
        published = self.client.post(
            "/results/review",
            data={
                "csrf_token": self.csrf_token(),
                "submission_id": str(submission_id),
                "action": "publish",
            },
        )
        self.assertEqual(published.status_code, 302)
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = proprietor_id
        published_report = self.client.get(
            f"/reports/student/{student_id}?term_id={term_id}"
        )
        self.assertIn(b"80.00", published_report.data)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            actions = {
                row[0] for row in db.execute(
                    "SELECT action FROM result_audit_events"
                ).fetchall()
            }
        self.assertTrue({"mark_changed", "submitted", "reviewed", "approved", "published"} <= actions)

    def test_legacy_assessment_marks_are_migrated_to_the_new_scales(self):
        self.create_admin()
        self.enroll_student()
        self.add_term("Term 1", "current")
        self.add_subject()
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            student_id = db.execute(
                "SELECT id FROM students LIMIT 1"
            ).fetchone()[0]
            term_id = db.execute(
                "SELECT id FROM academic_terms WHERE name = 'Term 1'"
            ).fetchone()[0]
            subject_id = db.execute(
                """
                SELECT id FROM subjects
                WHERE grade_level = 'JHS 1' AND stream = 'A' AND name = 'Mathematics'
                """
            ).fetchone()[0]
            db.execute(
                """
                INSERT INTO assessment_scores (
                    term_id, subject_id, student_id, homework_score,
                    class_exercise_score, class_test_score, midterm_score,
                    final_exam_score, updated_at
                ) VALUES (?, ?, ?, 8, 4, 8, 12, 80, '2026-11-19T00:00:00+00:00')
                """,
                (term_id, subject_id, student_id),
            )
            db.commit()

        init_db()
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            migrated = db.execute(
                """
                SELECT component, score, maximum FROM assessment_entries
                WHERE student_id = ? ORDER BY component
                """,
                (student_id,),
            ).fetchall()
        self.assertEqual(len(migrated), 5)
        self.assertIn(("homework", 4.0, 5.0), migrated)
        self.assertIn(("midterm", 16.0, 20.0), migrated)

        response = self.client.get(
            f"/reports/student/{student_id}?term_id={term_id}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Pending", response.data)

        data = {
            "csrf_token": self.csrf_token(),
            "term_id": str(term_id),
            "grade": "JHS 1",
            "stream": "A",
            "subject_id": str(subject_id),
        }
        entries = {
            "homework": (5, "4"),
            "exercise": (5, "4"),
            "test": (2, "8"),
            "midterm": (1, "16"),
            "exam": (1, "80"),
        }
        for component, (count, score) in entries.items():
            for item_number in range(1, count + 1):
                data[f"score_{student_id}_{component}_{item_number}"] = score
        response = self.client.post("/assessments", data=data)
        self.assertEqual(response.status_code, 302)
        response = self.client.get(
            f"/reports/student/{student_id}?term_id={term_id}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"80.00", response.data)

    def test_current_and_next_term_fees_track_payments_and_balance(self):
        self.create_admin()
        self.enroll_student()
        self.add_term("Term 1", "current")
        self.add_term("Term 2", "next")
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            student_id = db.execute(
                "SELECT id FROM students LIMIT 1"
            ).fetchone()[0]
            current_id = db.execute(
                "SELECT id FROM academic_terms WHERE role = 'current'"
            ).fetchone()[0]
        fee_url = f"/fees/student/{student_id}"

        response = self.client.post(
            fee_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "set_fee",
                "term_id": str(current_id),
                "amount_due": "100.00",
            },
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.post(
            fee_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "record_payment",
                "term_id": str(current_id),
                "payment_amount": "30.50",
                "paid_on": "2026-11-19",
                "payment_method": "cash",
                "note": "Test payment",
            },
        )
        self.assertEqual(response.status_code, 302)

        response = self.client.get("/fees")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"GHS 100.00", response.data)
        self.assertIn(b"GHS 30.50", response.data)
        self.assertIn(b"GHS 69.50", response.data)
        self.assertIn(b"Fee not set", response.data)

    def test_fee_categories_preserve_totals_and_print_an_invoice(self):
        self.create_admin()
        self.enroll_student()
        self.add_term("Term 1", "current")
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            student_id = db.execute(
                "SELECT id FROM students LIMIT 1"
            ).fetchone()[0]
            term_id = db.execute(
                "SELECT id FROM academic_terms WHERE role = 'current'"
            ).fetchone()[0]
        fee_url = f"/fees/student/{student_id}"

        self.client.post(
            fee_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "set_fee",
                "term_id": str(term_id),
                "amount_due": "100.00",
            },
        )
        self.client.post(
            fee_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "add_charge",
                "term_id": str(term_id),
                "category": "materials",
                "charge_description": "Workbook pack",
                "charge_amount": "20.00",
            },
        )
        self.client.post(
            fee_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "set_fee",
                "term_id": str(term_id),
                "amount_due": "110.00",
            },
        )
        response = self.client.post(
            fee_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "record_payment",
                "term_id": str(term_id),
                "payment_amount": "125.00",
                "paid_on": date.today().isoformat(),
                "payment_method": "cash",
            },
        )
        self.assertEqual(response.status_code, 302)

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            charge_id = db.execute(
                "SELECT id FROM student_fee_items WHERE category = 'materials'"
            ).fetchone()[0]
        response = self.client.post(
            fee_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "remove_charge",
                "term_id": str(term_id),
                "charge_id": str(charge_id),
            },
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.post(
            fee_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "set_fee",
                "term_id": str(term_id),
                "amount_due": "100.00",
            },
        )
        self.assertEqual(response.status_code, 302)

        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.row_factory = sqlite3.Row
            fee = db.execute(
                "SELECT * FROM student_fees WHERE student_id = ? AND term_id = ?",
                (student_id, term_id),
            ).fetchone()
            items = db.execute(
                "SELECT category, description, amount_pesewas FROM student_fee_items WHERE student_fee_id = ? ORDER BY id",
                (fee["id"],),
            ).fetchall()
        self.assertEqual(fee["amount_due_pesewas"], 13000)
        self.assertEqual(len(items), 2)
        self.assertEqual(
            [(item["category"], item["amount_pesewas"]) for item in items],
            [("school_fee", 11000), ("materials", 2000)],
        )

        fee_details = self.client.get(fee_url)
        self.assertEqual(fee_details.status_code, 200)
        self.assertIn(b"Workbook pack", fee_details.data)
        self.assertIn(b'value="110.00"', fee_details.data)
        invoice = self.client.get(f"/finance/invoice/{student_id}/{term_id}")
        self.assertEqual(invoice.status_code, 200)
        self.assertIn(b"BIS-2026-2027-INV-", invoice.data)
        self.assertIn(b"Workbook pack", invoice.data)
        self.assertIn(b"GHS 130.00", invoice.data)
        self.assertIn(b"GHS 125.00", invoice.data)
        self.assertIn(b"GHS 5.00", invoice.data)

    def test_finance_receipts_adjustments_expenses_reconciliation_and_reversal(self):
        self.create_admin()
        self.add_term("Term 1", "current")
        self.enroll_student()
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            student_id = db.execute("SELECT id FROM students LIMIT 1").fetchone()[0]
            term_id = db.execute(
                "SELECT id FROM academic_terms WHERE role = 'current'"
            ).fetchone()[0]
        fee_url = f"/fees/student/{student_id}"
        self.client.post(
            fee_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "set_fee",
                "term_id": str(term_id),
                "amount_due": "100.00",
            },
        )
        for amount, paid_on in (("30.00", "2026-11-20"), ("10.00", "2026-11-21")):
            self.client.post(
                fee_url,
                data={
                    "csrf_token": self.csrf_token(),
                    "action": "record_payment",
                    "term_id": str(term_id),
                    "payment_amount": amount,
                    "paid_on": paid_on,
                    "payment_method": "mobile_money",
                    "reference": "MOMO-TEST",
                    "note": "Fee payment",
                },
            )
        self.client.post(
            fee_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "create_adjustment",
                "term_id": str(term_id),
                "adjustment_type": "scholarship",
                "adjustment_amount": "20.00",
                "adjustment_reason": "Approved scholarship request",
            },
        )
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.row_factory = sqlite3.Row
            payments = db.execute(
                "SELECT fee_payment_id, receipt_number FROM payment_details ORDER BY fee_payment_id"
            ).fetchall()
            adjustment_id = db.execute(
                "SELECT id FROM financial_adjustments"
            ).fetchone()["id"]
        self.assertEqual(len(payments), 2)
        receipt_response = self.client.get(
            f"/finance/receipt/{payments[0]['fee_payment_id']}"
        )
        self.assertEqual(receipt_response.status_code, 200)
        self.assertIn(payments[0]["receipt_number"].encode(), receipt_response.data)

        self.create_role_user("financeuser", "finance-password-2026", "accountant")
        self.create_role_user("owneruser", "owner-password-2026", "proprietor")
        response = self.client.post(
            "/finance",
            data={
                "csrf_token": self.csrf_token(),
                "action": "approve_adjustment",
                "adjustment_id": str(adjustment_id),
            },
        )
        self.assertEqual(response.status_code, 200)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            self.assertEqual(
                db.execute(
                    "SELECT status FROM financial_adjustments WHERE id = ?",
                    (adjustment_id,),
                ).fetchone()[0],
                "pending",
            )

        self.client.post("/logout", data={"csrf_token": self.csrf_token()})
        self.client.get("/login")
        login = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "financeuser",
                "password": "finance-password-2026",
            },
        )
        self.assertEqual(login.status_code, 302)
        self.client.get("/finance")
        self.client.post(
            "/finance",
            data={
                "csrf_token": self.csrf_token(),
                "action": "record_expense",
                "category": "Supplies",
                "payee": "School supplier",
                "description": "Classroom books",
                "amount": "75.00",
                "expense_date": "2026-11-22",
            },
        )
        self.client.post(
            "/finance",
            data={
                "csrf_token": self.csrf_token(),
                "action": "reconcile_payment",
                "payment_id": str(payments[0]["fee_payment_id"]),
            },
        )
        self.client.post(
            "/finance",
            data={
                "csrf_token": self.csrf_token(),
                "action": "reverse_payment",
                "payment_id": str(payments[1]["fee_payment_id"]),
                "reason": "Duplicate entry corrected",
            },
        )
        receipt_response = self.client.get(
            f"/finance/receipt/{payments[1]['fee_payment_id']}"
        )
        self.assertIn(b"REVERSED", receipt_response.data)

        self.client.post("/logout", data={"csrf_token": self.csrf_token()})
        self.client.get("/login")
        login = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "owneruser",
                "password": "owner-password-2026",
            },
        )
        self.assertEqual(login.status_code, 302)
        self.client.get("/finance")
        self.client.post(
            "/finance",
            data={
                "csrf_token": self.csrf_token(),
                "action": "approve_adjustment",
                "adjustment_id": str(adjustment_id),
            },
        )
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            expense_id = db.execute(
                "SELECT id FROM school_expenses"
            ).fetchone()[0]
        self.client.post(
            "/finance",
            data={
                "csrf_token": self.csrf_token(),
                "action": "approve_expense",
                "expense_id": str(expense_id),
            },
        )
        finance_page = self.client.get("/finance")
        self.assertEqual(finance_page.status_code, 200)
        self.assertIn(b"GHS 30.00", finance_page.data)
        self.assertIn(b"GHS 75.00", finance_page.data)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            self.assertEqual(
                db.execute(
                    "SELECT status FROM financial_adjustments WHERE id = ?",
                    (adjustment_id,),
                ).fetchone()[0],
                "approved",
            )
            self.assertEqual(
                db.execute("SELECT status FROM school_expenses").fetchone()[0],
                "approved",
            )

    def test_attendance_is_assignment_scoped_and_reviewed_by_management(self):
        self.create_admin()
        self.add_term("Term 1", "current")
        self.enroll_student(admission_number="BIS-ATT-A", stream="A")
        self.enroll_student(admission_number="BIS-ATT-B", stream="B")
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.row_factory = sqlite3.Row
            classes = {
                row["stream"]: row["id"]
                for row in db.execute(
                    "SELECT id, stream FROM class_groups WHERE grade_level = 'JHS 1'"
                )
            }
            students = {
                row["stream"]: row["id"]
                for row in db.execute(
                    "SELECT id, stream FROM students WHERE admission_number LIKE 'BIS-ATT-%'"
                )
            }
        with self.client.session_transaction() as browser_session:
            admin_user_id = browser_session["user_id"]
        teacher_user_id = self.create_role_user(
            "attendance.teacher", "attendance-password-2026", "class_teacher"
        )
        now = "2026-11-28T00:00:00+00:00"
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.execute(
                """
                INSERT INTO staff (
                    user_id, staff_number, first_name, last_name, job_title,
                    staff_type, phone, email, is_active, created_at, updated_at
                ) VALUES (?, 'ATT-001', 'Class', 'Teacher', 'Class Teacher',
                          'teaching', '', '', 1, ?, ?)
                """,
                (teacher_user_id, now, now),
            )
            staff_id = db.execute(
                "SELECT id FROM staff WHERE user_id = ?", (teacher_user_id,)
            ).fetchone()[0]
            db.execute(
                """
                INSERT INTO teacher_assignments (
                    staff_id, class_group_id, subject_id, academic_year,
                    role_code, is_active, created_by, created_at
                ) VALUES (?, ?, NULL, '2026-2027', 'class_teacher', 1, ?, ?)
                """,
                (staff_id, classes["A"], admin_user_id, now),
            )
            db.commit()
        self.client.post("/logout", data={"csrf_token": self.csrf_token()})
        self.client.get("/login")
        response = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "attendance.teacher",
                "password": "attendance-password-2026",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.client.get("/attendance")
        register_data = {
            "csrf_token": self.csrf_token(),
            "action": "submit_attendance",
            "class_group_id": str(classes["A"]),
            "attendance_date": "2026-11-20",
            f"status_{students['A']}": "late",
            f"note_{students['A']}": "Arrived after assembly",
        }
        response = self.client.post("/attendance", data=register_data)
        self.assertEqual(response.status_code, 302)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            self.assertEqual(
                db.execute(
                    "SELECT status FROM attendance_records WHERE student_id = ?",
                    (students["A"],),
                ).fetchone()[0],
                "late",
            )
            self.assertEqual(
                db.execute(
                    "SELECT status FROM attendance_registers"
                ).fetchone()[0],
                "submitted",
            )

        response = self.client.post(
            "/attendance",
            data={
                **register_data,
                "class_group_id": str(classes["B"]),
                f"status_{students['B']}": "present",
            },
        )
        self.assertEqual(response.status_code, 200)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM attendance_records WHERE student_id = ?",
                    (students["B"],),
                ).fetchone()
            )

        self.client.post("/logout", data={"csrf_token": self.csrf_token()})
        self.client.get("/login")
        login = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "schooladmin",
                "password": "a-strong-password-123",
            },
        )
        self.assertEqual(login.status_code, 302)
        self.client.get("/attendance")
        response = self.client.post(
            "/attendance",
            data={
                "csrf_token": self.csrf_token(),
                "action": "review_attendance",
                "class_group_id": str(classes["A"]),
                "attendance_date": "2026-11-20",
            },
        )
        self.assertEqual(response.status_code, 302)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            self.assertEqual(
                db.execute(
                    "SELECT status FROM attendance_registers"
                ).fetchone()[0],
                "reviewed",
            )

    def test_admission_documents_guardians_transfers_and_withdrawals_are_recorded(self):
        self.create_admin()
        self.enroll_student(admission_number="BIS-FILE-001")
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            student_id = db.execute(
                "SELECT id FROM students WHERE admission_number = 'BIS-FILE-001'"
            ).fetchone()[0]
        admission_url = f"/students/{student_id}/admission"
        response = self.client.post(
            admission_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "add_guardian",
                "full_name": "Kofi Mensah",
                "relationship": "Uncle",
                "phone": "+233 20 000 0001",
                "email": "guardian@example.test",
            },
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.post(
            admission_url,
            data={
                "csrf_token": self.csrf_token(),
                "action": "upload_document",
                "document_type": "birth_record",
                "document": (BytesIO(b"%PDF-1.4 test document"), "birth-record.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            document_id = db.execute(
                "SELECT id FROM student_documents WHERE student_id = ?",
                (student_id,),
            ).fetchone()[0]
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM student_guardians WHERE student_id = ?",
                    (student_id,),
                ).fetchone()[0],
                1,
            )
        downloaded = self.client.get(f"/students/document/{document_id}")
        self.assertEqual(downloaded.status_code, 200)
        self.assertIn(b"%PDF-1.4", downloaded.data)
        downloaded.close()

        response = self.client.post(
            f"/students/{student_id}/movement",
            data={
                "csrf_token": self.csrf_token(),
                "action": "transfer",
                "grade_level": "JHS 2",
                "stream": "B",
                "action_date": "2026-11-20",
                "reason": "Promotion to the next grade",
            },
        )
        self.assertEqual(response.status_code, 302)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            grade = db.execute(
                "SELECT grade_level FROM students WHERE id = ?", (student_id,)
            ).fetchone()[0]
        self.assertEqual(grade, "JHS 2")
        response = self.client.post(
            f"/students/{student_id}/movement",
            data={
                "csrf_token": self.csrf_token(),
                "action": "withdrawal",
                "action_date": "2026-11-21",
                "reason": "Family relocation",
            },
        )
        self.assertEqual(response.status_code, 302)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            archived_at = db.execute(
                "SELECT archived_at FROM students WHERE id = ?", (student_id,)
            ).fetchone()[0]
        self.assertIsNotNone(archived_at)
        response = self.client.post(
            f"/students/{student_id}/restore",
            data={"csrf_token": self.csrf_token()},
        )
        self.assertEqual(response.status_code, 302)
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            actions = [
                row[0] for row in db.execute(
                    "SELECT action FROM student_movement_history WHERE student_id = ? ORDER BY id",
                    (student_id,),
                )
            ]
        self.assertEqual(actions, ["transfer", "withdrawal", "restoration"])

    def test_syllabus_coverage_staff_reviews_and_targeted_announcements(self):
        self.create_admin()
        self.add_term("Term 1", "current")
        self.enroll_student(admission_number="BIS-PROGRESS-001")
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.row_factory = sqlite3.Row
            class_row = db.execute(
                "SELECT id FROM class_groups WHERE grade_level = 'JHS 1' AND stream = 'A'"
            ).fetchone()
            subject_row = db.execute(
                "SELECT id FROM subjects WHERE grade_level = 'JHS 1' AND stream = 'A' AND name = 'Mathematics'"
            ).fetchone()
        teacher_user_id = self.create_role_user(
            "progress.teacher", "progress-password-2026", "subject_teacher"
        )
        with self.client.session_transaction() as browser_session:
            admin_user_id = browser_session["user_id"]
        now = "2026-11-28T00:00:00+00:00"
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            db.execute(
                """
                INSERT INTO staff (
                    user_id, staff_number, first_name, last_name, job_title,
                    staff_type, phone, email, is_active, created_at, updated_at
                ) VALUES (?, 'PROG-001', 'Progress', 'Teacher', 'Mathematics Teacher',
                          'teaching', '', '', 1, ?, ?)
                """,
                (teacher_user_id, now, now),
            )
            staff_id = db.execute(
                "SELECT id FROM staff WHERE user_id = ?", (teacher_user_id,)
            ).fetchone()[0]
            db.execute(
                """
                INSERT INTO teacher_assignments (
                    staff_id, class_group_id, subject_id, academic_year,
                    role_code, is_active, created_by, created_at
                ) VALUES (?, ?, ?, '2026-2027', 'subject_teacher', 1, ?, ?)
                """,
                (staff_id, class_row["id"], subject_row["id"], admin_user_id, now),
            )
            db.commit()
        self.client.post(
            "/staff-performance",
            data={
                "csrf_token": self.csrf_token(),
                "staff_id": str(staff_id),
                "review_period": "2026-2027 Term 1",
                "strengths": "Consistent lesson preparation",
                "improvement_areas": "Provide more individual feedback",
                "recommendations": "Peer review in the next term",
            },
        )
        self.client.post(
            "/announcements",
            data={
                "csrf_token": self.csrf_token(),
                "action": "create",
                "title": "Staff planning meeting",
                "body": "Meeting at 3 pm on Friday.",
                "audience": "teachers",
            },
        )
        with closing(sqlite3.connect(app.config["DATABASE"])) as db:
            announcement_id = db.execute(
                "SELECT id FROM school_announcements"
            ).fetchone()[0]
        self.client.post(
            "/announcements",
            data={
                "csrf_token": self.csrf_token(),
                "action": "publish",
                "announcement_id": str(announcement_id),
            },
        )

        self.client.post("/logout", data={"csrf_token": self.csrf_token()})
        self.client.get("/login")
        login = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "progress.teacher",
                "password": "progress-password-2026",
            },
        )
        self.assertEqual(login.status_code, 302)
        self.client.get("/syllabus")
        coverage_response = self.client.post(
            "/syllabus",
            data={
                "csrf_token": self.csrf_token(),
                "assignment_pair": f"{class_row['id']}|{subject_row['id']}",
                "topic": "Fractions",
                "taught_on": "2026-11-20",
                "progress_note": "Completed worked examples",
            },
        )
        self.assertEqual(coverage_response.status_code, 302)
        announcement_page = self.client.get("/announcements")
        self.assertIn(b"Staff planning meeting", announcement_page.data)
        syllabus_page = self.client.get("/syllabus")
        self.assertIn(b"Fractions", syllabus_page.data)

        self.client.post("/logout", data={"csrf_token": self.csrf_token()})
        self.client.get("/login")
        self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "schooladmin",
                "password": "a-strong-password-123",
            },
        )
        review_page = self.client.get("/staff-performance")
        self.assertIn(b"Consistent lesson preparation", review_page.data)
        self.client.post("/logout", data={"csrf_token": self.csrf_token()})
        self.create_role_user(
            "finance.viewer", "finance-view-password-2026", "accountant"
        )
        self.client.get("/login")
        self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "finance.viewer",
                "password": "finance-view-password-2026",
            },
        )
        announcement_page = self.client.get("/announcements")
        self.assertNotIn(b"Staff planning meeting", announcement_page.data)

    def test_post_without_csrf_token_is_rejected(self):
        response = self.client.post("/setup", data={"username": "schooladmin"})
        self.assertEqual(response.status_code, 400)

    def test_administrator_can_sign_out_and_sign_back_in(self):
        self.create_admin()
        self.client.post("/logout", data={"csrf_token": self.csrf_token()})

        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

        self.client.get("/login")
        response = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "schooladmin",
                "password": "wrong-password",
            },
        )
        self.assertIn(b"username or password was not recognized", response.data)

        response = self.client.post(
            "/login",
            data={
                "csrf_token": self.csrf_token(),
                "username": "schooladmin",
                "password": "a-strong-password-123",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Administrator dashboard", response.data)


if __name__ == "__main__":
    unittest.main()
