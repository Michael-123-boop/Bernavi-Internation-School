# Bernavi International School Manager

A responsive, administrator-only web app for managing student records from Upper Primary 4 through JHS 3. It includes first-time administrator setup, student enrollment and editing, roster search and grade filters, reversible removal through an archived-student list, class groups, assessments, printable term reports, and term-based fees and payments.

The interface uses Bernavi’s purple-and-cream school colors and displays the school crest supplied with the project in the header and browser tab.

## Run on Windows

1. Install Python 3.11 or newer from [python.org](https://www.python.org/downloads/). During installation, enable **Add python.exe to PATH**.
2. Double-click `setup.bat` once. It creates a private virtual environment and installs Flask.
3. Double-click `run.bat`. Your browser opens to `http://127.0.0.1:5000`.
4. On first visit, create your administrator username and password. Use a unique password with at least 12 characters.
5. Enroll a student using their school admission number, name, grade, enrollment date, and guardian contact details.

The app listens on this computer only. Do not change the host to `0.0.0.0` or expose it to the internet. It is not a multi-user hosted school information system and does not include online access or staff accounts.

## Classes and subjects

The six standard grades (Upper Primary 4–6 and JHS 1–3) are created automatically, including classes with no students yet. Each class receives its subject list automatically, and a new stream receives the same grade-appropriate list when a student is enrolled or moved into it. Primary subjects are Creative Arts, Mathematics, RME, Natural Science, History, Dagbani, ICT, French, and English. JHS subjects are Mathematics, RME, Social Studies, Career Technology, Entrepreneurship, Science, Creative Arts, History, Dagbani, French, ICT, and English.

## Assessment marks and reports

For each student, subject, and term, the gradebook has five homework slots (each out of 5), five class-exercise slots (each out of 5), two class-test slots (each out of 10), one midterm slot (out of 20), and one end-term exam slot (out of 100). Partial marks can be saved as they become available, but a final subject score is shown only after every slot is filled.

Each component is calculated as `total score ÷ total maximum × component weight`. The weights are homework 5%, class exercises 5%, class tests 10%, midterm 20%, and end-term exam 60%, for a final subject score out of 100. Reports calculate class averages and shared positions once all activity slots are filled for every subject. Each subject also has its own class position, followed by the student's overall class position. Teacher remarks use the overall average: 80–100, “Excellent performance; keep up the strong effort”; 70–79, “Very good progress; continue working consistently”; 60–69, “Good progress; focus on subjects needing improvement”; 50–59, “Satisfactory effort; regular practice will help”; below 50, “Needs additional support and consistent practice.” Incomplete reports show that the remark is pending. Older single-mark records are retained as the first entry in each component; remaining slots must be completed for a final score.

Each academic year has Term 1 and Term 2. Saving Term 1 as current also creates Term 2 as the next term. Closing a term records its end date and prevents further assessment edits; an administrator can reopen it for corrections. Closed terms and their reports remain available for historical review.

## Student records

Student data is stored in `instance/bernavi.sqlite3`; the local session-signing key is in `instance/secret_key`. These files are excluded from Git. “Remove” moves a student out of the active roster and into Archived students; an administrator can restore the record later. It does not erase the record permanently.

Some roster imports may use a clearly marked provisional admission ID until the school provides an official number. Guardian contact information and enrollment dates may be left blank and completed later. Gender should be recorded only when confirmed by the school; it is not inferred from a student's name.

This app handles personal information. Restrict access to your Windows account and device, use a strong administrator password, keep Windows updated, and make regular encrypted backups of the `instance` folder in a secure location. Do not email or share the database or backups without appropriate protection. Before using student data, confirm the school's privacy, consent, retention, and safeguarding requirements. Permanent deletion, backups, audit history, and multi-user permissions should be designed before wider deployment.

## Resetting the local database

To erase all local administrator and student records, stop the app and delete `instance/bernavi.sqlite3`. This is irreversible. Keep a secure backup first if any records must be retained. The next visit will show first-time administrator setup again. The signing key can remain in place.
