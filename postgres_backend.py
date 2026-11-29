"""PostgreSQL support for Bernavi while retaining SQLite for local use and tests."""

import re

import psycopg2
from psycopg2.extras import DictCursor


class PostgresConnection:
    """Small DB-API compatibility wrapper used by the existing Flask app."""

    def __init__(self, connection):
        self._connection = connection

    @staticmethod
    def _translate(sql):
        sql = re.sub(r"([A-Za-z_][A-Za-z0-9_.]*)\s+COLLATE\s+NOCASE\b", r"LOWER(\1)", sql, flags=re.IGNORECASE)
        sql = re.sub(r"\bLIKE\b", "ILIKE", sql, flags=re.IGNORECASE)
        sql = re.sub(r"\b(username|admission_number|name)\s*=\s*\?", r"LOWER(\1) = LOWER(?)", sql, flags=re.IGNORECASE)
        ignored_insert = bool(
            re.search(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", sql, flags=re.IGNORECASE)
        )
        if ignored_insert:
            sql = re.sub(
                r"\bINSERT\s+OR\s+IGNORE\s+INTO\b",
                "INSERT INTO",
                sql,
                count=1,
                flags=re.IGNORECASE,
            )
            sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        # The application uses qmark parameters, not question marks inside SQL literals.
        sql = sql.replace("?", "%s")
        return sql

    def execute(self, sql, parameters=None):
        cursor = self._connection.cursor()
        cursor.execute(self._translate(sql), parameters or ())
        return cursor

    def executemany(self, sql, parameters):
        cursor = self._connection.cursor()
        cursor.executemany(self._translate(sql), parameters)
        return cursor

    def executescript(self, script):
        cursor = self._connection.cursor()
        for statement in script.split(";"):
            if statement.strip():
                cursor.execute(statement)
        return cursor

    def close(self):
        self._connection.close()

    def commit(self):
        self._connection.commit()

    def rollback(self):
        self._connection.rollback()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            self._connection.commit()
        else:
            self._connection.rollback()
        return False


def connect(database_url):
    connection = psycopg2.connect(database_url, cursor_factory=DictCursor)
    return PostgresConnection(connection)


POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS administrators (
    id BIGSERIAL PRIMARY KEY,
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS administrators_username_ci
    ON administrators(LOWER(username));

CREATE TABLE IF NOT EXISTS roles (
    id BIGSERIAL PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS permissions (
    id BIGSERIAL PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id BIGSERIAL PRIMARY KEY,
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS users_username_ci
    ON users(LOWER(username));

CREATE TABLE IF NOT EXISTS user_roles (
    user_id BIGINT NOT NULL REFERENCES users(id),
    role_id BIGINT NOT NULL REFERENCES roles(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, role_id)
);

CREATE INDEX IF NOT EXISTS user_roles_by_role
    ON user_roles(role_id, user_id);

CREATE TABLE IF NOT EXISTS role_permissions (
    role_id BIGINT NOT NULL REFERENCES roles(id),
    permission_id BIGINT NOT NULL REFERENCES permissions(id),
    PRIMARY KEY (role_id, permission_id)
);

CREATE INDEX IF NOT EXISTS role_permissions_by_permission
    ON role_permissions(permission_id, role_id);

CREATE TABLE IF NOT EXISTS staff (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL UNIQUE REFERENCES users(id),
    staff_number TEXT NOT NULL,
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

CREATE UNIQUE INDEX IF NOT EXISTS staff_number_ci
    ON staff(LOWER(staff_number));

CREATE TABLE IF NOT EXISTS students (
    id BIGSERIAL PRIMARY KEY,
    admission_number TEXT NOT NULL,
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

CREATE UNIQUE INDEX IF NOT EXISTS students_admission_number_ci
    ON students(LOWER(admission_number));

CREATE TABLE IF NOT EXISTS academic_terms (
    id BIGSERIAL PRIMARY KEY,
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
    id BIGSERIAL PRIMARY KEY,
    grade_level TEXT NOT NULL,
    stream TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (grade_level, stream)
);

CREATE TABLE IF NOT EXISTS subjects (
    id BIGSERIAL PRIMARY KEY,
    grade_level TEXT NOT NULL,
    stream TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS subjects_class_name_ci
    ON subjects(grade_level, stream, LOWER(name));

CREATE TABLE IF NOT EXISTS teacher_assignments (
    id BIGSERIAL PRIMARY KEY,
    staff_id BIGINT NOT NULL REFERENCES staff(id),
    class_group_id BIGINT NOT NULL REFERENCES class_groups(id),
    subject_id BIGINT REFERENCES subjects(id),
    academic_year TEXT NOT NULL,
    role_code TEXT NOT NULL CHECK (
        role_code IN ('class_teacher', 'subject_teacher')
    ),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_by BIGINT NOT NULL REFERENCES users(id),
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

CREATE TABLE IF NOT EXISTS assessment_scores (
    id BIGSERIAL PRIMARY KEY,
    term_id BIGINT NOT NULL REFERENCES academic_terms(id),
    subject_id BIGINT NOT NULL REFERENCES subjects(id),
    student_id BIGINT NOT NULL REFERENCES students(id),
    homework_score DOUBLE PRECISION NOT NULL CHECK (homework_score BETWEEN 0 AND 10),
    class_exercise_score DOUBLE PRECISION NOT NULL CHECK (class_exercise_score BETWEEN 0 AND 5),
    class_test_score DOUBLE PRECISION NOT NULL CHECK (class_test_score BETWEEN 0 AND 10),
    midterm_score DOUBLE PRECISION NOT NULL CHECK (midterm_score BETWEEN 0 AND 15),
    final_exam_score DOUBLE PRECISION NOT NULL CHECK (final_exam_score BETWEEN 0 AND 100),
    updated_at TEXT NOT NULL,
    UNIQUE (term_id, subject_id, student_id)
);

CREATE TABLE IF NOT EXISTS assessment_entries (
    id BIGSERIAL PRIMARY KEY,
    term_id BIGINT NOT NULL REFERENCES academic_terms(id),
    subject_id BIGINT NOT NULL REFERENCES subjects(id),
    student_id BIGINT NOT NULL REFERENCES students(id),
    component TEXT NOT NULL
        CHECK (component IN ('homework', 'exercise', 'test', 'midterm', 'exam')),
    item_number INTEGER NOT NULL,
    score DOUBLE PRECISION NOT NULL CHECK (score >= 0),
    maximum DOUBLE PRECISION NOT NULL CHECK (maximum > 0),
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
    id BIGSERIAL PRIMARY KEY,
    term_id BIGINT NOT NULL REFERENCES academic_terms(id),
    class_group_id BIGINT NOT NULL REFERENCES class_groups(id),
    subject_id BIGINT NOT NULL REFERENCES subjects(id),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'submitted', 'reviewed', 'approved', 'published')),
    submitted_by BIGINT REFERENCES users(id),
    submitted_at TEXT,
    reviewed_by BIGINT REFERENCES users(id),
    reviewed_at TEXT,
    approved_by BIGINT REFERENCES users(id),
    approved_at TEXT,
    published_by BIGINT REFERENCES users(id),
    published_at TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (term_id, class_group_id, subject_id)
);

CREATE INDEX IF NOT EXISTS result_submissions_by_status
    ON result_submissions(status, term_id, class_group_id);

CREATE TABLE IF NOT EXISTS result_audit_events (
    id BIGSERIAL PRIMARY KEY,
    result_submission_id BIGINT REFERENCES result_submissions(id),
    actor_user_id BIGINT NOT NULL REFERENCES users(id),
    action TEXT NOT NULL,
    student_id BIGINT REFERENCES students(id),
    component TEXT,
    item_number INTEGER,
    previous_score DOUBLE PRECISION,
    new_score DOUBLE PRECISION,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS result_audit_by_submission
    ON result_audit_events(result_submission_id, created_at);

CREATE TABLE IF NOT EXISTS notifications (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    link TEXT NOT NULL DEFAULT '',
    is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS notifications_by_user
    ON notifications(user_id, is_read, created_at);

CREATE TABLE IF NOT EXISTS student_fees (
    id BIGSERIAL PRIMARY KEY,
    student_id BIGINT NOT NULL REFERENCES students(id),
    term_id BIGINT NOT NULL REFERENCES academic_terms(id),
    amount_due_pesewas BIGINT NOT NULL CHECK (amount_due_pesewas >= 0),
    updated_at TEXT NOT NULL,
    UNIQUE (student_id, term_id)
);

CREATE TABLE IF NOT EXISTS student_fee_items (
    id BIGSERIAL PRIMARY KEY,
    student_fee_id BIGINT NOT NULL REFERENCES student_fees(id),
    category TEXT NOT NULL CHECK (
        category IN ('school_fee', 'tuition', 'materials', 'examination',
                     'transport', 'activities', 'other')
    ),
    description TEXT NOT NULL DEFAULT '',
    amount_pesewas BIGINT NOT NULL CHECK (amount_pesewas > 0),
    created_by BIGINT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fee_payments (
    id BIGSERIAL PRIMARY KEY,
    student_fee_id BIGINT NOT NULL REFERENCES student_fees(id),
    amount_pesewas BIGINT NOT NULL CHECK (amount_pesewas > 0),
    paid_on TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payment_details (
    fee_payment_id BIGINT PRIMARY KEY REFERENCES fee_payments(id),
    receipt_number TEXT NOT NULL UNIQUE,
    payment_method TEXT NOT NULL CHECK (
        payment_method IN ('cash', 'mobile_money', 'bank', 'cheque', 'other')
    ),
    reference TEXT NOT NULL DEFAULT '',
    recorded_by BIGINT NOT NULL REFERENCES users(id),
    reconciled_at TEXT,
    reconciled_by BIGINT REFERENCES users(id),
    reversed_at TEXT,
    reversed_by BIGINT REFERENCES users(id),
    reversal_reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS financial_adjustments (
    id BIGSERIAL PRIMARY KEY,
    student_fee_id BIGINT NOT NULL REFERENCES student_fees(id),
    adjustment_type TEXT NOT NULL CHECK (
        adjustment_type IN ('discount', 'scholarship', 'concession')
    ),
    amount_pesewas BIGINT NOT NULL CHECK (amount_pesewas > 0),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'approved', 'rejected')
    ),
    requested_by BIGINT NOT NULL REFERENCES users(id),
    decided_by BIGINT REFERENCES users(id),
    decided_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS school_expenses (
    id BIGSERIAL PRIMARY KEY,
    category TEXT NOT NULL,
    payee TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL,
    amount_pesewas BIGINT NOT NULL CHECK (amount_pesewas > 0),
    expense_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'approved', 'rejected')
    ),
    submitted_by BIGINT NOT NULL REFERENCES users(id),
    decided_by BIGINT REFERENCES users(id),
    decided_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attendance_records (
    id BIGSERIAL PRIMARY KEY,
    class_group_id BIGINT NOT NULL REFERENCES class_groups(id),
    student_id BIGINT NOT NULL REFERENCES students(id),
    attendance_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('present', 'absent', 'late', 'excused')
    ),
    note TEXT NOT NULL DEFAULT '',
    marked_by BIGINT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (student_id, attendance_date)
);

CREATE INDEX IF NOT EXISTS attendance_by_class_date
    ON attendance_records(class_group_id, attendance_date, status);

CREATE TABLE IF NOT EXISTS attendance_registers (
    id BIGSERIAL PRIMARY KEY,
    class_group_id BIGINT NOT NULL REFERENCES class_groups(id),
    attendance_date TEXT NOT NULL,
    academic_year TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'submitted' CHECK (
        status IN ('submitted', 'reviewed')
    ),
    submitted_by BIGINT NOT NULL REFERENCES users(id),
    submitted_at TEXT NOT NULL,
    reviewed_by BIGINT REFERENCES users(id),
    reviewed_at TEXT,
    UNIQUE (class_group_id, attendance_date)
);

CREATE TABLE IF NOT EXISTS school_announcements (
    id BIGSERIAL PRIMARY KEY,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    audience TEXT NOT NULL CHECK (
        audience IN ('all', 'teachers', 'management', 'role')
    ),
    audience_role TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (
        status IN ('draft', 'published', 'archived')
    ),
    created_by BIGINT NOT NULL REFERENCES users(id),
    published_by BIGINT REFERENCES users(id),
    created_at TEXT NOT NULL,
    published_at TEXT
);

CREATE INDEX IF NOT EXISTS announcements_by_status
    ON school_announcements(status, published_at);

CREATE TABLE IF NOT EXISTS syllabus_coverage (
    id BIGSERIAL PRIMARY KEY,
    staff_id BIGINT NOT NULL REFERENCES staff(id),
    class_group_id BIGINT NOT NULL REFERENCES class_groups(id),
    subject_id BIGINT NOT NULL REFERENCES subjects(id),
    academic_year TEXT NOT NULL,
    topic TEXT NOT NULL,
    taught_on TEXT NOT NULL,
    progress_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (staff_id, class_group_id, subject_id, taught_on, topic)
);

CREATE TABLE IF NOT EXISTS staff_reviews (
    id BIGSERIAL PRIMARY KEY,
    staff_id BIGINT NOT NULL REFERENCES staff(id),
    review_period TEXT NOT NULL,
    strengths TEXT NOT NULL,
    improvement_areas TEXT NOT NULL,
    recommendations TEXT NOT NULL DEFAULT '',
    reviewer_id BIGINT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (staff_id, review_period)
);

CREATE TABLE IF NOT EXISTS student_documents (
    id BIGSERIAL PRIMARY KEY,
    student_id BIGINT NOT NULL REFERENCES students(id),
    document_type TEXT NOT NULL CHECK (
        document_type IN ('photograph', 'birth_record', 'transfer_record', 'other')
    ),
    original_filename TEXT NOT NULL,
    stored_filename TEXT NOT NULL UNIQUE,
    content_type TEXT NOT NULL,
    uploaded_by BIGINT NOT NULL REFERENCES users(id),
    uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS student_guardians (
    id BIGSERIAL PRIMARY KEY,
    student_id BIGINT NOT NULL REFERENCES students(id),
    full_name TEXT NOT NULL,
    relationship TEXT NOT NULL,
    phone TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    created_by BIGINT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS student_movement_history (
    id BIGSERIAL PRIMARY KEY,
    student_id BIGINT NOT NULL REFERENCES students(id),
    action TEXT NOT NULL CHECK (
        action IN ('transfer', 'withdrawal', 'restoration')
    ),
    from_grade TEXT NOT NULL DEFAULT '',
    from_stream TEXT NOT NULL DEFAULT '',
    to_grade TEXT NOT NULL DEFAULT '',
    to_stream TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL,
    action_date TEXT NOT NULL,
    recorded_by BIGINT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);
"""


def initialize_schema(db):
    db.executescript(POSTGRES_SCHEMA)


def table_columns(db, table_name):
    rows = db.execute(
        """
        SELECT column_name AS name
        FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = ?
        """,
        (table_name,),
    ).fetchall()
    return {row["name"] for row in rows}


INTEGRITY_ERRORS = (psycopg2.IntegrityError,)
