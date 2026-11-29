import hmac
import os
import re
import secrets
import sqlite3
from contextlib import closing

from postgres_backend import (
    INTEGRITY_ERRORS as POSTGRES_INTEGRITY_ERRORS,
    connect as connect_postgres,
    initialize_schema as initialize_postgres_schema,
    table_columns as postgres_table_columns,
)
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    send_from_directory,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename


app = Flask(__name__, instance_relative_config=True)
Path(app.instance_path).mkdir(parents=True, exist_ok=True)


def get_secret_key():
    configured_key = os.environ.get("BERNAVI_SECRET_KEY")
    if configured_key:
        return configured_key

    key_path = Path(app.instance_path) / "secret_key"
    if key_path.exists():
        return key_path.read_text(encoding="utf-8").strip()

    key = secrets.token_hex(32)
    try:
        with key_path.open("x", encoding="utf-8") as key_file:
            key_file.write(key)
    except FileExistsError:
        return key_path.read_text(encoding="utf-8").strip()
    return key


app.config.update(
    SECRET_KEY=get_secret_key(),
    DATABASE=os.environ.get(
        "BERNAVI_DATABASE_PATH",
        str(Path(app.instance_path) / "bernavi.sqlite3"),
    ),
    DATABASE_URL=os.environ.get("DATABASE_URL"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
    STUDENT_UPLOAD_DIRECTORY=str(Path(app.instance_path) / "student_uploads"),
)

INTEGRITY_ERRORS = (sqlite3.IntegrityError,) + POSTGRES_INTEGRITY_ERRORS


GRADE_LEVELS = ("Upper Primary 4", "Upper Primary 5", "Upper Primary 6", "JHS 1", "JHS 2", "JHS 3")
ACADEMIC_TERM_NAMES = ("Term 1", "Term 2")
FEE_CATEGORIES = (
    ("school_fee", "School fee"),
    ("tuition", "Tuition"),
    ("materials", "Learning materials"),
    ("examination", "Examination"),
    ("transport", "Transport"),
    ("activities", "School activities"),
    ("other", "Other"),
)
PRIMARY_SUBJECTS = (
    "Creative Arts",
    "Mathematics",
    "RME",
    "Natural Science",
    "History",
    "Dagbani",
    "ICT",
    "French",
    "English",
)
JHS_SUBJECTS = (
    "Mathematics",
    "RME",
    "Social Studies",
    "Career Technology",
    "Entrepreneurship",
    "Science",
    "Creative Arts",
    "History",
    "Dagbani",
    "French",
    "ICT",
    "English",
)
DEFAULT_SUBJECTS_BY_GRADE = {
    grade: PRIMARY_SUBJECTS if grade.startswith("Upper Primary") else JHS_SUBJECTS
    for grade in GRADE_LEVELS
}
ROLE_DEFINITIONS = (
    ("proprietor", "Proprietor"),
    ("administrator", "Administrator"),
    ("accountant", "Accountant"),
    ("secretary", "Secretary"),
    ("headteacher", "Headteacher / Principal"),
    ("class_teacher", "Class Teacher"),
    ("subject_teacher", "Subject Teacher"),
)
PERMISSION_DEFINITIONS = (
    ("students.view", "View student records"),
    ("students.create", "Register students"),
    ("students.update", "Edit student records"),
    ("students.archive", "Archive students"),
    ("students.restore", "Restore archived students"),
    ("students.documents.view", "View student documents"),
    ("students.documents.manage", "Manage student documents"),
    ("students.move", "Transfer or withdraw students"),
    ("classes.view", "View class groups"),
    ("classes.view_assigned", "View assigned class groups"),
    ("classes.manage", "Manage classes and subjects"),
    ("academics.manage", "Manage academic terms"),
    ("assessments.manage", "Manage assessment marks"),
    ("assessments.submit_assigned", "Submit marks for assigned classes"),
    ("attendance.view", "View school attendance"),
    ("attendance.view_assigned", "View attendance for assigned classes"),
    ("attendance.submit_assigned", "Submit attendance for assigned classes"),
    ("attendance.review", "Review school attendance"),
    ("results.view", "View academic reports"),
    ("results.submit_assigned", "Submit results for assigned classes"),
    ("results.review", "Review submitted results"),
    ("results.approve", "Approve reviewed results"),
    ("results.publish", "Publish approved results"),
    ("results.comment_assigned", "Enter class teacher comments for assigned classes"),
    ("finance.view", "View school fee records"),
    ("finance.manage", "Manage school fee charges"),
    ("finance.record_payment", "Record fee payments"),
    ("finance.adjust", "Create approved financial adjustments"),
    ("finance.reverse", "Reverse financial transactions"),
    ("finance.report", "View financial reports"),
    ("finance.reconcile", "Reconcile fee payments"),
    ("staff.view", "View staff records"),
    ("staff.manage", "Manage staff records"),
    ("teacher_assignments.manage", "Assign teachers to classes and subjects"),
    ("assignments.manage_assigned", "Manage assignments for assigned classes"),
    ("timetable.view_assigned", "View assigned timetables"),
    ("announcements.manage", "Create and publish announcements"),
    ("announcements.view", "View relevant announcements"),
    ("syllabus.view", "View syllabus coverage"),
    ("syllabus.view_assigned", "View syllabus coverage for assigned classes"),
    ("syllabus.update_assigned", "Update coverage for assigned subjects"),
    ("staff_performance.manage", "Record staff performance reviews"),
    ("staff_performance.view", "View staff performance reviews"),
    ("notifications.view", "View personal notifications"),
    ("users.manage", "Manage user accounts"),
    ("roles.manage", "Assign roles and permissions"),
    ("users.manage_senior", "Manage authorized senior management accounts"),
    ("approvals.major_admin", "Approve major administrative decisions"),
    ("approvals.major_finance", "Approve major financial decisions"),
    ("reports.view", "View school reports"),
)
ROLE_PERMISSION_CODES = {
    "proprietor": (
        "students.view",
        "classes.view",
        "staff.view",
        "attendance.view",
        "announcements.view",
        "syllabus.view",
        "staff_performance.view",
        "results.view",
        "finance.view",
        "finance.report",
        "reports.view",
        "students.documents.view",
        "users.manage_senior",
        "approvals.major_admin",
        "approvals.major_finance",
    ),
    "administrator": tuple(code for code, _description in PERMISSION_DEFINITIONS),
    "accountant": (
        "finance.view",
        "finance.manage",
        "finance.record_payment",
        "finance.adjust",
        "finance.reverse",
        "finance.report",
        "finance.reconcile",
        "announcements.view",
    ),
    "secretary": (
        "students.view",
        "students.create",
        "students.update",
        "students.documents.view",
        "students.documents.manage",
        "students.move",
        "classes.view",
        "staff.view",
        "announcements.manage",
        "announcements.view",
    ),
    "headteacher": (
        "students.view",
        "classes.view",
        "staff.view",
        "attendance.view",
        "attendance.review",
        "syllabus.view",
        "staff_performance.manage",
        "staff_performance.view",
        "results.view",
        "results.review",
        "results.approve",
        "results.publish",
        "assessments.manage",
        "reports.view",
        "announcements.view",
        "syllabus.view_assigned",
        "notifications.view",
    ),
    "class_teacher": (
        "classes.view_assigned",
        "attendance.view_assigned",
        "attendance.submit_assigned",
        "results.view",
        "results.comment_assigned",
        "assignments.manage_assigned",
        "timetable.view_assigned",
        "announcements.view",
        "syllabus.view_assigned",
        "notifications.view",
    ),
    "subject_teacher": (
        "classes.view_assigned",
        "attendance.view_assigned",
        "assessments.submit_assigned",
        "results.submit_assigned",
        "assignments.manage_assigned",
        "timetable.view_assigned",
        "announcements.view",
        "syllabus.view_assigned",
        "syllabus.update_assigned",
        "notifications.view",
    ),
}
ASSESSMENT_COMPONENTS = (
    {"key": "homework", "label": "Homework", "short_label": "HW", "count": 5, "maximum": Decimal("5"), "weight": Decimal("5")},
    {"key": "exercise", "label": "Class exercise", "short_label": "Exercise", "count": 5, "maximum": Decimal("5"), "weight": Decimal("5")},
    {"key": "test", "label": "Class test", "short_label": "Test", "count": 2, "maximum": Decimal("10"), "weight": Decimal("10")},
    {"key": "midterm", "label": "Midterm", "short_label": "Midterm", "count": 1, "maximum": Decimal("20"), "weight": Decimal("20")},
    {"key": "exam", "label": "End-term exam", "short_label": "Exam", "count": 1, "maximum": Decimal("100"), "weight": Decimal("60")},
)


def ensure_class_setup(db, grade_level, stream, created_at=None):
    if grade_level not in GRADE_LEVELS:
        raise ValueError("Choose a valid grade level.")
    stream = (stream or "").strip()
    created_at = created_at or datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT OR IGNORE INTO class_groups (grade_level, stream, created_at)
        VALUES (?, ?, ?)
        """,
        (grade_level, stream, created_at),
    )
    db.executemany(
        """
        INSERT OR IGNORE INTO subjects (grade_level, stream, name, created_at)
        VALUES (?, ?, ?, ?)
        """,
        [
            (grade_level, stream, subject, created_at)
            for subject in DEFAULT_SUBJECTS_BY_GRADE[grade_level]
        ],
    )


def seed_access_control(db):
    legacy_teacher = db.execute(
        "SELECT id FROM roles WHERE code = 'teacher'"
    ).fetchone()
    subject_teacher = db.execute(
        "SELECT id FROM roles WHERE code = 'subject_teacher'"
    ).fetchone()
    if legacy_teacher is not None and subject_teacher is None:
        db.execute(
            """
            UPDATE roles
            SET code = 'subject_teacher', name = 'Subject Teacher'
            WHERE id = ?
            """,
            (legacy_teacher["id"],),
        )

    parent_role = db.execute(
        "SELECT id FROM roles WHERE code = 'parent_guardian'"
    ).fetchone()
    if parent_role is not None:
        assigned_user = db.execute(
            "SELECT 1 FROM user_roles WHERE role_id = ? LIMIT 1",
            (parent_role["id"],),
        ).fetchone()
        if assigned_user is not None:
            raise RuntimeError(
                "The Parent/Guardian role cannot be retired while it is assigned to users."
            )
        db.execute(
            "DELETE FROM role_permissions WHERE role_id = ?",
            (parent_role["id"],),
        )
        db.execute("DELETE FROM roles WHERE id = ?", (parent_role["id"],))

    db.executemany(
        "INSERT OR IGNORE INTO roles (code, name) VALUES (?, ?)",
        ROLE_DEFINITIONS,
    )
    db.executemany(
        "INSERT OR IGNORE INTO permissions (code, description) VALUES (?, ?)",
        PERMISSION_DEFINITIONS,
    )

    role_ids = {
        row["code"]: row["id"]
        for row in db.execute("SELECT id, code FROM roles").fetchall()
    }
    permission_ids = {
        row["code"]: row["id"]
        for row in db.execute("SELECT id, code FROM permissions").fetchall()
    }
    for role_code, permission_codes in ROLE_PERMISSION_CODES.items():
        role_id = role_ids[role_code]
        db.executemany(
            """
            INSERT OR IGNORE INTO role_permissions (role_id, permission_id)
            VALUES (?, ?)
            """,
            [
                (role_id, permission_ids[permission_code])
                for permission_code in permission_codes
            ],
        )
    db.execute(
        """
        DELETE FROM role_permissions
        WHERE role_id = ? AND permission_id = ?
        """,
        (
            role_ids["subject_teacher"],
            permission_ids["assessments.manage"],
        ),
    )

    administrators = db.execute(
        "SELECT id, username, password_hash, created_at FROM administrators"
    ).fetchall()
    administrator_role_id = role_ids["administrator"]
    for administrator in administrators:
        user = db.execute(
            "SELECT id, password_hash FROM users WHERE username = ?",
            (administrator["username"],),
        ).fetchone()
        if user is None:
            db.execute(
                """
                INSERT INTO users (
                    id, username, password_hash, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, 1, ?, ?)
                """,
                (
                    administrator["id"],
                    administrator["username"],
                    administrator["password_hash"],
                    administrator["created_at"],
                    administrator["created_at"],
                ),
            )
            user_id = administrator["id"]
        else:
            if user["password_hash"] != administrator["password_hash"]:
                raise RuntimeError(
                    "A legacy administrator conflicts with an existing user account."
                )
            user_id = user["id"]
        db.execute(
            """
            INSERT OR IGNORE INTO user_roles (user_id, role_id, created_at)
            VALUES (?, ?, ?)
            """,
            (user_id, administrator_role_id, administrator["created_at"]),
        )

    if app.config.get("DATABASE_URL"):
        db.execute(
            """
            SELECT setval(
                pg_get_serial_sequence('users', 'id'),
                COALESCE(MAX(id), 1),
                MAX(id) IS NOT NULL
            )
            FROM users
            """
        )


def connect_db():
    database_url = app.config.get("DATABASE_URL")
    if database_url:
        return connect_postgres(database_url)

    connection = sqlite3.connect(app.config["DATABASE"])
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def init_db():
    with closing(connect_db()) as db, db:
        if app.config.get("DATABASE_URL"):
            initialize_postgres_schema(db)
        else:
            db.executescript(
                """
            CREATE TABLE IF NOT EXISTS administrators (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS roles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL UNIQUE
            );

            CREATE TABLE IF NOT EXISTS permissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS user_roles (
                user_id INTEGER NOT NULL REFERENCES users(id),
                role_id INTEGER NOT NULL REFERENCES roles(id),
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, role_id)
            );

            CREATE TABLE IF NOT EXISTS role_permissions (
                role_id INTEGER NOT NULL REFERENCES roles(id),
                permission_id INTEGER NOT NULL REFERENCES permissions(id),
                PRIMARY KEY (role_id, permission_id)
            );

            CREATE TABLE IF NOT EXISTS staff (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
                staff_number TEXT NOT NULL COLLATE NOCASE UNIQUE,
                first_name TEXT NOT NULL,
                last_name TEXT NOT NULL,
                job_title TEXT NOT NULL,
                staff_type TEXT NOT NULL CHECK (staff_type IN ('teaching', 'non_teaching')),
                phone TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS user_roles_by_role
                ON user_roles(role_id, user_id);
            CREATE INDEX IF NOT EXISTS role_permissions_by_permission
                ON role_permissions(permission_id, role_id);

            CREATE TABLE IF NOT EXISTS teacher_assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                staff_id INTEGER NOT NULL REFERENCES staff(id),
                class_group_id INTEGER NOT NULL REFERENCES class_groups(id),
                subject_id INTEGER REFERENCES subjects(id),
                academic_year TEXT NOT NULL,
                role_code TEXT NOT NULL CHECK (
                    role_code IN ('class_teacher', 'subject_teacher')
                ),
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                created_by INTEGER NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL,
                CHECK (
                    (role_code = 'class_teacher' AND subject_id IS NULL)
                    OR (role_code = 'subject_teacher' AND subject_id IS NOT NULL)
                )
            );

            CREATE INDEX IF NOT EXISTS teacher_assignments_by_staff
                ON teacher_assignments(staff_id, academic_year, is_active);
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_class_teacher_per_class_year
                ON teacher_assignments(class_group_id, academic_year)
                WHERE role_code = 'class_teacher' AND is_active = 1;
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_subject_teacher_per_class_year
                ON teacher_assignments(class_group_id, subject_id, academic_year)
                WHERE role_code = 'subject_teacher' AND is_active = 1;

            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admission_number TEXT NOT NULL COLLATE NOCASE UNIQUE,
                first_name TEXT NOT NULL,
                last_name TEXT NOT NULL,
                grade_level TEXT NOT NULL,
                stream TEXT NOT NULL DEFAULT '',
                guardian_name TEXT NOT NULL,
                guardian_phone TEXT NOT NULL,
                guardian_email TEXT NOT NULL DEFAULT '',
                enrollment_date TEXT NOT NULL,
                gender TEXT NOT NULL DEFAULT '',
                admission_number_is_temporary INTEGER NOT NULL DEFAULT 0,
                archived_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS academic_terms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                academic_year TEXT NOT NULL,
                name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'other'
                    CHECK (role IN ('current', 'next', 'other')),
                is_closed INTEGER NOT NULL DEFAULT 0 CHECK (is_closed IN (0, 1)),
                end_date TEXT,
                created_at TEXT NOT NULL,
                UNIQUE (academic_year, name)
            );

            CREATE UNIQUE INDEX IF NOT EXISTS one_current_term
                ON academic_terms(role) WHERE role = 'current';
            CREATE UNIQUE INDEX IF NOT EXISTS one_next_term
                ON academic_terms(role) WHERE role = 'next';

            CREATE TABLE IF NOT EXISTS class_groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                grade_level TEXT NOT NULL,
                stream TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE (grade_level, stream)
            );

            CREATE TABLE IF NOT EXISTS subjects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                grade_level TEXT NOT NULL,
                stream TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL COLLATE NOCASE,
                created_at TEXT NOT NULL,
                UNIQUE (grade_level, stream, name)
            );

            CREATE TABLE IF NOT EXISTS assessment_scores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                term_id INTEGER NOT NULL REFERENCES academic_terms(id),
                subject_id INTEGER NOT NULL REFERENCES subjects(id),
                student_id INTEGER NOT NULL REFERENCES students(id),
                homework_score REAL NOT NULL CHECK (homework_score BETWEEN 0 AND 10),
                class_exercise_score REAL NOT NULL CHECK (class_exercise_score BETWEEN 0 AND 5),
                class_test_score REAL NOT NULL CHECK (class_test_score BETWEEN 0 AND 10),
                midterm_score REAL NOT NULL CHECK (midterm_score BETWEEN 0 AND 15),
                final_exam_score REAL NOT NULL CHECK (final_exam_score BETWEEN 0 AND 100),
                updated_at TEXT NOT NULL,
                UNIQUE (term_id, subject_id, student_id)
            );

            CREATE TABLE IF NOT EXISTS assessment_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                term_id INTEGER NOT NULL REFERENCES academic_terms(id),
                subject_id INTEGER NOT NULL REFERENCES subjects(id),
                student_id INTEGER NOT NULL REFERENCES students(id),
                component TEXT NOT NULL
                    CHECK (component IN ('homework', 'exercise', 'test', 'midterm', 'exam')),
                item_number INTEGER NOT NULL,
                score REAL NOT NULL CHECK (score >= 0),
                maximum REAL NOT NULL CHECK (maximum > 0),
                updated_at TEXT NOT NULL,
                CHECK (score <= maximum),
                CHECK (
                    (component IN ('homework', 'exercise') AND item_number BETWEEN 1 AND 5)
                    OR (component = 'test' AND item_number BETWEEN 1 AND 2)
                    OR (component IN ('midterm', 'exam') AND item_number = 1)
                ),
                UNIQUE (term_id, subject_id, student_id, component, item_number)
            );

            CREATE TABLE IF NOT EXISTS result_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                term_id INTEGER NOT NULL REFERENCES academic_terms(id),
                class_group_id INTEGER NOT NULL REFERENCES class_groups(id),
                subject_id INTEGER NOT NULL REFERENCES subjects(id),
                status TEXT NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'submitted', 'reviewed', 'approved', 'published')),
                submitted_by INTEGER REFERENCES users(id),
                submitted_at TEXT,
                reviewed_by INTEGER REFERENCES users(id),
                reviewed_at TEXT,
                approved_by INTEGER REFERENCES users(id),
                approved_at TEXT,
                published_by INTEGER REFERENCES users(id),
                published_at TEXT,
                updated_at TEXT NOT NULL,
                UNIQUE (term_id, class_group_id, subject_id)
            );

            CREATE INDEX IF NOT EXISTS result_submissions_by_status
                ON result_submissions(status, term_id, class_group_id);

            CREATE TABLE IF NOT EXISTS result_audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                result_submission_id INTEGER REFERENCES result_submissions(id),
                actor_user_id INTEGER NOT NULL REFERENCES users(id),
                action TEXT NOT NULL,
                student_id INTEGER REFERENCES students(id),
                component TEXT,
                item_number INTEGER,
                previous_score REAL,
                new_score REAL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS result_audit_by_submission
                ON result_audit_events(result_submission_id, created_at);

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                link TEXT NOT NULL DEFAULT '',
                is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS notifications_by_user
                ON notifications(user_id, is_read, created_at);

            CREATE TABLE IF NOT EXISTS student_fees (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL REFERENCES students(id),
                term_id INTEGER NOT NULL REFERENCES academic_terms(id),
                amount_due_pesewas INTEGER NOT NULL CHECK (amount_due_pesewas >= 0),
                updated_at TEXT NOT NULL,
                UNIQUE (student_id, term_id)
            );

            CREATE TABLE IF NOT EXISTS student_fee_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_fee_id INTEGER NOT NULL REFERENCES student_fees(id),
                category TEXT NOT NULL CHECK (
                    category IN ('school_fee', 'tuition', 'materials', 'examination',
                                 'transport', 'activities', 'other')
                ),
                description TEXT NOT NULL DEFAULT '',
                amount_pesewas INTEGER NOT NULL CHECK (amount_pesewas > 0),
                created_by INTEGER NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS fee_payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_fee_id INTEGER NOT NULL REFERENCES student_fees(id),
                amount_pesewas INTEGER NOT NULL CHECK (amount_pesewas > 0),
                paid_on TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS payment_details (
                fee_payment_id INTEGER PRIMARY KEY REFERENCES fee_payments(id),
                receipt_number TEXT NOT NULL UNIQUE,
                payment_method TEXT NOT NULL CHECK (
                    payment_method IN ('cash', 'mobile_money', 'bank', 'cheque', 'other')
                ),
                reference TEXT NOT NULL DEFAULT '',
                recorded_by INTEGER NOT NULL REFERENCES users(id),
                reconciled_at TEXT,
                reconciled_by INTEGER REFERENCES users(id),
                reversed_at TEXT,
                reversed_by INTEGER REFERENCES users(id),
                reversal_reason TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS financial_adjustments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_fee_id INTEGER NOT NULL REFERENCES student_fees(id),
                adjustment_type TEXT NOT NULL CHECK (
                    adjustment_type IN ('discount', 'scholarship', 'concession')
                ),
                amount_pesewas INTEGER NOT NULL CHECK (amount_pesewas > 0),
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending' CHECK (
                    status IN ('pending', 'approved', 'rejected')
                ),
                requested_by INTEGER NOT NULL REFERENCES users(id),
                decided_by INTEGER REFERENCES users(id),
                decided_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS school_expenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                payee TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL,
                amount_pesewas INTEGER NOT NULL CHECK (amount_pesewas > 0),
                expense_date TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending' CHECK (
                    status IN ('pending', 'approved', 'rejected')
                ),
                submitted_by INTEGER NOT NULL REFERENCES users(id),
                decided_by INTEGER REFERENCES users(id),
                decided_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS attendance_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                class_group_id INTEGER NOT NULL REFERENCES class_groups(id),
                student_id INTEGER NOT NULL REFERENCES students(id),
                attendance_date TEXT NOT NULL,
                status TEXT NOT NULL CHECK (
                    status IN ('present', 'absent', 'late', 'excused')
                ),
                note TEXT NOT NULL DEFAULT '',
                marked_by INTEGER NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (student_id, attendance_date)
            );

            CREATE INDEX IF NOT EXISTS attendance_by_class_date
                ON attendance_records(class_group_id, attendance_date, status);

            CREATE TABLE IF NOT EXISTS attendance_registers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                class_group_id INTEGER NOT NULL REFERENCES class_groups(id),
                attendance_date TEXT NOT NULL,
                academic_year TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'submitted' CHECK (
                    status IN ('submitted', 'reviewed')
                ),
                submitted_by INTEGER NOT NULL REFERENCES users(id),
                submitted_at TEXT NOT NULL,
                reviewed_by INTEGER REFERENCES users(id),
                reviewed_at TEXT,
                UNIQUE (class_group_id, attendance_date)
            );

            CREATE TABLE IF NOT EXISTS school_announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                audience TEXT NOT NULL CHECK (
                    audience IN ('all', 'teachers', 'management', 'role')
                ),
                audience_role TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'draft' CHECK (
                    status IN ('draft', 'published', 'archived')
                ),
                created_by INTEGER NOT NULL REFERENCES users(id),
                published_by INTEGER REFERENCES users(id),
                created_at TEXT NOT NULL,
                published_at TEXT
            );

            CREATE INDEX IF NOT EXISTS announcements_by_status
                ON school_announcements(status, published_at);

            CREATE TABLE IF NOT EXISTS syllabus_coverage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                staff_id INTEGER NOT NULL REFERENCES staff(id),
                class_group_id INTEGER NOT NULL REFERENCES class_groups(id),
                subject_id INTEGER NOT NULL REFERENCES subjects(id),
                academic_year TEXT NOT NULL,
                topic TEXT NOT NULL,
                taught_on TEXT NOT NULL,
                progress_note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE (staff_id, class_group_id, subject_id, taught_on, topic)
            );

            CREATE TABLE IF NOT EXISTS staff_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                staff_id INTEGER NOT NULL REFERENCES staff(id),
                review_period TEXT NOT NULL,
                strengths TEXT NOT NULL,
                improvement_areas TEXT NOT NULL,
                recommendations TEXT NOT NULL DEFAULT '',
                reviewer_id INTEGER NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (staff_id, review_period)
            );

            CREATE TABLE IF NOT EXISTS student_documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL REFERENCES students(id),
                document_type TEXT NOT NULL CHECK (
                    document_type IN ('photograph', 'birth_record', 'transfer_record', 'other')
                ),
                original_filename TEXT NOT NULL,
                stored_filename TEXT NOT NULL UNIQUE,
                content_type TEXT NOT NULL,
                uploaded_by INTEGER NOT NULL REFERENCES users(id),
                uploaded_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS student_guardians (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL REFERENCES students(id),
                full_name TEXT NOT NULL,
                relationship TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                created_by INTEGER NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS student_movement_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL REFERENCES students(id),
                action TEXT NOT NULL CHECK (
                    action IN ('transfer', 'withdrawal', 'restoration')
                ),
                from_grade TEXT NOT NULL DEFAULT '',
                from_stream TEXT NOT NULL DEFAULT '',
                to_grade TEXT NOT NULL DEFAULT '',
                to_stream TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL,
                action_date TEXT NOT NULL,
                recorded_by INTEGER NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL
            );
            """
        )
        user_columns = (
            postgres_table_columns(db, "users")
            if app.config.get("DATABASE_URL")
            else {column["name"] for column in db.execute("PRAGMA table_info(users)").fetchall()}
        )
        if "must_change_password" not in user_columns:
            db.execute(
                """
                ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0
                    CHECK (must_change_password IN (0, 1))
                """
            )
        student_columns = (
            postgres_table_columns(db, "students")
            if app.config.get("DATABASE_URL")
            else {column["name"] for column in db.execute("PRAGMA table_info(students)").fetchall()}
        )
        if "gender" not in student_columns:
            db.execute("ALTER TABLE students ADD COLUMN gender TEXT NOT NULL DEFAULT ''")
        if "admission_number_is_temporary" not in student_columns:
            db.execute(
                "ALTER TABLE students ADD COLUMN admission_number_is_temporary INTEGER NOT NULL DEFAULT 0"
            )
        term_columns = (
            postgres_table_columns(db, "academic_terms")
            if app.config.get("DATABASE_URL")
            else {column["name"] for column in db.execute("PRAGMA table_info(academic_terms)").fetchall()}
        )
        if "is_closed" not in term_columns:
            db.execute("ALTER TABLE academic_terms ADD COLUMN is_closed INTEGER NOT NULL DEFAULT 0")
        if "end_date" not in term_columns:
            db.execute("ALTER TABLE academic_terms ADD COLUMN end_date TEXT")
        legacy_scores = db.execute("SELECT * FROM assessment_scores").fetchall()
        legacy_components = (
            ("homework", "homework_score", Decimal("10"), Decimal("5")),
            ("exercise", "class_exercise_score", Decimal("5"), Decimal("5")),
            ("test", "class_test_score", Decimal("10"), Decimal("10")),
            ("midterm", "midterm_score", Decimal("15"), Decimal("20")),
            ("exam", "final_exam_score", Decimal("100"), Decimal("100")),
        )
        for legacy_score in legacy_scores:
            db.executemany(
                """
                INSERT OR IGNORE INTO assessment_entries (
                    term_id, subject_id, student_id, component, item_number,
                    score, maximum, updated_at
                ) VALUES (?, ?, ?, ?, 1, ?, ?, ?)
                """,
                [
                    (
                        legacy_score["term_id"],
                        legacy_score["subject_id"],
                        legacy_score["student_id"],
                        component,
                        float(
                            (
                                Decimal(str(legacy_score[score_column]))
                                / old_maximum
                                * maximum
                            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                        ),
                        float(maximum),
                        legacy_score["updated_at"],
                    )
                    for component, score_column, old_maximum, maximum in legacy_components
                ],
            )
        for component in ASSESSMENT_COMPONENTS:
            for entry in db.execute(
                """
                SELECT id, score, maximum FROM assessment_entries
                WHERE component = ?
                """,
                (component["key"],),
            ).fetchall():
                old_maximum = Decimal(str(entry["maximum"]))
                if old_maximum != component["maximum"]:
                    normalized_score = (
                        Decimal(str(entry["score"]))
                        / old_maximum
                        * component["maximum"]
                    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    db.execute(
                        """
                        UPDATE assessment_entries SET score = ?, maximum = ?
                        WHERE id = ?
                        """,
                        (
                            float(normalized_score),
                            float(component["maximum"]),
                            entry["id"],
                        ),
                    )
        legacy_subjects = db.execute(
            "SELECT id, grade_level, stream, name FROM subjects"
        ).fetchall()
        for subject in legacy_subjects:
            if subject["name"] == "ICT/Computing":
                target_name = "ICT"
            elif (
                subject["grade_level"].startswith("Upper Primary")
                and subject["name"] == "Science"
            ):
                target_name = "Natural Science"
            else:
                continue
            duplicate = db.execute(
                """
                SELECT 1 FROM subjects
                WHERE grade_level = ? AND stream = ? AND name = ? AND id != ?
                """,
                (
                    subject["grade_level"],
                    subject["stream"],
                    target_name,
                    subject["id"],
                ),
            ).fetchone()
            if duplicate is None:
                db.execute(
                    "UPDATE subjects SET name = ? WHERE id = ?",
                    (target_name, subject["id"]),
                )
        db.execute(
            """
            DELETE FROM subjects
            WHERE grade_level IN ('JHS 1', 'JHS 2', 'JHS 3')
              AND name = 'Career Technology'
              AND NOT EXISTS (
                  SELECT 1 FROM assessment_scores
                  WHERE assessment_scores.subject_id = subjects.id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM assessment_entries
                  WHERE assessment_entries.subject_id = subjects.id
              )
            """
        )
        setup_time = datetime.now(timezone.utc).isoformat()
        for grade_level in GRADE_LEVELS:
            ensure_class_setup(db, grade_level, "", setup_time)
        for student_class in db.execute(
            "SELECT DISTINCT grade_level, stream FROM students"
        ).fetchall():
            if student_class["grade_level"] in GRADE_LEVELS:
                    ensure_class_setup(
                        db,
                        student_class["grade_level"],
                        student_class["stream"],
                        setup_time,
                    )
        for term in db.execute(
            "SELECT * FROM academic_terms WHERE name IN (?, ?)",
            ACADEMIC_TERM_NAMES,
        ).fetchall():
            companion_name = (
                "Term 2" if term["name"] == "Term 1" else "Term 1"
            )
            companion = db.execute(
                """
                SELECT id FROM academic_terms
                WHERE academic_year = ? AND name = ?
                """,
                (term["academic_year"], companion_name),
            ).fetchone()
            if companion is not None:
                continue
            companion_role = "other"
            if (
                term["name"] == "Term 1"
                and term["role"] == "current"
                and not term["is_closed"]
                and db.execute(
                    "SELECT 1 FROM academic_terms WHERE role = 'next'"
                ).fetchone() is None
            ):
                companion_role = "next"
            elif (
                term["name"] == "Term 2"
                and term["role"] == "next"
                and not term["is_closed"]
                and db.execute(
                    "SELECT 1 FROM academic_terms WHERE role = 'current'"
                ).fetchone() is None
            ):
                companion_role = "current"
            db.execute(
                """
                INSERT INTO academic_terms (
                    academic_year, name, role, created_at
                ) VALUES (?, ?, ?, ?)
                """,
                (term["academic_year"], companion_name, companion_role, setup_time),
            )
        seed_access_control(db)


init_db()


def admin_exists():
    with closing(connect_db()) as db:
        return db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def get_db():
    if "db" not in g:
        g.db = connect_db()
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@app.before_request
def protect_requests():
    if request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        session_token = session.get("csrf_token", "")
        if not session_token or not hmac.compare_digest(submitted_token, session_token):
            abort(400, description="Your form session expired. Please go back, refresh, and try again.")

    if request.endpoint != "static" and request.method in ("GET", "HEAD"):
        session.setdefault("csrf_token", secrets.token_urlsafe(32))

    user_id = session.get("user_id")
    legacy_administrator_id = session.get("administrator_id")
    if user_id is None and legacy_administrator_id is not None:
        user_id = legacy_administrator_id
    g.administrator = None
    g.user = None
    g.permissions = frozenset()
    g.role_codes = frozenset()
    g.role_names = ()
    if user_id is not None:
        g.user = get_db().execute(
            """
            SELECT id, username, is_active, must_change_password
            FROM users
            WHERE id = ? AND is_active = 1
            """,
            (user_id,),
        ).fetchone()
        if g.user is None:
            session.clear()
        else:
            g.administrator = g.user
            session["user_id"] = g.user["id"]
            session.pop("administrator_id", None)
            role_rows = get_db().execute(
                """
                SELECT roles.code, roles.name
                FROM roles
                JOIN user_roles ON user_roles.role_id = roles.id
                WHERE user_roles.user_id = ?
                ORDER BY roles.name
                """,
                (g.user["id"],),
            ).fetchall()
            g.role_codes = frozenset(row["code"] for row in role_rows)
            g.role_names = tuple(row["name"] for row in role_rows)
            g.permissions = frozenset(
                row["code"]
                for row in get_db().execute(
                    """
                    SELECT DISTINCT permissions.code
                    FROM permissions
                    JOIN role_permissions
                        ON role_permissions.permission_id = permissions.id
                    JOIN user_roles ON user_roles.role_id = role_permissions.role_id
                    WHERE user_roles.user_id = ?
                    """,
                    (g.user["id"],),
                ).fetchall()
            )

    if request.endpoint not in ("static", "setup", "login") and g.user is None:
        return redirect(url_for("setup" if not admin_exists() else "login"))
    if (
        g.user is not None
        and g.user["must_change_password"]
        and request.endpoint not in ("change_password", "logout", "static")
    ):
        return redirect(url_for("change_password"))


@app.after_request
def set_security_headers(response):
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Cache-Control"] = "no-store"
    return response


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped_view


def permission_required(permission):
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("login"))
            if permission not in g.permissions:
                abort(403)
            return view(*args, **kwargs)

        return wrapped_view

    return decorator


def permission_required_any(*permissions):
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("login"))
            if not any(permission in g.permissions for permission in permissions):
                abort(403)
            return view(*args, **kwargs)

        return wrapped_view

    return decorator


def has_teacher_assignment(db, user_id, term, grade_level, stream, subject_id):
    if term is None:
        return False
    return db.execute(
        """
        SELECT 1
        FROM teacher_assignments
        JOIN staff ON staff.id = teacher_assignments.staff_id
        JOIN class_groups ON class_groups.id = teacher_assignments.class_group_id
        WHERE staff.user_id = ? AND staff.is_active = 1
          AND teacher_assignments.is_active = 1
          AND teacher_assignments.role_code = 'subject_teacher'
          AND teacher_assignments.academic_year = ?
          AND class_groups.grade_level = ? AND class_groups.stream = ?
          AND teacher_assignments.subject_id = ?
        LIMIT 1
        """,
        (user_id, term["academic_year"], grade_level, stream, subject_id),
    ).fetchone() is not None


def get_result_submission(db, term_id, grade_level, stream, subject_id):
    return db.execute(
        """
        SELECT result_submissions.*, class_groups.id AS class_group_id
        FROM result_submissions
        JOIN class_groups ON class_groups.id = result_submissions.class_group_id
        WHERE result_submissions.term_id = ?
          AND class_groups.grade_level = ? AND class_groups.stream = ?
          AND result_submissions.subject_id = ?
        """,
        (term_id, grade_level, stream, subject_id),
    ).fetchone()


def record_result_audit(
    db,
    *,
    submission_id,
    actor_user_id,
    action,
    created_at,
    student_id=None,
    component=None,
    item_number=None,
    previous_score=None,
    new_score=None,
    note="",
):
    db.execute(
        """
        INSERT INTO result_audit_events (
            result_submission_id, actor_user_id, action, student_id,
            component, item_number, previous_score, new_score, note, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            submission_id,
            actor_user_id,
            action,
            student_id,
            component,
            item_number,
            previous_score,
            new_score,
            note,
            created_at,
        ),
    )


def validate_student_form():
    values = {
        "admission_number": request.form.get("admission_number", "").strip(),
        "first_name": request.form.get("first_name", "").strip(),
        "last_name": request.form.get("last_name", "").strip(),
        "grade_level": request.form.get("grade_level", "").strip(),
        "stream": request.form.get("stream", "").strip(),
        "guardian_name": request.form.get("guardian_name", "").strip(),
        "guardian_phone": request.form.get("guardian_phone", "").strip(),
        "guardian_email": request.form.get("guardian_email", "").strip(),
        "enrollment_date": request.form.get("enrollment_date", "").strip(),
        "gender": request.form.get("gender", "").strip(),
    }

    limits = {
        "admission_number": 40,
        "first_name": 80,
        "last_name": 160,
        "stream": 32,
        "guardian_name": 100,
        "guardian_phone": 40,
        "guardian_email": 120,
    }
    for field, limit in limits.items():
        if len(values[field]) > limit:
            return values, "One or more fields are too long. Please check the form and try again."

    required_fields = ("admission_number", "first_name", "last_name", "grade_level")
    if any(not values[field] for field in required_fields):
        return values, "Please complete all required fields."
    if values["grade_level"] not in GRADE_LEVELS:
        return values, "Please choose a valid grade level."
    if values["gender"] not in ("", "Boy", "Girl"):
        return values, "Please choose a valid gender value or leave it blank."
    if values["enrollment_date"]:
        try:
            date.fromisoformat(values["enrollment_date"])
        except ValueError:
            return values, "Please enter a valid enrollment date."
    if values["guardian_email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values["guardian_email"]):
        return values, "Please enter a valid guardian email address."

    return values, None


def class_label(grade_level, stream):
    return f"{grade_level} · {stream}" if stream else f"{grade_level} · No stream"


def get_class_groups(db):
    rows = db.execute(
        """
        SELECT class_groups.id, class_groups.grade_level, class_groups.stream,
               COUNT(DISTINCT students.id) AS student_count,
               COUNT(DISTINCT subjects.id) AS subject_count
        FROM class_groups
        LEFT JOIN students
          ON students.grade_level = class_groups.grade_level
         AND students.stream = class_groups.stream
         AND students.archived_at IS NULL
        LEFT JOIN subjects
          ON subjects.grade_level = class_groups.grade_level
         AND subjects.stream = class_groups.stream
        GROUP BY class_groups.id
        """
    ).fetchall()
    grade_order = {grade: index for index, grade in enumerate(GRADE_LEVELS)}
    return sorted(
        rows,
        key=lambda row: (
            grade_order.get(row["grade_level"], len(grade_order)),
            row["stream"].casefold(),
        ),
    )


def get_class_students(db, grade_level, stream):
    return db.execute(
        """
        SELECT * FROM students
        WHERE archived_at IS NULL AND grade_level = ? AND stream = ?
        ORDER BY last_name COLLATE NOCASE, first_name COLLATE NOCASE
        """,
        (grade_level, stream),
    ).fetchall()


def summarize_assessment(entries):
    entries_by_component = {}
    for entry in entries:
        entries_by_component.setdefault(entry["component"], []).append(entry)

    summaries = {}
    complete = True
    total = Decimal("0")
    for component in ASSESSMENT_COMPONENTS:
        component_entries = entries_by_component.get(component["key"], [])
        earned = sum(
            (Decimal(str(entry["score"])) for entry in component_entries),
            Decimal("0"),
        )
        possible = sum(
            (Decimal(str(entry["maximum"])) for entry in component_entries),
            Decimal("0"),
        )
        contribution = (
            earned / possible * component["weight"]
            if possible > 0
            else None
        )
        if len(component_entries) != component["count"]:
            complete = False
        if contribution is not None:
            total += contribution
        summaries[component["key"]] = {
            "earned": earned,
            "possible": possible,
            "weight": component["weight"],
            "contribution": contribution,
            "entry_count": len(component_entries),
        }

    return {
        "components": summaries,
        "complete": complete,
        "final_score": (
            float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            if complete
            else None
        ),
    }


def final_subject_score(entries):
    return summarize_assessment(entries)["final_score"]


def teacher_remark_for_average(average):
    if average is None:
        return "Remark pending completion of all subject marks."
    if average >= 80:
        return "Excellent performance; keep up the strong effort."
    if average >= 70:
        return "Very good progress; continue working consistently."
    if average >= 60:
        return "Good progress; focus on subjects needing improvement."
    if average >= 50:
        return "Satisfactory effort; regular practice will help."
    return "Needs additional support and consistent practice."


def build_class_report(db, term_id, grade_level, stream, *, published_only=False):
    students = get_class_students(db, grade_level, stream)
    subjects = db.execute(
        """
        SELECT * FROM subjects
        WHERE grade_level = ? AND stream = ?
        ORDER BY name COLLATE NOCASE
        """,
        (grade_level, stream),
    ).fetchall()
    entries = db.execute(
        """
        SELECT assessment_entries.*, subjects.name AS subject_name
        FROM assessment_entries
        JOIN subjects ON subjects.id = assessment_entries.subject_id
        WHERE assessment_entries.term_id = ?
          AND subjects.grade_level = ?
          AND subjects.stream = ?
          AND (
              ? = 0 OR EXISTS (
                  SELECT 1 FROM result_submissions
                  WHERE result_submissions.term_id = assessment_entries.term_id
                    AND result_submissions.subject_id = assessment_entries.subject_id
                    AND result_submissions.status = 'published'
              )
          )
        """,
        (term_id, grade_level, stream, int(published_only)),
    ).fetchall()
    submission_rows = db.execute(
        """
        SELECT result_submissions.subject_id, result_submissions.status
        FROM result_submissions
        JOIN class_groups ON class_groups.id = result_submissions.class_group_id
        WHERE result_submissions.term_id = ?
          AND class_groups.grade_level = ? AND class_groups.stream = ?
        """,
        (term_id, grade_level, stream),
    ).fetchall()
    submission_status = {
        row["subject_id"]: row["status"] for row in submission_rows
    }
    entries_by_student = {}
    for entry in entries:
        entries_by_student.setdefault(entry["student_id"], {}).setdefault(
            entry["subject_id"], []
        ).append(entry)

    reports = []
    for student in students:
        subject_results = []
        total = 0.0
        complete = bool(subjects)
        for subject in subjects:
            subject_entries = entries_by_student.get(student["id"], {}).get(
                subject["id"], []
            )
            summary = summarize_assessment(subject_entries)
            final_score = final_subject_score(subject_entries)
            result = {
                "subject": subject,
                "scores": subject_entries,
                "breakdown": summary["components"],
                "complete": summary["complete"],
                "final_score": final_score,
                "position": None,
                "status": submission_status.get(subject["id"], "draft"),
            }
            subject_results.append(result)
            if final_score is None:
                complete = False
            else:
                total += final_score
        average = round(total / len(subjects), 2) if complete else None
        reports.append(
            {
                "student": student,
                "subjects": subject_results,
                "average": average,
                "position": None,
            }
        )

    for subject_index in range(len(subjects)):
        subject_scores = [
            report["subjects"][subject_index]["final_score"]
            for report in reports
            if report["subjects"][subject_index]["final_score"] is not None
        ]
        for report in reports:
            subject_score = report["subjects"][subject_index]["final_score"]
            if subject_score is not None:
                report["subjects"][subject_index]["position"] = (
                    1 + sum(score > subject_score for score in subject_scores)
                )

    complete_averages = [
        report["average"] for report in reports if report["average"] is not None
    ]
    for report in reports:
        if report["average"] is not None:
            report["position"] = (
                1 + sum(average > report["average"] for average in complete_averages)
            )
        report["teacher_remark"] = teacher_remark_for_average(report["average"])
    return students, subjects, reports


def parse_pesewas(value, *, allow_zero=True):
    try:
        amount = Decimal(value.strip())
    except (AttributeError, InvalidOperation):
        return None
    if not amount.is_finite() or amount < 0 or (not allow_zero and amount == 0):
        return None
    rounded = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return int(rounded * 100)


@app.route("/")
@login_required
def dashboard():
    if "class_teacher" in g.role_codes or "subject_teacher" in g.role_codes:
        return redirect(url_for("my_classes"))

    role_priority = (
        "proprietor",
        "administrator",
        "accountant",
        "secretary",
        "headteacher",
    )
    role_code = next(
        (code for code in role_priority if code in g.role_codes),
        None,
    )
    if role_code is None:
        abort(403)

    db = get_db()
    active_students = db.execute(
        "SELECT COUNT(*) FROM students WHERE archived_at IS NULL"
    ).fetchone()[0]
    pending_result_reviews = db.execute(
    "SELECT COUNT(*) FROM result_submissions WHERE status = 'submitted'"
    ).fetchone()[0]
    archived_students = db.execute(
        "SELECT COUNT(*) FROM students WHERE archived_at IS NOT NULL"
    ).fetchone()[0]
    incomplete_students = db.execute(
        """
        SELECT COUNT(*) FROM students
        WHERE archived_at IS NULL
          AND (
              admission_number_is_temporary = 1 OR guardian_name = ''
              OR guardian_phone = '' OR enrollment_date = ''
          )
        """
    ).fetchone()[0]
    staff_count = db.execute(
        "SELECT COUNT(*) FROM staff WHERE is_active = 1"
    ).fetchone()[0]
    class_count = db.execute("SELECT COUNT(*) FROM class_groups").fetchone()[0]
    assignment_count = db.execute(
        """
        SELECT COUNT(*) FROM teacher_assignments
        WHERE is_active = 1 AND academic_year = COALESCE(
            (SELECT academic_year FROM academic_terms WHERE role = 'current'),
            ''
        )
        """
    ).fetchone()[0]
    current_term = db.execute(
        "SELECT * FROM academic_terms WHERE role = 'current'"
    ).fetchone()
    fee_totals = {}
    for role in ("current", "next"):
        term = db.execute(
            "SELECT id, academic_year, name FROM academic_terms WHERE role = ?",
            (role,),
        ).fetchone()
        if term is None:
            fee_totals[role] = {"term": None, "due": 0, "paid": 0, "balance": 0}
            continue
        fee = db.execute(
            """
            SELECT COALESCE(SUM(
                       student_fees.amount_due_pesewas - COALESCE(adjustment_totals.adjusted, 0)
                   ), 0) AS due,
                   COALESCE(SUM(paid_totals.paid), 0) AS paid
            FROM student_fees
            LEFT JOIN (
                SELECT fee_payments.student_fee_id, SUM(fee_payments.amount_pesewas) AS paid
                FROM fee_payments
                LEFT JOIN payment_details
                    ON payment_details.fee_payment_id = fee_payments.id
                WHERE payment_details.reversed_at IS NULL
                GROUP BY fee_payments.student_fee_id
            ) AS paid_totals ON paid_totals.student_fee_id = student_fees.id
            LEFT JOIN (
                SELECT student_fee_id, SUM(amount_pesewas) AS adjusted
                FROM financial_adjustments
                WHERE status = 'approved'
                GROUP BY student_fee_id
            ) AS adjustment_totals ON adjustment_totals.student_fee_id = student_fees.id
            WHERE student_fees.term_id = ?
            """,
            (term["id"],),
        ).fetchone()
        fee_totals[role] = {
            "term": term,
            "due": fee["due"],
            "paid": fee["paid"],
            "balance": fee["due"] - fee["paid"],
        }

    assessment_entries = 0
    complete_subject_results = 0
    if current_term is not None:
        assessment_entries = db.execute(
            "SELECT COUNT(*) FROM assessment_entries WHERE term_id = ?",
            (current_term["id"],),
        ).fetchone()[0]
        complete_subject_results = db.execute(
            """
            SELECT COUNT(*) FROM (
                SELECT student_id, subject_id
                FROM assessment_entries
                WHERE term_id = ?
                GROUP BY student_id, subject_id
                HAVING COUNT(*) = 14
            ) AS completed
            """,
            (current_term["id"],),
        ).fetchone()[0]
    grade_counts = db.execute(
        """
        SELECT grade_level, COUNT(*) AS student_count
        FROM students
        WHERE archived_at IS NULL
        GROUP BY grade_level
        ORDER BY grade_level
        """
    ).fetchall()

    dashboard_data = {
        "proprietor": {
            "title": "Proprietor dashboard",
            "eyebrow": "SCHOOL-WIDE OVERSIGHT",
            "description": "Review enrolment, staffing, finance, and academic activity across Bernavi.",
            "cards": [
                {"label": "Active students", "value": active_students, "detail": "Current enrolment"},
                {"label": "Active staff", "value": staff_count, "detail": "Staff accounts and profiles"},
                {"label": "Fees collected", "value": money_text(fee_totals["current"]["paid"]), "detail": "Current term"},
                {"label": "Fees outstanding", "value": money_text(fee_totals["current"]["balance"]), "detail": "Current term"},
                {"label": "Complete subject results", "value": complete_subject_results, "detail": "All 14 assessment entries recorded"},
                {"label": "Awaiting review", "value": pending_result_reviews, "detail": "Subject results submitted"},
            ],
            "sections": [
                {
                    "title": "Financial oversight",
                    "description": "Review fee income, approved expenditure, adjustment requests, and payment reconciliation.",
                    "links": [("Fee records", "fees"), ("Financial report", "finance_office")],
                },
                {
                    "title": "Academic oversight",
                    "description": "Review published class results alongside student enrolment and class structures.",
                    "links": [("Term reports", "reports"), ("Classes", "classes")],
                },
                {
                    "title": "Operations",
                    "description": "Review school attendance, syllabus coverage, staff reviews, and published announcements.",
                    "links": [("Attendance", "attendance"), ("Syllabus coverage", "syllabus_coverage"), ("Staff reviews", "staff_performance"), ("Announcements", "announcements")],
                },
            ],
        },
        "administrator": {
            "title": "Administrator dashboard",
            "eyebrow": "SCHOOL OPERATIONS",
            "description": "Manage student records, classes, terms, staff accounts, and teacher assignments.",
            "cards": [
                {"label": "Active students", "value": active_students, "detail": "Current enrolment"},
                {"label": "Records needing details", "value": incomplete_students, "detail": "Guardian, date, or provisional ID"},
                {"label": "Class groups", "value": class_count, "detail": "Configured classes and streams"},
                {"label": "Active staff", "value": staff_count, "detail": "Staff profiles with active access"},
                {"label": "Teacher assignments", "value": assignment_count, "detail": "Current academic year"},
            ],
            "sections": [
                {
                    "title": "Student administration",
                    "description": "Enroll, search, update, archive, restore, and manage admission files.",
                    "links": [("Student directory", "students_list"), ("Enrol a student", "new_student")],
                },
                {
                    "title": "Classes and academic setup",
                    "description": "Manage class groups, subjects, terms, and assessment records.",
                    "links": [("Classes", "classes"), ("Terms and subjects", "academics"), ("Assessment", "assessments")],
                },
                {
                    "title": "Staff and reporting",
                    "description": "Create staff accounts, assign teachers, and review school reports.",
                    "links": [("Staff and assignments", "staff_management"), ("Attendance", "attendance"), ("Finance", "finance_office"), ("Reports", "reports")],
                },
            ],
        },
        "accountant": {
            "title": "Accountant dashboard",
            "eyebrow": "FINANCE OFFICE",
            "description": "Monitor approved term charges, payments received, and outstanding balances.",
            "cards": [
                {"label": "Current term fees due", "value": money_text(fee_totals["current"]["due"]), "detail": "Charges entered"},
                {"label": "Payments received", "value": money_text(fee_totals["current"]["paid"]), "detail": "Current term"},
                {"label": "Outstanding balance", "value": money_text(fee_totals["current"]["balance"]), "detail": "Current term"},
                {"label": "Next term fees due", "value": money_text(fee_totals["next"]["due"]), "detail": "Charges entered"},
            ],
            "sections": [
                {
                    "title": "Fee collection",
                    "description": "Review student charges, record payments, print receipts, reconcile payments, and report approved expenditure.",
                    "links": [("Open fee records", "fees"), ("Financial report", "finance_office")],
                },
            ],
        },
        "secretary": {
            "title": "Secretary dashboard",
            "eyebrow": "ADMISSIONS & SCHOOL OFFICE",
            "description": "Manage student admission information and follow up on records that need confirmation.",
            "cards": [
                {"label": "Active students", "value": active_students, "detail": "Current enrolment"},
                {"label": "Records needing details", "value": incomplete_students, "detail": "Guardian, date, or provisional ID"},
                {"label": "Archived records", "value": archived_students, "detail": "Retained for school records"},
                {"label": "Classes with students", "value": sum(1 for item in get_class_groups(db) if item["student_count"]), "detail": "Across Upper Primary and JHS"},
            ],
            "sections": [
                {
                    "title": "Admission records",
                    "description": "Register students, update biodata and guardian contacts, and prepare records for class placement.",
                    "links": [("Student directory", "students_list"), ("Enrol a student", "new_student")],
                },
                {
                    "title": "Class placement",
                    "description": "Review class groups, maintain guardian contacts, and process recorded transfers or withdrawals.",
                    "links": [("View classes", "classes")],
                },
                {
                    "title": "School notices",
                    "description": "Prepare internal staff announcements for publication.",
                    "links": [("Announcements", "announcements")],
                },
            ],
        },
        "headteacher": {
            "title": "Headteacher dashboard",
            "eyebrow": "ACADEMIC LEADERSHIP",
            "description": "Monitor class reporting and assessment completion across the school.",
            "cards": [
                {"label": "Active students", "value": active_students, "detail": "Current enrolment"},
                {"label": "Current academic term", "value": current_term["name"] if current_term else "Not set", "detail": current_term["academic_year"] if current_term else "Set up an academic term"},
                {"label": "Assessment entries", "value": assessment_entries, "detail": "Recorded for the current term"},
                {"label": "Complete subject results", "value": complete_subject_results, "detail": "All 14 assessment entries recorded"},
                {"label": "Awaiting review", "value": pending_result_reviews, "detail": "Subject results submitted"},
            ],
            "sections": [
                {
                    "title": "Academic review",
                    "description": "Review submitted results, approve them, and publish finalized reports.",
                    "links": [("Results approval", "results_review"), ("Term reports", "reports")],
                },
                {
                    "title": "School operations",
                    "description": "Review daily attendance, syllabus coverage, and qualitative staff reviews.",
                    "links": [("Classes", "classes"), ("Attendance", "attendance"), ("Syllabus coverage", "syllabus_coverage"), ("Staff reviews", "staff_performance")],
                },
            ],
        },
    }[role_code]
    return render_template(
        "role_dashboard.html",
        dashboard=dashboard_data,
        role_name=dict(ROLE_DEFINITIONS)[role_code],
    )


@app.get("/students")
@permission_required("students.view")
def students_list():
    status = request.args.get("status", "active")
    if status not in ("active", "archived"):
        status = "active"
    search = request.args.get("q", "").strip()[:100]
    grade_level = request.args.get("grade", "").strip()
    if grade_level not in GRADE_LEVELS:
        grade_level = ""

    conditions = ["archived_at IS NULL" if status == "active" else "archived_at IS NOT NULL"]
    parameters = []
    if search:
        pattern = "%" + search + "%"
        conditions.append(
            "(admission_number LIKE ? OR first_name LIKE ? OR last_name LIKE ? "
            "OR (first_name || ' ' || last_name) LIKE ? OR guardian_name LIKE ?)"
        )
        parameters.extend((pattern, pattern, pattern, pattern, pattern))
    if grade_level:
        conditions.append("grade_level = ?")
        parameters.append(grade_level)

    db = get_db()
    students = db.execute(
        "SELECT * FROM students WHERE "
        + " AND ".join(conditions)
        + " ORDER BY last_name COLLATE NOCASE, first_name COLLATE NOCASE",
        parameters,
    ).fetchall()
    counts = db.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE archived_at IS NULL) AS active_count,
            COUNT(*) FILTER (WHERE archived_at IS NOT NULL) AS archived_count
        FROM students
        """
    ).fetchone()
    incomplete_count = db.execute(
        """
        SELECT COUNT(*) FROM students
        WHERE archived_at IS NULL
          AND (
              admission_number_is_temporary = 1 OR guardian_name = ''
              OR guardian_phone = '' OR enrollment_date = ''
          )
        """
    ).fetchone()[0]

    return render_template(
        "dashboard.html",
        students=students,
        active_count=counts["active_count"],
        archived_count=counts["archived_count"],
        incomplete_count=incomplete_count,
        status=status,
        search=search,
        selected_grade=grade_level,
        grade_levels=GRADE_LEVELS,
    )


def default_staff_username(db, staff_number):
    normalized_number = re.sub(r"[^A-Za-z0-9._-]+", "-", staff_number).strip("._-").lower()
    base = f"staff-{normalized_number or 'user'}"[:32]
    username = base
    suffix = 2
    while db.execute(
        "SELECT 1 FROM users WHERE username = ?", (username,)
    ).fetchone():
        suffix_text = f"-{suffix}"
        username = f"{base[:32 - len(suffix_text)]}{suffix_text}"
        suffix += 1
    return username


@app.route("/staff", methods=("GET", "POST"))
@permission_required("staff.manage")
def staff_management():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "")
        now = datetime.now(timezone.utc).isoformat()

        if action == "set_staff_status":
            try:
                staff_id = int(request.form.get("staff_id", ""))
                active = int(request.form.get("is_active", ""))
            except ValueError:
                staff_id = active = -1
            staff_member = db.execute(
                """
                SELECT staff.id, staff.first_name, staff.last_name,
                       users.id AS user_id, users.username,
                       users.is_active AS account_is_active
                FROM staff JOIN users ON users.id = staff.user_id
                WHERE staff.id = ?
                """,
                (staff_id,),
            ).fetchone()
            if active not in (0, 1) or staff_member is None:
                flash("Choose a valid staff account and status.")
            elif staff_member["user_id"] == g.user["id"] and not active:
                flash("You cannot deactivate your own account.")
            else:
                administrator = db.execute(
                    """
                    SELECT 1 FROM user_roles
                    JOIN roles ON roles.id = user_roles.role_id
                    WHERE user_roles.user_id = ? AND roles.code = 'administrator'
                    """,
                    (staff_member["user_id"],),
                ).fetchone()
                active_administrators = db.execute(
                    """
                    SELECT COUNT(DISTINCT users.id)
                    FROM users
                    JOIN user_roles ON user_roles.user_id = users.id
                    JOIN roles ON roles.id = user_roles.role_id
                    WHERE roles.code = 'administrator' AND users.is_active = 1
                    """
                ).fetchone()[0]
                if administrator and not active and active_administrators <= 1:
                    flash("The last active administrator account cannot be deactivated.")
                else:
                    with db:
                        db.execute(
                            "UPDATE users SET is_active = ?, updated_at = ? WHERE id = ?",
                            (active, now, staff_member["user_id"]),
                        )
                        db.execute(
                            "UPDATE staff SET is_active = ?, updated_at = ? WHERE id = ?",
                            (active, now, staff_id),
                        )
                        if not active:
                            db.execute(
                                """
                                UPDATE teacher_assignments SET is_active = 0
                                WHERE staff_id = ? AND is_active = 1
                                """,
                                (staff_id,),
                            )
                    flash("Staff account status updated.")
                    return redirect(url_for("staff_management"))
        elif action == "deactivate_assignment":
            try:
                assignment_id = int(request.form.get("assignment_id", ""))
            except ValueError:
                assignment_id = 0
            with db:
                result = db.execute(
                    """
                    UPDATE teacher_assignments SET is_active = 0
                    WHERE id = ? AND is_active = 1
                    """,
                    (assignment_id,),
                )
            if result.rowcount:
                flash("Teacher assignment deactivated.")
                return redirect(url_for("staff_management"))
            flash("Active teacher assignment not found.")
        elif action == "create_staff":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            staff_number = request.form.get("staff_number", "").strip()
            first_name = request.form.get("first_name", "").strip()
            last_name = request.form.get("last_name", "").strip()
            job_title = request.form.get("job_title", "").strip()
            staff_type = request.form.get("staff_type", "").strip()
            phone = request.form.get("phone", "").strip()
            email = request.form.get("email", "").strip()
            role_codes = tuple(dict.fromkeys(request.form.getlist("role_codes")))
            allowed_role_codes = {code for code, _name in ROLE_DEFINITIONS}

            if username and not re.fullmatch(r"[A-Za-z0-9._-]{3,32}", username):
                flash("Use a username of 3–32 letters, numbers, dots, dashes, or underscores.")
            elif password and len(password) < 12:
                flash("Choose an account password with at least 12 characters.")
            elif not staff_number or len(staff_number) > 40:
                flash("Enter a staff number of 1–40 characters.")
            elif not first_name or len(first_name) > 80 or not last_name or len(last_name) > 160:
                flash("Enter a first and last name within the allowed length.")
            elif not job_title or len(job_title) > 100:
                flash("Enter a job title of 1–100 characters.")
            elif staff_type not in ("teaching", "non_teaching"):
                flash("Choose teaching or non-teaching staff.")
            elif not role_codes or any(code not in allowed_role_codes for code in role_codes):
                flash("Choose at least one valid system role.")
            elif len(role_codes) > 1 and not set(role_codes).issubset(
                {"class_teacher", "subject_teacher"}
            ):
                flash("Only Class Teacher and Subject Teacher roles can be combined.")
            elif any(
                code in ("headteacher", "class_teacher", "subject_teacher")
                for code in role_codes
            ) and staff_type != "teaching":
                flash("Headteacher and teacher roles require teaching staff.")
            elif len(phone) > 40 or len(email) > 120 or (
                email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
            ):
                flash("Enter a valid phone number and email address.")
            elif "proprietor" in role_codes and "users.manage_senior" not in g.permissions:
                abort(403)
            else:
                username = username or default_staff_username(db, staff_number)
                teacher_account = bool(
                    set(role_codes) & {"class_teacher", "subject_teacher"}
                )
                password = (
                    secrets.token_urlsafe(18)
                    if teacher_account
                    else password or secrets.token_urlsafe(18)
                )
                try:
                    with db:
                        user_result = db.execute(
                            """
                            INSERT INTO users (
                                username, password_hash, is_active, must_change_password,
                                created_at, updated_at
                            ) VALUES (?, ?, ?, 1, ?, ?)
                            RETURNING id
                            """,
                            (
                                username,
                                generate_password_hash(password),
                                0 if teacher_account else 1,
                                now,
                                now,
                            ),
                        )
                        user_id = user_result.fetchone()["id"]
                        db.execute(
                            """
                            INSERT INTO staff (
                                user_id, staff_number, first_name, last_name,
                                job_title, staff_type, phone, email,
                                is_active, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                            """,
                            (
                                user_id,
                                staff_number,
                                first_name,
                                last_name,
                                job_title,
                                staff_type,
                                phone,
                                email,
                                now,
                                now,
                            ),
                        )
                        for role_code in role_codes:
                            role = db.execute(
                                "SELECT id FROM roles WHERE code = ?", (role_code,)
                            ).fetchone()
                            db.execute(
                                """
                                INSERT INTO user_roles (user_id, role_id, created_at)
                                VALUES (?, ?, ?)
                                """,
                                (user_id, role["id"], now),
                            )
                except INTEGRITY_ERRORS:
                    flash("That username or staff number is already in use.")
                else:
                    if teacher_account:
                        flash(
                            "Teacher profile saved. The login will be activated and its "
                            "temporary password issued after the first class or subject assignment."
                        )
                        return redirect(url_for("staff_management"))
                    return render_template(
                        "staff_credentials.html",
                        username=username,
                        temporary_password=password,
                        staff_name=f"{first_name} {last_name}",
                        roles=[
                            name for code, name in ROLE_DEFINITIONS
                            if code in role_codes
                        ],
                        issued_on_assignment=False,
                    )
        elif action == "assign_teacher":
            try:
                staff_id = int(request.form.get("staff_id", ""))
                class_group_id = int(request.form.get("class_group_id", ""))
            except ValueError:
                staff_id = class_group_id = 0
            role_code = request.form.get("assignment_role", "").strip()
            academic_year = request.form.get("academic_year", "").strip()
            subject_value = request.form.get("subject_id", "").strip()
            try:
                subject_id = int(subject_value) if subject_value else None
            except ValueError:
                subject_id = 0

            if role_code not in ("class_teacher", "subject_teacher"):
                flash("Choose a valid teacher assignment type.")
            elif (role_code == "class_teacher") != (subject_id is None):
                flash("Class teachers need a whole-class assignment; subject teachers need one subject.")
            elif not db.execute(
                "SELECT 1 FROM academic_terms WHERE academic_year = ? LIMIT 1",
                (academic_year,),
            ).fetchone():
                flash("Create an academic term for that year before assigning teachers.")
            else:
                staff = db.execute(
                    """
                    SELECT staff.id, staff.first_name, staff.last_name,
                           users.id AS user_id, users.username,
                           users.is_active AS account_is_active
                    FROM staff
                    JOIN users ON users.id = staff.user_id
                    JOIN user_roles ON user_roles.user_id = users.id
                    JOIN roles ON roles.id = user_roles.role_id
                    WHERE staff.id = ? AND staff.staff_type = 'teaching'
                      AND staff.is_active = 1
                      AND roles.code = ?
                    """,
                    (staff_id, role_code),
                ).fetchone()
                class_group = db.execute(
                    "SELECT id, grade_level, stream FROM class_groups WHERE id = ?",
                    (class_group_id,),
                ).fetchone()
                subject = None
                if subject_id:
                    subject = db.execute(
                        """
                        SELECT id FROM subjects
                        WHERE id = ? AND grade_level = ? AND stream = ?
                        """,
                        (
                            subject_id,
                            class_group["grade_level"] if class_group else "",
                            class_group["stream"] if class_group else "",
                        ),
                    ).fetchone()

                if staff is None:
                    flash("Select an active teaching staff member with the matching role.")
                elif class_group is None:
                    flash("Choose a valid class group.")
                elif subject_id and subject is None:
                    flash("Choose a subject offered by the selected class.")
                else:
                    temporary_password = None
                    try:
                        with db:
                            db.execute(
                                """
                                INSERT INTO teacher_assignments (
                                    staff_id, class_group_id, subject_id, academic_year,
                                    role_code, is_active, created_by, created_at
                                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                                """,
                                (
                                    staff_id,
                                    class_group_id,
                                    subject_id,
                                    academic_year,
                                    role_code,
                                    g.user["id"],
                                    now,
                                ),
                            )
                            if not staff["account_is_active"]:
                                temporary_password = secrets.token_urlsafe(18)
                                db.execute(
                                    """
                                    UPDATE users
                                    SET is_active = 1, must_change_password = 1,
                                        password_hash = ?, updated_at = ?
                                    WHERE id = ?
                                    """,
                                    (
                                        generate_password_hash(temporary_password),
                                        now,
                                        staff["user_id"],
                                    ),
                                )
                    except INTEGRITY_ERRORS:
                        flash(
                            "An active teacher is already assigned to that class or subject for this year."
                        )
                    else:
                        if temporary_password:
                            assigned_roles = db.execute(
                                """
                                SELECT roles.code, roles.name
                                FROM roles
                                JOIN user_roles ON user_roles.role_id = roles.id
                                WHERE user_roles.user_id = ?
                                ORDER BY roles.name
                                """,
                                (staff["user_id"],),
                            ).fetchall()
                            return render_template(
                                "staff_credentials.html",
                                username=staff["username"],
                                temporary_password=temporary_password,
                                staff_name=f"{staff['first_name']} {staff['last_name']}",
                                roles=[role["name"] for role in assigned_roles],
                                issued_on_assignment=True,
                            )
                        flash("Teacher assignment saved.")
                        return redirect(url_for("staff_management"))
        else:
            abort(400, description="Choose a valid staff action.")

    staff_rows = db.execute(
        """
        SELECT staff.*, users.username, users.is_active AS account_is_active
        FROM staff
        JOIN users ON users.id = staff.user_id
        ORDER BY staff.last_name COLLATE NOCASE, staff.first_name COLLATE NOCASE
        """
    ).fetchall()
    staff_records = []
    for row in staff_rows:
        record = dict(row)
        record["roles"] = db.execute(
            """
            SELECT roles.code, roles.name
            FROM roles
            JOIN user_roles ON user_roles.role_id = roles.id
            WHERE user_roles.user_id = ?
            ORDER BY roles.name
            """,
            (row["user_id"],),
        ).fetchall()
        staff_records.append(record)

    assignments = db.execute(
        """
        SELECT teacher_assignments.*, staff.staff_number, staff.first_name,
               staff.last_name, staff.job_title, class_groups.grade_level,
               class_groups.stream, subjects.name AS subject_name
        FROM teacher_assignments
        JOIN staff ON staff.id = teacher_assignments.staff_id
        JOIN class_groups ON class_groups.id = teacher_assignments.class_group_id
        LEFT JOIN subjects ON subjects.id = teacher_assignments.subject_id
        ORDER BY teacher_assignments.academic_year DESC,
                 class_groups.grade_level, class_groups.stream, subjects.name
        """
    ).fetchall()
    return render_template(
        "staff.html",
        staff=staff_records,
        assignments=assignments,
        roles=ROLE_DEFINITIONS,
        teaching_staff=[
            item for item in staff_records
            if item["staff_type"] == "teaching" and item["is_active"]
        ],
        classes=get_class_groups(db),
        subjects=db.execute(
            "SELECT id, grade_level, stream, name FROM subjects ORDER BY grade_level, stream, name"
        ).fetchall(),
        academic_years=[
            row["academic_year"]
            for row in db.execute(
                "SELECT DISTINCT academic_year FROM academic_terms ORDER BY academic_year DESC"
            ).fetchall()
        ],
    )


@app.route("/staff/<int:staff_id>/edit", methods=("GET", "POST"))
@permission_required("staff.manage")
def edit_staff_profile(staff_id):
    db = get_db()
    member = db.execute(
        """
        SELECT staff.*, users.username
        FROM staff
        JOIN users ON users.id = staff.user_id
        WHERE staff.id = ?
        """,
        (staff_id,),
    ).fetchone()
    if member is None:
        abort(404)

    values = {
        "first_name": member["first_name"],
        "last_name": member["last_name"],
        "staff_number": member["staff_number"],
        "job_title": member["job_title"],
        "phone": member["phone"],
        "email": member["email"],
        "username": member["username"],
    }
    error = None
    if request.method == "POST":
        values = {
            "first_name": request.form.get("first_name", "").strip(),
            "last_name": request.form.get("last_name", "").strip(),
            "staff_number": request.form.get("staff_number", "").strip(),
            "job_title": request.form.get("job_title", "").strip(),
            "phone": request.form.get("phone", "").strip(),
            "email": request.form.get("email", "").strip(),
            "username": request.form.get("username", "").strip(),
        }
        if not values["first_name"] or len(values["first_name"]) > 80:
            error = "Enter a first name of 1-80 characters."
        elif not values["last_name"] or len(values["last_name"]) > 160:
            error = "Enter a last name of 1-160 characters."
        elif not values["staff_number"] or len(values["staff_number"]) > 40:
            error = "Enter a staff number of 1–40 characters."
        elif not values["job_title"] or len(values["job_title"]) > 100:
            error = "Enter a job title of 1–100 characters."
        elif len(values["phone"]) > 40 or len(values["email"]) > 120 or (
            values["email"]
            and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values["email"])
        ):
            error = "Enter a valid phone number and email address."
        elif not re.fullmatch(r"[A-Za-z0-9._-]{3,32}", values["username"]):
            error = "Use a username of 3–32 letters, numbers, dots, dashes, or underscores."
        else:
            now = datetime.now(timezone.utc).isoformat()
            try:
                with db:
                    db.execute(
                        """
                        UPDATE staff
                        SET first_name = ?, last_name = ?, staff_number = ?,
                            job_title = ?, phone = ?, email = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            values["first_name"],
                            values["last_name"],
                            values["staff_number"],
                            values["job_title"],
                            values["phone"],
                            values["email"],
                            now,
                            staff_id,
                        ),
                    )
                    db.execute(
                        "UPDATE users SET username = ?, updated_at = ? WHERE id = ?",
                        (values["username"], now, member["user_id"]),
                    )
            except INTEGRITY_ERRORS:
                error = "That staff number or username is already in use."
            else:
                flash("Staff details updated.")
                return redirect(url_for("staff_management"))
    return render_template("staff_edit.html", member=member, values=values, error=error)


@app.get("/my-classes")
@permission_required("classes.view_assigned")
def my_classes():
    assignments = get_db().execute(
        """
        SELECT teacher_assignments.id, teacher_assignments.academic_year,
               teacher_assignments.role_code, class_groups.id AS class_group_id,
               class_groups.grade_level, class_groups.stream,
               subjects.name AS subject_name,
               (
                   SELECT COUNT(*) FROM students
                   WHERE students.grade_level = class_groups.grade_level
                     AND students.stream = class_groups.stream
                     AND students.archived_at IS NULL
               ) AS student_count
        FROM teacher_assignments
        JOIN staff ON staff.id = teacher_assignments.staff_id
        JOIN class_groups ON class_groups.id = teacher_assignments.class_group_id
        LEFT JOIN subjects ON subjects.id = teacher_assignments.subject_id
        WHERE staff.user_id = ? AND staff.is_active = 1
          AND teacher_assignments.is_active = 1
        ORDER BY teacher_assignments.academic_year DESC,
                 class_groups.grade_level, class_groups.stream, subjects.name
        """,
        (g.user["id"],),
    ).fetchall()
    return render_template("teacher_classes.html", assignments=assignments)


@app.get("/my-classes/<int:class_group_id>")
@permission_required("classes.view_assigned")
def my_class_roster(class_group_id):
    db = get_db()
    academic_year = request.args.get("academic_year", "").strip()
    if not academic_year:
        current_year = db.execute(
            "SELECT academic_year FROM academic_terms WHERE role = 'current'"
        ).fetchone()
        academic_year = current_year["academic_year"] if current_year else ""

    assignments = db.execute(
        """
        SELECT teacher_assignments.role_code, teacher_assignments.subject_id,
               class_groups.grade_level, class_groups.stream
        FROM teacher_assignments
        JOIN staff ON staff.id = teacher_assignments.staff_id
        JOIN class_groups ON class_groups.id = teacher_assignments.class_group_id
        WHERE staff.user_id = ? AND staff.is_active = 1
          AND teacher_assignments.class_group_id = ?
          AND teacher_assignments.academic_year = ?
          AND teacher_assignments.is_active = 1
        """,
        (g.user["id"], class_group_id, academic_year),
    ).fetchall()
    if not assignments:
        abort(404)

    class_group = assignments[0]
    if any(item["role_code"] == "class_teacher" for item in assignments):
        subjects = db.execute(
            """
            SELECT id, name FROM subjects
            WHERE grade_level = ? AND stream = ?
            ORDER BY name COLLATE NOCASE
            """,
            (class_group["grade_level"], class_group["stream"]),
        ).fetchall()
    else:
        subject_ids = sorted(
            {item["subject_id"] for item in assignments if item["subject_id"] is not None}
        )
        placeholders = ", ".join("?" for _ in subject_ids)
        subjects = db.execute(
            f"""
            SELECT id, name FROM subjects
            WHERE id IN ({placeholders})
            ORDER BY name COLLATE NOCASE
            """,
            subject_ids,
        ).fetchall()

    students = db.execute(
        """
        SELECT id, admission_number, first_name, last_name, grade_level, stream
        FROM students
        WHERE grade_level = ? AND stream = ? AND archived_at IS NULL
        ORDER BY last_name COLLATE NOCASE, first_name COLLATE NOCASE
        """,
        (class_group["grade_level"], class_group["stream"]),
    ).fetchall()
    return render_template(
        "teacher_class_roster.html",
        academic_year=academic_year,
        grade_level=class_group["grade_level"],
        stream=class_group["stream"],
        subjects=subjects,
        students=students,
    )


@app.get("/classes")
@permission_required("classes.view")
def classes():
    groups = get_class_groups(get_db())
    primary_streamed_grades = {
        group["grade_level"]
        for group in groups
        if group["grade_level"].startswith("Upper Primary")
        and group["stream"]
        and group["student_count"]
    }
    visible_groups = [
        group
        for group in groups
        if not (
            group["grade_level"] in primary_streamed_grades
            and not group["stream"]
            and not group["student_count"]
        )
    ]
    return render_template("classes.html", classes=visible_groups)


@app.get("/classes/<grade_level>")
@permission_required("classes.view")
def class_roster(grade_level):
    if grade_level not in GRADE_LEVELS:
        abort(404)
    stream = request.args.get("stream", "").strip()
    db = get_db()
    class_group = db.execute(
        "SELECT 1 FROM class_groups WHERE grade_level = ? AND stream = ?",
        (grade_level, stream),
    ).fetchone()
    if class_group is None:
        abort(404)
    students = get_class_students(db, grade_level, stream)
    subjects = db.execute(
        """
        SELECT name FROM subjects
        WHERE grade_level = ? AND stream = ?
        ORDER BY name COLLATE NOCASE
        """,
        (grade_level, stream),
    ).fetchall()
    return render_template(
        "class_roster.html",
        grade_level=grade_level,
        stream=stream,
        students=students,
        subjects=subjects,
    )


def save_academic_term(db, academic_year, name, role, created_at):
    existing = db.execute(
        "SELECT id, is_closed FROM academic_terms WHERE academic_year = ? AND name = ?",
        (academic_year, name),
    ).fetchone()
    if existing and existing["is_closed"] and role in ("current", "next"):
        raise ValueError("Reopen the completed term before making it current or next.")
    if role in ("current", "next"):
        db.execute(
            """
            UPDATE academic_terms SET role = 'other'
            WHERE role = ? AND NOT (academic_year = ? AND name = ?)
            """,
            (role, academic_year, name),
        )
    db.execute(
        """
        INSERT INTO academic_terms (academic_year, name, role, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(academic_year, name) DO UPDATE SET role = excluded.role
        """,
        (academic_year, name, role, created_at),
    )
    companion_name = "Term 2" if name == "Term 1" else "Term 1"
    companion = db.execute(
        """
        SELECT id, role, is_closed FROM academic_terms
        WHERE academic_year = ? AND name = ?
        """,
        (academic_year, companion_name),
    ).fetchone()
    if companion is None:
        companion_role = "other"
        if role == "current" and name == "Term 1":
            companion_role = "next"
        elif (
            role == "next"
            and name == "Term 2"
            and db.execute(
                "SELECT 1 FROM academic_terms WHERE role = 'current'"
            ).fetchone() is None
        ):
            companion_role = "current"
        db.execute(
            """
            INSERT INTO academic_terms (academic_year, name, role, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (academic_year, companion_name, companion_role, created_at),
        )
        companion = db.execute(
            """
            SELECT id, role, is_closed FROM academic_terms
            WHERE academic_year = ? AND name = ?
            """,
            (academic_year, companion_name),
        ).fetchone()
    if companion["is_closed"]:
        return
    if role == "current" and name == "Term 1":
        db.execute(
            "UPDATE academic_terms SET role = 'other' WHERE role = 'next' AND id != ?",
            (companion["id"],),
        )
        db.execute(
            "UPDATE academic_terms SET role = 'next' WHERE id = ?",
            (companion["id"],),
        )
    elif role == "current" and name == "Term 2":
        db.execute(
            "UPDATE academic_terms SET role = 'other' WHERE id = ? AND role != 'other'",
            (companion["id"],),
        )
    elif (
        role == "next"
        and name == "Term 2"
        and companion["role"] == "other"
        and db.execute(
            "SELECT 1 FROM academic_terms WHERE role = 'current'"
        ).fetchone() is None
    ):
        db.execute(
            "UPDATE academic_terms SET role = 'current' WHERE id = ?",
            (companion["id"],),
        )


@app.route("/academics", methods=("GET", "POST"))
@permission_required("academics.manage")
def academics():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "")
        now = datetime.now(timezone.utc).isoformat()
        if action == "create_term":
            academic_year = request.form.get("academic_year", "").strip()
            name = request.form.get("term_name", "").strip()
            role = request.form.get("role", "other").strip()
            if not 4 <= len(academic_year) <= 16:
                flash("Enter a valid academic year.")
            elif name not in ACADEMIC_TERM_NAMES:
                flash("Choose Term 1 or Term 2.")
            elif role not in ("current", "next", "other"):
                flash("Choose a valid term status.")
            else:
                try:
                    with db:
                        save_academic_term(db, academic_year, name, role, now)
                except ValueError as error:
                    flash(str(error))
                except INTEGRITY_ERRORS:
                    flash("That term status is already assigned. Please try again.")
                else:
                    flash(f"{name} saved. The other term for this academic year is available as well.")
                    return redirect(url_for("academics"))
        elif action == "close_term":
            try:
                term_id = int(request.form.get("term_id", ""))
                end_date = date.fromisoformat(request.form.get("end_date", "").strip())
            except (TypeError, ValueError):
                flash("Choose a term and enter a valid term-end date.")
            else:
                term = db.execute(
                    "SELECT * FROM academic_terms WHERE id = ?", (term_id,)
                ).fetchone()
                if term is None:
                    abort(404)
                if term["is_closed"]:
                    flash("This term is already closed.")
                else:
                    with db:
                        db.execute(
                            """
                            UPDATE academic_terms
                            SET is_closed = 1, end_date = ?, role = 'other'
                            WHERE id = ?
                            """,
                            (end_date.isoformat(), term_id),
                        )
                        if term["role"] == "current":
                            next_term = db.execute(
                                """
                                SELECT id FROM academic_terms
                                WHERE role = 'next' AND is_closed = 0
                                """
                            ).fetchone()
                            if next_term:
                                db.execute(
                                    "UPDATE academic_terms SET role = 'current' WHERE id = ?",
                                    (next_term["id"],),
                                )
                    flash("Term closed. Its reports are saved and available for review.")
                    return redirect(url_for("academics"))
        elif action == "reopen_term":
            try:
                term_id = int(request.form.get("term_id", ""))
            except (TypeError, ValueError):
                flash("Choose a valid term to reopen.")
            else:
                term = db.execute(
                    "SELECT is_closed FROM academic_terms WHERE id = ?", (term_id,)
                ).fetchone()
                if term is None:
                    abort(404)
                if not term["is_closed"]:
                    flash("This term is already open.")
                else:
                    with db:
                        db.execute(
                            """
                            UPDATE academic_terms
                            SET is_closed = 0, end_date = NULL, role = 'other'
                            WHERE id = ?
                            """,
                            (term_id,),
                        )
                    flash("Term reopened. Marks can be edited again.")
                    return redirect(url_for("academics"))
        elif action == "create_subject":
            grade_level = request.form.get("grade_level", "").strip()
            stream = request.form.get("stream", "").strip()
            subject_name = request.form.get("subject_name", "").strip()
            if grade_level not in GRADE_LEVELS:
                flash("Choose a valid grade level.")
            elif len(stream) > 32:
                flash("Class or stream must be 32 characters or fewer.")
            elif not subject_name or len(subject_name) > 60:
                flash("Enter a subject name of no more than 60 characters.")
            else:
                try:
                    with db:
                        db.execute(
                            """
                            INSERT INTO subjects (grade_level, stream, name, created_at)
                            VALUES (?, ?, ?, ?)
                            """,
                            (grade_level, stream, subject_name, now),
                        )
                except sqlite3.IntegrityError:
                    flash("That subject already exists for this class.")
                else:
                    flash("Subject added.")
                    return redirect(url_for("academics"))
        else:
            abort(400, description="Choose a valid academic setup action.")

    terms = db.execute(
        """
        SELECT * FROM academic_terms
        ORDER BY academic_year DESC, created_at DESC, name COLLATE NOCASE
        """
    ).fetchall()
    subjects = db.execute(
        "SELECT * FROM subjects ORDER BY grade_level, stream, name COLLATE NOCASE"
    ).fetchall()
    return render_template(
        "academics.html",
        terms=terms,
        term_names=ACADEMIC_TERM_NAMES,
        subjects=subjects,
        grade_levels=GRADE_LEVELS,
        classes=get_class_groups(db),
    )


@app.route("/attendance", methods=("GET", "POST"))
@permission_required_any(
    "attendance.view",
    "attendance.view_assigned",
    "attendance.submit_assigned",
)
def attendance():
    db = get_db()
    current_term = db.execute(
        "SELECT academic_year FROM academic_terms WHERE role = 'current'"
    ).fetchone()
    academic_year = current_term["academic_year"] if current_term else ""
    school_wide = "attendance.view" in g.permissions
    classes = get_class_groups(db) if school_wide else []
    if not school_wide and academic_year:
        classes = db.execute(
            """
            SELECT DISTINCT class_groups.id, class_groups.grade_level,
                   class_groups.stream, COUNT(DISTINCT students.id) AS student_count
            FROM teacher_assignments
            JOIN staff ON staff.id = teacher_assignments.staff_id
            JOIN class_groups ON class_groups.id = teacher_assignments.class_group_id
            LEFT JOIN students ON students.grade_level = class_groups.grade_level
                AND students.stream = class_groups.stream
                AND students.archived_at IS NULL
            WHERE staff.user_id = ? AND staff.is_active = 1
              AND teacher_assignments.is_active = 1
              AND teacher_assignments.academic_year = ?
              AND teacher_assignments.role_code IN ('class_teacher', 'subject_teacher')
            GROUP BY class_groups.id
            ORDER BY class_groups.grade_level, class_groups.stream
            """,
            (g.user["id"], academic_year),
        ).fetchall()
    if not school_wide and not academic_year:
        classes = []

    try:
        class_group_id = int(
            request.form.get("class_group_id", "")
            if request.method == "POST"
            else request.args.get("class_group_id", "")
        )
    except (TypeError, ValueError):
        class_group_id = 0
    selected_class = next(
        (item for item in classes if item["id"] == class_group_id), None
    )
    if selected_class is None and classes and class_group_id == 0:
        selected_class = classes[0]
        class_group_id = selected_class["id"]

    selected_date_value = (
        request.form.get("attendance_date", "")
        if request.method == "POST"
        else request.args.get("date", "")
    )
    if not selected_date_value:
        selected_date_value = date.today().isoformat()
    invalid_date = False
    try:
        selected_date = date.fromisoformat(selected_date_value)
    except (TypeError, ValueError):
        invalid_date = True
        selected_date = date.today()
        selected_date_value = selected_date.isoformat()

    register = None
    if selected_class is not None and not invalid_date:
        register = db.execute(
            """
            SELECT attendance_registers.*, submitter.username AS submitted_by_name,
                   reviewer.username AS reviewed_by_name
            FROM attendance_registers
            JOIN users AS submitter ON submitter.id = attendance_registers.submitted_by
            LEFT JOIN users AS reviewer ON reviewer.id = attendance_registers.reviewed_by
            WHERE class_group_id = ? AND attendance_date = ?
            """,
            (class_group_id, selected_date_value),
        ).fetchone()

    if request.method == "POST":
        action = request.form.get("action", "submit_attendance")
        if action == "review_attendance":
            if "attendance.review" not in g.permissions:
                abort(403)
            if register is None or register["status"] != "submitted":
                flash("Only a submitted attendance register can be reviewed.")
            else:
                now = datetime.now(timezone.utc).isoformat()
                with db:
                    db.execute(
                        """
                        UPDATE attendance_registers
                        SET status = 'reviewed', reviewed_by = ?, reviewed_at = ?
                        WHERE id = ? AND status = 'submitted'
                        """,
                        (g.user["id"], now, register["id"]),
                    )
                flash("Attendance register reviewed.")
                return redirect(
                    url_for(
                        "attendance",
                        class_group_id=class_group_id,
                        date=selected_date_value,
                    )
                )
        elif action != "submit_attendance":
            abort(400, description="Choose a valid attendance action.")
        elif "attendance.submit_assigned" not in g.permissions:
            abort(403)
        elif invalid_date:
            flash("Enter a valid attendance date.")
        elif selected_class is None:
            flash("An assigned class and current academic year are required.")
        elif selected_date > date.today():
            flash("Attendance cannot be recorded for a future date.")
        elif register is not None and register["status"] == "reviewed" and "attendance.review" not in g.permissions:
            flash("This attendance register has been reviewed and is locked.")
        else:
            roster = get_class_students(
                db, selected_class["grade_level"], selected_class["stream"]
            )
            attendance_values = []
            invalid = False
            for student in roster:
                status = request.form.get(f"status_{student['id']}", "")
                note = request.form.get(f"note_{student['id']}", "").strip()
                if status not in ("present", "absent", "late", "excused") or len(note) > 200:
                    invalid = True
                    break
                attendance_values.append((student["id"], status, note))
            if invalid:
                flash("Choose an attendance status for every student and keep notes under 200 characters.")
            elif not roster:
                flash("There are no active students in this class.")
            else:
                now = datetime.now(timezone.utc).isoformat()
                with db:
                    for student_id, status, note in attendance_values:
                        db.execute(
                            """
                            INSERT INTO attendance_records (
                                class_group_id, student_id, attendance_date, status,
                                note, marked_by, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(student_id, attendance_date) DO UPDATE SET
                                class_group_id = excluded.class_group_id,
                                status = excluded.status,
                                note = excluded.note,
                                marked_by = excluded.marked_by,
                                updated_at = excluded.updated_at
                            """,
                            (
                                class_group_id,
                                student_id,
                                selected_date_value,
                                status,
                                note,
                                g.user["id"],
                                now,
                                now,
                            ),
                        )
                    db.execute(
                        """
                        INSERT INTO attendance_registers (
                            class_group_id, attendance_date, academic_year,
                            status, submitted_by, submitted_at
                        ) VALUES (?, ?, ?, 'submitted', ?, ?)
                        ON CONFLICT(class_group_id, attendance_date) DO UPDATE SET
                            academic_year = excluded.academic_year,
                            status = 'submitted',
                            submitted_by = excluded.submitted_by,
                            submitted_at = excluded.submitted_at,
                            reviewed_by = NULL,
                            reviewed_at = NULL
                        """,
                        (
                            class_group_id,
                            selected_date_value,
                            academic_year,
                            g.user["id"],
                            now,
                        ),
                    )
                flash("Attendance submitted for headteacher review.")
                return redirect(
                    url_for(
                        "attendance",
                        class_group_id=class_group_id,
                        date=selected_date_value,
                    )
                )

    records = {}
    roster = []
    if selected_class is not None:
        roster = get_class_students(
            db, selected_class["grade_level"], selected_class["stream"]
        )
        records = {
            row["student_id"]: row
            for row in db.execute(
                """
                SELECT student_id, status, note FROM attendance_records
                WHERE class_group_id = ? AND attendance_date = ?
                """,
                (class_group_id, selected_date_value),
            ).fetchall()
        }
        register = db.execute(
            """
            SELECT attendance_registers.*, submitter.username AS submitted_by_name,
                   reviewer.username AS reviewed_by_name
            FROM attendance_registers
            JOIN users AS submitter ON submitter.id = attendance_registers.submitted_by
            LEFT JOIN users AS reviewer ON reviewer.id = attendance_registers.reviewed_by
            WHERE attendance_registers.class_group_id = ?
              AND attendance_registers.attendance_date = ?
            """,
            (class_group_id, selected_date_value),
        ).fetchone()
    return render_template(
        "attendance.html",
        classes=classes,
        selected_class=selected_class,
        attendance_date=selected_date_value,
        roster=roster,
        records=records,
        can_mark="attendance.submit_assigned" in g.permissions,
        can_review="attendance.review" in g.permissions,
        register=register,
        school_wide=school_wide,
    )


def assessment_context(db, term_value=None, grade_value=None, stream_value=None, subject_value=None):
    terms = db.execute(
        "SELECT * FROM academic_terms ORDER BY academic_year DESC, created_at DESC"
    ).fetchall()
    classes = get_class_groups(db)

    term = None
    requested_term = term_value or request.args.get("term_id", "")
    requested_year = request.args.get("academic_year", "").strip()
    try:
        candidate_term = int(requested_term)
    except (ValueError, TypeError):
        candidate_term = None
    if candidate_term:
        term = next((item for item in terms if item["id"] == candidate_term), None)
    if term is None and requested_year:
        year_terms = [item for item in terms if item["academic_year"] == requested_year]
        term = next((item for item in year_terms if item["role"] == "current"), None)
        if term is None and year_terms:
            term = year_terms[0]
    if term is not None:
        term_id = term["id"]
    elif terms:
        term = next((item for item in terms if item["role"] == "current"), terms[0])
        term_id = term["id"]
    else:
        term_id = None

    teacher_scoped = (
        g.user is not None
        and ("subject_teacher" in g.role_codes or "class_teacher" in g.role_codes)
        and "administrator" not in g.role_codes
        and "headteacher" not in g.role_codes
    )
    assigned_subject_ids = set()
    if teacher_scoped and term is not None:
        assignment_rows = db.execute(
            """
            SELECT class_groups.grade_level, class_groups.stream,
                   teacher_assignments.subject_id
            FROM teacher_assignments
            JOIN staff ON staff.id = teacher_assignments.staff_id
            JOIN class_groups ON class_groups.id = teacher_assignments.class_group_id
            WHERE staff.user_id = ? AND staff.is_active = 1
              AND teacher_assignments.is_active = 1
              AND teacher_assignments.role_code = 'subject_teacher'
              AND teacher_assignments.academic_year = ?
            """,
            (g.user["id"], term["academic_year"]),
        ).fetchall()
        assigned_subject_ids = {
            row["subject_id"] for row in assignment_rows
        }
        assigned_class_keys = {
            (row["grade_level"], row["stream"]) for row in assignment_rows
        }
        classes = [
            item for item in classes
            if (item["grade_level"], item["stream"]) in assigned_class_keys
        ]
    class_keys = {(item["grade_level"], item["stream"]) for item in classes}

    grade_level = grade_value or request.args.get("grade", "")
    stream = stream_value if stream_value is not None else request.args.get("stream", "")
    class_key = request.args.get("class_key", "")
    if class_key:
        grade_level, separator, stream = class_key.partition("|")
        if not separator:
            grade_level = stream = ""
    if (grade_level, stream) not in class_keys and classes:
        grade_level, stream = classes[0]["grade_level"], classes[0]["stream"]

    subjects = []
    if grade_level in GRADE_LEVELS:
        subjects = db.execute(
            """
            SELECT * FROM subjects
            WHERE grade_level = ? AND stream = ?
            ORDER BY name COLLATE NOCASE
            """,
            (grade_level, stream),
        ).fetchall()
        if teacher_scoped:
            subjects = [
                subject for subject in subjects
                if subject["id"] in assigned_subject_ids
            ]

    subject_id = None
    requested_subject = subject_value or request.args.get("subject_id", "")
    try:
        candidate_subject = int(requested_subject)
    except (ValueError, TypeError):
        candidate_subject = None
    if candidate_subject and any(item["id"] == candidate_subject for item in subjects):
        subject_id = candidate_subject
    elif subjects:
        subject_id = subjects[0]["id"]

    students = (
        get_class_students(db, grade_level, stream)
        if grade_level in GRADE_LEVELS and (grade_level, stream) in class_keys
        else []
    )
    saved_entries = {}
    if term_id is not None and subject_id is not None and students:
        for row in db.execute(
            """
            SELECT * FROM assessment_entries
            WHERE term_id = ? AND subject_id = ?
            """,
            (term_id, subject_id),
        ).fetchall():
            saved_entries.setdefault(row["student_id"], {})[
                (row["component"], row["item_number"])
            ] = row

    result_submission = (
        get_result_submission(db, term_id, grade_level, stream, subject_id)
        if term_id is not None and subject_id is not None
        else None
    )
    return {
        "terms": terms,
        "classes": classes,
        "grade_level": grade_level,
        "stream": stream,
        "subjects": subjects,
        "term": term,
        "term_id": term_id,
        "subject_id": subject_id,
        "students": students,
        "saved_entries": saved_entries,
        "result_submission": result_submission,
        "teacher_scoped": teacher_scoped,
    }


def render_assessments(db, *, term_value=None, grade_value=None, stream_value=None,
                       subject_value=None, submitted=None, assessment_error=None):
    context = assessment_context(
        db, term_value, grade_value, stream_value, subject_value
    )
    assessment_rows = []
    for student in context["students"]:
        saved = context["saved_entries"].get(student["id"], {})
        components = []
        for component in ASSESSMENT_COMPONENTS:
            items = []
            for item_number in range(1, component["count"] + 1):
                entry = saved.get((component["key"], item_number))
                score_key = (
                    f"score_{student['id']}_{component['key']}_{item_number}"
                )
                items.append(
                    {
                        "number": item_number,
                        "score": (
                            submitted.get(score_key, "")
                            if submitted is not None
                            else entry["score"] if entry else ""
                        ),
                        "maximum": entry["maximum"] if entry else component["maximum"],
                        "score_key": score_key,
                    }
                )
            components.append({**component, "items": items})
        summary = summarize_assessment(list(saved.values()))
        assessment_rows.append(
            {
                "student": student,
                "components": components,
                "final_score": summary["final_score"],
            }
        )

    return render_template(
        "assessments.html",
        **context,
        assessment_rows=assessment_rows,
        assessment_error=assessment_error,
        assessment_components=ASSESSMENT_COMPONENTS,
    )


@app.route("/assessments", methods=("GET", "POST"))
@permission_required_any("assessments.manage", "assessments.submit_assigned")
def assessments():
    db = get_db()
    if request.method == "POST":
        term_value = request.form.get("term_id", "")
        grade_value = request.form.get("grade", "")
        stream_value = request.form.get("stream", "")
        subject_value = request.form.get("subject_id", "")
        try:
            term_id = int(term_value)
            subject_id = int(subject_value)
        except ValueError:
            term_id = subject_id = 0

        grade_level = grade_value.strip()
        stream = stream_value.strip()
        term = db.execute("SELECT * FROM academic_terms WHERE id = ?", (term_id,)).fetchone()
        subject = db.execute(
            """
            SELECT id, name FROM subjects
            WHERE id = ? AND grade_level = ? AND stream = ?
            """,
            (subject_id, grade_level, stream),
        ).fetchone()
        is_assigned_teacher = (
            "subject_teacher" in g.role_codes
            and has_teacher_assignment(
                db, g.user["id"], term, grade_level, stream, subject_id
            )
        )
        if (
            "assessments.manage" not in g.permissions
            and not is_assigned_teacher
        ):
            abort(403)
        if term is not None and term["is_closed"]:
            flash("This term is closed. Reopen it in Academic setup before editing marks.")
            return redirect(
                url_for(
                    "assessments",
                    term_id=term_id,
                    grade=grade_level,
                    stream=stream,
                    subject_id=subject_id,
                )
            )
        students = (
            get_class_students(db, grade_level, stream)
            if grade_level in GRADE_LEVELS else []
        )
        if term is None or subject is None or not students:
            assessment_error = "Choose a term, a class, and a subject before recording marks."
            return render_assessments(
                db,
                term_value=term_value,
                grade_value=grade_level,
                stream_value=stream,
                subject_value=subject_value,
                submitted=request.form,
                assessment_error=assessment_error,
            )

        class_group = db.execute(
            """
            SELECT id FROM class_groups
            WHERE grade_level = ? AND stream = ?
            """,
            (grade_level, stream),
        ).fetchone()
        if class_group is None:
            abort(404)
        submission = db.execute(
            """
            SELECT * FROM result_submissions
            WHERE term_id = ? AND class_group_id = ? AND subject_id = ?
            """,
            (term_id, class_group["id"], subject_id),
        ).fetchone()
        action = request.form.get("action", "save")
        if action == "submit":
            if not is_assigned_teacher:
                abort(403)
            if submission and submission["status"] != "draft":
                abort(409, "Only draft results can be submitted.")
            entry_counts = {
                row["student_id"]: row["entry_count"]
                for row in db.execute(
                    """
                    SELECT assessment_entries.student_id, COUNT(*) AS entry_count
                    FROM assessment_entries
                    JOIN students ON students.id = assessment_entries.student_id
                    WHERE assessment_entries.term_id = ?
                      AND assessment_entries.subject_id = ?
                      AND students.grade_level = ? AND students.stream = ?
                      AND students.archived_at IS NULL
                    GROUP BY assessment_entries.student_id
                    """,
                    (term_id, subject_id, grade_level, stream),
                ).fetchall()
            }
            incomplete = [
                student for student in students
                if entry_counts.get(student["id"], 0) != 14
            ]
            if incomplete:
                flash(
                    f"Cannot submit: {len(incomplete)} student(s) need all 14 "
                    "assessment entries."
                )
                return redirect(
                    url_for(
                        "assessments",
                        term_id=term_id,
                        grade=grade_level,
                        stream=stream,
                        subject_id=subject_id,
                    )
                )
            now = datetime.now(timezone.utc).isoformat()
            with db:
                if submission is None:
                    db.execute(
                        """
                        INSERT INTO result_submissions (
                            term_id, class_group_id, subject_id, status,
                            submitted_by, submitted_at, updated_at
                        ) VALUES (?, ?, ?, 'submitted', ?, ?, ?)
                        """,
                        (term_id, class_group["id"], subject_id, g.user["id"], now, now),
                    )
                    submission_id = db.execute(
                        """
                        SELECT id FROM result_submissions
                        WHERE term_id = ? AND class_group_id = ? AND subject_id = ?
                        """,
                        (term_id, class_group["id"], subject_id),
                    ).fetchone()["id"]
                else:
                    submission_id = submission["id"]
                    db.execute(
                        """
                        UPDATE result_submissions
                        SET status = 'submitted', submitted_by = ?, submitted_at = ?,
                            reviewed_by = NULL, reviewed_at = NULL,
                            approved_by = NULL, approved_at = NULL,
                            published_by = NULL, published_at = NULL, updated_at = ?
                        WHERE id = ?
                        """,
                        (g.user["id"], now, now, submission_id),
                    )
                record_result_audit(
                    db,
                    submission_id=submission_id,
                    actor_user_id=g.user["id"],
                    action="submitted",
                    created_at=now,
                    note=f"{grade_level} {stream} · {subject['name']}",
                )
                db.execute(
                    """
                    INSERT INTO notifications (user_id, title, message, link, created_at)
                    SELECT DISTINCT users.id, ?, ?, ?, ?
                    FROM users
                    JOIN user_roles ON user_roles.user_id = users.id
                    JOIN roles ON roles.id = user_roles.role_id
                    WHERE users.is_active = 1
                      AND roles.code IN ('administrator', 'headteacher')
                    """,
                    (
                        "Results submitted for review",
                        f"{grade_level} {stream} · {subject['name']} has been submitted.",
                        url_for("results_review"),
                        now,
                    ),
                )
            flash("Results submitted to the Headteacher for review.")
            return redirect(url_for("assessments", term_id=term_id, grade=grade_level,
                                    stream=stream, subject_id=subject_id))
        if action != "save":
            abort(400, "Invalid assessment action.")
        if (
            submission
            and submission["status"] != "draft"
            and is_assigned_teacher
            and "assessments.manage" not in g.permissions
        ):
            abort(409, "Submitted results are locked. Ask the Headteacher to return them for correction.")

        existing_entries = {}
        for entry in db.execute(
            """
            SELECT student_id, component, item_number, score, maximum
            FROM assessment_entries
            WHERE term_id = ? AND subject_id = ?
            """,
            (term_id, subject_id),
        ).fetchall():
            existing_entries.setdefault(entry["student_id"], {})[
                (entry["component"], entry["item_number"])
            ] = entry

        entries_by_student = {}
        assessment_error = None
        for student in students:
            student_entries = []
            for component in ASSESSMENT_COMPONENTS:
                for item_number in range(1, component["count"] + 1):
                    score_value = request.form.get(
                        f"score_{student['id']}_{component['key']}_{item_number}",
                        "",
                    ).strip()
                    if not score_value:
                        continue
                    try:
                        score = Decimal(score_value)
                    except InvalidOperation:
                        assessment_error = (
                            f"{component['label']} {item_number} must be a number."
                        )
                        break
                    maximum = component["maximum"]
                    if not score.is_finite() or score < 0 or score > maximum:
                        assessment_error = (
                            f"{component['label']} {item_number} must be between 0 "
                            f"and {maximum:g}."
                        )
                        break
                    student_entries.append(
                        (
                            term_id,
                            subject_id,
                            student["id"],
                            component["key"],
                            item_number,
                            float(score),
                            float(maximum),
                            datetime.now(timezone.utc).isoformat(),
                        )
                    )
                if assessment_error:
                    break
            if assessment_error:
                break
            entries_by_student[student["id"]] = student_entries

        if assessment_error:
            return render_assessments(
                db,
                term_value=term_value,
                grade_value=grade_level,
                stream_value=stream,
                subject_value=subject_value,
                submitted=request.form,
                assessment_error=assessment_error,
            )
        touched_students = [
            student_id for student_id, entries in entries_by_student.items()
            if entries or existing_entries.get(student_id)
        ]
        if not touched_students:
            flash("Enter at least one set of marks to save.")
        else:
            now = datetime.now(timezone.utc).isoformat()
            with db:
                if submission is None:
                    db.execute(
                        """
                        INSERT INTO result_submissions (
                            term_id, class_group_id, subject_id, status, updated_at
                        ) VALUES (?, ?, ?, 'draft', ?)
                        """,
                        (term_id, class_group["id"], subject_id, now),
                    )
                    submission_id = db.execute(
                        """
                        SELECT id FROM result_submissions
                        WHERE term_id = ? AND class_group_id = ? AND subject_id = ?
                        """,
                        (term_id, class_group["id"], subject_id),
                    ).fetchone()["id"]
                else:
                    submission_id = submission["id"]
                    if submission["status"] != "draft":
                        db.execute(
                            """
                            UPDATE result_submissions
                            SET status = 'draft', submitted_by = NULL, submitted_at = NULL,
                                reviewed_by = NULL, reviewed_at = NULL,
                                approved_by = NULL, approved_at = NULL,
                                published_by = NULL, published_at = NULL, updated_at = ?
                            WHERE id = ?
                            """,
                            (now, submission_id),
                        )
                        record_result_audit(
                            db,
                            submission_id=submission_id,
                            actor_user_id=g.user["id"],
                            action="reopened_for_edit",
                            created_at=now,
                            note="Management editing reset the submission to draft.",
                        )
                for student_id in touched_students:
                    old_entries = existing_entries.get(student_id, {})
                    new_entries = {
                        (entry[3], entry[4]): entry for entry in entries_by_student[student_id]
                    }
                    for entry_key in set(old_entries) | set(new_entries):
                        old_entry = old_entries.get(entry_key)
                        new_entry = new_entries.get(entry_key)
                        old_score = old_entry["score"] if old_entry else None
                        new_score = new_entry[5] if new_entry else None
                        if old_score == new_score:
                            continue
                        record_result_audit(
                            db,
                            submission_id=submission_id,
                            actor_user_id=g.user["id"],
                            action="mark_changed",
                            created_at=now,
                            student_id=student_id,
                            component=entry_key[0],
                            item_number=entry_key[1],
                            previous_score=old_score,
                            new_score=new_score,
                        )
                    db.execute(
                        """
                        DELETE FROM assessment_entries
                        WHERE term_id = ? AND subject_id = ? AND student_id = ?
                        """,
                        (term_id, subject_id, student_id),
                    )
                    if entries_by_student[student_id]:
                        db.executemany(
                            """
                            INSERT INTO assessment_entries (
                                term_id, subject_id, student_id, component,
                                item_number, score, maximum, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            entries_by_student[student_id],
                        )
                db.execute(
                    "UPDATE result_submissions SET updated_at = ? WHERE id = ?",
                    (now, submission_id),
                )
            flash(f"Saved assessment marks for {len(touched_students)} student records.")
        return redirect(
            url_for(
                "assessments",
                term_id=term_id,
                grade=grade_level,
                stream=stream,
                subject_id=subject_id,
            )
        )
    return render_assessments(db)


@app.route("/results/review", methods=("GET", "POST"))
@permission_required_any("results.review", "results.approve", "results.publish")
def results_review():
    db = get_db()
    if request.method == "POST":
        try:
            submission_id = int(request.form.get("submission_id", ""))
        except ValueError:
            abort(400, "Invalid result submission.")
        action = request.form.get("action", "")
        transitions = {
            "review": ("results.review", "submitted", "reviewed", "reviewed_by", "reviewed_at"),
            "approve": ("results.approve", "reviewed", "approved", "approved_by", "approved_at"),
            "publish": ("results.publish", "approved", "published", "published_by", "published_at"),
            "return": ("results.review", None, "draft", None, None),
        }
        transition = transitions.get(action)
        if transition is None or transition[0] not in g.permissions:
            abort(403)
        submission = db.execute(
            "SELECT * FROM result_submissions WHERE id = ?", (submission_id,)
        ).fetchone()
        if submission is None:
            abort(404)
        permission, expected_status, next_status, actor_column, time_column = transition
        if action == "return":
            if submission["status"] not in ("submitted", "reviewed", "approved"):
                abort(409, "Only unfinalized results can be returned for correction.")
        elif submission["status"] != expected_status:
            abort(409, f"Results must be {expected_status} before this action.")
        now = datetime.now(timezone.utc).isoformat()
        with db:
            if action == "return":
                db.execute(
                    """
                    UPDATE result_submissions
                    SET status = 'draft', submitted_by = NULL, submitted_at = NULL,
                        reviewed_by = NULL, reviewed_at = NULL,
                        approved_by = NULL, approved_at = NULL,
                        published_by = NULL, published_at = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (now, submission_id),
                )
            else:
                db.execute(
                    f"""
                    UPDATE result_submissions
                    SET status = ?, {actor_column} = ?, {time_column} = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (next_status, g.user["id"], now, now, submission_id),
                )
            record_result_audit(
                db,
                submission_id=submission_id,
                actor_user_id=g.user["id"],
                action={
                    "review": "reviewed",
                    "approve": "approved",
                    "publish": "published",
                    "return": "returned",
                }[action],
                created_at=now,
            )
        flash(f"Results {next_status}.")
        return redirect(url_for("results_review"))

    submissions = db.execute(
        """
        SELECT result_submissions.*, academic_terms.name AS term_name,
               academic_terms.academic_year, class_groups.grade_level,
               class_groups.stream, subjects.name AS subject_name,
               submitted_user.username AS submitted_by_name
        FROM result_submissions
        JOIN academic_terms ON academic_terms.id = result_submissions.term_id
        JOIN class_groups ON class_groups.id = result_submissions.class_group_id
        JOIN subjects ON subjects.id = result_submissions.subject_id
        LEFT JOIN users AS submitted_user ON submitted_user.id = result_submissions.submitted_by
        ORDER BY CASE result_submissions.status
            WHEN 'submitted' THEN 0 WHEN 'reviewed' THEN 1 WHEN 'approved' THEN 2
            WHEN 'draft' THEN 3 ELSE 4 END,
            result_submissions.updated_at DESC
        """
    ).fetchall()
    return render_template("results_review.html", submissions=submissions)


@app.route("/notifications", methods=("GET", "POST"))
@permission_required("notifications.view")
def notifications():
    db = get_db()
    if request.method == "POST":
        try:
            notification_id = int(request.form.get("notification_id", ""))
        except ValueError:
            abort(400, "Invalid notification.")
        with db:
            db.execute(
                "UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?",
                (notification_id, g.user["id"]),
            )
        return redirect(url_for("notifications"))
    items = db.execute(
        """
        SELECT * FROM notifications
        WHERE user_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (g.user["id"],),
    ).fetchall()
    return render_template("notifications.html", notifications=items)


@app.route("/announcements", methods=("GET", "POST"))
@permission_required_any("announcements.manage", "announcements.view")
def announcements():
    db = get_db()
    if request.method == "POST":
        if "announcements.manage" not in g.permissions:
            abort(403)
        action = request.form.get("action", "")
        now = datetime.now(timezone.utc).isoformat()
        if action == "create":
            title = request.form.get("title", "").strip()
            body = request.form.get("body", "").strip()
            audience = request.form.get("audience", "").strip()
            audience_role = request.form.get("audience_role", "").strip()
            allowed_roles = {code for code, _name in ROLE_DEFINITIONS}
            valid_audience = audience in ("all", "teachers", "management", "role")
            valid_role = audience != "role" or audience_role in allowed_roles
            if not title or len(title) > 140 or not body or len(body) > 4000:
                flash("Enter a title of 1–140 characters and announcement text of 1–4,000 characters.")
            elif not valid_audience or not valid_role:
                flash("Choose a valid announcement audience.")
            else:
                with db:
                    db.execute(
                        """
                        INSERT INTO school_announcements (
                            title, body, audience, audience_role, status,
                            created_by, created_at
                        ) VALUES (?, ?, ?, ?, 'draft', ?, ?)
                        """,
                        (
                            title,
                            body,
                            audience,
                            audience_role if audience == "role" else "",
                            g.user["id"],
                            now,
                        ),
                    )
                flash("Announcement saved as a draft.")
                return redirect(url_for("announcements"))
        elif action in ("publish", "archive"):
            try:
                announcement_id = int(request.form.get("announcement_id", ""))
            except ValueError:
                abort(400, description="Choose a valid announcement.")
            status = "published" if action == "publish" else "archived"
            current = db.execute(
                "SELECT status FROM school_announcements WHERE id = ?",
                (announcement_id,),
            ).fetchone()
            if current is None:
                abort(404)
            if action == "publish" and current["status"] != "draft":
                flash("Only a draft announcement can be published.")
            else:
                with db:
                    db.execute(
                        """
                        UPDATE school_announcements
                        SET status = ?, published_by = ?, published_at = ?
                        WHERE id = ?
                        """,
                        (
                            status,
                            g.user["id"] if action == "publish" else None,
                            now if action == "publish" else None,
                            announcement_id,
                        ),
                    )
                flash("Announcement published." if action == "publish" else "Announcement archived.")
                return redirect(url_for("announcements"))
        else:
            abort(400, description="Choose a valid announcement action.")

    all_items = db.execute(
        """
        SELECT school_announcements.*, users.username AS author
        FROM school_announcements
        JOIN users ON users.id = school_announcements.created_by
        ORDER BY COALESCE(school_announcements.published_at, school_announcements.created_at) DESC,
                 school_announcements.id DESC
        """
    ).fetchall()
    viewer_roles = set(g.role_codes)
    teacher_roles = {"class_teacher", "subject_teacher", "headteacher"}
    management_roles = {"proprietor", "administrator", "accountant", "secretary", "headteacher"}
    visible = []
    drafts = []
    can_manage = "announcements.manage" in g.permissions
    for item in all_items:
        if can_manage and item["status"] != "published":
            drafts.append(item)
        if item["status"] != "published":
            continue
        if (
            item["audience"] == "all"
            or (item["audience"] == "teachers" and viewer_roles & teacher_roles)
            or (item["audience"] == "management" and viewer_roles & management_roles)
            or (item["audience"] == "role" and item["audience_role"] in viewer_roles)
        ):
            visible.append(item)
    return render_template(
        "announcements.html",
        announcements=visible,
        drafts=drafts,
        can_manage=can_manage,
        role_names=ROLE_DEFINITIONS,
    )


@app.route("/syllabus", methods=("GET", "POST"))
@permission_required_any(
    "syllabus.view", "syllabus.view_assigned", "syllabus.update_assigned"
)
def syllabus_coverage():
    db = get_db()
    current_term = db.execute(
        "SELECT academic_year FROM academic_terms WHERE role = 'current'"
    ).fetchone()
    academic_year = current_term["academic_year"] if current_term else ""
    school_wide = "syllabus.view" in g.permissions
    assignments = []
    if school_wide:
        assignments = db.execute(
            """
            SELECT class_groups.id AS class_group_id, class_groups.grade_level,
                   class_groups.stream, subjects.id AS subject_id, subjects.name
            FROM class_groups
            JOIN subjects ON subjects.grade_level = class_groups.grade_level
                AND subjects.stream = class_groups.stream
            ORDER BY class_groups.grade_level, class_groups.stream, subjects.name
            """
        ).fetchall()
    elif academic_year:
        assignments = db.execute(
            """
            SELECT DISTINCT class_groups.id AS class_group_id, class_groups.grade_level,
                   class_groups.stream, subjects.id AS subject_id, subjects.name
            FROM teacher_assignments
            JOIN staff ON staff.id = teacher_assignments.staff_id
            JOIN class_groups ON class_groups.id = teacher_assignments.class_group_id
            JOIN subjects ON subjects.grade_level = class_groups.grade_level
                AND subjects.stream = class_groups.stream
                AND (teacher_assignments.role_code = 'class_teacher'
                     OR subjects.id = teacher_assignments.subject_id)
            WHERE staff.user_id = ? AND staff.is_active = 1
              AND teacher_assignments.is_active = 1
              AND teacher_assignments.academic_year = ?
            ORDER BY class_groups.grade_level, class_groups.stream, subjects.name
            """,
            (g.user["id"], academic_year),
        ).fetchall()

    assignment_pairs = {
        (row["class_group_id"], row["subject_id"]) for row in assignments
    }
    if request.method == "POST":
        if "syllabus.update_assigned" not in g.permissions:
            abort(403)
        try:
            class_value, separator, subject_value = request.form.get(
                "assignment_pair", ""
            ).partition("|")
            if not separator:
                raise ValueError
            class_group_id = int(class_value)
            subject_id = int(subject_value)
        except ValueError:
            class_group_id = subject_id = 0
        topic = request.form.get("topic", "").strip()
        taught_on = request.form.get("taught_on", "").strip()
        note = request.form.get("progress_note", "").strip()
        try:
            date.fromisoformat(taught_on)
            valid_date = True
        except ValueError:
            valid_date = False
        if (class_group_id, subject_id) not in assignment_pairs:
            flash("Choose an assigned class and subject.")
        elif not topic or len(topic) > 160 or len(note) > 500:
            flash("Enter a topic up to 160 characters and a note no longer than 500 characters.")
        elif not valid_date or date.fromisoformat(taught_on) > date.today():
            flash("Enter a valid coverage date no later than today.")
        else:
            staff = db.execute(
                "SELECT id FROM staff WHERE user_id = ? AND is_active = 1",
                (g.user["id"],),
            ).fetchone()
            if staff is None:
                abort(403)
            with db:
                db.execute(
                    """
                    INSERT INTO syllabus_coverage (
                        staff_id, class_group_id, subject_id, academic_year,
                        topic, taught_on, progress_note, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        staff["id"],
                        class_group_id,
                        subject_id,
                        academic_year,
                        topic,
                        taught_on,
                        note,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
            flash("Syllabus coverage saved.")
            return redirect(url_for("syllabus_coverage"))

    conditions = []
    parameters = []
    if academic_year:
        conditions.append("syllabus_coverage.academic_year = ?")
        parameters.append(academic_year)
    if not school_wide:
        if assignment_pairs:
            conditions.append(
                "(" + " OR ".join(
                    "(syllabus_coverage.class_group_id = ? AND syllabus_coverage.subject_id = ?)"
                    for _pair in assignment_pairs
                ) + ")"
            )
            for class_id, subject_id in assignment_pairs:
                parameters.extend((class_id, subject_id))
        else:
            conditions.append("1 = 0")
    coverage = db.execute(
        f"""
        SELECT syllabus_coverage.*, staff.first_name, staff.last_name,
               class_groups.grade_level, class_groups.stream, subjects.name AS subject_name
        FROM syllabus_coverage
        JOIN staff ON staff.id = syllabus_coverage.staff_id
        JOIN class_groups ON class_groups.id = syllabus_coverage.class_group_id
        JOIN subjects ON subjects.id = syllabus_coverage.subject_id
        {("WHERE " + " AND ".join(conditions)) if conditions else ""}
        ORDER BY syllabus_coverage.taught_on DESC, syllabus_coverage.id DESC
        LIMIT 500
        """,
        parameters,
    ).fetchall()
    return render_template(
        "syllabus.html",
        assignments=assignments,
        coverage=coverage,
        can_update="syllabus.update_assigned" in g.permissions,
        school_wide=school_wide,
        academic_year=academic_year,
        today=date.today().isoformat(),
    )


@app.route("/staff-performance", methods=("GET", "POST"))
@permission_required_any(
    "staff_performance.view", "staff_performance.manage"
)
def staff_performance():
    db = get_db()
    if request.method == "POST":
        if "staff_performance.manage" not in g.permissions:
            abort(403)
        try:
            staff_id = int(request.form.get("staff_id", ""))
        except ValueError:
            staff_id = 0
        review_period = request.form.get("review_period", "").strip()
        strengths = request.form.get("strengths", "").strip()
        improvement_areas = request.form.get("improvement_areas", "").strip()
        recommendations = request.form.get("recommendations", "").strip()
        staff = db.execute(
            "SELECT id FROM staff WHERE id = ? AND is_active = 1",
            (staff_id,),
        ).fetchone()
        if staff is None:
            flash("Choose an active staff member.")
        elif (
            not review_period or len(review_period) > 80
            or not strengths or len(strengths) > 2000
            or not improvement_areas or len(improvement_areas) > 2000
            or len(recommendations) > 2000
        ):
            flash("Complete the review period, strengths, and improvement areas within the allowed lengths.")
        else:
            now = datetime.now(timezone.utc).isoformat()
            with db:
                db.execute(
                    """
                    INSERT INTO staff_reviews (
                        staff_id, review_period, strengths, improvement_areas,
                        recommendations, reviewer_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(staff_id, review_period) DO UPDATE SET
                        strengths = excluded.strengths,
                        improvement_areas = excluded.improvement_areas,
                        recommendations = excluded.recommendations,
                        reviewer_id = excluded.reviewer_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        staff_id,
                        review_period,
                        strengths,
                        improvement_areas,
                        recommendations,
                        g.user["id"],
                        now,
                        now,
                    ),
                )
            flash("Staff performance review saved.")
            return redirect(url_for("staff_performance"))

    staff = db.execute(
        """
        SELECT id, staff_number, first_name, last_name, job_title
        FROM staff WHERE is_active = 1
        ORDER BY last_name COLLATE NOCASE, first_name COLLATE NOCASE
        """
    ).fetchall()
    reviews = db.execute(
        """
        SELECT staff_reviews.*, staff.first_name, staff.last_name,
               staff.staff_number, users.username AS reviewer
        FROM staff_reviews
        JOIN staff ON staff.id = staff_reviews.staff_id
        JOIN users ON users.id = staff_reviews.reviewer_id
        ORDER BY staff_reviews.updated_at DESC, staff_reviews.id DESC
        LIMIT 500
        """
    ).fetchall()
    return render_template(
        "staff_performance.html",
        staff=staff,
        reviews=reviews,
        can_manage="staff_performance.manage" in g.permissions,
    )


def selected_term(db, term_value=None):
    terms = db.execute(
        "SELECT * FROM academic_terms ORDER BY academic_year DESC, created_at DESC"
    ).fetchall()
    try:
        term_id = int(term_value or request.args.get("term_id", ""))
    except (ValueError, TypeError):
        term_id = 0
    term = next((item for item in terms if item["id"] == term_id), None)
    if term is None:
        term = next((item for item in terms if item["role"] == "current"), None)
    if term is None and terms:
        term = terms[0]
    return terms, term


@app.get("/reports")
@permission_required("reports.view")
def reports():
    db = get_db()
    terms, term = selected_term(db)
    classes = get_class_groups(db)
    grade_level = request.args.get("grade", "")
    stream = request.args.get("stream", "")
    class_key = request.args.get("class_key", "")
    if class_key:
        grade_level, separator, stream = class_key.partition("|")
        if not separator:
            grade_level = stream = ""
    class_keys = {(item["grade_level"], item["stream"]) for item in classes}
    if (grade_level, stream) not in class_keys:
        grade_level = stream = ""
    students, subjects, class_reports = ([], [], [])
    published_only = "results.review" not in g.permissions
    if term and grade_level:
        students, subjects, class_reports = build_class_report(
            db, term["id"], grade_level, stream, published_only=published_only
        )
    return render_template(
        "reports.html",
        terms=terms,
        term=term,
        classes=classes,
        grade_level=grade_level,
        stream=stream,
        subjects=subjects,
        class_reports=class_reports,
        published_only=published_only,
    )


@app.get("/reports/student/<int:student_id>")
@permission_required("reports.view")
def student_report(student_id):
    db = get_db()
    student = db.execute(
        "SELECT * FROM students WHERE id = ? AND archived_at IS NULL", (student_id,)
    ).fetchone()
    if student is None:
        abort(404)
    terms, term = selected_term(db)
    report = None
    subjects = []
    published_only = "results.review" not in g.permissions
    if term:
        _students, subjects, class_reports = build_class_report(
            db,
            term["id"],
            student["grade_level"],
            student["stream"],
            published_only=published_only,
        )
        report = next(
            (item for item in class_reports if item["student"]["id"] == student_id),
            None,
        )
    return render_template(
        "student_report.html",
        student=student,
        terms=terms,
        term=term,
        subjects=subjects,
        report=report,
        published_only=published_only,
    )


@app.template_filter("money")
def money_text(pesewas):
    return f"GHS {pesewas / 100:,.2f}"


@app.template_filter("school_date")
def school_date(value):
    if not value:
        return "Not set"
    return date.fromisoformat(value).strftime("%d %B %Y")


def fee_summary(db, fee_id):
    return db.execute(
        """
        SELECT student_fees.*,
               COALESCE((
                   SELECT SUM(financial_adjustments.amount_pesewas)
                   FROM financial_adjustments
                   WHERE financial_adjustments.student_fee_id = student_fees.id
                     AND financial_adjustments.status = 'approved'
               ), 0) AS adjusted_pesewas,
               COALESCE((
                   SELECT SUM(fee_payments.amount_pesewas)
                   FROM fee_payments
                   LEFT JOIN payment_details
                       ON payment_details.fee_payment_id = fee_payments.id
                   WHERE fee_payments.student_fee_id = student_fees.id
                     AND payment_details.reversed_at IS NULL
               ), 0) AS paid_pesewas
        FROM student_fees
        WHERE student_fees.id = ?
        """,
        (fee_id,),
    ).fetchone()


def fee_summary_for_student_term(db, student_id, term_id):
    fee = db.execute(
        """
        SELECT id FROM student_fees
        WHERE student_id = ? AND term_id = ?
        """,
        (student_id, term_id),
    ).fetchone()
    return fee_summary(db, fee["id"]) if fee else None


@app.get("/fees")
@permission_required("finance.view")
def fees():
    db = get_db()
    terms = db.execute(
        """
        SELECT * FROM academic_terms
        WHERE role IN ('current', 'next')
        ORDER BY CASE role WHEN 'current' THEN 0 ELSE 1 END
        """
    ).fetchall()
    term_by_role = {term["role"]: term for term in terms}
    classes = get_class_groups(db)
    grade_level = request.args.get("grade", "")
    stream = request.args.get("stream", "")
    class_key = request.args.get("class_key", "")
    if class_key:
        grade_level, separator, stream = class_key.partition("|")
        if not separator:
            grade_level = stream = ""
    class_keys = {(item["grade_level"], item["stream"]) for item in classes}
    if (grade_level, stream) not in class_keys:
        grade_level = stream = ""
    students = (
        get_class_students(db, grade_level, stream)
        if grade_level else db.execute(
            """
            SELECT * FROM students WHERE archived_at IS NULL
            ORDER BY grade_level, stream, last_name COLLATE NOCASE, first_name COLLATE NOCASE
            """
        ).fetchall()
    )
    fee_rows = db.execute(
        """
        SELECT student_fees.student_id, student_fees.term_id,
               student_fees.amount_due_pesewas,
               COALESCE(adjustment_totals.adjusted_pesewas, 0) AS adjusted_pesewas,
               COALESCE(payment_totals.paid_pesewas, 0) AS paid_pesewas
        FROM student_fees
        LEFT JOIN (
            SELECT student_fee_id, SUM(amount_pesewas) AS adjusted_pesewas
            FROM financial_adjustments
            WHERE status = 'approved'
            GROUP BY student_fee_id
        ) AS adjustment_totals ON adjustment_totals.student_fee_id = student_fees.id
        LEFT JOIN (
            SELECT fee_payments.student_fee_id,
                   SUM(fee_payments.amount_pesewas) AS paid_pesewas
            FROM fee_payments
            LEFT JOIN payment_details
                ON payment_details.fee_payment_id = fee_payments.id
            WHERE payment_details.reversed_at IS NULL
            GROUP BY fee_payments.student_fee_id
        ) AS payment_totals ON payment_totals.student_fee_id = student_fees.id
        """
    ).fetchall()
    fee_by_student = {}
    for row in fee_rows:
        fee_by_student.setdefault(row["student_id"], {})[row["term_id"]] = row

    financial_rows = []
    totals = {
        role: {"due": 0, "paid": 0, "balance": 0, "assigned": 0}
        for role in ("current", "next")
    }
    for student in students:
        student_fees = {}
        for role in ("current", "next"):
            term = term_by_role.get(role)
            fee = fee_by_student.get(student["id"], {}).get(term["id"]) if term else None
            summary = None
            if fee:
                due = fee["amount_due_pesewas"] - fee["adjusted_pesewas"]
                paid = fee["paid_pesewas"]
                summary = {
                    "due": due,
                    "paid": paid,
                    "balance": due - paid,
                    "adjusted": fee["adjusted_pesewas"],
                }
                totals[role]["due"] += due
                totals[role]["paid"] += paid
                totals[role]["balance"] += due - paid
                totals[role]["assigned"] += 1
            student_fees[role] = summary
        financial_rows.append({"student": student, "fees": student_fees})

    return render_template(
        "fees.html",
        terms=terms,
        term_by_role=term_by_role,
        classes=classes,
        grade_level=grade_level,
        stream=stream,
        financial_rows=financial_rows,
        totals=totals,
    )


@app.route("/fees/student/<int:student_id>", methods=("GET", "POST"))
@permission_required("finance.view")
def student_fees(student_id):
    db = get_db()
    student = db.execute(
        "SELECT * FROM students WHERE id = ? AND archived_at IS NULL", (student_id,)
    ).fetchone()
    if student is None:
        abort(404)

    terms = db.execute(
        """
        SELECT * FROM academic_terms
        WHERE role IN ('current', 'next')
        ORDER BY CASE role WHEN 'current' THEN 0 ELSE 1 END
        """
    ).fetchall()
    allowed_terms = {term["id"]: term for term in terms}

    if request.method == "POST":
        action = request.form.get("action", "")
        required_permission = {
            "set_fee": "finance.manage",
            "add_charge": "finance.manage",
            "remove_charge": "finance.manage",
            "record_payment": "finance.record_payment",
            "create_adjustment": "finance.adjust",
        }.get(action)
        if required_permission is None:
            abort(400, description="Choose a valid fee action.")
        if required_permission not in g.permissions:
            abort(403)
        try:
            term_id = int(request.form.get("term_id", ""))
        except ValueError:
            term_id = 0
        term = allowed_terms.get(term_id)
        if term is None:
            flash("Assign the term as Current or Next in Academic setup before adding fees.")
            return redirect(url_for("student_fees", student_id=student_id))

        if action == "set_fee":
            amount = parse_pesewas(request.form.get("amount_due", ""))
            if amount is None:
                flash("Enter a valid fee amount of zero or more.")
                return redirect(url_for("student_fees", student_id=student_id))
            fee = fee_summary_for_student_term(db, student_id, term_id)
            other_charges = 0
            if fee:
                other_charges = db.execute(
                    """
                    SELECT COALESCE(SUM(amount_pesewas), 0)
                    FROM student_fee_items
                    WHERE student_fee_id = ? AND category != 'school_fee'
                    """,
                    (fee["id"],),
                ).fetchone()[0]
            if fee and amount + other_charges < fee["adjusted_pesewas"] + fee["paid_pesewas"]:
                flash("The fee cannot be less than approved adjustments and payments already recorded.")
                return redirect(url_for("student_fees", student_id=student_id))
            now = datetime.now(timezone.utc).isoformat()
            with db:
                fee_id = db.execute(
                    """
                    INSERT INTO student_fees
                        (student_id, term_id, amount_due_pesewas, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(student_id, term_id) DO UPDATE SET
                        amount_due_pesewas = excluded.amount_due_pesewas,
                        updated_at = excluded.updated_at
                    RETURNING id
                    """,
                    (student_id, term_id, amount + other_charges, now),
                ).fetchone()["id"]
                school_item = db.execute(
                    """
                    SELECT id FROM student_fee_items
                    WHERE student_fee_id = ? AND category = 'school_fee'
                    ORDER BY id LIMIT 1
                    """,
                    (fee_id,),
                ).fetchone()
                if amount:
                    if school_item:
                        db.execute(
                            """
                            UPDATE student_fee_items
                            SET amount_pesewas = ?, created_by = ?, created_at = ?
                            WHERE id = ?
                            """,
                            (amount, g.user["id"], now, school_item["id"]),
                        )
                    else:
                        db.execute(
                            """
                            INSERT INTO student_fee_items (
                                student_fee_id, category, description,
                                amount_pesewas, created_by, created_at
                            ) VALUES (?, 'school_fee', ?, ?, ?, ?)
                            """,
                            (fee_id, "Base school fee", amount, g.user["id"], now),
                        )
                elif school_item:
                    db.execute(
                        "DELETE FROM student_fee_items WHERE id = ?",
                        (school_item["id"],),
                    )
            flash(f"{term['name']} fee saved.")
        elif action == "add_charge":
            fee = fee_summary_for_student_term(db, student_id, term_id)
            category = request.form.get("category", "").strip()
            description = request.form.get("charge_description", "").strip()
            amount = parse_pesewas(
                request.form.get("charge_amount", ""), allow_zero=False
            )
            if category not in {code for code, _label in FEE_CATEGORIES if code != "school_fee"}:
                flash("Choose a valid charge category.")
            elif amount is None or len(description) > 200:
                flash("Enter a valid charge amount and a description no longer than 200 characters.")
            else:
                now = datetime.now(timezone.utc).isoformat()
                with db:
                    if fee is None:
                        fee_id = db.execute(
                            """
                            INSERT INTO student_fees (
                                student_id, term_id, amount_due_pesewas, updated_at
                            ) VALUES (?, ?, 0, ?) RETURNING id
                            """,
                            (student_id, term_id, now),
                        ).fetchone()["id"]
                    else:
                        fee_id = fee["id"]
                    db.execute(
                        """
                        INSERT INTO student_fee_items (
                            student_fee_id, category, description, amount_pesewas,
                            created_by, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (fee_id, category, description, amount, g.user["id"], now),
                    )
                    db.execute(
                        """
                        UPDATE student_fees
                        SET amount_due_pesewas = amount_due_pesewas + ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (amount, now, fee_id),
                    )
                flash("Fee charge added.")
        elif action == "remove_charge":
            try:
                charge_id = int(request.form.get("charge_id", ""))
            except ValueError:
                charge_id = 0
            charge = db.execute(
                """
                SELECT student_fee_items.id, student_fee_items.amount_pesewas,
                       student_fees.id AS fee_id, student_fees.term_id
                FROM student_fee_items
                JOIN student_fees ON student_fees.id = student_fee_items.student_fee_id
                WHERE student_fee_items.id = ? AND student_fees.student_id = ?
                  AND student_fees.term_id = ? AND student_fee_items.category != 'school_fee'
                """,
                (charge_id, student_id, term_id),
            ).fetchone()
            fee = fee_summary(db, charge["fee_id"]) if charge else None
            if fee is None:
                abort(404)
            if fee["amount_due_pesewas"] - charge["amount_pesewas"] < (
                fee["adjusted_pesewas"] + fee["paid_pesewas"]
            ):
                flash("This charge cannot be removed because approved adjustments or payments depend on it.")
            else:
                with db:
                    db.execute(
                        "DELETE FROM student_fee_items WHERE id = ?",
                        (charge_id,),
                    )
                    db.execute(
                        """
                        UPDATE student_fees
                        SET amount_due_pesewas = amount_due_pesewas - ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            charge["amount_pesewas"],
                            datetime.now(timezone.utc).isoformat(),
                            charge["fee_id"],
                        ),
                    )
                flash("Fee charge removed.")
        elif action == "record_payment":
            amount = parse_pesewas(
                request.form.get("payment_amount", ""), allow_zero=False
            )
            paid_on = request.form.get("paid_on", "").strip()
            note = request.form.get("note", "").strip()
            payment_method = request.form.get("payment_method", "").strip()
            reference = request.form.get("reference", "").strip()
            try:
                payment_date = date.fromisoformat(paid_on)
            except ValueError:
                flash("Enter a valid payment date.")
                return redirect(url_for("student_fees", student_id=student_id))
            if (
                amount is None
                or len(note) > 200
                or len(reference) > 100
                or payment_method not in ("cash", "mobile_money", "bank", "cheque", "other")
                or payment_date > date.today()
            ):
                flash("Enter a valid payment amount, date, method, and reference.")
                return redirect(url_for("student_fees", student_id=student_id))
            fee = fee_summary_for_student_term(db, student_id, term_id)
            if fee is None:
                flash("Set the term fee before recording a payment.")
                return redirect(url_for("student_fees", student_id=student_id))
            remaining = (
                fee["amount_due_pesewas"]
                - fee["adjusted_pesewas"]
                - fee["paid_pesewas"]
            )
            if amount > remaining:
                flash("The payment cannot exceed the remaining balance.")
                return redirect(url_for("student_fees", student_id=student_id))
            now = datetime.now(timezone.utc).isoformat()
            with db:
                payment_id = db.execute(
                    """
                    INSERT INTO fee_payments (
                        student_fee_id, amount_pesewas, paid_on, note, created_at
                    ) VALUES (?, ?, ?, ?, ?) RETURNING id
                    """,
                    (
                        fee["id"],
                        amount,
                        paid_on,
                        note,
                        now,
                    ),
                ).fetchone()["id"]
                receipt_number = f"BIS-{payment_date.year}-REC-{payment_id:06d}"
                db.execute(
                    """
                    INSERT INTO payment_details (
                        fee_payment_id, receipt_number, payment_method, reference,
                        recorded_by
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        payment_id,
                        receipt_number,
                        payment_method,
                        reference,
                        g.user["id"],
                    ),
                )
            flash(f"Payment recorded. Receipt {receipt_number} is ready to print.")
        elif action == "create_adjustment":
            fee = fee_summary_for_student_term(db, student_id, term_id)
            adjustment_type = request.form.get("adjustment_type", "").strip()
            amount = parse_pesewas(
                request.form.get("adjustment_amount", ""), allow_zero=False
            )
            reason = request.form.get("adjustment_reason", "").strip()
            if fee is None:
                flash("Set the term fee before requesting an adjustment.")
            elif adjustment_type not in ("discount", "scholarship", "concession"):
                flash("Choose a valid adjustment type.")
            elif amount is None or amount > fee["amount_due_pesewas"] or not reason or len(reason) > 300:
                flash("Enter a valid adjustment amount and reason of no more than 300 characters.")
            else:
                with db:
                    db.execute(
                        """
                        INSERT INTO financial_adjustments (
                            student_fee_id, adjustment_type, amount_pesewas,
                            reason, status, requested_by, created_at
                        ) VALUES (?, ?, ?, ?, 'pending', ?, ?)
                        """,
                        (
                            fee["id"],
                            adjustment_type,
                            amount,
                            reason,
                            g.user["id"],
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                flash("Adjustment request sent to the Proprietor for approval.")
        return redirect(url_for("student_fees", student_id=student_id))

    fee_summaries = {}
    fee_items = {}
    base_fees = {}
    fee_rows = db.execute(
        "SELECT id, term_id FROM student_fees WHERE student_id = ?",
        (student_id,),
    ).fetchall()
    for fee_row in fee_rows:
        row = fee_summary(db, fee_row["id"])
        fee_summaries[row["term_id"]] = row
        items = db.execute(
            """
            SELECT * FROM student_fee_items
            WHERE student_fee_id = ?
            ORDER BY id
            """,
            (fee_row["id"],),
        ).fetchall()
        fee_items[row["term_id"]] = items
        non_school_charges = sum(
            item["amount_pesewas"] for item in items
            if item["category"] != "school_fee"
        )
        school_items = [
            item for item in items if item["category"] == "school_fee"
        ]
        base_fees[row["term_id"]] = (
            sum(item["amount_pesewas"] for item in school_items)
            if school_items
            else row["amount_due_pesewas"] - non_school_charges
        )
    payment_history = {
        term_id: db.execute(
            """
            SELECT fee_payments.*, payment_details.receipt_number,
                   payment_details.payment_method, payment_details.reconciled_at,
                   payment_details.reversed_at, payment_details.reversal_reason
            FROM fee_payments
            JOIN student_fees ON student_fees.id = fee_payments.student_fee_id
            LEFT JOIN payment_details
                ON payment_details.fee_payment_id = fee_payments.id
            WHERE student_fees.student_id = ? AND student_fees.term_id = ?
            ORDER BY fee_payments.paid_on DESC, fee_payments.id DESC
            """,
            (student_id, term_id),
        ).fetchall()
        for term_id in allowed_terms
    }
    adjustments = db.execute(
        """
        SELECT financial_adjustments.*, users.username AS requested_by_name,
               approver.username AS decided_by_name, student_fees.term_id
        FROM financial_adjustments
        JOIN student_fees ON student_fees.id = financial_adjustments.student_fee_id
        JOIN users ON users.id = financial_adjustments.requested_by
        LEFT JOIN users AS approver ON approver.id = financial_adjustments.decided_by
        WHERE student_fees.student_id = ?
        ORDER BY financial_adjustments.created_at DESC
        """,
        (student_id,),
    ).fetchall()
    return render_template(
        "student_fees.html",
        student=student,
        terms=terms,
        fee_summaries=fee_summaries,
        fee_items=fee_items,
        fee_categories=FEE_CATEGORIES,
        base_fees=base_fees,
        payment_history=payment_history,
        adjustments=adjustments,
        can_adjust="finance.adjust" in g.permissions,
        can_manage="finance.manage" in g.permissions,
        today=date.today().isoformat(),
    )


@app.route("/finance", methods=("GET", "POST"))
@permission_required("finance.report")
def finance_office():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "")
        now = datetime.now(timezone.utc).isoformat()
        if action == "record_expense":
            if "finance.manage" not in g.permissions:
                abort(403)
            category = request.form.get("category", "").strip()
            payee = request.form.get("payee", "").strip()
            description = request.form.get("description", "").strip()
            amount = parse_pesewas(request.form.get("amount", ""), allow_zero=False)
            expense_date_value = request.form.get("expense_date", "").strip()
            try:
                expense_date = date.fromisoformat(expense_date_value)
            except ValueError:
                expense_date = None
            allowed_categories = {
                "Utilities", "Supplies", "Repairs", "Transport", "Salaries", "Other"
            }
            if category not in allowed_categories:
                flash("Choose a valid expense category.")
            elif amount is None or not description or len(description) > 500 or len(payee) > 120:
                flash("Enter a valid amount, payee, and description no longer than 500 characters.")
            elif expense_date is None or expense_date > date.today():
                flash("Enter a valid expense date no later than today.")
            else:
                with db:
                    db.execute(
                        """
                        INSERT INTO school_expenses (
                            category, payee, description, amount_pesewas,
                            expense_date, status, submitted_by, created_at
                        ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
                        """,
                        (
                            category,
                            payee,
                            description,
                            amount,
                            expense_date_value,
                            g.user["id"],
                            now,
                        ),
                    )
                flash("Expense submitted for Proprietor approval.")
                return redirect(url_for("finance_office"))
        elif action in ("approve_expense", "reject_expense"):
            if "approvals.major_finance" not in g.permissions:
                abort(403)
            try:
                expense_id = int(request.form.get("expense_id", ""))
            except ValueError:
                abort(400, description="Choose a valid expense.")
            expense = db.execute(
                "SELECT status, submitted_by FROM school_expenses WHERE id = ?",
                (expense_id,),
            ).fetchone()
            if expense is None:
                abort(404)
            if expense["status"] != "pending":
                flash("That expense has already been decided.")
            elif expense["submitted_by"] == g.user["id"]:
                flash("A different authorized manager must approve or reject this expense.")
            else:
                status = "approved" if action == "approve_expense" else "rejected"
                with db:
                    db.execute(
                        """
                        UPDATE school_expenses
                        SET status = ?, decided_by = ?, decided_at = ?
                        WHERE id = ? AND status = 'pending'
                        """,
                        (status, g.user["id"], now, expense_id),
                    )
                flash("Expense " + status + ".")
                return redirect(url_for("finance_office"))
        elif action in ("approve_adjustment", "reject_adjustment"):
            if "approvals.major_finance" not in g.permissions:
                abort(403)
            try:
                adjustment_id = int(request.form.get("adjustment_id", ""))
            except ValueError:
                abort(400, description="Choose a valid adjustment.")
            adjustment = db.execute(
                """
                SELECT financial_adjustments.*, student_fees.amount_due_pesewas
                FROM financial_adjustments
                JOIN student_fees ON student_fees.id = financial_adjustments.student_fee_id
                WHERE financial_adjustments.id = ?
                """,
                (adjustment_id,),
            ).fetchone()
            if adjustment is None:
                abort(404)
            if adjustment["status"] != "pending":
                flash("That adjustment has already been decided.")
            elif adjustment["requested_by"] == g.user["id"]:
                flash("A different authorized manager must approve or reject this adjustment.")
            else:
                status = "approved" if action == "approve_adjustment" else "rejected"
                if status == "approved":
                    fee = fee_summary(db, adjustment["student_fee_id"])
                    if (
                        fee["adjusted_pesewas"] + adjustment["amount_pesewas"]
                        > fee["amount_due_pesewas"] - fee["paid_pesewas"]
                    ):
                        flash("This adjustment exceeds the unpaid fee balance and cannot be approved.")
                        return redirect(url_for("finance_office"))
                with db:
                    db.execute(
                        """
                        UPDATE financial_adjustments
                        SET status = ?, decided_by = ?, decided_at = ?
                        WHERE id = ? AND status = 'pending'
                        """,
                        (status, g.user["id"], now, adjustment_id),
                    )
                flash("Financial adjustment " + status + ".")
                return redirect(url_for("finance_office"))
        elif action == "reconcile_payment":
            if "finance.reconcile" not in g.permissions:
                abort(403)
            try:
                payment_id = int(request.form.get("payment_id", ""))
            except ValueError:
                abort(400, description="Choose a valid payment.")
            with db:
                result = db.execute(
                    """
                    UPDATE payment_details
                    SET reconciled_at = ?, reconciled_by = ?
                    WHERE fee_payment_id = ? AND reconciled_at IS NULL
                      AND reversed_at IS NULL
                    """,
                    (now, g.user["id"], payment_id),
                )
            if result.rowcount == 0:
                flash("That payment is already reconciled, reversed, or is a legacy payment without a receipt record.")
            else:
                flash("Payment marked as reconciled.")
                return redirect(url_for("finance_office"))
        elif action == "reverse_payment":
            if "finance.reverse" not in g.permissions:
                abort(403)
            try:
                payment_id = int(request.form.get("payment_id", ""))
            except ValueError:
                abort(400, description="Choose a valid payment.")
            reason = request.form.get("reason", "").strip()
            if not reason or len(reason) > 300:
                flash("Enter a reason of 1–300 characters to reverse a payment.")
            else:
                with db:
                    result = db.execute(
                        """
                        UPDATE payment_details
                        SET reversed_at = ?, reversed_by = ?, reversal_reason = ?
                        WHERE fee_payment_id = ? AND reversed_at IS NULL
                        """,
                        (now, g.user["id"], reason, payment_id),
                    )
                if result.rowcount == 0:
                    flash("That payment cannot be reversed or is a legacy payment without a receipt record.")
                else:
                    flash("Payment reversed. It remains in the audit history and is excluded from fee totals.")
                    return redirect(url_for("finance_office"))
        else:
            abort(400, description="Choose a valid financial action.")

    start_date = request.args.get("from", "").strip()
    end_date = request.args.get("to", "").strip()
    for label, value in (("start", start_date), ("end", end_date)):
        if value:
            try:
                date.fromisoformat(value)
            except ValueError:
                abort(400, description=f"Enter a valid {label} date.")
    if start_date and end_date and start_date > end_date:
        abort(400, description="The start date must be on or before the end date.")
    date_filter = ""
    date_parameters = []
    if start_date:
        date_filter += " AND fee_payments.paid_on >= ?"
        date_parameters.append(start_date)
    if end_date:
        date_filter += " AND fee_payments.paid_on <= ?"
        date_parameters.append(end_date)
    income = db.execute(
        f"""
        SELECT COALESCE(SUM(fee_payments.amount_pesewas), 0)
        FROM fee_payments
        LEFT JOIN payment_details
            ON payment_details.fee_payment_id = fee_payments.id
        WHERE payment_details.reversed_at IS NULL {date_filter}
        """,
        date_parameters,
    ).fetchone()[0]
    expense_filter = ""
    expense_parameters = []
    if start_date:
        expense_filter += " AND expense_date >= ?"
        expense_parameters.append(start_date)
    if end_date:
        expense_filter += " AND expense_date <= ?"
        expense_parameters.append(end_date)
    expenses_total = db.execute(
        "SELECT COALESCE(SUM(amount_pesewas), 0) FROM school_expenses WHERE status = 'approved'"
        + expense_filter,
        expense_parameters,
    ).fetchone()[0]
    expenses = db.execute(
        """
        SELECT school_expenses.*, users.username AS submitted_by_name,
               approver.username AS decided_by_name
        FROM school_expenses
        JOIN users ON users.id = school_expenses.submitted_by
        LEFT JOIN users AS approver ON approver.id = school_expenses.decided_by
        ORDER BY school_expenses.expense_date DESC, school_expenses.id DESC
        LIMIT 200
        """
    ).fetchall()
    adjustments = db.execute(
        """
        SELECT financial_adjustments.*, students.first_name, students.last_name,
               academic_terms.name AS term_name, users.username AS requested_by_name
        FROM financial_adjustments
        JOIN student_fees ON student_fees.id = financial_adjustments.student_fee_id
        JOIN students ON students.id = student_fees.student_id
        JOIN academic_terms ON academic_terms.id = student_fees.term_id
        JOIN users ON users.id = financial_adjustments.requested_by
        WHERE financial_adjustments.status = 'pending'
        ORDER BY financial_adjustments.created_at
        """
    ).fetchall()
    unreconciled = db.execute(
        """
        SELECT fee_payments.id AS payment_id, fee_payments.amount_pesewas,
               fee_payments.paid_on, payment_details.receipt_number,
               payment_details.payment_method, payment_details.reference,
               students.first_name, students.last_name, students.admission_number
        FROM payment_details
        JOIN fee_payments ON fee_payments.id = payment_details.fee_payment_id
        JOIN student_fees ON student_fees.id = fee_payments.student_fee_id
        JOIN students ON students.id = student_fees.student_id
        WHERE payment_details.reconciled_at IS NULL
          AND payment_details.reversed_at IS NULL
        ORDER BY fee_payments.paid_on, fee_payments.id
        LIMIT 500
        """
    ).fetchall()
    return render_template(
        "finance_office.html",
        income=income,
        expenses_total=expenses_total,
        net_income=income - expenses_total,
        expenses=expenses,
        adjustments=adjustments,
        unreconciled=unreconciled,
        start_date=start_date,
        end_date=end_date,
        can_approve="approvals.major_finance" in g.permissions,
        can_manage="finance.manage" in g.permissions,
        can_reconcile="finance.reconcile" in g.permissions,
        can_reverse="finance.reverse" in g.permissions,
        today=date.today().isoformat(),
    )


@app.get("/finance/invoice/<int:student_id>/<int:term_id>")
@permission_required("finance.view")
def fee_invoice(student_id, term_id):
    db = get_db()
    invoice = db.execute(
        """
        SELECT student_fees.*, students.first_name, students.last_name,
               students.admission_number, students.grade_level, students.stream,
               academic_terms.name AS term_name, academic_terms.academic_year
        FROM student_fees
        JOIN students ON students.id = student_fees.student_id
        JOIN academic_terms ON academic_terms.id = student_fees.term_id
        WHERE student_fees.student_id = ? AND student_fees.term_id = ?
        """,
        (student_id, term_id),
    ).fetchone()
    if invoice is None:
        abort(404)
    summary = fee_summary(db, invoice["id"])
    items = db.execute(
        """
        SELECT student_fee_items.*, users.username AS created_by_name
        FROM student_fee_items
        JOIN users ON users.id = student_fee_items.created_by
        WHERE student_fee_items.student_fee_id = ?
        ORDER BY student_fee_items.id
        """,
        (invoice["id"],),
    ).fetchall()
    categorized_total = sum(item["amount_pesewas"] for item in items)
    unitemized_amount = invoice["amount_due_pesewas"] - categorized_total
    category_labels = dict(FEE_CATEGORIES)
    invoice_number = (
        f"BIS-{invoice['academic_year'].replace('/', '-')}-INV-"
        f"{student_id:06d}-T{term_id:03d}"
    )
    return render_template(
        "fee_invoice.html",
        invoice=invoice,
        summary=summary,
        items=items,
        unitemized_amount=unitemized_amount,
        category_labels=category_labels,
        invoice_number=invoice_number,
        issued_on=date.today().isoformat(),
    )


@app.get("/finance/receipt/<int:payment_id>")
@permission_required("finance.view")
def payment_receipt(payment_id):
    receipt = get_db().execute(
        """
        SELECT fee_payments.*, payment_details.receipt_number,
               payment_details.payment_method, payment_details.reference,
               payment_details.reversed_at, payment_details.reversal_reason,
               students.first_name, students.last_name, students.admission_number,
               students.grade_level, students.stream, academic_terms.name AS term_name,
               academic_terms.academic_year, student_fees.student_id,
               users.username AS received_by
        FROM fee_payments
        JOIN payment_details ON payment_details.fee_payment_id = fee_payments.id
        JOIN student_fees ON student_fees.id = fee_payments.student_fee_id
        JOIN students ON students.id = student_fees.student_id
        JOIN academic_terms ON academic_terms.id = student_fees.term_id
        JOIN users ON users.id = payment_details.recorded_by
        WHERE fee_payments.id = ?
        """,
        (payment_id,),
    ).fetchone()
    if receipt is None:
        abort(404)
    return render_template("payment_receipt.html", receipt=receipt)


@app.route("/setup", methods=("GET", "POST"))
def setup():
    if admin_exists():
        return redirect(url_for("dashboard") if g.user is not None else url_for("login"))
    setup_error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirmation = request.form.get("password_confirmation", "")
        if not re.fullmatch(r"[A-Za-z0-9._-]{3,32}", username):
            setup_error = "Use a username of 3–32 letters, numbers, dots, dashes, or underscores."
        elif len(password) < 12:
            setup_error = "Choose a password with at least 12 characters."
        elif password != confirmation:
            setup_error = "The password entries do not match."
        else:
            created_at = datetime.now(timezone.utc).isoformat()
            password_hash = generate_password_hash(password)
            with get_db() as db:
                db.execute(
                    """
                    INSERT INTO users (
                        username, password_hash, is_active, created_at, updated_at
                    ) VALUES (?, ?, 1, ?, ?)
                    """,
                    (username, password_hash, created_at, created_at),
                )
                user = db.execute(
                    "SELECT id FROM users WHERE username = ?", (username,)
                ).fetchone()
                administrator_role_id = db.execute(
                    "SELECT id FROM roles WHERE code = 'administrator'"
                ).fetchone()["id"]
                db.execute(
                    """
                    INSERT INTO user_roles (user_id, role_id, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (user["id"], administrator_role_id, created_at),
                )
            session.clear()
            session["user_id"] = user["id"]
            flash("Administrator account created. Welcome to Bernavi.")
            return redirect(url_for("dashboard"))
    return render_template("setup.html", setup_error=setup_error)


@app.route("/login", methods=("GET", "POST"))
def login():
    if not admin_exists():
        return redirect(url_for("setup"))
    if g.user is not None:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = get_db().execute(
            """
            SELECT id, username, password_hash, is_active, must_change_password
            FROM users
            WHERE username = ?
            """,
            (username,),
        ).fetchone()
        if (
            user is None
            or not user["is_active"]
            or not check_password_hash(user["password_hash"], password)
        ):
            flash("The username or password was not recognized.")
        else:
            session.clear()
            session["user_id"] = user["id"]
            if user["must_change_password"]:
                flash("Set a new password before using your account.")
                return redirect(url_for("change_password"))
            flash("You are signed in.")
            return redirect(url_for("dashboard"))
    return render_template("login.html")


@app.route("/change-password", methods=("GET", "POST"))
@login_required
def change_password():
    password_error = None
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirmation = request.form.get("password_confirmation", "")
        user = get_db().execute(
            "SELECT password_hash FROM users WHERE id = ?", (g.user["id"],)
        ).fetchone()
        if not check_password_hash(user["password_hash"], current_password):
            password_error = "The current password is incorrect."
        elif len(new_password) < 12:
            password_error = "Choose a password with at least 12 characters."
        elif new_password == current_password:
            password_error = "Choose a new password different from your temporary password."
        elif new_password != confirmation:
            password_error = "The new password entries do not match."
        else:
            user_id = g.user["id"]
            now = datetime.now(timezone.utc).isoformat()
            with get_db() as db:
                db.execute(
                    """
                    UPDATE users
                    SET password_hash = ?, must_change_password = 0, updated_at = ?
                    WHERE id = ?
                    """,
                    (generate_password_hash(new_password), now, user_id),
                )
            session.clear()
            session["user_id"] = user_id
            flash("Password changed successfully.")
            return redirect(url_for("dashboard"))
    return render_template(
        "change_password.html",
        password_error=password_error,
        must_change=bool(g.user["must_change_password"]),
    )


@app.post("/logout")
@login_required
def logout():
    session.clear()
    flash("You have been signed out.")
    return redirect(url_for("login"))


@app.route("/students/new", methods=("GET", "POST"))
@permission_required("students.create")
def new_student():
    requested_grade = request.args.get("grade", "")
    values = {
        "enrollment_date": date.today().isoformat(),
        "gender": "",
        "grade_level": requested_grade if requested_grade in GRADE_LEVELS else "",
        "stream": request.args.get("stream", "").strip()[:32],
    }
    if request.method == "POST":
        values, error = validate_student_form()
        if error:
            flash(error)
        else:
            now = datetime.now(timezone.utc).isoformat()
            try:
                with get_db() as db:
                    db.execute(
                        """
                        INSERT INTO students (
                            admission_number, first_name, last_name, grade_level, stream,
                            guardian_name, guardian_phone, guardian_email, enrollment_date,
                            gender, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            values["admission_number"],
                            values["first_name"],
                            values["last_name"],
                            values["grade_level"],
                            values["stream"],
                            values["guardian_name"],
                            values["guardian_phone"],
                            values["guardian_email"],
                            values["enrollment_date"],
                            values["gender"],
                            now,
                            now,
                        ),
                    )
                    ensure_class_setup(
                        db, values["grade_level"], values["stream"], now
                    )
            except sqlite3.IntegrityError:
                flash("That admission number is already in use. Please check the student record.")
            else:
                flash("Student enrolled.")
                return redirect(url_for("students_list"))
    return render_template("student_form.html", student=None, values=values, grade_levels=GRADE_LEVELS)


@app.route("/students/<int:student_id>/edit", methods=("GET", "POST"))
@permission_required("students.update")
def edit_student(student_id):
    student = get_db().execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
    if student is None:
        abort(404)
    if student["archived_at"] is not None:
        flash("Restore this student before editing their record.")
        return redirect(url_for("students_list", status="archived"))

    values = dict(student)
    if request.method == "POST":
        values, error = validate_student_form()
        if error:
            flash(error)
        else:
            try:
                with get_db() as db:
                    db.execute(
                        """
                        UPDATE students SET
                            admission_number = ?, first_name = ?, last_name = ?,
                            grade_level = ?, stream = ?, guardian_name = ?,
                            guardian_phone = ?, guardian_email = ?, enrollment_date = ?,
                            gender = ?, admission_number_is_temporary = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            values["admission_number"],
                            values["first_name"],
                            values["last_name"],
                            values["grade_level"],
                            values["stream"],
                            values["guardian_name"],
                            values["guardian_phone"],
                            values["guardian_email"],
                            values["enrollment_date"],
                            values["gender"],
                            (
                                student["admission_number_is_temporary"]
                                if values["admission_number"] == student["admission_number"]
                                else 0
                            ),
                            datetime.now(timezone.utc).isoformat(),
                            student_id,
                        ),
                    )
                    ensure_class_setup(
                        db, values["grade_level"], values["stream"]
                    )
            except sqlite3.IntegrityError:
                flash("That admission number is already in use. Please check the student record.")
            else:
                flash("Student record updated.")
                return redirect(url_for("students_list"))
    return render_template(
        "student_form.html", student=student, values=values, grade_levels=GRADE_LEVELS
    )


@app.route("/students/<int:student_id>/admission", methods=("GET", "POST"))
@permission_required_any("students.documents.view", "students.documents.manage")
def student_admission(student_id):
    db = get_db()
    student = db.execute(
        "SELECT * FROM students WHERE id = ?", (student_id,)
    ).fetchone()
    if student is None:
        abort(404)
    if request.method == "POST":
        if "students.documents.manage" not in g.permissions:
            abort(403)
        action = request.form.get("action", "")
        now = datetime.now(timezone.utc).isoformat()
        if action == "upload_document":
            document_type = request.form.get("document_type", "").strip()
            uploaded_file = request.files.get("document")
            allowed_types = {"photograph", "birth_record", "transfer_record", "other"}
            extension_types = {
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".png": "image/png",
                ".webp": "image/webp",
                ".pdf": "application/pdf",
            }
            original_filename = secure_filename(uploaded_file.filename or "")
            extension = Path(original_filename).suffix.lower()
            if document_type not in allowed_types:
                flash("Choose a valid student document type.")
            elif not original_filename or extension not in extension_types:
                flash("Upload a JPG, PNG, WebP, or PDF file.")
            else:
                stored_filename = secrets.token_hex(16) + extension
                upload_directory = Path(app.config["STUDENT_UPLOAD_DIRECTORY"])
                upload_directory.mkdir(parents=True, exist_ok=True)
                stored_path = upload_directory / stored_filename
                uploaded_file.save(stored_path)
                saved_metadata = False
                try:
                    with db:
                        db.execute(
                            """
                            INSERT INTO student_documents (
                                student_id, document_type, original_filename,
                                stored_filename, content_type, uploaded_by, uploaded_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                student_id,
                                document_type,
                                original_filename,
                                stored_filename,
                                extension_types[extension],
                                g.user["id"],
                                now,
                            ),
                        )
                    saved_metadata = True
                finally:
                    if not saved_metadata:
                        stored_path.unlink(missing_ok=True)
                flash("Student document uploaded securely.")
                return redirect(url_for("student_admission", student_id=student_id))
        elif action == "add_guardian":
            full_name = request.form.get("full_name", "").strip()
            relationship = request.form.get("relationship", "").strip()
            phone = request.form.get("phone", "").strip()
            email = request.form.get("email", "").strip()
            if not full_name or len(full_name) > 100 or not relationship or len(relationship) > 60:
                flash("Enter a guardian name and relationship within the allowed length.")
            elif not phone or len(phone) > 40 or len(email) > 120 or (
                email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
            ):
                flash("Enter a valid guardian phone number and email address.")
            else:
                with db:
                    db.execute(
                        """
                        INSERT INTO student_guardians (
                            student_id, full_name, relationship, phone, email,
                            created_by, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            student_id,
                            full_name,
                            relationship,
                            phone,
                            email,
                            g.user["id"],
                            now,
                        ),
                    )
                flash("Guardian linked to the student record.")
                return redirect(url_for("student_admission", student_id=student_id))
        elif action == "remove_guardian":
            try:
                guardian_id = int(request.form.get("guardian_id", ""))
            except ValueError:
                abort(400, description="Choose a valid guardian.")
            with db:
                result = db.execute(
                    "DELETE FROM student_guardians WHERE id = ? AND student_id = ?",
                    (guardian_id, student_id),
                )
            if result.rowcount == 0:
                abort(404)
            flash("Additional guardian removed from this student record.")
            return redirect(url_for("student_admission", student_id=student_id))
        else:
            abort(400, description="Choose a valid admission-record action.")

    documents = db.execute(
        """
        SELECT student_documents.*, users.username AS uploaded_by_name
        FROM student_documents
        JOIN users ON users.id = student_documents.uploaded_by
        WHERE student_documents.student_id = ?
        ORDER BY student_documents.uploaded_at DESC, student_documents.id DESC
        """,
        (student_id,),
    ).fetchall()
    guardians = db.execute(
        """
        SELECT student_guardians.*, users.username AS created_by_name
        FROM student_guardians
        JOIN users ON users.id = student_guardians.created_by
        WHERE student_guardians.student_id = ?
        ORDER BY student_guardians.created_at, student_guardians.id
        """,
        (student_id,),
    ).fetchall()
    movements = db.execute(
        """
        SELECT student_movement_history.*, users.username AS recorded_by_name
        FROM student_movement_history
        JOIN users ON users.id = student_movement_history.recorded_by
        WHERE student_movement_history.student_id = ?
        ORDER BY student_movement_history.action_date DESC,
                 student_movement_history.id DESC
        """,
        (student_id,),
    ).fetchall()
    return render_template(
        "student_admission.html",
        student=student,
        documents=documents,
        guardians=guardians,
        movements=movements,
        can_manage_documents="students.documents.manage" in g.permissions,
        can_move="students.move" in g.permissions,
        grade_levels=GRADE_LEVELS,
        today=date.today().isoformat(),
    )


@app.get("/students/document/<int:document_id>")
@permission_required_any("students.documents.view", "students.documents.manage")
def download_student_document(document_id):
    document = get_db().execute(
        "SELECT stored_filename, original_filename FROM student_documents WHERE id = ?",
        (document_id,),
    ).fetchone()
    if document is None:
        abort(404)
    return send_from_directory(
        app.config["STUDENT_UPLOAD_DIRECTORY"],
        document["stored_filename"],
        as_attachment=True,
        download_name=document["original_filename"],
    )


@app.post("/students/<int:student_id>/movement")
@permission_required("students.move")
def student_movement(student_id):
    db = get_db()
    student = db.execute(
        "SELECT * FROM students WHERE id = ?", (student_id,)
    ).fetchone()
    if student is None:
        abort(404)
    if student["archived_at"] is not None:
        flash("Restore the student before recording another movement.")
        return redirect(url_for("student_admission", student_id=student_id))

    action = request.form.get("action", "").strip()
    reason = request.form.get("reason", "").strip()
    try:
        action_date = date.fromisoformat(request.form.get("action_date", "").strip())
    except (TypeError, ValueError):
        action_date = None
    if action not in ("transfer", "withdrawal"):
        abort(400, description="Choose transfer or withdrawal.")
    if not reason or len(reason) > 500 or action_date is None or action_date > date.today():
        flash("Enter a reason of 1–500 characters and a valid date no later than today.")
        return redirect(url_for("student_admission", student_id=student_id))

    now = datetime.now(timezone.utc).isoformat()
    if action == "transfer":
        grade_level = request.form.get("grade_level", "").strip()
        stream = request.form.get("stream", "").strip()
        if grade_level not in GRADE_LEVELS or len(stream) > 32:
            flash("Choose a valid destination class.")
            return redirect(url_for("student_admission", student_id=student_id))
        if grade_level == student["grade_level"] and stream == student["stream"]:
            flash("Choose a different class for the transfer.")
            return redirect(url_for("student_admission", student_id=student_id))
        with db:
            db.execute(
                """
                UPDATE students
                SET grade_level = ?, stream = ?, updated_at = ?
                WHERE id = ?
                """,
                (grade_level, stream, now, student_id),
            )
            ensure_class_setup(db, grade_level, stream, now)
            db.execute(
                """
                INSERT INTO student_movement_history (
                    student_id, action, from_grade, from_stream, to_grade,
                    to_stream, reason, action_date, recorded_by, created_at
                ) VALUES (?, 'transfer', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    student_id,
                    student["grade_level"],
                    student["stream"],
                    grade_level,
                    stream,
                    reason,
                    action_date.isoformat(),
                    g.user["id"],
                    now,
                ),
            )
        flash("Student transfer recorded.")
    else:
        with db:
            db.execute(
                "UPDATE students SET archived_at = ?, updated_at = ? WHERE id = ?",
                (action_date.isoformat(), now, student_id),
            )
            db.execute(
                """
                INSERT INTO student_movement_history (
                    student_id, action, from_grade, from_stream, reason,
                    action_date, recorded_by, created_at
                ) VALUES (?, 'withdrawal', ?, ?, ?, ?, ?, ?)
                """,
                (
                    student_id,
                    student["grade_level"],
                    student["stream"],
                    reason,
                    action_date.isoformat(),
                    g.user["id"],
                    now,
                ),
            )
        flash("Student withdrawal recorded and the student moved to archived records.")
    return redirect(url_for("student_admission", student_id=student_id))


@app.post("/students/<int:student_id>/archive")
@permission_required("students.archive")
def archive_student(student_id):
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as db:
        result = db.execute(
            """
            UPDATE students SET archived_at = ?, updated_at = ?
            WHERE id = ? AND archived_at IS NULL
            """,
            (now, now, student_id),
        )
    if result.rowcount == 0:
        abort(404, description="Student record not found or already removed.")
    flash("Student removed from the active roster. Their record is kept in Archived students.")
    return redirect(url_for("students_list"))


@app.post("/students/<int:student_id>/restore")
@permission_required("students.restore")
def restore_student(student_id):
    now = datetime.now(timezone.utc).isoformat()
    student = get_db().execute(
        "SELECT grade_level, stream, archived_at FROM students WHERE id = ? AND archived_at IS NOT NULL",
        (student_id,),
    ).fetchone()
    if student is None:
        abort(404, description="Archived student record not found.")
    with get_db() as db:
        ensure_class_setup(db, student["grade_level"], student["stream"], now)
        db.execute(
            """
            INSERT INTO student_movement_history (
                student_id, action, from_grade, from_stream, to_grade,
                to_stream, reason, action_date, recorded_by, created_at
            ) VALUES (?, 'restoration', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                student_id,
                student["grade_level"],
                student["stream"],
                student["grade_level"],
                student["stream"],
                "Restored to the active student roster.",
                date.today().isoformat(),
                g.user["id"],
                now,
            ),
        )
        db.execute(
            """
            UPDATE students SET archived_at = NULL, updated_at = ?
            WHERE id = ? AND archived_at IS NOT NULL
            """,
            (now, student_id),
        )
    flash("Student restored to the active roster.")
    return redirect(url_for("students_list", status="archived"))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
