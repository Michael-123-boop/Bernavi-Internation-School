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

CREATE TABLE IF NOT EXISTS student_fees (
    id BIGSERIAL PRIMARY KEY,
    student_id BIGINT NOT NULL REFERENCES students(id),
    term_id BIGINT NOT NULL REFERENCES academic_terms(id),
    amount_due_pesewas BIGINT NOT NULL CHECK (amount_due_pesewas >= 0),
    updated_at TEXT NOT NULL,
    UNIQUE (student_id, term_id)
);

CREATE TABLE IF NOT EXISTS fee_payments (
    id BIGSERIAL PRIMARY KEY,
    student_fee_id BIGINT NOT NULL REFERENCES student_fees(id),
    amount_pesewas BIGINT NOT NULL CHECK (amount_pesewas > 0),
    paid_on TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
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
