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
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash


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
    DATABASE=str(Path(app.instance_path) / "bernavi.sqlite3"),
    DATABASE_URL=os.environ.get("DATABASE_URL"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=512 * 1024,
)

INTEGRITY_ERRORS = (sqlite3.IntegrityError,) + POSTGRES_INTEGRITY_ERRORS


GRADE_LEVELS = ("Upper Primary 4", "Upper Primary 5", "Upper Primary 6", "JHS 1", "JHS 2", "JHS 3")
ACADEMIC_TERM_NAMES = ("Term 1", "Term 2")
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


def connect_db():
    database_url = app.config.get("DATABASE_URL") or os.environ.get("DATABASE_URL")
    if database_url:
        return connect_postgres(database_url)

    connection = sqlite3.connect(app.config["DATABASE"])
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def init_db():
    with closing(connect_db()) as db, db:
        if app.config.get("DATABASE_URL") or os.environ.get("DATABASE_URL"):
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

            CREATE TABLE IF NOT EXISTS student_fees (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL REFERENCES students(id),
                term_id INTEGER NOT NULL REFERENCES academic_terms(id),
                amount_due_pesewas INTEGER NOT NULL CHECK (amount_due_pesewas >= 0),
                updated_at TEXT NOT NULL,
                UNIQUE (student_id, term_id)
            );

            CREATE TABLE IF NOT EXISTS fee_payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_fee_id INTEGER NOT NULL REFERENCES student_fees(id),
                amount_pesewas INTEGER NOT NULL CHECK (amount_pesewas > 0),
                paid_on TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            """
        )
        student_columns = (
            postgres_table_columns(db, "students")
            if app.config.get("DATABASE_URL") or os.environ.get("DATABASE_URL")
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
            if app.config.get("DATABASE_URL") or os.environ.get("DATABASE_URL")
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


init_db()


def admin_exists():
    with closing(connect_db()) as db:
        return db.execute("SELECT 1 FROM administrators LIMIT 1").fetchone() is not None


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

    user_id = session.get("administrator_id")
    g.administrator = None
    if user_id is not None:
        g.administrator = get_db().execute(
            "SELECT id, username FROM administrators WHERE id = ?", (user_id,)
        ).fetchone()
        if g.administrator is None:
            session.clear()

    if request.endpoint not in ("static", "setup", "login") and g.administrator is None:
        return redirect(url_for("setup" if not admin_exists() else "login"))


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
    def wrapped_view(**kwargs):
        if g.administrator is None:
            return redirect(url_for("login"))
        return view(**kwargs)

    return wrapped_view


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
        SELECT class_groups.grade_level, class_groups.stream,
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


def build_class_report(db, term_id, grade_level, stream):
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
        """,
        (term_id, grade_level, stream),
    ).fetchall()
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


@app.get("/classes")
@login_required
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
@login_required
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
@login_required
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


def assessment_context(db, term_value=None, grade_value=None, stream_value=None, subject_value=None):
    terms = db.execute(
        "SELECT * FROM academic_terms ORDER BY academic_year DESC, created_at DESC"
    ).fetchall()
    classes = get_class_groups(db)
    class_keys = {(item["grade_level"], item["stream"]) for item in classes}

    term = None
    requested_term = term_value or request.args.get("term_id", "")
    try:
        candidate_term = int(requested_term)
    except (ValueError, TypeError):
        candidate_term = None
    if candidate_term:
        term = next((item for item in terms if item["id"] == candidate_term), None)
    if term is not None:
        term_id = term["id"]
    elif terms:
        term = next((item for item in terms if item["role"] == "current"), terms[0])
        term_id = term["id"]
    else:
        term_id = None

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
@login_required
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
            SELECT id FROM subjects
            WHERE id = ? AND grade_level = ? AND stream = ?
            """,
            (subject_id, grade_level, stream),
        ).fetchone()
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

        existing_entries = {}
        for entry in db.execute(
            """
            SELECT student_id, component, item_number
            FROM assessment_entries
            WHERE term_id = ? AND subject_id = ?
            """,
            (term_id, subject_id),
        ).fetchall():
            existing_entries.setdefault(entry["student_id"], []).append(entry)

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
            student_id
            for student_id, entries in entries_by_student.items()
            if entries or existing_entries.get(student_id)
        ]
        if not touched_students:
            flash("Enter at least one set of marks to save.")
        else:
            with db:
                for student_id in touched_students:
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
@login_required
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
    if term and grade_level:
        students, subjects, class_reports = build_class_report(
            db, term["id"], grade_level, stream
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
    )


@app.get("/reports/student/<int:student_id>")
@login_required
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
    if term:
        _students, subjects, class_reports = build_class_report(
            db, term["id"], student["grade_level"], student["stream"]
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
    )


@app.template_filter("money")
def money_text(pesewas):
    return f"GHS {pesewas / 100:,.2f}"


@app.template_filter("school_date")
def school_date(value):
    if not value:
        return "Not set"
    return date.fromisoformat(value).strftime("%d %B %Y")


@app.get("/fees")
@login_required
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
               COALESCE(SUM(fee_payments.amount_pesewas), 0) AS paid_pesewas
        FROM student_fees
        LEFT JOIN fee_payments ON fee_payments.student_fee_id = student_fees.id
        GROUP BY student_fees.id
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
                due = fee["amount_due_pesewas"]
                paid = fee["paid_pesewas"]
                summary = {
                    "due": due,
                    "paid": paid,
                    "balance": due - paid,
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
@login_required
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
            fee = db.execute(
                """
                SELECT student_fees.id, COALESCE(SUM(fee_payments.amount_pesewas), 0) AS paid
                FROM student_fees
                LEFT JOIN fee_payments ON fee_payments.student_fee_id = student_fees.id
                WHERE student_fees.student_id = ? AND student_fees.term_id = ?
                GROUP BY student_fees.id
                """,
                (student_id, term_id),
            ).fetchone()
            if fee and amount < fee["paid"]:
                flash("The fee cannot be less than the payments already recorded.")
                return redirect(url_for("student_fees", student_id=student_id))
            now = datetime.now(timezone.utc).isoformat()
            with db:
                db.execute(
                    """
                    INSERT INTO student_fees
                        (student_id, term_id, amount_due_pesewas, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(student_id, term_id) DO UPDATE SET
                        amount_due_pesewas = excluded.amount_due_pesewas,
                        updated_at = excluded.updated_at
                    """,
                    (student_id, term_id, amount, now),
                )
            flash(f"{term['name']} fee saved.")
        elif action == "record_payment":
            amount = parse_pesewas(
                request.form.get("payment_amount", ""), allow_zero=False
            )
            paid_on = request.form.get("paid_on", "").strip()
            note = request.form.get("note", "").strip()
            try:
                date.fromisoformat(paid_on)
            except ValueError:
                flash("Enter a valid payment date.")
                return redirect(url_for("student_fees", student_id=student_id))
            if amount is None or len(note) > 200:
                flash("Enter a valid payment amount and a note no longer than 200 characters.")
                return redirect(url_for("student_fees", student_id=student_id))
            fee = db.execute(
                """
                SELECT student_fees.id, student_fees.amount_due_pesewas,
                       COALESCE(SUM(fee_payments.amount_pesewas), 0) AS paid
                FROM student_fees
                LEFT JOIN fee_payments ON fee_payments.student_fee_id = student_fees.id
                WHERE student_fees.student_id = ? AND student_fees.term_id = ?
                GROUP BY student_fees.id
                """,
                (student_id, term_id),
            ).fetchone()
            if fee is None:
                flash("Set the term fee before recording a payment.")
                return redirect(url_for("student_fees", student_id=student_id))
            if amount > fee["amount_due_pesewas"] - fee["paid"]:
                flash("The payment cannot exceed the remaining balance.")
                return redirect(url_for("student_fees", student_id=student_id))
            with db:
                db.execute(
                    """
                    INSERT INTO fee_payments (student_fee_id, amount_pesewas, paid_on, note, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        fee["id"],
                        amount,
                        paid_on,
                        note,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
            flash("Payment recorded.")
        else:
            abort(400, description="Choose a valid fee action.")
        return redirect(url_for("student_fees", student_id=student_id))

    fee_summaries = {}
    for row in db.execute(
        """
        SELECT student_fees.*, COALESCE(SUM(fee_payments.amount_pesewas), 0) AS paid_pesewas
        FROM student_fees
        LEFT JOIN fee_payments ON fee_payments.student_fee_id = student_fees.id
        WHERE student_fees.student_id = ?
        GROUP BY student_fees.id
        """,
        (student_id,),
    ).fetchall():
        fee_summaries[row["term_id"]] = row
    payment_history = {
        term_id: db.execute(
            """
            SELECT fee_payments.*
            FROM fee_payments
            JOIN student_fees ON student_fees.id = fee_payments.student_fee_id
            WHERE student_fees.student_id = ? AND student_fees.term_id = ?
            ORDER BY fee_payments.paid_on DESC, fee_payments.id DESC
            """,
            (student_id, term_id),
        ).fetchall()
        for term_id in allowed_terms
    }
    return render_template(
        "student_fees.html",
        student=student,
        terms=terms,
        fee_summaries=fee_summaries,
        payment_history=payment_history,
        today=date.today().isoformat(),
    )


@app.route("/setup", methods=("GET", "POST"))
def setup():
    if admin_exists():
        return redirect(url_for("dashboard") if g.administrator is not None else url_for("login"))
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
            with get_db() as db:
                db.execute(
                    "INSERT INTO administrators (username, password_hash, created_at) VALUES (?, ?, ?)",
                    (
                        username,
                        generate_password_hash(password),
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
            session.clear()
            session["administrator_id"] = get_db().execute(
                "SELECT id FROM administrators WHERE username = ?", (username,)
            ).fetchone()["id"]
            flash("Administrator account created. Welcome to Bernavi.")
            return redirect(url_for("dashboard"))
    return render_template("setup.html", setup_error=setup_error)


@app.route("/login", methods=("GET", "POST"))
def login():
    if not admin_exists():
        return redirect(url_for("setup"))
    if g.administrator is not None:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        administrator = get_db().execute(
            "SELECT id, username, password_hash FROM administrators WHERE username = ?",
            (username,),
        ).fetchone()
        if administrator is None or not check_password_hash(administrator["password_hash"], password):
            flash("The username or password was not recognized.")
        else:
            session.clear()
            session["administrator_id"] = administrator["id"]
            flash("You are signed in.")
            return redirect(url_for("dashboard"))
    return render_template("login.html")


@app.post("/logout")
@login_required
def logout():
    session.clear()
    flash("You have been signed out.")
    return redirect(url_for("login"))


@app.route("/students/new", methods=("GET", "POST"))
@login_required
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
                return redirect(url_for("dashboard"))
    return render_template("student_form.html", student=None, values=values, grade_levels=GRADE_LEVELS)


@app.route("/students/<int:student_id>/edit", methods=("GET", "POST"))
@login_required
def edit_student(student_id):
    student = get_db().execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
    if student is None:
        abort(404)
    if student["archived_at"] is not None:
        flash("Restore this student before editing their record.")
        return redirect(url_for("dashboard", status="archived"))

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
                return redirect(url_for("dashboard"))
    return render_template(
        "student_form.html", student=student, values=values, grade_levels=GRADE_LEVELS
    )


@app.post("/students/<int:student_id>/archive")
@login_required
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
    return redirect(url_for("dashboard"))


@app.post("/students/<int:student_id>/restore")
@login_required
def restore_student(student_id):
    now = datetime.now(timezone.utc).isoformat()
    student = get_db().execute(
        "SELECT grade_level, stream FROM students WHERE id = ? AND archived_at IS NOT NULL",
        (student_id,),
    ).fetchone()
    if student is None:
        abort(404, description="Archived student record not found.")
    with get_db() as db:
        ensure_class_setup(db, student["grade_level"], student["stream"], now)
        db.execute(
            """
            UPDATE students SET archived_at = NULL, updated_at = ?
            WHERE id = ? AND archived_at IS NOT NULL
            """,
            (now, student_id),
        )
    flash("Student restored to the active roster.")
    return redirect(url_for("dashboard", status="archived"))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
