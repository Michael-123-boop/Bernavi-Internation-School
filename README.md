# Bernavi International School Manager

A responsive school management web app for Upper Primary 4 through JHS 3. It includes admissions, student and guardian records, class placement, attendance, assessments, printable term reports, fee collection, receipts, expense approvals, announcements, and staff progress records.

The application has central accounts and permission roles for the Proprietor, Administrator, Accountant, Secretary, Headteacher, Class Teacher, and Subject Teacher. Parent/Guardian logins and a parent portal are not part of the current scope. After login, management users see role-specific dashboards, and teachers see assigned classes only. Administrators can create staff profiles and assign teachers to classes and subjects by academic year. Management staff receive a generated secure temporary password at profile creation. A teacher profile's login stays inactive until its first class or subject assignment, when its one-time credentials are issued; all staff must change their temporary password at first sign-in. Teachers can hold both Class Teacher and Subject Teacher roles. Existing administrator accounts are retained and migrated without changing their password hashes.

Result submissions follow a server-enforced Draft → Submitted → Reviewed → Approved → Published workflow. Assigned subject teachers can edit and submit marks; management can review, approve, publish, or return submitted results. Mark edits and workflow changes are audited, and administrators/headteachers receive stored submission notifications. Proprietor reports include published results only. Role permissions restrict staff to the records and actions needed for their work.

The interface uses Bernavi’s purple-and-cream school colors and displays the school crest supplied with the project in the header and browser tab.

## Run on Windows

1. Install Python 3.11 or newer from [python.org](https://www.python.org/downloads/). During installation, enable **Add python.exe to PATH**.
2. Double-click `setup.bat` once. It creates a private virtual environment and installs Flask.
3. Double-click `run.bat`. Your browser opens to `http://127.0.0.1:5000`.
4. On first visit, create your administrator username and password. Use a unique password with at least 12 characters.
5. Create staff accounts and assign teachers to their classes and subjects from Staff management.

The app listens on this computer only. Do not change the host to `0.0.0.0` or expose it to the internet. Although the application supports separate role-based logins, this local setup is not a hosted multi-user service and does not provide remote access.

## Classes and subjects

The six standard grades (Upper Primary 4–6 and JHS 1–3) are created automatically, including classes with no students yet. Each class receives its subject list automatically, and a new stream receives the same grade-appropriate list when a student is enrolled or moved into it. Primary subjects are Creative Arts, Mathematics, RME, Natural Science, History, Dagbani, ICT, French, and English. JHS subjects are Mathematics, RME, Social Studies, Career Technology, Entrepreneurship, Science, Creative Arts, History, Dagbani, French, ICT, and English.

## Attendance and academic operations

Class and subject teachers can record present, absent, late, or excused attendance only for assigned classes. Registers are submitted for headteacher/administrator review and become locked after review. Attendance is recorded by date and class. Subject teachers can log topics covered for their assigned subjects; the school has not supplied a standard syllabus catalogue, so topics are entered by teachers. The headteacher and authorized management can view coverage and write qualitative staff reviews; the system does not generate numeric staff-performance scores.

Announcements are drafted and published inside the staff portal, with role-based audiences. The system does not send SMS, email, or parent notifications, and parent/guardian logins are not enabled.

## Fees and finance

Accountants can set a base school fee, add categorized term charges (such as learning materials, examinations, transport, or activities), and print a student invoice with the outstanding balance. They can record fee payments and request discounts, scholarships, or concessions. Each new payment receives a printable receipt number and records its method and reference. Accountants can reconcile or reverse a receipt-tracked payment; reversals require a reason and remain visible in history. Expenses and fee adjustments are pending until an authorized Proprietor approves or rejects them. Reports include collected fees and approved expenses; historical payments created before receipt tracking remain visible as legacy payments.

## Admissions files and student movement

The Secretary/Administrator can link additional guardians, upload student photographs and records (JPG, PNG, WebP, or PDF up to 5 MB), and record class transfers or withdrawals with a reason and date. Files are stored under the private `instance/student_uploads` directory and downloaded only through an authenticated, permission-checked route. Withdrawal moves a student to the archived roster; restoration is recorded in movement history. Existing primary guardian fields remain available on the student record.

## Assessment marks and reports

For each student, subject, and term, the gradebook has five homework slots (each out of 5), five class-exercise slots (each out of 5), two class-test slots (each out of 10), one midterm slot (out of 20), and one end-term exam slot (out of 100). Partial marks can be saved as they become available, but a final subject score is shown only after every slot is filled.

Each component is calculated as `total score ÷ total maximum × component weight`. The weights are homework 5%, class exercises 5%, class tests 10%, midterm 20%, and end-term exam 60%, for a final subject score out of 100. Reports calculate class averages and shared positions once all activity slots are filled for every subject. Each subject also has its own class position, followed by the student's overall class position. Teacher remarks use the overall average: 80–100, “Excellent performance; keep up the strong effort”; 70–79, “Very good progress; continue working consistently”; 60–69, “Good progress; focus on subjects needing improvement”; 50–59, “Satisfactory effort; regular practice will help”; below 50, “Needs additional support and consistent practice.” Incomplete reports show that the remark is pending. Older single-mark records are retained as the first entry in each component; remaining slots must be completed for a final score.

Each academic year has Term 1 and Term 2. Saving Term 1 as current also creates Term 2 as the next term. Closing a term records its end date and prevents further assessment edits; an administrator can reopen it for corrections. Closed terms and their reports remain available for historical review. Results must have all 14 assessment entries for every active student before a subject teacher can submit them. Once submitted, teacher edits are locked until management returns the results for correction. Headteacher/Administrator review is required before approval and publication. Results actions and score changes are recorded in the results audit history; submission notifications are stored for administrators and headteachers.

## Student records

Student data is stored in `instance/bernavi.sqlite3`; the local session-signing key is in `instance/secret_key`. These files are excluded from Git. “Remove” moves a student out of the active roster and into Archived students; an administrator can restore the record later. It does not erase the record permanently.

Some roster imports may use a clearly marked provisional admission ID until the school provides an official number. Guardian contact information and enrollment dates may be left blank and completed later. Gender should be recorded only when confirmed by the school; it is not inferred from a student's name.

This app handles personal information. Restrict access to your Windows account and device, use strong passwords for every account, keep Windows updated, and make regular encrypted backups of the `instance` folder in a secure location. The folder contains the database, signing key, and uploaded admissions files. Do not email or share the database or backups without appropriate protection. Before using student data, confirm the school's privacy, consent, retention, and safeguarding requirements. Results, payment reversals, approvals, and student movement records retain history; this is not a complete audit trail for every school record.

## Resetting the local database

To erase all local administrator and student records, stop the app and delete `instance/bernavi.sqlite3`. This is irreversible. Keep a secure backup first if any records must be retained. The next visit will show first-time administrator setup again. The signing key can remain in place.
