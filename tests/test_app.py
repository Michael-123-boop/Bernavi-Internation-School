import os
import sqlite3
import tempfile
import unittest
from contextlib import closing

from app import app, build_class_report, init_db, teacher_remark_for_average


class StudentManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database = app.config["DATABASE"]
        app.config.update(
            DATABASE=os.path.join(self.temp_dir.name, "test.sqlite3"),
            TESTING=True,
        )
        init_db()
        self.client = app.test_client()

    def tearDown(self):
        app.config["DATABASE"] = self.original_database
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
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"All students", response.data)

        response = self.client.get("/setup")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")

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

        response = self.client.get("/?status=archived")
        self.assertIn(b"Ama Mensah", response.data)
        response = self.client.post(
            "/students/1/restore",
            data={"csrf_token": self.csrf_token()},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No archived students", response.data)
        response = self.client.get("/")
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
        response = self.client.get("/")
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
        response = self.client.get("/")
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
        self.assertIn(b"All students", response.data)


if __name__ == "__main__":
    unittest.main()
