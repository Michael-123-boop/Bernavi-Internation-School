# Render deployment and SQLite data migration

This deployment uses the existing Flask application, PostgreSQL for hosted storage, and SQLite for local development and the existing SQLite test suite.

## Before deploying

1. Keep a separate copy of the school's SQLite database. Do not upload the database, secret key, or backup to GitHub.
2. Create the Render PostgreSQL database and leave it empty.
3. Deploy the `postgres-migration` branch only after its GitHub Actions checks pass.
4. If existing school records must be transferred, run the migration below before starting the hosted web service. The migration script refuses to copy into a database whose application tables already contain records.

## Transfer existing records

The migration must be run from a computer that can reach the PostgreSQL database. For a migration from a local Windows computer, use the database's **External Database URL** from Render. The Render web service should use the **Internal Database URL**.

In PowerShell, after updating the local project to this branch:

```powershell
$env:DATABASE_URL = "PASTE_THE_RENDER_EXTERNAL_DATABASE_URL_HERE"
python .\migrate_sqlite_to_postgres.py --sqlite "$env:USERPROFILE\Desktop\bernavi_backup.sqlite3"
Remove-Item Env:DATABASE_URL
```

Keep the database URL private. Do not paste it into chat, commit it, or save it in a tracked file. The script copies records in foreign-key order, preserves record IDs, resets PostgreSQL ID sequences, checks row counts, and does not modify the SQLite source file.

If there are no existing records to transfer, skip this step; the application creates its schema and standard class setup when it starts.

## Create the Render web service

- Repository: `Michael-123-boop/Bernavi-Internation-School`
- Branch: `postgres-migration`
- Runtime: Python
- Region: Singapore (match the existing PostgreSQL database region)
- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn app:app`

Set these environment variables on the Render web service:

- `DATABASE_URL`: the PostgreSQL database's **Internal Database URL**.
- `BERNAVI_SECRET_KEY`: a newly generated long random secret. Use Render's secret-generation option if available.

Do not use the External Database URL in the web service. Do not put either database URL in source code.

## First hosted check

After deployment, open the Render service URL and confirm that the first-time administrator setup page loads. If records were migrated, sign in using the existing administrator account; do not create a second account unless the migration intentionally excluded administrators.

The PostgreSQL database should be backed up independently. A free database plan may have time, storage, and availability limits; confirm the current terms in Render before relying on it for real school operations.
